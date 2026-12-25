"""Synthetic tests for explicit memory correction/forget/retention (S6 foundation)."""

import datetime as dt
import hashlib
from contextlib import closing
import json
import tempfile
import unittest
from pathlib import Path

from memory_governance import (
    MemoryGovernanceError,
    audit,
    correct,
    forget,
    forget_owner,
    retention,
)
from memory_store import MemoryStore

NOW = dt.datetime(2032, 6, 15, 18, 0)


def item(text, *, id=None, revision=1, confirmed=None, source="manual", owner=None, store=None):
    return dict(
        id=id or hashlib.md5(text.encode()).hexdigest(),
        text=text,
        confirmed=int((confirmed or NOW).timestamp() * 1000),
        source=source,
        revision=revision,
        owner=owner,
    )


class GovernanceTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.store = MemoryStore(self.root / "store")
        self.owner = "synthetic-owner"

    def save(self, text, **kw):
        raw = item(text, **kw)
        owner = raw.pop("owner", None)
        self.store.save(raw, owner)
        return raw

    def test_correct_creates_new_revision_and_keeps_old_until_saved(self):
        old = self.save("我喜欢低糖甜点，咖啡只喝美式。", owner=self.owner)
        new = correct(self.store, old["id"], "我现在少糖，咖啡改喝拿铁。", owner=self.owner, now=NOW)
        self.assertEqual(new["revision"], 2)
        self.assertEqual(new["id"], old["id"])
        self.assertEqual(new["source"], old["source"])
        with closing(self.store.open()) as conn:
            from memory_store import MemoryStore as MS

            row = MS.fetch(conn, old["id"])
        self.assertEqual(row["item"]["text"], "我现在少糖，咖啡改喝拿铁。")
        self.assertEqual(row["item"]["revision"], 2)

    def test_correct_rejects_deleted_empty_and_foreign(self):
        old = self.save("备用钥匙放在玄关抽屉。", owner=self.owner)
        with self.assertRaises(PermissionError):
            correct(self.store, old["id"], "别人改的", owner="other-owner", now=NOW)
        with self.assertRaises(MemoryGovernanceError):
            correct(self.store, old["id"], "   ", owner=self.owner, now=NOW)
        with self.assertRaises(MemoryGovernanceError):
            correct(self.store, "no-such-id", "x", owner=self.owner, now=NOW)
        self.assertTrue(forget(self.store, old["id"], owner=self.owner))
        with self.assertRaises(MemoryGovernanceError):
            correct(self.store, old["id"], "复活旧记录", owner=self.owner, now=NOW)

    def test_forget_is_tombstone_and_blocks_old_copy(self):
        old = self.save("备用钥匙放在玄关抽屉。", owner=self.owner)
        self.assertTrue(forget(self.store, old["id"], owner=self.owner))
        with closing(self.store.open()) as conn:
            from memory_store import MemoryStore as MS

            row = MS.fetch(conn, old["id"])
        self.assertTrue(row.get("deleted"))
        # Re-saving the same old item does not resurrect it.
        self.assertEqual(self.store.save(old, self.owner), "DELETED")
        # Idempotent.
        self.assertTrue(forget(self.store, old["id"], owner=self.owner))

    def test_forget_foreign_owner_refused(self):
        old = self.save("别人的记忆", owner="other-owner")
        with self.assertRaises(PermissionError):
            forget(self.store, old["id"], owner=self.owner)
        # Without an owner argument the operator (PC account) can still forget.
        self.assertTrue(forget(self.store, old["id"]))

    def test_forget_owner_only_touches_that_owner(self):
        a = self.save("甲的记忆", owner="owner-a")
        b = self.save("乙的记忆", owner="owner-b")
        count = forget_owner(self.store, "owner-a")
        self.assertEqual(count, 1)
        with closing(self.store.open()) as conn:
            from memory_store import MemoryStore as MS

            self.assertTrue(MS.fetch(conn, a["id"]).get("deleted"))
            self.assertEqual(MS.fetch(conn, b["id"])["item"]["text"], "乙的记忆")

    def test_retention_by_source_and_age(self):
        old = self.save("很旧的语音", source="voice", confirmed=NOW - dt.timedelta(days=40), owner=self.owner)
        fresh = self.save("新的语音", source="voice", confirmed=NOW - dt.timedelta(days=3), owner=self.owner)
        old_manual = self.save("很旧的手动记忆", source="manual", confirmed=NOW - dt.timedelta(days=40), owner=self.owner)
        other = self.save("别人的旧语音", source="voice", confirmed=NOW - dt.timedelta(days=40), owner="other-owner")
        removed = retention(self.store, keep_days=30, sources=("voice",), owner=self.owner, now=NOW)
        self.assertEqual(removed, [old["id"]])
        with closing(self.store.open()) as conn:
            from memory_store import MemoryStore as MS

            self.assertTrue(MS.fetch(conn, old["id"]).get("deleted"))
            self.assertEqual(MS.fetch(conn, fresh["id"])["item"]["text"], "新的语音")
            self.assertEqual(MS.fetch(conn, old_manual["id"])["item"]["text"], "很旧的手动记忆")
            self.assertEqual(MS.fetch(conn, other["id"])["item"]["text"], "别人的旧语音")
        with self.assertRaises(ValueError):
            retention(self.store, keep_days=-1, now=NOW)

    def test_audit_has_no_text(self):
        old = self.save("很旧的语音", source="voice", confirmed=NOW - dt.timedelta(days=40), owner=self.owner)
        path = self.root / "audit" / "memory.jsonl"
        audit(self.store, path, "retention", old["id"], owner=self.owner, now=NOW)
        audit(self.store, path, "correct", old["id"], owner=self.owner, now=NOW)
        lines = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        self.assertEqual([x["action"] for x in lines], ["retention", "correct"])
        raw = path.read_text(encoding="utf-8")
        self.assertNotIn("很旧的语音", raw)
        self.assertNotIn(old["id"], raw)


if __name__ == "__main__":
    unittest.main()
