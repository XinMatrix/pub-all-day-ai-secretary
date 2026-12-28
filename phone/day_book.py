"""Day -> topical directory -> selected verbatim records. No model or tool access here."""
import ctypes
import datetime as dt
import hashlib
import json
import os
import re
import secrets
import shutil
import threading
from dataclasses import dataclass, replace

import transcript_polish as polish

MEALS = {"早上":"早餐", "早饭":"早餐", "早餐":"早餐", "中午":"午餐", "午饭":"午餐",
         "午餐":"午餐", "晚上":"晚餐", "晚饭":"晚餐", "晚餐":"晚餐", "今晚":"晚餐", "今早":"早餐"}
SLOT = "(" + "|".join(MEALS) + ")"
TENTATIVE = r"可能|也许|大概|想|考虑|打算|要不|或许|不一定|暂定|准备|计划|有点想"
OTHER = r"如果|假如|要是|别人|他说|她说|听说|你说|昨天|明天|后天|下周|[“”「」『』\"？?]|(?:吗|呢|么|吧|没)$"
SKIP = r"提醒|记住|帮我|搜索|查询|发送|执行|转账|密码|验证码|口令|密钥|身份证|银行卡"
MARK = "原始时间轴\n"
FIELDS = "时间 | 类别 | 主题 | 摘要 | 索引词 | 来源 | 编号 | 字节数\n"


def encrypted(path):
    # Encrypt an empty staging file first. Never fall back to writing cleartext.
    if os.name != "nt":
        raise OSError("NTFS encryption required")
    api = ctypes.WinDLL("advapi32", use_last_error=True)
    if not api.EncryptFileW(str(path)) or not path.stat().st_file_attributes & 0x4000:
        raise OSError("Cannot encrypt day book")


@dataclass(frozen=True)
class Entry:
    stamp: str
    kind: str
    topic: str
    title: str
    tags: str
    source: str
    uid: str
    size: int
    offset: int = 0
    value: str = ""
    excerpt: str = ""

    @property
    def useful(self):
        return self.value in ("", "recap", "memory")

    @property
    def memorable(self):
        return self.value in ("", "memory")

    def evidence(self, raw):
        if not self.useful:
            return ""
        if not self.value:
            return raw
        return self.excerpt if self.excerpt and self.excerpt in raw else ""

    def line(self):
        # Keep the eight-column header and the original byte offsets intact.
        source = self.source if not self.value else f"{self.source}~{self.value}~{self.excerpt}"
        return " | ".join((self.stamp, self.kind, self.topic, self.title, self.tags,
                           source, self.uid, str(self.size))) + "\n"


def clean(text):
    return re.sub(r"[\s|]+", " ", text).strip()[:60]


def subject(rows, slot):
    return [r for r in rows if r.useful and r.topic == slot and r.kind in ("安排", "待定", "取消")]


