"""S10 synthetic tests: explicit .pptx -> owner document pages -> Research answer."""

import datetime as dt
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from day_book import DayBook
from document_source import answer_documents, load_documents
from memory_store import MemoryStore
from pptx_ingest import convert_pptx, extract_pptx, load_pptx
import research

NOW = dt.datetime(2032, 6, 15, 18, 0)
NS = ('xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
      'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
      'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"')


def _shape(text_lines):
    paras = "".join("<a:p><a:r><a:t>%s</a:t></a:r></a:p>" % t for t in text_lines)
    return '<p:sp><p:txBody>%s</p:txBody></p:sp>' % paras


def _slide(lines, notes=None):
    xml = '<?xml version="1.0"?><p:sld %s><p:cSld><p:spTree>%s</p:spTree></p:cSld></p:sld>' % (
        NS, "".join(_shape(x if isinstance(x, list) else [x]) for x in lines))
    return xml, notes


def make_pptx(path, slides):
    """slides: [(slide_number, lines, notes_text|None)] — page order follows sldIdLst."""
    pres_sld = "".join('<p:sldId id="%d" r:id="rId%d"/>' % (255 + i + 1, i + 1) for i in range(len(slides)))
    pres = '<?xml version="1.0"?><p:presentation %s><p:sldIdLst>%s</p:sldIdLst></p:presentation>' % (NS, pres_sld)
    rels = '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
        archive.writestr("ppt/presentation.xml", pres)
        for i, (number, lines, notes) in enumerate(slides, start=1):
            rels += '<Relationship Id="rId%d" Type="slide" Target="slides/slide%d.xml"/>' % (i, i)
            xml, note = _slide(lines, notes)
            archive.writestr("ppt/slides/slide%d.xml" % i, xml)
            crels = '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            if note:
                archive.writestr("ppt/notesSlides/notesSlide%d.xml" % i,
                                 '<?xml version="1.0"?><p:notes %s><p:cSld><p:spTree>%s</p:spTree></p:cSld></p:notes>'
                                 % (NS, _shape([note])))
                crels += '<Relationship Id="rId2" Type="notesSlide" Target="../notesSlides/notesSlide%d.xml"/>' % i
            crels += "</Relationships>"
            archive.writestr("ppt/slides/_rels/slide%d.xml.rels" % i, crels)
        rels += "</Relationships>"
        archive.writestr("ppt/_rels/presentation.xml.rels", rels)
    return path


class PptxIngestTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_extract_slides_in_presentation_order_with_notes(self):
        source = make_pptx(self.root / "deck.pptx", [
            (2, ["海风相册项目评审", "封面定为雾蓝色"], "预算三万元，周五前确认。"),
            (1, ["时间安排", "周五前出初稿"], None),
        ])
        pages = extract_pptx(source)
        self.assertEqual(len(pages), 2)
        # Order follows sldIdLst (slide1 then slide2), not the number argument.
        self.assertIn("海风相册项目评审", pages[0])
        self.assertIn("时间安排", pages[1])
        self.assertIn("备注：", pages[0])
        self.assertIn("预算三万元", pages[0])

    def test_convert_write_owner_json_and_page_citation(self):
        source = make_pptx(self.root / "deck.pptx", [
            (1, ["海风相册项目评审", "封面定为雾蓝色"], None),
            (2, ["时间安排", "周五前出初稿"], None),
        ])
        out = self.root / "documents"
        result = convert_pptx(source, "owner-a", out, doc_id="deck", title="评审稿", now=NOW)
        self.assertTrue(result["written"])
        data = json.loads((out / "owner-a" / "deck.json").read_text(encoding="utf-8"))
        self.assertEqual(data["title"], "评审稿")
        self.assertIn("雾蓝色", data["pages"][0]["text"])
        # Another owner cannot see these pages.
        _cat, stats = load_documents(out, "owner-b")
        self.assertEqual(stats["files"], 0)
        cat, _ = load_documents(out, "owner-a")
        got = answer_documents(cat, "封面是什么颜色")
        self.assertIsNotNone(got)
        self.assertIn("第1页", got[1])

    def test_bad_empty_and_owner_validation(self):
        bad = self.root / "bad.pptx"
        bad.write_bytes(b"not zip")
        with self.assertRaises(ValueError):
            extract_pptx(bad)
        txt = self.root / "x.txt"
        txt.write_text("hi", encoding="utf-8")
        with self.assertRaises(ValueError):
            extract_pptx(txt)
        empty = make_pptx(self.root / "empty.pptx", [(1, [], None)])
        result = convert_pptx(empty, "owner-a", self.root / "docs", doc_id="empty")
        self.assertFalse(result["written"])
        self.assertTrue(result["empty"])
        with self.assertRaises(ValueError):
            convert_pptx(make_pptx(self.root / "ok.pptx", [(1, ["x"], None)]), "../escape", self.root / "docs")


class PptxResearchEndToEnd(unittest.IsolatedAsyncioTestCase):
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
        source = make_pptx(self.root / "deck.pptx", [(1, ["预算三万元"], None)])
        convert_pptx(source, self.owner, self.docs, doc_id="deck", title="评审稿", now=NOW)

    async def test_slide_page_answers_typed_document_question_without_network(self):
        r = research.Research(self.lab, archive_rag=True)
        r.document_dir = self.docs
        with patch("research.lookup", new_callable=AsyncMock) as remote:
            answer, _ = await r.answer(None, "查文档 预算", NOW, lambda *a: None, typed=True)
            self.assertIn("三万元", answer["text"])
            self.assertIn("第1页", answer["sources"])
            remote.assert_not_called()


if __name__ == "__main__":
    unittest.main()
