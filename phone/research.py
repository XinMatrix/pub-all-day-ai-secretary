"""Read-only, per-device retrieval. Only allowlisted public product identifiers can leave a mixed query."""

import asyncio
import datetime as dt
import hashlib
import re
import threading
from collections import OrderedDict
from dataclasses import replace

from day_book import SourceTimes, overview
from hybrid_memory import Index, KINDS, Scope, LocalEncoder, supports_detail
from hybrid_sources import voice_record, memory_record, task_record, diary_record
from web_answer import Plan, plan, lookup, result, SECRET, MODEL, DEVICE, COST, PRIVATE


def owner_id(phone):
    return hashlib.sha256(phone.file.read_bytes()).hexdigest()[:24]


def archive_result(found, query):
    from conversation_reply import digest
    reply = result(found.text, "\n".join(e.cite() for e in found.evidence))
    short = digest(found, query)
    if short:
        reply["brief"] = short
    return reply


class Encoder:
    """Only cache embeddings and digest keys. Rebuild source metadata at every query."""

    def __init__(self, path):
        self.backend = LocalEncoder(path)
        self.np = self.backend.np
        self.cache = OrderedDict()

    def encode(self, texts):
        keys = [hashlib.sha256(t.encode()).digest() for t in texts]
        missing = {k: t for k, t in zip(keys, texts) if k not in self.cache}
        if missing:
            self.cache.update(zip(missing, self.backend.encode(list(missing.values()))))
        vectors = self.np.stack([self.cache[k] for k in keys])
        for key in keys:
            self.cache.move_to_end(key)
        while len(self.cache) > 640:
            self.cache.popitem(last=False)
        return vectors


def model_names(text):
    return {re.sub(r"\s+", " ", m[0]).strip().upper() for m in MODEL.finditer(text)}


def public_model(intent, hits):
    """Never concatenate private snippets, names, identifiers or the original question."""
    names = model_names(intent.query)
    if not names:
        for row in hits:
            if row.kind == "diary" or row.state in ("cancelled", "done") or SECRET.search(row.text):
                continue
            names.update(model_names(row.text))
    if len(names) != 1:
        return None
    device = next(iter(names))
    if re.search("显卡|GPU", intent.query, re.I) and not device.startswith(("RTX", "RX")):
        return None
    if "手机" in intent.query and not device.startswith("IPHONE"):
        return None
    if re.search("处理器|CPU", intent.query, re.I) and not re.match(r"(?:RYZEN|I[3579]-)", device):
        return None
    detail = (
        "中国大陆 最新价格 人民币"
        if COST.search(intent.query)
        else ("评测 对比" if "评测" in intent.query else "官方规格 参数")
    )
    return Plan("web", device + " " + detail, intent.deep)


def source_label(row):
    label = {"voice": "语音", "memory": "个人记忆", "diary": "日记简介", "task": "电脑提醒"}[row.kind]
    stamp = row.at.strftime("%Y-%m-%d" if row.kind == "diary" else "%Y-%m-%d %H:%M:%S")
    if row.kind == "task":
        stamp = row.due.strftime("到期 %Y-%m-%d %H:%M")
    return f"{label} · {stamp}\n{row.text[:150]}"


def judge(hits, q):
    if not hits:
        return result("在可查的记录里没找到可靠依据。可以补充日期或关键词吗？")
    refs = "\n\n".join(source_label(r) for r in hits)
    if len(hits) > 1 and len({r.text for r in hits}) > 1:
        if not re.search("哪些|列出|都有哪些|所有|汇总|几条|待办|任务", q):
            return result(
                "找到几条不同的记录。你指的是"
                + hits[0].text[:30].rstrip("。")
                + "，还是"
                + hits[1].text[:30].rstrip("。")
                + "？可以补充日期或关键词。",
                refs,
            )

    def line(r):
        prefix = {
            "tentative": "还没定，",
            "cancelled": "已取消，",
            "done": "已完成，",
            "open": r.due.strftime("%m月%d日 %H:%M，") if r.due else "待办，",
        }.get(r.state, "")
        return prefix + r.text[:110].rstrip("。")

    return result("；".join(line(r) for r in hits[:3]) + "。", refs)