def classify(text, rows, active):
    s = polish.food(text).strip(" ，,。！!.、")
    s = re.sub(r"^(?:嗯+|呃+|那个|我说)[，, ]*", "", s)
    if re.search(SKIP, s):
        return "日常", "其他", "未提取"
    if re.search(OTHER, s) or re.search(r"要不|好像|说要|什么|怎么|哪[个里]|是不是|要不要|吃不吃|能不能|好不好", s):
        return "提问" if active else "日常", "其他", clean(s)[:24]
    s = re.sub(r"[，, ]", "", s)
    last = next((r for r in reversed(rows) if r.topic in MEALS.values()), None)
    slot = last.topic if last else None
    s = re.sub(r"^(?:算了|不对|我改主意了)(?=.)", "", s)
    cancel = re.fullmatch(r"(?:我|今天|我今天)?" + SLOT + r"(?:我)?(?:不吃.{0,12}了?|取消了?)", s)
    if cancel and not re.search("改|换|还是", s):
        return "取消", MEALS[cancel[1]], "取消"
    if re.fullmatch("取消" + SLOT, s):
        return "取消", MEALS[s[2:]], "取消"
    if last and (s in ("算了", "不吃了", "还是算了") and active and
                 (rows[-1].topic in MEALS.values() or re.search("吃什么|吃啥",rows[-1].title)) or
                 s in ("不吃"+last.title+"了", last.title+"不吃了")):
        return "取消", slot, "取消"
    match = re.fullmatch(r"(?:我|我们)?(?:今天)?" + SLOT + r"(?:我|我们)?(" + TENTATIVE +
                         r")?(?:就|决定|确定|还是|要|改|改成|去|一起|好想){0,3}吃(.{1,20})", s)
    if match:
        slot, tentative, dish = MEALS[match[1]], match[2], match[3]
    elif last and (change := re.fullmatch(r"(?:我)?(?:改吃|改成吃?|换成吃?|还是吃|不吃.+?了?改吃|不是" +
                                          re.escape(last.title) + r"是)(.{1,20})", s)):
        tentative, dish = None, change[1]
    else:
        dish = None
    if dish and not re.search(r"不|还是|会|或|再|又|过|完|的是|然后|但是|改吃|可能|想|了没|[；;]|的话|可以|行吗|好[啊呀]?$", dish):
        dish = dish.rstrip("啊呀啦了")
        if dish and not dish.startswith(("过", "完", "了", "没")):
            return "待定" if tentative else "安排", slot, clean(dish)
    task = re.fullmatch(r"(?:我(?:答应|承诺|负责|得|需要|一定要|还得)|待办[：:]?)(.{2,48})", s)
    if task and not re.search(r"不|没|可能|想|说|代替", task[1]):
        return "待确认", "承诺", clean(task[1])
    plan = re.fullmatch(r"(?:我)?(?:今天)?(上午|中午|下午|晚上|早上)(?:我)?(" + TENTATIVE +
                        r")?((?:[一二两三四五六七八九十\d:：]+点?半?)?(?:去|要去|开会|见|参加|取|接|看|送|跑步|健身|买|出发).{0,30})", s)
    if plan and not re.search(r"不|没|想|吃", plan[3]):
        return "待定" if plan[2] else "安排", "日程", clean("".join(plan.groups(default="")))
    return "日常", "其他", clean(s)[:16] or "语音"


def current(rows):
    latest = {}
    for row in rows:
        if row.useful and row.kind in ("安排", "待定", "待确认", "取消"):
            key = row.topic if row.topic in MEALS.values() else row.topic + row.title
            latest[key] = row
    return sorted(latest.values(), key=lambda r: r.offset)


def describe(r):
    prefix = r.topic if r.topic in MEALS.values() else ""
    if prefix and r.kind != "取消":
        prefix += "吃"
    return prefix + r.title + ({"待定":"（未定）", "待确认":"（待确认）"}.get(r.kind, ""))


def overview(rows):
    parts = [describe(r) for r in current(rows)[-8:]]
    parts += [r.excerpt or r.title for r in rows if r.useful and
              (r.source == "AI" or r.value) and r.kind == "日常"][-3:]
    return "；".join(dict.fromkeys(parts)) or "暂无明确安排"


def topics(text):
    return {text[i:i+2] for i in range(len(text)-1) if re.fullmatch(r"[\w]{2}", text[i:i+2])}


def select(rows, query, limit=3):
    """Rank directory entries only. Select references before reading any source."""
    terms = topics(query)
    hits = []
    for row in rows:
        if row.kind == "提问" or row.title == "未提取":
            continue
        score = len(terms & topics(row.topic + " " + row.title + " " + row.tags))
        if score:
            hits.append((score, row.offset, row))
    return [r for _, _, r in sorted(hits, reverse=True)[:limit]]



