"""Owner-scoped encrypted annotations. Original speech remains authoritative."""
import datetime as dt
import hashlib
import json
import os
import re
import secrets
import unicodedata

from diary_semantics import PERIODS, changes
from pc_archive import protect, unprotect
from web_answer import SECRET


def key(text):
    return "".join(c for c in unicodedata.normalize("NFKC", text).casefold() if c.isalnum())


def role_key(text):
    """A first-person possessive belongs to the owner, not the role name."""
    role = key(text)
    for prefix in ("我自己的", "本人的", "我的"):
        if role.startswith(prefix) and len(role) > len(prefix):
            return role[len(prefix):]
    return role


def digest(text):
    return hashlib.sha256(text.encode("utf8")).hexdigest()


def attribute(value):
    label = key(value)
    basic = re.sub(r"^(?:最)?(?:喜欢|喜爱|偏好|爱好)的?", "", label)
    return re.sub(r"(?:偏好|喜好)$", "", basic) or label


def fact_slot(f):
    label = key(f["field"])
    if f["kind"] == "place":
        label = ""
    elif f["kind"] == "preference":
        label = attribute(label)
    return key(f["subject"]), f["kind"], label


def qualified(subject, name):
    """An explicitly spoken modifier can distinguish two identical names."""
    return len(name) >= 2 and key(subject).endswith("的"+name)


def matches_topic(anchor, title):
    """Never fuzzy-match similar names for a state change."""
    a, b = key(anchor), key(title)
    if not a:
        return False
    return a == b or len(a) >= 2 and a in b


def linked_terms(item, record):
    """Require two independent grounded terms, not just a shared surname or verb."""
    terms = [key(t) for t in item.get("keys", ())]
    if any(t not in key(record["what"]) for t in terms):
        return False
    return any(len(a) >= 2 and len(b) >= 2 and a not in b and b not in a
               for a in terms for b in terms)


def citation(entry):
    return f"[voice/{entry['uid']} · {entry['said']}]"


def describe(event):
    return " ".join(filter(None, (event["day"], event["time"], event["what"])))


def overlaps(event, start, end):
    if event["day"]:
        date = dt.date.fromisoformat(event["day"])
    else:
        date = dt.datetime.fromisoformat(event["said"]).date()
    moment = dt.datetime.combine(date, dt.time())
    clock = event["time"]
    if clock in PERIODS:
        a, b = PERIODS[clock]
        return moment + dt.timedelta(hours=a) < end and moment + dt.timedelta(hours=b) > start
    return start <= dt.datetime.combine(date, dt.time.fromisoformat(clock)) < end


def revised_clock(old, change):
    new = change["time"]
    if not new:
        return old
    if new in PERIODS or change.get("period_word") or new in change["when"]:
        return new
    if any(p and p in change["when"] for p in PERIODS):
        return new
    # An unqualified spoken 12-hour time carries the existing half-day.
    hour = int(new[:2])
    prior_hour = PERIODS[old][0] if old in PERIODS else int(old[:2])
    if prior_hour >= 12 and 0 < hour < 12:
        return f"{hour + 12:02d}" + new[2:]
    return new


