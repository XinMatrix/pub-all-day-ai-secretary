"""Opt-in bridge from the real local archive to the evidence-first RAG.

Only the paired owner's DayBook entries, attributed MemoryStore items and
attributed Planner reminders are read.  Everything stays on this PC: no cloud
client, model API, network or tool runtime is imported or called.  The module
is read-only; it never edits, confirms, deletes or sends anything.

The production default is unchanged: ``Research`` only calls this bridge when
``archive_rag`` is explicitly enabled (``--archive-rag``).  The bridge is
deliberately small: it re-builds a bounded in-memory snapshot per question and
uses the same second-read fingerprint check as ``archive_rag``.

Structured requests use window() or semantic search. The phrase router
remains available for explicit offline commands and legacy queries.
"""

from __future__ import annotations

import datetime as dt
import re
from contextlib import closing

from archive_rag import ArchiveRag, ArchiveRecord, EvidenceItem, Grant, Result
from day_book import DayBook, MEALS, overview
from hybrid_memory import KINDS
from planner import token as task_token
from web_answer import SECRET, UNTRUSTED


def _recap_candidates(records, limit):
    """Limit display size only after value review. No content scoring here."""
    pool = [row for row in records if not UNTRUSTED.search(row.text)]
    if limit <= 1:
        return pool[-1:] if limit else []
    if len(pool) <= limit:
        return pool
    return [pool[round(i * (len(pool) - 1) / (limit - 1))] for i in range(limit)]

_STATE = {"安排": "confirmed", "待定": "tentative", "取消": "cancelled", "待确认": "tentative"}

# Query router.  Only these well-known local phrasings are handled directly;
# everything else keeps the archive_rag rules.  None of these add model calls.
_DAY_OFFSETS = {"今天": 0, "今日": 0, "今晚": 0, "今早": 0, "昨天": -1, "昨日": -1, "昨晚": -1, "前天": -2}
_DAY_PREFIX = r"(?:今天|今日|今晚|今早|昨天|昨日|昨晚|前天)"
# Future days are only meaningful for plans/tasks (you can ask what is
# scheduled tomorrow); diary/said/meal/promise questions stay past/today only.
_FUTURE_OFFSETS = {"明天": 1, "明日": 1, "后天": 2}
_FUTURE_PREFIX = r"(?:明天|明日|后天)"
_PLAN = re.compile(
    r"^(?:我|我们)?" + _DAY_PREFIX + r"?\s*(?:一天|整天)?\s*(?:我|我们)?\s*(?:都|还)?(?:有|安排了|安排)?(?:哪些|什么|啥)?\s*"
    r"(?:安排|计划|日程|行程|事要做|要做的事|要做的事情)(?:来着|啊|呀|呢|吗)?$"
)
_AGENDA = re.compile(
    r"^(?:我|我们)?" + _DAY_PREFIX + r"?\s*(?:我|我们)?\s*(?:都|还)?(?:有|安排了|安排)?(?:哪些|什么|啥)?\s*"
    r"(?:待办|任务|提醒|待办事项|提醒事项|承诺|答应的事)(?:来着|啊|呀|呢|吗)?$"
)
_DIARY = re.compile(
    r"^(?:我)?" + _DAY_PREFIX + r"?\s*(?:我|我们)?\s*(?:的)?\s*(?:语音)?(?:日记|日记简介|日记概览|今日简介|日记总结)(?:是什么|来着|呢|吗)?$"
)
_SAID = re.compile(
    r"^(?:我)?(?:今天|今日|昨天|昨日|前天|刚才|刚刚|最近)?\s*(?:我)?\s*(?:都)?(?:说|讲|提到|记下)了?(?:些)?(?:什么|啥|哪些)(?:来着|啊|呀|呢|吗)?$"
)
_POLITE = re.compile(r"^(?:请问|麻烦你|帮我|帮忙|你帮我|给我|查一下|查查|看看|看一下|告诉我)+")
_PLAN_SUFFIX = re.compile(r"(?:是什么|有什么安排|怎么安排)$")
_MEAL = re.compile(
    r"^(?:我|我们)?(?P<day>今天|今日|今晚|今早|昨天|昨日|昨晚|前天)?\s*(?:我们|我)?\s*"
    r"(?P<slot>早上|早饭|早餐|中午|午饭|午餐|晚上|晚饭|晚餐)?\s*(?:我们|我)?\s*"
    r"(?:说好|定好|要|准备|打算|想|决定|是|到底){0,3}吃(?:了|点|的|的是|了点|的到底是)?"
    r"(?:什么|啥)(?:来着|啊|呀|呢|好)?$"
)
_PROMISE = re.compile(
    r"^(?:我)?(?:今天|今日|昨天|昨日|前天)?\s*(?:我)?\s*(?:答应|承诺|保证|说好)(?:过|了)?"
    r"(?:什么|啥|哪些|的事)?(?:来着|啊|呀|呢)?$"
)
_DID = re.compile(
    r"^(?:我)?(?:今天|今日|昨天|昨日|前天)?\s*(?:都)?(?:干|做|忙)了?(?:些)?(?:什么|啥|哪些)(?:来着|啊|呀|呢)?$"
)
_PLAN_FUTURE = re.compile(
    r"^(?:我|我们)?" + _FUTURE_PREFIX + r"\s*(?:一天|整天)?\s*(?:我|我们)?\s*(?:都|还)?(?:有|安排了|安排)?(?:哪些|什么|啥)?\s*"
    r"(?:安排|计划|日程|行程|事要做|要做的事|要做的事情|事|事情|做什么|干什么|要做什么|要干什么)(?:是什么|来着|啊|呀|呢|吗)?$"
)
_AGENDA_FUTURE = re.compile(
    r"^(?:我|我们)?" + _FUTURE_PREFIX + r"\s*(?:我|我们)?\s*(?:都|还)?(?:有|安排了|安排)?(?:哪些|什么|啥)?\s*"
    r"(?:待办|任务|提醒|待办事项|提醒事项|承诺|答应的事|要做的事)(?:来着|啊|呀|呢|吗)?$"
)
_MEAL_SLOTS = {"早上": "早餐", "早饭": "早餐", "早餐": "早餐", "中午": "午餐", "午饭": "午餐",
               "午餐": "午餐", "晚上": "晚餐", "晚饭": "晚餐", "晚餐": "晚餐", "今晚": "晚餐", "今早": "早餐"}

