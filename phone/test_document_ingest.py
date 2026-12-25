"""Synthetic tests for text/JSON page extraction helpers (S10)."""

import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path

from document_catalog import DocumentCatalog, DocGrant
from document_ingest import load_json, load_text_file, parse_text

NOW = dt.datetime(2032, 6, 15, 18, 0)


class IngestTest(unittest.TestCase):
    def test_form_feed_and_markers(self):
        text = "第一页：菜单开始。\f第二页：红烧肉六十八元。\f\f第三页：桂花糕十八元。"
        pages = parse_text(text, owner="A", doc_id="menu", title="菜单", at=NOW)
        self.assertEqual([p.page for p in pages], [1, 2, 3])
        self.assertIn("红烧肉", pages[1].text)
        marked = "--- page 5 ---\n第五页正文。\n--- page 7 ---\n第七页正文。"
        pages = parse_text(marked, owner="A", doc_id="d", title="文档", at=NOW)
        self.assertEqual([p.page for p in pages], [5, 7])
        self.assertIn("第五页正文", pages[0].text)
        self.assertIn("第七页正文", pages[1].text)
        # A leading chunk before the first marker becomes page 1.
        mixed = "前言\f--- page 5 ---\n第五页正文。"
        self.assertEqual([p.page for p in parse_text(mixed, owner="A", doc_id="d", title="文档", at=NOW)], [1, 5])

    def test_text_file_roundtrip_into_catalog(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "menu.txt"
            path.write_text("第一页：清蒸鲈鱼八十八元。\f第二页：红烧肉六十八元。", encoding="utf-8")
            pages = load_text_file(path, owner="A", doc_id="menu", at=NOW)
            self.assertEqual(len(pages), 2)
            self.assertEqual(pages[0].title, "menu")
            cat = DocumentCatalog("A", pages)
            res = cat.answer("红烧肉多少钱", DocGrant("A"))
            self.assertEqual(res.status, "answered")
            self.assertEqual(res.evidence[0].page.page, 2)
            self.assertIn("第2页", res.text)

    def test_json_pages_and_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "doc.json"
            path.write_text(json.dumps({"title": "发票", "at": "2032-06-15T18:00:00",
                                        "pages": [{"page": 1, "text": "发票金额三百元。"},
                                                  {"page": 2, "text": " "}]}, ensure_ascii=False), encoding="utf-8")
            pages = load_json(path, owner="A", doc_id="invoice")
            self.assertEqual(len(pages), 1)
            self.assertEqual(pages[0].title, "发票")
            self.assertEqual(pages[0].at, NOW)
            bad = Path(tmp) / "bad.json"
            bad.write_text('{"pages": "nope"}', encoding="utf-8")
            with self.assertRaises(ValueError):
                load_json(bad, owner="A")
            with self.assertRaises(FileNotFoundError):
                load_text_file(Path(tmp) / "missing.txt", owner="A", doc_id="x")
            with self.assertRaises(ValueError):
                parse_text(123, owner="A", doc_id="x", title="x", at=NOW)


if __name__ == "__main__":
    unittest.main()
