"""File-backed, rebuildable incremental index for the hybrid-memory experiment.

This module keeps the in-memory ``hybrid_memory.Index`` untouched.  It adds a
single-owner SQLite file with the same retrieval contract:

* ``catalog`` stores only metadata, a content fingerprint and an optional
  embedding.  Source text is never stored in ``catalog``; the caller's
  ``reader(scope, key)`` is still the only source of citable text and is called
  again at dereference time (at most ``limit`` records per query).
* ``terms`` is an FTS5 table (the same CJK bigram/Latin tokens as ``Index``).
* ``meta`` stores the owner, schema version and a monotonic ``generation``.
  Every mutating call increments it once; reopening the file restores it.
* A record becomes **revoked** when its key is removed from the current
  ``authorized`` key set (or via ``revoke``).  Revocation wipes its FTS row and
  vector immediately, but keeps ``ref/kind/stamp/state/rev/series/digest`` so
  that older or equal revisions cannot come back through an incremental sync.
  A strictly newer revision may only be accepted while the key is authorized.
* A ``deleted`` state is a final tombstone, exactly as in ``Index``.  Revoked
  and deleted rows still take part in the "is this the latest revision of the
  series" check, so revoking or deleting the latest correction never makes an
  older plan current again.

Only one owner exists per file.  A file is a single-writer SQLite database in
WAL mode; a second writer waits up to ``busy_timeout``.  ``rebuild`` builds a
fresh file next to the target, verifies it, and atomically replaces the target,
so a failure leaves the previous file intact.  All behaviour is tested with
code-generated fictional records only; no phone/desktop/network source is
attached here.

Typical use::

    index = IncrementalIndex(path, owner, reader, encoder)
    index.sync(scope, records, authorized=current_keys)
    hits = index.search(scope, "query")
    index.revoke(["voice-123"])
    index.close()

    fresh = IncrementalIndex.rebuild(path, owner, reader, encoder, scope, records, authorized=keys)
"""

from __future__ import annotations

import datetime as dt
import math
import os
import re
import sqlite3
import tempfile
from pathlib import Path

from hybrid_memory import (
    KINDS,
    STATES,
    Evidence,
    expand,
    fingerprint,
    normalize,
    supports_detail,
    topic_hint,
    words,
)

SCHEMA_VERSION = 1

__all__ = [
    "CorruptIndexError",
    "IncrementalIndex",
    "SCHEMA_VERSION",
    "rebuild",
]

_KEY = re.compile(r"[A-Za-z0-9_-]{1,80}")
_SIDECARS = ("-wal", "-shm", "-journal")
_BATCH = 16
_SYNC_COUNTS = ("total", "changed", "upserted", "tombstoned", "unchanged", "stale", "revoked", "denied")
_REVOKE_COUNTS = ("revoked", "already", "deleted", "missing")


class CorruptIndexError(RuntimeError):
    """An index file could not be read, is damaged, or is not an incremental index."""


def _sidecars(path):
    return [Path(str(path) + suffix) for suffix in _SIDECARS]


def _remove_sidecars(path):
    """Best-effort removal of a *temporary* database's WAL/SHM/journal files."""
    for item in _sidecars(path):
        try:
            item.unlink()
        except OSError:
            pass


def _remove_temp(path):
    """Best-effort removal of a temporary database and all of its sidecars."""
    for item in [Path(path), *_sidecars(path)]:
        try:
            item.unlink()
        except OSError:
            pass


def _quick_ok(con):
    """True only for a clean SQLite quick_check (works with any row_factory)."""
    rows = [tuple(row) for row in con.execute("PRAGMA quick_check").fetchall()]
    return rows == [("ok",)]


