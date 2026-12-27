"""Paired, synthetic records only. No account or live network required."""
import collections
import datetime as dt
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from day_book import DayBook
from research import Research
from skills80 import reason
from test_skills80 import Response, choice


class MemoryBasis(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        phone = SimpleNamespace(file=self.root / "device")
        phone.file.write_bytes(b"fixture")
        self.day = DayBook(self.root, phone.file)
        self.lab = SimpleNamespace(phone=phone, day=self.day, memory=None, agent=None,
                                   operations=collections.Counter(), desk=None)
        self.r = self.lab.research = Research(self.lab, archive_rag=True)
        self.addCleanup(self.r.close_archive_index)
        self.now = dt.datetime(2031, 4, 12, 12)
        provider = patch("day_book.encrypted")
        provider.start()
        self.addCleanup(provider.stop)

    def say(self, text, offset=-1):
        return self.day.record(text, text, False, self.now + dt.timedelta(seconds=offset))

    def ask(self, text):
        return self.r.memory_basis(text, self.now)

    async def test_cross_day_implicit_voice_and_typed(self):
        a = self.say("我姐姐叫林禾。", -86400)
        b = self.say("我姐姐在厦门。", -4)
        query = "林禾现在在哪儿？"
        task = dict(action="archive", view="facts", query="林禾", field="位置")
        with patch("aiohttp.ClientSession.post", return_value=Response(dict(choices=[choice(task)]))):
            import aiohttp
            async with aiohttp.ClientSession() as client:
                decision = await reason(client, "test", [{"role":"user","content":query}],
                                        False, None, None, stamp=self.now, voice=True)
        self.assertEqual(decision, task)
        reply = self.r.local_lookup(decision["query"], self.now, scope=decision)
        self.assertIn("林禾在厦门", reply["brief"])
        self.assertIn("当时", reply["basis"]["summary"])
        self.assertIn("姐姐", reply["basis"]["summary"])
        self.assertEqual(len(reply["basis"]["entries"]), 2)
        for row in (a, b):
            self.assertIn(row.uid, reply["sources"])
        direct, _ = await self.r.answer(None, query, self.now, None, typed=True)
        self.assertEqual(direct, reply)
        self.assertTrue(reply["private"])
        self.assertNotIn("voice/", reply["brief"])
        self.assertEqual(len(self.day.directory(self.day.path(self.now.date()))[0]), 1)

    def test_spoken_order_and_same_day(self):
        self.say("我的妹妹在泉州。", -90)
        self.say("我妹妹的名字是唐悦。", -30)
        result = self.ask("唐悦在哪儿")
        self.assertIn("泉州", result["brief"])
        self.assertEqual(len(result["basis"]["entries"]), 2)

    def test_reverse_and_property_types(self):
        self.say("余青是我的教练", -100)
        self.say("我的教练住在青岛", -12)
        self.say("我教练在济南工作", -11)
        self.say("我教练喜欢爬山", -9)
        for query, value in (("余青住在哪儿", "青岛"), ("余青在哪里工作", "济南"),
                             ("余青喜欢什么", "爬山"), ("我的教练叫什么", "余青")):
            self.assertIn(value, self.ask(query)["brief"])
        self.assertIn("没有查到", self.ask("余青在哪")["brief"])

    def test_competing_people_and_paired_owner(self):
        self.say("我的同事叫周文", -60)
        self.say("我同事叫余晴", -50)
        self.say("我同事在苏州", -10)
        got = self.ask("周文在哪")
        self.assertIn("哪一位", got["brief"])
        self.assertNotIn("苏州", json.dumps(got, ensure_ascii=False))
        self.lab.phone.file.write_bytes(b"new-device")
        self.assertIsNone(self.ask("周文在哪"))

    def test_name_collision(self):
        self.say("我表哥叫刘雨", -90)
        self.say("刘雨是我导师", -40)
        self.say("我导师在广州")
        self.assertIn("哪一位", self.ask("刘雨在哪里")["text"])

    def test_locations_and_retraction(self):
        self.say("我弟弟叫周桐", -200)
        self.say("我弟弟在南京", -100)
        self.say("周桐现在在合肥", -20)
        self.assertIn("合肥", self.ask("我弟弟现在在哪")["brief"])
        self.say("周桐不在合肥了")
        self.assertIn("无法确认", self.ask("周桐在哪儿")["brief"])

    def test_do_not_join_questions_uncertainty_or_actions(self):
        self.say("我的导师叫杜林", -500)
        for n, raw in enumerate(["听说我导师在南通", "我的导师在看书", "我导师在西安吗？", "如果我导师在宁波",
                                 "他在成都", "我导师不在三亚", "他告诉我，导师在上海", "我同学在北京"]):
            self.say(raw, -40 + n)
        self.assertIn("没有查到", self.ask("杜林在哪")["brief"])
        self.assertIsNone(self.ask("如果杜林在上海，我该怎么做？"))
        self.assertIsNone(self.ask("他在哪儿"))
        self.r.archive_rag = False
        self.assertIsNone(self.ask("杜林在哪"))

    def test_existing_indexed_role_and_named_preference(self):
        from diary_index import DiaryIndex
        from research import owner_id
        import os
        if os.name != "nt":
            self.skipTest("Windows archive")
        index = DiaryIndex(self.day, owner_id(self.lab.phone))
        for kind, value, field in [("person", "领队", "关系"), ("preference", "钢琴", "乐器")]:
            text = "记一下，林瑶的" + field + "是" + value
            row = self.say(text)
            index.append(self.now - dt.timedelta(seconds=1), row.uid, text,
                         fact=dict(subject="林瑶", field=field, value=value, kind=kind))
        got = self.r.local_lookup("领队", self.now, scope=dict(view="facts", field="乐器"))
        self.assertIn("钢琴", got["text"])
        self.assertEqual(len(got["basis"]["entries"]), 2)
        self.assertIn("领队", got["basis"]["entries"][1]["quote"])

    def test_old_and_unrelated_data_do_not_leak(self):
        self.say("我姐姐叫陆琪", -10 * 86400)
        self.say("我的姐姐在昆明")
        self.assertIsNone(self.ask("陆琪在哪儿"))
        self.assertIsNone(self.ask("陆祺在哪儿"))

    def test_work_and_occupation_followups_with_original_evidence(self):
        a = self.say("我妹叫唐悦。", -65)
        b = self.say("他现在在泉州上班。", -57)
        c = self.say("唐悦是一名会计。", -49)
        where = self.ask("唐悦在哪")
        self.assertIn("在泉州上班", where["brief"])
        self.assertIn("没有查到现在", where["brief"])
        self.assertIn("理解为唐悦", where["basis"]["summary"])
        self.assertEqual(where["basis"]["entries"][1]["quote"], "他现在在泉州上班。")
        self.assertIn(a.uid, where["sources"])
        self.assertIn(b.uid, where["sources"])
        self.assertIn("泉州", self.ask("我妹在哪儿上班")["brief"])
        for query in ("唐悦的职业是什么", "唐悦是做什么的", "我妹做什么工作"):
            got = self.ask(query)
            self.assertIn("会计", got["brief"])
            self.assertIn(c.uid, got["sources"])
            self.assertNotIn(b.uid, got["sources"])
        self.assertIn("没有查到", self.ask("唐悦住哪儿")["brief"])

    def test_short_focus_and_display(self):
        from memory_basis import Focus
        f = Focus()
        f.observe("我表姐叫夏棠", self.now)
        f.observe("他在南昌工作", self.now)
        self.assertEqual(f.display("他在南昌工作"), "她在南昌工作")
        f.observe("夏棠是谁？", self.now, asking=True)
        self.assertEqual(f.observe("那他在哪？", self.now, asking=True), ("夏棠", "位置"))
        self.assertEqual(f.display("那他在哪？"), "那她在哪？")
        self.assertEqual(f.observe("他的职业是什么？", self.now, asking=True), ("夏棠", "职业"))
        self.assertEqual(f.observe("她在哪？", self.now + dt.timedelta(seconds=91), asking=True), ("", "位置"))
        f.observe("我同事叫林禾", self.now)
        self.assertEqual(f.display("他在泉州"), "他在泉州")
        f.observe("我弟弟叫杜林", self.now)
        self.assertEqual(f.display("她在大连"), "他在大连")
        f.observe("我姐叫夏棠，我弟叫杜林", self.now)
        self.assertEqual(f.observe("他在哪？", self.now, asking=True), ("", "位置"))

    def test_do_not_bridge_unrelated_or_stale_subjects(self):
        self.say("我姐姐叫许宁", -250)
        self.say("他在厦门上班", -110)
        self.say("我的表弟叫沈青", -90)
        self.say("接下来谈谈另一件事", -86)
        self.say("他在北京工作", -84)
        self.say("我的表妹叫周文", -70)
        self.say("如果她在扬州上班", -65)
        for name in ("许宁", "沈青", "周文"):
            self.assertIn("没有查到", self.ask(name+"在哪里工作")["brief"])

    def test_withdrawn_pronoun_and_homophone(self):
        self.say("我弟弟叫林禾", -70)
        self.say("她在扬州上班", -65)
        self.say("他不在扬州上班了", -30)
        self.assertIn("无法确认", self.ask("林禾在哪里工作")["brief"])
        from memory_basis import same_sound
        if same_sound("林禾", "林河"):
            self.assertIn("确认", self.ask("林河是谁")["brief"])
            self.say("我的同事叫林河", -20)
            self.assertIn("同事", self.ask("林河是谁")["brief"])
            self.assertNotIn("弟弟", self.ask("林河是谁")["brief"])

    def test_role_variants_and_single_utterance(self):
        first = self.say("我姐姐的名字叫黎星。", -70)
        second = self.say("我姐现在在成都上班，她是工程师。", -60)
        for query, answer in (("黎星在哪个城市工作", "成都"), ("我姐姐是做什么工作的", "工程师"),
                              ("黎星是干嘛的", "工程师")):
            with self.subTest(query=query):
                got = self.ask(query)
                self.assertIn(answer, got["brief"])
                for row in (first, second):
                    self.assertIn(row.uid, got["sources"])
        self.assertIn("没有查到", self.ask("黎星住哪里")["brief"])

    def test_merged_clip_then_split_and_corrections(self):
        first = self.say("我哥叫周寻，他在绍兴当老师。", -35)
        self.assertIn("绍兴", self.ask("周寻在哪儿上班")["brief"])
        got = self.ask("我哥哥做什么工作的")
        self.assertIn("老师", got["brief"])
        self.assertEqual(len(got["basis"]["entries"]), 1)
        self.assertIn(first.uid, got["sources"])
        self.assertNotIn("绍兴当老师", self.ask("周寻在哪")["brief"])
        self.say("他现在在南昌工作。", -20)
        self.assertIn("南昌", self.ask("我哥哥在哪里工作")["brief"])

    def test_separate_people_and_ambiguous_role(self):
        self.say("我哥哥叫季安。", -80)
        self.say("我哥叫季川。", -75)
        self.say("我哥在台州上班。", -70)
        self.assertIn("哪一位", self.ask("季安在哪儿上班")["brief"])
        self.say("我表姐叫梁宁，我表弟叫陆海。", -60)
        self.say("他在漳州工作。", -58)
        for name in ("梁宁", "陆海"):
            self.assertNotIn("漳州", self.ask(name+"在哪儿上班")["brief"])

    def test_same_sentence_then_omitted_subject(self):
        raw = "我姑姑叫陆遥，她现在在大连上班，是一名会计。"
        self.say(raw, -25)
        for query, value in (("陆遥在哪上班", "大连"), ("陆遥的职业是什么", "会计")):
            got = self.ask(query)
            self.assertIn(value, got["brief"])
            self.assertEqual(got["basis"]["entries"][0]["quote"], raw)
        self.say("她的职业是审计师。", -21)
        self.assertIn("审计师", self.ask("陆遥干什么工作")["brief"])

    def test_guarded_job_and_location(self):
        self.say("我妹妹叫陆欢", -90)
        for n, raw in enumerate(("陆欢是个好学生", "陆欢是老师吗？", "陆欢是个热心人",
                                 "据说陆欢在西宁当教师", "陆欢在公司当面解释", "陆欢在工作吗")):
            self.say(raw, -60+n)
        for ask in ("陆欢什么职业", "陆欢在哪"):
            self.assertIn("没有查到", self.ask(ask)["brief"])

    def test_short_followup_and_refocus(self):
        from memory_basis import Focus
        f = Focus()
        for text, answer in (("沈湘是谁", None), ("那，她在哪里上班？", ("沈湘", "工作地点")),
                             ("那职业呢", ("沈湘", "职业")), ("工作地点呢", ("沈湘", "工作地点")),
                             ("贾明是谁", None), ("他做什么工作的", ("贾明", "职业")),
                             ("换个话题", None), ("她在哪", ("", "位置"))):
            with self.subTest(text=text):
                self.assertEqual(f.observe(text, self.now, asking=True), answer)
        self.assertIsNone(self.ask("那职业呢"))
        f.observe("杨凡是谁", self.now, asking=True)
        self.assertFalse(f.observe("什么工作", self.now+dt.timedelta(seconds=92), asking=True)
                         and f.subject)

    def test_role_correction_does_not_change_identity(self):
        self.say("我弟叫成安", -60)
        self.say("他是教师", -54)
        self.say("我弟弟不是教师", -40)
        self.assertIn("无法确认", self.ask("成安做什么工作")["brief"])
        self.assertIn("弟弟", self.ask("成安是谁")["brief"])
        self.say("成安现在的职业是摄影师", -24)
        self.assertIn("摄影师", self.ask("我弟的职业是什么")["brief"])
        self.say("成安不是我弟", -7)
        self.assertIn("更正", self.ask("成安是谁")["brief"])

    def test_ambiguous_conversation_never_silently_assigns_an_attribute(self):
        self.say("我姐叫费晴", -30)
        self.say("我姐和我哥在商量明天的行程", -26)
        self.say("他在兰州当工程师", -20)
        self.assertNotIn("兰州", self.ask("费晴在哪上班")["brief"])
        self.assertNotIn("工程师", self.ask("费晴是什么职业")["brief"])

    def test_missing_punctuation_and_past_occupation(self):
        raw = "我的表妹叫许茵她现在在嘉兴上班"
        self.say(raw, -60)
        self.say("许茵在兰州当过护士", -22)
        got = self.ask("许茵在哪工作")
        self.assertIn("嘉兴", got["brief"])
        self.assertEqual(got["basis"]["entries"][0]["quote"], raw)
        self.assertIn("没有查到", self.ask("许茵做什么工作")["brief"])

    def test_work_tenure_and_qualified_job_preserve_sources(self):
        identity = self.say("我哥哥叫郁川，他现在在福建上班。", -42)
        tenure = self.say("郁川在福建已经上班一年多了。", -25)
        raw = "他是那边的安全员，工地的。"
        job = self.say(raw, -11)
        for q in ("我哥是干什么的", "郁川的职业是什么"):
            got = self.ask(q)
            self.assertIn("安全员", got["brief"])
            self.assertNotIn("那边的", got["brief"])
            self.assertIn("工地", got["brief"])
            self.assertIn("理解为郁川", got["basis"]["summary"])
            self.assertIn(raw, [entry["quote"] for entry in got["basis"]["entries"]])
            for r in (identity, tenure, job):
                self.assertIn(r.uid, got["sources"])
        self.assertIn("福建", self.ask("郁川在哪里工作")["brief"])
        self.assertNotIn("工地", self.ask("郁川住哪儿")["brief"])

    def test_tenure_forms_and_workplace_modifiers(self):
        self.say("我的表妹叫唐竹", -80)
        for i, (where, job, expected) in enumerate((
                ("唐竹在海口工作了两年半", "她是医院的护士", "护士"),
                ("唐竹已经在桂林上班3个月了", "她是那里的设计师", "设计师"),
                ("唐竹在泉州工作快半年了", "她是当地的一名会计", "会计"))):
            self.say(where, -70+i*10)
            self.say(job, -66+i*10)
            with self.subTest(where=where):
                self.assertIn(expected, self.ask("唐竹做什么工作")["brief"])
                self.assertIn(where.split("在")[-1][:2], self.ask("唐竹在哪工作")["brief"])

    def test_work_history_guards(self):
        self.say("我弟叫云帆", -80)
        for i, raw in enumerate(("云帆是朋友的老师", "云帆是同事的助理", "云帆想当厂里的技术员",
                                 "他可能是那里的保安员", "听说他是医院的医生", "他曾经在南京工作两年",
                                 "云帆已经不在青岛上班了", "云帆是隔壁的店员吗？")):
            self.say(raw, -75+i*5)
        for query in ("云帆是什么职业", "云帆在哪儿工作"):
            self.assertIn("没有查到", self.ask(query)["brief"])

    def test_new_person_after_tenure_and_retraction(self):
        self.say("我哥叫祁浩。", -90)
        self.say("我同事叫罗青。", -81)
        self.say("罗青在无锡工作了一年多。", -70)
        self.say("她是那儿的工程师。", -66)
        self.assertNotIn("工程师", self.ask("祁浩做什么工作")["brief"])
        self.assertIn("工程师", self.ask("罗青做什么工作")["brief"])
        self.say("罗青不是那儿的工程师。", -50)
        self.assertNotIn("工程师", self.ask("罗青做什么工作")["brief"])
        self.assertIn("同事", self.ask("罗青是谁")["brief"])

    def test_job_afterthought_without_punctuation_and_next_pronoun(self):
        self.say("我妹妹叫许婉", -26)
        self.say("她是这边的管理员仓库的", -18)
        self.say("她喜欢看书", -10)
        self.assertIn("仓库的管理员", self.ask("我妹是什么职业")["brief"])
        self.assertIn("看书", self.ask("许婉喜欢什么")["brief"])

    def test_possessive_relation_still_not_a_profession(self):
        self.say("陶青是我的老师", -20)
        self.assertIn("没有查到", self.ask("陶青的职业是什么")["brief"])
