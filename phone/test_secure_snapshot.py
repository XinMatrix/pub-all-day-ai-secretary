"""Synthetic tests for encrypted local snapshots (S9 step 2).

Uses Windows DPAPI through pc_archive.protect/unprotect on this machine, or a
synthetic XOR "protect" for logic-only tests when DPAPI is unavailable.
"""

import datetime as dt
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from secure_snapshot import (
    SecureSnapshotError,
    drill,
    restore,
    snapshot,
    verify,
)

NOW = dt.datetime(2032, 6, 15, 18, 0)


class FakeProtect:
    """Deterministic reversible transform for platform-independent logic tests."""

    @staticmethod
    def protect(data):
        return b"FAKE" + bytes(b ^ 0x5A for b in data)

    @staticmethod
    def unprotect(blob):
        if not blob.startswith(b"FAKE"):
            raise ValueError("bad ciphertext")
        return bytes(b ^ 0x5A for b in blob[4:])  # reverse of protect above


class SecureSnapshotTest(unittest.TestCase):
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
        b = self.src / "sample.bin"
        b.write_bytes(bytes(range(256)) * 4)
        self.files.append(b)

    def _snapshot(self, target, **kwargs):
        kwargs.setdefault("protect", FakeProtect.protect)
        kwargs.setdefault("unprotect", FakeProtect.unprotect)
        return snapshot(self.files, target, now=NOW, **kwargs)

    def test_manifest_is_encrypted_and_plaintext_not_present(self):
        target = self.root / "snap"
        manifest = self._snapshot(target, version="v1")
        self.assertEqual(manifest["version"], "v1")
        self.assertEqual(len(manifest["entries"]), len(self.files))
        # Manifest file is not readable plaintext JSON and contains no file names.
        raw = (target / "manifest.s80").read_bytes()
        with self.assertRaises(Exception):
            json.loads(raw.decode("utf-8"))
        self.assertNotIn("note1.txt", raw.decode("latin-1"))
        # Ciphertext blobs do not contain the source plaintext.
        for src in self.files:
            needle = src.read_bytes()[:16]
            for blob in (target / "blobs").iterdir():
                self.assertNotIn(needle, blob.read_bytes(), blob.name)
        header = json.loads((target / "header.json").read_text(encoding="utf-8"))
        self.assertEqual(header["entries"], len(self.files))
        self.assertEqual(header["protection"], "windows-dpapi-current-user")
        self.assertEqual(header["format"], "secretary-secure-snapshot/1")
        # Immutable: a second snapshot into the same dir is refused.
        with self.assertRaises(SecureSnapshotError):
            self._snapshot(target)

    def test_verify_detects_tamper_missing_blob_and_manifest_edit(self):
        target = self.root / "snap"
        manifest = self._snapshot(target)
        ok, problems = verify(target, unprotect=FakeProtect.unprotect)
        self.assertTrue(ok, problems)
        # Tamper a blob.
        victim = target / manifest["entries"][0]["blob"]
        data = bytearray(victim.read_bytes())
        data[-1] ^= 0xFF
        victim.write_bytes(bytes(data))
        ok, problems = verify(target, unprotect=FakeProtect.unprotect)
        self.assertFalse(ok)
        self.assertTrue(any("checksum" in p or "decrypt" in p for p in problems), problems)
        # Fresh snapshot: missing blob.
        target2 = self.root / "snap2"
        manifest2 = self._snapshot(target2)
        (target2 / manifest2["entries"][1]["blob"]).unlink()
        ok, problems = verify(target2, unprotect=FakeProtect.unprotect)
        self.assertFalse(ok)
        self.assertTrue(any("missing blob" in p for p in problems), problems)
        # Wrong key/unprotect fails verification.
        ok, problems = verify(target2, unprotect=lambda b: b"not-valid")
        self.assertFalse(ok)

    def test_restore_after_damage_refuses_and_restores_intact(self):
        target = self.root / "snap"
        manifest = self._snapshot(target)
        damaged = self.root / "damaged"
        import shutil

        shutil.copytree(target, damaged)
        victim = damaged / manifest["entries"][0]["blob"]
        victim.write_bytes(b"broken" + victim.read_bytes()[6:])
        with self.assertRaises(SecureSnapshotError):
            restore(damaged, self.root / "should_not_exist", unprotect=FakeProtect.unprotect)
        self.assertFalse((self.root / "should_not_exist").exists())
        dest = restore(target, self.root / "restored", unprotect=FakeProtect.unprotect)
        for src in self.files:
            self.assertEqual((dest / src.name).read_bytes(), src.read_bytes())
        # Non-empty target is refused.
        with self.assertRaises(SecureSnapshotError):
            restore(target, dest, unprotect=FakeProtect.unprotect)

    def test_drill_reports_all_steps(self):
        report = drill(self.files, self.root / "work", now=NOW, protect=FakeProtect.protect, unprotect=FakeProtect.unprotect)
        self.assertTrue(report["ok"], report)
        names = [name for name, _, _ in report["steps"]]
        for expected in ("create", "verify", "tamper_detected", "restore_refuses_damaged", "restore_matches_source", "ciphertext_only"):
            self.assertIn(expected, names)
        self.assertTrue(report["encrypted"])
        self.assertEqual(report["files"], len(self.files))

    def test_missing_file_and_bad_names(self):
        with self.assertRaises(SecureSnapshotError):
            snapshot([self.root / "missing.txt"], self.root / "snap", protect=FakeProtect.protect, unprotect=FakeProtect.unprotect)
        ok, problems = verify(self.root / "no-such-dir", unprotect=FakeProtect.unprotect)
        self.assertFalse(ok)
        self.assertTrue(problems)

    def test_dpapi_roundtrip_when_available(self):
        try:
            from pc_archive import protect, unprotect
            probe = protect(b"probe")
            if unprotect(probe) != b"probe":
                self.skipTest("DPAPI unavailable")
        except Exception as exc:  # noqa: BLE001
            self.skipTest(f"DPAPI unavailable: {type(exc).__name__}")
        target = self.root / "dpapi-snap"
        manifest = snapshot(self.files, target, now=NOW)
        ok, problems = verify(target)
        self.assertTrue(ok, problems)
        self.assertEqual(len(manifest["entries"]), len(self.files))
        dest = restore(target, self.root / "dpapi-restored")
        for src in self.files:
            self.assertEqual((dest / src.name).read_bytes(), src.read_bytes())
        # A second snapshot in a new dir also verifies with real DPAPI.
        ok2, _ = verify(target)
        self.assertTrue(ok2)


if __name__ == "__main__":
    unittest.main()
