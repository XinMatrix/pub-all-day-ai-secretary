"""Owner-bound background advice for the personal agent. No desktop or messaging tools."""
import asyncio
import datetime as dt
import hashlib
import json
import re
import secrets
import threading

import aiohttp

import advice_outcomes as outcomes
import daily_work
import project_index
from planner import token
from memory_tree import Archive
from proactive_research import (DeepSeek, clean, deliberate, public, valid_threads, valid_projects,
                                PORTFOLIO, portfolio_context, checked_portfolio, recent_worth)
from research import owner_id


def digest(obj):
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


# Manual, single-currency snapshot. All arithmetic is in integer fen.
MONEY = ("cash", "essential", "due", "reserve", "limit", "assets", "debt", "expected")
VALUES = ("economize", "prioritize", "exceptions", "shared")


def fen(text):
    if not isinstance(text, str) or not re.fullmatch(r"[0-9]{1,10}(?:[.][0-9]{1,2})?", text):
        raise ValueError("Invalid CNY amount")
    whole, _, fraction = text.partition(".")
    return int(whole)*100 + int(fraction.ljust(2, "0"))


def yuan(amount):
    return f"{amount//100}.{amount%100:02d}"


def finance_profile(raw, today):
    allowed = {*MONEY, *VALUES, "until", "share_limit", "share_values"}
    if not isinstance(raw, dict) or not raw.keys() <= allowed or not isinstance(raw.get("until"), str):
        raise ValueError("Invalid profile")
    end = dt.date.fromisoformat(raw["until"])
    if end < today or raw["until"] != end.isoformat():
        raise ValueError("Expired")
    data = dict(until=end.isoformat())
    for k in ("share_limit", "share_values"):
        if type(raw.get(k)) is not bool:
            raise ValueError("Explicit consent required")
        data[k] = raw[k]
    for k in MONEY:
        if raw.get(k, "") != "":
            data[k] = yuan(fen(raw[k]))
    for k in VALUES:
        v = raw.get(k, "")
        if not isinstance(v, str) or (v and (not clean(v) or len(v) > 240 or "://" in v)):
            raise ValueError("Invalid preference")
        if v.strip():
            data[k] = v.strip()
    if data["share_limit"] and "available" not in finance_result(data, today):
        raise ValueError("No budget")
    return data


def finance_result(data, today, price=""):
    if not data or today.isoformat() > data["until"]:
        return dict(expired=bool(data))
    result = dict(expired=False)
    cap = fen(data["limit"]) if "limit" in data else None
    if all(k in data for k in ("cash", "essential", "due", "reserve")):
        room = fen(data["cash"]) - sum(fen(data[k]) for k in ("essential", "due", "reserve"))
        cap = max(0, room if cap is None else min(cap, room))
        if room < 0:
            result["shortfall"] = yuan(-room)
        result["calculated"] = True
    if price:
        cost = fen(price)
    if cap is not None:
        result["available"] = yuan(cap)
        if price:
            result["remaining" if cost <= cap else "over"] = yuan(abs(cap-cost))
    return result


def spending_summary(state, now):
    """The only projection permitted across the private model boundary."""
    entry = state.get("finance")
    if not entry or not state["enabled"]:
        return {}
    data = entry["data"]
    result = finance_result(data, now.date())
    if result.get("expired"):
        return {}
    summary = {k: data[k] for k in VALUES if data["share_values"] and k in data}
    if data["share_limit"] and "available" in result:
        summary["max_cny"] = result["available"]
    if summary:
        summary["until"] = data["until"]
    return summary


def spending_id(state, now):
    summary = spending_summary(state, now)
    return digest(summary) if summary else None


def collect(lab, owner, now, files):
    """Use the same owner, revisions and speaker exclusions as three-layer recall."""
    from conversation import ADDRESS
    from memory_layers import Layers
    rows = {}

    def add(source, raw, task=None, turn=None):
        text = " ".join(raw.splitlines()).strip()
        if clean(text) and clean(source):
            # A citation is immutable. The separate task reference survives planner actions.
            material = [source, text] if task is None else [source, text, task["ref"], task["version"]]
            uid = "L" + digest(material)[:12]
            rows[uid] = dict(source=source, text=text)
            if task is not None:
                rows[uid]["task"] = task
            if turn is not None:
                rows[uid].update(dialogue=digest(turn.row.cite),
                                 recorded=turn.row.at.isoformat(timespec="seconds"),
                                 uncertain=not turn.row.cite.startswith("[memory/") and turn.speaker != "self")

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
        events = state.get("task_events", {}).get(owner, {}).get(key, [])
        changes = []
        for event in events[-6:]:
            label = {"later": "推迟提醒至 " + event["due"], "close": "勾选完成",
                     "reopen": "重新打开，恢复原计划"}[event["action"]]
            changes.append(event["at"] + " " + label)
        task = dict(ref=digest([owner, key, row.get("created_at")]), version=len(events), original=row["at"],
                    created=row.get("created_at"), changes=changes)
        add(f"{status} · 计划时间 {state['later'].get(key, row['at'])}", row["text"], task)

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
        add(f"{kind} · {turn.row.at:%Y-%m-%d %H:%M:%S}", turn.row.quote, turn=turn)
    if owner_id(lab.phone) != owner:
        raise PermissionError()
    return rows


