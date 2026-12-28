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

    def change(self, row, action, now):
        state = self.load()
        key = token(row)
        if action == "close":
            state["closed"][key] = now.isoformat(timespec="minutes")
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
