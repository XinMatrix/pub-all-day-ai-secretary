"""Build a short display/speech copy locally. Original evidence stays in the signed result."""

import re
from quiet_reply import brief

# These are the archive's output formats, not patterns for interpreting a user's question.
REFERENCE = re.compile(r"\[(?:[^\[\]\n]{1,70}[/@:：])[^\]\n]*(?:\]|$)")
LABEL = re.compile(r"^\s*[-*]?\s*(?:依据|旧版本|另一种说法)（[^）]*）[：:]")
META = re.compile(r"^(?:来源|出处|参考资料|更正说明)[：:]")
STATE = {
    "tentative": "还没定，",
    "cancelled": "已取消，",
    "done": "已完成，",
    "open": "还有一件待办，",
    "promise": "你答应过，",
}
UNCERTAIN = "记录里有几种不同的说法，我还不能确定。"
LONG = "内容有点长，完整记录在手机上。"


def clean(text):
    lines = []
    for line in text.splitlines():
        if META.match(line.strip()):
            break
        line = REFERENCE.sub("", LABEL.sub("", line)).strip()
        if line:
            lines.append(line)
    return "。".join(x.rstrip("。") for x in lines)


def key(text):
    return re.sub(r"[\W_]+", "", text.casefold())


def parts(text):
    # Don't break up a contrast or remove the first half of a condition.
    return [p.strip(" 。；;") for p in re.split(r"[。；;\n]+", text) if p.strip(" 。；;")]


def choose(text, query):
    candidates = parts(text)
    if not candidates:
        return ""
    if len(candidates) == 1 or not query:
        return candidates[0]
    q = key(query)
    grams = {q[n : n + 2] for n in range(len(q) - 1)}

    def score(part):
        k = key(part)
        return (bool(q and q in k), sum(g in k for g in grams))

    best = max(range(len(candidates)), key=lambda i: score(candidates[i]))
    # Keep a contiguous qualification or correction attached to the selected statement.
    start = end = best
    while end + 1 < len(candidates) and re.match(
        "但|不过|其实|更正|改成|后来|而是|不对|现在|又改", candidates[end + 1]
    ):
        end += 1
    if start and re.match("但|不过|而是|改成|不对|否则|所以|才|就", candidates[start]):
        start -= 1
    return "，".join(candidates[start : end + 1])


def finish(value):
    value = clean(value).strip(" 。；")
    if not value or len(value) > 76 or value.endswith(("…", "...")):
        return LONG
    if re.search(r"(?i)https?://|[a-f0-9]{24,}|\[|\]|(?:voice|diary|memory|task)/", value):
        return LONG
    return value + ("" if value.endswith(("？", "?", "！", "!")) else "。")


def spoken_clause(fragment, observed=False):
    """Shorten complete declarative clauses only. Never identify an ambient speaker."""
    if re.search(r'[“”「」"？?]|如果|假如|可能|好像|打算|准备|本来|以前|曾经|说|[，,]', fragment):
        return fragment
    placement = re.fullmatch(r"我把([^不没]{1,24}?)(?:放|收|存|搁|摆)(?:到|在)(.{1,32}?)了?", fragment)
    if placement:
        return placement[1] + "在" + placement[2]
    preference = re.fullmatch(r"我(?:最)?(?:喜欢|爱|偏好)[^的]{0,6}的([^不]{1,16}?)是(.{1,24})", fragment)
    if observed and preference:
        return "提到的是" + preference[2]
    if re.match(r"^我(?!们)", fragment):
        return ("之前听到的是，" + fragment) if observed else "你" + fragment[1:]
    return fragment


def ambient_topic(subject, field, items):
    """Use the model's scope, without widening a named person's query to bystanders."""
    from diary_index import attribute
    if items:
        return key(subject)
    if key(subject) not in ("我", "本人", "自己"):
        return ""
    return attribute(field).rsplit("的", 1)[-1]


def ambient_clause(raw, topic, field, items):
    from day_book import OTHER, SKIP
    from web_answer import SECRET, UNTRUSTED
    if SECRET.search(raw) or UNTRUSTED.search(raw) or re.search(SKIP, raw):
        return ""
    fragment = choose(raw, topic)
    if (topic not in key(fragment) or len(fragment) > 60 or re.search(OTHER, raw.strip(" 。！"))
            or re.search(r"别人|说|如果|可能|好像|打算|准备|原来|曾经|以前|什么|哪里|哪儿|是不是|不确定|更正|不对|改成|后来", raw)):
        return ""
    if items:
        after = key(fragment).partition(topic)[2]
        if not re.match(r"(?:现在|已经)?(?:被我)?(?:放|存|搁|收|摆)?(?:在|到).+", after):
            return ""
    else:
        if not re.match(r"^我(?!们)", fragment):
            return ""
        preference = r"喜欢|喜爱|爱吃|爱喝|偏好|最爱|爱好"
        if re.search(preference, field):
            if not re.search(preference, fragment):
                return ""
        elif key(field) not in key(fragment):
            return ""
    return fragment


