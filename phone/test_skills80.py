import asyncio
import aiohttp
import ipaddress
import json
import ssl
import struct
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from bridge import FRAME, Lab
from identity import init
from memory_store import MemoryStore
from pc_archive import unprotect
from skills80 import Desk, parse


def choice(obj):
    return {"finish_reason": "stop", "message": {"content": json.dumps(obj, ensure_ascii=False)}}


def plan(obj, passive=False, prompt="一条合成文本"):
    return parse(choice(obj), prompt, passive, 1800000000)


class PersonalTest(unittest.TestCase):
    def test_alarm_levels_and_scope(self):
        for level in ("normal", "important", "alarm"):
            request = dict(action="remind", level=level, seconds=61, title="测试", repeat="daily")
            self.assertEqual(plan(request)["level"], level)
            with self.assertRaises(ValueError):
                plan(request, passive=True)
        with self.assertRaises(ValueError):
            plan(dict(request, level="other"))
        for op in ("ack", "snooze", "cancel"):
            request = dict(action="alarm_control", op=op, target="测试")
            if op == "snooze":
                request["seconds"] = 37
            self.assertEqual(plan(request), dict(request, requested=1800000000000))
            with self.assertRaises(ValueError):
                plan(request, passive=True)

    def test_alarm_control_rejects_untrusted_times_and_targets(self):
        for fields in (dict(op="cancel", target=" "), dict(op="ack", seconds=10), dict(op="delete"),
                       dict(op="cancel", requested=123), dict(op="snooze", seconds=True),
                       dict(op="snooze", seconds=604801), dict(op="snooze", seconds=0),
                       dict(op="snooze", at="2027-01-16T10:00"), dict(op="snooze"),
                       dict(op="snooze", at="2027-01-16T10:00Z", seconds=60)):
            with self.assertRaises(ValueError):
                plan(dict(action="alarm_control", **fields))
        self.assertEqual(plan(dict(action="alarm_control", op="snooze",
                                   at="2027-01-16T10:00Z"))["at"], 1800093600000)

    def test_handset_state_queries(self):
        for kind in ("location", "battery", "network", "phone_storage", "device", "audio"):
            obj=dict(action="phone", kind=kind, query="")
            self.assertEqual(plan(obj), obj)
            with self.assertRaises(ValueError):
                plan(obj, True)
            with self.assertRaises(ValueError):
                plan(dict(obj, background=True))

    def test_local_phone_queries(self):
        for kind in ("contacts", "calendar", "notifications", "photos", "videos", "files", "alarm"):
            obj = dict(action="phone", kind=kind, query="sample")
            self.assertEqual(plan(obj, prompt="lookup sample"), obj)
            with self.assertRaises(ValueError):
                plan(obj, True, "sample")
        obj = dict(action="phone", kind="contacts", query="")
        for patch in ({}, {"query": "invented"}, {"query": None}, {"kind": "unknown"},
                      {"kind": "files", "uri": "content://sample"}, {"kind": []}):
            with self.assertRaises(ValueError):
                plan({**obj, **patch})
        self.assertEqual(plan(dict(action="phone", kind="alarm", query=""))["kind"], "alarm")

    def test_archive_action_carries_freeform_query(self):
        # The model may decide any wording is about the user's own records and
        # hand over a free-form query; no fixed phrase list is involved.
        for q in ("今天要干啥", "一会要干嘛", "那份合同里写了什么", "我之前说过什么"):
            got = plan(dict(action="archive", query=q), prompt=q)
            self.assertEqual(got, {"action": "archive", "query": q})
        for bad in (dict(action="archive", query=""), dict(action="archive"),
                    dict(action="archive", query=123), dict(action="archive", query="x", terms=["a"]),
                    dict(action="archive", query="x" * 500)):
            with self.assertRaises(ValueError):
                plan(bad)
        # Passive/ambient extraction must never use it.
        with self.assertRaises(ValueError):
            plan(dict(action="archive", query="今天要干啥"), True, "今天要干啥")

    def test_facts_grounded_in_original_words(self):
        fact = dict(kind="place", subject="box", field="location", value="attic")
        obj = dict(action="remember", tags=["box"], fact=fact)
        self.assertEqual(plan(obj, False, "box in attic")["fact"], fact)
        self.assertNotIn("fact", plan(obj, True, "box in storage"))
        self.assertNotIn("fact", plan(dict(obj, fact={"other": 1}), False, "box"))
        self.assertEqual(plan(dict(action="agenda", hours=3)), {"action":"agenda", "hours":3})
        for obj in (dict(action="agenda", hours=999), dict(action="agenda", hours=True),
                    dict(action="remind", title="A", seconds=60, repeat="random")):
            with self.assertRaises(ValueError):
                plan(obj)
        for repeat in ("daily", "weekdays", "weekly"):
            obj = dict(action="remind", title="demo", seconds=10, repeat=repeat)
            self.assertEqual(plan(obj)["repeat"], repeat)
            with self.assertRaises(ValueError):
                plan(obj, True)


