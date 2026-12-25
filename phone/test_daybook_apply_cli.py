"""S4 CLI tests: guarded apply is preview-by-default; --apply writes."""

import datetime as dt
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import daybook_apply
from day_book import DayBook

NOW = dt.datetime(2032, 6, 15, 18, 0)


class DaybookApplyCliTest(unittest.TestCase):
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
        self.row = self.book.record("今天去公园散步", "今天去公园散步", False, NOW)
        self.candidates = self.root / "annotations.json"
        self.candidates.write_text(json.dumps([
            {"uid": self.row.uid, "kind": "安排", "title": "公园散步", "tags": "公园"},
            {"uid": "nope", "kind": "日常", "title": "x", "tags": ""},
        ], ensure_ascii=False), encoding="utf-8")

    def run_cli(self, *extra):
        buf = io.StringIO()
        argv = ["--archive-dir", str(self.root / "audio"), "--phone-file", str(self.root / "phone.pub"),
                "--date", self.day.isoformat(), "--annotations", str(self.candidates), *extra]
        with redirect_stdout(buf):
            code = daybook_apply.main(argv)
        return code, buf.getvalue()

    def test_preview_does_not_write(self):
        code, out = self.run_cli()
        self.assertEqual(code, 0)
        self.assertIn("预览", out)
        rows, _ = self.book.directory(self.book.path(self.day))
        self.assertEqual(rows[0].source, "听到")

    def test_apply_writes_grounded_annotation_and_skips_unknown(self):
        code, out = self.run_cli("--apply")
        self.assertEqual(code, 0)
        self.assertIn("已应用", out)
        rows, _ = self.book.directory(self.book.path(self.day))
        self.assertEqual(rows[0].source, "AI")
        self.assertEqual(rows[0].title, "公园散步")
        self.assertNotIn("公园散步", out)  # no record text in the report

    def test_bad_date_or_file(self):
        def call(argv):
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = daybook_apply.main(argv)
            return code, buf.getvalue()

        # Direct call with a malformed date must fail cleanly.
        code, out = call(["--archive-dir", str(self.root / "audio"),
                          "--phone-file", str(self.root / "phone.pub"),
                          "--date", "oops", "--annotations", str(self.candidates)])
        self.assertEqual(code, 2)
        self.assertIn("失败", out)
        bad = self.root / "bad.json"
        bad.write_text("{}", encoding="utf-8")
        code, out = call(["--archive-dir", str(self.root / "audio"),
                          "--phone-file", str(self.root / "phone.pub"),
                          "--date", self.day.isoformat(), "--annotations", str(bad)])
        self.assertEqual(code, 2)
        self.assertIn("失败", out)


if __name__ == "__main__":
    unittest.main()
