"""Build a read-only, sourced answer from explicit relationship and attribute statements."""
import datetime as dt
from dataclasses import dataclass
import re

from diary_index import citation
from web_answer import SECRET, result


# These are question/statement forms, not a dictionary of people or place names.
WORD = r"[\u3400-\u9fffA-Za-z·]{1,16}"
FIELDS = {
    "位置": ("地址", "位置", "所在城市", "所在地点", "所在地", "地点", "在哪", "在哪儿", "在哪里", "人呢", "在什么地方", "在什么位置"),
    "住处": ("住址", "居住地", "住处", "住哪儿", "住哪里", "住在哪", "住在哪儿", "住在哪里"),
    "工作地点": ("工作地点", "工作地", "在哪里工作", "在哪儿工作", "在哪工作", "在哪上班", "在哪里上班", "在哪儿上班",
             "在哪个城市工作", "在哪个城市上班", "在什么地方工作", "在什么地方上班", "工作地点在哪", "工作地点在哪里"),
    "职业": ("职业", "工作", "职业是什么", "的职业是什么", "做什么工作", "是做什么的", "是干什么的",
           "干什么工作", "做什么工作的", "是做什么工作的", "是干什么工作的", "是干嘛的",
           "什么职业", "是什么职业", "从事什么职业", "从事什么工作", "工作是什么", "职业是啥"),
    "偏好": ("喜欢什么", "喜欢吃什么", "偏好", "喜好"),
    "身份": ("姓名", "名字", "关系", "身份", "叫什么", "叫什么名字", "是谁"),
}
# Match long predicates before shorter suffixes (e.g. work vs location).
ASKS = {label: kind for kind, labels in FIELDS.items() for label in labels
        if label not in {"地址", "位置", "所在城市", "所在地点", "所在地", "地点", "工作", "关系",
                         "姓名", "名字", "身份", "喜好", "偏好", "住址", "居住地", "住处", "工作地"}}
QUESTION = re.compile(
    rf"^(?:请问|帮我查一下|查一下|你还记得|你记得|我想知道)?(?P<who>{WORD}?)(?:现在|目前|最近|上次)?"
    r"(?:的)?(?P<ask>" + "|".join(sorted(ASKS, key=len, reverse=True)) + r")(?:了|呢|吗|啊|呀)?$")
SHORT_ASK = re.compile(r"(?:那(?:么)?|然后|所以)?[，,]?(?:现在|目前)?(?P<ask>"
                       + "|".join(sorted(ASKS, key=len, reverse=True)) + r")(?:呢|啊|呀)?$")


def role_key(label):
    # Only exact kinship forms. Never collapse e.g. 表姐 and 姐姐.
    return label*2 if label in ("哥", "姐", "弟", "妹", "爸", "妈") else label


UNSURE = re.compile(
    r"假如|假设|要是|如果|比如|举例|可能|大概|或许|也许|据说|好像|听说|转述|别人说|小说|故事|虚构|"
    r"应该|打算|准备|明天|下周|将要|计划|以前|曾经|去年|昨天|上周|猜|[?？]|是不是|会不会|怎么|哪里|哪儿|什么|吗|是否|或者|不确定")