class Protocol(unittest.TestCase):
    def test_untrusted_control_data(self):
        for obj in [dict(action="delete"), dict(action="run", command="ignored"),
                    dict(action="draft", body="abc", path="/unknown"),
                    dict(action="storage", params={}), dict(action="remember", tags=[]),
                    dict(action="recall", terms=[1]), dict(action="draft", body=" "),
                    dict(action="remember", tags=["abc"], text="altered")]:
            with self.assertRaises(ValueError):
                plan(obj)
        raw = choice({})
        raw["message"]["content"] = '{"action":"storage","action":"storage"}'
        with self.assertRaises(ValueError):
            parse(raw, "", False, 0)

    def test_idle_cannot_invoke_any_tool_or_read_memory(self):
        for command in [dict(action="draft", body="test"), dict(action="storage"),
                        dict(action="calculate", expression="1+2"), dict(action="reply", reply="x"),
                        dict(action="remind", seconds=5, title="test"), dict(action="recall", terms=["x"])]:
            with self.assertRaises(ValueError):
                plan(command, True)
        result = plan(dict(action="remember", tags=["甲", "甲"]), True, "源文本")
        self.assertEqual(result, dict(action="remember", terms=["甲"], text="源文本", ambient=True))

    def test_reminders_need_a_valid_future_time(self):
        for extra in [dict(seconds=True), dict(seconds=0), dict(seconds=-5),
                      dict(at="2020-02-03T05:30:00+08:00"), dict(at="2040-03-01T09:00"),
                      dict(at="2040-03-01T12:00+00:00", seconds=20)]:
            with self.assertRaises(ValueError):
                plan(dict(action="remind", title="合成测试", **extra))
        self.assertEqual(plan(dict(action="remind", seconds=65, title="测试"))["at"], 1800000065000)
        a = plan(dict(action="remind", at="2030-01-01T12:30+08:00", title="A"))
        b = plan(dict(action="remind", at="2030-01-01T04:30Z", title="A"))
        self.assertEqual(a, b)


class Tools(unittest.IsolatedAsyncioTestCase):
    async def test_result_unit_only_labels_a_local_calculation(self):
        desk = Desk(Path.cwd(), None)
        op = dict(action="calculate", expression="3600/60")
        task = plan(dict(op, unit="分钟"), prompt="三千六百秒是多少分钟")
        result = await desk.execute(task)
        self.assertEqual(result["text"], "60分钟")
        self.assertEqual(result["detail"], op["expression"])
        for unit in ("小时", "完成", "分钟已发送"):
            task = plan(dict(op, unit=unit), prompt="完成换算，用分钟")
            self.assertNotIn("unit", task)
        for extra in (dict(unit=[]), dict(unit="分钟", text="完成"), dict(unit="秒", mode="实用")):
            with self.assertRaises(ValueError):
                plan(dict(op, **extra))
        with self.assertRaises(ValueError):
            plan(dict(op, unit="秒"), passive=True)

    async def test_tradeoff_second_pass_is_text_only(self):
        import skills80
        calls = []
        first = dict(action="reply", mode="权衡", reply="初稿。")
        second = dict(basis="只剩三分钟", advice="别绕路了。")

        async def run(a, b):
            calls.clear()
            answers = iter((a, b))

            def post(url, **kw):
                calls.append(kw["json"]["messages"])
                return Response(dict(choices=[choice(next(answers))]))

            with patch("aiohttp.ClientSession.post", side_effect=post):
                async with aiohttp.ClientSession() as client:
                    return await skills80.reason(client, "dummy", [
                        dict(role="user", content="我只有十分钟。"),
                        dict(role="assistant", content="路上要多久？"),
                        dict(role="user", content="七分钟，绕路行吗？")
                    ], False, None, None, voice=True)

        reply = await run(first, second)
        self.assertEqual(reply.reply, "只剩三分钟。别绕路了。")
        self.assertEqual(len(calls), 2)
        self.assertNotIn("初稿", str(calls[-1]))
        self.assertIn("十分钟", str(calls[-1]))
        self.assertNotIn("draft", calls[-1][0]["content"])
        for invalid in (dict(action="draft", body="非法"), dict(second, action="end"), {}, dict(second, basis=[])):
            fallback = await run(first, invalid)
            self.assertEqual(fallback.reply, first["reply"])
            self.assertEqual(len(calls), 2)
        for simple in (dict(first, mode="简答"), dict(first, mode="脱险"), dict(first, screen="表格")):
            self.assertEqual((await run(simple, second)).reply, first["reply"])
            self.assertEqual(len(calls), 1)

    async def test_local_allowlist(self):
        desk = Desk(Path.cwd(), None)
        self.assertIn("12.5", (await desk.execute(plan(dict(action="calculate", expression="(3+22)/2"))))["text"])
        self.assertIn("GiB", (await desk.execute(plan(dict(action="storage"))))["text"])
        with self.assertRaises(ValueError):
            await desk.execute(plan(dict(action="calculate", expression="foo.bar()")))
        self.assertNotIn("ticket", await desk.execute(plan(dict(action="draft", body="new"))))


