"""Build a read-only, sourced answer from explicit relationship and attribute statements."""
import datetime as dt
from dataclasses import dataclass
import re
from types import SimpleNamespace

from archive_bridge import ArchiveBridge
from transcript_polish import repair
from diary_index import DiaryIndex, citation
from web_answer import SECRET, result


# These are question/statement forms, not a dictionary of people or place names.
WORD = r"[\u3400-\u9fffA-Za-z·]{1,16}"
QUESTION = re.compile(
    rf"^(?:请问|帮我查一下|查一下|你还记得|你记得|我想知道)?(?P<who>{WORD}?)(?:现在|目前|最近|上次)?"
    r"(?P<ask>在哪里|在哪儿|在哪|在什么地方|在什么位置|人呢|住在哪儿|住在哪里|住在哪|住哪儿|住哪里|"
    r"叫什么名字|叫什么|是谁|喜欢什么|喜欢吃什么|在哪儿工作|在哪里工作|在哪工作|在哪上班|在哪里上班|在哪儿上班|(?:的)?职业是什么|做什么工作|是做什么的|是干什么的)(?:了|呢|吗|啊|呀)?$")
FIELDS = {
    "位置": ("地址", "位置", "所在城市", "所在地点", "所在地", "地点", "在哪", "在哪儿", "在哪里", "人呢", "在什么地方", "在什么位置"),
    "住处": ("住址", "居住地", "住处", "住哪儿", "住哪里", "住在哪", "住在哪儿", "住在哪里"),
    "工作地点": ("工作地点", "工作地", "在哪里工作", "在哪儿工作", "在哪工作", "在哪上班", "在哪里上班", "在哪儿上班"),
    "职业": ("职业", "工作", "职业是什么", "的职业是什么", "做什么工作", "是做什么的", "是干什么的"),
    "偏好": ("喜欢什么", "喜欢吃什么", "偏好", "喜好"),
    "身份": ("姓名", "名字", "关系", "身份", "叫什么", "叫什么名字", "是谁"),
}
UNSURE = re.compile(
    r"假如|假设|要是|如果|比如|举例|可能|大概|或许|也许|据说|好像|听说|转述|别人说|小说|故事|虚构|"
    r"应该|打算|准备|明天|下周|将要|计划|以前|曾经|去年|昨天|上周|猜|[?？]|是不是|会不会|怎么|哪里|哪儿|什么|吗|是否|或者|不确定")
NEGATIVE = re.compile(r"不叫|不是|不住|不在|不喜欢|离开|已搬走|不再")
# An action taking place somewhere does not establish an address or current whereabouts.
ACTIVITY = re.compile(r"开会|出差|上班|工作|读书|上学|吃饭|学习|等我|看书|做饭|睡觉|说话|处理|准备|忙|想|做|找|写|玩|开车|路上|聊天|打电话|待过|住过|过夜|旅游|旅行")
ROLE = r"(?:我(?:的)?|本人(?:的)?)(?P<role>" + WORD + r"?)"
IDENTITY = (
    re.compile(ROLE + r"(?:的名字是|名叫|叫做|叫|全名是)(?P<name>" + WORD + r")"),
    re.compile(r"(?P<name>" + WORD + r")(?:就是|是)" + ROLE),
)
PREDICATE = re.compile(
    r"(?P<who>" + WORD + r"?)(?:现在|目前|最近|这会儿|今天|已经)?"
    r"(?P<verb>搬到了|搬到|去了|到了|在|住在|居住在|住址是|最喜欢|喜欢|爱吃|工作地点是)"
    r"(?P<value>[\u3400-\u9fffA-Za-z0-9·]{1,24})")
ROLE_END = re.compile(r"(?:哥|姐|妹|弟|爸|妈|父|母|叔|姨|伯|舅|姑|婆|公|爷|奶|丈|妻|丈夫|伴侣|爱人|儿子|女儿|亲戚|朋友|同学|同事|同桌|室友|邻居|老师|导师|教练|学生|队友|搭档|合伙人|客户|老板|领导|经理|助理|主管|师兄|师弟|师妹|师姐|表亲|闺蜜|领队|校友|朋友|同伴|丈母娘|外甥|侄子|侄女|家人|室友|老乡|太太|父亲|母亲|同僚|队长|员工|同门|同窗|伙伴)$")


def normalize(label):
    return re.sub(r"^(?:我的?|本人的?)", "", label.strip())


