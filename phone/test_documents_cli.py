"""S10 tests: one-file converter dispatches by extension into owner documents."""

import datetime as dt
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from document_source import answer_documents, load_documents
from documents_cli import convert_file
from test_xlsx_ingest import make_xlsx

NOW = dt.datetime(2032, 6, 15, 18, 0)


class DocumentsCliTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.docs = self.root / "documents"

    def test_txt_and_json_pages_are_converted(self):
        txt = self.root / "notes.txt"
        txt.write_text("第一页：会议改到周四。\f第二页：预算上限三万元。", encoding="utf-8")
        info = convert_file(txt, "owner-a", self.docs, title="便签", now=NOW)
        self.assertTrue(info["written"])
        self.assertEqual(info["kind"], "txt")
        self.assertEqual(info["pages"], 2)
        data = json.loads((self.docs / "owner-a" / "notes.json").read_text(encoding="utf-8"))
        self.assertEqual(data["title"], "便签")
        self.assertEqual(len(data["pages"]), 2)
        cat, _ = load_documents(self.docs, "owner-a")
        got = answer_documents(cat, "预算上限")
        self.assertIsNotNone(got)
        self.assertIn("第2页", got[1])

    def test_xlsx_and_docx_dispatch(self):
        xlsx = make_xlsx(self.root / "budget.xlsx", [("预算表", [["项目", "金额"], ["设计费", "三万元"]])])
        info = convert_file(xlsx, "owner-b", self.docs, title="预算表", now=NOW)
        self.assertEqual(info["kind"], "xlsx")
        self.assertTrue(info["written"])
        # Minimal docx built directly.
        docx = self.root / "memo.docx"
        body = "<w:p><w:r><w:t>会议改到周四下午。</w:t></w:r></w:p>"
        with zipfile.ZipFile(docx, "w") as z:
            z.writestr("word/document.xml",
                       '<?xml version="1.0"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                       '<w:body>%s</w:body></w:document>' % body)
        info = convert_file(docx, "owner-b", self.docs, title="备忘", now=NOW)
        self.assertEqual(info["kind"], "docx")
        self.assertTrue(info["written"])
        # Owner isolation between owner-a and owner-b.
        _cat, stats = load_documents(self.docs, "owner-c")
        self.assertEqual(stats["files"], 0)
        cat, _ = load_documents(self.docs, "owner-b")
        self.assertIsNotNone(answer_documents(cat, "设计费"))
        self.assertIsNotNone(answer_documents(cat, "会议改到周四"))

    def test_chat_json_detected_by_shape(self):
        source = self.root / "chat.json"
        source.write_text(json.dumps({"title": "聊天", "messages": [
            {"at": "2032-06-14 14:30", "sender": "them", "text": "周末去老码头看展。"}]},
            ensure_ascii=False), encoding="utf-8")
        info = convert_file(source, "owner-a", self.docs, now=NOW)
        self.assertEqual(info["kind"], "chat")
        self.assertTrue(info["written"])
        self.assertEqual(info["messages"], 1)

    def test_list_and_remove_owner_documents(self):
        from documents_cli import list_owner_documents, remove_document
        txt = self.root / "notes.txt"
        txt.write_text("第一页：会议改到周四。\f第二页：预算三万元。", encoding="utf-8")
        convert_file(txt, "owner-a", self.docs, title="便签", now=NOW)
        info = list_owner_documents(self.docs, "owner-a")
        self.assertEqual(len(info["documents"]), 1)
        self.assertEqual(info["documents"][0]["title"], "便签")
        self.assertEqual(info["documents"][0]["pages"], 2)
        self.assertNotIn("预算", json.dumps(info, ensure_ascii=False))
        # Another owner cannot list or remove it.
        self.assertEqual(list_owner_documents(self.docs, "owner-b")["documents"], [])
        self.assertIsNone(remove_document(self.docs, "owner-b", "notes"))
        self.assertTrue((self.docs / "owner-a" / "notes.json").is_file())
        # Bad ids / traversal are refused.
        for bad in ("../owner-a/notes", "a/b", "", "x" * 100):
            with self.assertRaises(ValueError):
                remove_document(self.docs, "owner-a", bad)
        removed = remove_document(self.docs, "owner-a", "notes")
        self.assertTrue(removed.endswith("notes.json"))
        self.assertFalse((self.docs / "owner-a" / "notes.json").exists())
        self.assertIsNone(remove_document(self.docs, "owner-a", "notes"))

    def test_bad_inputs(self):
        with self.assertRaises(FileNotFoundError):
            convert_file(self.root / "missing.pdf", "owner-a", self.docs)
        unknown = self.root / "x.unknown"
        unknown.write_text("x", encoding="utf-8")
        with self.assertRaises(ValueError):
            convert_file(unknown, "owner-a", self.docs)
        sample = self.root / "a.txt"
        sample.write_text("x", encoding="utf-8")
        with self.assertRaises(ValueError):
            convert_file(sample, "../escape", self.docs)


if __name__ == "__main__":
    unittest.main()
