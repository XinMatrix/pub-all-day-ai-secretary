"""Paired journal projections. Only original, attributable records are evidence.

The journal and versioned phone notes are the durable log. These disposable
views never write personal data and are rebuilt on repair, removal or re-pair.
"""
from collections import defaultdict, deque
from dataclasses import dataclass
import datetime as dt
import json
import os
import re

from memory_basis import (Evidence, Focus, NEGATIVE, ROLE_END, SITE, WORD, properties,
                          question, relation, reply, role_key, same_sound, title, job_title)
from transcript_polish import repair
from web_answer import SECRET


@dataclass(frozen=True)
class Turn:
    row: Evidence
    # Empty quotes are boundaries (guest, private, excluded or unreadable).
    asking: bool = False
    speaker: str = ""


class Window:
    """The 100 most recent eligible clips, in recording order, not UI pages."""
    def __init__(self):
        self.rows = deque(maxlen=100)
        self.focus = Focus()
        self.anchor = None
        self.ambiguous = False
        self.last_field = ""
        self.last_intro = ""

    def observe(self, turn, wake="", reading=None):
        row = turn.row
        if not row.quote or SECRET.search(row.quote) or turn.speaker not in ("", "self"):
            self.focus, self.anchor = Focus(), None
            self.ambiguous, self.last_intro = False, ""
            return
        if not self.rows or self.rows[-1].row.cite != row.cite:
            self.rows.append(turn)
        text = reading if reading is not None else repair(row.quote.strip().removeprefix(wake).lstrip("，, "))
        if self.focus.at and not 0 <= (row.at - self.focus.at).total_seconds() <= 90:
            self.focus, self.anchor = Focus(), None
            self.ambiguous, self.last_intro = False, ""
        if turn.asking:
            request = parse(text, "", row.at, follow=True)
            old = self.focus.subject
            self.focus.observe(text, row.at, asking=True)
            if request:
                self.last_field = request.field or self.last_field
                self.focus.subject = old if request.who in ("", "他", "她") else request.who
            self.anchor = None  # a question may disambiguate, never prove a fact
            self.last_intro = ""
            self.ambiguous = False
            return
        # Two introductions in a row are not a unique pronoun anchor.
        self.last_field = ""
        previous = self.last_intro
        self.focus.observe(text, row.at)
        pairs = [p for part, _ in self.focus.statements if not NEGATIVE.search(part) and (p := relation(part))]
        self.last_intro = pairs[-1][1] if pairs else ""
        self.ambiguous = len(set(pairs)) > 1 or bool(previous and pairs and previous != self.last_intro)
        if self.ambiguous:
            self.focus.subject = ""
        if not self.focus.subject:
            self.anchor = None
        elif any(not marker and (relation(part) or properties(part)) for part, marker in self.focus.statements):
            self.anchor = row

    def subject(self, when):
        if self.focus.at and 0 <= (when - self.focus.at).total_seconds() <= 90:
            return self.focus.subject
        return ""


@dataclass(frozen=True)
class Fact:
    subject: str
    field: str
    value: str
    row: Evidence
    marker: str = ""
    anchor: Evidence = None
    effective: str = ""
    correction: bool = False
    negative: bool = False


TOPICS = {"职业": "工作", "工作地点": "工作", "工作时长": "工作",
          "身份": "关系", "住处": "居住", "位置": "行踪"}
DURATION = re.compile(r"(?:上班|工作|任职|待|干)(?:了|已有|有)?((?:快|大约|将近)?[零一二两三四五六七八九十百半几多0-9]+(?:个)?(?:多|半)?(?:年|月|周|天)(?:多|半|左右)?)了?$")
EVENT = re.compile(r"(?P<who>" + WORD + r"?)(?P<what>(?:去了|去过|参加了|参加过|完成了|加入了|获得了|毕业于|搬去了|考上了|负责了|参观了|学会了|创办了|做过|当过|入职了|出差到).{1,40})$")
CONTINUE = re.compile(r"^(?:后来|接着|随后|然后|期间|在那里|当时|这次|那次|还)(.+)$")


