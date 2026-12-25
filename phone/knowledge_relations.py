"""S7 foundation: people/aliases and item-location relations over explicit facts.

The final design asks for relations between people, objects, places, times and
sources, with "inferred" kept separate from "user-confirmed".  This module is a
small, deterministic relation store for that purpose.  It does not extract
facts from raw speech or call a model: callers add only explicit, already
confirmed relations (or clearly marked candidates).  All data is local; no
network, no background scan.

Examples (all fictional):
    rel.add_person("小禾", aliases=["禾禾"], note="同事")
    rel.add_item("备用钥匙", location="玄关抽屉的红色信封里", confirmed_at=now)
    rel.move_item("备用钥匙", "书房抽屉", confirmed_at=later)   # old location superseded
    rel.ask("耳朵冷，家里有什么能保暖的，放在哪里？", now)     # needs tagged items
"""

from __future__ import annotations

import datetime as dt
import json
import re
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class Person:
    name: str
    aliases: tuple[str, ...] = ()
    note: str = ""
    confirmed_at: dt.datetime | None = None
    source: str = "user-confirmed"

    def matches(self, text):
        names = (self.name, *self.aliases)
        return any(n and n in text for n in names)


@dataclass
class Item:
    name: str
    aliases: list[str] = field(default_factory=list)
    location: str = ""
    confirmed_at: dt.datetime | None = None
    tags: list[str] = field(default_factory=list)
    source: str = "user-confirmed"
    history: list[dict] = field(default_factory=list)


class Relations:
    """In-memory relation set with optional encrypted-free JSON persistence."""

    def __init__(self, people=None, items=None):
        self.people: list[Person] = list(people or [])
        self.items: dict[str, Item] = {i.name: i for i in (items or [])}

    # -- people -------------------------------------------------------------
    def add_person(self, name, aliases=(), note="", confirmed_at=None, source="user-confirmed"):
        name = (name or "").strip()
        if not name:
            raise ValueError("Missing person name")
        # Re-adding the same name updates aliases/note; a changed alias that
        # collides with another person is rejected rather than guessed.
        for p in self.people:
            if p.name == name:
                self.people.remove(p)
            elif any(a in aliases for a in (p.name, *p.aliases)):
                raise ValueError(f"Alias already belongs to {p.name}")
        self.people.append(Person(name, tuple(dict.fromkeys(aliases)), note, confirmed_at, source))
        return self.people[-1]

    def resolve(self, text):
        """Return persons named or aliased in ``text``; ambiguous names return all."""
        hits = [p for p in self.people if p.matches(text)]
        # Prefer full names over aliases contained inside them.
        full = {p.name for p in hits}
        return [p for p in hits if not any(p.name != q.name and p.name in q.name for q in hits)]

    def disambiguate(self, text):
        hits = self.resolve(text)
        if len(hits) <= 1:
            return hits[0] if hits else None, []
        return None, hits

    # -- items --------------------------------------------------------------
    def add_item(self, name, location="", *, aliases=(), tags=(), confirmed_at=None, source="user-confirmed"):
        name = (name or "").strip()
        if not name:
            raise ValueError("Missing item name")
        if name in self.items:
            item = self.items[name]
            item.aliases = list(dict.fromkeys([*item.aliases, *aliases]))
            item.tags = list(dict.fromkeys([*item.tags, *tags]))
            if location:
                self._set_location(item, location, confirmed_at, source)
            return item
        item = Item(name, list(dict.fromkeys(aliases)), "", None, list(dict.fromkeys(tags)), source, [])
        if location:
            self._set_location(item, location, confirmed_at, source)
        self.items[name] = item
        return item

    def _set_location(self, item, location, when, source):
        if item.location:
            item.history.append(
                {"location": item.location, "confirmed_at": item.confirmed_at.isoformat() if item.confirmed_at else None}
            )
        item.location = location
        item.confirmed_at = when
        item.source = source

    def move_item(self, name, location, *, confirmed_at=None, source="user-confirmed"):
        if name not in self.items:
            raise KeyError(name)
        if not (location or "").strip():
            raise ValueError("Missing location")
        self._set_location(self.items[name], location.strip(), confirmed_at, source)
        return self.items[name]

    def forget_item(self, name):
        return self.items.pop(name, None) is not None

    # -- retrieval ----------------------------------------------------------
    def where(self, name, now=None):
        item = self.items.get(name)
        if not item or not item.location:
            return None
        return {
            "item": item.name,
            "location": item.location,
            "confirmed_at": item.confirmed_at.isoformat() if item.confirmed_at else None,
            "source": item.source,
            "superseded": list(item.history),
        }

    def find_items(self, text):
        """Items whose name/alias/tag appears in ``text``."""
        found = []
        for item in self.items.values():
            keys = (item.name, *item.aliases, *item.tags)
            if any(k and k in text for k in keys):
                found.append(item)
        return found

    def warm_items(self, text, now=None):
        """Items matching a need description via their tags (e.g. 保暖).

        Returns items whose tags overlap words in ``text``.  The tag set is
        explicitly supplied by the caller; nothing is inferred from the item
        name alone.  ``now`` is accepted for a consistent interface.
        """
        need = [t for t in re.findall(r"[\u3400-\u9fff]{2,}", text or "") if t]
        found = []
        for item in self.items.values():
            if any(tag and any(tag in n or n in tag for n in need) for tag in item.tags):
                found.append(item)
        return found

    def answer_where(self, name, now=None):
        got = self.where(name, now)
        if not got:
            return f"没有查到「{name}」的位置记录。"
        when = got["confirmed_at"][:16].replace("T", " ") if got["confirmed_at"] else ""
        text = f"{got['item']}在{got['location']}" + (f"（{when} 确认）" if when else "") + "。"
        if got["superseded"]:
            old = got["superseded"][-1]["location"]
            text += f"之前记录在{old}，以最新确认的为准。"
        return text

    # -- persistence --------------------------------------------------------
    def dump(self):
        return {
            "people": [dict(name=p.name, aliases=list(p.aliases), note=p.note,
                            confirmed_at=p.confirmed_at.isoformat() if p.confirmed_at else None, source=p.source)
                       for p in self.people],
            "items": [dict(name=i.name, aliases=i.aliases, location=i.location,
                           confirmed_at=i.confirmed_at.isoformat() if i.confirmed_at else None,
                           tags=i.tags, source=i.source, history=i.history) for i in self.items.values()],
        }

    def save(self, path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(self.dump(), ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(path)

    @classmethod
    def load(cls, path):
        path = Path(path)
        if not path.exists():
            return cls()
        data = json.loads(path.read_text(encoding="utf-8"))
        people = [
            Person(p["name"], tuple(p.get("aliases", ())), p.get("note", ""),
                   dt.datetime.fromisoformat(p["confirmed_at"]) if p.get("confirmed_at") else None,
                   p.get("source", "user-confirmed"))
            for p in data.get("people", [])
        ]
        items = []
        for i in data.get("items", []):
            items.append(Item(i["name"], list(i.get("aliases", [])), i.get("location", ""),
                              dt.datetime.fromisoformat(i["confirmed_at"]) if i.get("confirmed_at") else None,
                              list(i.get("tags", [])), i.get("source", "user-confirmed"), list(i.get("history", []))))
        return cls(people, items)
