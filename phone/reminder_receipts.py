"""Delivery journal for phone alarms. No transcript, title, schedule or raw ticket."""
import hashlib
import json
import os
import re
import secrets
import time
from pathlib import Path

from pc_archive import protect, unprotect


class Receipts:
    # All calls are serialized by the bridge event loop.
    def __init__(self, root, clock=time.time):
        self.path = Path(root) / "alarm-receipts.d80"
        self.clock = clock

    def _load(self, owner):
        if not self.path.exists():
            return {}
        data = json.loads(unprotect(self.path.read_bytes()))
        if data["owner"] != owner:
            return {}
        return {k: v for k, v in data["entries"].items() if self.clock()-v[0] < 7*86400}

    def _save(self, owner, rows):
        raw = json.dumps(dict(owner=owner, entries=rows)).encode()
        tmp = self.path.with_suffix("." + secrets.token_hex(8) + ".tmp")
        try:
            tmp.write_bytes(protect(raw))
            os.replace(tmp, self.path)
        finally:
            tmp.unlink(missing_ok=True)

    def issue(self, owner):
        ticket = secrets.token_hex(24)
        rows = self._load(owner)
        while len(rows) >= 512:
            del rows[next(iter(rows))]
        rows[hashlib.sha256(ticket.encode()).hexdigest()] = [int(self.clock()), "pending"]
        self._save(owner, rows)
        return ticket

    def accept(self, owner, packet, audit=None):
        match = re.fullmatch(rb"([a-f0-9]{48}) (scheduled|existing|failed|unknown)\n", packet)
        if not match:
            return b"INVALID\n"
        rows = self._load(owner)
        row = rows.get(hashlib.sha256(match[1]).hexdigest())
        if row is None:
            return b"EXPIRED\n"
        status = match[2].decode()
        if row[1] != "pending":
            return b"OK\n" if row[1] == status else b"CONFLICT\n"
        row[1] = status
        self._save(owner, rows)
        if audit:
            outcome = {"scheduled":"saved","existing":"result","failed":"rejected","unknown":"uncertain"}
            audit.record("remind", outcome[status], ticket=match[1].decode(), reason="phone_" + status)
        return b"OK\n"

    def counts(self, owner):
        rows = self._load(owner)
        return {s:sum(v[1]==s for v in rows.values()) for s in
                ("pending", "scheduled", "existing", "failed", "unknown")}
