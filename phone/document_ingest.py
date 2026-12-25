"""S10 helper: turn already-extracted text into page-level Page records.

PDF/OCR extraction itself is intentionally out of scope (no PDF library is
installed in the product Python).  Callers pass either:

* a UTF-8 text file whose pages are separated by form-feed ``\\f`` or a line
  ``--- page N ---`` / ``=== 第N页 ===``; or
* an already-extracted JSON object ``{"title": ..., "at": "ISO", "pages": [{"page": 1, "text": ...}]}``.

Every produced page keeps the caller's owner, document id and time.  Nothing
here opens anything except the explicit files passed in; no directory scan,
no network, no model.
"""

from __future__ import annotations

import datetime as dt
import json
import re
from pathlib import Path

from document_catalog import Page

_MARK = re.compile(r"^\s*(?:---\s*page\s*(\d+)\s*---|===\s*第\s*(\d+)\s*页\s*===)\s*$", re.I)


def parse_text(text, *, owner, doc_id, title, at):
    """Split extracted text into Page records.

    A form feed starts a new page.  Alternatively a marker line sets the
    explicit page number for the following text.  Blank pages are skipped.
    """
    if not isinstance(text, str):
        raise ValueError("Text must be a string")
    if isinstance(at, str):
        at = dt.datetime.fromisoformat(at)
    chunks = text.split("\f")
    pages = []
    auto = 0
    for chunk in chunks:
        explicit = None
        body = []
        for line in chunk.splitlines():
            m = _MARK.match(line)
            if m:
                if explicit is not None and body:
                    pages.append((explicit, "\n".join(body)))
                    body = []
                explicit = int(m.group(1) or m.group(2))
                continue
            body.append(line)
        content = "\n".join(body).strip()
        if not content:
            continue
        auto += 1
        number = explicit if explicit is not None else auto
        pages.append((number, content))
    return [
        Page(owner, doc_id, title, number, at, content, f"doc/{doc_id}/p{number}")
        for number, content in pages
    ]


def load_text_file(path, *, owner, doc_id, title=None, at=None):
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(path)
    at = at or dt.datetime.fromtimestamp(path.stat().st_mtime).replace(microsecond=0)
    return parse_text(
        path.read_text(encoding="utf-8"),
        owner=owner,
        doc_id=doc_id,
        title=title or path.stem,
        at=at,
    )


def load_json(path, *, owner, doc_id=None, at=None):
    """Load ``{"title", "at", "pages": [{"page", "text"}]}``."""
    path = Path(path)
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("pages"), list):
        raise ValueError("Invalid extracted document JSON")
    title = data.get("title") or path.stem
    doc = doc_id or data.get("doc_id") or re.sub(r"[^A-Za-z0-9_-]", "-", path.stem)[:80] or "doc"
    at = at or (dt.datetime.fromisoformat(data["at"]) if data.get("at") else None) or dt.datetime.fromtimestamp(
        path.stat().st_mtime
    ).replace(microsecond=0)
    pages = []
    for entry in data["pages"]:
        if not isinstance(entry, dict) or not isinstance(entry.get("text"), str) or not entry["text"].strip():
            continue
        number = entry.get("page")
        if type(number) is not int or number < 1:
            raise ValueError("Invalid page number")
        pages.append(Page(owner, doc, title, number, at, entry["text"], f"doc/{doc}/p{number}"))
    return pages
