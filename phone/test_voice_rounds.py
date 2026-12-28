"""Synthetic speech transcripts, never a real account, recording, or hardware action."""
import datetime as dt
import json
import unittest
from unittest.mock import Mock, AsyncMock, patch
from conversation import Conversation, Decision, direct_reply
from bridge import deepseek
from test_skills80 import Response, choice
import skills80


class VoiceRounds(unittest.IsolatedAsyncioTestCase):
    def test_clock(self):
        for hour, expected in [(0,"凌晨十二点零八分"), (9,"上午九点零八分"), (12,"中午十二点零八分"),
                               (14,"下午两点零八分"), (23,"晚上十一点零八分")]:
            now = dt.datetime(2026, 12, 24, hour, 8)
            self.assertEqual(direct_reply("现在几点了？", now).reply, expected+"。")
        for text in ("提醒我现在几点了", "纽约现在几点了", "今天几点开会", "几点了是什么意思"):
            self.assertIsNone(direct_reply(text))

    def test_end_only_as_whole_command(self):
        for text in ("退下", "退下吧。", "结束！", "结束这轮对话", "请退出聊天吧", "先到这里"):
            self.assertEqual(direct_reply(text).action, "end")
        for text in ("不要结束", "结束了吗", "‘退下吧’", "结束后提醒我", "结束这轮对话是什么意思", "结束？"):
            self.assertIsNone(direct_reply(text))

    def test_wait_does_not_leak_across_wakes_or_timeout(self):
        c = Conversation()
        c.activate(1)
        c.apply(Decision("wait", "", "半句"), 2)
        self.assertFalse(c.history)
        self.assertEqual(c.plan("马斯克，新话题", c.ticket(3), 3), [dict(role="user", content="新话题")])
        c.apply(Decision("wait", "", "半句"), 5)
        self.assertTrue(c.tick(21))
        self.assertFalse(c.unfinished)
        self.assertFalse(c.plan("后半句", None, 22))

    async def ask(self, chat, text, choices):
        client = Mock()
        client.post.side_effect = [Response({"text":text})] + [Response({"choices":[c]}) for c in choices]
        emit = AsyncMock()
        async def assistant(client, messages, text):
            if not messages:
                return
            return await skills80.reason(client, "fake", messages, False, None, None, voice=True)
        with patch("cloud_link.local_proxy", return_value=None):
            result = await deepseek(client, "fake", bytes(3200), emit, assistant=assistant,
                                    prepare=lambda t: chat.plan(t, chat.ticket(3), 3))
        if result:
            chat.apply(result, 4)
        return result, client, emit

    async def test_wake_is_an_address_not_a_subject(self):
        from bridge import dialogue
        chat = Conversation()
        for raw in ("马斯克", "马斯克，马斯克！", "马斯克马斯克", "马斯克啊。"):
            with self.subTest(raw=raw):
                result, client, emit = await self.ask(chat, raw, [])
                self.assertIsNone(result)
                self.assertTrue(chat.active)
                self.assertFalse(chat.history)
                self.assertEqual(client.post.call_count, 1)
                emit.assert_awaited_once_with("转写 · " + raw)
                self.assertEqual(dialogue(raw, ("之前的问题", "之前的回答")), [])
        result, client, _ = await self.ask(chat, "现在几点", [])
        self.assertEqual(result.action, "reply")
        self.assertEqual(client.post.call_count, 1)

    def test_detector_confirmed_call_and_missing_asr_prefix(self):
        chat = Conversation()
        chat.activate(1)
        ticket = chat.ticket(2)
        self.assertFalse(chat.plan("马斯克，马斯克！", ticket, 2, confirmed=True))
        self.assertEqual(chat.plan("我刚才说了什么", ticket, 3, confirmed=True)[-1]["content"],
                         "我刚才说了什么")
        self.assertEqual(chat.plan("马斯克，那他呢", ticket, 4, confirmed=True)[-1]["content"], "那他呢")
        chat.close()
        self.assertFalse(chat.plan("马斯克，继续", ticket, 5, confirmed=True))

    async def test_voice_address_instruction_on_normal_and_retry(self):
        blank = {"finish_reason": "stop", "message": {"content": ""}}
        chat = Conversation()
        result, client, _ = await self.ask(chat, "马斯克，马斯克，介绍一下西湖", [
            blank, choice(dict(action="reply", reply="西湖在杭州。"))])
        self.assertEqual(result.reply, "西湖在杭州。")
        for call in client.post.call_args_list[1:]:
            messages = call.kwargs["json"]["messages"]
            self.assertIn("「马斯克」是唤醒词", messages[0]["content"])
            self.assertEqual(messages[-1]["content"], "介绍一下西湖")
        self.assertEqual(list(chat.history), [("介绍一下西湖", "西湖在杭州。")])

    def test_preserve_explicit_person_reference_and_quotes(self):
        from bridge import dialogue
        chat = Conversation()
        for text in ("请介绍埃隆·马斯克", "我说的马斯克是唤醒词", "解释一下「马斯克」这个称呼"):
            self.assertEqual(chat.plan("马斯克，" + text, None, 1)[-1]["content"], text)
            self.assertEqual(dialogue("马斯克，" + text)[-1]["content"], text)
        self.assertEqual(chat.plan("他提到了马斯克", chat.ticket(2), 2)[-1]["content"], "他提到了马斯克")
        self.assertFalse(Conversation().plan("他说马斯克", None, 1))

    async def test_spoken_history_is_json_on_both_attempts_only_on_wire(self):
        chat = Conversation()
        clock, _, _ = await self.ask(chat, "马斯克，现在几点？", [])
        blank = {"finish_reason": "stop", "message": {"content": "   "}}
        answer = '{"action":"storage"}'
        result, client, _ = await self.ask(chat, "举一个例子", [
            blank, choice(dict(action="reply", reply=answer))])
        self.assertEqual(result.reply, answer)
        self.assertEqual(client.post.call_count, 3)
        for call in client.post.call_args_list[1:]:
            history = call.kwargs["json"]["messages"][1:]
            self.assertEqual(history[0], dict(role="user", content="现在几点？"))
            self.assertEqual(history[1]["role"], "assistant")
            self.assertEqual(json.loads(history[1]["content"]), dict(action="reply", reply=clock.reply))
            self.assertEqual(history[2], dict(role="user", content="举一个例子"))
        self.assertEqual(list(chat.history), [("现在几点？", clock.reply), ("举一个例子", answer)])
        _, client, _ = await self.ask(chat, "然后呢？", [choice(dict(action="reply", reply="示例。"))])
        history = client.post.call_args.kwargs["json"]["messages"]
        self.assertEqual(json.loads(history[-2]["content"]), dict(action="reply", reply=answer))

    async def test_split_followup_keeps_json_history_and_plain_fragments(self):
        chat = Conversation()
        await self.ask(chat, "马斯克，介绍雨", [choice(dict(action="reply", reply="降水。"))])
        await self.ask(chat, "我想知道", [choice(dict(action="wait", reply=""))])
        result, client, _ = await self.ask(chat, "它怎么形成？", [choice(dict(action="reply", reply="凝结。"))])
        messages = client.post.call_args.kwargs["json"]["messages"]
        self.assertEqual(json.loads(messages[2]["content"]), dict(action="reply", reply="降水。"))
        self.assertEqual([m["content"] for m in messages[-2:]], ["我想知道", "它怎么形成？"])
        self.assertEqual(result.reply, "凝结。")

    async def test_bad_output_then_completion(self):
        chat = Conversation()
        invalid = choice(dict(action="unknown"))
        first, _, emit = await self.ask(chat, "马斯克，我想知道", [invalid, invalid])
        self.assertEqual(first.action, "wait")
        self.assertEqual(emit.await_count, 1)
        self.assertFalse(chat.history)
        second, client, emit = await self.ask(chat, "为什么会下雨？",
                                              [choice(dict(action="reply", reply="水汽凝结。"))])
        self.assertEqual(second.reply, "水汽凝结。")
        messages = client.post.call_args.kwargs["json"]["messages"]
        self.assertEqual([m["content"] for m in messages[1:]], ["我想知道","为什么会下雨？"])
        self.assertEqual(list(chat.history), [("我想知道为什么会下雨？", "水汽凝结。")])
        emit.assert_awaited_with("回答 · 水汽凝结。", "水汽凝结。")

    async def test_unfinished_never_replays_tools(self):
        chat = Conversation()
        await self.ask(chat, "马斯克，帮我", [choice(dict(action="wait",reply=""))])
        tool = choice(dict(action="storage"))
        result, _, _ = await self.ask(chat, "看一下", [tool, tool])
        self.assertEqual(result.action, "wait")
        self.assertFalse(chat.history)

    async def test_split_clock_and_local_exit(self):
        chat = Conversation()
        await self.ask(chat, "马斯克，现在", [choice(dict(action="wait",reply=""))])
        result, client, _ = await self.ask(chat, "几点了？", [])
        self.assertIn("点", result.reply)
        self.assertNotIn("年", result.reply)
        self.assertEqual(client.post.call_count, 1)
        result, _, _ = await self.ask(chat, "退下吧。", [])
        self.assertEqual(result.action, "end")
        self.assertFalse(chat.active)
        result, _, _ = await self.ask(chat, "几点了", [])
        self.assertIsNone(result)
