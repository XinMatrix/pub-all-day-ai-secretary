"""Synthetic microphone, encrypted background page and paired retrieval."""
import asyncio
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from aiohttp import web
from agent import Agent
from bridge import Lab, deliver_reply
import reading_pages as pages
from research import owner_id
from test_skills80 import Response
import voice_turn as voice


class ReadingTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.shelf = pages.Pages(self.root)
        self.owner = "a"*24

    async def test_overview_only_names_then_one_consented_task(self):
        question = "一套录音系统有什么？"
        packet = dict(recipient="assistant", scope="direct", kind="overview", subject="录音系统",
                      items=["采集", "处理", "监听"], offer="near", say="此处即使有长稿也不能读")
        messages = [dict(role="user", content=question)]
        with patch("voice_turn.cloud_link.post", return_value=Response(
                dict(choices=[dict(finish_reason="stop", message=dict(content=json.dumps(packet)))]))):
            kind, text = await voice.classify(None, "test", messages, True, "self", {})
        self.assertEqual(kind, "overview_near")
        self.assertIn("三", text)
        self.assertNotIn("长稿", text)
        offers = pages.Offers()
        submit = Mock(return_value="b"*32)
        first = offers.respond(kind, text, epoch=2, clip=1, prompt=question, previous="",
                               available=True, recent=False, submit=submit)
        self.assertIn("电脑后台", first.reply)
        submit.assert_not_called()
        messages.extend([dict(role="assistant",content=first.reply),dict(role="user",content="可以")])
        last = offers.begin(2,2,messages,"self",None)
        self.assertIn(question, last)
        self.assertIn(text, last)
        self.assertNotIn("电脑后台", last)
        accept = offers.respond("reading_yes", "", epoch=2,clip=2,prompt="可以",previous=last,
                                available=True,recent=False,submit=submit)
        emit = AsyncMock()
        await deliver_reply(emit, accept)
        submit.assert_called_once_with(last)
        self.assertFalse(offers.begin(2,2,messages,"self",None))
        self.assertEqual(emit.await_args.kwargs["reading"], "b"*32)
        self.assertNotIn("b"*32, accept.reply)

    async def test_mobile_hint_is_silent_and_requires_a_specific_request(self):
        offers, submit = pages.Offers(), Mock(return_value="c"*32)
        first = offers.respond("overview","分类。",epoch=7,clip=3,prompt="提问",previous="",
                               available=True,recent=False,submit=submit)
        self.assertEqual(first.reply, "分类。")
        self.assertIn("网页", first.screen)
        messages = [dict(role="user",content="提问"),dict(role="assistant",content=first.reply),
                    dict(role="user",content="好")]
        prev = offers.begin(7,4,messages,"self",None)
        args = dict(epoch=7,clip=4,previous=prev,available=True,recent=True,submit=submit)
        self.assertEqual(offers.respond("reading_yes","",prompt="好",**args).action,"ignore")
        submit.assert_not_called()
        offers.respond("reading_previous","",prompt="整理成网页",**args)
        submit.assert_called_once_with(prev)

    async def test_denied_or_stale_never_generates(self):
        submit = Mock()
        for epoch,clip,speaker,bg in [(2,4,"self",None),(1,3,"self",None),(1,4,"",None),(1,4,"self","转述")]:
            offers = pages.Offers()
            first = offers.respond("overview","内容",epoch=1,clip=3,prompt="提问",previous="",
                                   available=True,recent=False,submit=submit)
            history = [dict(role="user",content="提问"),dict(role="assistant",content=first.reply),
                       dict(role="user",content="好")]
            self.assertFalse(offers.begin(epoch,clip,history,speaker,bg))
        for kind,previous in [("reading_yes",""),("reading_no","题目")]:
            offers.respond(kind,"",epoch=1,clip=4,prompt="不用",previous=previous,available=True,
                           recent=False,submit=submit)
        for speaker,bg in [("",None),("different",None),("self","背景")]:
            await voice.route(history,True,speaker,None,AsyncMock(return_value=("reading_new","")),
                              lambda:True,background=bg,reading=submit)
        submit.assert_not_called()
        with patch("reading_pages.desktop",return_value=(5,100)):
            self.assertTrue(pages.pc_recent({}))
            self.assertFalse(pages.pc_recent({"位置线索":"移动中"}))

    async def test_page_is_private_escaped_and_reopens(self):
        phone = SimpleNamespace(file=self.root/"fixture")
        phone.file.write_bytes(b"synthetic")
        owner = owner_id(phone)
        result = AsyncMock(return_value=("<title>", "## 一节\n<script>bad()</script>"))
        token = self.shelf.start(owner,"主题",result)
        self.assertEqual(self.shelf.get(owner,token)["state"],"pending")
        await asyncio.gather(*list(self.shelf.jobs.values()))
        reopened = pages.Pages(self.root)
        self.assertNotIn(b"bad()", reopened.path(owner,token).read_bytes())
        self.assertEqual(reopened.get(self.owner,token)["state"],"missing")
        with self.assertRaises(ValueError):
            reopened.get(owner,"../fake")
        lab = SimpleNamespace(pages=reopened,phone=phone)
        req = SimpleNamespace(host="127.0.0.1:18445",path="/reading/"+token)
        page = await Lab.monitor(lab,req)
        self.assertIn("&lt;script&gt;",page.text)
        self.assertNotIn("<script>",page.text)
        self.assertEqual(page.headers["Cache-Control"],"no-store")
        req.path="/reading"
        self.assertIn(token,(await Lab.monitor(lab,req)).text)
        req.host="outside"
        with self.assertRaises(web.HTTPForbidden):
            await Lab.monitor(lab,req)

        agent = SimpleNamespace(busy=False,halt=asyncio.Event())
        writer = Mock(drain=AsyncMock())
        packet = json.dumps(dict(op="reading",token=token)).encode()
        await Agent.session(agent, AsyncMock(readline=AsyncMock(return_value=packet)), writer,
                            lambda key:reopened.get(owner,key))
        reply = json.loads(writer.write.call_args.args[0])
        self.assertEqual(reply["html"],page.text)

    async def test_direct_request_uses_original_topic_never_a_model_title(self):
        raw = "把这次展会的常用展具类型做成网页。"
        messages = [dict(role="user", content=raw)]
        offer = pages.Offers()
        submit = Mock(return_value="c"*32)

        async def classify():
            packet = dict(recipient="assistant",scope="direct",kind="reading_new",say="",subject="无关标题")
            result = Response(dict(choices=[dict(finish_reason="stop",message=dict(content=json.dumps(packet)))]))
            with patch("voice_turn.cloud_link.post",return_value=result):
                return await voice.classify(None,"test",messages,True,"self",{})

        def read(kind, answer):
            return offer.respond(kind,answer,epoch=1,clip=1,prompt=raw,previous="",recent=False,
                                 available=True,submit=submit)

        reply = await voice.route(messages,True,"self",None,classify,lambda:True,reading=read)
        self.assertEqual(reply.reading,"c"*32)
        submit.assert_called_once_with(raw)

    async def test_failed_generation_is_not_completion(self):
        token = self.shelf.start(self.owner,"主题",AsyncMock(side_effect=OSError()))
        await asyncio.gather(*list(self.shelf.jobs.values()))
        self.assertEqual(self.shelf.get(self.owner,token)["state"],"missing")
