"""Synthetic test: export paired owner's archive for the read-only MCP server (S11 partial)."""

import datetime as dt
import json
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from archive_mcp_bridge import export_dataset
from day_book import DayBook
from memory_store import MemoryStore
from planner import Planner
import research

NOW = dt.datetime(2032, 6, 15, 18, 0)


class ExportTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        phone = SimpleNamespace(file=self.root / "phone.pub")
        phone.file.write_bytes(b"synthetic")
        self.storage = patch("day_book.encrypted")
        self.storage.start()
        self.addCleanup(self.storage.stop)
        self.lab = SimpleNamespace(
            day=DayBook(self.root, phone.file),
            phone=phone,
            memory=MemoryStore(self.root / "store"),
            agent=None,
        )
        self.owner = research.owner_id(phone)
        self.other = "another-device"
        self.lab.day.record("晚上吃火锅，去南街那家。", "晚上吃火锅，去南街那家。", False, NOW)
        self.lab.day.record("算了，改吃麻食，去北门的陕西面馆。", "算了，改吃麻食，去北门的陕西面馆。", False, NOW + dt.timedelta(seconds=5))
        self.lab.memory.save(
            dict(id="a" * 32, text="备用钥匙放在玄关抽屉。", confirmed=int(NOW.timestamp() * 1000), source="manual", revision=1),
            self.owner,
        )
        self.lab.memory.save(
            dict(id="b" * 32, text="别人的秘密在柜子里。", confirmed=int(NOW.timestamp() * 1000), source="manual", revision=1),
            self.other,
        )
        store = Planner(self.lab.memory.db.parent)
        store.add("把白鹭项目的发票交给财务。", NOW + dt.timedelta(hours=2), self.owner)
        store.add("别人的任务", NOW + dt.timedelta(hours=2), self.other)
        self.lab.agent = SimpleNamespace(plan=store, lock=threading.Lock())

    def test_export_only_current_owner_and_valid_schema(self):
        path = self.root / "private" / "mcp-dataset.json"
        info = export_dataset(self.lab, self.owner, path, now=NOW)
        self.assertEqual(info["owner"], self.owner)
        self.assertGreater(info["records"], 0)
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(data["format"], "secretary-mcp-archive/1")
        self.assertTrue(all(r["owner"] == self.owner for r in data["records"]))
        self.assertTrue(all(s["owner"] == self.owner for s in data["sources"]))
        texts = " ".join(r["text"] for r in data["records"])
        self.assertNotIn("别人的秘密", texts)
        self.assertNotIn("别人的任务", texts)
        self.assertIn("麻食", texts)
        # Server accepts the exported dataset and can search/read it.
        env = dict(**__import__("os").environ)
        env["PYTHONPATH"] = str(Path(__file__).resolve().parent) + ";" + env.get("PYTHONPATH", "")
        proc = subprocess.Popen(
            [sys.executable, "-B", "-X", "utf8", str(Path(__file__).resolve().parent / "mcp_archive.py"),
             "--dataset", str(path), "--owner", self.owner],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", bufsize=1, env=env,
        )
        try:
            def send(obj):
                proc.stdin.write(json.dumps(obj, ensure_ascii=False) + "\n")
                proc.stdin.flush()

            def recv():
                return json.loads(proc.stdout.readline())

            send({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}})
            init = recv()
            self.assertEqual(init["id"], 1)
            send({"jsonrpc": "2.0", "method": "notifications/initialized"})
            send({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "search_archive", "arguments": {"query": "麻食"}}})
            found = recv()
            payload = json.loads(found["result"]["content"][0]["text"])
            self.assertGreaterEqual(payload["count"], 1)
            rid = payload["hits"][0]["id"]
            send({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "read_source", "arguments": {"id": rid}}})
            read = recv()
            body = json.loads(read["result"]["content"][0]["text"])
            self.assertEqual(body["id"], rid)
            # A record belonging to the other owner is not in the dataset.
            send({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "read_source", "arguments": {"id": "memory-" + "b" * 32}}})
            denied = recv()
            self.assertTrue(denied["result"].get("isError"))
        finally:
            proc.stdin.close()
            proc.wait(timeout=10)
            if proc.poll() is None:
                proc.kill()
            proc.stdout.close()
            proc.stderr.close()

    def test_export_is_repeatable_and_truncates_long_text(self):
        # A long voice transcript: DayBook rows are capped at 8192 bytes, so use
        # 5000 ASCII characters (5000 bytes) to exceed the 4000-char export cap.
        long_text = "x" * 5000
        self.lab.day.record(long_text, "长记录", False, NOW + dt.timedelta(seconds=20))
        path = self.root / "private" / "mcp-dataset.json"
        first = export_dataset(self.lab, self.owner, path, now=NOW)
        self.assertEqual(first["truncated"], 1)
        data = json.loads(path.read_text(encoding="utf-8"))
        long_rec = [r for r in data["records"] if r["text"].startswith("x")][0]
        self.assertEqual(len(long_rec["text"]), 4000)
        second = export_dataset(self.lab, self.owner, path, now=NOW)
        self.assertEqual(first["records"], second["records"])


if __name__ == "__main__":
    unittest.main()
