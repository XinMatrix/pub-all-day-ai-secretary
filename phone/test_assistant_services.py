"""Offline regression tests. No real accounts, recordings or provider requests."""
import asyncio
import datetime as dt
import json
import os
from pathlib import Path
import struct
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, Mock, patch

from aiohttp import web
from assistant_services import Services, charges, credentials, recover, validate
from bridge import Lab, FRAME
from pc_archive import Archive
from trusted_phone import MODES

FAKE = dict(bucket="example-private", endpoint="obs.example-1.myhuaweicloud.com", ak="a"*24, sk="b"*32)
API = "sk-" + "f"*32


class Accounts(unittest.TestCase):
    def test_reject_partial_or_wrong_origin_host(self):
        self.assertEqual(validate(FAKE), FAKE)
        for data in ({}, dict(api="x"), dict(FAKE, sk=""), dict(FAKE, endpoint=FAKE["endpoint"]+".other"),
                     dict(FAKE, bucket="a/b"), dict(FAKE, path="path")):
            with self.assertRaises(ValueError):
                validate(data)

    def test_costs(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "费用").mkdir()
            with (root / "费用/usage.jsonl").open("w", encoding="utf8") as f:
                for date, kind, value in (("05-04", "asr", 1001), ("05-04", "flash", [100, 200, 300]),
                                          ("05-03", "flash", None), ("04-30", "asr", 4800)):
                    f.write(json.dumps(dict(time="2026-"+date+"T09:00:00+08:00", kind=kind, value=value))+"\n")
                f.write("bad row\n")
            result = charges(root, root, dt.date(2026, 5, 4))
            self.assertEqual(result["today"]["seconds"], 2)
            self.assertAlmostEqual(result["today"]["model"], .002804)
            self.assertEqual(result["month"]["missing"], 1)
            self.assertTrue(result["incomplete"])


