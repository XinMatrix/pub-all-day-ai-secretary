"""Interpretations of diary entries. No commands, notifications or device access."""
import datetime as dt
import re

from web_answer import SECRET


PERIODS = {"凌晨": (0, 6), "早上": (6, 9), "上午": (6, 12), "中午": (11, 14),
           "下午": (12, 18), "晚上": (18, 24), "": (0, 24)}
OPS = {"add", "tentative", "promise", "move", "cancel"}
WEEK = "一二三四五六日"

FORMAT = """
仅为已明确表达的本人日程生成日记标注。每条独立事项一个对象，最多四项。禁止把问句、假设、转述、引用、讨论、举例、已结束的事当成新计划。
op 取 add（已定）、tentative（本人认真考虑但尚未定）、promise（本人明确承诺）、move（修改原安排）、cancel（取消已有安排）。
每项字段为 {"op":"操作","what":"本句原文中的事项或修改对象","day":"YYYY-MM-DD","time":"时间","when":"本句原文中的日期或时间片段","keys":["人名或具体事项原词"]}。keys 取 what 中的连续实体名和核心动作词，不含虚词。
what 必须是本句连续原词。新增时保留具体人物和事项，去掉时间及命令套话。修改时提取能唯一标识原事项的核心人名或事项名，去掉介词、方位词、语气词，保证是原事项标题的子串。若改口完全靠上文指代，what 留空。
day 按说话当天的本地日历换算；time 用24小时 HH:MM 或 凌晨、早上、上午、中午、下午、晚上，未说明时留空，绝不猜整点。when 必须逐字引用本句时间，不能填换算结果。
move 只改日期则 time 留空沿用，只有时刻变化则 day 留空。改动时若新时间明确带了早晚时段，用 period_word 逐字抄录这个时段词，未说早晚时省略，由本地继承原半天。cancel 的 day、time、when 均留空。仅当明确说到原日期时可额外用 from_day 给出原日期以区分同名事项。
无日期的承诺允许 day、time 和 when 留空。其余新增安排没有可确定日期时不能推断。
"""


def context(task, previous=""):
    """Only approved request parameters, never retrieved titles, times or replies."""
    if not isinstance(task, dict):
        return ""
    if task["action"] == "archive" and task.get("start"):
        date = dt.date.fromisoformat(task["start"][:10])
    elif task["action"] == "schedule":
        days = [item["day"] for item in task["changes"] if item.get("day")]
        if not days:
            return previous
        date = _date(days[-1])
    else:
        return ""
    monday = date - dt.timedelta(days=date.weekday())
    return ("\n上一轮用户讨论的日期为" + date.isoformat() + "。若接着问同周其它星期，"
            "且没有明确切换时间范围，按这组日期解析：" +
            " ".join(w + "=" + (monday + dt.timedelta(days=i)).isoformat() for i, w in enumerate(WEEK)))


def calendar(now):
    start = now.date() - dt.timedelta(days=now.weekday())
    weeks = []
    for n, label in ((-1, "上周"), (0, "本周"), (1, "下周"), (2, "下下周")):
        monday = start + dt.timedelta(days=n * 7)
        weeks.append(label + " " + " ".join(w + "=" + (monday + dt.timedelta(days=i)).isoformat()
                                              for i, w in enumerate(WEEK)))
    upcoming = [(now.date() + dt.timedelta(days=i)) for i in range(7)]
    weeks.append("未来七天对应的星期 " + " ".join(WEEK[d.weekday()] + "=" + d.isoformat() for d in upcoming))
    return ("\n日历中一周从周一开始。未指明哪一周的将来事项按最近一次尚未过去的星期计算。以这条消息发出时的本地时间为准 "
            + now.isoformat(timespec="seconds") + " 星期" + WEEK[now.weekday()] + "\n" + "\n".join(weeks))


