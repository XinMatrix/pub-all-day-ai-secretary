"""S11: operator CLI for the read-only MCP dataset export (synthetic data only)."""

import datetime as dt
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import archive_mcp_bridge as bridge
from day_book import DayBook
from memory_store import MemoryStore
from planner import Planner

NOW = dt.datetime.now().replace(microsecond=0)


class McpExportCliTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.phone = self.root / "phone.pub"
        self.phone.write_bytes(b"synthetic-phone")
        self.storage = patch("day_book.encrypted")
        self.storage.start()
        self.addCleanup(self.storage.stop)
        self.book = DayBook(self.root / "audio", self.phone)
        self.book.record("晚上吃火锅，去南街那家。", "晚上吃火锅，去南街那家。", False, NOW)
        self.memory = self.root / "memory"
        store = MemoryStore(self.memory)
        store.save(dict(id="a" * 32, text="备用钥匙放在玄关抽屉。", confirmed=int(NOW.timestamp() * 1000),
                        source="manual", revision=1), self.buyer())
        self.plan_dir = self.root / "profile"
        self.plan_dir.mkdir()
        Planner(self.plan_dir).add("把发票交给财务。", NOW + dt.timedelta(hours=2), self.buyer())
        self.out = self.root / "private" / "dataset.json"

    def buyer(self):
        import hashlib

        return hashlib.sha256(self.phone.read_bytes()).hexdigest()[:24]

    def run_cli(self, *extra, out=None):
        argv = ["--archive-dir", str(self.root / "audio"), "--phone-file", str(self.phone),
                "--memory-dir", str(self.memory), "--plan-dir", str(self.plan_dir),
                "--out", str(out or self.out), "--days", "7", *extra]
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = bridge._cli(argv)
        return code, buf.getvalue()

    def test_cli_exports_current_owner_only(self):
        code, out = self.run_cli()
        self.assertEqual(code, 0)
        self.assertIn("已导出", out)
        self.assertTrue(self.out.is_file())
        data = json.loads(self.out.read_text(encoding="utf-8"))
        self.assertEqual(data["format"], "secretary-mcp-archive/1")
        self.assertTrue(all(r["owner"] == self.buyer() for r in data["records"]))
        kinds = {r["kind"] for r in data["records"]}
        self.assertIn("voice", kinds)
        self.assertIn("memory", kinds)
        self.assertIn("task", kinds)
        texts = " ".join(r["text"] for r in data["records"])
        self.assertIn("火锅", texts)
        # Counts only in the CLI output, no record text.
        self.assertNotIn("火锅", out)
        self.assertNotIn("玄关", out)

    def test_cli_rejects_bad_phone_file(self):
        argv = ["--archive-dir", str(self.root / "audio"), "--phone-file", str(self.root / "missing.pub"),
                "--out", str(self.out)]
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = bridge._cli(argv)
        self.assertEqual(code, 2)
        self.assertIn("失败", buf.getvalue())
        self.assertFalse(self.out.exists())


if __name__ == "__main__":
    unittest.main()
