"""S9 step 2: encrypted local snapshot with manifest, checksum and drill.

``archive_recovery.py`` is a plaintext manifest/checksum rehearsal.  This
module adds *local at-rest encryption* for the snapshot itself using the same
Windows DPAPI current-user protection the private archive already relies on
(``pc_archive.protect`` / ``unprotect``).  Each source file is encrypted
individually; the manifest (file names, sizes, SHA-256 of the plaintext) is
encrypted too, and only a tiny plaintext header with counts/version/time is
left in the snapshot directory.

What this is:

* explicit, caller-supplied files only (no directory scanning, no network);
* per-file ciphertext blobs + an encrypted manifest;
* verify decrypts every blob and checks plaintext SHA-256 and size;
* restore refuses a non-empty target and verifies after writing;
* ``drill`` does create -> verify -> tamper ciphertext -> detect -> refuse
  restore -> restore intact -> compare.

What this is NOT:

* **not off-machine recovery**: DPAPI current-user protection is bound to this
  Windows account on this machine; a different account/machine cannot decrypt
  it.  A real disaster-recovery copy needs an independent key stored
  elsewhere, which this module does not create.
* not a password-based archive format; no password is accepted or stored.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import shutil
from pathlib import Path

FORMAT = "secretary-secure-snapshot/1"


class SecureSnapshotError(RuntimeError):
    pass


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _default_protect(data):
    from pc_archive import protect

    return protect(data)


def _default_unprotect(blob):
    from pc_archive import unprotect

    return unprotect(blob)


def _now(now=None):
    return now or dt.datetime.now()


def _write_atomic(path, data):
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("wb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(tmp, path)


def _load_header(target):
    target = Path(target)
    try:
        header = json.loads((target / "header.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SecureSnapshotError(f"Header unreadable: {exc}") from exc
    if not isinstance(header, dict) or header.get("format") != FORMAT:
        raise SecureSnapshotError("Invalid secure snapshot header")
    if not isinstance(header.get("entries"), int) or header["entries"] < 0:
        raise SecureSnapshotError("Invalid header entry count")
    return header


def _load_manifest(target, unprotect=None):
    target = Path(target)
    unprotect = unprotect or _default_unprotect
    try:
        blob = (target / "manifest.s80").read_bytes()
        data = json.loads(unprotect(blob).decode("utf-8"))
    except Exception as exc:  # noqa: BLE001 - any decrypt/parse failure is a bad snapshot
        raise SecureSnapshotError(f"Manifest unreadable: {type(exc).__name__}") from exc
    if not isinstance(data, dict) or data.get("format") != FORMAT or not isinstance(data.get("entries"), list):
        raise SecureSnapshotError("Invalid encrypted manifest")
    return data


def snapshot(sources, target_dir, *, version=None, now=None, protect=None, unprotect=None):
    """Create an encrypted snapshot from explicit files. Refuse overwrite."""
    protect = protect or _default_protect
    unprotect = unprotect or _default_unprotect
    target = Path(target_dir)
    if (target / "header.json").exists() or (target / "manifest.s80").exists():
        raise SecureSnapshotError("Snapshot already exists")
    blobs = target / "blobs"
    blobs.mkdir(parents=True, exist_ok=True)
    entries = []
    seen = set()
    for src in sorted(Path(s) for s in sources):
        if not src.is_file():
            raise SecureSnapshotError(f"Not a file: {src}")
        name = src.name
        if not name or name in seen or name in (".", ".."):
            raise SecureSnapshotError("Invalid or duplicate file name")
        seen.add(name)
        plain = src.read_bytes()
        digest = _sha(plain)
        blob = blobs / (digest + ".s80")
        if not blob.exists():
            sealed = protect(plain)
            if unprotect(sealed) != plain:
                raise SecureSnapshotError("Encryption readback failed")
            _write_atomic(blob, sealed)
        entries.append({"name": name, "size": len(plain), "sha256": digest, "blob": f"blobs/{digest}.s80"})
    manifest = {
        "format": FORMAT,
        "version": version or _now(now).strftime("%Y%m%d-%H%M%S"),
        "created": _now(now).isoformat(timespec="seconds"),
        "entries": entries,
    }
    sealed_manifest = protect(json.dumps(manifest, ensure_ascii=False).encode("utf-8"))
    _write_atomic(target / "manifest.s80", sealed_manifest)
    header = {
        "format": FORMAT,
        "version": manifest["version"],
        "created": manifest["created"],
        "entries": len(entries),
        "bytes": sum(e["size"] for e in entries),
        "manifest_sha256": _sha(sealed_manifest),
        "protection": "windows-dpapi-current-user",
    }
    _write_atomic(target / "header.json", json.dumps(header, ensure_ascii=False, indent=1).encode("utf-8"))
    return manifest


def verify(target_dir, *, unprotect=None):
    """Return ``(ok, problems)``. Never stops at the first damaged entry."""
    target = Path(target_dir)
    unprotect = unprotect or _default_unprotect
    try:
        header = _load_header(target)
        manifest = _load_manifest(target, unprotect)
    except SecureSnapshotError as exc:
        return False, [str(exc)]
    problems = []
    try:
        sealed = (target / "manifest.s80").read_bytes()
        if header.get("manifest_sha256") and _sha(sealed) != header["manifest_sha256"]:
            problems.append("manifest checksum mismatch")
    except OSError:
        problems.append("manifest missing")
    if len(manifest["entries"]) != header["entries"]:
        problems.append("header/manifest entry count mismatch")
    if sum(e.get("size", 0) for e in manifest["entries"] if isinstance(e, dict)) != header.get("bytes"):
        problems.append("header/manifest byte count mismatch")
    names = set()
    for entry in manifest["entries"]:
        name = entry.get("name", "") if isinstance(entry, dict) else ""
        if not name or "/" in name or "\\" in name or name in (".", "..") or name in names:
            problems.append(f"invalid or duplicate name: {name!r}")
            continue
        names.add(name)
        blob = target / entry.get("blob", "")
        if not blob.is_file():
            problems.append(f"missing blob for {name}")
            continue
        try:
            plain = unprotect(blob.read_bytes())
        except Exception:  # noqa: BLE001
            problems.append(f"decrypt failed for {name}")
            continue
        if len(plain) != entry.get("size") or _sha(plain) != entry.get("sha256"):
            problems.append(f"plaintext checksum mismatch for {name}")
    return (not problems), problems


def restore(target_dir, restore_dir, *, unprotect=None):
    """Restore into a new/empty directory after full verification."""
    target = Path(target_dir)
    unprotect = unprotect or _default_unprotect
    ok, problems = verify(target, unprotect=unprotect)
    if not ok:
        raise SecureSnapshotError("Snapshot failed verification: " + "; ".join(problems))
    manifest = _load_manifest(target, unprotect)
    dest = Path(restore_dir)
    if dest.exists() and any(dest.iterdir()):
        raise SecureSnapshotError("Restore directory is not empty")
    dest.mkdir(parents=True, exist_ok=True)
    for entry in manifest["entries"]:
        plain = unprotect((target / entry["blob"]).read_bytes())
        if _sha(plain) != entry["sha256"]:
            raise SecureSnapshotError(f"Restore verification failed for {entry['name']}")
        _write_atomic(dest / entry["name"], plain)
    return dest


def drill(sources, work_dir, *, now=None, protect=None, unprotect=None):
    """Create/verify/tamper/restore drill in ``work_dir``; returns a report."""
    work = Path(work_dir)
    work.mkdir(parents=True, exist_ok=True)
    snap = work / "snapshot"
    if snap.exists():
        shutil.rmtree(snap)
    for name in ("damaged", "restored", "should_not_exist"):
        victim = work / name
        if victim.exists():
            shutil.rmtree(victim)
    manifest = snapshot(sources, snap, version="drill", now=now, protect=protect, unprotect=unprotect)
    ok, problems = verify(snap, unprotect=unprotect)
    steps = [("create", True, f"{len(manifest['entries'])} encrypted entries"), ("verify", ok, problems)]
    damaged = work / "damaged"
    shutil.copytree(snap, damaged)
    first = damaged / manifest["entries"][0]["blob"]
    data = bytearray(first.read_bytes())
    data[-1] ^= 0xFF
    first.write_bytes(bytes(data))
    bad_ok, bad_problems = verify(damaged, unprotect=unprotect)
    steps.append(("tamper_detected", (not bad_ok) and bool(bad_problems), bad_problems))
    refused = False
    try:
        restore(damaged, work / "should_not_exist", unprotect=unprotect)
    except SecureSnapshotError:
        refused = True
    steps.append(("restore_refuses_damaged", refused, []))
    restore(snap, work / "restored", unprotect=unprotect)
    same = True
    for src in sorted(Path(s) for s in sources):
        out = work / "restored" / src.name
        same = same and out.exists() and out.read_bytes() == src.read_bytes()
    steps.append(("restore_matches_source", same, []))
    nonempty = False
    try:
        restore(snap, work / "restored", unprotect=unprotect)
    except SecureSnapshotError:
        nonempty = True
    steps.append(("refuse_nonempty_target", nonempty, []))
    # Plaintext of the source must not appear in any snapshot file.
    needles = [Path(s).read_bytes()[:24] for s in sorted(Path(s) for s in sources) if Path(s).stat().st_size >= 24]
    leaked = False
    for f in snap.rglob("*"):
        if f.is_file():
            blob = f.read_bytes()
            if any(n and n in blob for n in needles):
                leaked = True
                break
    steps.append(("ciphertext_only", not leaked, []))
    return {
        "ok": all(flag for _, flag, _ in steps),
        "steps": steps,
        "files": len(manifest["entries"]),
        "bytes": sum(e["size"] for e in manifest["entries"]),
        "version": manifest["version"],
        "encrypted": True,
    }
