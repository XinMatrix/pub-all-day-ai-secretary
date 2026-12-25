"""Synthetic tests for password-protected portable snapshot (S9 step 3)."""

import datetime as dt
import tempfile
import unittest
from pathlib import Path

from portable_snapshot import (
    PortableSnapshotError,
    create,
    drill,
    load,
    restore,
    verify,
)

NOW = dt.datetime(2032, 6, 15, 18, 0)
PASSWORD = "synthetic-passphrase"


class PortableSnapshotTest(unittest.TestCase):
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

    def test_create_encrypts_and_verifies_with_password(self):
        out = self.root / "portable.s80x"
        info = create(self.files, out, PASSWORD, version="v1", now=NOW)
        self.assertEqual(info["files"], len(self.files))
        self.assertEqual(info["bytes"], sum(p.stat().st_size for p in self.files))
        self.assertGreater(info["container_bytes"], info["bytes"])
        raw = out.read_bytes()
        self.assertTrue(raw.startswith(b"SECRETARY-PORTABLE/1\n"))
        # Plaintext must not appear in the container.
        for p in self.files:
            self.assertNotIn(p.read_bytes()[:24], raw)
        # Password itself must not appear in the container.
        self.assertNotIn(PASSWORD.encode(), raw)
        ok, problems = verify(out, PASSWORD)
        self.assertTrue(ok, problems)
        manifest = load(out, PASSWORD)
        self.assertEqual(manifest["version"], "v1")
        self.assertEqual(manifest["created"], NOW.isoformat(timespec="seconds"))
        self.assertEqual({f["name"] for f in manifest["files"]}, {p.name for p in self.files})

    def test_wrong_password_and_tamper_are_refused(self):
        out = self.root / "portable.s80x"
        create(self.files, out, PASSWORD)
        ok, problems = verify(out, "wrong-password")
        self.assertFalse(ok)
        self.assertTrue(problems)
        with self.assertRaises(PortableSnapshotError):
            load(out, "wrong-password")
        # Tamper the ciphertext.
        data = bytearray(out.read_bytes())
        data[-1] ^= 0xFF
        bad = self.root / "bad.s80x"
        bad.write_bytes(bytes(data))
        self.assertFalse(verify(bad, PASSWORD)[0])
        # Tamper the header (KDF parameters) -> rejected.
        header_bad = bytearray(out.read_bytes())
        text = header_bad.decode("latin-1")
        text = text.replace('"n": 16384', '"n": 32768', 1)
        header_bad = text.encode("latin-1")
        bad2 = self.root / "bad2.s80x"
        bad2.write_bytes(bytes(header_bad))
        self.assertFalse(verify(bad2, PASSWORD)[0])
        # A random/plain file is not a portable snapshot.
        plain = self.root / "plain.txt"
        plain.write_text("hello", encoding="utf-8")
        self.assertFalse(verify(plain, PASSWORD)[0])

    def test_restore_and_nonempty_refusal(self):
        out = self.root / "portable.s80x"
        create(self.files, out, PASSWORD)
        dest = restore(out, PASSWORD, self.root / "restored")
        for p in self.files:
            self.assertEqual((dest / p.name).read_bytes(), p.read_bytes())
        with self.assertRaises(PortableSnapshotError):
            restore(out, PASSWORD, dest)
        # Wrong password refuses restore and creates nothing.
        empty = self.root / "should_not_exist"
        with self.assertRaises(PortableSnapshotError):
            restore(out, "nope", empty)
        self.assertFalse(empty.exists())

    def test_existing_output_and_bad_inputs(self):
        out = self.root / "portable.s80x"
        create(self.files, out, PASSWORD)
        with self.assertRaises(PortableSnapshotError):
            create(self.files, out, PASSWORD)
        with self.assertRaises(PortableSnapshotError):
            create([self.root / "missing.txt"], self.root / "x.s80x", PASSWORD)
        with self.assertRaises(PortableSnapshotError):
            create(self.files, self.root / "y.s80x", "abc")
        with self.assertRaises(PortableSnapshotError):
            create(self.files, self.root / "z.s80x", "")
        # Duplicate basenames are rejected.
        a = self.root / "d1"
        b = self.root / "d2"
        a.mkdir()
        b.mkdir()
        (a / "same.txt").write_text("one", encoding="utf-8")
        (b / "same.txt").write_text("two", encoding="utf-8")
        with self.assertRaises(PortableSnapshotError):
            create([a / "same.txt", b / "same.txt"], self.root / "dup.s80x", PASSWORD)

    def test_drill_all_steps(self):
        report = drill(self.files, self.root / "work", password=PASSWORD, now=NOW)
        self.assertTrue(report["ok"], report)
        names = [n for n, _, _ in report["steps"]]
        for expected in ("create", "verify", "wrong_password_refused", "tamper_detected",
                         "restore_refuses_damaged", "restore_matches_source", "refuse_nonempty_target",
                         "plaintext_not_present"):
            self.assertIn(expected, names)
        self.assertTrue(report["portable"] and report["encrypted"])


if __name__ == "__main__":
    unittest.main()
