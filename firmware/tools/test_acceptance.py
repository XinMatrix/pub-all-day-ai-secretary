"""Offline checks for USB board selection and extended acceptance."""
import unittest
from unittest.mock import patch

import board_soak
from test_desk import Port


STATUS = ("XM80 fw=0.2.0 chip=esp32s3 cores=2 flash=16777216 flash_read=ESP_OK "
          "psram=8388608 free=8500000 audio=idle wifi=off reset=1")


class Acceptance(unittest.TestCase):
    def test_identity(self):
        with patch("board_soak.bench.command", return_value=[STATUS]):
            self.assertEqual(board_soak.status(None), 8500000)

    def test_mismatch(self):
        for key in ("fw=0.2.0", "flash=16777216", "psram=8388608", "audio=idle", "wifi=off"):
            with self.subTest(key=key), patch("board_soak.bench.command",
                                             return_value=[STATUS.replace(key, "?")]):
                with self.assertRaises(RuntimeError):
                    board_soak.status(None)

    def test_serial_order(self):
        dev = Port(["PONG XM80", "RESULT ESP_OK"]*10)
        board_soak.pings(dev, 10)
        self.assertEqual(dev.sent, [b"ping\n"]*10)
        with self.assertRaises(RuntimeError):
            board_soak.pings(Port(["RESULT ESP_OK", "PONG XM80"]), 1)


class Observation(unittest.IsolatedAsyncioTestCase):
    async def test_exact_state(self):
        reports = [("XM800000", "0", "0"), ("XM80FFFF", "0", "1"), ("XM80FFFF", "0", "0")]
        with patch("board_soak.ble.board", side_effect=reports) as report, \
                patch("board_soak.asyncio.sleep"):
            await board_soak.state(None, "XM80FFFF", 0, 0)
            self.assertEqual(report.call_count, 3)

    async def test_timeout(self):
        with self.assertRaises(RuntimeError):
            await board_soak.state(None, "XM80FFFF", 1, 1, seconds=0)
