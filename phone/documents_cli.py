"""S10: one explicit-file entry point that converts a file into owner document pages.

The user (or operator) gives **one file** and a private documents directory;
this module picks the right extractor by extension and writes
``<documents_dir>/<owner>/<doc_id>.json`` so local ``Research`` answers can
cite pages with ``查文档 …``.

Supported (all local, no network, no directory scan):
    .pdf   → pdf_to_documents.convert (optional OCR with --ocr)
    .docx  → docx_ingest.convert_docx
    .xlsx  → xlsx_ingest.convert_xlsx
    .pptx  → pptx_ingest.convert_pptx
    .txt   → document_ingest.load_text_file (form-feed / page markers)
    .json  → extracted-document JSON ({"pages": [...]}) or chat export
              ({"messages": [...]} / legacy {"records": [...]})
    images → pdf_to_documents.convert_image (Windows OCR)

Usage:
    python -B -X utf8 phone/documents_cli.py --file <file> --owner <owner> \
        --dir <private documents dir> [--doc-id ID] [--title TITLE] [--ocr]
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
from pathlib import Path

_SAFE = re.compile(r"[^A-Za-z0-9_-]+")
IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".bmp", ".gif", ".tif", ".tiff")


def _owner_ok(owner):
    return bool(owner) and "/" not in owner and "\\" not in owner and owner not in (".", "..")


def _write(target, doc_id, title, at, page_rows):
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {"doc_id": doc_id, "title": title, "at": at, "pages": page_rows}
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, target)


def convert_file(source, owner, documents_dir, *, doc_id=None, title=None, now=None, ocr=False):
    """Convert one explicit file; returns an info dict with ``written``/``kind``."""
    source = Path(source)
    if not source.is_file():
        raise FileNotFoundError(source)
    if not _owner_ok(owner):
        raise ValueError("Invalid owner")
    now = now or dt.datetime.now().replace(microsecond=0)
    if isinstance(now, str):
        now = dt.datetime.fromisoformat(now)
    suffix = source.suffix.lower()
    stem = doc_id or source.stem
    safe = _SAFE.sub("-", stem)[:80] or "doc"
    target = Path(documents_dir) / owner / (safe + ".json")
    kind = ""

    if suffix == ".pdf":
        from pdf_to_documents import convert
        kind = "pdf"
        return dict(convert(source, owner, documents_dir, doc_id=safe, title=title, now=now, ocr=ocr), kind=kind)
    if suffix == ".docx":
        from docx_ingest import convert_docx
        kind = "docx"
        return dict(convert_docx(source, owner, documents_dir, doc_id=safe, title=title, now=now), kind=kind)
    if suffix == ".xlsx":
        from xlsx_ingest import convert_xlsx
        kind = "xlsx"
        return dict(convert_xlsx(source, owner, documents_dir, doc_id=safe, title=title, now=now), kind=kind)
    if suffix == ".pptx":
        from pptx_ingest import convert_pptx
        kind = "pptx"
        return dict(convert_pptx(source, owner, documents_dir, doc_id=safe, title=title, now=now), kind=kind)
    if suffix == ".txt":
        from document_ingest import load_text_file
        kind = "txt"
        pages = load_text_file(source, owner=owner, doc_id=safe, title=title or source.stem,
                               at=now)
        if not pages:
            return {"written": False, "pages": 0, "kind": kind, "json_path": str(target)}
        _write(target, safe, title or source.stem, now.isoformat(timespec="seconds"),
               [{"page": p.page, "text": p.text} for p in pages])
        return {"written": True, "pages": len(pages), "kind": kind, "json_path": str(target)}
    if suffix == ".json":
        from document_ingest import load_json
        data = json.loads(source.read_text(encoding="utf-8-sig"))
        if isinstance(data, dict) and isinstance(data.get("pages"), list):
            kind = "json-pages"
            pages = load_json(source, owner=owner, doc_id=safe, at=now)
            if not pages:
                return {"written": False, "pages": 0, "kind": kind, "json_path": str(target)}
            title_out = title or data.get("title") or source.stem
            _write(target, safe, str(title_out)[:200], now.isoformat(timespec="seconds"),
                   [{"page": p.page, "text": p.text} for p in pages])
            return {"written": True, "pages": len(pages), "kind": kind, "json_path": str(target)}
        from wechat_export import convert_export
        kind = "chat"
        return dict(convert_export(source, owner, documents_dir, doc_id=safe, title=title, now=now), kind=kind)
    if suffix in (".srt", ".vtt"):
        from subtitle_ingest import convert_subtitles
        kind = "subtitle"
        return dict(convert_subtitles(source, owner, documents_dir, doc_id=safe, title=title, now=now), kind=kind)
    if suffix in IMAGE_SUFFIXES:
        from pdf_to_documents import convert_image
        kind = "image"
        return dict(convert_image(source, owner, documents_dir, doc_id=safe, title=title, now=now), kind=kind)
    raise ValueError("Unsupported file type: " + (suffix or "(none)"))


def list_owner_documents(documents_dir, owner):
    """List the current owner's documents (titles/pages/dates only, no text)."""
    if not _owner_ok(owner):
        raise ValueError("Invalid owner")
    from document_source import list_documents
    return list_documents(documents_dir, owner)


