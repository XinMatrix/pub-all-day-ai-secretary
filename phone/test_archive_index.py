"""Synthetic tests for the persistent archive index (S3). No real data or network."""

import datetime as dt
import os
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from archive_index import ArchiveIndex, archive_index
from day_book import DayBook
from hybrid_memory import LocalEncoder, Record, Scope
from memory_store import MemoryStore
from planner import Planner
import research

NOW = dt.datetime(2032, 6, 15, 18, 0)


class ArchiveIndexTest(unittest.TestCase):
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
            day=DayBook(self.root, phone.file),
            phone=phone,
            memory=MemoryStore(self.root / "store"),
            agent=None,
        )
        self.owner = research.owner_id(phone)
        self.other = "another-device"
        self.private = self.root / "index"

    def voice(self, raw, when=NOW):
        return self.lab.day.record(raw, raw, False, when)

    def test_explicit_older_date_routes_through_persistent_index(self):
        # An explicit date 8 days back is outside the default 7-day window.
        self.lab.day.record("下午三点开会。", "下午三点开会。", True, dt.datetime(2026, 12, 18, 15, 0))
        index = ArchiveIndex(self.lab, self.owner, self.private / "x.sqlite3", days=7)
        try:
            result = index.ask("上周五有什么安排", dt.datetime(2026, 12, 26, 18, 0))
            self.assertEqual(result.status, "answered")
            self.assertIn("12月18日", result.text)
            self.assertIn("下午三点开会", result.text)
        finally:
            index.close()

    def memory(self, text, owner=None):
        import hashlib

        item = dict(
            id=hashlib.md5((text + str(owner)).encode()).hexdigest(),
            text=text,
            confirmed=int(NOW.timestamp() * 1000),
            source="manual",
            revision=1,
        )
        self.lab.memory.save(item, owner or self.owner)
        return item

    def task(self, text, when):
        store = Planner(self.lab.memory.db.parent)
        item = store.add(text, when, self.owner)
        self.lab.agent = SimpleNamespace(plan=store, lock=threading.Lock())
        return item, store

    def test_sync_search_reopen_and_incremental(self):
        self.voice("晚上吃火锅，去南街那家。")
        self.memory("备用钥匙放在玄关抽屉。")
        self.task("把白鹭项目的发票交给财务。", NOW + dt.timedelta(hours=2))
        idx = archive_index(self.lab, self.owner, self.private)
        self.addCleanup(idx.close)
        first = idx.sync(NOW)
        self.assertGreater(first["changed"], 0)
        self.assertEqual(first["unchanged"], 0)
        self.assertEqual(idx.search("备用钥匙", now=NOW)[0].record.key.split("-")[0], "memory")
        self.assertTrue(idx.search("白鹭项目 发票", now=NOW))
        # Same data: no change, no re-embedding.
        second = idx.sync(NOW)
        self.assertEqual(second["changed"], 0)
        self.assertGreater(second["unchanged"], 0)
        # Add one new record; only that record changes.
        self.voice("新记录：周五去图书馆还书。", NOW + dt.timedelta(seconds=5))
        third = idx.sync(NOW)
        self.assertEqual(third["changed"], 1)
        # Close and reopen the same file: data and generation survive.
        gen = idx.index.generation
        idx.close()
        reopened = ArchiveIndex(self.lab, self.owner, self.private / f"archive-{self.owner[:16]}.sqlite3")
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.index.generation, gen)
        self.assertTrue(reopened.search("图书馆", now=NOW))
        # A different owner cannot open the file.
        with self.assertRaises(PermissionError):
            ArchiveIndex(self.lab, self.other, self.private / f"archive-{self.owner[:16]}.sqlite3")

    def test_deleted_and_unattributed_records_are_revoked(self):
        item = self.memory("备用钥匙放在玄关抽屉。")
        idx = ArchiveIndex(self.lab, self.owner, self.private / "a.sqlite3")
        self.addCleanup(idx.close)
        idx.sync(NOW)
        self.assertTrue(idx.search("备用钥匙", now=NOW))
        self.lab.memory.forget(item)
        result = idx.sync(NOW)
        self.assertGreaterEqual(result.get("revoked", 0), 1)
        self.assertFalse(idx.search("备用钥匙", now=NOW))
        # Revoked key is not revived by an old stale copy.
        self.lab.memory.save(item, self.owner)  # deleted is final in MemoryStore: no revival
        idx.sync(NOW)
        self.assertFalse(idx.search("备用钥匙", now=NOW))

    def test_rebuild_matches_incremental_and_survives_corruption(self):
        self.voice("晚上吃火锅，去南街那家。")
        self.voice("算了，改吃麻食，去北门的陕西面馆。", NOW + dt.timedelta(seconds=5))
        self.memory("我对花生过敏，点菜要避开花生酱。")
        idx = ArchiveIndex(self.lab, self.owner, self.private / "b.sqlite3")
        self.addCleanup(idx.close)
        idx.sync(NOW)
        inc = [e.record.key for e in idx.search("麻食", now=NOW)]
        gen = idx.rebuild(NOW)
        self.assertGreater(gen, 0)
        rebuilt = [e.record.key for e in idx.search("麻食", now=NOW)]
        self.assertEqual(inc, rebuilt)
        # Corrupt the file on disk: opening must fail closed, not return stale rows.
        idx.close()
        self.assertTrue((self.private / "b.sqlite3").exists())
        (self.private / "b.sqlite3").write_bytes(b"not a sqlite file")
        from hybrid_incremental import CorruptIndexError

        with self.assertRaises(CorruptIndexError):
            ArchiveIndex(self.lab, self.owner, self.private / "b.sqlite3")
        # A fresh index on a new path can be built from the source again.
        fresh = ArchiveIndex(self.lab, self.owner, self.private / "c.sqlite3")
        self.addCleanup(fresh.close)
        fresh.sync(NOW)
        fresh.rebuild(NOW)
        self.assertTrue(fresh.search("麻食", now=NOW))

    def test_other_owner_records_never_indexed(self):
        self.memory("邻居家的秘密放在柜子里。", owner=self.other)
        self.voice("我的备用钥匙放在玄关抽屉。")
        idx = ArchiveIndex(self.lab, self.owner, self.private / "d.sqlite3")
        self.addCleanup(idx.close)
        idx.sync(NOW)
        self.assertFalse(idx.search("秘密", now=NOW))
        self.assertTrue(idx.search("备用钥匙", now=NOW))

    def test_scope_is_owner_bound(self):
        self.memory("备用钥匙放在玄关抽屉。")
        idx = ArchiveIndex(self.lab, self.owner, self.private / "e.sqlite3")
        self.addCleanup(idx.close)
        idx.sync(NOW)
        with self.assertRaises(PermissionError):
            idx.index.search(Scope(self.other, idx.scope.kinds), "备用钥匙")


