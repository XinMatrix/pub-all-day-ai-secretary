"""Validated plans and revision snapshots. No model receives private calendar rows."""
import datetime as dt
import hashlib
import re

RULES = """
一次明确委托的日程关联提醒优先用 {"action":"event_alarm","title":"事项连续原词","event":"带时区ISO8601事发时间","lead":提前的整数秒,"level":"normal或important或alarm"}。
明确相对某个已有日程提前提醒但未再说事件时间时省略 event，title 只取能区分的原词。直接给提醒时刻或倒计时仍用 remind。
已经关联后，改期或取消日程本身用 schedule 的 move 或 cancel，手机同步联动。用户单独撤销提醒才用 alarm_control 的 cancel。
只有明确说事情已经完成才用 {"action":"task_state","op":"done","target":"事项中有区分度的连续原词"}。仅收到提醒仍用 alarm_control 的 ack。询问某个提醒对应的任务有没有完成用 task_state 的 status。当前刚响的可省 target。不能凭已读推断任务完成。
需要根据到达时刻倒推准备出发用 {"action":"departure","title":"事项原词","event":"带时区的到达ISO8601","travel":路程整数秒,"prep":准备和预留总秒数,"level":"important"}。路程必须由用户提供作为保底，准备未提取零。用户明确指定预设路线和查询路况时才额外给 route 原名。不能猜路程或擅自定位。
本人明确要求将手机此刻所在位置记为一个地点时用 {"action":"save_place","place":"地点名称原词"}。不可推测、录入未知坐标。
要求到某个已命名的地点时提醒用 {"action":"arrival","place":"地点名称原词","title":"要办的事项原词"}。仅一次，默认有效24小时，可选 seconds 指定有效期。不要自动创建地点。
明确要求到期未收到指定人的回复才提醒用 {"action":"no_reply","sender":"姓名原词","title":"届时要做的事","seconds":等待秒数}，也可用带时区 at 替代 seconds。若用户明确提供应用名可附 app。只依赖已授权的新通知，不会对外发消息。
"""


def field(value, limit=80):
    if not isinstance(value, str) or not value.strip() or len(value) > limit or not value.isprintable():
        raise ValueError("Invalid label")
    return value.strip()


def integer(n, low, high):
    if type(n) is not int or not low <= n <= high:
        raise ValueError("Invalid duration")
    return n


def instant(value, now):
    at = dt.datetime.fromisoformat(field(value, 40))
    if at.tzinfo is None or not now < at.timestamp() < now + 730*86400:
        raise ValueError("Invalid date")
    return int(at.timestamp()*1000)


def parse(obj, prompt, now):
    action = obj["action"]
    if action in ("arrival","save_place","no_reply"):
        name = "sender" if action=="no_reply" else "place"
        value = field(obj.get(name),40)
        if value not in prompt:
            raise ValueError("Unknown source")
        if action=="save_place" and set(obj)=={"action","place"}:
            return dict(action=action, place=value)
        if action=="arrival" and set(obj)-{"seconds"}=={"action","place","title"}:
            return dict(action=action, place=value,text=field(obj["title"]),
                        seconds=integer(obj.get("seconds",86400),60,604800))
        if action=="no_reply" and set(obj)-{"app","action","sender","title"} in ({"at"},{"seconds"}):
            at = instant(obj["at"],now) if "at" in obj else int((now+integer(obj["seconds"],1,2592000))*1000)
            app=field(obj["app"],60) if "app" in obj else ""
            if app not in prompt or at>int((now+2592000)*1000):
                raise ValueError("Invalid scope")
            return dict(action="remind", text=field(obj.get("title")), sender=value, app=app, at=at)
        raise ValueError("Invalid condition")
    if action == "departure" and set(obj)-{"route","level","prep"} == {"action","title","event","travel"}:
        from travel_time import route_id
        travel = integer(obj["travel"],1,86400)
        prep = integer(obj.get("prep",0),0,86400)
        plan = parse(dict(action="event_alarm",title=obj["title"],event=obj["event"],
                          lead=travel+prep,level=obj.get("level","important")),prompt,now)
        plan.update(travel=travel,prep=prep)
        if "route" in obj:
            if field(obj["route"]) not in prompt:
                raise ValueError("Unknown route")
            plan["route"] = route_id(obj["route"])
        return plan
    if action == "task_state" and set(obj) - {"target"} == {"action","op"} and obj["op"] in ("done","status"):
        result = dict(action=action, op=obj["op"], requested=int(now*1000))
        if "target" in obj:
            result["target"] = field(obj["target"])
        return result
    if action == "event_alarm" and set(obj) - {"event","level"} == {"action","title","lead"}:
        title, level = field(obj["title"]), obj.get("level","normal")
        if title not in prompt or level not in ("normal","important","alarm"):
            raise ValueError("Ungrounded plan")
        result = dict(action=action, text=title, level=level, lead=integer(obj["lead"],0,604800))
        if "event" in obj:
            result["event"] = instant(obj["event"], now)
        return result
    raise ValueError("Unsupported plan")


def token(row):
    return hashlib.sha256(row["series"].encode()).hexdigest()[:32]


def snapshot(index, row):
    # Revision numbers include cancellations. Never return an earlier revision after loss of evidence.
    if not index._valid_series(row["series"]):
        raise ValueError("Source unavailable")
    count = sum(r.get("series") == row["series"] for r in index.rows)
    at = 0
    if row["op"] != "cancel":
        if not row["day"] or not re.fullmatch(r"\d\d:\d\d", row["time"]):
            raise ValueError("Need exact time")
        at = int(dt.datetime.fromisoformat(row["day"]+"T"+row["time"]).timestamp()*1000)
    return dict(series=token(row), version=count, event=at)


def patches(index, ids=None, uid=None):
    with index.day.lock:
        index._load()
        out = []
        for row in index._heads().values():
            if uid is not None and (row["uid"] != uid or row["op"] not in ("move","cancel")):
                continue
            if ids is not None and token(row) not in ids:
                continue
            try:
                out.append(snapshot(index, row))
            except ValueError:
                continue
        return out


def link(index, stamp, row, raw, task):
    from diary_index import key, matches_topic
    title, lead = task["text"], task["lead"]
    with index.day.lock:
        index._load()
        def find():
            result = []
            for r in index._heads().values():
                if r["op"] == "cancel" or not matches_topic(key(title),r["what"]):
                    continue
                if "event" in task:
                    t = dt.datetime.fromtimestamp(task["event"]/1000)
                    if (r["day"],r["time"]) != (str(t.date()),t.strftime("%H:%M")):
                        continue
                elif r["day"] and r["day"] < str(stamp.date()):
                    continue
                result.append(r)
            return result
        matches = find()
        if not matches and "event" in task:
            t = dt.datetime.fromtimestamp(task["event"]/1000)
            if t.replace(second=0, microsecond=0).timestamp()-lead <= stamp.timestamp():
                raise ValueError("Past lead")
            item = dict(op="add",what=title,day=str(t.date()),time=t.strftime("%H:%M"),when=raw[:80])
            index.append(stamp,row.uid,raw,plans=[item])
            index._load()
            matches = find()
        if len(matches) != 1:
            raise ValueError("Ambiguous plan")
        data = snapshot(index,matches[0])
        at = data["event"] - lead*1000
        if at <= stamp.timestamp()*1000:
            raise ValueError("Past lead")
        extras = {k:task[k] for k in ("travel","prep","route","traffic") if k in task}
        return dict(action="remind",text=matches[0]["what"],level=task["level"],lead=lead,at=at,**extras,**data)
