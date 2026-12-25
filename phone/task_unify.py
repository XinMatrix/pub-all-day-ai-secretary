"""S12 foundation: one local view of phone reminders and computer tasks.

Today the phone stores its own reminders (Reminder.java) and the PC keeps
Planner reminders/tasks separately; 0.29–0.30 only unified their display.
This module is a small, deterministic merge layer for the software side:

* It merges explicitly supplied phone reminders and PC Planner rows into one
  list keyed by a stable id, with a single state vocabulary (open / done /
  cancelled / tentative) and one due timestamp.
* It deduplicates by content + due time so the same thing entered on both
  sides does not show twice.  It never invents a match by fuzzy similarity.
* Updates (done / reopen / later / cancel) are recorded as explicit actions
  and applied to whichever side owns the item; nothing is sent over the
  network and no phone API is called here.

Callers (the phone UI or PC service) must still confirm a write with the
user.  This module only computes the unified list and validates transitions.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
from dataclasses import dataclass, field

STATES = ("open", "done", "cancelled", "tentative")


@dataclass(frozen=True)
class UnifiedTask:
    id: str
    text: str
    due: dt.datetime | None
    state: str = "open"
    source: str = "pc"          # pc | phone
    origin: str = ""            # e.g. 桌面提醒 / 手机提醒 / 候选
    note: str = ""

    def key(self):
        return self.id

    def as_dict(self):
        return {
            "id": self.id,
            "text": self.text,
            "due": self.due.isoformat(timespec="seconds") if self.due else None,
            "state": self.state,
            "source": self.source,
            "origin": self.origin,
            "note": self.note,
        }


def _parse(value):
    if value is None or value == "":
        return None
    if isinstance(value, dt.datetime):
        return value.replace(tzinfo=None)
    return dt.datetime.fromisoformat(str(value)).replace(tzinfo=None)


def _norm(text):
    return re.sub(r"[\s，,。；;！!？?]+", "", text or "").casefold()


def content_key(text, due):
    raw = _norm(text) + "|" + (due.isoformat(timespec="minutes") if due else "")
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _pc_state(row, state):
    if row.get("candidate"):
        return "tentative"
    token = _token(row)
    if token in state.get("closed", {}):
        return "done"
    return "open"


def _token(row):
    import hashlib as _h

    key = [row.get(k) for k in ("id", "text", "at", "person", "project", "kind")]
    return _h.sha256(json.dumps(key).encode()).hexdigest()


def pc_tasks(planner_state, owner=None):
    """Convert Planner ``added`` rows (optionally only one owner) to UnifiedTask."""
    out = []
    for row in planner_state.get("added", []):
        if owner is not None and row.get("owner") != owner:
            continue
        token = _token(row)
        due = planner_state.get("later", {}).get(token) or row.get("at")
        out.append(
            UnifiedTask(
                id="pc-" + row["id"],
                text=row["text"],
                due=_parse(due),
                state=_pc_state(row, planner_state),
                source="pc",
                origin=row.get("origin", "电脑提醒"),
                note="candidate" if row.get("candidate") else "",
            )
        )
    return out


def phone_tasks(reminders):
    """Convert phone reminder snapshots to UnifiedTask.

    Accepts dicts with id/text/due(or at)/done/active/repeat fields; phone
    storage schema is owned by Reminder.java, so callers pass a plain view.
    """
    out = []
    for row in reminders or []:
        text = (row.get("text") or "").strip()
        if not text:
            continue
        done = bool(row.get("done"))
        cancelled = bool(row.get("cancelled"))
        out.append(
            UnifiedTask(
                id="phone-" + str(row.get("id") or content_key(text, _parse(row.get("due") or row.get("at")))),
                text=text,
                due=_parse(row.get("due") or row.get("at")),
                state="cancelled" if cancelled else ("done" if done else "open"),
                source="phone",
                origin="手机提醒",
                note=row.get("repeat", "") or "",
            )
        )
    return out


def merge(pc=(), phone=()):
    """Merge both sides, deduplicating same text + same due minute.

    When both sides have the same item, the PC task is kept and the phone id is
    recorded in ``note`` as ``alias:<id>`` so a later update can target both.
    The returned list is sorted by due time (None last), then text.
    """
    merged = {}
    by_key = {}
    for t in list(pc) + list(phone):
        if t.state not in STATES:
            raise ValueError("Unknown task state")
        k = content_key(t.text, t.due)
        if k in by_key:
            kept = by_key[k]
            if kept.source == "pc" and t.source == "phone":
                merged[kept.id] = kept.__class__(
                    **{**kept.__dict__, "note": (kept.note + " alias:" + t.id).strip()}
                )
            continue
        by_key[k] = t
        merged[t.id] = t
    items = list(merged.values())
    items.sort(key=lambda t: (t.due is None, t.due or dt.datetime.max, t.text))
    return items


def find(items, item_id):
    for t in items:
        if t.id == item_id or ("alias:" + item_id) in t.note:
            return t
    return None


def change(items, item_id, action, *, now=None):
    """Return a new list with one task transitioned.

    action: done | reopen | cancel | later (needs ``now``; +15 minutes).
    """
    if action not in ("done", "reopen", "cancel", "later"):
        raise ValueError("Unknown action")
    out = []
    found = False
    for t in items:
        if t.id == item_id or ("alias:" + item_id) in t.note:
            found = True
            if action == "done":
                t = UnifiedTask(**{**t.__dict__, "state": "done"})
            elif action == "reopen":
                t = UnifiedTask(**{**t.__dict__, "state": "open"})
            elif action == "cancel":
                t = UnifiedTask(**{**t.__dict__, "state": "cancelled"})
            elif action == "later":
                if now is None:
                    raise ValueError("later needs now")
                t = UnifiedTask(**{**t.__dict__, "due": (t.due or now) + dt.timedelta(minutes=15), "state": "open"})
        out.append(t)
    if not found:
        raise KeyError(item_id)
    out.sort(key=lambda t: (t.due is None, t.due or dt.datetime.max, t.text))
    return out


def pending(items, now=None):
    """Open/tentative items due by ``now`` (overdue first)."""
    now = now or dt.datetime.now()
    rows = [t for t in items if t.state in ("open", "tentative") and t.due is not None and t.due <= now]
    return sorted(rows, key=lambda t: t.due)


def brief(items, now=None):
    """Short counts + titles for a display (never used for silent writes)."""
    now = now or dt.datetime.now()
    open_items = [t for t in items if t.state == "open"]
    due = pending(items, now)
    return {
        "open": len(open_items),
        "due": len(due),
        "titles": [t.text for t in (due or open_items)[:5]],
    }
