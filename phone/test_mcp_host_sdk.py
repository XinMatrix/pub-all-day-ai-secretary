"""S11 host verification: official MCP SDK stdio client against the read-only server.

Skips when the optional ``mcp`` SDK is not available (not vendored; installed
in a private dependency dir on this machine).  Uses a synthetic dataset only.
"""

import datetime as dt
import json
import os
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

NOW = dt.datetime(2032, 6, 15, 18, 0)
MCP_DEPS = r"F:\Android\Secretary80-Lab\mcpdeps"
HERE = Path(__file__).resolve().parent


def _sdk_available():
    if MCP_DEPS not in sys.path and Path(MCP_DEPS).is_dir():
        sys.path.insert(0, MCP_DEPS)
    try:
        import mcp  # noqa: F401
        from mcp import ClientSession  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


class McpHostSdk(unittest.TestCase):
    def setUp(self):
        if not _sdk_available():
            self.skipTest("optional mcp SDK not available")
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
        self.owner = __import__("research").owner_id(phone)
        self.lab.day.record("晚上吃火锅，去南街那家。", "晚上吃火锅，去南街那家。", False, NOW)
        self.lab.day.record("算了，改吃麻食，去北门的陕西面馆。", "算了，改吃麻食，去北门的陕西面馆。", False, NOW + dt.timedelta(seconds=5))
        self.lab.memory.save(
            dict(id="a" * 32, text="备用钥匙放在玄关抽屉。", confirmed=int(NOW.timestamp() * 1000), source="manual", revision=1),
            self.owner,
        )
        self.dataset = self.root / "private" / "mcp-dataset.json"
        export_dataset(self.lab, self.owner, self.dataset, now=NOW)

    def test_official_sdk_initialize_list_search_read(self):
        env = dict(os.environ)
        env["PYTHONPATH"] = os.pathsep.join([str(HERE), MCP_DEPS, env.get("PYTHONPATH", "")])
        proc = subprocess.run(
            [sys.executable, "-B", "-X", "utf8", str(HERE / "mcp_host_check.py"),
             "--dataset", str(self.dataset), "--owner", self.owner, "--query", "麻食"],
            capture_output=True, text=True, encoding="utf-8", timeout=90, env=env,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout[-500:] + proc.stderr[-500:])
        report = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertTrue(report["ok"], report)
        self.assertTrue(report["initialize"])
        self.assertEqual(report["tools"], ["describe_scope", "read_source", "search_archive"])
        self.assertGreaterEqual(report["search_count"], 1)
        self.assertTrue(report["read_ok"])
        self.assertTrue(report["foreign_refused"])
        self.assertTrue(report["describe_scope_ok"])


if __name__ == "__main__":
    unittest.main()
