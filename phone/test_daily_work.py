"""Synthetic daily tasks, relational queries and trip intent boundaries."""

import asyncio
import datetime as dt
import json
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest

import daily_work as daily
from live_archive import identity
from pc_archive import protect, unprotect
import project_db
import project_index as idx
from skills80 import parse


class MaintenanceTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.docs = self.root / "docs"
        self.pub = self.root / "phone.pub"
        self.pub.write_bytes(b"device")
        self.owner = identity(self.pub)
        self.folder = self.root / "cards"
        self.folder.mkdir()
        self.card = self.folder / "one.md"
        self.card.write_text(
            "# 晨露\n状态：进行中\n开发工具：Java、Python\n目录：仓库/甲\n图片：资源/小图.svg\n依赖：[[南风]]",
            encoding="utf8",
        )
        (self.folder / "two.md").write_text(
            "# 南风\n类型：演示\n状态：进行中\n工具：Java", encoding="utf8"
        )
        self.cards = idx.register(self.docs, self.owner, self.folder)
        self.inbox = self.root / "drop"
        self.inbox.mkdir()
        self.start = dt.datetime(2026, 12, 22, 3)
        self.msg = dict(id="1", at="2026-12-20T13:00:00+08:00", sender="晴子", text="周末去看雪")
        self.data = dict(type="direct", peer="晴子", messages=[self.msg])

    def put(self, name, data):
        (self.inbox / name).write_text(json.dumps(data), encoding="utf8")

    def ask(self, view, term="晨露"):
        return idx.answer(self.docs, self.owner, term, view)

    def run_day(self, n=0):
        return daily.run(self.docs, self.pub, self.start + dt.timedelta(days=n))

    def test_relations(self):
        path = idx.location(self.docs, self.owner)
        cipher = path.read_bytes()
        self.assertNotIn(b"SQLite format", cipher)
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.deserialize(unprotect(cipher))
        self.assertEqual(db.execute("SELECT relation FROM link").fetchone()[0], "依赖")
        self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertEqual(db.execute("SELECT COUNT(*) FROM tool").fetchone()[0], 2)
        for view, term in [
            ("tools", "Java"),
            ("folders", "仓库"),
            ("images", "小图.svg"),
            ("active_projects", "晨露"),
        ]:
            reply = self.ask(view)
            self.assertIn(term, reply[0])
            self.assertNotIn("南风", reply[0])
        self.assertIn("晨露", self.ask("by_tool", "python")[0])
        self.assertIsNone(self.ask("by_tool", "' OR 1=1--"))
        self.card.write_text("# 晨露\n工具：Rust", encoding="utf8")
        self.assertIsNone(self.ask("by_tool", "Java"))
        self.assertIsNone(self.ask("images"))
        self.assertIsNone(self.ask("active_projects"))
        self.assertIn("Rust", self.ask("tools")[0])

    def test_v1_upgrade(self):
        path = idx.location(self.docs, self.owner)
        state = project_db.decode(unprotect(path.read_bytes()))
        path.write_bytes(protect(json.dumps(state).encode()))
        self.assertEqual(idx.load(self.docs, self.owner, readonly=True), self.cards)
        self.assertTrue(unprotect(path.read_bytes()).startswith(b"{"))
        self.assertIn("Python", self.ask("tools")[0])
        self.assertTrue(unprotect(path.read_bytes()).startswith(b"SQLite format"))

    def test_private_only_and_refresh(self):
        self.put("one.json", self.data)
        self.assertFalse(self.run_day()["inbox"])
        daily.configure(self.docs, self.owner, self.inbox, ["晴子"])
        self.put("copy.json", self.data)
        self.put("group.json", dict(self.data, type="group"))
        self.put("other.json", dict(self.data, peer="未授权"))
        self.put("bad.json", dict(self.data, messages=[dict(self.msg, sender="第三人")]))
        self.put("unknown.json", dict(messages=[self.msg]))
        result = self.run_day()
        self.assertEqual((result["added"], result["messages"], result["skipped"]), (1, 1, 4))
        self.assertIn("看雪", daily.chat_lookup(self.docs, self.owner, "晴子")[0])
        self.assertIsNone(daily.chat_lookup(self.docs, "a" * 24, "晴子"))
        self.assertNotIn("晴子", str(result))
        self.assertNotIn("看雪".encode(), daily.file(self.docs, self.owner).read_bytes())
        (self.inbox / "copy.json").unlink()
        self.msg["text"] = "去赏花"
        self.put("one.json", self.data)
        self.assertEqual(result, self.run_day())
        self.assertEqual(self.run_day(1)["updated"], 1)
        self.assertIsNone(daily.chat_lookup(self.docs, self.owner, "看雪"))
        self.assertIn("赏花", daily.chat_lookup(self.docs, self.owner, "晴子")[0])
        (self.inbox / "one.json").unlink()
        self.assertEqual(self.run_day(2)["removed"], 1)
        daily.configure(self.docs, self.owner)
        self.assertIsNone(daily.chat_lookup(self.docs, self.owner, "晴子"))

    def test_day_boundary_and_conflict(self):
        daily.configure(self.docs, self.owner, self.inbox, ["晴子"])
        self.put("a.json", self.data)
        before = daily.run(self.docs, self.pub, self.start - dt.timedelta(seconds=1))
        self.assertNotEqual(before["day"], self.run_day()["day"])
        self.assertEqual(self.run_day()["links"], 1)
        self.put("b.json", dict(self.data, messages=[dict(self.msg, text="另一版")]))
        with self.assertRaises(RuntimeError):
            self.run_day(1)
        self.assertIn("看雪", daily.chat_lookup(self.docs, self.owner, "晴子")[0])

    def test_background_tick(self):
        async def exercise():
            lab = SimpleNamespace(
                stop=asyncio.Event(),
                research=SimpleNamespace(document_dir=self.docs),
                phone=SimpleNamespace(file=self.pub),
                busy=False,
                text_busy=False,
                updating=False,
                sync_busy=False,
                recovering=False,
            )
            job = asyncio.create_task(daily.scheduler(lab))
            try:
                for i in range(100):
                    if hasattr(lab, "nightly"):
                        break
                    await asyncio.sleep(0.05)
                self.assertEqual(lab.nightly["cards"], 2)
            finally:
                lab.stop.set()
                await job

        asyncio.run(exercise())

    def test_no_ambient_trip(self):
        for kind in ("trip_today", "trip_yesterday", "trip_start", "trip_stop", "trip_clear"):
            item = dict(action="phone", kind=kind, query="")
            choice = dict(finish_reason="stop", message=dict(content=json.dumps(item)))
            self.assertEqual(parse(choice, "行程", False, 0), item)
            with self.assertRaises(ValueError):
                parse(choice, "行程", True, 0)
