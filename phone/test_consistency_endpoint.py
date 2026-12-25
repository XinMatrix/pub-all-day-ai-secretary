"""S4 wiring tests: /consistency summary over a real DayBook file (no text leaked)."""

import datetime as dt
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from day_book import DayBook
from daybook_consistency import audit_daybook


class ConsistencyEndpoint(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.phone = SimpleNamespace(file=self.root / "phone.pub")
        self.phone.file.write_bytes(b"synthetic")
        self.storage = patch("day_book.encrypted")
        self.storage.start()
        self.addCleanup(self.storage.stop)
        self.day = DayBook(self.root / "audio", self.phone.file)
        self.now = dt.datetime.now().replace(microsecond=0)

    def test_audit_daybook_missing_day_is_clean(self):
        report = audit_daybook(self.day, self.now)
        self.assertFalse(report["available"])
        self.assertEqual(report["rows"], 0)

    def test_audit_daybook_counts_only_and_detects_late_override(self):
        self.day.record("晚上吃火锅，去南街那家。", "晚上吃火锅，去南街那家。", False, self.now)
        report = audit_daybook(self.day, self.now)
        self.assertTrue(report["available"])
        self.assertEqual(report["rows"], 1)
        self.assertEqual(report["stale"], 0)
        self.assertEqual(report["late_plan"], 0)
        self.assertTrue(report["overview_ok"])
        # No raw text or title in the report keys/values.
        flat = " ".join(str(v) for v in report.values())
        self.assertNotIn("火锅", flat)
        self.assertNotIn("南街", flat)

    def test_audit_daybook_detects_stale_ai_title(self):
        row = self.day.record("晚上吃火锅，去南街那家。", "晚上吃火锅，去南街那家。", False, self.now)
        # Annotate with a title that is not a substring of the raw text.
        self.day.annotate(self.now.date(), row.uid, ("安排", "不存在的标题", "无关"))
        report = audit_daybook(self.day, self.now)
        self.assertTrue(report["available"])
        self.assertEqual(report["stale"], 1)
        self.assertFalse(report["ok"])


if __name__ == "__main__":
    unittest.main()
