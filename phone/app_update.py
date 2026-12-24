"""Publish one verified APK, only inside an authenticated device session."""
import asyncio
import hashlib
import json
import re


MAX_APK = 128 * 1024 * 1024


def release(root):
    apk = root / "Secretary.apk"
    try:
        raw = (root / "Secretary.update.json").read_bytes()
        if len(raw) > 2048:
            return None
        entry = json.loads(raw.decode("utf-8-sig"))
        if (set(entry) != {"code", "name", "size", "sha256", "package"}
                or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_.]{1,150}", entry["package"])
                or type(entry["code"]) is not int or not 0 < entry["code"] <= 2100000000
                or not re.fullmatch(r"[0-9]+(?:\.[0-9]+){1,3}", entry["name"])
                or type(entry["size"]) is not int or not 0 < entry["size"] <= MAX_APK
                or entry["size"] != apk.stat().st_size):
            return None
        with apk.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != entry["sha256"]:
                return None
        return entry
    except (ValueError, TypeError, OSError, KeyError):
        return None


async def send(root, entry, reader, writer):
    writer.write(b"READY update/1\n")
    await writer.drain()
    selected = await asyncio.wait_for(reader.readline(), 10)
    if selected != entry["sha256"].encode("ascii") + b"\n":
        return
    remaining = entry["size"]
    with (root / "Secretary.apk").open("rb") as apk:
        while remaining:
            chunk = apk.read(min(remaining, 65536))
            if not chunk:
                return
            writer.write(chunk)
            await asyncio.wait_for(writer.drain(), 20)
            remaining -= len(chunk)
