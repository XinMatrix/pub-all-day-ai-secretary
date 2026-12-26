"""Only synthetic media, documents and generated device identities."""
import asyncio
import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from day_book import DayBook
from diary_index import DiaryIndex
from live_archive import LiveArchive, SnapshotError, issue, identity, revoke
from live_client import connect, request
from planner import Planner
from relations_source import RelationsStore

NOW = dt.datetime(2026,12,25,8,30)


class LiveTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.phone = self.root/"phone.pub"
        self.phone.write_bytes(b"test-reader")
        self.owner = identity(self.phone)
        self.doc = self.root/"docs"/self.owner/"receipt.json"
        self.doc.parent.mkdir(parents=True)
        self.document("尾款三万元")
        (self.doc.parent/"other.txt").write_text("未授权的合同",encoding="utf8")
        self.store = RelationsStore(self.root/"relations",self.owner)
        self.store.add_person("钟青",aliases=("小青",),note="校对负责人",confirmed_at=NOW)
        self.store.add_item("书签","木盒",confirmed_at=NOW)
        self.store.add_item("相册","未授权的柜子",confirmed_at=NOW)
        self.plan = Planner(self.root)
        self.job = self.plan.add("检查样稿",NOW,self.owner)
        self.other = self.plan.add("另一台设备",NOW,"other")
        self.book = DayBook(self.root/"audio",self.phone)
        with patch("day_book.encrypted"):
            raw="钟青喜欢杏子"
            item=self.book.record(raw,raw,True,NOW,annotated=True)
            DiaryIndex(self.book,self.owner).append(NOW,item.uid,raw,
                fact=dict(kind="preference",field="水果",value="杏子",subject="钟青"))
        self.grant = self.root/"scope.d80"
        self.selection = dict(documents=self.root/"docs",document=["receipt.json"],relations=self.root/"relations",
                              person=["钟青"],item=["书签"],plans=self.root,task=[self.job["id"]],
                              audio=self.root/"audio",subject=["钟青"])

    def document(self,value):
        self.doc.write_text(json.dumps(dict(title="装订合同",at=NOW.isoformat(),pages=[
            dict(page=4,text="钟青负责校对，"+value)]),ensure_ascii=False),encoding="utf8")

    def test_limited_collection_and_unpair(self):
        self.assertEqual(issue(self.grant,self.phone,**self.selection),5)
        self.assertNotIn("书签".encode(),self.grant.read_bytes())
        a=LiveArchive(self.grant)
        self.addCleanup(a.close)
        text=a._read_bytes().decode()
        self.assertIn("木盒",text)
        self.assertNotIn("未授权",text)
        self.assertNotIn("另一台设备",text)
        self.phone.write_bytes(b"new-key")
        with self.assertRaises(SnapshotError):
            a.current()
        self.assertIsNone(a._state)
        revoke(self.grant)
        self.assertFalse(self.grant.exists())

    def test_regrant_cannot_reopen_existing_client(self):
        issue(self.grant,self.phone,**self.selection)
        a=LiveArchive(self.grant)
        self.addCleanup(a.close)
        revoke(self.grant)
        issue(self.grant,self.phone,**self.selection)
        with self.assertRaises(SnapshotError):
            a.current()

    def test_outside_selection_and_wrong_owner(self):
        for change in (dict(task=[self.other["id"]]),dict(document=["../other.txt"]),
                       dict(item=["不存在"]),dict(document=["C:secret.txt"])):
            with self.assertRaises(ValueError):
                issue(self.grant,self.phone,**(self.selection|change))
            self.assertFalse(self.grant.exists())

    def test_official_client_live_revisions_and_revocation(self):
        from test_mcp_host_sdk import _sdk_available
        if not _sdk_available():
            self.skipTest("optional MCP SDK unavailable")
        issue(self.grant,self.phone,**self.selection)
        asyncio.run(self.exercise())

    async def exercise(self):
        async with connect(self.grant) as session:
            async def lookup(q):
                return await request(session,"search_archive",query=q)
            scope = await request(session,"describe_scope")
            self.assertEqual(scope["total"],5)
            ids={}
            for term in ("书签","样稿","装订合同","杏子","小青"):
                result=await lookup(term)
                self.assertGreater(result["count"],0,term)
                ref=ids[term]=result["hits"][0]["id"]
                row=await request(session,"read_source",id=ref)
                self.assertIn(term,row["source"]["text"])
            from mcp.shared.exceptions import MCPError
            with self.assertRaises(MCPError):
                await request(session,"search_archive",query="书签",owner="other")
            self.store.move_item("书签","相机包",confirmed_at=NOW)
            self.document("尾款五万元")
            self.plan.change(self.job,"close",NOW)
            for term in ("书签","装订合同","样稿"):
                self.assertIsNone(await request(session,"read_source",id=ids[term]))
            for term,value in (("书签","相机包"),("装订合同","五万元")):
                self.assertIn(value,(await lookup(term))["hits"][0]["excerpt"])
            self.assertEqual((await request(session,"describe_scope"))["total"],4)
            self.doc.unlink()
            self.store.forget_item("书签")
            self.assertEqual((await request(session,"describe_scope"))["total"],2)
            revoke(self.grant)
            self.assertIsNone(await lookup("小青"))
            self.assertIsNone(await request(session,"read_source",id=ids["杏子"]))
            self.assertIsNone(await request(session,"describe_scope"))
