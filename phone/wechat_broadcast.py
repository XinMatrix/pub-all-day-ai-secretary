"""Paired phone -> isolated Harness MCP -> one expiring headset offer."""
import asyncio
import collections
import ctypes
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time


def desktop():
    class LastInput(ctypes.Structure):
        _fields_ = [('size', ctypes.c_uint32), ('tick', ctypes.c_uint32)]
    info = LastInput(ctypes.sizeof(LastInput), 0)
    if os.name != 'nt' or not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
        return -1, -1
    delta = (ctypes.windll.kernel32.GetTickCount() - info.tick) & 0xffffffff
    return info.tick, delta if delta < 0x80000000 else -1


class WechatBroadcast:
    key_file = None

    def __init__(self, adapter):
        self.adapter = Path(adapter) if adapter else None
        self.active = False
        self.seen = collections.deque(maxlen=256)
        self.counts = collections.Counter()
        self.last = "waiting"

    def enabled(self):
        return bool(self.adapter and self.adapter.is_absolute() and self.adapter.is_file()
                    and self.key_file and self.key_file.is_file())

    def status(self):
        return dict(configured=self.enabled(), active=self.active, last=self.last,
                    counts=dict(self.counts), idle_seconds=600)

    def note(self, state):
        self.last = state
        self.counts[state] += 1

    def invoke(self, event, tick):
        # An isolated, fixed executable and stdin data. No chat in argv or stdout logs.
        exe = Path(sys.executable)
        if exe.name.lower() == "pythonw.exe":
            exe = exe.with_name("python.exe")
        env = {k: v for k, v in os.environ.items() if k.upper() in {
            "USERPROFILE","LOCALAPPDATA","APPDATA","PROGRAMDATA","PROGRAMFILES","SYSTEMROOT",
            "WINDIR","COMSPEC","SYSTEMDRIVE","PATH","PATHEXT","TEMP","TMP","HOMEDRIVE","HOMEPATH"}}
        env["SECRETARY_DSH_KEY_FILE"] = str(self.key_file.resolve())
        env["SECRETARY_WECHAT_HOME"] = os.environ.get("SECRETARY_WECHAT_HOME", str(self.adapter.parent))
        call = subprocess.run([str(exe), "-B", "-E", "-s", "-X", "utf8", str(self.adapter), "--broadcast"],
                              input=json.dumps(dict(event, tick=tick)).encode(), stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, env=env, cwd=self.adapter.parent,
                              timeout=110, check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        result = json.loads(call.stdout)
        if result.get("id") != event["id"] or result.get("verified") is not True:
            raise ValueError("unverified")
        return result["speech"]

    async def accept(self, reader, writer, valid):
        if self.active or not self.enabled() or not valid():
            self.note("unavailable")
            return
        tick, idle = desktop()
        if idle < 600000:
            self.note("desktop_active")
            writer.write(b"IDLE_REQUIRED\n")
            await writer.drain()
            return
        self.active = True
        try:
            writer.write(b"READY wechat/1\n")
            await writer.drain()
            raw = await asyncio.wait_for(reader.readline(), 7)
            if not raw or len(raw) > 8192:
                return self.note("cancelled")
            event = json.loads(raw)
            if (not isinstance(event, dict) or set(event) != {"id","sender","text","age"}
                    or not isinstance(event["id"], str) or not re.fullmatch("[a-f0-9]{32}", event["id"])
                    or type(event["age"]) is not int or not 0 <= event["age"] <= 45000
                    or any(not isinstance(event[k], str) or not 0 < len(event[k].strip()) <= n
                           for k,n in (("sender",64),("text",600)))):
                return self.note("invalid")
            now_tick, idle = desktop()
            if now_tick != tick or idle < 600000 + event["age"] or not valid():
                return self.note("desktop_active")
            if event["id"] in self.seen:
                return self.note("duplicate")
            self.seen.append(event["id"])
            start = time.monotonic()
            speech = await asyncio.to_thread(self.invoke, event, tick)
            if not speech:
                return self.note("filtered")
            if not isinstance(speech, str) or not re.fullmatch(r"[^\x00-\x1f]{1,140}", speech):
                return self.note("invalid_answer")

            def current():
                return (valid() and not reader.at_eof() and desktop()[0] == tick
                        and (time.monotonic()-start)*1000 + event["age"] < 60000)

            if not current():
                return self.note("interrupted")
            writer.write((json.dumps({"id":event["id"], "speech":speech})+"\n").encode())
            await writer.drain()
            if await asyncio.wait_for(reader.readline(), 4) != b"LOCKED\n" or not current():
                return self.note("interrupted")
            writer.write(b"PLAY\n")
            await writer.drain()
            ack = await asyncio.wait_for(reader.readline(), 5)
            self.note("headset_queued" if ack == b"QUEUED\n" else "cancelled")
        except Exception:
            self.note("failed")
        finally:
            self.active = False
