"""S14 tests: screen full answer + short spoken copy (quiet_reply)."""

import unittest

from quiet_reply import brief
import quiet_reply


class QuietReplyTest(unittest.TestCase):
    def test_short_answer_unchanged(self):
        self.assertEqual(brief("今天下午三点开会。"), "今天下午三点开会。")
        self.assertEqual(brief(""), "详细内容放在对话窗口里了。")

    def test_long_answer_keeps_two_sentences_and_marks_rest_on_screen(self):
        long = ("第一句说明原因，内容比较长一些。第二句给出结论，也要保持完整。"
                "第三句是补充细节，屏幕上有更多内容可以查看。第四句继续展开说明。")
        spoken = brief(long, limit=60)
        self.assertLess(len(spoken), len(long))
        self.assertTrue(spoken.startswith("第一句说明原因"))
        self.assertIn("其余内容在窗口里", spoken)
        # The second complete sentence is kept in preference to cutting mid-sentence.
        self.assertIn("第二句给出结论", spoken)

    def test_urls_citations_and_markdown_are_not_spoken(self):
        answer = ("结论：**明天下午三点开会**，地点在三楼会议室。\n\n"
                  "详见 https://example.org/very/long/url?with=query\n"
                  "[task/task-abc@1 · 2032-06-15 18:00:00 · 到期 2032-06-16 18:00]")
        spoken = brief(answer, limit=90)
        self.assertIn("明天下午三点开会", spoken)
        self.assertNotIn("http", spoken)
        self.assertNotIn("task-abc", spoken)
        self.assertNotIn("**", spoken)

    def test_private_markers_and_multi_line_joined(self):
        spoken = brief("第一行。\n第二行。\n第三行很长很长，需要放到窗口里。\n"
                       "第四行继续。", limit=20)
        self.assertNotIn("\n", spoken)
        self.assertIn("窗口", spoken)
        self.assertEqual(quiet_reply._clean("[memory:123] 内容。"), "内容。")

    def test_single_overlong_sentence_never_lists_everything(self):
        answer = "这是一个非常长的句子" + "并且不断继续" * 40 + "。"
        spoken = brief(answer, limit=40)
        self.assertLess(len(spoken), len(answer))
        self.assertIn("窗口", spoken)


if __name__ == "__main__":
    unittest.main()