NEGATIVE = re.compile(r"不叫|不是|不住|不在|不喜欢|离开|已搬走|不再")
# An action taking place somewhere does not establish an address or current whereabouts.
ACTIVITY = re.compile(r"开会|出差|上班|工作|读书|上学|吃饭|学习|等我|看书|做饭|睡觉|说话|处理|准备|忙|想|做|找|写|玩|开车|路上|聊天|打电话|待过|住过|过夜|旅游|旅行")
ROLE = r"(?:我(?:的)?|本人(?:的)?)(?P<role>" + WORD + r"?)"
IDENTITY = (
    re.compile(ROLE + r"(?:的?名字[是叫]|名叫|叫做|叫|全名是)(?P<name>" + WORD + r")"),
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
    if follow:
        short = SHORT_ASK.fullmatch(text)
        if short:
            return "", ASKS[short["ask"]]
    text = re.sub(r"^(?:那么|那|然后|所以)[，,]?(?=[他她])", "", text)
    match = QUESTION.fullmatch(text)
    if match:
        text, field = match.group("who", "ask")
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


def clauses(raw, wake):
    for sentence in re.split(r"[。！!；;\n]", raw):
        if UNSURE.search(sentence) or re.search(r"[“”「」]|说[，,:：]|说我|(?:他|她|你)的(?!职业是|工作地点是)|告诉|转告|听人|消息称|表示|声称|提到|写道|据悉", sentence):
            continue
        if wake and sentence.strip().startswith(wake):
            sentence = sentence.strip()[len(wake):]
        sentence = re.sub(r"^\s*(?:请)?(?:帮我)?(?:记住|记一下|记下来|记得|更正一下|我说错了|更正|不对)[，,：:\s]*", "", sentence)
        # A pause between an introduction and a pronoun is not always punctuated.
        if re.search(r"叫|名字是|上班|工作", sentence):
            sentence = re.sub(r"(?<=[\u3400-\u9fff])(?=[他她](?:现在|目前)?(?:在|住在|是一|的职业是))",
                              "，", sentence)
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


JOB = re.compile(r"(?P<who>" + WORD + r"?)(?:现在|目前)?(?P<marker>的职业是|职业是|是一名|是一位|是一个|是个|从事的是|从事|担任)(?P<job>" + WORD + r")")
PRONOUN = re.compile(r"^((?:那(?:么)?|然后|所以)?[，, ]*)([他她])(?!们)")


# A plain copula also introduces relationships, qualities and guesses. Accept
# short job titles only with a professional suffix or an explicit job marker.
TITLE = re.compile(r"[\u3400-\u9fff]{0,9}(?:师|员|医生|护士|会计|司机|编辑|助理|经理|教授|主任|教练|导游|翻译|记者|警察|导演|顾问|店长|销售)$")
BARE_JOB = re.compile(r"(?P<who>" + WORD + r"?)(?:现在|目前)?(?:是|当|做)(?P<job>" + WORD + r")")
AT_JOB = re.compile(r"(?P<who>" + WORD + r"?)(?:现在|目前|最近)?在(?P<place>" + WORD
                    + r"?)(?:当|担任|做)(?:一名|一位|一个)?(?P<job>" + WORD + r")")


# Work duration belongs to the event, not the place name. Only a positive
# present-tense employment statement can keep a subject active for a follow-up.
WORK = re.compile(
    r"(?P<place>.+?)(?:已经|已|一共|总共)?(?:工作|上班|任职)"
    r"(?:了|已有|有)?(?:将近|快|大约|差不多|满)?"
    r"(?:[零一二两三四五六七八九十百半几多0-9]+(?:个|年零)?(?:多|半)?(?:年|月|周|天)(?:多|半|左右)?)?了?$")
SITE = r"(?:工地|工厂|车间|厂里|厂区|公司|单位|学校|医院|门店|店里|银行|项目部|团队|部门|办公室|酒店|餐厅|仓库|园区|车站|机场|实验室|研究所)"
QUALIFIER = re.compile(r"^(?:(?:[这那](?:边|里|儿)|当地)(?:的)?(?:" + SITE + r"的)?|" + SITE + r"的)")
SITE_NOTE = re.compile(SITE + r"的$")


def job_title(value):
    # Strip a locative modifier, never an arbitrary possessive such as 我的.
    value = QUALIFIER.sub("", value, count=1)
    # A spoken afterthought sometimes arrives without a comma.
    value = SITE_NOTE.sub("", value)
    return re.sub(r"^(?:一名|一位|一个)", "", value)


def title(value):
    return (len(value) >= 2 and TITLE.fullmatch(value)
            and not re.search(r"的|朋友|同学|[说叫和或]|不|想要|以前|好像|吗|过|了|曾|还没|准备|想当|想做|学过", value))


def properties(text):
    match = AT_JOB.fullmatch(text)
    if match:
        who, place, job = match.group("who", "place", "job")
        prop = attribute(who + "工作地点是" + place)
        if prop and title(job) and not NEGATIVE.search(text):
            return [prop, (prop[0], "职业", job)]
        return []
    prop = attribute(text)
    return [prop] if prop else []


def attribute(text):
    job = JOB.fullmatch(text)
    if job and not NEGATIVE.search(text):
        who, value = normalize(job["who"]), job_title(job["job"])
        if job["marker"] in ("是一个", "是个") and not title(value):
            return None
        if (who and who not in ("他", "她", "它", "你") and len(value) >= 2
                and not re.search("的|朋友|同学|人$|[说叫和]|想要|以前", value)):
            return who, "职业", value
    bare = BARE_JOB.fullmatch(text)
    if bare and not NEGATIVE.search(text):
        who, value = normalize(bare["who"]), job_title(bare["job"])
        if (who and who not in ("他", "她", "它", "你") and title(value)
                and not who.endswith(("想", "希望", "打算", "要", "准备", "曾", "曾经"))):
            return who, "职业", value
    m = PREDICATE.fullmatch(text)
    if not m:
        return None
    who, verb, value = m.group("who", "verb", "value")
    who = normalize(who)
    if verb in ("工作地点是", "住址是"):
        who = who.removesuffix("的")
    if not who or who in ("他", "她", "它", "你") or NEGATIVE.search(text):
        return None
    kind = "位置"
    if verb in ("喜欢", "最喜欢", "爱吃"):
        kind = "偏好"
    elif verb == "工作地点是":
        kind = "工作地点"
    elif verb in ("住在", "居住在", "住址是", "搬到", "搬到了"):
        kind = "住处"
    elif verb == "在" and (work := WORK.fullmatch(value)):
        value = work["place"]
        if value in ("这里", "那里", "这边", "那边", "当地") or re.search("没|尚未|未曾", value):
            return None
        kind = "工作地点"
    if kind != "偏好":
        if value.startswith(("看", "听", "跑", "走", "吃", "睡", "打", "等", "去", "赶", "开着")):
            return None
        value = value.removesuffix("了")
        if len(value) < 2 or "哪" in value or ACTIVITY.search(value) or re.search("过$|[的是]|不|让|叫|说|和|还是", value):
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
        self.statements = []

    def observe(self, text, at, *, asking=False):
        old = self.subject if self.at and 0 <= (at - self.at).total_seconds() <= 90 else ""
        self.subject, self.at = "", at
        self.statements = []
        request = question(text, follow=True) if asking else None
        if request:
            person, kind = request
            if person in ("", "他", "她"):
                self.subject = old
                return (old, kind) if person or old else None
            if not re.search("和|还是|或者|他们|她们|以及", person):
                self.subject = person
            return None

        # Work left to right. An omitted subject is safe only inside the
        # same turn. Never use the final person to rewrite earlier clauses.
        subjects = set()
        current = old
        last_job = False
        for part in clauses(text, ""):
            if last_job and SITE_NOTE.fullmatch(part):
                # A trailing workplace clarification still describes that job.
                last_job = False
                continue
            last_job = False
            pair = relation(part)
            if pair:
                role, name = pair
                self.roles.setdefault(name, set()).add(role_key(role))
                subjects.add(name)
                current = name
                self.statements.append((part, ""))
                continue
            pronoun = ""
            if current and len(subjects) <= 1:
                match = PRONOUN.match(part)
                if match:
                    pronoun = match[2]
                    part = current + part[match.end():]
                elif subjects and re.match(r"^(?:在|住在|现在在|是|职业是|工作地点是|从事|担任)", part):
                    part = current + part
            self.statements.append((part, pronoun))
            props = properties(part)
            if props:
                last_job = any(field == "职业" for _, field, _ in props)
                subject = props[0][0]
                if role_key(subject) in self.roles.get(current, ()):
                    subject = current
                subjects.add(subject)
                current = subject
            elif not (pronoun and NEGATIVE.search(part)):
                current = ""
        if len(subjects) <= 1 and current and self.statements:
            self.subject = current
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
    """In-memory adapter for callers that already supplied verified evidence."""
    from memory_layers import Episodes, Query, Turn
    episodes = Episodes()
    for row in sorted(evidence, key=lambda r: r.at):
        episodes.consume(Turn(row), wake)
    who, field = question_pair
    return episodes.knowledge.answer(Query(role_key(who), field), known, episodes)