def task_index(rows):
    """Only one exact owner + immutable task identity can stand in for an old version."""
    index = {}
    for uid, row in rows.items():
        if "task" in row:
            ref = row["task"]["ref"]
            index[ref] = uid if ref not in index else None
    return index


def resolve(item, rows, index):
    """Rebind follow-ups only. Never use this path to publish a stale proposal."""
    tasks = []
    for old in dict.fromkeys(item["basis"]):
        ref = item.get("links", {}).get(old)
        if ref is None:
            if old not in rows:
                return None
            continue
        current = index.get(ref)
        if current is None:
            return None
        row = rows[current]
        task = row["task"]
        tasks.append(dict(id=current, title=row["text"], status=row["source"],
                          original=task["original"], created=task["created"],
                          changes=task["changes"], revised=current != old))
    return tasks


def history(state, rows, budget=None):
    """Hide withdrawn sources and give the model current progress, never stale task facts."""
    log, index = [], task_index(rows)
    for item in state["log"]:
        # Never recycle finance-conditioned prose into general discovery or future searches.
        if item.get("spending_id") != budget:
            continue
        tasks = resolve(item, rows, index)
        if tasks is None:
            continue
        if item["decision"] == "mute":
            log.append(dict(decision="mute", topic=item["topic"], advice=""))
            continue
        entry = {k: v for k, v in item.items() if k not in ("basis", "links", "spending_id")}
        if item["decision"] == "offered":
            entry["delivery"] = state.get("receipts", {}).get(item.get("proposal"), {})
        if tasks:
            entry["current_tasks"] = tasks
        log.append(entry)
    attached = set()
    for entry in reversed(log):
        if "current_tasks" in entry:
            tasks = entry.pop("current_tasks")
            entry["task_ids"] = [t["id"] for t in tasks]
            latest = [t for t in tasks if t["id"] not in attached]
            if latest:
                entry["current_tasks"] = latest
                attached.update(entry["task_ids"])
    return log


def tracking_view(state, rows):
    index = task_index(rows)
    updates = {}
    for entry in state["log"]:
        if entry["decision"] == "progress":
            updates.setdefault(entry["followup"], []).append(entry)
    for uid, item in state.get("tracking", {}).items():
        tasks = resolve(item, rows, index)
        if tasks is None:
            continue
        recent = [dict(at=v["at"], note=v["user"]) for v in updates.get(uid, [])[-5:]
                  if resolve(v, rows, index) is not None]
        yield dict(id=uid, topic=item["topic"], accepted=item["at"], advice=item["advice"],
                   from_voice=item["decision"] == "voice_start",
                   check=item["check"], tasks=tasks, updates=recent)


def ongoing_view(threads, rows):
    active = valid_threads(threads, rows)
    for key, thread in sorted(active.items(), key=lambda pair: pair[1]["events"][-1]["at"], reverse=True):
        events = thread["events"]
        yield dict(key=key, title=thread["title"], count=len(events),
                   events=[dict(at=e["at"], quote=e["quote"],
                                change=("说话人待确认，见原话" if e["uncertain"] else e["change"]),
                                source=rows[e["id"]]["source"], uncertain=e["uncertain"])
                           for e in events[-8:]])


def projects_for_review(saved, rows, suppressed):
    """A revised task can keep an association, never an old claim about a blocker."""
    index = task_index(rows)
    projects = valid_projects(saved, rows, suppressed)
    for key, old in saved.items():
        if key in projects or not old.get("links"):
            continue
        basis = {}
        for uid, origin in old["basis"].items():
            if uid in old["links"]:
                uid = index.get(old["links"][uid])
            if uid not in rows or uid in suppressed or rows[uid].get("dialogue") != origin:
                break
            basis[uid] = origin
        else:
            # Only identifiers and a tentative name may survive until fresh review.
            projects[key] = dict(title=old["title"], at=old["at"], basis=basis, pending=True)
    return projects


