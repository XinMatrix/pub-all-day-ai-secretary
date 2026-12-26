"""S15/S9 wiring tests: POST /snapshot maintenance endpoint."""

import datetime as dt
import ipaddress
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
from secure_snapshot import verify


class SnapshotEndpoint(unittest.IsolatedAsyncioTestCase):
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
        self.lab.snapshot_dir = self.root / "snapshots"
        self.lab.busy = False

    def request(self, headers=None, host="127.0.0.1:18445", path="/snapshot"):
        return SimpleNamespace(remote="127.0.0.1", path=path, method="POST",
                               headers=headers if headers is not None else {"X-Snapshot": "yes"}, host=host)

    async def test_snapshot_requires_loopback_and_header(self):
        with self.assertRaises(web.HTTPForbidden):
            await self.lab.monitor(self.request(host="not-loopback.invalid"))
        for headers in ({}, {"X-Snapshot": "no"}):
            with self.assertRaises((web.HTTPNotFound, web.HTTPForbidden)):
                await self.lab.monitor(self.request(headers=headers))

    async def test_snapshot_when_disabled_or_busy_conflicts(self):
        self.lab.snapshot_dir = None
        with self.assertRaises(web.HTTPConflict):
            await self.lab.monitor(self.request())
        self.lab.snapshot_dir = self.root / "snapshots"
        self.lab.busy = True
        with self.assertRaises(web.HTTPConflict):
            await self.lab.monitor(self.request())
        self.lab.busy = False

    async def test_snapshot_verify_endpoint(self):
        created = await self.lab.monitor(self.request())
        self.assertEqual(created.status, 200)
        verify_req = SimpleNamespace(remote="127.0.0.1", path="/snapshot-verify", method="POST",
                                     headers={"X-Snapshot-Verify": "yes"}, host="127.0.0.1:18445")
        reply = await self.lab.monitor(verify_req)
        self.assertEqual(reply.status, 200)
        report = __import__("json").loads(reply.text)
        self.assertTrue(report["ok"], report)
        self.assertEqual(report["files"], 1)
        self.assertTrue(any("快照校验通过" in e for e in self.lab.events))
        # Without the explicit header the route does not match.
        with self.assertRaises((web.HTTPNotFound, web.HTTPForbidden)):
            await self.lab.monitor(SimpleNamespace(remote="127.0.0.1", path="/snapshot-verify", method="POST",
                                                   headers={}, host="127.0.0.1:18445"))
        # Disabled/busy -> conflict.
        self.lab.busy = True
        with self.assertRaises(web.HTTPConflict):
            await self.lab.monitor(verify_req)
        self.lab.busy = False

    async def test_snapshot_rotate_endpoint(self):
        # Create three snapshots, then rotate keeping 2 -> oldest removed, 2 kept.
        import json
        names = []
        for i in range(3):
            reply = await self.lab.monitor(self.request())
            self.assertEqual(reply.status, 200)
            names.append(json.loads(reply.text)["name"])
        rotate = SimpleNamespace(remote="127.0.0.1", path="/snapshot-rotate", method="POST",
                                 headers={"X-Snapshot-Rotate": "yes", "X-Keep": "2"}, host="127.0.0.1:18445")
        reply = await self.lab.monitor(rotate)
        self.assertEqual(reply.status, 200)
        report = json.loads(reply.text)
        self.assertTrue(report["ok"])
        self.assertEqual(report["removed"], names[:1])
        self.assertEqual(report["kept"], 2)
        self.assertTrue(any("快照" in e for e in self.lab.events))
        # Without the explicit header the route does not match.
        with self.assertRaises((web.HTTPNotFound, web.HTTPForbidden)):
            await self.lab.monitor(SimpleNamespace(remote="127.0.0.1", path="/snapshot-rotate", method="POST",
                                                   headers={}, host="127.0.0.1:18445"))
        # Busy -> conflict.
        self.lab.busy = True
        with self.assertRaises(web.HTTPConflict):
            await self.lab.monitor(rotate)
        self.lab.busy = False

    async def test_snapshot_restore_endpoint(self):
        import json
        self.lab.restore_dir = self.root / "Restores"
        created = await self.lab.monitor(self.request())
        self.assertEqual(created.status, 200)
        restore = SimpleNamespace(remote="127.0.0.1", path="/snapshot-restore", method="POST",
                                  headers={"X-Snapshot-Restore": "yes"}, host="127.0.0.1:18445", can_read_body=False)
        reply = await self.lab.monitor(restore)
        self.assertEqual(reply.status, 200)
        report = json.loads(reply.text)
        self.assertTrue(report["ok"])
        self.assertEqual(report["restored"], 1)
        dest = self.lab.restore_dir / report["directory"]
        self.assertTrue(dest.is_dir())
        self.assertEqual(len(list(dest.iterdir())), 1)
        self.assertTrue(any("恢复" in e for e in self.lab.events))
        # Without the explicit header the route does not match.
        with self.assertRaises((web.HTTPNotFound, web.HTTPForbidden)):
            await self.lab.monitor(SimpleNamespace(remote="127.0.0.1", path="/snapshot-restore", method="POST",
                                                   headers={}, host="127.0.0.1:18445", can_read_body=False))
        # Disabled restore dir or busy -> conflict.
        saved, self.lab.restore_dir = self.lab.restore_dir, None
        with self.assertRaises(web.HTTPConflict):
            await self.lab.monitor(restore)
        self.lab.restore_dir = saved
        self.lab.busy = True
        with self.assertRaises(web.HTTPConflict):
            await self.lab.monitor(restore)
        self.lab.busy = False
        # /state reports restore counts without text.
        state = json.loads((await self.lab.monitor(
            SimpleNamespace(remote="127.0.0.1", path="/state", method="GET", headers={}, host="127.0.0.1:18445")
        )).text)
        self.assertEqual(state["maintenance"]["restores"]["count"], 1)

    async def test_snapshot_creates_verified_encrypted_backup(self):
        reply = await self.lab.monitor(self.request())
        self.assertEqual(reply.status, 200)
        info = __import__("json").loads(reply.text)
        self.assertEqual(info["files"], 1)
        self.assertGreater(info["bytes"], 0)
        target = self.lab.snapshot_dir / info["name"]
        ok, problems = verify(target)
        self.assertTrue(ok, problems)
        self.assertTrue(any("快照" in e for e in self.lab.events))
        # Maintenance summary reports the snapshot count without text.
        state = __import__("json").loads((await self.lab.monitor(
            SimpleNamespace(remote="127.0.0.1", path="/state", method="GET", headers={}, host="127.0.0.1:18445")
        )).text)
        self.assertEqual(state["maintenance"]["snapshots"]["count"], 1)


if __name__ == "__main__":
    unittest.main()
