"""Owner-bound background advice for the personal agent. No desktop or messaging tools."""
import asyncio
import datetime as dt
import hashlib
import json
import secrets
import threading

import aiohttp

import daily_work
import project_index
from planner import token
from proactive_research import DeepSeek, clean, deliberate, public
from research import owner_id


def digest(obj):
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def collect(lab, owner, now, files):
    """Use the same owner, revisions and speaker exclusions as three-layer recall."""
    from conversation import ADDRESS
    from memory_layers import Layers
    rows = {}

    def add(source, raw):
        text = " ".join(raw.splitlines()).strip()
        if clean(text) and clean(source):
            uid = "L" + digest([source, text])[:12]
            rows[uid] = dict(source=source, text=text)

    research = lab.research
    if not research.archive_rag or owner_id(lab.phone) != owner:
        raise PermissionError()
    if files:
        directory = research.document_dir
        for card in project_index.load(directory, owner, readonly=True).values():
            for line, text in card["body"]:
                add(f"项目 {card['title']} · 第{line}行", text)
        from document_source import load_documents
        root = project_index.location(directory, owner).parent
        if root.is_dir() and any(p.suffix.lower() in (".txt", ".json") and not project_index.regular(p)
                                 for p in root.iterdir()):
            raise PermissionError("Linked document")
        catalog, _ = load_documents(directory, owner)
        for page in catalog._pages.values():
            add(f"文件 {page.title} · 第{page.page}页 · {page.at:%Y-%m-%d}", page.text)

    with lab.agent.lock:
        state = lab.agent.plan.load()
    for row in state["added"]:
        if row.get("owner") != owner or row.get("kind") != "task":
            continue
        key = token(row)
        status = "已勾选完成 " + state["closed"][key] if key in state["closed"] else "待办"
        add(f"{status} · 计划时间 {state['later'].get(key, row['at'])}", row["text"])

    with lab.day.lock:
        if research.layers is None or research.layers.owner != owner:
            research.layers = Layers(owner)
        layers = research.layers
        layers.sync(research, now, ADDRESS)
        turns = list(layers.turns)
    for turn in turns:
        if turn.asking or turn.speaker not in ("", "self") or not turn.row.quote:
            continue
        kind = "已分享记忆" if turn.row.cite.startswith("[memory/") else "日记记录，未确认说话人"
        add(f"{kind} · {turn.row.at:%Y-%m-%d %H:%M:%S}", turn.row.quote)
    if owner_id(lab.phone) != owner:
        raise PermissionError()
    return rows


def history(state, rows):
    """Do not reintroduce retracted material via a past suggestion."""
    log = []
    for item in state["log"]:
        if item["decision"] == "mute":
            if all(uid in rows for uid in item["basis"]):
                log.append(dict(decision="mute", topic=item["topic"], advice=""))
        elif all(uid in rows for uid in item["basis"]):
            log.append({k: v for k, v in item.items() if k != "basis"})
    return log


def research_due(state, now):
    due = []
    for name, days in (("daily", 1), ("explore", 7)):
        if state.get(name):
            last = next((row["date"] for row in reversed(state.get("research", []))
                         if row["kind"] == name), None)
            if not last or (now.date() - dt.date.fromisoformat(last)).days >= days:
                due.append(name)
    return due


def unavailable(lab):
    return (lab.busy and not getattr(lab, "listening_idle", False)
            or lab.text_busy or lab.updating or lab.recovering)


