"""Private retrieval must give a short reply without losing its evidence."""

from datetime import datetime
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from archive_rag import EvidenceItem, Result
from conversation_reply import ambient_clause, ambient_topic, digest, present
from day_book import DayBook
from memory_store import MemoryStore
from research import Research, archive_result

NOW = datetime(2032, 2, 18, 14, 35)


def item(text, role="support", state="confirmed"):
    return EvidenceItem("clip-04", "voice", NOW, NOW, None, state, text, role=role)


class SpokenArchive(unittest.TestCase):
    def test_real_index_unprompted_long_monologue(self):
        with tempfile.TemporaryDirectory() as tmp, patch("day_book.encrypted"):
            folder = Path(tmp)
            pub = folder / "phone.pub"
            pub.write_bytes(b"voice-test")
            day = DayBook(folder, pub)
            lab = SimpleNamespace(
                phone=SimpleNamespace(file=pub),
                day=day,
                memory=MemoryStore(folder / "store"),
                agent=None,
            )
            speech = "楼下还在修路。" * 22 + "我把备用门卡放在绿色挎包里了。下午去散步。"
            day.record(speech, speech, False, NOW)
            r = Research(lab, archive_rag=True)
            r.archive_index_dir = folder / "index"
            try:
                row = r.local_lookup("备用门卡", NOW, scope={"view": "search"})
                self.assertIn("voice/", row["sources"])
                self.assertIn("绿色挎包", row["text"])
                self.assertEqual(row["brief"], "备用门卡在绿色挎包里。")
                refs = []
                hit = r.local_lookup("备用门卡", NOW, scope={"view": "items"}, refs=refs)
                self.assertIn("绿色挎包", hit["brief"])
                self.assertIn("voice/", hit["sources"])
                self.assertEqual(len(refs), 1)
                second = "备用门卡在收纳箱里。"
                day.record(second, second, False, NOW)
                hit = r.local_lookup("备用门卡", NOW, scope={"view": "items"})
                self.assertIn("不能确定", hit["text"])
            finally:
                r.close_archive_index()

    def test_unconfirmed_preference_after_background_annotation(self):
        with tempfile.TemporaryDirectory() as tmp, patch("day_book.encrypted"):
            folder = Path(tmp)
            pub = folder / "phone.pub"
            pub.write_bytes(b"personal-test")
            day = DayBook(folder, pub)
            lab = SimpleNamespace(phone=SimpleNamespace(file=pub), day=day,
                                  memory=MemoryStore(folder / "store"), agent=None)
            speech = "我最喜欢的乐器是小提琴。"
            row = day.record(speech, speech, False, NOW)
            day.annotate(NOW.date(), row.uid, ("日常", "乐器", ""))
            r = Research(lab, archive_rag=True)
            r.archive_index_dir = folder / "index"
            try:
                scope = {"view": "facts", "field": "最喜欢的乐器"}
                answer = r.local_lookup("我", NOW, scope=scope)
                self.assertEqual(answer["brief"], "提到的是小提琴。")
                self.assertIn("voice/", answer["sources"])
                self.assertIsNone(r.local_lookup("某某", NOW, scope=scope))
                pub.write_bytes(b"different-owner")
                self.assertIsNone(r.local_lookup("我", NOW, scope=scope))
            finally:
                r.close_archive_index()

    def test_skip_hypotheticals_secrets_and_unrelated_speakers(self):
        field = "最爱喝的饮料"
        self.assertEqual(ambient_topic("我", field, False), "饮料")
        for raw in ("如果我最喜欢的饮料是咖啡。", "我姐说我最喜欢的饮料是茶。",
                    "她喜欢的饮料是茶。", "我喜欢的饮料是茶吗？", "我买了一杯饮料。",
                    "我喜欢的饮料是茶。验证码是123456。"):
            self.assertFalse(ambient_clause(raw, "饮料", field, False))
        self.assertFalse(ambient_clause("我在找耳塞。", "耳塞", "", True))

    def test_short_reply_preserves_full_screen_text(self):
        evidence = item("先讨论了展会。明晚的安排还没定。")
        full = "原始记录\n" + evidence.cite()
        row = archive_result(Result("answered", full, evidence=(evidence,), reason="indexed"), "明晚")
        self.assertEqual(row["text"], full)
        self.assertIn("voice/", row["sources"])
        self.assertEqual(row["brief"], "明晚的安排还没定。")
        self.assertEqual(present(row), row)

    def test_conflict_and_time_qualifiers(self):
        a = item("茶杯放在柜子里")
        b = item("茶杯放在架子上", "conflict")
        self.assertIn("不能确定", digest(Result("answered", "", evidence=(a, b), reason="ok"), "茶杯"))
        rows = (item("看展", state="cancelled"), item("吃饭", "historical"))
        self.assertEqual(
            digest(Result("answered", "", evidence=rows, reason="ok"), "看展"), "已取消，看展。"
        )
        rows = (item("我打算周六取货。不过后来取消了。"),)
        self.assertIn("取消", digest(Result("answered", "", evidence=rows, reason="ok"), "取货"))

    def test_no_leak_or_action_mutation(self):
        action = dict(action="remind", text="正常提醒", at=1000)
        self.assertIs(present(action), action)
        receipt = dict(action="result", text="需要确认", revisions=[])
        self.assertIs(present(receipt), receipt)
        reply = dict(
            action="result", private=True, text="样品到了。[voice/xyz@1 · 今天]\n来源：[项目/设计]"
        )
        self.assertEqual(present(reply)["brief"], "样品到了。")
        self.assertNotIn("brief", reply)

    def test_structure_and_explicit_quotes(self):
        reply = dict(action="result", text="耳塞，位置是第二个抽屉。", sources="[relation/耳塞]")
        self.assertEqual(present(reply, view="items")["brief"], "耳塞在第二个抽屉。")
        quote = item("我把文件交给小组了。")
        self.assertIn(
            "我把文件", digest(Result("answered", "", evidence=(quote,), reason="speech"), "文件")
        )
        self.assertNotIn(
            "voice/", digest(Result("answered", "", evidence=(quote,), reason="speech"), "文件")
        )