# Keep the asserted date separate from the timestamp of the recording.
WHEN = re.compile(r"(?:在)?((?:19|20)\d\d年(?:\d{1,2}月(?:\d{1,2}[日号])?)?|前年|去年|今年|上个月|上月|昨天|上周|以前|原来|曾经|之前|过去)")
PAST = {"以前", "原来", "曾经", "之前", "过去"}


def date_key(label, at):
    if not label:
        return ""
    if label in PAST:
        return "以前"
    if label in ("去年", "前年", "今年"):
        return str(at.year - {"今年": 0, "去年": 1, "前年": 2}[label])
    if label in ("上个月", "上月"):
        return (at.date().replace(day=1) - dt.timedelta(days=1)).isoformat()[:7]
    if label == "昨天":
        return (at.date() - dt.timedelta(days=1)).isoformat()
    if label == "上周":
        return (at.date() - dt.timedelta(days=7)).strftime("%G-W%V")
    numbers = list(map(int, re.findall(r"\d+", label)))
    try:
        return dt.date(*(numbers + [1, 1])[:3]).isoformat()[:len(numbers)*3+1]
    except ValueError:
        return "无效"


def reading(raw, at):
    dates = WHEN.findall(raw)
    effective = date_key(dates[0], at) if dates else ""
    if len(dates) > 1 or effective == "无效" or (effective and effective != "以前" and effective > at.date().isoformat()):
        return "", ""
    text = WHEN.sub("", raw)
    text = re.sub(r"^(?:更正一下|更正|纠正一下|记错了|我说错了|不对)[，,：: ]*", "", text)
    text = re.sub(r"(?:现在|后来|目前)?(?:改当了?|转行做了?|改做了?|换成了?)", "职业是", text)
    text = re.sub(r"^(我|本人)(?=(?:现在|目前|最)?(?:喜欢|爱吃|住在|在|是|从事|职业是|担任|搬到))", "自己", text)
    return text, effective