@unittest.skipUnless(os.name == "nt", "Windows private archive")
class Full(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / "assets").mkdir()
        (self.root / "assets/host").write_text("192.168.10.20")
        self.archive = Archive(self.root / "clips")
        self.lab = Lab(self.root, API, self.archive, personal=True)
        self.lab.phone.file.write_bytes(b"synthetic")
        self.s = self.lab.services = Services(self.root, self.archive, self.root)
        self.s.save(FAKE)

    async def test_local_account_form(self):
        request = Mock(host="127.0.0.1:18445", path="/services-data", method="POST",
                       content_type="application/json", headers={"X-Services": "save"})
        request.json = AsyncMock(return_value={"api": API})
        with self.assertRaises(web.HTTPForbidden):
            await self.lab.monitor(request)
        request.headers["Origin"] = "http://127.0.0.1:18445"
        self.lab.busy = True
        with self.assertRaises(web.HTTPConflict):
            await self.lab.monitor(request)
        self.lab.busy = False
        self.lab.key = None
        self.assertEqual((await self.lab.monitor(request)).status, 200)
        self.assertEqual(self.lab.key, API)
        self.assertEqual(credentials(self.root), dict(FAKE, api=API))
        request.method = "GET"
        response = await self.lab.monitor(request)
        self.assertTrue(json.loads(response.text)["obs"])
        for value in (API, FAKE["sk"], FAKE["ak"]):
            self.assertNotIn(value, response.text)
            self.assertNotIn(value.encode(), (self.s.private / "accounts.d80").read_bytes())
        request.host = "other.invalid"
        with self.assertRaises(web.HTTPForbidden):
            await self.lab.monitor(request)

    async def test_retry_and_restore(self):
        self.archive.save(b"older")
        path = self.archive.save(b"synthetic")
        self.archive.transcript(path, "fixture")
        for item in (path, path.with_suffix(".t80")):
            self.s.queue(item)
        with self.assertRaises(PermissionError):
            self.s.save(dict(FAKE, bucket="new-bucket"))
        self.s = Services(self.root, self.archive, self.root)
        uploads = {}
        cloud = Mock()
        def upload(key, body):
            if cloud.put.call_count == 1:
                raise ConnectionError()
            uploads[key] = body
        cloud.put.side_effect = upload
        self.s.cloud = lambda: cloud
        worker = asyncio.create_task(self.s.worker())
        try:
            for _ in range(100):
                if not list(self.s.pending.glob("*.job")):
                    break
                await asyncio.sleep(.05)
            self.assertEqual(cloud.put.call_count, 3)
            self.assertEqual(len(uploads), 2)
            self.assertFalse(self.s.status(True)["pending"])
            key = Services(self.root, self.archive, self.root).backup_key()
            self.assertEqual({recover(blob, key)[1] for blob in uploads.values()}, {b"synthetic", b"fixture"})
            from assistant_services import export_key, import_key, restore_downloads
            kit = self.root / "test.kit"
            export_key(self.root, kit, "test-only-recovery")
            portable = import_key(kit, "test-only-recovery")
            self.assertEqual(portable, key)
            downloads = self.root / "downloads"
            downloads.mkdir()
            for name, data in uploads.items():
                (downloads / Path(name).name).write_bytes(data)
            restored = self.root / "restored"
            self.assertEqual(restore_downloads(downloads, restored, portable), 2)
            with self.assertRaises(FileExistsError):
                restore_downloads(downloads, restored, portable)
            for blob in uploads.values():
                self.assertNotIn(b"synthetic", blob)
                self.assertNotIn(b"fixture", blob)
        finally:
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)

    @unittest.skipUnless(os.environ.get("SECRETARY_OPUS_DLL"), "Opus")
    async def test_offline_mode(self):
        from voice_codec import Opus
        self.lab.opus = Opus(os.environ["SECRETARY_OPUS_DLL"])
        for flag, name in ((0, b"a"), (0x8000, b"b")):
            body = struct.pack(">QHI", 1800000000000, flag | 1, 1) + bytes([3]*5) + b"\xf8\xff\xfe"*5
            reader = asyncio.StreamReader()
            reader.feed_data(name*32 + len(body).to_bytes(4,"big") + body)
            writer = Mock(drain=AsyncMock())
            await self.lab.recover_audio(reader, writer)
            self.assertEqual(self.s.status(True)["pending"], int(bool(flag)))

    async def test_ambient_stream(self):
        from test_skills80 import Response
        self.assertIn(b"quiet1/assist-full/4", MODES)
        self.lab.metrics = dict(frames=0, segments=0, lost=0, db=-96, gap_ms=0, replies=0, saved=0, asr_ms=0)
        reason, organize = AsyncMock(return_value=None), AsyncMock(return_value=None)

        class Input:
            seq = 0

            async def readexactly(inner, size):
                if inner.seq == 10:
                    for _ in range(100):
                        if organize.await_count and reason.await_count:
                            break
                        await asyncio.sleep(.025)
                    raise asyncio.IncompleteReadError(b"", size)
                inner.seq += 1
                pcm = struct.pack("<h", 4200)*1600 if inner.seq <= 2 else bytes(FRAME)
                return struct.pack(">I", inner.seq) + pcm

        with patch("information_value.assess", AsyncMock(return_value={1:("recap","周末准备去湖边散步")})), \
                patch("aiohttp.ClientSession.post", return_value=Response(dict(text="周末准备去湖边散步"))), \
                patch("cloud_link.local_proxy", return_value=None), patch("skills80.reason", reason), \
                patch("skills80.organize", organize):
            writer = Mock(drain=AsyncMock())
            with self.assertRaises(asyncio.IncompleteReadError):
                await self.lab.stream(Input(), writer, True, time.monotonic(),
                                      True, True, True, b"assist-full/4")
        events = [json.loads(call.args[0]) for call in writer.write.call_args_list]
        caption, = [event for event in events if "spoken" in event]
        self.assertRegex(caption["source_uid"], "^[a-f0-9]{16}$")
        day = next(self.lab.day.base.rglob("*.txt"))
        rows, start = self.lab.day.directory(day)
        self.assertEqual(rows[0].uid, caption["source_uid"])
        self.assertEqual(self.lab.day.original(day, start, rows[0]), caption["spoken"])
        reason.assert_awaited_once()
        organize.assert_awaited_once()
        self.assertEqual(self.s.status(True)["pending"], 2)
