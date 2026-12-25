"""S14: screen shows the full answer, earphone speaks a short version.

The old version's ``spoken_text.py`` is already migrated in ``tools/``.  This
helper gives the *PC voice path* a short spoken copy for long answers so the
phone TTS doesn't read URLs, Markdown, citation blocks or long lists aloud.
The screen answer dict is never shortened: only the text sent to the phone's
``progress``/``emit`` speech channel uses the brief copy.

Rules:
* short answers (<= ``limit`` chars) pass through almost unchanged;
* strip URLs, citation lines like ``[task/... @...]`` / ``[doc/...]``, lines
  starting with ``https://`` and the source block after ``\n\n`` when it looks
  like citations (``http``, ``[``), Markdown markers;
* keep at most two complete sentences within the limit, then add a short
  notice that the rest is on screen;
* never speak a private marker (``[...:123]``), a raw ticket, or a long URL.
"""

from __future__ import annotations

import re

_CITE_LINE = re.compile(r"^\s*(?:\[\s*(?:task|doc|memory|relation|note|segment|entry|voice|diary)/|https?://)", re.I)
_PRIVATE = re.compile(r"\[(?:memory|note|segment|task|entry):\d+\]")
_URL = re.compile(r"https?://\S+")
_MD = re.compile(r"[*`#]+|!\[[^\]]*\]\([^)]*\)|\[([^\]]+)\]\([^)]*\)")
_SENT = re.compile(r".+?(?:[。！？!?]|(?<=[A-Za-z])\.(?=\s|$)|$)", re.S)


def _clean(text):
    text = _PRIVATE.sub("", str(text or ""))
    kept = []
    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if _CITE_LINE.match(line):
            continue
        line = _URL.sub("", line)
        line = _MD.sub(lambda m: m.group(1) or "", line)
        line = re.sub(r"^\s*(?:#{1,6}\s*|>\s*|[-*+]\s+|\d+[.)、]\s*)", "", line).strip()
        if line:
            kept.append(line)
    joined = re.sub(r"\s+", " ", " ".join(kept)).strip()
    return joined


def brief(text, limit=90):
    """Return a short spoken version of ``text`` (never longer than ~limit+20)."""
    cleaned = _clean(text)
    if not cleaned:
        return "详细内容放在对话窗口里了。"
    if len(cleaned) <= limit:
        return cleaned
    sentences = [s.strip() for s in _SENT.findall(cleaned) if s.strip()]
    chosen = []
    used = 0
    for sentence in sentences:
        if len(chosen) >= 2 or used + len(sentence) > limit:
            break
        chosen.append(sentence)
        used += len(sentence)
    if chosen:
        spoken = "".join(chosen)
        if len(chosen) < len(sentences) or used < len(cleaned):
            spoken = spoken.rstrip("。！？!? ") + "。其余内容在窗口里。"
        return spoken
    # One very long first sentence: hard-cut at a safe boundary, never mid-URL.
    head = cleaned[:limit]
    cut = max(head.rfind("。"), head.rfind("，"), head.rfind("；"), head.rfind(" "))
    if cut >= 20:
        head = head[:cut]
    return head.rstrip("，,；; ") + "。其余内容在窗口里。"
