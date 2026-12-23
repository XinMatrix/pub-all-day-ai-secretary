import unittest

from conversation import Conversation, Decision


class ConversationTest(unittest.TestCase):
    def setUp(self):
        self.chat = Conversation()

    def begin(self):
        plan = self.chat.plan("马，斯克，介绍杭州", None, 1)
        self.assertEqual(plan, [{"role": "user", "content": "介绍杭州"}])
        self.chat.remember(("介绍杭州", "杭州有西湖"), 2)

    def test_standalone_wake_and_fresh_topic(self):
        self.assertEqual(self.chat.plan("请介绍杭州", None, 0), [])
        self.assertEqual(self.chat.plan("马斯克。", None, 1), [])
        self.assertTrue(self.chat.active)
        self.assertEqual(self.chat.plan("介绍杭州", self.chat.ticket(2), 3)[0]["content"], "介绍杭州")
        self.begin()
        messages = self.chat.plan("马斯克，换个话题", self.chat.ticket(4), 5)
        self.assertEqual(messages, [{"role":"user", "content":"换个话题"}])
        self.assertEqual(len(self.chat.history), 0)

    def test_no_text_can_force_an_exit(self):
        self.begin()
        for text in ("停！", "好了，先这样！", "杭州有西湖。", "我得赶车去了", "请解释这句话是什么意思"):
            messages = self.chat.plan(text, self.chat.ticket(5), 6)
            self.assertEqual(messages[-1]["content"], text)
            self.assertTrue(self.chat.active)
        self.assertEqual(self.chat.plan("马斯克，停。", None, 9)[0]["content"], "停。")

    def test_identity_of_words_does_not_decide_action(self):
        for action in ("pause", "ignore", "reply", "end"):
            self.begin()
            text = "今天先到这儿"
            ticket = self.chat.ticket(5)
            self.chat.plan(text, ticket, 6)
            self.chat.apply(Decision(action, "回应" if action == "reply" else "", text), 7)
            self.assertEqual(self.chat.active, action != "end")
            if action == "end":
                self.assertFalse(self.chat.history)
                self.assertFalse(self.chat.plan("往下说", ticket, 8))
            elif action == "ignore":
                self.assertEqual(self.chat.until, 17)
            else:
                self.assertEqual(self.chat.until, 22)
                self.assertEqual(len(self.chat.history), 2 if action == "reply" else 1)

    def test_invalid_model_content_cannot_end_or_speak(self):
        self.begin()
        for raw in ("", "   ", None, "结束对话", "{}", "[]",
                    '{"action":"end","reply":"需要播报"}',
                    '{"action":"end","action":"ignore","reply":""}',
                    '{"action":"end","reply":"","tool":"run"}',
                    '{"action":"reply","reply":""}', '{"action":"send","reply":""}'):
            with self.assertRaises(ValueError):
                Decision.parse({"finish_reason":"stop","message":{"content":raw}}, "测试")
        with self.assertRaises(ValueError):
            Decision.parse({"finish_reason":"length","message":{"content":'{"action":"end","reply":""}'}}, "测试")
        self.assertTrue(self.chat.active)

    def test_playback_then_timeout(self):
        self.begin()
        for t in range(5, 31, 5):
            self.assertFalse(self.chat.tick(t, playing=True))
        self.assertEqual(self.chat.status(31, False)["chat_left"], 14)
        self.assertTrue(self.chat.tick(45))
        self.assertFalse(self.chat.tick(50, playing=True))
        self.assertFalse(self.chat.active)
        self.assertEqual(len(self.chat.history), 0)

    def test_speech_onset_and_expired_ticket(self):
        self.begin()
        ticket = self.chat.ticket(16.9)
        self.assertFalse(self.chat.tick(18, busy=True))
        self.assertIsNone(self.chat.ticket(18))
        self.assertEqual(self.chat.plan("太晚了", None, 19), [])
        self.assertEqual(len(self.chat.plan("接着说", ticket, 20)), 3)
        self.chat.close()
        self.begin()
        self.assertFalse(self.chat.plan("过期的追问", ticket, 21))

    def test_recent_six_turns_only(self):
        self.begin()
        for i in range(10):
            self.chat.remember((str(i), "测试"), 3+i)
        messages = self.chat.plan("再说一遍", self.chat.ticket(13), 14)
        self.assertEqual(len(messages), 13)
        self.assertEqual(messages[0]["content"], "4")
        self.assertEqual(messages[-1]["content"], "再说一遍")
        self.assertFalse(Conversation().active)

    def test_soft_cut_keeps_first_syllable_but_silence_is_not_speech(self):
        import struct
        from bridge import Segmenter, FRAME
        tone = struct.pack("<h", 380) * 1600
        quiet = bytes(FRAME)
        for marked in (False, True):
            gate = Segmenter()
            stream = [quiet, tone, quiet, tone] + [quiet] * 8
            clips = [gate.feed(frame, cut=marked and i == 0) for i, frame in enumerate(stream)]
            self.assertEqual([c for c in clips if c], [b"".join(stream)] if marked else [])
        gate = Segmenter()
        self.assertFalse(any(gate.feed(quiet, cut=i == 0) for i in range(12)))
