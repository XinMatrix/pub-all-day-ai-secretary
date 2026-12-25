"""S10: extract text from an explicitly chosen Word ``.docx`` into page records.

Only the Python standard library is used (``zipfile`` + ``xml.etree``); no
network, no third-party package, no directory scan.  Pages are split at
explicit page breaks (``w:br w:type="page"`` or a paragraph with page-break
before) and at top-level headings (``Heading1``…) so a long contract still
has useful page-level citations.  Tables are flattened row by row.

Public API:
    extract_docx(path) -> list[str]  # page texts, in order, empty pages skipped
    load_docx(path, owner, doc_id, title=None, at=None) -> (pages, info)
    convert_docx(docx_path, owner, documents_dir, doc_id=None, title=None, now=None)

Writes the same ``{"doc_id","title","at","pages":[{"page","text"}]}`` JSON that
``document_source.load_documents`` reads, so local ``Research`` answers cite
the page.  No OCR: scanned images inside a docx are not read.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import zipfile
from pathlib import Path

from document_catalog import Page

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_SAFE = re.compile(r"[^A-Za-z0-9_-]+")
_PAGE_BREAK_BEFORE = re.compile(r"<w:pageBreakBefore\b", re.I)


def _tag(name):
    return "{%s}%s" % (W_NS, name)


def _text_of(paragraph):
    parts = []
    for node in paragraph.iter():
        if node.tag == _tag("t"):
            parts.append(node.text or "")
        elif node.tag == _tag("tab"):
            parts.append("\t")
        elif node.tag == _tag("br") and node.attrib.get(_tag("type")) == "textWrapping":
            parts.append("\n")
    return "".join(parts).strip()


def _has_page_break(paragraph):
    for node in paragraph.iter():
        if node.tag == _tag("br") and node.attrib.get(_tag("type")) == "page":
            return True
        if node.tag == _tag("lastRenderedPageBreak"):
            return True
    ppr = paragraph.find(_tag("pPr"))
    return bool(ppr is not None and ppr.find(_tag("pageBreakBefore")) is not None)


def _style(paragraph):
    ppr = paragraph.find(_tag("pPr"))
    if ppr is None:
        return ""
    style = ppr.find(_tag("pStyle"))
    return style.attrib.get(_tag("val"), "") if style is not None else ""


def extract_docx(path):
    """Return a list of page texts from a .docx (explicit file only)."""
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(path)
    if path.suffix.lower() != ".docx":
        raise ValueError("Only .docx files are supported")
    try:
        with zipfile.ZipFile(path) as archive:
            names = set(archive.namelist())
            if "word/document.xml" not in names:
                raise ValueError("Not a Word document")
            xml = archive.read("word/document.xml")
    except zipfile.BadZipFile as exc:
        raise ValueError("Invalid .docx file") from exc
    import xml.etree.ElementTree as ET

    try:
        root = ET.fromstring(xml)
    except ET.ParseError as exc:
        raise ValueError("Unreadable document XML") from exc
    body = root.find(_tag("body"))
    if body is None:
        return []
    pages = []
    current = []
    len_used = 0

    def flush():
        nonlocal current, len_used
        text = "\n".join(line for line in current if line).strip()
        if text:
            pages.append(text)
        current = []
        len_used = 0

    def add_line(line):
        nonlocal len_used
        if not line:
            return
        # Keep one page bounded; a very long paragraph is split by sentence.
        if len_used + len(line) + 1 > 4000 and current:
            flush()
        if len(line) > 4000:
            for i in range(0, len(line), 3000):
                current.append(line[i:i + 3000])
                flush()
            return
        current.append(line)
        len_used += len(line) + 1

    for child in list(body):
        if child.tag == _tag("p"):
            if _has_page_break(child) and current:
                flush()
            text = _text_of(child)
            style = _style(child)
            if text and re.match(r"Heading[1-2]|标题[12]", style, re.I) and current:
                flush()
            for line in (text or "").split("\n"):
                add_line(line)
            if _has_page_break(child):
                flush()
        elif child.tag == _tag("tbl"):
            for row in child.iter(_tag("tr")):
                cells = []
                for cell in row.findall(_tag("tc")):
                    text = " ".join(_text_of(p) for p in cell.iter(_tag("p"))).strip()
                    if text:
                        cells.append(text)
                add_line(" | ".join(cells))
            add_line("")
    flush()
    return pages


def load_docx(path, *, owner, doc_id, title=None, at=None):
    """Extract a docx into ``Page`` records; returns ``(pages, info)``."""
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(path)
    if isinstance(at, str):
        at = dt.datetime.fromisoformat(at)
    at = at or dt.datetime.fromtimestamp(path.stat().st_mtime).replace(microsecond=0)
    texts = extract_docx(path)
    safe = _SAFE.sub("-", doc_id or path.stem)[:80] or "doc"
    title = (title or path.stem)[:200]
    pages = [
        Page(owner, safe, title, i + 1, at, text, f"doc/{safe}/p{i + 1}")
        for i, text in enumerate(texts)
    ]
    info = {"doc_id": safe, "title": title, "at": at.isoformat(timespec="seconds"),
            "pages": len(pages), "empty": not pages}
    return pages, info


def convert_docx(docx_path, owner, documents_dir, *, doc_id=None, title=None, now=None):
    """Write one owner's ``<doc_id>.json`` document from an explicit .docx."""
    if not owner or "/" in owner or "\\" in owner or owner in (".", ".."):
        raise ValueError("Invalid owner")
    at = now or dt.datetime.now().replace(microsecond=0)
    if isinstance(at, str):
        at = dt.datetime.fromisoformat(at)
    safe = _SAFE.sub("-", doc_id or Path(docx_path).stem)[:80] or "doc"
    pages, info = load_docx(docx_path, owner=owner, doc_id=safe, title=title, at=at)
    target = Path(documents_dir) / owner / (safe + ".json")
    if not pages:
        return dict(info, json_path=str(target), written=False)
    payload = {
        "doc_id": safe,
        "title": info["title"],
        "at": info["at"],
        "pages": [{"page": p.page, "text": p.text} for p in pages],
    }
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, target)
    return dict(info, json_path=str(target), written=True)


def main(argv=None):
    import argparse

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--docx", type=Path, required=True)
    parser.add_argument("--owner", required=True)
    parser.add_argument("--dir", type=Path, required=True, help="private documents dir (outside repo)")
    parser.add_argument("--doc-id")
    parser.add_argument("--title")
    args = parser.parse_args(argv)
    try:
        info = convert_docx(args.docx, args.owner, args.dir, doc_id=args.doc_id, title=args.title)
    except Exception as exc:  # noqa: BLE001
        print("失败:", type(exc).__name__, str(exc)[:200])
        return 1
    if not info["written"]:
        print("未写入：该 Word 文档没有可抽取的文字（可能需要 OCR 或它只是图片）。")
        return 2
    print(f"已写入 {info['pages']} 页 → {info['json_path']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
