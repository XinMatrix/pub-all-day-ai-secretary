import secrets
import struct
import unittest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from note_receiver import Receiver, MAX_FRAMES
from voice_test import Channel


class NoteBoundary(unittest.TestCase):
    def setUp(self):
        key = secrets.token_bytes(32)
        self.salt = secrets.token_bytes(8)
        self.channel = Channel(key, self.salt)
        self.box = AESGCM(key)
        self.rx = Receiver(self.channel)

    def frame(self, kind, seq, body=bytes(60)):
        header = struct.pack("<BBHI", 3, kind, seq, 0)
        return header + self.box.encrypt(self.salt + header[:4], body, header)

    def test_complete(self):
        self.assertFalse(self.rx.accept(self.frame(1, 0)))
        self.assertTrue(self.rx.accept(self.frame(8, 1)))
        self.assertFalse(self.rx.accept(self.frame(8, 1)))
        self.assertEqual(len(self.rx.audio), 60)

    def test_incomplete(self):
        for kind, seq in [(8, 0), (8, 12), (1, 32), (1, MAX_FRAMES)]:
            with self.assertRaises(ValueError):
                self.rx.accept(self.frame(kind, seq))

    def test_bad_terminal(self):
        self.rx.accept(self.frame(1, 0))
        with self.assertRaises(ValueError):
            self.rx.accept(self.frame(8, 1, bytes(range(60))))

    def test_hole_and_reordering(self):
        self.rx.accept(self.frame(1, 0))
        self.rx.accept(self.frame(1, 2, bytes([2])*60))
        self.assertEqual(struct.unpack("<HI54x", self.rx.ack()), (1, 2))
        with self.assertRaises(ValueError):
            self.rx.accept(self.frame(8, 3))
        self.rx.accept(self.frame(1, 1, bytes([1])*60))
        self.assertEqual(struct.unpack("<HI54x", self.rx.ack()), (3, 0))
        self.assertTrue(self.rx.accept(self.frame(8, 3)))
        self.assertEqual(self.rx.audio, bytes(60)+bytes([1])*60+bytes([2])*60)

    def test_duplicates(self):
        for i in (1, 1, 0, 0, 1):
            self.rx.accept(self.frame(1, i))
        self.assertEqual(self.rx.base, 2)
        self.assertEqual(self.rx.duplicates, 3)
        self.assertTrue(self.rx.accept(self.frame(8, 2)))
        with self.assertRaises(ValueError):
            self.rx.accept(self.frame(1, 2))

    def test_clear_after_cancel(self):
        for i in (0, 2):
            self.rx.accept(self.frame(1, i))
        self.rx.wipe()
        self.assertFalse(self.rx.pending)
        self.assertFalse(self.rx.audio)

    def test_full_length(self):
        for i in range(MAX_FRAMES):
            self.rx.accept(self.frame(1, i))
        self.assertEqual(len(self.rx.audio), 900000)
        self.assertTrue(self.rx.accept(self.frame(8, 15000)))

    def test_protocol_update(self):
        from install import check_release
        header = bytes(48) + b"0.5.0" + bytes(27)
        with self.assertRaises(RuntimeError):
            check_release(header + b"echo check voice demo voice auto voice note ")
        check_release(header + b"echo check voice demo voice auto voice note level check key down key up HEALTH outcome=")

    def test_stale_build(self):
        from install import check_release
        raw = bytes(48) + b"0.4.0" + bytes(27)
        with self.assertRaises(RuntimeError):
            check_release(raw)
        check_release(raw + b"echo check voice demo voice auto voice note ")
