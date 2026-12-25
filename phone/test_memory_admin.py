"""Synthetic tests: signed phone-side PC memory list/correct/forget (S6)."""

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

NOW = dt.datetime(2032, 6, 15, 18, 0)


class MemoryAdmin(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        init(self.root, "192.168.10.20")
        self.store = MemoryStore(self.root / "memory")
        self.lab = Lab(self.root, personal=True, memory=self.store)
        self.lab.network = ipaddress.ip_network("127.0.0.0/8")
        self.lab.memory_audit_path = self.root / "memory-audit.jsonl"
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
        self.assertTrue(self.lab.phone.file.exists())
        from research import owner_id
        self.owner = owner_id(self.lab.phone)
        return self.owner

    def save(self, text, owner=None, source="manual", revision=1, id=None):
        item = dict(id=id or hashlib.md5(text.encode()).hexdigest(), revision=revision,
                    confirmed=int(NOW.timestamp() * 1000), source=source, text=text)
        self.store.save(item, owner or self.owner)
        return item

    async def test_list_only_current_owner(self):
        await self.bind()
        mine = self.save("我对花生过敏。")
        self.save("别人的秘密。", owner="another-owner")
        reply = await self.raw(self.first, b"memory-list/1", {})
        self.assertIsInstance(reply, bytes)
        data = json.loads(reply)
        self.assertTrue(data["ok"])
        texts = [i["text"] for i in data["items"]]
        self.assertIn("花生", " ".join(texts))
        self.assertNotIn("别人的秘密", texts)
        # An unbound phone cannot list at all.
        self.assertEqual(await self.raw(self.other, b"memory-list/1", {}), b"FAIL\n")

    async def test_correct_creates_new_revision_and_audit_has_no_text(self):
        await self.bind()
        old = self.save("我喜欢低糖甜点。")
        reply = await self.raw(self.first, b"memory-correct/1", {"id": old["id"], "text": "我现在少糖。"})
        data = json.loads(reply)
        self.assertTrue(data["ok"])
        self.assertEqual(data["item"]["revision"], 2)
        self.assertEqual(data["item"]["id"], old["id"])
        # New revision visible in list; old text gone from current revision.
        listing = json.loads(await self.raw(self.first, b"memory-list/1", {"limit": 10}))
        self.assertIn("少糖", " ".join(i["text"] for i in listing["items"]))
        self.assertNotIn("低糖", " ".join(i["text"] for i in listing["items"]))
        audit = (self.root / "memory-audit.jsonl").read_text(encoding="utf-8")
        self.assertIn('"action": "correct"', audit)
        self.assertNotIn("少糖", audit)
        self.assertNotIn("低糖", audit)
        self.assertNotIn(old["id"], audit)

    async def test_forget_is_tombstone_and_refuses_foreign_id(self):
        await self.bind()
        mine = self.save("备用钥匙在玄关。")
        other = self.save("别人的钥匙在柜子。", owner="another-owner")
        # Foreign id is refused and its content untouched.
        self.assertEqual(await self.raw(self.first, b"memory-forget/1", {"id": other["id"]}), b"DENIED\n")
        self.assertEqual(await self.raw(self.first, b"memory-correct/1", {"id": other["id"], "text": "改掉"}), b"DENIED\n")
        # Own id is tombstoned and disappears from list.
        reply = await self.raw(self.first, b"memory-forget/1", {"id": mine["id"]})
        self.assertTrue(json.loads(reply)["ok"])
        listing = json.loads(await self.raw(self.first, b"memory-list/1", {}))
        self.assertEqual(listing["items"], [])
        # Correcting a forgotten item is refused.
        self.assertEqual(await self.raw(self.first, b"memory-correct/1", {"id": mine["id"], "text": "复活"}), b"NOT_FOUND\n")
        audit = (self.root / "memory-audit.jsonl").read_text(encoding="utf-8")
        self.assertIn('"action": "forget"', audit)
        self.assertNotIn("玄关", audit)

    async def test_invalid_payloads_and_missing_memory(self):
        await self.bind()
        self.assertEqual(await self.raw(self.first, b"memory-correct/1", {"id": "not-an-id", "text": "x"}), b"INVALID\n")
        self.assertEqual(await self.raw(self.first, b"memory-correct/1", {"id": "a" * 32}), b"INVALID\n")
        self.assertEqual(await self.raw(self.first, b"memory-correct/1", {"id": "a" * 32, "text": "   "}), b"INVALID\n")
        self.assertEqual(await self.raw(self.first, b"memory-forget/1", {"id": "b" * 32}), b"NOT_FOUND\n")
        self.assertEqual(await self.raw(self.first, b"memory-list/1", {"limit": 9999}), b"INVALID\n")
        self.assertEqual(await self.raw(self.first, b"memory-correct/1", {"id": "c" * 32, "text": "x", "extra": 1}), b"INVALID\n")
        # A Lab without memory authenticates the phone then answers DISABLED.
        plain = Lab(self.root, personal=True, memory=None)
        plain.network = ipaddress.ip_network("127.0.0.0/8")
        server2 = await asyncio.start_server(plain.accept, "127.0.0.1", 0, ssl=plain.context())
        try:
            r, w = await asyncio.open_connection("127.0.0.1", server2.sockets[0].getsockname()[1],
                                                 ssl=self.context, server_hostname=plain.host)
            w.write(b"device/1 memory-list/1\n")
            challenge = (await asyncio.wait_for(r.readline(), 3)).rstrip()
            self.assertTrue(challenge.startswith(b"secretary-device-v1 memory-list/1 "))
            pub = self.first.public_key().public_bytes(serialization.Encoding.DER,
                                                       serialization.PublicFormat.SubjectPublicKeyInfo)
            sig = self.first.sign(challenge, ec.ECDSA(hashes.SHA256()))
            w.write(base64.b64encode(pub) + b" " + base64.b64encode(sig) + b"\n")
            self.assertEqual(await asyncio.wait_for(r.readline(), 3), b"DISABLED\n")
            w.close()
            await w.wait_closed()
        finally:
            server2.close()
            await server2.wait_closed()


if __name__ == "__main__":
    unittest.main()
