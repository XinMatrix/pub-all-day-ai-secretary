"""Project lookup and scoped MCP with disposable identities and local data."""

import asyncio
import datetime as dt
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from archive_request import filters
import live_archive as live
from live_client import connect, request
import project_index as idx
from research import Research


class ProjectTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.phone = self.root / "phone.pub"
        self.phone.write_bytes(b"reader for tests")
        self.owner = live.identity(self.phone)
        self.docs = self.root / "docs"
        self.folder = self.root / "cards"
        self.folder.mkdir()
        self.one = self.folder / "one.md"
        self.one.write_text(
            "# 采集器（样机）\n别名：千叶、采集终端\n编号：Z14\n"
            "户外收集红外反射信号\n使用：[镜头](part/two.md)\n官网ID：sensor",
            encoding="utf8",
        )
        parts = self.folder / "part"
        parts.mkdir()
        (parts / "two.md").write_text("# 镜头\n别名：千叶\n搭配：[[托架]]\n独立标定", encoding="utf8")
        (parts / "three.md").write_text("# 托架\n不对外展示\n官网ID：base", encoding="utf8")
        self.ledger = self.root / "index.json"
        self.update("等待装配")
        idx.register(self.docs, self.owner, self.folder, self.ledger, ["sensor"])

    def update(self, state):
        self.ledger.write_text(
            json.dumps(
                dict(
                    ledgerRows=[
                        dict(id="sensor", name="红外采集", status=state, detail="内部备注"),
                        dict(id="base", name="未批准", status="保密"),
                    ]
                )
            ),
            encoding="utf8",
        )

    def ask(self, query, view="projects", focus=""):
        return idx.answer(self.docs, self.owner, query, view, focus)

    def test_identification(self):
        for query in ("采集终端", "采集器", "Z14", "sensor", "收集红外信号"):
            text, refs = self.ask(query)
            self.assertIn("反射信号", text)
            self.assertIn("one.md#L4", refs)
        self.assertIn("多个候选", self.ask("千叶")[0])
        self.assertIsNone(self.ask("完全无关的设备"))
        self.assertIn("3张", self.ask("项目", "project_list")[0])

    def test_paths_and_no_inferred_links(self):
        text, refs = self.ask("托架", "project_links", "采集器")
        self.assertIn("镜头", text)
        self.assertIn("one.md#L5", refs)
        self.assertIn("part/two.md#L3", refs)
        (self.folder / "extra.md").write_text("# 第四项\n同名：[[千叶]]", encoding="utf8")
        self.assertIn("没有找到", self.ask("第四项", "project_links", "托架")[0])
        self.assertIsNone(self.ask("托架", "project_links", "不在库里"))

    def test_refresh_and_revoke(self):
        self.assertIn("等待装配", self.ask("Z14")[0])
        self.update("已装配")
        self.assertIn("已装配", self.ask("Z14")[0])
        self.assertNotIn("内部备注", self.ask("Z14")[0])
        self.assertNotIn("未批准", self.ask("托架")[0])
        self.assertIsNone(idx.answer(self.docs, "b" * 24, "采集器"))
        self.one.unlink()
        self.assertIsNone(self.ask("Z14"))
        self.assertNotIn("采集器", self.ask("镜头")[0])
        idx.revoke(self.docs, self.owner)
        self.assertIsNone(self.ask("镜头"))

    def test_boundaries(self):
        hidden = self.root / "outside.md"
        hidden.write_text("# 不在目录", encoding="utf8")
        os.link(hidden, self.folder / "link.md")
        (self.folder / "private").mkdir()
        (self.folder / "private" / "x.md").write_text("# 私有内容", encoding="utf8")
        (self.folder / "extra.md").write_text(
            "# 补充\n~~~\n代码正文\n~~~\n<!--隱藏-->\npassword:禁止\n关联：[外部](../outside.md)",
            encoding="utf8",
        )
        visible = json.dumps(idx.load(self.docs, self.owner), ensure_ascii=False)
        for term in ("不在目录", "私有内容", "代码正文", "隱藏", "禁止", "未批准", "内部备注"):
            self.assertNotIn(term, visible)
        with self.assertRaises(ValueError):
            idx.load(self.docs, "..")
        with self.assertRaises(FileExistsError):
            idx.register(self.docs, self.owner, self.folder)
        with self.assertRaises(ValueError):
            filters(dict(action="archive", view="projects", query="x", path="x"))
        with self.assertRaises(ValueError):
            filters(dict(action="archive", view="project_links", query="x", focus=["y"]))

    def test_research(self):
        r = Research.__new__(Research)
        r.lab = SimpleNamespace(phone=SimpleNamespace(file=self.phone))
        r.archive_rag = True
        r.document_dir = self.docs
        scope = filters(dict(action="archive", view="project_links", query="Z14", focus="托架"))
        reply = r.local_lookup("Z14", dt.datetime.now(), scope=scope)
        self.assertTrue(reply["private"])
        self.assertIn("镜头", reply["text"])
        self.phone.write_bytes(b"another phone")
        self.assertIsNone(r.local_lookup("Z14", dt.datetime.now(), scope=scope))

    def test_scoped_links(self):
        with self.assertRaises(ValueError):
            live.issue(self.root / "bad.d80", self.phone, documents=self.docs, project=["../outside.md"])
        grant = self.root / "pair.d80"
        live.issue(grant, self.phone, documents=self.docs, project=["one.md", "part/two.md"])
        data = list(live.records(live.read_access(grant)))
        self.assertIn("使用 镜头", str(data))
        self.assertNotIn("托架", str(data))
        idx.revoke(self.docs, self.owner)
        idx.register(self.docs, self.owner, self.folder)
        with self.assertRaises(ValueError):
            list(live.records(live.read_access(grant)))

    def test_mcp_live_grant(self):
        from test_mcp_host_sdk import _sdk_available

        if not _sdk_available():
            self.skipTest("optional MCP SDK unavailable")
        self.grant = self.root / "scope.d80"
        live.issue(self.grant, self.phone, documents=self.docs, project=["one.md"])
        asyncio.run(self.exercise())

    async def exercise(self):
        async with connect(self.grant) as session:

            async def find(term):
                return await request(session, "search_archive", query=term)

            self.assertEqual((await request(session, "describe_scope"))["total"], 1)
            self.assertEqual((await find("镜头"))["count"], 0)
            hit = (await find("红外"))["hits"][0]["id"]
            text = (await request(session, "read_source", id=hit))["source"]["text"]
            self.assertIn("one.md#L4", text)
            self.one.write_text("# 采集器\n新版已验收", encoding="utf8")
            self.assertIsNone(await request(session, "read_source", id=hit))
            self.assertEqual((await find("新版"))["count"], 1)
            live.revoke(self.grant)
            self.assertIsNone(await find("新版"))
