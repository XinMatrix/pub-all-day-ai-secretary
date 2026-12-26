"""Voice uses semantic decisions unless the user specifies where to look."""
import unittest
from voice_local_router import lookup_plan


class VoiceLocalRouterTest(unittest.TestCase):
    def test_implicit_questions_reach_the_model_even_if_previously_recognised(self):
        for text in (
            "今天有什么安排", "今天要干啥", "一会要干嘛", "昨天我都忙了些什么",
            "今天日记简介", "今天有哪些待办", "昨天我说了什么", "上周五说了什么",
            "这周有什么安排", "明天上午的计划是什么", "三点以前我还得跑几趟",
            "之前那份合同里写了什么", "之前那份合同费用多少", "电脑里有哪些文档", "文档列表",
            "备用钥匙在哪", "家里有什么能保暖的", "想想我都承诺过什么",
        ):
            self.assertIsNone(lookup_plan(text), text)

    def test_privacy_and_explicit_commands_stay_local(self):
        for text in ("查记忆 今天有什么安排", "查文档 发票金额", "查附件 采购合同",
                     "只查本地，今天日记简介", "不要联网，帮我看看今天做过什么"):
            self.assertEqual(lookup_plan(text).kind, "local", text)
        for text in ("查记忆 我的银行卡密码", "我的身份证是什么", "不要联网，提醒我开会"):
            self.assertIn(lookup_plan(text).kind, ("local", "clarify"))

    def test_public_and_non_archive_questions(self):
        self.assertEqual(lookup_plan("联网查 今天的科技新闻").kind, "web")
        self.assertEqual(lookup_plan("今天天气怎么样").kind, "clarify")
        for q in ("把‘今天有什么安排’翻译成法语", "建议我如何安排时间",
                  "提醒我明天看天气", "帮我记住我的偏好", "十加七等于多少"):
            self.assertIsNone(lookup_plan(q), q)
