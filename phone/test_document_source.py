"""S10 wiring tests: explicit document pages answered through Research (no network)."""

import asyncio
import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import research
from day_book import DayBook
from document_source import answer_documents, load_documents
from memory_store import MemoryStore

NOW = dt.datetime(2032, 6, 15, 18, 0)


class DocumentSourceTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.phone = SimpleNamespace(file=self.root / "phone.pub")
        self.phone.file.write_bytes(b"synthetic")
        self.storage = patch("day_book.encrypted")
        self.storage.start()
        self.addCleanup(self.storage.stop)
        self.lab = SimpleNamespace(
            day=DayBook(self.root / "audio", self.phone.file),
            phone=self.phone,
            memory=MemoryStore(self.root / "store"),
            agent=None,
            key="fixture",
            usage=lambda *a: None,
            totals={},
        )
        self.owner = research.owner_id(self.phone)
        self.docs = self.root / "documents"
        self.docs.mkdir()
        (self.docs / self.owner).mkdir()
        (self.docs / self.owner / "menu.json").write_text(json.dumps({
            "title": "白鹭项目菜单", "at": "2032-06-15T18:00:00",
            "pages": [{"page": 1, "text": "前菜是凉拌黄瓜。"},
                      {"page": 2, "text": "红烧肉每份六十八元，清蒸鲈鱼每份八十八元。"}],
        }, ensure_ascii=False), encoding="utf-8")
        (self.docs / self.owner / "notes.txt").write_text("第一页：会议改到周四。\f第二页：预算上限三万元。", encoding="utf-8")

    def test_load_documents_only_owner_and_counts(self):
        catalog, stats = load_documents(self.docs, self.owner)
        self.assertEqual(stats["files"], 2)
        self.assertEqual(stats["errors"], 0)
        self.assertGreaterEqual(stats["pages"], 4)
        # Only current owner pages exist.
        self.assertTrue(all(p.owner == self.owner for p in catalog._pages.values()))
        text, cites = answer_documents(catalog, "红烧肉每份多少钱")
        self.assertIn("六十八", text)
        self.assertIn("第2页", cites)

    def test_missing_or_bad_directory_is_safe(self):
        catalog, stats = load_documents(self.root / "no-such-dir", self.owner)
        self.assertEqual(stats["files"], 0)
        self.assertIsNone(answer_documents(catalog, "红烧肉"))
        bad = self.root / "bad"
        (bad / self.owner).mkdir(parents=True)
        (bad / self.owner / "broken.json").write_text("{not json", encoding="utf-8")
        (bad / self.owner / "ignored.pdf").write_bytes(b"%PDF-1.4")
        catalog, stats = load_documents(bad, self.owner)
        self.assertEqual(stats["files"], 0)
        self.assertEqual(stats["errors"], 1)
        self.assertIsNone(answer_documents(catalog, "预算"))

    def test_other_owner_cannot_see_pages(self):
        # Documents live under documents/<owner>/; another owner gets nothing.
        catalog, stats = load_documents(self.docs, "another-owner")
        self.assertEqual(len(catalog._pages), 0)
        self.assertEqual(stats["files"], 0)
        # A second owner's own directory is separate.
        other = self.docs / "another-owner"
        other.mkdir()
        (other / "other.json").write_text(json.dumps({
            "title": "别人的文档", "at": "2032-06-15T18:00:00",
            "pages": [{"page": 1, "text": "别人的秘密金额是九百元。"}]}, ensure_ascii=False), encoding="utf-8")
        cat_a, _ = load_documents(self.docs, self.owner)
        self.assertFalse(any("九百" in p.text for p in cat_a._pages.values()))
        cat_b, _ = load_documents(self.docs, "another-owner")
        self.assertTrue(any("九百" in p.text for p in cat_b._pages.values()))
        self.assertIsNone(answer_documents(cat_a, "别人的秘密金额"))


