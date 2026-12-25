"""S10 wiring tests: signed phone-side list of the PC's extracted documents."""

import asyncio
import base64
import datetime as dt
import hashlib
import ipaddress
import json
import ssl
import tempfile
import unittest
from pathlib import Path

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from bridge import Lab
from identity import init
from memory_store import MemoryStore
from document_source import list_documents
from test_wechat_export import convert_export
from test_xlsx_ingest import make_xlsx
from xlsx_ingest import convert_xlsx

NOW = dt.datetime(2032, 6, 15, 18, 0)


class ListDocumentsUnit(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.docs = self.root / "documents"
        xlsx = make_xlsx(self.root / "budget.xlsx", [("预算表", [["项目", "金额"], ["设计费", "三万元"]])])
        convert_xlsx(xlsx, "owner-a", self.docs, doc_id="budget", title="预算表", now=NOW)
        source = self.root / "chat.json"
        source.write_text(json.dumps({"title": "聊天", "messages": [
            {"at": "2032-06-14 14:30", "sender": "them", "text": "周末去老码头。"}]},
            ensure_ascii=False), encoding="utf-8")
        convert_export(source, "owner-a", self.docs, doc_id="chat", title="聊天导出", now=NOW)

    def test_list_only_current_owner_and_no_text(self):
        info = list_documents(self.docs, "owner-a")
        self.assertTrue(info["enabled"])
        self.assertEqual(info["files"], 2)
        self.assertEqual(info["pages"], 2)
        titles = {d["title"] for d in info["documents"]}
        self.assertEqual(titles, {"预算表", "聊天导出"})
        flat = json.dumps(info, ensure_ascii=False)
        self.assertNotIn("三万元", flat)
        self.assertNotIn("老码头", flat)
        self.assertEqual(list_documents(self.docs, "owner-b")["documents"], [])

    def test_missing_dir_is_empty_and_limit_validated(self):
        info = list_documents(self.root / "missing", "owner-a")
        self.assertTrue(info["enabled"])
        self.assertEqual(info["files"], 0)
        self.assertEqual(info["documents"], [])
        limited = list_documents(self.docs, "owner-a", limit=1)
        self.assertEqual(len(limited["documents"]), 1)
        self.assertEqual(limited["files"], 2)


class DocumentAdminProtocol(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        init(self.root, "192.168.10.20")
        self.store = MemoryStore(self.root / "memory")
        self.lab = Lab(self.root, personal=True, memory=self.store)
        self.lab.network = ipaddress.ip_network("127.0.0.0/8")
        self.docs = self.root / "documents"
        self.lab.research.document_dir = self.docs
        self.server = await asyncio.start_server(self.lab.accept, "127.0.0.1", 0, ssl=self.lab.context())
        self.context = ssl.create_default_context(cafile=str(self.root / "server.pem"))
        self.first = ec.generate_private_key(ec.SECP256R1())
        self.other = ec.generate_private_key(ec.SECP256R1())
        self.owner = hashlib.sha256(b"").hexdigest()[:24]

    async def asyncTearDown(self):
        self.server.close()
        await self.server.wait_closed()

    async def raw(self, key, mode, payload=None):
        r, w = await asyncio.open_connection("127.0.0.1", self.server.sockets[0].getsockname()[1],
                                             ssl=self.context, server_hostname=self.lab.host)
        try:
            w.write(b"device/1 " + mode + b"\n")
            challenge = (await r.readline()).rstrip()
            if challenge == b"FAIL":
                return b"FAIL\n"
            pub = key.public_key().public_bytes(serialization.Encoding.DER,
                                                serialization.PublicFormat.SubjectPublicKeyInfo)
            sig = key.sign(challenge, ec.ECDSA(hashes.SHA256()))
            w.write(base64.b64encode(pub) + b" " + base64.b64encode(sig) + b"\n")
            ack = await asyncio.wait_for(r.readline(), 4)
            if payload is None:
                return ack
            if ack != b"READY " + mode + b"\n":
                return ack
            w.write((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
            return await asyncio.wait_for(r.readline(), 4)
        finally:
            w.close()
            await w.wait_closed()

    async def bind(self):
        ack = await self.raw(self.first, b"check/1")
        self.assertTrue(ack.startswith(b"{"), ack)
        from research import owner_id
        self.owner = owner_id(self.lab.phone)

    async def test_list_returns_only_owner_docs_without_text(self):
        await self.bind()
        xlsx = make_xlsx(self.root / "budget.xlsx", [("预算表", [["项目", "金额"], ["设计费", "三万元"]])])
        convert_xlsx(xlsx, self.owner, self.docs, doc_id="budget", title="预算表", now=NOW)
        convert_xlsx(make_xlsx(self.root / "other.xlsx", [("表", [["x", "y"]])]), "another-owner",
                     self.docs, doc_id="other", title="别人的表", now=NOW)
        reply = await self.raw(self.first, b"document-list/1", {})
        data = json.loads(reply)
        self.assertTrue(data["ok"])
        self.assertEqual(data["files"], 1)
        self.assertEqual(data["documents"][0]["title"], "预算表")
        raw = reply.decode("utf-8")
        self.assertNotIn("三万元", raw)
        self.assertNotIn("别人的表", raw)
        # Another certificate cannot list before pairing.
        self.assertEqual(await self.raw(self.other, b"document-list/1", {}), b"FAIL\n")

    async def test_disabled_when_no_document_dir_and_invalid_payload(self):
        await self.bind()
        self.lab.research.document_dir = None
        self.assertEqual(await self.raw(self.first, b"document-list/1", None), b"DISABLED\n")
        self.lab.research.document_dir = self.docs
        self.assertEqual(await self.raw(self.first, b"document-list/1", {"limit": 9999}), b"INVALID\n")
        self.assertEqual(await self.raw(self.first, b"document-list/1", {"extra": 1}), b"INVALID\n")
        listing = json.loads(await self.raw(self.first, b"document-list/1", {"limit": 10}))
        self.assertTrue(listing["ok"])
        self.assertEqual(listing["documents"], [])
        self.assertEqual(listing["files"], 0)


if __name__ == "__main__":
    unittest.main()
