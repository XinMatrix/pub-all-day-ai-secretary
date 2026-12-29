"""Synthetic conversation, per-owner encrypted preference and transient phone context."""
import asyncio
import datetime as dt
import json
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import proactive
import voice_turn as v
from bridge import deepseek
from conversation import Decision, direct_reply
from test_skills80 import Response

NOW = dt.datetime(2030, 1, 1, 16, 8)
USER = "a"*24


def turns(*text):
    return [dict(role="assistant" if i%2 else "user", content=s) for i, s in enumerate(text)]


class VoiceContext(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        self.path = v.preference(self.root, USER)

    async def ask(self, messages, kind, question="", addressed=False, speaker="self", **kwargs):
        return await v.route(messages, addressed, speaker, self.path,
                             AsyncMock(return_value=(kind, question)), lambda: True, NOW, **kwargs)

    async def test_clock_changes_survive_a_session_but_do_not_cross_owners(self):
        first = await self.ask(turns("几点了"), "clock", addressed=True)
        self.assertEqual(first.reply, "下午四点零八分。")
        pref = await self.ask(turns("几点了", first.reply, "以后只说小时"), "hour", speaker="")
        self.assertEqual(pref.reply, "好，以后只说几点。")
        self.assertNotIn(b'"format"', self.path.read_bytes())
        self.path = v.preference(self.root, USER)
        for prompt, kind, want in (("几点了", "clock", "下午四点。"),
                                   ("这次呢，精确到分钟", "exact", first.reply),
                                   ("现在几点几分", "clock", first.reply),
                                   ("几点了", "clock", "下午四点。")):
            self.assertEqual((await self.ask(turns(prompt), kind)).reply, want)
        self.path = v.preference(self.root, "b"*24)
        self.assertEqual((await self.ask(turns("几点了"), "clock")).reply, first.reply)
        self.path = v.preference(self.root, USER)
        await self.ask(turns("以后说到分钟"), "minute", addressed=True)
        self.assertEqual((await self.ask(turns("几点了"), "clock")).reply, first.reply)
        self.assertEqual(direct_reply("现在几点", NOW.replace(minute=0)).reply, "下午四点整。")

    async def test_unknown_and_guest_cannot_save_or_end(self):
        d = await self.ask(turns("以后只说小时"), "hour", speaker="unknown")
        self.assertEqual(d.action, "ignore")
        for text in ("退下吧", "几点了", "以后说到分钟", "出门"):
            d = await self.ask(turns(text), "minute", speaker="different", addressed=True)
            self.assertEqual(d.action, "ignore")
        self.assertFalse(self.path.exists())

    async def test_quoted_exit_and_followup(self):
        self.assertEqual((await self.ask(turns("退下吧"), "quote", background="我复述一下")).action, "ignore")
        self.assertEqual((await self.ask(turns("退下吧"), "request")).action, "end")
        self.assertEqual((await self.ask(turns("出门"), "clarify", "去哪里？")).action, "ignore")
        d = await self.ask(turns("算路程", "按出门还是到达时间？", "出门"), "clarify", "准备几点走？")
        self.assertEqual(d.reply, "准备几点走？")
        d = await self.ask(turns("出门"), "clarify", "已经安排好了。", addressed=True)
        self.assertEqual(d.action, "ignore")

    async def test_reflection_never_becomes_an_action(self):
        text = "我想跟你聊聊，当时想说以后不要算我的份了。"
        words = "临时加价，你没准备好开口也正常。"
        chat = AsyncMock(return_value=Decision("reply", words, text))
        self.assertEqual((await self.ask(turns(text), "talk", discussion=chat)).action, "ignore")
        chat.assert_not_awaited()
        first = await self.ask(turns(text), "talk", "分流草稿", addressed=True, discussion=chat)
        self.assertEqual(first.reply, words)
        chat.assert_awaited_once_with(dict(chat=True, depth="直接", length="自然"))
        later = turns(text, words, "那我以后怎么跟他说啊？")
        chat.return_value = Decision("reply", "我先走了，你们慢慢吃。", later[-1]["content"])
        second = await self.ask(later, "talk", discussion=chat)
        self.assertEqual(second.action, "reply")
        self.assertEqual((await self.ask(later, "talk", speaker="different", discussion=chat)).action, "ignore")
        self.assertEqual(chat.await_count, 2)
        self.assertFalse(self.path.exists())

    def test_conversation_window_keeps_repair_and_unfinished_turn_separate(self):
        messages = turns("她负责接待。", "谁呀？", "说反了，她做设计。", "那接待呢？", "接待是")
        messages.append(dict(role="user", content="她同事。"))
        window = v.dialogue_window(messages)
        self.assertEqual(window["更早对话"], [{"用户":"她负责接待。", "秘书":"谁呀？"}])
        self.assertEqual(window["紧接上轮"]["用户"], "说反了，她做设计。")
        self.assertEqual(window["未完半句"], "接待是")
        self.assertNotIn("她同事", str(window))
        self.assertEqual(v.dialogue_window(turns("你好")), {})

    async def test_conversation_uses_original_roles_without_routing_metadata(self):
        messages = turns("有个好玩的事", "后来呢？", "没想到是他。")
        obj = dict(recipient="assistant", scope="direct", kind="talk", say="分流草稿")
        self.assertEqual(await self.classify_fixture(messages, obj, background="旁边的声音"), ("talk", ""))
        response = dict(choices=[dict(finish_reason="stop", message=dict(content="他啊？"))])
        with patch("voice_turn.cloud_link.post", return_value=Response(response)) as send:
            result = await self.ask(messages, "talk", discussion=lambda plan: v.discuss(None, "fixture", messages, plan))
        payload = send.call_args.args[-1]()["json"]
        self.assertEqual(payload["messages"][1:], messages)
        self.assertNotIn("tools", payload)
        self.assertEqual(payload["thinking"]["type"], "disabled")
        self.assertEqual((result.reply, result.mode), ("他啊？", "聊天"))

    async def test_chat_correction_can_think_without_permissions_or_longer_reply(self):
        messages = turns("是她帮他", "哪位？", "我讲反了，他帮她。")
        obj = dict(recipient="assistant", scope="direct", kind="talk_check", say="")
        self.assertEqual(await self.classify_fixture(messages, obj), ("talk_check", ""))
        for field in (dict(recipient="other"), dict(scope="quoted")):
            self.assertEqual(await self.classify_fixture(messages, dict(obj, **field)), ("unknown", ""))
        result = dict(choices=[dict(finish_reason="stop", message=dict(content="他啊？", reasoning_content="内部"))])
        with patch("voice_turn.cloud_link.post", return_value=Response(result)) as send:
            d = await self.ask(messages, "talk_check", discussion=lambda p: v.discuss(None, "fixture", messages, p))
        payload = send.call_args.args[-1]()["json"]
        self.assertNotIn("tools", payload)
        self.assertEqual(payload["thinking"]["type"], "enabled")
        self.assertEqual((d.reply, d.mode, d.depth, d.length), ("他啊？", "聊天", "复核", "自然"))

    async def test_conversation_cannot_start_work_or_outlive_interruption(self):
        messages = turns("刚才那个呢？")
        prompt = messages[-1]["content"]
        async def interrupted(_):
            nonlocal current
            current = False
            return Decision("reply", "晚到的话", prompt)
        current = True
        d = await v.route(messages, True, "self", self.path, AsyncMock(return_value=("talk", "")),
                          lambda: current, discussion=interrupted)
        self.assertEqual(d.action, "ignore")
        for value in (Decision("request", "", prompt), Decision("reply", "旧回答", "别的问题")):
            d = await self.ask(messages, "talk", addressed=True, discussion=AsyncMock(return_value=value))
            self.assertEqual(d.action, "ignore")

    async def test_overview_counts_items_without_repeating_question(self):
        packet = dict(recipient="assistant", scope="direct", kind="overview", say="草稿",
                      subject="一般有#个环节", items=["设计", "制作", "验收"], offer="none")
        messages = turns("怎么分工？")
        self.assertEqual(await self.classify_fixture(messages, packet),
                         ("overview_none", "一般有三个环节，设计、制作和验收。"))
        for bad in ("#个#组", "不对。另一句有#个"):
            self.assertEqual((await self.classify_fixture(messages, dict(packet, subject=bad)))[0], "unknown")

    async def classify_fixture(self, messages, obj, **kwargs):
        result = dict(choices=[dict(finish_reason="stop", message=dict(content=json.dumps(obj)))])
        with patch("voice_turn.cloud_link.post", return_value=Response(result)):
            return await v.classify(None, "fixture", messages, True, "self", {}, **kwargs)

    async def test_discussion_depth_independent_of_spoken_length(self):
        messages = turns("来看看这个方案", "你在意什么？", "先判断值不值得")
        for depth in ("复核", "直接"):
            for length in ("一句", "自然", "展开"):
                obj = dict(recipient="assistant", scope="direct", kind="discuss",
                           depth=depth, length=length, say="不应被复用的初稿")
                kind, plan = await self.classify_fixture(messages, obj)
                self.assertEqual((kind, plan), ("discuss", dict(depth=depth, length=length)))
                answer = "先别急。" if length != "展开" else "这是一段解释。" * 26
                response = dict(choices=[dict(finish_reason="stop", message=dict(content=answer, reasoning_content="内部字段"))])
                with patch("voice_turn.cloud_link.post", return_value=Response(response)) as send:
                    d = await v.discuss(None, "fixture", messages, plan)
                payload = send.call_args.args[-1]()["json"]
                self.assertEqual(payload["thinking"]["type"], "enabled" if depth == "复核" else "disabled")
                self.assertEqual((d.reply, d.depth, d.length), (answer, depth, length))
                self.assertNotIn("初稿", str(payload))
                self.assertNotIn("tools", payload)
                history = payload["messages"][1:]
                self.assertEqual(history, messages)

    async def test_mixed_request_falls_back_to_read_only_discussion(self):
        messages = turns("你觉得呢？")
        obj = dict(recipient="assistant", scope="direct", kind="request", say="已经完成了")
        kind, plan = await self.classify_fixture(messages, obj)
        self.assertEqual(kind, "discuss")
        self.assertNotIn("已经", str(plan))
        for change in (dict(scope="quoted"), dict(recipient="other")):
            self.assertEqual((await self.classify_fixture(messages, dict(obj, **change)))[0], "unknown")
        callback = AsyncMock(return_value=Decision("reply", "我会等等。", messages[-1]["content"]))
        for opts in (dict(addressed=True, speaker="different"), dict(addressed=False)):
            self.assertEqual((await self.ask(messages, kind, plan, discussion=callback, **opts)).action, "ignore")
        callback.assert_not_awaited()
        stale = await v.route(messages, True, "self", self.path, AsyncMock(return_value=(kind, plan)),
                              Mock(side_effect=[True, True, False]), discussion=callback)
        self.assertEqual(stale.action, "ignore")
        self.assertEqual((await self.ask(messages, kind, plan, addressed=True, discussion=callback)).reply, "我会等等。")

    async def test_discussion_cannot_emit_actions_or_incomplete_drafts(self):
        for raw, finish in [('{"action":"end","reply":"x"}', "stop"), ('{"reply":"x","task":{}}', "stop"),
                            ('{"reply":"bad","reply":"ok"}', "stop"), ('{"reply":"x"}', "length")]:
            response = dict(choices=[dict(finish_reason=finish, message=dict(content=raw))])
            with patch("voice_turn.cloud_link.post", return_value=Response(response)), self.assertRaises(ValueError):
                await v.discuss(None, "fixture", turns("怎么看"), dict(depth="直接", length="自然"))

    async def test_style_is_explicit_encrypted_and_per_owner(self):
        text = "以后讨论先说结论。"
        obj = dict(recipient="assistant", scope="direct", kind="style", say="", quote=text, preference="直说")
        for bad in (dict(quote="先说结论"), dict(preference="自定义指令"), dict(scope="quoted"), dict(extra=1)):
            self.assertEqual((await self.classify_fixture(turns(text), dict(obj, **bad)))[0], "unknown")
        self.assertEqual((await self.classify_fixture(turns(text), obj, background="转述"))[0], "unknown")
        kind, value = await self.classify_fixture(turns(text), obj)
        for opt in (dict(speaker=""), dict(background="转述")):
            self.assertEqual((await self.ask(turns(text), kind, value, addressed=True, **opt)).action, "ignore")
        self.assertFalse(self.path.with_name("voice-style.d80").exists())
        await self.ask(turns(text), kind, value, addressed=True)
        self.assertNotIn(b"preference", self.path.with_name("voice-style.d80").read_bytes())
        self.assertEqual(await v.preferred_style(v.preference(self.root, USER), "self"), v.STYLES[value])
        self.assertEqual(await v.preferred_style(v.preference(self.root, "b"*24), "self"), "")
        self.assertEqual(await v.preferred_style(self.path, ""), "")
        self.assertFalse(self.path.exists())

    async def test_stale_and_failure_cannot_change_prefs(self):
        for think, valid in [(AsyncMock(return_value=("hour", "")), Mock(side_effect=[True, False])),
                             (AsyncMock(side_effect=TimeoutError), lambda: True)]:
            d = await v.route(turns("以后只报小时"), False, "self", self.path, think, valid)
            self.assertEqual(d.action, "ignore")
        self.assertFalse(self.path.exists())

    async def test_gate_precedes_even_local_and_diary_actions(self):
        for text in ("现在几点", "退下吧", "帮我查今天的日记", "提醒我带伞"):
            client, emit, daily, assistant = Mock(), AsyncMock(), AsyncMock(), AsyncMock()
            client.post.return_value = Response({"text": text})
            with patch("cloud_link.local_proxy", return_value=None):
                d = await deepseek(client, "fixture", bytes(3200), emit, daily=daily, assistant=assistant,
                                   prepare=turns, route=AsyncMock(return_value=Decision("ignore", "", text)))
            self.assertEqual(d.action, "ignore")
            daily.assert_not_awaited()
            assistant.assert_not_awaited()
            emit.assert_awaited_once_with("转写 · "+text)

    async def test_same_turn_snapshot_and_replacement(self):
        snapshot = v.Snapshot()
        token = snapshot.start(USER)
        loop = asyncio.get_running_loop()
        loop.call_soon(snapshot.accept, USER, dict(token=token, battery=7))
        self.assertEqual(await snapshot.for_turn(USER), {"电量百分比":7})
        snapshot.start(USER)
        loop.call_soon(snapshot.start, USER)
        self.assertEqual(await snapshot.for_turn(USER), {})

    def test_wake_expiry_and_minimization(self):
        snapshot = v.Snapshot()
        with patch("voice_turn.time.monotonic", return_value=1) as tick:
            token = snapshot.start(USER)
            req = dict(token=token, age_ms=58000, battery=7, charging=False, place="家附近",
                       latitude=20, longitude=30, name="合成路")
            self.assertFalse(snapshot.accept("b"*24, req))
            self.assertTrue(snapshot.accept(USER, req))
            self.assertEqual(snapshot.get(USER), {"位置线索":"家附近", "电量百分比":7, "充电中":False})
            self.assertEqual(snapshot.get("b"*24), {})
            tick.return_value = 3
            self.assertNotIn("位置线索", snapshot.get(USER))
            tick.return_value = 32
            self.assertEqual(snapshot.get(USER), {})
            self.assertFalse(snapshot.accept(USER, req))
            new = snapshot.start(USER)
            self.assertFalse(snapshot.accept(USER, req))
            self.assertTrue(snapshot.accept(USER, dict(req, token=new, battery=True, place="合成路")))
            self.assertEqual(snapshot.get(USER), {"充电中":False})

    async def test_pause_keeps_listening_without_creating_a_followup(self):
        follow = AsyncMock()
        reply = await self.ask(turns("帮我挑个时间", "周几合适？", "先等等，我还没确定"),
                               "pause", follow=follow)
        self.assertEqual((reply.action, reply.reply), ("pause", ""))
        follow.assert_not_awaited()

    async def test_hearing_repair_cannot_call_tools_or_replace_source(self):
        raw = "写作时如何安排段洛？"
        edited = "写作时如何安排段落？"
        messages = turns(raw)
        output = dict(recipient="assistant", scope="direct", kind="repair", say="先按意思分段。", heard=edited)

        async def classify():
            result = dict(choices=[dict(finish_reason="stop", message=dict(content=json.dumps(output)))])
            with patch("voice_turn.cloud_link.post", return_value=Response(result)):
                return await v.classify(None, "fixture", messages, True, "self", {})

        async def route(*args):
            return await v.route(messages, True, "self", self.path, classify, lambda: True)

        assistant, daily = AsyncMock(), AsyncMock()
        with patch("bridge.cloud_link.post", return_value=Response(dict(text=raw))):
            answer = await deepseek(None, "fixture", b"", AsyncMock(), prepare=lambda _: messages,
                                    daily=daily, assistant=assistant, route=route)
        self.assertEqual((raw, raw), (answer.prompt, messages[0]["content"]))
        if v.lazy_pinyin:
            self.assertEqual((edited, output["say"]), (answer.display, answer.reply))
        else:
            self.assertTrue(answer.reply.endswith("？"))
        assistant.assert_not_awaited()
        daily.assert_not_awaited()
        for before, after in [("给他发30元", "给他发300元"), ("不要登记", "需要登记"),
                              ("“写作时如何安排段洛？”", "“写作时如何安排段落？”"),
                              ("哪个时间出发合适？", "哪个时间吃饭合适？")]:
            self.assertFalse(v.hearing(before, after))
        output["heard"] = "把会议改到六点"
        self.assertEqual((await classify())[0], "clarify")
        output["scope"] = "quoted"
        self.assertEqual((await classify())[0], "unknown")

    async def test_spoken_task_through_stream_and_paired_planner(self):
        import json, os, struct, time, bridge
        from agent import Agent
        from knowledge import Knowledge
        from personal import Library
        from research import owner_id
        from pathlib import Path

        from identity import init
        root = Path(self.root)
        init(root, "192.168.10.20")
        lab = bridge.Lab(root, "synthetic")
        lab.phone = SimpleNamespace(file=root / "owner")
        lab.phone.file.write_bytes(b"synthetic")
        lab.agent = Agent(Knowledge(Library(root/"local")))
        lab.metrics = dict(frames=0, segments=0, lost=0, db=-96, gap_ms=0, replies=0, saved=0, asr_ms=0)
        drafts = Mock(run=AsyncMock(), identify=AsyncMock(return_value="self"),
                      review=Mock(return_value=("self", [])))
        due = (dt.datetime.now()+dt.timedelta(days=1)).replace(hour=15, minute=0).isoformat(timespec="minutes")
        requests = [("马斯克，在电脑待办里加上明天下午三点取快递", dict(op="add",title="取快递",at=due)),
                    ("确认添加这条待办", dict(op="confirm"))]
        replies, queue = [], []
        for text, command in requests:
            answer = dict(kind="pc_task",recipient="assistant",scope="direct",say="",task=command)
            queue.extend([Response(dict(text=text)),
                          Response(dict(choices=[dict(finish_reason="stop",message=dict(content=json.dumps(answer)))]))])
        event = asyncio.Event()

        class Reader:
            seq = 0
            async def readexactly(self, size):
                if self.seq and self.seq%10 == 0:
                    await asyncio.wait_for(event.wait(), 3)
                    event.clear()
                    if self.seq == 20:
                        raise asyncio.IncompleteReadError(b"", size)
                self.seq += 1
                pcm = struct.pack("<h", 3000)*1600 if (self.seq-1)%10 < 2 else bytes(bridge.FRAME)
                return struct.pack(">I", self.seq)+pcm

        class Writer:
            def write(self, data):
                packet = json.loads(data)
                if packet.get("answer"):
                    replies.append(packet["answer"])
                    event.set()
            async def drain(self):
                pass

        with patch.dict(os.environ, SECRETARY_LIVE_MODELS="fixture"), patch(
                "bridge.speaker_live.Drafts", return_value=drafts), patch("bridge.cloud_link.post", side_effect=queue):
            with self.assertRaises(asyncio.IncompleteReadError):
                await lab.stream(Reader(), Writer(), True, time.monotonic(), barge=True, multi=True,
                                 assistant_mode=b"assist/2")
        self.assertIn("确认吗", replies[0])
        self.assertIn("已记到", replies[1])
        row, = lab.agent.plan.load()["added"]
        self.assertEqual((row["owner"],row["text"],row["at"][:16]), (owner_id(lab.phone),"取快递",due))

    async def test_pc_task_requires_owner_and_current_turn(self):
        run = AsyncMock(side_effect=OSError())
        for speaker in ("different","unknown","short",""):
            await self.ask(turns("确认一下"), "pc_task", {"op":"confirm"}, addressed=True, speaker=speaker, pc_task=run)
        run.assert_not_awaited()
        reply = await self.ask(turns("确认一下"), "pc_task", {"op":"confirm"}, addressed=True, pc_task=run)
        self.assertIn("没能核对",reply.reply)

    def test_context_does_not_invent_endurance_or_location(self):
        self.assertEqual(v.status_reply("power", {"电量百分比":92}), "手机还有92%的电。")
        self.assertIn("充电宝", v.status_reply("charge", {"电量百分比":7}))
        self.assertIn("看不到", v.status_reply("charge", {}))
        self.assertIn("看不到", v.status_reply("place", {"位置线索":"移动中"}))
        self.assertEqual(v.status_reply("place", {"位置线索":"家附近"}), "看起来你在家附近。")

    def test_research_yields_to_active_voice_and_updates(self):
        lab = SimpleNamespace(busy=True, text_busy=False, updating=False, recovering=False)
        self.assertTrue(proactive.unavailable(lab))
        lab.listening_idle = True
        self.assertFalse(proactive.unavailable(lab))
        lab.updating = True
        self.assertTrue(proactive.unavailable(lab))
