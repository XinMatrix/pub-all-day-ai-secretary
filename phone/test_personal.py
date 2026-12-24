import datetime as dt
import json
import os
from pathlib import Path
import tempfile
import unittest

from desktop import remember
from memory_store import MemoryStore
from personal import Library, describe, seed
from knowledge import Knowledge, features, answer

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "secretary-demo.json"


@unittest.skipUnless(os.name == "nt", "Windows profile")
class LibraryTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.lib = Library(self.root)
        self.lib.import_file(EXAMPLE, dt.date(2026, 6, 1))

    def test_alternate_alias_and_cross_source(self):
        store = MemoryStore(self.root/"notes")
        remember(store, "周末印刷测试")
        items = self.lib.search(["印刷"], [store, store])
        self.assertEqual(len(items), 3)
        self.assertTrue(any("报价" in describe(i) for i in items))
        self.assertEqual(self.lib.search([" "]), [])
        self.assertEqual(self.lib.search(["工作台"])[0]["project"], "light")

    def test_encrypted_and_restart(self):
        self.assertNotIn("海风".encode(), self.lib.path.read_bytes())
        seed(self.root)
        rows = Library(self.root).load()["records"]
        self.assertTrue(rows[0]["at"].startswith("2026-05-30"))
        self.assertEqual({row["kind"] for row in rows},
                         {"photo","video","voice","document","wechat","calendar","location","task"})

    def test_invalid_import_is_atomic(self):
        data = self.lib.load()
        original = self.lib.path.read_bytes()
        data["records"][0]["person"] = "missing"
        path = self.root / "invalid.json"
        path.write_text(json.dumps(data))
        with self.assertRaises(ValueError):
            self.lib.import_file(path)
        self.assertEqual(original, self.lib.path.read_bytes())

    def test_alternate_names_and_pronouns(self):
        memory = Knowledge(self.lib)
        self.assertIn("林知夏", memory.query("宝贝是谁"))
        self.assertIn("summer_demo_80", memory.query("她的微信号是多少"))
        self.assertIn("10000000001", memory.query("女朋友的手机号"))
        self.assertIn("wxid_demo_lin", memory.query("阿夏的微信 ID"))
        self.assertNotIn("10000000001", memory.query("她的咖啡口味"))
        self.assertIn("请用全名", memory.query("小夏的号码"))
        self.assertIn("请先说清", memory.query("她的号码"))
        data = self.lib.load()
        data["people"][0]["aliases"] = ["小铃铛"]
        data["people"][1]["aliases"] = ["宝贝"]
        self.lib.save(data)
        self.assertIn("夏北辰", memory.query("宝贝的电话"))
        self.assertIn("林知夏", memory.query("小铃铛是谁"))
        memory.until = 0
        self.assertIn("请先说清", memory.query("她说了什么"))

    def test_semantic_time_and_sources(self):
        mem = Knowledge(self.lib)
        self.assertIn("燕麦奶", mem.query("女朋友有什么饮品偏好"))
        self.assertIn("900 元", mem.query("海风那份报价单总共多少钱"))
        ctx = mem.resolve("昨天北辰聊过什么", dt.date(2026, 6, 1))
        self.assertIn("移动端", answer(ctx))
        self.assertNotIn("相册", answer(ctx))
        self.assertIn("林知夏", mem.query("宝贝的偏好"))
        mem.clear()
        self.assertIn("请先说清", mem.query("她的电话"))

    def test_extracted_note(self):
        item = dict(kind="voice", text="北辰说灯塔项目在东方广场集合，答应带合同。")
        row = features(item, self.lib.load())
        self.assertEqual((row["person"], row["project"], row["place"]), ("xia", "light", "东方广场"))
        self.assertIn("答应", row["tags"])
        self.assertNotIn("person", item)
        store = MemoryStore(self.root/"notes")
        remember(store, "海风项目约在新城美术馆见面")
        self.assertIn("新城美术馆", Knowledge(self.lib, lambda: [store]).query("相册项目在哪里见面"))

    def test_chat_filter_and_projects(self):
        from secretary import Secretary, output
        assistant = Secretary(Knowledge(self.lib))
        reply = assistant.handle("各个项目在哪个目录，有什么待办")
        self.assertIn("演练工作区/海风相册", reply["text"])
        self.assertIn("移动端导航", reply["text"])
        self.assertNotIn("确认报名页文案", reply["text"])
        self.assertIn("林知夏", assistant.handle("宝贝都说了啥")["text"])
        proposal = assistant.handle("帮我导出她的微信聊天")
        self.assertEqual(proposal["action"], "export")
        self.assertNotIn("北辰", proposal["body"])
        self.assertFalse((self.root/"exports").exists())
        path = output(self.root, proposal["body"])
        content = json.loads(path.read_text(encoding="utf8"))
        self.assertEqual(len(content["messages"]), 3)
        self.assertIn("待跟进", content["summary"])
        self.assertNotIn("10000000001", str(content))
        for prompt in ("不要导出阿夏的微信聊天", "帮我导出小夏的微信记录", "保存为文件", "怎么导出微信"):
            self.assertNotEqual(assistant.handle(prompt, "export")["action"], "export")

    def test_personal_model_action(self):
        import skills80
        def classify(data, passive=False, enabled=True):
            choice = dict(finish_reason="stop", message=dict(content=json.dumps(data)))
            return skills80.parse(choice, "查询他的项目", passive, 0, personal=enabled)
        raw = dict(action="personal", op="projects", terms=["项目"])
        self.assertEqual(classify(raw)["prompt"], "查询他的项目")
        with self.assertRaises(ValueError): classify(raw, passive=True)
        with self.assertRaises(ValueError): classify(raw, enabled=False)
        with self.assertRaises(ValueError): classify(dict(raw, path="private"))
        with self.assertRaises(ValueError): classify(dict(raw, op="run"))

    def test_phone_export_requires_confirmation(self):
        import asyncio
        from pc_archive import unprotect
        from secretary import Secretary
        from skills80 import Desk
        assistant = Secretary(Knowledge(self.lib))
        desk = Desk(self.root, MemoryStore(self.root/"phone"))
        async def test():
            proposal = await assistant.mobile(dict(op="export", prompt="导出北辰的聊天消息"), desk)
            self.assertEqual(proposal["action"], "draft")
            self.assertNotIn("改好了", proposal["body"])
            self.assertFalse(desk.folder.exists())
            self.assertEqual(await desk.confirm(proposal["ticket"]), "SAVED")
            self.assertEqual(await desk.confirm(proposal["ticket"]), "SAVED")
        asyncio.run(test())
        path, = list(desk.folder.iterdir())
        self.assertEqual(len(json.loads(unprotect(path.read_bytes()))["messages"]), 1)

    def test_planner_persistence_and_daily_dedup(self):
        from planner import briefing
        from secretary import Secretary
        mem = Knowledge(self.lib)
        now = dt.datetime(2026, 6, 1, 10)
        plan = mem.plan
        self.assertEqual(plan.check(mem.rows(), now), (0, False))
        plan.enable(True)
        self.assertEqual(plan.check(mem.rows(), now), (1, True))
        mem = Knowledge(Library(self.root))
        self.assertEqual(mem.plan.check(mem.rows(), now), (0, False))
        row = next(r for r in mem.rows() if r["id"] == "t1")
        mem.plan.change(row, "later", now)
        self.assertEqual(mem.plan.check(mem.rows(), now+dt.timedelta(minutes=14)), (0, False))
        self.assertEqual(mem.plan.check(mem.rows(), now+dt.timedelta(minutes=15)), (1, False))
        mem.plan.change(row, "close", now)
        self.assertIn("今日已处理 1", briefing(mem.rows(), now))
        self.assertNotIn("封面初稿", Secretary(mem).handle("海风项目还有什么任务")["text"])
        mem.plan.change(row, "reopen", now)
        self.assertIn("封面初稿", Secretary(mem).handle("海风项目还有什么任务")["text"])
        self.assertNotIn("初稿".encode(), plan.path.read_bytes())

    def test_proposals_and_privacy(self):
        from planner import suggestion, agenda
        mem = Knowledge(self.lib)
        now = dt.datetime(2026, 6, 1, 10)
        suggestions = [row for row in mem.rows() if row.get("candidate")]
        self.assertEqual([r["id"] for r in suggestions], ["v2"])
        self.assertFalse(suggestion(dict(kind="wechat", sender="them", text="我答应了")))
        self.assertFalse(suggestion(dict(kind="voice", text="如果我答应了呢？")))
        self.assertTrue(suggestion(dict(kind="memo", text="我承诺整理报销材料")))
        self.assertTrue(any(tag == "待核对" for _, tag, _ in agenda(mem.rows(), now)))

    def test_calendar_and_reminder(self):
        from planner import Planner
        mem = Knowledge(self.lib)
        when = dt.datetime(2026,6,2,14,30)
        mem.plan.add("交图", when)
        plan = Planner(self.root)
        self.assertEqual(plan.check(plan.merge([]), when-dt.timedelta(minutes=1)), (0, False))
        self.assertEqual(plan.check(plan.merge([]), when), (1, False))
        self.assertEqual(plan.check(plan.merge([]), when), (0, False))
        plan.enable(True)
        date = dt.datetime(2026,6,2,14,14)
        plan.check(mem.rows(), date)
        self.assertEqual(plan.check(mem.rows(), when-dt.timedelta(minutes=15)), (1, False))
        self.assertEqual(plan.check(mem.rows(), when), (0, False))

    def test_synced_event(self):
        now = dt.datetime(2026,6,2,14,30)
        row = dict(kind="memo", id="e", text="测试日程",
                   snapshot=dict(kind="calendar", data=dict(title="测试日程", begin=int(now.timestamp()*1000))))
        mem = Knowledge(self.lib)
        event = mem.plan.merge([row])[-1]
        self.assertEqual(event["kind"], "calendar")
        self.assertEqual(event["at"], now.isoformat(timespec="minutes"))