def question(text, field="", *, follow=False):
    if not isinstance(text, str) or not text or len(text) > 100 or SECRET.search(text):
        return None
    text = re.sub(r"\s+", "", text).strip("，。！？!?")
    if re.search(r"假设|比如|如果|据说|听说|转述|虚构|举例|以前|昨天|明天|上周|去年|曾经|是不是|为什么", text):
        return None
    match = QUESTION.fullmatch(text)
    if match:
        text, field = match.group("who", "ask")
    text = re.sub(r"^(?:那|那么|然后|所以)(?=[他她])", "", text)
    if not re.fullmatch(WORD, text):
        return None
    kind = next((k for k, labels in FIELDS.items() if field in labels), None)
    who = normalize(text)
    if follow and kind and who in ("他", "她"):
        return who, kind
    return (who, kind) if kind and who and who not in ("他", "她", "它", "你", "我们", "大家") else None


@dataclass(frozen=True)
class Evidence:
    cite: str
    at: dt.datetime
    quote: str


def records(research, owner, now):
    # Respect the existing, paired archive window. Confirmed indexed facts can
    # outlive the window only while their original diary entries still verify.
    day = research.lab.day
    view = SimpleNamespace(day=day, memory=getattr(research.lab, "memory", None), agent=None)
    reader = ArchiveBridge(view, owner, days=research.archive_days)
    with day.lock:
        rows = reader._load(now)
        index = DiaryIndex(day, owner)
        index._load()
        for ref in index.current_facts():
            at = dt.datetime.fromisoformat(ref["said"])
            name = "voice-" + at.strftime("%Y%m%d-") + ref["uid"]
            if name not in rows and at <= now:
                yield Evidence(f"[voice/{ref['uid']} · {ref['said']}]", at, index._source(ref))
        for row in rows.values():
            if row.kind in ("voice", "memory") and row.at <= now:
                yield Evidence(f"[{row.kind}/{row.id}@{row.revision} · {row.at:%Y-%m-%d %H:%M:%S}]",
                               row.at, row.text)


def clauses(raw, wake):
    for sentence in re.split(r"[。！!；;\n]", raw):
        if UNSURE.search(sentence) or re.search(r"[“”「」]|说[，,:：]|说我|(?:他|她|你)的|告诉|转告|听人|消息称|表示|声称|提到|写道|据悉", sentence):
            continue
        if wake and sentence.strip().startswith(wake):
            sentence = sentence.strip()[len(wake):]
        sentence = re.sub(r"^\s*(?:请)?(?:帮我)?(?:记住|记一下|记下来|记得|更正一下|我说错了|更正|不对)[，,：:\s]*", "", sentence)
        for clause in re.split(r"[，,]", sentence):
            text = re.sub(r"\s+", "", clause).strip("啊呀")
            if text:
                yield text


def relation(text):
    for pattern in IDENTITY:
        m = pattern.fullmatch(text)
        if not m:
            continue
        role, name = m.group("role", "name")
        role = role.removesuffix("也")
        if (len(role) > 8 or not ROLE_END.search(role) or re.search(r"说|觉得|希望|让|告诉|认识|以为|不是|不叫", role)
                or not 2 <= len(name) <= 12 or re.search(r"我|他|她|去|帮|吃饭|开会|回来|过来|出门|以及|或者|和", name)):
            continue
        return role, name


JOB = re.compile(r"(?P<who>" + WORD + r"?)(?:现在|目前)?(?:的职业是|职业是|是一名|是一位|是个|是一个|从事的是|从事|担任)(?P<job>" + WORD + r")")
PRONOUN = re.compile(r"^((?:那(?:么)?|然后|所以)?[，, ]*)([他她])(?!们)")


def attribute(text):
    job = JOB.fullmatch(text)
    if job and not NEGATIVE.search(text):
        who, value = normalize(job["who"]), job["job"]
        if (who and who not in ("他", "她", "它", "你") and len(value) >= 2
                and not re.search("的|朋友|同学|人$|[说叫和]|想要|以前", value)):
            return who, "职业", value
    m = PREDICATE.fullmatch(text)
    if not m:
        return None
    who, verb, value = m.group("who", "verb", "value")
    who = normalize(who)
    if not who or who in ("他", "她", "它", "你") or NEGATIVE.search(text):
        return None
    kind = "位置"
    if verb in ("喜欢", "最喜欢", "爱吃"):
        kind = "偏好"
    elif verb == "工作地点是":
        kind = "工作地点"
    elif verb in ("住在", "居住在", "住址是", "搬到", "搬到了"):
        kind = "住处"
    elif verb == "在" and value.endswith(("工作", "上班")):
        value = value[:-2]
        kind = "工作地点"
    if kind != "偏好":
        if value.startswith(("看", "听", "跑", "走", "吃", "睡", "打", "等", "去", "赶", "开着")):
            return None
        value = value.removesuffix("了")
        if len(value) < 2 or ACTIVITY.search(value) or re.search("过$|[的是]|不|让|叫|说|和|还是", value):
            return None
    return who, kind, value


