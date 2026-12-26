"""S2 tests: local day-question routing helpers for the voice path."""

import unittest

from voice_local_router import is_local, local_intent, normalize


class VoiceLocalRouterTest(unittest.TestCase):
    def test_wake_prefix_and_wrappers_are_stripped(self):
        self.assertEqual(normalize("马斯克，今天有什么安排"), "今天有什么安排")
        self.assertEqual(normalize("小智小智，今天日记简介"), "今天日记简介")
        self.assertEqual(normalize("请问帮我查一下今天有哪些待办"), "今天有哪些待办")
        self.assertEqual(normalize("  "), "")

    def test_known_day_questions_are_local(self):
        for q in (
            "马斯克，今天有什么安排",
            "今天日记简介",
            "小智小智，我今天说了什么",
            "今天有哪些待办",
            "昨天有什么安排",
            "查记忆 今天有什么安排",
            "只查本地，今天日记简介",
            "帮我看看今天有哪些待办",
            "今天的事",
            "今天的计划是什么",
            "昨天我说了什么",
            "帮我看看今天有什么安排",
            "12月24日有什么安排",
            "上周五说了什么",
            "周三有什么安排",
            "今天上午有什么安排",
            "昨天下午做了什么",
            "这周有什么安排",
            "下周有哪些待办",
            "上周做了什么",
            "电脑里有哪些文档",
            "文档列表",
        ):
            self.assertTrue(is_local(q), q)
            self.assertIsNotNone(local_intent(q), q)

    def test_relation_questions_only_local_when_store_configured(self):
        # With a relation store, location/warmth phrasings route locally.
        for q in ("备用钥匙在哪", "我的备用钥匙放在哪里", "查记忆 备用钥匙在哪", "耳朵冷，家里有什么能保暖的"):
            self.assertTrue(is_local(q, relations=True), q)
            self.assertIsNotNone(local_intent(q, relations=True), q)
        # Without a relation store, location phrasings are not hijacked.
        for q in ("备用钥匙在哪", "我的备用钥匙放在哪里", "耳朵冷，家里有什么能保暖的"):
            self.assertFalse(is_local(q), q)
            self.assertIsNone(local_intent(q), q)

    def test_ordinary_or_web_questions_are_not_local(self):
        for q in (
            "你好",
            "现在几点了",
            "今天天气怎么样",
            "联网查 今天的科技新闻",
            "帮我记住我的偏好",
            "提醒我明天看天气",
            "马斯克，介绍杭州",
            "十加七等于多少",
            "护照是什么颜色的",
            "",
        ):
            self.assertFalse(is_local(q, relations=True), q)

    def test_local_intent_text_is_the_inner_question(self):
        self.assertEqual(local_intent("马斯克，查记忆 今天有什么安排"), "今天有什么安排")
        self.assertEqual(local_intent("查记忆 今天有什么安排"), "今天有什么安排")
        self.assertEqual(local_intent("今天有什么安排"), "今天有什么安排")
        self.assertEqual(local_intent("马斯克，备用钥匙在哪", relations=True), "备用钥匙在哪")


if __name__ == "__main__":
    unittest.main()
