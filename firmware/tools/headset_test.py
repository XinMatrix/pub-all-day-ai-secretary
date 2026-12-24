"""Optional WM8960 test after physical verification and local level/replay tests.

No live monitoring. Record one bounded clip in RAM and return only that clip.
Keep the headset off the ears for the first playback.
"""
import argparse
import asyncio
import time
import serial
import backup
import bench
import ble_test
import board_soak
import voice_test as wire


async def return_clip(client, channel, queue):
    clip = []
    tx = 0
    try:
        for i in range(340):
            raw = await asyncio.wait_for(queue.get(), timeout=2)
            packet = channel.decode(raw, i)
            if i < 150:
                clip.append(bytearray(packet))
                if i % 25 == 0:
                    await client.write_gatt_char(wire.VOICE, channel.packet(wire.KEEPALIVE, tx),
                                                 response=False)
                    tx += 1
            elif i < 300:
                if i == 150:
                    print("Returning the previous 3 seconds only")
                await client.write_gatt_char(
                    wire.VOICE, channel.packet(wire.DOWN, tx, bytes(clip[i-150])), response=False)
                tx += 1
        await client.write_gatt_char(wire.VOICE, channel.packet(wire.FINISH, tx), response=False)
    finally:
        for frame in clip:
            frame[:] = bytes(len(frame))
        clip.clear()


async def test(dev, auto=False):
    bench.command(dev, "ping")
    if not any(x.startswith(("XM80 fw=0.3.0 ", "XM80 fw=0.4.0 ", "XM80 fw=0.5.0 ")) and "audio=idle wifi=off " in x
               for x in bench.command(dev, "status")):
        raise RuntimeError("Expected idle 0.3.0 to 0.5.0")
    name, mode, _ = ble_test.board(dev)
    if mode == "2":
        raise RuntimeError("An existing BLE client is connected")
    try:
        bench.command(dev, "ble on")
        async with board_soak.connect(dev, name) as client:
            data = asyncio.Queue(maxsize=100)
            await client.start_notify(wire.VOICE, lambda _, b: data.put_nowait(bytes(b)))
            await asyncio.sleep(.25)
            bench.command(dev, "probe")
            channel = wire.authorize(dev, headset=True, mode="auto" if auto else None)
            print("Speak a short phrase after the board starts. First playback off ears.")
            await client.write_gatt_char(wire.VOICE, channel.packet(wire.HELLO, 0), response=False)
            await return_clip(client, channel, data)
            stats = await asyncio.to_thread(wire.result, dev)
            if auto and stats["cuts"]:
                print("Playback cut, captured frames continued", stats["sent"])
                if not stats["mic_peak"] or not stats["starts"] or stats["sent"] < 340:
                    raise RuntimeError("Check automatic interruption and capture")
            elif not stats["mic_peak"] or stats["rx"] != 150 or stats["decoded"] < 150:
                raise RuntimeError("Check mic, selected input and playback counts")
            if any(stats[k] for k in ("bad", "reject", "gap", "tx_fail", "full", "overflow", "clip")):
                raise RuntimeError("Inspect levels and transport counters")
            print("Digital checks passed. Confirm actual sound and input selection separately.")
    finally:
        dev.write(b"stop\n")
        await asyncio.sleep(1)
        dev.reset_input_buffer()
        await board_soak.state(dev, name, 0, 0)
        board_soak.status(dev)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", required=True)
    parser.add_argument("--verified-wiring-and-consent", action="store_true", required=True)
    parser.add_argument("--auto-interrupt", action="store_true",
                        help="enable adaptive echo suppression and local barge-in")
    args = parser.parse_args()
    backup.verify_port(args.port)
    dev = serial.Serial(None, 115200, timeout=.5, write_timeout=1)
    dev.dtr = dev.rts = False
    dev.port = args.port
    with dev:
        time.sleep(2)
        dev.reset_input_buffer()
        asyncio.run(test(dev, args.auto_interrupt))
