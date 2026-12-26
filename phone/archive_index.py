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
        self.max_evidence = 3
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

    def ask(self, question, now, *, semantic=False):
        """Answer like ``ArchiveBridge.ask`` but keep the persistent index in sync.

        Day-plan/diary/tasks phrasings use the bridge's deterministic router
        (real records, same owner and second-read checks); everything else is
        answered from the incremental file index after syncing the latest
        authorised source records.
        """
        self.bridge._now = now
        # Explicit dated questions ("上周五…", "12月18日…") may reach one date
        # outside the normal lookback window; load it exactly like the bridge.
        if not semantic:
            self.bridge._records = self.bridge._load(now, self.bridge._extra_dates(question, now))
            routed = self.bridge._route(question, now)
            if routed is not None:
                return routed
        self.sync(now)
        from archive_rag import EvidenceItem, Result, _snippet, _tokens

        hits = self.index.search(self.scope, question, mode="hybrid", limit=self.max_evidence)
        if not hits:
            return Result("insufficient", "在获准的本地资料里没有查到可核对的记录，不能据此推测。", reason="no_evidence")
        items = tuple(
            EvidenceItem(
                ref=e.record.key,
                kind=e.record.kind,
                at=e.record.at,
                said_at=e.record.at if e.record.kind == "voice" else None,
                due=e.record.due,
                state=e.record.state,
                excerpt=_snippet(e.record.text, _tokens(question), cap=120),
                role="support",
                revision=e.record.revision,
            )
            for e in hits[: self.max_evidence]
        )
        text = "；".join(e.excerpt.rstrip("。；; ") for e in items) + "。\n" + "\n".join(e.cite() for e in items)
        return Result("answered", text, citations=items, evidence=items, reason="indexed")

    def stats(self):
        """Small status dict for the maintenance page (no content)."""
        from contextlib import closing

        try:
            size = self.path.stat().st_size if self.path.exists() else 0
        except OSError:
            size = 0
        counts = {}
        try:
            with closing(self.index.db.execute("SELECT kind, COUNT(*) n FROM catalog WHERE revoked=0 AND state!='deleted' GROUP BY kind")) as rows:
                counts = {kind: n for kind, n in rows}
        except Exception:
            counts = {}
        return {"owner": self.owner[:8], "records": sum(counts.values()), "kinds": counts, "bytes": size}

    def purge(self):
        """Remove this owner's index files (used when a device is unpaired).

        The authoritative archive is untouched; a later pairing rebuilds from
        source.  Missing files are fine (idempotent).
        """
        try:
            self.index.close()
        except Exception:
            pass
        for path in (self.path, Path(str(self.path) + "-wal"), Path(str(self.path) + "-shm"), Path(str(self.path) + "-journal")):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


def owner_index_path(private_dir, owner):
    return Path(private_dir) / f"archive-{owner[:16]}.sqlite3"


def archive_index(lab, owner, private_dir, *, days=7, encoder=None):
    """Convenience constructor with a per-owner file under ``private_dir``."""
    return ArchiveIndex(lab, owner, owner_index_path(private_dir, owner), days=days, encoder=encoder)


def purge_owner_index(private_dir, owner):
    """Delete one owner's persisted index files after unpairing (idempotent)."""
    path = owner_index_path(private_dir, owner)
    removed = []
    for candidate in (path, Path(str(path) + "-wal"), Path(str(path) + "-shm"), Path(str(path) + "-journal")):
        if candidate.exists():
            candidate.unlink()
            removed.append(str(candidate))
    return removed
