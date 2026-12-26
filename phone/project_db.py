"""SQLite relational projection of the authorized project card set, serialized in memory."""

from contextlib import closing
import json
import re
import sqlite3

SCHEMA = """
PRAGMA foreign_keys=ON;
PRAGMA temp_store=MEMORY;
CREATE TABLE registration (owner TEXT PRIMARY KEY, options TEXT NOT NULL);
CREATE TABLE project (path TEXT PRIMARY KEY, title TEXT NOT NULL, code TEXT, site_id TEXT,
    status TEXT, demo INTEGER NOT NULL, card TEXT NOT NULL);
CREATE TABLE alias (path TEXT REFERENCES project ON DELETE CASCADE, label TEXT, PRIMARY KEY(path,label));
CREATE TABLE link (source TEXT REFERENCES project, dest TEXT REFERENCES project, relation TEXT, line INTEGER,
    PRIMARY KEY(source,dest,relation,line));
CREATE TABLE tool (name TEXT PRIMARY KEY COLLATE NOCASE);
CREATE TABLE uses_tool (path TEXT REFERENCES project, name TEXT COLLATE NOCASE REFERENCES tool, line INTEGER,
    PRIMARY KEY(path,name));
CREATE TABLE resource (path TEXT REFERENCES project, kind TEXT, address TEXT, line INTEGER,
    PRIMARY KEY(path,kind,address));
CREATE INDEX by_state ON project(status,demo);
CREATE INDEX by_dest ON link(dest);
CREATE INDEX by_tool ON uses_tool(name);
"""
FIELD = re.compile(r"^(工具|开发工具|目录|源码|交接|图片|图像|状态|类型)\s*[:：]\s*(.+)$")
KINDS = {
    "工具": "tools",
    "开发工具": "tools",
    "目录": "folders",
    "源码": "folders",
    "交接": "folders",
    "图片": "images",
    "图像": "images",
}
ACTIVE = {"进行中", "开发中", "在做", "active", "in progress"}
VIEWS = {"active_projects", "by_tool", "tools", "images", "folders"}


def populate(db, cards):
    db.executescript(SCHEMA)
    for path, c in cards.items():
        attrs = []
        status = c["site"].get("status", "")
        demo = False
        for n, s in c["body"]:
            m = FIELD.match(s)
            if not m:
                continue
            k, v = m[1], m[2].strip().rstrip("。")
            if k == "状态":
                status = status or v
            elif k == "类型":
                demo = v == "演示"
            else:
                attrs.append((KINDS[k], v, n))
        db.execute(
            "INSERT INTO project VALUES(?,?,?,?,?,?,?)",
            (path, c["title"], c["code"], c["ledger"], status, demo, json.dumps(c, ensure_ascii=False)),
        )
        db.executemany("INSERT OR IGNORE INTO alias VALUES(?,?)", ((path, a) for a in c["aliases"]))
        for kind, value, line in attrs:
            if kind == "tools":
                for name in re.split("[、，,|]", value):
                    name = name.strip()
                    if name:
                        db.execute("INSERT OR IGNORE INTO tool VALUES(?)", (name,))
                        db.execute("INSERT OR IGNORE INTO uses_tool VALUES(?,?,?)", (path, name, line))
            else:
                db.execute("INSERT OR IGNORE INTO resource VALUES(?,?,?,?)", (path, kind, value, line))
    for path, c in cards.items():
        db.executemany(
            "INSERT OR IGNORE INTO link VALUES(?,?,?,?)", (e for e in c["edges"] if e[0] == path)
        )


def encode(state):
    with closing(sqlite3.connect(":memory:")) as db:
        populate(db, state["cards"])
        db.execute("INSERT INTO registration VALUES(?,?)", (state["owner"], json.dumps(state["config"])))
        db.commit()
        return db.serialize()


def decode(blob):
    if not blob.startswith(b"SQLite format 3\0"):
        state = json.loads(blob)
        state["legacy"] = True
        return state
    with closing(sqlite3.connect(":memory:")) as db:
        db.deserialize(blob)
        db.execute("PRAGMA trusted_schema=OFF")
        owner, config = db.execute("SELECT owner,options FROM registration").fetchone()
        cards = {
            path: json.loads(data)
            for path, data in db.execute("SELECT path,card FROM project ORDER BY rowid")
        }
        return dict(format=1, owner=owner, config=json.loads(config), cards=cards)


def query(blob, cards, view, term, path=None):
    with closing(sqlite3.connect(":memory:")) as db:
        db.deserialize(blob)
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA query_only=ON")
        if view == "active_projects":
            rows = [
                (p, s, None)
                for p, s in db.execute("SELECT path,status FROM project WHERE demo=0 ORDER BY title")
                if s.casefold() in ACTIVE
            ]
        elif view == "by_tool":
            rows = list(
                db.execute(
                    "SELECT path,name,line FROM uses_tool JOIN project USING(path) "
                    "WHERE name=? AND demo=0 ORDER BY title",
                    (term.strip(),),
                )
            )
        elif view == "tools":
            rows = list(db.execute("SELECT path,name,line FROM uses_tool WHERE path=?", (path,)))
        else:
            rows = list(
                db.execute(
                    "SELECT path,address,line FROM resource WHERE path=? AND kind=?", (path, view)
                )
            )
        if not rows:
            return None
        lines, refs = [], []
        for p, value, n in rows[:18]:
            lines.append((cards[p]["title"] + " · " if path is None else "") + value)
            suffix = "#L" + str(n) if n else ""
            refs.append("[项目/" + p + suffix + "]")
            if not n and cards[p]["site"].get("status"):
                refs.append("[官网台账/" + cards[p]["ledger"] + "]")
        prefix = cards[path]["title"] + "。" if path else "已登记匹配项目 " + str(len(rows)) + " 个。"
        return prefix + "、".join(lines) + ("。仅列前十八项。" if len(rows) > 18 else "。"), "\n".join(
            dict.fromkeys(refs)
        )
