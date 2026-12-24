import asyncio
import ipaddress
import json
import ssl
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from bridge import Lab
from identity import init
from memory_store import MemoryStore, validate

ITEM = dict(id="1a"*16, revision=1, text="虚构条目 Δ / 套件", source="manual", confirmed=1700000000123)


POSITION = dict(latitude=12.25, longitude=-26, accuracyMeters=5, time=1700000000000, source="gps",
                coordinateSystem="android", precisePermission=True, mock=True)
READING = ITEM | dict(source="phone", snapshot=dict(v=1, kind="location", measured=1700000000100, data=POSITION))


class Schema(unittest.TestCase):
    def test_device_envelope(self):
        self.assertEqual(validate(READING), READING)
        for update in [dict(v=True),dict(v=2),dict(measured=False),dict(kind="notifications"),
                       dict(kind="files"),dict(extra=1),dict(kind=[]) ]:
            with self.assertRaises(ValueError):
                validate(READING | {"snapshot": READING["snapshot"] | update})
        for update in [dict(latitude=91),dict(longitude=float("nan")),dict(mock=1),dict(source="foreign"),
                       dict(uri="content://sample"),dict(accuracyMeters=-1)]:
            with self.assertRaises(ValueError):
                validate(READING | {"snapshot": READING["snapshot"] | dict(data=POSITION | update)})
        for update in [dict(source="manual"),dict(revision=2)]:
            with self.assertRaises(ValueError):
                validate(READING | update)

    def test_kinds(self):
        from skills80 import PHONE_KINDS
        from phone_snapshot import SCHEMAS
        self.assertEqual(set(SCHEMAS), PHONE_KINDS - {"notifications"})
        for kind, fields in SCHEMAS.items():
            if kind == "location":
                continue
            values={k:{int:1,str:"sample",bool:False,list:["audio"]}[t] for k,t in fields.items()}
            if kind in ("photos","videos"):
                values["mime"]="image/jpeg" if kind=="photos" else "video/mp4"
            validate(READING | dict(snapshot=READING["snapshot"] | dict(kind=kind,data=values)))


    def test_strict_schema(self):
        for extra in [dict(revision=True), dict(source="unknown"), dict(text=" "),
                      dict(id="../"), dict(text="🙂"*251), dict(path="private")]:
            with self.assertRaises(ValueError):
                validate(ITEM | extra)


