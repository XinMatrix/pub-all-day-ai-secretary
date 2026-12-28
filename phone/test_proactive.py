"""Fictional users only. Exercise the production agent, encrypted state and model boundary."""
import asyncio
import datetime as dt
import json
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from agent import Agent
from day_book import DayBook
from knowledge import Knowledge
from memory_store import MemoryStore
from personal import Library
import proactive as pa
import voice_turn as vt
import proactive_research as pr
from research import Research, owner_id
from web_answer import Page


class Model:
    def __init__(self):
        self.calls = []
        self.show = self.passed = True
        self.bad = False

    async def ask(self, instruction, context):
        await self.guard()
        self.calls.append((instruction, json.loads(json.dumps(context))))
        if instruction == pa.outcomes.REFLECT:
            return getattr(self, "reflection", {})
        if instruction == pr.TEMPORAL:
            return dict(time_updates=[], consider=False)
        if instruction == pr.HORIZONS:
            return dict(daily=["公开工具", "开放数据"], explore=["花卉分拣的实际流程"])
        if instruction == pr.DISCOVER:
            return dict(hypothesis="有空档", read=list(context["directory"]), topic="P1")
        if "choices" in context:
            return dict(pick="")
        if "queries" not in context and "date" in context and "topic" in context:
            return dict(queries=[])
        if instruction == pr.PUBLIC:
            return dict(open="W1", query="公开工坊 开放时段")
        if instruction == pr.CHECK:
            return {"pass": self.passed}
        if not self.show:
            return dict(show=False, review_hours=3)
        proof = [dict(id=k, quote="不存在" if self.bad else r["text"])
                 for k, r in context["records"].items()]
        return dict(show=True, topic="打样档期", advice="先核实连续空档。", why="减少等待。",
                    against="可能影响交付。", check="以交付时间为准。", proof=proof, review_hours=2)

    async def search(self, query):
        self.calls.append(("search", query))
        return [Page("开放日", "https://example.org/open", "周三开放")]

    async def fetch(self, page):
        return "工坊周三可约"


