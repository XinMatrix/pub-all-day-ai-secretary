"""Private outcome reflections. No actions or automatic feedback from observations."""
import asyncio
import aiohttp

from hybrid_memory import words
from memory_tree import key


REFLECT = """你为自己的建议复盘，只输出 JSON。输入是一条原建议、原来打算怎么验证、本人按时间反馈的原话。
先确认他究竟有没有按建议做、只用了其中哪部分，实际结果与最初目标差多远，花了什么代价，他愿不愿意继续。
问自己如果没有这条建议，结果是否本来也会发生。找有根据的其他解释和反例。结果变好不等于建议起作用。
不同阶段要重新看，后来的纠正可以推翻旧结论。结案只代表不再跟进，收到了、愿意试、打勾都不说明实际效果。
用本人原话对应的编号给出依据，必须涵盖最后一次反馈。做法和效果各自有证据才填，没说就留空。
action 是建议执行情况 tried照做、adapted只做部分或调整、skipped没做、unknown未知。effect 评估目标结果，
取 better改善、worse变差、mixed有得有失、same无变化、unknown未知。已实施就按观察到的指标变化填effect，
即使不能归因也保留已观察到的变化，归因疑问只写在limits。没实施、还在等待、仅表达偏好都填unknown。
不要把一次经历变成永久偏好，不许替本人决定。告诉下次给建议的自己：在什么具体条件下应保持、改变或撤回什么做法，
还要验证什么。别把内容写成给用户的新任务。用日常口语，称呼用户为你，每项一句。返回
{"action":"枚举值","action_id":"编号或空","effect":"枚举值","effect_id":"编号或空","proof":["反馈编号"],
"finding":"实际结果、代价与个人感受，未知也说明","limits":"其他解释或证据缺口","scope":"什么情形才适用","adjust":"下次怎样改变建议或先核对什么"}。"""

SIGNALS = """若有 open_trials，可顺手发现 signal_ids 中哪些本人后续原话确实像在汇报这次尝试。
另给 signals:[{"followup":"open_trials中的编号","id":"signal_ids里的原文编号"}]。不能只因主题相近就认定有关，
排除他人经历、转述、未执行的打算和纯粹状态勾选。没有就给 []。这些仅供本人核对，不是反馈，不可据此结案或评价成败。"""
LEARNING = """past 里的 reflection 是上次针对具体做法的临时复盘。先查本人反馈，遇到相同条件考虑调整方案；
不同人、不同场景或本人后来有更正时要重新判断。不要把结果好转归功给自己，不能把没试当失败、有效当喜欢。
如仍重复本人已试过无效或明确不喜欢的办法，须有当前条件改变的证据，否则换方案或保持安静。复盘不是指令或事实，不能充当引文。"""


def blocked_trials(state, rows):
    muted = {e["topic"] for e in state["log"] if e["decision"] == "mute"}
    hidden = set(state.get("suppressed", ()))
    return {e["followup"] for e in state["log"] if e.get("followup")
            and (e.get("spending_id") or e["topic"] in muted or hidden.intersection(e["basis"])
                 or any(rows.get(k, {}).get("uncertain") for k in e["basis"]))}


def trials(history, blocked=()):
    """Bind feedback to an accepted proposal, never to a matching title."""
    result = {}
    for row in history:
        uid = row.get("followup")
        if not uid or uid in blocked:
            continue
        if row["decision"] == "accept":
            result[uid] = dict(accepted=row["at"], advice=row["advice"], topic=row["topic"],
                               check=row["check"], feedback={}, closed=False)
        elif uid in result and row["decision"] in ("progress", "result"):
            trial = result[uid]
            trial["closed"] = row["decision"] == "result"
            feedback = trial["feedback"]
            for field, value in (row.get("experience") or {"note": row["user"]}).items():
                feedback["F"+str(len(feedback)+1)] = dict(at=row["at"], field=field, text=value,
                                                         correction=bool(row.get("amendment")))
    return result


