"""Local tools for grounded personal questions. Only proposals cross the model boundary."""
import asyncio
import datetime as dt
from planner import briefing
import json
import secrets
from collections import Counter

from knowledge import Clarify, FIELDS, Knowledge, answer, any_in, contact
from personal import describe, norm

OPS = {"contact", "chat", "export", "projects", "work", "memory", "schedule", "brief"}
EXPORT = ("导出", "另存", "存成", "保存为", "备份")
CHAT = ("聊天", "微信记录", "微信消息", "对话", "消息", "聊了", "聊过", "说了", "说过")
NEGATED = ("不要", "不用", "别再", "别帮", "别导", "取消", "假如", "假设", "如果", "能否", "怎么导", "如何导")


def blocked(text):
    return any_in(text, NEGATED) or any(c in text for c in '“”"「」')


def classify(text):
    q = norm(text)
    if any_in(q, EXPORT):
        return "export"
    if any_in(q, ("简报", "日报", "每天总结", "今日总结", "今天的总结", "总结今天", "今天有什么", "今天要做", "今日安排")):
        return "brief"
    if any_in(q, CHAT):
        return "chat"
    if any_in(q, ("日程", "日历", "约会", "行程")):
        return "schedule"
    if any_in(q, ("项目", "工作区", "仓库", "目录", "路径", "文件夹", "存在哪")):
        return "projects"
    if any_in(q, ("待办", "没做", "答应", "任务", "未完成", "进度", "还欠", "没办")):
        return "work"
    if any_in(q, ("是谁", "哪位")) or any(any_in(q, words) for words in FIELDS.values()):
        return "contact"
    return "memory"


def result(text):
    return {"action": "result", "text": text, "private": True}


def output(path, body):
    # Fixed directory and generated name. Neither the prompt nor a contact controls the path.
    folder = path / "exports"
    folder.mkdir(exist_ok=True)
    if folder.resolve().parent != path.resolve():
        raise ValueError("Unexpected export directory")
    target = folder / (secrets.token_hex(12)+".json")
    with target.open("x", encoding="utf8") as stream:
        stream.write(body)
    return target


def conversations(ctx, export):
    if not ctx.person:
        raise Clarify("请指定一位聊天对象，可以用姓名或已登记的称呼。")
    person = ctx.person
    rows = sorted(ctx.matching({"wechat"}), key=lambda row: row["at"])
    if not rows:
        return result("所选范围没有已导入的微信记录。")
    messages = [dict(at=r["at"], sender="我" if r["sender"] == "me" else person["name"],
                     text=r["text"]) for r in rows]
    mine = sum(r["sender"] == "me" for r in rows)
    topics = Counter(tag for row in rows for tag in row.get("tags", []))
    summary = f"{person['name']} · {len(rows)} 条，自己 {mine} 条，对方 {len(rows)-mine} 条"
    summary += "\n" + rows[0]["at"][:10] + " 至 " + rows[-1]["at"][:10]
    if topics:
        summary += "\n主题  " + "、".join(k for k, _ in topics.most_common(5))
    tasks = [r["text"] for r in ctx.rows if r["kind"] == "task" and not r["done"]
             and r.get("source_id") in {row["id"] for row in rows}]
    if tasks:
        summary += "\n尚待跟进  " + "、".join(tasks)
    if export:
        payload = dict(source="已导入微信文本", name=person["name"], summary=summary, messages=messages)
        return dict(action="export", body=json.dumps(payload, ensure_ascii=False, indent=2), preview=summary)
    if any_in(ctx.text, ("她说", "他说", "对方", "她上", "他上")):
        messages = [m for m, row in zip(messages, rows) if row["sender"] == "them"]
    lines = [m["at"].replace("T", " ") + "  " + m["sender"] + " · " + m["text"] for m in messages[-5:]]
    return result(summary + "\n\n" + ("\n".join(lines) or "没有对方的消息。"))


def projects(ctx):
    projects = ctx.data["projects"]
    if ctx.project:
        projects = [ctx.project]
    elif not any_in(ctx.text, ("所有", "全部", "各个", "哪些", "每个", "几个", "项目清单", "项目都")) and not ctx.person:
        raise Clarify("请指定项目名称或简称，或者询问所有项目。")
    lines = []
    for p in projects:
        rows = [r for r in ctx.matching({"task"}) if r.get("project") == p["id"]]
        if ctx.person and not rows:
            continue
        due = sorted((r for r in rows if not r["done"]), key=lambda r: r["at"])
        lines.append(p["name"] + "  ·  " + p["path"] + "\n" + p["goal"] + "\n" +
                     ("待办  " + "；".join(r["text"] for r in due) if due else "没有登记的未完成任务。"))
    return result("\n\n".join(lines) or "没有匹配的项目。")


class Secretary:
    def __init__(self, memory: Knowledge):
        self.memory = memory

    def handle(self, prompt, op=None, terms=()):
        q = norm(prompt)
        if not q:
            return result("请输入要查询的内容。")
        if any_in(q, ("转账", "付款", "发消息给", "发送给", "替我发", "帮我发", "删除", "清空", "撤回")):
            return result("我没有执行发送、付款或删除操作。可在草稿模式准备内容。")
        op = op or classify(q)
        if op not in OPS:
            raise ValueError("Unknown tool")
        if op == "export" and (blocked(q) or not any_in(q, EXPORT) or not any_in(q, (*CHAT, "微信"))):
            return result("没有导出。请明确指定要导出的微信聊天对象和范围。")
        try:
            ctx = self.memory.resolve(prompt)
            if op == "brief":
                return result(briefing(list(ctx.matching()) if ctx.person or ctx.project else ctx.rows, dt.datetime.now()))
            if op == "export" or op == "chat":
                return conversations(ctx, op == "export")
            if op == "contact":
                if not ctx.person:
                    raise Clarify("没有唯一匹配的联系人，请补充姓名。")
                return result(contact(ctx))
            if op == "projects" or (op in ("work", "memory") and ctx.project
                                    and any_in(q, ("做什么", "干什么", "在哪", "任务", "进度", "目录"))):
                return projects(ctx)
            if op in ("work", "schedule"):
                kind = "task" if op == "work" else "calendar"
                rows = sorted((r for r in ctx.matching({kind}) if not r.get("done")), key=lambda r:r["at"])
                return result("\n".join(describe(r) for r in rows[:8]) or "没有匹配的待办或日程。")
            return result(answer(ctx, terms))
        except Clarify as exc:
            return result(str(exc))

    async def mobile(self, request, desk):
        action = await asyncio.to_thread(self.handle, request["prompt"], request["op"], request.get("terms", []))
        if action["action"] == "export":
            # Handset confirms a short preview. The actual snapshot remains on the computer.
            pending = await desk.execute(dict(action="draft", body=action["body"]))
            if pending["action"] == "draft":
                pending["body"] = "导出已导入的聊天记录到电脑加密草稿\n" + action["preview"][:600]
                pending["private"] = True
            return pending
        action["text"] = action["text"][:780]
        return action
