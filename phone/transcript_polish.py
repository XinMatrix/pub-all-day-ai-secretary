"""Reading copies for the phone. Raw ASR remains the source of archives and actions."""
import re
from difflib import SequenceMatcher

VOICE_EDIT = """
语音识别可能有同音错字。结合上下文和搭配理解，尤其食物、地名等。用户重述或纠正你时按最新意思答复，
即使只是重说一个词，也可能是在纠正上一轮。不要把完整陈述、重述当作没说完。简单问题只答一句。
仅普通 reply 可额外返回 display 字段，写本句整理后的用户原话，不能写助手答案。
只在有把握时纠正近音词、口吃和断句。保留原意、问句、否定、语气、数字、时间、人名、专名和引用。
不要补事实、翻译、扩写、代替用户决定或将讨论变成指令。没有必要修改就省略 display。
"""

_QUOTES = re.compile(r'“[^”]*”|「[^」]*」|『[^』]*』|‘[^’]*’|"[^"\n]*"')
_ANCHORS = re.compile(
    r'https?://[^\s，。！？]+|[A-Za-z][A-Za-z0-9_.@/-]*|[+-]?\d+(?:[.：:/-]\d+)*%?|'
    r'[零〇一二三四五六七八九十百千万亿两半]+(?:元|块|点|时|分|秒|号|斤|公斤|天|周|月|年|倍|次|个|件|条|份|人)?')
_FIXED = ("不","没","未","无","别","禁止","可能","或许","也许","如果","大概","好像","是否","吗","能否",
          "因为","所以","因此","已完成","已保存","已经","删除","发送","提醒","取消","同意","确认","转账","请")
_FOOD = re.compile(r"((?:吃|来一碗|做一碗|点一份)(?:点儿?|个|一[份碗盘]|陕西|烩){0,2})麻省"
                   r"(?=(?:了|啊|吧|呀|呢|吗|怎么样|好不好|怎么做)?[，,。！？!?、；;\s]*$)")
_RESTATE = re.compile(r"((?:我说的?是|我是说|说的是|就是|是)?)麻省(?=[。！？!?，,\s]*$)")


def food(text, previous=""):
    """Conservative context match. Never change a quotation or a place-name suffix."""
    if any(c in text for c in '“”「」『』‘’"') or re.search(
            r"名叫|名字|叫做|写成|翻译|原话|拼写|记下|记住|提醒|发送|保存|转发|草稿|查询|搜索|备注", text):
        return text
    fixed = _FOOD.sub(r"\1麻食", text)
    if fixed == text and ("麻食" in previous or _FOOD.search(previous)):
        match = _RESTATE.match(text)
        if match:
            fixed = match[1]+"麻食"+text[match.end():]
    return fixed


def in_context(messages):
    previous = next((m["content"] for m in reversed(messages[:-1]) if m["role"]=="user"), "")
    return food(messages[-1]["content"], previous)


def restatement(prompt):
    return bool(re.match(r"^(?:我说的是|我是说|我刚才说的是|我再说一遍|我重新说)[，, ]*[^，,。！？ ]", prompt))


def repair(raw):
    """Drop abandoned starts only when the same subject immediately restarts."""
    if (len(raw) > 700 or re.search(r'[“”「」『』‘’"：:]|引用|原话|逐字|照着|转发|密码', raw)
            or any(token in raw for token in _FIXED)):
        return raw
    text = re.sub(r"(^|[，,。\s])([\u3400-\u9fff]{1,8}?)(?:是|在|叫|要|有|想|去|的|准备|就是|打算)"
                  r"[，,、\s]+(?:嗯|呃)?[，,、\s]*(?=\2(?:是|叫|住|要|有|想|在|去|的|准备|打算|喜欢))",
                  r"\1", raw)
    text = re.sub(r"(^|[，,。\s])([\u3400-\u9fff]{2,8})[，,、\s]+(?=\2[\u3400-\u9fff])", r"\1", text)
    if text != raw:
        text = re.sub(r"(?<=[\u3400-\u9fff])[，,、\s]+(?:他|她|我|然后|那个|呃|嗯)[。.\s]*$", "", text)
    return text if _ANCHORS.findall(text) == _ANCHORS.findall(raw) else raw


def light(raw):
    """Strip disfluencies and stutters without replacing numbers, quotes or commands."""
    text = repair(raw.strip())
    if not re.search(r"[\u3400-\u9fff]", text) or len(text)>700:
        return text
    quoted = []
    def protect(m):
        quoted.append(m[0])
        return "\x00"
    if "\x00" in text:
        return text
    text = _QUOTES.sub(protect, text)
    text = re.sub(r"^[嗯呃唔，,、\s]+", "", text)
    text = re.sub(r"([，,、\s])(?:嗯+|呃+|唔+)(?=[，,、\s]|$)", r"\1", text)
    text = re.sub(r"(我|你|他|她|就是|然后)(?:[，,\s]*\1)+", r"\1", text)
    text = re.sub(r"[，,、]{2,}", "，", text)
    text = re.sub(r"[，,、\s]+([。！？!?；;])", r"\1", text).strip("，,、 ")
    text = re.sub(r"(?<=[\u3400-\u9fff]),(?=[\u3400-\u9fff])", "，", text)
    text = re.sub(r"(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])", "", text)
    pieces = text.split("\x00")
    text = "".join(p + (quoted[i] if i < len(quoted) else "") for i,p in enumerate(pieces))
    if not re.search(r"\w", text):
        return raw.strip()
    if text[-1] not in '。！？!?…：:；;.”」』’"':
        text += "？" if re.search(r"吗$|呢$|几点了?$|怎么做$|怎么样$", text) else "。"
    return text


def accept(base, candidate):
    """Guard the optional reading copy. It never authorizes an action."""
    if not isinstance(candidate, str) or not 0 < len(candidate) <= min(660,len(base)+12):
        return False
    if re.search(r"[\x00-\x1f\u3040-\u30ff]", candidate) or not candidate.strip():
        return False
    if _ANCHORS.findall(base)!=_ANCHORS.findall(candidate) or _QUOTES.findall(base)!=_QUOTES.findall(candidate):
        return False
    if any(base.count(token)!=candidate.count(token) for token in _FIXED):
        return False
    if any(c in base for c in '“”「」『』‘’"') and not _QUOTES.search(base):
        return False
    if bool(re.search(r"[？?]", base))!=bool(re.search(r"[？?]", candidate)):
        return False
    if any(m[1] not in candidate for m in re.finditer(r"(?:名字叫|姓名是|名叫|品牌是|叫做)([^，。！？\s]{1,24})",base)):
        return False
    if "麻食" in base and "麻食" not in candidate:
        return False
    return SequenceMatcher(None,base,candidate,autojunk=False).ratio()>=.78


def ambient_copy(prompt, candidate):
    """An optional reading copy, never the source for memory extraction or actions."""
    original, final = light(prompt), light(candidate)
    if original == final or not accept(original, final):
        return None
    # Keep new names, arbitrary deletions and paraphrases out of passive captions.
    def words(text):
        return re.sub(r"[\s，。、,.！？!?；;]|嗯+|呃+|唔+", "", text)
    if words(original) != words(final):
        return None
    return final
