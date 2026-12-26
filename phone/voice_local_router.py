"""S2 helper: classify short in-conversation local queries without a model call.

The voice path receives a transcribed prompt after wake.  Most prompts go to
the model.  These very specific local intents can be answered on the PC from
the user's own archive instead (read-only): "今天有什么安排", "今天日记简介",
"我今天说了什么", "今天有哪些待办" and simple variants.  Returning None hands
the prompt to the existing cloud/tool pipeline unchanged.

Kept in a separate module so tests and the GUI can share the exact same
matcher.  No network, no model, no tool execution.
"""

from __future__ import annotations

import re

from archive_bridge import is_day_question

_STRIP = re.compile(r"^(?:马斯克|小智小智|小智)[，,。！!？?\s]*")
_WRAP = re.compile(r"^(?:请问|麻烦你|帮我|帮忙|你帮我|给我|查一下|查查|看看|看一下|告诉我)[，,：: ]*")


def normalize(prompt):
    q = _STRIP.sub("", (prompt or "").strip())
    # Strip up to three polite wrappers ("请问帮我查一下...").
    for _ in range(3):
        q = _WRAP.sub("", q)
    return q.strip(" ，,。！？!?")


def _relation_question(text):
    """Item-location / warmth-by-tag question (explicit relation store only)."""
    try:
        from relations_source import looks_like_question
    except Exception:
        return False
    return looks_like_question(text)


def local_intent(prompt, *, relations=False):
    """Return the inner local question if this prompt is one of the known local intents.

    ``relations=True`` (a per-owner relation store is configured) additionally
    treats item-location / warmth-by-tag phrasings as local; otherwise those
    keep going to the normal assistant so nothing is hijacked without a store.
    """
    if not isinstance(prompt, str):
        return None
    q = normalize(prompt)
    if not q:
        return None
    if is_day_question(q):
        return q
    # "电脑里有哪些文档" / "文档列表": a local list of page titles only.
    try:
        from web_answer import DOC_LIST
        if DOC_LIST.match(q):
            return q
    except Exception:
        pass
    if relations and _relation_question(q):
        return q
    # "查记忆 今天有什么安排" / "只查本地，今天日记简介": the local prefix itself
    # is a strong signal; strip it and reuse the day/relation matchers.
    for prefix in ("查记忆", "只查本地", "查本地", "查我的记录"):
        if q.startswith(prefix):
            rest = q[len(prefix):].strip(" ，,：:")
            if rest and (is_day_question(rest) or (relations and _relation_question(rest))):
                return rest
    return None


def is_local(prompt, *, relations=False):
    return local_intent(prompt, relations=relations) is not None
