"""S6 foundation: explicit correction, forgetting and retention for local memory.

MemoryStore already stores encrypted, revisioned snapshots and supports
``forget`` (a tombstone that blocks old copies from returning).  What was
missing was a small, explicit user-facing flow: correct a memory (new revision
of the same id), forget one, or apply a retention policy by source and age.

This module is read/write only against the caller-supplied MemoryStore.  It
never decides on its own what the user meant: callers pass the item id and the
new text after the user has confirmed.  Every change is written as a new
revision or a tombstone; the previous revision is not silently overwritten
until the store accepts the new one.  No network, no model, no background
deletion.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
from contextlib import closing
from pathlib import Path

from memory_store import MemoryStore, validate


class MemoryGovernanceError(ValueError):
    pass


def _now_ms(now=None):
    if now is None:
        now = dt.datetime.now()
    if not isinstance(now, dt.datetime):
        raise TypeError("now must be a datetime")
    return int(now.timestamp() * 1000)


def correct(store: MemoryStore, item_id: str, new_text: str, *, owner: str | None = None, now=None):
    """Create the next revision of one memory with new text.

    The item must exist and be visible to ``owner`` (when given).  Deleted
    memories cannot be corrected back to life; that requires a new item.
    Returns the saved item (revision incremented, confirmed time updated).
    """
    new_text = (new_text or "").strip()
    if not new_text:
        raise MemoryGovernanceError("Memory text cannot be empty")
    with closing(store.open()) as conn:
        row = MemoryStore.fetch(conn, item_id)
        if not row:
            raise MemoryGovernanceError("Memory not found")
        if row.get("deleted"):
            raise MemoryGovernanceError("Memory was deleted; create a new one instead")
        if owner is not None:
            origins = conn.execute("SELECT 1 FROM sqlite_master WHERE name='origins'").fetchone()
            if not origins:
                raise PermissionError("Memory has no owner")
            owner_row = conn.execute("SELECT owner FROM origins WHERE id=?", (item_id,)).fetchone()
            if not owner_row or owner_row[0] != owner:
                raise PermissionError("Memory belongs to another owner")
        old = row["item"]
    new_item = dict(
        id=old["id"],
        revision=old["revision"] + 1,
        confirmed=_now_ms(now),
        source=old["source"],
        text=new_text,
    )
    if "snapshot" in old:
        new_item["snapshot"] = old["snapshot"]
    validate(new_item)
    code = store.save(new_item, owner)
    if code not in ("UPDATED", "SAVED"):
        raise MemoryGovernanceError(f"Store rejected correction: {code}")
    return new_item


def forget(store: MemoryStore, item_id: str, *, owner: str | None = None):
    """Tombstone one memory after checking ownership.  Idempotent."""
    with closing(store.open()) as conn:
        row = MemoryStore.fetch(conn, item_id)
        if not row:
            raise MemoryGovernanceError("Memory not found")
        if row.get("deleted"):
            return True
        if owner is not None:
            owner_row = conn.execute("SELECT owner FROM origins WHERE id=?", (item_id,)).fetchone()
            if not owner_row or owner_row[0] != owner:
                raise PermissionError("Memory belongs to another owner")
        item = row["item"]
    store.forget(item)
    return True


def forget_owner(store: MemoryStore, owner: str):
    """Tombstone every memory attributed to one owner (e.g. device revoked)."""
    if not owner:
        raise ValueError("Missing owner")
    with closing(store.open()) as conn:
        rows = conn.execute(
            "SELECT m.id FROM memories m JOIN origins o ON o.id=m.id WHERE o.owner=? AND m.payload IS NOT NULL",
            (owner,),
        ).fetchall()
    count = 0
    for (item_id,) in rows:
        if forget(store, item_id, owner=owner):
            count += 1
    return count


def retention(store: MemoryStore, *, keep_days: int, sources: tuple[str, ...] | None = None, owner: str | None = None, now=None):
    """Forget memories older than ``keep_days`` in the selected sources.

    ``sources=None`` means all sources.  ``owner=None`` means every owner; when
    an owner is given only that owner's records are considered.  Returns the
    list of forgotten ids.  Callers should show the count/ids to the user and
    get explicit consent before running this.
    """
    if type(keep_days) is not int or keep_days < 0:
        raise ValueError("keep_days must be a non-negative integer")
    cutoff = _now_ms(now) - keep_days * 24 * 60 * 60 * 1000
    with closing(store.open()) as conn:
        rows = conn.execute("SELECT id FROM memories WHERE payload IS NOT NULL").fetchall()
        owners = {}
        if conn.execute("SELECT 1 FROM sqlite_master WHERE name='origins'").fetchone():
            owners = dict(conn.execute("SELECT id, owner FROM origins").fetchall())
        old = []
        for (item_id,) in rows:
            row = MemoryStore.fetch(conn, item_id)
            if not row or row.get("deleted"):
                continue
            item = row["item"]
            if sources is not None and item["source"] not in sources:
                continue
            if owner is not None and owners.get(item_id) != owner:
                continue
            if item["confirmed"] < cutoff:
                old.append((item_id, owners.get(item_id)))
    forgotten = []
    for item_id, item_owner in old:
        if forget(store, item_id, owner=item_owner):
            forgotten.append(item_id)
    return forgotten


def audit(store: MemoryStore, path, action: str, item_id: str, *, owner: str | None = None, now=None):
    """Append a one-line JSONL audit record (id/action/time only, no text)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    entry = {
        "ts": dt.datetime.fromtimestamp((_now_ms(now)) / 1000).isoformat(timespec="seconds"),
        "action": action,
        "id": hashlib.sha256(item_id.encode()).hexdigest()[:16],
        "owner": (owner or "")[:24],
    }
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return entry
