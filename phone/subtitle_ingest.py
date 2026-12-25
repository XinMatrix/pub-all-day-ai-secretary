"""S10: extract an explicitly chosen subtitle file (``.srt`` / ``.vtt``) into pages.

Only a file the user explicitly provides is read; no network, no media file
access, no OCR, no directory scan.  Supported:

* SubRip ``.srt``: numbered blocks with ``00:00:01,000 --> 00:00:04,000`` and
  one or more text lines;
* WebVTT ``.vtt``: ``WEBVTT`` header, optional cue identifiers, timestamps
  with ``.`` milliseconds and optional cue settings; ``NOTE``/``STYLE``
  blocks are ignored;
* plain transcript lines ``[00:01:02] 说话人: 内容`` are handled too as a
  simpler fallback.

Cues are grouped into pages of about 60 lines / 1800 characters, never
splitting one cue; each line keeps ``[HH:MM:SS] 文本`` so a later answer can
cite the page and the time.  HTML-like tags (``<i>``, ``<00:00:01.000>``) are
stripped.

Public API:
    extract_subtitles(path_or_text) -> list[str]
    load_subtitles(path, owner, doc_id, title=None, at=None) -> (pages, info)
    convert_subtitles(path, owner, documents_dir, doc_id=None, title=None, now=None)
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import unicodedata
from pathlib import Path

from document_catalog import Page

_SAFE = re.compile(r"[^A-Za-z0-9_-]+")
_TIME = re.compile(
    r"(?P<h>\d{1,2}):(?P<m>\d{2}):(?P<s>\d{2})(?:[.,](?P<ms>\d{1,3}))?\s*-->\s*"
    r"(?P<h2>\d{1,2}):(?P<m2>\d{2}):(?P<s2>\d{2})(?:[.,](?P<ms2>\d{1,3}))?"
)
_LINE_TS = re.compile(r"^\[(?P<h>\d{1,2}):(?P<m>\d{2}):(?P<s>\d{2})(?:[.,]\d+)?\]\s*(?P<text>.+)$")
_TAG = re.compile(r"<[^>]{1,80}>")
_WS = re.compile(r"\s+")
MAX_LINES_PER_PAGE = 60
MAX_CHARS_PER_PAGE = 1800


def _clean(text):
    text = _TAG.sub("", text or "")
    # Keep the original punctuation (NFKC would turn "，" into ",").
    text = unicodedata.normalize("NFC", text)
    return _WS.sub(" ", text).strip()


def _secs(h, m, s):
    return int(h) * 3600 + int(m) * 60 + int(s)


def _parse_blocks(text):
    """Return list of ``(start_seconds, text)`` in file order."""
    lines = (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    cues = []
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        if line.upper().startswith("WEBVTT"):
            i += 1
            continue
        if line.startswith(("NOTE", "STYLE", "REGION")):
            i += 1
            while i < len(lines) and lines[i].strip():
                i += 1
            continue
        m = _TIME.search(line)
        if not m:
            # Plain transcript fallback: [HH:MM:SS] text (one line per cue).
            t = _LINE_TS.match(line)
            if t:
                body = _clean(t.group("text"))
                if body:
                    cues.append((_secs(t.group("h"), t.group("m"), t.group("s")), body))
            i += 1
            continue
        start = _secs(m.group("h"), m.group("m"), m.group("s"))
        i += 1
        body_lines = []
        while i < len(lines) and lines[i].strip() and not _TIME.search(lines[i]):
            body_lines.append(_clean(lines[i]))
            i += 1
        body = " ".join(part for part in body_lines if part).strip()
        if body:
            cues.append((start, body))
    return cues


def _fmt(seconds):
    h, rem = divmod(int(seconds), 3600)
    m, s = divmod(rem, 60)
    return f"[{h:02d}:{m:02d}:{s:02d}]"


def _group(cues):
    pages = []
    current = []
    used = 0
    for start, body in cues:
        line = f"{_fmt(start)} {body}"
        if len(line) > 3000:
            line = line[:2999] + "…"
        if current and (len(current) >= MAX_LINES_PER_PAGE or used + len(line) + 1 > MAX_CHARS_PER_PAGE):
            pages.append("\n".join(current))
            current = []
            used = 0
        current.append(line)
        used += len(line) + 1
    if current:
        pages.append("\n".join(current))
    return pages


def extract_subtitles(source):
    """Extract cues from a ``.srt``/``.vtt`` path or raw text into page texts."""
    if isinstance(source, Path):
        source = source.read_text(encoding="utf-8-sig", errors="replace")
    cues = _parse_blocks(source)
    return _group(cues)


def load_subtitles(path, *, owner, doc_id, title=None, at=None):
    """Extract a subtitle file into ``Page`` records; returns ``(pages, info)``."""
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(path)
    if isinstance(at, str):
        at = dt.datetime.fromisoformat(at)
    at = at or dt.datetime.fromtimestamp(path.stat().st_mtime).replace(microsecond=0)
    texts = extract_subtitles(path)
    safe = _SAFE.sub("-", doc_id or path.stem)[:80] or "subtitles"
    title = (title or path.stem)[:200]
    pages = [
        Page(owner, safe, title, i + 1, at, body, f"doc/{safe}/p{i + 1}")
        for i, body in enumerate(texts)
    ]
    info = {"doc_id": safe, "title": title, "at": at.isoformat(timespec="seconds"),
            "pages": len(pages), "cues": len(_parse_blocks(path.read_text(encoding="utf-8-sig", errors="replace"))),
            "empty": not pages}
    return pages, info


def convert_subtitles(path, owner, documents_dir, *, doc_id=None, title=None, now=None):
    """Write one owner's ``<doc_id>.json`` document from an explicit subtitle file."""
    if not owner or "/" in owner or "\\" in owner or owner in (".", ".."):
        raise ValueError("Invalid owner")
    at = now or dt.datetime.now().replace(microsecond=0)
    if isinstance(at, str):
        at = dt.datetime.fromisoformat(at)
    safe = _SAFE.sub("-", doc_id or Path(path).stem)[:80] or "subtitles"
    pages, info = load_subtitles(path, owner=owner, doc_id=safe, title=title, at=at)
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
    parser.add_argument("--subtitle", type=Path, required=True, help=".srt or .vtt file")
    parser.add_argument("--owner", required=True)
    parser.add_argument("--dir", type=Path, required=True, help="private documents dir (outside repo)")
    parser.add_argument("--doc-id")
    parser.add_argument("--title")
    args = parser.parse_args(argv)
    try:
        info = convert_subtitles(args.subtitle, args.owner, args.dir, doc_id=args.doc_id, title=args.title)
    except Exception as exc:  # noqa: BLE001
        print("失败:", type(exc).__name__, str(exc)[:200])
        return 1
    if not info["written"]:
        print("未写入：字幕文件里没有可解析的台词。")
        return 2
    print(f"已写入 {info['pages']} 页（{info['cues']} 条字幕）→ {info['json_path']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
