import unittest

from calculator import calculate, compare_offers
from receipt import compare_demo, verify_budget
from spoken_text import brief


class ReceiptTests(unittest.TestCase):
    def test_compare(self):
        self.assertEqual(compare_demo(), "单价最低的是A。买够14个，总价最低的是B。")
        with self.assertRaises(ValueError):
            compare_offers([dict(price=1, quantity=1, unit=u) for u in ["斤", "个"]])

    def test_budget(self):
        data = {"status": "verified", "items": [{"fen": 1000}] * 9 + [{"fen": 1328}]}
        self.assertEqual(verify_budget(data), "十项清单合计103.28元。超出预算3.28元。")
        for bad in [True, -1, "100", 10.5, None]:
            data["items"][-1]["fen"] = bad
            with self.assertRaises(ValueError):
                verify_budget(data)

    def test_no_code_execution(self):
        self.assertEqual(calculate("0.1+0.2")["value"], "0.3")
        for expr in ["open('file')", "1/0", "2**100"]:
            with self.assertRaises(ValueError):
                calculate(expr)

    def test_short_speech(self):
        self.assertEqual(brief("# 清单\n预算[明细](https://example.org)已核对。草稿未发送。"),
                         "预算明细已核对。草稿未发送。")
        self.assertNotIn("12345", brief("甲" * 130 + "12345。"))


if __name__ == "__main__":
    unittest.main()
