"""S10: extract text from an explicitly chosen Excel ``.xlsx`` into page records.

Standard library only (``zipfile`` + ``xml.etree``); no network, no third-party
package (openpyxl is not required), no directory scan.  Each worksheet becomes
one page (long sheets are split into pages of ~200 rows / 4000 chars), with a
cell grid row like ``项目 | 金额 | 负责人``.  Formulas are shown as their cached
value when present, otherwise as ``=FORMULA``; dates use the numeric serial as
stored (no locale guessing).  Merged cells are read at their top-left value.

Public API:
    extract_xlsx(path) -> list[(sheet_name, text)]   # pages, empty sheets skipped
    load_xlsx(path, owner, doc_id, title=None, at=None) -> (pages, info)
    convert_xlsx(xlsx_path, owner, documents_dir, doc_id=None, title=None, now=None)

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

S_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PR_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
_SAFE = re.compile(r"[^A-Za-z0-9_-]+")
MAX_PAGE_CHARS = 4000
ROWS_PER_PAGE = 200


def _tag(ns, name):
    return "{%s}%s" % (ns, name)


def _col_index(ref):
    """'C12' -> 3 (1-based column)."""
    letters = re.match(r"[A-Z]+", ref or "")
    if not letters:
        return 0
    value = 0
    for ch in letters.group(0):
        value = value * 26 + (ord(ch) - 64)
    return value


def _text_of_si(node):
    """Text of a shared-string item (concatenates rich-text runs)."""
    parts = []
    for t in node.iter(_tag(S_NS, "t")):
        parts.append(t.text or "")
    return "".join(parts)


def _read_shared(archive):
    if "xl/sharedStrings.xml" not in archive.namelist():
        return []
    import xml.etree.ElementTree as ET

    root = ET.fromstring(archive.read("xl/sharedStrings.xml"))
    return [_text_of_si(si) for si in root.findall(_tag(S_NS, "si"))]


def _cell_value(cell, shared):
    ctype = cell.attrib.get("t", "")
    if ctype == "inlineStr":
        node = cell.find(_tag(S_NS, "is"))
        return _text_of_si(node) if node is not None else ""
    v = cell.find(_tag(S_NS, "v"))
    value = (v.text or "") if v is not None else ""
    if ctype == "s":
        try:
            return shared[int(value)]
        except (ValueError, IndexError):
            return ""
    if ctype == "b":
        return "TRUE" if value == "1" else "FALSE"
    if value == "" and cell.find(_tag(S_NS, "f")) is not None:
        formula = cell.find(_tag(S_NS, "f"))
        return "=" + (formula.text or "")
    return value


def _sheet_paths(archive):
    """Return ``[(name, zip_path)]`` in workbook order."""
    import xml.etree.ElementTree as ET

    names = archive.namelist()
    if "xl/workbook.xml" not in names:
        raise ValueError("Not an Excel workbook")
    workbook = ET.fromstring(archive.read("xl/workbook.xml"))
    rels = {}
    if "xl/_rels/workbook.xml.rels" in names:
        rel_root = ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
        for rel in rel_root:
            rels[rel.attrib.get("Id", "")] = rel.attrib.get("Target", "")
    result = []
    for sheet in workbook.iter(_tag(S_NS, "sheet")):
        name = sheet.attrib.get("name", "")
        rid = sheet.attrib.get(_tag(R_NS, "id"), "")
        target = rels.get(rid, "")
        if not target:
            continue
        target = target.replace("\\", "/")
        if target.startswith("/"):
            target = target.lstrip("/")
        elif not target.startswith("xl/"):
            target = "xl/" + target
        if target in names:
            result.append((name, target))
    return result


def extract_xlsx(path):
    """Return ``[(sheet_name, page_text)]`` for an explicit .xlsx file."""
    import xml.etree.ElementTree as ET

    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(path)
    if path.suffix.lower() != ".xlsx":
        raise ValueError("Only .xlsx files are supported")
    try:
        with zipfile.ZipFile(path) as archive:
            if "xl/workbook.xml" not in archive.namelist():
                raise ValueError("Not an Excel workbook")
            shared = _read_shared(archive)
            sheet_paths = _sheet_paths(archive)
            out = []
            for name, target in sheet_paths:
                root = ET.fromstring(archive.read(target))
                lines = []
                for row in root.iter(_tag(S_NS, "row")):
                    cells = {}
                    for cell in row.findall(_tag(S_NS, "c")):
                        value = _cell_value(cell, shared)
                        if value not in ("", None):
                            cells[_col_index(cell.attrib.get("r", ""))] = str(value)
                    if cells:
                        width = max(cells)
                        lines.append(" | ".join(cells.get(i, "") for i in range(1, width + 1)))
                    if len(lines) >= ROWS_PER_PAGE:
                        out.append((name, "\n".join(lines)))
                        lines = []
                if lines:
                    out.append((name, "\n".join(lines)))
            return out
    except zipfile.BadZipFile as exc:
        raise ValueError("Invalid .xlsx file") from exc
    except ET.ParseError as exc:
        raise ValueError("Unreadable workbook XML") from exc


def load_xlsx(path, *, owner, doc_id, title=None, at=None):
    """Extract an xlsx into ``Page`` records; returns ``(pages, info)``."""
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(path)
    if isinstance(at, str):
        at = dt.datetime.fromisoformat(at)
    at = at or dt.datetime.fromtimestamp(path.stat().st_mtime).replace(microsecond=0)
    sheets = extract_xlsx(path)
    safe = _SAFE.sub("-", doc_id or path.stem)[:80] or "doc"
    title = (title or path.stem)[:200]
    pages = []
    for i, (sheet, text) in enumerate(sheets):
        body = f"[{sheet}]\n{text}" if sheet else text
        pages.append(Page(owner, safe, title, i + 1, at, body, f"doc/{safe}/p{i + 1}"))
    info = {"doc_id": safe, "title": title, "at": at.isoformat(timespec="seconds"),
            "pages": len(pages), "sheets": len({s for s, _ in sheets}), "empty": not pages}
    return pages, info


def convert_xlsx(xlsx_path, owner, documents_dir, *, doc_id=None, title=None, now=None):
    """Write one owner's ``<doc_id>.json`` document from an explicit .xlsx."""
    if not owner or "/" in owner or "\\" in owner or owner in (".", ".."):
        raise ValueError("Invalid owner")
    at = now or dt.datetime.now().replace(microsecond=0)
    if isinstance(at, str):
        at = dt.datetime.fromisoformat(at)
    safe = _SAFE.sub("-", doc_id or Path(xlsx_path).stem)[:80] or "doc"
    pages, info = load_xlsx(xlsx_path, owner=owner, doc_id=safe, title=title, at=at)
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
    parser.add_argument("--xlsx", type=Path, required=True)
    parser.add_argument("--owner", required=True)
    parser.add_argument("--dir", type=Path, required=True, help="private documents dir (outside repo)")
    parser.add_argument("--doc-id")
    parser.add_argument("--title")
    args = parser.parse_args(argv)
    try:
        info = convert_xlsx(args.xlsx, args.owner, args.dir, doc_id=args.doc_id, title=args.title)
    except Exception as exc:  # noqa: BLE001
        print("失败:", type(exc).__name__, str(exc)[:200])
        return 1
    if not info["written"]:
        print("未写入：这个工作簿没有可抽取的单元格内容。")
        return 2
    print(f"已写入 {info['pages']} 页（{info['sheets']} 个工作表）→ {info['json_path']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
