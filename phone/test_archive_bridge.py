"""Opt-in bridge tests. Synthetic data only; no network, no real archive."""

import asyncio
import datetime as dt
import os
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import research
import web_answer as web
from archive_bridge import ArchiveBridge
from bridge import token_counts
from day_book import DayBook
from memory_store import MemoryStore
from planner import Planner

NOW = dt.datetime(2032, 6, 15, 18, 0)


def identity(phone):
    return research.owner_id(phone)


class BridgeTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        phone = SimpleNamespace(file=self.root / "phone.pub")
        phone.file.write_bytes(b"synthetic")
        self.storage = patch("day_book.encrypted")
        self.storage.start()
        self.addCleanup(self.storage.stop)
        self.lab = SimpleNamespace(
            day=DayBook(self.root, phone.file),
            phone=phone,
            memory=MemoryStore(self.root / "store"),
            agent=None,
        )
        self.owner = identity(phone)
        self.other = "another-device"

    def memory(self, text, owner=None, source="manual", **extra):
        import hashlib

        item = dict(
            id=hashlib.md5((text + str(extra)).encode()).hexdigest(),
            text=text,
            confirmed=int(NOW.timestamp() * 1000),
            source=source,
            revision=1,
            **extra,
        )
        self.lab.memory.save(item, owner or self.owner)
        return item

    def voice(self, raw, prompt, now=NOW):
        return self.lab.day.record(raw, prompt, False, now)

    def task(self, text, when=None, owner=None):
        store = Planner(self.lab.memory.db.parent)
        item = store.add(text, when or NOW + dt.timedelta(hours=1), owner or self.owner)
        return item, store

    def test_voice_memory_and_task_cross_source(self):
        self.voice("晚上吃火锅，去南街那家。", "晚上吃火锅，去南街那家。")
        self.voice("算了，改吃麻食，去北门的陕西面馆。", "算了，改吃麻食，去北门的陕西面馆。", NOW + dt.timedelta(seconds=5))
        self.memory("我对花生过敏，点菜要避开花生酱。")
        item, store = self.task("去药房取爷爷的降压药。")
        self.lab.agent = SimpleNamespace(plan=store, lock=threading.Lock())
        bridge = ArchiveBridge(self.lab, self.owner)
        result = bridge.ask("晚餐改吃什么了，点菜要避开什么？", NOW)
        self.assertIsNotNone(result)
        self.assertEqual(result.status, "answered")
        text = result.text
        self.assertIn("麻食", text)
        self.assertIn("花生", text)
        self.assertTrue(result.evidence)
        self.assertLessEqual(len(result.evidence), 3)
        for item in result.evidence:
            self.assertIn(item.cite(), result.text)
        kinds = {e.kind for e in result.evidence}
        self.assertIn("voice", kinds)
        self.assertIn("memory", kinds)
        # Original time is preserved and the superseded plan is labelled old.
        self.assertTrue(any("旧版本" in e.cite() for e in result.evidence))

    def test_other_owner_is_invisible_and_memory_owner_checked(self):
        self.voice("我的备用钥匙放在玄关抽屉。", "我的备用钥匙放在玄关抽屉。")
        self.memory("备用钥匙在邻居家。", owner=self.other)
        item, store = self.task("归还图书", owner=self.other)
        self.lab.agent = SimpleNamespace(plan=store, lock=threading.Lock())
        bridge = ArchiveBridge(self.lab, self.owner)
        result = bridge.ask("备用钥匙在哪里？", NOW)
        self.assertIsNotNone(result)
        self.assertNotIn("邻居家", result.text)
        self.assertIn("玄关", result.text)
        self.assertNotIn("归还图书", result.text)
        # The other owner sees only their own memory, never this owner's voice.
        other_bridge = ArchiveBridge(self.lab, self.other)
        other = other_bridge.ask("备用钥匙在哪里？", NOW)
        self.assertIsNotNone(other)
        self.assertIn("邻居家", other.text)
        self.assertNotIn("玄关", other.text)
        # Direct read with the wrong owner fails closed.
        self.assertIsNone(bridge._read(self.other, "memory-" + self.memory("隔离记录", owner=self.other)["id"]))

    def test_sensitive_records_are_not_indexed(self):
        self.memory("我的手机号是13800000000，密码是abc123。")
        self.memory("备用钥匙放在玄关抽屉。")
        bridge = ArchiveBridge(self.lab, self.owner)
        result = bridge.ask("手机号是多少", NOW)
        self.assertTrue(result is None or "13800000000" not in result.text)
        self.assertTrue(result is None or result.status != "answered")
        ok = bridge.ask("备用钥匙放在哪里", NOW)
        self.assertIn("玄关", ok.text)

    def test_deleted_or_changed_memory_fails_closed(self):
        item = self.memory("备用钥匙放在玄关抽屉。")
        bridge = ArchiveBridge(self.lab, self.owner)
        # Delete the authoritative memory after the snapshot was taken.
        store = self.lab.memory
        with patch.object(bridge, "_load", wraps=bridge._load):
            records = bridge._load(NOW)
            self.assertIn("memory-" + item["id"], records)
        store.forget(item)
        result = bridge.ask("备用钥匙放在哪里", NOW)
        self.assertTrue(result is None or result.status != "answered")

    def test_done_task_status_and_due(self):
        item, store = self.task("把白鹭项目的发票交给财务。", NOW + dt.timedelta(hours=2))
        store.change(item, "close", NOW)
        self.lab.agent = SimpleNamespace(plan=store, lock=threading.Lock())
        bridge = ArchiveBridge(self.lab, self.owner)
        result = bridge.ask("白鹭项目的发票交给谁", NOW)
        self.assertIsNotNone(result)
        self.assertEqual(result.status, "answered")
        self.assertIn("已完成", result.text)
        self.assertIn("财务", result.text)

    def test_no_data_returns_none(self):
        bridge = ArchiveBridge(self.lab, self.owner)
        self.assertIsNone(bridge.ask("备用钥匙在哪里", NOW))

    def test_days_and_question_validation(self):
        with self.assertRaises(ValueError):
            ArchiveBridge(self.lab, self.owner, days=0)
        bridge = ArchiveBridge(self.lab, self.owner)
        with self.assertRaises(ValueError):
            bridge.ask("", NOW)
        with self.assertRaises(ValueError):
            bridge.ask("钥匙", dt.datetime.now(dt.timezone.utc))

    def test_voice_record_original_time(self):
        row = self.voice("晚上吃火锅，去南街那家。", "晚上吃火锅，去南街那家。")
        bridge = ArchiveBridge(self.lab, self.owner)
        record = bridge._read(self.owner, "voice-%s-%s" % (NOW.strftime("%Y%m%d"), row.uid))
        self.assertIsNotNone(record)
        self.assertEqual(record.at, NOW)
        self.assertEqual(record.said_at, NOW)
        self.assertEqual(record.kind, "voice")
        self.assertEqual(record.owner, self.owner)