def remove_document(documents_dir, owner, doc_id):
    """Delete one extracted document for ``owner`` (the JSON page file only).

    Returns the removed path, or None when it does not exist.  The owner and
    doc_id are validated so a request can never leave ``<dir>/<owner>/``.
    """
    if not _owner_ok(owner):
        raise ValueError("Invalid owner")
    if not isinstance(doc_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", doc_id):
        raise ValueError("Invalid doc_id")
    target = Path(documents_dir) / owner / (doc_id + ".json")
    if not target.is_file():
        return None
    target.unlink()
    return str(target)


def main(argv=None):
    import argparse

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--file", type=Path, help="one file to convert")
    parser.add_argument("--owner", required=True)
    parser.add_argument("--dir", type=Path, required=True, help="private documents dir (outside repo)")
    parser.add_argument("--doc-id")
    parser.add_argument("--title")
    parser.add_argument("--ocr", action="store_true", help="Windows OCR for PDF pages without text")
    parser.add_argument("--list", action="store_true", help="list this owner's documents (no text)")
    parser.add_argument("--remove", help="doc_id to remove from this owner's documents")
    args = parser.parse_args(argv)
    if args.list or args.remove:
        if args.list and args.remove:
            parser.error("use either --list or --remove")
        try:
            if args.list:
                info = list_owner_documents(args.dir, args.owner)
                print(f"当前 owner 文档 {len(info['documents'])} 份 / {info['pages']} 页（坏文件 {info['errors']}）")
                for doc in info["documents"]:
                    print(f"  {doc['doc_id']:<20} {doc['pages']:>3} 页  {doc['at']}  {doc['title']}")
            else:
                removed = remove_document(args.dir, args.owner, args.remove)
                print("已移除 " + removed if removed else "没有这份文档")
        except Exception as exc:  # noqa: BLE001
            print("失败:", type(exc).__name__, str(exc)[:200])
            return 1
        return 0
    if not args.file:
        parser.error("give --file, --list or --remove")
    try:
        info = convert_file(args.file, args.owner, args.dir, doc_id=args.doc_id, title=args.title, ocr=args.ocr)
    except Exception as exc:  # noqa: BLE001
        print("失败:", type(exc).__name__, str(exc)[:200])
        return 1
    if not info.get("written"):
        print("未写入：没有可抽取或识别出的文字（可能需要 OCR，或文件为空）。")
        return 2
    extra = ""
    if info.get("ocr_pages"):
        extra = f"（其中 OCR {info['ocr_pages']} 页）"
    print(f"[{info.get('kind', '')}] 已写入 {info['pages']} 页{extra} → {info['json_path']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
