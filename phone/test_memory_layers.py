"""Synthetic journal, real paired read path. No production account or voice data."""
import datetime as dt
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from day_book import DayBook
from memory_layers import Layers
from research import Research, owner_id


class LayerTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        phone = SimpleNamespace(file=self.root / "key")
        phone.file.write_bytes(b"synthetic")
        self.day = DayBook(self.root, phone.file)
        self.lab = SimpleNamespace(day=self.day, phone=phone, memory=None, agent=None)
        self.r = Research(self.lab, archive_rag=True)
        self.r.long_memory = True
        self.addCleanup(self.r.close_archive_index)
        self.owner = owner_id(phone)
        self.now = dt.datetime(2031, 3, 2, 14, 0, 0)
        self.layers = Layers(self.owner)
        for mock in (patch("day_book.encrypted"), patch.dict(os.environ, SECRETARY_VOICE_PROFILES=tmp.name)):
            mock.start()
            self.addCleanup(mock.stop)

    def say(self, raw, offset=-1, **kw):
        return self.day.record(raw, raw, False, self.now + dt.timedelta(seconds=offset), **kw)

    def sync(self):
        with self.day.lock:
            return self.layers.sync(self.r, self.now, "")

    def ask(self, q):
        return self.r.memory_basis(q, self.now)

    def test_sliding_and_incremental(self):
        first = self.say("我表姐叫于晴", -155)
        for i in range(99):
            self.say("第%d条普通记录" % i, i-150)
        e = self.sync()
        self.assertIn(first.uid, e.window.rows[0].row.cite)
        last = self.say("于晴在大连上班")
        self.assertIs(e, self.sync())
        self.assertEqual(len(e.window.rows), 100)
        self.assertNotIn(first.uid, e.window.rows[0].row.cite)
        self.assertIn(last.uid, e.window.rows[-1].row.cite)
        self.assertEqual(len(e.by_person["于晴"]), 2)
        self.day.annotate(self.now.date(), last.uid, ("日常", "上班", "工作"))
        self.assertEqual(len(self.sync().by_person["于晴"]), 2)

    def test_topics_resume_and_follow(self):
        for n, text in enumerate(("我同学叫蓝星", "她在温州工作", "已经工作三年了", "是一名设计师",
                                  "我邻居叫顾南", "他喜欢滑雪", "蓝星在苏州上班")):
            self.say(text, n-30)
        e = self.sync()
        self.assertEqual([f.value for f in e.groups["蓝星", "工作"][0]],
                         ["温州", "三年", "设计师", "苏州"])
        self.assertEqual(e.window.subject(self.now), "蓝星")
        self.assertEqual(e.by_topic["偏好"][0][0].subject, "顾南")
        self.assertEqual(e.window.subject(self.now + dt.timedelta(seconds=91)), "")

    def test_ambiguous_and_secret_boundaries(self):
        self.say("我同事叫金叶", -50)
        self.say("我同学叫方林", -48)
        self.say("他是会计", -46)
        self.assertFalse(self.sync().by_topic["工作"])
        self.say("方林在新乡工作", -40)
        self.say("密码是123456", -38)
        self.say("她是工程师", -30)
        self.assertEqual(len(self.sync().by_topic["工作"][0]), 1)
        self.assertNotIn("123456", repr(self.layers.turns))

    def test_speaker_link_change_and_incorrect(self):
        import speaker_memory as sm
        a = self.say("我导师叫白雪", -10)
        self.say("她住在青岛", -7)
        self.assertIn("白雪", self.sync().by_person)
        date = self.now.date().isoformat()
        pid = "person_0000000000000000_A"
        book = sm._open(self.owner)
        book["names"][pid] = "访客"
        sm._commit(book)
        sm._link(self.owner, [dict(uid=a.uid, pid=pid, said=self.now.isoformat())])
        self.assertNotIn("白雪", self.sync().by_person)
        sm.change(self.owner, dict(op="incorrect", scope=self.owner, id=pid, uid=a.uid, date=date))
        self.assertNotIn("白雪", self.sync().by_person)

    def test_months_restart_change_history(self):
        a = self.say("我叔叔叫许然", -190*86400)
        b = self.say("许然在南通当会计", -180*86400)
        c = self.say("许然现在改做工程师", -100)
        self.assertIn("会计", self.ask("我叔叔以前是做什么的")["brief"])
        self.assertIn("工程师", self.ask("许然现在是什么职业")["brief"])
        history = self.ask("许然的职业变化")
        for r in (a, b, c):
            self.assertIn(r.uid, history["sources"])
        self.r.layers = None
        self.assertIn("工程师", self.ask("我叔叔是做什么的")["brief"])
        self.r.long_memory = False
        self.assertIsNone(self.ask("我叔叔是做什么的"))

    def test_effective_date_not_record_date(self):
        self.say("我姨叫方星", -20)
        self.say("方星是护士", -15)
        old = self.say("方星2025年是会计", -10)
        self.assertIn("护士", self.ask("方星是什么职业")["brief"])
        got = self.ask("方星2025年做什么工作")
        self.assertIn("会计", got["brief"])
        self.assertIn(old.uid, got["sources"])
        self.assertNotIn("护士", self.ask("方星去年做什么工作")["brief"])

    def test_corrections_not_former_job(self):
        self.say("我的同学叫梁平", -60)
        self.say("梁平是教师", -55)
        self.say("更正，梁平是医生", -50)
        self.assertNotIn("教师", self.ask("梁平以前做什么工作")["brief"])
        self.assertIn("更正", self.ask("梁平的职业历史")["brief"])
        self.say("更正，我同学叫叶南", -45)
        self.assertIn("叶南", self.ask("我的同学是谁")["brief"])
        self.assertNotIn("医生", self.ask("我同学是做什么的")["brief"])
        self.assertIn("更正", self.ask("梁平是谁")["brief"])

    def test_multi_sentence_experience_and_personal_preferences(self):
        self.say("我喜欢滑雪", -50)
        self.say("我去年参加了摄影比赛", -40)
        self.say("后来获得了一等奖", -35)
        self.say("我去过西安", -11)
        self.assertIn("滑雪", self.ask("我喜欢什么")["brief"])
        got = self.ask("我有哪些经历")["brief"]
        for word in ("2030", "摄影比赛", "一等奖", "西安"):
            self.assertIn(word, got)
        self.assertNotIn("比赛", self.ask("我去过哪里")["brief"])
        self.assertIn("比赛", self.ask("我去年参加过什么")["brief"])

    def test_question_cannot_become_fact_and_pronoun_after_wake(self):
        self.say("我妹妹叫沈洁", -21)
        self.say("她在杭州工作", -19)
        self.say("她是一名翻译", -17)
        get = lambda q: self.r.memory_basis(q, self.now, follow=True)
        self.assertIn("翻译", get("那她是干嘛的")["brief"])
        self.day.record("马斯克，我妹是谁", "我妹是谁", True, self.now-dt.timedelta(seconds=8), speech_only=True)
        self.assertIn("杭州", get("她在哪儿工作")["brief"])
        self.say("我妹是教师吗？", -5)
        self.assertNotIn("教师", get("我妹是什么职业")["brief"])

    def test_repair_same_uid_removal_and_pairing(self):
        old = self.say("我同事叫齐林", -50)
        self.say("她是医生", -49)
        self.assertIn("医生", self.ask("齐林是什么职业")["brief"])
        path = self.day.path(self.now)
        path.write_bytes(path.read_bytes().replace("医生".encode(), "教师".encode()))
        self.assertIn("教师", self.ask("齐林是什么职业")["brief"])
        self.lab.phone.file.write_bytes(b"other")
        self.assertIsNone(self.ask("齐林是谁"))
        self.lab.phone.file.write_bytes(b"synthetic")
        path.unlink()
        self.assertIsNone(self.ask("齐林是谁"))

    def test_following_ambiguous_people(self):
        self.say("我同事叫蓝禾", -30)
        self.say("我同学叫关山", -25)
        got = self.r.memory_basis("他住哪里", self.now, follow=True)
        self.assertIn("哪一位", got["text"])

    def test_long_term_note_revision_and_forgetting(self):
        from memory_store import MemoryStore
        from memory_governance import correct, forget
        self.lab.memory = store = MemoryStore(self.root / "store")
        item = dict(id="a"*32, source="manual", confirmed=1000000000, revision=1, text="我同事叫孙浩")
        store.save(item, self.owner)
        self.assertIn("孙浩", self.ask("我同事是谁")["brief"])
        correct(store, item["id"], "我同事叫吴青", owner=self.owner)
        self.assertIn("吴青", self.ask("我同事是谁")["brief"])
        self.assertIsNone(self.ask("孙浩是谁"))
        forget(store, item["id"], owner=self.owner)
        self.assertIsNone(self.ask("我同事是谁"))

    def test_named_topic_resumes_and_recent_stays_bounded(self):
        words = ("关于雨林展览，先确认场地", "预算三千元", "关于晚间课程，先报名",
                 "时间定在周六", "说回雨林展览，邀请函交给美术组")
        for i, raw in enumerate(words):
            self.say(raw, i-30)
        got = self.ask("关于雨林展览，我们聊了什么")
        for word in ("场地", "三千元", "美术组"):
            self.assertIn(word, got["brief"])
        self.assertNotIn("周六", got["brief"])
        self.assertIn("美术组", self.ask("我刚才说了什么")["brief"])
        self.assertEqual(len(got["basis"]["entries"]), 3)

    def test_earlier_and_current_in_one_clip(self):
        self.say("我表弟叫严舟", -20)
        self.say("严舟以前是司机，现在是工程师", -10)
        self.assertIn("工程师", self.ask("我表弟现在做什么工作")["brief"])
        self.assertIn("司机", self.ask("严舟以前做什么工作")["brief"])
        self.assertEqual(len(self.r.layers.episodes.window.rows), 2)

    def test_window_size_at_lookup(self):
        self.say("风筝的颜色是黄色", -280)
        for i in range(100):
            self.say("今天第%d次散步" % i, i-150)
        got = self.ask("刚才关于风筝说了什么")
        self.assertNotIn("黄色", got["brief"])

    def test_no_automatic_note_or_future_evidence(self):
        from memory_store import MemoryStore
        self.lab.memory = store = MemoryStore(self.root / "store")
        store.save(dict(id="b"*32, source="auto", confirmed=1000000000,
                        revision=1, text="我的同事叫杜雨"), self.owner)
        self.say("我同事叫叶华", 3600)
        self.assertIsNone(self.ask("我的同事叫什么"))

    def test_asr_quotation_and_date(self):
        self.say("我朋友叫齐明", -90)
        self.say("齐明在安阳当记者", -85)
        self.say("据说齐明去年在贵阳当医生", -76)
        self.say("齐明可能是工程师", -70)
        self.assertNotIn("医生", self.ask("齐明去年做什么工作")["brief"])
        self.assertIn("记者", self.ask("齐明现在做什么工作")["brief"])

    def test_verified_index_will_not_bypass_guest_exclusion(self):
        import speaker_memory as sm
        from diary_index import DiaryIndex
        raw = "我导师叫夏林"
        a = self.say(raw, -10)
        index = DiaryIndex(self.day, self.owner)
        index.append(self.now-dt.timedelta(seconds=10), a.uid, raw,
                     fact=dict(subject="夏林", field="关系", value="导师", kind="person"))
        self.assertTrue(index.mentions("夏林是谁"))
        sm._link(self.owner, [dict(uid=a.uid, pid="person_0000000000000000_A", said=self.now.isoformat())])
        self.assertFalse(index.mentions("夏林是谁"))
        self.assertIsNone(self.ask("我导师是谁"))

    def test_current_readback_after_stat_collision(self):
        self.say("我姨叫蓝星", -20)
        self.say("蓝星是会计", -10)
        path = self.day.path(self.now)
        with patch("memory_layers.revision", return_value=1):
            self.assertIn("会计", self.ask("蓝星的职业是什么")["brief"])
            path.write_bytes(path.read_bytes().replace("会计".encode(), "教师".encode()))
            self.assertIn("有变化", self.ask("蓝星的职业是什么")["text"])
            self.assertIn("教师", self.ask("蓝星的职业是什么")["brief"])

    def test_retired_role_does_not_transfer_old_properties(self):
        self.say("我的同事叫李宁", -30)
        self.say("我的同事是摄影师", -25)
        self.say("我说错了，我同事叫田月", -20)
        self.assertNotIn("摄影师", self.ask("田月做什么工作")["brief"])

    def test_old_verified_exception_in_scoped_mode(self):
        from diary_index import DiaryIndex
        raw = "我教练叫方海"
        a = self.say(raw, -60*86400)
        self.r.long_memory = False
        self.assertIsNone(self.ask("方海是谁"))
        index = DiaryIndex(self.day, self.owner)
        index.append(self.now-dt.timedelta(days=60), a.uid, raw,
                     fact=dict(subject="方海", field="关系", value="教练", kind="person"))
        self.assertIn("教练", self.ask("方海是谁")["brief"])
        self.day.path(self.now-dt.timedelta(days=60)).unlink()
        self.assertIsNone(self.ask("方海是谁"))

    def test_typed_subject_and_temporal_followup(self):
        self.say("我弟叫易明", -80)
        self.say("易明是教师", -70)
        self.say("易明现在是工程师", -63)
        self.say("我姐叫蓝禾", -55)
        self.say("她是一名摄影师", -49)
        def ask(q):
            return self.r.memory_basis(q, self.now, follow=True, typed=True)["text"]
        self.assertIn("易明", ask("我的弟弟是谁"))
        self.assertIn("工程师", ask("那他是干什么的"))
        self.assertIn("教师", ask("以前呢"))
        self.assertIn("工程师", ask("现在呢"))
        self.assertIn("摄影师", self.r.memory_basis("她做什么工作", self.now, follow=True)["text"])

    def test_voice_time_followup_with_only_earlier_word(self):
        self.say("我同学叫陈林", -60)
        self.say("陈林以前是会计，现在是经理", -50)
        self.day.record("陈林做什么工作", "陈林做什么工作", True,
                        self.now-dt.timedelta(seconds=20), speech_only=True)
        got = self.r.memory_basis("那以前呢", self.now, follow=True)
        self.assertIn("会计", got["text"])
