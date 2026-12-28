"""Prepare voice playback without guessing which half of an answer matters."""

from __future__ import annotations

import re

_CITE_LINE = re.compile(r"^\s*(?:\[\s*(?:task|doc|memory|relation|note|segment|entry|voice|diary)/)", re.I)
_PRIVATE = re.compile(r"\[(?:memory|note|segment|task|entry):\d+\]")
_URL = re.compile(r"https?://[^\s，。！？；]+")
_MD = re.compile(r"[*`#]+|!\[[^\]]*\]\([^)]*\)|\[([^\]]+)\]\([^)]*\)")
_SENT = re.compile(r".+?(?:[。！？!?]|(?<=[A-Za-z])\.(?=\s|$)|$)", re.S)


def _clean(text):
    text = _PRIVATE.sub("", str(text or ""))
    kept = []
    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if _CITE_LINE.match(line):
            continue
        line = re.sub(r"(?<=\d)\s*\*\s*(?=\d)", "乘以", line)
        line = _MD.sub(lambda m: m.group(1) or "", line)
        line = _URL.sub("", line)
        line = re.sub(r"(?i)(?<![a-z0-9])[a-f0-9]{24,}(?![a-z0-9])", "", line)
        line = re.sub(r"^\s*(?:#{1,6}\s*|>\s*|[-*+]\s+|\d+(?:[)、]|\.(?!\d))\s*)", "", line).strip()
        if line:
            kept.append(line)
    joined = re.sub(r"\s+", " ", " ".join(kept)).strip()
    return joined


def brief(text, limit=None):
    """Conversational answers are already composed for speech.

    Only legacy long archive extracts pass a preview budget. Never splice
    words or add a stock announcement to a sentence.
    """
    cleaned = _clean(text)
    if not cleaned:
        return "这条只有链接或资料标记。"
    if limit is None or len(cleaned) <= limit + 24:
        return cleaned
    # A preview may omit independent items, but must not cut a sentence
    # in half or offer a fragment as a complete instruction.
    ends = [m.end() for m in _SENT.finditer(cleaned) if m.end() <= limit]
    if not ends:
        return "这段记录比较长，你想先听哪一部分？"
    return cleaned[:ends[-1]].strip()
