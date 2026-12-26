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
import os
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


def _scan_snapshots(root):
    """All valid DPAPI snapshot directories under ``root``, oldest name first."""
    items = []
    if root is None or not root.is_dir():
        return items
    for folder in sorted(root.iterdir()):
        if folder.is_symlink() or not folder.is_dir():
            continue
        header_path = folder / "header.json"
        if not header_path.is_file():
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
    return items


def snapshot_status(snapshots_dir):
    """List snapshots by their plaintext header (no decryption, no text)."""
    root = Path(snapshots_dir) if snapshots_dir else None
    if root is None or not root.is_dir():
        return {"enabled": bool(root), "count": 0, "latest": "", "items": []}
    items = _scan_snapshots(root)
    return {
        "enabled": True,
        "count": len(items),
        "latest": items[-1]["created"] if items else "",
        "items": items[-20:],
    }


def restore_snapshot(snapshots_dir, restore_root, *, name=None, now=None, unprotect=None,
                     archive_dir=None):
    """Restore the newest (or named) DPAPI snapshot into a NEW directory.

    The live archive is never touched: files are decrypted into
    ``restore_root/restored-YYYYmmdd-HHMMSS[-n]/`` after full verification.
    Snapshots store files by basename; when ``archive_dir`` is given and each
    restored basename maps to exactly one file in the live archive, the
    original relative folders are recreated under the restore directory.
    Returns counts and the new directory name only (no record text).
    """
    from secure_snapshot import SecureSnapshotError, restore as _restore

    root = Path(snapshots_dir) if snapshots_dir else None
    if root is None or not root.is_dir():
        raise SecureSnapshotError("No snapshot directory")
    items = _scan_snapshots(root)
    if not items:
        raise SecureSnapshotError("No snapshot")
    if name is None:
        chosen = items[-1]["name"]
    else:
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", name):
            raise SecureSnapshotError("Invalid snapshot name")
        chosen = name
    target = root / chosen
    if not target.is_dir():
        raise SecureSnapshotError("Snapshot not found")
    out = Path(restore_root) if restore_root else None
    if out is None or str(out).strip() in ("", "."):
        raise SecureSnapshotError("Restore directory is not configured")
    stamp = (now or dt.datetime.now()).replace(microsecond=0).strftime("%Y%m%d-%H%M%S")
    dest = out / ("restored-" + stamp)
    n = 2
    while dest.exists():
        dest = out / ("restored-%s-%d" % (stamp, n))
        n += 1
    dest.parent.mkdir(parents=True, exist_ok=True)
    _restore(target, dest, unprotect=unprotect)
    structured = 0
    if archive_dir and Path(archive_dir).is_dir():
        # Snapshots are flat by basename; rebuild the original folder layout when
        # the mapping is unambiguous (the real archive has unique basenames).
        mapping = {}
        try:
            for p in Path(archive_dir).rglob("*"):
                if p.is_file():
                    mapping.setdefault(p.name, []).append(p.relative_to(archive_dir))
        except OSError:
            mapping = {}
        for item in list(dest.iterdir()):
            rels = mapping.get(item.name)
            if item.is_file() and rels and len(rels) == 1 and len(rels[0].parts) > 1:
                out_path = dest / rels[0]
                out_path.parent.mkdir(parents=True, exist_ok=True)
                os.replace(item, out_path)
                structured += 1
    files = sorted(p for p in dest.rglob("*") if p.is_file())
    return {"ok": True, "name": chosen, "restored": len(files), "structured": structured,
            "bytes": sum(p.stat().st_size for p in files), "directory": dest.name}


def rotate_snapshots(snapshots_dir, keep=3):
    """Keep the newest ``keep`` valid snapshots; delete older snapshot dirs only.

    Only directories directly under ``snapshots_dir`` that carry a valid
    ``secretary-secure-snapshot/`` header are candidates.  Anything else (plain
    directories, files, symlinks, other owners' data) is left untouched.
    Returns counts and the removed names (no record text).
    """
    import shutil

    if type(keep) is not int or not 1 <= keep <= 50:
        raise ValueError("keep must be an integer in 1..50")
    root = Path(snapshots_dir) if snapshots_dir else None
    if root is None or not root.is_dir():
        return {"ok": False, "reason": "no_snapshot_dir", "removed": [], "kept": 0, "count": 0}
    items = _scan_snapshots(root)
    names = [i["name"] for i in items]
    doomed = names[:-keep] if len(names) > keep else []
    removed = []
    for name in doomed:
        folder = root / name
        if folder.is_symlink() or not folder.is_dir():
            continue
        try:
            shutil.rmtree(folder)
            removed.append(name)
        except OSError:
            pass
    remaining = _scan_snapshots(root)
    return {"ok": not any((root / n).exists() for n in doomed), "removed": removed,
            "kept": len(remaining), "count": len(names)}
