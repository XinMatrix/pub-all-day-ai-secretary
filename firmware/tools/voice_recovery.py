"""Interrupt a bench stream, reconnect, require a fresh USB authorization."""
import argparse
import asyncio
import time

import serial
import backup
import bench
import ble_test
import board_soak
import voice_test as wire


async def recover(dev):
    bench.command(dev, "ping")
    if not any(x.startswith(("XM80 fw=0.3.0 ", "XM80 fw=0.4.0 ", "XM80 fw=0.5.0 ")) and "audio=idle wifi=off " in x
               for x in bench.command(dev, "status")):
        raise RuntimeError("Expected idle 0.3.0 to 0.5.0")
    name, mode, _ = ble_test.board(dev)
    if mode == "2":
        raise RuntimeError("Disconnect other client before the test")
    try:
        bench.command(dev, "ble on")
        async with board_soak.connect(dev, name) as c:
            q = asyncio.Queue()
            await c.start_notify(wire.VOICE, lambda _, data: q.put_nowait(bytes(data)))
            await asyncio.sleep(.25)
            link = wire.authorize(dev)
            await c.write_gatt_char(wire.VOICE, link.packet(wire.HELLO, 0), response=False)
            for i in range(20):
                link.decode(await asyncio.wait_for(q.get(), timeout=2), i)
            await c.stop_notify(wire.VOICE)
            await asyncio.sleep(.5)
            if not any(s.startswith("VOICE state=idle ") for s in bench.command(dev, "voice status")):
                raise RuntimeError("Session survived unsubscribe")
        async with board_soak.connect(dev, name) as c:
            idle = asyncio.Queue()
            await c.start_notify(wire.VOICE, lambda _, data: idle.put_nowait(bytes(data)))
            await asyncio.sleep(.6)
            if not idle.empty():
                raise RuntimeError("Unexpected data before authorization")
            await c.stop_notify(wire.VOICE)
            await wire.exercise(dev, c, False)
        print("PASS interruption, re-discovery and fresh session")
    finally:
        bench.command(dev, "ble off")
        await board_soak.state(dev, name, 0, 0)
        board_soak.status(dev)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", required=True)
    port = parser.parse_args().port
    backup.verify_port(port)
    dev = serial.Serial(None, 115200, timeout=.5, write_timeout=1)
    dev.dtr = dev.rts = False
    dev.port = port
    with dev:
        time.sleep(2)
        dev.reset_input_buffer()
        asyncio.run(recover(dev))
