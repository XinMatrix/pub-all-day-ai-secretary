"""S13/S15 tests: recent tool-audit metadata for the maintenance page (no text)."""

import json
import tempfile
import unittest
from pathlib import Path

from action_audit import AuditLog
from maintenance import recent_audit, summary
from types import SimpleNamespace


class RecentAuditTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "tools.jsonl"
        self.log = AuditLog(self.path)

    def test_recent_returns_whitelisted_metadata_only(self):
        body = "秘密草稿正文不应出现"
        self.log.record("draft", "proposed", ticket="a" * 48, extra={"body_chars": 10, "text": body, "body": body})
        self.log.record("confirm", "saved", ticket="a" * 48)
        self.log.record("confirm", "expired", ticket="b" * 48, reason="expired")
        rows = recent_audit(self.path)
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]["action"], "draft")
        self.assertEqual(rows[0]["outcome"], "proposed")
        self.assertEqual(rows[0]["body_chars"], 10)
        # Text/ticket raw values are never returned; only the 16-hex hash.
        flat = json.dumps(rows, ensure_ascii=False)
        self.assertNotIn(body, flat)
        self.assertNotIn("a" * 48, flat)
        self.assertIn(AuditLog.ticket_hash("a" * 48), flat)
        self.assertEqual(set(rows[0]), {"ts", "action", "outcome", "ticket", "reason", "body_chars"})
        # limit keeps the newest entries, in chronological order.
        tail = recent_audit(self.path, limit=2)
        self.assertEqual([r["outcome"] for r in tail], ["saved", "expired"])

    def test_unknown_keys_are_dropped(self):
        self.path.write_text(json.dumps({"ts": "2026-12-26T05:00:00", "action": "draft", "outcome": "proposed",
                                         "ticket": "abcd", "text": "泄漏", "prompt": "泄漏2"}) + "\n",
                             encoding="utf-8")
        rows = recent_audit(self.path)
        self.assertEqual(len(rows), 1)
        self.assertNotIn("text", rows[0])
        self.assertNotIn("prompt", rows[0])
        self.assertNotIn("泄漏", json.dumps(rows, ensure_ascii=False))

    def test_missing_or_disabled(self):
        self.assertEqual(recent_audit(None), [])
        self.assertEqual(recent_audit(self.root / "missing.jsonl"), [])
        self.assertEqual(recent_audit(self.path, limit=0), [] if not self.path.exists() else [])

    def test_summary_includes_audit_recent(self):
        self.log.record("confirm", "saved", ticket="c" * 48)
        lab = SimpleNamespace(archive=None, memory=None)
        report = summary(lab, audit=self.path)
        self.assertEqual(len(report["audit_recent"]), 1)
        self.assertEqual(report["audit_recent"][0]["outcome"], "saved")


if __name__ == "__main__":
    unittest.main()