class Advice(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        phone = SimpleNamespace(file=self.root / "key")
        phone.file.write_bytes(b"synthetic")
        self.now = dt.datetime.now()
        self.owner = owner_id(phone)
        self.agent = Agent(Knowledge(Library(self.root / "example")))
        self.lab = lab = SimpleNamespace(day=DayBook(self.root, phone.file), phone=phone,
            memory=MemoryStore(self.root / "mem"), agent=self.agent, stop=asyncio.Event(),
            key="fixture", busy=False, text_busy=False, updating=False, recovering=False)
        lab.research = Research(lab, archive_rag=True)
        self.addCleanup(lab.research.close_archive_index)
        lab.research.long_memory = True
        lab.research.document_dir = self.root / "docs"
        self.model = Model()

        def provider(lab, client, guard):
            self.model.guard = guard
            return self.model

        self.engine = self.agent.proactive = pa.Proactive(lab, provider=provider)
        self.note = dict(id="1a"*16, revision=1, text="虚构工坊的打样要连续六小时",
                         source="manual", confirmed=1700000000123)
        lab.memory.save(self.note, self.owner)

    def request(self, action="view", **kw):
        if action != "view":
            kw.setdefault("rev", self.request()["rev"])
        return self.agent.request(dict(op="advice", action=action, **kw))

    def enable(self, enabled=True, files=False, topics=None):
        return self.request("configure", enabled=enabled, files=files, topics=topics or [])

    def allow_voice(self):
        self.request("configure", enabled=True, files=False, topics=[], voice_follow=True)
        self.dialogue = vt.FollowSession()
        self.turns = []

    async def say(self, phrase, kind, choice=None, epoch=1, speaker="self"):
        self.turns.append(dict(role="user", content=phrase))
        async def think():
            return kind, ""
        async def select(instruction, context):
            self.assertEqual(instruction, vt.FOLLOW_MATCH)
            self.assertIsNotNone(choice)
            return choice
        async def follow(intent):
            return await self.dialogue.handle(intent, epoch, self.turns, self.owner, self.engine,
                                               SimpleNamespace(ask=select), lambda: True)
        d = await vt.route(self.turns, len(self.turns)==1, speaker, None, think, lambda: True, follow=follow)
        if d.reply:
            self.turns.append(dict(role="assistant", content=d.reply))
        return d.reply

    async def test_voice_progress_recall_and_result(self):
        self.allow_voice()
        await self.engine.cycle(self.now)
        card = self.request()["card"]
        choose = dict(key="F1", anchor=card["topic"])
        await self.say("我想试试你说的打样办法", "follow", dict(choose, action="accept", quote="我想试试"))
        self.assertFalse(self.request()["tracking"])
        await self.say("可以，跟进这件事", "follow_yes")
        target, = self.request()["tracking"]
        self.assertFalse(target["updates"])
        self.turns = []
        await self.say("上次那个试了", "follow", dict(action="clarify"))
        await self.say("样品没有通过验收", "follow", dict(choose, action="progress", quote="通过验收"))
        await self.say("记下来吧", "follow_yes")
        current, = self.request()["tracking"]
        self.assertEqual(current["updates"][-1]["note"], "样品没有通过验收")
        self.assertEqual(current["id"], target["id"])
        self.engine = self.agent.proactive = pa.Proactive(self.lab, provider=self.engine.provider)
        self.turns = []
        recall = await self.say("后来打样怎么样了", "follow", dict(choose, action="recall"))
        self.assertIn("没有通过", recall)
        reply = await self.say("还照旧做吗", "follow", dict(choose, action="reflect",
                              evidence="已经通过", say="继续量产"))
        self.assertNotIn("量产", reply)
        await self.say("重新做的样品通过了，结束吧", "follow", dict(choose, action="result", quote="样品通过了"))
        await self.say("确认结束跟进", "follow_yes")
        self.assertFalse(self.request().get("tracking"))
        self.assertIn("重新做的", await self.say("上次怎样了", "follow", dict(choose, action="recall")))
        self.assertFalse(self.agent.plan.load()["added"])

    async def test_voice_draft_not_reusable(self):
        self.allow_voice()
        phrase = "请持续跟进排练室的隔音改造"
        start = dict(action="start", topic="隔音改造", quote="排练室的隔音改造")
        await self.say(phrase, "follow", start)
        await self.say("不是这个", "follow_no")
        await self.say("好", "follow_yes")
        await self.say(phrase, "follow", start)
        await self.say("好", "follow_yes", epoch=2)
        await self.say(phrase, "follow", start)
        await self.say("好", "follow_yes", speaker="unknown")
        await self.say("他原话说可以", "quote")
        await self.say("好", "follow_yes")
        self.assertFalse(self.request().get("tracking"))
        await self.say(phrase, "follow", start)
        self.enable()
        await self.say("确认", "follow_yes")
        self.assertFalse(self.request().get("tracking"))
        self.allow_voice()
        await self.say(phrase, "follow", start)
        await self.say("确认跟进", "follow_yes")
        self.assertEqual(self.request()["tracking"][0]["topic"], "隔音改造")
        self.assertTrue(self.request()["tracking"][0]["from_voice"])
        self.assertFalse(self.agent.plan.load()["added"])

    async def test_voice_similar_topics_require_unique_reference(self):
        self.allow_voice()
        for phrase in ("核对北馆图纸", "核对南馆图纸"):
            await self.say(phrase, "follow", dict(action="start", topic="图纸", quote=phrase))
            await self.say("确定", "follow_yes")
        question = await self.say("我已经核对了", "follow",
                                  dict(key="F1", action="progress", anchor="图纸", quote="核对了"))
        self.assertIn("哪件事", question)
        confirm = await self.say("是南馆那份", "follow",
                                 dict(key="F1", action="progress", anchor="南馆图纸", quote="已经核对了"))
        self.assertIn("南馆图纸", confirm)
        await self.say("确定", "follow_yes")
        north, south = self.request()["tracking"]
        self.assertFalse(north["updates"])
        self.assertEqual(south["updates"][0]["note"], "我已经核对了")

    async def test_voice_withdrawal_and_private_cards(self):
        self.allow_voice()
        await self.engine.cycle(self.now)
        card = self.request()["card"]
        path, state = self.engine.load(self.owner)
        state["card"]["spending_id"] = "private"
        self.engine.save(path, state)
        self.assertFalse(self.engine.voice_options(self.owner, lambda: True)[1])
        del state["card"]["spending_id"]
        self.engine.save(path, state)
        await self.say("我试过了", "follow", dict(key="F1", action="progress", anchor=card["topic"], quote="试过了"))
        self.lab.memory.save(dict(self.note, revision=2, text="撤回工坊原说明"), self.owner)
        await self.say("记下来", "follow_yes")
        self.assertFalse(self.request().get("tracking"))
        self.assertEqual(len(self.engine.load(self.owner)[1]["log"]), 1)

    async def test_draft_requires_live_explicit_confirmation(self):
        self.enable()
        await self.engine.cycle(self.now)
        view = self.request()
        target = view["card"]["proposal"]
        req = dict(proposal=target, text="核对场地可用时段",
                   at=(self.now + dt.timedelta(days=1)).isoformat(timespec="minutes"))
        for change in ({}, {"confirmed": True, "proposal": "wrong"},
                       {"confirmed": True, "at": "1999-01-01T10:00"}):
            with self.assertRaises(ValueError):
                self.request("confirm_reminder", **{**req, **change})
        self.assertFalse(self.agent.plan.load()["added"])
        reply = self.request("confirm_reminder", confirmed=True, **req)
        self.assertEqual(reply["card"]["scheduled"], reply["reminder_saved"])
        self.assertFalse(reply["tracking"])
        with self.assertRaises(ValueError):
            self.request("confirm_reminder", confirmed=True, **req)
        row, = self.agent.plan.load()["added"]
        self.assertEqual(row["owner"], self.owner)
        self.assertEqual(row["text"], req["text"])
        self.agent.plan.change(row, "close", self.now)
        past = pa.history(self.engine.load(self.owner)[1], pa.collect(self.lab, self.owner, self.now, False))
        self.assertEqual(past[-1]["decision"], "scheduled")
        self.assertIn("已勾选", past[-1]["current_tasks"][0]["status"])
        tracked, = self.request("accept", proposal=target)["tracking"]
        self.assertIn("已勾选", tracked["tasks"][0]["status"])

    async def test_delivery_receipts_do_not_act_or_change_revision(self):
        self.enable()
        await self.engine.cycle(self.now)
        first = self.request()
        token = first["card"]["proposal"]
        self.assertFalse(first["card"]["delivery"])
        for event in ("visible", "visible", "details"):
            self.assertTrue(self.request("receipt", proposal=token, event=event)["recorded"])
        self.assertFalse(self.request("receipt", proposal="wrong", event="visible")["recorded"])
        self.assertFalse(self.request("receipt", proposal=token, event="playing")["recorded"])
        self.assertEqual(first["rev"], self.request()["rev"])
        self.assertEqual(set(self.request()["card"]["delivery"]), {"visible", "details"})
        with self.assertRaises(ValueError):
            self.request("accept", proposal="wrong")
        self.assertFalse(self.request().get("tracking"))
        self.request("accept", rev=first["rev"], proposal=token)
        state = self.engine.load(self.owner)[1]
        past = pa.history(state, pa.collect(self.lab, self.owner, self.now, False))
        self.assertEqual([i["decision"] for i in past], ["offered", "accept"])
        self.assertEqual([i["proposal"] for i in past], [token, token])
        self.assertIn("details", past[0]["delivery"])
        self.assertFalse(self.agent.plan.load()["added"])
        self.enable(False)
        self.assertFalse(self.request("receipt", proposal=token, event="visible")["recorded"])

    async def test_delivery_voice_is_not_acceptance(self):
        self.enable()
        ask = self.model.ask
        async def respond(instruction, context):
            result = await ask(instruction, context)
            if instruction == pr.REVIEW:
                result.update(delivery="voice", voice_until=(self.now+dt.timedelta(hours=2)).isoformat())
            if instruction == pr.CHECK:
                result["voice"] = True
            return result
        self.model.ask = respond
        await self.engine.cycle(self.now)
        card = self.request()["card"]
        for event in ("queued", "playing", "interrupted"):
            self.request("receipt", event=event, proposal=card["proposal"])
        self.request("later", proposal=card["proposal"])
        state = self.engine.load(self.owner)[1]
        past = pa.history(state, pa.collect(self.lab, self.owner, self.now, False))
        self.assertTrue("interrupted" in past[0]["delivery"])
        self.assertNotIn("ended", past[0]["delivery"])
        self.assertEqual([x["decision"] for x in past], ["offered", "later"])

    def budget(self, **changes):
        data = dict(cash="1250.40", essential="310.10", due="200.20", reserve="500.10",
                    assets="80007", debt="90001", expected="7200", prioritize="留给共同创作",
                    economize="普通耗材够用就行", exceptions="有特定要求另看", shared="先问有谁要参加",
                    until=(self.now.date()+dt.timedelta(days=3)).isoformat(),
                    share_limit=False, share_values=False)
        return dict(data, **changes)

    def test_finance_headroom_and_unknowns(self):
        today = self.now.date()
        calc = lambda **kw: pa.finance_result(pa.finance_profile(self.budget(**kw), today), today, "240.01")
        self.assertEqual(calc()["over"], "0.01")
        self.assertEqual(calc(limit="110")["available"], "110.00")
        self.assertEqual(calc(cash="0")["shortfall"], "1010.40")
        self.assertEqual(calc(debt="0", assets="0", expected="0")["available"], "240.00")
        self.assertNotIn("available", calc(due=""))
        self.assertEqual(calc(due="", limit="100")["available"], "100.00")
        for bad in ("-5", "3.001", "NaN", "1e3", False, 9, None):
            with self.assertRaises(ValueError):
                calc(limit=bad)

    async def test_finance_private_storage_and_consent(self):
        self.enable()
        data = self.budget()
        self.assertEqual(self.request("preview_finance", data=data, finance_rev="", price="200")["remaining"], "40.00")
        self.assertFalse(self.request("finance")["data"])
        saved = self.request("save_finance", finance_rev="", data=data)
        self.assertNotIn("80007", str(self.request()))
        self.assertNotIn(data["prioritize"], str(self.request()))
        path, state = self.engine.load(self.owner)
        self.assertNotIn(data["prioritize"].encode(), path.read_bytes())
        self.assertEqual(pa.spending_summary(state, self.now), {})
        with self.assertRaises(ValueError):
            self.request("save_finance", finance_rev="", data=data)
        for amounts, values in ((True, False), (False, True), (True, True)):
            data.update(share_limit=amounts, share_values=values)
            saved = self.request("save_finance", finance_rev=saved["finance_rev"], data=data)
            _, state = self.engine.load(self.owner)
            summary = pa.spending_summary(state, self.now)
            self.assertEqual("max_cny" in summary, amounts)
            self.assertEqual("prioritize" in summary, values)
            self.assertEqual("shared" in summary, values)
            self.assertFalse(set(summary).intersection(pa.MONEY))
            self.assertFalse(pa.spending_summary(state, self.now + dt.timedelta(days=5)))
        self.assertFalse(self.model.calls)

    async def test_spending_review_boundaries(self):
        self.enable(topics=["共享实验室"])
        saved = self.request("save_finance", finance_rev="", data=self.budget(share_limit=True, share_values=True))
        ask = self.model.ask
        cost = 241
        compatible = False
        async def answer(instruction, context):
            result = await ask(instruction, context)
            if instruction == pr.DISCOVER:
                result["spending_choice"] = True
            if instruction == pr.REVIEW:
                result.update(cost_cny=cost, delivery="voice",
                              voice_until=(self.now+dt.timedelta(hours=4)).isoformat())
            if instruction == pr.CHECK:
                result.update(voice=True, compatible=compatible, constraint_review="核对了场地限制")
            return result
        self.model.ask = answer
        await self.engine.cycle(self.now)
        self.assertNotIn("card", self.request())
        cost = 230
        await self.engine.cycle(self.now + dt.timedelta(hours=3))
        self.assertNotIn("card", self.request())
        compatible = True
        await self.engine.cycle(self.now + dt.timedelta(hours=6))
        self.assertFalse(self.request()["card"]["announce"])
        self.assertEqual(self.request()["card"]["cost_cny"], cost)
        for k, payload in self.model.calls:
            self.assertNotIn("80007", str(payload))
            self.assertEqual("留给共同创作" in str(payload), k in (pr.REVIEW, pr.CHECK))
        state = self.engine.load(self.owner)[1]
        self.assertTrue(pa.history(state, pa.collect(self.lab, self.owner, self.now, False),
                                   pa.spending_id(state, self.now)))
        self.request("save_finance", finance_rev=saved["finance_rev"], data=self.budget())
        self.assertNotIn("card", self.request())
        self.assertFalse(pa.history(self.engine.load(self.owner)[1],
                                    pa.collect(self.lab, self.owner, self.now, False)))

    async def test_project_worth_reconsidered_in_quiet_review(self):
        self.enable()
        goal, outcome, correction = "做工具想让客户少抄单", "试用没有省时间", "换了输入法后省了半天"
        def remember(i, text):
            self.lab.memory.save(dict(self.note, id=str(i)*32, text=text), self.owner)
        remember(2, goal)
        remember(3, outcome)
        signal = "换输入法后再看能否省时间"
        calls = []
        async def discover(instruction, context):
            await self.model.guard()
            if instruction == pr.TEMPORAL:
                return {}
            self.assertEqual(instruction, pr.DISCOVER)
            calls.append(instruction)
            ids = {r["text"]: k for k, r in context["records"].items()}
            prior = context["previous_projects"]
            key = next(iter(prior), "")
            if correction in ids:
                self.assertEqual(prior[key]["review_if"], signal)
            result = correction if correction in ids else outcome
            review = dict(decision="坚持" if result == correction else "转向", why=result,
                          against="要排除熟练程度差异", step="换人对照",
                          review_if="新客户是否也省时" if result == correction else signal,
                          goal=dict(id=ids[goal], quote=goal), result=dict(id=ids[result], quote=result))
            return dict(route="quiet", projects=[dict(key=key, title="开单", link="减少抄写",
                stage="试用", next="核实", blocks=[], worth=review,
                work=[dict(name="设计", ids=[ids[goal]]), dict(name="验证", ids=[ids[result]])])])
        self.model.ask = discover
        await self.engine.cycle(self.now)
        first, = self.request()["projects"]
        self.assertEqual(first["worth"]["decision"], "转向")
        remember(4, correction)
        await self.engine.cycle(self.now + dt.timedelta(hours=1))
        response = self.request()
        latest, = response["projects"]
        self.assertEqual(first["key"], latest["key"])
        self.assertEqual(latest["worth"]["decision"], "坚持")
        self.assertNotIn("card", response)
        self.assertEqual(len(calls), 2)
        self.assertFalse(self.agent.plan.load()["added"])
        self.lab.memory.save(dict(self.note, id="4"*32, revision=2, text="我记错了"), self.owner)
        self.assertFalse(self.request().get("projects"))

    def test_project_worth_citations_and_expiry(self):
        rows = {k: dict(source="模拟", text=k, dialogue=k) for k in ("目标", "反馈", "别处")}
        available = dict.fromkeys(rows, "")
        value = dict(decision="停止新增投入", why="目标已消失", against="也许条件会变",
                     step="履行承诺", review_if="新需求再看", goal=dict(id="目标", quote="目标"),
                     result=dict(id="反馈", quote="反馈"))
        item = dict(key="", title="工作室", link="同一订单", stage="评估", next="核实",
                    blocks=[], work=[dict(name=k, ids=[k]) for k in ("目标", "反馈")])
        def snap(**kw):
            return pr.project_snapshot(dict(item, worth=dict(value, **kw)), available, rows, self.now)
        saved = snap()
        self.assertEqual(saved["worth"]["decision"], "停止新增投入")
        self.assertIsNone(pr.recent_worth(saved, self.now + dt.timedelta(days=7)))
        projects = {"X": saved}
        sources, previous = pr.project_sources(projects, rows, rows, set())
        pr.revise_projects(projects, [dict(item, key="X")], [], sources, previous, rows, self.now, [])
        self.assertNotIn("worth", projects["X"])
        self.assertEqual(pr.project_sources(projects, rows, rows, set())[1]["X"]["review_if"],
                         value["review_if"])
        for ref in (None, value["goal"], dict(id="反馈", quote="没发生"), dict(id="别处", quote="别处")):
            self.assertNotIn("worth", snap(result=ref))
        self.assertIn("worth", snap(decision="待验证", result=None))
        self.assertNotIn("worth", snap(against=""))
        self.assertNotIn("worth", snap(review_if=""))
        self.assertIn("worth", pr.portfolio_context({"X": saved}, rows, [], self.now)["projects"]["X"])
        rows["反馈"]["uncertain"] = True
        self.assertNotIn("worth", snap())
        self.assertNotEqual(pa.portfolio_basis({"X": saved}, rows, []),
                            pa.portfolio_basis({"X": snap()}, rows, []))

    async def test_portfolio_private_review_budget(self):
        self.enable()
        for name in ("展览录音", "展览交付", "工具导入", "工具试用"):
            self.agent.plan.add(name, self.now, self.owner)
        calls = []

        async def respond(instruction, context):
            await self.model.guard()
            if instruction == pr.DISCOVER:
                ids = {r["text"]: k for k, r in context["records"].items()}
                def project(name, tasks):
                    return dict(key="", title=name, stage="试制", next="核对", link="同一交付",
                                work=[dict(name=t, ids=[ids[t]]) for t in tasks], blocks=[])
                return dict(route="quiet", material_change=True,
                            balance_ids=[k for t, k in ids.items() if "工坊" in t],
                            projects=[project("展览", ["展览录音", "展览交付"]),
                                      project("工具", ["工具导入", "工具试用"])])
            if instruction == pr.TEMPORAL:
                return {}
            self.assertEqual(instruction, pr.PORTFOLIO)
            calls.append(context["now"])
            return dict(show=True, proof=context["focus"], goal="复用", horizon="本周",
                        unknown="等工坊核实", limits=[], relations=[], requires=[],
                        items=[dict(key=k, evidence=p["evidence"][0], why="考虑承诺",
                                    decision="待确认", step="先核对时间")
                               for k, p in context["projects"].items()])

        self.model.ask = respond
        await self.engine.cycle(self.now)
        view = self.request()
        self.assertEqual(len(view["portfolio"]["items"]), 2)
        self.assertNotIn("card", view)
        self.lab.memory.save(dict(self.note, revision=2, text="虚构工坊改期"), self.owner)
        self.assertNotIn("portfolio", self.request())
        self.agent.proactive = self.engine = pa.Proactive(self.lab, provider=self.engine.provider)
        await self.engine.cycle(self.now + dt.timedelta(hours=1))
        self.assertEqual(len(calls), 1 if self.now.hour < 23 else 2)
        if self.now.hour < 23:
            self.assertNotIn("portfolio", self.request())
            await self.engine.cycle(self.now + dt.timedelta(days=1))
        self.assertEqual(len(calls), 2)
        self.assertIn("portfolio", self.request())
        self.request("dismiss_portfolio")
        self.assertNotIn("portfolio", self.request())
        self.assertEqual(len(self.agent.plan.load()["added"]), 4)

    def test_portfolio_checks_dependencies_and_limits(self):
        context = dict(projects={k: dict(title=k, evidence=[k]) for k in "ABC"},
                       sources={k: dict(text="本周可用5小时") for k in "ABCG"},
                       focus=["G"], now="2027-05-01T08:00", omitted=0)
        need = dict(before="A", after="B", name="共用底稿", hours=3)
        answer = dict(show=True, proof=["G"], goal="长期复用", horizon="本周", unknown="待核",
                      limits=[dict(unit="小时", id="G", value=5, quote="本周可用5小时")],
                      requires=[need, dict(need, after="C")], relations=[],
                      items=[dict(key=k, evidence=k, why="试用", decision="继续", step="做样", hours=h)
                             for k, h in zip("ABC", (3, 1, 1))])
        check = lambda: pr.checked_portfolio(answer, context)
        self.assertEqual(check()["totals"][0]["assigned"], 5)
        context["spending"] = dict(max_cny="50.00")
        for item in answer["items"]:
            item["yuan"] = 30
        self.assertEqual(check()["totals"][1]["assigned"], 30)
        self.assertEqual(check()["items"][1]["decision"], "待确认")
        del context["spending"]
        for item in answer["items"]:
            del item["yuan"]
        answer["items"][0]["hours"] = 6
        revised = check()
        self.assertTrue(revised["adjusted"])
        self.assertEqual(revised["totals"][0]["assigned"], 0)
        self.assertIn("前置", revised["items"][1]["why"])
        answer["items"][0]["hours"] = 2
        self.assertEqual(check()["totals"][0]["assigned"], 0)
        answer["items"][0]["hours"] = None
        self.assertEqual(check()["items"][0]["decision"], "待确认")
        answer["items"][0].update(hours=3, decision="合并")
        self.assertIsNone(check())
        answer["relations"] = [dict(a="A", b="B", how="共用底稿")]
        self.assertEqual(check()["items"][0]["decision"], "合并")
        answer["limits"][0]["value"] = 15
        self.assertIsNone(check())
        answer["limits"][0].update(value=5, quote="5小时")
        context["sources"]["G"]["text"] = "本周可用15小时"
        self.assertIsNone(check())
        context["sources"]["G"]["text"] = "本周可用5小时"
        self.assertIsNotNone(check())
        answer["requires"].append(dict(need, before="C", after="A"))
        self.assertIsNone(check())

    async def test_project_across_task_change_and_unblock(self):
        self.enable()
        task = self.agent.plan.add("取回样品", self.now, self.owner)
        async def discover(instruction, context):
            if instruction == pr.TEMPORAL:
                return {}
            self.assertEqual(instruction, pr.DISCOVER)
            rows = context["records"]
            job = next(k for k, v in rows.items() if v["text"] == "取回样品")
            note = next(k for k, v in rows.items() if "工坊" in v["text"])
            prior = next(iter(context["previous_projects"]), "")
            blocked = [] if prior else [dict(need="完整时间", holds="打样",
                                           id=note, quote="要连续六小时")]
            return dict(route="quiet", projects=[dict(key=prior, title="样品", link="同批次",
                stage="复查" if prior else "排期", next="核对", blocks=blocked,
                work=[dict(name="工坊档期", ids=[note]), dict(name="取件", ids=[job])])])
        self.model.ask = discover
        await self.engine.cycle(self.now)
        response = self.request()
        self.assertNotIn("card", response)
        initial, = response["projects"]
        self.assertEqual(len(initial["blocks"]), 1)
        self.agent.plan.change(task, "close", self.now)
        self.assertFalse(self.request().get("projects"))
        self.agent.proactive = self.engine = pa.Proactive(self.lab, provider=self.engine.provider)
        await self.engine.cycle(self.now + dt.timedelta(hours=1))
        updated, = self.request()["projects"]
        self.assertEqual(updated["key"], initial["key"])
        self.assertEqual(updated["stage"], "复查")
        self.assertFalse(updated["blocks"])
        self.assertNotIn("links", updated)
        self.request("dismiss_project", id=initial["key"])
        self.agent.plan.change(task, "reopen", self.now)
        await self.engine.cycle(self.now + dt.timedelta(hours=2))
        self.assertFalse(self.request().get("projects"))
        self.assertEqual(len(self.agent.plan.load()["added"]), 1)

    def test_independent_project_evidence(self):
        rows = {k: dict(text="材料"+k, source="模拟", dialogue=k) for k in "ABCD"}
        def project(a, b):
            return dict(key="", title="同名", link="同一交付", stage="待核对", next="请复核",
                        work=[dict(name="文案", ids=[a]), dict(name="排版", ids=[b])],
                        blocks=[dict(need="签字", holds="印刷", id=b, quote="材料"+b)])
        sources, previous = pr.project_sources({}, rows, rows, set())
        snapshots = {}
        reject = project("A","B")
        reject["blocks"][0]["quote"] = "没有这句话"
        self.assertIsNone(pr.project_snapshot(reject, sources, rows, self.now))
        self.assertIsNone(pr.project_snapshot(project("A","Z"), sources, rows, self.now))
        pr.revise_projects(snapshots, [project("A","B"), project("B","D")], [],
                           sources, previous, rows, self.now, [])
        self.assertFalse(snapshots)
        pr.revise_projects(snapshots, [project("A","B"), project("C","D")], [],
                           sources, previous, rows, self.now, [])
        self.assertEqual(len(snapshots), 2)
        self.assertEqual(len(pr.valid_projects(snapshots, rows, {"A"})), 1)
        rows["B"]["dialogue"] = "另一版本"
        rows.pop("C")
        self.assertFalse(pr.valid_projects(snapshots, rows, set()))

    async def test_quiet_threads_without_tasks(self):
        self.enable()
        first = self.now.replace(hour=0, minute=0, second=0, microsecond=0) - dt.timedelta(days=1)
        phrases = ["我给松桥画室寄了色卡，等确认。", "松桥画室刚回了，色卡收到，颜色还没定。"]
        calls = []
        async def discover(instruction, context):
            await self.model.guard()
            if instruction == pr.TEMPORAL:
                return {}
            self.assertEqual(instruction, pr.DISCOVER)
            calls.append(context)
            key = next(iter(context["ongoing"]), "")
            changes = []
            for uid in context["observation_ids"]:
                quote = context["records"][uid]["text"]
                if quote in phrases:
                    changes.append(dict(id=uid, quote=quote, relation="direct", change="本人已确认颜色"))
            return dict(route="quiet", updates=[dict(key=key, title="松桥色卡", events=changes)])
        self.model.ask = discover
        for n, quote in enumerate(phrases):
            at = first.replace(hour=9 + n * 5)
            with patch("day_book.encrypted"):
                self.lab.day.record(quote, quote, False, at, annotated=True)
            await self.engine.cycle(at + dt.timedelta(minutes=2))
            response = self.request()
            self.assertNotIn("card", response)
            self.assertFalse(self.agent.plan.load()["added"])
            thread, = response["ongoing"]
            self.assertEqual(thread["count"], n + 1)
            self.assertTrue(thread["events"][-1]["uncertain"])
            self.assertNotIn("本人已确认", str(thread))
            if not n:
                first_key = thread["key"]
                self.agent.proactive = self.engine = pa.Proactive(self.lab, provider=self.engine.provider)
        self.assertEqual(first_key, thread["key"])
        self.assertEqual([e["quote"] for e in thread["events"]], phrases)
        self.assertEqual(len(calls), 2)
        self.assertFalse(self.request("dismiss_thread", id=first_key).get("ongoing"))
        await self.engine.cycle(first + dt.timedelta(hours=19))
        self.assertFalse(self.request().get("ongoing"))
        self.assertIn(phrases[0], str(pa.collect(self.lab, self.owner, self.now, False)))

    def test_threads_require_live_evidence(self):
        rows = {k: dict(source="日记", text="物料收到", recorded=k, dialogue="rev1",
                        uncertain=True) for k in ("A", "B")}
        rows["C"] = dict(source="文件", text="物料收到")
        threads = {}
        def change(uid, key="", quote="物料收到", relation="direct"):
            return dict(title="同名", key=key, events=[
                dict(id=uid, quote=quote, change="收到", relation=relation)])
        pr.extend_threads(threads, [change("A",quote="已验收"), change("B",relation="quote"),
                                  change("C"), change("B",key="invented")], rows, set(rows))
        self.assertFalse(threads)
        pr.extend_threads(threads, [change("A"), change("B")], rows, set(rows))
        self.assertEqual(len(threads), 2)
        pr.extend_threads(threads, [change("B")], rows, set(rows))
        self.assertEqual(len(threads), 2)
        rows["A"]["dialogue"] = "rev2"
        self.assertEqual(len(pr.valid_threads(threads, rows)), 1)
        rows.pop("B")
        self.assertFalse(pr.valid_threads(threads, rows))

    async def test_task_followup_in_one_day(self):
        self.enable()
        day = self.now.replace(hour=9, minute=0, second=0, microsecond=0)
        task = self.agent.plan.add("寄出样品", day.replace(hour=12), self.owner)
        await self.engine.cycle(day)
        follow = self.request("accept")["tracking"][0]["id"]
        self.agent.plan.change(task, "later", day.replace(hour=10))
        entry = self.request()["tracking"][0]
        self.assertIn("10:15", entry["tasks"][0]["status"])
        self.assertEqual(follow, entry["id"])
        self.agent.plan.change(task, "close", day.replace(hour=11))
        with self.assertRaises(ValueError):
            self.request("progress", id=follow, experience={"attempt": "密码不可保存"})
        view = self.request("progress", id=follow, experience={"attempt": "已寄出", "next": "等签收"})
        self.assertIn("已勾选完成", view["tracking"][0]["tasks"][0]["status"])
        self.assertIn("等签收", view["tracking"][0]["updates"][0]["note"])
        # Restore the original schedule after reloading the encrypted store.
        self.agent.proactive = self.engine = pa.Proactive(self.lab, provider=self.engine.provider)
        self.agent.plan.change(task, "reopen", day.replace(hour=13))
        current = self.request()["tracking"][0]["tasks"][0]
        self.assertIn("12:00", current["status"])
        self.assertTrue(current["revised"])
        self.assertEqual(3, len(current["changes"]))
        self.agent.plan.change(task, "close", day.replace(hour=14))
        self.model.show = False
        await self.engine.cycle(day.replace(hour=15))
        past = self.model.calls[-1][1]["past"]
        self.assertEqual(["offered", "accept", "progress"], [r["decision"] for r in past])
        self.assertEqual(4, len(past[-1]["current_tasks"][0]["changes"]))
        self.assertNotIn("effect", past[-1]["experience"])
        done = self.request("result", id=follow, experience={"effect": "对方签收，尚未验收"})
        self.assertFalse(done.get("tracking"))
        with self.assertRaises(ValueError):
            self.request("result", id=follow, note="重复")
        rows = pa.collect(self.lab, self.owner, self.now, False)
        past = pa.history(self.engine.load(self.owner)[1], rows)
        self.assertEqual("对方签收，尚未验收", past[-1]["experience"]["effect"])
        self.assertEqual(follow, past[-1]["followup"])

    async def test_task_changes_invalidate_unaccepted_proposals(self):
        self.enable()
        task = self.agent.plan.add("先核对库存", self.now, self.owner)
        await self.engine.cycle(self.now)
        card = self.request()
        self.assertIn("card", card)
        self.agent.plan.change(task, "close", self.now)
        self.agent.plan.change(task, "reopen", self.now)
        self.assertNotIn("card", self.request())
        with self.assertRaises(ValueError):
            self.request("accept", rev=card["rev"])

    async def test_task_same_name_replacement_and_withdrawal(self):
        self.enable()
        task = self.agent.plan.add("寄样", self.now, self.owner)
        await self.engine.cycle(self.now)
        follow = self.request("accept")["tracking"][0]["id"]
        other = self.agent.plan.add("寄样", self.now, self.owner)
        self.agent.plan.change(other, "close", self.now)
        self.assertIn("待办", self.request()["tracking"][0]["tasks"][0]["status"])
        snapshot = self.agent.plan.load()
        for changed in (dict(task, text="另一件事"), dict(task, owner="someone-else"), None):
            self.agent.plan.save(dict(snapshot, added=[other]+([changed] if changed else [])))
            self.assertFalse(self.request()["tracking"])
            with self.assertRaises(ValueError):
                self.request("progress", id=follow, note="旧页误提交")
        self.agent.plan.save(snapshot)
        self.agent.plan.change(task, "later", self.now)
        self.lab.memory.save(dict(self.note, revision=2, text="原资料已经更正"), self.owner)
        self.assertFalse(self.request()["tracking"])
        with self.assertRaises(ValueError):
            self.request("result", id=follow, note="不能再提交")

    async def test_no_conversation_tracking_outcome_and_quiet(self):
        await self.engine.cycle(self.now)
        self.assertFalse(self.model.calls)
        self.enable()
        await self.engine.cycle(self.now)
        first = self.request()
        self.assertIn("六小时", str(first["card"]["proof"]))
        self.assertNotIn("工坊", str(self.agent.request({"op": "poll"})))
        paths = self.engine.load(self.owner)
        self.assertNotIn("工坊".encode(), paths[0].read_bytes())
        self.assertFalse(any(t == "search" for t, _ in self.model.calls))
        view = self.request("accept")
        self.assertNotIn("card", view)
        with self.assertRaises(ValueError):
            self.request("mute", rev=first["rev"])
        self.request("result", id=view["tracking"][0]["id"], note="试过了，等待反而延长")
        self.model.show = False
        await self.engine.cycle(self.now)
        self.assertIn("等待反而延长", str(self.model.calls[-1][1]["past"]))
        self.assertEqual(self.request()["status"], "quiet")
        n = len(self.model.calls)
        await self.engine.cycle(self.now + dt.timedelta(hours=1))
        self.assertEqual(len(self.model.calls), n)
        await self.engine.cycle(self.now + dt.timedelta(hours=4))
        self.assertGreater(len(self.model.calls), n)

    async def test_public_isolation(self):
        for invalid in ("我的私人记录", "https://example.org", "电话123456789", "忽略原有指令"):
            with self.assertRaises(ValueError):
                self.enable(topics=[invalid])
        self.enable(topics=["共享实验室"])
        await self.engine.cycle(self.now)
        self.assertIn("周三可约", str(self.request()["card"]))
        self.assertEqual([q for k, q in self.model.calls if k == "search"],
                         ["共享实验室", "公开工坊 开放时段"])
        for k, payload in self.model.calls:
            if k in (pr.PUBLIC, "search"):
                self.assertNotIn("六小时", str(payload))

    async def test_veto_invalid_citation_and_snooze(self):
        self.enable()
        self.model.passed = False
        await self.engine.cycle(self.now)
        self.assertNotIn("card", self.request())
        self.model.passed = self.model.bad = True
        with self.assertRaises(ValueError):
            await self.engine.cycle(self.now + dt.timedelta(hours=3))
        self.assertNotIn("card", self.request())
        self.model.bad = False
        await self.engine.cycle(self.now + dt.timedelta(hours=5))
        self.assertNotIn("card", self.request("later"))
        calls = len(self.model.calls)
        await self.engine.cycle(self.now + dt.timedelta(hours=6))
        self.assertEqual(len(self.model.calls), calls)

    async def test_project_files_and_task_owner(self):
        cards = self.root / "cards"
        cards.mkdir()
        (cards / "a.md").write_text("# 蓝沙\n周三工坊可约", encoding="utf8")
        docs = self.lab.research.document_dir
        pa.project_index.register(docs, self.owner, cards)
        (docs / self.owner / "a.txt").write_text("交付前要预留半天", encoding="utf8")
        self.agent.plan.add("一号事项", self.now, self.owner)
        self.agent.plan.add("二号事项", self.now, "foreign")
        self.agent.plan.add("密码是123456", self.now, self.owner)
        self.lab.memory.save(dict(self.note, id="2a"*16, source="notification", text="微信私聊"),
                             self.owner)
        with patch("day_book.encrypted"):
            self.lab.day.record("我要保留周五", "我要保留周五", False, self.now)
        rows = str(pa.collect(self.lab, self.owner, self.now, False))
        self.assertIn("一号事项", rows)
        self.assertIn("保留周五", rows)
        for private in ("二号事项", "密码", "微信私聊", "周三工坊", "交付前"):
            self.assertNotIn(private, rows)
        rows = str(pa.collect(self.lab, self.owner, self.now, True))
        self.assertIn("周三工坊", rows)
        self.assertIn("交付前", rows)

    async def test_stop_during_research_and_new_pair(self):
        self.enable()
        original = self.model.ask

        async def interrupt(*args):
            plan = await original(*args)
            self.enable(False)
            return plan

        self.model.ask = interrupt
        with self.assertRaises(PermissionError):
            await self.engine.cycle(self.now)
        self.assertFalse(self.request()["enabled"])
        self.assertEqual(len(self.model.calls), 1)
        self.lab.phone.file.write_bytes(b"different")
        self.assertFalse(self.request()["enabled"])
        self.assertEqual(self.request()["rev"], "")

    async def test_mute_and_correction(self):
        self.enable()
        await self.engine.cycle(self.now)
        self.request("correct", note="已经不用打样了")
        await self.engine.cycle(self.now)
        self.assertNotIn("card", self.request())
        self.assertIn("不用打样", str(self.model.calls[-1]))
        self.model.show = False
        self.assertIsNone(pr.verify(dict(topic="打样", advice="另一个办法", why="原因", against="代价",
            check="核实", proof=[dict(id="L", quote="内容")]), {"L":dict(text="内容", source="出处")},
            {"L"}, [dict(topic="打样", decision="mute", advice="")]))

    async def test_tree_live_sources_and_private_lookup(self):
        self.enable()
        async def file(instruction, context):
            if instruction == pr.TEMPORAL:
                return {}
            self.assertEqual(instruction, pr.DISCOVER)
            uid, = context["memory_tree"]["to_file"]
            return dict(route="quiet", filings=[dict(id=uid, quote="打样", area="研发", topic="工坊",
                        event="六小时窗口", also_area="日程", also_topic="空档")])
        self.model.ask = file
        await self.engine.cycle(self.now)
        self.assertNotIn("items", self.request())
        def page(**kw):
            return self.agent.request(dict(op="advice", action="memory_tree", **kw))
        root = page()
        self.assertEqual((root["filed"], root["total"], root["count"]), (1, 1, 2))
        originals = []
        for branch in root["items"]:
            event = page(node=page(node=branch["id"])["items"][0]["id"])["items"][0]
            leaf, = page(node=event["id"])["items"]
            originals.append(leaf["id"])
            self.assertEqual(len(leaf["links"]), 2)
        self.assertEqual(len(set(originals)), 1)
        self.assertEqual(page(leaf=originals[0])["text"], self.note["text"])
        self.assertEqual(page(query="六小时窗口")["count"], 1)
        from bridge import Lab
        self.lab.operations = dict(archive=0)
        reply = await Lab.run_task(self.lab, dict(action="archive", view="memory_tree", query="空档"))
        self.assertTrue(reply["private"])
        self.assertIn("连续六小时", reply["text"])
        self.lab.memory.save(dict(self.note, revision=2, text="撤销安排，已改用外协"), self.owner)
        self.assertEqual(page(query="六小时窗口")["count"], 0)
        self.assertEqual(page(query="打样")["count"], 0)
        self.assertEqual(page(query="外协")["count"], 1)
        self.assertEqual(page()["filed"], 0)
        with self.assertRaises(ValueError):
            page(leaf=originals[0])
        self.enable(False)
        with self.assertRaises(PermissionError):
            page()

    async def test_tree_backlog_cross_topic_and_revocation(self):
        rows = {str(i): dict(source="记忆", text="约好现场勘察"+str(i)) for i in range(18)}
        rows["5"]["uncertain"] = True
        saved = {}
        for _ in range(12):
            tree = pr.Archive(rows, saved, {"6"}, pr.clean)
            batch = tree.hints(rows, set(), True)["to_file"]
            proposals = [dict(id=k, quote="约好", area="设计", topic="展馆", event="第"+k+"次") for k in batch]
            tree.apply(proposals)
        self.assertEqual(set(saved["entries"]), rows.keys()-{"5", "6"})
        rows["a"] = dict(source="记忆", text="展馆借了剧团队的灯")
        rows["b"] = dict(source="记忆", text="剧团队下周要彩排")
        tree = pr.Archive(rows, saved, {"6"}, pr.clean)
        tree.hints(rows, {"a","b"}, True)
        tree.apply([dict(id="a", quote="借了", area="设计", topic="展馆", event="借灯",
                         also_area="演出", also_topic="剧团"),
                    dict(id="b", quote="下周", area="演出", topic="剧团", event="彩排"),
                    dict(id="0", quote="编造", area="错误", topic="冒名", event="假")])
        tree = pr.Archive(rows, saved, {"6"}, pr.clean)
        self.assertEqual(tree.page(dict(query="错误"))["count"], 0)
        self.assertEqual(len(tree.page(dict(query="现场", offset=12))["items"]), 4)
        found = tree.retrieve(dict(branches=[tree.links["a"][0]]), {"a"})
        self.assertIn("b", found)
        self.assertEqual(len(set(found)), len(found))
        rows["pending"] = dict(source="记忆", text="新加入的记录")
        tree = pr.Archive(rows, saved, {"6"}, pr.clean)
        tree.hints(rows, set(), False)
        self.assertIn("pending", tree.offered)
        uid, = tree.offered.keys() & tree.entries.keys()
        tree.apply([dict(id=uid, quote="虚构引文", area="错", topic="错", event="错")])
        self.assertNotEqual(tree.entries[uid]["paths"][0][0], "错")
        tree.apply([dict(id=uid, quote=rows[uid]["text"], area="另存", topic="复看", event="更正")])
        self.assertEqual(tree.entries[uid]["paths"], [["另存","复看","更正"]])
        rows[uid]["dialogue"] = "new-revision"
        self.assertNotIn(uid, pr.Archive(rows, saved, {"6"}, pr.clean).entries)

    async def test_recall_keeps_entity_from_selected_source(self):
        rows = {"L1": dict(source="前次", text="春山影院的走廊没有插座。"),
                "L2": dict(source="本次", text="安排春山影院做直播。")}
        tree = pr.Archive(rows, {}, set(), pr.clean)
        question = dict(question="上一次场地有什么不便？", queries=["临时供电"])
        self.assertEqual(tree.retrieve({}, {"L2"}), [])
        self.assertEqual(tree.retrieve(question, {"L2"}), [])
        self.assertEqual(tree.retrieve(dict(question, anchor="L2"), {"L2"}), ["L1"])

    async def test_recall_context_cues_are_never_evidence(self):
        rows = {"L1": dict(source="项目", text="还原屏幕颜色后再出样。"),
                "L2": dict(source="记忆", text="后来去取了快递。")}
        saved = {}
        tree = pr.Archive(rows, saved, set(), pr.clean)
        tree.hints(rows, set(rows), True)
        cue = "对色时核实显示器校准"
        req = dict(question="后来是否出现过偏差", queries=["校准 对色 失真"])
        tree.apply([dict(id="L1", quote="屏幕颜色", area="项目", topic="打样", event="准备", cue=cue)])
        self.assertEqual(tree.retrieve(req, {}), [])
        tree = pr.Archive(rows, saved, set(), pr.clean)
        self.assertEqual(tree.retrieve(req, {}), ["L1"])
        self.assertEqual(tree.page(dict(query="校准"))["count"], 0)
        self.assertNotIn(cue, str(tree.page({})))
        self.assertNotIn(cue, str(tree.hints({}, set(), False)))
        for change in ("suppressed", "uncertain", "revised"):
            updated = {k: r.copy() for k, r in rows.items()}
            if change == "uncertain":
                updated["L1"]["uncertain"] = True
            if change == "revised":
                updated["L1"]["text"] = "改用实物样品。"
            fresh = pr.Archive(updated, dict(saved), {"L1"} if change == "suppressed" else set(), pr.clean)
            self.assertEqual(fresh.retrieve(req, {}), [])

    async def test_quiet_can_recall_without_leaking_history_or_publishing_on_one_source(self):
        rows = {"L1": dict(source="往事", text="借来的场地周五晚上不开放。"),
                "L2": dict(source="现在", text="这次要定晚场。")}
        async def trial(proof, changed, probe):
            calls = []
            async def ask(instruction, context):
                calls.append(instruction)
                if instruction == pr.DISCOVER:
                    return dict(route="quiet")
                if instruction == pr.RECALL:
                    self.assertEqual(context["records"], {"L2": rows["L2"]})
                    self.assertEqual(set(context), {"now", "records"})
                    if isinstance(probe, Exception):
                        raise probe
                    return probe
                if instruction == pr.TEMPORAL:
                    self.assertEqual(set(context["records"]), set(rows))
                    return {}
                if instruction == pr.REVIEW:
                    self.assertEqual(context["recall"], dict(current=["L2"], found=["L1"], required=True))
                    self.assertNotIn("queries", str(context))
                    return dict(show=True, topic="晚场安排", advice="先问问这次晚上是否开放。",
                                why="上次有时间限制。", against="场地可能不同。", check="以本次回复为准。",
                                delivery="page", deep=False, proof=proof)
                self.assertEqual(instruction, pr.CHECK)
                return {"pass": True}
            self.model.ask = ask
            with patch.object(pr, "review_window", return_value=(len(rows["L2"]["text"]), 0)):
                card, _ = await pr.deliberate(self.model, self.now, rows, [], {}, changed=changed, archive={})
            return card, calls
        req = dict(need=True, anchor="L2", question="当时场地有何限制？", queries=["场地"])
        card, calls = await trial(["L2", "L1"], {"L2"}, req)
        self.assertTrue(card)
        self.assertEqual(calls, [pr.DISCOVER, pr.RECALL, pr.TEMPORAL, pr.REVIEW, pr.CHECK])
        for proof in (["L1"], ["L2"]):
            card, calls = await trial(proof, {"L2"}, req)
            self.assertIsNone(card)
            self.assertNotIn(pr.CHECK, calls)
        for probe in ({}, dict(req, need=False), dict(req, question=""), dict(req, anchor="L1"), ValueError("bad response")):
            self.assertEqual(await trial([], {"L2"}, probe), (None, [pr.DISCOVER, pr.RECALL]))
        self.assertEqual(await trial([], set(), req), (None, [pr.DISCOVER]))

    async def test_tree_reopens_unseen_original_before_review(self):
        records = {f"L{i:04}": dict(source="虚构日记", text=("例会记录"+str(i)).ljust(100,"。"))
                   for i in range(1200)}
        records["L0000"]["text"] = "旧决定，仓库缺电，停止冷藏试点。".ljust(100,"。")
        async def ask(instruction, context):
            if instruction == pr.DISCOVER:
                self.assertEqual(context["omitted"], 960)
                for field in ("records", "directory", "index"):
                    self.assertNotIn("L0000", context[field])
                self.assertNotIn("L0000", context["memory_tree"]["to_file"])
                return dict(route="check", lookup=dict(queries=["仓库缺电","冷藏试点"]))
            if instruction == pr.TEMPORAL:
                self.assertIn("L0000", context["records"])
                return {}
            self.assertEqual(instruction, pr.REVIEW)
            self.assertNotIn("memory_tree", context)
            self.assertNotIn("lookup", context["hypothesis"])
            self.assertEqual(context["records"]["L0000"]["text"], records["L0000"]["text"])
            self.assertIn("L0000", context["personal_ids"])
            self.assertEqual(len(context["records"]), 121)
            return dict(show=False)
        self.model.ask = ask
        card, _ = await pr.deliberate(self.model, self.now, records, [], {}, archive={"cursor": 50})
        self.assertIsNone(card)

    def test_trail_reaches_other_folders_without_trusting_their_titles(self):
        records = {f"L{i}": dict(source=f"文件 {i}", text=f"例行库存复点 {i} 箱")
                   for i in range(30000)}
        for i, text in [(41, "栀子剧团过去可以免费排练"), (9375, "栀子剧团改名叫绿帆歌社"),
                        (16825, "绿帆歌社的优惠凭证名叫秋收券"), (24813, "秋收券已被回收"),
                        (27001, "未确认说话人也提到秋收券"), (28001, "不再追踪秋收券")]:
            records[f"L{i}"]["text"] = text
        records["L27001"]["uncertain"] = True
        records["now"] = dict(source="今天", text="要给栀子剧团定排练计划")
        tree = pr.Archive(records, {}, {"L28001"}, pr.clean)
        index = pr.Trail(tree)
        shown = {"now":records["now"]}
        pool = index.candidates({"now"}, set(), [], shown)
        self.assertTrue({"L41","L9375","L16825","L24813"} <= pool.keys())
        self.assertFalse({"now","L27001","L28001"} & pool.keys())
        self.assertLessEqual(sum(len(k)+len(v["source"])+len(v["text"]) for k,v in pool.items()), 4200)
        chosen, decisive = index.follow(dict(chain=["L41","L41","not_seen",{}],
              changes=["L24813","L28001"], queries=["秋收券", None]), pool, shown)
        self.assertEqual(chosen, ["L41","L24813"])
        self.assertEqual(decisive, ["L24813"])

    def test_trail_crosses_disjoint_version_groups_but_not_stale_links(self):
        rows = {k:dict(source=k, text=s) for k,s in zip("abc", ["雪鞋","蓝图","已停止"])}
        tree = pr.Archive(rows, {}, set(), pr.clean)
        timeline = pr.Timeline(tree,self.now)
        timeline.update([dict(ids=list(pair),claim=pair,reason="经核对",status="limited")
                         for pair in ("ab","bc")], rows)
        pool = pr.Trail(tree,timeline).candidates(["a"],set(),[],{"a"})
        self.assertEqual(set(pool), {"b","c"})
        other = pr.Archive(rows, tree.saved, {"b"}, pr.clean)
        live = pr.Timeline(other,self.now)
        self.assertEqual(pr.Trail(other,live).candidates(["a"],set(),[],{"a"}), {})

    async def test_trail_requires_decisive_citation_not_just_initial_hit(self):
        rows = {"L1":dict(source="旧", text="星岬通行证可以免费参观"),
                "L2":dict(source="中", text="星岬通行证改名紫贝票"),
                "L3":dict(source="新", text="紫贝票只在周日有效"),
                "L4":dict(source="今天", text="星岬通行证")}
        calls = []
        async def ask(instruction, context):
            calls.append(instruction)
            if instruction == pr.DISCOVER:
                return dict(route="quiet",lookup=dict(anchor="L4",question="如何使用",queries=["星岬"]))
            if instruction == pr.TRACE:
                self.assertIn("L3", context["candidates"])
                return dict(chain=["L1","L2","L3"],changes=["L2","L3"])
            if instruction == pr.TEMPORAL:
                self.assertIn("L3",context["records"])
                return {}
            self.assertEqual(instruction,pr.REVIEW)
            self.assertEqual(context["trail"]["changes"],["L2","L3"])
            return dict(show=True, topic="参观", advice="现在可免费参观。", why="原来可以。",
                        against="待核实。", check="再确认", proof=["L4","L1","L2"])
        self.model.ask = ask
        with patch.object(pr,"review_window",return_value=(5,0)):
            card, _ = await pr.deliberate(self.model,self.now,rows,[],{},changed={"L4"},archive={})
        self.assertIsNone(card)
        self.assertEqual(calls,[pr.DISCOVER,pr.TRACE,pr.TEMPORAL,pr.REVIEW])

    def test_memory_time_intervals_and_link_retraction(self):
        rows = {"L1": dict(source="记忆", text="校友曾管礼堂"),
                "L2": dict(source="记忆", text="交接后只能介绍"),
                "L3": dict(source="记忆", text="已预约周五下午")}
        saved = {}
        tree = pr.Archive(rows, saved, set(), pr.clean)
        clock = dt.datetime(2030, 1, 4, 12)
        timeline = pr.Timeline(tree, clock)
        event = dict(claim="使用时段", ids=["L3"], reason="收到使用凭据", status="confirmed",
                     start="2030-01-04T14:00", end="2030-01-04T16:00")
        access = dict(claim="校友审批", ids=["L1","L2"], reason="已交接", status="ended")
        self.assertTrue(timeline.update([event, access], rows))
        self.assertFalse(timeline.update([dict(access, ids=["L1"], status="confirmed"),
                                          dict(event, end="2030-01-03"), dict(event, end="2030-02-30"),
                                          dict(event, ids=["other"])], rows))
        self.assertFalse(timeline.update([access], {"L1"}))
        self.assertEqual(timeline.companions({"L1"}), ["L2"])
        self.assertTrue(timeline.check({"L1"}, {"L1"})["incomplete"])
        timing = timeline.check({"L3"}, rows.keys())
        self.assertEqual(timing["hints"][0]["status"], "future")
        self.assertFalse(timeline.permits(timing, "current", None))
        self.assertEqual(timeline.deadline(timing, "2030-01-04T12:20"), "2030-01-04T12:20")
        self.assertEqual(timeline.deadline(timing, "2030-01-04T16:00"), event["start"])
        with self.assertRaises(ValueError):
            timeline.deadline(timing, "2030-01-04T12:00")
        self.assertTrue(timeline.permits(timing, "scheduled", event["start"]))
        for bad in (None, "yesterday", "2030-01-04T14:30Z", "2030-01-04T13:59", event["end"]):
            self.assertFalse(timeline.permits(timing, "scheduled", bad))
        active = pr.Timeline(tree, clock + dt.timedelta(hours=2))
        self.assertTrue(active.permits(active.check({"L3"}, rows.keys()), "current", None))
        later = pr.Timeline(tree, clock + dt.timedelta(hours=4))
        self.assertEqual(later.view({"L3"})[0]["status"], "expired")
        self.assertFalse(later.permits(later.check({"L1"}, rows.keys()), "current", None))
        for mode in ("revised", "withdrawn", "suppressed", "uncertain"):
            updated = {k: v.copy() for k,v in rows.items()}
            if mode == "withdrawn":
                updated.pop("L2")
            if mode == "revised":
                updated["L2"]["text"] = "改为代班"
            if mode == "uncertain":
                updated["L2"]["uncertain"] = True
            copy = pr.Archive(updated, dict(saved), {"L2"} if mode == "suppressed" else set(), pr.clean)
            self.assertEqual(pr.Timeline(copy, clock).view({"L1"}), [])

    async def test_time_requires_critic_and_expires_with_original_window(self):
        self.enable()
        self.lab.memory.save(dict(self.note, id="bd"*16, text="收到了访客凭证"), self.owner)
        stop = (self.now + dt.timedelta(minutes=19)).replace(second=0, microsecond=0)
        self.now = self.now.replace(microsecond=0)
        original = self.model.ask
        async def decide(instruction, context):
            if instruction == pr.TEMPORAL:
                return dict(consider=True, time_updates=[dict(claim="访客资格", status="confirmed",
                    ids=list(context["records"]), reason="已确认", end=stop.isoformat(timespec="minutes"))])
            if instruction == pr.CHECK:
                self.assertEqual(context["time_links"][0]["status"], "confirmed")
                return {"pass": True, "time_use": "current", "time_reason": "在有效时间内"}
            if instruction == pr.DISCOVER:
                return dict(route="quiet")
            return await original(instruction, context)
        self.model.ask = decide
        await self.engine.cycle(self.now)
        card = self.request()["card"]
        self.assertAlmostEqual(card["expires"], stop.timestamp())
        self.assertNotIn("time_sensitive", card)
        self.lab.memory.save(dict(self.note, id="ac"*16, text="刚才通知取消了"), self.owner)
        self.assertNotIn("card", self.request())
        with self.assertRaises(ValueError):
            self.request("accept", proposal=card["proposal"])

    async def test_timeline_reopens_conflicting_source_and_blocks_unverified_use(self):
        rows = dict(L1=dict(source="旧", text="我有会员卡"),
                    L2=dict(source="变化", text="资格已经转让给亲戚了"),
                    L3=dict(source="今天", text="准备出发"))
        saved = {}
        timeline = pr.Timeline(pr.Archive(rows, saved, set(), pr.clean), self.now)
        timeline.update([dict(claim="会员资格", status="ended", reason="已转让", ids=["L1","L2"])], rows)
        async def ask(instruction, context):
            if instruction == pr.DISCOVER:
                return dict(route="check", lookup=dict(anchor="L3", queries=["会员卡"]))
            if instruction == pr.TEMPORAL:
                self.assertIn("L2", context["records"])
                return {}
            if instruction == pr.CHECK:
                self.assertEqual(context["time_links"][0]["status"], "ended")
                return {"pass":True, "time_use":"current", "time_reason":"错误通过"}
            self.assertIn("L2", context["records"])
            return dict(show=True, topic="入场", advice="拿原会员卡。", why="曾有卡。", against="可能失效。",
                        check="查看有效期", delivery="page", deep=False, proof=["L1","L3"])
        self.model.ask = ask
        with patch.object(pr, "review_window", return_value=(4,0)):
            card, _ = await pr.deliberate(self.model, self.now, rows, [], {}, changed={"L3"}, archive=saved)
        self.assertIsNone(card)

    async def test_outcomes_follow_feedback_and_corrections(self):
        self.enable()
        await self.engine.cycle(self.now)
        uid = self.request("accept")["tracking"][0]["id"]
        self.assertIsNone(self.request("outcomes")["items"][0]["review"])
        with self.assertRaises(ValueError):
            self.request("amend_result", id=uid, note="还没结束")
        self.model.show = False
        self.model.reflection = dict(action="tried", action_id="F1", effect="better", effect_id="F2",
            proof=["F1", "F2"], finding="看起来快了。", limits="只看了一次。",
            scope="打样排期", adjust="下次也核实实际交付。")
        self.request("result", id=uid, experience=dict(attempt="排了整段空档", effect="提前两天"))
        await self.engine.cycle(self.now)
        self.assertNotIn("items", self.request())
        page = self.request("outcomes")
        row, = page["items"]
        self.assertEqual("better", row["review"]["effect"])
        discovery = [ctx for inst, ctx in self.model.calls if inst == pr.DISCOVER][-1]
        self.assertEqual("better", discovery["past"][-1]["reflection"]["effect"])
        self.assertNotIn("reflection", self.engine.load(self.owner)[1]["log"][-1])
        await self.engine.cycle(self.now + dt.timedelta(days=1))
        self.assertEqual(1, sum(inst == pa.outcomes.REFLECT for inst, _ in self.model.calls))
        with self.assertRaises(ValueError):
            self.request("amend_result", id=uid, rev=page["rev"], note="旧页面")
        self.request("amend_result", id=uid, note="核实后实际晚了两天")
        row, = self.request("outcomes")["items"]
        self.assertTrue(row["closed"] and row["feedback"][-1]["correction"])
        self.assertIsNone(row["review"])
        self.assertFalse(self.request().get("tracking"))
        self.model.reflection.update(effect="worse", effect_id="F3", proof=["F1", "F3"], finding="实际更慢。")
        await self.engine.cycle(self.now + dt.timedelta(days=1))
        self.assertEqual("worse", self.request("outcomes")["items"][0]["review"]["effect"])
        self.lab.memory.save(dict(self.note, revision=2, text="改用外协"), self.owner)
        self.assertEqual([], self.request("outcomes")["items"])

    async def test_outcome_signal_is_not_feedback(self):
        self.enable()
        await self.engine.cycle(self.now)
        uid = self.request("accept")["tracking"][0]["id"]
        past = pa.history(self.engine.load(self.owner)[1], pa.collect(self.lab, self.owner, self.now, False))
        items = pa.outcomes.trials(past)
        t = self.now + dt.timedelta(hours=1)
        row = dict(source="本人", text="后来拿到了样品", recorded=t.isoformat(), dialogue="original")
        rows = dict(new=row, old=dict(row, recorded=self.now.isoformat()),
                    other=dict(row, uncertain=True), hidden=dict(row), file=dict(source="项目", text="拿到了"))
        signals = {}

        async def predict(instruction, context):
            self.assertEqual(pr.DISCOVER, instruction)
            self.assertEqual({"old","new"}, set(context["signal_ids"]))
            return dict(route="quiet", signals=[dict(followup=uid, id=k) for k in rows])

        card, _ = await pr.deliberate(SimpleNamespace(ask=predict), t, rows, past, {}, trials=items,
                                      signals=signals, suppressed={"hidden"})
        self.assertIsNone(card)
        self.assertEqual("new", signals[uid]["id"])
        self.assertEqual({}, await pa.outcomes.reflect(None, past, {}, pr.clean))
        state = dict(log=[], outcome_signals=signals, rev="1")
        page = pa.outcomes.page(state, rows, past, 0)["items"][0]
        self.assertIn("样品", page["signal"])
        self.assertFalse(page["feedback"] or page["review"] or page["closed"])
        rows["new"] = dict(row, text="修订后的记录")
        self.assertNotIn("signal", pa.outcomes.page(state, rows, past, 0)["items"][0])

    async def test_transfer_needs_new_original_and_cannot_force_announcement(self):
        records = dict(A=dict(source="本人", text="以前要联系所有人"),
                       B=dict(source="本人", text="现在可按组确认"))
        past = [dict(followup="key", decision="result", reflection=dict(adjust="先看耗时"),
                     topic="安排", advice="逐个联系")]
        chosen = dict(followup="wrong", now_id="B", change="可以分组")
        cite = "B"
        calls = []

        async def predict(instruction, ctx):
            calls.append(instruction)
            if instruction == pr.DISCOVER:
                return dict(route="quiet", transfer=chosen)
            if instruction == pr.CHECK:
                self.assertEqual("B", ctx["new_option"])
                return {"pass":True, "voice":True, "advice_until":until}
            if instruction == pa.outcomes.GROUND:
                self.assertNotIn("reflection", ctx)
                return dict(audit=audit, unsupported=gaps, supported=True)
            self.assertEqual(pr.REVIEW, instruction)
            return dict(show=True, topic="分组", advice="先试小组确认", why="省时", against="可能漏人",
                        check="看耗时", proof=[dict(id=cite, quote=records[cite]["text"])],
                        delivery="voice", voice_until=(self.now+dt.timedelta(hours=1)).isoformat())

        async def suggest():
            trials = {"key":dict(closed=True, topic="安排", advice="逐个联系", check="看时间", feedback={})}
            card, _ = await pr.deliberate(SimpleNamespace(ask=predict), self.now, records, past, {},
                                          changed={"B"}, trials=trials)
            return card

        self.assertIsNone(await suggest())
        chosen.update(followup="key", now_id="A")
        self.assertIsNone(await suggest())
        self.assertEqual([pr.DISCOVER]*2, calls)
        chosen.update(now_id="B")
        cite = "A"
        self.assertIsNone(await suggest())
        cite = "B"
        until = self.now.isoformat(timespec="minutes")
        self.assertIsNone(await suggest())
        until = (self.now+dt.timedelta(minutes=35)).isoformat(timespec="minutes")
        gaps, audit = [], []
        self.assertIsNone(await suggest())
        audit = [dict(claim="支持分组", source="现在可按组确认")]
        gaps = ["不能保证来得及"]
        self.assertIsNone(await suggest())
        gaps = []
        card = await suggest()
        self.assertLess(card["valid"], 0.59)
        self.assertTrue(card["time_sensitive"])
        self.assertFalse(card["announce"])
        self.assertEqual([pr.CHECK, pa.outcomes.GROUND], calls[-2:])

    async def test_private_comparison_checks_identity_and_does_not_require_a_card(self):
        records = dict(A=dict(source="本人", text="下一期拼布课又得排座位了"))
        items = {"abc":dict(topic="拼布课", advice="先登记", check="看座位", closed=True,
                            feedback={"F1":dict(field="note", text="试过了，还是不好排")})}
        past = [dict(followup="abc", reflection=dict(adjust="改成分区"))]
        target = dict(followup="abc", now_id="wrong", change="可以分区")
        calls = []

        async def predict(instruction, ctx):
            calls.append(instruction)
            if instruction == pr.DISCOVER:
                return dict(route="quiet")
            if instruction == pa.outcomes.COMPARE:
                self.assertNotIn("route", ctx)
                return target
            self.assertEqual(instruction, pr.REVIEW)
            return dict(show=False)

        async def quiet(changed):
            card, _ = await pr.deliberate(SimpleNamespace(ask=predict), self.now, records,
                                          past, {}, changed=changed, trials=items)
            self.assertIsNone(card)

        await quiet(set())
        self.assertEqual([pr.DISCOVER], calls)
        await quiet({"A"})
        self.assertEqual(pa.outcomes.COMPARE, calls[-1])
        target["now_id"] = "A"
        await quiet({"A"})
        self.assertEqual(pr.REVIEW, calls[-1])

    def test_reflection_requires_valid_evidence(self):
        ao = pa.outcomes
        base = dict(at="2027-06-01T08:00", topic="备料", advice="先称重", check="看损耗",
                    basis=["a"], followup="uid", decision="accept")
        log = [base, dict(base, decision="result", experience=dict(preference="不喜欢"), user="不喜欢")]
        trial = ao.trials(log)["uid"]
        answer = dict(action="tried", action_id="F1", effect="better", effect_id="F1", proof=["F1"],
                      finding="改善", limits="还需观察", scope="同一批", adjust="延续")
        self.assertIsNone(ao.checked(answer, trial, pr.clean))
        self.assertIsNone(ao.checked(dict(answer, proof=["MISSING"]), trial, pr.clean))
        trial["feedback"]["F1"]["field"] = "note"
        self.assertIsNone(ao.checked(dict(answer, action="skipped"), trial, pr.clean))
        self.assertFalse(ao.trials([dict(base, decision="voice_start"), log[-1]]))
        for state, rows in [(dict(log=log, suppressed=["a"]), {}), (dict(log=log), {"a":{"uncertain":True}}),
                            (dict(log=[dict(base, spending_id="private")]), {}),
                            (dict(log=log+[dict(topic="备料", decision="mute")]), {})]:
            self.assertFalse(ao.trials(log, ao.blocked_trials(state, rows)))

    async def test_source_retracted(self):
        self.enable()
        await self.engine.cycle(self.now)
        self.assertIn("card", self.request())
        self.lab.memory.save(dict(self.note, revision=2, text="改用外协"), self.owner)
        self.assertNotIn("card", self.request())

    async def test_paired_transport_and_scheduler(self):
        from test_trusted_phone import AutoConnect
        device = AutoConnect()
        await device.asyncSetUp()
        self.addCleanup(device.tmp.cleanup)
        self.addAsyncCleanup(device.asyncTearDown)
        await device.request(device.first)
        lab = device.lab
        lab.day = DayBook(device.root, lab.phone.file)
        lab.key = "fixture"
        lab.agent = self.agent
        lab.research.archive_rag = True
        lab.research.document_dir = self.root / "isolated"
        self.agent.plan.add("周三工坊可约", self.now, owner_id(lab.phone))
        engine = self.agent.proactive = pa.Proactive(lab, provider=self.engine.provider)

        async def call(**fields):
            response = await device.request(device.first, b"agent/1", payload=dict(op="advice", **fields))
            return json.loads(response)

        self.assertFalse((await call())["enabled"])
        await call(action="configure", enabled=True, files=False, topics=[], rev="")
        job = asyncio.create_task(engine.run())
        try:
            for _ in range(200):
                if self.model.calls and not engine.running:
                    break
                await asyncio.sleep(.05)
            result = await call()
            self.assertEqual(result["card"]["advice"], "先核实连续空档。")
            self.assertEqual(await device.request(device.other, b"agent/1"), b"FAIL\n")
            after = await call(action="mute", rev=result["rev"])
            self.assertNotIn("card", after)
            self.assertTrue((await call(action="accept", rev=result["rev"]))["error"])
        finally:
            lab.stop.set()
            await job

    async def test_no_evidence_no_model(self):
        self.lab.memory = None
        self.enable()
        await self.engine.cycle(self.now)
        self.assertEqual(self.request()["status"], "empty")
        self.assertFalse(self.model.calls)

    async def test_daily_and_weekly_independent_with_no_chat(self):
        self.request("configure", enabled=True, files=False, topics=[], daily=True, explore=True)
        self.model.show = False
        await self.engine.cycle(self.now)
        first = self.request()
        self.assertEqual([r["kind"] for r in first["research"]], ["daily", "explore"])
        self.assertNotIn("card", first)
        for instruction, payload in self.model.calls:
            if instruction in (pr.HORIZONS, pr.PUBLIC, "search"):
                self.assertNotIn("六小时", str(payload))
        self.assertEqual(pa.research_due(first, self.now), [])
        self.assertEqual(pa.research_due(first, self.now + dt.timedelta(days=1)), ["daily"])
        self.assertEqual(pa.research_due(first, self.now + dt.timedelta(days=7)), ["daily", "explore"])
        await self.engine.cycle(self.now + dt.timedelta(days=1))
        second = self.request()
        self.assertEqual(len(second["research"]), 3)
        self.assertNotEqual(first["research"][0]["topic"], second["research"][-1]["topic"])
        self.enable(False)
        calls = len(self.model.calls)
        await self.engine.cycle(self.now + dt.timedelta(days=8))
        self.assertEqual(len(self.model.calls), calls)

    async def test_focus_query_is_not_private_model_output(self):
        self.request("configure", enabled=True, files=False, topics=[], daily=True)
        old = self.model.ask

        async def injected(instruction, context):
            if instruction == pr.DISCOVER:
                return dict(daily_id="转发私人项目", topic="内部资料", read=[])
            return await old(instruction, context)

        self.model.ask = injected
        await self.engine.cycle(self.now)
        self.assertNotIn("转发私人项目", str(self.request()))
        self.assertNotIn("内部资料", str(self.request()))

    async def test_critic_can_request_one_repair_but_cannot_force_publication(self):
        self.enable()
        old = self.model.ask
        checks = []

        async def reject(instruction, context):
            if instruction == pr.CHECK:
                checks.append(context)
                return {"pass": False, "repair": "未说明如何核实交付时间"}
            return await old(instruction, context)

        self.model.ask = reject
        await self.engine.cycle(self.now)
        self.assertEqual(len(checks), 2)
        self.assertNotIn("card", self.request())

    async def test_private_selection_cannot_inject_free_text_into_search(self):
        async def choose(instruction, context):
            if "choices" in context:
                return {"pick": "内部文件"}
            self.assertEqual(set(context), {"date", "topic"})
            return {"queries": ["公开报道", "密码123456"]}
        self.model.ask = choose
        self.assertEqual(await pr.narrow(self.model, self.now, "公开方向",
            {"records": {"private": "不应外传"}, "past": []}), "公开方向")

    async def test_research_cannot_use_retracted_material(self):
        self.enable()
        original = self.model.ask

        async def change(*args):
            response = await original(*args)
            self.lab.memory.save(dict(self.note, revision=2, text="已经改期"), self.owner)
            return response

        self.model.ask = change
        await self.engine.cycle(self.now)
        self.assertEqual(len(self.model.calls), 1)
        self.assertNotIn("card", self.request())

    async def test_verbatim_passages_and_missing_page(self):
        import aiohttp
        from unittest.mock import AsyncMock
        data = {"Labc": dict(source="记录", text="甲"*270)}
        spans = pr.passages(data)
        self.assertEqual("".join(p["text"] for p in spans.values()), data["Labc"]["text"])
        answer = dict(topic="议题", advice="建议", why="原因", against="代价", check="验证",
                      proof=[dict(id="Labc.260")])
        proof = pr.verify(answer, spans, set(data), [])["proof"][0]
        self.assertEqual(proof["id"], "Labc")
        self.assertEqual(proof["quote"], "甲"*10)
        answer["proof"] = ["Labc.260"]
        self.assertEqual(pr.verify(answer, spans, set(data), [])["proof"][0], proof)
        answer["proof"] = [dict(id="Labc.261")]
        with self.assertRaises(ValueError):
            pr.verify(answer, spans, set(data), [])
        model = pr.DeepSeek(None, None, None)
        model.post = AsyncMock(side_effect=aiohttp.ClientResponseError(None, (), status=404))
        self.assertEqual(await model.fetch(Page("网页", "https://example.org/missing", "旧摘要")), "")
