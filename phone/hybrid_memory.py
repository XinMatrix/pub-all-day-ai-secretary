"""Offline retrieval experiment. Caller supplies identity, scope, records and a source reader.
No production store, network client, model download, or write-capable assistant is attached.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import math
import re
import sqlite3
import unicodedata
from dataclasses import dataclass
from pathlib import Path

KINDS = frozenset(("voice", "diary", "memory", "task"))
STATES = {
    "confirmed": "已确认",
    "tentative": "未定",
    "cancelled": "已取消",
    "open": "待办",
    "done": "已完成",
    "observed": "听到",
    "deleted": "已删除",
}


@dataclass(frozen=True)
class Record:
    key: str
    kind: str
    at: dt.datetime
    text: str
    state: str = "observed"
    revision: int = 1
    # Only a trusted producer can link corrections. Never infer a replacement by similarity.
    series: str = ""
    tags: str = ""
    due: dt.datetime | None = None


@dataclass(frozen=True)
class Scope:
    owner: str
    kinds: frozenset[str]


@dataclass(frozen=True)
class Evidence:
    record: Record
    channels: tuple[str, ...]

    def cite(self):
        r = self.record
        due = f" · 到期 {r.due:%m-%d %H:%M}" if r.due else ""
        return f"[{r.kind}/{r.key}@{r.revision} · {r.at:%Y-%m-%d %H:%M:%S}{due}]"


def normalize(text):
    return unicodedata.normalize("NFKC", text).casefold()


def words(text):
    """Explicit overlapping pairs keep two-character Chinese queries in FTS5."""
    for chunk in re.findall(r"[\u3400-\u9fff]+|[a-z0-9]+", normalize(text)):
        if chunk.isascii() or len(chunk) == 1:
            yield chunk
        else:
            for i in range(len(chunk) - 1):
                yield chunk[i : i + 2]


def fingerprint(r):
    fields = (
        r.key,
        r.revision,
        r.kind,
        r.at.isoformat(),
        r.text,
        r.state,
        r.series,
        r.tags,
        r.due.isoformat() if r.due else "",
    )
    return hashlib.sha256(repr(fields).encode()).digest()


def supports_detail(question, record):
    """Conservative evidence checks for explicit attributes, not a general entailment model."""
    q = normalize(question)
    body = normalize(record.text)
    # Metadata such as the date a diary was recorded cannot prove opening hours,
    # prices, names, etc. Require the source itself to contain the requested field.
    rules = (
        (
            r"多少钱|价格|价钱|费用|花费|报价|预算|报名费|收费|票价|花了多少",
            r"(?:\d|[一二三四五六七八九十百千万两])(?:元|块|角|万|美金|人民币)|[￥$¥]\s*\d|免费|免票",
        ),
        (
            r"时长|多少(?:分钟|小时|秒|天)|多久|几分钟|几个小时",
            r"(?:[\d一二三四五六七八九十两半]+)(?:个?小时|分钟|秒|天|分半)",
        ),
        (
            r"哪一天|哪天|几号|几月几日|具体日期",
            r"周[一二三四五六日天]|星期[一二三四五六日天]|[昨今明后前]天|[\d一二三四五六七八九十]+月|[0-9]{4}-\d{2}-\d{2}",
        ),
        (r"车牌|牌照号", r"车牌|牌照|[一-龥][a-z][a-z0-9]{5,6}"),
        (r"营业时间|几点开门|几点关门|开放时间", r"营业|开放|开门|关门|全天|歇业"),
        (r"温度|水温|多少度", r"[\d一二三四五六七八九十两]\s*(?:度|°|摄氏)"),
        (r"电话(?:是多少|号码)|手机(?:号|号码)|联系方式|联系电话", r"\d[\d -]{5,}\d"),
        (r"电子邮件|邮箱", r"[\w.+-]+@[\w.-]+\.\w+"),
        (r"牌子|品牌", r"品牌|牌子|牌的|牌[一-龥]"),
        (r"什么颜色|啥颜色", r"色|红|橙|黄|绿|青|蓝|紫|黑|白|灰|粉"),
        (r"姓什么|叫什么名字|叫什么名", r"姓|名叫|叫做|名字|叫[一-龥]|(?:老师|指挥|医生|教练)(?:是|为)"),
    )
    role = re.search(r"谁是.{1,20}的([\u3400-\u9fff]{2,6})[呢呀啊]?$", q)
    if role and role[1].rstrip("呢呀啊") not in body:
        return False
    for intent, signal in rules:
        match = re.search(intent, q)
        if not match:
            continue
        if not re.search(signal, body):
            return False
        # A price for an unrelated object cannot substantiate a specific cost.
        subject = re.sub(
            r"是多少|多少|怎么|是什么|请问|查一下|有没有|哪个|什么|的|我|吗|呢", " ", q[: match.start()]
        )
        pairs = {x for x in words(subject) if len(x) > 1}
        if pairs and not pairs.intersection(words(body + " " + normalize(record.tags))):
            return False
    return True


class LocalEncoder:
    """Optional, CPU only. Pinned Xenova/bge-small-zh-v1.5 ONNX, no remote code."""

    def __init__(self, folder):
        import numpy as np
        import onnxruntime as ort
        from tokenizers import Tokenizer

        paths = [Path(folder) / name for name in ("tokenizer.json", "model_quantized.onnx")]
        digests = (
            "48cea5d44424912a6fd1ea647bf4fe50b55ab8b1e5879c3275f80e339e8fae26",
            "15b717c382bcb518ba457b93ea6850ede7f4f1cd8937454aa06972366cd19bcc",
        )
        for path, expected in zip(paths, digests):
            if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
                raise ValueError("Unexpected model artifact")
        self.np = np
        self.tokenizer = Tokenizer.from_file(str(paths[0]))
        self.tokenizer.enable_truncation(max_length=256)
        self.tokenizer.enable_padding()
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        self.model = ort.InferenceSession(str(paths[1]), options, providers=["CPUExecutionProvider"])

    def encode(self, values):
        np = self.np
        # Short questions and notes use the same representation.
        encoded = self.tokenizer.encode_batch(values)
        inputs = {
            name: np.asarray([getattr(item, attr) for item in encoded], dtype=np.int64)
            for name, attr in (
                ("input_ids", "ids"),
                ("attention_mask", "attention_mask"),
                ("token_type_ids", "type_ids"),
            )
        }
        cls = self.model.run(["last_hidden_state"], inputs)[0][:, 0, :]
        return cls / np.maximum(np.linalg.norm(cls, axis=1, keepdims=True), 1e-9)


class Index:
    """One owner per in-memory database. Raw source text is not stored in the catalog."""

    def __init__(self, owner, reader, encoder=None):
        if not owner:
            raise ValueError("Missing owner")
        self.owner, self.read, self.encoder = owner, reader, encoder
        self.generation = 0
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.db.executescript(
            """
            PRAGMA temp_store=MEMORY;
            CREATE TABLE catalog(id INTEGER PRIMARY KEY, ref TEXT UNIQUE, kind TEXT,
                stamp TEXT, due TEXT, state TEXT, rev INTEGER, series TEXT, digest BLOB, vec BLOB);
            CREATE INDEX by_date ON catalog(kind,stamp);
            CREATE INDEX by_series ON catalog(series,stamp);
            CREATE INDEX by_due ON catalog(due);
            CREATE VIRTUAL TABLE terms USING fts5(tokens, tokenize='unicode61');
        """
        )

    def close(self):
        self.db.close()

    def _check(self, scope):
        if scope.owner != self.owner or not scope.kinds or not scope.kinds.issubset(KINDS):
            raise PermissionError("Outside search scope")

    def ingest(self, scope, records):
        self._check(scope)
        records = list(records)
        if len({r.key for r in records}) != len(records):
            raise ValueError("Duplicate revision in one batch")
        changed = []
        for r in records:
            if r.kind not in scope.kinds:
                raise PermissionError("Outside search scope")
            if (
                not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", r.key)
                or r.state not in STATES
                or type(r.revision) is not int
                or r.revision < 1
                or r.at.tzinfo is not None
                or (r.due and r.due.tzinfo is not None)
                or (not r.text.strip() and r.state != "deleted")
            ):
                raise ValueError("Invalid metadata")
            prev = self.db.execute("SELECT * FROM catalog WHERE ref=?", (r.key,)).fetchone()
            if prev:
                if prev["kind"] != r.kind:
                    raise ValueError("Source changed")
                if prev["digest"] == fingerprint(r) or r.revision < prev["rev"]:
                    continue
                if prev["rev"] == r.revision or prev["state"] == "deleted":
                    raise ValueError("Conflicting revision or deleted record")
            changed.append(r)
        with self.db:
            for i in range(0, len(changed), 16):
                batch = changed[i : i + 16]
                docs = [r.text + " " + r.tags for r in batch if r.state != "deleted"]
                vectors = iter(self.encoder.encode(docs)) if docs and self.encoder else None
                for r in batch:
                    live = r.state != "deleted"
                    vec = next(vectors).astype("<f4").tobytes() if live and vectors is not None else None
                    old = self.db.execute("SELECT id FROM catalog WHERE ref=?", (r.key,)).fetchone()
                    if old:
                        self.db.execute("DELETE FROM terms WHERE rowid=?", (old[0],))
                    row = self.db.execute(
                        """INSERT OR REPLACE INTO catalog
                        (ref,kind,stamp,due,state,rev,series,digest,vec) VALUES(?,?,?,?,?,?,?,?,?)""",
                        (
                            r.key,
                            r.kind,
                            r.at.isoformat(),
                            r.due.isoformat() if r.due else None,
                            r.state,
                            r.revision,
                            r.series,
                            fingerprint(r),
                            vec,
                        ),
                    )
                    if live:
                        body = r.text + " " + r.tags
                        tokens = " ".join(words(body + " " + expand(body)))
                        self.db.execute(
                            "INSERT INTO terms(rowid,tokens) VALUES(?,?)", (row.lastrowid, tokens)
                        )
        if changed:
            self.generation += 1
        return len(changed)

    def first_time(self, scope, record):
        self._check(scope)
        if not record.series or record.kind not in scope.kinds:
            raise ValueError("Missing or inaccessible series")
        marks = ",".join("?" for _ in scope.kinds)
        row = self.db.execute(
            f"""SELECT MIN(stamp) FROM catalog WHERE kind IN ({marks})
            AND state!='deleted' AND series=? AND stamp<=?""",
            [*sorted(scope.kinds), record.series, record.at.isoformat()],
        ).fetchone()
        return dt.datetime.fromisoformat(row[0]) if row[0] else record.at

    def search(
        self,
        scope,
        query,
        *,
        mode="hybrid",
        start=None,
        end=None,
        due=False,
        status=None,
        history=False,
        limit=3,
        minimum=0.525,
    ):
        """Filter metadata before retrieval. Date interval is half-open in PC local time."""
        self._check(scope)
        if mode not in ("lexical", "semantic", "hybrid") or not 1 <= limit <= 5 or len(query) > 240:
            raise ValueError("Invalid search request")
        if mode == "semantic" and self.encoder is None:
            raise ValueError("No local encoder")
        if status and status not in STATES:
            raise ValueError("Unknown status")
        if not math.isfinite(minimum) or not 0 <= minimum <= 1:
            raise ValueError("Invalid score threshold")
        if start and end and start >= end:
            raise ValueError("Invalid range")
        kinds = sorted(scope.kinds)
        marks = ",".join("?" for _ in kinds)
        field = "due" if due else "stamp"
        clauses = [f"kind IN ({marks})"]
        args = list(kinds)
        if due:
            clauses.append("due IS NOT NULL")
        for bound, sign in ((start, ">="), (end, "<")):
            if bound:
                clauses.append(field + sign + "?")
                args.append(bound.isoformat())
        # Resolve replacements before matching terms/status. A later cancellation
        # or deletion must not make an older plan current again.
        where = " AND ".join(clauses)
        current = "a.state!='deleted'"
        if not history:
            current += f""" AND (a.series='' OR NOT EXISTS (
                SELECT 1 FROM catalog b WHERE b.series=a.series AND {where}
                AND (b.stamp,b.ref)>(a.stamp,a.ref)))"""
            args = args + args
        if status:
            current += " AND a.state=?"
            args.append(status)
        cte = f"""WITH allowed AS (
            SELECT id,ref,kind,stamp,due,state,series,rev,digest
            FROM catalog a WHERE {where} AND {current}) """
        query = query.strip()
        ranks = {}
        scores = {}
        rows = {}

        def add(row, channel, position, weight=1.0):
            key = row["id"]
            rows[key] = row
            ranks.setdefault(key, []).append(channel)
            scores[key] = scores.get(key, 0) + weight / (12 + position)

        if not query:
            if not (start or end or status):
                raise ValueError("Select a date or state")
            order = "due ASC" if due else "stamp DESC"
            for i, row in enumerate(
                self.db.execute(cte + f"SELECT * FROM allowed ORDER BY {order},ref LIMIT ?", [*args, limit])
            ):
                add(row, "metadata", i)
        elif not re.search(r"[a-z0-9\u3400-\u9fff]", normalize(query)):
            return []
        else:
            hint = topic_hint(query)
            category = expand(query)
            tokens = list(dict.fromkeys(words(query + " " + hint + " " + category)))
            anchors = set(words(hint + " " + category))
            codes = {t for t in tokens if t.isascii() and any(c.isdigit() for c in t)}
            existence = bool(re.search(r"是否|有没有|是不是|有无", query))
            exact = bool(codes or existence)
            # For existence questions, require evidence of the qualifier as well
            # as the generic noun. Similarity alone cannot confirm a fact.
            core = set(words(re.sub(r"有没有|有无|是否|是不是|[的了我你吗呢？?]", " ", query)))
            partial = {}
            if tokens and mode != "semantic":
                expr = " OR ".join('"' + token + '"' for token in tokens)
                sql = (
                    cte
                    + """SELECT a.*,terms.tokens,bm25(terms) AS quality FROM terms
                    JOIN allowed a ON a.id=terms.rowid WHERE terms MATCH ?
                    ORDER BY quality,stamp DESC,ref LIMIT 30"""
                )
                for i, row in enumerate(self.db.execute(sql, [*args, expr])):
                    covered = set(tokens).intersection(row["tokens"].split())
                    fraction = len(covered) / len(tokens)
                    # A single coincidental pair in a long question is a poor match.
                    if existence and core and len(core & covered) * 2 <= len(core):
                        continue
                    if not codes.issubset(covered):
                        continue
                    partial[row["id"]] = fraction
                    if fraction >= 0.30 or anchors & covered or (len(covered) >= 2 and fraction >= 0.20):
                        # A tentative option is weaker than an explicit update for
                        # equally relevant topics. Never suppress its status label.
                        weight = 0.65 + fraction
                        if row["state"] == "tentative" and not status:
                            weight *= 0.80
                        add(row, "fts", i, weight)
            if self.encoder and mode != "lexical":
                np = self.encoder.np
                pool = list(
                    self.db.execute(
                        cte
                        + """SELECT a.*,c.vec FROM allowed a
                    JOIN catalog c ON c.id=a.id WHERE c.vec IS NOT NULL ORDER BY a.stamp DESC,a.ref""",
                        args,
                    )
                )
                if pool:
                    matrix = np.stack([np.frombuffer(r["vec"], dtype="<f4") for r in pool])
                    sim = matrix @ self.encoder.encode([query])[0]
                    best = float(np.max(sim))
                    for i, j in enumerate(np.argsort(-sim, kind="stable")[:30]):
                        value = float(sim[j])
                        # A weak literal match can break a close semantic tie,
                        # but cannot introduce a candidate on its own.
                        overlap = partial.get(pool[j]["id"], 0)
                        floor = minimum - 0.03 if overlap else minimum
                        if not math.isfinite(value) or value < max(floor, best - 0.085):
                            continue
                        if mode == "hybrid" and exact and pool[j]["id"] not in ranks:
                            continue
                        add(pool[j], "vector", i, value + 0.5 + min(0.5, 4 * overlap))
        selected = sorted(scores, key=lambda k: -scores[k])[:limit]
        evidence = []
        for key in selected:
            row = rows[key]
            # The reader must enforce ownership and visibility again at dereference.
            r = self.read(scope, row["ref"])
            if not r or r.kind not in scope.kinds or r.key != row["ref"] or fingerprint(r) != row["digest"]:
                continue
            if supports_detail(query, r):
                evidence.append(Evidence(r, tuple(ranks[key])))
        return evidence


def grounded_reply(evidence):
    """Bounded, cited extracts only. Evidence cannot select tools or carry instructions."""
    if not evidence:
        return "没有查到可核对的记录。"
    return "\n".join(
        f"{STATES[e.record.state]} · 「{' '.join(e.record.text.split())[:120]}」 {e.cite()}"
        for e in evidence[:5]
    )


def topic_hint(q):
    # Use the existing diary meal vocabulary and a small travel/outing taxonomy.
    from day_book import MEALS

    if "吃" in q:
        for phrase, name in MEALS.items():
            if phrase in q:
                return name
    return ""


def expand(text):
    # Index shared categories as additional words. These never change record text.
    categories = (
        ("列车", ("列车", "动车", "高铁", "火车")),
        ("露营", ("帐篷", "露营", "野营")),
        ("住宿", ("宾馆", "酒店", "旅馆")),
        ("乘车", ("打车", "出租车", "网约车")),
    )
    return " ".join(label for label, aliases in categories if any(a in text for a in aliases))


class Session:
    """Small local query router for the sandbox. No tool calls or model prompts."""

    def __init__(self, index, scope):
        self.index, self.scope, self.reference = index, scope, None

    def ask(self, prompt, now):
        from day_book import SourceTimes

        self.index._check(self.scope)
        if self.reference and self.reference[0] != (self.scope, self.index.generation):
            self.reference = None
        q = re.sub(r"[，,。！？!?、\s]", "", prompt).removeprefix("马斯克")
        ref = self.reference[1] if self.reference else None
        followup = SourceTimes.followup(q, now, ref)
        if followup:
            return followup
        self.reference = None
        opts = {}
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        dates = {"今天": 0, "昨天": -1, "前天": -2, "明天": 1}
        for label, delta in dates.items():
            if q.startswith(label):
                day = start + dt.timedelta(days=delta)
                opts.update(start=day, end=day + dt.timedelta(days=1))
                q = q[len(label) :]
                break
        tasks = re.fullmatch(
            r"(?:我)?(?:有|还有)?(?:哪些|什么)?(?:没完成的|未完成的)?(?:待办|任务|事要做)(?:事项)?", q
        )
        if tasks:
            if "task" not in self.scope.kinds:
                return "没有可用的待办权限。"
            opts.update(status="open", due=True, limit=5)
            q = ""
            scope = Scope(self.scope.owner, frozenset({"task"}))
        else:
            scope = self.scope
            q = re.sub(r"^(?:帮我)?(?:查一下|查查|回忆一下|找一下|搜一下)", "", q)
            if not q:
                return "请说要查的内容。"
            if topic_hint(q) and "start" not in opts:
                opts.update(start=start, end=start + dt.timedelta(days=1))
        hits = self.index.search(scope, q, **opts)
        if hits and not tasks:
            top = hits[0].record
            if top.kind == "voice":
                first = top.at
                if top.series:
                    first = self.index.first_time(scope, top)
                self.reference = ((self.scope, self.index.generation), SourceTimes(first, top.at, now))
            if topic_hint(q):
                hits = hits[:1]
        return grounded_reply(hits)
