"""Local-only account settings, metering and opt-in full-session backups."""
import asyncio
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import tempfile

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pc_archive import protect, unprotect


def atomic(target, data):
    target.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as f:
        temp = Path(f.name)
        try:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            f.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        os.replace(temp, target)
    finally:
        temp.unlink(missing_ok=True)


def credentials(root):
    file = Path(root) / "services-private" / "accounts.d80"
    return json.loads(unprotect(file.read_bytes())) if file.exists() else {}


def obs_settings(config):
    if "bucket" in config:
        return tuple(config[k] for k in ("bucket", "endpoint", "ak", "sk"))
    from obs_credentials import read_pair
    return (os.environ["SECRETARY_OBS_BUCKET"], os.environ["SECRETARY_OBS_ENDPOINT"],
            *read_pair(os.environ["SECRETARY_OBS_CSV"]))


def validate(values):
    fields = {"bucket", "endpoint", "ak", "sk"}
    if not isinstance(values, dict) or set(values) - fields - {"api"}:
        raise ValueError()
    if not all(isinstance(v, str) for v in values.values()):
        raise ValueError()
    new = {k: v.strip() for k, v in values.items() if v.strip()}
    if not new or ("api" in new and not re.fullmatch(r"sk-[a-zA-Z0-9_-]{20,128}", new["api"])):
        raise ValueError()
    if fields.intersection(new):
        if not fields.issubset(new):
            raise ValueError()
        new["endpoint"] = new["endpoint"].removeprefix("https://").rstrip("/")
        if (not re.fullmatch(r"obs\.[a-z0-9-]+\.myhuaweicloud\.com", new["endpoint"])
                or not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,61}[a-z0-9]", new["bucket"])
                or not all(re.fullmatch("[!-~]{12,128}", new[k]) for k in ("ak", "sk"))):
            raise ValueError()
    return new


TZ = dt.timezone(dt.timedelta(hours=8))


def charges(root, ledger, today=None):
    today = today or dt.datetime.now(TZ).date()
    result = {k: dict(seconds=0, asr=0, model=0, calls=0, missing=0, requests=0, sent=0,
                      received=0, failed=0) for k in ("today", "month")}
    result["incomplete"] = False
    for path, obs in ((root / "费用" / "usage.jsonl", False), (ledger / "obs-usage.jsonl", True)):
        if not path.is_file():
            continue
        with path.open("rb") as f:
            for line in f:
                try:
                    row = json.loads(line)
                    if not isinstance(row, dict) or row.get("source") == "synthetic":
                        continue
                    when = (dt.datetime.fromtimestamp(row["at"], TZ) if obs else
                            dt.datetime.fromisoformat(row["time"]).astimezone(TZ))
                    if not today.replace(day=1) <= when.date() <= today:
                        continue
                    delta = {}
                    if obs:
                        delta.update(requests=1, failed=int(row["status"] not in (200, 201, 204)),
                                     sent=int(row["sent"]), received=int(row["received"]))
                    elif row["kind"] == "asr":
                        seconds = (int(row["value"]) + 999) // 1000
                        delta.update(seconds=seconds, asr=seconds * .39 / 3600)
                    elif row["kind"] == "flash":
                        delta["calls"] = 1
                        if row["value"] is None:
                            delta["missing"] = 1
                        else:
                            hit, miss, out = map(int, row["value"])
                            peak = when.weekday() < 5 and (9 <= when.hour < 12 or 14 <= when.hour < 18)
                            delta["model"] = (hit * .02 + miss + out * 4) * (2 if peak else 1) / 1e6
                    for k, n in delta.items():
                        result["month"][k] += n
                        if when.date() == today:
                            result["today"][k] += n
                except (ValueError, KeyError, TypeError, OverflowError, OSError):
                    result["incomplete"] = True
    return result


def recover(data, key):
    """Unseal one downloaded object, with no filesystem writes."""
    raw = AESGCM(key).decrypt(data[:12], data[12:], b"secretary80/full/1")
    name, content = raw.split(b"\0", 1)
    name = name.decode("ascii")
    if not re.fullmatch(r"(?:offline/[a-f0-9]{32}|\d{4}-\d\d-\d\d/\d\d/[\da-f-]+)\.[st]80", name):
        raise ValueError("Invalid archive path")
    return name, content


