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
