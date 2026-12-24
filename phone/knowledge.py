"""Local entity resolution and evidence retrieval. All labels come from the selected profile."""
import datetime as dt
import re
import time
from dataclasses import dataclass

from personal import describe, norm
from planner import Planner

# Short concept groups for offline recall. Model-generated terms are also accepted.
CONCEPTS = (
    ("价格", "单价", "费用", "报价", "金额", "多少钱", "预算", "花费", "票价"),
    ("喜欢", "偏好", "口味", "爱好", "习惯"),
    ("答应", "承诺", "约定", "说好", "保证"),
    ("日程", "预约", "约会", "安排", "会议", "约见"),
    ("图片", "海报", "照片", "相片", "图像"),
    ("路线", "地址", "地点", "在哪", "位置", "去过"),
    ("进展", "进度", "状态", "做到哪", "完成情况"),
    ("聊天", "消息", "对话", "聊过", "说过", "说了", "提到"),
)
SOURCES = {"wechat": ("聊天", "消息", "对话", "聊过", "说了", "说过", "微信记录"),
           "photo": ("图片", "照片", "相片"), "video": ("视频", "短片"),
           "voice": ("语音", "录音", "转写"), "document": ("文档", "报价单", "文件"),
           "calendar": ("日程", "日历", "预约"), "location": ("定位", "坐标", "去过"),
           "task": ("待办", "任务", "要做", "没做", "未完成", "进度", "还要做")}
FIELDS = {"wechat_id": ("微信id", "原始id", "wxid"), "wechat": ("微信号", "微信账号"),
          "phone": ("电话", "号码", "手机", "联系方式"), "relation": ("关系", "什么人")}


class Clarify(ValueError):
    pass


def any_in(text, words):
    return any(w in text for w in words)


def identifiers(entity):
    return (entity["name"], *entity.get("aliases", []),
            *(entity[k] for k in ("relation", "wechat_id", "wechat", "phone") if entity.get(k)))


def find_entities(text, collection):
    spans = []
    for entity in collection:
        for raw in identifiers(entity):
            phrase = norm(raw)
            for hit in re.finditer(re.escape(phrase), text):
                spans.append((hit.start(), hit.end(), entity["id"]))
    # Prefer a full name over a shorter alias inside it. Ties require clarification.
    return {key for a, b, key in spans
            if not any(i <= a and b <= j and j-i > b-a for i, j, _ in spans)}


def date_window(query, today):
    for word, delta in (("前天", -2), ("昨天", -1), ("昨日", -1), ("今天", 0), ("今日", 0),
                        ("明天", 1), ("后天", 2)):
        if word in query:
            return today + dt.timedelta(days=delta), today + dt.timedelta(days=delta+1)
    if "上个月" in query or "上月" in query:
        last = today.replace(day=1)
        return (last - dt.timedelta(days=1)).replace(day=1), last
    if "上周" in query or "本周" in query:
        start = today-dt.timedelta(days=today.weekday() + (7 if "上周" in query else 0))
        return start, start+dt.timedelta(days=7)
    match = re.search(r"近(\d{1,3}|一|两|三|七)天", query)
    if match:
        n = match[1]
        count = int(n) if n.isdecimal() else {"一":1, "两":2, "三":3, "七":7}[n]
        return today-dt.timedelta(days=max(0, count-1)), today+dt.timedelta(days=1)
    return None


def features(row, data):
    """Extract traceable links from previously unstructured notes, without changing originals."""
    result = dict(row)
    text = norm(row["text"])
    for key, group in (("person", "people"), ("project", "projects")):
        if not row.get(key):
            ids = find_entities(text, data[group])
            if len(ids) == 1:
                result[key] = ids.pop()
    if not row.get("place"):
        place = re.search(r"(?:地点[是为：:]?|位于|约在|在)([\w·]{2,18}?)(?:见面|集合|开会|碰面|[，。,\s]|$)", row["text"])
        if place:
            result["place"] = place[1]
    tags = set(row.get("tags", []))
    for group in CONCEPTS:
        if any_in(text, group):
            tags.add(group[0])
    result["tags"] = sorted(tags)
    return result


