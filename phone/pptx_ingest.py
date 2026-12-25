"""S10: extract text from an explicitly chosen PowerPoint ``.pptx`` into page records.

Standard library only (``zipfile`` + ``xml.etree``); no python-pptx needed, no
network, no directory scan.  One slide = one page; slides are ordered as in the
presentation (``p:sldIdLst`` → relationship target), not by file name.  Text
of every shape/table/group is collected in document order (one paragraph per
line); speaker notes are appended after ``备注：`` when present.  Images are not
OCR'd and charts are not read.

Public API:
    extract_pptx(path) -> list[str]          # page texts in slide order
    load_pptx(path, owner, doc_id, title=None, at=None) -> (pages, info)
    convert_pptx(pptx_path, owner, documents_dir, doc_id=None, title=None, now=None)

Writes the same ``{"doc_id","title","at","pages":[{"page","text"}]}`` JSON that
``document_source.load_documents`` reads.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import zipfile
from pathlib import Path

from document_catalog import Page

A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
P_NS = "http://schemas.openxmlformats.org/presentationml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PR_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
_SAFE = re.compile(r"[^A-Za-z0-9_-]+")


def _tag(ns, name):
    return "{%s}%s" % (ns, name)


def _rels(archive, part):
    """Map rId -> resolved zip path for one part's .rels."""
    folder, name = part.rsplit("/", 1)
    rels_path = f"{folder}/_rels/{name}.rels"
    if rels_path not in archive.namelist():
        return {}
    import xml.etree.ElementTree as ET

    root = ET.fromstring(archive.read(rels_path))
    out = {}
    for rel in root:
        rid = rel.attrib.get("Id", "")
        target = rel.attrib.get("Target", "").replace("\\", "/")
        if target.startswith("/"):
            resolved = target.lstrip("/")
        else:
            parts = (folder + "/" + target).split("/")
            stack = []
            for piece in parts:
                if piece == "..":
                    if stack:
                        stack.pop()
                elif piece and piece != ".":
                    stack.append(piece)
            resolved = "/".join(stack)
        out[rid] = resolved
    return out


def _slide_order(archive):
    """Return slide part paths in presentation order."""
    import xml.etree.ElementTree as ET

    if "ppt/presentation.xml" not in archive.namelist():
        raise ValueError("Not a PowerPoint presentation")
    pres = ET.fromstring(archive.read("ppt/presentation.xml"))
    rels = _rels(archive, "ppt/presentation.xml")
    names = set(archive.namelist())
    order = []
    for sid in pres.iter(_tag(P_NS, "sldId")):
        target = rels.get(sid.attrib.get(_tag(R_NS, "id"), ""))
        if target and target in names:
            order.append(target)
    return order


def _paragraphs_text(root):
    """All a:p paragraphs under root, one line each."""
    lines = []
    for para in root.iter(_tag(A_NS, "p")):
        parts = []
        for node in para.iter():
            if node.tag == _tag(A_NS, "t"):
                parts.append(node.text or "")
            elif node.tag == _tag(A_NS, "br"):
                parts.append("\n")
            elif node.tag == _tag(A_NS, "tab"):
                parts.append("\t")
        text = "".join(parts).strip()
        if text:
            lines.append(text)
    return lines


def _slide_text(archive, path):
    import xml.etree.ElementTree as ET

    root = ET.fromstring(archive.read(path))
    lines = _paragraphs_text(root)
    # Speaker notes, if any (appended, clearly labelled).
    rels = _rels(archive, path)
    notes = None
    for target in rels.values():
        if "notesSlide" in target and target in archive.namelist():
            notes = target
            break
    if notes:
        note_lines = _paragraphs_text(ET.fromstring(archive.read(notes)))
        # Notes slides repeat the slide number placeholder ("2"); drop bare digits.
        note_lines = [line for line in note_lines if not line.strip().isdigit()]
        if note_lines:
            lines.append("备注：")
            lines.extend(note_lines)
    return "\n".join(lines).strip()


def extract_pptx(path):
    """Return a list of slide texts (front to back) for an explicit .pptx."""
    import xml.etree.ElementTree as ET

    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(path)
    if path.suffix.lower() != ".pptx":
        raise ValueError("Only .pptx files are supported")
    try:
        with zipfile.ZipFile(path) as archive:
            order = _slide_order(archive)
            pages = []
            for slide in order:
                text = _slide_text(archive, slide)
                if text:
                    pages.append(text)
            return pages
    except zipfile.BadZipFile as exc:
        raise ValueError("Invalid .pptx file") from exc
    except ET.ParseError as exc:
        raise ValueError("Unreadable presentation XML") from exc


def load_pptx(path, *, owner, doc_id, title=None, at=None):
    """Extract a pptx into ``Page`` records; returns ``(pages, info)``."""
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(path)
    if isinstance(at, str):
        at = dt.datetime.fromisoformat(at)
    at = at or dt.datetime.fromtimestamp(path.stat().st_mtime).replace(microsecond=0)
    pages_text = extract_pptx(path)
    safe = _SAFE.sub("-", doc_id or path.stem)[:80] or "doc"
    title = (title or path.stem)[:200]
    pages = [
        Page(owner, safe, title, i + 1, at, text, f"doc/{safe}/p{i + 1}")
        for i, text in enumerate(pages_text)
    ]
    info = {"doc_id": safe, "title": title, "at": at.isoformat(timespec="seconds"),
            "pages": len(pages), "empty": not pages}
    return pages, info


def convert_pptx(pptx_path, owner, documents_dir, *, doc_id=None, title=None, now=None):
    """Write one owner's ``<doc_id>.json`` document from an explicit .pptx."""
    if not owner or "/" in owner or "\\" in owner or owner in (".", ".."):
        raise ValueError("Invalid owner")
    at = now or dt.datetime.now().replace(microsecond=0)
    if isinstance(at, str):
        at = dt.datetime.fromisoformat(at)
    safe = _SAFE.sub("-", doc_id or Path(pptx_path).stem)[:80] or "doc"
    pages, info = load_pptx(pptx_path, owner=owner, doc_id=safe, title=title, at=at)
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
    parser.add_argument("--pptx", type=Path, required=True)
    parser.add_argument("--owner", required=True)
    parser.add_argument("--dir", type=Path, required=True, help="private documents dir (outside repo)")
    parser.add_argument("--doc-id")
    parser.add_argument("--title")
    args = parser.parse_args(argv)
    try:
        info = convert_pptx(args.pptx, args.owner, args.dir, doc_id=args.doc_id, title=args.title)
    except Exception as exc:  # noqa: BLE001
        print("失败:", type(exc).__name__, str(exc)[:200])
        return 1
    if not info["written"]:
        print("未写入：这个演示文稿没有可抽取的文字（可能只有图片）。")
        return 2
    print(f"已写入 {info['pages']} 页（幻灯片）→ {info['json_path']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
