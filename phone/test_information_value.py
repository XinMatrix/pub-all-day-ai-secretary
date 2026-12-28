"""Synthetic records only. No authenticated service, device or personal file."""
import asyncio
import datetime as dt
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from archive_bridge import ArchiveBridge
from day_book import DayBook
from information_value import Session, assess, validate
from memory_layers import read_day

NOW = dt.datetime(2031, 1, 3, 12)


class ValueTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        phone = root / "phone"
        phone.write_bytes(b"synthetic")
        storage = patch("day_book.encrypted")
        storage.start()
        self.addCleanup(storage.stop)
        self.day = DayBook(root, phone)
        self.path = self.day.path(NOW)
        self.owner = self.path.parent.name
        self.lab = SimpleNamespace(day=self.day, phone=SimpleNamespace(generation=1), stop=asyncio.Event(),
                                   index_jobs=set(), key="fixture", usage=Mock(), note=Mock(), cloud_session=Mock(),
                                   agent=None, memory=None)
        self.session = Session(self.lab, None)

    def put(self, text, speaker="self"):
        row = self.day.record(text, text, False, NOW, review=True)
        return row, self.session.add(row, text, NOW, speaker)

    def speech(self):
        return ArchiveBridge(self.lab, self.owner).window(NOW, "speech", "2031-01-03T00:00", "2031-01-04T00:00")

    async def test_filter_all_routes_keep_originals(self):
        noise = "这里是一段很长的没有实际信息的临时环境试音"
        source = "喂喂，门票在包里。"
        with patch("information_value.assess", AsyncMock(return_value={
                1:("raw",""), 2:("memory","门票在包里。"), 3:("recap","不去了。")})):
            row, _ = self.put(noise)
            mixed, result = self.put(source)
            self.put("不去了。")
            self.assertFalse(self.speech().evidence)
            await self.session.worker
        self.assertEqual((await result)[0], "memory")
        self.assertEqual(self.day.page(NOW, uid=row.uid)["raw"], noise)
        self.assertEqual(self.day.page(NOW, uid=mixed.uid)["raw"], source)
        self.assertNotIn(noise, self.day.page(NOW)["summary"])
        self.assertIn("不去了", self.day.page(NOW)["summary"])
        self.assertEqual({e.excerpt for e in self.speech().evidence}, {"不去了。", "门票在包里。"})
        self.assertEqual([t.row.quote for t in read_day(self.day, self.owner, self.path, NOW.date(), None)], ["门票在包里。"])
        self.assertFalse(self.day.annotate_guarded(NOW, row.uid, ("日常",noise,[]))["applied"])

    async def test_wait_then_link_and_context_isolation(self):
        votes = AsyncMock(side_effect=[{1:("wait","")}, {1:("memory","纸袋在"),2:("memory","车里")}])
        with patch("information_value.assess", votes):
            self.put("纸袋在")
            await self.session.worker
            self.assertFalse(self.speech().evidence)
            self.put("车里")
            await self.session.worker
        self.assertEqual(len(self.speech().evidence), 2)
        self.assertEqual([entry["text"] for entry in votes.await_args.args[2]], ["纸袋在", "车里"])
        self.assertFalse(Session(self.lab, None).context)

    async def test_disconnect_and_service_failure_are_not_permission_to_save(self):
        with patch("information_value.assess", side_effect=OSError):
            _, f = self.put("断线时的片段")
            await self.session.worker
            self.assertEqual(await f, ("wait",""))
            self.assertFalse(self.speech().evidence)
        with patch("information_value.assess", AsyncMock()) as mocked:
            self.put("另一人的片段","different")
            self.put("验证码 123456")
            self.lab.phone.generation += 1
            self.put("配对已改变")
            mocked.assert_not_awaited()
        self.assertFalse(self.speech().evidence)

    async def test_independent_votes_and_adjudication(self):
        votes = AsyncMock(side_effect=[{1:("wait","")},{1:("memory","去")},{1:("recap","去")}])
        with patch("skills80.completion", votes):
            result = await assess(None, "fixture", [{"id":1,"text":"去"}], [1], None, None)
        self.assertEqual(result[1], ("recap","去"))
        a,b,c = [call.args[2]["messages"][-1]["content"] for call in votes.await_args_list]
        self.assertEqual(a,b)
        self.assertIn("proposal", c)

    def test_group_validity(self):
        def check(parts):
            item = dict(value="memory", parts=parts)
            msg = {"finish_reason":"stop","message":{"content":json.dumps(dict(items=[item]))}}
            return validate(msg,{1:"钥匙在",2:"抽屉"})
        good = [dict(id=1, quote="钥匙在"),dict(id=2, quote="抽屉")]
        self.assertEqual(check(good)[1][0],"memory")
        self.assertEqual(check([good[0],dict(id=2, quote="车里")])[1][0],"wait")
        for invalid in (good[:1], good+[good[0]], [good[0], dict(id=3,quote="抽屉")]):
            with self.assertRaises(ValueError):
                check(invalid)
