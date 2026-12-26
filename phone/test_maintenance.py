"""Synthetic S15 tests: maintenance summary is read-only and content-free."""

import datetime as dt
import json
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from action_audit import AuditLog
from archive_index import archive_index
from day_book import DayBook
from maintenance import audit_summary, index_summary, summary
from memory_store import MemoryStore
import research

NOW = dt.datetime(2032, 6, 15, 18, 0)


class MaintenanceTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        phone = SimpleNamespace(file=self.root / "phone.pub")
        phone.file.write_bytes(b"synthetic")
        self.storage = patch("day_book.encrypted")
        self.storage.start()
        self.addCleanup(self.storage.stop)
        self.lab = SimpleNamespace(
            day=DayBook(self.root / "audio", phone.file),
            phone=phone,
            memory=MemoryStore(self.root / "memory"),
            agent=None,
            archive=SimpleNamespace(path=self.root / "audio"),
        )
        self.owner = research.owner_id(phone)
        self.lab.day.record("秘密正文不应出现在维护摘要里", "秘密正文不应出现在维护摘要里", False, NOW)
        self.lab.memory.save(
            dict(id="a" * 32, text="秘密记忆不应出现在维护摘要里", confirmed=int(NOW.timestamp() * 1000), source="manual", revision=1),
            self.owner,
        )
        self.index_dir = self.root / "index"
        self.audit = self.root / "audit" / "tools.jsonl"

    def test_summary_contains_counts_not_text(self):
        idx = archive_index(self.lab, self.owner, self.index_dir)
        idx.sync(NOW)
        idx.close()
        log = AuditLog(self.audit)
        log.record("draft", "proposed", ticket="t" * 48, extra={"body_chars": 10})
        log.record("confirm", "saved", ticket="t" * 48)
        report = summary(self.lab, index_dir=self.index_dir, audit=self.audit, now=NOW)
        raw = json.dumps(report, ensure_ascii=False)
        self.assertNotIn("秘密正文", raw)
        self.assertNotIn("秘密记忆", raw)
        self.assertEqual(report["at"], NOW.isoformat(timespec="seconds"))
        self.assertGreaterEqual(report["archive_daily"]["files"], 1)
        self.assertGreaterEqual(report["archive_daily"]["bytes"], 1)
        self.assertEqual(report["memory_db"]["files"], 1)
        self.assertEqual(len(report["index"]["files"]), 1)
        self.assertGreaterEqual(report["index"]["files"][0]["records"], 2)
        self.assertEqual(report["audit"]["lines"], 2)
        self.assertEqual(report["audit"]["outcomes"], {"proposed": 1, "saved": 1})
        # S13: the audit hash chain verifies and is reported as counts only.
        self.assertTrue(report["audit_chain"]["ok"])
        self.assertEqual(report["audit_chain"]["chained"], 2)
        self.assertNotIn("secret", json.dumps(report["audit_chain"], ensure_ascii=False))

    def test_mcp_audit_counts_without_query_text(self):
        from maintenance import mcp_audit_summary, recent_mcp_audit, summary
        path = self.root / "audit" / "mcp.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        import json
        path.write_text("\n".join(json.dumps(x) for x in [
            {"ts": "2026-12-25T18:30:32.959Z", "owner": "o", "tool": "search_archive", "ok": True,
             "resultCount": 2, "reason": "ok", "params": {"queryChars": 2, "querySha256": "a" * 64}},
            {"ts": "2026-12-25T18:30:32.965Z", "owner": "o", "tool": "read_source", "ok": False,
             "resultCount": 0, "reason": "not_found", "params": {"idChars": 39}},
            {"ts": "2026-12-25T18:30:32.976Z", "owner": "o", "tool": "describe_scope", "ok": True,
             "resultCount": 5, "reason": "ok", "params": {"argumentCount": 0}},
        ]) + "\n", encoding="utf-8")
        report = summary(self.lab, now=NOW, mcp_audit=path)
        info = report["mcp_audit"]
        self.assertTrue(info["enabled"])
        self.assertEqual(info["lines"], 3)
        self.assertEqual(info["ok"], 2)
        self.assertEqual(info["failed"], 1)
        self.assertEqual(info["tools"], {"search_archive": 1, "read_source": 1, "describe_scope": 1})
        recent = report["mcp_recent"]
        self.assertEqual(len(recent), 3)
        self.assertEqual(recent[-1]["tool"], "describe_scope")
        self.assertNotIn("querySha256", json.dumps(recent, ensure_ascii=False))
        self.assertNotIn("secret", json.dumps(report["mcp_audit"], ensure_ascii=False) + json.dumps(recent, ensure_ascii=False))
        self.assertFalse(mcp_audit_summary(None)["enabled"])
        self.assertFalse(mcp_audit_summary(self.root / "nope.jsonl")["exists"])
        self.assertEqual(recent_mcp_audit(self.root / "nope.jsonl"), [])

    def test_disabled_and_missing_paths(self):
        report = summary(self.lab, index_dir=None, audit=None, now=NOW)
        self.assertFalse(report["index"]["enabled"])
        self.assertFalse(report["audit"]["enabled"])
        self.assertEqual(index_summary(self.root / "no-such-dir")["files"], [])
        self.assertEqual(audit_summary(self.root / "no-such-audit.jsonl")["lines"], 0)

    def test_corrupt_index_file_is_reported_not_fatal(self):
        self.index_dir.mkdir(parents=True, exist_ok=True)
        (self.index_dir / "archive-deadbeef00000000.sqlite3").write_bytes(b"not sqlite")
        out = index_summary(self.index_dir)
        self.assertEqual(len(out["files"]), 1)
        self.assertEqual(out["files"][0].get("error"), "unreadable")


if __name__ == "__main__":
    unittest.main()