def _peek_owner(path):
    """Read the owner of a non-empty file without changing it.

    Raises CorruptIndexError for damaged files, foreign SQLite databases and
    unknown schemas.  The caller may treat those as rebuildable in ``rebuild``.
    """
    con = None
    try:
        con = sqlite3.connect(str(path), isolation_level=None, timeout=5.0)
        if not _quick_ok(con):
            raise CorruptIndexError(f"Incremental index failed its integrity check: {path}")
        names = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {"meta", "catalog", "terms"}.issubset(names):
            raise CorruptIndexError(f"Not an incremental index file: {path}")
        meta = dict(con.execute("SELECT key, value FROM meta").fetchall())
    except sqlite3.Error as exc:
        raise CorruptIndexError(f"Cannot read incremental index {path}: {exc}") from exc
    finally:
        if con is not None:
            con.close()
    if meta.get("schema") != str(SCHEMA_VERSION) or not meta.get("owner"):
        raise CorruptIndexError(f"Unsupported incremental index schema or missing owner: {path}")
    return meta["owner"]


class IncrementalIndex:
    """One owner per SQLite file; incremental, revocable and rebuildable.

    ``path`` must be a filesystem path (``":memory:"`` is rejected; use
    ``hybrid_memory.Index`` for an ephemeral index).  ``reader(scope, key)``
    must return the current ``Record`` or ``None`` and enforce the same
    ownership/visibility rules as for ``Index``; it is called at most once per
    candidate during dereference, after all metadata and revocation filters.
    ``encoder`` is the optional ``LocalEncoder``-like object; supply the same
    encoder for incremental maintenance and for semantic/hybrid queries.  A
    row written without an encoder has no vector until it changes again.

    ``generation`` reflects committed state on disk (also for other
    connections to the same file).  Operations on a closed index raise
    ``RuntimeError``.  Opening fails closed: ``PermissionError`` for a file
    owned by someone else, ``CorruptIndexError`` for damaged or foreign files.
    """

    def __init__(self, path, owner, reader, encoder=None):
        if not isinstance(owner, str) or not owner.strip():
            raise ValueError("Missing owner")
        if not callable(reader):
            raise TypeError("reader must be callable")
        if path is None or str(path) == ":memory:":
            raise ValueError("IncrementalIndex requires a filesystem path")
        self.path = Path(path)
        self.owner, self.read, self.encoder = owner, reader, encoder
        self.db = None
        self._closed = True
        if self.path.exists() and self.path.is_dir():
            raise IsADirectoryError(str(self.path))
        self.path.parent.mkdir(parents=True, exist_ok=True)

        existed = self.path.exists() and self.path.stat().st_size > 0
        if existed:
            disk_owner = _peek_owner(self.path)
            if disk_owner != owner:
                raise PermissionError("Index belongs to another owner")
            self.db = sqlite3.connect(str(self.path), isolation_level=None, timeout=5.0)
            self.db.row_factory = sqlite3.Row
            try:
                self._configure()
                self._verify_existing()
            except BaseException:
                self.db.close()
                self.db = None
                raise
        else:
            self.db = sqlite3.connect(str(self.path), isolation_level=None, timeout=5.0)
            self.db.row_factory = sqlite3.Row
            try:
                self._configure()
                self._create(owner)
            except BaseException:
                try:
                    self.db.close()
                finally:
                    self.db = None
                _remove_sidecars(self.path)
                # If this call created the file and schema creation failed,
                # leave nothing behind that a later open would mistake for a
                # valid (or merely damaged) index.
                if not existed:
                    _remove_temp(self.path)
                raise
        self._closed = False

    # -- lifecycle ---------------------------------------------------------

    def _ensure_open(self):
        if self._closed or self.db is None:
            raise RuntimeError("Incremental index is closed")

    def close(self):
        """Close the connection.  Idempotent; a clean close checkpoints the WAL."""
        if self.db is not None:
            try:
                self.db.close()
            finally:
                self.db = None
        self._closed = True

    def __enter__(self):
        self._ensure_open()
        return self

    def __exit__(self, *exc_info):
        self.close()
        return False

    def _configure(self):
        self.db.execute("PRAGMA busy_timeout=5000")
        self.db.execute("PRAGMA temp_store=MEMORY")
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        # Logical removal is immediate (FTS row + vector cleared, revoked flag
        # set).  secure_delete additionally overwrites freed cells so revoked
        # tokens/vectors are not left lying in free pages.  This is best-effort
        # at the SQLite level, not a forensic erase guarantee (WAL snapshots or
        # filesystem copies are outside this module's control).
        self.db.execute("PRAGMA secure_delete=ON")

    def _create(self, owner):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            self.db.execute("CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            self.db.execute(
                """CREATE TABLE catalog(
                    id INTEGER PRIMARY KEY,
                    ref TEXT NOT NULL UNIQUE,
                    kind TEXT NOT NULL,
                    stamp TEXT NOT NULL,
                    due TEXT,
                    state TEXT NOT NULL,
                    rev INTEGER NOT NULL,
                    series TEXT,
                    digest BLOB NOT NULL,
                    vec BLOB,
                    revoked INTEGER NOT NULL DEFAULT 0
                )"""
            )
            self.db.execute("CREATE INDEX by_date ON catalog(kind,stamp)")
            self.db.execute("CREATE INDEX by_series ON catalog(series,stamp)")
            self.db.execute("CREATE INDEX by_due ON catalog(due)")
            self.db.execute("CREATE INDEX by_revoked ON catalog(revoked)")
            self.db.execute("CREATE VIRTUAL TABLE terms USING fts5(tokens, tokenize='unicode61')")
            self.db.executemany(
                "INSERT INTO meta(key,value) VALUES(?,?)",
                (("schema", str(SCHEMA_VERSION)), ("owner", owner), ("generation", "0")),
            )
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise

    def _verify_existing(self):
        """Fail closed on a damaged file; never return partial results."""
        try:
            if not _quick_ok(self.db):
                raise CorruptIndexError(f"Incremental index failed its integrity check: {self.path}")
            names = {row[0] for row in self.db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if not {"meta", "catalog", "terms"}.issubset(names):
                raise CorruptIndexError(f"Not an incremental index file: {self.path}")
            meta = dict(self.db.execute("SELECT key, value FROM meta").fetchall())
            if meta.get("owner") != self.owner:
                raise PermissionError("Index belongs to another owner")
            if meta.get("schema") != str(SCHEMA_VERSION):
                raise CorruptIndexError(f"Unsupported incremental index schema: {self.path}")
            columns = {row[1] for row in self.db.execute("PRAGMA table_info(catalog)")}
            expected = {"id", "ref", "kind", "stamp", "due", "state", "rev", "series", "digest", "vec", "revoked"}
            if not expected.issubset(columns):
                raise CorruptIndexError(f"Catalog schema mismatch: {self.path}")
            int(meta.get("generation", ""))
            # FTS5's own structural check; read-only in effect, but must run
            # outside an explicit transaction and only after owner is verified.
            self.db.execute("INSERT INTO terms(terms) VALUES('integrity-check')")
        except sqlite3.DatabaseError as exc:
            raise CorruptIndexError(f"Damaged incremental index {self.path}: {exc}") from exc

    @property
    def generation(self):
        """Committed change counter (restored on reopen, shared across connections)."""
        self._ensure_open()
        return self._read_generation()

    def _read_generation(self):
        row = self.db.execute("SELECT value FROM meta WHERE key='generation'").fetchone()
        if row is None:
            raise CorruptIndexError("Missing generation counter")
        return int(row[0])

    def _bump_generation(self):
        value = self._read_generation() + 1
        self.db.execute("UPDATE meta SET value=? WHERE key='generation'", (str(value),))
        return value

    # -- authority and metadata -------------------------------------------

    def _check(self, scope):
        if scope.owner != self.owner or not scope.kinds or not scope.kinds.issubset(KINDS):
            raise PermissionError("Outside search scope")

    @staticmethod
    def _validate_record(r):
        if (
            not isinstance(r.key, str)
            or not _KEY.fullmatch(r.key)
            or r.state not in STATES
            or type(r.revision) is not int
            or r.revision < 1
            or r.at.tzinfo is not None
            or (r.due and r.due.tzinfo is not None)
            or (not r.text.strip() and r.state != "deleted")
        ):
            raise ValueError("Invalid metadata")

    # -- writes ------------------------------------------------------------

    def sync(self, scope, records, *, authorized=None):
        """Incrementally apply the supplied records for ``scope``.

        ``records`` may be any iterable (it is materialised once); keys must be
        unique within the call.  Metadata and scope are validated for every
        record before any write.  Only records whose fingerprint is new are
        re-embedded, in batches of 16, and only live records are embedded.

        ``authorized``, when given, is the complete set of keys of this scope
        that are still authorised: every stored row of the scope's kinds whose
        key is not in the set is revoked first (WAL, vector and FTS entries are
        wiped; its revision metadata stays as a tombstone against stale
        copies).  Revocation takes precedence over the incremental input: a
        supplied record whose key is not authorised is counted as ``denied``
        and is not applied (it cannot add a row or refresh a revision).  Rows
        of kinds outside ``scope`` are never touched by this call.

        Returns a dict with stable keys:

        ``total``      supplied records.
        ``changed``    applied records, equal to ``upserted + tombstoned``.
        ``upserted``   applied rows whose new state is live.
        ``tombstoned`` applied rows whose new state is ``deleted`` (also for
                       a first-ever tombstone).
        ``unchanged``  authorised supplied records skipped because the digest
                       matches or the revision is older than the stored one.
        ``stale``      subset of ``unchanged`` with a lower revision.
        ``revoked``    previously visible (non-deleted) rows revoked because
                       their key is not in ``authorized``.
        ``denied``     supplied records not applied because their key is not
                       in ``authorized`` (revocation wins over the input), or
                       because the stored row is revoked and the caller did
                       not supply an ``authorized`` set that includes the key.
                       Revocation is never lifted implicitly.

        Validation, conflict and encoder failures roll the whole batch back
        (including revocations); ``generation`` then stays unchanged.  Version
        rules match ``Index.ingest``: same fingerprint is a no-op, a lower
        revision is a no-op, a same-revision conflict raises ``ValueError``,
        and nothing may follow a ``deleted`` record except a stale/same-
        digest no-op.  A revoked row accepts a strictly newer revision only
        when the key is authorised again, which lifts the revocation; older or
        equal revisions never revive it.
        """
        self._ensure_open()
        self._check(scope)
        records = list(records)
        if len({r.key for r in records}) != len(records):
            raise ValueError("Duplicate revision in one batch")
        if isinstance(authorized, (str, bytes)):
            raise TypeError("authorized must be a collection of keys, not a single string")
        allowed_keys = None if authorized is None else set(authorized)
        counts = {name: 0 for name in _SYNC_COUNTS}
        counts["total"] = len(records)
        for r in records:
            if r.kind not in scope.kinds:
                raise PermissionError("Outside search scope")
            self._validate_record(r)

        kinds = sorted(scope.kinds)
        marks = ",".join("?" for _ in kinds)
        plan = []
        revoked_ids = []
        self.db.execute("BEGIN IMMEDIATE")
        try:
            # 1. Revocation pass first: what is no longer authorised must not
            #    be refreshed by this batch.
            if allowed_keys is not None:
                rows = self.db.execute(
                    f"SELECT id,ref,state,revoked FROM catalog WHERE kind IN ({marks})", kinds
                ).fetchall()
                for row in rows:
                    if row["ref"] in allowed_keys or row["revoked"]:
                        continue
                    if row["state"] != "deleted":
                        counts["revoked"] += 1
                    revoked_ids.append(row["id"])
                for rid in revoked_ids:
                    self.db.execute("DELETE FROM terms WHERE rowid=?", (rid,))
                    self.db.execute("UPDATE catalog SET revoked=1, vec=NULL WHERE id=?", (rid,))

            # 2. Plan the incremental part against the post-revocation state.
            for r in records:
                fp = fingerprint(r)
                prev = self.db.execute("SELECT * FROM catalog WHERE ref=?", (r.key,)).fetchone()
                if prev is not None and prev["kind"] != r.kind:
                    raise ValueError("Source changed")
                if allowed_keys is not None and r.key not in allowed_keys:
                    counts["denied"] += 1
                    continue
                if prev is not None:
                    if prev["digest"] == fp or r.revision < prev["rev"]:
                        counts["unchanged"] += 1
                        if r.revision < prev["rev"]:
                            counts["stale"] += 1
                        continue
                    if prev["revoked"] and allowed_keys is None:
                        # Revocation is final until the caller explicitly
                        # authorises the key again; a stale device cannot
                        # revive it merely by omitting the authorised set.
                        counts["denied"] += 1
                        continue
                    if prev["rev"] == r.revision or prev["state"] == "deleted":
                        raise ValueError("Conflicting revision or deleted record")
                plan.append((r, prev, r.state != "deleted", fp))

            # 3. Embed only live, changed records, keeping Index's batching
            #    (chunks of 16 changed records; tombstones consume a slot).
            vectors = {}
            if self.encoder is not None and plan:
                for start in range(0, len(plan), _BATCH):
                    chunk = plan[start : start + _BATCH]
                    docs = [r.text + " " + r.tags for r, _prev, live, _fp in chunk if live]
                    encoded = iter(self.encoder.encode(docs)) if docs else None
                    for offset, (r, _prev, live, _fp) in enumerate(chunk):
                        if live and encoded is not None:
                            vectors[start + offset] = next(encoded).astype("<f4").tobytes()

            # 4. Apply the plan in one transaction.
            for position, (r, prev, live, fp) in enumerate(plan):
                vec = vectors.get(position) if live else None
                stamp = r.at.isoformat()
                due = r.due.isoformat() if r.due else None
                if prev is None:
                    cur = self.db.execute(
                        """INSERT INTO catalog(ref,kind,stamp,due,state,rev,series,digest,vec,revoked)
                        VALUES(?,?,?,?,?,?,?,?,?,0)""",
                        (r.key, r.kind, stamp, due, r.state, r.revision, r.series, fp, vec),
                    )
                    rid = cur.lastrowid
                else:
                    rid = prev["id"]
                    self.db.execute("DELETE FROM terms WHERE rowid=?", (rid,))
                    self.db.execute(
                        """UPDATE catalog SET kind=?,stamp=?,due=?,state=?,rev=?,series=?,digest=?,vec=?,revoked=0
                        WHERE id=?""",
                        (r.kind, stamp, due, r.state, r.revision, r.series, fp, vec, rid),
                    )
                if live:
                    body = r.text + " " + r.tags
                    tokens = " ".join(words(body + " " + expand(body)))
                    self.db.execute("INSERT INTO terms(rowid,tokens) VALUES(?,?)", (rid, tokens))
                    counts["upserted"] += 1
                else:
                    counts["tombstoned"] += 1
            counts["changed"] = counts["upserted"] + counts["tombstoned"]
            # A revoked deleted tombstone still changed metadata, so any
            # revocation counts as a mutation even though it was already hidden.
            if counts["changed"] or revoked_ids:
                self._bump_generation()
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        return counts

    def revoke(self, keys):
        """Immediately revoke existing records by opaque key (any kind of this owner).

        ``keys`` may be any iterable; duplicates are collapsed.  Live rows get
        ``revoked=1`` and lose their FTS row and vector in the same
        transaction.  Deleted tombstones are only flagged.  Repeating a
        revocation is a no-op and does not bump ``generation``.  Revocation is
        final for the current revision: an equal or older revision stays
        hidden; only a strictly newer authorised revision can be accepted by
        ``sync`` (or a rebuild from a source that no longer lists the key).
        Nothing is deleted: the kept metadata blocks stale copies.

        Returns ``{"revoked": newly hidden live rows, "already": keys that
        were already revoked, "deleted": rows already in state=deleted that
        were newly flagged, "missing": keys with no row}``.
        """
        self._ensure_open()
        if isinstance(keys, str):
            keys = [keys]
        distinct = list(dict.fromkeys(keys))
        counts = {name: 0 for name in _REVOKE_COUNTS}
        mutated = False
        self.db.execute("BEGIN IMMEDIATE")
        try:
            for key in distinct:
                row = self.db.execute("SELECT id,state,revoked FROM catalog WHERE ref=?", (key,)).fetchone()
                if row is None:
                    counts["missing"] += 1
                    continue
                if row["revoked"]:
                    counts["already"] += 1
                    continue
                self.db.execute("DELETE FROM terms WHERE rowid=?", (row["id"],))
                self.db.execute("UPDATE catalog SET revoked=1, vec=NULL WHERE id=?", (row["id"],))
                mutated = True
                if row["state"] == "deleted":
                    counts["deleted"] += 1
                else:
                    counts["revoked"] += 1
            if mutated:
                self._bump_generation()
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        return counts

    # -- reads -------------------------------------------------------------

    def first_time(self, scope, record):
        """First timestamp of the record's series in scope, as in ``Index.first_time``.

        Revoked and deleted rows never substantiate a series start.
        """
        self._ensure_open()
        self._check(scope)
        if not record.series or record.kind not in scope.kinds:
            raise ValueError("Missing or inaccessible series")
        marks = ",".join("?" for _ in scope.kinds)
        row = self.db.execute(
            f"""SELECT MIN(stamp) FROM catalog WHERE kind IN ({marks})
            AND state!='deleted' AND revoked=0 AND series=? AND stamp<=?""",
            [*sorted(scope.kinds), record.series, record.at.isoformat()],
        ).fetchone()
        return dt.datetime.fromisoformat(row[0]) if row[0] else record.at

    def search(
        self,
        scope,
        query,
        *,
        mode="hybrid",
        start=None,
        end=None,
        due=False,
        status=None,
        history=False,
        limit=3,
        minimum=0.525,
    ):
        """Search the index with the same semantics as ``hybrid_memory.Index.search``.

        Permission and owner checks happen before any candidate row is read.
        Revoked and deleted rows are not in the allowed set; nor is an older
        revision of a series when a later row (including a revoked or deleted
        one) exists.  ``history=True`` exposes superseded revisions but never
        revoked/deleted rows.  Reader results are re-validated (key, kind,
        scope, fingerprint) and ``supports_detail`` still gates the final
        evidence.  At most five candidates are returned (``limit`` <= 5) and at
        most ``limit`` reader calls are made.  Returned ``Evidence`` holds only
        what the reader just returned, never a catalog column.
        """
        self._ensure_open()
        self._check(scope)
        if mode not in ("lexical", "semantic", "hybrid") or not 1 <= limit <= 5 or len(query) > 240:
            raise ValueError("Invalid search request")
        if mode == "semantic" and self.encoder is None:
            raise ValueError("No local encoder")
        if status and status not in STATES:
            raise ValueError("Unknown status")
        if not math.isfinite(minimum) or not 0 <= minimum <= 1:
            raise ValueError("Invalid score threshold")
        if start and end and start >= end:
            raise ValueError("Invalid range")
        kinds = sorted(scope.kinds)
        marks = ",".join("?" for _ in kinds)
        field = "due" if due else "stamp"
        clauses = [f"kind IN ({marks})"]
        args = list(kinds)
        if due:
            clauses.append("due IS NOT NULL")
        for bound, sign in ((start, ">="), (end, "<")):
            if bound:
                clauses.append(field + sign + "?")
                args.append(bound.isoformat())
        # Resolve replacements before matching terms/status. A later cancellation,
        # deletion or revocation must not make an older plan current again; that
        # is why the EXISTS subquery deliberately does not filter b.revoked.
        where = " AND ".join(clauses)
        current = "a.revoked=0 AND a.state!='deleted'"
        if not history:
            current += f""" AND (a.series='' OR NOT EXISTS (
                SELECT 1 FROM catalog b WHERE b.series=a.series AND {where}
                AND (b.stamp,b.ref)>(a.stamp,a.ref)))"""
            args = args + args
        if status:
            current += " AND a.state=?"
            args.append(status)
        cte = f"""WITH allowed AS (
            SELECT id,ref,kind,stamp,due,state,series,rev,digest
            FROM catalog a WHERE {where} AND {current}) """
        query = query.strip()
        ranks = {}
        scores = {}
        rows = {}

        def add(row, channel, position, weight=1.0):
            key = row["id"]
            rows[key] = row
            ranks.setdefault(key, []).append(channel)
            scores[key] = scores.get(key, 0) + weight / (12 + position)

        if not query:
            if not (start or end or status):
                raise ValueError("Select a date or state")
            order = "due ASC" if due else "stamp DESC"
            for i, row in enumerate(
                self.db.execute(cte + f"SELECT * FROM allowed ORDER BY {order},ref LIMIT ?", [*args, limit])
            ):
                add(row, "metadata", i)
        elif not re.search(r"[a-z0-9\u3400-\u9fff]", normalize(query)):
            return []
        else:
            hint = topic_hint(query)
            category = expand(query)
            tokens = list(dict.fromkeys(words(query + " " + hint + " " + category)))
            anchors = set(words(hint + " " + category))
            codes = {t for t in tokens if t.isascii() and any(c.isdigit() for c in t)}
            existence = bool(re.search(r"是否|有没有|是不是|有无", query))
            exact = bool(codes or existence)
            # For existence questions, require evidence of the qualifier as well
            # as the generic noun. Similarity alone cannot confirm a fact.
            core = set(words(re.sub(r"有没有|有无|是否|是不是|[的了我你吗呢？?]", " ", query)))
            partial = {}
            if tokens and mode != "semantic":
                expr = " OR ".join('"' + token + '"' for token in tokens)
                sql = (
                    cte
                    + """SELECT a.*,terms.tokens,bm25(terms) AS quality FROM terms
                    JOIN allowed a ON a.id=terms.rowid WHERE terms MATCH ?
                    ORDER BY quality,stamp DESC,ref LIMIT 30"""
                )
                for i, row in enumerate(self.db.execute(sql, [*args, expr])):
                    covered = set(tokens).intersection(row["tokens"].split())
                    fraction = len(covered) / len(tokens)
                    # A single coincidental pair in a long question is a poor match.
                    if existence and core and len(core & covered) * 2 <= len(core):
                        continue
                    if not codes.issubset(covered):
                        continue
                    partial[row["id"]] = fraction
                    if fraction >= 0.30 or anchors & covered or (len(covered) >= 2 and fraction >= 0.20):
                        # A tentative option is weaker than an explicit update for
                        # equally relevant topics. Never suppress its status label.
                        weight = 0.65 + fraction
                        if row["state"] == "tentative" and not status:
                            weight *= 0.80
                        add(row, "fts", i, weight)
            if self.encoder and mode != "lexical":
                np = self.encoder.np
                pool = list(
                    self.db.execute(
                        cte
                        + """SELECT a.*,c.vec FROM allowed a
                    JOIN catalog c ON c.id=a.id WHERE c.vec IS NOT NULL ORDER BY a.stamp DESC,a.ref""",
                        args,
                    )
                )
                if pool:
                    matrix = np.stack([np.frombuffer(r["vec"], dtype="<f4") for r in pool])
                    sim = matrix @ self.encoder.encode([query])[0]
                    best = float(np.max(sim))
                    for i, j in enumerate(np.argsort(-sim, kind="stable")[:30]):
                        value = float(sim[j])
                        # A weak literal match can break a close semantic tie,
                        # but cannot introduce a candidate on its own.
                        overlap = partial.get(pool[j]["id"], 0)
                        floor = minimum - 0.03 if overlap else minimum
                        if not math.isfinite(value) or value < max(floor, best - 0.085):
                            continue
                        if mode == "hybrid" and exact and pool[j]["id"] not in ranks:
                            continue
                        add(pool[j], "vector", i, value + 0.5 + min(0.5, 4 * overlap))
        selected = sorted(scores, key=lambda k: -scores[k])[:limit]
        evidence = []
        for key in selected:
            row = rows[key]
            # The reader must enforce ownership and visibility again at dereference.
            r = self.read(scope, row["ref"])
            if not r or r.kind not in scope.kinds or r.key != row["ref"] or fingerprint(r) != row["digest"]:
                continue
            if supports_detail(query, r):
                evidence.append(Evidence(r, tuple(ranks[key])))
        return evidence

    # -- rebuild -----------------------------------------------------------

    @classmethod
    def rebuild(cls, path, owner, reader, encoder, scope, records, authorized=None):
        """Rebuild a fresh index for ``owner`` from authorised source records.

        The new database is written to a uniquely named temporary file in the
        target directory, sealed and verified (SQLite ``quick_check``, FTS5
        integrity check, a clean reopen through ``cls``), then published with
        ``os.replace``.  On any failure the temporary files are removed and
        the previous target is left untouched.

        ``records`` is materialised once; records whose key is not in
        ``authorized`` are denied exactly as in ``sync`` and never reach the
        new file.  Authorised ``deleted`` records are stored as tombstones so
        "deleted is final" survives the rebuild.  Records must belong to
        ``scope.kinds`` (``PermissionError`` otherwise).  An existing target
        owned by a *different* owner is refused with ``PermissionError``; a
        damaged or foreign file may be replaced (this is the recovery path).
        The target should not be open elsewhere during the replace.

        Returns an open ``cls`` on ``path`` (the caller owns it and should
        close it).  Its ``generation`` reflects the single seeding ``sync``
        (1 when anything was stored, otherwise 0).  Query results equal those
        of an incrementally maintained index holding the same visible state,
        provided the same encoder is used for both.
        """
        if not isinstance(owner, str) or not owner.strip():
            raise ValueError("Missing owner")
        if not callable(reader):
            raise TypeError("reader must be callable")
        if path is None or str(path) == ":memory:":
            raise ValueError("IncrementalIndex requires a filesystem path")
        target = Path(path)
        if target.exists() and target.is_dir():
            raise IsADirectoryError(str(target))
        records = list(records)
        allowed_keys = None if authorized is None else set(authorized)

        # Refuse to overwrite a healthy index of a different owner, while a
        # damaged/foreign target remains rebuildable.
        if target.exists() and target.stat().st_size > 0:
            try:
                existing_owner = _peek_owner(target)
            except CorruptIndexError:
                existing_owner = None
            if existing_owner is not None and existing_owner != owner:
                raise PermissionError("Index belongs to another owner")

        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent))
        os.close(fd)
        tmp = Path(tmp_name)
        built = None
        try:
            built = cls(tmp, owner, reader, encoder=encoder)
            built.sync(scope, records, authorized=allowed_keys)
            if not _quick_ok(built.db):
                raise CorruptIndexError("Rebuilt index failed its integrity check")
            built.db.execute("INSERT INTO terms(terms) VALUES('integrity-check')")
            built.close()
            built = None
            # Reopen through the public constructor: owner, header, catalog
            # and FTS structure must all verify before the old file is replaced.
            probe = cls(tmp, owner, reader, encoder=None)
            probe.close()
            # The replacement is a full rebuild from source, so any hot WAL
            # left beside the old target by a crash is not part of the new
            # state and must not be replayed onto it.  A clean close normally
            # removes these already; failure to remove a sidecar means the old
            # file is still held open and we abort before touching anything.
            _remove_sidecars(tmp)
            for sidecar in (str(target) + s for s in ("-wal", "-shm", "-journal")):
                try:
                    Path(sidecar).unlink()
                except FileNotFoundError:
                    pass
                except PermissionError as exc:
                    raise PermissionError("Index is in use; close it before rebuilding") from exc
            try:
                os.replace(tmp, target)
            except PermissionError as exc:
                raise PermissionError("Index is in use; close it before rebuilding") from exc
        except BaseException:
            if built is not None:
                try:
                    built.close()
                except Exception:
                    pass
            _remove_temp(tmp)
            raise
        _remove_sidecars(tmp)
        return cls(target, owner, reader, encoder=encoder)


def rebuild(cls_or_function, path, owner, reader, encoder, scope, records, authorized=None):
    """Module-level rebuild entry point.

    ``cls_or_function`` is the index class (normally ``IncrementalIndex``) or
    any object exposing the same ``rebuild`` classmethod; the remaining
    arguments are forwarded to ``IncrementalIndex.rebuild``.  Returns the open
    rebuilt index.  The old target is preserved on any failure.
    """
    builder = getattr(cls_or_function, "rebuild", None)
    if not callable(builder):
        raise TypeError("cls_or_function must expose a rebuild classmethod")
    return builder(path, owner, reader, encoder, scope, records, authorized=authorized)
