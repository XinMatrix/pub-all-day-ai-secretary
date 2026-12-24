"""Synthetic examples for display-only editing and silent-failure recovery."""
import unittest
from unittest.mock import Mock, patch

import skills80
import transcript_polish as polish
from conversation import Conversation, Decision
from test_skills80 import Response, choice


class ReadingCopy(unittest.TestCase):
    def test_food_context_and_restatement(self):
        self.assertEqual(polish.food("来一碗麻省吧。"), "来一碗麻食吧。")
        self.assertEqual(polish.food("我说的是麻省！", "想吃麻食。"), "我说的是麻食！")
        for text in ("去麻省", "麻省理工", "麻省", "在麻省吃饭", "想吃麻省的龙虾",
                     "请记下吃麻省", "他说“吃麻省”", "麻省理工的食堂"):
            self.assertEqual(polish.food(text), text)
        self.assertEqual(polish.food("麻省理工", "来一碗麻食"), "麻省理工")

    def test_local_cleanup(self):
        self.assertEqual(polish.light("嗯，呃，我，我准备好了"), "我准备好了。")
        self.assertEqual(polish.light("然后然后出发吗"), "然后出发吗？")
        self.assertEqual(polish.light("他说“我我”"), "他说“我我”")
        self.assertEqual(polish.light("编号007，费用3.50元"), "编号007，费用3.50元。")
        self.assertEqual(polish.light("嗯"), "嗯")

    def test_reject_unsafe_edits(self):
        for raw, edit in (("明天不要开会。","明天要开会。"), ("今天需要确认吗？","今天需要确认吗。"),
                          ("编号007和008。","编号008和007。"), ("金额是12.50元。","金额是1250元。"),
                          ("我可能下午到。","我下午到。"), ("他名字叫林一。","他名字叫林二。"),
                          ("她说“下周来”。","她说“下周去”。"), ("今天去图书馆。","今天去图书馆，已完成。"),
                          ("来一碗麻食吧。","来一碗麻省吧。")):
            self.assertFalse(polish.accept(raw,edit),raw)
        self.assertTrue(polish.accept("明天我们一起去公圆。","明天我们一起去公园。"))

    def test_only_allow_reply_edits(self):
        raw = "明天我们一起去公圆"
        result = skills80.voice_reply(choice(dict(action="reply",reply="好。",display="明天我们一起去公园")),raw)
        self.assertEqual(result.display,"明天我们一起去公园。")
        unsafe = skills80.voice_reply(choice(dict(action="reply",reply="好。",display="明天不要去公园")),raw)
        self.assertEqual((unsafe.reply,unsafe.display),("好。",""))
        self.assertIsNone(skills80.voice_reply(choice(dict(action="storage",display=raw)),raw))
        for action in ("storage","end","wait","reply"):
            c = choice(dict(action=action,reply="示例" if action=="reply" else ""))
            c["message"]["content"]="```json\n"+c["message"]["content"]+"\n```"
            self.assertEqual(skills80.voice_reply(c,raw) is not None,action=="reply")

    def test_failure_feedback_once_and_cancel_on_speech(self):
        for busy in (True,False):
            c=Conversation()
            c.activate(0)
            c.apply(Decision("wait","","示例",failed=True),1)
            self.assertFalse(c.clarification(2,busy))
            self.assertEqual(bool(c.clarification(4)),not busy)
            self.assertFalse(c.clarification(5))
            self.assertFalse(c.history)
            self.assertTrue(c.unfinished)
        c=Conversation()
        c.activate(0)
        c.apply(Decision("wait","","半句"),1)
        self.assertFalse(c.clarification(6))
        c.apply(Decision("wait","","半句"),7)
        self.assertEqual(c.unfinished,"半句")
        c.activate(8)
        self.assertFalse(c.clarification(11))

    def test_restatement_requires_content(self):
        self.assertTrue(polish.restatement("我说的是，北门"))
        self.assertFalse(polish.restatement("我说的是……".rstrip("…")))


class VoiceEdit(unittest.IsolatedAsyncioTestCase):
    async def test_single_call_for_edit_and_answer(self):
        client=Mock()
        client.post.return_value=Response({"choices":[choice(dict(
            action="reply",reply="收到。",display="我们去附近的公园散步。"))]})
        with patch("cloud_link.local_proxy",return_value=None):
            response=await skills80.reason(client,"fixture",[dict(role="user",content="我们去附近的公圆散步")],
                                          False,None,None,voice=True)
        self.assertEqual(client.post.call_count,1)
        self.assertEqual(response.display,"我们去附近的公园散步。")
        self.assertEqual(response.prompt,"我们去附近的公圆散步")
