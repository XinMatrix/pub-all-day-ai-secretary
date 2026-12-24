"""Run a synthetic bidirectional BLE test against the board selected over USB."""
import argparse
import asyncio
import re
import secrets
import struct
import time
from typing import NamedTuple

import serial
from bleak import BleakClient, BleakScanner

import backup
import bench

SERVICE, CONTROL, UP, DOWN = [
    f"8080000{i}-1f3b-489a-99a4-80c612ad73b1" for i in range(4)
]


class Status(NamedTuple):
    version: int
    session: int
    mtu: int
    limit: int
    sent: int
    failed: int
    received: int
    invalid: int
    gaps: int
    late: int
    active: int


def frame(kind, session, seq, stamp):
    return struct.pack("<BBHI", kind, session, seq, stamp & 0xffffffff) + bytes(
        (kind + 7 * session + 13 * seq + 17 * i) & 255 for i in range(8, 68))


def check_frames(messages, session, count):
    if len(messages) != count:
        raise RuntimeError(f"Received {len(messages)} of {count} notifications")
    for seq, (t, data) in enumerate(messages):
        if len(data) != 68 or data != frame(0x80, session, seq, int.from_bytes(data[4:8], "little")):
            raise RuntimeError(f"Invalid upstream payload, session or order at {seq}")


def matches(adv, name):
    return adv.local_name == name and SERVICE in adv.service_uuids


async def read_status(client):
    data = await client.read_gatt_char(CONTROL, use_cached=False)
    result = Status(*struct.unpack("<BB9H", data))
    if result.version != 1:
        raise RuntimeError("Unknown protocol version")
    return result


async def exchange(client, count):
    messages = []
    session = 1 + secrets.randbelow(255)
    await client.start_notify(UP, lambda _, data: messages.append((time.monotonic(), bytes(data))))
    initial = await read_status(client)
    if initial.session or initial.active or initial.mtu < 71:
        raise RuntimeError(f"Session not clean or MTU too small: {initial}")
    await client.write_gatt_char(CONTROL, struct.pack("<BBH", 1, session, count), response=True)
    start = time.monotonic() + .06
    for seq in range(count):
        await asyncio.sleep(max(0., start + .020 * seq - time.monotonic()))
        data = frame(0x81, session, seq, time.monotonic_ns() // 1_000_000)
        await client.write_gatt_char(DOWN, data, response=False)
    await asyncio.sleep(.55)
    await client.write_gatt_char(CONTROL, struct.pack("<BBH", 0, session, 0), response=True)
    result = await read_status(client)
    print(result, "notifications", len(messages))
    check_frames(messages, session, count)
    if (result.session, result.limit, result.sent, result.failed, result.received,
            result.invalid, result.gaps, result.active) != (session, count, count, 0, count, 0, 0, 0):
        raise RuntimeError("Unexpected counts or session state")
    gaps = sorted(1000 * (b[0] - a[0]) for a, b in zip(messages, messages[1:]))
    print(f"PASS both directions {count}/{count} each, notification intervals (ms)"
          f" mean={sum(gaps)/len(gaps):.1f} p95={gaps[int(.95*len(gaps))]:.1f} max={max(gaps):.1f}")


def board(dev):
    for line in bench.command(dev, "ble status"):
        m = re.fullmatch(r"BLE name=(XM80[0-9A-F]{4}) state=([012]) window=([01])", line)
        if m:
            return m.groups()
    raise RuntimeError("Missing BLE report")


async def test(dev, count, rounds):
    bench.command(dev, "ping")
    if not any(x.startswith(("XM80 fw=0.2.0 ", "XM80 fw=0.3.0 ", "XM80 fw=0.4.0 ", "XM80 fw=0.5.0 ")) and "audio=idle wifi=off " in x
               for x in bench.command(dev, "status")):
        raise RuntimeError("Expected 0.2.0 through 0.5.0, idle audio, Wi-Fi off")
    name = board(dev)[0]
    try:
        bench.command(dev, "ble on")
        for index in range(rounds):
            for _ in range(24):
                await asyncio.sleep(.5)
                if board(dev) == (name, "1", "1"):
                    break
            else:
                raise RuntimeError("Board not advertising")
            if index:
                # Check automatic advertising first, then extend the window.
                bench.command(dev, "ble on")
            print(f"Looking for USB-selected board, round {index+1}")
            device = await BleakScanner.find_device_by_filter(
                lambda _, adv: matches(adv, name), timeout=15, service_uuids=[SERVICE])
            if device is None:
                raise RuntimeError("Board advertisement not found")
            async with BleakClient(device, timeout=15, winrt={"use_cached_services": False}) as client:
                if board(dev) != (name, "2", "1") or not client.services.get_service(SERVICE):
                    raise RuntimeError("Connection mismatch")
                await exchange(client, count)
    finally:
        bench.command(dev, "ble off")
        for _ in range(12):
            await asyncio.sleep(.25)
            if board(dev) == (name, "0", "0"):
                break
        else:
            raise RuntimeError("BLE window still active")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", required=True)
    parser.add_argument("--frames", type=int, default=150)
    parser.add_argument("--rounds", type=int, default=2)
    args = parser.parse_args()
    if not 2 <= args.frames <= 3000 or not 1 <= args.rounds <= 10:
        parser.error("Choose 2..3000 frames and 1..10 rounds")
    backup.verify_port(args.port)
    dev = serial.Serial(None, 115200, timeout=.5, write_timeout=1)
    dev.dtr = dev.rts = False
    dev.port = args.port
    with dev:
        time.sleep(2)
        dev.reset_input_buffer()
        asyncio.run(test(dev, args.frames, args.rounds))


if __name__ == "__main__":
    main()
