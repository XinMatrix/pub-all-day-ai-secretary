"""S9 step 3: password-protected portable snapshot for off-machine recovery.

``secure_snapshot.py`` encrypts with Windows DPAPI (this Windows account only).
This module writes a *single portable file* encrypted with a key derived from a
user-chosen password (scrypt -> AES-256-GCM), so a copy can be stored on
another drive or another machine and restored with the same password.  The
password is never stored or written to disk by this module.

Container format (text header line + binary body)::

    SECRETARY-PORTABLE/1\n
    {"format": "...", "kdf": "scrypt", "n": 16384, "r": 8, "p": 1,
     "salt": "<b64>", "nonce": "<b64>", "files": N, "bytes": B}\n
    <AES-256-GCM ciphertext of the UTF-8 JSON manifest+contents>

The encrypted payload holds the manifest (name, size, sha256, version, time)
and each file's bytes (base64).  The header is authenticated as AAD, so
changing KDF parameters, salt or counts invalidates decryption.

Scope: explicit caller-supplied files only; no directory scan, no network,
no model.  Not a replacement for an independently stored key: if the password
is lost the snapshot cannot be recovered.
"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import os
from pathlib import Path

MAGIC = b"SECRETARY-PORTABLE/1\n"
FORMAT = "secretary-portable-snapshot/1"
KDF_N, KDF_R, KDF_P = 2**14, 8, 1
MAX_TOTAL = 64 * 1024 * 1024
MAX_FILES = 5000


class PortableSnapshotError(RuntimeError):
    pass


def _now(now=None):
    return now or dt.datetime.now()


def _derive(password, salt):
    if not isinstance(password, str) or not 4 <= len(password) <= 256:
        raise PortableSnapshotError("Password must be 4..256 characters")
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=KDF_N, r=KDF_R, p=KDF_P, dklen=32)


def _aesgcm(key):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    return AESGCM(key)


def _write_atomic(path, data):
    tmp = Path(str(path) + ".tmp")
    with tmp.open("wb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(tmp, path)


def create(sources, out_path, password, *, version=None, now=None):
    """Encrypt explicit files into one portable snapshot file."""
    if not isinstance(password, str) or not 4 <= len(password) <= 256:
        raise PortableSnapshotError("Password must be 4..256 characters")
    out = Path(out_path)
    if out.exists():
        raise PortableSnapshotError("Snapshot file already exists")
    entries = []
    total = 0
    seen = set()
    for src in sorted(Path(s) for s in sources):
        if not src.is_file():
            raise PortableSnapshotError(f"Not a file: {src}")
        name = src.name
        if not name or "/" in name or "\\" in name or name in (".", "..") or name in seen:
            raise PortableSnapshotError("Invalid or duplicate file name")
        seen.add(name)
        data = src.read_bytes()
        total += len(data)
        if len(entries) >= MAX_FILES or total > MAX_TOTAL:
            raise PortableSnapshotError("Snapshot too large")
        entries.append({
            "name": name,
            "size": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
            "data": base64.b64encode(data).decode("ascii"),
        })
    stamp = _now(now)
    payload = {
        "format": FORMAT,
        "version": version or stamp.strftime("%Y%m%d-%H%M%S"),
        "created": stamp.isoformat(timespec="seconds"),
        "entries": entries,
    }
    plain = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    salt = os.urandom(16)
    nonce = os.urandom(12)
    key = _derive(password, salt)
    header = {
        "format": FORMAT,
        "version": payload["version"],
        "created": payload["created"],
        "kdf": "scrypt",
        "n": KDF_N,
        "r": KDF_R,
        "p": KDF_P,
        "salt": base64.b64encode(salt).decode("ascii"),
        "nonce": base64.b64encode(nonce).decode("ascii"),
        "cipher": "AES-256-GCM",
        "files": len(entries),
        "bytes": total,
    }
    header_line = json.dumps(header, ensure_ascii=False, sort_keys=True).encode("utf-8") + b"\n"
    ciphertext = _aesgcm(key).encrypt(nonce, plain, MAGIC + header_line)
    _write_atomic(out, MAGIC + header_line + ciphertext)
    return {
        "path": str(out),
        "version": payload["version"],
        "files": len(entries),
        "bytes": total,
        "container_bytes": out.stat().st_size,
    }


def _read(path):
    raw = Path(path).read_bytes()
    if not raw.startswith(MAGIC):
        raise PortableSnapshotError("Not a portable snapshot")
    rest = raw[len(MAGIC):]
    newline = rest.find(b"\n")
    if newline < 0:
        raise PortableSnapshotError("Missing header")
    header_bytes = rest[: newline + 1]
    try:
        header = json.loads(header_bytes.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise PortableSnapshotError("Invalid header") from exc
    if not isinstance(header, dict) or header.get("format") != FORMAT or header.get("kdf") != "scrypt":
        raise PortableSnapshotError("Unsupported snapshot format")
    if (header.get("n"), header.get("r"), header.get("p")) != (KDF_N, KDF_R, KDF_P):
        raise PortableSnapshotError("Unsupported KDF parameters")
    try:
        salt = base64.b64decode(header["salt"], validate=True)
        nonce = base64.b64decode(header["nonce"], validate=True)
    except Exception as exc:  # noqa: BLE001
        raise PortableSnapshotError("Invalid salt/nonce") from exc
    if len(salt) != 16 or len(nonce) != 12:
        raise PortableSnapshotError("Invalid salt/nonce length")
    return header, header_bytes, salt, nonce, rest[newline + 1:]


def load(path, password):
    """Decrypt and validate; returns the manifest dict (with decoded file bytes)."""
    header, header_bytes, salt, nonce, ciphertext = _read(path)
    try:
        key = _derive(password, salt)
        plain = _aesgcm(key).decrypt(nonce, ciphertext, MAGIC + header_bytes)
    except PortableSnapshotError:
        raise
    except Exception as exc:  # noqa: BLE001 - InvalidTag or malformed
        raise PortableSnapshotError("Wrong password or damaged snapshot") from exc
    try:
        payload = json.loads(plain.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise PortableSnapshotError("Invalid payload") from exc
    if not isinstance(payload, dict) or payload.get("format") != FORMAT or not isinstance(payload.get("entries"), list):
        raise PortableSnapshotError("Invalid manifest")
    if len(payload["entries"]) != header.get("files"):
        raise PortableSnapshotError("File count mismatch")
    files = []
    total = 0
    names = set()
    for entry in payload["entries"]:
        if not isinstance(entry, dict):
            raise PortableSnapshotError("Invalid entry")
        name = entry.get("name", "")
        if not isinstance(name, str) or not name or "/" in name or "\\" in name or name in (".", "..") or name in names:
            raise PortableSnapshotError("Invalid or duplicate name")
        names.add(name)
        try:
            data = base64.b64decode(entry["data"], validate=True)
        except Exception as exc:  # noqa: BLE001
            raise PortableSnapshotError("Invalid file data") from exc
        if len(data) != entry.get("size") or hashlib.sha256(data).hexdigest() != entry.get("sha256"):
            raise PortableSnapshotError(f"Checksum mismatch for {name}")
        total += len(data)
        files.append({"name": name, "data": data})
    if total != header.get("bytes"):
        raise PortableSnapshotError("Byte count mismatch")
    return {
        "version": payload.get("version", ""),
        "created": payload.get("created", ""),
        "files": files,
        "bytes": total,
    }


def verify(path, password):
    """Return ``(ok, problems)``; wrong password is a verification failure."""
    try:
        load(path, password)
        return True, []
    except PortableSnapshotError as exc:
        return False, [str(exc)]


def restore(path, password, restore_dir):
    """Decrypt into a new/empty directory after full validation."""
    manifest = load(path, password)
    dest = Path(restore_dir)
    if dest.exists() and any(dest.iterdir()):
        raise PortableSnapshotError("Restore directory is not empty")
    dest.mkdir(parents=True, exist_ok=True)
    for item in manifest["files"]:
        _write_atomic(dest / item["name"], item["data"])
    return dest


def drill(sources, work_dir, password="synthetic-passphrase", *, now=None):
    """Create/verify/wrong-password/tamper/restore drill with a synthetic password."""
    import shutil

    work = Path(work_dir)
    work.mkdir(parents=True, exist_ok=True)
    for name in ("portable.s80x", "restored", "should_not_exist"):
        victim = work / name
        if victim.is_dir():
            shutil.rmtree(victim)
        elif victim.exists():
            victim.unlink()
    info = create(sources, work / "portable.s80x", password, version="drill", now=now)
    ok, problems = verify(work / "portable.s80x", password)
    steps = [("create", True, f"{info['files']} files, {info['container_bytes']} bytes"), ("verify", ok, problems)]
    wrong_ok, wrong_problems = verify(work / "portable.s80x", password + "-wrong")
    steps.append(("wrong_password_refused", not wrong_ok, wrong_problems))
    damaged = work / "damaged.s80x"
    data = bytearray((work / "portable.s80x").read_bytes())
    data[-1] ^= 0xFF
    damaged.write_bytes(bytes(data))
    bad_ok, _ = verify(damaged, password)
    steps.append(("tamper_detected", not bad_ok, []))
    refused = False
    try:
        restore(damaged, password, work / "should_not_exist")
    except PortableSnapshotError:
        refused = True
    steps.append(("restore_refuses_damaged", refused, []))
    restore(work / "portable.s80x", password, work / "restored")
    same = True
    for src in sorted(Path(s) for s in sources):
        out = work / "restored" / src.name
        same = same and out.exists() and out.read_bytes() == src.read_bytes()
    steps.append(("restore_matches_source", same, []))
    nonempty = False
    try:
        restore(work / "portable.s80x", password, work / "restored")
    except PortableSnapshotError:
        nonempty = True
    steps.append(("refuse_nonempty_target", nonempty, []))
    # The plaintext must not appear anywhere in the container.
    needles = [Path(s).read_bytes()[:24] for s in sorted(Path(s) for s in sources) if Path(s).stat().st_size >= 24]
    blob = (work / "portable.s80x").read_bytes()
    steps.append(("plaintext_not_present", not any(n and n in blob for n in needles), []))
    return {"ok": all(flag for _, flag, _ in steps), "steps": steps, "files": info["files"],
            "bytes": info["bytes"], "encrypted": True, "portable": True}


def main(argv=None):
    """CLI: create/verify/restore a portable snapshot with a hidden password prompt."""
    import argparse
    import getpass

    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    make = sub.add_parser("create", help="encrypt explicit files into one portable snapshot")
    make.add_argument("output", type=Path)
    make.add_argument("files", nargs="+", type=Path)
    make.add_argument("--version")
    check = sub.add_parser("verify", help="decrypt and check a portable snapshot")
    check.add_argument("snapshot", type=Path)
    back = sub.add_parser("restore", help="restore a portable snapshot into an empty directory")
    back.add_argument("snapshot", type=Path)
    back.add_argument("directory", type=Path)
    args = parser.parse_args(argv)
    if args.command == "create":
        password = getpass.getpass("快照口令（至少4字符，不会保存）: ")
        again = getpass.getpass("再输一次: ")
        if password != again:
            print("两次口令不一致，未创建。")
            return 2
        try:
            info = create(args.files, args.output, password, version=args.version)
        except PortableSnapshotError as exc:
            print("创建失败:", exc)
            return 1
        print(f"已创建 {info['files']} 个文件，{info['bytes']} 字节 → {info['path']}")
        return 0
    password = getpass.getpass("快照口令: ")
    if args.command == "verify":
        ok, problems = verify(args.snapshot, password)
        print("验证通过" if ok else "验证失败: " + "; ".join(problems))
        return 0 if ok else 1
    try:
        dest = restore(args.snapshot, password, args.directory)
    except PortableSnapshotError as exc:
        print("恢复失败:", exc)
        return 1
    print("已恢复到", dest)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
