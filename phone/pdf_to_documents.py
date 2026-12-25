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


def convert(pdf, owner, documents_dir, *, doc_id=None, title=None, password=None, now=None):
    """Extract a PDF and write ``<documents_dir>/<owner>/<doc_id>.json``.

    Returns the info dict plus ``json_path`` and ``written`` (False when the
    PDF had no extractable text, e.g. a scan needing OCR).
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
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pdf", type=Path, required=True)
    parser.add_argument("--owner", required=True)
    parser.add_argument("--dir", type=Path, required=True, help="private documents dir (outside repo)")
    parser.add_argument("--doc-id")
    parser.add_argument("--title")
    parser.add_argument("--password", help="PDF password (not stored)")
    args = parser.parse_args(argv)
    try:
        info = convert(args.pdf, args.owner, args.dir, doc_id=args.doc_id, title=args.title,
                       password=args.password)
    except Exception as exc:  # noqa: BLE001
        print("失败:", type(exc).__name__, str(exc)[:200])
        return 1
    if not info["written"]:
        print(f"未写入：该 PDF 没有可抽取的文字（共 {info['total']} 页，可能需要 OCR）")
        return 2
    print(f"已写入 {info['pages']}/{info['total']} 页 → {info['json_path']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
