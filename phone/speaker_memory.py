"""Local, paired speaker examples and source links. Does not train model weights."""
import asyncio
import base64
import datetime as dt
import json
import os
from pathlib import Path
import re
import secrets
import threading
import time
import unicodedata

from pc_archive import protect, unprotect

_LOCK = threading.RLock()
UID = re.compile("[0-9a-f]{16}")
PERSON = re.compile("person_[0-9a-f]{16}_[A-Z]{1,2}")


def _write(file, obj):
    raw = json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode()
    file.parent.mkdir(parents=True, exist_ok=True)
    stage = file.with_suffix("." + secrets.token_hex(8) + ".tmp")
    try:
        with stage.open("xb") as stream:
            stream.write(protect(raw))
            stream.flush()
            os.fsync(stream.fileno())
        if unprotect(stage.read_bytes()) != raw:
            raise IOError("Speaker library verification failed")
        os.replace(stage, file)
    finally:
        stage.unlink(missing_ok=True)


def _read(file, owner):
    data = json.loads(unprotect(file.read_bytes()))
    if data["owner"] != owner or data["version"] != 1:
        raise ValueError("Wrong speaker library")
    return data


def _file(owner):
    return Path(os.environ["SECRETARY_VOICE_PROFILES"]) / (owner + ".learn")


def _open(owner):
    file = _file(owner)
    return _read(file, owner) if file.exists() else dict(
        owner=owner, version=1, revision=0, names={}, samples={}, next=0)


