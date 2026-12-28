"""Speech, screen appendices and legacy archive previews."""

import json
from conversation import Decision
from skills80 import voice_reply

import unittest

from quiet_reply import brief
import quiet_reply


class QuietReplyTest(unittest.TestCase):
    def test_short_answer_unchanged(self):
        self.assertEqual(brief("今天下午三点开会。"), "今天下午三点开会。")

    def test_finish_the_answer_even_if_it_crosses_an_old_limit(self):
        for n in (89, 90, 91, 219, 220, 221, 500):
            answer = "先听。接着说。" + "字" * (n - 10) + "。别动。"
            choice = self.choice("reply", answer)
            self.assertEqual(brief(Decision.parse(choice, "请讲").reply), answer)

    @staticmethod
    def choice(action, reply, **extra):
        raw = json.dumps(dict(action=action, reply=reply, **extra))
        return {"finish_reason":"stop", "message":{"content":raw}}

    def test_appendix_only_for_ordinary_voice_answers(self):
        choice = self.choice("reply", "先核对尺寸。", mode="实用", screen="  长宽表  ")
        result = voice_reply(choice, "说重点，给我表格")
        self.assertEqual((result.reply, result.screen), ("先核对尺寸。", "长宽表"))
        for action in ("wait", "ignore", "remember", "end"):
            self.assertIsNone(voice_reply(self.choice(action, "", screen="附件"), "问题"))
        self.assertIsNone(voice_reply(self.choice("reply", "回答", screen=[]), "问题"))
        self.assertIsNone(voice_reply(self.choice("reply", "回答", screen="附件", tool="x"), "问题"))
        self.assertIsNone(voice_reply(self.choice("reply", "回答", mode="操作"), "问题"))
        choice["finish_reason"] = "length"
        self.assertIsNone(voice_reply(choice, "问题"))

    def test_clarify_waits_for_user_without_cutting_other_answers(self):
        question = "你说的是室温还是体温？"
        answer = question + "我猜你说的是室温。"
        for mode, expected in (("澄清", question), ("通俗", answer)):
            choice = self.choice("reply", answer, mode=mode)
            self.assertEqual(voice_reply(choice, "怎么测温").reply, expected)

    def test_keep_measurements_and_explanations(self):
        self.assertEqual(brief("3.14 * 2 等于 6.28。"), "3.14乘以2 等于 6.28。")
        self.assertEqual(brief("https://example.org，别忘了复核。"), "，别忘了复核。")
        self.assertEqual(brief("编号 " + "ab20"*8 + " 已签收。"), "编号 已签收。")

    def test_urls_citations_and_markdown_are_not_spoken(self):
        answer = ("结论：**明天下午三点开会**，地点在三楼会议室。\n\n"
                  "详见 https://example.org/very/long/url?with=query\n"
                  "[task/task-abc@1 · 2032-06-15 18:00:00 · 到期 2032-06-16 18:00]")
        spoken = brief(answer, limit=90)
        self.assertIn("明天下午三点开会", spoken)
        self.assertNotIn("http", spoken)
        self.assertNotIn("task-abc", spoken)
        self.assertNotIn("**", spoken)

    def test_preview_finishes_near_the_end(self):
        self.assertEqual(quiet_reply._clean("[memory:123] 内容。\n还有一行。"), "内容。 还有一行。")
        self.assertEqual(brief("第一句。第二句。第三句。", limit=8), "第一句。第二句。第三句。")
        tail = "还有一项" * 40 + "。"
        self.assertEqual(brief("第一句。第二句。" + tail, limit=8), "第一句。第二句。")
        self.assertIn("哪一部分", brief(tail, limit=40))
        self.assertEqual(brief(tail), tail)


if __name__ == "__main__":
    unittest.main()
