import unittest
from types import SimpleNamespace

import ble_test as ble


class BleTests(unittest.TestCase):
    def setUp(self):
        self.frames = [(i/50, ble.frame(0x80, 2, i, 100 + 20*i)) for i in range(3)]

    def test_wire_format(self):
        msg = ble.frame(0x81, 1, 2, 2**32 + 7)
        self.assertEqual(len(msg), 68)
        self.assertEqual(msg[:10], bytes.fromhex("81 01 02 00 07 00 00 00 2a 3b"))
        ble.check_frames(self.frames, 2, 3)

    def test_direction(self):
        self.frames[0] = (0, ble.frame(0x81, 2, 0, 100))
        with self.assertRaises(RuntimeError):
            ble.check_frames(self.frames, 2, 3)

    def test_session(self):
        with self.assertRaises(RuntimeError):
            ble.check_frames(self.frames, 3, 3)

    def test_loss_and_duplicates(self):
        for entries in (self.frames[:2], self.frames[::-1], [self.frames[0]]*3):
            with self.assertRaises(RuntimeError):
                ble.check_frames(entries, 2, 3)

    def test_damage(self):
        for raw in (b"", bytes(67), bytes(69), self.frames[0][1][:67] + b"\x00"):
            with self.assertRaises(RuntimeError):
                ble.check_frames([(0, raw)], 2, 1)

    def test_both_filters_required(self):
        adv = SimpleNamespace(local_name="XM80ABCD", service_uuids=[ble.SERVICE])
        self.assertTrue(ble.matches(adv, "XM80ABCD"))
        self.assertFalse(ble.matches(adv, "XM80ABCE"))
        adv.service_uuids = []
        self.assertFalse(ble.matches(adv, "XM80ABCD"))
