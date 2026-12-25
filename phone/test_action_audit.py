"""Synthetic tests for restricted-tool audit trail (S13 foundation)."""

import asyncio
import json
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from action_audit import AuditError, AuditLog
from skills80 import Desk


class AuditLogTest(unittest.TestCase):
    def test_record_and_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = AuditLog(Path(tmp) / "audit.jsonl")
            log.record("draft", "proposed", ticket="a" * 48, extra={"body_chars": 5, "text": "should not appear"})
            log.record("confirm", "saved", ticket="a" * 48)
            rows = log.read()
            self.assertEqual([r["action"] for r in rows], ["draft", "confirm"])
            self.assertEqual([r["outcome"] for r in rows], ["proposed", "saved"])
            raw = (Path(tmp) / "audit.jsonl").read_text(encoding="utf-8")
            self.assertNotIn("should not appear", raw)
            self.assertNotIn("a" * 48, raw)
            self.assertIn(log.ticket_hash("a" * 48), raw)

    def test_invalid_action_or_outcome(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = AuditLog(Path(tmp) / "audit.jsonl")
            with self.assertRaises(ValueError):
                log.record("delete_everything", "saved")
            with self.assertRaises(ValueError):
                log.record("draft", "weird")
            self.assertEqual(log.read(), [])

    def test_write_failure_raises_audit_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "blocked"
            target.mkdir()
            log = AuditLog(target)  # path is a directory -> cannot open as file
            with self.assertRaises(AuditError):
                log.record("draft", "proposed")


class DeskAuditTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.folder = self.root / "drafts"
        self.log = AuditLog(self.root / "audit.jsonl")
        self.desk = Desk(self.root, SimpleNamespace(db=self.folder / "x.sqlite3"), audit=self.log)
        self.folder.mkdir(parents=True)

    async def asyncTearDown(self):
        self.tmp.cleanup()

    async def test_draft_confirm_and_expired_are_audited_without_body(self):
        body = "synthetic draft body must not be logged"
        with patch("skills80.protect", side_effect=lambda b: b), patch("skills80.unprotect", side_effect=lambda b: b):
            proposal = await self.desk.execute(dict(action="draft", body=body))
            ticket = proposal["ticket"]
            self.assertEqual(await self.desk.confirm(ticket), "SAVED")
            self.assertEqual(await self.desk.confirm(ticket), "SAVED")
            self.assertEqual(await self.desk.confirm("0" * 48), "EXPIRED")
            # An expired pending item is refused and audited.
            self.desk.pending["1" * 48] = (time.monotonic() - 1, "old")
            self.assertEqual(await self.desk.confirm("1" * 48), "EXPIRED")
        rows = self.log.read()
        self.assertEqual(
            [(r["action"], r["outcome"]) for r in rows],
            [("draft", "proposed"), ("confirm", "saved"), ("confirm", "saved"), ("confirm", "expired"), ("confirm", "expired")],
        )
        raw = (self.root / "audit.jsonl").read_text(encoding="utf-8")
        self.assertNotIn(body, raw)
        self.assertNotIn(ticket, raw)

    async def test_calculate_storage_audited_and_no_folder_draft_rejected(self):
        desk = Desk(self.root, None, audit=self.log)
        await desk.execute(dict(action="calculate", expression="1+2"))
        await desk.execute(dict(action="storage"))
        res = await desk.execute(dict(action="draft", body="x"))
        self.assertIn("未启用", res["text"])
        rows = self.log.read()
        self.assertEqual([(r["action"], r["outcome"]) for r in rows], [("calculate", "result"), ("storage", "result"), ("draft", "rejected")])

    async def test_no_audit_configured_is_noop(self):
        desk = Desk(self.root, None)
        await desk.execute(dict(action="calculate", expression="2+2"))
        self.assertFalse((self.root / "audit.jsonl").exists())


if __name__ == "__main__":
    unittest.main()