class Episodes:
    """Time-bounded runs per subject and topic. A different thread can resume."""
    def __init__(self):
        self.groups = defaultdict(list)
        self.by_person = defaultdict(list)
        self.by_topic = defaultdict(list)
        self.window = Window()
        self.last_event = None
        self.knowledge = Knowledge()
        self.threads = defaultdict(list)
        self.current_topic = None

    def add(self, fact):
        topic = TOPICS.get(fact.field, fact.field)
        key = fact.subject, topic
        runs = self.groups[key]
        if (not runs or (fact.row.at - runs[-1][-1].row.at).total_seconds() > 600
                or fact.effective and runs[-1][-1].effective != fact.effective):
            runs.append([])
            self.by_person[fact.subject].append(runs[-1])
            self.by_topic[topic].append(runs[-1])
        runs[-1].append(fact)
        self.knowledge.append(fact)
        if fact.field == "经历":
            self.last_event = fact

    def deny(self, part, row, marker, anchor, effective):
        m = re.fullmatch(r"(.+?)(?:已经|现在|目前)?(不再|不是|不叫|不住|不在|不喜欢|离开|已搬走)(.*)", part)
        if not m:
            return
        subject, verb, value = m.groups()
        field = {"不喜欢": "偏好", "不叫": "身份", "不住": "住处",
                 "已搬走": "住处", "离开": "地点", "不在": "地点"}.get(verb, "职业")
        if verb == "不是" and ROLE_END.search(value) and not title(job_title(value.removesuffix("了"))):
            field = "身份"
        self.add(Fact(person_key(subject), field, value, row, marker, anchor, effective=effective, negative=True))

    def thread(self, turn, raw):
        """A named subject can be revisited after an intervening topic."""
        previous = self.current_topic
        self.current_topic = None
        if not raw or turn.asking or SECRET.search(raw) or turn.speaker not in ("", "self"):
            return
        topic = re.match(r"^(?:关于|说到|说回|聊聊|接着说|再说说)([\w·]{2,24})[，,。：: ]", raw)
        if not topic:
            topic = re.match(r"^([\w·]{2,16}?(?:项目|计划|比赛|会议|旅行|活动|课程|方案|展览|实验|订单))(?=的|[，,。：: ]|已经|开始|今天|定在|安排|由)", raw)
        if topic:
            name = topic[1]
        elif previous and re.match(r"^(?:这次|这件事|后来|然后|接着|另外|最后|结果|其中|时间|地点|负责人|预算|费用|日期|参加者|还要|改到|改成)", raw):
            name, at = previous
            if not 0 <= (turn.row.at - at).total_seconds() <= 180:
                return
        else:
            return
        self.current_topic = name, turn.row.at
        self.threads[name].append(turn.row)

    def recall(self, query):
        # Recent-only reads use the actual window, even for topics also found
        # in older episodes. Explicit topic reads can include their continuations.
        if query.when == "刚才":
            selected = [t.row for t in self.window.rows if not t.asking]
            if query.who:
                connected = {r.cite for r in self.threads.get(query.who, ())}
                selected = [r for r in selected if query.who in r.quote or r.cite in connected]
            else:
                selected = selected[-1:]
        else:
            selected = self.threads.get(query.who, [])
        if not selected:
            return reply("最近没有查到对应的原话。", "只查最近一百条。", []) if query.when else None
        rows = selected[-4:]
        return reply("你之前提到过" + "，".join("「"+r.quote[:68]+"」" for r in rows) + "。",
                     "按发言顺序展示相关原话，内容可能包含计划或推测。",
                     [("相关原话", r) for r in rows])

    def consume(self, turn, wake=""):
        raw = repair(turn.row.quote.strip().removeprefix(wake).lstrip("，, "))
        if turn.row.cite.startswith("[voice/"):
            self.thread(turn, raw)
        # Handle a change of tense within one clip without duplicating its UID.
        if (not turn.asking and WHEN.search(raw)
                and not re.search(r"如果|据说|听说|可能|假设|[？?“”「」]|转述|他说|她说", raw)):
            parts = re.split(r"[，,。；;]\s*(?=(?:现在|目前|后来|以前|曾经|去年|今年|(?:19|20)\d\d年|[他她](?:现在|以前|去年)))", raw)
            if len(parts) > 1:
                for part in parts:
                    self.consume_part(turn, part)
                return
        self.consume_part(turn, raw)

    def consume_part(self, turn, raw):
        row = turn.row
        w = self.window
        voice = row.cite.startswith("[voice/")
        if not voice:
            # A saved note can supply direct facts, never a voice antecedent.
            w = Window()
        before = w.subject(row.at)
        anchor = w.anchor if before else None
        text, effective = reading(raw, row.at) if not turn.asking else (raw, "")
        w.observe(turn, reading=text)
        if turn.asking or not row.quote or SECRET.search(row.quote) or turn.speaker not in ("", "self"):
            self.last_event = None
            return
        parts = w.focus.statements
        if not parts:
            self.last_event = None
        for part, marker in parts:
            if NEGATIVE.search(part):
                self.deny(part, row, marker, anchor, effective)
                self.last_event = None
                continue
            pair = relation(part)
            if pair:
                role, name = pair
                self.add(Fact(name, "身份", role_key(role), row, effective=effective, correction=corrected(raw)))
                before, anchor = name, row
                self.last_event = None
                continue
            if before and not marker and re.match(r"^(?:现在|目前|后来)?(?:是|做|当)(?:一名|一位|一个)?[\u3400-\u9fff]+$", part):
                part, marker = before + re.sub(r"^后来", "", part), "省略的主语"
            if before and not marker and re.match(r"^(?:住在|在.{1,15}(?:上班|工作|任职)|是(?:一名|一位)|职业是|工作地点是|从事|担任|喜欢|改做|改当)", part):
                part, marker = before + part, "省略的主语"
            if marker and not before:
                continue
            duration = DURATION.search(part)
            items = list(properties(part))
            if duration and (items or before and re.fullmatch(r"(?:已经|一共|总共|到现在|已)?", part[:duration.start()])):
                subject = items[0][0] if items else before
                items.append((subject, "工作时长", duration[1]))
            if duration and not marker and items and items[0][0] == before and items[0][1] == "工作时长":
                marker = "省略的主语"
            event = EVENT.fullmatch(part)
            continuation = CONTINUE.match(part)
            if continuation and before and self.last_event and before == self.last_event.subject:
                items = [(before, "经历", part)]
                effective = effective or self.last_event.effective
                marker = marker or "省略的主语"
            elif event and not NEGATIVE.search(part):
                items = [(person_key(event["who"]), "经历", event["what"])]
            for person, field, value in items:
                subject = "我" if person == "自己" else role_key(person)
                if subject in ("他", "她", "你", "它") or not subject or re.search("和|或|以及|他们|她们|别人|他说|她说", subject):
                    continue
                if not marker:
                    anchor = row
                self.add(Fact(subject, field, value, row, marker, anchor if marker else None,
                              effective=effective, correction=corrected(raw)))
                before = subject
                if not w.ambiguous:
                    w.focus.subject, w.anchor = subject, anchor
            if not items or items[-1][1] != "经历":
                self.last_event = None


