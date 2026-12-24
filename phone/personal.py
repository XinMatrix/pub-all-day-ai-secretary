"""Private, explicitly imported records. No discovery of apps, disk trees or messages."""
import datetime as dt
import json
import os
import re
import secrets
import unicodedata
from pathlib import Path

from memory_store import SOURCES
from pc_archive import Archive, protect, unprotect

KINDS = dict(wechat="微信", voice="语音", calendar="日程", location="位置", photo="照片",
             video="视频", document="文档", task="任务", memo="笔记", contact="联系人", project="项目")


def norm(value):
    return "".join(unicodedata.normalize("NFKC", value).lower().split())


def require(condition):
    if not condition:
        raise ValueError("Invalid personal data")


def string(value):
    require(isinstance(value, str) and value.strip() and len(value) <= 2000 and "\0" not in value)
    return value


def prepare(data, today):
    require(type(data) is dict and data.get("version") == 1)
    groups = ("people", "projects", "records")
    ids = {}
    for group in groups:
        rows = data[group]
        require(type(rows) is list and len(rows) <= 10000)
        for row in rows:
            require(type(row) is dict and re.fullmatch(r"[\w-]{1,64}", string(row["id"])))
            require(row["id"] not in ids)
            ids[row["id"]] = group
            for field in ("aliases", "tags"):
                values = row.get(field, [])
                require(type(values) is list and len(values) <= 32)
                for value in values:
                    string(value)
    for person in data["people"]:
        string(person["name"])
        for key in ("relation", "wechat", "wechat_id", "phone"):
            if key in person:
                string(person[key])
    for project in data["projects"]:
        for key in ("name", "path", "goal"):
            string(project[key])
    for row in data["records"]:
        kind = row["kind"]
        require(kind in KINDS and kind not in ("contact", "project"))
        string(row["text"])
        for key, group in [("person", "people"), ("project", "projects"), ("source_id", "records")]:
            if key in row:
                require(ids.get(row[key]) == group)
        if kind == "wechat":
            require("person" in row and row["sender"] in ("me", "them"))
        if kind == "task":
            require(type(row["done"]) is bool)
        if "place" in row:
            string(row["place"])
        if "day" in row:
            require(type(row["day"]) is int and abs(row["day"]) < 3660)
            date = today + dt.timedelta(days=row.pop("day"))
            row["at"] = date.isoformat() + "T" + row.pop("time")
        stamp = dt.datetime.fromisoformat(row["at"])
        require(stamp.tzinfo is None)
        row["at"] = stamp.isoformat(timespec="minutes")
    return data


class Library:
    def __init__(self, root):
        self.root = Archive(root).path
        self.path = self.root / "library.d80"

    def load(self):
        if not self.path.exists():
            return {"version": 1, "people": [], "projects": [], "records": []}
        return json.loads(unprotect(self.path.read_bytes()))

    def save(self, data):
        tmp = self.path.with_name(secrets.token_hex(10) + ".tmp")
        try:
            raw = json.dumps(data, ensure_ascii=False, allow_nan=False).encode()
            tmp.write_bytes(protect(raw))
            if unprotect(tmp.read_bytes()) != raw:
                raise OSError("Verification failed")
            os.replace(tmp, self.path)
        finally:
            tmp.unlink(missing_ok=True)

    def import_file(self, path, today=None):
        with Path(path).open("rb") as stream:
            raw = stream.read(4*1024**2 + 1)
        require(len(raw) <= 4*1024**2)
        data = prepare(json.loads(raw.decode("utf-8-sig")), today or dt.date.today())
        self.save(data)
        return tuple(len(data[group]) for group in ("people", "projects", "records"))

    def records(self, data, stores=()):
        seen = set()
        for group, kind in (("people", "contact"), ("projects", "project")):
            for obj in data[group]:
                key = "person" if group == "people" else "project"
                fields = ("name", "relation", "wechat_id", "wechat", "phone") if key == "person" else ("name", "path", "goal")
                yield dict(id=obj["id"], kind=kind, text=" · ".join(obj[k] for k in fields if k in obj),
                           tags=obj.get("aliases", []), **{key: obj["id"]})
        yield from data["records"]
        for store in stores:
            if store is None:
                continue
            for row in store.search(""):
                item = row["item"]
                if item["id"] in seen:
                    continue
                seen.add(item["id"])
                stamp = dt.datetime.fromtimestamp(item["confirmed"]/1000)
                yield dict(id=item["id"], text=item["text"], kind="memo",
                           origin=SOURCES[item["source"]], at=stamp.isoformat(timespec="minutes"),
                           snapshot=item.get("snapshot"))

    def search(self, terms, stores=()):
        terms = [norm(t) for t in terms if norm(t)]
        if not terms:
            return []
        data = self.load()
        names = {obj["id"]: [obj["name"], obj.get("relation", ""), *obj.get("aliases", [])]
                 for obj in data["people"] + data["projects"]}
        hits = []
        for row in self.records(data, stores):
            fields = [row["text"], row.get("place", ""), *row.get("tags", [])]
            for field in ("person", "project"):
                fields.extend(names.get(row.get(field), []))
            if any(term in norm(value) for value in fields for term in terms):
                hits.append(row)
        return sorted(hits, key=lambda r: r.get("at", ""), reverse=True)[:8]


def describe(row):
    stamp = row.get("at", "").replace("T", " ")
    label = row.get("origin") or KINDS[row["kind"]]
    return "  ·  ".join(filter(None, (label, stamp, row.get("place"), row["text"])))


def seed(root):
    lib = Library(root)
    if not lib.path.exists():
        lib.import_file(Path(__file__).resolve().parents[1] / "examples" / "secretary-demo.json")
