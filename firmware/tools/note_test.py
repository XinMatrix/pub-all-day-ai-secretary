"""0.5.0 two-press notes. Only the explicitly confirmed mode opens the headset."""
import argparse
import asyncio
import contextlib
import time
import sys

import serial
import backup
import bench
import ble_test
import board_soak
import voice_test as wire
from note_receiver import Receiver, ACK, END


async def exercise(dev, client, opts):
    live = opts.verified_wiring_and_consent
    data = asyncio.Queue(maxsize=256)
    await client.start_notify(wire.VOICE, lambda _, b: data.put_nowait(bytes(b)))
    await asyncio.sleep(.25)
    if live:
        bench.command(dev, "probe")
    ch = wire.authorize(dev, mode="note" if live else "demo")
    seq = 0
    lock = asyncio.Lock()
    rx = Receiver(ch)

    async def control(kind, body=bytes(60)):
        nonlocal seq
        async with lock:
            packet = ch.packet(kind, seq, body)
            seq += 1
            await client.write_gatt_char(wire.VOICE, packet, response=False)

    await client.write_gatt_char(wire.VOICE, ch.packet(wire.HELLO, 0), response=False)

    async def heartbeat():
        while True:
            await asyncio.sleep(.6)
            await control(wire.KEEPALIVE)

    async def state(expected):
        for _ in range(24):
            await asyncio.sleep(.12)
            if any(s.startswith("VOICE state=" + expected + " ")
                   for s in bench.command(dev, "voice status")):
                return
        raise RuntimeError("Expected state " + expected)

    async def press(hold=False):
        if not data.empty():
            raise RuntimeError("Unexpected transmission before confirmation")
        bench.command(dev, "key down")
        if hold:
            await asyncio.sleep(1.15)
        else:
            await asyncio.sleep(.085)
            bench.command(dev, "key up")

    async def wait_user(prompt):
        # A terminal substitutes for the unverified headset button.
        print(prompt + "（回车确认，按 x 取消）", flush=True)
        if not sys.stdin.isatty():
            raise RuntimeError("Real capture needs an interactive console")
        next_report = time.monotonic()+5
        while True:
            if sys.platform == "win32":
                import msvcrt
                if msvcrt.kbhit():
                    key = msvcrt.getwch()
                    if key in ("\r", "\n"):
                        return True
                    if key in ("x", "X", "\x1b", "\x03"):
                        return False
            else:
                import select
                if select.select([sys.stdin], [], [], 0)[0]:
                    return sys.stdin.readline() == "\n"
            if time.monotonic() >= next_report:
                next_report = time.monotonic()+5
                lines = bench.command(dev, "voice status")
                if any("state=held " in line for line in lines):
                    print("已录满 5 分钟，已停录。请按回车确认或 x 取消，满额后 30 秒未确认会丢弃。")
                elif any("state=recording " in line for line in lines):
                    print("仍在本地录制，尚未发送。")
                elif not any("state=armed " in line for line in lines):
                    raise RuntimeError("录音会话已结束，请重新授权。")
            await asyncio.sleep(.05)

    async def cancelled():
        await press(True)
        await state("idle")
        lines = bench.command(dev, "health")
        if not data.empty() or not any("outcome=cancelled" in x and "ack=0 " in x for x in lines):
            raise RuntimeError("Cancel not confirmed")
        print("已取消，未发送录音。")

    async def receive():
        initial = time.monotonic()
        ack_time = initial
        recent = deliveries = 0
        next_report = initial + 3
        drop = opts.challenge
        drop_final = opts.challenge
        terminal = None
        reported = None
        reported_at = 0.0

        async def acknowledge():
            nonlocal reported, reported_at
            current = rx.ack()
            if current != reported or time.monotonic()-reported_at >= .3:
                await control(ACK, current)
                reported = current
                reported_at = time.monotonic()

        finish_task = None
        try:
            while True:
                if time.monotonic()-initial > 336:
                    raise TimeoutError("Transfer deadline")
                if finish_task is not None and finish_task.done():
                    stats = await finish_task
                    break
                try:
                    packet = await asyncio.wait_for(data.get(), .09)
                except asyncio.TimeoutError:
                    if (rx.base or rx.pending) and not rx.complete and not opts.stall_test:
                        await acknowledge()
                    if opts.stall_test and time.monotonic()-initial > 4:
                        return
                    if time.monotonic()-ack_time > 6:
                        raise TimeoutError("No frames from board")
                    continue
                ack_time = time.monotonic()
                if opts.stall_test:
                    continue
                if drop and packet[1] == wire.UP and packet[2:4] == bytes([7, 0]):
                    drop = False
                    continue
                delivered = rx.accept(packet)
                if time.monotonic() >= next_report:
                    next_report = time.monotonic()+3
                    print(f"已连续收到 {rx.base*.02:.1f} 秒内容，仍在等待整段确认。")
                if delivered:
                    # The only application handoff point. This tool just checks the note in RAM.
                    deliveries += 1
                    terminal = time.monotonic()
                if packet[1] == END:
                    if drop_final:
                        drop_final = False
                        continue
                    await control(wire.FINISH, rx.ack())
                    if finish_task is None:
                        finish_task = asyncio.create_task(asyncio.to_thread(wire.result, dev))
                elif not rx.complete:
                    recent += 1
                    if recent >= 10:
                        await acknowledge()
                        recent = 0
            elapsed = terminal - initial
            if deliveries != 1 or stats["sent"] != rx.base or stats["bad"] or len(rx.audio) != rx.base*60:
                raise RuntimeError("Incomplete receipt")
            if not live and not opts.capacity_test and rx.base < opts.seconds * 50 - 5:
                raise RuntimeError("Truncated simulated capture")
            if opts.capacity_test and rx.base != 15000:
                raise RuntimeError("Unexpected full note length")
            if opts.challenge and (drop or drop_final or rx.duplicates < 1):
                raise RuntimeError("Retry and deduplication not exercised")
            print(f"本机收齐 {rx.base} 帧，录音 {rx.base*.02:.2f} 秒，传输 {elapsed:.2f} 秒，"
                  f"速度 {rx.base*.02/elapsed:.2f} 倍，去重 {rx.duplicates} 包，交付 {deliveries} 次。")
        finally:
            if finish_task and not finish_task.done():
                with contextlib.suppress(Exception):
                    await finish_task

    task = asyncio.create_task(heartbeat())
    try:
        await state("armed")
        print("已就绪，等待第一次按键。")
        if live and not await wait_user("开始录音"):
            return await cancelled()
        await press()
        await state("recording")
        print("正在录音。停顿不会提交，最长 5 分钟。")
        if live:
            if not await wait_user("结束并传给本机"):
                return await cancelled()
        else:
            if opts.capacity_test:
                for second in range(30,301,30):
                    await asyncio.sleep(30)
                    if not data.empty():
                        raise RuntimeError("Unexpected transfer at capacity")
                    print("Capacity test", second, "s, no early transfer")
                await state("held")
                await asyncio.sleep(1)
                await state("held")
            else:
                await asyncio.sleep(opts.seconds)
                await state("recording")
            if not data.empty():
                raise RuntimeError("Note sent before second press")
            print("PASS pause retained, no premature transfer")
            if opts.discard_test:
                return await cancelled()
        await press()
        print("已确认，正在发送。")
        await receive()
        if opts.stall_test:
            await state("idle")
            lines = bench.command(dev, "health")
            if not any("outcome=failed" in x and "code=ESP_ERR_TIMEOUT" in x for x in lines):
                raise RuntimeError("Missing bounded retry failure")
            print("PASS no ACK, timed out and returned to idle")
        else:
            lines = bench.command(dev, "health")
            if not any("outcome=delivered" in x and f"ack={rx.base} " in x for x in lines):
                raise RuntimeError("Missing final receipt")
    finally:
        rx.wipe()
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