def person_key(text):
    if text in ("我", "本人", "我自己", "自己"):
        return "我"
    return role_key(re.sub(r"^(?:我的?|本人的?)", "", text))


def corrected(text):
    return bool(re.search(r"更正|说错了|纠正|不对[，,]|记错了|改口", text))


def revision(path):
    try:
        stat = path.stat()
        return stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns
    except FileNotFoundError:
        return None


def speakers(owner, date):
    if not os.getenv("SECRETARY_VOICE_PROFILES"):
        return None
    import speaker_memory
    return speaker_memory._link_file(owner, date.isoformat())


def read_day(day, owner, path, date, links):
    import speaker_memory
    excluded = speaker_memory.excluded(owner, date) if links else set()
    entries, start = day.directory(path)
    turns = []
    # One open file per changed day. Check every directory pointer and timestamp.
    with path.open("rb") as stream:
        stream.seek(start)
        for entry in entries:
            stamp, raw = stream.read(entry.size).decode("utf8").split("  ", 1)
            if stamp != entry.stamp:
                raise ValueError("Mismatched time")
            at = dt.datetime.combine(date, dt.time.fromisoformat(stamp))
            label = "excluded" if entry.uid in excluded else ""
            text = entry.evidence(json.loads(raw)) if entry.memorable else ""
            asking = entry.kind == "提问"
            if not label and entry.value in ("raw", "recap"):
                continue
            if (entry.title == "未提取" or SECRET.search(text) or label not in ("", "self")
                    or asking and entry.source != "对话"):
                text = ""
            cite = f"[voice/voice-{date:%Y%m%d}-{entry.uid}@1 · {at:%Y-%m-%d %H:%M:%S}]"
            turns.append(Turn(Evidence(cite, at, text), asking, label))
    return turns