# Explicit dates: "12月24日…" / "2026年12月24日…" / "上周五…" / "星期三…".
_WEEK = {"一": 0, "二": 1, "三": 2, "四": 3, "五": 4, "六": 5, "日": 6, "天": 6}
_EXPLICIT_MD = re.compile(r"^(?:(\d{4})年)?(\d{1,2})月(\d{1,2})[日号]")
_EXPLICIT_YMD = re.compile(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})")
_EXPLICIT_WEEK = re.compile(r"^(上|这|本|下)?(?:周|星期)([一二三四五六日天])")
_BARE_PLAN = re.compile(r"^(?:的)?(?:事|事情|计划|安排|日程|日记|日记简介)(?:是什么|有什么安排|怎么安排)?$")

# Week windows: "这周有什么安排" / "下周有哪些待办" / "上周做了什么".
_WEEK_WORDS = {"上周": -1, "这周": 0, "本周": 0, "下周": 1}
_WEEK_PREFIX = re.compile(r"^(上周|这周|本周|下周)")
_WEEK_BARE = re.compile(r"^(?:的)?(?:事|事情|计划|安排|日程|事要做|要做的事|要做的事情)(?:是什么|有什么安排|怎么安排)?$")


def _week_range(q, now):
    """Return ``(start_date, end_date, label, rest)`` for a week question, else None."""
    m = _WEEK_PREFIX.match(q)
    if not m:
        return None
    rest = q[m.end():].lstrip("的")
    if not rest:
        return None
    if any(p.match(rest) for p in (_PLAN, _AGENDA, _PLAN_FUTURE, _AGENDA_FUTURE, _DID, _SAID)) or _WEEK_BARE.match(rest):
        today = now.date()
        monday = today - dt.timedelta(days=today.weekday())
        start = monday + dt.timedelta(days=7 * _WEEK_WORDS[m.group(1)])
        label = m.group(1)
        return start, start + dt.timedelta(days=7), label, rest
    return None

# Time-of-day narrowing: "今天上午有什么安排" / "昨天下午做了什么" / "明天晚上有什么安排".
_PERIOD_WINDOWS = {"上午": (5, 12), "早上": (5, 10), "早晨": (5, 10), "中午": (11, 14), "下午": (12, 18),
                   "傍晚": (17, 20), "晚上": (18, 24), "夜里": (20, 24), "凌晨": (0, 6)}
_PERIOD_PREFIX = re.compile(
    r"^(?:(?:今天|今日|昨天|昨日|前天|明天|明日|后天))?\s*"
    r"(?P<period>上午|早上|早晨|中午|下午|傍晚|晚上|夜里|凌晨)"
)


def _period_form(rest):
    """True when ``rest`` is a day form that a time-of-day window can narrow."""
    return bool(rest) and any(
        p.match(rest) for p in (_PLAN, _PLAN_FUTURE, _AGENDA, _AGENDA_FUTURE, _SAID, _DID, _PROMISE)
    )


def _limit_period(records, window):
    """Keep only records whose local time falls in ``window`` (start_hour, end_hour)."""
    if not window:
        return records
    start, end = window
    kept = []
    for r in records:
        when = r.due if r.kind == "task" else r.at
        if when is not None and start <= when.hour < end:
            kept.append(r)
    return kept


