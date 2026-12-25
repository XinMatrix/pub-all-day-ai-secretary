"""Offline, evidence-first cross-archive RAG experiment (0.x, synthetic only).

Caller supplies one owner, the archive snapshot records, and an explicit grant.
Pipeline: grant snapshot -> permission filter (before tokenise/hash/index/embed)
-> in-memory lexical (+ optional local vector) index -> verified second read of
each candidate -> correction-series / conflict handling -> minimal evidence
(default 3, hard 5) -> deterministic local composer or an optional composer that
receives only that bounded evidence.

Nothing here touches the network, a real archive, an LLM API or a tool runtime.
All tests and the demo use generated synthetic records.  A failed re-read, a
changed fingerprint, deletion, revocation or an empty evidence set fails closed:
no old snippet is cited.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import math
import re
import sqlite3
import unicodedata
from dataclasses import dataclass

from hybrid_memory import KINDS, STATES, words

__all__ = [
    "KINDS",
    "STATES",
    "ArchiveRecord",
    "EvidenceItem",
    "Grant",
    "GrantItem",
    "Result",
    "ArchiveRag",
    "compose_citations",
    "parse_grant",
    "supports_detail_strict",
    "fingerprint",
]

DEFAULT_MAX_EVIDENCE = 3
HARD_MAX_EVIDENCE = 5
MAX_QUESTION = 240
MAX_SNIPPET = 140
MAX_CANDIDATES = 16
RELATIVE_KEEP = 0.55
VECTOR_MIN = 0.52
VECTOR_SPREAD = 0.085

SOURCE_LABEL = {"voice": "语音", "diary": "日记", "memory": "记忆", "task": "提醒"}
ROLE_LABEL = {"support": "依据", "conflict": "另一种说法", "historical": "旧版本"}

# Topical bridges, like hybrid_memory.expand.  They add index/query terms only;
# they never rewrite record text or a citation.
TOPICS = (
    ("过敏", ("过敏", "忌口", "避开")),
    ("改签", ("改到", "改期", "改签")),
    ("停车", ("停车", "停车场", "车位")),
    ("支付", ("支付", "刷", "饭卡", "付款")),
    ("还书", ("还书", "归还")),
)
TOPIC_WORD = {"过敏": "过敏", "改签": "改到", "停车": "停车", "支付": "支付", "还书": "还书"}

# Field checks reused in spirit from hybrid_memory.supports_detail: only a
# source that itself states the asked attribute may substantiate it.  These
# are conservative string rules, not a general entailment model.
DETAIL_RULES = (
    (
        r"多少钱|价格|价钱|费用|花费|报价|预算|报名费|收费|票价|花了多少",
        r"(?:\d|[一二三四五六七八九十百千万两])(?:元|块|角|万|美金|人民币)|[￥$¥]\s*\d|免费|免票",
    ),
    (
        r"时长|多少(?:分钟|小时|秒|天)|多久|几分钟|几个小时",
        r"(?:[\d一二三四五六七八九十两半]+)(?:个?小时|分钟|秒|天|分半)",
    ),
    (
        r"哪一天|哪天|几号|几月几日|具体日期|什么时候|几点|几时",
        r"周[一二三四五六日天]|星期[一二三四五六日天]|[昨今明后前]天|[\d一二三四五六七八九十]+月|"
        r"\d{1,2}月\d{1,2}[日号]?|\d{4}-\d{2}-\d{2}|[上午下午晚中早][上晚]?|"
        r"[一二三四五六七八九十\d]+点(?:半|钟)?|\d{1,2}:\d{2}",
    ),
    (r"周几|星期几|礼拜几", r"周[一二三四五六日天]|星期[一二三四五六日天]|礼拜[一二三四五六日天]"),
    (r"车牌|牌照号", r"车牌|牌照|[一-龥][a-z][a-z0-9]{5,6}"),
    (r"营业时间|几点开门|几点关门|开放时间", r"营业|开放|开门|关门|全天|歇业"),
    (
        r"编号|单号|证件号|订单号|尾号|卡号|账号|密码",
        r"(?i)[a-z0-9][a-z0-9 _-]{2,}",
    ),
    (r"温度|水温|多少度", r"[\d一二三四五六七八九十两]\s*(?:度|°|摄氏)"),
    (r"电话(?:是多少|号码)?|手机(?:号|号码)|联系方式|联系电话", r"\d[\d -]{5,}\d"),
    (
        r"号码|联系方式|账号|密码|证件号|护照号|身份证号|卡号|账号是多少|卡号是多少",
        r"\d[\d -]{4,}\d|[\w.+-]+@[\w.-]+\.\w+|[a-z0-9]{4,}",
    ),
    (r"电子邮件|邮箱", r"[\w.+-]+@[\w.-]+\.\w+"),
    (r"牌子|品牌", r"品牌|牌子|牌的|牌[一-龥]"),
    (r"什么颜色|啥颜色", r"色|红|橙|黄|绿|青|蓝|紫|黑|白|灰|粉"),
    (
        r"姓什么|叫什么名字|叫什么名|谁(?:是|叫)",
        r"姓|名叫|叫做|名字|叫[一-龥]|(?:老师|指挥|医生|教练|经理|负责人)(?:是|为|叫)",
    ),
)
_NUMERIC_ASK = re.compile(
    r"多少钱|价格|价钱|费用|花费|报价|预算|报名费|收费|票价|花了多少|多少(?:分钟|小时|秒|天)|"
    r"多久|几分钟|几个小时|几号|哪天|哪一天|几月几日|几点|几时|车牌|牌照号|"
    r"电话|手机号|联系方式|联系电话|温度|水温|多少度|营业时间|几点开门|几点关门|开放时间|"
    r"有效期|护照号|身份证号|密码|账号|多少|几(?:个|次|种|岁|年|天|小时|分钟)|周几|星期几|礼拜几"
)
_ASKED_IDS = re.compile(
    r"(?i)(?:编号|单号|证件号|身份证号|护照号|订单号|尾号)\s*(?:是|为|叫)?\s*([a-z0-9][a-z0-9 _-]{1,30})"
)
_SLOT = re.compile(r"[\d_\-]{5,}|(?:电话|手机|联系方式|号码|邮箱|密码|验证码|账号|卡号|牌照|金额|费用|预算|价格|有效期|护照)")
_QUESTION_WORDS = re.compile(
    r"请问|帮我|帮忙|查一下|查查|查一查|找一下|回忆一下|搜一下|我想知道|想知道|告诉我|一下|"
    r"是不是|有没有|能不能|可不可以|要不要|会不会|是否|哪些|哪个|哪家|哪条|哪次|哪位|哪里|哪儿|"
    r"哪一天|哪天|什么时候|几点|几点钟|几号|多久|多少|怎么样|怎么|怎样|如何|为什么|为何|我们|"
    r"之前|上次|刚才|以前|现在|目前|最后|最终|然后|另外|还有|还要|需要|应该|可以|能够|直接|"
    r"大概|大约|具体|还是|或者|以及|然后呢|这个|那个|那家|这件|那件|"
    r"花了多少|花了|用了多少|周几|星期几|礼拜几|哪几个|都有|都有什么|分别|一次|一些|什么|"
    r"是什么|是谁|在哪|是周几|要带|带上|记住|记得|说过|提到|提过"
)
_PARTICLES = frozenset("的了吗呢啊呀吧嘛哦我你他她它要会能就也还又再先才只已将被让给和跟与及或而但是为在到去有没不很最更太这那哪几个件家里上下中前后内外")
@dataclass(frozen=True)
class ArchiveRecord:
    """Caller-supplied archive record.  ``at`` is a naive PC-local time.

    ``locator`` is an opaque reference into the caller's own archive (file
    offset, daybook uid, page, ...).  It is never dereferenced here and never
    given to an encoder or composer.  ``said_at`` is the original utterance
    time when it differs from the capture/record time.
    """

    id: str
    kind: str
    owner: str
    at: dt.datetime
    text: str
    state: str = "observed"
    revision: int = 1
    # Only a trusted producer links corrections in a series.  Never inferred by similarity.
    series: str = ""
    tags: str = ""
    due: dt.datetime | None = None
    locator: str = ""
    said_at: dt.datetime | None = None

    def body(self):
        return self.text + (" " + self.tags if self.tags else "")


def _naive(value):
    return isinstance(value, dt.datetime) and value.tzinfo is None


def validate_record(r):
    """Raise ValueError for malformed metadata; return True when valid."""
    if not isinstance(r, ArchiveRecord):
        raise ValueError("Not an ArchiveRecord")
    if not isinstance(r.owner, str) or not r.owner.strip() or len(r.owner) > 80:
        raise ValueError("Invalid owner")
    if r.kind not in KINDS:
        raise ValueError("Unknown kind")
    if not isinstance(r.id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", r.id):
        raise ValueError("Invalid id")
    if r.state not in STATES:
        raise ValueError("Unknown state")
    if type(r.revision) is not int or r.revision < 1:
        raise ValueError("Invalid revision")
    if not _naive(r.at) or (r.due is not None and not _naive(r.due)):
        raise ValueError("Times must be naive local datetimes")
    if r.said_at is not None and not _naive(r.said_at):
        raise ValueError("Invalid said_at")
    if not isinstance(r.text, str) or len(r.text) > 20000:
        raise ValueError("Invalid text")
    if not r.text.strip() and r.state != "deleted":
        raise ValueError("Empty text")
    if not isinstance(r.series, str) or len(r.series) > 120:
        raise ValueError("Invalid series")
    if not isinstance(r.tags, str) or len(r.tags) > 400:
        raise ValueError("Invalid tags")
    if not isinstance(r.locator, str) or len(r.locator) > 500:
        raise ValueError("Invalid locator")
    return True


def fingerprint(r):
    """Stable content fingerprint of everything a citation depends on."""
    fields = (
        r.id,
        str(r.revision),
        r.kind,
        r.owner,
        r.at.isoformat(timespec="microseconds"),
        r.said_at.isoformat(timespec="microseconds") if r.said_at else "",
        r.text,
        r.state,
        r.series,
        r.tags,
        r.due.isoformat(timespec="microseconds") if r.due else "",
        r.locator,
    )
    return hashlib.sha256("\x1f".join(fields).encode("utf-8")).hexdigest()


def normalize(text):
    return unicodedata.normalize("NFKC", text or "").casefold()


def _tokens(text):
    """Chinese overlapping bigrams plus ASCII words/codes, normalized."""
    return list(words(normalize(text)))


def _topic_words(text):
    out = []
    for label, aliases in TOPICS:
        if any(a in text for a in aliases):
            out.append(TOPIC_WORD[label])
    return out


def expand(text):
    return " ".join(_topic_words(text))


def _query_terms(question):
    """Meaningful query tokens: interrogatives removed, junk bigrams dropped.

    Chinese has no spaces, so bigrams that straddle a particle ("的饭", "在到")
    are dropped from the *query* only.  Document tokens stay untouched.
    """
    q = normalize(question)
    stripped = _QUESTION_WORDS.sub(" ", q)
    tokens = [t for t in _tokens(stripped) if len(t) > 1 and not (set(t) & _PARTICLES)]
    return list(dict.fromkeys(tokens + _tokens(" ".join(_topic_words(q)))))


def _extract_codes(question):
    return set(re.findall(r"(?i)\b[a-z]{1,5}[- ]?\d{2,6}\b|\d{4,}", normalize(question)))


def _quoted(question):
    return [m.group(1) for m in re.finditer(r"[「“\"]([^」”\"]{2,40})[」”\"]", question)]


def _covered(tokens, text):
    body = set(_tokens(text))
    return [t for t in tokens if t in body]


# ---------------------------------------------------------------------------
# Authorization snapshot
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class GrantItem:
    """One alternative: kinds + half-open [start, end) window.  A per-kind
    minimum is expressed by several items; their union is the grant."""

    kinds: frozenset[str]
    start: dt.datetime | None = None
    end: dt.datetime | None = None


@dataclass(frozen=True)
class Grant:
    """Immutable authorization snapshot.  Empty items authorize nothing."""

    owner: str
    items: tuple[GrantItem, ...] = ()
    grant_id: str = ""

    def __post_init__(self):
        if not isinstance(self.owner, str) or not self.owner or len(self.owner) > 80:
            raise ValueError("Missing owner")
        object.__setattr__(self, "items", tuple(self.items))
        seen = set()
        for item in self.items:
            if not isinstance(item, GrantItem):
                raise ValueError("Invalid grant item")
            if not item.kinds or not item.kinds.issubset(KINDS):
                raise ValueError("Invalid grant kinds")
            if item.start is not None and not _naive(item.start):
                raise ValueError("Invalid grant start")
            if item.end is not None and not _naive(item.end):
                raise ValueError("Invalid grant end")
            if item.start is not None and item.end is not None and item.start >= item.end:
                raise ValueError("Invalid grant range")
            key = (item.kinds, item.start, item.end)
            if key in seen:
                raise ValueError("Duplicate grant item")
            seen.add(key)

    def kinds(self):
        return frozenset(k for item in self.items for k in item.kinds)

    def allows(self, kind, at, now):
        if at > _ceiling(now):
            return False
        for item in self.items:
            if kind in item.kinds and (item.start is None or at >= item.start) and (
                item.end is None or at < item.end
            ):
                return True
        return False

    def covers(self, r, now):
        """Owner, granted kind, granted date window, not deleted."""
        return (
            isinstance(r, ArchiveRecord)
            and r.owner == self.owner
            and r.kind in KINDS
            and r.state != "deleted"
            and self.allows(r.kind, r.at, now)
        )

    @classmethod
    def of(cls, owner, kinds=None, start=None, end=None, *, grant_id=""):
        return cls(owner, (GrantItem(frozenset(kinds or KINDS), start, end),), grant_id)


def _ceiling(now):
    """Small clock slack: a record stamped moments after ``now`` is not 'future'."""
    return now + dt.timedelta(minutes=5)


def parse_grant(raw, owner=None, now=None):
    """Accept a Grant or a plain dict/JSON snapshot.

    {"owner": "...", "grant_id": "...", "items": [{"kinds": [...], "start": iso|null, "end": iso|null}]}
    """
    if isinstance(raw, Grant):
        grant = raw
    elif isinstance(raw, dict):
        declared = raw.get("owner", owner)
        if owner is not None and declared != owner:
            raise PermissionError("Grant belongs to another owner")
        owner = declared
        items = []
        for entry in raw.get("items", ()):
            kinds = entry.get("kinds", ())
            if isinstance(kinds, str):
                kinds = [kinds]
            start = dt.datetime.fromisoformat(entry["start"]) if entry.get("start") else None
            end = dt.datetime.fromisoformat(entry["end"]) if entry.get("end") else None
            items.append(GrantItem(frozenset(kinds), start, end))
        grant = Grant(owner, tuple(items), str(raw.get("grant_id", "")))
    else:
        raise ValueError("Unsupported grant")
    if owner is not None and owner != grant.owner:
        raise PermissionError("Grant belongs to another owner")
    if now is not None and not _naive(now):
        raise ValueError("now must be a naive local datetime")
    return grant


# ---------------------------------------------------------------------------
# Conservative field checks (reused pattern from hybrid_memory.supports_detail)
# ---------------------------------------------------------------------------


def supports_detail_strict(question, record):
    """False when the source itself lacks the specifically asked attribute.

    This is a finite Chinese string-rule check, not entailment.  True does not
    prove the fact; False means the record must not be used as evidence for
    that attribute (so the answer must not invent it).
    """
    q = normalize(question)
    body = normalize(record.body())
    # An attribute question about a subject this record never mentions cannot
    # be substantiated by an unrelated number that happens to be present.
    asked_terms = [t for t in _query_terms(question) if len(t) > 1 and t not in _GENERIC]
    if asked_terms and not set(asked_terms).intersection(_tokens(body)):
        return False
    for intent, signal in DETAIL_RULES:
        match = re.search(intent, q)
        if not match:
            continue
        if not re.search(signal, body):
            return False
        subject = _ATTR_WORDS.sub(" ", q[: match.end()])
        pairs = {x for x in _query_terms(subject) if len(x) > 1 and x not in _GENERIC}
        if pairs and not pairs.intersection(_tokens(body)):
            return False
    for asked in _ASKED_IDS.findall(question):
        compact = re.sub(r"[\s_\-]", "", normalize(record.body()))
        if re.sub(r"[\s_\-]", "", normalize(asked)) not in compact:
            return False
    # A numeric question needs an actual value in this source; a mention of the
    # topic without any number can never substantiate "多少/几".
    if re.search(r"多少|几(?:个|次|种|岁|年|天|小时|分钟|号|点|时)", q) and not re.search(
        r"[\d零一二三四五六七八九十百千万两]", body
    ):
        return False
    if _SLOT.search(q) and _NUMERIC_ASK.search(q) and not re.search(r"\d", body):
        return False
    return True


def _clauses(question):
    return [c.strip() for c in re.split(r"[，,；;？?。!！\n]", question) if c.strip()]


_GENERIC = frozenset(
    "什么 多少 哪里 哪儿 哪个 哪些 怎么 怎么样 时候 有没有 是不是 是否 请问 帮我 查一下 一下 知道 告诉 我们 知道".split()
)
# Attribute nouns name *what kind* of value is asked, not *whose* value:
# "护照号码" -> subject "护照"; "茶室的电话" -> subject "茶室".  A source that
# only contains some other phone number must not answer a passport question.
_ATTR_WORDS = re.compile(
    r"号码|电话|手机号|手机|联系方式|联系电话|多少|价格|价钱|费用|花费|报价|预算|报名费|收费|票价|"
    r"时长|多久|几分钟|几个小时|分钟|小时|温度|水温|多少度|车牌|牌照号|牌照|牌子|品牌|颜色|"
    r"名字|姓名|几号|哪天|哪一天|什么时候|具体日期|几月几日|营业时间|开放时间|"
    r"周几|星期几|礼拜几|多少钱|几时|谁|哪里|哪儿|几点钟|几点"
)


# ---------------------------------------------------------------------------
# In-memory catalog: ids, digests, tokens, optional vectors.  No body text.
# ---------------------------------------------------------------------------


class _Catalog:
    def __init__(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.db.executescript(
            """
            PRAGMA temp_store=MEMORY;
            CREATE TABLE catalog(id INTEGER PRIMARY KEY, ref TEXT UNIQUE, kind TEXT,
                stamp TEXT, state TEXT, rev INTEGER, series TEXT, digest TEXT, vec BLOB);
            CREATE INDEX by_series ON catalog(series,stamp);
            CREATE VIRTUAL TABLE terms USING fts5(tokens, tokenize='unicode61');
            """
        )

    def close(self):
        self.db.close()

    def add(self, r, vec=None):
        import struct

        digest = fingerprint(r)
        row = self.db.execute(
            """INSERT INTO catalog(ref,kind,stamp,state,rev,series,digest,vec)
               VALUES(?,?,?,?,?,?,?,?)""",
            (r.id, r.kind, r.at.isoformat(), r.state, r.revision, r.series,
             digest, struct.pack(f"<{len(vec)}f", *vec) if vec is not None else None),
        )
        tokens = " ".join(dict.fromkeys(_tokens(r.body() + " " + expand(r.body()))))
        self.db.execute("INSERT INTO terms(rowid,tokens) VALUES(?,?)", (row.lastrowid, tokens))

    def lexical(self, tokens, *, limit=MAX_CANDIDATES):
        """Candidate ids whose FTS terms intersect ``tokens`` (coverage count +
        bm25).  This is the only way a record becomes a retrieval candidate;
        semantic scores only rerank these rows."""
        tokens = [t for t in dict.fromkeys(tokens) if t]
        if not tokens:
            return {}
        expr = " OR ".join('"' + t.replace('"', "") + '"' for t in tokens)
        rows = {}
        for row in self.db.execute(
            "SELECT a.ref, a.kind, terms.tokens, bm25(terms) AS quality FROM terms "
            "JOIN catalog a ON a.id=terms.rowid WHERE terms MATCH ? ORDER BY quality",
            (expr,),
        ):
            covered = set(tokens).intersection(row["tokens"].split())
            if covered:
                rows[row["ref"]] = (len(covered), row["quality"])
        if limit:
            rows = dict(list(rows.items())[:limit])
        return rows

# ---------------------------------------------------------------------------
# Evidence handed to a composer: no reader, grant, tools, actions or handles.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class EvidenceItem:
    ref: str
    kind: str
    at: dt.datetime
    said_at: dt.datetime | None
    due: dt.datetime | None
    state: str
    excerpt: str
    role: str = "support"
    locator: str = ""
    series: str = ""
    revision: int = 1

    def __post_init__(self):
        object.__setattr__(self, "excerpt", self.excerpt[:MAX_SNIPPET])
        for name in ("action", "actions", "tool", "tools", "command", "handle", "callable", "execute"):
            if hasattr(self, name):
                raise ValueError("Evidence cannot carry actions")

    def when(self):
        return self.said_at or self.at

    def cite(self):
        when = self.when()
        label = SOURCE_LABEL.get(self.kind, self.kind)
        stamp = f"{self.kind}/{self.ref}@{self.revision} · {when:%Y-%m-%d %H:%M:%S}"
        if self.kind == "diary" and self.said_at and self.said_at != self.at:
            stamp += f"（记录于 {self.at:%Y-%m-%d %H:%M:%S}）"
        if self.due:
            stamp += f" · 到期 {self.due:%Y-%m-%d %H:%M}"
        if self.role == "historical":
            stamp += " · 旧版本"
        if self.role == "conflict":
            stamp += " · 冲突一方"
        return f"[{stamp}]"

    def brief(self):
        """The minimal dict a composer may be shown (still no locator/handle)."""
        return {
            "ref": self.ref,
            "kind": self.kind,
            "at": self.when().strftime("%Y-%m-%d %H:%M:%S"),
            "state": self.state,
            "excerpt": self.excerpt,
            "role": self.role,
        }

    def as_dict(self):
        return {
            "source": self.kind,
            "kind": self.kind,
            "ref": self.ref,
            "at": self.at.isoformat(),
            "said_at": self.said_at.isoformat() if self.said_at else None,
            "due": self.due.isoformat() if self.due else None,
            "state": self.state,
            "excerpt": self.excerpt,
            "citation": self.cite(),
            "locator": self.locator,
            "role": self.role,
            "revision": self.revision,
            "series": self.series,
        }


@dataclass(frozen=True)
class Result:
    status: str  # answered | clarify | insufficient | denied
    text: str
    citations: tuple[EvidenceItem, ...] = ()
    evidence: tuple[EvidenceItem, ...] = ()
    used_reads: tuple[dict, ...] = ()
    reason: str = ""
    conflict: bool = False
    choices: tuple[str, ...] = ()

    def __post_init__(self):
        if self.status not in ("answered", "clarify", "insufficient", "denied"):
            raise ValueError("Unknown status")
        object.__setattr__(self, "citations", tuple(self.citations))
        object.__setattr__(self, "evidence", tuple(self.evidence))
        if len(self.evidence) > HARD_MAX_EVIDENCE:
            raise ValueError("Too much evidence")
        object.__setattr__(self, "used_reads", tuple(self.used_reads))

    def as_dict(self):
        return {
            "status": self.status,
            "text": self.text,
            "citations": [c.as_dict() for c in self.citations],
            "evidence": [e.brief() for e in self.evidence],
            "used_reads": [dict(r) for r in self.used_reads],
            "reason": self.reason,
            "conflict": self.conflict,
            "choices": list(self.choices),
        }


# ---------------------------------------------------------------------------
# Deterministic composer
# ---------------------------------------------------------------------------


def _line_for(item):
    prefix = {
        "tentative": "还没定，",
        "cancelled": "已取消，",
        "done": "已完成，",
        "open": item.due.strftime("%m月%d日 %H:%M，") if item.due else "待办，",
    }.get(item.state, "")
    return prefix + item.excerpt.rstrip("。；; ")


def compose_citations(evidence):
    """Default local composer: bounded, cited extracts only.

    Evidence text is data.  This function never calls out, executes, logs or
    returns a tool/handle/command; it joins already-sanitised excerpts.
    """
    evidence = tuple(evidence)[:HARD_MAX_EVIDENCE]
    if not evidence:
        return "没有查到可核对的记录。"
    lines = []
    for item in evidence:
        tag = ROLE_LABEL.get(item.role, "依据")
        lines.append(
            f"- {tag}（{SOURCE_LABEL.get(item.kind, item.kind)} · {item.when():%Y-%m-%d %H:%M}）："
            f"{_line_for(item)} {item.cite()}"
        )
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Main class
# ---------------------------------------------------------------------------


class ArchiveRag:
    """One-owner, per-query local RAG over caller-supplied archive records.

    ``sources`` are frozen ArchiveRecord snapshots (all owners may be present;
    anything not owned by ``owner`` is ignored before indexing).  ``reader`` is
    an optional authoritative re-read, called as ``reader(owner, ref)`` at
    evidence checkout; it must return a record with the same fingerprint as
    the indexed snapshot, otherwise that candidate is dropped.  With no reader
    the snapshot itself is re-verified by fingerprint.
    """

    def __init__(
        self,
        owner,
        sources=(),
        encoder=None,
        *,
        reader=None,
        composer=None,
        max_evidence=DEFAULT_MAX_EVIDENCE,
    ):
        if not isinstance(owner, str) or not owner or len(owner) > 80:
            raise ValueError("Missing owner")
        if not 1 <= max_evidence <= HARD_MAX_EVIDENCE:
            raise ValueError("max_evidence must be within 1..5")
        self.owner = owner
        self.encoder = encoder
        self.reader = reader
        self.composer = composer
        self.max_evidence = max_evidence
        self._own = {}
        self._deleted = {}
        self._ignored_other_owner = 0
        latest = {}
        for record in sources:
            validate_record(record)
            old = latest.get((record.owner, record.id))
            if old is not None and record.revision < old.revision:
                continue
            if old is not None and record.revision == old.revision and fingerprint(record) != fingerprint(old):
                raise ValueError(f"Conflicting duplicate record id for owner: {record.id}")
            latest[(record.owner, record.id)] = record
        for (rec_owner, rec_id), record in latest.items():
            if rec_owner != owner:
                self._ignored_other_owner += 1
                continue
            if record.state == "deleted":
                self._deleted[rec_id] = record
                self._own.pop(rec_id, None)
            else:
                self._own[rec_id] = record
                self._deleted.pop(rec_id, None)
        self.last_trace = {}

    # -- helpers ------------------------------------------------------------
    def _read_authoritative(self, ref):
        if self.reader is not None:
            return self.reader(self.owner, ref)
        return self._own.get(ref)

    def _verify(self, snapshot, grant, now, *, historical=False):
        """Second read.  Accept only the identical record under the same grant."""
        try:
            fresh = self._read_authoritative(snapshot.id)
        except Exception:
            return None, "reader_error"
        if fresh is None:
            return None, "missing"
        if not isinstance(fresh, ArchiveRecord):
            return None, "invalid"
        if fresh.owner != self.owner:
            return None, "owner_changed"
        if fresh.id != snapshot.id or fresh.kind != snapshot.kind:
            return None, "identity_changed"
        if fresh.state == "deleted":
            return None, "deleted"
        if historical:
            # An older version of a granted series may predate the grant's
            # start date; it still needs the kind grant, a live state and the
            # exact fingerprint from the indexed snapshot.
            permitted = any(
                fresh.kind in item.kinds and (item.end is None or fresh.at < item.end)
                for item in grant.items
            )
            if not permitted or fresh.at > now:
                return None, "no_longer_granted"
        elif not grant.covers(fresh, now):
            return None, "no_longer_granted"
        if fingerprint(fresh) != fingerprint(snapshot):
            return None, "fingerprint_changed"
        return fresh, "ok"

    # -- public API ---------------------------------------------------------
    def ask(self, question, now, grant, *, refs=None, history=False):
        """Answer ``question`` at naive local time ``now`` under ``grant``.

        ``refs`` optionally narrows to explicitly requested record ids (all
        must be owned and covered by the grant, else ``denied``).  ``history``
        also includes low-relevance superseded versions of a selected series.
        """
        if not isinstance(question, str) or not question.strip():
            raise ValueError("Missing question")
        if len(question) > MAX_QUESTION:
            raise ValueError("Question too long")
        if not _naive(now):
            raise ValueError("now must be a naive local datetime")
        if not isinstance(grant, (Grant, dict)):
            raise ValueError("Unsupported grant")
        grant = parse_grant(grant, now=now)
        if grant.owner != self.owner:
            return Result("denied", "没有可用的授权，不能查询这份资料。", reason="grant_owner")
        if not grant.items:
            return Result("denied", "当前没有可查询的资料授权。", reason="no_grant")
        self.last_trace = {
            "grant_kinds": sorted(grant.kinds()),
            "granted": [],
            "fts_hits": [],
            "encoded": [],
            "evidence": [],
            "dropped": [],
        }

        # 1) Permission snapshot filtering.  Nothing outside the grant is
        #    tokenised, hashed, indexed, embedded or returned as a candidate.
        own = self._own
        all_known = {**own, **self._deleted}
        allowed = [r for r in own.values() if grant.allows(r.kind, r.at, now) and r.state != "deleted"]
        if refs is not None:
            requested = list(dict.fromkeys(refs))
            for ref in requested:
                rec = all_known.get(ref)
                if rec is None or rec.state == "deleted" or not grant.allows(rec.kind, rec.at, now):
                    return Result("denied", "无权查看所请求的记录。", reason="ref_not_authorized")
            allowed = [r for r in allowed if r.id in set(requested)]
        self.last_trace["granted"] = [r.id for r in allowed]
        if not allowed:
            return Result(
                "insufficient",
                "在获准的本地资料里没有查到可核对的记录，不能据此推测。",
                reason="no_granted_records",
            )

        # 2) Correction-series metadata.  A trusted producer links versions by
        #    ``series``.  A newer/deleted head suppresses all older versions so a
        #    deleted or out-of-window correction never resurrects the old plan.
        heads = {}
        for r in all_known.values():
            if not r.series or r.kind not in grant.kinds():
                continue
            if r.at > now + dt.timedelta(minutes=5):
                continue  # a future-dated correction is not known yet at ``now``
            key = (r.at, r.revision, r.id)
            if r.series not in heads or key > heads[r.series][0]:
                heads[r.series] = (key, r)
        head_of = {s: r for s, (_, r) in heads.items()}
        closed = {s for s, r in head_of.items() if r.state == "deleted"}

        # 3) Build the catalog from allowed records only (no body stored).
        catalog = _Catalog()
        vectors = {}
        for r in allowed:
            catalog.add(r)
        try:
            terms = _query_terms(question)
            hit = catalog.lexical(terms)
            self.last_trace["fts_hits"] = list(hit)
            # 4) Optional local semantic channel: only granted records are encoded.
            if self.encoder is not None:
                texts = [r.body() for r in allowed]
                self.last_trace["encoded"] = [r.id for r in allowed]
                try:
                    raw = self.encoder.encode([question] + texts)
                    vecs = [[float(x) for x in v] for v in raw]
                    if len(vecs) != len(texts) + 1:
                        raise ValueError("Unexpected encoder output")
                    qv = vecs[0]
                    for r, vec in zip(allowed, vecs[1:]):
                        vectors[r.id] = _cosine(qv, vec)
                except Exception:
                    vectors = {}

            # 5) Eligibility and ranking (all on granted records only).
            q = normalize(question)
            meaningful = [t for t in terms if len(t) > 1 and t not in _GENERIC]
            codes = _extract_codes(question)
            quoted = _quoted(question)
            best_sim = max(vectors.values()) if vectors else None
            eligible = {}
            for r in allowed:
                if r.series and (r.series in closed or head_of.get(r.series) is not r):
                    continue  # superseded versions are considered only as history below
                body = r.body()
                body_tokens = set(_tokens(body))
                covered = [t for t in meaningful if t in body_tokens]
                cov = len(covered) / len(meaningful) if meaningful else 0.0
                code_ok = bool(codes) and codes.issubset(body_tokens)
                if codes and not code_ok:
                    continue
                quote_ok = any(normalize(p) in normalize(body) for p in quoted)
                lexical_ok = (
                    r.id in hit
                    and (cov >= 0.30 or (len(covered) >= 2 and cov >= 0.18) or code_ok or quote_ok)
                ) or (quote_ok and cov > 0)
                sim = vectors.get(r.id)
                sem_ok = (
                    sim is not None
                    and math.isfinite(sim)
                    and sim >= VECTOR_MIN
                    and sim >= (best_sim or 0) - VECTOR_SPREAD
                )
                # A vector may only rerank records that already share literal
                # terms with the question.  Pure similarity could otherwise let
                # an unrelated granted record (e.g. tea for "紫砂壶") answer a
                # factual question with no lexical basis.  This keeps abstain
                # behaviour identical with and without the optional encoder.
                if not lexical_ok:
                    continue
                score = cov + 0.02 * len(covered) + (0.6 if code_ok else 0.0) + (0.4 if quote_ok else 0.0)
                if sem_ok:
                    score += 0.08 * sim
                if r.state in ("cancelled", "done", "tentative"):
                    score -= 0.05
                eligible[r.id] = score

            # 6) Explicit attributes: the record must itself contain the asked field.
            #    Single-clause questions are strict (no source -> no answer).  In a
            #    multi-clause question one record may carry the numeric part while
            #    another carries the rest; strict support only boosts ranking.
            had_candidates = bool(eligible)
            clauses = _clauses(question) or [question]
            attr_clauses = [c for c in clauses if _NUMERIC_ASK.search(c) or _ASKED_IDS.search(c)]
            if attr_clauses and len(clauses) == 1:
                eligible = {
                    k: v for k, v in eligible.items() if supports_detail_strict(attr_clauses[0], own[k])
                }
            elif attr_clauses:
                for k in list(eligible):
                    if any(supports_detail_strict(c, own[k]) for c in attr_clauses):
                        eligible[k] += 0.25
                    elif not _covered([t for t in meaningful if len(t) > 1], own[k].body()):
                        # multi-clause, but this record matches nothing asked at all
                        eligible.pop(k, None)

            ranked = sorted(
                (own[k] for k in eligible),
                key=lambda r: (-eligible[r.id], -r.at.timestamp(), r.id),
            )
            if not ranked:
                why = (
                    "attribute_not_supported"
                    if had_candidates and attr_clauses and len(clauses) == 1
                    else "no_evidence"
                )
                return Result(
                    "insufficient",
                    (
                        "查到了相关记录，但原文没有所需的具体信息，不能补猜。"
                        if why == "attribute_not_supported"
                        else "在获准的本地资料里没有查到可核对的记录，不能据此推测。"
                    ),
                    reason=why,
                )

            best = eligible[ranked[0].id]
            keep = [r for r in ranked if eligible[r.id] >= best * RELATIVE_KEEP]
            # Cap the number of full candidate reads (across current + history).
            keep = keep[:MAX_CANDIDATES]

            # 7) Verified checkout of each candidate.  Fingerprint, owner, kind,
            #    grant and state are re-checked; anything stale is dropped.
            used_reads = []
            verified = {}
            for r in keep:
                fresh, why = self._verify(r, grant, now)
                used_reads.append({"ref": r.id, "phase": "verify", "accepted": fresh is not None, "reason": why})
                if fresh is not None:
                    verified[r.id] = fresh
                else:
                    self.last_trace["dropped"].append({"ref": r.id, "reason": why})
            current = [r for r in keep if r.id in verified]
            if not current:
                return Result(
                    "insufficient",
                    "相关资料在核对原文时已变化、被删除或不再获准，不能引用旧内容。",
                    used_reads=tuple(used_reads),
                    reason="source_changed",
                )

            # 8) Conflicts among current, non-series-linked assertions.
            pairs = []
            for i, a in enumerate(current):
                if a.state in ("cancelled", "done", "tentative"):
                    continue
                for b in current[i + 1 :]:
                    if b.state in ("cancelled", "done", "tentative"):
                        continue
                    if _conflicts(a, b, meaningful, question):
                        pairs.append((a, b))
            if pairs:
                picked = []
                for a, b in pairs:
                    for r in (a, b):
                        if r.id not in {x.id for x in picked} and len(picked) < self.max_evidence:
                            picked.append(r)
                evidence = tuple(self._item(r, question, meaningful, "conflict") for r in picked)
                self.last_trace["evidence"] = [e.ref for e in evidence]
                lines = []
                for a, b in pairs[:2]:
                    lines.append(
                        f"两处说法不一致：{a.at:%m月%d日 %H:%M} 的{SOURCE_LABEL.get(a.kind, a.kind)}"
                        f"与 {b.at:%m月%d日 %H:%M} 的{SOURCE_LABEL.get(b.kind, b.kind)}"
                        "说的是同一件事的不同版本，且没有明确的更新关系。我不替你裁决，请确认以哪一条为准。"
                    )
                text = "\n".join(lines) + "\n" + self._compose(evidence, question)
                return Result(
                    "clarify",
                    self._finalize(text, evidence),
                    citations=evidence,
                    evidence=evidence,
                    used_reads=tuple(used_reads),
                    reason="conflict",
                    conflict=True,
                    choices=tuple(dict.fromkeys(e.kind for e in evidence)),
                )

            # 9) Select minimal evidence: current supports first, then older
            #    versions of selected series (bounded), never more than the cap.
            supports = current[: self.max_evidence]
            chosen = {r.id for r in supports}
            historical = []
            for s in {r.series for r in supports if r.series}:
                head = head_of.get(s)
                if head is None or head.id not in chosen:
                    continue
                older = [
                    r
                    for r in allowed
                    if r.series == s
                    and (r.at, r.revision, r.id) < (head.at, head.revision, head.id)
                ]
                older.sort(key=lambda r: (r.at, r.revision, r.id), reverse=True)
                for old in older:
                    if len(supports) + len(historical) >= self.max_evidence:
                        break
                    if old.id in chosen:
                        continue
                    # Default: only clearly relevant older versions; history=True
                    # also attaches low-relevance superseded wording.
                    if not history and not _relevant(old, meaningful, codes, quoted):
                        continue
                    fresh, why = self._verify(old, grant, now, historical=True)
                    used_reads.append(
                        {"ref": old.id, "phase": "verify-history", "accepted": fresh is not None, "reason": why}
                    )
                    if fresh is not None:
                        historical.append(fresh)
                        chosen.add(old.id)

            selected = [(r, "support") for r in supports] + [(r, "historical") for r in historical]
            evidence = tuple(self._item(r, question, meaningful, role) for r, role in selected)
            self.last_trace["evidence"] = [e.ref for e in evidence]

            # 10) Compose with bounded evidence only.
            text = self._compose(evidence, question)
            notes = []
            for r in supports:
                if not r.series:
                    continue
                older = [
                    x
                    for x in allowed
                    if x.series == r.series and (x.at, x.revision, x.id) < (r.at, r.revision, r.id)
                ]
                if older:
                    oldest = min(older, key=lambda x: (x.at, x.revision, x.id))
                    notes.append(
                        f"更正说明：同一事项以 {r.at:%m月%d日 %H:%M} 的记录为准（有明确更新关系）；"
                        f"旧说法（{oldest.at:%m月%d日 %H:%M}）仅作历史对照。"
                    )
            if notes:
                text = text + "\n" + "\n".join(dict.fromkeys(notes))
            return Result(
                "answered",
                self._finalize(text, evidence),
                citations=evidence,
                evidence=evidence,
                used_reads=tuple(used_reads),
                reason="ok",
            )
        finally:
            catalog.close()

    # -- composing / evidence helpers ---------------------------------------
    def _finalize(self, text, evidence):
        """Ensure every answer carries per-item citations, even from a custom composer."""
        text = str(text)
        text = text.replace("\x00", "")[:8000]
        missing = [e for e in evidence if e.cite() not in text]
        if missing:
            text += "\n来源：" + " ".join(e.cite() for e in missing)
        return text

    def _item(self, r, question, meaningful, role="support"):
        excerpt = _snippet(r.text, meaningful)
        hint = _quoted_hint(r.text, question)
        if hint and hint not in excerpt and len(hint) <= MAX_SNIPPET:
            excerpt = hint
        return EvidenceItem(
            ref=r.id,
            kind=r.kind,
            at=r.at,
            said_at=r.said_at,
            due=r.due,
            state=r.state,
            excerpt=excerpt,
            role=role,
            locator=r.locator,
            series=r.series,
            revision=r.revision,
        )

    def _compose(self, evidence, question):
        if self.composer is None:
            return compose_citations(evidence)
        try:
            # The composer gets only plain minimal dicts: ref/kind/time/state/
            # excerpt/role.  No locator, archive, reader, grant, encoder or tool.
            out = self.composer(tuple(item.brief() for item in evidence))
        except Exception:
            return compose_citations(evidence)
        if not isinstance(out, str) or not out.strip():
            return compose_citations(evidence)
        return out[:4000]


def _cosine(a, b):
    try:
        if len(a) != len(b) or not a:
            return 0.0
        dot = sum(x * y for x, y in zip(a, b))
        na = math.sqrt(sum(x * x for x in a))
        nb = math.sqrt(sum(y * y for y in b))
        return dot / (na * nb) if na and nb else 0.0
    except Exception:
        return 0.0


def _relevant(r, meaningful, codes, quoted):
    body = r.body()
    if codes and codes.issubset(set(_tokens(body))):
        return True
    if any(normalize(p) in normalize(body) for p in quoted):
        return True
    return bool(_covered(meaningful, body))


def _snippet(text, terms, cap=MAX_SNIPPET):
    """A bounded excerpt; prefer the clause covering most query terms."""
    flat = " ".join(text.split())
    if len(flat) <= cap:
        return flat
    q = set(terms)
    clauses = [c for c in re.split(r"(?<=[。！？；;!?])|\n", flat) if c.strip()]
    best = max(clauses, key=lambda c: (len(q.intersection(_tokens(c))), -len(c)), default=flat).strip()
    if len(best) <= cap:
        return best
    window = max(
        (best[i : i + cap] for i in range(0, max(1, len(best) - cap + 1), 12)),
        key=lambda s: len(q.intersection(_tokens(s))),
    )
    return window


def _quoted_hint(text, question):
    for phrase in _quoted(question):
        if phrase in text:
            i = text.index(phrase)
            return text[max(0, i - 20) : i + len(phrase) + 20]
    return ""


# -- conflict / update heuristics -------------------------------------------


def _values(r):
    """Comparable fact values: prices, dates, times, quantities, codes."""
    body = normalize(r.body())
    vals = set()
    for m in re.finditer(r"\d+(?:\.\d+)?\s*(?:元|块|角|万|分钟|小时|点|号|月|日|天|个|次|人|公里|分)", body):
        vals.add(re.sub(r"\s+", "", m.group(0)))
    for m in re.finditer(r"[一二三四五六七八九十百千万两]+(?:元|块|角|万|分钟|小时|点|月|日|号|天|个|次|人|公里)", body):
        vals.add(m.group(0))
    for m in re.finditer(r"\b\d{1,2}:\d{2}\b", body):
        vals.add(m.group(0))
    for m in re.finditer(r"[a-z]?\d{2,6}", body):
        vals.add(m.group(0))
    return vals


def _polarity(r):
    body = normalize(r.body())
    neg = re.search(r"不是|没有|不用|不能|不去|不吃|不参加|取消|停业|关了|不再|未|没", body)
    pos = re.search(r"是|有|会去|参加|开放|营业|可以", body)
    if neg and pos:
        return "neg" if re.search(r"取消|停业|关了|不去|不吃|不参加|不再|没有|不用|不能", body) else None
    if neg:
        return "neg"
    if pos:
        return "pos"
    return None


def _conflicts(a, b, meaningful, question):
    """Conservative: current, parallel statements about the same asked matter
    with differing values and no explicit correction link.

    Requires high textual containment so unrelated facts that merely share a
    topic (e.g. a diary deadline and a task time) are not flagged.
    """
    if a.series and a.series == b.series:
        return False
    ta, tb = set(_tokens(a.body())), set(_tokens(b.body()))
    if not ta or not tb:
        return False
    inter = ta & tb
    anchors = [t for t in meaningful if len(t) > 1 and t in inter]
    if not anchors:
        return False
    containment = len(inter) / min(len(ta), len(tb))
    if containment < 0.42:
        return False
    va, vb = _values(a), _values(b)
    if va and vb and va != vb and not (va & vb):
        return True
    pa, pb = _polarity(a), _polarity(b)
    if pa and pb and pa != pb:
        return True
    return False