def gender(role):
    if re.search(r"(姐|妹|妈|母|母亲|姑|姨|婆|奶|女儿|妻|太太|侄女)$", role):
        return "她"
    if re.search(r"(哥|弟|爸|父|父亲|叔|伯|舅|爷|丈夫|儿子|侄子)$", role):
        return "他"
    return ""


class Focus:
    """One short-lived subject. Never replace a name or edit the recording."""
    def __init__(self):
        self.subject, self.at = "", None
        self.roles = {}

    def observe(self, text, at, *, asking=False):
        old = self.subject if self.at and 0 <= (at - self.at).total_seconds() <= 90 else ""
        self.subject, self.at = "", at
        parts = list(clauses(text, ""))
        pair = relation(parts[0]) if len(parts) == 1 else None
        request = question(text, follow=True) if asking else None
        if pair:
            role, name = pair
            self.roles.setdefault(name, set()).add(role)
            self.subject = name
        elif request:
            person, kind = request
            if person in ("他", "她"):
                self.subject = old
                return (old, kind)
            if not re.search("和|还是|或者|他们|她们|以及", person):
                self.subject = person
        elif old and len(parts) == 1:
            expanded = PRONOUN.sub(lambda m:old, parts[0])
            prop = attribute(expanded)
            if (prop and prop[0] == old) or (expanded != parts[0] and NEGATIVE.search(expanded)):
                self.subject = old
        return None

    def display(self, text):
        roles = self.roles.get(self.subject, ())
        pronoun = ""
        if len(roles) == 1:
            pronoun = gender(next(iter(roles)))
        elif not roles and self.subject in ("姐姐","妹妹","弟弟","哥哥","妈妈","爸爸","姐","妹","哥","弟"):
            pronoun = gender(self.subject)
        return PRONOUN.sub(lambda m:m[1]+pronoun, text) if pronoun else text


def same_sound(left, right):
    if left == right or len(left) != len(right) or not re.fullmatch(r"[\u3400-\u9fff]{2,5}", left):
        return False
    try:
        from pypinyin import Style, lazy_pinyin
    except ImportError:
        return False
    return lazy_pinyin(left, style=Style.TONE3) == lazy_pinyin(right, style=Style.TONE3)


def reply(short, summary, evidence):
    # Evidence is for local display only. Neither excerpts nor conclusions
    # are added to model messages or written back as a new historical fact.
    selected = []
    for title, row in evidence:
        if all(row.cite != old.cite for _, old in selected):
            selected.append((title, row))
    out = result(short, "\n".join(row.cite for _, row in selected[:4]))
    out["brief"] = short
    out["basis"] = dict(summary=summary, entries=[dict(label=title, quote=row.quote[:180])
                                                 for title, row in selected[:4]])
    return out


def annotated_answer(index, entry):
    """Explain existing typed facts with the same exact citations used by facts()."""
    out = result(*entry)
    refs = entry[1].splitlines()
    if not 1 <= len(refs) <= 4 or not all(ref.startswith("[voice/") for ref in refs):
        return out
    with index.day.lock:
        index._load()
        current = {citation(r): r for r in index.current_facts()}
        entries = []
        for ref in refs:
            if ref not in current:
                return result("引用的记录发生了变化，请重新查询。")
            row = current[ref]
            fact = row["fact"]
            label = {"person":"人物关系", "place":"物品位置"}.get(fact["kind"], fact["field"])
            entries.append(dict(label=label, quote=index._source(row)[:180]))
    if len(entries) == 1:
        summary = "这条记录直接提到了所问的信息。"
    elif any(item["label"] == "人物关系" for item in entries):
        summary = "用称呼找到对应的人，再核对这个人名下的记录。"
    else:
        summary = "以下记录都与这次查询的对象有关。"
    if "相近的记录" in out["text"]:
        summary = "只找到了相近的属性，不能确认与你问的是同一件事。"
    out["basis"] = dict(summary=summary, entries=entries)
    return out


