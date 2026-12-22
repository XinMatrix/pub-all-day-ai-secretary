import asyncio
import json
import ssl
import struct
import tempfile
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from bridge import Lab, FRAME, question, wav_bytes
from identity import init


class PhoneTest(unittest.IsolatedAsyncioTestCase):
    def test_wake_and_wav(self):
        self.assertEqual(question("小智，小智，十加七？"), "十加七？")
        self.assertFalse(question("他说小智小智，打开电脑"))
        self.assertTrue(wav_bytes(bytes(FRAME)).startswith(b"RIFF"))

    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name)
        init(self.path, "192.168.10.20")
        self.lab = Lab(self.path, "dummy")
        import ipaddress
        self.lab.network = ipaddress.ip_network("127.0.0.0/8")
        self.server = await asyncio.start_server(self.lab.accept, "127.0.0.1", 0, ssl=self.lab.context())
        self.port = self.server.sockets[0].getsockname()[1]
        self.context = ssl.create_default_context(cafile=str(self.path / "server.pem"))

    async def asyncTearDown(self):
        self.server.close()
        await self.server.wait_closed()
        for _ in range(100):
            if not self.lab.busy:
                break
            await asyncio.sleep(0.01)
        self.assertFalse(self.lab.busy)
        self.tmp.cleanup()

    async def connect(self, mode, pin=None):
        reader, writer = await asyncio.open_connection("127.0.0.1", self.port,
            ssl=self.context, server_hostname=self.lab.host)
        writer.write(((pin or self.lab.pin)+" "+mode+"\n").encode())
        return reader, writer, await asyncio.wait_for(reader.readline(), 2)

    async def test_bad_pin(self):
        _, w, ack = await self.connect("cloud", "no")
        self.assertEqual(ack, b"FAIL\n")
        w.close()
        await w.wait_closed()
        self.assertFalse(self.lab.busy)

    async def test_archive_requires_pc_and_phone(self):
        _, w, ack = await self.connect("record")
        self.assertEqual(ack, b"NO_ARCHIVE\n")
        w.close()
        await w.wait_closed()
        from unittest.mock import Mock
        self.lab.archive = Mock()
        r, w, ack = await self.connect("local")
        self.assertEqual(ack, b"OK\n")
        for i in range(1, 16):
            body = struct.pack("<h", 4000)*1600 if i < 5 else bytes(FRAME)
            w.write(struct.pack(">I", i)+body)
        while json.loads(await asyncio.wait_for(r.readline(), 3)).get("frames") != 15:
            pass
        w.close()
        await w.wait_closed()
        self.lab.archive.save.assert_not_called()

    @unittest.skipUnless(sys.platform == "win32", "Windows account storage")
    async def test_record_and_tail(self):
        from pc_archive import Archive, unprotect
        folder = self.path / "archive"
        self.lab.archive = Archive(folder)
        async def fake(client, key, clip, emit):
            await emit("转写 · 模拟测试文本")
        with patch("bridge.deepseek", fake):
            r, w, ack = await self.connect("record-cloud")
            self.assertEqual(ack, b"OK\n")
            tone = struct.pack("<h", 4000)*1600
            for i in range(1, 16):
                w.write(struct.pack(">I", i)+(tone if i <= 4 or i > 12 else bytes(FRAME)))
            await w.drain()
            for _ in range(150):
                if any("云端处理完成" in e for e in self.lab.events):
                    break
                await asyncio.sleep(.02)
            w.close()
            await w.wait_closed()
            for _ in range(150):
                if not self.lab.busy:
                    break
                await asyncio.sleep(.02)
        clips = list(folder.glob("*/*/*.s80"))
        self.assertEqual(self.lab.metrics["saved"], 2)
        self.assertEqual(len(clips), 2)
        self.assertEqual({unprotect(p.read_bytes()) for p in clips},
                         {wav_bytes(tone*4 + bytes(FRAME)*8), wav_bytes(tone*3)})
        [transcript] = folder.glob("*/*/*.t80")
        self.assertEqual(unprotect(transcript.read_bytes()).decode(), "模拟测试文本")
        self.assertNotIn("模拟测试文本", (self.path/"events.log").read_text(encoding="utf-8"))
        self.assertNotIn("模拟测试文本".encode(), transcript.read_bytes())
        for p in clips:
            self.assertNotIn(b"RIFF", p.read_bytes()[:4])

    async def test_single_session_and_audio(self):
        r, w, ack = await self.connect("local")
        self.assertEqual(ack, b"OK\n")
        _, w2, busy = await self.connect("local")
        self.assertEqual(busy, b"BUSY\n")
        w2.close()
        await w2.wait_closed()
        for i in range(1, 22):
            if i == 2:
                continue
            body = struct.pack("<h", 6000)*1600 if 4 <= i <= 9 else bytes(FRAME)
            w.write(struct.pack(">I", i)+body)
        await w.drain()
        while True:
            item = json.loads(await asyncio.wait_for(r.readline(), 3))
            if item.get("frames") == 20:
                break
        self.assertEqual((item["segments"],item["lost"]),(1,1))
        self.assertEqual(self.lab.audio_seconds, 0)
        w.close()
        await w.wait_closed()
        for _ in range(100):
            if not self.lab.busy:
                break
            await asyncio.sleep(.01)
        summary = self.lab.events[0]
        for field in ("20 帧", "缺 1 帧", "1 段", "最大帧间隔", "回答 0 次"):
            self.assertIn(field, summary)

    async def test_receive_pause_and_reconnect(self):
        r, w, ack = await self.connect("local")
        self.assertEqual(ack, b"OK\n")
        w.write(struct.pack(">I", 1) + bytes(FRAME))
        self.assertEqual(json.loads(await r.readline())["gap_ms"], 0)
        await asyncio.sleep(1.05)
        for i in range(2, 6):
            w.write(struct.pack(">I", i) + bytes(FRAME))
        item = json.loads(await asyncio.wait_for(r.readline(), 3))
        self.assertEqual(item["lost"], 0)
        self.assertGreaterEqual(item["gap_ms"], 1000)
        self.assertIn("接收停顿", self.lab.events[0])
        w.close()
        await w.wait_closed()
        for _ in range(100):
            if not self.lab.busy:
                break
            await asyncio.sleep(.01)
        r, w, ack = await self.connect("local")
        self.assertEqual(ack, b"OK\n")
        w.write(struct.pack(">I", 1) + bytes(FRAME))
        item = json.loads(await asyncio.wait_for(r.readline(), 3))
        self.assertEqual((item["frames"], item["gap_ms"], item["replies"]), (1, 0, 0))
        w.close()
        await w.wait_closed()

    async def test_opt_in_and_private_text(self):
        async def fake(client, key, clip, emit):
            await emit("测试原文", "测试短答")
        with patch("bridge.deepseek", fake):
            r, w, ack = await self.connect("cloud")
            self.assertEqual(ack, b"OK\n")
            for i in range(1, 15):
                body = struct.pack("<h", 4000)*1600 if i < 5 else bytes(FRAME)
                w.write(struct.pack(">I", i)+body)
            await w.drain()
            while True:
                item = json.loads(await asyncio.wait_for(r.readline(), 3))
                if "answer" in item:
                    break
            self.assertEqual(item["answer"], "测试短答")
            w.close()
            await w.wait_closed()
            log = (self.path/"events.log").read_text(encoding="utf-8")
            self.assertIn("已下发唤醒回答", log)
            self.assertNotIn("测试原文", log)
            self.assertNotIn("测试短答", log)
