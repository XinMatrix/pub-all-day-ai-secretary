"""S10 synthetic tests: explicit chat export -> owner document pages -> Research answer."""

import asyncio
import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from day_book import DayBook
from document_source import answer_documents, load_documents
from memory_store import MemoryStore
from wechat_export import build_pages, convert_export, parse_messages, parse_text
import research

NOW = dt.datetime(2032, 6, 15, 18, 0)


class WechatExportTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.docs = self.root / "documents"

    def test_parse_json_messages_and_text_transcript(self):
        data = {"title": "和林知夏的聊天", "messages": [
            {"at": "2032-06-14 14:30", "sender": "them", "text": "周末去老码头看展，记得带相机。"},
            {"at": "2032-06-14 14:32", "sender": "me", "text": "好，我明晚前把相册封面初稿发你。"},
            {"at": "2032-06-14 14:33", "sender": "them", "text": "   "},
        ]}
        title, messages, skipped = parse_messages(data)
        self.assertEqual(title, "和林知夏的聊天")
        self.assertEqual(len(messages), 2)
        self.assertEqual(skipped, 1)
        self.assertEqual(messages[0]["at"], dt.datetime(2032, 6, 14, 14, 30))
        self.assertEqual(messages[0]["sender"], "对方")
        self.assertEqual(messages[1]["sender"], "我")
        # Plain text: continuation line appended to previous message.
        text = "[2032-06-14 14:30] 林知夏: 周末看展\n[2032-06-14 14:32] 我：好的\n带相机"
        rows, skipped = parse_text(text)
        self.assertEqual(len(rows), 2)
        self.assertEqual(skipped, 0)
        self.assertEqual(rows[1]["text"], "好的 带相机")

    def test_legacy_demo_shape_grouped_by_relative_day(self):
        data = {"people": [{"id": "lin", "name": "林知夏"}], "records": [
            {"id": "c1", "kind": "wechat", "person": "lin", "day": -1, "time": "18:10", "sender": "them",
             "text": "相册封面选海边的那一张吧，我想要雾蓝色。"},
            {"id": "c2", "kind": "wechat", "person": "lin", "day": 0, "time": "09:08", "sender": "me",
             "text": "我答应你，明晚之前把封面初稿发给你。"},
            {"id": "v1", "kind": "voice", "person": "lin", "text": "不是聊天"},
        ]}
        title, messages, skipped = parse_messages(data, base_date=NOW.date())
        self.assertEqual(len(messages), 2)
        self.assertEqual(messages[0]["sender"], "林知夏")
        self.assertEqual(messages[0]["at"].date(), NOW.date() - dt.timedelta(days=1))
        self.assertEqual(messages[1]["sender"], "林知夏（我）")

    def test_pages_never_split_one_long_message_and_conversion(self):
        long_text = "很长的内容" * 200
        pages = build_pages([{"at": NOW, "sender": "我", "text": long_text},
                             {"at": NOW, "sender": "对方", "text": "短回复"}], max_chars=500)
        self.assertGreaterEqual(len(pages), 2)
        self.assertLessEqual(max(len(p) for p in pages), 501)
        source = self.root / "chat.json"
        source.write_text(json.dumps({"title": "聊天导出", "messages": [
            {"at": "2032-06-14T14:30:00", "sender": "them", "text": "周末去老码头看展。"},
            {"at": "2032-06-14T14:32:00", "sender": "me", "text": "好，我明晚前把封面初稿发你。"}]},
            ensure_ascii=False), encoding="utf-8")
        info = convert_export(source, "owner-a", self.docs, doc_id="chat", now=NOW)
        self.assertTrue(info["written"])
        self.assertEqual(info["messages"], 2)
        written = json.loads((self.docs / "owner-a" / "chat.json").read_text(encoding="utf-8"))
        self.assertEqual(written["title"], "聊天导出")
        self.assertEqual(len(written["pages"]), 1)
        self.assertIn("周末去老码头看展", written["pages"][0]["text"])
        # Another owner cannot load these pages.
        _cat, stats = load_documents(self.docs, "owner-b")
        self.assertEqual(stats["files"], 0)
        cat, _ = load_documents(self.docs, "owner-a")
        got = answer_documents(cat, "封面初稿什么时候发")
        self.assertIsNotNone(got)
        self.assertIn("第1页", got[1])

    def test_empty_or_bad_export_writes_nothing(self):
        source = self.root / "empty.json"
        source.write_text(json.dumps({"messages": []}), encoding="utf-8")
        info = convert_export(source, "owner-a", self.docs, doc_id="empty")
        self.assertFalse(info["written"])
        self.assertFalse((self.docs / "owner-a" / "empty.json").exists())
        bad = self.root / "bad.json"
        bad.write_text("[]", encoding="utf-8")
        with self.assertRaises(ValueError):
            convert_export(bad, "owner-a", self.docs, doc_id="bad")
        with self.assertRaises(ValueError):
            convert_export(source, "../escape", self.docs)


class WechatResearchEndToEnd(unittest.IsolatedAsyncioTestCase):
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
        source = self.root / "chat.txt"
        source.write_text("[2032-06-14 14:30] 林知夏: 周末去老码头看展。\n"
                          "[2032-06-14 14:32] 我：好，我明晚前把封面初稿发你。\n", encoding="utf-8")
        convert_export(source, self.owner, self.docs, doc_id="chat", title="林知夏聊天")

    async def test_chat_page_answers_local_typed_question_without_network(self):
        r = research.Research(self.lab, archive_rag=True)
        r.document_dir = self.docs
        with patch("research.lookup", new_callable=AsyncMock) as remote:
            answer, _ = await r.answer(None, "查记忆 林知夏说周末去哪儿看展", NOW, lambda *a: None, typed=True)
            self.assertIn("老码头", answer["text"])
            self.assertIn("林知夏聊天", answer["sources"])
            self.assertIn("第1页", answer["sources"])
            remote.assert_not_called()


if __name__ == "__main__":
    unittest.main()
