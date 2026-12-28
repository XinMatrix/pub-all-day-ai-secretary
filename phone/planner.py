"""A local clock, not a cloud job. All state is scoped to a single desktop profile."""
import datetime as dt
import hashlib
import json
import os
import re
import secrets
from pathlib import Path

from pc_archive import protect, unprotect

DAY = dt.timedelta(days=1)
MINUTES = dt.timedelta(minutes=15)


def token(row):
    # Imported ids may be reused after a replacement. Do not apply stale acknowledgements.
    key = [row.get(k) for k in ("id", "text", "at", "person", "project", "kind")]
    return hashlib.sha256(json.dumps(key).encode()).hexdigest()


def suggestion(row):
    if row["kind"] == "wechat" and row.get("sender") != "me":
        return False
    text = row["text"]
    if row["kind"] not in ("memo", "voice", "wechat") or re.search(
            r"不要|不用|没有|取消|已经|完成了|没答应|不答应|如果|假设|会不会|[？?“”]", text):
        return False
    return bool(re.search(r"我(?:答应|承诺|负责|保证|来处理|会在)|记得要|待办[：:]", text))


class Planner:
    def __init__(self, root):
        self.path = Path(root) / "plan.d80"

    def load(self):
        if self.path.is_file():
            return json.loads(unprotect(self.path.read_bytes()))
        return dict(active=False, added=[], closed={}, later={}, alerted={}, daily="")

    def save(self, state):
        blob = json.dumps(state, ensure_ascii=False).encode()
        tmp = self.path.with_name(secrets.token_hex(12) + ".tmp")
        try:
            tmp.write_bytes(protect(blob))
            if unprotect(tmp.read_bytes()) != blob:
                raise OSError("Cannot verify reminder")
            os.replace(tmp, self.path)
        finally:
            tmp.unlink(missing_ok=True)

    def enable(self, active):
        state = self.load()
        state["active"] = bool(active)
        self.save(state)

    def add(self, text, at, owner=None, *, proposal=None):
        state = self.load()
        row = dict(id=secrets.token_hex(16), kind="task", text=text, at=at.isoformat(timespec="seconds"),
                   done=False, origin="桌面提醒")
        if owner:
            row["owner"]=owner
            if proposal:
                row["proposal"] = proposal
            row["created_at"] = dt.datetime.now().isoformat(timespec="seconds")
        state["added"].append(row)
        self.save(state)
        return row

    def change(self, row, action, now, *, due=None):
        state = self.load()
        key = token(row)
        if action == "close":
            state["closed"][key] = now.isoformat(timespec="minutes")
        elif action == "move":
            if not due or due <= now or due.tzinfo or key in state["closed"]:
                raise ValueError("Invalid deadline")
            state["later"][key] = due.isoformat(timespec="seconds")
        elif action == "later":
            state["later"][key] = (now + MINUTES).isoformat(timespec="seconds")
        elif action == "reopen":
            state["closed"].pop(key, None)
            state["later"].pop(key, None)
        else:
            raise ValueError("Unknown update")
        # Keep changes with the encrypted planner, independent of model availability.
        # Only a task actually owned by this planner can acquire an event trail.
        saved = next((r for r in state["added"] if r.get("owner") and token(r) == key), None)
        if saved:
            event = dict(action=action, at=now.isoformat(timespec="seconds"),
                         due=state["later"].get(key, saved["at"]))
            state.setdefault("task_events", {}).setdefault(saved["owner"], {}).setdefault(key, []).append(event)
        state["alerted"].pop(key, None)
        self.save(state)

    def merge(self, rows):
        state = self.load()
        linked = {r["source_id"] for r in rows if r.get("source_id") and r["kind"] == "task"}
        merged = [dict(r) for r in rows] + state["added"]
        for r in rows:
            snapshot = r.get("snapshot")
            if snapshot and snapshot["kind"] == "calendar":
                event = snapshot["data"]
                when = dt.datetime.fromtimestamp(event["begin"]/1000)
                merged.append(dict(r, kind="calendar", text=event["title"], at=when.isoformat(timespec="minutes"),
                                   origin="手机日历"))
            elif r["id"] not in linked and suggestion(r):
                # A possible promise has no assumed deadline. Offer it for manual review.
                merged.append(dict(r, kind="task", done=False, candidate=True, origin="待核对的承诺"))
        for row in merged:
            if row["kind"] not in ("task", "calendar"):
                continue
            key = token(row)
            if key in state["closed"]:
                row["done"] = True
                row["closed_at"] = state["closed"][key]
            if key in state["later"]:
                row["later"] = state["later"][key]
        return merged

    def check(self, rows, now):
        """Return only counts to the UI. Never put a private title in a popup."""
        state = self.load()
        date = now.date().isoformat()
        daily = bool(state["active"] and now.hour >= 9 and state["daily"] != date)
        if daily:
            state["daily"] = date
        hits = 0
        for r in rows:
            if r["kind"] not in ("task", "calendar") or r.get("done"):
                continue
            if not state["active"] and r.get("origin") != "桌面提醒":
                continue
            when = dt.datetime.fromisoformat(r["at"])
            if "later" in r:
                when = dt.datetime.fromisoformat(r["later"])
            elif r.get("candidate"):
                continue
            elif r["kind"] == "calendar":
                if when.date() < now.date():
                    continue
                when -= MINUTES
            key = token(r)
            if when <= now and key not in state["alerted"]:
                state["alerted"][key] = date
                hits += 1
        if hits or daily:
            state["notice"] = secrets.token_hex(12)
            self.save(state)
        return hits, daily


