"""Phone lab. Private LAN TLS for PCM, loopback-only live monitor, opt-in cloud."""
import argparse
import asyncio
import collections
import datetime
import hmac
import io
import ipaddress
import json
import math
import re
import secrets
import ssl
import struct
import time
import wave
from pathlib import Path

import aiohttp
from aiohttp import web

ASR = "https://api.deepseek.com/v1/tools/asr"
CHAT = "https://api.deepseek.com/chat/completions"
FRAME = 3200
LIMIT = 600
DAY = 24 * 3600


def wav_bytes(pcm):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as f:
        f.setparams((1, 2, 16000, 0, "NONE", ""))
        f.writeframes(pcm)
    return buf.getvalue()


def question(text):
    match = re.match(r"^\s*小智[、，,。\s]*小智[，,。！!：:、\s]*(.*)$", text)
    return match[1].strip() if match else ""


class Segmenter:
    """100 ms frames, 400 ms pre-roll, 800 ms quiet end, maximum 15 s."""
    def __init__(self):
        self.before = collections.deque(maxlen=4)
        self.frames = []
        self.quiet = self.loud = 0
        self.floor = -62.0
        self.db = -96

    def feed(self, frame):
        samples = struct.unpack("<1600h", frame)
        power = sum(x*x for x in samples) / len(samples)
        self.db = max(-96, round(10 * math.log10(max(1, power) / 32768**2)))
        loud = self.db >= max(-45, min(-26, self.floor + 10))
        if not self.frames:
            self.before.append(frame)
            self.loud = self.loud + 1 if loud else 0
            if self.loud < 2:
                if not loud:
                    self.floor = .96 * self.floor + .04 * self.db
                return None
            self.frames = list(self.before)
            self.before.clear()
        else:
            self.frames.append(frame)
        self.quiet = 0 if loud else self.quiet + 1
        if self.quiet >= 8 or len(self.frames) >= 150:
            result = b"".join(self.frames)
            self.frames = []
            self.quiet = self.loud = 0
            return result


async def deepseek(client, key, pcm, emit):
    headers = {"Authorization": "Bearer " + key}
    data = aiohttp.FormData()
    data.add_field("file", wav_bytes(pcm), filename="sample.wav", content_type="audio/wav")
    async with client.post(ASR, headers=headers, data=data, allow_redirects=False) as response:
        response.raise_for_status()
        text = (await response.json())["text"].strip()[:600]
    if not text:
        await emit("没有识别出文字")
        return
    await emit("转写 · " + text)
    prompt = question(text)
    if not prompt:
        return
    payload = {"model": "deepseek-flash", "max_tokens": 140, "thinking": {"type": "disabled"},
               "messages": [{"role": "system", "content": "你是80号语音测试助手。只用一两句简短中文回答。不执行操作，不声称保存、提醒、发送或控制任何设备。"},
                            {"role": "user", "content": prompt}]}
    async with client.post(CHAT, headers=headers, json=payload, allow_redirects=False) as response:
        response.raise_for_status()
        answer = (await response.json())["choices"][0]["message"]["content"].strip()[:220]
    if answer:
        await emit("回答 · " + answer, answer)