class Layers:
    """Access under DayBook.lock. Invalidate changed days, replay only new turns on append."""
    def __init__(self, owner):
        self.owner = owner
        self.days = {}
        self.turns = []
        self.episodes = Episodes()
        self.notes = None
        self.as_of = None
        self.next_at = None
        self.typed = None

    def verify(self, research, answer):
        """Reopen quoted sources. Do not serve stale excerpts, even on a stat collision."""
        day = research.lab.day
        from speaker_memory import excluded
        cited = answer.get("sources", "")
        selected = {}
        for date_text, uid in re.findall(r"\[voice/voice-(\d{8})-([a-f0-9]{16})@", cited):
            date = dt.date.fromisoformat(date_text)
            path = day.path(date)
            if path.parent.name != self.owner or path not in self.days:
                return False
            if date not in selected:
                entries, start = day.directory(path)
                selected[date] = ({r.uid: r for r in entries}, start, excluded(self.owner, date))
            by_id, start, blocked = selected[date]
            row = by_id.get(uid)
            if not row or not row.memorable or uid in blocked or row.kind == "提问" or row.title == "未提取":
                return False
            original = row.evidence(day.original(path, start, row))
            match = next((t for t in self.days[path][1] if t.row.cite.startswith(
                f"[voice/voice-{date_text}-{uid}@")), None)
            if not match or match.row.quote != original or row.stamp != match.row.at.strftime("%H:%M:%S"):
                return False
        if "[memory/" in cited:
            db = getattr(research.lab.memory, "db", None)
            if db and self.notes[0] != self.note_token(db, research.long_memory):
                return False
        return True

    @staticmethod
    def note_token(db, long_memory):
        return (db, revision(db), revision(db.with_name(db.name + "-wal")), long_memory) if db else None

    def sync(self, research, now, wake):
        day = research.lab.day
        folder = day.path(now).parent
        if folder.name != self.owner:
            raise PermissionError("Pairing changed")
        days = {}
        changed = False
        for path in sorted(folder.glob("????_??_??.txt")):
            if not re.fullmatch(r"\d{4}_\d\d_\d\d\.txt", path.name) or path.is_symlink():
                continue
            date = dt.date.fromisoformat(path.stem.replace("_", "-"))
            if date > now.date() or (not research.long_memory and
                                     (now.date() - date).days >= research.archive_days):
                continue
            links = speakers(self.owner, date)
            stamp = revision(path), (links, revision(links) if links else None)
            cached = self.days.get(path)
            if not cached or cached[0] != stamp:
                changed = True
                cached = stamp, read_day(day, self.owner, path, date, links)
            days[path] = cached
        memory = getattr(research.lab, "memory", None)
        db = getattr(memory, "db", None)
        token = self.note_token(db, research.long_memory)
        if self.notes is None or self.notes[0] != token or (memory and not db):
            items = memory.scoped(self.owner, -1 if research.long_memory else 80) if memory else []
            self.notes = token, items
            changed = True
        if not research.long_memory:
            # Retain the original exception for verified, explicitly indexed
            # facts beyond --archive-days, without widening to nearby clips.
            from diary_index import DiaryIndex
            index = DiaryIndex(day, self.owner)
            index._load()
            extra = []
            for ref in index.current_facts():
                at = dt.datetime.fromisoformat(ref["said"])
                if day.path(at) not in days and at <= now:
                    extra.append(Turn(Evidence(f"[voice/{ref['uid']} · {ref['said']}]", at, index._source(ref))))
            changed = changed or bool(extra) or getattr(self, "has_extra", False)
            self.has_extra = bool(extra)
        else:
            extra = []
        if (not changed and self.as_of and now >= self.as_of and days.keys() == self.days.keys()
                and (not self.next_at or now < self.next_at)):
            return self.episodes
        turns = extra + [t for _, entries in days.values() for t in entries]
        if memory:
            for item in self.notes[1]:
                if item["source"] not in ("manual", "text", "voice", "memo") or SECRET.search(item["text"]):
                    continue
                at = dt.datetime.fromtimestamp(item["confirmed"] / 1000)
                cite = f"[memory/memory-{item['id']}@{item['revision']} · {at:%Y-%m-%d %H:%M:%S}]"
                turns.append(Turn(Evidence(cite, at, item["text"])))
        turns.sort(key=lambda t: t.row.at)
        self.next_at = next((t.row.at for t in turns if t.row.at > now), None)
        if self.next_at:
            turns = [t for t in turns if t.row.at <= now]
        self.days = days
        self.as_of = None
        if turns[:len(self.turns)] != self.turns:
            self.episodes = Episodes()
            self.turns = []
        try:
            for turn in turns[len(self.turns):]:
                self.episodes.consume(turn, wake)
        except Exception:
            self.episodes, self.turns = Episodes(), []
            raise
        self.turns = turns
        self.as_of = now
        return self.episodes


@dataclass(frozen=True)
class Query:
    who: str
    field: str
    when: str = ""
    event_filter: str = ""


