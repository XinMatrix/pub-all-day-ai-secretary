"""Portable offline demo. A directory emulates a private object bucket, never a network."""
import hashlib
import json
import os
import re
import secrets
import tempfile
import time
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from memory_store import MemoryStore, validate
from pc_archive import Archive, protect, unprotect

LIMIT = 32 * 1024**2  # bounded in-memory demo, per file
HEADER = b"Secretary80-v1"


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False).encode()


def seal(key, label, data):
    nonce = os.urandom(12)
    return nonce + AESGCM(key).encrypt(nonce, data, HEADER + label.encode())


def open_sealed(key, label, blob):
    return AESGCM(key).decrypt(blob[:12], blob[12:], HEADER + label.encode())


def wrapping_key(password, salt):
    return Scrypt(salt=salt, length=32, n=2**15, r=8, p=1).derive(password.encode())


class LocalBucket:
    """Each backup is a new immutable set. The index is the last object written."""
    def __init__(self, folder):
        self.folder = Path(folder).resolve()
        if any((p / ".git").exists() for p in (self.folder, *self.folder.parents)):
            raise ValueError("Choose a private folder")
        self.put_bytes = self.get_bytes = self.puts = self.gets = 0

    def put(self, name, value):
        with (self.folder / name).open("xb") as stream:
            stream.write(value)
            stream.flush()
            os.fsync(stream.fileno())
        self.put_bytes += len(value)
        self.puts += 1

    def get(self, name):
        with (self.folder / name).open("rb") as stream:
            data = stream.read(LIMIT + 64)
        if len(data) > LIMIT + 48:
            raise ValueError("Oversize object")
        self.get_bytes += len(data)
        self.gets += 1
        return data


def read_file(bucket, key, entry):
    label = entry["id"]
    if not re.fullmatch("[0-9a-f]{32}", label):
        raise ValueError("Invalid object name")
    data = open_sealed(key, label, bucket.get(label))
    if hashlib.sha256(data).hexdigest() != entry["sha256"]:
        raise ValueError("Integrity check failed")
    return data


def backup(bucket, password, files, memories, analyze):
    """Simulate the sender, then process only verified copies read back by the PC."""
    if len(password) < 10 or not 1 <= len(files) <= 3:
        raise ValueError("Invalid backup parameters")
    records = [validate(item) for item in memories]
    stamp = int(time.time() * 1000)
    key, salt = AESGCM.generate_key(bit_length=256), os.urandom(16)
    bucket.folder.mkdir(parents=True, exist_ok=False)
    bucket.put("key.80", salt + seal(wrapping_key(password, salt), "key", key))
    entries = []
    for name, data in files:
        if not 0 < len(data) <= LIMIT or Path(name).name != name:
            raise ValueError("Invalid file")
        label = secrets.token_hex(16)
        bucket.put(label, seal(key, label, data))
        entries.append(dict(id=label, name=name, sha256=hashlib.sha256(data).hexdigest()))
    for entry in entries:
        data = read_file(bucket, key, entry)
        text = analyze(entry["name"], data)
        if not text.strip():
            raise ValueError("Analysis unavailable")
        entry["summary"] = text[:4000]
        # Link each searchable result to the opaque source object via the same id.
        records.append(validate(dict(id=entry["id"], revision=1, source="memo",
                                     text=(entry["name"] + " · " + text)[:245], confirmed=stamp)))
    manifest = encode(dict(version=1, created=stamp, files=entries, memories=records))
    if len(manifest) > LIMIT:
        raise ValueError("Index too large")
    bucket.put("index.80", seal(key, "index", manifest))
    if open_sealed(key, "index", bucket.get("index.80")) != manifest:
        raise ValueError("Index readback failed")


def export_originals(profile, destination):
    """Explicit plaintext export to a new directory. Never use a stored filename as a path."""
    catalog = json.loads(unprotect((profile / "catalog.d80").read_bytes()))
    parent = Archive(destination).path
    target = parent / ("Secretary-" + secrets.token_hex(5))
    with tempfile.TemporaryDirectory(dir=parent) as work:
        stage = Path(work) / "export"
        stage.mkdir()
        for number, entry in enumerate(catalog["files"], start=1):
            suffix = Path(entry["name"]).suffix.lower()
            if suffix not in (".jpg", ".jpeg", ".png", ".txt", ".mp4"):
                raise ValueError("Invalid extension")
            if not re.fullmatch("[0-9a-f]{32}", entry["id"]):
                raise ValueError("Invalid object")
            data = unprotect((profile / (entry["id"] + ".s80")).read_bytes())
            if hashlib.sha256(data).hexdigest() != entry["sha256"]:
                raise ValueError("Damaged original")
            (stage / f"{number:02d}{suffix}").write_bytes(data)
        stage.rename(target)
    return target


def restore(bucket, password, target):
    """Rebuild from the portable objects only, publishing a fresh DPAPI profile last."""
    wrapper = bucket.get("key.80")
    key = open_sealed(wrapping_key(password, wrapper[:16]), "key", wrapper[16:])
    manifest = open_sealed(key, "index", bucket.get("index.80"))
    index = json.loads(manifest)
    if index["version"] != 1 or not 1 <= len(index["files"]) <= 3:
        raise ValueError("Unsupported index")
    target = Path(target).resolve()
    if target.exists():
        raise FileExistsError("Choose a new profile")
    parent = Archive(target.parent).path
    with tempfile.TemporaryDirectory(dir=parent) as work:
        stage = Path(work) / "profile"
        memory = MemoryStore(stage)
        for entry in index["files"]:
            data = read_file(bucket, key, entry)
            path = stage / (entry["id"] + ".s80")
            path.write_bytes(protect(data))
            if unprotect(path.read_bytes()) != data:
                raise OSError("Local readback failed")
        for item in index["memories"]:
            if memory.save(item) != "SAVED":
                raise ValueError("Duplicate record")
        (stage / "catalog.d80").write_bytes(protect(manifest))
        stage.rename(target)
    return index
