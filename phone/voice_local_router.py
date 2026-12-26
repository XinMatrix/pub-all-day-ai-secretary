"""Keep explicit local commands and privacy restrictions off the model path."""

import re
import web_answer as web


def lookup_plan(prompt):
    """Implicit personal questions are decided by the assistant, never a phrase list."""
    q = prompt.strip(" ，,。！？!?")
    local = web.LOCAL.match(q) or web.DOCUMENT.match(q)
    restricted = re.search("不要联网|别联网|不用联网|禁止联网|只查本地", q)
    if web.SECRET.search(q):
        return web.Plan("clarify", "请用不含敏感信息的关键词查询。")
    if local or restricted:
        # Never let a failed parse, including an empty command, forward the text.
        intent = web.plan(prompt)
        if intent and intent.kind == "local":
            return intent
        return web.Plan("clarify", "请提供要在本地查找的关键词。")
    intent = web.plan(prompt)
    # A private amount or time may have triggered the public-search guard.
    # Unless the user requested the web, let the model choose a local read.
    if (intent and intent.kind == "clarify" and web.PRIVATE.search(q)
            and not web.WEB.match(q) and "://" not in q):
        return None
    return intent if intent and intent.kind != "local" else None