@unittest.skipUnless(sys.platform == "win32", "Windows account protection")
class MemoryTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = self.root = Path(self.tmp.name)
        init(root, "192.168.10.20")
        self.store = MemoryStore(root)
        self.lab = Lab(root, meter=Mock(), memory=self.store)
        self.lab.network = ipaddress.ip_network("127.0.0.0/8")
        self.server = await asyncio.start_server(self.lab.accept, "127.0.0.1", 0,
                                                 ssl=self.lab.context(), limit=8192)
        self.port = self.server.sockets[0].getsockname()[1]
        self.ctx = ssl.create_default_context(cafile=str(root / "server.pem"))

    async def asyncTearDown(self):
        self.server.close()
        await self.server.wait_closed()
        self.lab.meter.assert_not_called()
        self.assertFalse(self.lab.busy)
        self.assertFalse(self.lab.sync_busy)
        self.tmp.cleanup()

    async def connect(self, mode="memory/1", pin=None, host=None):
        r, w = await asyncio.open_connection("127.0.0.1", self.port, ssl=self.ctx,
                                             server_hostname=host or self.lab.host)
        w.write(f"{pin or self.lab.pin} {mode}\n".encode())
        return r, w, await r.readline()

    async def send(self, item=ITEM):
        r, w, ack = await self.connect()
        self.assertEqual(ack, b"READY memory/1\n")
        w.write((json.dumps(item, ensure_ascii=False)+"\n").encode())
        result = await asyncio.wait_for(r.readline(), 4)
        w.close()
        await w.wait_closed()
        return result.decode().strip()

    async def test_encrypted_device_reading(self):
        invalid = READING | dict(snapshot=READING["snapshot"] | dict(kind="notifications"))
        self.assertEqual(await self.send(invalid), "INVALID")
        self.assertTrue((await self.send(READING)).startswith("SAVED "))
        self.assertTrue((await self.send(READING)).startswith("EXISTS "))
        self.assertEqual([r["item"] for r in self.store.search("Δ")], [READING])
        for f in (self.store.db, self.root / "events.log"):
            self.assertNotIn(b"latitude", f.read_bytes())

    async def test_replay_update_delete_and_privacy(self):
        self.assertEqual(await self.send(), f"SAVED {ITEM['id']} 1")
        self.assertTrue((await self.send()).startswith("EXISTS "))
        self.assertEqual(len(list(MemoryStore(self.root).search("Δ"))), 1)
        self.assertTrue((await self.send(ITEM | dict(text="other"))).startswith("CONFLICT "))
        for file in [self.store.db, self.root / "events.log"]:
            self.assertNotIn(ITEM["text"].encode(), file.read_bytes())
        self.assertNotIn(ITEM["id"], (self.root / "events.log").read_text(encoding="utf8"))
        updated = ITEM | dict(revision=2, text="新版")
        self.assertTrue((await self.send(updated)).startswith("UPDATED "))
        self.assertTrue((await self.send()).startswith("CONFLICT "))
        self.assertEqual([row["item"] for row in self.store.search("")], [updated])
        with self.assertRaises(ValueError):
            self.store.forget(ITEM)
        self.store.forget(updated)
        self.assertTrue((await self.send(updated)).startswith("DELETED "))
        self.assertEqual(list(self.store.search("")), [])

    async def test_diagnostics_no_user_data(self):
        from pc_archive import Archive
        self.lab.archive = Archive(self.root / "audio")
        _, w, ack = await self.connect(mode="check/1")
        status = json.loads(ack)
        self.assertTrue(status["memory"] and status["archive"] and status["dialogue"])
        self.assertFalse(status["cloud"])
        self.assertEqual(list(self.store.search("")), [])
        self.assertFalse(list((self.root / "audio").iterdir()))
        with patch.object(self.store, "probe", side_effect=OSError):
            self.assertFalse(self.lab.diagnostics()["memory"])
        w.close()
        await w.wait_closed()

    async def test_auth_connection_and_disabled(self):
        with self.assertRaises(ssl.SSLCertVerificationError):
            await self.connect(host="localhost")
        for mode, pin, expected in [("memory/1", "bad", b"FAIL\n"), ("check/1", None, b"{")]:
            r, w, ack = await self.connect(mode, pin)
            self.assertTrue(ack.startswith(expected))
            w.close()
            await w.wait_closed()
        self.lab.memory = None
        r, w, ack = await self.connect()
        self.assertEqual(ack, b"DISABLED\n")
        w.close()
        await w.wait_closed()

    async def test_tls_only_does_not_consume_pairing_attempts(self):
        for _ in range(6):
            _, w = await asyncio.open_connection("127.0.0.1", self.port, ssl=self.ctx,
                                                  server_hostname=self.lab.host)
            w.close()
            await w.wait_closed()
        self.assertFalse(self.lab.failures)
        self.assertTrue((await self.send()).startswith("SAVED "))

    async def test_disconnect_incomplete_and_retry(self):
        r, w, _ = await self.connect()
        _, other, ack = await self.connect()
        self.assertEqual(ack, b"BUSY\n")
        other.close()
        await other.wait_closed()
        w.write(b'{"id":')
        w.close()
        await w.wait_closed()
        for _ in range(50):
            if not self.lab.sync_busy:
                break
            await asyncio.sleep(.02)
        self.assertEqual(list(self.store.search("")), [])
        self.assertTrue((await self.send()).startswith("SAVED "))

    async def test_fail_closed(self):
        self.assertEqual(await self.send(ITEM | dict(source="invalid")), "INVALID")
        with patch("memory_store.protect", side_effect=OSError("full")):
            self.assertEqual(await self.send(), "STORAGE")
        with patch("memory_store.unprotect", side_effect=OSError("verify")):
            self.assertEqual(await self.send(), "STORAGE")
        self.assertEqual(list(self.store.search("")), [])

    async def test_multiple_sources_and_rate_limit(self):
        for n, src in enumerate(["calendar", "photo", "contact", "video", "location", "alarm"]):
            item = ITEM | dict(source=src, id=f"{n:032x}")
            self.assertTrue((await self.send(item)).startswith("SAVED "))
        for _ in range(5):
            _, w, ack = await self.connect(pin="no")
            w.close()
            await w.wait_closed()
        _, w, ack = await self.connect()
        self.assertEqual(ack, b"WAIT\n")
        w.close()
        await w.wait_closed()
