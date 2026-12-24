"""Two deliberate presses. USB 'key' substitutes for an unverified headset contact.
Default mode uses test vectors. Never sends data to an application or server.
"""
import argparse
import asyncio
import struct
import time
import serial
import backup
import bench
import ble_test
import board_soak
import voice_test as wire


def unpack(channel, packet, count):
    if len(packet) == 84 and packet[:4] == struct.pack("<BBH", 3, 8, count):
        final = channel.box.decrypt(channel.nonce + packet[:4], packet[8:], packet[:8])
        if not count or final != bytes(60):
            raise ValueError("Invalid note boundary")
        return None
    return channel.decode(packet, count)


async def exercise(dev, client, live, discard):
    data = asyncio.Queue(maxsize=256)
    await client.start_notify(wire.VOICE, lambda _, b: data.put_nowait(bytes(b)))
    await asyncio.sleep(.25)
    if live:
        bench.command(dev, "probe")
    ch = wire.authorize(dev, mode="note" if live else "demo")
    seq = 0

    async def control(kind):
        nonlocal seq
        await client.write_gatt_char(wire.VOICE, ch.packet(kind, seq), response=False)
        seq += 1

    await client.write_gatt_char(wire.VOICE, ch.packet(wire.HELLO, 0), response=False)

    async def heartbeat():
        while True:
            await asyncio.sleep(.6)
            await control(wire.KEEPALIVE)

    async def press(caption):
        if live:
            reply = await asyncio.to_thread(input, caption + " [Enter or x to cancel] ")
            if reply.strip():
                raise RuntimeError("Cancelled")
        if not data.empty():
            raise RuntimeError("Unexpected early transmission")
        bench.command(dev, "key")

    async def state(expected):
        for _ in range(20):
            await asyncio.sleep(.12)
            if any(s.startswith("VOICE state=" + expected + " ")
                   for s in bench.command(dev, "voice status")):
                return
        raise RuntimeError("Missing state " + expected)

    task = asyncio.create_task(heartbeat())
    note = bytearray()
    try:
        await state("armed")
        await press("Start recording")
        await state("recording")
        if not live:
            await asyncio.sleep(4.2)
            await state("recording")
            if not data.empty():
                raise RuntimeError("Data emitted before second press")
            print("PASS still recording after three seconds of zeros, no earlier packets")
            if discard:
                # Finish the keepalive writer before intentionally disconnecting.
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
                bench.command(dev, "ble off")
                await asyncio.sleep(.55)
                if not data.empty():
                    raise RuntimeError("Cancel released a note")
                await state("idle")
                print("PASS cancelled without sending")
                return
        await press("Finish and transfer locally")
        if not live:
            await state("sending")
        count = 0
        while True:
            packet = await asyncio.wait_for(data.get(), timeout=4)
            frame = unpack(ch, packet, count)
            if frame is None:
                break
            note.extend(frame)
            count += 1
            if count > 3000:
                raise RuntimeError("Note exceeds board limit")
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        await control(wire.FINISH)
        stats = await asyncio.to_thread(wire.result, dev)
        if stats["sent"] != count or any(stats[k] for k in ("bad", "reject", "tx_fail", "full")):
            raise RuntimeError("Incomplete delivery")
        if not live and count < 180:
            raise RuntimeError("Pause was truncated")
        print(f"PASS received a complete local note: {count} frames, {count*.02:.2f}s")
    finally:
        note[:] = bytes(len(note))
        note.clear()
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


async def run(dev, live, discard):
    bench.command(dev, "ping")
    if not any(s.startswith("XM80 fw=0.4.0 ") and "audio=idle wifi=off" in s
               for s in bench.command(dev, "status")):
        raise RuntimeError("Expected idle 0.4.0")
    name, mode, _ = ble_test.board(dev)
    if mode == "2":
        raise RuntimeError("Close the existing BLE link")
    try:
        bench.command(dev, "ble on")
        async with board_soak.connect(dev, name) as client:
            await exercise(dev, client, live, discard)
    finally:
        dev.write(b"stop\n")
        await asyncio.sleep(1)
        dev.reset_input_buffer()
        await board_soak.state(dev, name, 0, 0)
        board_soak.status(dev)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", required=True)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--verified-wiring-and-consent", action="store_true")
    modes.add_argument("--discard-test", action="store_true")
    args = parser.parse_args()
    backup.verify_port(args.port)
    dev = serial.Serial(None, 115200, timeout=.5, write_timeout=1)
    dev.dtr = dev.rts = False
    dev.port = args.port
    with dev:
        time.sleep(2)
        dev.reset_input_buffer()
        asyncio.run(run(dev, args.verified_wiring_and_consent, args.discard_test))