class ResearchDocumentWiring(unittest.IsolatedAsyncioTestCase):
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
        self.docs = self.root / "documents"
        self.docs.mkdir()
        owner = research.owner_id(phone)
        (self.docs / owner).mkdir()
        (self.docs / owner / "invoice.json").write_text(json.dumps({
            "title": "样品发票", "at": "2032-06-15T18:00:00",
            "pages": [{"page": 1, "text": "发票抬头：远航公司，金额合计三百元。"}],
        }, ensure_ascii=False), encoding="utf-8")

    async def test_typed_local_question_uses_document_pages_without_network(self):
        r = research.Research(self.lab, archive_rag=True)
        r.document_dir = self.docs
        with patch("research.lookup", new_callable=AsyncMock) as remote:
            answer, _ = await r.answer(None, "查记忆 发票金额是多少", NOW, lambda *a: None, typed=True)
            self.assertIn("三百元", answer["text"])
            self.assertIn("样品发票", answer["sources"])
            self.assertIn("第1页", answer["sources"])
            remote.assert_not_called()

    async def test_explicit_document_prefix_answers_from_pages_first(self):
        r = research.Research(self.lab, archive_rag=True)
        r.document_dir = self.docs
        with patch("research.lookup", new_callable=AsyncMock) as remote:
            for q in ("查文档 发票金额是多少", "查附件 发票金额", "查文件 发票金额"):
                answer, _ = await r.answer(None, q, NOW, lambda *a: None, typed=True)
                self.assertIn("三百元", answer["text"], q)
                self.assertIn("第1页", answer["sources"], q)
            remote.assert_not_called()

    async def test_document_prefix_without_dir_falls_back_normally(self):
        r = research.Research(self.lab, archive_rag=True)
        self.assertIsNone(r.document_dir)
        # No document directory: the local prefix still routes locally but has
        # no page evidence -> the normal local judgement (no invented answer).
        with patch("research.lookup", new_callable=AsyncMock) as remote:
            answer, _ = await r.answer(None, "查文档 发票金额是多少", NOW, lambda *a: None, typed=True)
            self.assertNotIn("三百元", answer.get("text", ""))
            remote.assert_not_called()

    async def test_voice_document_list_questions_answer_titles_only(self):
        r = research.Research(self.lab, archive_rag=True)
        r.document_dir = self.docs
        with patch("research.lookup", new_callable=AsyncMock) as remote:
            for q in ("电脑里有哪些文档", "我有哪些文档", "文档列表", "电脑上存了哪些文件",
                      "查记忆 电脑里有哪些文档", "查文档 电脑里有哪些文档", "电脑里有哪些文档？"):
                answer, _ = await r.answer(None, q, NOW, lambda *a: None, typed=True)
                self.assertIn("样品发票", answer["text"], q)
                self.assertIn("1 页", answer["text"], q)
                self.assertNotIn("三百元", answer["text"], q)   # titles only, not page text
                self.assertIn("doc/invoice", answer["sources"], q)
            remote.assert_not_called()
        # Empty documents dir -> says so rather than inventing.
        empty = self.root / "empty-docs"
        empty.mkdir()
        r2 = research.Research(self.lab, archive_rag=True)
        r2.document_dir = empty
        with patch("research.lookup", new_callable=AsyncMock) as remote:
            answer, _ = await r2.answer(None, "电脑里有哪些文档", NOW, lambda *a: None, typed=True)
            self.assertIn("还没有", answer["text"])
            remote.assert_not_called()
        # Another owner sees nothing of this owner's documents.
        from document_source import document_list_answer
        text, cites = document_list_answer(self.docs, "another-owner")
        self.assertIn("还没有", text)
        self.assertEqual(cites, "")

    async def test_no_document_dir_keeps_old_behaviour(self):
        r = research.Research(self.lab, archive_rag=True)
        self.assertIsNone(r.document_dir)
        self.assertIsNone(r.document_answer("发票金额是多少"))

    async def test_document_only_used_when_archive_has_no_evidence(self):
        r = research.Research(self.lab, archive_rag=True)
        r.document_dir = self.docs
        # No archive data at all: archive_answer returns None and documents answer.
        answer, _ = await r.answer(None, "查记忆 发票金额是多少", NOW, lambda *a: None, typed=True)
        self.assertIn("三百元", answer["text"])
        # If the archive has an authoritative answer, documents are not consulted.
        from archive_rag import Result

        with patch.object(research.Research, "archive_answer", return_value=Result("answered", "档案答案")):
            answer, _ = await r.answer(None, "查记忆 发票金额是多少", NOW, lambda *a: None, typed=True)
            self.assertIn("档案答案", answer["text"])
            self.assertNotIn("三百元", answer["text"])


if __name__ == "__main__":
    unittest.main()
