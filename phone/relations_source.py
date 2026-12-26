"""S7 wiring: per-owner encrypted people/item relation store + local answers.

``knowledge_relations.Relations`` was an in-memory foundation with plain JSON
persistence.  This module adds:

* one encrypted file per paired owner under ``--relations-dir`` (DPAPI current
  user via ``pc_archive.protect``; another owner's file is never read);
* explicit save after each confirmed change;
* ``answer(prompt)`` for two narrow local intents, returning ``(text, cites)``
  or None so callers can fall back:
    - item location: "备用钥匙在哪 / 备用钥匙放在哪里 / 我的充电器放哪了";
    - warm items by explicit tags: "耳朵冷，家里有什么能保暖的".
  Ambiguous matches list candidates instead of guessing; missing records
  abstain (no invented locations).

Nothing here extracts facts from speech or calls a model: callers add explicit
confirmed relations through the CLI/functions.  No network, no background scan.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
from pathlib import Path

from knowledge_relations import Relations

_LOCATION = re.compile(
    r"^(?:我的|我|我们)?\s*(?P<name>[^，,。！？?!\s]{1,24}?)\s*(?:现在)?\s*(?:放|摆|收|存)?\s*(?:在|到)?\s*(?:哪|哪儿|哪里|什么地方|啥地方)(?:里|儿)?\s*(?:了|呢|啊|呀)?\s*[？?]?$"
)
_PLACE_ASK = re.compile(r"(?P<name>[^，,。！？?!\s]{1,24}?)\s*(?:放|摆|收|存)?\s*(?:在|到)?\s*(?:哪|哪儿|哪里)")
_WARM = re.compile(r"(?:冷|保暖|暖|取暖|御寒)")
_NOISE = re.compile(r"^(?:请问|帮我|帮忙|查一下|查查|看看|告诉我|我的|我家的|家里的|家里)+")


def _clean(prompt):
    return re.sub(r"[\s，,。！？?!]+", "", prompt or "").replace("马斯克", "")


def looks_like_question(prompt):
    """True for item-location / warmth-by-tag phrasings only."""
    q = _clean(prompt)
    if not q or len(q) > 60:
        return False
    if _WARM.search(q):
        return True
    return bool(_LOCATION.match(q) or ("在哪" in q and len(q) <= 30))


def item_name(prompt):
    """Extract the item name from a location question, or None."""
    q = _clean(prompt)
    m = _LOCATION.match(q)
    if m:
        name = _NOISE.sub("", m.group("name")).strip()
        return name or None
    m = _PLACE_ASK.search(q)
    if m:
        name = _NOISE.sub("", m.group("name")).strip()
        # Strip leading verbs like 查一下/找.
        name = re.sub(r"^(?:查一下|查查|找一下|看看|告诉我)+", "", name).strip()
        return name or None
    return None


class RelationsStore:
    """One owner's encrypted relation file: ``<root>/<owner[:24]>/relations.json.enc``."""

    def __init__(self, root, owner):
        if not owner:
            raise ValueError("Missing owner")
        self.owner = owner
        self.root = Path(root) if root else None
        self.path = (self.root / owner[:24] / "relations.json.enc") if self.root else None
        self.relations = self._load() if self.path is not None else Relations()

    # -- persistence --------------------------------------------------------
    def _load(self):
        if not self.path.is_file():
            return Relations()
        from pc_archive import unprotect

        data = json.loads(unprotect(self.path.read_bytes()).decode("utf-8"))
        rel = Relations()
        for p in data.get("people", []):
            rel.add_person(
                p["name"], aliases=tuple(p.get("aliases", ())), note=p.get("note", ""),
                confirmed_at=dt.datetime.fromisoformat(p["confirmed_at"]) if p.get("confirmed_at") else None,
                source=p.get("source", "user-confirmed"),
            )
        for i in data.get("items", []):
            item = rel.add_item(
                i["name"], i.get("location", ""), aliases=tuple(i.get("aliases", ())),
                tags=tuple(i.get("tags", ())),
                confirmed_at=dt.datetime.fromisoformat(i["confirmed_at"]) if i.get("confirmed_at") else None,
                source=i.get("source", "user-confirmed"),
            )
            item.history = list(i.get("history", []))
        return rel

    def save(self):
        if self.path is None:
            return
        from pc_archive import protect

        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = json.dumps(self.relations.dump(), ensure_ascii=False).encode("utf-8")
        blob = protect(data)
        tmp = self.path.with_name(self.path.name + ".tmp")
        with tmp.open("wb") as stream:
            stream.write(blob)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, self.path)
        # Readback verification through the OS protection API.
        from pc_archive import unprotect

        if json.loads(unprotect(self.path.read_bytes()).decode("utf-8")) != json.loads(data.decode("utf-8")):
            raise OSError("Relations readback failed")

    # -- mutations (persist immediately) -----------------------------------
    def add_person(self, name, aliases=(), note="", confirmed_at=None, source="user-confirmed"):
        out = self.relations.add_person(name, aliases=aliases, note=note, confirmed_at=confirmed_at, source=source)
        self.save()
        return out

    def add_item(self, name, location="", *, aliases=(), tags=(), confirmed_at=None, source="user-confirmed"):
        out = self.relations.add_item(name, location, aliases=aliases, tags=tags, confirmed_at=confirmed_at, source=source)
        self.save()
        return out

    def move_item(self, name, location, *, confirmed_at=None, source="user-confirmed"):
        out = self.relations.move_item(name, location, confirmed_at=confirmed_at, source=source)
        self.save()
        return out

    def forget_item(self, name):
        out = self.relations.forget_item(name)
        if out:
            self.save()
        return out

    # -- answers ------------------------------------------------------------
    def answer(self, prompt, now=None):
        """Return ``(text, cites)`` for a narrow location/warm question, or None."""
        if not looks_like_question(prompt):
            return None
        q = _clean(prompt)
        if _WARM.search(q):
            items = self.relations.warm_items(q)
            if not items:
                return None
            lines = []
            for item in items:
                if item.location:
                    when = f"（{item.confirmed_at:%Y-%m-%d %H:%M} 确认）" if item.confirmed_at else ""
                    lines.append(f"{item.name}在{item.location}{when}。")
                else:
                    lines.append(f"{item.name}（还没有位置记录）。")
            cites = "\n".join(f"[relation/{item.name}]" for item in items)
            return "按标签找到：" + "；".join(lines), cites
        name = item_name(prompt)
        if not name:
            return None
        return self.lookup_item(name)

    def lookup_item(self, name):
        """Search an extracted item name, alias or tag, with no sentence matcher."""
        items = self.relations.find_items(name)
        # Exact name first, then alias/tag matches.
        exact = [i for i in items if i.name == name]
        chosen = exact or items
        if not chosen:
            return None
        if len(chosen) > 1:
            names = "、".join(i.name for i in chosen[:5])
            return f"查到多个可能：{names}。请说得更具体一点。", "\n".join(f"[relation/{i.name}]" for i in chosen[:5])
        item = chosen[0]
        got = self.relations.where(item.name)
        if not got:
            return None
        text = self.relations.answer_where(item.name)
        return text, f"[relation/{item.name}]"


