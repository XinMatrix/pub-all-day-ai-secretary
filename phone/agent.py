"""Headless work for one explicitly selected Windows profile and its paired phone."""
import asyncio
import datetime as dt
import hmac
import json
import os
from pathlib import Path
import secrets
import threading
import time

from memory_store import MemoryStore
from pc_archive import protect, unprotect
from planner import agenda, briefing, token


class Receiver:
    """One transfer per profile. Cloud credentials are loaded only for actual work."""

    def __init__(self, root, factory=None):
        self.root = root
        self.path = root / "receiver.d80"
        self.factory = factory or self.cloud
        self.lock = threading.Lock()
        self.status = "idle"
        self.next_try = 0
        self.failures = 0
        self.configured = bool(factory or (
            os.getenv("SECRETARY_OBS_BUCKET") and os.getenv("SECRETARY_OBS_ENDPOINT")
            and Path(os.getenv("SECRETARY_OBS_CSV", "")).is_file()))
        if self.path.exists():
            try:
                self.status = self.read()["status"]
            except Exception:
                self.status = "error"

    def cloud(self):
        from obs_credentials import read_pair
        from obs_drop import Huawei
        return Huawei(self.root, os.environ["SECRETARY_OBS_BUCKET"], os.environ["SECRETARY_OBS_ENDPOINT"],
                      *read_pair(os.environ["SECRETARY_OBS_CSV"]))

    def read(self):
        if not self.path.exists():
            return dict(status="idle")
        return json.loads(unprotect(self.path.read_bytes()))

    def save(self, status, **data):
        temp = self.path.with_suffix(".tmp")
        temp.write_bytes(protect(json.dumps(dict(status=status, **data)).encode()))
        os.replace(temp, self.path)
        self.status = status

    def begin(self, password):
        from obs_drop import Batch
        if not self.configured or not isinstance(password, str) or not 10 <= len(password) <= 128:
            raise ValueError()
        with self.lock:
            pending = self.read()
            if pending["status"] == "waiting":
                if (time.time() >= pending["until"] or
                        not hmac.compare_digest(pending["password"].encode(), password.encode())):
                    raise ValueError()
                return dict(ticket=pending["ticket"])
            cloud = self.factory()
            try:
                batch = Batch(cloud)
                ticket = batch.create(password)
                self.save("waiting", password=password, ticket=ticket, number=batch.number, until=batch.expires)
                self.next_try = self.failures = 0
                return dict(ticket=ticket)
            finally:
                cloud.close()

    def tick(self):
        if self.status not in ("waiting", "retry") or time.monotonic() < self.next_try:
            return
        if not self.lock.acquire(False):
            return
        try:
            from obs_drop import Batch
            state = self.read()
            if state["status"] != "waiting":
                return
            cloud = self.factory()
            try:
                batch = Batch(cloud, state["number"])
                # The ticket is already encrypted at rest. No repeated password derivation per poll.
                import base64
                batch.key = base64.urlsafe_b64decode(state["ticket"].split()[2])
                entries = batch.ready()
                if entries:
                    self.status = "processing"
                    batch.process(self.root, state["password"], entries, lambda _: None)
                    self.save("done", number=batch.number)
                elif time.time() > state["until"]:
                    self.save("expired", number=batch.number)
                else:
                    self.status = "waiting"
                self.failures = 0
            finally:
                cloud.close()
        except Exception:
            self.failures += 1
            self.status = "retry"
            if self.failures >= 6:
                self.save("error", number=self.read().get("number"))
        finally:
            self.next_try = time.monotonic() + min(300, 15 * 2 ** self.failures)
            self.lock.release()