def _explicit_date(q, now):
    """Return ``(date, label, rest)`` when the question names a date, else None."""
    m = _EXPLICIT_MD.match(q) or _EXPLICIT_YMD.match(q)
    if m:
        year = int(m.group(1)) if m.group(1) else now.year
        try:
            date = dt.date(year, int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
        label = f"{date.month}月{date.day}日"
        return date, label, q[m.end():]
    m = _EXPLICIT_WEEK.match(q)
    if m:
        today = now.date()
        monday = today - dt.timedelta(days=today.weekday())
        delta = {"上": -7, "下": 7}.get(m.group(1) or "", 0)
        date = monday + dt.timedelta(days=delta + _WEEK[m.group(2)])
        return date, f"{date.month}月{date.day}日", q[m.end():]
    return None


def _day_form(q, *, past=False):
    """True when ``q`` (date prefix already stripped) is a day-plan/diary/said/task form."""
    if any(p.match(q) for p in (_PLAN, _AGENDA, _DIARY, _SAID, _PROMISE, _DID, _PLAN_FUTURE, _AGENDA_FUTURE)):
        return True
    if _BARE_PLAN.match(q):
        return True
    if _MEAL.match(q):
        return _meal_is_past(q) or past
    pm = _PERIOD_PREFIX.match(q)
    if pm and _period_form(q[pm.end():]):
        return True
    return False


def _explicit_day_rest(q, now):
    """Rest of an explicit-date question, or None if it is not a local day form.

    A future date only accepts plan/task forms ("12月27日有什么安排"); diary,
    said, meal and promise questions for a future date stay on the normal path.
    """
    found = _explicit_date(q, now)
    if found is None:
        return None
    date, _label, rest = found
    if not rest:
        return None
    if date > now.date():
        if _PLAN.match(rest) or _PLAN_FUTURE.match(rest) or _AGENDA.match(rest) or _AGENDA_FUTURE.match(rest):
            return rest
        if _BARE_PLAN.match(rest) and not any(w in rest for w in ("日记",)):
            return rest
        return None
    if _day_form(rest, past=date < now.date()):
        return rest
    return None


def _clean(question):
    q = re.sub(r"[\s，,。！？!?、]+", "", question or "").replace("马斯克", "")
    q = _POLITE.sub("", q)
    return q


def _day_plan_alias(q):
    """'今天的事' / '今天的计划是什么' etc. are plan questions too."""
    return bool(re.fullmatch(_DAY_PREFIX + r"(?:的)?(?:事|事情|计划|安排|日程|日记)(?:是什么|有什么安排|怎么安排)?", q)
                or re.fullmatch(_FUTURE_PREFIX + r"(?:的)?(?:事|事情|计划|安排|日程|事要做|要做的事)(?:是什么|有什么安排|怎么安排)?", q))


def _meal_is_past(q):
    """Only past-tense meal questions ("吃了什么"/"昨晚吃什么") are local lookups.

    "今天中午吃什么" without a past marker is a request for a suggestion and
    must keep going to the normal assistant, not to the archive lookup.
    """
    m = _MEAL.match(q)
    if not m:
        return False
    dayword = m.group("day") or ""
    if dayword in ("昨天", "昨日", "昨晚", "前天"):
        return True
    return bool(re.search(r"吃了|吃的|吃过|来着|的什么|了什么", q))


def is_day_question(question):
    """True for the small set of day-plan/diary/said/task questions.

    Also accepts an explicit date prefix ("12月24日有什么安排", "上周五说了什么",
    "2026-12-24 日记") when the rest is one of the same day forms.
    """
    q = _clean(question)
    if not q:
        return False
    if any(p.match(q) for p in (_PLAN, _AGENDA, _DIARY, _SAID, _PROMISE, _DID, _PLAN_FUTURE, _AGENDA_FUTURE)):
        return True
    pm = _PERIOD_PREFIX.match(q)
    if pm and _period_form(q[pm.end():]):
        return True
    if _MEAL.match(q):
        return _meal_is_past(q)
    if _explicit_day_rest(q, dt.datetime.combine(dt.date.today(), dt.time.min)) is not None:
        return True
    if _week_range(q, dt.datetime.combine(dt.date.today(), dt.time.min)) is not None:
        return True
    return _day_plan_alias(q)


class ArchiveBridge:
    """Read the paired phone's local records and answer with bounded evidence."""

    def __init__(self, lab, owner, *, days=7, encoder=None, max_evidence=3):
        if not owner:
            raise ValueError("Missing owner")
        if not isinstance(days, int) or not 1 <= days <= 180:
            raise ValueError("days must be within 1..180")
        self.lab = lab
        self.owner = owner
        self.days = days
        self.encoder = encoder
        self.max_evidence = max_evidence
        self._tz = dt.datetime.now().astimezone().tzinfo
        self._now = None
        self._records = {}
        self._period_window = None
        self._week_window = None

    # -- record builders (also used by the authoritative reader) -----------
    def _voice(self, day, entry, raw, *, speech=False):
        # Passive clips attributed to a different speaker also use 提问.
        # A question may be quoted in a recap, never used as a factual claim.
        if entry.title == "未提取" or (entry.kind == "提问" and not (speech and entry.source == "对话")):
            return None
        raw = entry.evidence(raw)
        if not raw:
            return None
        at = dt.datetime.combine(day, dt.time.fromisoformat(entry.stamp))
        series = f"meal/{day.isoformat()}/{entry.topic}" if entry.topic in MEALS.values() else ""
        return ArchiveRecord(
            id=f"voice-{day:%Y%m%d}-{entry.uid}",
            kind="voice",
            owner=self.owner,
            at=at,
            text=raw,
            state=_STATE.get(entry.kind, "observed"),
            revision=1,
            series=series,
            tags=entry.excerpt or " ".join((entry.topic, entry.title, entry.tags)),
            said_at=at,
            locator=f"voice/{day.isoformat()}/{entry.uid}",
        )

    def _diary(self, day, entries):
        return ArchiveRecord(
            id=f"diary-{day:%Y%m%d}",
            kind="diary",
            owner=self.owner,
            at=dt.datetime.combine(day, dt.time.min),
            text=overview(entries),
            state="observed",
            revision=1,
            tags="",
            locator=f"diary/{day.isoformat()}",
        )

    def _memory(self, item):
        confirmed = dt.datetime.fromtimestamp(item["confirmed"] / 1000, self._tz).replace(tzinfo=None)
        return ArchiveRecord(
            id="memory-" + item["id"],
            kind="memory",
            owner=self.owner,
            at=confirmed,
            text=item["text"],
            state="confirmed",
            revision=item["revision"],
            tags="",
            locator="memory/" + item["id"],
        )

    def _task(self, item, state, now):
        t = task_token(item)
        done = t in state["closed"]
        later = state["later"].get(t)
        due = dt.datetime.fromisoformat(later) if later else dt.datetime.fromisoformat(item["at"])
        # Planner stores only the reminder time (its ``at``), not a creation
        # time.  Use the earlier of due and the query time as the record time so
        # a future reminder is visible now; the real due time stays in ``due``.
        at = min(due, now)
        return ArchiveRecord(
            id="task-" + item["id"],
            kind="task",
            owner=self.owner,
            at=at,
            text=item["text"],
            state="done" if done else ("tentative" if item.get("candidate") else "open"),
            revision=1,
            tags="",
            due=due,
            locator="task/" + item["id"],
        )

    # -- snapshot and authoritative re-read --------------------------------
    @staticmethod
    def _extra_dates(question, now):
        """Dates named explicitly outside the normal lookback window.

        A single explicit date (e.g. "12月18日") or every day of a named week
        ("上周…"/"这周…"/"下周…") may fall outside the default 7-day lookback;
        each is still bounded to the last 180 days.
        """
        try:
            q = _clean(question)
            found = _explicit_date(q, now)
            if found is not None:
                return [found[0]]
            week = _week_range(q, now)
            if week is not None:
                start, end, _label, _rest = week
                return [start + dt.timedelta(days=i) for i in range((end - start).days)]
        except Exception:
            pass
        return []

    def _load(self, now, extra_dates=(), *, only_dates=None, speech=False):
        records = {}
        day = self.lab.day
        if day:
            remaining = 240
            dates = ([now.date() - dt.timedelta(days=i) for i in range(self.days)]
                     if only_dates is None else only_dates)
            # An explicit dated question ("上周五…", "12月18日…") may reach one
            # day outside the normal lookback window; load at most that one day.
            for extra in extra_dates:
                if extra not in dates and 0 <= (now.date() - extra).days <= 180:
                    dates.append(extra)
            for date in dates:
                if remaining <= 0:
                    break
                with day.lock:
                    path = day.path(date)
                    # DayBook is keyed by the paired phone.  A different owner
                    # has no DayBook records; never read another owner's files.
                    if path.parent.name != self.owner:
                        break
                    entries, start = DayBook.directory(path)
                entries = [e for e in entries if e.useful]
                if not entries:
                    continue
                selected = entries[-remaining:]
                remaining -= len(selected)
                summary = self._diary(date, entries)
                if not SECRET.search(summary.text):
                    records[summary.id] = summary
                for entry in selected:
                    raw = DayBook.original(path, start, entry)
                    if SECRET.search(raw):
                        continue
                    record = self._voice(date, entry, raw, speech=speech)
                    if record:
                        records[record.id] = record
        if speech:
            return records
        memory = self.lab.memory
        if memory:
            for item in memory.scoped(self.owner, 80):
                if SECRET.search(item["text"]):
                    continue
                record = self._memory(item)
                records[record.id] = record
        agent = self.lab.agent
        if agent:
            with agent.lock:
                state = agent.plan.load()
            for item in state["added"][-80:]:
                if item.get("owner") != self.owner or SECRET.search(item["text"]):
                    continue
                record = self._task(item, state, now)
                records[record.id] = record
        return records

    def _read(self, owner, ref, *, speech=False):
        if owner != self.owner:
            return None
        day = self.lab.day
        if ref.startswith("voice-") and day:
            date_text, _, uid = ref[len("voice-") :].partition("-")
            try:
                date = dt.date(int(date_text[:4]), int(date_text[4:6]), int(date_text[6:8]))
            except (ValueError, TypeError):
                return None
            with day.lock:
                path = day.path(date)
                if path.parent.name != self.owner:
                    return None
                entries, start = DayBook.directory(path)
                entry = next((e for e in entries if e.uid == uid), None)
                if entry is None:
                    return None
                raw = DayBook.original(path, start, entry)
            if SECRET.search(raw):
                return None
            return self._voice(date, entry, raw, speech=speech)
        if ref.startswith("diary-") and day:
            date_text = ref[len("diary-") :]
            try:
                date = dt.date(int(date_text[:4]), int(date_text[4:6]), int(date_text[6:8]))
            except (ValueError, TypeError):
                return None
            with day.lock:
                path = day.path(date)
                if path.parent.name != self.owner:
                    return None
                entries, _ = DayBook.directory(path)
            entries = [e for e in entries if e.useful]
            if not entries:
                return None
            summary = self._diary(date, entries)
            return None if SECRET.search(summary.text) else summary
        if ref.startswith("memory-") and self.lab.memory:
            key = ref[len("memory-") :]
            memory = self.lab.memory
            with closing(memory.open()) as conn:
                if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='origins'").fetchone():
                    return None
                row = conn.execute("SELECT owner FROM origins WHERE id=?", (key,)).fetchone()
                if not row or row[0] != self.owner:
                    return None
                obj = memory.fetch(conn, key)
            if not obj or obj.get("deleted"):
                return None
            item = obj["item"]
            if SECRET.search(item["text"]):
                return None
            return self._memory(item)
        if ref.startswith("task-") and self.lab.agent:
            key = ref[len("task-") :]
            with self.lab.agent.lock:
                state = self.lab.agent.plan.load()
            item = next((x for x in state["added"] if x.get("id") == key), None)
            if item is None or item.get("owner") != self.owner or SECRET.search(item["text"]):
                return None
            return self._task(item, state, self._now)
        return None

    # -- natural local questions (real records, no model-written text) ------
    def _day_records(self, date, now, kinds):
        """Records for one local date: voice at time, task at due time.

        When the question narrowed to a time of day ("今天上午…"), only records
        whose local time falls in that window are returned.
        """
        start = dt.datetime.combine(date, dt.time.min)
        end = start + dt.timedelta(days=1)
        found = []
        for r in self._records.values():
            if r.kind not in kinds or r.state == "deleted" or r.owner != self.owner:
                continue
            when = r.due if r.kind == "task" else r.at
            if when is not None and start <= when < end:
                found.append(r)
        window = getattr(self, "_period_window", None)
        if window:
            found = _limit_period(found, window)
        return found

    def _verify(self, records, *, unchanged=False, speech=False):
        evidence = []
        for r in records:
            fresh = self._read(self.owner, r.id, speech=True) if speech else self._read(self.owner, r.id)
            if fresh is None or (unchanged and fresh != r):
                continue
            evidence.append(
                EvidenceItem(
                    ref=fresh.id,
                    kind=fresh.kind,
                    at=fresh.at,
                    said_at=fresh.said_at,
                    due=fresh.due,
                    state=fresh.state,
                    excerpt=" ".join(fresh.text.split())[:120],
                    role="support",
                    locator=fresh.locator,
                    series=fresh.series,
                    revision=fresh.revision,
                )
            )
        return tuple(evidence[: self.max_evidence])

    def window(self, now, view, start, end, slot=None, focus="", exclude_uid=""):
        """Filter by validated local times, without interpreting the user's words."""
        self._now = now
        start, end = map(dt.datetime.fromisoformat, (start, end))
        if not dt.timedelta() < end - start <= dt.timedelta(days=31):
            raise ValueError("Invalid archive interval")
        last = (end - dt.timedelta(microseconds=1)).date()
        days = (last - dt.timedelta(days=i) for i in range((last - start.date()).days + 1))
        dates = [d for d in days if 0 <= (now.date() - d).days <= 180]
        self._records = self._load(now, only_dates=dates if view != "tasks" else [], speech=view == "speech")
        from diary_index import DiaryIndex, describe, key
        dated, indexed = [], set()
        if self.lab.day and view in ("plans", "promises"):
            dated, indexed = DiaryIndex(self.lab.day, self.owner).plans(
                start, end, promises=view == "promises", focus=focus)
        def when(r):
            return r.due if r.kind == "task" else r.at

        def matches(r):
            if r.owner != self.owner or r.state == "deleted" or not when(r):
                return False
            if not start <= when(r) < end:
                return False
            if r.kind == "voice" and r.id.rsplit("-", 1)[-1] in indexed:
                return False
            if focus and key(focus) not in key(r.text):
                return False
            if view == "plans":
                return (r.kind in ("task", "voice") and
                        r.state in ("open", "confirmed", "tentative", "cancelled"))
            if view == "tasks":
                return r.kind == "task" and r.state in ("open", "tentative")
            if view == "diary":
                return r.kind == "diary"
            if r.kind != "voice":
                return False
            if view == "promises":
                return "承诺" in r.tags and r.state != "cancelled"
            if view == "meals":
                return any(s in r.tags for s in ([slot] if slot else MEALS.values()))
            return view in ("speech", "activity")

        records = sorted(filter(matches, self._records.values()), key=lambda r: (when(r), r.id))
        if view in ("plans", "meals"):
            heads = {r.series or r.id: r for r in records}
            records = [r for r in records if heads[r.series or r.id] is r and r.state != "cancelled"]
        if view == "speech":
            records = _recap_candidates([r for r in records if r.at <= now and
                                         r.id.rsplit("-", 1)[-1] != exclude_uid], self.max_evidence)
        elif view not in ("plans", "tasks"):
            records.reverse()
        items = self._verify(records[:self.max_evidence], unchanged=True, speech=view == "speech")
        if dated:
            from diary_semantics import PERIODS
            ordered = [(e.due or e.at, e) for e in items]
            for event in dated:
                stamp = dt.datetime.fromisoformat(event["said"])
                date = dt.date.fromisoformat(event["day"]) if event["day"] else stamp.date()
                clock = event["time"]
                local = (dt.time(PERIODS[clock][0]) if clock in PERIODS else dt.time.fromisoformat(clock))
                evidence = EvidenceItem(ref="voice-" + stamp.strftime("%Y%m%d-") + event["uid"],
                                        kind="voice", at=stamp, said_at=stamp, due=None,
                                        state=event["kind"], excerpt=describe(event),
                                        series="schedule/" + event["series"], locator="voice/" + event["uid"])
                ordered.append((dt.datetime.combine(date, local), evidence))
            items = tuple(e for _, e in sorted(ordered, key=lambda pair: pair[0])[:self.max_evidence])
        if not items:
            return Result("insufficient", "这个时间范围内没有查到可核对的记录。", reason=view)
        title = {"plans": "安排", "tasks": "未完成的待办", "speech": "原话", "activity": "活动记录",
                 "diary": "日记", "promises": "承诺记录", "meals": "用餐记录"}[view]
        lines = []
        for e in items:
            if e.series.startswith("schedule/"):
                prefix = {"add":"", "promise":"承诺，", "tentative":"待定，"}[e.state]
                lines.append(prefix + e.excerpt)
                continue
            at = e.due if e.kind == "task" else e.when()
            state = {"tentative": "待确认，", "open": "待办，", "cancelled": "已取消，"}.get(e.state, "")
            label = "到期" if e.kind == "task" else "记录于"
            lines.append(f"{label}{at:%m月%d日 %H:%M}，{state}{e.excerpt.rstrip('。；; ')}")
        return self._result(items, title + "：" + "；".join(lines) + "。", view)

    def _week_result(self, week, now):
        """Answer a week-range question ("这周有什么安排" / "下周有哪些待办")."""
        start, end, label, rest = week
        records = [
            r for r in self._records.values()
            if r.owner == self.owner and r.state != "deleted" and r.kind in ("voice", "task")
        ]
        def when(r):
            return r.due if r.kind == "task" else r.at
        in_range = [r for r in records if when(r) is not None and start <= when(r).date() < end]
        if _AGENDA.match(rest) or _AGENDA_FUTURE.match(rest):
            tasks = [r for r in in_range if r.kind == "task" and r.state in ("open", "tentative", "done")]
            tasks.sort(key=lambda r: (when(r), r.id))
            items = self._verify(tasks)
            if items:
                parts = []
                for e in items:
                    due = e.due.strftime("%m月%d日 %H:%M") if e.due else ""
                    parts.append(f"{due + '，' if due else ''}{e.excerpt.rstrip('。；; ')}")
                return self._result(items, f"{label}的待办和提醒：" + "；".join(parts) + "。", "week_tasks")
            return self._result((), "", "week_tasks")
        if _DID.match(rest) or _SAID.match(rest):
            # "上周做了什么" / "这周说了什么": all speech in the week, time ordered.
            speech = sorted([r for r in in_range if r.kind == "voice" and r.state != "cancelled"],
                            key=lambda r: (r.at, r.id))
            items = self._verify(speech)
            if items:
                parts = [f"{e.when():%m月%d日 %H:%M} {e.excerpt.rstrip('。；; ')}" for e in items]
                what = "做过的" if _DID.match(rest) else "说过的"
                return self._result(items, f"{label}{what}：" + "；".join(parts) + "。", "week_speech")
            return self._result((), "", "week_speech")
        # Plan questions: explicit plans/tasks, one current head per corrected series.
        plans = [
            r for r in in_range
            if r.kind == "task" or r.state in ("confirmed", "tentative", "open")
        ]
        heads = {}
        for r in plans:
            if not r.series:
                heads[r.id] = r
                continue
            key = (r.at, r.revision, r.id)
            if r.series not in heads or key > (heads[r.series].at, heads[r.series].revision, heads[r.series].id):
                heads[r.series] = r
        planned = sorted(heads.values(), key=lambda r: (when(r), r.id))
        items = self._verify(planned)
        if items:
            parts = []
            for e in items:
                tag = {"tentative": "还没定，", "cancelled": "已取消，", "open": "待办，", "done": "已完成，"}.get(
                    e.state, "")
                when_text = e.when().strftime("%m月%d日 %H:%M") if e.kind == "voice" else (
                    e.due.strftime("%m月%d日 %H:%M") if e.due else "")
                parts.append((tag + (when_text + " " if when_text else "") + e.excerpt.rstrip("。；; ")))
            return self._result(items, f"{label}的安排：" + "；".join(parts) + "。", "week_plan")
        return self._result((), "", "week_plan")

    def _result(self, items, text, reason):
        if not items:
            return Result("insufficient", "这一天没有查到可核对的记录。", reason=reason)
        text = text + "\n" + "\n".join(e.cite() for e in items)
        return Result("answered", text, citations=items, evidence=items, reason=reason)

    def _route(self, question, now):
        """Return a Result for a well-known day/local question, else None."""
        q = _clean(question)
        if not q:
            return None
        self._week_window = None
        has_annotations = bool(self.lab.day and
                               (self.lab.day.path(now).parent / "annotations.d80").is_file())
        week = _week_range(q, now)
        if week is not None:
            if has_annotations and not any(p.match(week[3]) for p in (_AGENDA, _AGENDA_FUTURE, _DID, _SAID)):
                return self.window(now, "plans", week[0].isoformat(), week[1].isoformat())
            return self._week_result(week, now)
        offset = 0
        future = False
        explicit = _explicit_date(q, now)
        if explicit is not None:
            # "12月24日有什么安排" / "上周五说了什么": route the explicit date
            # and evaluate the rest of the sentence with the same day regexes.
            day, label, q = explicit
            future = day > now.date()
            if not q:
                return None
        else:
            m = re.search(_DAY_PREFIX, q)
            if m:
                offset = _DAY_OFFSETS[m[0]]
            else:
                mf = re.search(_FUTURE_PREFIX, q)
                if mf:
                    offset = _FUTURE_OFFSETS[mf[0]]
                    future = True
            day = now.date() + dt.timedelta(days=offset)
            label = {0: "今天", -1: "昨天", -2: "前天", 1: "明天", 2: "后天"}.get(offset, "")
        self._period_window = None
        pm = _PERIOD_PREFIX.match(q)
        if pm and _period_form(q[pm.end():]):
            # "今天上午有什么安排" / "昨天下午做了什么": narrow to that window.
            self._period_window = _PERIOD_WINDOWS[pm.group("period")]
            label = label + pm.group("period")
            q = q[pm.end():]
        meal_dayword = _MEAL.match(q).group("day") if _MEAL.match(q) else None
        if meal_dayword in ("昨晚", "今晚"):
            label = "昨晚" if meal_dayword == "昨晚" else "今晚"
        elif meal_dayword == "今早":
            label = "今早"
        if has_annotations and (_PLAN.match(q) or _PLAN_FUTURE.match(q) or _day_plan_alias(q) or _PROMISE.match(q)):
            midnight = dt.datetime.combine(day, dt.time.min)
            a, b = self._period_window or (0, 24)
            return self.window(now, "promises" if _PROMISE.match(q) else "plans",
                               (midnight + dt.timedelta(hours=a)).isoformat(),
                               (midnight + dt.timedelta(hours=b)).isoformat())
        if _DIARY.match(q):
            items = self._verify(self._day_records(day, now, {"diary"}))
            return self._result(items, f"{label}的日记简介：{items[0].excerpt}" if items else "", "diary_overview")
        if _PLAN.match(q) or _PLAN_FUTURE.match(q) or _day_plan_alias(q):
            records = [
                r
                for r in self._day_records(day, now, {"voice", "task"})
                if r.state in ("confirmed", "tentative", "cancelled", "open")
            ]
            # A corrected meal/plan series has one current arrangement: show
            # only its newest member (older wording is still in the diary/said
            # views and by explicit history lookup).
            heads = {}
            for r in records:
                if not r.series:
                    heads[r.id] = r
                    continue
                key = (r.at, r.revision, r.id)
                if r.series not in heads or key > (heads[r.series].at, heads[r.series].revision, heads[r.series].id):
                    heads[r.series] = r
            records = sorted(heads.values(), key=lambda r: (r.at, r.id))
            items = self._verify(records)
            if items:
                parts = []
                for e in items:
                    tag = {"tentative": "还没定，", "cancelled": "已取消，", "open": "待办，", "done": "已完成，"}.get(
                        e.state, ""
                    )
                    parts.append(tag + e.excerpt.rstrip("。；; "))
                text = f"{label}的安排：" + "；".join(parts) + "。"
                return self._result(items, text, "day_plan")
            # No explicit confirmed/tentative plan: show the day's diary overview
            # (clearly labelled) rather than claiming there is nothing at all.
            # A future day has no diary yet: report no explicit plan instead.
            if not future:
                diary = self._verify(self._day_records(day, now, {"diary"}))
                if diary:
                    text = f"{label}没有明确的安排记录；日记简介：{diary[0].excerpt}"
                    return self._result(diary, text, "day_plan_overview")
            return self._result((), "", "day_plan")
        if _AGENDA.match(q) or _AGENDA_FUTURE.match(q):
            records = [
                r for r in self._day_records(day, now, {"task"}) if r.state in ("open", "tentative", "done")
            ]
            records.sort(key=lambda r: (r.due or r.at, r.id))
            items = self._verify(records)
            if items:
                parts = []
                for e in items:
                    due = e.due.strftime("%m月%d日 %H:%M") if e.due else ""
                    parts.append(f"{due + '，' if due else ''}{e.excerpt.rstrip('。；; ')}")
                text = f"{label}的待办和提醒：" + "；".join(parts) + "。"
            else:
                text = ""
            return self._result(items, text, "day_tasks")
        if _SAID.match(q):
            records = [r for r in self._day_records(day, now, {"voice"}) if r.state != "cancelled"]
            records.sort(key=lambda r: (r.at, r.id))
            items = self._verify(_recap_candidates(records, self.max_evidence), unchanged=True)
            if items:
                parts = [f"{e.when():%H:%M} {e.excerpt.rstrip('。；; ')}" for e in items]
                text = f"{label}说过的：" + "；".join(parts) + "。"
            else:
                text = ""
            return self._result(items, text, "day_said")
        if _MEAL.match(q) and _meal_is_past(q):
            m = _MEAL.match(q)
            dayword = m.group("day") or ""
            slot = _MEAL_SLOTS.get(m.group("slot") or "", "")
            if not slot and dayword in ("昨晚", "今晚"):
                slot = "晚餐"
            if not slot and dayword == "今早":
                slot = "早餐"
            records = [r for r in self._day_records(day, now, {"voice"}) if r.state != "cancelled"]
            if slot:
                records = [r for r in records if slot in (r.tags or "") or slot in (r.text or "")]
            # Prefer the latest revision of a corrected meal series.
            heads = {}
            for r in records:
                if not r.series:
                    heads[r.id] = r
                    continue
                key = (r.at, r.revision, r.id)
                if r.series not in heads or key > (heads[r.series].at, heads[r.series].revision, heads[r.series].id):
                    heads[r.series] = r
            records = sorted(heads.values(), key=lambda r: (r.at, r.id))
            items = self._verify(records)
            if items:
                parts = [f"{e.when():%H:%M} {e.excerpt.rstrip('。；; ')}" for e in items]
                prefix = f"{label}{slot}吃过的：" if slot else f"{label}吃过的："
                text = prefix + "；".join(parts) + "。"
            else:
                text = ""
            return self._result(items, text, "day_meal")
        if _PROMISE.match(q):
            records = [r for r in self._day_records(day, now, {"voice"}) if r.state != "cancelled"]
            # Only records the diary classified as a promise (topic 承诺);
            # ordinary plans, tentative meals and other speech are not promises.
            records = [r for r in records if "承诺" in (r.tags or "")]
            records.sort(key=lambda r: (r.at, r.id))
            items = self._verify(records)
            if items:
                parts = [f"{e.when():%H:%M} {e.excerpt.rstrip('。；; ')}" for e in items]
                text = f"{label}答应过的：" + "；".join(parts) + "。"
            else:
                text = ""
            return self._result(items, text, "day_promise")
        if _DID.match(q):
            records = [r for r in self._day_records(day, now, {"voice"}) if r.state != "cancelled"]
            records.sort(key=lambda r: (r.at, r.id))
            items = self._verify(records)
            if items:
                parts = [f"{e.when():%H:%M} {e.excerpt.rstrip('。；; ')}" for e in items]
                text = f"{label}做过的：" + "；".join(parts) + "。"
            else:
                text = ""
            return self._result(items, text, "day_did")
        return None

    def ask(self, question, now, *, semantic=False):
        """Return an ``archive_rag.Result`` (or None when there is no data)."""
        if not isinstance(question, str) or not question.strip():
            raise ValueError("Missing question")
        if not isinstance(now, dt.datetime) or now.tzinfo is not None:
            raise ValueError("now must be a naive local datetime")
        self._now = now
        self._records = self._load(now, () if semantic else self._extra_dates(question, now))
        routed = None if semantic else self._route(question, now)
        if routed is not None:
            return routed
        if not self._records:
            return None
        grant = Grant.of(self.owner, KINDS, grant_id="archive-bridge")
        rag = ArchiveRag(
            self.owner,
            self._records.values(),
            self.encoder,
            reader=self._read,
            max_evidence=self.max_evidence,
        )
        return rag.ask(question, now, grant)