def _commit(book):
    book["revision"] = max(time.time_ns()//1000, book["revision"]+1)
    _write(_file(book["owner"]), book)


def _view(book):
    return dict(scope=book["owner"], revision=book["revision"], names=book["names"],
                stars={s["uid"]: pid for pid, rows in book["samples"].items() for s in rows})


def clear(owner, all_people):
    with _LOCK:
        book = _open(owner)
        if all_people:
            book["samples"].clear()
            book["names"].clear()
        else:
            book["samples"].pop("self", None)
        _commit(book)
        return _view(book)


def title(book, pid):
    if pid == "self":
        return "我"
    return book["names"][pid] or "发言者" + pid.split("_")[-1]


def _entry(uid, sample):
    return dict(uid=uid, data=base64.b64encode(sample.vector.astype("<f4").tobytes()).decode())


def _scores(book, engine, sample):
    scores = {}
    for pid, rows in book["samples"].items():
        if not rows:
            continue
        sims = []
        for item in rows:
            vector = engine.unit(engine.np.frombuffer(base64.b64decode(item["data"]), dtype="<f4"))
            sims.append(float(sample.vector @ vector))
        scores[pid] = sorted(sims, reverse=True)
    return scores


def _winner(scores, sample):
    candidates = []
    for pid, sims in scores.items():
        if pid == "self":
            # Strong agreement with two saved examples can help recover short
            # phrases. This is only attribution: sample admission stays stricter.
            supported = len(sims) >= 2 and (
                (sample.seconds >= 1.2 and sample.score >= .59 and sims[0] >= .64 and sims[1] >= .59)
                or (sample.seconds >= .55 and sample.score >= .72 and sims[1] >= .70))
            if supported or (sample.score >= .45 and sims[0] >= .78 and sample.seconds >= 1.2):
                candidates.append((sims[0] if not supported else .5*(sims[0]+sims[1]), pid))
        elif (len(sims) >= 2 and sample.score < .59 and sample.seconds >= 1.2 and
              sims[0] >= .75 and sims[1] >= .64 and sims[0] >= sample.score + .19):
            candidates.append((.5*(sims[0]+sims[1]), pid))
    if candidates:
        score, pid = max(candidates)
        if all(other == pid or score - sims[0] >= .09 for other, sims in scores.items()):
            return pid
    return ""


def _link_file(owner, date):
    return _file(owner).parent / (owner + ".links") / (date + ".d80")


def _link(owner, refs):
    for date in {v["said"][:10] for v in refs}:
        path = _link_file(owner, date)
        doc = _read(path, owner) if path.exists() else dict(owner=owner, version=1, refs={})
        for ref in refs:
            if ref["said"][:10] == date:
                doc["refs"][ref["uid"]] = ref
        _write(path, doc)


def excluded(owner, date):
    """Only confirmed self links and unassigned clips may support owner facts."""
    if not os.getenv("SECRETARY_VOICE_PROFILES"):
        return set()
    with _LOCK:
        path = _link_file(owner, date.isoformat())
        if not path.exists():
            return set()
        doc = _read(path, owner)
        return set(doc.get("excluded", [])) | {
            uid for uid, ref in doc["refs"].items() if ref["pid"] != "self"
        }


class Learning:
    """One authenticated listening stream. Only independently strong segments seed profiles."""
    def __init__(self, owner, engine):
        self.owner, self.engine = owner, engine
        self.session = secrets.token_hex(8)
        self.seen = {}
        self.revision = None

    def review(self, turns, number, stamp, uid, raw, label, updates):
        from diary_index import digest, SECRET
        with _LOCK:
            book = _open(self.owner)
            names, samples = book["names"], book["samples"]
            # Forget local candidates as soon as they leave the rolling window.
            active = {t.number: t for t in turns.recent}
            self.seen = {i: v for i, v in self.seen.items() if i in active}
            if number not in active or not UID.fullmatch(uid) or SECRET.search(raw):
                return label, updates, None
            self.seen[number] = dict(uid=uid, said=stamp.isoformat(timespec="seconds"),
                                     hash=digest(raw), session=self.session)
            sample = active[number].sample
            scores = _scores(book, self.engine, sample)
            best = _winner(scores, sample)
            pid = "self" if label == "self" else best
            if pid == "self" and label == "different":
                pid = ""
            if pid != "self" and sample.score >= .60:
                pid = ""
            changed = False
            # The short-term classifier does not know persistent IDs. Never
            # replace one with a fresh session letter or replay a correction.
            changes = {u["clip_id"]: u["speaker"] for u in updates
                       if not self.seen.get(u["clip_id"], {}).get("pid")}
            clear_voice = sample.seconds >= 2.4 and sample.db >= -36
            if not pid and label.startswith("guest_") and clear_voice and sample.score < .52:
                # Require two separate, substantial clips and a margin to the
                # owner and every known guest. A contextual label alone is never enough.
                for i, turn in active.items():
                    prev = turn.sample
                    if (i == number or i not in self.seen or self.seen[i].get("pid") or
                            turn.label != label or prev.seconds < 2.4 or prev.db < -36 or
                            prev.score >= .52):
                        continue
                    similarity = float(prev.vector @ sample.vector)
                    if not .78 <= similarity < .9999 or similarity-max(prev.score,sample.score) < .25:
                        continue
                    old_scores = _scores(book, self.engine, prev)
                    # If one of the two founding samples was withdrawn, the
                    # remaining sample is insufficient on its own. Require a new
                    # independent pair before that person can be matched again.
                    partial = [key for key, sims in scores.items() if key != "self" and
                               len(sims) == 1 and min(sims[0],old_scores[key][0]) >= .78]
                    if len(partial) == 1 and not any(v[0] >= .60 for group in (scores,old_scores)
                                                     for k,v in group.items() if k != partial[0]):
                        pid = partial[0]
                        samples[pid].extend([_entry(self.seen[i]["uid"],prev), _entry(uid,sample)])
                        changes[i] = pid
                        changed = True
                        break
                    if any(v[0] >= .60 for group in (scores,old_scores) for v in group.values()):
                        continue
                    n = book["next"]
                    if n >= 52:
                        break
                    code = ("A" if n >= 26 else "") + chr(65+n%26)
                    pid = "person_" + secrets.token_hex(8) + "_" + code
                    names[pid] = ""
                    book["next"] += 1
                    samples[pid] = [_entry(self.seen[i]["uid"], prev), _entry(uid, sample)]
                    changes[i] = pid
                    changed = True
                    break
            if pid and clear_voice and not changed:
                others = max((s[0] for key, s in scores.items() if key != pid), default=0)
                own = scores.get(pid, [])
                strong = (sample.score >= .78 and sample.score - others >= .17 if pid == "self"
                          else len(own) >= 2 and own[1] >= .78 and own[1]-max(others,sample.score) >= .18)
                if strong and (not own or own[0] < .96):
                    rows = samples.setdefault(pid, [])
                    # Bound storage but keep adapting. Preserve the two guest
                    # anchors and require agreement with both for later training.
                    if pid == "self" or all(float(sample.vector @ self.engine.unit(
                            self.engine.np.frombuffer(base64.b64decode(r["data"]),dtype="<f4"))) >= .70
                            for r in rows[:2]):
                        if len(rows) >= (12 if pid == "self" else 8):
                            rows.pop(0 if pid == "self" else 2)
                        rows.append(_entry(uid, sample))
                        changed = True
            if changed:
                _commit(book)
            # Only propagate a stable ID across locally compatible turns.
            if pid and pid != "self" and label.startswith("guest_"):
                for i, turn in active.items():
                    if (i != number and i in self.seen and not self.seen[i].get("pid") and
                            turn.label == label and float(turn.sample.vector @ sample.vector) >= .74):
                        changes[i] = pid
            refs = []
            for i, key in [(number, pid), *changes.items()]:
                if i in self.seen and (key == "self" or key in names):
                    self.seen[i]["pid"] = key
                    refs.append(self.seen[i])
            if refs:
                try:
                    _link(self.owner, refs)
                except Exception:
                    # Stars report the verified library write independently of
                    # the optional diary index. Still report indexing failure.
                    import logging
                    logging.warning("Speaker link index unavailable")
            view = _view(book) if self.revision != book["revision"] else None
            self.revision = book["revision"]
            return pid or label, [dict(clip_id=i, speaker=k) for i,k in changes.items()], view

def change(owner, request):
    """Called only for a signed paired connection. No vectors are sent to the phone."""
    with _LOCK:
        book = _open(owner)
        op = request.get("op")
        if op == "view":
            return _view(book)
        if request.get("scope") != owner:
            raise ValueError("Wrong pairing")
        pid = request.get("id", "")
        if op == "rename":
            name = request["name"].strip()
            if (pid not in book["names"] or not 0 <= len(name) <= 16 or
                    any(unicodedata.category(c).startswith("C") for c in name) or
                    name in ("我", "未确定", "其他人") or name.startswith("发言者") or
                    name and any(k != pid and v.casefold() == name.casefold()
                                 for k, v in book["names"].items())):
                raise ValueError("Invalid or duplicate name")
            book["names"][pid] = name
        elif op in ("withdraw", "incorrect"):
            uid = request["uid"]
            if not UID.fullmatch(uid) or not (pid == "self" or pid in book["names"]):
                raise ValueError("Unknown sample")
            rows = book["samples"].get(pid, [])
            book["samples"][pid] = [s for s in rows if s["uid"] != uid]
            if op == "incorrect":
                # A correction is not sufficient evidence to train a different voice.
                date = dt.date.fromisoformat(request["date"]).isoformat()
                for delta in (0, -1, 1):
                    day = dt.date.fromisoformat(date)+dt.timedelta(days=delta)
                    file = _link_file(owner, day.isoformat())
                    if file.is_file():
                        obj = _read(file, owner)
                        if obj["refs"].get(uid, {}).get("pid") == pid:
                            del obj["refs"][uid]
                            # Losing a wrong label must not turn a guest into the owner.
                            obj.setdefault("excluded", []).append(uid)
                            _write(file, obj)
                            break
        else:
            raise ValueError("Unknown speaker operation")
        _commit(book)
        return _view(book)


async def request(lab, reader, writer):
    from research import owner_id
    try:
        owner, generation = owner_id(lab.phone), lab.phone.generation
        writer.write(b"READY\n")
        await writer.drain()
        line = await asyncio.wait_for(reader.readline(), 8)
        if not line.endswith(b"\n") or len(line)>1024 or generation != lab.phone.generation or owner != owner_id(lab.phone):
            return
        view = await asyncio.to_thread(change, owner, json.loads(line))
        if generation == lab.phone.generation and owner == owner_id(lab.phone):
            writer.write(json.dumps(view).encode("ascii")+b"\n")
    except Exception:
        writer.write(b"ERROR\n")
    await writer.drain()


def recall(lab, prompt):
    try:
        return _recall(lab, prompt)
    except Exception:
        from web_answer import result
        return result("暂时无法核对发言人的记录，稍后再试。")


def _recall(lab, prompt):
    """Resolve names at read time. Re-open original rows and verify before quoting."""
    from research import owner_id
    from diary_index import DiaryIndex, key
    from web_answer import result
    if not os.getenv("SECRETARY_VOICE_PROFILES") or not getattr(lab,"day",None) or not lab.phone:
        return None
    query = key(prompt)
    if not re.search(r"(?:聊|说|谈|提)(?:过|了|到|过的|的是|的|些|了些|过些|起|过了)*(?:什么|哪些|啥|的内容|的事|的事情)|聊天记录|谈话内容",query):
        return None
    owner = owner_id(lab.phone)
    with _LOCK:
        book = _open(owner)
        matches = []
        for pid, name in book["names"].items():
            for alias in {key(name),key("发言者"+pid.split("_")[-1])}:
                if alias and re.search(re.escape(alias)+r"(?:[和跟与都曾又还之一起最近刚才上次前天昨今聊说谈提的]|$)",query):
                    matches.append((len(alias),pid))
        if not matches:
            return None
        if len({pid for _,pid in matches}) > 1:
            return result("提到了多位发言人，请先选一位查看。")
        pid = max(matches)[1]
        person = title(book,pid)
        directory = _link_file(owner,"").parent
        candidates = []
        for path in sorted(directory.glob("????-??-??.d80"),reverse=True):
            links = _read(path, owner)["refs"].values()
            guests = [r for r in links if r["pid"] == pid]
            if not guests:
                continue
            for row in sorted(links, key=lambda r:r["said"], reverse=True):
                if row["pid"] == pid or (row["pid"]=="self" and any(
                        r["session"]==row["session"] and abs((dt.datetime.fromisoformat(row["said"])-
                        dt.datetime.fromisoformat(r["said"])).total_seconds())<=90 for r in guests)):
                    candidates.append(row)
            if len(candidates)>=30:
                break
    with lab.day.lock:
        index = DiaryIndex(lab.day, owner)
        index.path = lab.day.path(dt.date.today()).parent / "annotations.d80"
        if index.path.parent.name != owner:
            return None
        found = []
        for row in candidates:
            raw = index._source(row)
            if raw:
                found.append((row,raw))
            if len(found)>=4 and any(r["pid"]==pid for r,_ in found):
                break
        anchor = next((item for item in found if item[0]["pid"]==pid),None)
        if not anchor:
            return result("没有找到能核对的相关原话。")
        start = dt.datetime.fromisoformat(anchor[0]["said"])
        selected = [item for item in found if item[0]["session"]==anchor[0]["session"] and
                    abs((dt.datetime.fromisoformat(item[0]["said"])-start).total_seconds())<=90]
        selected = selected[max(0,selected.index(anchor)-1):][:3]
        lines, refs = [], []
        for row,raw in reversed(selected):
            stamp = dt.datetime.fromisoformat(row["said"])
            who = "我" if row["pid"]=="self" else person
            lines.append(who+"说「"+raw[:90]+("…" if len(raw)>90 else "")+"」")
            refs.append(f"[voice/voice-{stamp:%Y%m%d}-{row['uid']} · {stamp:%Y-%m-%d %H:%M:%S}]")
        return result(f"{start:%m月%d日 %H:%M} 附近，"+"，".join(lines)+"。", "\n".join(refs))