def parse(prompt, field, now, *, follow=False):
    if not isinstance(prompt, str) or not 0 < len(prompt) <= 100 or SECRET.search(prompt):
        return None
    raw = re.sub(r"\s+", "", prompt).strip("，,。！？!?")
    if re.search("假如|可能|假设|如果|听说|据说|转述|举例|明天|下周|是不是|为什么|或者|他们|她们", raw):
        return None
    if follow:
        brief = re.fullmatch(r"(?:那么|那)?[，,]?(他|她)?(以前|之前|过去|现在|目前|去年|前年|今年|(?:19|20)\d\d年)呢", raw)
        if brief:
            return Query(brief[1] or "", "", "" if brief[2] in ("现在", "目前") else date_key(brief[2], now))
    recent = re.fullmatch(r"(?:我)?刚才(?:我)?(?:关于|说到|提到)?([\w·]{0,24}?)(?:说了什么|说过什么|聊了什么|说了啥|提到了什么|说的是什么)", raw)
    if recent:
        return Query(recent[1], "原话", "刚才")
    topic = re.fullmatch(r"(?:关于|说到|说回)([\w·]{2,24}?)[，,]?(?:我|我们)?(?:之前|以前)?(?:说了什么|说过什么|聊了什么|提到过什么|有哪些记录)", raw)
    if topic:
        return Query(topic[1], "原话")
    dates = WHEN.findall(raw)
    if len(dates) > 1:
        return None
    when = date_key(dates[0], now) if dates else ""
    raw = WHEN.sub("", raw)
    if re.search(r"(?:变化|变动|历史|变迁|怎么变的|有哪些变化|有什么变化)$", raw):
        when = "历史"
        raw = re.sub(r"(?:有哪些变化|有什么变化|怎么变的|变化|变动|历史|变迁)$", "", raw).rstrip("的")
    raw = re.sub(r"^(?:那么|那|然后|所以)[，,]?(?=[他她])", "", raw)
    if follow:
        raw = re.sub(r"^那[，,]?(?=.{1,8}呢$)", "", raw)
    more = re.fullmatch(r"(.*?)(?:有过什么经历|有哪些经历|做过什么|参加过什么|去过哪里|去过哪儿|的经历|发生了什么|工作了多久|上班多久了|工作多久了|干了多久|工作时长)(?:呢)?", raw)
    if more:
        who = more[1].removesuffix("的")
        kind = "工作时长" if re.search("多久|时长", raw) else "经历"
        if not who and not follow:
            return None
        category = "去过" if "去过" in raw else "参加" if "参加过" in raw else ""
        return Query(person_key(who), kind, when, category)
    if field in ("经历", "事件", "工作时长") and re.fullmatch(WORD, raw):
        return Query(person_key(raw), "经历" if field == "事件" else field, when)
    if when and not question(raw, field, follow=follow):
        history_field = re.fullmatch(r"(.+?)的?(职业|工作|住处|偏好|关系|工作地点|身份|喜好)", raw)
        if history_field:
            return Query(person_key(history_field[1]), {"关系":"身份", "工作":"职业", "喜好":"偏好"}.get(history_field[2], history_field[2]), when)
        raw = re.sub(r"(职业|工作|住处|偏好|关系|工作地点|身份|喜好)$", r"\1是什么", raw)
        raw = raw.replace("偏好是什么", "喜欢什么").replace("关系是什么", "是谁")
    raw = re.sub(r"^我(?=(?:现在|目前)?(?:喜欢什么|在哪|住哪|住在哪|是做什么|做什么|的职业|是什么职业|的偏好)|$)", "自己", raw)
    pair = question(raw, field, follow=follow)
    if not pair:
        return None
    who, kind = pair
    if not follow and who in ("那", "然后", "所以"):
        return None
    return Query("我" if who == "自己" else role_key(who), kind, when)


def evidence(fact):
    rows = [(fact.field + "记录", fact.row)]
    if fact.marker and fact.anchor:
        rows.append(("前文指代", fact.anchor))
    return rows


def stamp(fact):
    return fact.effective or fact.row.at.date().isoformat()


