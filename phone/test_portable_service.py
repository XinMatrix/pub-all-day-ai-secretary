"""S9 wiring tests: maintenance-page password-protected portable snapshots."""

import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path

from portable_service import (
    create_portable, portable_status, remove_portable, restore_portable, verify_latest_portable,
)
from portable_snapshot import PortableSnapshotError

NOW = dt.datetime(2032, 6, 15, 18, 0)
PASSWORD = "synthetic-passphrase"


class PortableServiceTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.archive = self.root / "archive"
        (self.archive / "2026-12-22").mkdir(parents=True)
        (self.archive / "2026-12-22" / "a.s80").write_bytes(b"\x01\x02\x03" * 50)
        (self.archive / "b.txt").write_text("今天的日记：晚饭吃面。", encoding="utf-8")
        self.out = self.root / "Portable"

    def test_create_verifies_and_status_has_no_text(self):
        info = create_portable(self.archive, self.out, PASSWORD, now=NOW)
        self.assertTrue(info["verified"])
        self.assertEqual(info["files"], 2)
        self.assertEqual(info["name"], "portable-20320615-180000.s80x")
        self.assertTrue((self.out / info["name"]).is_file())
        # Plaintext/password do not appear in the container.
        raw = (self.out / info["name"]).read_bytes()
        self.assertNotIn("今天的日记".encode("utf-8"), raw)
        self.assertNotIn(PASSWORD.encode(), raw)
        report = verify_latest_portable(self.out, PASSWORD)
        self.assertTrue(report["ok"], report)
        self.assertEqual(report["name"], info["name"])
        status = portable_status(self.out)
        self.assertEqual(status["count"], 1)
        self.assertEqual(status["latest"], info["name"])
        self.assertNotIn("日记", json.dumps(status, ensure_ascii=False))
        self.assertNotIn(PASSWORD, json.dumps(status, ensure_ascii=False))
        # Wrong password is a verification failure, not an exception.
        self.assertFalse(verify_latest_portable(self.out, "wrong-password")["ok"])
        # A second create at the same second gets a unique name.
        again = create_portable(self.archive, self.out, PASSWORD, now=NOW)
        self.assertEqual(again["name"], "portable-20320615-180000-2.s80x")

    def test_bad_inputs_duplicate_names_and_cleanup(self):
        with self.assertRaises(PortableSnapshotError):
            create_portable(self.root / "missing", self.out, PASSWORD)
        with self.assertRaises(PortableSnapshotError):
            create_portable(self.archive, self.out, "abc")
        empty = self.root / "empty"
        empty.mkdir()
        with self.assertRaises(PortableSnapshotError):
            create_portable(empty, self.out, PASSWORD)
        # Duplicate basenames would lose data in the flat portable format.
        dup = self.root / "dup"
        (dup / "d1").mkdir(parents=True)
        (dup / "d2").mkdir(parents=True)
        (dup / "d1" / "same.txt").write_text("one", encoding="utf-8")
        (dup / "d2" / "same.txt").write_text("two", encoding="utf-8")
        with self.assertRaises(PortableSnapshotError):
            create_portable(dup, self.out, PASSWORD)
        self.assertEqual(portable_status(self.out)["count"], 0)
        # No portable file -> verify fails; disabled status without dir.
        self.assertFalse(verify_latest_portable(self.out, PASSWORD)["ok"])
        self.assertFalse(portable_status(None)["enabled"])
        # Invalid names are refused; unknown names are a failed verification.
        self.assertFalse(verify_latest_portable(self.out, PASSWORD, "../escape")["ok"])

    def test_restore_round_trip_wrong_password_and_no_partial_leftovers(self):
        info = create_portable(self.archive, self.out, PASSWORD, now=NOW)
        # Wrong password restores nothing and leaves no restored directory.
        with self.assertRaises(Exception):
            restore_portable(self.out, "wrong-password")
        self.assertEqual(list(self.out.glob("restored-*")), [])
        result = restore_portable(self.out, PASSWORD, now=NOW)
        self.assertTrue(result["ok"])
        self.assertEqual(result["restored"], 2)
        self.assertEqual(result["bytes"], 150 + len("今天的日记：晚饭吃面。".encode("utf-8")))
        dest = self.out / result["directory"]
        self.assertTrue((dest / "a.s80").is_file())
        self.assertEqual((dest / "b.txt").read_text(encoding="utf-8"), "今天的日记：晚饭吃面。")
        self.assertEqual((dest / "a.s80").read_bytes(), b"\x01\x02\x03" * 50)
        # Restoring again uses a new directory and never overwrites.
        again = restore_portable(self.out, PASSWORD, now=NOW)
        self.assertNotEqual(again["directory"], result["directory"])
        # Explicit non-empty target is refused.
        with self.assertRaises(Exception):
            restore_portable(self.out, PASSWORD, restore_dir=dest)
        # Invalid / unknown names.
        with self.assertRaises(Exception):
            restore_portable(self.out, PASSWORD, name="../x.s80x")
        with self.assertRaises(Exception):
            restore_portable(self.out, PASSWORD, name="portable-nope.s80x")
        with self.assertRaises(Exception):
            restore_portable(self.root / "missing", PASSWORD)

    def test_remove_only_named_portable_file(self):
        info = create_portable(self.archive, self.out, PASSWORD, now=NOW)
        (self.out / "keep.txt").write_text("keep", encoding="utf-8")
        for bad in ("../x.s80x", "other.s80x", "", "portable-../a.s80x"):
            with self.assertRaises(ValueError):
                remove_portable(self.out, bad)
        removed = remove_portable(self.out, info["name"])
        self.assertTrue(removed.endswith(info["name"]))
        self.assertFalse((self.out / info["name"]).exists())
        self.assertTrue((self.out / "keep.txt").is_file())
        self.assertIsNone(remove_portable(self.out, info["name"]))


if __name__ == "__main__":
    unittest.main()