class Agent:
    def __init__(self, knowledge, factory=None):
        self.knowledge = knowledge
        self.plan = knowledge.plan
        self.receiver = Receiver(knowledge.library.root, factory)
        self.lock = threading.Lock()
        self.healthy = False
        self.busy = False
        self.running = False
        self.halt = asyncio.Event()

    def stores(self):
        root = self.knowledge.library.root
        yield MemoryStore(root / "notes")
        for path in (root / "profiles").glob("*/catalog.d80"):
            yield MemoryStore(path.parent)

    def tick(self):
        with self.lock:
            try:
                # No need to decrypt media summaries or resolve a conversation for timer checks.
                rows = []
                if self.plan.load()["active"]:
                    library = self.knowledge.library
                    notes = MemoryStore(library.root / "notes")
                    rows = list(library.records(library.load(), (notes,)))
                rows = self.plan.merge(rows)
                self.plan.check(rows, dt.datetime.now())
                self.healthy = True
            except Exception:
                self.healthy = False

    async def run(self):
        self.running = True

        async def loop(fn, seconds):
            while not self.halt.is_set():
                try:
                    await asyncio.to_thread(fn)
                except Exception:
                    self.healthy = False
                try:
                    await asyncio.wait_for(self.halt.wait(), seconds)
                except asyncio.TimeoutError:
                    pass
        try:
            await asyncio.gather(loop(self.tick, 30), loop(self.receiver.tick, 5))
        finally:
            self.running = False

    def diagnostics(self):
        return dict(running=self.running, reminders=self.healthy,
                    configured=self.receiver.configured, transfer=self.receiver.status)

    day = None
    proactive = None

    def request(self, req):
        op = req["op"]
        if op == "voice_context" and self.proactive:
            from research import owner_id
            lab = self.proactive.lab
            return {"accepted": lab.voice_snapshot.accept(owner_id(lab.phone), req)}
        if op == "advice" and self.proactive:
            return self.proactive.request(req)
        if op == "receive":
            return self.receiver.begin(req["password"])
        with self.lock:
            if op == "journal" and self.day:
                date = dt.date.fromisoformat(req["day"])
                return self.day.page(date, req.get("before", ""), req.get("uid", ""))
            state = self.plan.load()
            if op == "poll":
                return dict(notice=state.get("notice", ""), **self.diagnostics())
            now = dt.datetime.now()
            if op == "unified-change":
                action = req.get("action")
                item_id = req.get("id")
                if action not in ("close", "later", "reopen") or type(item_id) is not str or len(item_id) > 80:
                    raise ValueError()
                row = next((r for r in state["added"] if "pc-" + r["id"] == item_id), None)
                if row is None:
                    raise ValueError()
                self.plan.change(row, action, now)
                return {"ok": True, "id": item_id, "action": action}
            if op == "unified":
                from task_unify import brief, merge, pc_tasks, phone_tasks

                phone_rows = req.get("phone", [])
                if type(phone_rows) is not list or len(phone_rows) > 200:
                    raise ValueError()
                cleaned = []
                for row in phone_rows:
                    if type(row) is not dict or set(row) - {"id", "text", "due", "done", "repeat"}:
                        raise ValueError()
                    if type(row.get("text")) is not str or not 1 <= len(row["text"].strip()) <= 300:
                        raise ValueError()
                    if row.get("id") is not None and (type(row["id"]) is not str or len(row["id"]) > 64):
                        raise ValueError()
                    if row.get("due") is not None:
                        due = dt.datetime.fromisoformat(row["due"])
                        if due.tzinfo is not None:
                            raise ValueError()
                    cleaned.append(row)
                owner = self.day.path(now).parent.name if self.day else None
                pc = pc_tasks(state, owner=owner)
                items = merge(pc, phone_tasks(cleaned))
                summary = brief(items, now)
                return dict(
                    items=[t.as_dict() for t in items[:100]],
                    open=summary["open"],
                    due=summary["due"],
                    active=state.get("active", False),
                    **self.diagnostics(),
                )
            if op == "enable" and isinstance(req["value"], bool):
                self.plan.enable(req["value"])
            elif op == "add":
                text = req["text"].strip()
                at = dt.datetime.fromisoformat(req["at"])
                if not 1 <= len(text) <= 300 or at.tzinfo or at <= now:
                    raise ValueError()
                if not any(r["text"] == text and dt.datetime.fromisoformat(r["at"]) == at
                           for r in state["added"]):
                    owner = self.day.path(now).parent.name if self.day else None
                    self.plan.add(text, at, owner)
            elif op in ("close", "later", "reopen"):
                row = next(r for r in self.knowledge.rows() if r["kind"] in ("task", "calendar")
                           and token(r) == req["id"] and bool(r.get("closed_at")) == (op == "reopen")
                           and (not r.get("done") or op == "reopen"))
                self.plan.change(row, op, now)
            elif op != "today":
                raise ValueError()
            rows = self.knowledge.rows()
            self.plan.check(rows, now)
            state = self.plan.load()
            items = [dict(id=token(row), text=row["text"][:300], label=f"{tag}  {at:%m-%d %H:%M}")
                     for at, tag, row in agenda(rows, now)[:30]]
            closed = sorted((r for r in rows if r.get("closed_at")), key=lambda r: r["closed_at"], reverse=True)
            items.extend(dict(id=token(row), text=row["text"][:300], label="已完成", done=True)
                         for row in closed[:10])
            daily = []
            if self.day:
                try:
                    added = {r["text"] for r in state["added"] if r["at"] >= now.date().isoformat()}
                    daily = [r for r in self.day.today(now) if r["title"] not in added]
                except Exception:
                    daily = None
            return dict(items=items, daily=daily, active=state["active"], notice=state.get("notice", ""),
                        brief=briefing(rows, now)[:1600], **self.diagnostics())

    async def session(self, reader, writer, read_page=None):
        if self.busy or self.halt.is_set():
            writer.write(b"BUSY\n")
            return
        self.busy = True
        try:
            writer.write(b"READY agent/1\n")
            await writer.drain()
            raw = await asyncio.wait_for(reader.readline(), 8)
            try:
                if len(raw) > 4096:
                    raise ValueError()
                req = json.loads(raw)
                if req.get("op") == "reading" and read_page and set(req) == {"op", "token"}:
                    result = await asyncio.to_thread(read_page, req["token"])
                else:
                    result = await asyncio.to_thread(self.request, req)
            except Exception:
                # Neither provider errors nor invalid inputs are echoed or logged.
                result = {"error": True}
            writer.write(json.dumps(result, ensure_ascii=False).encode() + b"\n")
        finally:
            self.busy = False
