"""S11/S15 wiring tests: one-click read-only MCP dataset export from maintenance."""

import datetime as dt
import ipaddress
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from aiohttp import web

from bridge import Lab
from day_book import DayBook
from identity import init
from memory_store import MemoryStore


class McpExportEndpoint(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        init(self.root, "192.168.10.20")
        self.storage = patch("day_book.encrypted")
        self.storage.start()
        self.addCleanup(self.storage.stop)
        self.lab = Lab(self.root, personal=True, memory=MemoryStore(self.root / "memory"))
        self.lab.network = ipaddress.ip_network("127.0.0.0/8")
        self.archive_dir = self.root / "archive"
        self.archive_dir.mkdir()
        self.lab.day = DayBook(self.archive_dir, self.lab.phone.file)
        self.lab.archive = SimpleNamespace(path=self.archive_dir)
        self.lab.phone.file.write_bytes(b"synthetic-phone-key")
        self.lab.day.record("晚上吃火锅，去南街那家。", "晚上吃火锅，去南街那家。", False, dt.datetime.now())
        self.lab.mcp_export_dir = self.root / "McpExport"
        self.lab.busy = False

    def request(self, headers=None, host="127.0.0.1:18445"):
        return SimpleNamespace(remote="127.0.0.1", path="/mcp-export", method="POST",
                               headers=headers if headers is not None else {"X-Mcp-Export": "yes"}, host=host)

    async def test_export_requires_loopback_and_header(self):
        with self.assertRaises(web.HTTPForbidden):
            await self.lab.monitor(self.request(host="not-loopback.invalid"))
        for headers in ({}, {"X-Mcp-Export": "no"}):
            with self.assertRaises((web.HTTPNotFound, web.HTTPForbidden)):
                await self.lab.monitor(self.request(headers=headers))

    async def test_export_when_disabled_or_busy_conflicts(self):
        self.lab.mcp_export_dir = None
        with self.assertRaises(web.HTTPConflict):
            await self.lab.monitor(self.request())
        self.lab.mcp_export_dir = self.root / "McpExport"
        self.lab.busy = True
        with self.assertRaises(web.HTTPConflict):
            await self.lab.monitor(self.request())
        self.lab.busy = False

    async def test_export_writes_dataset_and_reports_counts(self):
        reply = await self.lab.monitor(self.request())
        self.assertEqual(reply.status, 200)
        info = json.loads(reply.text)
        self.assertGreaterEqual(info["records"], 1)
        self.assertEqual(info["records"], info["sources"])
        self.assertEqual(info["truncated"], 0)
        target = self.lab.mcp_export_dir / "dataset.json"
        self.assertTrue(target.is_file())
        data = json.loads(target.read_text(encoding="utf-8"))
        self.assertEqual(data["format"], "secretary-mcp-archive/1")
        self.assertTrue(any("火锅" in r["text"] for r in data["records"]))
        self.assertTrue(any("MCP" in e for e in self.lab.events))
        # /state reports counts, not text.
        state = json.loads((await self.lab.monitor(
            SimpleNamespace(remote="127.0.0.1", path="/state", method="GET", headers={}, host="127.0.0.1:18445")
        )).text)
        summary = state["maintenance"]["mcp_export"]
        self.assertTrue(summary["enabled"])
        self.assertTrue(summary["exists"])
        self.assertEqual(summary["records"], info["records"])
        self.assertNotIn("火锅", json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()
