"""Exercise consecutive rounds on one connection without sending audio."""
import argparse
import asyncio
import struct
import time

import serial

import backup
import bench
import ble_test as ble
import board_soak


async def rounds(client):
    messages = []
    await client.start_notify(ble.UP, lambda _, b: messages.append((time.monotonic(), bytes(b))))
    initial = await ble.read_status(client)
    if initial.active or initial.session or initial.mtu < 71:
        raise RuntimeError("Expected a new link with sufficient MTU")
    for session in (1, 2, 3):
        messages.clear()
        count = 50
        await client.write_gatt_char(ble.CONTROL, struct.pack("<BBH", 1, session, count),
                                     response=True)
        start = time.monotonic()
        for seq in range(count):
            await asyncio.sleep(max(0., start + .06 + seq*.02 - time.monotonic()))
            await client.write_gatt_char(
                ble.DOWN, ble.frame(0x81, session, seq, time.monotonic_ns()//1_000_000),
                response=False)
        await asyncio.sleep(.45)
        sending = await ble.read_status(client)
        if sending.session != session or not sending.active:
            raise RuntimeError("Run not active before stop")
        if session == 1:
            # No explicit stop. Let the board end the run on its own.
            await asyncio.sleep(2.6)
        elif session == 2:
            await client.stop_notify(ble.UP)
        else:
            await client.write_gatt_char(ble.CONTROL, struct.pack("<BBH", 0, session, 0),
                                         response=True)
        stopped = await ble.read_status(client)
        print(stopped, "notifications", len(messages))
        ble.check_frames(messages, session, count)
        if stopped != ble.Status(1, session, initial.mtu, count, count, 0, count, 0, 0, 0, 0):
            raise RuntimeError("Session counters or stop incorrect")
        if session == 2:
            await client.start_notify(ble.UP, lambda _, b: messages.append((time.monotonic(), bytes(b))))
    print("PASS same connection: expiry, unsubscribe, resubscribe and explicit stop")


async def test(dev):
    bench.command(dev, "ping")
    board_soak.status(dev)
    name, mode, window = ble.board(dev)
    if mode == "2":
        raise RuntimeError("Disconnect existing BLE client first")
    try:
        bench.command(dev, "ble on")
        async with board_soak.connect(dev, name) as client:
            await rounds(client)
            if ble.board(dev) != (name, "2", "1"):
                raise RuntimeError("Lost original connection")
    finally:
        bench.command(dev, "ble off")
        await board_soak.state(dev, name, 0, 0)
        board_soak.status(dev)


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
        asyncio.run(test(device))
