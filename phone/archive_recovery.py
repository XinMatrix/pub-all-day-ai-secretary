"""S9 foundation: synthetic backup/recovery drill for local archive snapshots.

The final design wants: manifest + versions + checksums + independent recovery
material, rehearsed on synthetic data before any real cloud/OBS upload.  This
module does the local, offline part only:

* ``snapshot(sources, target_dir)`` writes an immutable, content-addressed copy
  of explicit files under ``target_dir/blobs`` plus a ``manifest.json`` with
  size, SHA-256, relative name, version and creation time.
* ``verify(target_dir)`` checks every manifest entry against the bytes on disk
  and reports missing/corrupt/extra entries without throwing on first damage.
* ``restore(target_dir, restore_dir)`` rebuilds the files into a new directory
  after full verification; it refuses to write into a non-empty directory.
* ``drill(sources, work_dir)`` runs create → verify → corrupt-one → verify
  detects → restore-from-intact-copy → compare, returning a report.  It only
  uses caller-supplied files (tests use synthetic files) and never touches the
  real archive or OBS.

This is NOT encryption or off-machine recovery: it is a rehearsal harness for
the manifest/checksum/restore logic.  Real recovery needs an independently
stored key and a second copy off the machine, which this module does not
provide.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import shutil
from pathlib import Path


class RecoveryError(RuntimeError):
    pass


def _digest(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _now(now=None):
    if now is None:
        return dt.datetime.now()
    return now


def snapshot(sources, target_dir, *, version=None, now=None):
    """Create a new snapshot; refuse to overwrite an existing manifest."""
    target = Path(target_dir)
    manifest_path = target / "manifest.json"
    if manifest_path.exists():
        raise RecoveryError("Snapshot already exists")
    blobs = target / "blobs"
    blobs.mkdir(parents=True, exist_ok=True)
    entries = []
    for src in sorted(Path(s) for s in sources):
        if not src.is_file():
            raise RecoveryError(f"Not a file: {src}")
        digest = _digest(src)
        blob = blobs / digest
        if not blob.exists():
            tmp = blob.with_suffix(".tmp")
            shutil.copyfile(src, tmp)
            if _digest(tmp) != digest:
                tmp.unlink(missing_ok=True)
                raise RecoveryError("Copy verification failed")
            os.replace(tmp, blob)
        entries.append(
            {
                "name": src.name,
                "size": src.stat().st_size,
                "sha256": digest,
                "blob": f"blobs/{digest}",
            }
        )
    manifest = {
        "format": 1,
        "version": version or dt.datetime.now().strftime("%Y%m%d-%H%M%S"),
        "created": _now(now).isoformat(timespec="seconds"),
        "entries": entries,
    }
    tmp = manifest_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, manifest_path)
    return manifest


def load_manifest(target_dir):
    path = Path(target_dir) / "manifest.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RecoveryError(f"Manifest unreadable: {exc}") from exc
    if not isinstance(data, dict) or data.get("format") != 1 or not isinstance(data.get("entries"), list):
        raise RecoveryError("Invalid manifest")
    return data


def verify(target_dir):
    """Return ``(ok, problems)``; never stops at the first damaged entry."""
    target = Path(target_dir)
    try:
        manifest = load_manifest(target)
    except RecoveryError as exc:
        return False, [str(exc)]
    problems = []
    names = set()
    for entry in manifest["entries"]:
        name = entry.get("name", "")
        if not name or "/" in name or "\\" in name or name in (".", "..") or name in names:
            problems.append(f"invalid or duplicate name: {name!r}")
            continue
        names.add(name)
        blob = target / entry.get("blob", "")
        if not blob.is_file():
            problems.append(f"missing blob for {name}")
            continue
        if blob.stat().st_size != entry.get("size") or _digest(blob) != entry.get("sha256"):
            problems.append(f"checksum mismatch for {name}")
    return (not problems), problems


def restore(target_dir, restore_dir):
    """Restore into an empty/new directory after verifying every entry."""
    ok, problems = verify(target_dir)
    if not ok:
        raise RecoveryError("Snapshot failed verification: " + "; ".join(problems))
    target = Path(target_dir)
    dest = Path(restore_dir)
    if dest.exists() and any(dest.iterdir()):
        raise RecoveryError("Restore directory is not empty")
    dest.mkdir(parents=True, exist_ok=True)
    manifest = load_manifest(target)
    for entry in manifest["entries"]:
        src = target / entry["blob"]
        out = dest / entry["name"]
        tmp = out.with_suffix(out.suffix + ".tmp")
        shutil.copyfile(src, tmp)
        if _digest(tmp) != entry["sha256"]:
            tmp.unlink(missing_ok=True)
            raise RecoveryError(f"Restore verification failed for {entry['name']}")
        os.replace(tmp, out)
    return dest


def drill(sources, work_dir, *, now=None):
    """Run a complete create/verify/corrupt/restore drill in ``work_dir``.

    Returns a report with steps, counts and byte totals.  The caller's source
    files are read only; everything else is inside ``work_dir``.
    """
    work = Path(work_dir)
    work.mkdir(parents=True, exist_ok=True)
    snap = work / "snapshot"
    restored = work / "restored"
    manifest = snapshot(sources, snap, version="drill", now=now)
    ok, problems = verify(snap)
    steps = [("create", True, f"{len(manifest['entries'])} entries"), ("verify", ok, problems)]
    # Corrupt one blob in a copy; verification must detect it and restore must refuse.
    damaged = work / "damaged"
    if damaged.exists():
        shutil.rmtree(damaged)
    shutil.copytree(snap, damaged)
    victim = damaged / manifest["entries"][0]["blob"]
    data = bytearray(victim.read_bytes())
    data[0] ^= 0xFF
    victim.write_bytes(bytes(data))
    bad_ok, bad_problems = verify(damaged)
    steps.append(("corrupt_detected", (not bad_ok) and bool(bad_problems), bad_problems))
    refused = False
    try:
        restore(damaged, work / "should_not_exist")
    except RecoveryError:
        refused = True
    steps.append(("restore_refuses_damaged", refused, []))
    restore(snap, restored)
    # Compare restored bytes with the original sources.
    same = True
    restored_bytes = 0
    for src in sorted(Path(s) for s in sources):
        out = restored / src.name
        restored_bytes += out.stat().st_size if out.exists() else 0
        same = same and out.exists() and _digest(out) == _digest(src)
    steps.append(("restore_matches_source", same, []))
    # A non-empty restore target is refused (no silent overwrite).
    refused_nonempty = False
    try:
        restore(snap, restored)
    except RecoveryError:
        refused_nonempty = True
    steps.append(("refuse_nonempty_target", refused_nonempty, []))
    return {
        "ok": all(ok for _, ok, _ in steps),
        "steps": steps,
        "files": len(manifest["entries"]),
        "bytes": sum(e["size"] for e in manifest["entries"]),
        "restored_bytes": restored_bytes,
        "version": manifest["version"],
    }
