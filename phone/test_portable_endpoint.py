"""S9 wiring tests: POST /portable-snapshot and /portable-verify maintenance endpoints."""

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
from portable_snapshot import verify

NOW = dt.datetime(2032, 6, 15, 18, 0)
PASSWORD = "synthetic-passphrase"


class _Request:
    """Minimal aiohttp-like request with async json()/text()."""

    def __init__(self, path, *, headers, body=None, host="127.0.0.1:18445", remote="127.0.0.1"):
        self.path = path
        self.method = "POST"
        self.headers = headers
        self.host = host
        self.remote = remote
        self._body = body

    async def json(self):
        if self._body is None:
            raise ValueError("no json")
        return self._body

    async def text(self):
        return json.dumps(self._body) if self._body is not None else ""


class PortableEndpoint(unittest.IsolatedAsyncioTestCase):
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
        (self.archive_dir / "a.s80").write_bytes(b"\x01\x02" * 50)
        self.lab.day = DayBook(self.archive_dir, self.lab.phone.file)
        self.lab.archive = SimpleNamespace(path=self.archive_dir)
        self.lab.phone.file.write_bytes(b"synthetic-phone-key")
        self.lab.portable_dir = self.root / "Portable"
        self.lab.busy = False

    def post(self, path="/portable-snapshot", *, headers=None, body=None, host="127.0.0.1:18445"):
        return _Request(path, headers=headers if headers is not None else {"X-Portable": "yes"}, body=body, host=host)

    async def test_portable_requires_loopback_header_and_password(self):
        with self.assertRaises(web.HTTPForbidden):
            await self.lab.monitor(self.post(host="not-loopback.invalid", body={"password": PASSWORD}))
        for headers in ({}, {"X-Portable": "no"}):
            with self.assertRaises((web.HTTPNotFound, web.HTTPForbidden)):
                await self.lab.monitor(self.post(headers=headers, body={"password": PASSWORD}))
        # Missing/short password -> 400.
        for body in (None, {}, {"password": "abc"}, {"password": 123}, ["x"]):
            with self.assertRaises(web.HTTPBadRequest):
                await self.lab.monitor(self.post(body=body))

    async def test_portable_when_disabled_or_busy_conflicts(self):
        self.lab.portable_dir = None
        with self.assertRaises(web.HTTPConflict):
            await self.lab.monitor(self.post(body={"password": PASSWORD}))
        self.lab.portable_dir = self.root / "Portable"
        self.lab.busy = True
        with self.assertRaises(web.HTTPConflict):
            await self.lab.monitor(self.post(body={"password": PASSWORD}))
        self.lab.busy = False

    async def test_create_and_verify_round_trip(self):
        reply = await self.lab.monitor(self.post(body={"password": PASSWORD}))
        self.assertEqual(reply.status, 200)
        info = json.loads(reply.text)
        self.assertTrue(info["ok"])
        self.assertTrue(info["verified"])
        self.assertEqual(info["files"], 1)
        target = self.lab.portable_dir / info["name"]
        ok, problems = verify(target, PASSWORD)
        self.assertTrue(ok, problems)
        self.assertTrue(any("可移植" in e for e in self.lab.events))
        # Verify the newest file with the right/wrong password.
        good = await self.lab.monitor(self.post("/portable-verify", body={"password": PASSWORD}))
        self.assertEqual(good.status, 200)
        report = json.loads(good.text)
        self.assertTrue(report["ok"], report)
        self.assertEqual(report["name"], info["name"])
        bad = await self.lab.monitor(self.post("/portable-verify", body={"password": "wrong-password"}))
        self.assertEqual(bad.status, 200)
        self.assertFalse(json.loads(bad.text)["ok"])
        # /state reports counts only, no password, no record text.
        state = json.loads((await self.lab.monitor(
            SimpleNamespace(remote="127.0.0.1", path="/state", method="GET", headers={}, host="127.0.0.1:18445")
        )).text)
        portable = state["maintenance"]["portable"]
        self.assertTrue(portable["enabled"])
        self.assertEqual(portable["count"], 1)
        flat = json.dumps(state, ensure_ascii=False)
        self.assertNotIn(PASSWORD, flat)
        self.assertEqual(portable["latest"], info["name"])  # name/timestamp only, no text
        self.assertNotIn("a.s80", json.dumps(portable, ensure_ascii=False))

    async def test_restore_and_remove_endpoints(self):
        created = json.loads((await self.lab.monitor(self.post(body={"password": PASSWORD}))).text)
        restored = await self.lab.monitor(self.post("/portable-restore", body={"password": PASSWORD}))
        self.assertEqual(restored.status, 200)
        info = json.loads(restored.text)
        self.assertTrue(info["ok"])
        self.assertEqual(info["restored"], 1)
        dest = self.lab.portable_dir / info["directory"]
        self.assertTrue((dest / "a.s80").is_file())
        self.assertEqual((dest / "a.s80").read_bytes(), b"\x01\x02" * 50)
        self.assertTrue(any("恢复" in e for e in self.lab.events))
        # Wrong password -> 400, no second restored directory.
        before = sorted(self.lab.portable_dir.glob("restored-*"))
        with self.assertRaises(web.HTTPBadRequest):
            await self.lab.monitor(self.post("/portable-restore", body={"password": "wrong-password"}))
        self.assertEqual(sorted(self.lab.portable_dir.glob("restored-*")), before)
        # Remove needs no password, refuses invalid names, is idempotent.
        with self.assertRaises(web.HTTPBadRequest):
            await self.lab.monitor(self.post("/portable-remove", body={"name": "../x.s80x"}))
        removed = await self.lab.monitor(self.post("/portable-remove", body={"name": created["name"]}))
        self.assertEqual(removed.status, 200)
        self.assertTrue(json.loads(removed.text)["removed"])
        self.assertFalse((self.lab.portable_dir / created["name"]).exists())
        # Restored plaintext files are not portable snapshots and are untouched.
        self.assertTrue((dest / "a.s80").is_file())
        again = await self.lab.monitor(self.post("/portable-remove", body={"name": created["name"]}))
        self.assertFalse(json.loads(again.text)["removed"])
        # /state lists names and sizes only.
        state = json.loads((await self.lab.monitor(
            SimpleNamespace(remote="127.0.0.1", path="/state", method="GET", headers={}, host="127.0.0.1:18445")
        )).text)
        self.assertEqual(state["maintenance"]["portable"]["count"], 0)

    async def test_create_fails_cleanly_on_duplicate_basenames(self):
        (self.archive_dir / "sub").mkdir()
        (self.archive_dir / "sub" / "a.s80").write_bytes(b"\x03" * 20)
        with self.assertRaises(web.HTTPBadRequest):
            await self.lab.monitor(self.post(body={"password": PASSWORD}))
        self.assertEqual(list(self.lab.portable_dir.glob("*.s80x")) if self.lab.portable_dir.is_dir() else [], [])


if __name__ == "__main__":
    unittest.main()
