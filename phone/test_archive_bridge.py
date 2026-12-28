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

    def test_speech_recap_excludes_controls_current_query_and_other_speaker(self):
        def record(text, hour, active=True, question=False, value="recap"):
            row = self.lab.day.record(text, text, active, NOW.replace(hour=hour), speech_only=question, review=True)
            self.lab.day.apply_reviews(NOW, self.owner, {row.uid:(text, value, text if value=="recap" else "")})
            return row
        record("我把画纸收进柜子里了。", 7, False)
        record("我打算下午去看展览，顺便买点水果。", 10, False)
        record("我说了不相关的对话。", 11, False, True)
        record("这个方案还需要哪些工具？", 14, True, True)
        record("喂喂，你好呢。", 15, value="raw")
        record("斯克。", 16, value="raw")
        record("马斯克，退下吧。", 17, True, True, value="raw")
        current = record("之前聊了些什么？", 18, True, True)
        scope = dict(view="speech", start="2032-06-15T00:00", end="2032-06-16T00:00", exclude_uid=current.uid)
        bridge = ArchiveBridge(self.lab, self.owner)
        result = bridge.window(NOW, **scope)
        self.assertEqual([e.at.hour for e in result.evidence], [7, 10, 14])
        answer = research.archive_result(result, "口述")
        for term in ("画纸", "打算", "工具"):
            self.assertIn(term, answer["brief"])
        self.assertNotIn("…", answer["brief"])
        self.assertEqual(answer["sources"].count("voice/"), 3)
        single = bridge.window(NOW, **scope, focus="工具")
        self.assertEqual(len(single.evidence), 1)
        self.assertIsNone(bridge._read(self.owner, single.evidence[0].ref))
        self.assertFalse(ArchiveBridge(self.lab, self.other).window(NOW, **scope).evidence)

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

    def test_day_plan_diary_said_and_tasks(self):
        self.voice("晚上吃火锅，去南街那家。", "晚上吃火锅，去南街那家。")
        self.voice("算了，改吃麻食，去北门的陕西面馆。", "算了，改吃麻食，去北门的陕西面馆。", NOW + dt.timedelta(seconds=5))
        item, store = self.task("把白鹭项目的发票交给财务。", NOW + dt.timedelta(hours=2))
        self.lab.agent = SimpleNamespace(plan=store, lock=threading.Lock())
        bridge = ArchiveBridge(self.lab, self.owner)
        plan = bridge.ask("今天有什么安排", NOW)
        self.assertEqual(plan.status, "answered")
        self.assertEqual(plan.reason, "day_plan")
        self.assertIn("麻食", plan.text)
        self.assertNotIn("火锅", plan.text)  # corrected series: only the current plan
        self.assertIn("发票", plan.text)
        diary = bridge.ask("今天日记简介", NOW)
        self.assertEqual(diary.status, "answered")
        self.assertEqual(diary.reason, "diary_overview")
        self.assertIn("麻食", diary.text)
        said = bridge.ask("我今天说了什么", NOW)
        self.assertEqual(said.status, "answered")
        self.assertEqual(said.reason, "day_said")
        self.assertIn("火锅", said.text)
        self.assertIn("麻食", said.text)
        tasks = bridge.ask("今天有哪些待办", NOW)
        self.assertEqual(tasks.status, "answered")
        self.assertEqual(tasks.reason, "day_tasks")
        self.assertIn("财务", tasks.text)
        # Another day has no records; never invent an answer.
        other = bridge.ask("昨天有什么安排", NOW)
        self.assertEqual(other.status, "insufficient")
        # Variants of the same day question are routed too.
        for q in ("今天我有哪些安排", "今天有什么计划", "今天的日记", "今天有哪些任务"):
            res = bridge.ask(q, NOW)
            self.assertIn(res.status, ("answered", "insufficient"), q)
            self.assertNotEqual(res.reason, "no_evidence", q)

    def test_day_plan_without_explicit_plan_falls_back_to_diary_overview(self):
        # A diary with only ordinary notes has no explicit arrangement; the
        # router must not claim there is nothing at all, but show the overview.
        self.voice("今天在公园散步，看到很多花。", "今天在公园散步，看到很多花。")
        bridge = ArchiveBridge(self.lab, self.owner)
        res = bridge.ask("今天有什么安排", NOW)
        self.assertEqual(res.status, "answered")
        self.assertEqual(res.reason, "day_plan_overview")
        self.assertIn("没有明确的安排记录", res.text)
        # DayBook.overview() only includes explicit plans and AI-annotated
        # ordinary notes, so a plain note may leave the overview at
        # "暂无明确安排"; the answer must say so rather than inventing a plan.
        self.assertIn("日记简介", res.text)
        self.assertTrue(all(e.kind == "diary" for e in res.evidence))

    def test_day_question_detection(self):
        from archive_bridge import is_day_question

        for q in (
            "今天有什么安排", "今天日记简介", "我今天说了什么", "今天有哪些待办", "昨天有什么安排",
            "昨天我说了什么", "我昨天说了什么", "今天的事", "今天的计划是什么", "查一下今天的安排",
            "帮我看看今天有什么安排", "今天一天有什么安排", "今天的语音日记是什么",
            "昨天晚餐吃什么", "昨晚吃了什么", "我昨天答应过什么", "今天都干了什么",
        ):
            self.assertTrue(is_day_question(q), q)
        for q in ("今天天气怎么样", "我的手机号是多少", "备用钥匙在哪里", "你好",
                  "今天吃什么", "今天中午吃什么", "晚上吃什么好", "推荐吃什么"):
            self.assertFalse(is_day_question(q), q)

    def test_meal_suggestion_questions_stay_online(self):
        from archive_bridge import is_day_question

        # Future/advice meal questions are not archive lookups.
        for q in ("今天吃什么", "今天中午吃什么", "晚上吃什么好", "推荐吃什么"):
            self.assertFalse(is_day_question(q), q)
            res = ArchiveBridge(self.lab, self.owner).ask(q, NOW)
            if res is not None:
                self.assertNotIn(res.reason, ("day_meal", "day_said"), q)

    def test_day_alias_questions_are_routed(self):
        self.voice("晚上吃火锅，去南街那家。", "晚上吃火锅，去南街那家。")
        bridge = ArchiveBridge(self.lab, self.owner)
        for q in ("今天的事", "今天的计划是什么", "查一下今天的安排", "帮我看看今天有什么安排"):
            res = bridge.ask(q, NOW)
            self.assertIn(res.status, ("answered", "insufficient"), q)
            self.assertNotEqual(res.reason, "no_evidence", q)
        self.assertIn("火锅", bridge.ask("今天的事", NOW).text)
        # Yesterday's said-view works with and without the leading 我.
        yesterday = NOW - dt.timedelta(days=1)
        self.voice("昨天我去了图书馆。", "昨天我去了图书馆。", yesterday)
        for q in ("昨天我说了什么", "我昨天说了什么"):
            res = bridge.ask(q, NOW)
            self.assertEqual(res.reason, "day_said", q)
            self.assertIn("图书馆", res.text, q)

    def test_day_meal_promise_and_did_routes(self):
        yesterday = NOW - dt.timedelta(days=1)
        self.voice("晚上吃火锅，去南街那家。", "晚上吃火锅，去南街那家。", yesterday)
        self.voice("算了，改吃麻食，去北门的陕西面馆。", "算了，改吃麻食，去北门的陕西面馆。", yesterday + dt.timedelta(seconds=5))
        self.voice("我答应周末去帮小禾搬家。", "我答应周末去帮小禾搬家。", yesterday + dt.timedelta(seconds=10))
        bridge = ArchiveBridge(self.lab, self.owner)
        # Meal question for yesterday: current corrected arrangement only.
        meal = bridge.ask("昨天晚餐吃什么", NOW)
        self.assertEqual(meal.status, "answered")
        self.assertEqual(meal.reason, "day_meal")
        self.assertIn("麻食", meal.text)
        self.assertNotIn("火锅", meal.text)
        # "昨晚吃了什么" implies dinner.
        meal2 = bridge.ask("昨晚吃了什么", NOW)
        self.assertEqual(meal2.reason, "day_meal")
        self.assertIn("麻食", meal2.text)
        # No lunch record: abstain rather than invent.
        self.assertEqual(bridge.ask("昨天午餐吃的什么", NOW).reason, "day_meal")
        self.assertEqual(bridge.ask("昨天午餐吃的什么", NOW).status, "insufficient")
        # Promises: only the promise entry, not the meal plan.
        promise = bridge.ask("我昨天答应过什么", NOW)
        self.assertEqual(promise.status, "answered")
        self.assertEqual(promise.reason, "day_promise")
        self.assertIn("搬家", promise.text)
        self.assertNotIn("麻食", promise.text)
        # "今天都干了什么" lists today's speech (none today -> insufficient).
        self.assertEqual(bridge.ask("今天都干了什么", NOW).reason, "day_did")
        self.assertEqual(bridge.ask("今天都干了什么", NOW).status, "insufficient")

    def test_future_day_plan_and_tasks_route_locally(self):
        from archive_bridge import is_day_question
        from planner import Planner

        tomorrow = NOW + dt.timedelta(days=1)
        store = Planner(self.lab.memory.db.parent)
        store.add("明天上午十点开会。", tomorrow.replace(hour=10, minute=0), self.owner)
        store.add("后天去取快递。", (NOW + dt.timedelta(days=2)).replace(hour=9, minute=0), self.owner)
        self.lab.agent = SimpleNamespace(plan=store, lock=threading.Lock())
        bridge = ArchiveBridge(self.lab, self.owner)
        for q in ("明天有什么安排", "明天我要做什么", "明天有哪些待办", "明天有什么提醒"):
            res = bridge.ask(q, NOW)
            self.assertEqual(res.status, "answered", q)
            self.assertIn(res.reason, ("day_plan", "day_tasks"), q)
            self.assertIn("开会", res.text, q)
        after = bridge.ask("后天有什么安排", NOW)
        self.assertEqual(after.reason, "day_plan")
        self.assertIn("快递", after.text)
        # Future-day diary/said/meal questions are NOT local lookups.
        for q in ("明天日记简介", "明天我说了什么", "明天吃什么", "下周日记简介", "下周吃什么"):
            self.assertFalse(is_day_question(q), q)
        # Week questions are now local (this week / next week).
        for q in ("这周有什么安排", "下周有什么安排"):
            self.assertTrue(is_day_question(q), q)
        # A future day with nothing scheduled abstains rather than inventing.
        empty = bridge.ask("后天有哪些待办", NOW)
        self.assertIn(empty.status, ("answered", "insufficient"))
        # Same future-day phrasing without tasks at all -> insufficient, no diary fallback.
        bare = ArchiveBridge(self.lab, self.owner).ask("明天有什么安排", NOW + dt.timedelta(days=10))
        self.assertEqual(bare.status, "insufficient")
        self.assertEqual(bare.reason, "day_plan")

    def test_week_questions_span_the_week(self):
        from archive_bridge import is_day_question

        now = dt.datetime(2026, 12, 26, 18, 0)       # Saturday
        self.lab.day.record("上周一上午十点开会。", "上周一上午十点开会。", True, dt.datetime(2026, 12, 14, 10, 0))
        self.lab.day.record("上午十点开会。", "上午十点开会。", True, dt.datetime(2026, 12, 21, 10, 0))
        self.lab.day.record("下午三点开会。", "下午三点开会。", True, dt.datetime(2026, 12, 25, 15, 0))
        store = Planner(self.lab.memory.db.parent)
        store.add("下周一交报告。", dt.datetime(2026, 12, 28, 10, 0), self.owner)
        store.add("周三取快递。", dt.datetime(2026, 12, 23, 9, 0), self.owner)
        self.lab.agent = SimpleNamespace(plan=store, lock=threading.Lock())
        bridge = ArchiveBridge(self.lab, self.owner, days=7)
        for q in ("这周有什么安排", "下周有哪些待办", "上周做了什么", "这周说了什么"):
            self.assertTrue(is_day_question(q), q)
            res = bridge.ask(q, now)
            self.assertIsNotNone(res, q)
            self.assertEqual(res.status, "answered", q)
        week = bridge.ask("这周有什么安排", now)
        self.assertIn("上午十点开会", week.text)
        self.assertIn("下午三点开会", week.text)
        self.assertIn("12月21日", week.text)
        self.assertIn("取快递", week.text)
        self.assertNotIn("上周一", week.text)   # last week excluded
        self.assertNotIn("交报告", week.text)   # next week excluded
        nxt = bridge.ask("下周有哪些待办", now)
        self.assertIn("交报告", nxt.text)
        last = bridge.ask("上周做了什么", now)
        self.assertIn("12月14日", last.text)
        self.assertNotIn("12月21日", last.text)
        # Week + non-day rest is not hijacked; week + diary stays normal.
        for q in ("这周天气怎么样", "下周吃什么", "这周日记简介"):
            self.assertFalse(is_day_question(q), q)
        # With no records in a week, abstain rather than borrow another week.
        empty = bridge.ask("下周有什么安排", now + dt.timedelta(days=21))
        self.assertIn(empty.status, ("insufficient", "answered"))

    def test_explicit_date_questions_route_to_that_date(self):
        from archive_bridge import is_day_question

        # The router and the fixture must agree on what counts as "future".
        now = dt.datetime(2026, 12, 26, 18, 0)
        class FixtureDate(dt.date):
            @classmethod
            def today(cls):
                return now.date()

        clock = SimpleNamespace(**vars(dt))
        clock.date = FixtureDate
        self.enterContext(patch("archive_bridge.dt", clock))

        friday = dt.datetime(2026, 12, 18, 15, 0)
        wednesday = dt.datetime(2026, 12, 16, 10, 0)
        this_wednesday = dt.datetime(2026, 12, 23, 9, 0)
        self.lab.day.record("下午三点开会。", "下午三点开会。", True, friday)
        self.lab.day.record("去海边捡贝壳。", "去海边捡贝壳。", True, wednesday)
        self.lab.day.record("上午去医院复查。", "上午去医院复查。", True, this_wednesday)
        bridge = ArchiveBridge(self.lab, self.owner, days=7)
        # 8 days back is outside the 7-day window; the explicit date loads it.
        for q in ("上周五有什么安排", "12月18日有什么安排", "2026年12月18日有什么安排", "上周五说了什么"):
            self.assertTrue(is_day_question(q), q)
            res = bridge.ask(q, now)
            self.assertIsNotNone(res, q)
            self.assertEqual(res.status, "answered", q)
            self.assertIn("12月18日", res.text, q)
        for q in ("上周三说了什么", "12月16日说了什么"):
            self.assertTrue(is_day_question(q), q)
            res = bridge.ask(q, now)
            self.assertTrue(res is not None and res.status == "answered", q)
            self.assertIn("12月16日", res.text, q)
        # Bare weekday means this week's Wednesday.
        self.assertTrue(is_day_question("周三有什么安排"))
        res = bridge.ask("周三有什么安排", now)
        self.assertIsNotNone(res)
        self.assertEqual(res.status, "answered")
        self.assertIn("12月23日", res.text)
        # Date question with a non-local rest is not hijacked.
        for q in ("上周五天气怎么样", "12月24日提醒我开会", "上周五帮我写首诗"):
            self.assertFalse(is_day_question(q), q)
        # Future explicit date: plan questions route, diary/said stay normal.
        self.assertTrue(is_day_question("12月27日有什么安排"))
        self.assertFalse(is_day_question("12月27日日记简介"))

    def test_time_of_day_question_narrows_to_that_window(self):
        from archive_bridge import is_day_question

        today = NOW.date()
        self.lab.day.record("上午十点开会。", "上午十点开会。", True, dt.datetime.combine(today, dt.time(9, 0)))
        self.lab.day.record("下午三点开会。", "下午三点开会。", True, dt.datetime.combine(today, dt.time(15, 0)))
        self.lab.day.record("晚上七点开会。", "晚上七点开会。", True, dt.datetime.combine(today, dt.time(19, 0)))
        bridge = ArchiveBridge(self.lab, self.owner, days=7)
        for q in ("今天上午有什么安排", "今天下午有什么安排", "今天晚上有什么安排", "今天下午做了什么"):
            self.assertTrue(is_day_question(q), q)
            res = bridge.ask(q, NOW)
            self.assertIsNotNone(res, q)
            self.assertEqual(res.status, "answered", q)
        morning = bridge.ask("今天上午有什么安排", NOW)
        self.assertIn("上午十点开会", morning.text)
        self.assertNotIn("下午三点", morning.text)
        self.assertNotIn("晚上七点", morning.text)
        afternoon = bridge.ask("今天下午有什么安排", NOW)
        self.assertIn("下午三点开会", afternoon.text)
        self.assertNotIn("上午十点", afternoon.text)
        evening = bridge.ask("今天晚上有什么安排", NOW)
        self.assertIn("晚上七点开会", evening.text)
        # Empty window is honest, not the whole day.
        empty = bridge.ask("今天上午有什么安排", NOW + dt.timedelta(days=1))
        self.assertIn(empty.status, ("insufficient", "answered"))
        # Non-day questions with a time word are not hijacked.
        for q in ("今天上午天气怎么样", "今天上午吃什么", "明天下午提醒我开会"):
            self.assertFalse(is_day_question(q), q)
        # The whole-day question still shows all three.
        whole = bridge.ask("今天有什么安排", NOW)
        self.assertIn("上午十点", whole.text)
        self.assertIn("下午三点", whole.text)
        self.assertIn("晚上七点", whole.text)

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

    async def test_opt_in_day_question_is_local_and_never_calls_network(self):
        self.lab.day.record("晚上吃火锅，去南街那家。", "晚上吃火锅，去南街那家。", False, NOW + dt.timedelta(seconds=5))
        r = research.Research(self.lab, archive_rag=True)
        with patch("research.lookup", new_callable=AsyncMock) as remote:
            answer, _ = await self.ask(r, "今天有什么安排")
            remote.assert_not_called()
            self.assertIn("火锅", answer["text"])
            self.assertIn("voice/", answer["sources"])
        # Default off: an unknown day-plan phrase is not hijacked.
        plain = research.Research(self.lab)
        with patch("research.lookup", new_callable=AsyncMock) as remote:
            await self.ask(plain, "今天有什么安排")
            remote.assert_not_called()

    async def test_opt_in_day_aliases_are_local_without_network(self):
        self.lab.day.record("晚上吃火锅，去南街那家。", "晚上吃火锅，去南街那家。", False, NOW + dt.timedelta(seconds=5))
        r = research.Research(self.lab, archive_rag=True)
        with patch("research.lookup", new_callable=AsyncMock) as remote:
            for q in ("查记忆 今天的事", "今天的事", "今天的计划是什么", "查一下今天的安排", "帮我看看今天有什么安排"):
                answer, _ = await self.ask(r, q)
                self.assertIn("火锅", answer["text"], q)
                self.assertTrue(answer.get("private"), q)
            remote.assert_not_called()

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
