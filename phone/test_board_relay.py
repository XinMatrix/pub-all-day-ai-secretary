"""No serial port, physical microphone, model or external service required."""
import asyncio
import base64
import datetime
import math
import os
import struct
import unittest
from array import array
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

import board_audio
import board_relay
from board_usb import Board, Channel
from conversation import direct_reply
from voice_codec import Opus


def fixture(frames):
    key, prefix = os.urandom(32), os.urandom(8)
    box = AESGCM(key)
    def packet(i, p):
        h = struct.pack("<BBHI", 3, 1, i, i*20)
        return h + box.encrypt(prefix + h[:4], p, h)
    return Channel(key, prefix), b''.join(packet(i, p) for i, p in enumerate(frames))


class Protocol(unittest.TestCase):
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
        board.authorize("XM80ABCD")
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
            board.authorize("XM80FFFF")
        board.close()
        board.dev.write.assert_called_once_with(b"ble status\n")

    def test_local_calendar(self):
        for i, label in enumerate("五六日一二三四"):
            t = datetime.datetime(2026, 12, 25) + datetime.timedelta(days=i)
            self.assertEqual(direct_reply("请问，今天是星期几？", t).reply, "今天是星期"+label+"。")
        for s in ("明天星期几", "提醒我今天星期几", "今天星期几，帮我定闹钟", "把今天星期几记下来"):
            self.assertIsNone(direct_reply(s))

    def test_wire(self):
        frames = [os.urandom(60) for _ in range(310)]
        c, data = fixture(frames)
        self.assertEqual(len(c.capture()), 15*84)
        self.assertEqual(c.decode(data), frames)
        with self.assertRaises(ValueError):
            c.capture()
        with self.assertRaises(InvalidTag):
            c.decode(data[:-1]+bytes([data[-1]^1]))
        for bad in (data[84:], data[84:168]+data[84:], data+b'X'):
            with self.assertRaises(ValueError):
                c.decode(bad)
        self.assertEqual(len(Channel(os.urandom(32), os.urandom(8)).playback(frames[:302])), 305*84)

    def test_counters(self):
        for bad in ("reject=1","gap=1","rx=1","starts=0","decoded=5","tx_fail=1","full=1","overflow=1"):
            board = Board("fake")
            board.lines = lambda _: iter(["VOICE sent=90 rx=25 starts=1 decoded=28 bad=0 reject=0 gap=0 "
                                         "tx_fail=0 full=0 overflow=0 "+bad, "END voice ESP_OK shutdown=ESP_OK"])
            with self.assertRaises(ValueError):
                board.result(25)

    @unittest.skipUnless(os.getenv('SECRETARY_OPUS_DLL'), 'local Opus DLL required')
    def test_audio(self):
        opus = Opus(os.environ['SECRETARY_OPUS_DLL'])
        voice = array('h', (int(1700*math.sin(.19*i)) for i in range(32000))).tobytes()
        packets = board_audio.encode(opus, voice, 20)
        self.assertEqual(len(packets), 102)
        silence = packets[-1]
        self.assertIsNone(board_audio.question(opus, [silence]*310))
        self.assertEqual(len(board_audio.question(opus, [silence]*110 + packets + [silence]*98)), 128000)
        for value in (21,-13):
            with self.assertRaises(ValueError):
                board_audio.encode(opus, voice, value)


class Relay(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.lab = SimpleNamespace(busy=False, updating=False, key=True, opus=True, stop=asyncio.Event(),
                                   note=Mock(), cloud_session=Mock())
        self.reader = asyncio.StreamReader()
        self.sent = []
        self.writer = SimpleNamespace(write=self.write, drain=AsyncMock(), is_closing=lambda: False)
        self.board = Mock()
        self.board.open.return_value = "XM80ABCD"
        self.board.result.return_value = dict(rx=3, plc=3)
        self.frames = [os.urandom(60) for _ in range(310)]
        self.ch, self.data = fixture(self.frames)
        self.board.authorize.side_effect = [self.ch, Channel(os.urandom(32), os.urandom(8))]
        self.answer = AsyncMock(return_value=self.frames[:3])
        for p in (patch.dict(os.environ, XM80_PORT='fake'), patch('board_relay.Board', return_value=self.board),
                  patch('board_audio.question', return_value=bytes(128000)), patch('board_audio.answer', self.answer)):
            p.start()
            self.addCleanup(p.stop)

    def write(self, p):
        self.sent.append(p.split()[0])
        if p.startswith(b'CAP '):
            self.reader.feed_data(self.data)
        if p.startswith(b'PLAY '):
            self.assertEqual(len(base64.b64decode(p[5:])), 6*84)
            self.reader.feed_data(b'F')
        if p == b'DONE\n':
            self.reader.feed_data(b'D')

    async def turn(self, speak=True, gain=32):
        self.reader.feed_data(bytes([gain]))
        await board_relay.serve(self.lab, self.reader, self.writer, speak, None, None)

    async def test_question(self):
        await self.turn()
        self.assertEqual(self.sent, [b'BOARD', b'CAP', b'PLAY', b'DONE'])
        self.assertEqual(self.lab.metrics['replies'], 1)
        self.assertEqual(self.board.authorize.call_count, 2)
        self.assertEqual(self.answer.await_count, 1)
        self.board.close.assert_called_once()
        self.assertFalse(self.lab.busy)

    async def test_no_mic_check(self):
        await self.turn(False, 0)
        self.assertEqual(self.sent, [b'BOARD', b'DONE'])
        self.board.authorize.assert_not_called()
        self.answer.assert_not_awaited()

    async def test_bad_input(self):
        self.data = bytes(310*84)
        await self.turn()
        self.assertEqual(self.sent[-1], b'ERR')
        self.answer.assert_not_awaited()
        self.board.close.assert_called_once()

    async def test_volume(self):
        await self.turn(gain=33)
        self.board.authorize.assert_not_called()

    async def test_no_cloud_for_silence(self):
        with patch('board_audio.question', return_value=None):
            await self.turn()
        self.answer.assert_not_awaited()
        self.assertEqual(self.sent, [b'BOARD', b'CAP', b'ERR'])

    async def test_disconnect(self):
        self.reader.feed_eof()
        await board_relay.serve(self.lab, self.reader, self.writer, True, None, None)
        self.board.close.assert_called_once()
        self.answer.assert_not_awaited()

    async def test_exclusive(self):
        self.lab.busy = True
        await self.turn()
        self.assertEqual(self.sent, [b'BUSY'])
        self.board.open.assert_not_called()
        self.assertTrue(self.lab.busy)

    async def test_disconnect_during_answer(self):
        async def hang(*args):
            self.reader.feed_eof()
            await asyncio.sleep(50)
        self.answer.side_effect = hang
        await asyncio.wait_for(self.turn(), 2)
        self.assertNotIn(b'PLAY', self.sent)
        self.assertEqual(self.answer.await_count, 1)
        self.assertFalse(self.lab.busy)
