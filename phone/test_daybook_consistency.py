"""Synthetic tests for S4 late-annotation consistency checks."""

import datetime as dt
import unittest

from day_book import Entry, classify
from daybook_consistency import check, late_plan_overwrite, overview_consistent, stale_annotations

NOW = dt.datetime(2032, 6, 15, 18, 0)


def entry(uid, stamp, kind, topic, title, source="听到", tags="", offset=0):
    return Entry(stamp, kind, topic, title, tags, source, uid, 100, offset)


class ConsistencyTest(unittest.TestCase):
    def test_stale_annotation_title_not_in_raw(self):
        rows = [entry("a", "18:00:00", "日常", "其他", "模型乱写的标题", source="AI")]
        stale = stale_annotations(rows, {"a": "晚上吃火锅，去南街那家。"})
        self.assertEqual(len(stale), 1)
        self.assertEqual(stale[0]["reason"], "title_not_in_raw")
        self.assertEqual(stale_annotations(rows, {"a": "模型乱写的标题就在原话里"}), [])

    def test_late_ai_plan_does_not_override_later_human_row(self):
        rows = [
            entry("old", "18:00:00", "待定", "晚餐", "火锅", source="AI"),
            entry("new", "18:05:00", "安排", "晚餐", "麻食", source="对话"),
        ]
        late = late_plan_overwrite(rows)
        self.assertEqual(len(late), 1)
        self.assertEqual(late[0]["uid"], "old")
        self.assertEqual(late[0]["later_uid"], "new")
        self.assertEqual(check(rows)["current"]["晚餐"], "new")

    def test_late_ai_plan_without_human_is_fine(self):
        rows = [entry("ai", "18:00:00", "待定", "晚餐", "火锅", source="AI")]
        self.assertEqual(late_plan_overwrite(rows), [])

    def test_overview_consistency(self):
        rows = [
            entry("a", "18:00:00", "日常", "其他", "在公园散步", source="AI"),
            entry("b", "18:05:00", "日常", "其他", "看花", source="AI"),
        ]
        ok, bad = overview_consistent(rows)
        self.assertTrue(ok, bad)
        self.assertIn("在公园散步", __import__("day_book").overview(rows))

    def test_check_report_and_clean_case(self):
        rows = [
            entry("a", "18:00:00", "安排", "晚餐", "麻食", source="对话"),
            entry("b", "18:05:00", "日常", "其他", "在公园散步", source="AI"),
        ]
        report = check(rows, {"b": "在公园散步，看到很多花。"})
        self.assertTrue(report["ok"], report)
        self.assertEqual(report["late_plan"], [])
        self.assertEqual(report["stale"], [])
        self.assertTrue(report["overview_ok"])
        self.assertEqual(report["current"].get("晚餐"), "a")

    def test_classify_smoke_still_works(self):
        kind, topic, title = classify("晚上吃火锅", [], False)
        self.assertEqual((kind, topic), ("安排", "晚餐"))


if __name__ == "__main__":
    unittest.main()
