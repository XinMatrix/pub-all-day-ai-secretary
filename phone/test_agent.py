import asyncio
import datetime as dt
import hashlib
import secrets
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent import Agent
from knowledge import Knowledge
from obs_drop import Batch
from personal import Library
from test_obs import FakeCloud


class Background(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.library = Library(Path(tmp.name) / "example")
        self.cloud = FakeCloud()
        self.agent = self.restart()

    def restart(self):
        a = Agent(Knowledge(self.library), lambda: self.cloud)
        a.knowledge.stores = a.stores
        return a

    async def test_background_without_ui(self):
        a = self.agent
        a.plan.add("synthetic private note", dt.datetime.now() - dt.timedelta(minutes=3))
        worker = asyncio.create_task(a.run())
        try:
            for _ in range(100):
                if a.healthy:
                    break
                await asyncio.sleep(.05)
            self.assertTrue(a.running and a.healthy)
            info = a.request(dict(op="poll"))
            self.assertTrue(info["notice"])
            self.assertNotIn("synthetic", str(info))
            self.assertEqual(self.cloud.objects, {})
            b = self.restart()
            b.tick()
            self.assertEqual(info["notice"], b.request(dict(op="today"))["notice"])
        finally:
            a.halt.set()
            await asyncio.wait_for(worker, 5)
        self.assertFalse(a.running)

    async def test_login_before_network(self):
        from identity import init
        from bridge import Lab
        from unittest.mock import AsyncMock
        root = self.library.root
        init(root, "192.168.42.10")
        lab = Lab(root, personal=True)
        lab.agent = self.agent
        ready = asyncio.Event()
        with patch("bridge.asyncio.start_server", new=AsyncMock(side_effect=OSError())) as bind:
            task = asyncio.create_task(lab.serve_lan(ready))
            await asyncio.sleep(.1)
            self.assertFalse(task.done())
            self.assertFalse(ready.is_set())
            lab.stop.set()
            await asyncio.wait_for(task, 3)
            bind.assert_awaited_once()

    async def test_journal_is_separate_from_alarm_and_profile(self):
        from day_book import DayBook
        a = self.agent
        owner = self.library.root / "fixture"
        owner.write_bytes(b"test")
        a.day = DayBook(self.library.root,owner)
        now = dt.datetime.now()
        raw = "我答应去还书"
        with patch("day_book.encrypted"):
            r = a.day.record(raw,raw,False,now)
        with patch.object(a.plan, "load", side_effect=AssertionError()):
            page = a.request(dict(op="journal",day=now.date().isoformat()))
            self.assertNotIn("raw",page["entries"][0])
            self.assertEqual(a.request(dict(op="journal",day=page["day"],uid=r.uid))["raw"],raw)
        self.assertEqual(a.request(dict(op="today"))["daily"][0]["title"],"去还书")
        self.assertEqual(a.plan.load()["added"],[])
        req = dict(op="add",text="去还书",at=(now+dt.timedelta(hours=1)).isoformat(timespec="minutes"))
        self.assertFalse(a.request(req)["daily"])
        a.request(req)
        self.assertEqual(len(a.plan.load()["added"]),1)

    async def test_controls(self):
        req = self.agent.request
        at = dt.datetime.now() + dt.timedelta(days=1)
        self.assertTrue(req(dict(op="enable", value=True))["active"])
        task = req(dict(op="add", text="synthetic", at=at.isoformat()))["items"][0]
        self.assertIn("稍后", req(dict(op="later", id=task["id"]))["items"][0]["label"])
        self.assertTrue(req(dict(op="close", id=task["id"]))["items"][0]["done"])
        self.assertFalse(req(dict(op="reopen", id=task["id"]))["items"][0].get("done"))
        with self.assertRaises(ValueError):
            req(dict(op="add", text=" ", at=at.isoformat()))
        with self.assertRaises(ValueError):
            req(dict(op="execute"))

    async def test_unified_view_merges_pc_and_phone_tasks(self):
        req = self.agent.request
        now = dt.datetime.now().replace(microsecond=0)
        at = (now + dt.timedelta(hours=2)).replace(second=0, microsecond=0)
        req(dict(op="enable", value=True))
        req(dict(op="add", text="把发票交给财务", at=at.isoformat(timespec="seconds")))
        phone = [
            dict(id="a" * 32, text="把发票交给财务", due=at.isoformat(timespec="seconds")),
            dict(id="b" * 32, text="给妈妈打电话", due=(now + dt.timedelta(hours=1)).isoformat(timespec="seconds")),
        ]
        result = req(dict(op="unified", phone=phone))
        texts = [t["text"] for t in result["items"]]
        # Same text+due appears once (deduped, PC id kept with phone alias).
        self.assertEqual(texts.count("把发票交给财务"), 1)
        self.assertIn("给妈妈打电话", texts)
        self.assertEqual(result["open"], 2)
        self.assertTrue(any(t["source"] == "phone" for t in result["items"]))
        self.assertTrue(any(t["source"] == "pc" for t in result["items"]))
        # No phone data still returns the PC task.
        plain = req(dict(op="unified", phone=[]))
        self.assertEqual([t["text"] for t in plain["items"]], ["把发票交给财务"])
        # Invalid phone rows are rejected rather than partially merged.
        for bad in ({"id": "x"}, {"id": "x", "text": " "}, {"id": "x", "text": "ok", "extra": 1},
                    {"id": "x", "text": "ok", "due": "not-a-date"}, {"id": "x", "text": "ok", "due": "2032-01-01T00:00:00+08:00"}):
            with self.assertRaises(ValueError):
                req(dict(op="unified", phone=[bad]))
        with self.assertRaises(ValueError):
            req(dict(op="unified", phone="not-a-list"))

    async def test_voice_task_confirmation_changes_and_verified_result(self):
        from planner import SpokenTasks
        session = SpokenTasks()
        owner = "a"*24
        now = dt.datetime.now().replace(microsecond=0, second=0)
        first, second = now + dt.timedelta(hours=1), now + dt.timedelta(hours=3)
        def ask(op, prompt="", **data):
            return session.handle(self.agent, owner, dict(op=op, **data), prompt, lambda:True, now)
        title = "取装订稿"
        create = dict(title=title, at=first.isoformat(timespec="minutes"))
        self.assertIn("确认", ask("add", title, **create))
        self.assertFalse(self.agent.plan.load()["added"])
        self.assertIn("已记到", ask("confirm"))
        self.assertIn("没有等", ask("confirm"))
        self.assertIn("没重复", ask("add", title, **create))
        self.assertEqual(1, len(self.agent.plan.load()["added"]))
        self.assertIn("确认", ask("move", title, title=title, at=second.isoformat(timespec="minutes")))
        self.assertIn("已改到", ask("confirm"))
        self.agent = self.restart()
        plan = self.agent.plan
        self.assertEqual(plan.check(plan.merge([]), first)[0], 0)
        self.assertEqual(plan.check(plan.merge([]), second)[0], 1)
        self.assertEqual(plan.check(plan.merge([]), second)[0], 0)
        self.assertIn(session.when(second), ask("status", title, title=title))
        self.assertIn(session.when(second), ask("status", "取装订搞是几点", title=title))
        self.assertIn("确认", ask("done", "稿子取了，把刚才那条勾上", title=title))
        self.assertIn("标为完成", ask("confirm"))
        self.assertIn("已经标为完成", ask("status", title, title=title))
        from conversation import lazy_pinyin
        if lazy_pinyin:
            self.assertIn("已经标为完成", ask("status", "取装订搞", title="取装订搞"))
            self.assertIn("没找到", ask("move", "取装订搞", title="取装订搞", at=second.isoformat(timespec="minutes")))
        self.assertEqual(self.agent.request(dict(op="unified", phone=[]))["open"], 0)
        self.assertNotIn(title.encode(), plan.path.read_bytes())

    async def test_voice_task_ambiguity_interruption_and_stale_confirmation(self):
        from planner import SpokenTasks
        s = SpokenTasks()
        now = dt.datetime.now().replace(microsecond=0, second=0)
        future = now + dt.timedelta(days=1)
        owner = "b"*24
        def ask(op, **kw):
            return s.handle(self.agent, owner, dict(op=op, **kw), "核对北馆图纸", lambda:True, now)
        plan = self.agent.plan
        plan.add("北馆图纸", future, "other")
        self.assertIn("没找到", ask("status", title="北馆图纸"))
        first = plan.add("北馆图纸", future, owner)
        plan.add("南馆图纸", future, owner)
        self.assertIn("好几条", ask("done", title="图纸"))
        self.assertIn("没听准", ask("done", title="南馆图纸"))
        s.begin(1, 1, "self")
        ask("done", title="北馆图纸")
        self.assertFalse(s.begin(1, 3, "self")["confirm"])
        self.assertIn("没有等", ask("confirm"))
        ask("done", title="北馆图纸")
        plan.change(first, "later", now)
        self.assertIn("已经变了", ask("confirm"))
        self.assertFalse(plan.load()["closed"])
        self.assertIn("确认", ask("add", title="核对", at=future.isoformat(timespec="minutes")))
        changed = future + dt.timedelta(hours=2)
        self.assertIn(s.when(changed), ask("revise", at=changed.isoformat(timespec="minutes")))
        self.assertIn("没改", ask("decline"))
        self.assertEqual(len(plan.load()["added"]), 3)

    async def test_unified_change_close_reopen_later(self):
        req = self.agent.request
        now = dt.datetime.now().replace(microsecond=0)
        at = (now + dt.timedelta(hours=2)).replace(second=0, microsecond=0)
        req(dict(op="enable", value=True))
        req(dict(op="add", text="把发票交给财务", at=at.isoformat(timespec="seconds")))
        unified = req(dict(op="unified", phone=[]))
        item = unified["items"][0]
        self.assertTrue(item["id"].startswith("pc-"))
        self.assertEqual(item["state"], "open")
        # Complete the PC task from the unified view.
        self.assertEqual(req(dict(op="unified-change", id=item["id"], action="close")), {"ok": True, "id": item["id"], "action": "close"})
        after = req(dict(op="unified", phone=[]))
        self.assertEqual(after["items"][0]["state"], "done")
        self.assertEqual(after["open"], 0)
        # Reopen.
        req(dict(op="unified-change", id=item["id"], action="reopen"))
        self.assertEqual(req(dict(op="unified", phone=[]))["items"][0]["state"], "open")
        # Snooze: Planner sets "later" to now+15 minutes (not due+15).
        req(dict(op="unified-change", id=item["id"], action="later"))
        moved = req(dict(op="unified", phone=[]))["items"][0]
        moved_due = dt.datetime.fromisoformat(moved["due"])
        self.assertGreaterEqual(moved_due, now + dt.timedelta(minutes=14))
        self.assertLessEqual(moved_due, now + dt.timedelta(minutes=16))
        # Unknown id / action / bad types are rejected.
        for bad in (dict(op="unified-change", id="pc-nope", action="close"),
                    dict(op="unified-change", id=item["id"], action="explode"),
                    dict(op="unified-change", id=None, action="close"),
                    dict(op="unified-change", id="x" * 100, action="close")):
            with self.assertRaises(ValueError):
                req(bad)

    async def test_encrypted_resume_and_processing(self):
        password = secrets.token_hex(14)
        request = dict(op="receive", password=password)
        ticket = self.agent.request(request)["ticket"]
        self.assertNotIn(password.encode(), self.agent.receiver.path.read_bytes())
        self.assertNotIn(ticket.encode(), self.agent.receiver.path.read_bytes())
        self.assertEqual(self.restart().request(request)["ticket"], ticket)
        with self.assertRaises(ValueError):
            self.agent.request(dict(op="receive", password=secrets.token_hex(14)))
        self.agent.receiver.tick()
        self.assertEqual(self.agent.receiver.status, "waiting")
        batch = Batch(self.cloud, ticket.split()[1])
        batch.unlock(password)
        rows = []
        for i, ext in enumerate(["png", "mp4"]):
            data = secrets.token_bytes(130)
            name = f"{i}-0"
            batch.put(name, batch.encrypted(name, data))
            rows.append(f"{ext} {len(data)} {hashlib.sha256(data).hexdigest()}")
        batch.put("ready", batch.encrypted("ready", "\n".join(rows).encode()))
        restored = self.restart()
        with patch("obs_drop.media_text", return_value="synthetic OCR"):
            restored.receiver.tick()
        self.assertEqual(restored.receiver.status, "done")
        self.assertNotIn("password", restored.receiver.read())
        self.assertNotIn("ticket", restored.receiver.read())
        result = self.restart().knowledge.rows()
        self.assertEqual(sum("synthetic OCR" in row["text"] for row in result), 2)

    async def test_expired_transfer(self):
        self.agent.receiver.begin(secrets.token_hex(20))
        with patch("agent.time.time", return_value=4_000_000_000):
            self.agent.receiver.tick()
        self.assertEqual(self.agent.receiver.status, "expired")
        self.assertNotIn("password", self.agent.receiver.read())
