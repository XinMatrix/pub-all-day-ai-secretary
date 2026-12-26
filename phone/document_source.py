"""S10 wiring: load explicitly extracted document pages for the current owner.

A private directory (``--document-dir``) may contain documents already extracted
to the page format this project understands:

* ``*.json``  -- ``{"title","at","doc_id","pages":[{"page","text"}]}`` (document_ingest.load_json)
* ``*.txt``   -- pages separated by form feed or ``--- page N ---`` (load_text_file)

Only files directly in that directory are read (no subdirectories, no other
folders).  Every page is assigned the currently paired owner, so the existing
``DocumentCatalog`` owner/grant/fingerprint rules apply.  Nothing here extracts
PDFs itself (see ``pdf_ingest.py``), calls a model or uses the network.

``answer_documents`` returns ``(text, citations)`` or ``None`` when there is no
usable evidence, so callers can fall back to other local sources.
"""

from __future__ import annotations

import re
from pathlib import Path

from document_catalog import DocGrant, DocumentCatalog
from document_ingest import load_json, load_text_file

_SAFE = re.compile(r"[^A-Za-z0-9_-]+")


def load_documents(directory, owner, *, reader=None):
    """Load extracted documents for ``owner`` from ``directory/<owner>/``.

    The per-owner subdirectory is the isolation boundary: a newly paired phone
    with a different owner cannot read another owner's extracted documents
    even if the same root directory is configured.  Returns ``(catalog, stats)``.
    A missing directory is an empty catalog.  Unreadable individual files are
    skipped and counted in ``stats["errors"]``.
    """
    directory = Path(directory) / owner if directory else None
    stats = {"files": 0, "pages": 0, "errors": 0}
    pages = []
    if directory is not None and directory.is_dir():
        for path in sorted(directory.iterdir()):
            if not path.is_file() or path.name.startswith("."):
                continue
            suffix = path.suffix.lower()
            if suffix not in (".json", ".txt"):
                continue
            try:
                if suffix == ".json":
                    found = load_json(path, owner=owner)
                else:
                    doc_id = _SAFE.sub("-", path.stem)[:80] or "doc"
                    found = load_text_file(path, owner=owner, doc_id=doc_id, title=path.stem)
            except Exception:  # noqa: BLE001 - one bad document must not hide others
                stats["errors"] += 1
                continue
            if found:
                stats["files"] += 1
                stats["pages"] += len(found)
                pages.extend(found)
    try:
        catalog = DocumentCatalog(owner, pages, reader=reader)
    except ValueError:
        # Conflicting duplicate pages in different files: keep the first file's
        # pages only and report the conflict rather than guessing.
        stats["errors"] += 1
        seen = {}
        unique = []
        for p in pages:
            key = (p.doc_id, p.page)
            if key not in seen:
                seen[key] = p
                unique.append(p)
        catalog = DocumentCatalog(owner, unique, reader=reader)
    stats["pages"] = len(catalog._pages) if hasattr(catalog, "_pages") else stats["pages"]
    return catalog, stats


def answer_documents(catalog, question, *, limit=3):
    """Answer a question from document pages; returns ``(text, citations)`` or None."""
    if catalog is None:
        return None
    res = catalog.answer(question, DocGrant(catalog.owner), limit=limit)
    if res.status != "answered" or not res.evidence:
        return None
    citations = "\n".join(hit.page.cite() for hit in res.evidence)
    return res.text, citations


def list_documents(documents_dir, owner, *, limit=50):
    """Title/page/date list of the current owner's extracted documents (no text).

    Used by the phone's signed ``document-list/1`` page so the user can see
    which documents are searchable from the PC.  Another owner gets nothing.
    """
    catalog, stats = load_documents(documents_dir, owner)
    docs = {}
    for (_doc_id, _page), p in catalog._pages.items():
        d = docs.get(p.doc_id)
        if d is None:
            docs[p.doc_id] = {"doc_id": p.doc_id, "title": p.title, "pages": 1,
                              "at": p.at.isoformat(timespec="seconds")}
        else:
            d["pages"] += 1
            stamp = p.at.isoformat(timespec="seconds")
            if stamp < d["at"]:
                d["at"] = stamp
    ordered = sorted(docs.values(), key=lambda x: (x["at"], x["doc_id"]), reverse=True)
    ordered = ordered[:max(1, min(200, int(limit)))]
    return {"enabled": True, "files": stats["files"], "pages": stats["pages"],
            "errors": stats["errors"], "documents": ordered}


def document_list_answer(documents_dir, owner, limit=20):
    """Voice/typed answer to "电脑里有哪些文档": titles/pages/dates only."""
    info = list_documents(documents_dir, owner, limit=limit)
    docs = info["documents"]
    if not docs:
        return "电脑上还没有当前手机可查的文档。把文件转进文档目录后再问我。", ""
    shown = docs[:limit]
    parts = [f"《{d['title']}》{d['pages']} 页" for d in shown]
    more = f"（还有 {len(docs) - len(shown)} 份未列出）" if len(docs) > len(shown) else ""
    text = f"电脑上有 {len(docs)} 份可查的文档：{'；'.join(parts)}{more}。要问内容可以说「查文档 关键词」。"
    cites = "\n".join(f"[doc/{d['doc_id']} · {d['title']} · {d['at'][:10]}]" for d in shown)
    return text, cites


def purge_owner_documents(documents_dir, owner):
    """Remove one owner's extracted document pages after unpairing.

    Only ``<documents_dir>/<owner>/`` is touched (never the root or another
    owner).  Returns the list of removed file paths; missing directories are
    fine (idempotent).
    """
    if not documents_dir or not owner or "/" in owner or "\\" in owner or owner in (".", ".."):
        return []
    root = Path(documents_dir) / owner
    if not root.is_dir():
        return []
    removed = []
    for path in sorted(root.rglob("*")):
        if path.is_file():
            try:
                path.unlink()
                removed.append(str(path))
            except OSError:
                pass
    for folder in sorted((p for p in root.rglob("*") if p.is_dir()), key=lambda p: len(p.parts), reverse=True):
        try:
            folder.rmdir()
        except OSError:
            pass
    try:
        root.rmdir()
    except OSError:
        pass
    return removed
