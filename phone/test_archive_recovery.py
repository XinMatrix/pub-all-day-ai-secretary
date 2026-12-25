"""Synthetic backup/restore drill tests (S9 foundation). No real data or cloud."""

import datetime as dt
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from archive_recovery import RecoveryError, drill, load_manifest, restore, snapshot, verify

NOW = dt.datetime(2032, 6, 15, 18, 0)


class RecoveryTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.src = self.root / "source"
        self.src.mkdir()
        self.files = []
        for i, text in enumerate(["今天的日记：晚餐吃麻食。", "记忆：备用钥匙在玄关抽屉。", "提醒：把发票交给财务。"], 1):
            p = self.src / f"note{i}.txt"
            p.write_text(text, encoding="utf-8")
            self.files.append(p)
        # A binary file too.
        b = self.src / "sample.bin"
        b.write_bytes(bytes(range(256)) * 4)
        self.files.append(b)

    def test_snapshot_manifest_and_verify(self):
        target = self.root / "snap"
        manifest = snapshot(self.files, target, version="v1", now=NOW)
        self.assertEqual(manifest["version"], "v1")
        self.assertEqual(len(manifest["entries"]), len(self.files))
        self.assertEqual(manifest["created"], NOW.isoformat(timespec="seconds"))
        for entry in manifest["entries"]:
            src = self.src / entry["name"]
            self.assertEqual(entry["size"], src.stat().st_size)
            self.assertEqual(entry["sha256"], hashlib.sha256(src.read_bytes()).hexdigest())
            self.assertTrue((target / entry["blob"]).is_file())
        ok, problems = verify(target)
        self.assertTrue(ok, problems)
        self.assertEqual(load_manifest(target)["version"], "v1")
        # Snapshot is immutable: a second snapshot into the same dir is refused.
        with self.assertRaises(RecoveryError):
            snapshot(self.files, target)

    def test_verify_detects_corruption_and_missing_blob(self):
        target = self.root / "snap"
        manifest = snapshot(self.files, target, now=NOW)
        ok, _ = verify(target)
        self.assertTrue(ok)
        victim = target / manifest["entries"][0]["blob"]
        data = bytearray(victim.read_bytes())
        data[0] ^= 0xFF
        victim.write_bytes(bytes(data))
        ok, problems = verify(target)
        self.assertFalse(ok)
        self.assertTrue(any("checksum mismatch" in p for p in problems))
        target2 = self.root / "snap2"
        manifest2 = snapshot(self.files, target2, now=NOW)
        (target2 / manifest2["entries"][1]["blob"]).unlink()
        ok, problems = verify(target2)
        self.assertFalse(ok)
        self.assertTrue(any("missing blob" in p for p in problems))

    def test_restore_after_damage_refuses_and_restores_intact(self):
        target = self.root / "snap"
        snapshot(self.files, target, now=NOW)
        dest = self.root / "restored"
        restore(target, dest)
        for src in self.files:
            self.assertEqual((dest / src.name).read_bytes(), src.read_bytes())
        # A non-empty destination is never overwritten.
        with self.assertRaises(RecoveryError):
            restore(target, dest)
        # A damaged snapshot is refused for restore.
        manifest = load_manifest(target)
        blob = target / manifest["entries"][0]["blob"]
        blob.write_bytes(b"broken")
        with self.assertRaises(RecoveryError):
            restore(target, self.root / "restored2")

    def test_manifest_tamper_and_invalid_names(self):
        target = self.root / "snap"
        snapshot(self.files, target, now=NOW)
        manifest_path = target / "manifest.json"
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        data["entries"][0]["name"] = "../escape.txt"
        manifest_path.write_text(json.dumps(data), encoding="utf-8")
        ok, problems = verify(target)
        self.assertFalse(ok)
        self.assertTrue(any("invalid" in p for p in problems))
        with self.assertRaises(RecoveryError):
            restore(target, self.root / "out")
        manifest_path.write_text("{not json", encoding="utf-8")
        ok, problems = verify(target)
        self.assertFalse(ok)
        self.assertTrue(problems)

    def test_full_drill_reports_every_step(self):
        work = self.root / "drill"
        report = drill(self.files, work, now=NOW)
        self.assertTrue(report["ok"], report["steps"])
        names = [name for name, _, _ in report["steps"]]
        self.assertEqual(
            names,
            [
                "create",
                "verify",
                "corrupt_detected",
                "restore_refuses_damaged",
                "restore_matches_source",
                "refuse_nonempty_target",
            ],
        )
        self.assertEqual(report["files"], len(self.files))
        self.assertEqual(report["bytes"], report["restored_bytes"])
        self.assertTrue(all(ok for _, ok, _ in report["steps"]))
        # Re-running the drill in a fresh work dir is repeatable.
        report2 = drill(self.files, self.root / "drill2", now=NOW)
        self.assertTrue(report2["ok"])

    def test_empty_source_set_and_missing_source(self):
        target = self.root / "empty"
        manifest = snapshot([], target, now=NOW)
        self.assertEqual(manifest["entries"], [])
        ok, problems = verify(target)
        self.assertTrue(ok)
        with self.assertRaises(RecoveryError):
            snapshot([self.root / "no-such-file"], self.root / "bad")


if __name__ == "__main__":
    unittest.main()
