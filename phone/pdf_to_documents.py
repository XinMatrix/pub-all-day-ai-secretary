"""S10 CLI: turn an explicit local PDF into an owner document JSON for Research.

Pipeline: PDF (explicit path) --pypdf--> page texts (pdf_ingest) --> JSON under
``<documents-dir>/<owner>/<doc_id>.json`` in the format ``document_ingest.load_json``
and ``document_source.load_documents`` already read.  After that, local typed
questions can be answered from these pages with page-level citations.

Only the explicit PDF is read; no directory scan, no network, no OCR (a scanned
PDF with no extractable text is reported as empty and nothing is written).

Usage:
    python -B -X utf8 phone/pdf_to_documents.py --pdf <file.pdf> --owner <owner> \
        --dir <private documents dir> [--doc-id ID] [--title TITLE]

``pypdf`` must be importable (on this machine: put F:\\Android\\Secretary80-Lab\\pdfdeps
on PYTHONPATH, or the helper adds it when that directory exists).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
from pathlib import Path

PDF_DEPS = r"F:\Android\Secretary80-Lab\pdfdeps"
_SAFE = re.compile(r"[^A-Za-z0-9_-]+")


def _ensure_deps():
    if Path(PDF_DEPS).is_dir() and PDF_DEPS not in sys.path:
        sys.path.insert(0, PDF_DEPS)


def _write(target, info, pages):
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "doc_id": info.get("doc_id", target.stem),
        "title": info["title"],
        "at": info["at"],
        "pages": [{"page": p["page"], "text": p["text"]} for p in pages],
    }
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, target)


def convert(pdf, owner, documents_dir, *, doc_id=None, title=None, password=None, now=None, ocr=False):
    """Extract a PDF and write ``<documents_dir>/<owner>/<doc_id>.json``.

    Returns the info dict plus ``json_path`` and ``written``.  With
    ``ocr=True`` pages that have no extractable text are recognized with the
    Windows built-in OCR (``win_ocr.py``; needs a Windows OCR language pack).
    A PDF with no text pages at all is never written unless OCR produced text.
    """
    _ensure_deps()
    from pdf_ingest import load_pdf

    pdf = Path(pdf)
    if not pdf.is_file():
        raise FileNotFoundError(pdf)
    if not owner or "/" in owner or "\\" in owner or owner in (".", ".."):
        raise ValueError("Invalid owner")
    at = now or dt.datetime.now().replace(microsecond=0)
    if isinstance(at, str):
        at = dt.datetime.fromisoformat(at)
    safe = _SAFE.sub("-", doc_id or pdf.stem)[:80] or "doc"
    pages, info = load_pdf(pdf, owner=owner, doc_id=safe, title=title, at=at, password=password)
    target = Path(documents_dir) / owner / (safe + ".json")
    page_rows = [{"page": p.page, "text": p.text} for p in pages]
    info = dict(info)
    if ocr:
        try:
            from win_ocr import ocr_pdf
            scanned = ocr_pdf(pdf)
        except Exception as exc:  # noqa: BLE001
            info["ocr_error"] = type(exc).__name__
            scanned = []
        have = {r["page"] for r in page_rows}
        added = 0
        for row in scanned:
            if row["page"] not in have and (row["text"] or "").strip():
                page_rows.append({"page": row["page"], "text": row["text"]})
                have.add(row["page"])
                added += 1
        page_rows.sort(key=lambda r: r["page"])
        info["ocr_pages"] = added
        info["pages"] = len(page_rows)
    if not page_rows:
        return dict(info, json_path=str(target), written=False)
    _write(target, info, page_rows)
    return dict(info, json_path=str(target), written=True)


def convert_image(image, owner, documents_dir, *, doc_id=None, title=None, now=None, language="zh-Hans-CN"):
    """OCR one image into ``<documents_dir>/<owner>/<doc_id>.json`` (one page)."""
    from win_ocr import ocr_image

    image = Path(image)
    if not image.is_file():
        raise FileNotFoundError(image)
    if not owner or "/" in owner or "\\" in owner or owner in (".", ".."):
        raise ValueError("Invalid owner")
    at = now or dt.datetime.now().replace(microsecond=0)
    safe = _SAFE.sub("-", doc_id or image.stem)[:80] or "image"
    pages = ocr_image(image, language=language)
    text = pages[0]["text"] if pages else ""
    target = Path(documents_dir) / owner / (safe + ".json")
    info = {"doc_id": safe, "title": (title or image.stem)[:200], "at": at.isoformat(timespec="seconds"),
            "pages": 1 if text.strip() else 0, "total": 1, "empty": not text.strip()}
    if not text.strip():
        return dict(info, json_path=str(target), written=False)
    _write(target, info, [{"page": 1, "text": text}])
    return dict(info, json_path=str(target), written=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pdf", type=Path, help="PDF to convert")
    parser.add_argument("--image", type=Path, help="image to OCR into a one-page document")
    parser.add_argument("--owner", required=True)
    parser.add_argument("--dir", type=Path, required=True, help="private documents dir (outside repo)")
    parser.add_argument("--doc-id")
    parser.add_argument("--title")
    parser.add_argument("--password", help="PDF password (not stored)")
    parser.add_argument("--ocr", action="store_true", help="use Windows built-in OCR for pages without text")
    parser.add_argument("--language", default="zh-Hans-CN", help="OCR language tag (image mode)")
    args = parser.parse_args(argv)
    if bool(args.pdf) == bool(args.image):
        parser.error("give exactly one of --pdf or --image")
    try:
        if args.image:
            info = convert_image(args.image, args.owner, args.dir, doc_id=args.doc_id, title=args.title,
                                 language=args.language)
        else:
            info = convert(args.pdf, args.owner, args.dir, doc_id=args.doc_id, title=args.title,
                           password=args.password, ocr=args.ocr)
    except Exception as exc:  # noqa: BLE001
        print("失败:", type(exc).__name__, str(exc)[:200])
        return 1
    if not info["written"]:
        print(f"未写入：没有可抽取或识别出的文字（共 {info.get('total', 1)} 页；可尝试 --ocr）")
        return 2
    extra = f"（其中 OCR {info['ocr_pages']} 页）" if info.get("ocr_pages") else ""
    print(f"已写入 {info['pages']}/{info.get('total', info['pages'])} 页{extra} → {info['json_path']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