class ResearchOptIn(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        phone = SimpleNamespace(file=self.root / "phone.pub")
        phone.file.write_bytes(b"synthetic")
        self.storage = patch("day_book.encrypted")
        self.storage.start()
        self.addCleanup(self.storage.stop)
        self.lab = SimpleNamespace(
            day=DayBook(self.root, phone.file),
            phone=phone,
            memory=MemoryStore(self.root / "store"),
            agent=None,
            key="fixture",
            usage=Mock(),
            totals={},
        )
        self.lab.day.record("备用钥匙放在玄关抽屉。", "备用钥匙放在玄关抽屉。", False, NOW)

    async def ask(self, research_obj, q):
        return await research_obj.answer(None, q, NOW, token_counts, typed=True)

    async def test_default_does_not_use_archive_rag(self):
        r = research.Research(self.lab)
        self.assertFalse(r.archive_rag)
        with patch("archive_bridge.ArchiveBridge.ask") as bridge:
            answer, _ = await self.ask(r, "查记忆 备用钥匙")
            bridge.assert_not_called()
            self.assertIn("玄关", answer["text"])

    async def test_opt_in_uses_archive_rag_and_never_calls_network(self):
        r = research.Research(self.lab, archive_rag=True)
        self.assertTrue(r.archive_rag)
        with patch("research.lookup", new_callable=AsyncMock) as remote:
            answer, _ = await self.ask(r, "查记忆 备用钥匙")
            remote.assert_not_called()
            self.assertIn("玄关", answer["text"])
            self.assertIn("voice/", answer["sources"])

    async def test_opt_in_empty_falls_back_to_old_path(self):
        r = research.Research(self.lab, archive_rag=True)
        with patch.object(research.Research, "archive_answer", return_value=None) as bridge:
            answer, _ = await self.ask(r, "查记忆 备用钥匙")
            bridge.assert_called_once()
            self.assertIn("玄关", answer["text"])

    async def test_opt_in_insufficient_is_authoritative(self):
        # With records present, an evidence-first abstain must not be bypassed
        # by the older keyword retriever.
        r = research.Research(self.lab, archive_rag=True)
        from archive_rag import Result

        abstain = Result("insufficient", "没有查到可核对的记录。", reason="no_evidence")
        with patch.object(research.Research, "archive_answer", return_value=abstain):
            answer, _ = await self.ask(r, "查记忆 备用钥匙")
            self.assertIn("没有查到", answer["text"])
            self.assertEqual(answer["sources"], "")

    async def test_sensitive_query_is_still_rejected_before_bridge(self):
        r = research.Research(self.lab, archive_rag=True)
        with patch.object(research.Research, "archive_answer") as bridge:
            answer, _ = await self.ask(r, "查记忆 我的手机号是13800000000")
            bridge.assert_not_called()
            self.assertIn("敏感", answer["text"])

    async def test_opt_in_conflict_returns_clarify_without_network(self):
        # Same asked fact with two different values and no correction link:
        # archive_rag must ask instead of choosing, and never call the network.
        self.lab.day.record(
            "蓝色自行车停在地面东侧的 C07 车位，车锁换了新的。",
            "蓝色自行车停在地面东侧的 C07 车位，车锁换了新的。",
            False,
            NOW + dt.timedelta(seconds=10),
        )
        self.lab.memory.save(
            dict(
                id="b" * 32,
                text="蓝色自行车停在地下一层的 B12 车位。",
                confirmed=int(NOW.timestamp() * 1000),
                source="manual",
                revision=1,
            ),
            research.owner_id(self.lab.phone),
        )
        r = research.Research(self.lab, archive_rag=True)
        with patch("research.lookup", new_callable=AsyncMock) as remote:
            answer, _ = await self.ask(r, "查记忆 蓝色自行车停在哪个车位")
            remote.assert_not_called()
            self.assertIn("不一致", answer["text"])


if __name__ == "__main__":
    unittest.main()
