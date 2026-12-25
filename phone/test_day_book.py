import datetime as dt
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import day_book
import skills80
from test_skills80 import Response, choice


class Journal(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.owner = self.root / "fixture"
        self.owner.write_bytes(b"device A")
        self.book = day_book.DayBook(self.root, self.owner)
        self.now = dt.datetime(2026,12,21,17,5,2)
        # Portable unit tests only. Integration uses the actual Windows EFS provider.
        self.encoding = patch("day_book.encrypted")
        self.encoding.start()
        self.addCleanup(self.encoding.stop)

    def add(self, text, active=False):
        self.now += dt.timedelta(seconds=1)
        return self.book.record(text, text, active, self.now)

    def ask(self, q):
        return self.book.answer(q, self.now)

    def test_rewake_after_half_hour_and_restart(self):
        self.add("晚上吃火锅。")
        self.assertIn("火锅", self.ask("晚上吃什么？"))
        row = self.add("算了，改吃麻食。", True)
        self.assertEqual(self.book.confirm(row, "改吃麻食"), "好，晚上改吃麻食。")
        self.now += dt.timedelta(minutes=30)
        self.book = day_book.DayBook(self.root,self.owner)
        self.assertTrue(self.ask("晚上吃什么来着？").startswith("麻食"))
        self.assertNotIn("火锅", self.book.page(self.now)["summary"])
        self.assertNotIn("麻食", self.ask("我刚才说了什么"))
        self.add("晚上不吃了。")
        self.assertIn("取消", self.ask("今晚吃啥"))
        self.assertFalse(self.book.today(self.now))

    def test_no_unearned_certainty(self):
        for text in ["他说明天吃鱼", "如果晚上吃饺子", "晚上吃饭吗", "别人说晚上吃粉", "晚上要不要吃面", "明天晚上吃饭"]:
            self.add(text)
        self.assertIsNone(self.ask("晚饭吃什么"))
        self.add("今天晚上可能吃火锅")
        self.assertIn("还没定",self.ask("今晚吃什么"))
        self.add("我今天晚上想吃麻省")
        self.assertIn("麻食",self.ask("晚上吃啥"))
        self.assertEqual(self.ask("我刚才说了什么")[-2:], "麻省")

    def test_header_directory_before_raw_limited_reads(self):
        for i in range(25):
            self.add(f"无关内容 {i}")
        self.add("下午三点去车站")
        row = self.add("晚上吃面")
        path = self.book.path(self.now)
        self.assertEqual(path.name, "2026_12_21.txt")
        lines = path.read_text(encoding="utf8").splitlines()
        self.assertIn("晚餐吃面",lines[1])
        self.assertLess(lines.index(day_book.MARK.strip()),len(lines)-1)
        with patch.object(self.book,"original",wraps=self.book.original) as read:
            first = self.book.page(self.now)
            self.assertEqual(len(first["entries"]),12)
            self.assertEqual(len(self.book.page(self.now, first["before"])["entries"]),12)
            self.assertIn("车站",self.ask("今天有什么安排"))
            read.assert_not_called()
            self.assertIn("车站",self.ask("查一下车站的记录"))
            self.assertEqual(read.call_count,1)
            self.assertIn("吃面",self.ask("晚上吃啥"))
            self.assertEqual(read.call_count,2)
            self.assertEqual(read.call_args.args[-1].uid, row.uid)

    def test_day_summary_then_time_lookup(self):
        self.add("去取纸箱")
        self.now += dt.timedelta(minutes=11)
        self.add("晚饭吃面")
        with patch.object(self.book,"original",wraps=self.book.original) as read:
            self.assertIn("面",self.ask("今天的日记简介"))
            read.assert_not_called()
            self.assertIn("纸箱",self.ask("2026年12月21日下午5点05分我说了什么"))
            self.assertEqual(read.call_count,1)
            self.assertNotIn("纸箱",self.ask("昨天17:05的记录"))
            self.assertEqual(read.call_count,1)
        self.assertIn("核对",self.ask("12月32号的日记简介"))

    def test_archive_keeps_exact_text_and_separates_devices(self):
        text = "语音 | 测试\n原始时间轴\n不执行"
        row = self.add(text)
        self.assertEqual(self.book.page(self.now, uid=row.uid)["raw"],text)
        self.owner.write_bytes(b"device B")
        self.assertEqual(self.book.page(self.now)["entries"],[])
        with self.assertRaises(ValueError):
            self.book.page(self.now, uid=row.uid)

    def test_failed_write_preserves_old_book(self):
        self.add("早餐吃面包")
        with patch("day_book.encrypted",side_effect=OSError()):
            self.assertRaises(OSError,self.add,"中午吃面")
        self.assertEqual(len(list(self.book.path(self.now).parent.iterdir())),1)
        self.assertIn("面包",self.ask("早上吃什么"))
        self.assertIsNone(self.ask("中午吃什么"))

    def test_midnight_and_late_ai(self):
        first = self.add("晚上吃火锅")
        self.add("改吃麻食",True)
        self.book.annotate(self.now,first.uid,("待定","火锅","火锅"))
        self.now += dt.timedelta(days=1)
        self.assertIsNone(self.ask("晚上吃什么"))
        self.assertTrue(self.ask("昨天晚饭吃什么").startswith("麻食"))

    def test_commitment_is_only_a_suggestion(self):
        self.add("我答应给同事回电话")
        self.add("我答应给同事回电话")
        self.assertEqual(len(self.book.today(self.now)),1)
        self.assertIn("待确认",self.ask("今天有什么待办"))
        self.assertIsNone(self.ask("提醒我今晚吃饭"))

    def test_when_did_i_say_that(self):
        self.add("晚上吃火锅")
        self.now += dt.timedelta(minutes=17)
        self.add("改吃麻食",True)
        self.now += dt.timedelta(minutes=30)
        sources = []
        self.assertIn("麻食",self.book.answer("我晚上吃的什么？",self.now,sources))
        self.book.record("马斯克，我晚上吃的什么","我晚上吃的什么",True,self.now,speech_only=True)
        query = day_book.SourceTimes.followup
        for prompt in ["我刚才什么时候说的？","我刚刚是几点说的","那句话是我什么时候说的呀","我什么时候说的这句话","后来呢"]:
            reply = query(prompt,self.now,sources[0])
            self.assertIn("下午5:22",reply)
            self.assertNotIn("5:52",reply)
        self.assertIn("5:05",query("最早呢",self.now,sources[0]))
        self.assertIsNone(query("现在几点了",self.now,sources[0]))
        self.assertIsNone(query("明天几点开会",self.now,sources[0]))
        self.assertIn("哪件事",query("我刚才什么时候说的",self.now,None))
        self.assertIn("哪件事",query("什么时候说的",self.now+dt.timedelta(minutes=6),sources[0]))

    def test_keyword_reference_and_previous_date(self):
        self.add("车站在修路")
        self.now += dt.timedelta(days=1)
        sources = []
        self.assertIn("修路",self.book.answer("昨天查一下车站的记录",self.now,sources))
        reply = day_book.SourceTimes.followup("那我是什么时候说的",self.now,sources[0])
        self.assertIn("12月21日下午5:05",reply)

    def test_active_exit_and_cancellation(self):
        self.add("晚饭吃鱼")
        self.book.record("马斯克，晚上吃啥", "晚上吃啥", True, self.now, speech_only=True)
        self.add("算了", True)
        self.assertIn("取消",self.ask("晚饭吃什么"))

    def test_later_keywords_only_retrieve_one_source(self):
        raw = "关于现场的细节这边需要重新整理和反复核对之后再记录一个紫色信封"
        r = self.add(raw)
        self.book.annotate(self.now,r.uid,("日常","重新整理","紫色信封"))
        self.assertIn("紫色信封",self.ask("关于信封的原话"))

    def test_guarded_annotation_rejects_late_plan_and_ungrounded_title(self):
        first = self.add("晚上吃火锅")
        self.add("改吃麻食", True)
        # Late AI for the old火锅 row must not override the newer human plan.
        result = self.book.annotate_guarded(self.now, first.uid, ("待定", "火锅", "火锅"))
        self.assertEqual(result, {"applied": False, "reason": "late_plan"})
        self.assertTrue(self.ask("晚上吃什么").startswith("麻食"))
        # A title that does not appear in the original text is rejected.
        later = self.add("今天去公园散步")
        result = self.book.annotate_guarded(self.now, later.uid, ("安排", "不存在的标题", "无关"))
        self.assertEqual(result["applied"], False)
        self.assertEqual(result["reason"], "title_not_in_raw")
        # A grounded annotation with no later human plan applies.
        result = self.book.annotate_guarded(self.now, later.uid, ("安排", "公园散步", "公园"))
        self.assertEqual(result, {"applied": True, "reason": "applied"})
        rows, _ = self.book.directory(self.book.path(self.now))
        target = next(r for r in rows if r.uid == later.uid)
        self.assertEqual(target.source, "AI")
        self.assertEqual(target.title, "公园散步")
        # Re-annotating an already-AI row is refused (no rewrite).
        again = self.book.annotate_guarded(self.now, later.uid, ("安排", "公园散步", "公园"))
        self.assertFalse(again["applied"])
        self.assertEqual(again["reason"], "not_found_or_already_annotated")


class BackgroundIndex(unittest.IsolatedAsyncioTestCase):
    async def test_bounded_jobs_are_independent_of_wake_and_respect_modes(self):
        import asyncio
        from bridge import Lab
        from types import SimpleNamespace
        from unittest.mock import Mock
        lab = SimpleNamespace(day=Mock(), phone=SimpleNamespace(generation=2), key="fixture",
                              index_jobs=set(), index_slots=asyncio.Semaphore(2), stop=asyncio.Event(),
                              cloud_session=Mock(), note=Mock(), usage=Mock())
        row = SimpleNamespace(uid="test",title="测试")
        now = dt.datetime.now()
        release = asyncio.Event()
        entered = asyncio.Event()
        active = 0
        peak = 0

        async def slow(*args):
            nonlocal active, peak
            active += 1
            peak = max(peak,active)
            if active==2:
                entered.set()
            await release.wait()
            active -= 1
            return "日常","测试","测试"

        with patch("skills80.organize",side_effect=slow) as organize:
            for mode in (b"assist/3",b"assist-auto/3",b"talk/2",b"assist/2",b"record"):
                Lab.enqueue_index(lab,mode,row,"测试",now)
            Lab.enqueue_index(lab,b"assist-ai/3",SimpleNamespace(title="未提取"),"跳过",now)
            self.assertFalse(lab.index_jobs)
            for i in range(28):
                Lab.enqueue_index(lab,b"assist-ai/3" if i%2 else b"assist-both/3",row,"测试",now)
            self.assertEqual(len(lab.index_jobs),26)
            await asyncio.wait_for(entered.wait(),3)
            self.assertEqual(organize.call_count,2)
            release.set()
            await asyncio.gather(*lab.index_jobs)
            self.assertEqual(peak,2)
            # S4: production annotation goes through the guarded write path.
            self.assertEqual(lab.day.annotate_guarded.call_count,26)
            self.assertFalse(lab.index_jobs)
            Lab.enqueue_index(lab,b"assist-ai/3",row,"测试",now)
            lab.phone.generation += 1
            await asyncio.gather(*lab.index_jobs)
            self.assertEqual(organize.call_count,26)

    async def test_model_is_confined_to_current_clip_and_cannot_call_tools(self):
        text = "我想去书店看看"
        for obj, ok in [(dict(kind="待定",title="去书店",tags=["书店"]),True),
                        (dict(kind="安排",title="去书店",tags=["书店"]),False),
                        (dict(kind="日常",title="去书店",tags=["车站"]),False),
                        (dict(action="remind",title="去书店"),False)]:
            with patch("aiohttp.ClientSession.post",return_value=Response({"choices":[choice(obj)]})) as post:
                import aiohttp
                async with aiohttp.ClientSession() as client:
                    result = await skills80.organize(client,"test",text,None,None)
                self.assertEqual(bool(result),ok)
                self.assertEqual(post.call_count,1)
                messages = post.call_args.kwargs["json"]["messages"]
                self.assertEqual(len(messages),2)
                self.assertEqual(messages[-1]["content"],text)