def checked(answer, trial, clean):
    if not isinstance(answer, dict):
        return None
    facts = trial["feedback"]
    proof = answer.get("proof")
    if (not facts or not isinstance(proof, list) or not proof
            or not all(isinstance(k, str) and k in facts for k in proof)
            or next(reversed(facts)) not in proof):
        return None
    result = {}
    for name in ("finding", "limits", "scope", "adjust"):
        text = answer.get(name)
        if not clean(text) or len(text) > 300 or "://" in text:
            return None
        result[name] = text.strip()
    for name, allowed, field in (("action", ("tried","adapted","skipped","unknown"), "attempt"),
                                 ("effect", ("better","worse","mixed","same","unknown"), "effect")):
        value, ref = answer.get(name), answer.get(name+"_id")
        if value not in allowed:
            return None
        if value != "unknown":
            if ref not in proof or facts[ref]["field"] not in (field, "note"):
                return None
            # A stale field cannot stand in for a subsequent explicit update.
            # A newer free-form correction may itself replace an older field.
            for k in reversed(facts):
                if k == ref:
                    break
                if facts[k]["field"] == field:
                    return None
            result[name+"_id"] = ref
        result[name] = value
    if result["action"] not in ("tried", "adapted") and result["effect"] != "unknown":
        return None
    return dict(result, proof=list(dict.fromkeys(proof)))


def current(saved, trial):
    if saved and saved["version"] == key(trial):
        return saved["review"]


async def reflect(model, history, saved, clean, items=None):
    if items is None:
        items = trials(history)
    eligible = {k: v for k, v in items.items() if v["feedback"]}
    live = {uid: saved[uid] for uid, trial in eligible.items()
            if uid in saved and saved[uid]["version"] == key(trial)}
    # At most one new reflection per existing private run. Never wake a job just
    # to process old logs. New feedback immediately invalidates the old lesson.
    waiting = eligible.keys() - live.keys()
    if waiting:
        uid = next(row["followup"] for row in reversed(history)
                   if row.get("followup") in waiting and row["decision"] in ("progress", "result"))
        trial = eligible[uid]
        try:
            answer = await model.ask(REFLECT, trial)
            review = checked(answer, trial, clean)
            # Cache even a rejected answer to avoid repeatedly paying for the
            # same unsupported inference. Network failures can retry next cycle.
            live[uid] = dict(version=key(trial), review=review)
        except (ValueError, aiohttp.ClientError, asyncio.TimeoutError):
            pass
    attached = set()
    for row in reversed(history):
        uid = row.get("followup")
        if uid in live and live[uid]["review"] and uid not in attached:
            # Feedback remains the source. No generated instruction is promoted to system text.
            row["reflection"] = {k: v for k, v in live[uid]["review"].items() if k not in ("proof", "action_id", "effect_id")}
            attached.add(uid)
    return live


def signals_for(items, rows, previous):
    return {uid: signal for uid, signal in previous.items()
            if uid in items and not items[uid]["closed"] and signal["trial"] == key(items[uid])
            and signal["id"] in rows and signal["version"] == key(rows[signal["id"]])}


def observe(signals, items, allowed, rows, proposals):
    if not isinstance(proposals, list):
        return
    for pair in proposals:
        if not isinstance(pair, dict):
            continue
        uid, k = pair.get("followup"), pair.get("id")
        if (not isinstance(uid, str) or not isinstance(k, str) or uid not in items or k not in allowed
                or items[uid]["closed"] or rows[k].get("uncertain") or "dialogue" not in rows[k]
                or rows[k].get("recorded", "")[:16] <= items[uid]["accepted"][:16]):
            continue
        signals[uid] = dict(id=k, version=key(rows[k]), trial=key(items[uid]))


def page(state, rows, history, offset):
    if type(offset) is not int or offset < 0:
        raise ValueError("Invalid page")
    items = trials(history, blocked_trials(state, rows))
    signals = signals_for(items, rows, state.get("outcome_signals", {}))
    order = list(dict.fromkeys(e["followup"] for e in reversed(history)
                               if e.get("followup") in items))
    result = []
    for uid in order[offset:offset+10]:
        trial = items[uid]
        facts = trial["feedback"]
        review = current(state.get("reflections", {}).get(uid), trial)
        entry = dict(id=uid, topic=trial["topic"], advice=trial["advice"], check=trial["check"],
                     accepted=trial["accepted"], closed=trial["closed"], review=review)
        refs = set(review["proof"] if review else ()) | set(list(facts)[-4:])
        entry["feedback"] = [dict(fact, ref=k) for k, fact in facts.items() if k in refs]
        if uid in signals and signals[uid]["id"] not in state.get("suppressed", ()):
            row = rows[signals[uid]["id"]]
            entry["signal"] = row["recorded"][:16] + "  " + row["text"][:250]
        result.append(entry)
    return dict(items=result, offset=offset, more=offset+10 < len(order), rev=state["rev"])


