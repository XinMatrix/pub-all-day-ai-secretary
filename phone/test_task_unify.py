"""Synthetic tests for unified phone/PC task view (S12 foundation)."""

import datetime as dt
import unittest

from task_unify import (
    UnifiedTask,
    brief,
    change,
    content_key,
    find,
    merge,
    pc_tasks,
    pending,
    phone_tasks,
)

NOW = dt.datetime(2032, 6, 15, 18, 0)


def state_with(added, closed=None, later=None):
    return {"added": added, "closed": closed or {}, "later": later or {}}


def pc_row(id, text, at, **extra):
    return dict(id=id, kind="task", text=text, at=at.isoformat(timespec="seconds"), done=False, origin="桌面提醒", **extra)


class TaskUnifyTest(unittest.TestCase):
    def test_merge_sources_and_sort(self):
        pc = pc_tasks(state_with([pc_row("a", "把白鹭项目的发票交给财务。", NOW + dt.timedelta(hours=2))]))
        phone = phone_tasks([dict(id="1", text="给妈妈打电话", due=NOW + dt.timedelta(hours=1))])
        items = merge(pc, phone)
        self.assertEqual([t.source for t in items], ["phone", "pc"])
        self.assertEqual(items[0].text, "给妈妈打电话")
        self.assertEqual(items[1].state, "open")

    def test_dedup_same_text_and_due(self):
        pc = pc_tasks(state_with([pc_row("a", "把发票交给财务。", NOW + dt.timedelta(hours=2))]))
        phone = phone_tasks([dict(id="1", text=" 把发票交给财务 ", due=NOW + dt.timedelta(hours=2, seconds=20))])
        items = merge(pc, phone)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].source, "pc")
        self.assertIn("alias:phone-1", items[0].note)
        self.assertEqual(find(items, "phone-1").id, items[0].id)

    def test_same_text_different_time_not_deduped(self):
        pc = pc_tasks(state_with([pc_row("a", "交房租", NOW + dt.timedelta(days=1))]))
        phone = phone_tasks([dict(id="1", text="交房租", due=NOW + dt.timedelta(days=3))])
        self.assertEqual(len(merge(pc, phone)), 2)

    def test_owner_filter_and_candidate_state(self):
        rows = [
            pc_row("a", "甲的任务", NOW, owner="owner-a"),
            pc_row("b", "乙的任务", NOW, owner="owner-b"),
            pc_row("c", "待核对的承诺", NOW, candidate=True, owner="owner-a"),
        ]
        got = pc_tasks(state_with(rows), owner="owner-a")
        self.assertEqual([t.text for t in got], ["甲的任务", "待核对的承诺"])
        self.assertEqual(got[1].state, "tentative")

    def test_closed_and_later_states(self):
        row = pc_row("a", "归还图书", NOW + dt.timedelta(hours=1))
        from planner import token

        state = state_with([row], closed={token(row): NOW.isoformat(timespec="minutes")})
        got = pc_tasks(state)
        self.assertEqual(got[0].state, "done")
        later = (NOW + dt.timedelta(minutes=15)).isoformat(timespec="seconds")
        state2 = state_with([row], later={token(row): later})
        self.assertEqual(pc_tasks(state2)[0].due, NOW + dt.timedelta(minutes=15))

    def test_change_actions_and_alias(self):
        pc = pc_tasks(state_with([pc_row("a", "交房租", NOW + dt.timedelta(days=1))]))
        phone = phone_tasks([dict(id="1", text="交房租", due=NOW + dt.timedelta(days=1))])
        items = merge(pc, phone)
        items = change(items, "phone-1", "done")
        self.assertEqual(find(items, "pc-a").state, "done")
        items = change(items, "pc-a", "reopen")
        self.assertEqual(find(items, "pc-a").state, "open")
        items = change(items, "pc-a", "later", now=NOW)
        self.assertEqual(find(items, "pc-a").due, NOW + dt.timedelta(days=1, minutes=15))
        items = change(items, "pc-a", "cancel")
        self.assertEqual(find(items, "pc-a").state, "cancelled")
        with self.assertRaises(KeyError):
            change(items, "missing", "done")
        with self.assertRaises(ValueError):
            change(items, "pc-a", "explode")
        with self.assertRaises(ValueError):
            change(items, "pc-a", "later")

    def test_pending_and_brief(self):
        pc = pc_tasks(state_with([
            pc_row("a", "已过期", NOW - dt.timedelta(hours=1)),
            pc_row("b", "马上到", NOW + dt.timedelta(minutes=5)),
            pc_row("c", "以后", NOW + dt.timedelta(days=1)),
        ]))
        phone = phone_tasks([dict(id="1", text="手机提醒", due=NOW - dt.timedelta(minutes=5), done=False)])
        items = merge(pc, phone)
        due = pending(items, NOW)
        # pending() is sorted by due time (oldest overdue first).
        self.assertEqual([t.text for t in due], ["已过期", "手机提醒"])
        b = brief(items, NOW)
        self.assertEqual(b["open"], 4)
        self.assertEqual(b["due"], 2)
        self.assertEqual(b["titles"], ["已过期", "手机提醒"])

    def test_invalid_state_and_missing_fields(self):
        with self.assertRaises(ValueError):
            merge([UnifiedTask("x", "t", NOW, state="bogus")])
        self.assertEqual(phone_tasks([dict(id="1", text="  ")]), [])
        # content_key is stable for punctuation/space variants.
        self.assertEqual(content_key("交房租。", NOW), content_key(" 交房租 ", NOW.replace(second=10)))
        self.assertNotEqual(content_key("交房租", NOW), content_key("交房租", NOW + dt.timedelta(hours=1)))


if __name__ == "__main__":
    unittest.main()