def resolve(question_pair, evidence, wake="", known=()):
    who, kind = question_pair
    links, values, denials = {}, [], []
    focus = Focus()
    linked = {}
    for row in sorted(evidence, key=lambda r:r.at):
        if not row.quote or SECRET.search(row.quote):
            focus = Focus()
            continue
        voice = row.cite.startswith("[voice/")
        raw = row.quote.strip().removeprefix(wake).lstrip("，, ") if wake else row.quote
        if voice:
            raw = repair(raw)
            focus.observe(raw, row.at)
        for text in clauses(raw if voice else row.quote, wake):
            if voice and focus.subject and PRONOUN.match(text):
                linked[row.cite] = text[PRONOUN.match(text).start(2)]
                text = PRONOUN.sub(lambda m:focus.subject, text)
            if NEGATIVE.search(text):
                denials.append((text, row))
                continue
            pair = relation(text)
            if pair:
                links[pair] = row
                continue
            prop = attribute(text)
            if prop:
                values.append((*prop, row))
    candidates = [(role, name, row) for (role, name), row in links.items() if who in (role, name)]
    if not candidates:
        similar = [(name, row) for (_, name), row in links.items() if same_sound(who, name)]
        if similar:
            names = "、".join(dict.fromkeys(name for name, _ in similar[:4]))
            return reply(f"你说的是之前提到的{names}吗？名字读音相同，写法不同，请确认一下。",
                         "只找到了同音名字，尚未合并记录。", [("同音姓名", row) for _, row in similar])
        return None
    role, name, identity = candidates[-1]
    family = [(r, n, row) for (r, n), row in links.items() if r == role or n == name]
    if len(family) != 1 or len(known) > 1 or any(p.name != name for p in known):
        return reply("这个称呼或姓名对应不止一个人，你指的是哪一位？",
                     "现有记录不能唯一确定是同一个人。", [("身份待核对", item[2]) for item in family])
    label = role*2 if role in ("哥","姐","弟","妹","爸","妈") else role
    identity_label = f"{name}是你的{label}"
    proof = [("人物关系", identity)]
    related = [(s, r) for s, r in denials if any(w in s for w in (role, name))]
    if any(("不是" in s or "不叫" in s) and r.at >= identity.at for s, r in related):
        return reply("这段人物关系后来有过更正，需要你确认。", "后来的说法与之前的身份记录不一致。",
                     proof + [("后来的说法", r) for s, r in related[-2:]])
    if kind == "身份":
        return reply(f"你提到过，{identity_label}。", "这条记录同时提到了姓名和称呼。", proof)
    hits = [item for item in values if item[0] in (role, name) and item[1] == kind]
    if not hits:
        near = [(s, r) for s, k, _, r in values if k == kind and same_sound(name, s)]
        if near:
            other, record = near[-1]
            return reply(f"有一条关于{other}的记录。{other}和{name}是同一个人吗？",
                         "名字读音一样，写法不同，暂时分开保留。", proof + [("同音姓名待确认", record)])
    workplace_only = kind == "位置" and not hits
    if workplace_only:
        kind = "工作地点"
        hits = [item for item in values if item[0] in (role, name) and item[1] == kind]
    if not hits:
        if workplace_only:
            kind = "位置"
        return reply(f"你提到过，{identity_label}，但没有查到能核对的{kind}记录。",
                     "只能确认之前提到过的关系，不能据此判断其他信息。", proof)
    subject, _, value, latest = hits[-1]
    proof.append((kind + "记录", latest))
    contradict = [(s, r) for s, r in related if r.at >= latest.at and value in s]
    if contradict or any(v != value and r.at == latest.at for _, _, v, r in hits):
        return reply(f"关于{name}的{kind}，记录不一致，暂时无法确认。",
                     "有相互冲突的说法。", proof + [("更正", r) for s, r in contradict] +
                     [("其他记录", r) for _, _, _, r in hits if r.at == latest.at])
    phrase = {"位置":"在", "工作地点":"的工作地点是", "职业":"的职业是", "住处":"住在", "偏好":"喜欢"}[kind]
    if any(r.at > latest.at and ("离开" in s or "搬走" in s) for s, r in related) and kind in ("位置", "住处", "工作地点"):
        return reply("后来的记录提到位置有变化，还不能确定现在在哪。", "后来的说法使原地点失效。",
                     proof + [("位置变更", r) for s, r in related[-1:]])
    summary = f"{identity_label}。"
    if latest.cite in linked:
        summary += f"前后紧接着说到同一个人，把原话中的「{linked[latest.cite]}」理解为{name}。"
    if identity.cite == latest.cite:
        summary += "同一条记录也提到了" + kind + "。"
    elif subject == role:
        summary += f"你还说过，你{role}{phrase}{value}。"
    else:
        summary += f"你还说过，{name}{phrase}{value}。"
    if any(v != value for _, _, v, _ in hits):
        summary += "有多次记录，采用最近一次的说法。"
    if kind == "位置":
        summary += "这是当时的位置，之后可能有变化。"
    if workplace_only:
        summary += "上班的地方只能说明工作地点。"
        return reply(f"你说过，{name}在{value}上班。没有查到现在的具体位置。", summary, proof)
    return reply(f"上次你提到，{name}{phrase}{value}。", summary, proof)
