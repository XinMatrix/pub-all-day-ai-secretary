"""Synthetic tests for per-owner encrypted relation store and local answers (S7 wiring)."""

import datetime as dt
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import research
from day_book import DayBook
from memory_store import MemoryStore
from relations_source import RelationsStore, item_name, looks_like_question, seed_from_dict

NOW = dt.datetime(2032, 6, 15, 18, 0)
OWNER = "owner-a"


class RelationsSourceTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_owner_encrypted_store_roundtrip_and_isolation(self):
        store = RelationsStore(self.root, OWNER)
        store.add_item("备用钥匙", "玄关抽屉", aliases=["门钥匙"], tags=["开门"], confirmed_at=NOW)
        store.add_item("羽绒服", "卧室衣柜上层", tags=["保暖"], confirmed_at=NOW)
        path = store.path
        self.assertTrue(path.is_file())
        # Ciphertext must not contain the plaintext item name.
        self.assertNotIn("备用钥匙".encode("utf-8"), path.read_bytes())
        reopened = RelationsStore(self.root, OWNER)
        self.assertEqual(reopened.relations.where("备用钥匙")["location"], "玄关抽屉")
        # A different owner has a separate file and cannot see the first owner's items.
        other = RelationsStore(self.root, "owner-b")
        self.assertEqual(other.relations.items, {})
        self.assertIsNone(other.answer("备用钥匙在哪", NOW))
        # Moving an item persists and keeps history.
        reopened.move_item("备用钥匙", "书房抽屉", confirmed_at=NOW + dt.timedelta(days=1))
        again = RelationsStore(self.root, OWNER)
        got = again.relations.where("备用钥匙")
        self.assertEqual(got["location"], "书房抽屉")
        self.assertEqual(len(got["superseded"]), 1)
        self.assertTrue(again.forget_item("羽绒服"))
        self.assertNotIn("羽绒服", RelationsStore(self.root, OWNER).relations.items)

    def test_location_question_answers_with_citation(self):
        store = RelationsStore(self.root, OWNER)
        store.add_item("备用钥匙", "玄关抽屉", aliases=["门钥匙"], confirmed_at=NOW)
        for q in ("备用钥匙在哪", "备用钥匙放在哪里", "我的备用钥匙放哪了", "门钥匙在哪里"):
            got = store.answer(q, NOW)
            self.assertIsNotNone(got, q)
            self.assertIn("玄关抽屉", got[0], q)
            self.assertIn("relation/", got[1], q)
        # Unknown item -> None (fall back), never invented.
        self.assertIsNone(store.answer("护照在哪里", NOW))
        # Item known but location unknown -> None.
        store.add_item("充电器", "", tags=["电子"])
        self.assertIsNone(store.answer("充电器在哪", NOW))

    def test_warm_items_by_explicit_tags(self):
        store = RelationsStore(self.root, OWNER)
        store.add_item("羽绒服", "卧室衣柜上层", tags=["保暖"], confirmed_at=NOW)
        store.add_item("围巾", "客厅衣帽架", tags=["保暖"], confirmed_at=NOW)
        store.add_item("雨伞", "门口伞架", tags=["雨天"])
        got = store.answer("耳朵冷，家里有什么能保暖的", NOW)
        self.assertIsNotNone(got)
        self.assertIn("羽绒服", got[0])
        self.assertIn("围巾", got[0])
        self.assertNotIn("雨伞", got[0])
        self.assertIn("relation/", got[1])
        # No tagged items -> None, not a guess.
        empty = RelationsStore(self.root, "owner-empty")
        self.assertIsNone(empty.answer("耳朵冷有什么保暖的", NOW))

    def test_ambiguous_items_are_listed_not_guessed(self):
        store = RelationsStore(self.root, OWNER)
        store.add_item("备用钥匙", "玄关抽屉", tags=["钥匙"], confirmed_at=NOW)
        store.add_item("车钥匙", "书房抽屉", tags=["钥匙"], confirmed_at=NOW)
        got = store.answer("钥匙在哪", NOW)
        self.assertIsNotNone(got)
        # "钥匙" is a tag on both: both are listed, no single guess.
        self.assertIn("多个", got[0])
        self.assertIn("备用钥匙", got[0])
        self.assertIn("车钥匙", got[0])

    def test_question_detection_and_name_extraction(self):
        self.assertTrue(looks_like_question("备用钥匙在哪"))
        self.assertTrue(looks_like_question("耳朵冷有什么保暖的"))
        for q in ("今天有什么安排", "今天天气怎么样", "帮我写一首诗", "你好", ""):
            self.assertFalse(looks_like_question(q), q)
        self.assertEqual(item_name("我的备用钥匙放在哪里"), "备用钥匙")
        self.assertEqual(item_name("查一下充电器在哪"), "充电器")
        self.assertIsNone(item_name("今天有什么安排"))

    def test_seed_from_dict_persists_history(self):
        store = seed_from_dict(RelationsStore(self.root, OWNER), {
            "people": [{"name": "小禾", "aliases": ["禾禾"], "note": "同事", "confirmed_at": NOW.isoformat()}],
            "items": [{"name": "备用钥匙", "location": "书房抽屉", "tags": ["开门"], "confirmed_at": NOW.isoformat(),
                       "history": [{"location": "玄关抽屉", "confirmed_at": NOW.isoformat()}]}],
        })
        loaded = RelationsStore(self.root, OWNER)
        self.assertEqual(loaded.relations.people[0].aliases, ("禾禾",))
        self.assertEqual(len(loaded.relations.where("备用钥匙")["superseded"]), 1)


class RelationsResearchWiring(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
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
        self.store = RelationsStore(self.root / "relations", self.owner)
        self.store.add_item("备用钥匙", "玄关抽屉", aliases=["门钥匙"], tags=["开门"], confirmed_at=NOW)
        self.store.add_item("羽绒服", "卧室衣柜上层", tags=["保暖"], confirmed_at=NOW)

    async def test_location_question_is_answered_locally_without_network(self):
        r = research.Research(self.lab, archive_rag=True)
        r.relations = self.store
        with patch("research.lookup", new_callable=AsyncMock) as remote:
            answer, _ = await r.answer(None, "我的备用钥匙放在哪里", NOW, lambda *a: None, typed=True)
            self.assertIn("玄关抽屉", answer["text"])
            self.assertIn("relation/", answer["sources"])
            remote.assert_not_called()
        # Warmth by explicit tags.
        answer, _ = await r.answer(None, "耳朵冷，家里有什么能保暖的", NOW, lambda *a: None, typed=True)
        self.assertIn("羽绒服", answer["text"])

    async def test_relations_none_keeps_old_behaviour(self):
        r = research.Research(self.lab, archive_rag=True)
        self.assertIsNone(r.relations)
        # Without a relation store the location question is not hijacked.
        answer, _ = await r.answer(None, "我的备用钥匙放在哪里", NOW, lambda *a: None, typed=True)
        self.assertNotIn("玄关抽屉", answer.get("text", ""))

    async def test_unmatched_relation_question_falls_through(self):
        r = research.Research(self.lab, archive_rag=True)
        r.relations = self.store
        # No matching item: falls through to the normal archive/web path, not an invented location.
        answer, _ = await r.answer(None, "我的护照放在哪里", NOW, lambda *a: None, typed=True)
        self.assertNotIn("relation/", answer.get("sources", ""))


if __name__ == "__main__":
    unittest.main()
