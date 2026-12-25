"""Signed, foreground, one-shot Android relay. No listener or automatic retries."""
import asyncio
import base64
import os
from concurrent.futures import ThreadPoolExecutor

import board_audio
from board_usb import Board


async def send(writer, line):
    writer.write(line + b'\n')
    await asyncio.wait_for(writer.drain(), 3)


async def receive(reader, size, timeout):
    return await asyncio.wait_for(reader.readexactly(size), timeout)


async def while_connected(reader, work):
    # No more bytes should arrive until playback. An EOF cancels work, never retries it.
    task = asyncio.create_task(work)
    closed = asyncio.create_task(reader.read(1))
    try:
        done, _ = await asyncio.wait({task, closed}, timeout=43, return_when=asyncio.FIRST_COMPLETED)
        if closed in done or task not in done:
            raise TimeoutError()
        return task.result()
    finally:
        task.cancel()
        closed.cancel()
        await asyncio.gather(task, closed, return_exceptions=True)


async def serve(lab, reader, writer, speak, deepseek, dialogue):
    port = os.environ.get('XM80_PORT')
    if not port or (speak and (not lab.key or not lab.opus)):
        await send(writer, b'OFF')
        return
    if lab.busy or lab.updating or lab.stop.is_set():
        await send(writer, b'BUSY')
        return
    board = Board(port)
    loop = asyncio.get_running_loop()
    executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="xm80")
    def usb(fn, *args):
        return loop.run_in_executor(executor, fn, *args)

    lab.busy = True
    lab.connection = writer
    lab.metrics = dict(frames=0, segments=0, lost=0, db=-96, gap_ms=0, replies=0, saved=0,
                       asr_ms=0, voice_status="耳麦中继", voice_error="")
    failure = b'BOARD'
    result = "未完成"
    try:
        name = await usb(board.open)
        await send(writer, b'BOARD ' + name.encode("ascii"))
        level = (await receive(reader, 1, 36))[0]
        if level > 32 or (not speak and level):
            raise ValueError("invalid setting")
        if not speak:
            await usb(board.connected, name)
            result = "已连接，未开麦"
        else:
            channel = await usb(board.authorize, name)
            await send(writer, b'CAP ' + base64.b64encode(channel.capture()))
            data = await receive(reader, 310*84, 13)
            await usb(board.result, 0)
            pcm = await asyncio.to_thread(board_audio.question, lab.opus, channel.decode(data))
            if pcm is None:
                failure = b'QUIET'
                raise ValueError("no question")
            if reader.at_eof() or writer.is_closing():
                return
            lab.metrics.update(frames=40, segments=1, voice_status="正在回答")
            failure = b'ANSWER'
            lab.cloud_session(True)
            try:
                packets = await while_connected(reader, board_audio.answer(lab, pcm, level-12, deepseek, dialogue))
            finally:
                lab.cloud_session(False)
            failure = b'BOARD'
            if reader.at_eof() or writer.is_closing():
                return
            playback = await usb(board.authorize, name)
            await send(writer, b'PLAY ' + base64.b64encode(playback.playback(packets)))
            if await receive(reader, 1, 14) != b'F':
                raise ValueError("no finish")
            stats = await usb(board.result, len(packets))
            lab.metrics.update(replies=1)
            result = f"问答完成，回传 {stats['rx']} 帧，补偿 {stats['plc']} 帧"
        await send(writer, b'DONE')
        if await receive(reader, 1, 3) != b'D':
            raise ValueError("no receipt")
    except Exception:
        result = "未完成 · " + failure.decode()
        if not writer.is_closing():
            try:
                await send(writer, b'ERR ' + failure)
            except OSError:
                pass
    finally:
        try:
            await asyncio.shield(usb(board.close))
        except Exception:
            result += " · 未确认主板关闭"
        finally:
            executor.shutdown(wait=False)
            lab.busy = False
            lab.connection = None
            lab.metrics.update(voice_status="本轮已结束")
            lab.note("耳麦中继 · " + result)
