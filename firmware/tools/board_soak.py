"""Extended hardware acceptance for an isolated XM80 0.2.0/0.3.0 USB board."""
import argparse
import asyncio
import re
import struct
import time
from contextlib import asynccontextmanager

import serial
from bleak import BleakClient, BleakScanner

import backup
import bench
import ble_test as ble


def status(dev):
    for line in bench.command(dev, "status"):
        match = re.fullmatch(
            r"XM80 fw=0\.[2345]\.0 chip=esp32s3 cores=2 flash=16777216 flash_read=ESP_OK "
            r"psram=8388608 free=(\d+) audio=idle wifi=off reset=\d+", line)
        if match:
            return int(match[1])
    raise RuntimeError("Check target, memory, audio or Wi-Fi state")


def pings(dev, count):
    for _ in range(count):
        dev.write(b"ping\n")
        if dev.readline().strip() != b"PONG XM80" or dev.readline().strip() != b"RESULT ESP_OK":
            raise RuntimeError("Unexpected serial response")


def reset(dev):
    dev.rts = True
    time.sleep(.12)
    dev.reset_input_buffer()
    dev.rts = False
    start = time.monotonic()
    while time.monotonic() - start < 8:
        if dev.readline().startswith(b"READY XM80"):
            elapsed = time.monotonic() - start
            status(dev)
            return elapsed
    raise RuntimeError("Not ready after RTS reset")


async def state(dev, name, mode, window, seconds=12):
    started = time.monotonic()
    while time.monotonic() - started < seconds:
        await asyncio.sleep(.35)
        if ble.board(dev) == (name, str(mode), str(window)):
            return time.monotonic() - started
    raise RuntimeError("Unexpected BLE state")


@asynccontextmanager
async def connect(dev, name):
    wait = await state(dev, name, 1, 1)
    print(f"Advertising observed after {wait:.2f}s")
    device = await BleakScanner.find_device_by_filter(
        lambda _, adv: ble.matches(adv, name), timeout=12, service_uuids=[ble.SERVICE])
    if device is None:
        raise RuntimeError("USB-selected board not found")
    async with BleakClient(device, timeout=15, winrt={"use_cached_services": False}) as client:
        if ble.board(dev) != (name, "2", "1") or not client.services.get_service(ble.SERVICE):
            raise RuntimeError("Unexpected board or service")
        yield client


async def interrupt(dev, name):
    # Exercise local cancellation while notifications are still in progress.
    async with connect(dev, name) as client:
        messages = []
        await client.start_notify(ble.UP, lambda _, b: messages.append((time.monotonic(), bytes(b))))
        await client.write_gatt_char(ble.CONTROL, struct.pack("<BBH", 1, 19, 3000), response=True)
        await asyncio.sleep(1)
        running = await ble.read_status(client)
        if not running.active or not 0 < running.sent < 3000:
            raise RuntimeError("No active run to interrupt")
        ble.check_frames(messages, 19, len(messages))
        if not messages:
            raise RuntimeError("Notifications not observed")
        bench.command(dev, "ble off")
        elapsed = await state(dev, name, 0, 0)
        print(f"PASS stop during transfer, {running.sent} submitted, idle observed {elapsed:.2f}s")
    pings(dev, 20)


async def monitor(dev, name, seconds):
    for _ in range(seconds):
        await asyncio.sleep(1)
        await asyncio.to_thread(pings, dev, 5)
    if ble.board(dev) != (name, "2", "1"):
        raise RuntimeError("Lost board during concurrent traffic")
    print(f"PASS {seconds*5} concurrent USB round trips")


async def soak(dev, name):
    # Use just one window. No refresh on disconnect, reconnect or new session.
    started = time.monotonic()
    bench.command(dev, "ble on")
    samples = []
    for _ in range(2):
        async with connect(dev, name) as client:
            samples.append(status(dev))
            await asyncio.gather(ble.exchange(client, 3000), monitor(dev, name, 55))
            samples.append(status(dev))
    print("Connected free heap (bytes)", samples)
    await state(dev, name, 1, 1)
    remaining = 179 - (time.monotonic() - started)
    if remaining < 0:
        raise RuntimeError("Insufficient time to check window")
    await asyncio.sleep(remaining)
    if ble.board(dev) != (name, "1", "1"):
        raise RuntimeError("Window closed early")
    await state(dev, name, 0, 0, seconds=4)
    print(f"PASS automatic expiry observed at {time.monotonic()-started:.2f}s")
    status(dev)


async def run(dev):
    bench.command(dev, "ping")
    status(dev)
    if ble.board(dev)[1] == "2":
        raise RuntimeError("Disconnect existing BLE client first")
    try:
        times = []
        for _ in range(5):
            times.append(reset(dev))
            pings(dev, 100)
        print("PASS five resets, 500 pings, readiness seconds", [round(t, 3) for t in times])
        name = ble.board(dev)[0]
        await interrupt(dev, name)
        await soak(dev, name)
    finally:
        bench.command(dev, "ble off")
        await state(dev, ble.board(dev)[0], 0, 0)
        status(dev)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", required=True)
    port = parser.parse_args().port
    backup.verify_port(port)
    device = serial.Serial(None, 115200, timeout=.5, write_timeout=1)
    device.dtr = device.rts = False
    device.port = port
    with device:
        time.sleep(2)
        device.reset_input_buffer()
        asyncio.run(run(device))
