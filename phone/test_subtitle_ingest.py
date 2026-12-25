"""S10 synthetic tests: explicit .srt/.vtt subtitles -> owner pages -> Research answer."""

import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from day_book import DayBook
from document_source import answer_documents, load_documents
from documents_cli import convert_file
from memory_store import MemoryStore
from subtitle_ingest import convert_subtitles, extract_subtitles, load_subtitles
import research

NOW = dt.datetime(2032, 6, 15, 18, 0)


class SubtitleIngestTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.docs = self.root / "documents"

    def test_srt_cues_with_time_and_markup(self):
        srt = ("1\n00:00:01,000 --> 00:00:04,000\n<i>会议改到周四下午。</i>\n\n"
               "2\n00:01:02,500 --> 00:01:05,000\n请带好合同原件。\n"
               "第二行同一条幕\n\n3\n01:02:03,000 --> 01:02:04,000\n<font color=\"red\">预算三万元。</font>\n")
        path = self.root / "talk.srt"
        path.write_text(srt, encoding="utf-8")
        pages = extract_subtitles(path)
        self.assertEqual(len(pages), 1)
        self.assertIn("[00:00:01] 会议改到周四下午。", pages[0])
        self.assertIn("[00:01:02] 请带好合同原件。 第二行同一条幕", pages[0])
        self.assertIn("[01:02:03] 预算三万元。", pages[0])
        self.assertNotIn("<i>", pages[0])

    def test_vtt_header_note_cue_id_and_settings(self):
        vtt = ("WEBVTT\n\nNOTE 这是注释\n不要读取\n\n"
               "cue-1\n00:00:05.000 --> 00:00:07.000 align:start position:0%\n你好，欢迎。\n\n"
               "00:00:08.000 --> 00:00:10.000\n<v 小张>今天讲预算。</v>\n")
        pages = extract_subtitles(vtt)
        self.assertEqual(len(pages), 1)
        self.assertIn("[00:00:08] 今天讲预算。", pages[0])
        self.assertNotIn("这是注释", pages[0])
        self.assertIn("[00:00:05] 你好，欢迎。", pages[0])

    def test_plain_transcript_fallback(self):
        pages = extract_subtitles("[00:00:10] 小明: 下午三点开会\n[00:00:20] 我：好的\n")
        self.assertEqual(len(pages), 1)
        self.assertIn("[00:00:10] 小明: 下午三点开会", pages[0])
        self.assertIn("[00:00:20] 我：好的", pages[0])

    def test_long_subtitle_splits_pages_and_conversion(self):
        cues = []
        body = "这是第%d条台词，内容足够长用于测试分页和引用。" % 1
        for i in range(1, 130):
            cues.append("%d\n00:%02d:%02d,000 --> 00:%02d:%02d,500\n%s" % (
                i, (i * 2) // 60, (i * 2) % 60, (i * 2) // 60, (i * 2) % 60, "这是第%d条台词，内容足够长用于测试分页和引用。" % i))
        source = self.root / "long.srt"
        source.write_text("\n\n".join(cues) + "\n", encoding="utf-8")
        pages = extract_subtitles(source)
        self.assertGreaterEqual(len(pages), 2)
        self.assertTrue(any("这是第129条台词" in p for p in pages))
        info = convert_subtitles(source, "owner-a", self.docs, doc_id="long", title="长字幕", now=NOW)
        self.assertTrue(info["written"])
        self.assertEqual(info["cues"], 129)
        _cat, stats = load_documents(self.docs, "owner-b")
        self.assertEqual(stats["files"], 0)
        cat, _ = load_documents(self.docs, "owner-a")
        got = answer_documents(cat, "第129条台词")
        self.assertIsNotNone(got)
        self.assertIn("第", got[1])

    def test_empty_bad_and_owner_validation(self):
        empty = self.root / "empty.srt"
        empty.write_text("1\n00:00:01,000 --> 00:00:02,000\n\n", encoding="utf-8")
        info = convert_subtitles(empty, "owner-a", self.docs, doc_id="empty")
        self.assertFalse(info["written"])
        with self.assertRaises(ValueError):
            convert_subtitles(empty, "../escape", self.docs)
        with self.assertRaises(FileNotFoundError):
            convert_subtitles(self.root / "missing.srt", "owner-a", self.docs)

    def test_documents_cli_dispatches_srt(self):
        source = self.root / "talk.srt"
        source.write_text("1\n00:00:01,000 --> 00:00:02,000\n会议改到周四。\n", encoding="utf-8")
        info = convert_file(source, "owner-c", self.docs, title="会议录音", now=NOW)
        self.assertEqual(info["kind"], "subtitle")
        self.assertTrue(info["written"])
        cat, _ = load_documents(self.docs, "owner-c")
        got = answer_documents(cat, "会议改到周四")
        self.assertIsNotNone(got)
        self.assertIn("会议录音", got[1])


class SubtitleResearchEndToEnd(unittest.IsolatedAsyncioTestCase):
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
        source = self.root / "talk.srt"
        source.write_text("1\n00:00:01,000 --> 00:00:02,000\n预算三万元，周五前确认。\n", encoding="utf-8")
        convert_subtitles(source, self.owner, self.docs, doc_id="talk", title="会议录音", now=NOW)

    async def test_subtitle_page_answers_typed_document_question_without_network(self):
        r = research.Research(self.lab, archive_rag=True)
        r.document_dir = self.docs
        with patch("research.lookup", new_callable=AsyncMock) as remote:
            answer, _ = await r.answer(None, "查文档 预算", NOW, lambda *a: None, typed=True)
            self.assertIn("三万元", answer["text"])
            self.assertIn("第1页", answer["sources"])
            remote.assert_not_called()


if __name__ == "__main__":
    unittest.main()
