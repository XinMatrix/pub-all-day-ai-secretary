"""S10 synthetic tests: explicit .docx -> owner document pages -> Research answer."""

import asyncio
import datetime as dt
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from day_book import DayBook
from docx_ingest import convert_docx, extract_docx, load_docx
from document_source import load_documents
from memory_store import MemoryStore
import research

NOW = dt.datetime(2032, 6, 15, 18, 0)
W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def make_docx(path, body_xml, extra_paragraphs=()):
    """Write a minimal valid .docx (zip) with the given body paragraphs."""
    paragraphs = "".join(
        "<w:p><w:r><w:t>%s</w:t></w:r></w:p>" % text for text in extra_paragraphs
    )
    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document %s><w:body>%s%s</w:body></w:document>' % (W, body_xml, paragraphs)
    )
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("[Content_Types].xml",
                         '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                         '<Default Extension="xml" ContentType="application/xml"/></Types>')
        archive.writestr("word/document.xml", document)
    return path


class DocxIngestTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_extracts_paragraphs_headings_tables_and_page_breaks(self):
        body = (
            "<w:p><w:pPr><w:pStyle w:val='Heading1'/></w:pPr><w:r><w:t>第一合同</w:t></w:r></w:p>"
            "<w:p><w:r><w:t>甲方应于周五前付款。</w:t></w:r></w:p>"
            "<w:p><w:r><w:t>第二页开头</w:t><w:br w:type='page'/><w:t>第二页正文。</w:t></w:r></w:p>"
            "<w:tbl><w:tr><w:tc><w:p><w:r><w:t>项目</w:t></w:r></w:p></w:tc>"
            "<w:tc><w:p><w:r><w:t>金额</w:t></w:r></w:p></w:tc></w:tr>"
            "<w:tr><w:tc><w:p><w:r><w:t>设计费</w:t></w:r></w:p></w:tc>"
            "<w:tc><w:p><w:r><w:t>三万元</w:t></w:r></w:p></w:tc></w:tr></w:tbl>"
        )
        source = make_docx(self.root / "contract.docx", body)
        pages = extract_docx(source)
        self.assertGreaterEqual(len(pages), 2)
        joined = "\n".join(pages)
        self.assertIn("第一合同", joined)
        self.assertIn("甲方应于周五前付款", joined)
        self.assertIn("设计费 | 三万元", joined)
        self.assertTrue(any("第二页正文" in p for p in pages))
        # A page break starts a new page.
        self.assertTrue(any(p == "第二页开头" or p.startswith("第二页开头") for p in pages))

    def test_load_and_convert_write_owner_json(self):
        source = make_docx(self.root / "note.docx", "", ("第一条 费用为三万元。", "第二条 于月底交付。"))
        pages, info = load_docx(source, owner="owner-a", doc_id="note", title="合同", at=NOW)
        self.assertEqual(info["pages"], len(pages))
        self.assertEqual(pages[0].owner, "owner-a")
        self.assertEqual(pages[0].doc_id, "note")
        self.assertIn("三万元", pages[0].text)
        out = self.root / "documents"
        result = convert_docx(source, "owner-a", out, doc_id="note", title="合同", now=NOW)
        self.assertTrue(result["written"])
        data = json.loads((out / "owner-a" / "note.json").read_text(encoding="utf-8"))
        self.assertEqual(data["title"], "合同")
        self.assertIn("月底交付", data["pages"][0]["text"])
        # Another owner cannot see these pages.
        _cat, stats = load_documents(out, "owner-b")
        self.assertEqual(stats["files"], 0)
        cat, _ = load_documents(out, "owner-a")
        from document_source import answer_documents
        got = answer_documents(cat, "设计费多少")
        # "设计费" is not in this text; query the actual content.
        self.assertIsNone(got)
        got = answer_documents(cat, "费用三万元")
        self.assertIsNotNone(got)
        self.assertIn("第1页", got[1])

    def test_bad_inputs_and_empty_docx(self):
        bad = self.root / "bad.docx"
        bad.write_bytes(b"not a zip")
        with self.assertRaises(ValueError):
            extract_docx(bad)
        txt = self.root / "x.txt"
        txt.write_text("hello", encoding="utf-8")
        with self.assertRaises(ValueError):
            extract_docx(txt)
        empty = make_docx(self.root / "empty.docx", "")
        result = convert_docx(empty, "owner-a", self.root / "docs", doc_id="empty")
        self.assertFalse(result["written"])
        self.assertTrue(result["empty"])
        with self.assertRaises(ValueError):
            convert_docx(make_docx(self.root / "n.docx", "", ("x",)), "../escape", self.root / "docs")

    def test_unicode_text_survives(self):
        source = make_docx(self.root / "zh.docx", "", ("发票抬头：远航公司，金额合计三百元。",))
        pages = extract_docx(source)
        self.assertIn("远航公司", pages[0])
        self.assertIn("三百元", pages[0])


class DocxResearchEndToEnd(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        phone = SimpleNamespace(file=self.root / "phone.pub")
        phone.file.write_bytes(b"synthetic")
        self.storage = patch("day_book.encrypted")
        self.storage.start()
        self.addCleanup(self.storage.stop)
        self.lab = SimpleNamespace(
            day=DayBook(self.root / "audio", phone.file),
            phone=phone,
            memory=MemoryStore(self.root / "store"),
            agent=None,
            key="fixture",
            usage=lambda *a: None,
            totals={},
        )
        self.owner = research.owner_id(phone)
        self.docs = self.root / "documents"
        source = make_docx(self.root / "invoice.docx", "", ("发票金额合计三百元，请财务部归档。",))
        convert_docx(source, self.owner, self.docs, doc_id="invoice", title="样品发票", now=NOW)

    async def test_word_page_answers_typed_local_question_without_network(self):
        r = research.Research(self.lab, archive_rag=True)
        r.document_dir = self.docs
        with patch("research.lookup", new_callable=AsyncMock) as remote:
            answer, _ = await r.answer(None, "查文档 发票金额", NOW, lambda *a: None, typed=True)
            self.assertIn("三百元", answer["text"])
            self.assertIn("样品发票", answer["sources"])
            self.assertIn("第1页", answer["sources"])
            remote.assert_not_called()


if __name__ == "__main__":
    unittest.main()
