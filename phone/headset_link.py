"""USB-only control for the Android audio device. No access to questions or replies."""
import asyncio
import base64
import os
from concurrent.futures import ThreadPoolExecutor

from board_usb import Board


async def send(writer, line):
    writer.write(line + b'\n')
    await asyncio.wait_for(writer.drain(), 3)


async def serve(lab, reader, writer, check=False):
    port = os.environ.get("XM80_PORT")
    if not port:
        await send(writer, b"OFF")
        return
    if lab.headset_link or lab.busy or lab.updating or lab.stop.is_set():
        await send(writer, b"BUSY")
        return
    board = Board(port)
    loop = asyncio.get_running_loop()
    executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="xm80")
    def usb(fn, *args):
        return loop.run_in_executor(executor, fn, *args)

    lab.headset_link = writer
    status = "已断开"
    try:
        name = await usb(board.open)
        await send(writer, b"BOARD " + name.encode("ascii"))
        request = await asyncio.wait_for(reader.readexactly(1), 55)
        if check:
            if request != b'\0':
                raise ValueError("check only")
            await usb(board.connected, name)
            await send(writer, b'DONE')
            await asyncio.wait_for(reader.readexactly(1), 3)
            status = "已检查连接，未开麦"
            return
        if request != b'A' or not lab.busy or lab.stop.is_set():
            raise ValueError("no active phone stream")
        stream = lab.connection
        # The serial port accepts no text or credentials supplied by the phone.
        # Each successive epoch needs an explicit request and clean board counters.
        while not lab.stop.is_set() and lab.busy and lab.connection is stream:
            secret = await usb(board.audio_device, name)
            if reader.at_eof() or lab.connection is not stream:
                break
            await send(writer, b'LIVE ' + base64.b64encode(secret))
            del secret
            token = await asyncio.wait_for(reader.readexactly(1), 36)
            if token != b'R':
                break
            await usb(board.renew)
    except (asyncio.IncompleteReadError, ConnectionError):
        pass
    except Exception:
        status = "连接或帧统计异常"
        if not writer.is_closing():
            try:
                await send(writer, b'ERR BOARD')
            except OSError:
                pass
    finally:
        try:
            await asyncio.shield(usb(board.close))
        except Exception:
            status += " · 未确认主板关闭"
        finally:
            executor.shutdown(wait=False)
            lab.headset_link = None
            if not check and board.last_stats:
                status += " · 末段 " + " ".join(f"{k}={v}" for k,v in board.last_stats.items())
            lab.note("手机耳麦 · " + status)
