"""0.3.0 hardware exercise. No microphone, headphones, files or audio playback."""
import argparse
import asyncio
import re
import secrets
import struct
import time

import serial
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

import backup
import bench
import ble_test
import board_soak

VOICE = "80800004-1f3b-489a-99a4-80c612ad73b1"
UP, DOWN, CUT, HELLO, RESUME, KEEPALIVE, FINISH = range(1, 8)


class Channel:
    def __init__(self, key, nonce):
        self.box = AESGCM(key)
        self.nonce = nonce
        self.last = -1
        self.hello = False

    def packet(self, kind, seq, body=bytes(60)):
        if kind == HELLO:
            if self.hello or seq != 0:
                raise ValueError("One HELLO per channel")
            self.hello = True
        elif kind not in (DOWN, CUT, RESUME, KEEPALIVE, FINISH, 9) or not self.hello or not self.last < seq < 60000:
            raise ValueError("Invalid type or non-increasing sequence")
        else:
            self.last = seq
        if len(body) != 60:
            raise ValueError("Invalid payload size")
        header = struct.pack("<BBHI", 3, kind, seq, time.monotonic_ns() // 1000000 & 0xffffffff)
        return header + self.box.encrypt(self.nonce + header[:4], body, header)

    def decode(self, packet, expected):
        if len(packet) != 84 or packet[:4] != struct.pack("<BBH", 3, UP, expected):
            raise ValueError("Uplink size, version, type or sequence mismatch")
        return self.box.decrypt(self.nonce + packet[:4], packet[8:], packet[:8])


def authorize(dev, *, headset=False, mode=None):
    # This USB must be trusted. Do not enable serial logging.
    key = secrets.token_bytes(32)
    cmd = "voice live " if headset else "voice bench "
    if mode is not None:
        if mode not in ("auto", "demo", "note"):
            raise ValueError("Unknown capture mode")
        cmd = "voice " + mode + " "
    lines = bench.command(dev, cmd + key.hex())
    for line in lines:
        m = re.fullmatch(r"VOICE nonce=([a-f0-9]{16})", line)
        if m:
            return Channel(key, bytes.fromhex(m[1]))
    raise RuntimeError("No fresh session nonce")


def result(dev):
    end = time.monotonic() + 5
    stats = None
    while time.monotonic() < end:
        line = dev.readline().decode("ascii", errors="replace").strip()
        if line.startswith("VOICE sent="):
            print(line)
            stats = {k: int(v) for k, v in re.findall(r"(\w+)=(\d+)", line)}
        if line.startswith("END voice "):
            print(line)
            if line != "END voice ESP_OK shutdown=ESP_OK" or not stats:
                raise RuntimeError("Unclean session end")
            return stats
    raise RuntimeError("No final counters")


async def exercise(dev, client, challenge):
    frames = asyncio.Queue(maxsize=220)
    await client.start_notify(VOICE, lambda _, packet: frames.put_nowait(bytes(packet)))
    await asyncio.sleep(.25)
    wire = authorize(dev)

    async def send(kind, seq, body=bytes(60)):
        await client.write_gatt_char(VOICE, wire.packet(kind, seq, body), response=False)

    await send(HELLO, 0)
    stamps = []
    for i in range(200):
        packet = await asyncio.wait_for(frames.get(), timeout=3)
        body = wire.decode(packet, i)
        stamps.append(int.from_bytes(packet[4:8], "little"))
        if challenge and i == 71:
            continue
        if challenge and i in (110, 125):
            await send(CUT if i == 110 else RESUME, i)
        else:
            await send(DOWN, i, body)
    stats = await asyncio.to_thread(result, dev)
    expected = dict(sent=200, rx=183 if challenge else 200, bad=0, reject=0,
                    cuts=int(challenge), gap=int(challenge), tx_fail=0, full=0, overflow=0)
    if any(stats[k] != v for k, v in expected.items()):
        raise RuntimeError("Unexpected packet counts or stream errors")
    if stats["starts"] != 1 + int(challenge) or stats["plc"] != int(challenge):
        raise RuntimeError("Unexpected buffering or concealment behavior")
    if (stats["decoded"] < 175 or stats["enc_late"] or stats["mic_peak"] or
            stats["active_frames"] or not stats["dec_peak_us"]):
        raise RuntimeError("Unexpected codec timing or bench state")
    span = (stamps[-1] - stamps[0]) & 0xffffffff
    print("PASS authenticated Opus frames", len(stamps), "span (ms)", span)
    if abs(span - 3980) > 200:
        raise RuntimeError("Board did not keep up with the frame clock")


async def run(dev, challenge):
    bench.command(dev, "ping")
    if not any(x.startswith(("XM80 fw=0.3.0 ", "XM80 fw=0.4.0 ", "XM80 fw=0.5.0 ")) and "audio=idle wifi=off " in x
               for x in bench.command(dev, "status")):
        raise RuntimeError("Expected an idle XM80 0.3.0 to 0.5.0")
    name, mode, _ = ble_test.board(dev)
    if mode == "2":
        raise RuntimeError("Disconnect existing BLE client first")
    try:
        bench.command(dev, "ble on")
        async with board_soak.connect(dev, name) as client:
            await exercise(dev, client, challenge)
    finally:
        bench.command(dev, "ble off")
        await board_soak.state(dev, name, 0, 0)
        bench.command(dev, "voice status")
        board_soak.status(dev)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", required=True)
    parser.add_argument("--challenge", action="store_true", help="omit one frame, cut and resume")
    args = parser.parse_args()
    backup.verify_port(args.port)
    dev = serial.Serial(None, 115200, timeout=.5, write_timeout=1)
    dev.dtr = dev.rts = False
    dev.port = args.port
    with dev:
        time.sleep(2)
        dev.reset_input_buffer()
        asyncio.run(run(dev, args.challenge))
