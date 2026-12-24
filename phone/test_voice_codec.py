"""Voice framing and optional integration with a locally built libopus."""
import asyncio
import os
import struct
import unittest

from trusted_phone import MODES, VOICE_MODES
from voice_codec import Decoder, Opus


def stream(payload):
    r = asyncio.StreamReader()
    r.feed_data(payload)
    r.feed_eof()
    return r


class VoiceFraming(unittest.IsolatedAsyncioTestCase):
    def test_modes(self):
        self.assertEqual({m[6:] for m in MODES if m.startswith(b"opus1/")}, VOICE_MODES)
        self.assertNotIn(b"opus1/text/1", MODES)
        self.assertNotIn(b"opus1/check/1", MODES)

    async def test_invalid_lengths_before_decode(self):
        # No library needed: framing errors must be detected before native decoding.
        decoder = object.__new__(Decoder)
        with self.assertRaises(ValueError):
            await decoder.read(stream(bytes(4) + b"\1\1\0\1\1"))
        with self.assertRaises(asyncio.IncompleteReadError):
            await decoder.read(stream(bytes(4) + b"\xff" * 5 + bytes(1274)))
        with self.assertRaises(asyncio.IncompleteReadError):
            await decoder.read(stream(bytes(8)))

    @unittest.skipUnless(os.environ.get("SECRETARY_OPUS_DLL"), "set SECRETARY_OPUS_DLL to test libopus")
    async def test_real_decoder_keeps_controls_and_boundaries(self):
        decoder = Opus(os.environ["SECRETARY_OPUS_DLL"]).decoder()
        # One standard 20 ms silence packet per slot.
        data = b"\3" * 5 + b"\xf8\xff\xfe" * 5
        flags = (0x80000001, 0x40000002, 0x10100003, 0x20000004)
        reader = stream(b"".join(struct.pack(">I", value) + data for value in flags))
        for value in flags:
            packet, wire_bytes = await decoder.read(reader)
            self.assertEqual(wire_bytes, 24)
            self.assertEqual(len(packet), 3204)
            self.assertEqual(struct.unpack(">I", packet[:4])[0], value)
        self.assertTrue(reader.at_eof())
        with self.assertRaises(ValueError):
            await decoder.read(stream(bytes(4) + b"\1" * 5 + b"\xff" * 5))