def agenda(rows, now):
    items = []
    for r in rows:
        if r["kind"] not in ("calendar", "task") or r.get("done"):
            continue
        at = dt.datetime.fromisoformat(r["at"])
        if r["kind"] == "calendar" and at.date() < now.date() and "later" not in r:
            continue
        if "later" in r:
            at = dt.datetime.fromisoformat(r["later"])
            tag = "稍后" if at > now else "到时"
        elif r.get("candidate"):
            tag = "待核对"
        elif r["kind"] == "calendar":
            tag = "日程"
        elif at < now:
            tag = "已逾期"
        else:
            tag = "待办"
        items.append((at, tag, r))
    return sorted(items, key=lambda e: e[0])


def briefing(rows, now):
    items = agenda(rows, now)
    today = now.date()
    today_items = [x for x in items if x[0].date() <= today]
    tomorrow = [x for x in items if x[0].date() == today + DAY]
    finished = [r["text"] for r in rows if r.get("closed_at", "").startswith(today.isoformat())]
    lines = [f"{today:%m 月 %d 日}  ·  逾期 {sum(tag=='已逾期' for _, tag, _ in items)} 项"
             f"  ·  今日已处理 {len(finished)} 项"]
    for at, tag, r in today_items[:8]:
        stamp = "记录于 " if r.get("candidate") and not r.get("later") else ""
        lines.append(f"{tag}  {stamp}{at:%m-%d %H:%M}  {r['text']}")
    if not today_items:
        lines.append("今天没有待处理事项。")
    if finished:
        lines.append("已处理  " + "、".join(finished[:4]))
    if tomorrow:
        lines.append("明天  " + "、".join(f"{at:%H:%M} {r['text']}" for at, _, r in tomorrow[:4]))
    return "\n".join(lines)