class Lab:
    def __init__(self, root, key=None, archive=None):
        self.root = root
        self.archive = archive
        self.budget = LIMIT
        self.connection = None
        self.key = key
        self.host = (root / "assets/host").read_text().strip()
        self.network = ipaddress.ip_network(self.host + "/24", strict=False)
        self.pin = f"{secrets.randbelow(1000000):06d}"
        self.download = secrets.token_urlsafe(16)
        self.started = time.monotonic()
        self.failures = collections.deque()
        self.busy = False
        self.events = collections.deque(maxlen=60)
        self.metrics = {}
        self.stop = asyncio.Event()
        self.audio_seconds = 0
        self.note("等待手机接入")

    def note(self, msg):
        entry = datetime.datetime.now().strftime("%m-%d %H:%M:%S") + "  " + msg
        self.events.appendleft(entry)
        with (self.root / "events.log").open("a", encoding="utf-8") as stream:
            stream.write(entry + "\n")

    async def accept(self, reader, writer):
        owns = False
        try:
            peer = ipaddress.ip_address(writer.get_extra_info("peername")[0])
            if peer not in self.network:
                return
            now = time.monotonic()
            while self.failures and self.failures[0] < now - 60:
                self.failures.popleft()
            if len(self.failures) >= 5:
                writer.write(b"WAIT\n")
                return
            auth = await asyncio.wait_for(reader.readline(), 5)
            pin, _, mode = auth.strip().partition(b" ")
            if not hmac.compare_digest(pin, self.pin.encode()) or mode not in [b"local", b"cloud", b"record", b"record-cloud"]:
                self.failures.append(time.monotonic())
                writer.write(b"FAIL\n")
                return
            if self.busy:
                writer.write(b"BUSY\n")
                return
            record = mode in (b"record", b"record-cloud")
            if record and not self.archive:
                writer.write(b"NO_ARCHIVE\n")
                return
            cloud = mode in (b"cloud", b"record-cloud")
            if cloud and not self.key:
                writer.write(b"NO_KEY\n")
                return
            self.busy = owns = True
            self.connection = writer
            started = time.monotonic()
            self.metrics = dict(frames=0, segments=0, lost=0, db=-96, gap_ms=0, replies=0, saved=0)
            source = "电脑自测" if str(peer) == self.host else "局域网终端"
            self.note(source + "已连接 · " + ("云端转写" if cloud else "仅局域网") +
                      (" · 电脑加密记录" if record else " · 不存录音"))
            writer.write(b"OK\n")
            await writer.drain()
            await self.stream(reader, writer, cloud, started, record)
        except (ValueError, OSError, asyncio.IncompleteReadError, asyncio.TimeoutError):
            pass
        finally:
            if owns:
                self.busy = False
                self.connection = None
                self.note(("本轮结束 · %.1f 秒 · " % (time.monotonic() - started)) +
                          ("%(frames)d 帧 · 缺 %(lost)d 帧 · %(segments)d 段 · "
                           "最大帧间隔 %(gap_ms)d ms · 回答 %(replies)d 次 · 保存 %(saved)d 段" % self.metrics))
            writer.close()

    async def stream(self, reader, writer, cloud, started, record=False):
        queue = asyncio.Queue(maxsize=3)
        detector = Segmenter()
        previous = None
        last = 0
        duration = DAY if record else LIMIT

        async def archive_clip(clip):
            try:
                path = await asyncio.to_thread(self.archive.save, wav_bytes(clip))
            except Exception as error:
                self.note("电脑存储失败，停止本轮，请检查权限与剩余空间")
                raise OSError("Archive unavailable") from error
            self.metrics["saved"] += 1
            return path

        async def send(obj):
            writer.write((json.dumps(obj, ensure_ascii=False) + "\n").encode())
            await asyncio.wait_for(writer.drain(), 3)

        async def emit(text, answer=None):
            msg = {"text": text}
            if answer:
                msg["answer"] = answer
            await send(msg)
            if answer:
                self.metrics["replies"] += 1
                self.note("已下发唤醒回答")

        async def transcribe():
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=22), trust_env=False) as client:
                while True:
                    clip, path = await queue.get()
                    ts = time.monotonic()
                    async def deliver(text, answer=None):
                        await emit(text, answer)
                        if path and text.startswith("转写 · "):
                            try:
                                await asyncio.to_thread(self.archive.transcript, path, text[5:])
                            except Exception:
                                self.note("文字存储失败，录音已保留")
                    try:
                        await deepseek(client, self.key, clip, deliver)
                        self.note("云端处理完成 · %.1f 秒" % (time.monotonic()-ts))
                    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, KeyError, IndexError) as err:
                        status = getattr(err, "status", None) or type(err).__name__
                        self.note(f"云端请求失败 · {status}")
                        await emit(f"云端请求失败 · {status}，继续采集")
                    finally:
                        del clip

        worker = asyncio.create_task(transcribe()) if cloud else None
        try:
            while time.monotonic() - started < duration:
                try:
                    packet = await asyncio.wait_for(reader.readexactly(4 + FRAME), 6)
                except asyncio.TimeoutError:
                    self.note("连续 6 秒未收到完整帧，已断开")
                    break
                now = time.monotonic()
                if previous is not None:
                    gap = round((now - previous) * 1000)
                    self.metrics["gap_ms"] = max(self.metrics["gap_ms"], gap)
                    if gap >= 1000:
                        self.note(f"接收停顿 · {gap} ms")
                previous = now
                seq = struct.unpack(">I", packet[:4])[0]
                if seq <= last or seq > duration * 10 + 500 or self.metrics["frames"] > 10*(time.monotonic()-started)+30:
                    self.note("帧序或速率异常，已断开")
                    break
                self.metrics["lost"] += seq - last - 1
                last = seq
                self.metrics["frames"] += 1
                clip = detector.feed(packet[4:])
                self.metrics["db"] = detector.db
                if clip:
                    self.metrics["segments"] += 1
                    secs = len(clip)/32000
                    label = "片段 %d · %.1f 秒" % (self.metrics["segments"], secs)
                    path = await archive_clip(clip) if record else None
                    if path:
                        label += " · 电脑已加密保存"
                    self.note(label)
                    if cloud:
                        if self.audio_seconds + math.ceil(secs) > self.budget:
                            label += " · 本次服务的云端额度已用完"
                        elif queue.full():
                            label += " · 转写拥堵，本段未上传"
                        else:
                            self.audio_seconds += math.ceil(secs)
                            queue.put_nowait((clip, path))
                            label += " · 等待转写"
                    await emit(label)
                    del clip
                if seq == 1 or self.metrics["frames"] % 5 == 0:
                    await send(self.metrics)
        finally:
            if worker:
                worker.cancel()
                await asyncio.gather(worker, return_exceptions=True)
            if record and detector.frames:
                await archive_clip(b"".join(detector.frames))
                self.metrics["segments"] += 1
                self.note("已保存结束前的未完片段，未上传")

    async def apk(self, request):
        if (ipaddress.ip_address(request.remote) not in self.network
                or request.path != "/" + self.download + "/Secretary.apk"
                or time.monotonic() - self.started > 3600):
            raise web.HTTPNotFound()
        self.note("电脑自检下载" if request.remote == self.host else "局域网请求下载测试包")
        return web.FileResponse(self.root / "Secretary.apk", headers={
            "Content-Type": "application/vnd.android.package-archive",
            "Cache-Control": "no-store", "Content-Disposition": 'attachment; filename="Secretary.apk"'})

    async def monitor(self, request):
        if request.host != "127.0.0.1:18445":
            raise web.HTTPForbidden()
        headers = {"Cache-Control": "no-store", "X-Frame-Options": "DENY",
                   "Content-Security-Policy": "default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'"}
        if request.path == "/state":
            return web.json_response({"busy": self.busy, "events": list(self.events),
                                      "archive": bool(self.archive), "remaining": self.budget-self.audio_seconds,
                                      **self.metrics},
                                     headers=headers)
        if request.path == "/stop" and request.method == "POST" and request.headers.get("X-Stop") == "yes":
            self.stop.set()
            return web.Response(text="OK")
        if request.path == "/qr.svg" and (self.root / "qr.svg").is_file():
            return web.FileResponse(self.root / "qr.svg", headers=headers)
        if request.path != "/":
            raise web.HTTPNotFound()
        page = Path(__file__).with_name("monitor.html").read_text(encoding="utf-8")
        return web.Response(text=page.replace("@PIN@", self.pin).replace("@URL@", self.url),
                            headers=headers, content_type="text/html")

    @property
    def url(self):
        return f"http://{self.host}:18444/{self.download}/Secretary.apk"

    def context(self):
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(self.root / "server.pem", self.root / "server.key")
        return ctx

    async def serve(self):
        servers = []
        async with await asyncio.start_server(self.accept, self.host, 18443, ssl=self.context(),
                                              ssl_handshake_timeout=5, limit=8192) as listener:
            try:
                for host, port, handler in [(self.host, 18444, self.apk), ("127.0.0.1", 18445, self.monitor)]:
                    app = web.Application(client_max_size=2048)
                    app.router.add_get("/{path:.*}", handler)
                    if port == 18445:
                        app.router.add_post("/stop", handler)
                    runner = web.AppRunner(app, access_log=None)
                    await runner.setup()
                    servers.append(runner)
                    await web.TCPSite(runner, host, port).start()
                (self.root / "download.txt").write_text(self.url, encoding="ascii")
                self.note("服务就绪 · " + ("电脑记录可用，按面板停止" if self.archive else "两小时后自动退出"))
                try:
                    await asyncio.wait_for(self.stop.wait(), None if self.archive else 7200)
                except asyncio.TimeoutError:
                    pass
            finally:
                listener.close()
                if self.connection:
                    self.connection.close()
                    while self.busy:
                        await asyncio.sleep(.05)
                for runner in servers:
                    await runner.cleanup()
                self.note("服务退出")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("work", type=Path)
    parser.add_argument("--key-file", type=Path)
    parser.add_argument("--archive-dir", type=Path)
    parser.add_argument("--cloud-seconds", type=int, default=LIMIT)
    args = parser.parse_args()
    if not 0 <= args.cloud_seconds <= DAY:
        parser.error("Cloud budget must be 0..86400 seconds")
    key = args.key_file.read_text(encoding="utf-8-sig").strip() if args.key_file else None
    if key and not re.fullmatch(r"sk-[a-zA-Z0-9_-]{20,128}", key):
        raise SystemExit("Invalid key file")
    archive = None
    if args.archive_dir:
        from pc_archive import Archive
        archive = Archive(args.archive_dir)
    lab = Lab(args.work, key, archive)
    lab.budget = args.cloud_seconds
    asyncio.run(lab.serve())
