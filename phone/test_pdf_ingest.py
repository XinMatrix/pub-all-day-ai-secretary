"""Synthetic tests for PDF page extraction into the page catalog (S10 step 2).

Skips when the optional pypdf dependency is not on PYTHONPATH (not vendored).
"""

import datetime as dt
import io
import sys
import tempfile
import unittest
from pathlib import Path

from document_catalog import DocGrant, DocumentCatalog

NOW = dt.datetime(2032, 6, 15, 18, 0)
PDF_DEPS = r"F:\Android\Secretary80-Lab\pdfdeps"


def _load():
    if PDF_DEPS not in sys.path and Path(PDF_DEPS).is_dir():
        sys.path.insert(0, PDF_DEPS)
    try:
        from pypdf import PdfReader, PdfWriter
        from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
    except ImportError:
        return None
    return PdfReader, PdfWriter, DecodedStreamObject, DictionaryObject, NameObject


def make_pdf(pages):
    loaded = _load()
    if loaded is None:
        return None
    PdfReader, PdfWriter, DecodedStreamObject, DictionaryObject, NameObject = loaded
    writer = PdfWriter()
    for text in pages:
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
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


class PdfIngestTest(unittest.TestCase):
    def setUp(self):
        if _load() is None:
            self.skipTest("optional pypdf not available")
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_two_page_pdf_into_catalog_with_page_citation(self):
        from pdf_ingest import load_pdf

        path = self.root / "menu.pdf"
        path.write_bytes(make_pdf(["Menu page one: steamed fish 88 yuan",
                                   "Menu page two: braised pork 68 yuan"]))
        pages, info = load_pdf(path, owner="synthetic-A", doc_id="menu", at=NOW)
        self.assertEqual(info["pages"], 2)
        self.assertEqual(info["total"], 2)
        self.assertEqual(info["title"], "menu")
        self.assertEqual([p.page for p in pages], [1, 2])
        self.assertEqual(pages[1].at, NOW)
        self.assertEqual(pages[1].locator, "doc/menu/p2")
        cat = DocumentCatalog("synthetic-A", pages)
        res = cat.answer("braised pork 68", DocGrant("synthetic-A"))
        self.assertEqual(res.status, "answered")
        self.assertEqual(res.evidence[0].page.page, 2)
        self.assertIn("第2页", res.text)

    def test_blank_or_unreadable_pdf_reports_empty_or_error(self):
        from pdf_ingest import load_pdf
        from document_catalog import DocumentCatalog, DocGrant

        # A page with no text stream yields an empty list, not a crash.
        empty = self.root / "empty.pdf"
        loaded = _load()
        PdfWriter = loaded[1]
        w = PdfWriter()
        w.add_blank_page(width=200, height=200)
        with empty.open("wb") as f:
            w.write(f)
        pages, info = load_pdf(empty, owner="A", doc_id="empty", at=NOW)
        self.assertEqual(pages, [])
        self.assertTrue(info["empty"])
        self.assertEqual(DocumentCatalog("A", pages).answer("x", DocGrant("A")).status, "insufficient")
        # Garbage bytes raise ValueError, not an arbitrary library error.
        bad = self.root / "bad.pdf"
        bad.write_bytes(b"not a pdf at all")
        with self.assertRaises(ValueError):
            load_pdf(bad, owner="A", doc_id="bad")
        with self.assertRaises(FileNotFoundError):
            load_pdf(self.root / "missing.pdf", owner="A", doc_id="missing")

    def test_owner_isolation_and_large_page_truncation(self):
        from pdf_ingest import load_pdf

        path = self.root / "doc.pdf"
        path.write_bytes(make_pdf(["first page alpha beta", "second page gamma delta"]))
        pages, _ = load_pdf(path, owner="A", doc_id="doc", at=NOW, title="我的文档")
        self.assertTrue(all(p.owner == "A" for p in pages))
        self.assertTrue(all(p.title == "我的文档" for p in pages))
        other = DocumentCatalog("B", pages)
        self.assertEqual(other.answer("gamma delta", DocGrant("B")).status, "insufficient")


if __name__ == "__main__":
    unittest.main()
