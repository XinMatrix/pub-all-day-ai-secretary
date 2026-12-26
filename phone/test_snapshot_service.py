"""S9 wiring tests: local encrypted snapshot creation + status (synthetic files only)."""

import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path

from secure_snapshot import SecureSnapshotError, verify
from snapshot_service import archive_files, create_snapshot, rotate_snapshots, snapshot_status, verify_snapshot

NOW = dt.datetime(2032, 6, 15, 18, 0)


class SnapshotServiceTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.archive = self.root / "archive"
        (self.archive / "Daily" / "owner").mkdir(parents=True)
        (self.archive / "Daily" / "owner" / "2032_06_15.txt").write_text("今天的日记。", encoding="utf-8")
        (self.archive / "clips").mkdir()
        (self.archive / "clips" / "a.s80").write_bytes(b"\x01\x02\x03" * 100)
        self.snapshots = self.root / "snapshots"

    def test_create_snapshot_encrypts_archive_files(self):
        info = create_snapshot(self.archive, self.snapshots, now=NOW)
        self.assertEqual(info["files"], 2)
        self.assertGreater(info["bytes"], 0)
        self.assertEqual(info["name"], "snap-20320615-180000")
        target = self.snapshots / info["name"]
        self.assertTrue((target / "header.json").is_file())
        self.assertTrue((target / "manifest.s80").is_file())
        ok, problems = verify(target)
        self.assertTrue(ok, problems)
        # Plaintext of the source files must not appear in the snapshot.
        blob = (target / "manifest.s80").read_bytes()
        self.assertNotIn("今天的日记".encode("utf-8"), blob)
        # A second snapshot at the same time gets a unique name.
        again = create_snapshot(self.archive, self.snapshots, now=NOW)
        self.assertEqual(again["name"], "snap-20320615-180000-2")

    def test_status_lists_snapshots_without_text(self):
        empty = snapshot_status(self.snapshots)
        self.assertEqual(empty["count"], 0)
        create_snapshot(self.archive, self.snapshots, now=NOW)
        status = snapshot_status(self.snapshots)
        self.assertTrue(status["enabled"])
        self.assertEqual(status["count"], 1)
        self.assertEqual(status["items"][0]["files"], 2)
        self.assertNotIn("今天的日记", json.dumps(status, ensure_ascii=False))
        # A random directory without a header is ignored.
        (self.snapshots / "not-a-snapshot").mkdir()
        self.assertEqual(snapshot_status(self.snapshots)["count"], 1)

    def test_missing_or_empty_archive_is_rejected(self):
        with self.assertRaises(SecureSnapshotError):
            create_snapshot(self.root / "no-such-dir", self.snapshots, now=NOW)
        empty = self.root / "empty"
        empty.mkdir()
        with self.assertRaises(SecureSnapshotError):
            create_snapshot(empty, self.snapshots, now=NOW)
        self.assertEqual(archive_files(empty), [])
        # Disabled status when no directory configured.
        self.assertFalse(snapshot_status(None)["enabled"])
        self.assertEqual(snapshot_status(self.root / "missing")["count"], 0)


class SnapshotRotateTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.archive = self.root / "archive"
        self.archive.mkdir()
        (self.archive / "a.txt").write_text("轮转前的日记。", encoding="utf-8")
        self.snapshots = self.root / "snapshots"

    def test_rotate_keeps_newest_and_removes_older_valid_snapshots(self):
        names = []
        for i in range(5):
            info = create_snapshot(self.archive, self.snapshots, now=NOW + dt.timedelta(minutes=i))
            names.append(info["name"])
        (self.snapshots / "not-a-snapshot").mkdir()
        (self.snapshots / "stray.txt").write_text("keep me", encoding="utf-8")
        report = rotate_snapshots(self.snapshots, keep=3)
        self.assertTrue(report["ok"])
        self.assertEqual(report["removed"], names[:2])
        self.assertEqual(report["kept"], 3)
        self.assertEqual(report["count"], 5)
        self.assertFalse((self.snapshots / names[0]).exists())
        self.assertFalse((self.snapshots / names[1]).exists())
        for name in names[2:]:
            self.assertTrue((self.snapshots / name).is_dir())
        # Unrelated files/dirs are untouched.
        self.assertTrue((self.snapshots / "not-a-snapshot").is_dir())
        self.assertTrue((self.snapshots / "stray.txt").is_file())
        # Still verifies and no record text in the report.
        self.assertTrue(verify_snapshot(self.snapshots)["ok"])
        self.assertNotIn("轮转前的日记", json.dumps(report, ensure_ascii=False))

    def test_rotate_noop_and_validation(self):
        create_snapshot(self.archive, self.snapshots, now=NOW)
        self.assertEqual(rotate_snapshots(self.snapshots, keep=3)["removed"], [])
        self.assertEqual(rotate_snapshots(self.snapshots, keep=1)["kept"], 1)
        self.assertFalse(rotate_snapshots(self.root / "missing", keep=3)["ok"])
        self.assertFalse(rotate_snapshots(None, keep=3)["ok"])
        for bad in (0, 51, "3", True):
            with self.assertRaises(ValueError):
                rotate_snapshots(self.snapshots, keep=bad)


class SnapshotVerifyTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.archive = self.root / "archive"
        self.archive.mkdir()
        (self.archive / "a.txt").write_text("加密前的日记正文。", encoding="utf-8")
        self.snapshots = self.root / "snapshots"

    def test_verify_latest_snapshot(self):
        info = create_snapshot(self.archive, self.snapshots, now=NOW)
        report = verify_snapshot(self.snapshots)
        self.assertTrue(report["ok"], report)
        self.assertEqual(report["name"], info["name"])
        self.assertEqual(report["files"], 1)
        self.assertEqual(report["bytes"], info["bytes"])
        # No record text in the report.
        self.assertNotIn("加密前的日记", json.dumps(report, ensure_ascii=False))

    def test_verify_detects_tamper_and_missing(self):
        info = create_snapshot(self.archive, self.snapshots, now=NOW)
        target = self.snapshots / info["name"]
        victim = next((target / "blobs").iterdir())
        data = bytearray(victim.read_bytes())
        data[-1] ^= 0xFF
        victim.write_bytes(bytes(data))
        report = verify_snapshot(self.snapshots)
        self.assertFalse(report["ok"])
        self.assertTrue(report["problems"])
        # Unknown name / invalid name / no snapshots.
        self.assertFalse(verify_snapshot(self.snapshots, "no-such-snapshot")["ok"])
        self.assertFalse(verify_snapshot(self.snapshots, "../escape")["ok"])
        empty = self.root / "empty"
        empty.mkdir()
        self.assertFalse(verify_snapshot(empty)["ok"])
        self.assertFalse(verify_snapshot(self.root / "missing")["ok"])
        self.assertFalse(verify_snapshot(None)["ok"])


if __name__ == "__main__":
    unittest.main()
