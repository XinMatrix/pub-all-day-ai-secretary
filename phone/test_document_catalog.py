"""Synthetic tests for the page-level document catalog (S10 foundation)."""

import datetime as dt
import unittest

from document_catalog import DocGrant, DocumentCatalog, Page

NOW = dt.datetime(2032, 6, 15, 18, 0)
OTHER = "another-device"


def page(doc_id, title, page_no, text, owner="synthetic-A", at=NOW, locator=""):
    return Page(owner, doc_id, title, page_no, at, text, locator or f"doc/{doc_id}/p{page_no}")


class DocumentCatalogTest(unittest.TestCase):
    def setUp(self):
        self.pages = [
            page("menu", "白鹭项目菜单", 1, "白鹭项目菜单。前菜是凉拌黄瓜，主菜有清蒸鲈鱼。"),
            page("menu", "白鹭项目菜单", 2, "主菜第二页：红烧肉每份六十八元，清蒸鲈鱼每份八十八元。"),
            page("menu", "白鹭项目菜单", 3, "甜点是桂花糕，每份十八元；饮品有茉莉花茶。"),
            page("invoice", "样品发票", 1, "发票抬头：远航公司。金额合计三百元。"),
            page("invoice", "样品发票", 2, "发票备注：由财务部在六月二十日前归档。"),
            page("secret", "另一设备的文档", 1, "另一台设备的秘密报价是九百元。", owner=OTHER),
        ]
        self.cat = DocumentCatalog("synthetic-A", self.pages)

    def test_page_level_search_and_citation(self):
        res = self.cat.answer("红烧肉每份多少钱", DocGrant("synthetic-A"))
        self.assertEqual(res.status, "answered")
        self.assertTrue(res.evidence)
        top = res.evidence[0].page
        self.assertEqual((top.doc_id, top.page), ("menu", 2))
        self.assertIn("第2页", res.text)
        self.assertIn("六十八元", res.text)
        self.assertIn("第2页", top.cite())

    def test_other_owner_and_doc_grant_filtering(self):
        res = self.cat.answer("秘密报价", DocGrant("synthetic-A"))
        self.assertEqual(res.status, "insufficient")
        res = self.cat.answer("发票金额", DocGrant("synthetic-A"))
        self.assertEqual(res.status, "answered")
        self.assertTrue(all(h.page.doc_id == "invoice" for h in res.evidence))
        # Restricting the grant to a different document hides invoice pages.
        res = self.cat.answer("发票金额", DocGrant("synthetic-A", doc_ids={"menu"}))
        self.assertEqual(res.status, "insufficient")
        # A grant for another owner is rejected.
        denied = self.cat.answer("菜单", DocGrant(OTHER))
        self.assertEqual(denied.status, "denied")

    def test_date_window_grant(self):
        early = DocGrant("synthetic-A", start=NOW - dt.timedelta(days=1), end=NOW)
        self.assertEqual(self.cat.answer("清蒸鲈鱼", early).status, "insufficient")
        later = DocGrant("synthetic-A", start=NOW, end=NOW + dt.timedelta(days=1))
        self.assertEqual(self.cat.answer("清蒸鲈鱼", later).status, "answered")

    def test_reader_fingerprint_fail_closed(self):
        calls = []
        store = {(p.doc_id, p.page): p for p in self.pages if p.owner == "synthetic-A"}

        def reader(owner, doc_id, page_no):
            calls.append((owner, doc_id, page_no))
            return store.get((doc_id, page_no))

        cat = DocumentCatalog("synthetic-A", self.pages, reader=reader)
        res = cat.answer("清蒸鲈鱼", DocGrant("synthetic-A"))
        self.assertEqual(res.status, "answered")
        self.assertTrue(calls)
        # Change the authoritative page after the snapshot: stale hit must be dropped.
        store[("menu", 2)] = page("menu", "白鹭项目菜单", 2, "主菜第二页：已售罄。")
        res = cat.answer("清蒸鲈鱼", DocGrant("synthetic-A"))
        self.assertNotIn("八十八", res.text.replace("八十八", "88") if False else res.text)
        self.assertTrue(all(h.page.page != 2 for h in res.evidence))
        # Missing page drops too.
        del store[("menu", 2)]
        res = cat.answer("清蒸鲈鱼", DocGrant("synthetic-A"))
        self.assertTrue(all(h.page.page != 2 for h in res.evidence))

    def test_invalid_inputs_and_limits(self):
        with self.assertRaises(ValueError):
            self.cat.search("", DocGrant("synthetic-A"))
        with self.assertRaises(ValueError):
            self.cat.search("菜单", DocGrant("synthetic-A"), limit=6)
        with self.assertRaises(ValueError):
            Page("synthetic-A", "menu", "t", 0, NOW, "x")
        with self.assertRaises(ValueError):
            Page("synthetic-A", "menu", "t", 1, dt.datetime.now(dt.timezone.utc), "x")
        with self.assertRaises(PermissionError):
            self.cat.search("菜单", DocGrant(OTHER))
        # Duplicate page with different text is rejected.
        with self.assertRaises(ValueError):
            DocumentCatalog("synthetic-A", [page("a", "t", 1, "one"), page("a", "t", 1, "two")])

    def test_no_match_and_empty_catalog(self):
        res = self.cat.answer("火星大气组成", DocGrant("synthetic-A"))
        self.assertEqual(res.status, "insufficient")
        empty = DocumentCatalog("synthetic-A", [])
        self.assertEqual(empty.answer("菜单", DocGrant("synthetic-A")).status, "insufficient")


if __name__ == "__main__":
    unittest.main()
