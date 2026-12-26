"""One local pass per maintenance day, with catch-up. No messaging app or network access."""

import argparse
import asyncio
import datetime as dt
import json
import os
from pathlib import Path
import secrets
import threading

from pc_archive import protect, unprotect
from project_index import location, load, regular, linked, safe, key
from live_archive import identity

GUARD = threading.RLock()


def file(directory, owner):
    return location(directory, owner).with_name("nightly.d80")


def read(path):
    if not path.exists():
        return {}
    if not regular(path) or path.stat().st_size > 24 * 1024 * 1024:
        raise ValueError("Bad maintenance state")
    return json.loads(unprotect(path.read_bytes()))


def save(path, state):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix("." + secrets.token_hex(12) + ".tmp")
    try:
        raw = json.dumps(state, ensure_ascii=False, separators=(",", ":")).encode()
        if len(raw) > 20 * 1024 * 1024:
            raise ValueError("Archive too large")
        with tmp.open("xb") as fp:
            fp.write(protect(raw))
        if unprotect(tmp.read_bytes()) != raw:
            raise ValueError("Invalid state")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def configure(directory, owner, folder=None, contacts=()):
    with GUARD:
        name = file(directory, owner)
        state = read(name)
        if state and state["owner"] != owner:
            raise ValueError("Owner mismatch")
        if folder is not None:
            root = Path(folder).absolute()
            if (
                not root.is_dir()
                or root == Path(root.anchor)
                or root.resolve() != root
                or linked(root)
                or not contacts
                or any(not safe(x) or "@chatroom" in x or len(x) > 100 for x in contacts)
            ):
                raise ValueError("Dedicated inbox and explicit direct peers required")
            cfg = dict(folder=str(root), contacts=sorted(set(contacts)))
        else:
            cfg = None
        save(name, dict(owner=owner, config=cfg, rows={}, report={}))


def collect(cfg):
    root = Path(cfg["folder"])
    if not root.is_dir() or root.resolve() != root or linked(root):
        raise ValueError("Unavailable inbox")
    rows = {}
    total = skipped = 0
    for i, f in enumerate(root.iterdir()):
        if i >= 1000:
            raise ValueError("Too many files")
        if f.suffix != ".json" or f.name.startswith(".") or not regular(f):
            continue
        size = f.stat().st_size
        total += size
        if size > 2**21 or total > 2**24:
            raise ValueError("Inbox too large")
        try:
            data = json.loads(f.read_text(encoding="utf-8-sig"))
            peer = data["peer"]
            if (
                set(data) != {"type", "peer", "messages"}
                or data["type"] != "direct"
                or peer not in cfg["contacts"]
                or not isinstance(data["messages"], list)
            ):
                raise ValueError()
            incoming = {}
            for item in data["messages"]:
                if set(item) != {"id", "at", "sender", "text"} or item["sender"] not in ("me", peer):
                    raise ValueError()
                if not all(isinstance(v, str) and v for v in item.values()):
                    raise ValueError()
                if len(item["id"]) > 120 or len(item["text"]) > 2000:
                    raise ValueError()
                stamp = dt.datetime.fromisoformat(item["at"])
                if stamp.tzinfo is None or not safe(item["text"]):
                    raise ValueError()
                rid = json.dumps((peer, item["id"]), ensure_ascii=False)
                row = [peer, int(stamp.timestamp()), item["sender"], item["text"]]
                if incoming.get(rid, rows.get(rid, row)) != row:
                    raise RuntimeError("Conflicting message IDs")
                incoming[rid] = row
            rows.update(incoming)
        except (ValueError, TypeError, OverflowError, KeyError, UnicodeError):
            skipped += 1
    return rows, skipped


def chat_lookup(directory, owner, q):
    with GUARD:
        state = read(file(directory, owner))
        if not state or state["owner"] != owner or not state.get("config") or not key(q):
            return None
        rows = sorted(
            (row for row in state["rows"].values() if key(q) in key(row[0]) or key(q) in key(row[3])),
            key=lambda r: -r[1],
        )[:3]
        if not rows:
            return None
        lines = []
        for peer, at, sender, text in rows:
            when = dt.datetime.fromtimestamp(at).strftime("%Y-%m-%d %H:%M")
            lines.append(
                when
                + " "
                + peer
                + " · "
                + ("我" if sender == "me" else peer)
                + " 说 “"
                + text[:110]
                + "”"
            )
        return "\n".join(lines), "[本机获准的单聊导出]"


def run(directory, phone, now=None, force=False):
    with GUARD:
        owner = identity(phone)
        path = file(directory, owner)
        now = now or dt.datetime.now()
        day = (now - dt.timedelta(hours=3)).date().isoformat()
        state = read(path) or dict(owner=owner, config=None, rows={}, report={})
        if state["owner"] != owner:
            raise ValueError("Wrong owner")
        if not force and state["report"].get("day") == day:
            return state["report"]
        if not state["config"] and not location(directory, owner).exists():
            return {}
        cards = load(directory, owner)
        rows, skipped = collect(state["config"]) if state["config"] else ({}, 0)
        prior = state["rows"]
        report = dict(
            day=day,
            at=now.isoformat(timespec="seconds"),
            cards=len(cards),
            links=sum(len(c["edges"]) for c in cards.values()) // 2,
            inbox=bool(state["config"]),
            messages=len(rows),
            skipped=skipped,
            added=len(rows.keys() - prior.keys()),
            removed=len(prior.keys() - rows.keys()),
            updated=sum(rows[k] != prior[k] for k in rows.keys() & prior.keys()),
        )
        if identity(phone) != owner:
            raise ValueError("Pairing changed")
        if path.exists() and read(path) != state:
            raise ValueError("Configuration changed")
        state.update(report=report, rows=rows)
        save(path, state)
        return report


async def scheduler(lab):
    while not lab.stop.is_set():
        try:
            if not (lab.busy or lab.text_busy or lab.updating or lab.sync_busy or lab.recovering):
                report = await asyncio.to_thread(run, lab.research.document_dir, lab.phone.file)
                lab.nightly = report
        except FileNotFoundError:
            lab.nightly = {"status": "unavailable"}
        except Exception:
            lab.nightly = {"status": "retry"}
        try:
            await asyncio.wait_for(lab.stop.wait(), 300)
        except asyncio.TimeoutError:
            pass


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("mode", choices=("run", "enable", "disable"))
    cli.add_argument("--documents", type=Path, required=True)
    cli.add_argument("--phone", type=Path, required=True)
    cli.add_argument("--inbox", type=Path)
    cli.add_argument("--peer", action="append", default=[])
    a = cli.parse_args()
    if a.mode == "enable":
        if not a.inbox or not a.peer:
            cli.error("Select folder and direct peers")
        configure(a.documents, identity(a.phone), a.inbox, a.peer)
    elif a.mode == "disable":
        configure(a.documents, identity(a.phone))
    print(run(a.documents, a.phone, force=True))


if __name__ == "__main__":
    main()
