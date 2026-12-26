"""Synthetic, owner-isolated diary acceptance tests. No microphone or API access."""
import asyncio
import collections
import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from bridge import Lab
from day_book import DayBook
from diary_index import DiaryIndex
from relations_source import RelationsStore
from research import Research, owner_id
from skills80 import organize, parse, reason
from test_skills80 import choice, Response

NOW = dt.datetime(2026, 12, 26, 9, 0)


def plan(op, what, day="", time="", when="", **kw):
    return dict(op=op, what=what, day=day, time=time, when=when, **kw)


def window(date, view="plans", **kw):
    start = dt.datetime.fromisoformat(date)
    return dict(view=view, start=start.isoformat(timespec="minutes"),
                end=(start + dt.timedelta(days=1)).isoformat(timespec="minutes")) | kw


class DiaryScenarios(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.phone = SimpleNamespace(file=self.root/"phone.pub")
        self.phone.file.write_bytes(b"fixture-a")
        self.owner = owner_id(self.phone)
        self.day = DayBook(self.root, self.phone.file)
        self.index = DiaryIndex(self.day, self.owner)
        self.lab = SimpleNamespace(day=self.day, phone=self.phone, operations=collections.Counter(),
                                   memory=None, agent=None, note=Mock())
        self.lab.research = Research(self.lab, archive_rag=True)
        self.r = self.lab.research
        self.addCleanup(self.r.close_archive_index)
        self.r.relations = RelationsStore(self.root/"relations", self.owner)
        self.r.archive_index_dir = self.root/"index"
        self.enc = patch("day_book.encrypted")
        self.enc.start()
        self.addCleanup(self.enc.stop)
        self.now = NOW

    def get(self, date, view="plans", **kw):
        out = self.r.local_lookup("任意说法", self.now, scope=window(date, view, **kw))
        if out:
            self.assertTrue(out["private"])
            self.assertIn("voice/", out["sources"])
        return out["text"].split("\n")[0] if out else ""

    def put(self, text, *ops, fact=None, ambient=False):
        self.now += dt.timedelta(seconds=1)
        self.row = self.day.record(text, text, not ambient, self.now, annotated=True)
        return self.index.append(self.now, self.row.uid, text, plans=list(ops), fact=fact, ambient=ambient)

    def fact(self, person, field, value, kind):
        self.put(f"记一下，{person}的{field}是{value}",
                 fact=dict(subject=person, field=field, value=value, kind=kind))

    def test_cross_year_two_events_change_then_cancel(self):
        self.put("周二约牧青对账，周四取镜片", plan("add", "约牧青对账", "2026-12-29", "14:20", "周二"),
                 plan("add", "取镜片", "2026-12-31", "上午", "周四"))
        self.assertIn("对账", self.get("2026-12-26", "speech"))
        self.assertNotIn("对账", self.get("2026-12-26"))
        self.assertIn("14:20", self.get("2026-12-29"))
        self.put("牧青改到周五", plan("move", "牧青", "2027-01-01", "", "周五"))
        self.assertFalse(self.get("2026-12-29"))
        self.assertIn("14:20", self.get("2027-01-01"))
        self.assertIn("镜片", self.get("2026-12-31"))
        self.assertFalse(self.get("2027-01-01", focus="镜片"))
        self.put("取消对账", plan("cancel", "对账"))
        self.assertFalse(self.get("2027-01-01"))
        self.assertIn("镜片", self.get("2026-12-31"))
        text, refs = self.index.history("牧青")
        self.assertIn("改到周五", text)
        self.assertIn("取消对账", text)
        self.assertEqual(refs.count("voice/"), 3)

    def test_linked_revisions_roundtrip(self):
        import reminder_plan as rp
        raw="下午两点审图，提前一小时提醒"
        row=self.day.record(raw,raw,True,self.now,annotated=True)
        event=int(self.now.replace(hour=14).timestamp()*1000)
        req=dict(text="审图",event=event,lead=3600,level="important")
        alarm=rp.link(self.index,self.now,row,raw,req)
        self.assertEqual(alarm["at"],event-3600000)
        self.assertEqual(rp.link(self.index,self.now,row,raw,req)["series"],alarm["series"])
        self.put("审图改到下午四点",plan("move","审图","","16:00","下午四点"))
        ids=[alarm["series"]]
        moved=rp.patches(self.index,ids)
        self.assertEqual(moved,[dict(series=ids[0],event=event+7200000,version=2)])
        self.put("取消审图",plan("cancel","审图"))
        self.assertEqual(rp.patches(self.index,ids),[dict(series=ids[0],event=0,version=3)])
        self.assertFalse(rp.patches(self.index,["unknown"]))

    def test_two_similar_appointments_require_original_date(self):
        for d in (28,29):
            self.put(f"{d}号取件", plan("add","取件",f"2026-12-{d}","下午",f"{d}号"))
        status = self.put("取件挪到周三",plan("move","取件","2026-12-30","","周三"))
        self.assertIn("没有改动", status)
        self.assertFalse(self.get("2026-12-30"))
        self.put("把28号取件换到周三",plan("move","取件","2026-12-30","","周三",from_day="2026-12-28"))
        self.assertFalse(self.get("2026-12-28"))
        self.assertIn("取件", self.get("2026-12-29"))
        self.assertIn("下午", self.get("2026-12-30"))
        status = self.put("改到周日",plan("move","","2026-12-27","","周日"))
        self.assertIn("没有改动", status)

    def test_time_only_move_period_intersection_and_duplicate(self):
        op=plan("tentative","排练","2026-12-28","下午","下周一")
        self.put("下周一排练", op)
        self.assertIn("已存在",self.put("下周一排练", op))
        self.assertIn("待定", self.get("2026-12-28"))
        self.put("排练换到上午九点半",plan("move","排练","","09:30","上午九点半", period_word="上午"))
        self.assertIn("09:30", self.get("2026-12-28", end="2026-12-28T09:31"))
        self.assertFalse(self.get("2026-12-28", end="2026-12-28T09:30"))

    def test_new_clock_inherits_half_day_and_explicit_hour_wins(self):
        self.put("周一晚七点剪片",plan("add","剪片","2026-12-28","19:00","周一晚七点"))
        self.put("换到八点半",plan("move","","","08:30","八点半"))
        self.assertIn("20:30", self.get("2026-12-28"))
        self.put("剪片换到上午八点",plan("move","剪片","","08:00","上午八点",period_word="上午"))
        self.assertIn("08:00",self.get("2026-12-28"))

    def test_offline_and_natural_voice_agree_on_event_day(self):
        self.put("明天上课",plan("add","上课","2026-12-27","下午","明天"))
        got = self.r.local_lookup("明天有什么安排", self.now)
        self.assertIn("上课", got["text"])
        self.put("取消上课",plan("cancel","上课"))
        self.assertIsNone(self.r.local_lookup("明天有什么安排",self.now))

    def test_batch_is_atomic_and_passive_cannot_cancel_active(self):
        self.put("周一上课",plan("add","上课","2026-12-28","上午","周一"))
        self.put("周二出差，取消出游",plan("add","出差","2026-12-29","","周二"),plan("cancel","出游"))
        self.assertFalse(self.get("2026-12-29"))
        self.put("取消上课",plan("cancel","上课"),ambient=True)
        self.assertIn("上课", self.get("2026-12-28"))
        self.put("承诺周二寄票",plan("promise","寄票","2026-12-29","","周二"))
        self.assertIn("寄票", self.get("2026-12-29","promises"))
        self.assertFalse(self.get("2026-12-29","tasks"))
        self.assertIsNone(self.lab.agent)

    def test_new_reader_relation_preference_correction_and_conflict(self):
        self.fact("一舟","关系","教练","person")
        self.fact("一舟","饮料","红茶","preference")
        self.now += dt.timedelta(days=32)
        self.fact("一舟","饮料","苏打水","preference")
        other = DiaryIndex(DayBook(self.root, self.phone.file), self.owner)
        answer, cites = other.facts("教练","饮料")
        self.assertIn("苏打水", answer)
        self.assertNotIn("红茶", answer)
        self.assertEqual(cites.count("voice/"), 2)
        self.assertIn("一舟", other.facts("教练")[0])
        self.assertNotIn("苏打水".encode(), other.path.read_bytes())
        self.fact("阿哲","关系","教练","person")
        self.assertIn("多个人", other.facts("教练","饮料")[0])
        self.assertIn("苏打水", other.facts("一舟","饮料")[0])

    def test_combined_attribute_after_reopening_without_dialogue(self):
        self.fact("冬青", "关系", "我的领队", "person")
        self.fact("冬青", "常用交通工具", "自行车", "preference")
        self.now += dt.timedelta(days=34)
        new = DiaryIndex(DayBook(self.root, self.phone.file), self.owner)
        self.assertIn("自行车", new.facts("领队 交通工具")[0])
        self.assertIn("自行车", new.facts("我的领队", "交通工具")[0])
        self.fact("冬青", "常用交通工具", "地铁", "preference")
        self.now += dt.timedelta(days=43)
        for subject in ("领队 常用交通工具", "交通工具 领队", "领队常用交通工具", "冬青 交通工具"):
            output = DiaryIndex(DayBook(self.root, self.phone.file), self.owner).facts(subject)[0]
            self.assertIn("地铁", output)
            self.assertNotIn("自行车", output)
        self.assertIsNone(new.facts("副领队", "交通工具"))
        self.assertIsNone(new.facts("领队 出生地"))

    async def test_same_name_with_and_without_qualifiers(self):
        self.fact("工厂的杨帆","关系","同事","person")
        self.fact("乐团的杨帆","关系","同学","person")
        self.fact("乐团的杨帆","最喜欢的乐器","吉他","preference")
        self.fact("工厂的杨帆","乐器","贝斯","preference")
        self.assertIn("同名", self.index.facts("杨帆","乐器")[0])
        self.assertIn("吉他", self.index.facts("同学","乐器")[0])
        self.assertIn("贝斯", self.index.facts("工厂的杨帆","乐器")[0])
        self.assertIn("贝斯", self.index.facts("同事","乐器")[0])
        self.fact("乐团的杨帆","乐器偏好","长笛","preference")
        response=self.index.facts("乐团的杨帆","最喜欢的乐器")[0]
        self.assertIn("长笛", response)
        self.assertNotIn("吉他", response)
        self.assertNotIn("贝斯", response)
        raw="杨帆最喜欢打鼓"
        row=self.day.record(raw,raw,True,self.now,annotated=True)
        task=dict(action="remember",fact=dict(subject="杨帆",field="乐器",kind="preference",value="鼓"))
        blocked=await Lab.record_fact(self.lab,task,raw,self.now,row)
        self.assertIn("歧义",blocked["text"])
        self.assertIn("长笛",self.index.facts("同学","乐器")[0])

    async def test_relation_changes_require_explicit_correction(self):
        self.fact("阿昌","关系","朋友","person")
        raw="阿昌是教练"
        task=dict(action="remember",fact=dict(subject="阿昌",field="关系",kind="person",value="教练"))
        row=self.day.record(raw,raw,True,self.now,annotated=True)
        self.assertIsNotNone(await Lab.record_fact(self.lab,task,raw,self.now,row))
        self.assertIn("朋友",self.index.facts("阿昌")[0])
        self.assertIsNone(await Lab.record_fact(self.lab,dict(task,correction=True),raw,self.now,row))
        self.assertIsNone(self.index.facts("朋友"))
        self.assertIn("教练",self.index.facts("阿昌")[0])

    def test_alias_across_confirmed_relations_and_voice(self):
        self.r.relations.add_person("苏南",aliases=("阿南",),note="合作伙伴")
        self.fact("苏南","配色","浅紫","preference")
        result = self.r.local_lookup("阿南", NOW,scope=dict(view="facts",field="配色"))
        self.assertIn("浅紫",result["text"])
        self.assertIn("浅紫", self.r.local_lookup("阿南 配色", NOW,scope=dict(view="facts"))["text"])
        self.assertIn("relation/", result["sources"])
        self.assertIn("voice/", result["sources"])

    def test_location_replaced_lost_source_never_revives_old_value(self):
        self.fact("折叠伞","存放地","仓库","place")
        self.now += dt.timedelta(days=1)
        self.fact("折叠伞","收纳处","书架","place")
        self.assertIn("书架",self.index.facts("折叠伞",items=True)[0])
        self.day.path(self.now).unlink()
        self.assertIsNone(self.index.facts("折叠伞",items=True))

    def test_owner_change_and_corrupt_annotation_fail_closed(self):
        self.put("周一彩排",plan("add","彩排","2026-12-28","","周一"))
        self.phone.file.write_bytes(b"fixture-b")
        self.assertFalse(self.get("2026-12-28"))
        with self.assertRaises(PermissionError):
            self.index.history("彩排")
        self.phone.file.write_bytes(b"fixture-a")
        self.index.path.write_bytes(b"invalid")
        self.assertFalse(self.get("2026-12-28"))

    def test_invalid_model_fields_and_passive_commands(self):
        base = plan("add","见面","2026-12-28","15:20","周一")
        for edit in (dict(what="虚构"),dict(when="周日"),dict(day="2026-02-31"), dict(time="26:44"),
                     dict(op="send"),dict(owner="b"),dict(keys="x"),dict(what="")):
            with self.assertRaises(ValueError):
                parse(choice(dict(action="schedule",changes=[{**base,**edit}])), "周一见面",False,NOW.timestamp())
        with self.assertRaises(ValueError):
            parse(choice(dict(action="schedule",changes=[base])), "周一见面",True,NOW.timestamp())

    def test_split_date_and_time_need_ordered_evidence(self):
        move=plan("move","审计","2026-12-29","16:20","下周二下午四点二十")
        obj=choice(dict(action="schedule",changes=[move]))
        ok=parse(obj,"下周二的审计换到下午四点二十",False,NOW.timestamp())
        self.assertEqual(ok["changes"][0]["time"],"16:20")
        for text in ("下周三的审计换到下午四点二十","下周二的审计。另一个安排下午四点二十",
                     "下午四点二十审计，下周二","审计先定下周二，摄影课下午四点二十"):
            with self.assertRaises(ValueError):
                parse(obj,text,False,NOW.timestamp())

    def test_exclusive_midnight_and_omitted_unchanged_time(self):
        got = parse(choice(dict(action="archive", view="plans", query="行程",
                                start="2026-12-31T18:00", end="2026-12-31T24:00")),
                    "查询",False,NOW.timestamp())
        self.assertEqual(got["end"],"2027-01-01T00:00")
        op = dict(op="move",what="取票",day="2027-01-01",when="元旦")
        task = parse(choice(dict(action="schedule",changes=[op])), "取票换到元旦",False,NOW.timestamp())
        self.assertEqual(task["changes"][0]["time"],"")

    async def test_rejected_edit_cannot_be_acknowledged_by_retry(self):
        client=Mock()
        action=dict(action="schedule",changes=[plan("move","虚构","2026-12-31","","周四")])
        client.post.return_value=Response(dict(choices=[choice(action)]))
        with patch("cloud_link.local_proxy",return_value=None):
            result = await reason(client,"fixture",[dict(role="user",content="聚餐挪到周四")],
                                  False,None,None,voice=True,stamp=NOW)
        self.assertEqual(client.post.call_count,1)
        self.assertIn("没有改动",result.reply)

    async def test_relation_extraction_is_grounded_and_has_no_tool_access(self):
        note=dict(action="remember",tags=["阿舟"],fact=dict(kind="person",subject="我",field="关系",value="老师"))
        valid = dict(name="阿舟",relation="老师")
        for annotation, ok in ((valid, True), (dict(action="storage"), False),
                               (dict(name="另一人",relation="老师"), False),
                               (dict(type="json_object",relation=valid), True),
                               (dict(type="json_object",content=valid), True),
                               (dict(type="json_object",**valid), True),
                               (dict(type="json_object",content=valid,action="send"), False),
                               (dict(type="json_object",content=dict(action="send")), False)):
            client=Mock()
            client.post.side_effect=[Response(dict(choices=[choice(obj)])) for obj in (note,annotation)]
            with patch("cloud_link.local_proxy",return_value=None):
                result=await reason(client,"fixture",[dict(role="user",content="请记住，阿舟是我的老师")],
                                    False,None,None,voice=True,stamp=NOW)
            self.assertEqual(result["action"],"remember")
            self.assertIn("JSON",client.post.call_args.kwargs["json"]["messages"][0]["content"])
            self.assertEqual("fact" in result,ok)

    async def test_check_unverified_guess_without_exposing_history_or_allowing_actions(self):
        self.fact("黎初","关系","主编","person")
        self.fact("黎初","常用笔","铅笔","preference")
        question = "主编常用什么笔"
        self.assertTrue(self.r.mentions_fact(question))
        self.assertFalse(self.r.mentions_fact("公司的总监是谁"))
        reply = dict(action="reply",reply="猜想是钢笔。")
        for obj in (dict(query="主编",field="常用笔"),{},dict(action="send"),dict(query="其他人")):
            client=Mock()
            client.post.side_effect=[Response(dict(choices=[choice(x)])) for x in (reply,obj)]
            with patch("cloud_link.local_proxy",return_value=None):
                data=await reason(client,"fixture",[dict(role="user",content=question)],False,
                                  None,None,voice=True,stamp=NOW,mentions_fact=self.r.mentions_fact)
            self.assertEqual(client.post.call_count,2)
            sent=json.dumps(client.post.call_args.kwargs["json"],ensure_ascii=False)
            self.assertIn("JSON",client.post.call_args.kwargs["json"]["messages"][0]["content"])
            for word in ("黎初","钢笔","铅笔"):
                self.assertNotIn(word,sent)
            if obj.get("query")=="主编":
                self.assertEqual(data,dict(action="archive",view="facts",**obj))
            elif not obj:
                self.assertEqual(data.reply,reply["reply"])
            else:
                self.assertIn("没能核对",data.reply)

    async def test_ambient_only_annotation_no_task(self):
        data=dict(kind="日常",title="看演出",tags=["演出"],
                  changes=[plan("add","看演出","2026-12-29","晚上","周二")])
        client=Mock()
        client.post.return_value=Response(dict(choices=[choice(data)]))
        with patch("cloud_link.local_proxy",return_value=None):
            info=await organize(client,"fixture","我周二去看演出",None,None,NOW)
        self.assertEqual(info[3],data["changes"])
        self.assertEqual(client.post.call_count,1)
        self.assertEqual(self.lab.operations,{})

    async def test_stale_receipts_not_sent_to_model_and_archive_only(self):
        client = Mock()
        action=dict(action="archive",view="facts",query="联系人")
        client.post.return_value=Response(dict(choices=[choice(action)]))
        messages=[dict(role="user",content="私有答案"),dict(role="assistant",content="已转交设备处理，结果以设备回执为准。"),
                  dict(role="user",content="联系人是谁")]
        with patch("cloud_link.local_proxy",return_value=None):
            got=await reason(client,"fixture",messages,False,None,None,voice=True,stamp=NOW)
        self.assertEqual(got,action)
        self.assertNotIn("私有答案",json.dumps(client.post.call_args.kwargs["json"],ensure_ascii=False))
        self.assertIn("2027-01-01",client.post.call_args.kwargs["json"]["messages"][0]["content"])
