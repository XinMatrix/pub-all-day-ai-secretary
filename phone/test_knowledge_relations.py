"""Synthetic tests for people/alias and item-location relations (S7 foundation)."""

import datetime as dt
import tempfile
import unittest
from pathlib import Path

from knowledge_relations import Item, Person, Relations

NOW = dt.datetime(2032, 6, 15, 18, 0)


class PeopleTest(unittest.TestCase):
    def setUp(self):
        self.rel = Relations()

    def test_alias_resolution_and_full_name_priority(self):
        self.rel.add_person("小禾", aliases=["禾禾"], note="同事")
        self.rel.add_person("小禾苗", aliases=["苗苗"], note="邻居")
        got = self.rel.resolve("禾禾今天来了")
        self.assertEqual([p.name for p in got], ["小禾"])
        # Full name wins over a shorter name contained in it.
        self.assertEqual([p.name for p in self.rel.resolve("小禾苗来了")], ["小禾苗"])
        self.assertEqual([p.name for p in self.rel.resolve("今天天气不错")], [])

    def test_same_name_ambiguity_returns_both_not_a_guess(self):
        rel = Relations()
        rel.add_person("周宁", note="烘焙课老师")
        rel.add_person("周宁", note="羽毛球教练")
        # add_person with the same name replaces (same person, updated note);
        # two different people need distinct names or aliases.
        self.assertEqual(len(rel.people), 1)
        rel = Relations([Person("周宁", ("烘焙老师",)), Person("周宁", ("周教练",))])
        person, choices = rel.disambiguate("周宁")
        self.assertIsNone(person)
        self.assertEqual(len(choices), 2)

    def test_alias_collision_is_rejected(self):
        self.rel.add_person("小禾", aliases=["禾禾"])
        with self.assertRaises(ValueError):
            self.rel.add_person("小乔", aliases=["禾禾"])
        with self.assertRaises(ValueError):
            self.rel.add_person("")

    def test_update_person_aliases(self):
        self.rel.add_person("小禾", aliases=["禾禾"])
        self.rel.add_person("小禾", aliases=["禾苗"], note="同事")
        self.assertEqual(len(self.rel.people), 1)
        self.assertEqual(self.rel.people[0].aliases, ("禾苗",))
        self.assertEqual(self.rel.people[0].note, "同事")


class ItemsTest(unittest.TestCase):
    def setUp(self):
        self.rel = Relations()

    def test_location_update_supersedes_old_and_keeps_history(self):
        self.rel.add_item("备用钥匙", "玄关抽屉的红色信封里", confirmed_at=NOW)
        self.rel.move_item("备用钥匙", "书房抽屉", confirmed_at=NOW + dt.timedelta(days=2))
        got = self.rel.where("备用钥匙")
        self.assertEqual(got["location"], "书房抽屉")
        self.assertEqual(len(got["superseded"]), 1)
        self.assertIn("玄关", got["superseded"][0]["location"])
        text = self.rel.answer_where("备用钥匙")
        self.assertIn("书房抽屉", text)
        self.assertIn("玄关", text)
        self.assertIn("最新确认", text)

    def test_alias_and_tag_search_and_forget(self):
        self.rel.add_item("备用钥匙", "玄关抽屉", aliases=["门钥匙"], tags=["开门", "玄关"])
        self.rel.add_item("羽绒服", "卧室衣柜上层", tags=["保暖", "冬天"])
        self.rel.add_item("围巾", "客厅衣帽架", tags=["保暖"])
        self.assertEqual(self.rel.find_items("门钥匙在哪")[0].name, "备用钥匙")
        warm = {i.name for i in self.rel.warm_items("耳朵冷，家里有什么能保暖的")}
        self.assertEqual(warm, {"羽绒服", "围巾"})
        self.assertTrue(self.rel.forget_item("围巾"))
        self.assertFalse(self.rel.forget_item("围巾"))
        self.assertNotIn("围巾", {i.name for i in self.rel.warm_items("保暖")})

    def test_missing_item_and_unknown_location_never_invented(self):
        self.rel.add_item("充电器", "")
        self.assertIsNone(self.rel.where("充电器"))
        self.assertIsNone(self.rel.where("不存在的东西"))
        self.assertIn("没有查到", self.rel.answer_where("不存在的东西"))
        with self.assertRaises(KeyError):
            self.rel.move_item("不存在的东西", "某处")
        with self.assertRaises(ValueError):
            self.rel.move_item("充电器", "   ")

    def test_second_location_after_move_without_history_loss(self):
        self.rel.add_item("雨伞", "门口伞架", confirmed_at=NOW)
        self.rel.move_item("雨伞", "阳台", confirmed_at=NOW + dt.timedelta(days=1))
        self.rel.move_item("雨伞", "车里", confirmed_at=NOW + dt.timedelta(days=3))
        got = self.rel.where("雨伞")
        self.assertEqual(got["location"], "车里")
        self.assertEqual([h["location"] for h in got["superseded"]], ["门口伞架", "阳台"])

    def test_save_load_roundtrip(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "relations.json"
        self.rel.add_person("小禾", aliases=["禾禾"], confirmed_at=NOW)
        self.rel.add_item("备用钥匙", "玄关抽屉", tags=["开门"], confirmed_at=NOW)
        self.rel.move_item("备用钥匙", "书房抽屉", confirmed_at=NOW + dt.timedelta(days=1))
        self.rel.save(path)
        loaded = Relations.load(path)
        self.assertEqual(loaded.people[0].aliases, ("禾禾",))
        self.assertEqual(loaded.where("备用钥匙")["location"], "书房抽屉")
        self.assertEqual(len(loaded.where("备用钥匙")["superseded"]), 1)
        # Tags survive the roundtrip and match by tag, not by item name.
        self.assertEqual([i.name for i in loaded.warm_items("开门")], ["备用钥匙"])
        self.assertEqual(loaded.warm_items("耳朵冷"), [])
        self.assertEqual(Relations.load(Path(tmp.name) / "missing.json").items, {})


if __name__ == "__main__":
    unittest.main()