ACTIVE = """
本人在陈述具体安排、承诺、改期或取消原安排时用 {"action":"schedule","changes":[事项对象]}。这是给日记加时间标注，不会设闹钟或执行任务。已有承诺但无法确定具体公历日期时用 promise 并保留原期限在 what 中，day 和 time 留空。
明确要求通知、提醒时仍用 remind。仅问日程时用 archive。内容不明确先澄清。无关闲聊正常对话。
""" + FORMAT + """
查询现有日程用 archive 的 plans，查询承诺用 promises。指定了一天中的一段时间时必须将 start、end 收窄到对应时段，不能覆盖全天。若要按具体事项或人物限定范围可额外加 focus 为原词。即使没有指定具体事务也可以询问是否有空，此时必须查询 plans。
如果姓名前有用于区分同名者的单位、分组等定语，记忆的 subject 和查询的 query 必须原样保留整个带定语的人名，包括中间的“的”。仅在本人明确纠正同一人物身份时可在 remember 顶层另加 "correction":true，不能仅凭同名替换关系。偏好属性使用一致的名词，不把偏好程度当成字段名。
要追溯某件事为何变更、原来说法和取消过程，用 archive 的 history，query 为单个核心人物名或事项名，去掉介词。
明确要求记住或明确更正长期事实仍用 remember，单条确定事实务必附 fact。人物关系以另一位人物在本句的完整称呼作 subject，姓名前有组织或身份限定语时必须包括“限定语的姓名”全部连续原词，不能只给姓名。严禁使用代词，field 固定为关系，value 只写对方相对于说话者的身份称谓。物品位置用 place，主体为物品；偏好用 preference，主体为完整称呼，field 用稳定的属性核心名词。subject、value 必须来自本句原文。
查个人事实或人物关系用 {"action":"archive","view":"facts","query":"单个主体名或称谓","field":"所问的属性"}。属性与主体必须分开，严禁把属性写进 query。只问称谓指向谁时省略 field。涉及先前讨论的私人称谓时即使省略所属人也要查 facts。档案独立于聊天历史，绝对不能以对话缺少信息为由声称用户没有告诉过你。明确询问手机端记忆用 recall。不要把长期偏好当作日程或把日程当成长期偏好。
"""


def _date(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError("Invalid date")
    return dt.date.fromisoformat(value)


def time_evidence(text, what, when, item):
    """Accept two exact spans around the same named event, never fuzzy substitutions."""
    if when in text:
        return True
    if not what or not item["day"] or not item["time"] or item["op"] == "cancel":
        return False
    for cut in range(2, len(when)-1):
        left, right = when[:cut], when[cut:]
        start = text.find(left)
        if start < 0 or text.count(left)!=1 or text.count(right)!=1:
            continue
        begin = start+len(left)
        end = text.find(right,begin)
        if end < begin or end-begin > 100:
            continue
        gap = text[begin:end]
        if what in gap and not re.search(r"[。！？!?；;\n]",gap):
            return True
    return False


def changes(data, text, now):
    if type(data) is not list or not 1 <= len(data) <= 4 or SECRET.search(text):
        raise ValueError("Invalid schedule")
    out = []
    for item in data:
        if type(item) is not dict:
            raise ValueError("Invalid annotation fields")
        item = {"time":"", "day":"", "when":"", **item}
        if set(item) - {"from_day", "keys", "period_word"} != {"op", "what", "when", "day", "time"}:
            raise ValueError("Invalid annotation fields")
        keys = item.pop("keys", [])
        if not isinstance(keys, list) or len(keys) > 6 or not all(isinstance(k, str) for k in keys):
            raise ValueError("Invalid keys")
        if any(type(s) is not str or len(s) > 96 or s != s.strip() or SECRET.search(s)
               for s in item.values()):
            raise ValueError("Invalid annotation value")
        op, what, day, time, when = (item[k] for k in ("op", "what", "day", "time", "when"))
        editing = op in ("move", "cancel")
        if op not in OPS or what not in text or not time_evidence(text,what,when,item) or (not editing and not what):
            raise ValueError("Missing source")
        if "from_day" in item:
            if not editing:
                raise ValueError("Unexpected old date")
            _date(item["from_day"])
        if day and abs((_date(day) - now.date()).days) > 730:
            raise ValueError("Date outside diary horizon")
        if time not in PERIODS and not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", time):
            raise ValueError("Invalid time")
        if item.get("period_word") and (op != "move" or item["period_word"] not in when):
            raise ValueError("Missing spoken period")
        if op == "cancel":
            if day or time or when:
                raise ValueError("Unexpected cancellation time")
        elif op == "promise" and not day and not time and not when:
            pass
        elif not when or not day and (op != "move" or not time):
            raise ValueError("Missing event time")
        if keys:
            item["keys"] = [k for k in keys if 2 <= len(k) <= 32 and k in what and not SECRET.search(k)]
        if item not in out:
            out.append(item)
    return out