@dataclass
class SourceTimes:
    """Only the timestamps of one local answer, scoped to a signed audio connection."""
    first: dt.datetime
    last: dt.datetime
    asked: dt.datetime

    @classmethod
    def from_rows(cls, date, rows, now):
        def at(row):
            return dt.datetime.combine(date, dt.time.fromisoformat(row.stamp))
        return cls(at(rows[0]), at(rows[-1]), now)

    @staticmethod
    def followup(prompt, now, source):
        q = re.sub(r"[，,。？！?!、\s]", "", prompt)
        q = re.sub(r"^(?:那么|那(?!句)|请问|所以|请告诉我|你还记得){1,3}", "", q)
        first = bool(re.search("最早|一开始|第一次|最开始|最初", q))
        short = re.fullmatch(r"(?:最早|一开始|第一次|最开始|最初|最后一次|后来|最后)(?:呢|哪|呐|是什么时候|是几点)", q)
        when = re.fullmatch(
            r"(?:我|是|在|刚刚|刚才|之前|那句(?:话)?|这句(?:话)?|说的那句(?:话)?|最早|第一次|最开始|最初|最后一次|最后|一开始|具体|大概|到底|又){0,9}"
            r"(?:什么时候|啥时候|几点(?:钟|几分)?|哪个时间|哪个时间点|什么时间(?:点)?)"
            r"(?:才|钟|左右)?(?:说|讲|提到|提|改口|改)(?:的|过|了)?(?:这句(?:话)?|那句(?:话)?|这个|这件事)?(?:来着|的|啊|呀|呢|吗)?", q)
        if not (short or when or source and re.fullmatch(r"(?:那句|这句|具体|刚才|原话|说这句话的时间)(?:是)?(?:什么时候|几点(?:几分)?)(?:呢|啊|呀)?",q)):
            return None
        if not source or not dt.timedelta() <= now-source.asked <= dt.timedelta(minutes=5):
            return "没定位到那句话。你指的是哪件事？"
        at = source.first if first else source.last
        day = "" if at.date()==now.date() else f"{at.month}月{at.day}日"
        period = "凌晨" if at.hour < 6 else "上午" if at.hour < 12 else "中午" if at.hour==12 else "下午" if at.hour < 18 else "晚上"
        label = "最早" if first else "最后一次" if source.first != source.last else ""
        return f"你{label}是{day}{period}{at.hour%12 or 12}:{at.minute:02d}说的。"


