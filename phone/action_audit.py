"""S13 foundation: append-only audit trail for restricted tool actions.

The final design requires that actions taken on the user's behalf are
accountable: what was proposed, what the user confirmed, and what happened.
This module writes one JSON object per line for tool events.  It stores only
metadata (time, action name, outcome, ticket hash, short reason) and never the
draft body, user question or other private text.

Use ``AuditLog(path)``; pass it to ``skills80.Desk(..., audit=log)`` or call
``record`` directly.  A write failure raises ``AuditError`` so the caller can
fail closed (do not perform/confirm a write if it cannot be audited).
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import threading
from pathlib import Path

ACTIONS = frozenset(("calculate", "storage", "draft", "confirm", "phone", "remember", "recall", "remind", "agenda"))
OUTCOMES = frozenset(("proposed", "saved", "expired", "uncertain", "rejected", "result"))


class AuditError(RuntimeError):
    pass


class AuditLog:
    def __init__(self, path):
        self.path = Path(path)
        self._lock = threading.Lock()

    @staticmethod
    def ticket_hash(ticket):
        if not ticket:
            return ""
        return hashlib.sha256(str(ticket).encode("utf-8")).hexdigest()[:16]

    def record(self, action, outcome, *, ticket=None, reason="", now=None, extra=None):
        if action not in ACTIONS or outcome not in OUTCOMES:
            raise ValueError("Unknown audit action/outcome")
        entry = {
            "ts": (now or dt.datetime.now()).isoformat(timespec="seconds"),
            "action": action,
            "outcome": outcome,
            "ticket": self.ticket_hash(ticket),
            "reason": str(reason)[:80],
        }
        if extra:
            for key, value in extra.items():
                if key in ("text", "body", "ticket", "prompt", "question", "content"):
                    continue
                entry[key] = value
        line = json.dumps(entry, ensure_ascii=False) + "\n"
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self._lock, self.path.open("a", encoding="utf-8") as stream:
                stream.write(line)
                stream.flush()
        except OSError as exc:
            raise AuditError(f"Cannot write audit log: {exc}") from exc
        return entry

    def read(self):
        if not self.path.exists():
            return []
        return [json.loads(line) for line in self.path.read_text(encoding="utf-8").splitlines() if line.strip()]