class SpokenTasks:
    """One live paired conversation. No model-provided IDs or executable text."""
    def __init__(self):
        self.pending = self.last = None
        self.turn = None

    def begin(self, epoch, clip, speaker):
        if speaker != "self" or self.turn != (epoch, clip-1):
            self.pending = self.last = None
        self.turn = (epoch, clip)
        return dict(confirm=self.pending["op"] if self.pending else "", recent=bool(self.last))

    @staticmethod
    def items(state, owner):
        result = {}
        for row in state["added"]:
            if row.get("owner") != owner or row.get("kind") != "task":
                continue
            key = token(row)
            due = dt.datetime.fromisoformat(state["later"].get(key, row["at"]))
            events = state.get("task_events", {}).get(owner, {}).get(key, [])
            result[row["id"]] = dict(title=row["text"], due=due, done=key in state["closed"],
                                      version=len(events), row=row)
        return result

    @staticmethod
    def when(due):
        period = ("凌晨" if due.hour < 6 else "上午" if due.hour < 12 else
                  "中午" if due.hour == 12 else "下午" if due.hour < 18 else "晚上")
        return f"{due.month}月{due.day}日{period}{due.hour%12 or 12}点" + (f"{due.minute:02d}分" if due.minute else "")

    @staticmethod
    def sounds_like_last(title, last, items):
        # This is a read-only fallback for one known task, never a search
        # across private titles for a new target to edit.
        from conversation import lazy_pinyin
        if not lazy_pinyin or not last or not re.fullmatch(r"[\u3400-\u9fff]{2,120}", title):
            return False
        if items.get(last["row"]["id"]) != last:
            return False
        def contains(row):
            sounds = lazy_pinyin(row["title"])
            return any(sounds[i:i+len(query)] == query for i in range(len(sounds)-len(query)+1))
        query = lazy_pinyin(title)
        return contains(last) and not any(contains(r) for r in items.values() if r != last)

    def handle(self, agent, owner, command, prompt, valid, now=None):
        """Resolve, confirm, commit and read back under the same planner lock."""
        pending, self.pending = self.pending, None
        last, self.last = self.last, None
        if not agent or not owner or not valid():
            return "没连上电脑待办，没做改动。"
        if not isinstance(command, dict):
            return "没听清要办什么，电脑清单没动。"
        op = command.get("op")
        revising = op == "revise"
        if op == "revise" and set(command) == {"op", "at"}:
            if not pending or pending["op"] not in ("add", "move"):
                return "没有等确认的时间，请重新说一下电脑待办。"
            op = pending["op"]
            last = pending["selected"]
            command = dict(command, op=op, title="" if last else pending["title"])
            prompt = pending["title"]
        fields = {"add":{"title","at"}, "move":{"title","at"}, "done":{"title"},
                  "status":{"title"}, "list":set(), "confirm":set(), "decline":set()}
        if not isinstance(op, str) or op not in fields or set(command) != fields[op] | {"op"}:
            return "请再说一下具体事项，电脑清单没动。"
        if op == "decline":
            return "好，没改电脑清单。"
        title = command.get("title", "")
        if (not isinstance(title, str) or title != title.strip() or len(title) > 120
                or any(ord(c) < 32 for c in title) or (op == "add" and not title)):
            return "没听准事项名称，电脑清单没动。"
        if title not in prompt:
            # ASR and the model may disagree on the spelling or word order.
            # Only rebind to the immediately verified row, never to another
            # task by fuzzy search. Any proposed change still needs a readback.
            if not last or op not in ("status", "done", "move") or title not in last["title"]:
                return "没听准事项名称，电脑清单没动。"
            title = ""
        with agent.lock:
            now = now or dt.datetime.now()
            if not valid():
                return None
            plan = agent.plan
            items = self.items(plan.load(), owner)
            if revising and pending["snapshot"] != items:
                return "电脑清单已经变了，请重新交代。"
            if op == "confirm":
                if not pending:
                    return "没有等你确认的电脑待办，没做改动。"
                return self.commit(plan, items, owner, pending, valid, now)
            if op == "list":
                opened = sorted((r for r in items.values() if not r["done"]), key=lambda r:r["due"])
                if not opened:
                    return "电脑上没有未完成的待办。"
                first = opened[0]
                return f"电脑还有{len(opened)}件待办。最早的是{self.when(first['due'])}，{first['title']}。"
            due = None
            if "at" in command:
                try:
                    due = dt.datetime.fromisoformat(command["at"])
                    if (due.tzinfo or command["at"] != due.isoformat(timespec="minutes")
                            or due <= now):
                        raise ValueError()
                except (ValueError, TypeError):
                    return "请说一个还没到的具体时间，电脑清单没动。"
            selected = None
            if op == "add":
                if self.duplicate(items, title, due):
                    return "电脑上已经有同一时间的这条待办了，没重复添加。"
                summary = f"在电脑上加一条，{self.when(due)}，{title}"
            else:
                if title:
                    matches = [r for r in items.values() if title in r["title"]]
                    exact = [r for r in matches if title == r["title"]]
                    matches = exact or matches
                    if not matches and op == "status" and self.sounds_like_last(title, last, items):
                        matches = [last]
                else:
                    matches = [last] if last and items.get(last["row"]["id"]) == last else []
                if not matches:
                    return "没找到对应的电脑待办，请说完整名称。"
                if len(matches)>1:
                    return "有好几条能对上，没改动。请说完整名称，同名的请在合并清单里选。"
                selected, = matches
                title = selected["title"]
                when = self.when(selected["due"])
                if op == "status" or selected["done"]:
                    self.last = selected
                    return f"{title}，电脑清单上已经标为完成。" if selected["done"] else f"{title}定在{when}，还没标为完成。"
                if op == "move":
                    if self.duplicate(items, title, due):
                        return "这个时间已有相同待办，没改动。"
                    summary = f"把电脑待办{title}从{when}改到{self.when(due)}"
                else:
                    summary = f"把{when}这条电脑待办，{title}，标为完成"
            self.pending = dict(op=op, title=title, due=due, selected=selected, snapshot=items)
            return summary + "，确认吗？"

    @staticmethod
    def duplicate(items, title, due):
        return any(not r["done"] and r["title"] == title and r["due"] == due for r in items.values())

    def commit(self, plan, items, owner, pending, valid, now):
        op, due, title = pending["op"], pending["due"], pending["title"]
        if items != pending["snapshot"] or (due and due <= now) or not valid():
            return "清单或时间已经变了，这次没改。请重新交代。"
        if op == "add":
            row = plan.add(title, due, owner)
        else:
            row = pending["selected"]["row"]
            plan.change(row, "close" if op == "done" else "move", now, due=due)
        verified = self.items(plan.load(), owner).get(row["id"])
        if (not verified or verified["title"] != title or verified["done"] != (op == "done")
                or due and verified["due"] != due):
            raise OSError("Cannot verify planner change")
        self.last = verified
        if op == "done":
            return f"已在电脑上把{title}标为完成。"
        return f"{title}，电脑上已{'记到' if op == 'add' else '改到'}{self.when(due)}。"