class DayBook:
    def __init__(self, archive, phone):
        self.base = archive / "Daily"
        self.phone = phone
        self.lock = threading.RLock()

    def path(self, date):
        owner = hashlib.sha256(self.phone.read_bytes()).hexdigest()[:24]
        return self.base / owner / date.strftime("%Y_%m_%d.txt")

    @staticmethod
    def directory(path):
        if not path.exists():
            return [], 0
        rows = []
        offset = 0
        with path.open("rb") as f:
            for _ in range(4):
                line = f.readline().decode("utf8")
            if line != FIELDS:
                raise ValueError("Invalid directory")
            while True:
                line = f.readline().decode("utf8")
                if line == MARK:
                    if f.tell() + offset != path.stat().st_size:
                        raise ValueError("Invalid timeline")
                    return rows, f.tell()
                fields = line.rstrip("\n").split(" | ")
                if len(fields) != 8 or not 0 < int(fields[-1]) <= 8192:
                    raise ValueError("Invalid reference")
                fields[5], _, extra = fields[5].partition("~")
                value, _, excerpt = extra.partition("~")
                rows.append(Entry(*fields[:-1], int(fields[-1]), offset, value, excerpt))
                offset += rows[-1].size

    @staticmethod
    def original(path, start, row):
        with path.open("rb") as f:
            f.seek(start + row.offset)
            stamp, raw = f.read(row.size).decode("utf8").split("  ", 1)
            if stamp != row.stamp:
                raise ValueError("Mismatched time")
            return json.loads(raw)

    def write(self, path, rows, start, extra=b""):
        path.parent.mkdir(parents=True, exist_ok=True)
        stage = path.with_suffix("." + secrets.token_hex(8) + ".tmp")
        stage.touch(exist_ok=False)
        try:
            encrypted(stage)
            with stage.open("wb") as f:
                header = f"{path.stem}  今日简介\n{overview(rows)}\n目录 · {len(rows)} 条\n" + FIELDS
                f.write(header.encode("utf8"))
                for row in rows:
                    f.write(row.line().encode("utf8"))
                f.write(MARK.encode("utf8"))
                if start:
                    with path.open("rb") as old:
                        old.seek(start)
                        shutil.copyfileobj(old, f)
                f.write(extra)
                f.flush()
                os.fsync(f.fileno())
            os.replace(stage, path)
        finally:
            stage.unlink(missing_ok=True)

    def record(self, raw, prompt, active, now, *, speech_only=False, annotated=False, uid=None, review=False):
        with self.lock:
            path = self.path(now)
            rows, start = self.directory(path)
            stamp = now.strftime("%H:%M:%S")
            line = (stamp + "  " + json.dumps(raw, ensure_ascii=False) + "\n").encode("utf8")
            if review:
                kind, topic, title = ("提问" if speech_only else "日常"), "原话", clean(prompt)[:24] or "语音"
            elif annotated:
                kind, topic, title = "日常", "原话", clean(prompt)[:18] or "语音"
            elif speech_only:
                kind, topic, title = "提问", "对话", clean(prompt)[:18] or "语音"
            else:
                kind, topic, title = classify(prompt, [r for r in rows if r.useful], active)
            if uid is not None and (not re.fullmatch("[a-f0-9]{16}", uid) or any(r.uid == uid for r in rows)):
                raise ValueError("Invalid or duplicate journal reference")
            row = Entry(stamp, kind, topic, title, "", "对话" if active else "听到",
                        uid or secrets.token_hex(8), len(line), sum(r.size for r in rows),
                        "pending" if review else "")
            rows.append(row)
            self.write(path, rows, start, line)
            return row

    def apply_reviews(self, date, owner, updates, *, legacy=False):
        """Commit validated decisions atomically. No audio or transcript edits."""
        with self.lock:
            path = self.path(date)
            if path.parent.name != owner:
                raise PermissionError("Pairing changed")
            rows, start = self.directory(path)
            positions = {r.uid:i for i,r in enumerate(rows)}
            for uid, (raw, value, quote) in updates.items():
                i = positions[uid]
                row = rows[i]
                if (row.value not in (("",) if legacy else ("pending", "wait")) or
                        self.original(path, start, row) != raw):
                    raise ValueError("Changed source")
                if (value not in ("wait", "raw", "recap", "memory") or
                        (value in ("memory", "recap")) != bool(quote.strip()) or
                        quote not in raw or re.search(r"[|\r\n]", quote)):
                    raise ValueError("Invalid review")
                rows[i] = replace(row, value=value, excerpt=quote,
                                  title=clean(quote)[:32] if quote and not legacy else row.title)
            if updates:
                self.write(path, rows, start)

    def annotate(self, date, uid, info):
        # AI annotations may arrive late. They cannot reorder, execute or confirm anything.
        with self.lock:
            path = self.path(date)
            rows, start = self.directory(path)
            for i, row in enumerate(rows):
                if row.uid == uid and row.source == "听到" and row.useful:
                    kind, title, tags = info
                    if row.kind == "日常" and row.title != "未提取":
                        row = replace(row, kind=kind, title=title, topic="承诺" if kind=="待确认" else "其他")
                    rows[i] = replace(row, tags=tags, source="AI")
                    self.write(path, rows, start)
                    return

    def annotate_guarded(self, date, uid, info):
        """S4 guard: apply one late AI annotation only if it is still valid.

        Rejects a title not grounded in the row's original text and a late AI
        plan for a topic that already has a later human-recorded arrangement.
        Returns ``{"applied": bool, "reason": str}`` (no record text).  The
        write path is the same ``annotate`` replacement; late AI still never
        reorders, executes or confirms anything.
        """
        kind, title, tags = info
        with self.lock:
            path = self.path(date)
            rows, start = self.directory(path)
            for i, row in enumerate(rows):
                if row.uid != uid or row.source != "听到" or not row.useful:
                    continue
                try:
                    raw = self.original(path, start, row)
                except Exception:
                    return {"applied": False, "reason": "unreadable"}
                raw_text = raw if isinstance(raw, str) else str(raw)
                # 1) The AI title must come from this row's original text.
                if not isinstance(title, str) or not title.strip() or title.strip() not in raw_text:
                    return {"applied": False, "reason": "title_not_in_raw"}
                # 2) A late AI plan must not override a later human arrangement.
                if kind in ("安排", "待定", "待确认"):
                    topic = "承诺" if kind == "待确认" else "其他" if row.kind == "日常" and row.title != "未提取" else row.topic
                    for later in rows[i + 1:]:
                        if later.source != "AI" and later.topic == topic and later.kind in ("安排", "待定", "待确认", "取消"):
                            return {"applied": False, "reason": "late_plan"}
                if isinstance(tags, (list, tuple)):
                    tags = " ".join(str(t) for t in tags)
                if row.kind == "日常" and row.title != "未提取":
                    row = replace(row, kind=kind, title=title, topic="承诺" if kind == "待确认" else "其他")
                rows[i] = replace(row, tags=tags if isinstance(tags, str) else "", source="AI")
                self.write(path, rows, start)
                return {"applied": True, "reason": "applied"}
            return {"applied": False, "reason": "not_found_or_already_annotated"}

    def page(self, date, before="", uid=""):
        with self.lock:
            path = self.path(date)
            rows, start = self.directory(path)
            if uid:
                row = next((r for r in rows if r.uid==uid), None)
                if row is None:
                    raise ValueError("Unknown entry")
                return dict(raw=self.original(path, start, row), time=row.stamp)
            end = next((i for i,r in enumerate(rows) if r.uid==before), -1) if before else len(rows)
            if end < 0:
                raise ValueError("Unknown cursor")
            page = rows[max(0,end-12):end]
            return dict(day=date.isoformat(), summary=overview(rows),
                        before=page[0].uid if end>len(page) else "",
                        entries=[dict(id=r.uid, time=r.stamp, kind=r.kind, title=describe(r),
                                      source=r.source) for r in reversed(page)])

    def today(self, now):
        with self.lock:
            rows, _ = self.directory(self.path(now))
            return [dict(id=r.uid, text=describe(r), kind=r.kind, title=r.title)
                    for r in reversed(current(rows)[-15:]) if r.kind!="取消"]

    def answer(self, prompt, now, sources=None):
        q = re.sub(r"[，,。？！?!、\s]", "", prompt)
        q = re.sub(r"^(?:你还记得|告诉我|帮我回忆一下|我刚才说|我刚刚说|刚才说的)", "", q)
        date = now.date()
        prefix = re.match(r"(?:(?:(\d{4})年)?(\d{1,2})月(\d{1,2})[日号]|昨天|前天)", q)
        if prefix:
            try:
                if prefix[2]:
                    date = dt.date(int(prefix[1] or now.year),int(prefix[2]),int(prefix[3]))
                else:
                    date -= dt.timedelta(days=1 if prefix[0]=="昨天" else 2)
            except ValueError:
                return "请核对日记日期。"
            q = q[prefix.end():]
        time_query = re.fullmatch(r"(?:今天)?(上午|下午|晚上|早上)?(\d{1,2})(?:点|:|：)(\d{1,2}|半)?分?(?:左右|附近)?(?:我)?(?:说了什么|说了啥|的原话|的记录)", q)
        if q in ("今天的日记简介","今天的语音日记","的日记简介","日记简介","的语音日记"):
            with self.lock:
                path = self.path(date)
                if not path.exists():
                    return "这一天没有语音日记。"
                with path.open("rb") as f:
                    f.readline()
                    return f.readline().decode("utf8").strip()[:180]
        meal = re.fullmatch(r"(?:我|我们)?(?:今天)?(?:我们|我)?" + SLOT +
                            r"(?:我们|我)?(?:说好|定好|要|准备|打算|想|决定|是|到底){0,3}吃(?:了|点|的|的是|了点|的到底是)?(?:什么|啥)(?:来着|啊|呀|呢|好)?", q)
        recent = re.fullmatch(r"(?:我)?(?:刚刚|刚才|之前)?(?:我)?(?:都)?(?:说了?|讲了?)(?:什么|啥)(?:来着)?|了(?:什么|啥)", q)
        agenda = re.fullmatch(r"(?:我)?(?:今天|今日)?(?:我)?(?:都)?(?:有|还有)?(?:什么|哪些|啥)(安排|计划|待办|承诺|事要做)(?:来着|啊|呢)?", q)
        find = re.fullmatch(r"(?:今天)?(?:关于|查一下|查查|搜一下|回忆一下)(.{2,24}?)(?:的记录|的原话|说过什么|说了什么)", q)
        if not (meal or agenda or recent or find or time_query):
            return
        with self.lock:
            path = self.path(date)
            rows, start = self.directory(path)
            rows = [r for r in rows if r.useful]
            if meal:
                slot = MEALS[meal[1]]
                found = subject(rows, slot)
                if not found:
                    return "那天没查到这顿饭的安排。" if prefix else None
                row = found[-1]
                self.original(path, start, row)
                if sources is not None:
                    sources.append(SourceTimes.from_rows(date, found, now))
                if row.kind == "取消":
                    return f"{slot}原来的安排取消了。"
                if row.kind == "待定":
                    return f"提过{row.title}，还没定。"
                old = next((r for r in reversed(found[:-1]) if r.title!=row.title and r.kind=="安排"), None)
                if old:
                    self.original(path, start, old)
                    return f"{row.title}。之前说吃{old.title}，后来改了。"
                when = "你那天说" if prefix else "你刚才说" if (
                    now-dt.datetime.combine(date,dt.time.fromisoformat(row.stamp))
                ).total_seconds() <= 300 else "你今天说"
                return when + f"{meal[1]}吃{row.title}。"
            if agenda:
                selected = [r for r in current(rows) if r.kind!="取消" and
                            (agenda[1] in ("安排","计划") or r.kind=="待确认")]
                if selected:
                    if len(selected) == 1 and sources is not None:
                        sources.append(SourceTimes.from_rows(date, selected, now))
                    return "听到的有" + "，".join(describe(r) for r in selected[-5:]) + "。"
                return
            if time_query:
                hour = int(time_query[2])
                minute = 30 if time_query[3]=="半" else int(time_query[3] or 0)
                if hour < 12 and time_query[1] in ("下午","晚上"):
                    hour += 12
                if hour>23 or minute>59:
                    return "请核对查询时间。"
                target = (hour*60+minute)*60
                def distance(row):
                    h,m,s = map(int,row.stamp.split(":"))
                    return abs((h*60+m)*60+s-target)
                match = min((r for r in rows if r.title!="未提取"),key=distance,default=None)
                if match is None or distance(match)>300:
                    return "前后五分钟没查到语音记录。"
            elif recent:
                selected = [r for r in rows if r.kind!="提问" and r.title!="未提取" and
                            0 <= (now-dt.datetime.combine(now.date(),dt.time.fromisoformat(r.stamp))).total_seconds() <= 300]
                if prefix or not selected:
                    return "最近五分钟没找到可复述的内容。"
                match = selected[-1]
            else:
                hits = select(rows, find[1], 1)
                if not hits:
                    return "当天的语音目录里没找到相关记录。"
                match = hits[0]
            source = match.evidence(self.original(path, start, match))
            if re.search(SKIP,source):
                return "请解锁后在日记里查看这条记录。"
            if sources is not None:
                sources.append(SourceTimes.from_rows(date, [match], now))
            return f"{match.stamp[:5]} 听到的是：" + source[:120]

    @staticmethod
    def confirm(row, prompt):
        if row.kind == "待确认":
            return "已列为待确认，没设提醒。"
        if row.topic in MEALS.values():
            if row.kind == "取消":
                return "好，原来的安排取消了。"
            if row.kind == "待定":
                return f"好，{row.title}先算备选。"
            period = {"早餐":"早上", "午餐":"中午", "晚餐":"晚上"}[row.topic]
            verb = "改吃" if re.search("改|换|不是", prompt) else "吃"
            return f"好，{period}{verb}{row.title}。"
        if row.topic == "日程":
            return "已记在今天的日记里，没设提醒。"
