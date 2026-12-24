import json
import os
import secrets
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cryptography.exceptions import InvalidTag

from desktop import Meter, lookup, remember
from desktop_media import examples, map_link, selected_files
from desktop_vault import LocalBucket, backup, export_originals, restore
from memory_store import MemoryStore


@unittest.skipUnless(os.name == "nt", "Windows account protection")
class DesktopTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.password = secrets.token_urlsafe(24)
        self.bucket = LocalBucket(self.root / "objects")
        self.records = examples()
        self.name = "local document.txt"
        self.data = secrets.token_hex(27).encode()
        self.dest = self.root / "replacement"

    def save(self):
        backup(self.bucket, self.password, [(self.name, self.data)],
               self.records, lambda name, raw: raw.decode())

    def test_move_restore_search_export(self):
        self.save()
        for path in self.bucket.folder.iterdir():
            for value in (self.data, self.name.encode(), self.password.encode(),
                          self.records[-1]["text"].encode()):
                self.assertNotIn(value, path.read_bytes())
        moved = self.root / "independent"
        shutil.copytree(self.bucket.folder, moved)
        index = restore(LocalBucket(moved), self.password, self.dest)
        store = MemoryStore(self.dest)
        self.assertEqual(lookup([store], [self.data.decode()])[0]["id"], index["files"][0]["id"])
        self.assertEqual(lookup([store], ["活动清单"]), [self.records[-1]])
        self.assertEqual(lookup([store], ["位置"])[0]["snapshot"], self.records[0]["snapshot"])
        directory = export_originals(self.dest, self.root)
        self.assertEqual((directory / "01.txt").read_bytes(), self.data)
        with self.assertRaises(FileExistsError):
            restore(self.bucket, self.password, self.dest)

    def test_wrong_password(self):
        self.save()
        with self.assertRaises(InvalidTag):
            restore(self.bucket, secrets.token_urlsafe(32), self.dest)
        self.assertFalse(self.dest.exists())

    def test_tamper_does_not_publish(self):
        self.save()
        for path in self.bucket.folder.iterdir():
            original = path.read_bytes()
            path.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
            with self.assertRaises(InvalidTag):
                restore(self.bucket, self.password, self.dest)
            self.assertFalse(self.dest.exists())
            path.write_bytes(original)

    def test_no_commit_on_analysis_error(self):
        with self.assertRaises(ValueError):
            backup(self.bucket, self.password, [(self.name, self.data)], [], lambda *_: "")
        self.assertFalse((self.bucket.folder / "index.80").exists())

    def test_no_silent_duplicates_or_empty_queries(self):
        store = MemoryStore(self.root / "notes")
        self.assertEqual(remember(store, "资料检索"), "SAVED")
        self.assertEqual(lookup([store], ["  "]), [])
        self.assertEqual(len(lookup([store, store], ["资料", "检索"])), 1)

    def test_restricted_selection(self):
        p = self.root / "sample.txt"
        p.write_bytes(self.data)
        self.assertEqual(selected_files([p]), [(p.name, self.data)])
        with self.assertRaises(ValueError):
            selected_files([p, p])
        with self.assertRaises(ValueError):
            selected_files([self.root / "unknown.exe"])

    def test_location(self):
        gps = self.records[0]
        url = map_link(gps)
        self.assertIn("position=116.4074,39.9042", url)
        self.assertIn("coordinate=wgs84", url)
        gps["snapshot"]["data"]["source"] = "network"
        with self.assertRaises(ValueError):
            map_link(gps)

    def test_meter(self):
        meter = Meter(self.root)
        with patch.dict(os.environ, SECRETARY_RATES="1,2,3"):
            meter("flash", (10, 20, 50))
            meter("flash", None)
        rows = list(map(json.loads, meter.path.read_text().splitlines()))
        self.assertAlmostEqual(rows[0]["estimate"], 0.0002)
        self.assertIsNone(rows[1]["estimate"])


if __name__ == "__main__":
    unittest.main()