def timeline(facts, query):
    # A retrospective statement is evidence of the past only. A correction is
    # a new version, not proof that the mistaken value used to be true.
    if query.when == "历史":
        return facts
    if query.when and query.when != "以前":
        return [f for f in facts if stamp(f).startswith(query.when)
                or ("-W" in query.when and not f.effective and f.row.at.strftime("%G-W%V") == query.when)]
    if query.when == "以前":
        previous = [f for f in facts if f.effective and not f.negative]
        current = [f for f in facts if not f.effective]
        if len(current) >= 2:
            last = current[-1]
            for old in reversed(current[:-1]):
                if last.correction:
                    last = old
                    continue
                if not old.negative and old.value != last.value:
                    previous.append(old)
                    break
        return sorted(previous, key=lambda f: f.row.at)
    return [f for f in facts if not f.effective or query.field == "经历"]


class Knowledge:
    """Append-only in-memory version chains over the existing encrypted source log."""
    def __init__(self):
        self.versions = defaultdict(list)
        self.identities = {}
        self.retired = {}
        self.reassigned = {}

    def append(self, fact):
        self.versions[fact.subject, fact.field].append(fact)
        if fact.field != "身份" or fact.effective or fact.negative:
            return
        role, name = fact.value, fact.subject
        if fact.correction:
            for pair in list(self.identities):
                if pair[0] == role and pair[1] != name:
                    self.retired[pair[1]] = fact
                    self.reassigned[role] = fact.row.at
                    del self.identities[pair]
        self.identities[role, name] = fact
        self.retired.pop(name, None)

    def answer(self, query, known, episodes):
        if query.field == "原话":
            return episodes.recall(query)
        who, kind = query.who, query.field
        candidates = [pair for pair in self.identities if who in pair]
        role, name = candidates[-1] if candidates else ("", who)
        proof = []
        if candidates:
            related = [f for (r, n), f in self.identities.items() if r == role or n == name]
            if len(related) != 1 or len(known) > 1 or any(p.name != name for p in known):
                return reply("这个称呼或姓名对应不止一个人，你指的是哪一位？",
                             "记录不能唯一确定身份。", [("身份待核对", f.row) for f in related])
            identity = related[0]
            proof.append(("人物关系", identity.row))
        elif who in self.retired:
            return reply("这个名字后来更正过，请确认你想问谁。", "保留原始记录，按更正后的称呼查询。",
                         [("更正", self.retired[who].row)])
        elif who not in episodes.by_person:
            similar = [f for f in self.identities.values() if same_sound(who, f.subject)]
            if similar:
                names = "、".join(f.subject for f in similar[:4])
                return reply(f"你说的是之前提到的{names}吗？名字读音相同，写法不同，请确认一下。",
                             "同音姓名暂时分开保留。", [("同音姓名", f.row) for f in similar])
            return None
        elif len(known) > 1:
            return reply("你指的是哪一位？", "同名人物需要核实。", [])
        subjects = {name, role} - {""}

        def versions(field):
            rows = [f for s in subjects for f in self.versions.get((s, field), ())]
            if role in self.reassigned:
                rows = [f for f in rows if f.subject != role or f.row.at >= self.reassigned[role]]
            return sorted(rows, key=lambda f: f.row.at)

        label = "你" if name == "我" else name
        intro = f"{name}是你的{role}。" if role else ""
        if role:
            denied = [f for f in versions("身份") if f.negative and not f.effective and f.row.at >= identity.row.at]
            if denied:
                return reply("这段人物关系后来有过更正，需要你确认。", "后来的说法与原关系不一致。",
                             proof + evidence(denied[-1]))
        if kind == "身份":
            if not role and not query.when:
                return None
            if query.when:
                chain = [f for (s, k), fs in self.versions.items() if k == "身份" for f in fs
                         if f.value == role or s == name]
                return history(query, sorted(chain, key=lambda f:f.row.at), [])
            return reply("你提到过，" + intro, "这条记录同时提到了姓名和称呼。", proof)
        hits = timeline(versions(kind), query)
        workplace_only = kind == "位置" and not hits and not query.when
        if workplace_only:
            hits = timeline(versions("工作地点"), query)
        if not hits:
            near = [fs[-1] for (s, k), fs in self.versions.items() if k == kind and same_sound(name, s)]
            if near:
                return reply(f"{near[-1].subject}和{name}是同一个人吗？", "读音相同，写法不同，请确认。",
                             proof + evidence(near[-1]))
            if role or query.when or versions(kind):
                return reply(intro + f"没有查到能核对的{kind}记录。", "这个时间或属性没有充分依据。", proof)
            return None
        if query.when == "历史":
            return history(query, hits, proof)
        if kind == "经历":
            return events(query, hits, proof)
        positive = [f for f in hits if not f.negative]
        if not positive:
            return reply(f"没有查到能核对的{kind}记录，暂时无法确认。", "仅有否定说法。",
                         proof + evidence(hits[-1]))
        latest = positive[-1]
        value, field = latest.value, latest.field
        proof += evidence(latest)
        denied = hits + (versions("地点") if field in ("工作地点", "住处", "位置") else [])
        conflict = [f for f in denied if f.row.at >= latest.row.at and
                    (f.negative and (not f.value or value in f.value or "搬走" in f.row.quote)
                     or not f.negative and not latest.correction and f.row.at == latest.row.at and f.value != value)]
        if conflict:
            return reply(f"关于{label}的{kind}，记录不一致，暂时无法确认。",
                         "原记录存在冲突或之后已否认。", proof + evidence(conflict[-1]))
        summary = intro
        if latest.marker:
            summary += f"结合前文，把「{latest.marker}」理解为{label}。"
        if latest.correction:
            summary += "按后来的更正回答。"
        elif len(positive) > 1:
            summary += "有多次记录，采用最近一次的说法。"
        if field == "位置":
            summary += "这是当时的位置，之后可能有变化。"
        if workplace_only:
            return reply(f"你说过，{label}在{value}上班。没有查到现在的具体位置。",
                         summary + "上班的地方只能说明工作地点。", proof)
        phrase = {"位置":"在", "工作地点":"的工作地点是", "职业":"的职业是",
                  "住处":"住在", "偏好":"喜欢", "工作时长":"已经工作了"}[field]
        if field == "职业":
            site = re.search(re.escape(value) + r"[，,。]?\s*(" + SITE + r")的(?=[，,。！!；;\s]|$)", latest.row.quote)
            if site:
                phrase, value = "是", site[1] + "的" + value
        prefix = f"按{stamp(latest)}的记录，" if query.when else "你说过，"
        return reply(prefix + label + phrase + value + "。", summary or "按原话中的明确陈述回答。", proof)


