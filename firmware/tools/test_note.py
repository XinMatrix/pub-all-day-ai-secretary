import secrets
import struct
import unittest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import note_test
from voice_test import Channel


class NoteBoundary(unittest.TestCase):
    def setUp(self):
        key = secrets.token_bytes(32)
        self.salt = secrets.token_bytes(8)
        self.channel = Channel(key, self.salt)
        self.box = AESGCM(key)

    def frame(self, kind, seq, body=bytes(60)):
        header = struct.pack("<BBHI", 3, kind, seq, 0)
        return header + self.box.encrypt(self.salt + header[:4], body, header)

    def test_complete(self):
        self.assertEqual(note_test.unpack(self.channel, self.frame(1, 0), 0), bytes(60))
        self.assertIsNone(note_test.unpack(self.channel, self.frame(8, 1), 1))

    def test_incomplete(self):
        for kind, emitted, observed in [(8, 0, 0), (8, 12, 11), (1, 4, 3), (1, 1, 2)]:
            with self.assertRaises(ValueError):
                note_test.unpack(self.channel, self.frame(kind, emitted), observed)

    def test_bad_terminal(self):
        with self.assertRaises(ValueError):
            note_test.unpack(self.channel, self.frame(8, 1, bytes(range(60))), 1)

    def test_stale_build(self):
        from install import check_release
        raw = bytes(48) + b"0.4.0" + bytes(27)
        with self.assertRaises(RuntimeError):
            check_release(raw)
        check_release(raw + b"echo check voice demo voice auto voice note ")
