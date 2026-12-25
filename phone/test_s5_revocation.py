"""S5 tests: unpairing removes the per-owner persisted index; Research index path works."""

import asyncio
import datetime as dt
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import research
from archive_index import ArchiveIndex, archive_index, owner_index_path, purge_owner_index
from day_book import DayBook
from memory_store import MemoryStore

NOW = dt.datetime(2032, 6, 15, 18, 0)


class ResearchIndexTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self._cleanup_index = None
        self.addCleanup(self._close_any_index)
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
            key="fixture",
            usage=Mock(),
            totals={},
        )
        self.owner = research.owner_id(phone)
        self.lab.day.record("备用钥匙放在玄关抽屉。", "备用钥匙放在玄关抽屉。", False, NOW)

    def _close_any_index(self):
        r = getattr(self, "_research", None)
        if r is not None:
            try:
                r.close_archive_index()
            except Exception:
                pass

    def test_purge_owner_index_removes_only_that_owner(self):
        idx_dir = self.root / "idx"
        a = archive_index(self.lab, self.owner, idx_dir)
        a.sync(NOW)
        a.close()
        b = archive_index(self.lab, "another-owner", idx_dir)
        b.sync(NOW)
        b.close()
        path_a = owner_index_path(idx_dir, self.owner)
        path_b = owner_index_path(idx_dir, "another-owner")
        self.assertTrue(path_a.exists())
        self.assertTrue(path_b.exists())
        removed = purge_owner_index(idx_dir, self.owner)
        self.assertTrue(removed)
        self.assertFalse(path_a.exists())
        self.assertTrue(path_b.exists())
        # Idempotent.
        self.assertEqual(purge_owner_index(idx_dir, self.owner), [])

    def test_research_uses_persistent_index_and_survives_owner_change(self):
        r = research.Research(self.lab, archive_rag=True)
        self._research = r
        r.archive_index_dir = self.root / "idx"
        r.archive_days = 7
        answer = r.archive_answer("备用钥匙在哪里", NOW)
        self.assertEqual(answer.status, "answered")
        self.assertTrue((self.root / "idx").is_dir())
        self.assertIsNotNone(r._archive_index)
        # A second question reuses the same open index object.
        first = r._archive_index
        r.archive_answer("备用钥匙在哪里", NOW)
        self.assertIs(r._archive_index, first)
        # Changing the paired phone (new owner) switches index; old index is closed.
        self.lab.phone.file.write_bytes(b"replacement")
        answer2 = r.archive_answer("备用钥匙在哪里", NOW)
        self.assertIsNotNone(r._archive_index)
        self.assertIsNot(r._archive_index, first)
        # The new owner has no records: abstain, never return the old owner's data.
        self.assertEqual(answer2.status, "insufficient")
        self.assertNotIn("玄关", answer2.text)
        r.close_archive_index()
        self.assertIsNone(r._archive_index)

    def test_concurrent_archive_answers_never_hit_sqlite_thread_errors(self):
        import asyncio

        r = research.Research(self.lab, archive_rag=True)
        self._research = r
        r.archive_index_dir = self.root / "idx"
        r.archive_days = 7

        async def run():
            async def ask():
                return await asyncio.to_thread(r.archive_answer, "备用钥匙在哪里", NOW)

            first = await ask()  # creates the persistent index on the worker thread
            self.assertEqual(first.status, "answered")
            results = await asyncio.gather(*[ask() for _ in range(6)], return_exceptions=True)
            self.assertTrue(all(not isinstance(x, Exception) for x in results), results)
            self.assertTrue(all(x.status == "answered" for x in results))

        asyncio.run(run())

    def test_research_corrupt_index_falls_back_to_bridge(self):
        r = research.Research(self.lab, archive_rag=True)
        self._research = r
        r.archive_index_dir = self.root / "idx"
        r.archive_days = 7
        idx_dir = self.root / "idx"
        idx_dir.mkdir(parents=True, exist_ok=True)
        owner_index_path(idx_dir, self.owner).write_bytes(b"corrupt")
        answer = r.archive_answer("备用钥匙在哪里", NOW)
        # Fallback in-memory bridge still answers from the authoritative source.
        self.assertEqual(answer.status, "answered")
        r.close_archive_index()


if __name__ == "__main__":
    unittest.main()