@dataclass
class Context:
    text: str
    person: dict
    project: dict
    rows: list
    data: dict
    window: tuple = None

    def matching(self, kinds=()):
        for row in self.rows:
            if kinds and row["kind"] not in kinds:
                continue
            if self.person and self.person["id"] != row.get("person"):
                continue
            if self.project and self.project["id"] != row.get("project"):
                continue
            if self.window:
                if not row.get("at"):
                    continue
                date = dt.datetime.fromisoformat(row["at"]).date()
                if not self.window[0] <= date < self.window[1]:
                    continue
            yield row


class Knowledge:
    def __init__(self, library, stores=lambda: ()):
        self.library, self.stores = library, stores
        self.plan = Planner(library.root)
        self.clear()

    def clear(self):
        self.last = {}
        self.until = 0

    def rows(self, data=None):
        data = data or self.library.load()
        rows = [features(row, data) for row in self.library.records(data, self.stores())]
        return self.plan.merge(rows)

    def resolve(self, prompt, today=None):
        query = norm(prompt)
        if not query:
            raise Clarify("请提供人物、项目或要查的内容。")
        data = self.library.load()
        selected = {}
        for key, group, refs in (("person", "people", ("她", "他", "对方", "那个人", "这位")),
                                 ("project", "projects", ("这个项目", "那个项目", "该项目"))):
            options = {x["id"]: x for x in data[group]}
            matches = find_entities(query, data[group])
            if len(matches) > 1:
                self.clear()
                names = "、".join(options[i]["name"] for i in sorted(matches))
                raise Clarify("请用全名指定一位或一个项目。可选 " + names)
            if not matches and any_in(query.replace("其他", ""), refs):
                if time.monotonic() < self.until and self.last.get(key) in options:
                    matches.add(self.last[key])
                else:
                    raise Clarify("请先说清楚指的是谁或哪个项目。")
            selected[key] = options[next(iter(matches))] if matches else None
        if any(selected.values()):
            self.last = {k: obj["id"] for k, obj in selected.items() if obj}
            self.until = time.monotonic() + 180
        return Context(query, selected["person"], selected["project"], self.rows(data), data,
                       date_window(query, today or dt.date.today()))

    def query(self, prompt, terms=()):
        try:
            return answer(self.resolve(prompt), terms)
        except Clarify as exc:
            return str(exc)


def contact(ctx):
    obj = ctx.person
    wanted = [field for field, words in FIELDS.items() if any_in(ctx.text, words)]
    labels = {"wechat_id": "微信 ID", "wechat": "微信号", "phone": "手机号", "relation": "关系"}
    values = [labels[k] + " " + obj.get(k, "未登记") for k in wanted]
    return " · ".join([obj["name"], *values] if values else [obj["name"], obj.get("relation", "联系人")])


def answer(ctx, terms=()):
    query = ctx.text
    if ctx.person and (any(any_in(query, words) for words in FIELDS.values()) or "是谁" in query):
        return contact(ctx)
    kinds = [kind for kind, words in SOURCES.items() if any_in(query, words)]
    if "wechat" in kinds:
        kinds = ["wechat"]
    keywords = [norm(term) for term in terms if norm(term)]
    ranked = []
    for row in ctx.matching(kinds):
        if row["kind"] == "contact":
            if ctx.person and not ctx.window:
                ranked.append((2, dict(row, text=contact(ctx))))
            continue
        text = norm(" ".join([row["text"], row.get("place", ""), *row.get("tags", [])]))
        score = 0
        if ctx.person or ctx.project:
            score += 2
        if ctx.window or kinds:
            score += 2
        if query in text:
            score += 12
        score += sum(6 for term in keywords if term in text)
        score += sum(5 for group in CONCEPTS if any_in(query, group) and any_in(text, group))
        score += sum(4 for tag in row.get("tags", []) if norm(tag) in query)
        # Overlapping two-character tokens support free-form Chinese without segmentation.
        score += min(8, sum(1 for word in {query[i:i+2] for i in range(len(query)-1)}
                            if word in text and word not in ("我的", "什么", "怎么", "一下", "这个")))
        if score:
            ranked.append((score, row))
    ranked.sort(key=lambda pair: (pair[0], pair[1].get("at", "")), reverse=True)
    if not ranked:
        return "没有找到符合条件的记录。"
    title = " · ".join(e["name"] for e in (ctx.person, ctx.project) if e)
    lines = [describe(row) for _, row in ranked[:4]]
    return "\n\n".join(filter(None, (title, *lines)))
