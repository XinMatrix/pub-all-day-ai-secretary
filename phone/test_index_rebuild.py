"""S15 tests: maintenance rebuild endpoint rebuilds only the paired owner's index."""

import asyncio
import datetime as dt
import ipaddress
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from aiohttp import web

import research
from bridge import Lab
from day_book import DayBook
from identity import init
from memory_store import MemoryStore


class RebuildEndpoint(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        init(self.root, "192.168.10.20")
        self.storage = patch("day_book.encrypted")
        self.storage.start()
        self.addCleanup(self.storage.stop)
        self.lab = Lab(self.root, personal=True, memory=MemoryStore(self.root / "memory"))
        self.lab.network = ipaddress.ip_network("127.0.0.0/8")
        self.lab.day = DayBook(self.root / "archive", self.lab.phone.file)
        self.lab.archive = SimpleNamespace(path=self.root / "archive")
        self.lab.archive_index_dir = self.root / "index"
        self.lab.research.archive_rag = True
        self.lab.research.archive_index_dir = self.root / "index"
        self.lab.research.archive_days = 7
        self.lab.phone.file.write_bytes(b"synthetic-phone-key")
        self.lab.day.record("晚上吃火锅，去南街那家。", "晚上吃火锅，去南街那家。", False, dt.datetime.now())
        self.lab.busy = False

    async def asyncTearDown(self):
        try:
            self.lab.research.close_archive_index()
        except Exception:
            pass

    def request(self, path="/rebuild-index", method="POST", headers=None, host="127.0.0.1:18445"):
        return SimpleNamespace(remote="127.0.0.1", path=path, method=method,
                               headers=headers if headers is not None else {"X-Rebuild": "yes"}, host=host)

    async def test_rebuild_requires_loopback_and_header(self):
        with self.assertRaises(web.HTTPForbidden):
            await self.lab.monitor(self.request(host="not-loopback.invalid"))
        # Without the explicit header the route does not match at all.
        for headers in ({}, {"X-Rebuild": "no"}):
            with self.assertRaises((web.HTTPNotFound, web.HTTPForbidden)):
                await self.lab.monitor(self.request(headers=headers))

    async def test_rebuild_when_disabled_or_busy_conflicts(self):
        self.lab.research.archive_index_dir = None
        with self.assertRaises(web.HTTPConflict):
            await self.lab.monitor(self.request())
        self.lab.research.archive_index_dir = self.root / "index"
        self.lab.busy = True
        with self.assertRaises(web.HTTPConflict):
            await self.lab.monitor(self.request())
        self.lab.busy = False
        self.lab.text_busy = True
        with self.assertRaises(web.HTTPConflict):
            await self.lab.monitor(self.request())
        self.lab.text_busy = False

    async def test_rebuild_recreates_index_and_answers_afterwards(self):
        # Build an index and ask a question through it.
        first = self.lab.research.archive_answer("备用钥匙在哪里", dt.datetime.now())
        self.assertEqual(first.status, "insufficient")
        reply = await self.lab.monitor(self.request())
        self.assertEqual(reply.status, 200)
        self.assertTrue(reply.text.startswith("OK "))
        generation = int(reply.text.split()[1])
        self.assertGreaterEqual(generation, 1)
        # The rebuilt index still answers the real record from the source.
        answer = self.lab.research.archive_answer("今天有什么安排", dt.datetime.now())
        self.assertEqual(answer.status, "answered")
        self.assertIn("火锅", answer.text)
        self.assertIsNotNone(self.lab.research._archive_index)
        self.assertTrue(any("索引已重建" in e for e in self.lab.events))


if __name__ == "__main__":
    unittest.main()
