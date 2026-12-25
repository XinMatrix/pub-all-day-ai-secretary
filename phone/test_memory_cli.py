"""Synthetic tests for the explicit PC-side memory CLI (S6)."""

import datetime as dt
import hashlib
import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

import memory_cli
from memory_store import MemoryStore

NOW = dt.datetime.now().replace(microsecond=0)
OWNER = "owner-a"


def make_store(root):
    return MemoryStore(Path(root) / "memory")


def save(store, text, *, owner=OWNER, source="manual", when=NOW, revision=1):
    item = dict(id=hashlib.md5((text + str(when)).encode()).hexdigest(), revision=revision,
                confirmed=int(when.timestamp() * 1000), source=source, text=text)
    store.save(item, owner)
    return item


def run(argv):
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = memory_cli.main(argv)
    return code, buf.getvalue()


class MemoryCliTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.store = make_store(self.root)
        self.audit = self.root / "audit" / "memory.jsonl"
        self.old = save(self.store, "很旧的语音记忆", source="voice", when=NOW - dt.timedelta(days=40))
        self.fresh = save(self.store, "新的语音记忆", source="voice", when=NOW - dt.timedelta(days=3))
        self.other = save(self.store, "别人的记忆", owner="owner-b", when=NOW - dt.timedelta(days=40))

    def base(self):
        return ["--memory-dir", str(self.root / "memory"), "--owner", OWNER, "--audit", str(self.audit)]

    def test_list_only_owner(self):
        code, out = run(self.base() + ["list"])
        self.assertEqual(code, 0)
        self.assertIn("新的语音记忆", out)
        self.assertNotIn("别人的记忆", out)

    def test_retention_is_dry_run_by_default(self):
        code, out = run(self.base() + ["retention", "--days", "30", "--source", "voice"])
        self.assertEqual(code, 0)
        self.assertIn("将影响 1 条", out)
        self.assertIn("预览", out)
        # Nothing deleted without --apply.
        self.assertEqual(len(self.store.scoped(OWNER, 100)), 2)
        self.assertFalse(self.audit.exists())

    def test_retention_apply_deletes_only_selected_owner_source(self):
        code, out = run(self.base() + ["retention", "--days", "30", "--source", "voice", "--apply"])
        self.assertEqual(code, 0)
        self.assertIn("已遗忘 1 条", out)
        remaining = {i["text"] for i in self.store.scoped(OWNER, 100)}
        self.assertEqual(remaining, {"新的语音记忆"})
        self.assertEqual(len(self.store.scoped("owner-b", 100)), 1)
        self.assertTrue(self.audit.is_file())
        raw = self.audit.read_text(encoding="utf-8")
        self.assertIn('"action": "retention"', raw)
        self.assertNotIn("很旧的语音记忆", raw)

    def test_forget_foreign_refused_and_dry_run(self):
        code, out = run(self.base() + ["forget", self.other["id"], "--apply"])
        self.assertNotEqual(code, 0)
        self.assertEqual(len(self.store.scoped("owner-b", 100)), 1)
        code, out = run(self.base() + ["forget", self.old["id"]])
        self.assertEqual(code, 0)
        self.assertIn("预览", out)
        self.assertEqual(len(self.store.scoped(OWNER, 100)), 2)
        code, out = run(self.base() + ["forget", self.old["id"], "--apply"])
        self.assertEqual(code, 0)
        self.assertEqual(len(self.store.scoped(OWNER, 100)), 1)

    def test_correct_creates_new_revision(self):
        code, out = run(self.base() + ["correct", self.fresh["id"], "更正后的语音记忆"])
        self.assertEqual(code, 0)
        items = self.store.scoped(OWNER, 100)
        corrected = [i for i in items if i["id"] == self.fresh["id"]][0]
        self.assertEqual(corrected["revision"], 2)
        self.assertEqual(corrected["text"], "更正后的语音记忆")

    def test_missing_dir(self):
        code, out = run(["--memory-dir", str(self.root / "nope"), "--owner", OWNER, "list"])
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
