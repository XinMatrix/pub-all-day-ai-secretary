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

ACTIONS = frozenset(("calculate", "storage", "draft", "confirm", "phone", "remember", "recall", "remind", "alarm_control", "agenda", "archive"))
OUTCOMES = frozenset(("proposed", "saved", "expired", "uncertain", "rejected", "result"))


class AuditError(RuntimeError):
    pass


class AuditLog:
    def __init__(self, path):
        self.path = Path(path)
        self._lock = threading.Lock()
        self._last = None

    @staticmethod
    def ticket_hash(ticket):
        if not ticket:
            return ""
        return hashlib.sha256(str(ticket).encode("utf-8")).hexdigest()[:16]

    @staticmethod
    def entry_hash(entry):
        """SHA-256 of the canonical entry (without its own ``hash`` field)."""
        body = {k: v for k, v in entry.items() if k != "hash"}
        canonical = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def _last_hash(self):
        """Hash of the last already-written line (for prev), or "" when none."""
        if self._last is not None:
            return self._last
        if not self.path.is_file():
            return ""
        last = ""
        try:
            for line in self.path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    last = line
        except OSError:
            return ""
        try:
            item = json.loads(last)
        except ValueError:
            return ""
        return str(item.get("hash", "")) if isinstance(item, dict) else ""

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
                if key in ("text", "body", "ticket", "prompt", "question", "content",
                           "prev", "hash"):
                    continue
                entry[key] = value
        try:
            with self._lock:
                # Tamper-evident chain: each line commits to the previous line's
                # hash.  Legacy lines written before chaining still verify.
                entry["prev"] = self._last_hash()
                entry["hash"] = self.entry_hash(entry)
                line = json.dumps(entry, ensure_ascii=False) + "\n"
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with self.path.open("a", encoding="utf-8") as stream:
                    stream.write(line)
                    stream.flush()
                self._last = entry["hash"]
        except OSError as exc:
            raise AuditError(f"Cannot write audit log: {exc}") from exc
        return entry

    def read(self):
        if not self.path.exists():
            return []
        return [json.loads(line) for line in self.path.read_text(encoding="utf-8").splitlines() if line.strip()]


def verify_chain(path):
    """Verify the tamper-evident audit hash chain; returns counts only.

    ``{"ok", "lines", "chained", "legacy", "broken", "reason"}``.  A missing
    file is an empty, valid chain.  Legacy lines without ``hash`` (written
    before chaining existed) are counted and do not fail verification.
    """
    path = Path(path) if path else None
    report = {"ok": True, "lines": 0, "chained": 0, "legacy": 0, "broken": None, "reason": ""}
    if path is None or not path.is_file():
        return report
    prev = ""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        report.update(ok=False, broken=0, reason="unreadable")
        return report
    for index, line in enumerate(lines):
        if not line.strip():
            continue
        report["lines"] += 1
        try:
            entry = json.loads(line)
        except ValueError:
            report.update(ok=False, broken=report["lines"], reason="invalid_json")
            break
        if not isinstance(entry, dict):
            report.update(ok=False, broken=report["lines"], reason="invalid_entry")
            break
        if "hash" not in entry:
            report["legacy"] += 1
            prev = ""
            continue
        if entry.get("prev", "") != prev:
            report.update(ok=False, broken=report["lines"], reason="prev_mismatch")
            break
        if AuditLog.entry_hash(entry) != entry.get("hash"):
            report.update(ok=False, broken=report["lines"], reason="hash_mismatch")
            break
        report["chained"] += 1
        prev = entry["hash"]
    return report
