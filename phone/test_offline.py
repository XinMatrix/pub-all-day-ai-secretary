import asyncio
import os
import struct
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from bridge import Lab
from traffic import VoiceUsage
from voice_codec import Opus


class TrafficTest(unittest.TestCase):
    def test_monthly_accounting(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            counter = VoiceUsage(root)
            counter.add(2)
            counter.add(0)
            counter.add(54, offline=True)
            result = VoiceUsage(root).snapshot()
            self.assertEqual((result["frames"], result["bytes"], result["offline"]), (2, 2, 54))
            counter.stats["month"] = "2000-01"
            self.assertEqual(counter.snapshot()["bytes"], 0)


class RecoveryTest(unittest.IsolatedAsyncioTestCase):
    @unittest.skipUnless(os.name == "nt" and os.environ.get("SECRETARY_OPUS_DLL"), "Windows and libopus")
    async def test_archive_only_retry_and_invalid_sequence(self):
        from pc_archive import Archive, unprotect
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            archive = Archive(root)
            lab = SimpleNamespace(archive=archive, opus=Opus(os.environ["SECRETARY_OPUS_DLL"]),
                                  recovering=False, voice_usage=VoiceUsage(root))
            sent = []
            class Output:
                def write(self, data):
                    sent.append(data)

                async def drain(self):
                    pass

            async def transfer(seq):
                reader = asyncio.StreamReader()
                body = struct.pack(">QHI", 1800000000000, 1, seq) + bytes([3] * 5) + b"\xf8\xff\xfe" * 5
                reader.feed_data(b"c" * 32 + len(body).to_bytes(4, "big") + body)
                reader.feed_eof()
                await Lab.recover_audio(lab, reader, Output())

            for _ in range(2):
                await transfer(1)
                self.assertEqual(sent[-1], b"SAVED " + b"c" * 32 + b"\n")
            with self.assertRaises(ValueError):
                await transfer(3)
            self.assertFalse(lab.recovering)
            clips = list(root.rglob("*.s80"))
            self.assertEqual(len(clips), 1)
            self.assertTrue(unprotect(clips[0].read_bytes()).startswith(b"RIFF"))
            self.assertFalse(list(root.rglob("*.t80")))