def project_view(projects, rows, threads, now):
    # Use shared original IDs to link project work back to individual threads.
    by_source = {e["id"]: t["title"] for t in valid_threads(threads, rows).values() for e in t["events"]}
    for key, p in sorted(projects.items(), key=lambda pair: pair[1]["at"], reverse=True):
        proof = {}
        for uid in p["basis"]:
            row = rows[uid]
            proof[uid] = dict(source=row["source"], quote=row["text"][:240] + ("…" if len(row["text"]) > 240 else ""),
                              thread=by_source.get(uid, ""), uncertain=row.get("uncertain", False))
        fields = ("title", "link", "stage", "next", "work", "blocks", "at")
        view = dict(key=key, proof=proof, **{k: p[k] for k in fields})
        if worth := recent_worth(p, now):
            view["worth"] = worth
        yield view


def portfolio_basis(projects, rows, focus, budget=None):
    # Bind the review to the current membership and source versions, not a project name.
    return digest([[(k, sorted(p["basis"].items()), p.get("worth", {}).get("decision"))
                    for k, p in sorted(projects.items())],
                   [(k, rows[k].get("dialogue")) for k in sorted(focus)], budget])


def current_portfolio(state, projects, rows, now):
    saved = state.get("portfolio")
    focus = state.get("balance_ids", [])
    if (not saved or len(projects) < 2 or any(k not in rows or k in state.get("suppressed", []) for k in focus)
            or saved["basis"] != portfolio_basis(projects, rows, focus, spending_id(state, now))
            or now >= dt.datetime.fromisoformat(saved["view"]["at"]) + dt.timedelta(days=7)):
        return None
    return saved["view"]


def current_card(state, rows):
    # New evidence may revoke permission or change a conclusion while the old
    # originals still exist. Hold time-sensitive advice for the next review.
    card = state.get("card")
    if card and card.get("time_sensitive") and (digest(rows) != state.get("fingerprint")
            or set(card["basis"]) & set(state.get("suppressed", ()))):
        return None
    return card


