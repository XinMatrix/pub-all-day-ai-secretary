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
