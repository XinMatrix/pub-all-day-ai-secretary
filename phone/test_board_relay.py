"""Synthetic board-control tests. The normal phone stream handles dialogue."""
import asyncio
import base64
import os
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import headset_link
from board_usb import Board


class Protocol(unittest.TestCase):
    def test_link_only_on_supported_firmware(self):
        for version, mode in [("0.5.1", b"voice live "), ("0.5.2", b"voice link ")]:
            board = Board("fake")
            board.dev = Mock()
            board.dev.readline.side_effect = [
                b"BLE name=XM80ABCD state=2 window=1\n", b"RESULT ESP_OK\n",
                f"XM80 fw={version} chip=esp32s3 cores=2 flash_read=ESP_OK audio=idle wifi=off reset=1\n".encode(),
                b"RESULT ESP_OK\n", b"ACK 0x1a; test\n", b"RESULT ESP_OK\n",
                b"VOICE nonce=0011223344556677\n", b"RESULT ESP_OK\n"]
            board.audio_device("XM80ABCD")
            self.assertTrue(board.dev.write.call_args.args[0].startswith(mode))

    def test_renewal_does_not_ignore_dropped_data(self):
        board = Board("fake")
        board.lines = lambda _: iter(["VOICE sent=1252 rx=0 bad=0 reject=0 gap=0 tx_fail=0 full=1 overflow=0",
                                      "END voice ESP_OK shutdown=ESP_OK"])
        with self.assertRaises(ValueError):
            board.renew()
        self.assertEqual(board.renew_phase, "传输计数")

    def test_usb_authorization_and_shutdown(self):
        board = Board("fake")
        board.dev = Mock()
        board.owned = True
        board.dev.readline.side_effect = [
            b"BLE name=XM80ABCD state=2 window=1\n", b"RESULT ESP_OK\n",
            b"XM80 fw=0.5.1 chip=esp32s3 cores=2 flash_read=ESP_OK psram=1 audio=idle wifi=off reset=1\n",
            b"RESULT ESP_OK\n", b"ACK 0x1a; address only.\n", b"RESULT ESP_OK\n",
            b"VOICE nonce=0011223344556677\n", b"RESULT ESP_OK\n",
            b"VOICE sent=311 rx=0 reject=0 bad=0 gap=0 ", b"tx_fail=0 full=0 overflow=0\n",
            b"END voice ESP_OK shutdown=ESP_OK\n", b"RESULT ESP_OK\n",
            b"BLE name=XM80ABCD state=0 window=0\n", b"RESULT ESP_OK\n",
            b"XM80 fw=0.5.1 chip=esp32s3 cores=2 flash_read=ESP_OK psram=1 audio=idle wifi=off reset=1\n",
            b"RESULT ESP_OK\n"]
        board.audio_device("XM80ABCD")
        self.assertEqual(board.result(0)["sent"], 311)
        board.close()
        commands = [call.args[0].split()[0] for call in board.dev.write.call_args_list]
        self.assertEqual(commands, [b"ble", b"status", b"probe", b"voice", b"stop", b"ble", b"status"])
        board.dev.close.assert_called_once()

    def test_wrong_target_never_arms(self):
        board = Board("fake")
        board.dev = Mock()
        board.dev.readline.side_effect = [b"BLE name=XM80ABCD state=2 window=1\n", b"RESULT ESP_OK\n"]
        with self.assertRaises(ValueError):
            board.audio_device("XM80FFFF")
        board.close()
        board.dev.write.assert_called_once_with(b"ble status\n")

    def test_cycle_report_is_fixed_and_counts_partial_lines(self):
        board = Board("fake")
        board.dev = Mock()
        board.dev.readline.side_effect = [b"HP link=cold\n", b"HP link=w", b"arm\n",
                                          b"HP link=other\n", b"RESULT ESP_OK\n"]
        board.command("stop")
        self.assertEqual(board.output_counts, {"cold": 1, "warm": 1})

    def test_counters(self):
        for bad in ("reject=1","gap=1","rx=1","starts=0","decoded=5","tx_fail=1","full=1","overflow=1"):
            board = Board("fake")
            board.lines = lambda _: iter(["VOICE sent=90 rx=25 starts=1 decoded=28 bad=0 reject=0 gap=0 "
                                         "tx_fail=0 full=0 overflow=0 "+bad, "END voice ESP_OK shutdown=ESP_OK"])
            with self.assertRaises(ValueError):
                board.result(25)


