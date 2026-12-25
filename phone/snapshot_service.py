"""S9 wiring: create/list local DPAPI-encrypted snapshots of the private archive.

The maintenance page can ask for a local encrypted backup of the archive
directory (``E:\\Secretary80-Private\\Audio``) with one click.  The actual
encryption/verification lives in ``secure_snapshot.py`` (per-file DPAPI,
encrypted manifest, SHA-256).  This module only:

* enumerates the files under the configured archive root (explicit directory,
  never the repository; the same directory the archive itself writes to);
* creates a new timestamped snapshot directory under the snapshot root;
* lists existing snapshots from their plaintext ``header.json`` (counts/dates
  only, no record text).

No network, no deletion, no automatic pruning.  A snapshot is a *local*
current-user backup, not an off-machine recovery copy (see secure_snapshot).
"""

from __future__ import annotations

import datetime as dt
import json
import re
from pathlib import Path

from secure_snapshot import SecureSnapshotError, snapshot as _snapshot

_SAFE = re.compile(r"[^A-Za-z0-9_-]+")


def archive_files(archive_dir):
    """All regular files under the archive root, sorted by relative path."""
    root = Path(archive_dir)
    if not root.is_dir():
        return []
    return sorted(p for p in root.rglob("*") if p.is_file())


def _unique_target(snapshots_dir, now):
    base = "snap-" + now.strftime("%Y%m%d-%H%M%S")
    target = Path(snapshots_dir) / base
    n = 2
    while target.exists():
        target = Path(snapshots_dir) / f"{base}-{n}"
        n += 1
    return target


def create_snapshot(archive_dir, snapshots_dir, *, now=None, version=None, protect=None, unprotect=None):
    """Create one encrypted snapshot of the archive root; returns counts only."""
    archive_dir = Path(archive_dir)
    snapshots_dir = Path(snapshots_dir)
    if not archive_dir.is_dir():
        raise SecureSnapshotError("Archive directory is not available")
    files = archive_files(archive_dir)
    if not files:
        raise SecureSnapshotError("Archive directory has no files to snapshot")
    now = now or dt.datetime.now().replace(microsecond=0)
    snapshots_dir.mkdir(parents=True, exist_ok=True)
    target = _unique_target(snapshots_dir, now)
    manifest = _snapshot(files, target, version=version or now.strftime("%Y%m%d-%H%M%S"),
                         now=now, protect=protect, unprotect=unprotect)
    return {
        "name": target.name,
        "files": len(manifest["entries"]),
        "bytes": sum(e["size"] for e in manifest["entries"]),
        "created": manifest["created"],
        "version": manifest["version"],
    }


def verify_snapshot(snapshots_dir, name=None, *, unprotect=None):
    """Verify one snapshot (default: the newest) by decrypting every entry.

    Returns ``{"ok", "problems", "name", "files", "bytes"}``.  Counts only;
    never returns record text.  An unknown name or missing snapshot is a
    verification failure rather than an exception.
    """
    from secure_snapshot import verify as _verify

    root = Path(snapshots_dir) if snapshots_dir else None
    if root is None or not root.is_dir():
        return {"ok": False, "problems": ["no snapshot directory"], "name": "", "files": 0, "bytes": 0}
    if name is None:
        status = snapshot_status(root)
        items = status.get("items") or []
        if not items:
            return {"ok": False, "problems": ["no snapshot"], "name": "", "files": 0, "bytes": 0}
        name = items[-1]["name"]
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", name):
        return {"ok": False, "problems": ["invalid snapshot name"], "name": "", "files": 0, "bytes": 0}
    target = root / name
    if not target.is_dir():
        return {"ok": False, "problems": ["snapshot not found"], "name": name, "files": 0, "bytes": 0}
    ok, problems = _verify(target, unprotect=unprotect)
    header = {}
    try:
        header = json.loads((target / "header.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    return {
        "ok": bool(ok),
        "problems": list(problems)[:5],
        "name": name,
        "files": int(header.get("entries") or 0),
        "bytes": int(header.get("bytes") or 0),
    }


def snapshot_status(snapshots_dir):
    """List snapshots by their plaintext header (no decryption, no text)."""
    root = Path(snapshots_dir) if snapshots_dir else None
    if root is None or not root.is_dir():
        return {"enabled": bool(root), "count": 0, "latest": "", "items": []}
    items = []
    for folder in sorted(root.iterdir()):
        header_path = folder / "header.json"
        if not folder.is_dir() or not header_path.is_file():
            continue
        try:
            header = json.loads(header_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(header, dict) or not str(header.get("format", "")).startswith("secretary-secure-snapshot/"):
            continue
        items.append({
            "name": folder.name,
            "created": str(header.get("created", "")),
            "files": int(header.get("entries") or 0),
            "bytes": int(header.get("bytes") or 0),
        })
    items.sort(key=lambda x: x["name"])
    return {
        "enabled": True,
        "count": len(items),
        "latest": items[-1]["created"] if items else "",
        "items": items[-20:],
    }
