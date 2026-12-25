"""Persistent incremental index over the paired phone's real local archive.

This is the S3 step: the evidence-first records built by ``ArchiveBridge`` are
mirrored into a per-owner SQLite file via ``hybrid_incremental.IncrementalIndex``
so repeated questions do not rebuild an in-memory catalog each time.

Scope and safety:

* One file per owner, stored under a caller-provided private directory (never
  inside the repository; the file is metadata + vectors, not raw text, but it
  is still sensitive and relies on the OS account / disk protection).
* The index is read-only with respect to the archive: it only caches what the
  bridge already reads.  The authoritative reader is still ``ArchiveBridge``;
  every candidate is re-read and fingerprint-checked before it is returned.
* ``sync`` passes the currently authorised keys, so deleted or revoked records
  disappear from the index immediately.  ``rebuild`` reconstructs from the
  source and replaces the file atomically.
* Nothing here is wired into the default 0.35 service; it is opt-in and tested
  with synthetic data only.
"""

from __future__ import annotations

import datetime as dt
from contextlib import closing
from pathlib import Path

from archive_bridge import ArchiveBridge
from hybrid_incremental import IncrementalIndex, rebuild as _rebuild
from hybrid_memory import KINDS, Record, Scope


def _record(a):
    """ArchiveRecord -> hybrid_memory.Record (same key, kind, time, state)."""
    return Record(
        key=a.id,
        kind=a.kind,
        at=a.at,
        text=a.text,
        state=a.state,
        revision=a.revision,
        series=a.series,
        tags=a.tags,
        due=a.due,
    )


class ArchiveIndex:
    """Incremental file index for one owner's DayBook / memory / reminders."""

    def __init__(self, lab, owner, path, *, days=7, encoder=None):
        if not owner:
            raise ValueError("Missing owner")
        self.lab = lab
        self.owner = owner
        self.path = Path(path)
        self.days = days
        self.encoder = encoder
        self.scope = Scope(owner, KINDS)
        self.bridge = ArchiveBridge(lab, owner, days=days, encoder=encoder)
        self.index = IncrementalIndex(self.path, owner, self._read, encoder)

    # -- authoritative reader ------------------------------------------------
    def _read(self, scope, key):
        if scope != self.scope or scope.owner != self.owner:
            return None
        fresh = self.bridge._read(self.owner, key)
        if fresh is None or fresh.kind not in scope.kinds:
            return None
        return _record(fresh)

    # -- maintenance ---------------------------------------------------------
    def sync(self, now):
        """Read current authorised records and apply them incrementally.

        Returns the ``IncrementalIndex.sync`` counters plus ``total`` records
        seen from the bridge.  A record removed from the source (deleted or
        no longer attributed) is revoked because it is absent from the
        ``authorized`` key set.
        """
        self.bridge._now = now
        records = self.bridge._load(now)
        mapped = [_record(r) for r in records.values()]
        result = self.index.sync(self.scope, mapped, authorized={r.key for r in mapped})
        return dict(result)

    def rebuild(self, now):
        """Reconstruct the file from the authorised source, atomically."""
        self.bridge._now = now
        records = self.bridge._load(now)
        mapped = [_record(r) for r in records.values()]
        self.index.close()
        self.index = _rebuild(
            IncrementalIndex,
            self.path,
            self.owner,
            self._read,
            self.encoder,
            self.scope,
            mapped,
            authorized={r.key for r in mapped},
        )
        return self.index.generation

    def close(self):
        self.index.close()

    # -- queries -------------------------------------------------------------
    def search(self, question, *, now, mode="hybrid", limit=3, start=None, end=None, due=False, status=None):
        self.bridge._now = now
        return self.index.search(self.scope, question, mode=mode, limit=limit, start=start, end=end, due=due, status=status)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


def archive_index(lab, owner, private_dir, *, days=7, encoder=None):
    """Convenience constructor with a per-owner file under ``private_dir``."""
    path = Path(private_dir) / f"archive-{owner[:16]}.sqlite3"
    return ArchiveIndex(lab, owner, path, days=days, encoder=encoder)