class Proactive:
    def __init__(self, lab, collector=collect, provider=DeepSeek):
        self.lab = lab
        self.collect = collector
        self.provider = provider
        self.lock = threading.RLock()
        self.running = False

    def load(self, owner):
        if self.lab.stop.is_set() or owner_id(self.lab.phone) != owner:
            raise PermissionError()
        path = project_index.location(self.lab.research.document_dir, owner).with_name("advice.d80")
        state = daily_work.read(path) or dict(owner=owner, enabled=False, files=False, topics={},
                                              log=[], rev="", status="off", due=0, scan=0)
        if state["owner"] != owner:
            raise PermissionError()
        return path, state

    def save(self, path, state):
        if owner_id(self.lab.phone) != state["owner"] or self.lab.stop.is_set():
            raise PermissionError()
        state["rev"] = secrets.token_hex(12)
        daily_work.save(path, state)

    def request(self, req):
        owner = owner_id(self.lab.phone)
        action = req.get("action", "view")
        now = dt.datetime.now()
        stamp = now.timestamp()
        with self.lock:
            path, state = self.load(owner)
            if action != "view":
                if req.get("rev") != state["rev"]:
                    raise ValueError("Outdated request")
                if action == "configure":
                    if type(req["enabled"]) is not bool or type(req["files"]) is not bool:
                        raise ValueError()
                    topics = req["topics"]
                    if type(topics) is not list or not all(public(s) for s in topics):
                        raise ValueError()
                    if any(type(req.get(k, False)) is not bool for k in ("daily", "explore")):
                        raise ValueError()
                    state.update(enabled=req["enabled"], files=req["files"],
                                 daily=req.get("daily", False), explore=req.get("explore", False),
                                 topics={f"P{i}": v for i, v in enumerate(topics, 1)},
                                 status="pending" if req["enabled"] else "off", due=0, scan=0)
                    state.pop("card", None)
                    state.pop("hidden", None)
                elif state["enabled"]:
                    card = state.get("card")
                    if action == "later" and card:
                        state["hidden"] = stamp + 86400
                    elif action in ("accept", "mute", "correct") and card and card["expires"] > stamp:
                        self.record(state, card, action, req, now)
                    elif action == "result" and state.get("tracking"):
                        self.record(state, state["tracking"][req["id"]], action, req, now)
                    else:
                        raise ValueError()
                else:
                    raise ValueError()
                self.save(path, state)
            result = dict(enabled=state["enabled"], files=state["files"], topics=list(state["topics"].values()),
                          status=state["status"], rev=state["rev"], running=self.running,
                          daily=state.get("daily", False), explore=state.get("explore", False),
                          research=state.get("research", [])[-12:])
            card = state.get("card")
            tracking = state.get("tracking")
            if not state["enabled"] or not (card or tracking):
                return result
        rows = self.collect(self.lab, owner, now, state["files"])
        with self.lock:
            if self.load(owner)[1]["rev"] != state["rev"]:
                raise ValueError()
            result["tracking"] = [dict(id=uid, topic=item["topic"]) for uid, item in (tracking or {}).items()
                                  if all(key in rows for key in item["basis"])]
            if card and stamp >= state.get("hidden", 0) and stamp < card["expires"]:
                if all(uid in rows for uid in card["basis"]):
                    result["card"] = card
            return result

    def record(self, state, card, action, req, now):
        note = req.get("note", "").strip()
        if action in ("correct", "result") and (not clean(note) or len(note) > 900):
            raise ValueError()
        item = {k: card[k] for k in ("topic", "advice", "check", "basis")}
        item.update(decision=action, user=note, at=now.isoformat(timespec="minutes"))
        state["log"].append(item)
        if action == "accept":
            state.setdefault("tracking", {})[secrets.token_hex(12)] = item
        if action == "result":
            state["tracking"].pop(req["id"])
        else:
            state.pop("card")
            state.pop("hidden", None)
        state.update(status="pending", scan=0, due=0 if action in ("correct", "result") else state["due"])

    def commit(self, owner, rev, **changes):
        with self.lock:
            path, state = self.load(owner)
            if state["rev"] != rev or not state["enabled"]:
                return False
            state.update(changes)
            self.save(path, state)
            return True

    async def cycle(self, now):
        lab = self.lab
        owner = owner_id(lab.phone)
        with self.lock:
            _, state = self.load(owner)
        stamp = now.timestamp()
        if not state["enabled"] or stamp < max(state.get("hidden", 0), min(state["scan"], state["due"])):
            return
        rev = state["rev"]

        def check():
            with self.lock:
                if self.load(owner)[1]["rev"] != rev or not lab.research.archive_rag:
                    raise PermissionError()

        async def guard():
            await asyncio.to_thread(check)
            if unavailable(lab):
                # Do not compete with active conversations or updates.
                raise InterruptedError()
            latest = await asyncio.to_thread(self.collect, lab, owner, dt.datetime.now(), state["files"])
            if not rows.keys() <= latest.keys():
                raise InterruptedError()
            await asyncio.to_thread(check)

        try:
            rows = await asyncio.to_thread(self.collect, lab, owner, now, state["files"])
            fingerprint = digest(rows)
            due_research = research_due(state, now)
            if not rows or (not due_research and stamp < state["due"] and fingerprint == state.get("fingerprint")):
                if not rows:
                    self.commit(owner, rev, status="empty", card=None, scan=stamp+1800, due=stamp+1800)
                else:
                    self.commit(owner, rev, scan=stamp+1800, status="ready" if state.get("card") else "quiet")
                return
            if not lab.key:
                raise ValueError("No service")
            past = history(state, rows)
            audit = state.get("research", [])
            recent = [r["topic"] for r in audit[-30:]]

            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=150)) as client:
                model = self.provider(lab, client, guard)
                card, delay = await asyncio.wait_for(
                    deliberate(model, now, rows, past, state["topics"], due=due_research,
                               recent=recent, audit=audit), 1200)
            await asyncio.to_thread(check)
            current = await asyncio.to_thread(self.collect, lab, owner, dt.datetime.now(), state["files"])
            if digest(current) != fingerprint:
                self.commit(owner, rev, status="pending", card=None, scan=stamp+300, due=stamp+300)
                return
            due = stamp + delay * 3600
            if card:
                basis = [p["id"] for p in card["proof"] if p["id"] in rows]
                card.update(basis=basis, expires=stamp+card.pop("valid")*3600,
                            created=now.isoformat(timespec="minutes"))
                if any(i["decision"] == "mute" and i["topic"] == card["topic"] for i in state["log"]):
                    card = None
            # Persist an offer once, including expired ones, so it cannot recur
            # as a fresh discovery every time the review timer fires.
            log = state["log"]
            if card:
                log.append(dict(topic=card["topic"], advice=card["advice"], decision="offered",
                                basis=card["basis"], at=card["created"]))
            self.commit(owner, rev, status="ready" if card else "quiet", card=card, due=due,
                        scan=stamp+1800, fingerprint=fingerprint, log=log, research=audit[-100:])
        except InterruptedError:
            self.commit(owner, rev, status="pending", scan=stamp+300, due=stamp+300)
        except Exception:
            self.commit(owner, rev, status="retry", scan=stamp+3600, due=stamp+3600)
            raise

    async def run(self):
        lab = self.lab
        while not lab.stop.is_set():
            try:
                if lab.phone.file.exists() and not unavailable(lab):
                    self.running = True
                    await self.cycle(dt.datetime.now())
            except Exception:
                lab.note("主动建议未完成，将稍后重试")
            finally:
                self.running = False
            try:
                await asyncio.wait_for(lab.stop.wait(), 30)
            except asyncio.TimeoutError:
                pass