class Followup:
    """Short-lived local resolution of a missing city or model. Never reuse private text."""

    def __init__(self):
        self.pending = None

    def resolve(self, prompt, now):
        pending, self.pending = self.pending, None
        if not pending or not dt.timedelta() <= now - pending[0] <= dt.timedelta(seconds=45):
            return prompt
        q = prompt.strip(" ，。？！!?")
        if pending[1] == "model" and MODEL.fullmatch(q):
            return "联网查 " + q + " " + pending[2]
        if (
            pending[1] == "city"
            and re.fullmatch(r"[\u4e00-\u9fff]{2,6}", q)
            and not re.search("我|你|他|她|它|电话|不|了|吧|改|算|谢|查|退|结束|家|公司|取消", q)
        ):
            # Only known public place names may trigger a follow-up search automatically.
            if q.rstrip("市") in (
                "西安",
                "北京",
                "上海",
                "深圳",
                "广州",
                "杭州",
                "南京",
                "武汉",
                "成都",
                "重庆",
                "长沙",
                "天津",
                "苏州",
                "郑州",
                "青岛",
                "厦门",
                "合肥",
                "济南",
                "福州",
                "昆明",
                "大连",
                "哈尔滨",
                "沈阳",
                "兰州",
                "南宁",
                "西宁",
                "拉萨",
                "银川",
                "海口",
            ):
                return "联网查 " + q + " " + pending[2]
        return prompt

    def remember(self, task, prompt, now):
        if task["text"].startswith("无法唯一确定型号"):
            self.pending = (now, "model", "价格" if COST.search(prompt) else "官方规格")
        elif task["text"].startswith("你想查哪个城市"):
            self.pending = (
                now,
                "city",
                "明天天气" if "明天" in prompt else "后天天气" if "后天" in prompt else "今天天气",
            )


