"""S10 step 2: extract text from a local PDF into page-level ``Page`` records.

Uses the optional ``pypdf`` library (not vendored in the repository; install it
in a private dependency directory and put it on ``PYTHONPATH``).  Only text
that is already extractable is used: no OCR for scanned images, no rendering,
no network.  Each page becomes a ``document_catalog.Page`` so the existing
owner/grant/fingerprint/page-citation rules apply unchanged.

Caller passes explicit ``owner``, ``doc_id``, title/date and the PDF path.
Nothing here scans directories or calls models.
"""

from __future__ import annotations

import datetime as dt
import re
from pathlib import Path

from document_catalog import MAX_PAGE_TEXT, MAX_PAGES, Page

_PDF_DEPS_HINT = "pypdf is not installed in this Python (put it on PYTHONPATH)"


def _reader(path):
    try:
        from pypdf import PdfReader
    except ImportError as exc:  # pragma: no cover - depends on optional dependency
        raise RuntimeError(_PDF_DEPS_HINT) from exc
    try:
        return PdfReader(str(path), strict=False)
    except Exception as exc:  # noqa: BLE001 - library raises several error types
        raise ValueError(f"Cannot read PDF: {type(exc).__name__}") from exc


def extract_pages(path, password=None):
    """Return ``(title, page_texts)`` for a PDF. Empty/non-text pages are skipped later."""
    reader = _reader(path)
    if getattr(reader, "is_encrypted", False):
        if password is None:
            raise ValueError("PDF is encrypted; a password is required")
        try:
            if reader.decrypt(password) == 0:
                raise ValueError("PDF password is incorrect")
        except ValueError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise ValueError("PDF password is incorrect") from exc
    try:
        title = ""
        meta = reader.metadata
        if meta is not None:
            title = str(getattr(meta, "title", "") or "").strip()
        pages = []
        for number, page in enumerate(reader.pages[:MAX_PAGES], 1):
            try:
                text = page.extract_text() or ""
            except Exception:  # noqa: BLE001 - one bad page should not abort the rest
                text = ""
            text = text.replace("\x00", "").strip()
            if text:
                pages.append((number, text[:MAX_PAGE_TEXT]))
        return title, pages
    finally:
        close = getattr(reader, "stream", None)
        if close is not None:
            try:
                close.close()
            except Exception:
                pass


def load_pdf(path, *, owner, doc_id, title=None, at=None, password=None):
    """Extract a PDF into ``Page`` records (skips pages with no extractable text).

    Returns ``(pages, info)`` where info has ``pages`` (extracted), ``total``
    (PDF page count), ``title``, ``at`` and ``empty`` (True if no text at all,
    e.g. a scanned PDF needing OCR outside this module).
    """
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(path)
    if isinstance(at, str):
        at = dt.datetime.fromisoformat(at)
    at = at or dt.datetime.fromtimestamp(path.stat().st_mtime).replace(microsecond=0)
    found_title, raw_pages = extract_pages(path, password=password)
    title = (title or found_title or path.stem).strip()[:200]
    safe = re.sub(r"[^A-Za-z0-9_-]", "-", doc_id or path.stem)[:80] or "doc"
    pages = [
        Page(owner, safe, title, number, at, text, f"doc/{safe}/p{number}")
        for number, text in raw_pages
    ]
    reader = _reader(path)
    try:
        total = len(reader.pages)
    finally:
        try:
            reader.stream.close()
        except Exception:
            pass
    info = {
        "title": title,
        "at": at.isoformat(timespec="seconds"),
        "pages": len(pages),
        "total": total,
        "empty": not pages,
        "doc_id": safe,
    }
    return pages, info
