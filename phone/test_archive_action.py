"""S2/S13 tests: AI-decided generic local archive lookup (no fixed phrase list)."""

import asyncio
import collections
import datetime as dt
import json
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import research
import web_answer as web
from action_audit import AuditLog, verify_chain
from archive_bridge import ArchiveBridge
from bridge import Lab, token_counts
from day_book import DayBook
from memory_store import MemoryStore
from planner import Planner
from skills80 import parse
from test_skills80 import choice

NOW = dt.datetime(2032, 6, 15, 18, 0)


class ArchiveActionParse(unittest.TestCase):
    def test_freeform_query_round_trips(self):
        for q in ("今天要干啥", "一会要干嘛", "那份合同里写了什么", "我之前说过什么"):
            got = parse(choice(dict(action="archive", query=q)), q, False, 1800000000)
            self.assertEqual(got, {"action": "archive", "query": q})
        for bad in (dict(action="archive"), dict(action="archive", query=""),
                    dict(action="archive", query="  "), dict(action="archive", query=7),
                    dict(action="archive", query="x", terms=["a"]), dict(action="archive", query="x" * 500)):
            with self.assertRaises(ValueError):
                parse(choice(bad), "x", False, 1800000000)
        # Passive/ambient extraction may never select a retrieval action.
        with self.assertRaises(ValueError):
            parse(choice(dict(action="archive", query="x")), "x", True, 1800000000)


class LocalLookupTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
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
        self.lab.day.record("下午三点开会。", "下午三点开会。", True, NOW)
        store = Planner(self.root / "store")
        store.add("交季度报告", NOW + dt.timedelta(hours=1), self.owner)
        self.lab.agent = SimpleNamespace(plan=store, lock=threading.Lock())
        self.r = research.Research(self.lab, archive_rag=True)
        self.docs = self.root / "documents"
        (self.docs / self.owner).mkdir(parents=True)
        (self.docs / self.owner / "contract.json").write_text(json.dumps({
            "title": "采购合同", "at": "2032-06-15T18:00:00",
            "pages": [{"page": 1, "text": "设计费三万元，周五前付款。"}],
        }, ensure_ascii=False), encoding="utf-8")
        self.r.document_dir = self.docs

    async def test_model_query_answers_locally_without_network(self):
        # The model may hand over any wording; the computer does the lookup.
        for q in ("今天有什么安排", "今天有哪些待办", "下午三点开会"):
            with patch("research.lookup", new_callable=AsyncMock) as remote:
                got = await asyncio.to_thread(self.r.local_lookup, q, NOW + dt.timedelta(hours=2))
                self.assertIsNotNone(got, q)
                self.assertEqual(got["action"], "result")
                self.assertTrue(got.get("private"))
                remote.assert_not_called()
        got = await asyncio.to_thread(self.r.local_lookup, "今天有什么安排", NOW + dt.timedelta(hours=2))
        self.assertIn("开会", got["text"])
        self.assertIn("[voice/", got["sources"])

    async def test_document_question_falls_back_to_pages(self):
        with patch("research.lookup", new_callable=AsyncMock) as remote:
            got = await asyncio.to_thread(self.r.local_lookup, "设计费是多少", NOW)
            self.assertIsNotNone(got)
            self.assertIn("三万元", got["text"])
            self.assertIn("采购合同", got["sources"])
            remote.assert_not_called()

    async def test_unknown_question_abstains_and_secret_is_blocked(self):
        with patch("research.lookup", new_callable=AsyncMock) as remote:
            got = await asyncio.to_thread(self.r.local_lookup, "宇宙的终极答案是什么", NOW)
            self.assertIsNone(got)
            self.assertIsNone(await asyncio.to_thread(self.r.local_lookup, "我的银行卡密码是多少", NOW))
            self.assertIsNone(await asyncio.to_thread(self.r.local_lookup, "   ", NOW))
            remote.assert_not_called()


class RunTaskArchive(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.audit_path = self.root / "tools.jsonl"

    async def test_run_task_archive_calls_local_lookup_and_audits_counts_only(self):
        calls = []

        class FakeResearch:
            def local_lookup(self, prompt, now):
                calls.append(prompt)
                return {"action": "result", "private": True, "text": "本地答案",
                        "sources": "[voice/voice-1@1 · 2032-06-15 18:00:00]"}

        desk = SimpleNamespace(audit=AuditLog(self.audit_path), execute=AsyncMock())
        lab = SimpleNamespace(research=FakeResearch(), desk=desk, secretary=None,
                              operations=collections.Counter(), note=Mock())
        got = await Lab.run_task(lab, dict(action="archive", query="今天要干啥"))
        self.assertEqual(calls, ["今天要干啥"])
        self.assertTrue(got["private"])
        self.assertEqual(got["text"], "本地答案")
        self.assertIn("voice-1", got["sources"])
        desk.execute.assert_not_called()
        rows = AuditLog(self.audit_path).read()
        self.assertEqual([(r["action"], r["outcome"]) for r in rows], [("archive", "result")])
        self.assertEqual(rows[0]["reason"], "local_search")
        raw = self.audit_path.read_text(encoding="utf-8")
        self.assertNotIn("今天要干啥", raw)
        self.assertTrue(verify_chain(self.audit_path)["ok"])

    async def test_run_task_archive_without_research_abstains(self):
        desk = SimpleNamespace(audit=None, execute=AsyncMock())
        lab = SimpleNamespace(research=None, desk=desk, secretary=None,
                              operations=collections.Counter(), note=Mock())
        got = await Lab.run_task(lab, dict(action="archive", query="今天要干啥"))
        self.assertEqual(got["action"], "result")
        self.assertTrue(got["private"])
        self.assertIn("没有查到", got["text"])


if __name__ == "__main__":
    unittest.main()