def speech_digest(rows):
    """Quote representative speech without assigning ambient words to the owner."""
    quotes = []
    for row in rows:
        text = clean(row.excerpt).strip(" 。")
        if not text or re.search(r"(?i)https?://|[a-f0-9]{24,}|\[|\]|(?:voice|diary|memory|task)/", text):
            continue
        # An evidence excerpt may end mid-sentence. Never read a partial tail.
        if len(row.excerpt) >= 120:
            text = re.sub(r"[^。！？!?]*$", "", text).rstrip("。")
        if text:
            quotes.append(text)
    if not quotes:
        return LONG

    label = "记录里有这样几句，" if len(quotes) > 1 else "记录里有一句，"
    return label + "，".join("「" + line + "」" for line in quotes) + "。"


def digest(found, query):
    """Use already verified records. Never use an older revision to fill a current answer."""
    if found.status != "answered" or not found.evidence:
        return None
    if getattr(found, "conflict", False) or any(e.role == "conflict" for e in found.evidence):
        return UNCERTAIN
    rows = [e for e in found.evidence if e.role == "support"]
    if not rows:
        return None
    reason = found.reason
    if reason in ("speech", "day_said"):
        return speech_digest(rows)
    if reason in ("plans", "tasks", "promises", "week_plan", "day_tasks", "day_plan"):
        # Keep due dates, grouping and status from the canonical schedule rendering.
        main = clean(found.text)
        return finish(main) if len(main) <= 76 else finish("有多条安排。" + parts(main)[0])
    if reason not in (
        "ok",
        "indexed",
        "speech",
        "activity",
        "diary",
        "meals",
        "day_meal",
        "day_said",
        "day_did",
    ):
        return None
    lines = []
    for row in rows:
        fragment = choose(row.excerpt, query)
        if not fragment:
            continue
        if row.kind in ("voice", "memory"):
            fragment = spoken_clause(fragment, observed=row.kind == "voice" and row.state == "observed")
        if row.kind == "task" and row.due:
            fragment = row.due.strftime("%m月%d日 %H:%M，") + fragment
        fragment = STATE.get(row.state, "") + fragment
        if key(fragment) and not any(key(fragment) == key(old) for old in lines):
            lines.append(fragment)
    if not lines:
        return None
    if len(lines) == 1:
        return finish(lines[0])
    if reason in ("ok", "indexed"):
        term = key(query)
        exact = [line for line in lines if term and term in key(line)]
        if len(exact) == 1:
            return finish(exact[0])
    joined = "。".join(lines)
    if len(joined) <= 75:
        return finish(joined)
    return "有好几条相关记录，能再给我一个时间或关键词吗？"


def present(result, query="", view=""):
    """Do not touch actions, alarm receipts, provenance or full answer text."""
    if not isinstance(result, dict) or result.get("action") != "result" or "revisions" in result:
        return result
    text = result.get("text", "")
    if not isinstance(text, str) or not text or result.get("brief"):
        return result
    compact = clean(text)
    if view == "facts" or view == "items":
        compact = re.sub(r"(^|；)([^，；。]{1,22})，位置是", r"\1\2在", compact)
        compact = re.sub(r"(^|；)([^，；。]{1,22})，关系是", r"\1\2是", compact)
        compact = re.sub(r"(^|；)([^，；。]{1,22})，([^，；。]{1,18})是", r"\1\2的\3是", compact)
    if view in ("projects", "related") and len(compact) > 76:
        compact = choose(compact, query)
    if view in ("images", "folders"):
        compact = "路径已经列在手机上了。"
    if not compact:
        spoken = LONG
    elif len(compact) <= 76:
        spoken = finish(compact)
    else:
        spoken = brief(compact, limit=64)
        if len(spoken) > 80 or "其余内容在窗口里" in spoken:
            sentences = parts(compact)
            spoken = finish(sentences[0]) if len(sentences) > 1 else LONG
    if spoken != text:
        return dict(result, brief=spoken)
    return result