async def run(dev, opts):
    bench.command(dev, "ping")
    if not any(s.startswith("XM80 fw=0.5.0 ") and "audio=idle wifi=off " in s
               for s in bench.command(dev, "status")):
        raise RuntimeError("Expected idle 0.5.0")
    name, mode, _ = ble_test.board(dev)
    if mode == "2":
        raise RuntimeError("Close the existing BLE link")
    try:
        bench.command(dev, "ble on")
        async with board_soak.connect(dev, name) as client:
            await exercise(dev, client, opts)
    finally:
        dev.write(b"stop\n")
        await asyncio.sleep(1)
        dev.reset_input_buffer()
        await board_soak.state(dev, name, 0, 0)
        board_soak.status(dev)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", required=True)
    parser.add_argument("--seconds", type=int, default=5, choices=range(4, 300), metavar="4..299")
    modes = parser.add_mutually_exclusive_group()
    for mode in ("verified-wiring-and-consent", "discard-test", "challenge", "stall-test", "capacity-test"):
        modes.add_argument("--"+mode, action="store_true")
    args = parser.parse_args()
    backup.verify_port(args.port)
    dev = serial.Serial(None, 115200, timeout=.5, write_timeout=1)
    dev.dtr = dev.rts = False
    dev.port = args.port
    with dev:
        time.sleep(2)
        dev.reset_input_buffer()
        asyncio.run(run(dev, args))
