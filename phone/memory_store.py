"""Local, user-selected snapshots. Never expose the reader on a network socket."""
import argparse
import datetime
import json
import re
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from pc_archive import Archive, protect, unprotect

from phone_snapshot import validate_reading

SOURCES = {"phone": "手机查询结果", "manual": "手动", "calendar": "日历", "contact": "联系人",
           "alarm": "闹钟", "photo": "照片信息", "video": "视频信息",
           "location": "粗略位置", "memo": "备忘录", "voice": "语音",
           "auto": "自动提取", "text": "文字委托", "reminder": "提醒", "notification": "通知摘录"}


def validate(item):
    keys = {"id", "revision", "confirmed", "source", "text"}
    if type(item) is dict and item.get("source") == "phone":
        keys.add("snapshot")
        validate_reading(item.get("snapshot"))
        if item.get("revision") != 1:
            raise ValueError("Device readings are immutable")
    if (type(item) is not dict or set(item) != keys
            or type(item["id"]) is not str or not re.fullmatch("[a-f0-9]{32}", item["id"])
            or type(item["revision"]) is not int or not 1 <= item["revision"] <= 2147483647
            or type(item["confirmed"]) is not int or not 0 < item["confirmed"] <= 253402300799999
            or type(item["source"]) is not str or item["source"] not in SOURCES
            or type(item["text"]) is not str or not item["text"].strip()
            or len(item["text"].encode("utf-16-le")) > 1000):
        raise ValueError("Invalid memory")
    return item


class MemoryStore:
    def __init__(self, folder):
        self.db = Archive(folder).path / "memory.sqlite3"
        with closing(self.open()) as conn, conn:
            conn.execute("CREATE TABLE IF NOT EXISTS memories (id TEXT PRIMARY KEY, payload BLOB)")

    def open(self):
        db = sqlite3.connect(self.db, timeout=3)
        db.execute("PRAGMA synchronous=FULL")
        return db

    def probe(self):
        # Exercise the real connection and protection API without adding a memory.
        import secrets
        test = secrets.token_bytes(32)
        with closing(self.open()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute("CREATE TABLE probe (value BLOB)")
                conn.execute("INSERT INTO probe VALUES (?)", (protect(test),))
                return unprotect(conn.execute("SELECT value FROM probe").fetchone()[0]) == test
            finally:
                conn.rollback()

    @staticmethod
    def fetch(conn, key):
        row = conn.execute("SELECT payload FROM memories WHERE id=?", (key,)).fetchone()
        if not row:
            return None
        if row[0] is None:
            return {"deleted": True}
        obj = json.loads(unprotect(row[0]))
        if validate(obj["item"])["id"] != key:
            raise ValueError("Invalid stored record")
        return obj

    def scoped(self, owner, limit):
        # Unattributed legacy records are never assigned to a newly paired handset.
        with closing(self.open()) as conn:
            if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='origins'").fetchone():
                return []
            ids=conn.execute("SELECT id FROM origins WHERE owner=? ORDER BY rowid DESC LIMIT ?",
                             (owner,limit))
            items=[]
            for key, in ids:
                row=self.fetch(conn,key)
                if row and not row.get("deleted"):
                    items.append(row["item"])
            return items

    def save(self, item, owner=None):
        key = validate(item)["id"]
        with closing(self.open()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            old = self.fetch(conn, key)
            if old and old.get("deleted"):
                return "DELETED"
            if old:
                if item == old["item"]:
                    return "EXISTS"
                if (item["revision"] <= old["item"]["revision"]
                        or item["source"] != old["item"]["source"]):
                    return "CONFLICT"
            obj = {"item": item, "received": int(time.time())}
            blob = protect(json.dumps(obj, ensure_ascii=False).encode("utf8"))
            conn.execute("INSERT OR REPLACE INTO memories VALUES (?, ?)", (key, blob))
            if owner:
                conn.execute("CREATE TABLE IF NOT EXISTS origins(id TEXT PRIMARY KEY, owner TEXT)")
                conn.execute("INSERT OR REPLACE INTO origins VALUES (?,?)",(key,owner))
            if self.fetch(conn, key) != obj:
                raise OSError("Verification failed")
        # Respond only after commit and a separate read through the OS protection API.
        with closing(self.open()) as conn:
            if self.fetch(conn, key) != obj:
                raise OSError("Commit verification failed")
        return "UPDATED" if old else "SAVED"

    def search(self, query):
        with closing(self.open()) as conn:
            for key, in conn.execute("SELECT id FROM memories WHERE payload IS NOT NULL ORDER BY rowid DESC"):
                obj = self.fetch(conn, key)
                if query.casefold() in obj["item"]["text"].casefold():
                    yield obj

    def forget(self, item):
        with closing(self.open()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            if (self.fetch(conn, item["id"]) or {}).get("item") != item:
                raise ValueError("Record changed")
            conn.execute("UPDATE memories SET payload=NULL WHERE id=?", (item["id"],))


def main():
    import getpass
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    if not (args.folder / "memory.sqlite3").is_file():
        parser.error("No memory database")
    store = MemoryStore(args.folder)
    query = getpass.getpass("本机搜索（输入隐藏，留空列出全部） ")
    rows = list(store.search(query))
    for i, row in enumerate(rows, 1):
        item = row["item"]
        stamp = lambda t: datetime.datetime.fromtimestamp(t).isoformat(timespec="seconds")
        print(i, SOURCES[item["source"]], "版本", item["revision"],
              "手机确认", stamp(item["confirmed"]/1000), "电脑接收", stamp(row["received"]))
        print(json.dumps(item["text"], ensure_ascii=False))
    choice = input("回车退出，或输入需删除的电脑副本序号 ")
    if choice.isdecimal() and 1 <= int(choice) <= len(rows):
        item = rows[int(choice)-1]["item"]
        if input("仅删除此电脑副本并阻止原编号重传。输入 DELETE 确认 ") == "DELETE":
            store.forget(item)
            print("已移除电脑正文，手机不变。")


if __name__ == "__main__":
    main()