class Services:
    def __init__(self, root, archive, ledger):
        self.root, self.archive, self.ledger = root, archive, ledger
        self.private = root / "services-private"
        self.pending = self.private / "pending"
        self.error = False
        self.queue_error = False
        self.sending = False
        self.wake = asyncio.Event()

    def save(self, values):
        new = validate(values)
        config = credentials(self.root)
        config.update(new)
        if "bucket" in new and any(self.pending.glob("*.job")):
            current = self.obs()
            if current and current[:2] != (new["bucket"], new["endpoint"]):
                raise PermissionError("Pending destination")
        atomic(self.private / "accounts.d80", protect(json.dumps(config).encode()))
        return config.get("api")

    def obs(self):
        try:
            return obs_settings(credentials(self.root))
        except Exception:
            return None

    def cloud(self):
        from obs_drop import Huawei
        return Huawei(self.ledger, *obs_settings(credentials(self.root)))

    def meter(self, kind, value):
        if kind in ("asr", "flash"):
            folder = self.root / "费用"
            folder.mkdir(exist_ok=True)
            with (folder / "usage.jsonl").open("a", encoding="utf8") as f:
                f.write(json.dumps(dict(time=dt.datetime.now(TZ).isoformat(), kind=kind, value=value)) + "\n")

    def status(self, api):
        last = self.private / "last"
        return dict(api=bool(api), obs=bool(self.obs()), archive=bool(self.archive),
                    pending=sum(1 for _ in self.pending.glob("*.job")), sending=self.sending,
                    failed=self.error, queue_error=self.queue_error,
                    last=int(last.stat().st_mtime) if last.exists() else None,
                    costs=charges(self.root, self.ledger))

    def queue(self, path):
        # Only called with the just-written archive file, never enumerate a user's library.
        relative = path.resolve().relative_to(self.archive.path.resolve()).as_posix()
        ident = hashlib.sha256(relative.encode()).hexdigest()
        atomic(self.pending / (ident + ".job"), protect(relative.encode()))

    def backup_key(self):
        key = self.private / "recovery.d80"
        if not key.exists():
            if (self.private / "last").exists():
                raise RuntimeError("Recovery key unavailable")
            atomic(key, protect(secrets.token_bytes(32)))
        return unprotect(key.read_bytes())

    def send(self, job):
        relative = unprotect(job.read_bytes())
        source = self.archive.path / relative.decode("ascii")
        if (source.suffix not in (".s80", ".t80") or
                source.resolve().relative_to(self.archive.path.resolve()).as_posix() != relative.decode("ascii")):
            raise ValueError("Invalid source")
        data = unprotect(source.read_bytes())
        nonce = secrets.token_bytes(12)
        blob = nonce + AESGCM(self.backup_key()).encrypt(nonce, relative + b"\0" + data, b"secretary80/full/1")
        cloud = self.cloud()
        try:
            cloud.put("full/" + job.stem + ".bin", blob)
        finally:
            cloud.close()
        atomic(self.private / "last", b"ok")
        job.unlink()

    async def worker(self):
        delay = 1
        while True:
            self.wake.clear()
            try:
                if self.pending.is_dir() and await asyncio.to_thread(self.obs):
                    jobs = await asyncio.to_thread(lambda: list(self.pending.glob("*.job")))
                    for job in jobs:
                        self.sending = True
                        try:
                            await asyncio.to_thread(self.send, job)
                        except FileNotFoundError:
                            self.queue_error = True
                        finally:
                            self.sending = False
                    self.error = False
                    delay = 1
                await asyncio.wait_for(self.wake.wait(), 60)
            except asyncio.TimeoutError:
                pass
            except Exception:
                self.error = True
                await asyncio.sleep(delay)
                delay = min(300, delay * 2)


def export_key(root, target, password):
    """Optional offline recovery kit. Never include this file in automatic uploads."""
    from desktop_vault import seal, wrapping_key
    if len(password) < 12:
        raise ValueError("Use at least 12 characters")
    key = unprotect((root / "services-private/recovery.d80").read_bytes())
    salt = secrets.token_bytes(16)
    blob = salt + seal(wrapping_key(password, salt), "full-recovery", key)
    with target.open("xb") as out:
        out.write(blob)


def import_key(target, password):
    from desktop_vault import open_sealed, wrapping_key
    data = target.read_bytes()
    return open_sealed(wrapping_key(password, data[:16]), "full-recovery", data[16:])


def restore_downloads(folder, destination, key):
    """Restore downloaded files into a new private folder. Never merge or overwrite."""
    from pc_archive import Archive
    if destination.exists():
        raise FileExistsError("Choose a new folder")
    archive = Archive(destination)
    restored = 0
    for file in folder.glob("*.bin"):
        if not re.fullmatch("[0-9a-f]{64}[.]bin", file.name) or file.stat().st_size > 32 * 1024**2:
            continue
        name, content = recover(file.read_bytes(), key)
        if hashlib.sha256(name.encode()).hexdigest() != file.stem:
            raise ValueError("Unexpected filename")
        target = archive.path / name
        target.parent.mkdir(exist_ok=True, parents=True)
        with target.open("xb") as out:
            out.write(protect(content))
        restored += 1
    return restored


if __name__ == "__main__":
    import argparse
    from getpass import getpass

    parser = argparse.ArgumentParser()
    actions = parser.add_subparsers(dest="action", required=True)
    export = actions.add_parser("export-key")
    export.add_argument("work", type=Path)
    export.add_argument("kit", type=Path)
    restore = actions.add_parser("restore")
    restore.add_argument("downloads", type=Path)
    restore.add_argument("destination", type=Path)
    source = restore.add_mutually_exclusive_group(required=True)
    source.add_argument("--work", type=Path)
    source.add_argument("--kit", type=Path)
    args = parser.parse_args()
    if args.action == "export-key":
        secret = getpass("Recovery passphrase: ")
        if secret != getpass("Repeat passphrase: "):
            parser.error("Passphrases differ")
        export_key(args.work, args.kit, secret)
    else:
        recovery_key = (import_key(args.kit, getpass("Recovery passphrase: ")) if args.kit else
                        unprotect((args.work / "services-private/recovery.d80").read_bytes()))
        print("Restored files:", restore_downloads(args.downloads, args.destination, recovery_key))
