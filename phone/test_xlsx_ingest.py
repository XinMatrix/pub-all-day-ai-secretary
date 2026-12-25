"""S10 synthetic tests: explicit .xlsx -> owner document pages -> Research answer."""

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
from xlsx_ingest import convert_xlsx, extract_xlsx, load_xlsx
import research

NOW = dt.datetime(2032, 6, 15, 18, 0)
S = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
R = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'


def make_xlsx(path, sheets):
    """sheets: [(name, [[cell, ...], ...])] — inline strings only (no sharedStrings)."""
    workbook = ('<?xml version="1.0"?><workbook %s %s><sheets>' % (S, R))
    rels = ('<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">')
    for i, (name, rows) in enumerate(sheets, start=1):
        workbook += '<sheet name="%s" sheetId="%d" r:id="rId%d"/>' % (name, i, i)
        rels += '<Relationship Id="rId%d" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet%d.xml"/>' % (i, i)
    workbook += '</sheets></workbook>'
    rels += '</Relationships>'
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
        archive.writestr("xl/workbook.xml", workbook)
        archive.writestr("xl/_rels/workbook.xml.rels", rels)
        for i, (name, rows) in enumerate(sheets, start=1):
            xml = '<?xml version="1.0"?><worksheet %s><sheetData>' % S
            for row_number, row in enumerate(rows, start=1):
                xml += '<row r="%d">' % row_number
                for col, value in enumerate(row, start=1):
                    ref = chr(64 + col) + str(row_number)
                    xml += '<c r="%s" t="inlineStr"><is><t>%s</t></is></c>' % (ref, value)
                xml += '</row>'
            xml += '</sheetData></worksheet>'
            archive.writestr("xl/worksheets/sheet%d.xml" % i, xml)
    return path


class XlsxIngestTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_extract_sheets_rows_and_columns(self):
        source = make_xlsx(self.root / "budget.xlsx", [
            ("预算表", [["项目", "金額", "负责人"], ["设计费", "30000", "张三"]]),
            ("备注", [["说明", "周五前确认"]]),
        ])
        pages = extract_xlsx(source)
        self.assertEqual([name for name, _ in pages], ["预算表", "备注"])
        self.assertIn("项目 | 金額 | 负责人", pages[0][1])
        self.assertIn("设计费 | 30000 | 张三", pages[0][1])
        self.assertIn("周五前确认", pages[1][1])

    def test_convert_write_owner_json_and_page_citation(self):
        source = make_xlsx(self.root / "budget.xlsx", [("预算表", [["项目", "金额"], ["设计费", "30000"], ["印刷费", "12000"]])])
        out = self.root / "documents"
        result = convert_xlsx(source, "owner-a", out, doc_id="budget", title="海风预算", now=NOW)
        self.assertTrue(result["written"])
        self.assertEqual(result["sheets"], 1)
        data = json.loads((out / "owner-a" / "budget.json").read_text(encoding="utf-8"))
        self.assertEqual(data["title"], "海风预算")
        self.assertIn("设计费", data["pages"][0]["text"])
        # Another owner cannot see these pages.
        _cat, stats = load_documents(out, "owner-b")
        self.assertEqual(stats["files"], 0)
        cat, _ = load_documents(out, "owner-a")
        got = answer_documents(cat, "设计费多少")
        self.assertIsNotNone(got)
        self.assertIn("第1页", got[1])

    def test_bad_empty_and_owner_validation(self):
        bad = self.root / "bad.xlsx"
        bad.write_bytes(b"not zip")
        with self.assertRaises(ValueError):
            extract_xlsx(bad)
        txt = self.root / "x.txt"
        txt.write_text("hi", encoding="utf-8")
        with self.assertRaises(ValueError):
            extract_xlsx(txt)
        empty = make_xlsx(self.root / "empty.xlsx", [("空表", [])])
        result = convert_xlsx(empty, "owner-a", self.root / "docs", doc_id="empty")
        self.assertFalse(result["written"])
        self.assertTrue(result["empty"])
        with self.assertRaises(ValueError):
            convert_xlsx(make_xlsx(self.root / "ok.xlsx", [("表", [["a", "b"]])]), "../escape", self.root / "docs")

    def test_long_sheet_splits_into_pages(self):
        rows = [["第%d行" % i, str(i)] for i in range(450)]
        source = make_xlsx(self.root / "long.xlsx", [("长表", rows)])
        pages = extract_xlsx(source)
        self.assertGreaterEqual(len(pages), 3)
        self.assertTrue(any("第449行 | 449" in text for _, text in pages))

    def test_shared_strings_and_formulas(self):
        # Real Excel files store text in sharedStrings; verify that path too.
        path = self.root / "shared.xlsx"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("xl/workbook.xml", '<?xml version="1.0"?><workbook %s %s><sheets><sheet name="S" sheetId="1" r:id="rId1"/></sheets></workbook>' % (S, R))
            archive.writestr("xl/_rels/workbook.xml.rels", '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="x" Target="worksheets/sheet1.xml"/></Relationships>')
            archive.writestr("xl/sharedStrings.xml", '<?xml version="1.0"?><sst %s><si><t>合计</t></si><si><r><t>三万</t></r><r><t>元</t></r></si></sst>' % S)
            archive.writestr("xl/worksheets/sheet1.xml", '<?xml version="1.0"?><worksheet %s><sheetData><row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c></row><row r="2"><c r="A2"><f>SUM(B1:B2)</f><v>30000</v></c></row></sheetData></worksheet>' % S)
        pages = extract_xlsx(path)
        self.assertEqual(len(pages), 1)
        self.assertIn("合计 | 三万元", pages[0][1])
        self.assertIn("30000", pages[0][1])


class XlsxResearchEndToEnd(unittest.IsolatedAsyncioTestCase):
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
        source = make_xlsx(self.root / "invoice.xlsx", [("预算表", [["项目", "金额"], ["设计费", "三万元"]])])
        convert_xlsx(source, self.owner, self.docs, doc_id="budget", title="预算表", now=NOW)

    async def test_excel_page_answers_typed_document_question_without_network(self):
        r = research.Research(self.lab, archive_rag=True)
        r.document_dir = self.docs
        with patch("research.lookup", new_callable=AsyncMock) as remote:
            answer, _ = await r.answer(None, "查文档 设计费", NOW, lambda *a: None, typed=True)
            self.assertIn("三万元", answer["text"])
            self.assertIn("第1页", answer["sources"])
            remote.assert_not_called()


if __name__ == "__main__":
    unittest.main()
