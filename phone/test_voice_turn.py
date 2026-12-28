"""Synthetic conversation, per-owner encrypted preference and transient phone context."""
import asyncio
import datetime as dt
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
        self.assertEqual((await self.ask(turns(text), "talk", words)).action, "ignore")
        first = await self.ask(turns(text), "talk", words, addressed=True)
        self.assertEqual(first.reply, words)
        later = turns(text, words, "那我以后怎么跟他说啊？")
        second = await self.ask(later, "talk", "先跟大家约好，临时加的部分谁需要谁参加。")
        self.assertEqual(second.action, "reply")
        self.assertEqual((await self.ask(later, "talk", words, speaker="different")).action, "ignore")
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
        import json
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
