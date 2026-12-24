import secrets
import struct
import unittest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from voice_test import Channel, HELLO, DOWN, UP, CUT, RESUME


class Wire(unittest.TestCase):
    def setUp(self):
        self.key = secrets.token_bytes(32)
        self.nonce = secrets.token_bytes(8)
        self.link = Channel(self.key, self.nonce)

    def test_hello_once(self):
        with self.assertRaises(ValueError):
            self.link.packet(DOWN, 0)
        self.assertEqual(len(self.link.packet(HELLO, 0)), 84)
        with self.assertRaises(ValueError):
            self.link.packet(HELLO, 0)

    def test_order(self):
        self.link.packet(HELLO, 0)
        self.link.packet(DOWN, 0)
        self.link.packet(CUT, 1)
        self.link.packet(RESUME, 2)
        with self.assertRaises(ValueError):
            self.link.packet(DOWN, 1)
        with self.assertRaises(ValueError):
            self.link.packet(DOWN, 3, bytes(61))

    def test_inbound(self):
        header = struct.pack("<BBHI", 3, UP, 21, 42)
        body = bytes(range(60))
        encrypted = AESGCM(self.key).encrypt(self.nonce + header[:4], body, header)
        self.assertEqual(self.link.decode(header + encrypted, 21), body)
        with self.assertRaises(ValueError):
            self.link.decode(header + encrypted, 22)

    def test_fields(self):
        self.link.packet(HELLO, 0)
        for kind in (DOWN, CUT, RESUME):
            msg = self.link.packet(kind, kind)
            self.assertEqual(msg[:4], struct.pack("<BBH", 3, kind, kind))
            self.assertEqual(len(msg), 84)
            self.assertEqual(AESGCM(self.key).decrypt(
                self.nonce + msg[:4], msg[8:], msg[:8]), bytes(60))

class Clip(unittest.IsolatedAsyncioTestCase):
    async def test_only_first_clip_returned(self):
        import asyncio
        from unittest.mock import AsyncMock
        import headset_test
        from voice_test import KEEPALIVE, FINISH
        key = secrets.token_bytes(32)
        salt = secrets.token_bytes(8)
        codec = Channel(key, salt)
        codec.packet(HELLO, 0)
        client = AsyncMock()
        queue = asyncio.Queue()
        for i in range(340):
            h = struct.pack("<BBHI", 3, UP, i, i*20)
            payload = bytes([i % 256])*60
            queue.put_nowait(h + AESGCM(key).encrypt(salt + h[:4], payload, h))
        await headset_test.return_clip(client, codec, queue)
        calls = client.write_gatt_char.await_args_list
        self.assertEqual(len(calls), 157)
        for seq, call in enumerate(calls):
            msg = call.args[1]
            kind = KEEPALIVE if seq < 6 else (FINISH if seq == 156 else DOWN)
            self.assertEqual(msg[:4], struct.pack("<BBH", 3, kind, seq))
            plain = AESGCM(key).decrypt(salt + msg[:4], msg[8:], msg[:8])
            self.assertEqual(plain, bytes([seq-6])*60 if kind == DOWN else bytes(60))