class Link(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.lab = SimpleNamespace(busy=False, updating=False, stop=asyncio.Event(),
                                   note=Mock(), headset_link=None, connection=None)
        self.reader = asyncio.StreamReader()
        self.events = []
        self.connect = True
        self.writer = SimpleNamespace(write=self.write, drain=AsyncMock(), is_closing=lambda:False)
        self.usb = Mock()
        self.usb.last_stats = {}
        self.usb.open.return_value = 'XM80ABCD'
        self.usb.audio_device.side_effect = lambda name:os.urandom(40)
        for p in (patch.dict(os.environ, XM80_PORT='fake'), patch('headset_link.Board', return_value=self.usb)):
            p.start()
            self.addCleanup(p.stop)

    def write(self, data):
        self.events.append(data)
        if data.startswith(b'BOARD') and self.connect:
            self.lab.connection = object()
            self.lab.busy = True

    async def run_link(self, payload, check=False):
        self.reader.feed_data(payload)
        self.reader.feed_eof()
        # Simulate an open socket until the test data has actually been consumed.
        await headset_link.serve(self.lab, self.reader, self.writer, check)

    async def test_control_is_not_voice(self):
        await self.run_link(b'ARQ')
        self.assertEqual(self.usb.audio_device.call_count, 2)
        self.usb.renew.assert_called_once()
        self.assertEqual(len(self.events), 3)
        self.assertNotEqual(self.events[1], self.events[2])
        for event in self.events[1:]:
            self.assertEqual(len(base64.b64decode(event[5:])), 40)
        self.assertTrue(self.lab.busy)
        self.usb.close.assert_called_once()
        self.assertIsNone(self.lab.headset_link)

    async def test_no_audio_without_phone_stream(self):
        self.connect = False
        await self.run_link(b'A')
        self.usb.audio_device.assert_not_called()
        self.usb.close.assert_called_once()

    async def test_standby_keeps_control_only(self):
        self.connect = False
        await self.run_link(b'PPP')
        self.assertEqual(self.usb.standby.call_count, 3)
        self.assertEqual(self.events[1:], [b'READY\n']*3)
        self.usb.audio_device.assert_not_called()
        self.usb.close.assert_called_once()
        self.assertIsNone(self.lab.headset_link)

    async def test_standby_needs_separate_stream(self):
        self.connect = False
        await self.run_link(b'PA')
        self.usb.standby.assert_called_once()
        self.usb.audio_device.assert_not_called()

    async def test_standby_promotes_same_connection(self):
        await self.run_link(b'PPARQ')
        self.usb.open.assert_called_once()
        self.assertEqual(self.usb.standby.call_count, 2)
        self.assertEqual(self.usb.audio_device.call_count, 2)
        self.usb.renew.assert_called_once()
        self.usb.close.assert_called_once()

    async def test_check_never_arms(self):
        self.connect = False
        await self.run_link(bytes([0,68]), True)
        self.usb.audio_device.assert_not_called()
        self.usb.connected.assert_called_once()
        self.assertEqual(self.events[-1], b'DONE'+bytes([10]))

    async def test_disconnect(self):
        await self.run_link(b'')
        self.usb.audio_device.assert_not_called()
        self.usb.close.assert_called_once()

    async def test_busy(self):
        self.lab.busy = True
        await self.run_link(b'A')
        self.usb.open.assert_not_called()
        self.assertTrue(self.lab.busy)

    async def test_bad_renewal(self):
        self.usb.renew.side_effect = ValueError()
        await self.run_link(b'ARQ')
        self.usb.audio_device.assert_called_once()
        self.usb.close.assert_called_once()
