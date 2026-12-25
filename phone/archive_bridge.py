"""Opt-in bridge from the real local archive to the evidence-first RAG.

Only the paired owner's DayBook entries, attributed MemoryStore items and
attributed Planner reminders are read.  Everything stays on this PC: no cloud
client, model API, network or tool runtime is imported or called.  The module
is read-only; it never edits, confirms, deletes or sends anything.

The production default is unchanged: ``Research`` only calls this bridge when
``archive_rag`` is explicitly enabled (``--archive-rag``).  The bridge is
deliberately small: it re-builds a bounded in-memory snapshot per question and
uses the same second-read fingerprint check as ``archive_rag``.
"""

from __future__ import annotations

import datetime as dt
from contextlib import closing

from archive_rag import ArchiveRag, ArchiveRecord, Grant
from day_book import DayBook, MEALS, overview
from hybrid_memory import KINDS
from planner import token as task_token
from web_answer import SECRET

_STATE = {"安排": "confirmed", "待定": "tentative", "取消": "cancelled", "待确认": "tentative"}


class ArchiveBridge:
    """Read the paired phone's local records and answer with bounded evidence."""

    def __init__(self, lab, owner, *, days=7, encoder=None, max_evidence=3):
        if not owner:
            raise ValueError("Missing owner")
        if not isinstance(days, int) or not 1 <= days <= 180:
            raise ValueError("days must be within 1..180")
        self.lab = lab
        self.owner = owner
        self.days = days
        self.encoder = encoder
        self.max_evidence = max_evidence
        self._tz = dt.datetime.now().astimezone().tzinfo
        self._now = None

    # -- record builders (also used by the authoritative reader) -----------
    def _voice(self, day, entry, raw):
        if entry.kind == "提问" or entry.title == "未提取":
            return None
        at = dt.datetime.combine(day, dt.time.fromisoformat(entry.stamp))
        series = f"meal/{day.isoformat()}/{entry.topic}" if entry.topic in MEALS.values() else ""
        return ArchiveRecord(
            id=f"voice-{day:%Y%m%d}-{entry.uid}",
            kind="voice",
            owner=self.owner,
            at=at,
            text=raw,
            state=_STATE.get(entry.kind, "observed"),
            revision=1,
            series=series,
            tags=" ".join((entry.topic, entry.title, entry.tags)),
            said_at=at,
            locator=f"voice/{day.isoformat()}/{entry.uid}",
        )

    def _diary(self, day, entries):
        return ArchiveRecord(
            id=f"diary-{day:%Y%m%d}",
            kind="diary",
            owner=self.owner,
            at=dt.datetime.combine(day, dt.time.min),
            text=overview(entries),
            state="observed",
            revision=1,
            tags="",
            locator=f"diary/{day.isoformat()}",
        )

    def _memory(self, item):
        confirmed = dt.datetime.fromtimestamp(item["confirmed"] / 1000, self._tz).replace(tzinfo=None)
        return ArchiveRecord(
            id="memory-" + item["id"],
            kind="memory",
            owner=self.owner,
            at=confirmed,
            text=item["text"],
            state="confirmed",
            revision=item["revision"],
            tags="",
            locator="memory/" + item["id"],
        )

    def _task(self, item, state, now):
        t = task_token(item)
        done = t in state["closed"]
        later = state["later"].get(t)
        due = dt.datetime.fromisoformat(later) if later else dt.datetime.fromisoformat(item["at"])
        # Planner stores only the reminder time (its ``at``), not a creation
        # time.  Use the earlier of due and the query time as the record time so
        # a future reminder is visible now; the real due time stays in ``due``.
        at = min(due, now)
        return ArchiveRecord(
            id="task-" + item["id"],
            kind="task",
            owner=self.owner,
            at=at,
            text=item["text"],
            state="done" if done else ("tentative" if item.get("candidate") else "open"),
            revision=1,
            tags="",
            due=due,
            locator="task/" + item["id"],
        )

    # -- snapshot and authoritative re-read --------------------------------
    def _load(self, now):
        records = {}
        day = self.lab.day
        if day:
            remaining = 240
            for i in range(self.days):
                if remaining <= 0:
                    break
                date = now.date() - dt.timedelta(days=i)
                with day.lock:
                    path = day.path(date)
                    # DayBook is keyed by the paired phone.  A different owner
                    # has no DayBook records; never read another owner's files.
                    if path.parent.name != self.owner:
                        break
                    entries, start = DayBook.directory(path)
                if not entries:
                    continue
                selected = entries[-remaining:]
                remaining -= len(selected)
                summary = self._diary(date, entries)
                if not SECRET.search(summary.text):
                    records[summary.id] = summary
                for entry in selected:
                    raw = DayBook.original(path, start, entry)
                    if SECRET.search(raw):
                        continue
                    record = self._voice(date, entry, raw)
                    if record:
                        records[record.id] = record
        memory = self.lab.memory
        if memory:
            for item in memory.scoped(self.owner, 80):
                if SECRET.search(item["text"]):
                    continue
                record = self._memory(item)
                records[record.id] = record
        agent = self.lab.agent
        if agent:
            with agent.lock:
                state = agent.plan.load()
            for item in state["added"][-80:]:
                if item.get("owner") != self.owner or SECRET.search(item["text"]):
                    continue
                record = self._task(item, state, now)
                records[record.id] = record
        return records

    def _read(self, owner, ref):
        if owner != self.owner:
            return None
        day = self.lab.day
        if ref.startswith("voice-") and day:
            date_text, _, uid = ref[len("voice-") :].partition("-")
            try:
                date = dt.date(int(date_text[:4]), int(date_text[4:6]), int(date_text[6:8]))
            except (ValueError, TypeError):
                return None
            with day.lock:
                path = day.path(date)
                if path.parent.name != self.owner:
                    return None
                entries, start = DayBook.directory(path)
                entry = next((e for e in entries if e.uid == uid), None)
                if entry is None:
                    return None
                raw = DayBook.original(path, start, entry)
            if SECRET.search(raw):
                return None
            return self._voice(date, entry, raw)
        if ref.startswith("diary-") and day:
            date_text = ref[len("diary-") :]
            try:
                date = dt.date(int(date_text[:4]), int(date_text[4:6]), int(date_text[6:8]))
            except (ValueError, TypeError):
                return None
            with day.lock:
                path = day.path(date)
                if path.parent.name != self.owner:
                    return None
                entries, _ = DayBook.directory(path)
            if not entries:
                return None
            summary = self._diary(date, entries)
            return None if SECRET.search(summary.text) else summary
        if ref.startswith("memory-") and self.lab.memory:
            key = ref[len("memory-") :]
            memory = self.lab.memory
            with closing(memory.open()) as conn:
                if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='origins'").fetchone():
                    return None
                row = conn.execute("SELECT owner FROM origins WHERE id=?", (key,)).fetchone()
                if not row or row[0] != self.owner:
                    return None
                obj = memory.fetch(conn, key)
            if not obj or obj.get("deleted"):
                return None
            item = obj["item"]
            if SECRET.search(item["text"]):
                return None
            return self._memory(item)
        if ref.startswith("task-") and self.lab.agent:
            key = ref[len("task-") :]
            with self.lab.agent.lock:
                state = self.lab.agent.plan.load()
            item = next((x for x in state["added"] if x.get("id") == key), None)
            if item is None or item.get("owner") != self.owner or SECRET.search(item["text"]):
                return None
            return self._task(item, state, self._now)
        return None

    def ask(self, question, now):
        """Return an ``archive_rag.Result`` (or None when there is no data)."""
        if not isinstance(question, str) or not question.strip():
            raise ValueError("Missing question")
        if not isinstance(now, dt.datetime) or now.tzinfo is not None:
            raise ValueError("now must be a naive local datetime")
        self._now = now
        records = self._load(now)
        if not records:
            return None
        grant = Grant.of(self.owner, KINDS, grant_id="archive-bridge")
        rag = ArchiveRag(
            self.owner,
            records.values(),
            self.encoder,
            reader=self._read,
            max_evidence=self.max_evidence,
        )
        return rag.ask(question, now, grant)
