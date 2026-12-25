"""S10 foundation: local page-level document catalog (PDF-like pages, notes, exports).

The final design wants attachments and PDFs searched by page and cited back to
the exact page, only for authorised material.  This module is the local,
offline, deterministic piece:

* ``Page`` is one already-extracted page of a document owned by one device:
  ``doc_id``, ``title``, ``page`` (1-based), ``at``, ``text``, ``locator``.
  Extraction (OCR/PDF) is the caller's job; nothing here opens a file.
* ``DocumentCatalog(owner, pages)`` filters by owner first; every returned hit
  is re-checked against the same in-memory source by ``reader``.
* ``search`` uses Chinese overlapping bigrams / ASCII words (same as
  hybrid_memory) with page-level ranking; ``answer`` returns bounded evidence
  (default 3, hard 5) and a citation with document title, page number, date.
* ``Grant`` restricts by owner, optional document ids and a time window.
* No network, no model, no file paths, no tool execution.  Text is data only.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import math
import re
import unicodedata
from dataclasses import dataclass

MAX_PAGE_TEXT = 20000
MAX_PAGES = 5000
DEFAULT_LIMIT = 3
HARD_LIMIT = 5

_QUESTION = re.compile(
    r"请问|帮我|帮忙|查一下|查查|找一下|回忆一下|搜一下|告诉我|一下|是不是|有没有|能不能|可不可以|"
    r"哪些|哪个|哪家|哪条|哪次|哪位|哪里|哪儿|哪一天|哪天|什么时候|几点|几号|多久|多少|怎么样|怎么|"
    r"怎样|如何|为什么|为何|我们|之前|上次|刚才|以前|现在|目前|最后|然后|另外|还有|还要|需要|应该|"
    r"可以|能够|直接|大概|大约|具体|还是|或者|以及|这个|那个|那家|这件|那件|什么|是什么|是谁|在哪|"
    r"哪一页|第几页|页|请|的|吗|呢|啊|呀|吧|了"
)


def _norm(text):
    return unicodedata.normalize("NFKC", text or "").casefold()


def _tokens(text):
    out = []
    for chunk in re.findall(r"[\u3400-\u9fff]+|[a-z0-9]+", _norm(text)):
        if chunk.isascii() or len(chunk) == 1:
            out.append(chunk)
        else:
            out.extend(chunk[i : i + 2] for i in range(len(chunk) - 1))
    return out


def _query_terms(question):
    stripped = _QUESTION.sub(" ", _norm(question))
    terms = [t for t in _tokens(stripped) if len(t) > 1 or t.isdigit()]
    # Keep ASCII codes that include digits even if one character was dropped.
    codes = re.findall(r"(?i)\b[a-z]{1,6}[- ]?\d{1,6}\b|\d{4,}", _norm(question))
    return list(dict.fromkeys(terms + [c.replace(" ", "") for c in codes]))


def fingerprint(page):
    fields = (page.owner, page.doc_id, page.title, str(page.page), page.at.isoformat(), page.text, page.locator)
    return hashlib.sha256("\x1f".join(fields).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Page:
    owner: str
    doc_id: str
    title: str
    page: int
    at: dt.datetime
    text: str
    locator: str = ""

    def __post_init__(self):
        if not isinstance(self.owner, str) or not self.owner.strip() or len(self.owner) > 80:
            raise ValueError("Invalid owner")
        if not isinstance(self.doc_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", self.doc_id):
            raise ValueError("Invalid doc_id")
        if not isinstance(self.title, str) or not self.title.strip() or len(self.title) > 200:
            raise ValueError("Invalid title")
        if type(self.page) is not int or not 1 <= self.page <= 100000:
            raise ValueError("Invalid page number")
        if not isinstance(self.at, dt.datetime) or self.at.tzinfo is not None:
            raise ValueError("at must be a naive local datetime")
        if not isinstance(self.text, str) or not self.text.strip() or len(self.text) > MAX_PAGE_TEXT:
            raise ValueError("Invalid page text")
        if not isinstance(self.locator, str) or len(self.locator) > 500:
            raise ValueError("Invalid locator")

    def cite(self):
        stamp = f"{self.at:%Y-%m-%d}"
        return f"[doc/{self.doc_id} · {self.title} · 第{self.page}页 · {stamp}]"

    def brief(self, excerpt=None):
        return {
            "doc_id": self.doc_id,
            "title": self.title,
            "page": self.page,
            "at": self.at.strftime("%Y-%m-%d %H:%M:%S"),
            "excerpt": excerpt if excerpt is not None else " ".join(self.text.split())[:140],
        }


@dataclass(frozen=True)
class DocGrant:
    owner: str
    doc_ids: frozenset[str] | None = None
    start: dt.datetime | None = None
    end: dt.datetime | None = None

    def __post_init__(self):
        if not isinstance(self.owner, str) or not self.owner.strip():
            raise ValueError("Missing owner")
        if self.doc_ids is not None:
            object.__setattr__(self, "doc_ids", frozenset(self.doc_ids))

    def allows(self, page):
        if page.owner != self.owner:
            return False
        if self.doc_ids is not None and page.doc_id not in self.doc_ids:
            return False
        if self.start is not None and page.at < self.start:
            return False
        if self.end is not None and page.at >= self.end:
            return False
        return True


@dataclass(frozen=True)
class DocHit:
    page: Page
    score: float
    terms: tuple[str, ...]


@dataclass(frozen=True)
class DocResult:
    status: str
    text: str
    evidence: tuple[DocHit, ...] = ()
    reason: str = ""

    def __post_init__(self):
        if self.status not in ("answered", "insufficient", "denied"):
            raise ValueError("Unknown status")
        if len(self.evidence) > HARD_LIMIT:
            raise ValueError("Too much evidence")

    def as_dict(self):
        return {
            "status": self.status,
            "text": self.text,
            "evidence": [dict(e.page.brief(), score=round(e.score, 4), terms=list(e.terms)) for e in self.evidence],
            "reason": self.reason,
        }


class DocumentCatalog:
    """One owner's page snapshots.  No file, network or model access."""

    def __init__(self, owner, pages, reader=None):
        if not isinstance(owner, str) or not owner.strip():
            raise ValueError("Missing owner")
        self.owner = owner
        self.reader = reader
        self._pages = {}
        for p in pages:
            if not isinstance(p, Page):
                raise ValueError("Not a Page")
            if p.owner != owner:
                continue
            key = (p.doc_id, p.page)
            old = self._pages.get(key)
            if old is not None and fingerprint(old) != fingerprint(p):
                raise ValueError("Conflicting duplicate page")
            self._pages[key] = p
        if len(self._pages) > MAX_PAGES:
            raise ValueError("Too many pages")
        self._tokens = {key: set(_tokens(p.text + " " + p.title)) for key, p in self._pages.items()}

    def _fresh(self, page):
        if self.reader is None:
            return page
        try:
            fresh = self.reader(self.owner, page.doc_id, page.page)
        except Exception:
            return None
        if not isinstance(fresh, Page) or fingerprint(fresh) != fingerprint(page):
            return None
        return fresh

    def search(self, question, grant=None, *, limit=DEFAULT_LIMIT):
        if not isinstance(question, str) or not question.strip() or len(question) > 240:
            raise ValueError("Invalid question")
        if not 1 <= limit <= HARD_LIMIT:
            raise ValueError("Invalid limit")
        grant = grant or DocGrant(self.owner)
        if grant.owner != self.owner:
            raise PermissionError("Grant belongs to another owner")
        terms = _query_terms(question)
        if not terms:
            return []
        allowed = [p for p in self._pages.values() if grant.allows(p)]
        scored = []
        for p in allowed:
            have = self._tokens[(p.doc_id, p.page)]
            covered = [t for t in terms if t in have]
            if not covered:
                continue
            # Require either a strong fraction or at least two distinct terms;
            # a single incidental bigram must not answer a page question.
            fraction = len(covered) / len(terms)
            if fraction < 0.25 and len(covered) < 2:
                continue
            score = fraction + 0.04 * len(covered)
            scored.append(DocHit(p, score, tuple(covered)))
        scored.sort(key=lambda h: (-h.score, h.page.at, h.page.doc_id, h.page.page))
        fresh = []
        for hit in scored:
            page = self._fresh(hit.page)
            if page is not None and grant.allows(page):
                fresh.append(DocHit(page, hit.score, hit.terms))
            if len(fresh) >= limit:
                break
        return fresh

    def answer(self, question, grant=None, *, limit=DEFAULT_LIMIT):
        grant = grant or DocGrant(self.owner)
        if grant.owner != self.owner:
            return DocResult("denied", "没有可用的授权，不能查询这份资料。", reason="grant_owner")
        if not self._pages:
            return DocResult("insufficient", "没有可查询的文档页。", reason="empty")
        hits = self.search(question, grant, limit=limit)
        if not hits:
            return DocResult("insufficient", "在获准的文档里没有查到可核对的页面。", reason="no_evidence")
        lines = []
        for hit in hits:
            p = hit.page
            excerpt = " ".join(p.text.split())
            if len(excerpt) > 120:
                excerpt = excerpt[:120] + "…"
            lines.append(f"《{p.title}》第{p.page}页：{excerpt} {p.cite()}")
        return DocResult("answered", "\n".join(lines), evidence=tuple(hits), reason="ok")
