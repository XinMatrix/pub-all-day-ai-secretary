"""S5 tests: unpairing purges per-owner derived stores (documents, relations, index)."""

import datetime as dt
import ipaddress
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from aiohttp import web

from bridge import Lab
from day_book import DayBook
from identity import init
from memory_store import MemoryStore
from relations_source import RelationsStore
import research


class RevocationPurge(unittest.IsolatedAsyncioTestCase):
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
        self.archive_dir = self.root / "archive"
        self.archive_dir.mkdir()
        self.lab.day = DayBook(self.archive_dir, self.lab.phone.file)
        self.lab.archive = SimpleNamespace(path=self.archive_dir)
        self.lab.phone.file.write_bytes(b"synthetic-phone-key")
        self.lab.day.record("晚上吃火锅，去南街那家。", "晚上吃火锅，去南街那家。", False, dt.datetime.now())
        self.owner = research.owner_id(self.lab.phone)
        # Documents for this owner.
        self.docs_dir = self.root / "documents"
        owner_dir = self.docs_dir / self.owner
        owner_dir.mkdir(parents=True)
        (owner_dir / "invoice.json").write_text(json.dumps({
            "title": "样品发票", "at": "2026-06-15T18:00:00",
            "pages": [{"page": 1, "text": "发票金额三百元。"}]}, ensure_ascii=False), encoding="utf-8")
        self.lab.research.document_dir = self.docs_dir
        # Relations for this owner.
        self.relations_dir = self.root / "relations"
        store = RelationsStore(self.relations_dir, self.owner)
        store.add_item("备用钥匙", "玄关抽屉", confirmed_at=dt.datetime.now())
        self.lab.relations_dir = self.relations_dir
        self.lab.research.relations = RelationsStore(self.relations_dir, self.owner)
        self.lab.archive_index_dir = self.root / "index"
        self.lab.research.archive_index_dir = self.root / "index"
        self.lab.research.archive_rag = True

    async def asyncTearDown(self):
        try:
            self.lab.research.close_archive_index()
        except Exception:
            pass

    def forget_request(self):
        return SimpleNamespace(remote="127.0.0.1", path="/forget-phone", method="POST",
                               headers={"X-Forget": "yes"}, host="127.0.0.1:18445")

    async def test_forget_phone_purges_owner_documents_and_relations(self):
        # Another owner's derived files must survive the purge.
        other_docs = self.docs_dir / "another-owner"
        other_docs.mkdir(parents=True)
        (other_docs / "keep.json").write_text("{}", encoding="utf-8")
        other_rel = RelationsStore(self.relations_dir, "another-owner")
        other_rel.add_item("别人的钥匙", "柜子", confirmed_at=dt.datetime.now())
        other_rel_path = other_rel.path
        self.assertTrue((self.docs_dir / self.owner / "invoice.json").is_file())
        self.assertTrue((self.relations_dir / self.owner[:24] / "relations.json.enc").is_file())
        reply = await self.lab.monitor(self.forget_request())
        self.assertEqual(reply.status, 200)
        self.assertFalse(self.lab.phone.file.exists())
        self.assertFalse((self.docs_dir / self.owner / "invoice.json").exists())
        self.assertFalse((self.relations_dir / self.owner[:24] / "relations.json.enc").exists())
        self.assertIsNone(self.lab.research.relations)
        # Another owner's files are untouched.
        self.assertTrue((other_docs / "keep.json").is_file())
        self.assertTrue(other_rel_path.is_file())

    async def test_foreign_document_dir_is_not_deleted(self):
        # An owner path traversal attempt is refused by the purge helpers.
        from document_source import purge_owner_documents
        from relations_source import purge_owner_relations

        before = (self.docs_dir / self.owner / "invoice.json").is_file()
        self.assertEqual(purge_owner_documents(self.docs_dir, "../.."), [])
        self.assertEqual(purge_owner_relations(self.relations_dir, "../.."), [])
        self.assertTrue(before)


if __name__ == "__main__":
    unittest.main()