def history(query, facts, proof):
    chosen = timeline(facts, query)[-max(1, 4-len(proof)):]
    if not chosen:
        return reply("没有查到那个时间的记录。", "没有充分依据。", proof)
    lines = []
    for f in chosen:
        status = "否认" if f.negative else "更正为" if f.correction else ""
        lines.append(f"{stamp(f)}，{f.subject}的{f.field}{status}「{f.value}」")
        proof.append(("更正" if f.correction else "历史记录", f.row))
    return reply("。".join(lines) + "。", "按记录顺序展示近期说法。明确提到的时间优先，其他日期为记录日。", proof)


def events(query, facts, proof):
    if query.event_filter:
        verbs = ("去过", "去了", "出差到") if query.event_filter == "去过" else ("参加过", "参加了")
        facts = [f for f in facts if f.value.startswith(verbs)]
    if not facts:
        return reply("没有查到这类经历。", "缺少能核对的原话。", proof)
    chosen = facts[-max(1, 4-len(proof)):]
    lines = []
    for f in chosen:
        label = "你" if f.subject == "我" else f.subject
        lines.append(f"{stamp(f)}，{label}{f.value}")
        proof.append(("经历", f.row))
    return reply("。".join(lines) + "。", "按事件和原话时间整理，只列能回查的经历。", proof)