def review_scope(state, now):
    """Merge coincident reviews. A review never implies a notification."""
    today = now.date()
    last = state.get("reviews", {})
    week = dt.date.fromisoformat(last.get("week", today.isoformat()))
    month = dt.date.fromisoformat(last.get("month", today.isoformat()))
    if (month.year, month.month) != (today.year, today.month):
        return "月回顾，含本周进展"
    if (today - week).days >= 7:
        return "周回顾"
    return "日常"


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

    def finance(self, owner, req, now):
        # Explicit foreground requests only. Regular views and locked-phone jobs never get the form.
        with self.lock:
            path, state = self.load(owner)
            entry = state.get("finance", {})
            if req.get("action") != "finance":
                if req.get("finance_rev") != entry.get("rev", ""):
                    raise ValueError("Stale finance form")
                data = finance_profile(req.get("data"), now.date())
                if req["action"] == "preview_finance":
                    return finance_result(data, now.date(), req.get("price", ""))
                previous = spending_id(state, now)
                entry = dict(rev=secrets.token_hex(12), data=data, at=now.isoformat(timespec="minutes"))
                state["finance"] = entry
                if previous != spending_id(state, now):
                    if (state.get("card") or {}).get("spending_id"):
                        state.pop("card", None)
                    state.update(portfolio=None, scan=0, due=0)
                self.save(path, state)
            data = entry.get("data", {})
            return dict(data=data, finance_rev=entry.get("rev", ""), at=entry.get("at", ""),
                        enabled=state["enabled"], result=finance_result(data, now.date()))

    def receipt(self, owner, req, now):
        # IDs bind late delivery events to the original offer, not the current UI.
        token, event = req.get("proposal"), req.get("event")
        if (not isinstance(token, str) or not token
                or event not in ("visible", "details", "queued", "playing", "ended", "interrupted", "failed")):
            raise ValueError("Unknown delivery")
        with self.lock:
            path, state = self.load(owner)
            offer = next((i for i in reversed(state["log"]) if i.get("proposal") == token
                          and i["decision"] == "offered"), None)
            if (not state["enabled"] or not offer or now.timestamp() >= offer.get("expires", 0)
                    or event not in ("visible", "details") and not offer.get("announce")):
                return {"recorded": False}
            events = state.setdefault("receipts", {}).setdefault(token, {})
            if event not in events:
                events[event] = now.isoformat(timespec="seconds")
                # This side record never changes the active card, permissions or
                # revision. commit() re-reads it under the same lock.
                if owner_id(self.lab.phone) != owner or self.lab.stop.is_set():
                    raise PermissionError()
                daily_work.save(path, state)
            return {"recorded": True}

    def voice_options(self, owner, valid):
        """Build a short owner-only directory on demand. Never expose unverified sources."""
        with self.lock:
            _, state = self.load(owner)
            if not (valid() and state["enabled"] and state.get("voice_follow") and self.lab.research.archive_rag):
                raise PermissionError()
        now = dt.datetime.now()
        rows = self.collect(self.lab, owner, now, state["files"])
        options = {}
        disabled = set(state.get("suppressed", []))

        def add(key, item, kind, at, updates=(), tasks=()):
            if (item.get("spending_id") or disabled.intersection(item["basis"])
                    or any(rows.get(k, {}).get("uncertain") for k in item["basis"])):
                return
            options[key] = dict(kind=kind, topic=item["topic"][:70], advice=item["advice"][:220],
                                at=at, updates=list(updates)[-3:],
                                tasks=[dict(title=t["title"][:80], status=t["status"]) for t in tasks[-2:]])

        card = current_card(state, rows)
        if (card and card.get("proposal") and state.get("hidden", 0) <= now.timestamp() < card["expires"]
                and all(k in rows for k in card["basis"])):
            add(card["proposal"], card, "当前建议", card["created"])
        for row in reversed(list(tracking_view(state, rows))):
            key = row["id"]
            add(key, state["tracking"][key], "本人提出跟进" if row["from_voice"] else "跟进中", row["accepted"],
                [dict(at=u["at"], note=u["note"][:180]) for u in row["updates"]], row["tasks"])
        index = task_index(rows)
        for entry in reversed(state["log"]):
            if (entry["decision"] == "result" and entry["followup"] not in options
                    and resolve(entry, rows, index) is not None):
                add(entry["followup"], entry, "已结案", entry["at"],
                    [dict(at=entry["at"], note=entry["user"][:180])])
            if len(options) >= 32:
                break
        with self.lock:
            if not valid() or self.load(owner)[1]["rev"] != state["rev"]:
                raise PermissionError()
        return state["rev"], dict(list(options.items())[:32])

    def voice_save(self, owner, revision, key, option, action, quote, valid):
        """Only the immediately confirmed proposal can reach the existing feedback log."""
        rev, available = self.voice_options(owner, valid)
        if rev != revision or not clean(quote) or len(quote) > 160:
            raise ValueError("Changed follow-up")
        now = dt.datetime.now()
        with self.lock:
            path, state = self.load(owner)
            if not valid() or state["rev"] != rev or not self.lab.research.archive_rag:
                raise PermissionError()
            if action == "start":
                if key or not clean(option.get("topic")) or len(option["topic"]) > 48:
                    raise ValueError("Invalid conversation")
                # This is an explicit request to track a new conversation, not
                # acceptance of an unrelated suggestion that may be on screen.
                item = dict(topic=option["topic"], advice=quote, check="看本人后续反馈",
                            followup=secrets.token_hex(12), basis=[], links={}, user=quote,
                            decision="voice_start", at=now.isoformat(timespec="minutes"))
                state.setdefault("tracking", {})[item["followup"]] = item
                state["log"].append(item)
            else:
                if (not key or available.get(key) != option or option["kind"] == "已结案"
                        or action not in ("accept", "progress", "result")):
                    raise ValueError("Not an open follow-up")
                if option["kind"] == "当前建议":
                    card = state["card"]
                    if card["expires"] <= now.timestamp():
                        raise ValueError("Expired")
                    self.record(state, card, "accept", {}, now)
                    key = state["log"][-1]["followup"]
                elif action == "accept":
                    raise ValueError("Already following")
                if action != "accept":
                    self.record(state, state["tracking"][key], action, dict(id=key, note=quote), now)
            if not valid():
                raise PermissionError()
            self.save(path, state)

    def schedule(self, req, owner, card, now):
        # Only a foreground confirmation, scoped to the live card and exact edited text/time.
        proposal = req.get("proposal")
        text, raw_time = req.get("text"), req.get("at")
        if (req.get("confirmed") is not True or not proposal or proposal != card.get("proposal")
                or not isinstance(raw_time, str) or not isinstance(text, str) or not 1 <= len(text.strip()) <= 300):
            raise ValueError("Missing confirmation")
        text = text.strip()
        at = dt.datetime.fromisoformat(raw_time)
        if at.tzinfo or at <= now:
            raise ValueError("Invalid time")
        with self.lab.agent.lock:
            planner = self.lab.agent.plan
            existing = planner.load()["added"]
            if owner_id(self.lab.phone) != owner or self.lab.stop.is_set():
                raise PermissionError()
            for row in existing:
                if row.get("owner") != owner:
                    continue
                if row.get("proposal") == proposal:
                    if row["text"] == text and row["at"] == at.isoformat(timespec="seconds"):
                        return row
                    raise ValueError("Already scheduled")
                if row["text"] == text and row["at"] == at.isoformat(timespec="seconds"):
                    raise ValueError("Duplicate")
            return planner.add(text, at, owner, proposal=proposal)

    def archive_page(self, owner, req, now):
        # Keep ordinary background advice views free of archive text.
        with self.lock:
            _, state = self.load(owner)
            if not state["enabled"] or not self.lab.research.archive_rag:
                raise PermissionError()
        rows = self.collect(self.lab, owner, now, state["files"])
        tree = Archive(rows, state.get("archive", {}), set(state.get("suppressed", ())), clean)
        page = tree.page(req)
        with self.lock:
            if self.load(owner)[1]["rev"] != state["rev"] or not self.lab.research.archive_rag:
                raise PermissionError()
        return page

    def request(self, req):
        owner = owner_id(self.lab.phone)
        action = req.get("action", "view")
        now = dt.datetime.now()
        stamp = now.timestamp()
        if action == "memory_tree":
            return self.archive_page(owner, req, now)
        if action == "receipt":
            return self.receipt(owner, req, now)
        if action in ("finance", "save_finance", "preview_finance"):
            return self.finance(owner, req, now)
        if action not in ("configure", "view"):
            # Do not hold the advice lock while reading the diary and planner.
            with self.lock:
                _, snapshot = self.load(owner)
                if not snapshot["enabled"] or req.get("rev") != snapshot["rev"]:
                    raise ValueError("Outdated request")
            current = self.collect(self.lab, owner, now, snapshot["files"])
        with self.lock:
            path, state = self.load(owner)
            if action != "view":
                if req.get("rev") != state["rev"]:
                    raise ValueError("Outdated request")
                if action == "configure":
                    if (type(req["enabled"]) is not bool or type(req["files"]) is not bool
                            or type(req.get("voice_follow", False)) is not bool):
                        raise ValueError()
                    topics = req["topics"]
                    if type(topics) is not list or not all(public(s) for s in topics):
                        raise ValueError()
                    if any(type(req.get(k, False)) is not bool for k in ("daily", "explore")):
                        raise ValueError()
                    if req["files"] != state["files"] or not req["enabled"]:
                        # Derived hints may depend on another record. Rebuild on scope change.
                        state.pop("archive", None)
                        state.pop("notes", None)
                        state.pop("reflections", None)
                        state.pop("outcome_signals", None)
                        state.pop("seen", None)
                    state.update(enabled=req["enabled"], files=req["files"],
                                 voice_follow=req["enabled"] and req.get("voice_follow", False),
                                 daily=req.get("daily", False), explore=req.get("explore", False),
                                 topics={f"P{i}": v for i, v in enumerate(topics, 1)},
                                 status="pending" if req["enabled"] else "off", due=0, scan=0)
                    state.pop("card", None)
                    state.pop("hidden", None)
                elif state["enabled"]:
                    card = current_card(state, current)
                    if action in ("outcomes", "amend_result"):
                        if not self.lab.research.archive_rag:
                            raise PermissionError()
                        past = history(state, current)
                        if action == "outcomes":
                            return outcomes.page(state, current, past, req.get("offset", 0))
                        uid = req.get("id")
                        items = outcomes.trials(past, outcomes.blocked_trials(state, current))
                        if not isinstance(uid, str) or uid not in items or not items[uid]["closed"]:
                            raise ValueError("No closed proposal")
                        previous = next(e for e in reversed(state["log"])
                                        if e.get("followup") == uid and e["decision"] == "result")
                        self.record(state, previous, "result", dict(id=uid, note=req.get("note")), now)
                        state["log"][-1]["amendment"] = True
                    elif action == "dismiss_portfolio":
                        state.pop("portfolio", None)
                        state["dismissed_balance"] = state.get("balance_signature")
                    elif action == "dismiss_project":
                        key = req.get("id")
                        live = valid_projects(state.get("projects", {}), current, state.get("suppressed", []))
                        if key not in live:
                            raise ValueError("Stale project")
                        group = live[key]
                        state.setdefault("rejected_groups", []).append(
                            [group.get("links", {}).get(uid, uid) for uid in group["basis"]])
                        state["projects"].pop(key)
                    elif action == "dismiss_thread":
                        key = req.get("id")
                        thread = valid_threads(state.get("ongoing", {}), current).get(key)
                        if not thread:
                            raise ValueError("Outdated thread")
                        # Suppress only this projection. Do not touch source material or tasks.
                        state["suppressed"] = sorted(set(state.get("suppressed", []))
                                                    | {e["id"] for e in thread["events"]})
                        state["ongoing"].pop(key)
                    elif action in ("progress", "result"):
                        tracked = state.get("tracking", {}).get(req.get("id"))
                        if not tracked or resolve(tracked, current, task_index(current)) is None:
                            raise ValueError("Follow-up no longer available")
                        self.record(state, tracked, action, req, now)
                    elif (not card or any(k not in current for k in card["basis"])
                          or card.get("spending_id") and card["spending_id"] != spending_id(state, now)):
                        raise ValueError("Proposal changed")
                    elif req.get("proposal", card.get("proposal")) != card.get("proposal"):
                        raise ValueError("Proposal changed")
                    elif action == "confirm_reminder":
                        if (card.get("scheduled") or stamp >= card["expires"] or stamp < state.get("hidden", 0)):
                            raise ValueError("Not available")
                        task = self.schedule(req, owner, card, now)
                        card["scheduled"] = task["at"]
                        ref = digest([owner, token(task), task["created_at"]])
                        card["reminder_ref"] = ref
                        state["log"].append(dict(decision="scheduled", topic=card["topic"], advice=card["advice"],
                            basis=[*card["basis"], ref], links={**card.get("links", {}), ref: ref},
                            proposal=card["proposal"], spending_id=card.get("spending_id"),
                            at=now.isoformat(timespec="minutes")))
                        state["scan"] = 0
                    elif action == "later" and card:
                        state["log"].append(dict(decision="later", topic=card["topic"], advice=card["advice"],
                            basis=card["basis"], links=card.get("links", {}), proposal=card.get("proposal"),
                            spending_id=card.get("spending_id"), at=now.isoformat(timespec="minutes")))
                        state["hidden"] = stamp + 86400
                    elif action in ("accept", "mute", "correct") and card and card["expires"] > stamp:
                        self.record(state, card, action, req, now)
                    else:
                        raise ValueError()
                else:
                    raise ValueError()
                self.save(path, state)
            result = dict(outcomes_supported=bool(self.lab.research.archive_rag),
                          tree_supported=bool(self.lab.research.archive_rag), voice_follow_supported=True, voice_follow=state.get("voice_follow", False),
                          progress_supported=True, finance_supported=True, draft_supported=True, enabled=state["enabled"], files=state["files"], topics=list(state["topics"].values()),
                          status=state["status"], rev=state["rev"], running=self.running,
                          daily=state.get("daily", False), explore=state.get("explore", False),
                          research=state.get("research", [])[-12:])
            if action == "confirm_reminder":
                result["reminder_saved"] = task["at"]
            card = state.get("card")
            tracking = state.get("tracking")
            threads = state.get("ongoing", {})
            projects = state.get("projects", {})
            if not state["enabled"] or not (card or tracking or threads or projects):
                return result
        rows = self.collect(self.lab, owner, now, state["files"])
        with self.lock:
            if self.load(owner)[1]["rev"] != state["rev"]:
                raise ValueError()
            result["tracking"] = list(tracking_view(state, rows))
            result["ongoing"] = list(ongoing_view(threads, rows))[:32]
            live = valid_projects(projects, rows, state.get("suppressed", []))
            result["projects"] = list(project_view(live, rows, threads, now))[:12]
            view = current_portfolio(state, live, rows, now)
            if view:
                result["portfolio"] = view
            card = current_card(state, rows)
            if card and stamp >= state.get("hidden", 0) and stamp < card["expires"]:
                if (all(uid in rows for uid in card["basis"])
                        and (not card.get("spending_id") or card["spending_id"] == spending_id(state, now))):
                    result["card"] = {k: v for k, v in card.items() if k not in ("links", "spending_id", "reminder_ref", "time_sensitive")}
                    result["card"]["delivery"] = state.get("receipts", {}).get(card.get("proposal"), {})
            return result

    def record(self, state, card, action, req, now):
        def line(text):
            if not isinstance(text, str):
                raise ValueError()
            return " ".join(text.splitlines()).strip()

        note = line(req.get("note", ""))
        item = {k: card[k] for k in ("topic", "advice", "check", "basis")}
        if card.get("proposal"):
            item["proposal"] = card["proposal"]
        if card.get("spending_id"):
            item["spending_id"] = card["spending_id"]
        if action == "accept":
            item["followup"] = secrets.token_hex(12)
        if action in ("progress", "result"):
            # Keep explicit answers separate. Do not infer a result from task completion.
            labels = {"attempt": "实际做法", "effect": "效果", "preference": "个人感受", "next": "下一步"}
            raw = req.get("experience", {})
            if type(raw) is not dict or not raw.keys() <= labels.keys():
                raise ValueError()
            fields = {k: line(v) for k, v in raw.items()}
            if not all(clean(v) and len(v) <= 900 for v in fields.values()):
                raise ValueError()
            if fields:
                note = " ｜ ".join(f"{labels[k]}　{fields[k]}" for k in labels if k in fields)
            item.update(experience=fields, accepted_at=card.get("accepted_at", card.get("at")), followup=req["id"])
        if action in ("correct", "progress", "result") and (not clean(note) or len(note) > 900):
            raise ValueError()
        item.update(decision=action, user=note, at=now.isoformat(timespec="minutes"),
                    links=card.get("links", {}))
        if action == "accept" and card.get("reminder_ref"):
            ref = card["reminder_ref"]
            item.update(basis=[*item["basis"], ref], links={**item["links"], ref: ref})
        state["log"].append(item)
        if action in ("progress", "result"):
            state.get("reflections", {}).pop(req["id"], None)
            state.get("outcome_signals", {}).pop(req["id"], None)
        if action == "accept":
            state.setdefault("tracking", {})[item["followup"]] = item
        if action == "result":
            state.get("tracking", {}).pop(req["id"], None)
        elif action != "progress":
            state.pop("card")
            state.pop("hidden", None)
        state.update(status="pending", scan=0, due=0 if action in ("correct", "progress", "result") else state["due"])

    def commit(self, owner, rev, **changes):
        with self.lock:
            path, state = self.load(owner)
            if state["rev"] != rev or not state["enabled"]:
                return False
            state.update(changes)
            self.save(path, state)
            return True

    def reserve_comparison(self, owner, rev, day):
        # Reserve before network I/O. Even a timeout, interrupt or restart consumes this slot.
        with self.lock:
            path, current = self.load(owner)
            if (not current["enabled"] or current["rev"] != rev
                    or current.get("comparison_day") == day):
                raise PermissionError()
            current["comparison_day"] = day
            self.save(path, current)
            return current["rev"]

    async def cycle(self, now):
        lab = self.lab
        owner = owner_id(lab.phone)
        with self.lock:
            _, state = self.load(owner)
        stamp = now.timestamp()
        if not state["enabled"] or stamp < max(state.get("hidden", 0), min(state["scan"], state["due"])):
            return
        rev = state["rev"]
        spending = spending_summary(state, now)
        budget = spending_id(state, now)

        def check():
            with self.lock:
                if (self.load(owner)[1]["rev"] != rev or not lab.research.archive_rag
                        or spending and dt.date.today().isoformat() > spending["until"]):
                    raise PermissionError()

        async def guard():
            await asyncio.to_thread(check)
            if unavailable(lab):
                # Do not compete with active conversations or updates.
                raise InterruptedError()
            latest = await asyncio.to_thread(self.collect, lab, owner, dt.datetime.now(), state["files"])
            if any(latest.get(k) != entry for k, entry in rows.items()):
                raise InterruptedError()
            await asyncio.to_thread(check)

        try:
            rows = await asyncio.to_thread(self.collect, lab, owner, now, state["files"])
            fingerprint = digest(rows)
            due_research = research_due(state, now)
            cadence = review_scope(state, now)
            same = fingerprint == state.get("fingerprint")
            # Absent changes, let a scheduled follow-up, weekly/monthly pass or public
            # research wake us. Merely reaching a polling interval isn't a reason to pay.
            if not rows or (not due_research and cadence == "日常" and stamp < state["due"] and same):
                if not rows:
                    self.commit(owner, rev, status="empty", card=None, archive={}, notes={},
                                reflections={}, outcome_signals={}, seen=[], ongoing={}, projects={},
                                portfolio=None, balance_ids=[], balance_signature=None,
                                scan=stamp+1800, due=stamp+1800)
                else:
                    active = state.get("card")
                    if active and active["expires"] <= stamp:
                        active = None
                    self.commit(owner, rev, scan=stamp+1800, card=active,
                                status="ready" if active else "quiet")
                return
            if not lab.key:
                raise ValueError("No service")
            past = history(state, rows)
            seen = set(state.get("seen", ()))
            notes = dict(state.get("notes", {})) if seen <= rows.keys() else {}
            ongoing = valid_threads(state.get("ongoing", {}), rows)
            suppressed = set(state.get("suppressed", []))
            projects = projects_for_review(state.get("projects", {}), rows, suppressed)
            archive = state.get("archive", {})
            selection = {}
            today = now.date().isoformat()
            audit = list(state.get("research", []))
            recent = [r["topic"] for r in audit[-30:]]

            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=150)) as client:
                model = self.provider(lab, client, guard)
                items = outcomes.trials(past, outcomes.blocked_trials(state, rows))
                signals = outcomes.signals_for(items, rows, state.get("outcome_signals", {}))
                reflections = await outcomes.reflect(model, past, state.get("reflections", {}), clean, items)
                card, delay = await asyncio.wait_for(
                    deliberate(model, now, rows, past, state["topics"], due=due_research,
                               trials=items, signals=signals,
                               recent=recent, audit=audit, cadence=cadence, notes=notes, archive=archive,
                               changed=rows.keys() - seen if "ongoing" in state else None, ongoing=ongoing,
                               suppressed=suppressed, projects=projects,
                               rejected=state.get("rejected_groups", []), selection=selection, spending=spending,
                               spending_past=history(state, rows, budget) if budget else None), 1200)
                projects = {k: p for k, p in projects.items() if not p.get("pending")}
                prior = [k for k in state.get("balance_ids", []) if k in rows and k not in suppressed]
                focus = list(dict.fromkeys(selection.get("ids", []) + prior))[:16]
                signature = portfolio_basis(projects, rows, focus, budget)
                saved = state.get("portfolio")
                different = signature != state.get("balance_signature")
                urgent = selection.get("changed") and not same
                if different or urgent or not current_portfolio(state, projects, rows, now):
                    saved = None
                wanted = (different or cadence != "日常" or urgent or state.get("balance_pending"))
                eligible = (len(projects) >= 2 and signature != state.get("dismissed_balance")
                            and wanted)
                pending = eligible and state.get("comparison_day") == today
                if eligible and not pending:
                    context = portfolio_context(projects, rows, focus, now)
                    if spending:
                        context["spending"] = spending
                    rev = self.reserve_comparison(owner, rev, today)
                    try:
                        raw = await asyncio.wait_for(model.ask(PORTFOLIO, context), 120)
                        view = checked_portfolio(raw, context)
                        saved = dict(basis=signature, view=view) if view else None
                    except (InterruptedError, PermissionError):
                        raise
                    except (ValueError, TypeError, KeyError, OSError, asyncio.TimeoutError, aiohttp.ClientError):
                        # Do not discard the regular review or retry a paid ranking in a loop.
                        saved = None
            await asyncio.to_thread(check)
            current = await asyncio.to_thread(self.collect, lab, owner, dt.datetime.now(), state["files"])
            if digest(current) != fingerprint:
                self.commit(owner, rev, status="pending", card=None, scan=stamp+300, due=stamp+300)
                return
            due = stamp + delay * 3600
            if pending:
                tomorrow = dt.datetime.combine(now.date() + dt.timedelta(days=1), dt.time())
                due = min(due, tomorrow.timestamp())
            reviews = dict(state.get("reviews") or {"week": today, "month": today})
            if cadence != "日常":
                reviews["week"] = today
            if cadence.startswith("月"):
                reviews["month"] = today
            if card:
                if card.pop("private_spending", False):
                    card["spending_id"] = budget
                basis = [p["id"] for p in card["proof"] if p["id"] in rows]
                links = {uid: rows[uid]["task"]["ref"] for uid in basis if "task" in rows[uid]}
                card.update(proposal=secrets.token_hex(12), basis=basis, links=links, expires=stamp+card.pop("valid")*3600,
                            created=now.isoformat(timespec="minutes"))
                if any(i["decision"] == "mute" and i["topic"] == card["topic"] for i in state["log"]):
                    card = None
            # Persist an offer once, including expired ones, so it cannot recur
            # as a fresh discovery every time the review timer fires.
            log = state["log"]
            if card:
                log.append(dict(topic=card["topic"], advice=card["advice"], decision="offered",
                                proposal=card["proposal"], expires=card["expires"], announce=card.get("announce", False),
                                basis=card["basis"], links=card["links"], at=card["created"],
                                spending_id=card.get("spending_id")))
            # Preserve an unread page suggestion on an unchanged quiet review.
            previous = state.get("card")
            if (not card and same and previous and not previous.get("time_sensitive") and previous.get("announce") is False
                    and (not previous.get("spending_id") or previous["spending_id"] == budget)
                    and stamp < previous["expires"] and not due_research
                    and state["status"] == "ready" and all(k in rows for k in previous["basis"])):
                card = previous
            self.commit(owner, rev, status="ready" if card else "quiet", card=card, due=due,
                        scan=stamp+1800, fingerprint=fingerprint, log=log, research=audit[-100:],
                        reflections=reflections, outcome_signals=signals,
                        reviews=reviews, notes=notes, archive=archive, seen=list(rows), ongoing=ongoing, projects=projects,
                        portfolio=saved, balance_ids=focus, balance_signature=signature,
                        balance_pending=pending)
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