class Research:
    def __init__(self, lab, model=None, archive_rag=False, archive_days=7):
        self.lab = lab
        self.lock = threading.Lock()
        self.encoder = Encoder(model) if model else None
        self.owner = None
        # Opt-in: only --archive-rag turns on the evidence-first local RAG over
        # the real DayBook/MemoryStore/Planner.  Default behaviour stays 0.32.
        self.archive_rag = bool(archive_rag)
        self.archive_days = archive_days
        self.long_memory = False
        self.layers = None
        self.archive_index_dir = None
        self.document_dir = None
        self.relations = None
        self._archive_index = None
        self._archive_index_owner = None
        self._archive_lock = threading.Lock()
        # SQLite connections are thread-bound.  All access to the persistent
        # index (create, ask, close) runs on one dedicated worker thread so a
        # thread-pool round trip from asyncio.to_thread cannot switch threads.
        import concurrent.futures

        self._archive_pool = concurrent.futures.ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="secretary-archive"
        )

    def archive_answer(self, prompt, now, *, semantic=False):
        """Answer a local question from the paired owner's archive, or None.

        The caller has already validated the question is a local intent and
        contains no secret pattern.  Nothing here leaves the PC.  When
        ``archive_index_dir`` is set, a persistent per-owner SQLite index is
        kept open and incrementally synced; otherwise the per-question
        in-memory bridge is used (default).
        """
        pool = getattr(self, "_archive_pool", None)
        if pool is None:
            import concurrent.futures

            pool = concurrent.futures.ThreadPoolExecutor(
                max_workers=1, thread_name_prefix="secretary-archive"
            )
            self._archive_pool = pool
        return pool.submit(self._archive_answer_on_worker, prompt, now, semantic).result()

    def _archive_answer_on_worker(self, prompt, now, semantic=False):
        owner = owner_id(self.lab.phone)
        with self._archive_lock:
            if self.archive_index_dir:
                from archive_index import ArchiveIndex, owner_index_path

                path = owner_index_path(self.archive_index_dir, owner)
                if self._archive_index is None or self._archive_index_owner != owner:
                    self._close_index_locked()
                    try:
                        self._archive_index = ArchiveIndex(
                            self.lab, owner, path, days=self.archive_days, encoder=self.encoder
                        )
                    except Exception:
                        # A corrupt/foreign index must not break local answers: fall
                        # back to the in-memory bridge for this question.
                        self._archive_index = None
                    self._archive_index_owner = owner
                if self._archive_index is not None:
                    return self._archive_index.ask(prompt, now, semantic=semantic)
            from archive_bridge import ArchiveBridge

            bridge = ArchiveBridge(
                self.lab,
                owner,
                days=self.archive_days,
                encoder=self.encoder,
            )
            return bridge.ask(prompt, now, semantic=semantic)

    def active_relations(self, owner):
        store = self.relations
        if not store or store.owner != owner:
            return None
        # An importer may correct or revoke a source while the server runs.
        if getattr(store, "path", None) is not None:
            from relations_source import RelationsStore
            return RelationsStore(store.root, owner)
        return store

    def project_lookup(self, owner, query, view="projects", focus=""):
        if not self.archive_rag or not self.document_dir:
            return None
        from project_index import answer
        try:
            hit = answer(self.document_dir, owner, query, view, focus)
        except (OSError, ValueError, KeyError, TypeError):
            return None
        return hit if owner_id(self.lab.phone) == owner else None

    def related(self, query, owner, now):
        from related_records import collect
        with self._archive_lock:
            answer = collect(self.lab, self.active_relations(owner), self.document_dir, owner, query, now)
        project = self.project_lookup(owner, query)
        if project:
            answer = tuple(a + "\n" + b for a, b in zip(project, answer)) if answer else project
        if answer and owner_id(self.lab.phone) == owner:
            return result(*answer)
        return None

    def project_count(self, prompt):
        """Count distinct, unambiguous project names in this utterance. Never expose the catalog."""
        if not self.archive_rag or not self.document_dir or SECRET.search(prompt):
            return 0
        from project_index import load, key, names
        owner = owner_id(self.lab.phone)
        cards = load(self.document_dir, owner, readonly=True)
        text = key(prompt)
        hits = {}
        for path, card in cards.items():
            for raw in names(card):
                term = key(raw)
                if len(term) >= 2 and not term.isdigit() and term in text:
                    hits.setdefault(term, set()).add(path)
        if owner_id(self.lab.phone) != owner:
            return 0
        return len({next(iter(paths)) for label, paths in hits.items() if len(paths)==1
                    and not any(label != other and label in other for other in hits)})

    def mentions_fact(self, prompt):
        if not self.archive_rag or not self.lab.day or SECRET.search(prompt):
            return False
        from diary_index import DiaryIndex
        if DiaryIndex(self.lab.day, owner_id(self.lab.phone)).mentions(prompt):
            return True
        return bool(self.memory_basis(prompt, dt.datetime.now()))

    def ambient_match(self, owner, subject, field, items, now, refs):
        """Read-only hint after structured lookup misses. Do not promote ambient speech to facts."""
        from conversation_reply import ambient_topic, ambient_clause, spoken_clause, finish, UNCERTAIN
        day = self.lab.day
        topic = ambient_topic(subject, field, items)
        if not self.archive_rag or not day or len(topic) < 2 or SECRET.search(field):
            return None
        found = self.archive_answer(topic, now, semantic=True)
        if not found or found.status != "answered" or found.conflict:
            return None
        matches = {}
        with day.lock:
            for e in found.evidence:
                if e.kind != "voice" or e.role != "support" or e.state != "observed":
                    continue
                path = day.path(e.at.date())
                if path.parent.name != owner:
                    return None
                rows, start = day.directory(path)
                row = next((r for r in rows if e.ref == f"voice-{e.at:%Y%m%d}-{r.uid}"), None)
                if not row or not row.memorable or row.source not in ("听到", "AI") or row.kind != "日常" or row.title == "未提取":
                    continue
                raw = row.evidence(day.original(path, start, row))
                fragment = ambient_clause(raw, topic, field, items)
                if fragment:
                    matches[fragment] = e
        if not matches or owner_id(self.lab.phone) != owner:
            return None
        if len(matches) > 1:
            return result(UNCERTAIN, "\n".join(e.cite() for e in matches.values()))
        fragment, evidence = next(iter(matches.items()))
        if refs is not None:
            refs.append(SourceTimes(evidence.when(), evidence.when(), now))
        answer = result(fragment, evidence.cite())
        short = spoken_clause(fragment, observed=True)
        if not short.startswith(("提到的是", "之前听到的是")):
            short = "之前提到，" + short
        answer["brief"] = finish(short)
        return answer

    def memory_basis(self, prompt, now, field="", *, follow=False, typed=False):
        """Only combine evidence in the current phone's own, enabled archive."""
        if not self.archive_rag or not self.lab.day:
            return None
        from conversation import ADDRESS
        from memory_layers import Layers, parse
        request = parse(prompt, field, now, follow=follow)
        if not request:
            if typed and self.layers:
                self.layers.typed = None
            return None
        owner = owner_id(self.lab.phone)
        store = self.active_relations(owner)
        with self.lab.day.lock:
            if getattr(self, "layers", None) is None or self.layers.owner != owner:
                self.layers = Layers(owner)
            layers = self.layers
            episodes = layers.sync(self, now, ADDRESS)
            if follow and request.field != "原话" and request.who in ("", "他", "她"):
                who = episodes.window.subject(now)
                last_field = episodes.window.last_field
                if typed and layers.typed:
                    at, previous = layers.typed
                    if (0 <= (now - at).total_seconds() <= 90 and
                            (not episodes.window.focus.at or episodes.window.focus.at <= at)):
                        who, last_field = previous.who, previous.field
                if not who:
                    return result("你指的是哪一位？")
                if not request.field and not last_field:
                    return result("你想问哪方面的变化？")
                request = replace(request, who=who, field=request.field or last_field)
            known = store.relations.resolve(request.who) if store else ()
            reply = episodes.knowledge.answer(request, known, episodes)
            if typed:
                layers.typed = (now, request) if reply and request.field != "原话" else None
            if reply and not layers.verify(self, reply):
                self.layers = None
                return result("原始记录有变化，请重新查询。")
            return reply if owner_id(self.lab.phone) == owner else None

    def local_lookup(self, prompt, now, *, scope=None, refs=None):
        """Generic local-only lookup for an AI-chosen archive query.

        A structured scope is authoritative. Empty windows and document
        misses must not expand into unrelated sources. The legacy two-field
        action still supports the local, offline query interpreter.
        """
        if not isinstance(prompt, str) or not prompt.strip():
            return None
        prompt = prompt.strip()
        if SECRET.search(prompt):
            return None
        from archive_request import WINDOWS
        view = scope["view"] if scope else None
        owner = owner_id(self.lab.phone)
        if view in (None, "facts", "search"):
            field = (scope or {}).get("field", "")
            combined = self.memory_basis(prompt, now, field or ("身份" if view == "facts" else ""))
            if combined:
                return combined
        if view == "memory_tree":
            engine = getattr(self.lab.agent, "proactive", None)
            if not self.archive_rag or engine is None:
                return None
            try:
                page = engine.archive_page(owner, dict(query=prompt), now)
            except (PermissionError, ValueError):
                return None
            if not page["items"] or owner_id(self.lab.phone) != owner:
                return None
            rows = page["items"]
            # Keep quotes tied to their sources. Never voice a generated path as a fact.
            from memory_tree import excerpt
            lines = [r["source"] + "：" + excerpt(r["text"], prompt) for r in rows[:2]]
            return result("查到这些记录。"+ "。".join(lines),
                          "\n".join(r["source"]+" · "+r["text"] for r in rows))
        if view == "direct_messages":
            from daily_work import chat_lookup
            if not self.document_dir or not self.archive_rag:
                return None
            hit = chat_lookup(self.document_dir, owner, prompt)
            return result(*hit) if hit and owner_id(self.lab.phone) == owner else None
        if view in ("projects","project_links","project_list","active_projects","by_tool","tools","images","folders"):
            hit = self.project_lookup(owner, prompt, view, scope.get("focus", ""))
            return result(*hit) if hit else None
        if view == "related":
            return self.related(prompt, owner, now) if self.archive_rag else None
        if view in ("history", "facts", "items") and self.archive_rag and self.lab.day:
            from diary_index import DiaryIndex
            index = DiaryIndex(self.lab.day, owner)
            store = self.active_relations(owner)
            if view == "history":
                entry = index.history(prompt)
            else:
                with self._archive_lock:
                    entry = index.facts(prompt, scope.get("field", ""),
                                        store.relations if store else None, items=view == "items",
                                        encoder=self.encoder)
            if entry and view in ("facts", "items"):
                from memory_basis import annotated_answer
                answer = annotated_answer(index, entry)
                return answer if owner_id(self.lab.phone) == owner else None
            if entry or view == "history":
                return result(*entry) if entry else None
            if view == "facts":
                return self.ambient_match(owner, prompt, scope.get("field", ""), False, now, refs)
        if view == "catalog":
            if not self.document_dir:
                return None
            from document_source import document_list_answer
            return result(*document_list_answer(self.document_dir, owner))
        if view == "documents":
            doc = self.document_answer(prompt)
            return result(*doc) if doc else None
        if view == "items":
            store = self.active_relations(owner)
            item = store.lookup_item(prompt) if store else None
            return result(*item) if item else self.ambient_match(owner, prompt, "", True, now, refs)
        found = None
        if self.archive_rag:
            try:
                if view in WINDOWS:
                    from archive_bridge import ArchiveBridge
                    with self._archive_lock:
                        found = ArchiveBridge(self.lab, owner, days=self.archive_days).window(now, **scope)
                else:
                    found = self.archive_answer(prompt, now, semantic=view == "search")
            except Exception:
                found = None
        if found is not None and found.status == "answered":
            if refs is not None and len(found.evidence) == 1 and found.evidence[0].kind == "voice":
                at = found.evidence[0].when()
                refs.append(SourceTimes(at, at, now))
            return archive_result(found, prompt)
        if view in WINDOWS:
            return None
        if view in (None, "search"):
            hit = self.project_lookup(owner, prompt)
            if hit:
                return result(*hit)
        if self.document_dir:
            try:
                doc = self.document_answer(prompt)
            except Exception:
                doc = None
            if doc:
                return result(doc[0], doc[1])
        return None

    def document_answer(self, prompt):
        """Answer from explicitly extracted document pages for the paired owner.

        Returns ``(text, citations)`` or None.  Only files directly in
        ``document_dir`` are read; every page is attributed to the current
        owner, and the catalog's second-read/grant rules still apply.
        """
        if not self.document_dir:
            return None
        from document_source import answer_documents, load_documents

        owner = owner_id(self.lab.phone)
        catalog, _stats = load_documents(self.document_dir, owner)
        return answer_documents(catalog, prompt)

    def _close_index_locked(self):
        index, self._archive_index = self._archive_index, None
        if index is not None:
            try:
                index.close()
            except Exception:
                pass

    def rebuild_archive_index(self, now):
        """Rebuild the persistent per-owner index from the authoritative archive.

        Runs on the same dedicated worker thread as all other index access.
        Returns the new index generation, or None when indexing is disabled.
        """
        pool = getattr(self, "_archive_pool", None)
        if pool is None:
            import concurrent.futures

            pool = concurrent.futures.ThreadPoolExecutor(
                max_workers=1, thread_name_prefix="secretary-archive"
            )
            self._archive_pool = pool
        return pool.submit(self._rebuild_archive_index_on_worker, now).result()

    def _rebuild_archive_index_on_worker(self, now):
        if not self.archive_index_dir:
            return None
        from archive_index import ArchiveIndex, owner_index_path

        owner = owner_id(self.lab.phone)
        with self._archive_lock:
            self._close_index_locked()
            path = owner_index_path(self.archive_index_dir, owner)
            index = ArchiveIndex(self.lab, owner, path, days=self.archive_days, encoder=self.encoder)
            try:
                generation = index.rebuild(now)
            except Exception:
                try:
                    index.close()
                except Exception:
                    pass
                raise
            self._archive_index = index
            self._archive_index_owner = owner
            return generation

    def close_archive_index(self):
        self.layers = None
        pool = getattr(self, "_archive_pool", None)
        if pool is None:
            self._close_index_locked()
            return
        try:
            pool.submit(self._close_index_locked).result()
        except Exception:
            self._close_index_locked()
        try:
            pool.shutdown(wait=False)
        except Exception:
            pass
        self._archive_pool = None

    def catalog(self, scope, now, days):
        """Read bounded directory entries, never scan historic raw transcripts for a question."""
        lab = self.lab
        rows = {}
        origins = {}
        if lab.day:
            remaining = 240
            for day in days:
                with lab.day.lock:
                    path = lab.day.path(day)
                    if path.parent.name != scope.owner:
                        raise PermissionError()
                    entries, _ = lab.day.directory(path)
                    entries = [e for e in entries if e.useful]
                if not entries:
                    continue
                summary = diary_record(day, overview(entries), 1)
                rows[summary.key] = summary
                for entry in entries[-remaining:]:
                    r = voice_record(day, entry, entry.title)
                    if r and not SECRET.search(r.text):
                        rows[r.key] = r
                        origins[r.key] = (day, entry)
                remaining -= min(remaining, len(entries))
                if not remaining:
                    break
        if lab.memory:
            for item in lab.memory.scoped(scope.owner, 80):
                r = memory_record(item, now.astimezone().tzinfo)
                if r and not SECRET.search(r.text):
                    rows[r.key] = r
        if lab.agent:
            from planner import token

            with lab.agent.lock:
                state = lab.agent.plan.load()
            for item in state["added"][-80:]:
                if item.get("owner") != scope.owner or SECRET.search(item["text"]):
                    continue
                t = token(item)
                r = task_record(
                    dict(item, done=t in state["closed"], later=state["later"].get(t)),
                    dt.datetime.fromisoformat(item["at"]),
                    1,
                )
                if r:
                    rows[r.key] = r
        return rows, origins

    def retrieve(self, intent, now):
        with self.lock:
            owner = owner_id(self.lab.phone)
            if self.owner != owner:
                if self.encoder:
                    self.encoder.cache.clear()
                self.owner = owner
            q = intent.query.strip(" ，,。！?？")
            mixed = intent.kind == "mixed"
            task = not mixed and bool(
                re.fullmatch(
                    r"(?:我|今天|明天|昨天|后天|还有|有|哪些|什么|的|未完成|没完成)*(?:待办|任务|事要做)(?:事项|有哪些)?",
                    q,
                )
            )
            scope = Scope(owner, frozenset({"task"}) if task else KINDS)
            days = [now.date() - dt.timedelta(days=i) for i in range(7)]
            options = {}
            when = re.match(r"^(?:我)?(昨天|前天|今天|明天|后天|(?:\d{4}年)?\d{1,2}月\d{1,2}[日号])", q)
            if when:
                offsets = {"今天": 0, "昨天": -1, "前天": -2, "明天": 1, "后天": 2}
                if when[1] in offsets:
                    day = now.date() + dt.timedelta(days=offsets[when[1]])
                else:
                    numbers = list(map(int, re.findall(r"\d+", when[1])))
                    day = dt.date(*(([now.year] + numbers) if len(numbers) == 2 else numbers))
                days = [day]
                start = dt.datetime.combine(day, dt.time())
                options.update(start=start, end=start + dt.timedelta(days=1))
                q = q[when.end() :].strip(" 的")
            if task:
                options.update(status="open", due=True)
                q = ""
            elif mixed:
                name = DEVICE.search(q)
                q = name[0] if name else "产品型号"
            else:
                q = re.sub(
                    r"^(?:我的|之前|我之前|上一次|上次|我上次|前几天|帮我找|搜一下|我记得|我说过|我刚才|我以前)+",
                    "",
                    q,
                )
                q = re.sub(r"^(?:提到过|说的|提到的|说过的|看中的|记下的|的)+", "", q)
                if not q:
                    return [], None
            rows, origins = self.catalog(scope, now, days)
            # The diary short title may collapse a model name and number (RTX5070).
            # Keep both literal spellings in the directory and never substitute another code.
            codes = re.findall(r"(?i)[a-z]{2,}(?:[- ]?\d{2,5})?|\b[a-z]\d{2,5}\b", q)
            for key, r in list(rows.items()):
                labels = re.findall(r"(?i)[a-z]{2,}\s*[-]?\d{2,5}", r.text + " " + r.tags)
                if labels:
                    rows[key] = replace(
                        r,
                        tags=r.tags
                        + " "
                        + " ".join(
                            re.sub(r"(?<=[a-zA-Z])(?=\d)", " ", s) + " " + s.replace(" ", "") for s in labels
                        ),
                    )

            def read(grant, key):
                if grant != scope or owner_id(self.lab.phone) != owner:
                    return None
                return rows.get(key)

            index = Index(owner, read, self.encoder)
            hits = []
            ref = None
            try:
                index.ingest(scope, [r for r in rows.values() if r.kind in scope.kinds])
                for candidate in index.search(scope, q, limit=5, **options):
                    row = candidate.record
                    if row.kind == "diary" and not re.search("日记|简介|概览", q):
                        continue
                    if row.key in origins:
                        day, entry = origins[row.key]
                        with self.lab.day.lock:
                            if owner_id(self.lab.phone) != owner:
                                raise PermissionError()
                            source = self.lab.day.page(day, uid=entry.uid)
                        raw = source["raw"]
                        if SECRET.search(raw) or not supports_detail(q, raw_record := replace(row, text=raw)):
                            continue
                        row = raw_record
                    compact = re.sub(r"\s+", "", row.text).casefold()
                    if any(re.sub(r"\s+", "", c).casefold() not in compact for c in codes):
                        continue
                    if not any(h.text == row.text for h in hits):
                        hits.append(row)
                    if len(hits) == 3 and not mixed:
                        break
                if len(hits) == 1 and hits[0].kind == "voice":
                    r = hits[0]
                    ref = SourceTimes(index.first_time(scope, r) if r.series else r.at, r.at, now)
                return hits, ref
            finally:
                index.close()

    async def answer(self, client, prompt, now, counts, live=lambda: True, typed=False):
        if self.archive_rag:
            from voice_local_router import lookup_plan
            explicit = lookup_plan(prompt)
            local = explicit.query if explicit and explicit.kind == "local" else prompt
            combined = await asyncio.to_thread(self.memory_basis, local, now)
            if combined and live():
                return combined, None
        if self.relations is not None:
            # Structured people/item relations (explicit, user-confirmed only):
            # location questions and warmth-by-tag questions are answered here
            # with a relation citation, before any archive/web path.
            from relations_source import looks_like_question

            if looks_like_question(prompt):
                try:
                    def from_current_owner():
                        owner = owner_id(self.lab.phone)
                        store = self.active_relations(owner)
                        answer = store.answer(prompt, now) if store else None
                        return answer if owner == owner_id(self.lab.phone) else None
                    got = await asyncio.wait_for(asyncio.to_thread(from_current_owner), 5)
                except Exception:
                    got = None
                if got:
                    return result(got[0], got[1]), None
        if self.document_dir:
            # "电脑里有哪些文档" / "文档列表": answer with titles/pages/dates only
            # (no page text, current owner only), before any archive/web route.
            from web_answer import DOC_LIST, LOCAL, DOCUMENT
            from document_source import document_list_answer

            list_q = prompt.strip()
            for prefix in (LOCAL, DOCUMENT):
                candidate = prefix.sub("", list_q)
                if candidate != list_q:
                    list_q = candidate
                    break
            list_q = list_q.strip(" ，,。！？!?")
            if DOC_LIST.match(prompt.strip()) or DOC_LIST.match(list_q):
                try:
                    listed = await asyncio.wait_for(
                        asyncio.to_thread(document_list_answer, self.document_dir, owner_id(self.lab.phone)), 8
                    )
                except Exception:
                    listed = None
                if listed:
                    return result(listed[0], listed[1]), None
        intent = plan(prompt)
        if not intent and self.archive_rag:
            # Opt-in: natural day-plan/diary/said/task questions are local
            # intents handled by archive_bridge (never sent to the network).
            from archive_bridge import is_day_question

            if is_day_question(prompt):
                intent = Plan("local", prompt.strip(" ，,。！?？"))
        if self.document_dir and intent is not None and intent.kind == "local":
            # S10: "查文档 …" / "查附件 …" explicitly asks the document pages;
            # answer from page-level evidence first (still local, no network).
            from web_answer import DOCUMENT

            if DOCUMENT.match(prompt.strip()):
                doc_query = DOCUMENT.sub("", prompt.strip())
                if doc_query and not SECRET.search(doc_query):
                    try:
                        doc = await asyncio.wait_for(asyncio.to_thread(self.document_answer, doc_query), 8)
                    except Exception:
                        doc = None
                    if doc:
                        return result(doc[0], doc[1]), None
        if not intent:
            return (result("请输入公开搜索词或记忆关键词。") if typed else None), None
        if intent.kind == "clarify":
            return result(intent.query), None
        origin = ""
        ref = None
        if intent.kind in ("mixed", "local"):
            if not intent.query or SECRET.search(intent.query):
                return result("请用不含敏感信息的关键词查询。"), None
            if intent.kind == "local" and self.archive_rag:
                if self.document_dir and not DOCUMENT.match(prompt.strip()):
                    hit = await asyncio.to_thread(self.project_lookup, owner_id(self.lab.phone), intent.query)
                    if hit:
                        return result(*hit), None
                # Opt-in evidence-first local answer over the real archive.
                # It is local-only and never calls the network.  When the
                # bridge has data, its result is authoritative (including
                # insufficient/denied) so the older keyword path cannot
                # bypass the stricter evidence checks.  Only a bridge with no
                # data (None) falls back to the 0.32 path below.
                try:
                    found = await asyncio.wait_for(
                        asyncio.to_thread(self.archive_answer, intent.query, now), 8
                    )
                except Exception:
                    found = None
                if found is not None:
                    if found.status != "answered" and self.document_dir:
                        # No archive evidence: try explicitly extracted document
                        # pages (page-level citations) before abstaining.
                        try:
                            doc = await asyncio.wait_for(asyncio.to_thread(self.document_answer, intent.query), 8)
                        except Exception:
                            doc = None
                        if doc:
                            return result(doc[0], doc[1]), None
                    reply = archive_result(found, intent.query)
                    return reply, None
                if self.document_dir:
                    try:
                        doc = await asyncio.wait_for(asyncio.to_thread(self.document_answer, intent.query), 8)
                    except Exception:
                        doc = None
                    if doc:
                        return result(doc[0], doc[1]), None
            try:
                hits, ref = await asyncio.wait_for(asyncio.to_thread(self.retrieve, intent, now), 8)
            except Exception:
                return result("暂时无法核对本地记忆，请稍后再查。"), None
            if intent.kind == "local":
                return judge(hits, intent.query), ref
            public = public_model(intent, hits)
            if not public:
                return result("无法唯一确定型号。请说出要查的公开产品型号。"), None
            origin = "本地提取的公开搜索词 · " + public.query
            intent = public
        if not live():
            return None, None
        try:
            reply = await asyncio.wait_for(
                lookup(client, self.lab.key, intent, self.lab.usage, counts, self.lab.totals), 16
            )
        except asyncio.TimeoutError:
            reply = result("联网查询超时，请稍后再试。")
        if origin:
            reply["sources"] = (origin + "\n\n" + reply["sources"]).strip()
        return reply, ref
