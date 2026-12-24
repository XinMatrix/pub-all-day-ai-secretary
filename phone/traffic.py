"""Local monthly counters for the audio uplink. Never stores packets or content."""
import json
import os
import time


class VoiceUsage:
    def __init__(self, root):
        self.file = root / "audio-usage.json"
        self.last = 0
        self.stats = {}
        try:
            data = json.loads(self.file.read_text(encoding="ascii"))
            if (type(data) is dict and data.get("month") == time.strftime("%Y-%m")
                    and all(type(data.get(k)) is int and data[k] >= 0 for k in ("bytes", "frames", "offline"))):
                self.stats = data
        except (ValueError, OSError):
            pass

    def snapshot(self):
        month = time.strftime("%Y-%m")
        if self.stats.get("month") != month:
            self.stats = dict(month=month, bytes=0, frames=0, offline=0)
        return self.stats.copy()

    def add(self, size, offline=False):
        if not self.stats or self.stats["month"] != time.strftime("%Y-%m"):
            self.snapshot()
        if offline:
            self.stats["offline"] += size
        else:
            self.stats["bytes"] += size
            self.stats["frames"] += 1
        if time.monotonic() - self.last >= 60 or offline:
            self.flush()

    def flush(self):
        self.last = time.monotonic()
        if not self.stats:
            return
        tmp = self.file.with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps(self.stats), encoding="ascii")
            os.replace(tmp, self.file)
        except OSError:
            self.stats["unsaved"] = True
