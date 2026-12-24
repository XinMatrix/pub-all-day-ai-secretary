import datetime as dt
import json
import os
from pathlib import Path
import tempfile
import unittest

from desktop import remember
from memory_store import MemoryStore
from personal import Library, describe, seed

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "secretary-demo.json"


@unittest.skipUnless(os.name == "nt", "Windows profile")
class LibraryTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.lib = Library(self.root)
        self.lib.import_file(EXAMPLE, dt.date(2026, 6, 1))

    def test_alternate_alias_and_cross_source(self):
        store = MemoryStore(self.root/"notes")
        remember(store, "周末印刷测试")
        items = self.lib.search(["印刷"], [store, store])
        self.assertEqual(len(items), 3)
        self.assertTrue(any("报价" in describe(i) for i in items))
        self.assertEqual(self.lib.search([" "]), [])
        self.assertEqual(self.lib.search(["工作台"])[0]["project"], "light")

    def test_encrypted_and_restart(self):
        self.assertNotIn("海风".encode(), self.lib.path.read_bytes())
        seed(self.root)
        rows = Library(self.root).load()["records"]
        self.assertTrue(rows[0]["at"].startswith("2026-05-30"))
        self.assertEqual({row["kind"] for row in rows},
                         {"photo","video","voice","document","wechat","calendar","location","task"})

    def test_invalid_import_is_atomic(self):
        data = self.lib.load()
        original = self.lib.path.read_bytes()
        data["records"][0]["person"] = "missing"
        path = self.root / "invalid.json"
        path.write_text(json.dumps(data))
        with self.assertRaises(ValueError):
            self.lib.import_file(path)
        self.assertEqual(original, self.lib.path.read_bytes())