def purge_owner_relations(relations_dir, owner):
    """Delete one owner's encrypted relation file after unpairing (idempotent)."""
    if not relations_dir or not owner or "/" in owner or "\\" in owner or owner in (".", ".."):
        return []
    root = Path(relations_dir) / owner[:24]
    path = root / "relations.json.enc"
    removed = []
    for candidate in (path, Path(str(path) + ".tmp")):
        if candidate.is_file():
            try:
                candidate.unlink()
                removed.append(str(candidate))
            except OSError:
                pass
    try:
        root.rmdir()
    except OSError:
        pass
    return removed


def seed_from_dict(store, data):
    """Load explicit confirmed relations from a plain dict (caller-supplied)."""
    for p in data.get("people", []):
        store.add_person(p["name"], aliases=tuple(p.get("aliases", ())), note=p.get("note", ""),
                         confirmed_at=dt.datetime.fromisoformat(p["confirmed_at"]) if p.get("confirmed_at") else None)
    for i in data.get("items", []):
        store.add_item(i["name"], i.get("location", ""), aliases=tuple(i.get("aliases", ())),
                       tags=tuple(i.get("tags", ())),
                       confirmed_at=dt.datetime.fromisoformat(i["confirmed_at"]) if i.get("confirmed_at") else None)
        for old in i.get("history", []):
            store.relations.items[i["name"]].history.append(old)
    store.save()
    return store


def _cli(argv=None):
    """Explicit relation management (owner = paired phone owner id).

    Examples:
      python relations_source.py --dir <private> --owner <owner> add-item 备用钥匙 玄关抽屉 --alias 门钥匙 --tag 开门
      python relations_source.py --dir <private> --owner <owner> move 备用钥匙 书房抽屉
      python relations_source.py --dir <private> --owner <owner> list
      python relations_source.py --dir <private> --owner <owner> ask 备用钥匙在哪
    """
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dir", type=Path, required=True, help="私有关系目录（不在仓库内）")
    parser.add_argument("--owner", required=True, help="当前配对手机的 owner id")
    sub = parser.add_subparsers(dest="command", required=True)
    add = sub.add_parser("add-item")
    add.add_argument("name")
    add.add_argument("location", nargs="?", default="")
    add.add_argument("--alias", action="append", default=[])
    add.add_argument("--tag", action="append", default=[])
    addp = sub.add_parser("add-person")
    addp.add_argument("name")
    addp.add_argument("--alias", action="append", default=[])
    addp.add_argument("--note", default="")
    move = sub.add_parser("move")
    move.add_argument("name")
    move.add_argument("location")
    forget = sub.add_parser("forget")
    forget.add_argument("name")
    sub.add_parser("list")
    ask = sub.add_parser("ask")
    ask.add_argument("question")
    args = parser.parse_args(argv)
    store = RelationsStore(args.dir, args.owner)
    now = dt.datetime.now().replace(microsecond=0)
    if args.command == "add-item":
        item = store.add_item(args.name, args.location, aliases=tuple(args.alias), tags=tuple(args.tag), confirmed_at=now)
        print(f"已记录 {item.name} → {item.location or '（无位置）'}")
    elif args.command == "add-person":
        p = store.add_person(args.name, aliases=tuple(args.alias), note=args.note, confirmed_at=now)
        print(f"已记录人物 {p.name}")
    elif args.command == "move":
        item = store.move_item(args.name, args.location, confirmed_at=now)
        print(f"已移动 {item.name} → {item.location}")
    elif args.command == "forget":
        print("已遗忘" if store.forget_item(args.name) else "没有这条物品记录")
    elif args.command == "ask":
        got = store.answer(args.question, now)
        print(got[0] if got else "（没有可核对的记录）")
    else:
        data = store.relations.dump()
        print("人物:", [p["name"] for p in data["people"]])
        for i in data["items"]:
            print("物品:", i["name"], "→", i.get("location", ""), "标签:", ",".join(i.get("tags", [])))
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
