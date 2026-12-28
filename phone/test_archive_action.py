"""S2/S13 tests: AI-decided generic local archive lookup (no fixed phrase list)."""

import asyncio
import collections
import datetime as dt
import json
import tempfile
import threading
import time
import struct
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import research
import voice_turn
import web_answer as web
from action_audit import AuditLog, verify_chain
from archive_bridge import ArchiveBridge
from bridge import FRAME, Lab, token_counts
from identity import init
from test_skills80 import Response
from day_book import DayBook
from memory_store import MemoryStore
from planner import Planner
from skills80 import parse
from test_skills80 import choice

NOW = dt.datetime(2032, 6, 15, 18, 0)


class ArchiveActionParse(unittest.TestCase):
    def test_closed_read_only_filters(self):
        valid = dict(action="archive", query="安排", view="plans",
                     start="2032-06-15T00:00", end="2032-06-16T00:00")
        self.assertEqual(parse(choice(valid), "今天要干啥", False, 1800000000), valid)
        for change in (dict(owner="else"), dict(path="else"), dict(view="write"),
                       dict(view="catalog"), dict(slot="早餐"), dict(start="2032-06-15T00:00Z"),
                       dict(end=valid["start"]), dict(start="2032-02-30T12:00"),
                       dict(end="2033-06-16T00:00"), dict(view=[])):
            with self.assertRaises(ValueError):
                parse(choice({**valid, **change}), "测试", False, 1800000000)
        with self.assertRaises(ValueError):
            parse(choice(valid), "测试", True, 1800000000)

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

    async def test_linked_view_rechecks_imported_people_pages_and_tasks(self):
        from relations_source import RelationsStore
        from diary_index import DiaryIndex
        store = self.r.relations = RelationsStore(self.root/"links", self.owner)
        store.add_person("海青",aliases=("小海",),note="插画师")
        raw="海青惯用青绿色"
        row=self.lab.day.record(raw,raw,True,NOW,annotated=True)
        DiaryIndex(self.lab.day,self.owner).append(NOW,row.uid,raw,
            fact=dict(subject="海青",field="配色",value="青绿色",kind="preference"))
        self.lab.agent.plan.add("海青审插画",NOW,self.owner)
        self.lab.agent.plan.add("海青的另一份报价",NOW,"other")
        path=self.docs/self.owner/"price.txt"
        path.write_text("海青设计费用为五千元",encoding="utf8")
        ask=lambda: self.r.local_lookup("小海",NOW,scope=dict(view="related"))
        reply=ask()
        for word in ("海青","插画师","五千","审插画","青绿色"):
            self.assertIn(word,reply["text"])
        for tag in ("task/","doc/","voice/","relation/"):
            self.assertIn(tag,reply["sources"])
        self.assertNotIn("另一份报价",reply["text"])
        path.write_text("海青设计费用改为九千元",encoding="utf8")
        self.assertIn("九千",ask()["text"])
        self.assertNotIn("五千",ask()["text"])
        path.unlink()
        self.assertNotIn("doc/",ask()["sources"])
        store.path.unlink()
        self.assertIsNone(ask())
        self.assertIsNone(self.r.local_lookup("小海",NOW,scope=dict(view="facts")))

    async def test_calendar_views_ignore_wording_and_use_due_not_creation(self):
        scope = dict(view="plans", start="2032-06-15T00:00", end="2032-06-16T00:00")
        self.lab.agent.plan.add("他人事项", NOW, "another-phone")
        self.lab.agent.plan.add("明天的事", NOW + dt.timedelta(hours=6), self.owner)
        with patch("archive_bridge.ArchiveBridge._route", side_effect=AssertionError), \
                patch("research.lookup", new_callable=AsyncMock) as remote:
            for q in ("今天要干啥", "今天有什么安排", "任意措辞"):
                got = self.r.local_lookup(q, NOW, scope=scope)
                self.assertTrue(got["private"])
                self.assertIn("开会", got["text"])
                self.assertIn("交季度报告", got["text"])
                self.assertNotIn("他人事项", got["text"])
                self.assertNotIn("明天的事", got["text"])
                self.assertIn("task/", got["sources"])
            later = dict(scope, start="2032-06-15T18:01")
            got = self.r.local_lookup("一会儿", NOW, scope=later)
            self.assertNotIn("开会", got["text"])
            self.assertIn("交季度报告", got["text"])
            self.assertIsNone(self.r.local_lookup("设计费", NOW, scope=dict(scope, view="promises")))
            remote.assert_not_called()

    async def test_views_preserve_types_corrections_and_owner(self):
        from relations_source import RelationsStore
        self.r.relations = RelationsStore(self.root / "relations", self.owner)
        self.r.relations.add_item("钥匙", "合成抽屉", aliases=("金属片",))
        location = self.r.local_lookup("金属片", NOW, scope=dict(view="items"))
        self.assertIn("合成抽屉", location["text"])
        self.r.relations = RelationsStore(self.root / "relations", "different-owner")
        self.assertIsNone(self.r.local_lookup("金属片", NOW, scope=dict(view="items")))
        scope = dict(start="2032-06-15T00:00", end="2032-06-16T00:00")
        for offset, text in enumerate(("晚上吃面", "改吃饺子", "我答应整理清单"), 1):
            self.lab.day.record(text, text, True, NOW + dt.timedelta(minutes=offset))
        for view, expected in (("tasks", "交季度报告"), ("promises", "整理清单"),
                               ("diary", "饺子"), ("meals", "饺子")):
            got = self.r.local_lookup("主题", NOW, scope=dict(scope, view=view))
            self.assertIn(expected, got["text"], view)
            self.assertNotIn("晚上吃面", got["text"], view)
        self.assertIsNone(self.r.local_lookup("主题", NOW, scope=dict(scope, view="meals", slot="早餐")))

    async def test_sources_followups_and_closed_views(self):
        refs = []
        scope = dict(view="activity", start="2032-06-15T00:00", end="2032-06-16T00:00")
        got = self.r.local_lookup("忙啥", NOW, scope=scope, refs=refs)
        self.assertIn("开会", got["text"])
        self.assertEqual(refs[0].last, NOW)
        self.assertNotIn("季度报告", got["text"])
        got = self.r.local_lookup("合同", NOW, scope=dict(view="documents"))
        self.assertIn("三万元", got["text"])
        self.assertIsNone(self.r.local_lookup("无关文件", NOW, scope=dict(view="documents")))
        got = self.r.local_lookup("有哪些", NOW, scope=dict(view="catalog"))
        self.assertIn("采购合同", got["text"])
        self.assertNotIn("三万元", got["text"])
        self.assertIsNone(self.r.local_lookup("密码", NOW, scope=dict(view="catalog")))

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

    async def voice_pair(self, words, actions, passive=0):
        init(self.root, "192.168.10.20")
        lab = Lab(self.root, "fixture")
        lab.metrics = dict(frames=0, segments=0, lost=0, db=-96, gap_ms=0, replies=0, saved=0, asr_ms=0)
        lab.archive = Mock()
        lab.archive.save.return_value = self.root / "synthetic"
        lab.research = self.r
        lab.day = self.lab.day
        lab.phone = self.lab.phone
        total = len(words)
        words = iter(words)
        prompts, answers = [], []
        ready = asyncio.Event()

        def post(url, **kw):
            if "json" not in kw:
                return Response(dict(text=next(words)))
            # Address classification precedes the archive planner. It has its own
            # schema and must never consume the next scripted archive answer.
            if kw["json"]["messages"][0]["content"] == voice_turn.RULES:
                return Response(dict(choices=[choice(dict(recipient="assistant", scope="direct",
                                                          kind="request", say=""))]))
            prompts.append(kw["json"]["messages"])
            action = actions[len(prompts)-1]
            return Response(dict(choices=[choice(action)]))

        class Input:
            seq = 0

            async def readexactly(self, size):
                if self.seq and self.seq % 10 == 0:
                    await asyncio.wait_for(ready.wait(), 4)
                    ready.clear()
                    if self.seq == 10 * total:
                        raise asyncio.IncompleteReadError(b"", size)
                # Longer voice scenarios must respect the real 10 Hz frame rate.
                if total > 2:
                    await asyncio.sleep(.1)
                self.seq += 1
                pcm = struct.pack("<h", 4200)*1600 if (self.seq-1)%10 < 2 else bytes(FRAME)
                return struct.pack(">I", self.seq) + pcm

        class Output:
            def write(self, packet):
                msg = json.loads(packet)
                if "spoken" in msg and 0 < msg.get("clip_id", 0) <= passive:
                    ready.set()
                if "assistant" in msg:
                    answers.append(msg["assistant"])
                    ready.set()

            async def drain(self):
                pass

        with patch("aiohttp.ClientSession.post", side_effect=post), patch("cloud_link.local_proxy", return_value=None):
            with self.assertRaises(asyncio.IncompleteReadError):
                await lab.stream(Input(), Output(), True, time.monotonic(), True, True, True, b"assist/4")
        self.assertEqual(len(prompts), len(actions))
        return lab, prompts, answers

    async def test_layered_wake_immediate_pronoun_without_chat_model(self):
        self.r.long_memory = True
        words = ["我堂姐叫辛夏。", "她在南昌工作。", "已经工作两年半了。", "是一名设计师。",
                 "马斯克，她是做什么的？", "她在哪上班？", "工作多久了？"]
        _, prompts, answers = await self.voice_pair(words, [], passive=4)
        self.assertFalse(prompts)
        self.assertEqual(len(answers), 3)
        for answer, term in zip(answers, ("设计师", "南昌", "两年半")):
            self.assertIn(term, answer["brief"])
            self.assertTrue(answer["private"])
            self.assertIn("[voice/voice-", answer["sources"])

    async def test_voice_workplace_duration_then_followup_job(self):
        words = ["我哥叫程朗，他现在在安徽上班。", "程朗在安徽已经上班一年多了。",
                 "他是那边的检验员，车间的。", "马斯克，我哥是谁？", "那他是做什么的？", "他现在在哪？"]
        actions = [dict(action="archive", view="facts", query=q) for q in ("我哥", "他", "他")]
        lab, prompts, answers = await self.voice_pair(words, actions, passive=3)
        self.assertEqual(len(answers), 3)
        self.assertIn("程朗", answers[0]["brief"])
        self.assertIn("检验员", answers[1]["brief"])
        self.assertIn("安徽", answers[2]["brief"])
        self.assertIn("没有查到现在", answers[2]["brief"])
        self.assertIn(words[2], [e["quote"] for e in answers[1]["basis"]["entries"]])
        self.assertNotIn("检验员", json.dumps(prompts, ensure_ascii=False))

    async def test_passive_introduction_to_active_short_questions(self):
        words = ["我姐叫何岚。", "他现在在洛阳上班。", "何岚是设计师。",
                 "马斯克，何岚是谁？", "那，她在哪上班？", "职业呢？"]
        actions = [dict(action="archive", view="facts", query=q) for q in ("何岚", "她", "职业")]
        lab, prompts, answers = await self.voice_pair(words, actions, passive=3)
        self.assertEqual(len(answers), 3)
        for answer, expected in zip(answers, ("姐姐", "洛阳", "设计师")):
            self.assertIn(expected, answer["brief"])
            self.assertEqual(answer["basis"]["entries"][0]["quote"], words[0])
        self.assertEqual(answers[1]["basis"]["entries"][1]["quote"], words[1])
        self.assertEqual(answers[2]["basis"]["entries"][1]["quote"], words[2])
        self.assertNotIn("洛阳", json.dumps(prompts, ensure_ascii=False))
        self.assertEqual(lab.operations["archive"], 3)

    async def test_person_voice_followups_keep_local_evidence(self):
        now = dt.datetime.now()
        records = []
        for i, raw in enumerate(("我妹妹叫余晴。", "他现在在湖州上班。", "余晴是一名会计。")):
            records.append(self.lab.day.record(raw, raw, False, now-dt.timedelta(seconds=30-5*i)))
        words = ["马斯克，余晴是谁？", "那他在哪？", "他的职业是什么？", "在哪里上班？", "那职业呢？"]
        actions = [dict(action="archive", view="facts", query="余晴")]
        actions += [dict(action="archive", view="facts", query="他")] * (len(words)-1)
        lab, prompts, answers = await self.voice_pair(words, actions)
        self.assertEqual(len(answers), len(words))
        for i, expected in enumerate(("妹妹", "湖州", "会计", "湖州", "会计")):
            with self.subTest(i=i):
                self.assertIn(expected, answers[i]["brief"])
                self.assertTrue(answers[i]["private"])
                self.assertIn(records[0].uid, answers[i]["sources"])
                if i:
                    self.assertIn(records[1 if i % 2 else 2].uid, answers[i]["sources"])
        self.assertEqual(lab.operations["archive"], len(words))
        self.assertNotIn("湖州", json.dumps(prompts, ensure_ascii=False))
        self.assertNotIn(records[0].uid, json.dumps(prompts, ensure_ascii=False))

    async def test_voice_uses_one_model_decision_and_never_sends_evidence_back(self):
        now = dt.datetime.now()
        self.lab.agent.plan.add("虚构的内部事项", now, self.owner)
        date = now.replace(hour=0, minute=0, second=0, microsecond=0)
        actions = [dict(action="archive", view="plans", query="查安排",
                        start=(date + dt.timedelta(days=i)).isoformat(timespec="minutes"),
                        end=(date + dt.timedelta(days=i+1)).isoformat(timespec="minutes")) for i in range(2)]
        lab, prompts, answers = await self.voice_pair(["马斯克，今天有什么安排", "那明天呢"], actions)
        self.assertIn("虚构的内部事项", answers[0]["text"])
        self.assertNotIn("虚构的内部事项", answers[1]["text"])
        self.assertTrue(all(a["private"] for a in answers))
        self.assertNotIn("虚构的内部事项", json.dumps(prompts, ensure_ascii=False))
        self.assertEqual(lab.operations["archive"], 2)

    async def test_voice_labels_and_recalls_next_day_without_reminder(self):
        date = dt.date.today() + dt.timedelta(days=1)
        change = dict(op="add",what="取车",day=date.isoformat(),when="明天",time="下午")
        query = dict(action="archive",query="日程",view="plans",start=date.isoformat()+"T00:00",
                     end=(date+dt.timedelta(days=1)).isoformat()+"T00:00")
        lab, prompts, answers = await self.voice_pair(["马斯克，明天下午取车", "明天我有事吗"],
                                                      [dict(action="schedule", changes=[change]),query])
        self.assertEqual(lab.operations["schedule"], 1)
        self.assertEqual(lab.operations["remind"], 0)
        self.assertIn("取车", answers[1]["text"])
        self.assertNotIn("取车", json.dumps(prompts[1], ensure_ascii=False))

    async def test_voice_remembers_relationship_locally_without_replaying_value(self):
        fact = dict(subject="小景",kind="person",field="关系",value="校友")
        lab, prompts, answers = await self.voice_pair(
            ["马斯克，记一下，小景是我的校友", "我的校友是谁"],
            [dict(action="remember",tags=["校友"],fact=fact),dict(action="archive",view="facts",query="校友")])
        self.assertEqual(answers[0]["action"],"remember")
        self.assertIn("小景", answers[1]["text"])
        self.assertNotIn("小景",json.dumps(prompts[1],ensure_ascii=False))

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