class DiaryIndex:
    """Create a fresh reader for each operation under DayBook.lock."""
    def __init__(self, day, owner):
        self.day = day
        self.owner = owner
        self.cache = {}
        self.excluded = {}

    def _load(self):
        self.cache.clear()
        self.excluded.clear()
        folder = self.day.path(dt.date.today()).parent
        if folder.name != self.owner:
            raise PermissionError("Pairing changed")
        self.path = folder / "annotations.d80"
        if not self.path.exists():
            self.rows = []
            return
        data = json.loads(unprotect(self.path.read_bytes()))
        if data["owner"] != self.owner or data["version"] != 1:
            raise PermissionError("Wrong diary")
        self.rows = data["rows"]

    def _save(self):
        if self.day.path(dt.date.today()).parent != self.path.parent:
            raise PermissionError("Pairing changed")
        content = json.dumps(dict(version=1, owner=self.owner, rows=self.rows),
                             ensure_ascii=False, separators=(",", ":")).encode()
        stage = self.path.with_suffix("." + secrets.token_hex(8) + ".tmp")
        try:
            with stage.open("xb") as stream:
                stream.write(protect(content))
                stream.flush()
                os.fsync(stream.fileno())
            if unprotect(stage.read_bytes()) != content:
                raise OSError("Index readback failed")
            os.replace(stage, self.path)
        finally:
            stage.unlink(missing_ok=True)

    def _source(self, ref):
        at = dt.datetime.fromisoformat(ref["said"])
        date = at.date()
        if date not in self.cache:
            path = self.day.path(date)
            if path.parent != self.path.parent:
                raise PermissionError("Pairing changed")
            rows, start = self.day.directory(path)
            self.cache[date] = path, start, {r.uid: r for r in rows}
        path, start, by_id = self.cache[date]
        if "fact" in ref:
            import speaker_memory
            if date not in self.excluded:
                self.excluded[date] = speaker_memory.excluded(self.owner, date)
            if ref["uid"] in self.excluded[date]:
                return None
        row = by_id.get(ref["uid"])
        if not row or not row.useful or ("fact" in ref and not row.memorable) or row.stamp != at.strftime("%H:%M:%S"):
            return None
        raw = self.day.original(path, start, row)
        if digest(raw) != ref["hash"] or SECRET.search(raw):
            return None
        return row.evidence(raw) or None

    def _heads(self):
        # Choose the latest revision before checking sources. Missing evidence
        # must not revive an earlier, subsequently cancelled plan.
        heads = {}
        for r in self.rows:
            if "series" in r:
                heads[r["series"]] = r
        return heads

    def _valid_series(self, series):
        return all(self._source(r) is not None for r in self.rows if r.get("series") == series)

    def append(self, stamp, uid, raw, *, plans=None, fact=None, ambient=False):
        with self.day.lock:
            self._load()
            ref = dict(said=stamp.isoformat(timespec="seconds"), uid=uid, hash=digest(raw), ambient=ambient)
            if self._source(ref) is None:
                raise ValueError("Invalid source")
            if any(r["uid"] == uid for r in self.rows):
                return "已记录过这段话。"
            if fact is not None:
                if (ambient or not key(fact["subject"]) or not key(fact["value"])
                        or fact["subject"] not in raw or fact["value"] not in raw
                        or any(SECRET.search(s) for s in fact.values())):
                    raise ValueError("Ungrounded fact")
                self.rows.append(dict(ref, fact=fact))
                self._save()
                return "已标注原话。"
            notes = []
            for i, item in enumerate(changes(plans, raw, stamp)):
                op = item["op"]
                what, date, clock = item["what"], item["day"], item["time"]
                heads = [r for r in self._heads().values() if r["op"] != "cancel"]
                if op in ("move", "cancel"):
                    anchor = key(what)
                    candidates = []
                    for r in heads:
                        if ambient and not r["ambient"]:
                            continue
                        if r["uid"] == uid or r["said"] > ref["said"]:
                            continue
                        if item.get("from_day") and item["from_day"] != r["day"]:
                            continue
                        if anchor:
                            if not matches_topic(anchor, r["what"]) and not linked_terms(item, r):
                                continue
                        elif ambient or stamp - dt.datetime.fromisoformat(r["said"]) > dt.timedelta(minutes=5):
                            continue
                        candidates.append(r)
                    if len(candidates) != 1:
                        return "没能唯一确定要改的安排。请把原日期和具体事项一起说一下，这次没有改动。"
                    old = candidates[0]
                    if not self._valid_series(old["series"]):
                        return "原记录暂时无法核对，这次没有改动。"
                    revision = dict(old, **ref)
                    revision.update(op=op, day=date or old["day"], time=revised_clock(old["time"], item))
                else:
                    if not key(what):
                        raise ValueError("Missing subject")
                    if any((key(r["what"]), r["day"], r["time"], r["kind"]) ==
                           (key(what), date, clock, op) for r in heads):
                        notes.append("相同安排已存在")
                        continue
                    revision = dict(ref, op=op, kind=op, series=uid + "-" + str(i),
                                    what=what, day=date, time=clock, keys=item.get("keys", []))
                self.rows.append(revision)
                verb = {"add":"记下安排", "tentative":"记为待定", "promise":"记下承诺",
                        "move":"改为", "cancel":"已取消日记中的安排"}[op]
                notes.append(verb + " " + describe(revision))
            self._save()
            return "；".join(notes) + "。没有设置或更改提醒。"

    def plans(self, start, end, *, promises=False, focus=""):
        with self.day.lock:
            self._load()
            rows = []
            for r in self._heads().values():
                if r["op"] == "cancel" or (promises and r["kind"] != "promise"):
                    continue
                if not promises and not r["day"]:
                    continue
                if focus and not matches_topic(focus, r["what"]):
                    continue
                if overlaps(r, start, end) and self._valid_series(r["series"]):
                    rows.append(r)
            return rows, {r["uid"] for r in self.rows if "series" in r}

    def history(self, query):
        with self.day.lock:
            self._load()
            hits = [r for r in self._heads().values() if matches_topic(query, r["what"])
                    and self._valid_series(r["series"])]
            if len(hits) != 1:
                return ("有几条同名安排，请补充具体事项。", "") if hits else None
            refs = [r for r in self.rows if r.get("series") == hits[0]["series"]][-3:]
            lines = [r["said"] + " 说过「" + self._source(r)[:96] + "」" for r in refs]
            return "；".join(lines), "\n".join(map(citation, refs))

    def current_facts(self):
        latest = {}
        for r in self.rows:
            if "fact" in r:
                latest[fact_slot(r["fact"])] = r
        return [r for r in latest.values() if self._source(r) is not None]

    def needs_identity(self, fact, correction=False):
        if fact["kind"] not in ("person", "preference"):
            return False
        with self.day.lock:
            self._load()
            name = key(fact["subject"])
            for r in self.current_facts():
                f = r["fact"]
                if f["kind"] not in ("person","preference"):
                    continue
                if qualified(f["subject"], name):
                    return True
                if (not correction and f["kind"] == fact["kind"] == "person"
                        and key(f["subject"]) == name and role_key(f["value"]) != role_key(fact["value"])):
                    return True
            return False

    def mentions(self, text):
        """Local gate only. No match, name or source text is added to prompts."""
        with self.day.lock:
            self._load()
            question = key(text)
            seen = set()
            for r in reversed(self.rows):
                f = r.get("fact")
                if not f:
                    continue
                ident = fact_slot(f)
                if ident in seen:
                    continue
                seen.add(ident)
                terms = [ident[0]]
                if f["kind"] == "person":
                    terms.append(role_key(f["value"]))
                if any(len(t) >= 2 and t in question for t in terms) and self._source(r) is not None:
                    return True
            return False

    def facts(self, subject, field="", relations=None, *, items=False, encoder=None):
        with self.day.lock:
            self._load()
            rows = self.current_facts()
            name = key(subject)
            if not name:
                return None
            people = relations.resolve(subject) if relations else []
            # A compact model query may combine a known alias and an attribute.
            # Split only at a grounded name boundary, never at a guessed surname.
            labels = {key(r["fact"]["subject"]) for r in rows}
            labels.update(role_key(r["fact"]["value"]) for r in rows if r["fact"]["kind"] == "person")
            labels.update(key(a) for p in people for a in (p.name, *p.aliases))
            labels.discard("")
            if not items and name not in labels:
                name = role_key(name)
                parts = [role_key(t) for t in subject.split() if key(t)]
                named = [t for t in parts if t in labels]
                if len(named) == 1 and len(parts) > 1:
                    name = named[0]
                    field = field or "".join(t for t in parts if t != name)
                elif not named and not field:
                    matches = [(t, name[len(t):]) for t in labels if name.startswith(t)
                               and any(key(r["fact"]["field"]) == name[len(t):] for r in rows)]
                    if len(matches) == 1:
                        name, field = matches[0]
            people = [p for p in people if name in {key(v) for v in (p.name,*p.aliases)}]
            links = [r for r in rows if r["fact"]["kind"] == "person" and role_key(r["fact"]["value"]) == name]
            names = {key(p.name) for p in people} | {key(r["fact"]["subject"]) for r in links}
            names.update(key(r["fact"]["subject"]) for r in rows if key(r["fact"]["subject"]) == name)
            names.update(key(r["fact"]["subject"]) for r in rows if
                         r["fact"]["kind"] in ("person","preference") and qualified(r["fact"]["subject"], name))
            if len(names) > 1:
                if any(qualified(n, name) for n in names):
                    return "有同名的人，请补充部门、关系或其他能区分的称呼。", ""
                return "这个称呼对应多个人，请说全名。", ""
            person = next(iter(names), name)
            hits = [r for r in rows if key(r["fact"]["subject"]) == person and
                    (not items or r["fact"]["kind"] == "place")]
            related = False
            if field:
                kinds = {"person": "关系", "preference": "偏好", "event": "事件", "place": "位置"}
                candidates = hits
                hits = [r for r in candidates if key(field) in (r["fact"]["kind"], kinds[r["fact"]["kind"]]) or
                        (r["fact"]["kind"] == "preference" and attribute(field) == attribute(r["fact"]["field"])) or
                        key(field) in key(r["fact"]["field"]) or key(r["fact"]["field"]) in key(field)]
                if not hits and candidates and encoder:
                    # A related label is a reading hint only. Never rewrite or merge facts by similarity.
                    vectors = encoder.encode([field] + [r["fact"]["field"] for r in candidates])
                    scores = vectors[1:] @ vectors[0]
                    hits = [r for r, s in zip(candidates, scores) if s >= .60 and s >= max(scores) - .06]
                    related = True
            elif links and not items:
                hits = links
            if not hits and not field and len(people) == 1 and people[0].note:
                p = people[0]
                return p.name + "，" + p.note, "[relation/" + p.name + "]"
            if not hits:
                return None
            hits = hits[-3:]
            lines = []
            for r in hits:
                f = r["fact"]
                label = {"place":"位置", "person":"关系"}.get(f["kind"], f["field"])
                lines.append(f["subject"] + "，" + label + "是" + f["value"])
            refs = list(dict.fromkeys(citation(r) for r in hits + links))
            if people:
                refs.append("[relation/" + people[0].name + "]")
            prefix = "只查到相近的记录，" if related else ""
            return prefix + "；".join(lines) + "。", "\n".join(refs)