@unittest.skipUnless(os.getenv("SECRETARY_HYBRID_TEST_MODEL"), "optional local embedding assets")
class ArchiveIndexModel(unittest.TestCase):
    def test_hybrid_search_with_local_model(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        phone = SimpleNamespace(file=root / "phone.pub")
        phone.file.write_bytes(b"synthetic")
        with patch("day_book.encrypted"):
            lab = SimpleNamespace(
                day=DayBook(root, phone.file),
                phone=phone,
                memory=MemoryStore(root / "store"),
                agent=None,
            )
            owner = research.owner_id(phone)
            lab.day.record("晚上吃火锅，去南街那家。", "晚上吃火锅，去南街那家。", False, NOW)
            lab.day.record("算了，改吃麻食，去北门的陕西面馆。", "算了，改吃麻食，去北门的陕西面馆。", False, NOW + dt.timedelta(seconds=5))
            lab.memory.save(
                dict(id="a" * 32, text="我对花生过敏，点菜要避开花生酱。", confirmed=int(NOW.timestamp() * 1000), source="manual", revision=1),
                owner,
            )
            enc = LocalEncoder(os.environ["SECRETARY_HYBRID_TEST_MODEL"])
            idx = ArchiveIndex(lab, owner, root / "idx" / "m.sqlite3", encoder=enc)
            self.addCleanup(idx.close)
            idx.sync(NOW)
            hits = idx.search("晚上吃什么", now=NOW, mode="hybrid")
            self.assertTrue(hits)
            self.assertIn(hits[0].record.key.split("-")[0], ("voice", "diary"))
            allergy = idx.search("点菜要避开什么", now=NOW, mode="hybrid")
            self.assertTrue(allergy)
            self.assertTrue(any("花生" in e.record.text for e in allergy))


if __name__ == "__main__":
    unittest.main()
