"""S10: turn an explicitly exported chat log into owner document pages.

This does **not** connect to WeChat, open its database or scan disks.  It only
reads one file the user chose and exported themselves:

* JSON with ``{"title": ..., "messages": [{"at"/"time": "...", "sender": "me"|"them"|name, "text": "..."}]}``;
* JSON in the legacy demo shape (``{"people": [...], "records": [{"kind":"wechat",...}]}``),
  grouped per person (``day`` is relative to ``base_date``, default today);
* a plain-text transcript, one line per message: ``[2026-12-25 14:30] 小明：内容``
  or ``2026-12-25 14:30 小明: 内容``; continuation lines are appended to the
  previous message.

Messages are grouped into pages (default at most 1800 chars per page, never
splitting one message across pages) and written as
``<documents_dir>/<owner>/<doc_id>.json`` in the format ``document_source``
already reads, so local ``Research`` answers can cite the chat page.  Nothing
is sent anywhere; no model is called.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
from pathlib import Path

_LINE = re.compile(
    r"^\s*\[?(?:(?P<date>\d{4}[-/.]\d{1,2}[-/.]\d{1,2})[ T]+)?"
    r"(?:(?P<time>\d{1,2}:\d{2})(?::\d{2})?)?\]?\s*"
    r"(?P<sender>[^:：\[\]\n]{1,24}?)\s*[:：]\s*(?P<text>.+?)\s*$"
)
_SAFE = re.compile(r"[^A-Za-z0-9_-]+")
_LABELS = {"me": "我", "them": "对方", "self": "我", "other": "对方"}


def _when(value):
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip().replace("/", "-")
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%d"):
        try:
            return dt.datetime.strptime(text[:len(fmt) + 2].strip(), fmt)
        except ValueError:
            continue
    try:
        return dt.datetime.fromisoformat(text)
    except ValueError:
        return None


def _label(sender):
    s = (sender or "").strip()
    return _LABELS.get(s.lower(), s or "未知")


def _text(value, limit=4000):
    if not isinstance(value, str):
        return ""
    cleaned = " ".join(value.replace("\r", " ").replace("\n", " ").split())
    return cleaned[:limit]


def parse_messages(data, *, base_date=None):
    """Parse a JSON export object.  Returns ``(title, messages, skipped)``.

    ``messages`` are dicts ``{"at": datetime|None, "sender": str, "text": str}``
    in file order.  Entries without usable text are skipped and counted.
    """
    if not isinstance(data, dict):
        raise ValueError("导出 JSON 顶层必须是对象")
    base = base_date or dt.date.today()
    messages = []
    skipped = 0
    title = ""
    people = {}
    if isinstance(data.get("people"), list):
        for person in data["people"]:
            if isinstance(person, dict) and isinstance(person.get("id"), str):
                people[person["id"]] = person.get("name") or person.get("id")
    if isinstance(data.get("messages"), list):
        title = data.get("title") or data.get("contact") or ""
        for row in data["messages"]:
            if not isinstance(row, dict):
                skipped += 1
                continue
            text = _text(row.get("text"))
            if not text:
                skipped += 1
                continue
            at = _when(row.get("at") or row.get("time"))
            messages.append({"at": at, "sender": _label(row.get("sender") or row.get("name")), "text": text})
        return str(title), messages, skipped
    if isinstance(data.get("records"), list):
        title = data.get("title") or data.get("contact") or ""
        for row in data["records"]:
            if not isinstance(row, dict) or row.get("kind") != "wechat":
                continue
            text = _text(row.get("text"))
            if not text:
                skipped += 1
                continue
            at = _when(row.get("at"))
            if at is None and isinstance(row.get("day"), int):
                try:
                    clock = dt.datetime.strptime(row.get("time") or "00:00", "%H:%M").time()
                except ValueError:
                    clock = dt.time()
                at = dt.datetime.combine(base + dt.timedelta(days=int(row["day"])), clock)
            sender = _label(row.get("sender"))
            if row.get("person") in people:
                sender = people[row["person"]] + ("（我）" if sender == "我" else "")
            messages.append({"at": at, "sender": sender, "text": text})
        return str(title), messages, skipped
    raise ValueError("导出 JSON 里没有 messages 或 wechat records")


def parse_text(text):
    """Parse a plain-text chat transcript.  Returns ``(messages, skipped)``."""
    messages = []
    skipped = 0
    for line in (text or "").splitlines():
        if not line.strip():
            continue
        m = _LINE.match(line)
        if not m:
            if messages:
                messages[-1]["text"] = (messages[-1]["text"] + " " + line.strip())[:4000]
            else:
                skipped += 1
            continue
        body = _text(m.group("text"))
        if not body:
            skipped += 1
            continue
        at = None
        if m.group("date"):
            stamp = m.group("date").replace("/", "-").replace(".", "-")
            clock = m.group("time") or "00:00"
            at = _when(stamp + " " + clock)
        messages.append({"at": at, "sender": _label(m.group("sender")), "text": body})
    return messages, skipped


def build_pages(messages, *, max_chars=1800):
    """Group messages into page texts, never splitting one message."""
    pages = []
    current = []
    used = 0
    for msg in messages:
        at = msg.get("at")
        stamp = at.strftime("%Y-%m-%d %H:%M") if isinstance(at, dt.datetime) else ""
        line = f"[{stamp}] {msg['sender']}：{msg['text']}" if stamp else f"{msg['sender']}：{msg['text']}"
        if len(line) > max_chars:
            line = line[: max_chars - 1] + "…"
        if current and used + 1 + len(line) > max_chars:
            pages.append("\n".join(current))
            current, used = [], 0
        current.append(line)
        used += len(line) + 1
    if current:
        pages.append("\n".join(current))
    return pages


def convert_export(source, owner, documents_dir, *, doc_id=None, title=None, now=None, max_chars=1800):
    """Read one explicit export file and write the owner's chat page document."""
    source = Path(source)
    if not source.is_file():
        raise FileNotFoundError(source)
    if not owner or "/" in owner or "\\" in owner or owner in (".", ".."):
        raise ValueError("Invalid owner")
    now = now or dt.datetime.now().replace(microsecond=0)
    found_title = ""
    if source.suffix.lower() == ".json":
        data = json.loads(source.read_text(encoding="utf-8-sig"))
        found_title, messages, skipped = parse_messages(data, base_date=now.date())
    else:
        messages, skipped = parse_text(source.read_text(encoding="utf-8-sig"))
    safe = _SAFE.sub("-", doc_id or source.stem)[:80] or "chat"
    title = (title or found_title or source.stem)[:200]
    target = Path(documents_dir) / owner / (safe + ".json")
    pages = build_pages(messages, max_chars=max_chars)
    info = {"doc_id": safe, "title": title, "messages": len(messages), "skipped": skipped,
            "pages": len(pages), "written": bool(pages), "json_path": str(target)}
    if not pages:
        return info
    stamps = [m["at"] for m in messages if isinstance(m.get("at"), dt.datetime)]
    at = min(stamps) if stamps else now
    payload = {
        "doc_id": safe,
        "title": title,
        "at": at.isoformat(timespec="seconds"),
        "pages": [{"page": i + 1, "text": body} for i, body in enumerate(pages)],
    }
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, target)
    return info


def main(argv=None):
    import argparse

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--input", type=Path, required=True, help="explicit export .json / .txt")
    parser.add_argument("--owner", required=True)
    parser.add_argument("--dir", type=Path, required=True, help="private documents dir (outside repo)")
    parser.add_argument("--doc-id")
    parser.add_argument("--title")
    parser.add_argument("--max-chars", type=int, default=1800)
    args = parser.parse_args(argv)
    try:
        info = convert_export(args.input, args.owner, args.dir, doc_id=args.doc_id,
                              title=args.title, max_chars=max(300, min(8000, args.max_chars)))
    except Exception as exc:  # noqa: BLE001
        print("失败:", type(exc).__name__, str(exc)[:200])
        return 1
    if not info["written"]:
        print(f"未写入：没有找到可用的聊天消息（跳过 {info['skipped']} 条）")
        return 2
    print(f"已写入 {info['messages']} 条消息 / {info['pages']} 页（跳过 {info['skipped']} 条）→ {info['json_path']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
