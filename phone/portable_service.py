"""S9 wiring: password-protected portable snapshots of the private archive.

``secure_snapshot.py`` (DPAPI) only opens on this Windows account/machine.
``portable_snapshot.py`` writes a single scrypt+AES-256-GCM file that can be
copied to another drive/machine.  This module wires it to the maintenance
page:

* ``create_portable(archive_dir, out_dir, password)`` enumerates the archive
  files, requires unique basenames (the portable format stores flat names),
  writes ``portable-YYYYmmdd-HHMMSS.s80x``, then immediately verifies it with
  the same password;
* ``verify_latest_portable(out_dir, password)`` verifies the newest file;
* ``portable_status(out_dir)`` lists names/sizes (no decryption, no text);
* ``remove_portable(out_dir, name)`` deletes one portable snapshot file only.

The password is supplied by the caller and never written to disk or logged.
No directory scanning beyond the explicit archive/portable directories.
"""

from __future__ import annotations

import datetime as dt
import json
import re
from pathlib import Path

from portable_snapshot import PortableSnapshotError, create, restore, verify

_SAFE = re.compile(r"[^A-Za-z0-9_.-]+")
_NAME = re.compile(r"portable-[A-Za-z0-9_-]{1,80}\.s80x")


def _files(out_dir):
    root = Path(out_dir) if out_dir else None
    if root is None or not root.is_dir():
        return []
    return sorted(p for p in root.iterdir() if p.is_file() and _NAME.fullmatch(p.name))


def portable_status(out_dir):
    """Counts/names of portable snapshot files (from file names, no text)."""
    if not out_dir:
        return {"enabled": False, "count": 0, "latest": "", "bytes": 0, "items": []}
    files = _files(out_dir)
    return {"enabled": True, "count": len(files), "latest": files[-1].name if files else "",
            "bytes": sum(p.stat().st_size for p in files),
            "items": [{"name": p.name, "bytes": p.stat().st_size} for p in files[-20:]]}


def _password_ok(password):
    return isinstance(password, str) and 4 <= len(password) <= 256


def create_portable(archive_dir, out_dir, password, *, now=None, max_files=2000):
    """Encrypt the archive into one portable file; verify it right away."""
    if not _password_ok(password):
        raise PortableSnapshotError("Password must be 4..256 characters")
    archive_dir = Path(archive_dir)
    out_dir = Path(out_dir)
    if not archive_dir.is_dir():
        raise PortableSnapshotError("Archive directory is not available")
    sources = sorted(p for p in archive_dir.rglob("*") if p.is_file())
    if not sources:
        raise PortableSnapshotError("Archive directory has no files to snapshot")
    if len(sources) > max_files:
        raise PortableSnapshotError("Too many archive files for a portable snapshot")
    names = [p.name for p in sources]
    if len(set(names)) != len(names):
        raise PortableSnapshotError("Archive has duplicate file names; portable snapshot needs unique names")
    now = now or dt.datetime.now().replace(microsecond=0)
    out_dir.mkdir(parents=True, exist_ok=True)
    base = "portable-" + now.strftime("%Y%m%d-%H%M%S")
    target = out_dir / (base + ".s80x")
    n = 2
    while target.exists():
        target = out_dir / (base + "-%d.s80x" % n)
        n += 1
    info = create(sources, target, password, now=now)
    ok, problems = verify(target, password)
    if not ok:
        try:
            target.unlink()
        except OSError:
            pass
        raise PortableSnapshotError("Portable snapshot failed verification: " + "; ".join(problems))
    return {"name": target.name, "files": info["files"], "bytes": info["bytes"],
            "container_bytes": info["container_bytes"], "verified": True}


def verify_latest_portable(out_dir, password, name=None):
    """Verify one portable snapshot (default: newest); counts only."""
    if not _password_ok(password):
        return {"ok": False, "problems": ["password must be 4..256 characters"], "name": "", "files": 0, "bytes": 0}
    files = _files(out_dir)
    if not files:
        return {"ok": False, "problems": ["no portable snapshot"], "name": "", "files": 0, "bytes": 0}
    if name is None:
        target = files[-1]
    else:
        if not isinstance(name, str) or not _NAME.fullmatch(name):
            return {"ok": False, "problems": ["invalid portable snapshot name"], "name": "", "files": 0, "bytes": 0}
        target = Path(out_dir) / name
        if not target.is_file():
            return {"ok": False, "problems": ["portable snapshot not found"], "name": name, "files": 0, "bytes": 0}
    ok, problems = verify(target, password)
    files, plain_bytes = _header_counts(target)
    return {"ok": bool(ok), "problems": list(problems)[:5], "name": target.name,
            "files": files if ok else 0, "bytes": plain_bytes if ok else target.stat().st_size}


def _header_counts(target):
    """Read the unencrypted header line for file count and plaintext bytes."""
    try:
        with Path(target).open("rb") as stream:
            first = stream.readline()
            if not first.startswith(b"SECRETARY-PORTABLE/1"):
                return 0, 0
            header = json.loads(stream.readline().decode("utf-8"))
        return int(header.get("files", 0)), int(header.get("bytes", 0))
    except Exception:  # noqa: BLE001 - malformed header is a verification failure
        return 0, 0


def restore_portable(out_dir, password, *, name=None, restore_dir=None, now=None):
    """Decrypt one portable snapshot into a NEW directory under ``out_dir``.

    Never overwrites: the target must not exist (or be empty).  Returns counts
    and the new directory name only (no record text).  A wrong password or a
    damaged file raises ``PortableSnapshotError`` and leaves nothing behind.
    """
    if not _password_ok(password):
        raise PortableSnapshotError("Password must be 4..256 characters")
    files = _files(out_dir)
    if not files:
        raise PortableSnapshotError("No portable snapshot")
    if name is None:
        target = files[-1]
    elif isinstance(name, str) and _NAME.fullmatch(name):
        target = Path(out_dir) / name
        if not target.is_file():
            raise PortableSnapshotError("Portable snapshot not found")
    else:
        raise PortableSnapshotError("Invalid portable snapshot name")
    root = Path(out_dir)
    if restore_dir is None:
        stamp = (now or dt.datetime.now()).replace(microsecond=0).strftime("%Y%m%d-%H%M%S")
        dest = root / ("restored-" + stamp)
        n = 2
        while dest.exists():
            dest = root / ("restored-%s-%d" % (stamp, n))
            n += 1
    else:
        dest = Path(restore_dir)
        if dest.exists() and (not dest.is_dir() or any(dest.iterdir())):
            raise PortableSnapshotError("Restore directory is not empty")
    before = set(dest.iterdir()) if dest.is_dir() else set()
    try:
        restore(target, password, dest)
    except Exception:
        # Leave no partial plaintext behind if we created the directory.
        try:
            for item in list(dest.iterdir()):
                if item not in before and item.is_file():
                    item.unlink()
            if not before:
                dest.rmdir()
        except OSError:
            pass
        raise
    written = sorted(p for p in dest.iterdir() if p.is_file())
    return {"ok": True, "name": target.name, "restored": len(written),
            "bytes": sum(p.stat().st_size for p in written),
            "directory": dest.name}


def remove_portable(out_dir, name):
    """Delete one portable snapshot file (never anything else); idempotent."""
    if not isinstance(name, str) or not _NAME.fullmatch(name):
        raise ValueError("Invalid portable snapshot name")
    target = Path(out_dir) / name
    if not target.is_file():
        return None
    target.unlink()
    return str(target)