class Response:
    def __init__(self, obj):
        self.obj = obj

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        pass

    async def json(self):
        return self.obj

    def raise_for_status(self):
        pass


@unittest.skipUnless(sys.platform == "win32", "Private Windows storage")
class EndToEnd(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name)
        init(self.path, "192.168.10.20")
        self.meter = Mock()
        self.lab = Lab(self.path, key="dummy", memory=MemoryStore(self.path), meter=self.meter)
        self.lab.network = ipaddress.ip_network("127.0.0.0/8")
        self.server = await asyncio.start_server(self.lab.accept, "127.0.0.1", 0, ssl=self.lab.context())
        self.ctx = ssl.create_default_context(cafile=str(self.path / "server.pem"))
        self.port = self.server.sockets[0].getsockname()[1]

    async def asyncTearDown(self):
        self.server.close()
        await self.server.wait_closed()
        for _ in range(100):
            if not self.lab.busy and not self.lab.text_busy:
                break
            await asyncio.sleep(.02)
        self.assertEqual(self.lab.cloud_sessions, 0)
        self.tmp.cleanup()

    async def open(self, mode):
        r, w = await asyncio.open_connection("127.0.0.1", self.port, ssl=self.ctx, server_hostname=self.lab.host)
        w.write(f"{self.lab.pin} {mode}\n".encode())
        return r, w, (await asyncio.wait_for(r.readline(), 4)).decode().strip()

    async def request(self, mode, data):
        r, w, ack = await self.open(mode)
        self.assertEqual(ack, "READY "+mode)
        w.write((json.dumps(data)+"\n").encode())
        result = await asyncio.wait_for(r.readline(), 5)
        w.close()
        await w.wait_closed()
        return result.decode().strip()

    async def test_approval_expiry_redaction_and_retry(self):
        body = "synthetic-unique-copy"
        data = dict(choices=[choice(dict(action="draft", body=body))],
                    usage=dict(prompt_tokens=31, completion_tokens=14))
        with patch("aiohttp.ClientSession.post", return_value=Response(data)):
            preview = json.loads(await self.request("text/1", {"text": "合成委托"}))
        self.assertEqual(self.meter.call_args_list[1].args, ("flash", (0, 31, 14)))
        self.assertEqual(self.lab.totals["input"], 31)
        self.assertEqual(self.lab.totals["output"], 14)
        folder = self.lab.desk.folder
        self.assertFalse(folder.exists())
        self.assertEqual(await self.request("confirm/1", {"ticket": "0"*48}), "EXPIRED")
        req = {"ticket": preview["ticket"]}
        with patch("skills80.protect", side_effect=OSError("full")):
            self.assertEqual(await self.request("confirm/1", req), "UNCERTAIN")
        self.assertEqual(await self.request("confirm/1", req), "SAVED")
        self.assertEqual(await self.request("confirm/1", req), "SAVED")
        files = list(folder.iterdir())
        self.assertEqual(len(files), 1)
        self.assertEqual(unprotect(files[0].read_bytes()).decode(), body)
        self.assertNotIn(body.encode(), files[0].read_bytes())
        self.lab.desk.pending[preview["ticket"]] = (time.monotonic()-1, body)
        self.assertEqual(await self.request("confirm/1", req), "EXPIRED")
        log = (self.path/"events.log").read_text(encoding="utf8")
        self.assertFalse(any(t in log for t in (body, preview["ticket"], "合成委托")))
        self.assertFalse(self.lab.busy)

    async def test_no_key_and_malformed_input(self):
        self.lab.key = None
        _, w, ack = await self.open("text/1")
        self.assertEqual(ack, "NO_KEY")
        w.close()
        await w.wait_closed()
        self.lab.key = "dummy"
        self.assertEqual(await self.request("text/1", {"text": "test", "action": "storage"}), "UNCONFIRMED")
        self.meter.assert_not_called()

    async def voice(self, mode, text, action, expected):
        calls = []

        def post(url, **kw):
            if "json" in kw:
                calls.append(kw["json"]["messages"])
                return Response(dict(choices=[choice(action)], usage=dict(prompt_tokens=10, completion_tokens=5)))
            return Response(dict(text=text, duration_ms=1000))

        with patch("aiohttp.ClientSession.post", side_effect=post):
            r, w, ack = await self.open(mode)
            self.assertEqual(ack, "OK cloud")
            try:
                for seq in range(1, 11):
                    body = struct.pack("<h", 4100)*1600 if seq<3 else bytes(FRAME)
                    w.write(struct.pack(">I", seq)+body)
                events = []
                while True:
                    msg = json.loads(await asyncio.wait_for(r.readline(), 4))
                    events.append(msg)
                    if "assistant" in msg or not expected and msg.get("text", "").startswith("转写"):
                        break
                await asyncio.sleep(.08)
                if expected:
                    self.assertEqual(events[-1]["assistant"]["action"], expected)
                    self.assertEqual(len(calls), 1)
                    self.assertFalse(any("answer" in msg for msg in events))
                else:
                    self.assertFalse(calls)
                return events
            finally:
                w.close()
                await w.wait_closed()

    async def test_personal_text_and_voice(self):
        from personal import Library, seed
        from knowledge import Knowledge
        from secretary import Secretary
        seed(self.path)
        self.lab.secretary = Secretary(Knowledge(Library(self.path)))
        plan = dict(action="personal", op="contact", terms=["昵称"])
        events = await self.voice("assist/1", "马斯克，我女朋友的微信号是什么", plan, "result")
        self.assertIn("summer_demo_80", events[-1]["assistant"]["text"])
        self.assertTrue(events[-1]["assistant"]["private"])
        with patch("aiohttp.ClientSession.post", return_value=Response(dict(
                choices=[choice(dict(action="personal", op="export", terms=[]))]))) as posted:
            proposal = json.loads(await self.request("text/1", {"text": "导出林知夏的微信消息"}))
            self.assertNotIn("雾蓝色", str(posted.call_args))
            self.assertNotIn("summer_demo_80", str(posted.call_args))
        self.assertEqual(proposal["action"], "draft")
        self.assertTrue(proposal["private"])
        self.assertFalse(self.lab.desk.folder.exists())
        self.assertEqual(await self.request("confirm/1", {"ticket": proposal["ticket"]}), "SAVED")
        self.assertNotIn("summer_demo_80", (self.path/"events.log").read_text(encoding="utf8"))

    async def test_spoken_unit_reaches_handset(self):
        task = dict(action="calculate", expression="1250/1000", unit="米")
        msgs = await self.voice("assist/1", "马斯克，一千二百五十毫米换算成米是多少", task, "result")
        self.assertEqual(msgs[-1]["assistant"]["text"], "1.25米")

    async def test_wake_to_computer(self):
        msgs = await self.voice("assist/1", "马斯克，帮我算一下", dict(action="calculate", expression="321/3"), "result")
        self.assertIn("107", msgs[-1]["assistant"]["text"])
        event = next(m for m in msgs if m.get("voice_stage") == "thinking")
        self.assertIn("帮我算一下", event["transcript"])
        self.assertNotIn("帮我算一下", (self.path / "events.log").read_text(encoding="utf8"))
        self.assertEqual(self.lab.metrics["lost"], 0)

    async def test_explicit_recall(self):
        await self.voice("assist/1", "马斯克，查询一件事", dict(action="recall", terms=["示例"]), "recall")

    async def test_passive_opt_in(self):
        msgs = await self.voice("assist-auto/1", "这是一段合成转写", dict(action="remember", tags=["资料"]), "remember")
        self.assertTrue(msgs[-1]["assistant"]["ambient"])

    async def test_default_no_passive_extraction(self):
        events = await self.voice("assist/1", "没有唤醒的片段", {}, None)
        self.assertNotIn("没有唤醒的片段", str(events))

    async def test_connect_failure_after_wake(self):
        import aiohttp
        failure = aiohttp.ClientConnectorError(None, OSError(10060, "synthetic"))
        data = Response(dict(text="马斯克，合成提问", duration_ms=900))
        with patch("aiohttp.ClientSession.post", side_effect=[data, failure, failure]) as post:
            reader, writer, _ = await self.open("assist/1")
            try:
                for seq in range(1, 11):
                    body = struct.pack("<h", 4100)*1600 if seq<3 else bytes(FRAME)
                    writer.write(struct.pack(">I", seq)+body)
                while True:
                    msg = json.loads(await asyncio.wait_for(reader.readline(), 5))
                    if msg.get("voice_stage") == "error":
                        break
                self.assertIn("网络", msg["text"])
                self.assertEqual(msg["answer"], msg["text"])
                self.assertEqual(post.call_count, 3)
                self.assertEqual(self.lab.metrics["replies"], 0)
                self.assertTrue(self.lab.metrics["voice_error"])
            finally:
                writer.close()
                await writer.wait_closed()
