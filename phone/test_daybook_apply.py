"""S4 wiring tests: guarded application of late AI annotations."""

import datetime as dt
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from day_book import DayBook
from daybook_apply import apply_annotations

NOW = dt.datetime(2032, 6, 15, 18, 0)


class DaybookApplyTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        phone = SimpleNamespace(file=self.root / "phone.pub")
        phone.file.write_bytes(b"synthetic")
        self.storage = patch("day_book.encrypted")
        self.storage.start()
        self.addCleanup(self.storage.stop)
        self.book = DayBook(self.root / "audio", phone.file)
        self.day = NOW.date()

    def add(self, text, active):
        return self.book.record(text, text, active, NOW)

    def test_grounded_annotation_is_applied(self):
        row = self.add("今天去公园散步", False)
        report = apply_annotations(self.book, self.day, [
            {"uid": row.uid, "kind": "安排", "title": "公园散步", "tags": "公园 散步"},
        ])
        self.assertEqual(report["applied"], 1)
        rows, _ = self.book.directory(self.book.path(self.day))
        self.assertEqual(rows[0].source, "AI")
        self.assertEqual(rows[0].kind, "安排")
        self.assertEqual(rows[0].title, "公园散步")

    def test_ungrounded_title_is_rejected_and_nothing_written(self):
        row = self.add("今天去公园散步", False)
        report = apply_annotations(self.book, self.day, [
            {"uid": row.uid, "kind": "安排", "title": "不存在的标题", "tags": "无关"},
        ])
        self.assertEqual(report["applied"], 0)
        self.assertEqual(report["title_not_in_raw"], 1)
        rows, _ = self.book.directory(self.book.path(self.day))
        self.assertEqual(rows[0].source, "听到")
        self.assertEqual(rows[0].kind, "日常")

    def test_late_ai_plan_does_not_override_later_human_plan(self):
        first = self.add("晚上吃火锅", False)
        # A later human-recorded change (active=True -> source 对话).
        self.add("改吃麻食", True)
        report = apply_annotations(self.book, self.day, [
            {"uid": first.uid, "kind": "待定", "title": "火锅", "tags": "火锅"},
        ])
        # The old AI annotation is rejected, so the later human plan stays current.
        self.assertEqual(report["applied"], 0)
        self.assertEqual(report["late_plan"], 1)
        from day_book import current
        rows, _ = self.book.directory(self.book.path(self.day))
        titles = [r.title for r in current(rows)]
        self.assertIn("麻食", titles)
        self.assertNotIn("火锅", titles)

    def test_unknown_annotated_invalid_rows_are_skipped(self):
        row = self.add("今天去公园散步", False)
        self.book.annotate(self.day, row.uid, ("日常", "公园散步", "公园"))
        report = apply_annotations(self.book, self.day, [
            {"uid": "nope", "kind": "日常", "title": "公园散步", "tags": ""},
            {"uid": row.uid, "kind": "日常", "title": "公园散步", "tags": ""},  # already AI
            {"uid": row.uid, "kind": "bogus", "title": "公园散步", "tags": ""},
            {"uid": row.uid, "kind": "日常", "title": "", "tags": ""},
            "not-a-dict",
        ])
        self.assertEqual(report["candidates"], 5)
        self.assertEqual(report["applied"], 0)
        self.assertGreaterEqual(report["skipped"], 2)
        self.assertGreaterEqual(report["invalid"], 2)

    def test_missing_day_is_skipped_not_error(self):
        report = apply_annotations(self.book, self.day + dt.timedelta(days=3), [
            {"uid": "x", "kind": "日常", "title": "x", "tags": ""},
        ])
        self.assertEqual(report["applied"], 0)
        self.assertEqual(report["skipped"], 1)

    def test_report_never_contains_text(self):
        row = self.add("晚上吃火锅", False)
        report = apply_annotations(self.book, self.day, [
            {"uid": row.uid, "kind": "安排", "title": "火锅", "tags": "火锅"},
            {"uid": row.uid, "kind": "安排", "title": "不存在的秘密标题", "tags": ""},
        ])
        raw = str(report)
        self.assertNotIn("火锅", raw)
        self.assertNotIn("秘密", raw)


if __name__ == "__main__":
    unittest.main()