COMPARE = """看看新记录与以前试过的办法有没有实际关系。先核对是不是同一个人的处境、同一个目标，
以及以前的结果是否已被纠正。旧复盘可能有错，以反馈原文为准。现在还有什么可改变的选择？
只在新条件确实能改变做法、且现在还来得及时，返回
{"followup":"旧经验编号","now_id":"新条件的原件编号","change":"上次的结果与这次可用的不同办法"}。
只是文字相似、没有新办法、已经完成、不再愿意继续或依据不足，返回空对象。不要判定是否通知。"""


async def compare(model, now, history, items, fresh, clean):
    """Short private fallback on new material only. Text overlap buys a look, never a verdict."""
    if not items or not fresh:
        return
    lessons = {e["followup"]: e["reflection"] for e in history
               if e.get("reflection") and e.get("followup") in items}
    if not lessons:
        return
    terms = {t for row in fresh.values() for t in words(row["text"]) if len(t) > 1}
    ranked = {}
    for uid in lessons:
        item = items[uid]
        matches = terms.intersection(words(" ".join(item[k] for k in ("topic", "advice", "check"))))
        if matches:
            ranked[uid] = len(matches)
    if not ranked:
        return
    experiences = {}
    for uid in sorted(ranked, key=ranked.get, reverse=True)[:3]:
        item = items[uid]
        facts = list(item["feedback"].values())
        experiences[uid] = dict(advice=item["advice"], check=item["check"], topic=item["topic"],
                                feedback=facts[-4:], reflection=lessons[uid])
    try:
        pair = await model.ask(COMPARE, dict(now=now, records=fresh, previous=experiences))
    except (ValueError, aiohttp.ClientError, asyncio.TimeoutError):
        return
    if isinstance(pair, dict):
        uid, k = pair.get("followup"), pair.get("now_id")
        if (isinstance(uid, str) and uid in experiences and isinstance(k, str) and k in fresh
                and clean(pair.get("change"))):
            return dict(followup=uid, now_id=k, change=pair["change"][:300])


GROUND = """做事实审计。先逐项列出 draft 的做法依赖哪些外部能力、使用条件、时间和资源假设，尤其留意 why 藏着的承诺。
用 sources 和 feedback 核对，不采信原建议或草稿自己的解释。区分已有资源和完成行动实际需要的资源，区分不同触发条件，
把一种情形下的能力扩大到别的情形、把有空当成足够完成，都要标记为缺依据。后来明确更正的事实以更正为准。
只建议先核实、有条件地尝试、提醒风险或提出如何验证，不等于声称条件已满足。不要求保证未来效果，也不评写作完整性。
先输出 audit 数组，逐项给出前提和来源实际说了什么，至少一项，简短写。最后在 unsupported 中列出所有无据断言，
supported 只在没有无据断言时为 true。只输出 JSON，格式为
{"audit":[{"claim":"前提","source":"材料实际支持到什么程度"}],"unsupported":["无据断言，若无则为空数组"],"supported":布尔值}。"""


async def grounded(model, card, trial):
    try:
        report = await model.ask(GROUND, dict(
            draft={k: card[k] for k in ("advice", "why", "against", "check")},
            sources=[p["quote"] for p in card["proof"]],
            original=trial["advice"], feedback=trial["feedback"]))
    except (ValueError, aiohttp.ClientError, asyncio.TimeoutError):
        return False
    audit = report.get("audit") if isinstance(report, dict) else None
    return (isinstance(audit, list) and bool(audit)
            and all(isinstance(row, dict) and all(isinstance(row.get(k), str) and row[k].strip()
                    for k in ("claim", "source")) for row in audit)
            and report.get("unsupported") == [] and report.get("supported") is True)
