"""Synthetic tests: PDF -> owner document JSON -> Research page-level answer."""

import asyncio
import datetime as dt
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from day_book import DayBook
from memory_store import MemoryStore
import research

NOW = dt.datetime(2032, 6, 15, 18, 0)
PDF_DEPS = r"F:\Android\Secretary80-Lab\pdfdeps"


def _make_pdf(path, texts):
    if Path(PDF_DEPS).is_dir() and PDF_DEPS not in sys.path:
        sys.path.insert(0, PDF_DEPS)
    try:
        from pypdf import PdfWriter
        from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
    except ImportError:
        return False
    writer = PdfWriter()
    for text in texts:
        page = writer.add_blank_page(width=400, height=300)
        font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                                 NameObject("/Subtype"): NameObject("/Type1"),
                                 NameObject("/BaseFont"): NameObject("/Helvetica")})
        ref = writer._add_object(font)
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): ref})})
        stream = DecodedStreamObject()
        stream.set_data(("BT /F1 12 Tf 20 250 Td (" + text + ") Tj ET").encode("latin-1"))
        page[NameObject("/Contents")] = writer._add_object(stream)
    with path.open("wb") as f:
        writer.write(f)
    return True


class PdfToDocuments(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.owner = "owner-a"
        self.docs = self.root / "documents"
        self.pdf = self.root / "menu.pdf"
        if not _make_pdf(self.pdf, ["Menu page one: steamed fish 88 yuan", "Menu page two: braised pork 68 yuan"]):
            self.skipTest("pypdf not available")

    def test_convert_writes_owner_json_and_research_answers_with_page(self):
        from pdf_to_documents import convert
        from document_source import load_documents, answer_documents

        info = convert(self.pdf, self.owner, self.docs, doc_id="menu", title="白鹭菜单", now=NOW)
        self.assertTrue(info["written"])
        self.assertEqual(info["pages"], 2)
        target = self.docs / self.owner / "menu.json"
        self.assertTrue(target.is_file())
        data = json.loads(target.read_text(encoding="utf-8"))
        self.assertEqual(data["title"], "白鹭菜单")
        self.assertEqual([p["page"] for p in data["pages"]], [1, 2])
        # Another owner sees nothing from this directory.
        cat_other, stats_other = load_documents(self.docs, "owner-b")
        self.assertEqual(stats_other["files"], 0)
        # Current owner gets page-level answer.
        cat, stats = load_documents(self.docs, self.owner)
        self.assertEqual(stats["files"], 1)
        got = answer_documents(cat, "braised pork 68")
        self.assertIsNotNone(got)
        self.assertIn("第2页", got[1])

    def test_convert_empty_pdf_writes_nothing(self):
        from pdf_to_documents import convert

        try:
            from pypdf import PdfWriter
        except ImportError:
            self.skipTest("pypdf not available")
        blank = self.root / "blank.pdf"
        w = PdfWriter()
        w.add_blank_page(width=200, height=200)
        with blank.open("wb") as f:
            w.write(f)
        info = convert(blank, self.owner, self.docs, doc_id="blank", now=NOW)
        self.assertFalse(info["written"])
        self.assertTrue(info["empty"])
        self.assertFalse((self.docs / self.owner / "blank.json").exists())

    def test_convert_rejects_bad_owner_and_missing_pdf(self):
        from pdf_to_documents import convert

        with self.assertRaises(FileNotFoundError):
            convert(self.root / "missing.pdf", self.owner, self.docs)
        with self.assertRaises(ValueError):
            convert(self.pdf, "../escape", self.docs)
        with self.assertRaises(ValueError):
            convert(self.pdf, "a/b", self.docs)


class PdfResearchEndToEnd(unittest.IsolatedAsyncioTestCase):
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
        self.pdf = self.root / "invoice.pdf"
        if not _make_pdf(self.pdf, ["Invoice total: 300 yuan, due Friday."]):
            self.skipTest("pypdf not available")

    async def test_pdf_pages_answer_typed_local_question_without_network(self):
        from pdf_to_documents import convert

        convert(self.pdf, self.owner, self.docs, doc_id="invoice", title="样品发票", now=NOW)
        r = research.Research(self.lab, archive_rag=True)
        r.document_dir = self.docs
        with patch("research.lookup", new_callable=AsyncMock) as remote:
            answer, _ = await r.answer(None, "查记忆 invoice total", NOW, lambda *a: None, typed=True)
            self.assertIn("300 yuan", answer["text"])
            self.assertIn("样品发票", answer["sources"])
            self.assertIn("第1页", answer["sources"])
            remote.assert_not_called()


if __name__ == "__main__":
    unittest.main()
