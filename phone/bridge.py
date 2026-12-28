"""Phone lab. Private LAN TLS for Opus and legacy PCM, loopback-only live monitor, opt-in cloud."""
import argparse
import os
import speaker_live
import speaker_memory
import asyncio
import collections
import datetime
import hmac
import io
import ipaddress
import json
import math
import re
import secrets
import ssl
import struct
import time
import wave
from pathlib import Path

import aiohttp
import skills80
import voice_turn
import reading_pages
import information_value
import transcript_polish as polish
from planner import SpokenTasks
import cloud_link
import app_update
from wechat_broadcast import WechatBroadcast
from voice_codec import QuietDecoder
from traffic import VoiceUsage
from day_book import DayBook, SourceTimes
from trusted_phone import TrustedPhone, VOICE_MODES, DAY_MODES, RESEARCH_MODES
from research import Research, Followup, owner_id
import web_answer
import diary_semantics
from conversation_reply import present
from voice_local_router import lookup_plan
from diary_index import DiaryIndex
from aiohttp import web
from conversation import ADDRESS, Conversation, Decision, SYSTEM, SYLLABLES, wake_prompt, spoken_request, direct_reply
from wake import Model, Receipts

ASR = "https://api.deepseek.com/v1/tools/asr"
CHAT = "https://api.deepseek.com/chat/completions"
FRAME = 3200
SHORT_SESSION = 600  # Local short-test recording duration, independent of API use.
DAY = 24 * 3600


def wav_bytes(pcm):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as f:
        f.setparams((1, 2, 16000, 0, "NONE", ""))
        f.writeframes(pcm)
    return buf.getvalue()


def question(text):
    return wake_prompt(text) or ""


class Segmenter:
    """100 ms frames. A short acoustic wake gets one longer breath, not a forced cut."""
    def __init__(self, sensitive=False):
        self.sensitive = sensitive
        self.before = collections.deque(maxlen=4)
        self.frames = []
        self.quiet = self.loud = 0
        self.floor = -62.0
        self.db = -96
        self.cut_frames = 0
        self.wake_grace = False

    def wake(self):
        # Measured in audio frames, not network time. Keep the first pause
        # only for a short onset. Never join already transcribed requests.
        if self.frames and len(self.frames) - self.quiet <= 15:
            self.wake_grace = True

    def feed(self, frame, cut=False):
        samples = struct.unpack("<1600h", frame)
        power = sum(x*x for x in samples) / len(samples)
        self.db = max(-96, round(10 * math.log10(max(1, power) / 32768**2)))
        threshold = max(-45, min(-26, self.floor + 10))
        if self.sensitive:
            threshold = max(-53, min(-37, self.floor + 7))
        loud = self.db >= threshold
        # The phone has already qualified the interruption. A quiet syllable
        # between two voiced frames must not make the PC discard the start.
        if cut:
            self.cut_frames = 4
        confirmed = self.cut_frames > 0 and self.db >= -45
        self.cut_frames = max(0, self.cut_frames - 1)
        loud = loud or confirmed
        if not self.frames:
            self.before.append(frame)
            self.loud = self.loud + 1 if loud else 0
            if self.sensitive and loud and self.loud == 1 and self.db >= -43 and len(self.before) > 1:
                # Accept a short voiced onset after a softer consonant.
                if any(self.before[-2]) and self.db > self.floor + 12:
                    self.loud = 2
            if self.loud < 2 and not confirmed:
                if not loud:
                    self.floor = .96 * self.floor + .04 * self.db
                return None
            self.frames = list(self.before)
            self.before.clear()
        else:
            self.frames.append(frame)
        if (loud and self.quiet >= 2) or len(self.frames) - self.quiet > 15:
            self.wake_grace = False
        self.quiet = 0 if loud else self.quiet + 1
        if self.quiet >= (12 if self.wake_grace else 8) or len(self.frames) >= 150:
            return self.finish()

    def finish(self):
        result = b"".join(self.frames)
        self.frames = []
        self.quiet = self.loud = self.cut_frames = 0
        self.wake_grace = False
        return result


def dialogue(text, prior=None):
    prompt = spoken_request(text)
    if prompt is not None:
        return [{"role": "user", "content": prompt}] if prompt else []
    if not prior or not text.strip():
        return []
    return [{"role": "user", "content": prior[0]},
            {"role": "assistant", "content": prior[1]},
            {"role": "user", "content": text}]


def token_counts(usage):
    if not isinstance(usage, dict):
        return None
    prompt = usage.get("prompt_tokens")
    output = usage.get("completion_tokens")
    hit = usage.get("prompt_cache_hit_tokens", 0)
    if not all(type(n) is int and n >= 0 for n in (prompt, output, hit)) or hit > prompt:
        return None
    return hit, prompt - hit, output


async def deliver_reply(emit, decision):
    # The transcript can have a visual appendix. Conversation history and
    # playback get only the complete answer the person was meant to hear.
    extra = {"screen": decision.screen} if decision.screen else {}
    if decision.reading:
        extra["reading"] = decision.reading
    await emit("回答 · " + decision.reply, decision.reply, **extra)


async def deepseek(client, key, pcm, emit, prior=None, usage=None, prepare=None, assistant=None, daily=None, route=None):
    headers = {"Authorization": "Bearer " + key}
    def upload():
        data = aiohttp.FormData()
        data.add_field("file", wav_bytes(pcm), filename="sample.wav", content_type="audio/wav")
        return {"data": data}

    async with cloud_link.post(client, ASR, headers, upload) as response:
        data = await response.json()
        if usage:
            ms = data.get("duration_ms")
            usage("asr", ms if type(ms) is int and ms > 0 else len(pcm) // 32)
        text = data["text"].strip()[:600]
    if not text:
        await emit("没有识别出文字")
        return
    messages = prepare(text) if prepare else dialogue(text, prior)
    await emit("转写 · " + text)
    if messages and route:
        decision = await route(messages, text)
        if decision is not None:
            if decision.reply:
                await deliver_reply(emit, decision)
            return decision
    continuing = len(messages) >= 2 and messages[-2]["role"] == "user"
    if messages and prepare:
        prompt = messages[-1]["content"]
        local = direct_reply(prompt)
        if continuing and local is None:
            # A combined fragment may answer a clock query, but never trigger an exit.
            combined = direct_reply(messages[-2]["content"].rstrip("，。,. ") + prompt)
            if combined and combined.action == "reply":
                local = Decision("reply", combined.reply, prompt)
        if local:
            if local.action == "reply":
                await emit("回答 · " + local.reply, local.reply)
            return local
    # Context-based word substitutions never select actions or change the archive.
    corrected = False
    if messages and prepare:
        fixed = polish.in_context(messages)
        corrected = fixed != prompt
        if corrected:
            messages[-1] = dict(role="user", content=fixed)
    if daily and messages and not continuing:
        answer = await daily(messages[-1]["content"], text)
        if answer:
            return answer
    if assistant is not None and not continuing and not corrected:
        return await assistant(client, messages, text)
    if not messages:
        return
    # Re-evaluate fragments as conversation only. Do not replay pending tool actions.
    from conversation import VOICE_FORMAT
    instructions = SYSTEM + (polish.VOICE_EDIT + VOICE_FORMAT if prepare else "")
    if continuing:
        instructions += ("\n最后两条用户消息分别是未完成的前半句和新转写。连起来理解，"
                         "若后一句明确改口或另问，按新问题回答。仍没说完就用 wait。"
                         "涉及操作请用户完整重述，不得声称已执行。\n当前时间 " +
                         datetime.datetime.now().astimezone().isoformat(timespec="seconds"))
    payload = {"model": "deepseek-flash", "max_tokens": 1024 if prepare else 256, "thinking": {"type": "disabled"},
               "response_format": {"type": "json_object"},
               "messages": [{"role": "system", "content": instructions}, *messages]}
    decision = await skills80.completion(client, key, payload, usage, token_counts,
                                         lambda choice: Decision.parse(choice, messages[-1]["content"]),
                                         voice=prepare is not None)
    if decision.action == "reply":
        await deliver_reply(emit, decision)
    return decision


class Lab:
    def __init__(self, root, key=None, archive=None, meter=None, memory=None, personal=False):
        self.phone = TrustedPhone(root) if personal else None
        from reminder_receipts import Receipts as AlarmReceipts
        self.alarm_receipts = AlarmReceipts(root) if personal else None
        self.relay_address = None
        self.opus = None
        self.memory = memory
        self.desk = skills80.Desk(root, memory, audit=None)
        self.secretary = None
        self.agent = None
        self.release = None
        self.wechat = WechatBroadcast(os.environ.get("SECRETARY_WECHAT_ADAPTER"))
        self.updating = False
        self.lan_ready = False
        self.operations = collections.Counter()
        self.totals = collections.Counter()
        self.text_busy = False
        self.cloud_sessions = 0
        self.sync_busy = False
        self.recovering = False
        self.sync_counts = collections.Counter()
        self.memory_audit_path = None
        self.root = root
        self.pages = reading_pages.Pages(root)
        self.voice_usage = VoiceUsage(root)
        self.meter = meter
        self.services = None
        self.model = None
        self.use_audio = True
        self.archive = archive
        self.archive_index_dir = None
        self.snapshot_dir = None
        self.relations_dir = None
        self.mcp_export_dir = None
        self.portable_dir = None
        self.restore_dir = None
        self.mcp_audit_path = None
        self.day = DayBook(archive.path, self.phone.file) if self.phone and archive else None
        self.research = Research(self) if self.phone else None
        self.connection = None
        self.key = key
        self.host = (root / "assets/host").read_text().strip()
        self.network = ipaddress.ip_network(self.host + "/24", strict=False)
        self.pin = f"{secrets.randbelow(1000000):06d}"
        self.download = secrets.token_urlsafe(16)
        self.started = time.monotonic()
        self.failures = collections.deque()
        self.listening_idle = False
        self.voice_snapshot = voice_turn.Snapshot()
        self.busy = self.enrolling = False
        self.headset_link = None
        self.events = collections.deque(maxlen=60)
        self.metrics = {}
        self.stop = asyncio.Event()
        self.index_jobs = set()
        self.index_slots = asyncio.Semaphore(2)
        self.note("等待手机接入")

    def note(self, msg):
        entry = datetime.datetime.now().strftime("%m-%d %H:%M:%S") + "  " + msg
        self.events.appendleft(entry)
        with (self.root / "events.log").open("a", encoding="utf-8") as stream:
            stream.write(entry + "\n")

    def enqueue_index(self, mode, row, text, stamp, review=None):
        # The computer owns these jobs. A new wake, chat exit or reconnect does not
        # cancel already authorized work. No old audio or entire journals are replayed.
        if (mode not in (b"assist-ai/3", b"assist-both/3") or not self.day
                or row.title == "未提取" or self.stop.is_set()):
            return
        if len(self.index_jobs) >= 26:
            self.note("日记整理队列已满，保留本地索引")
            return
        epoch = self.phone.generation
        queued = time.monotonic()
        previous = getattr(self, "_pending_annotation", None)

        async def run():
            self.cloud_session(True)
            try:
                grounded = text
                if review is not None:
                    value, grounded = await asyncio.shield(review)
                    if value not in ("memory", "recap"):
                        return
                async with self.index_slots:
                    if self.phone.generation != epoch or time.monotonic()-queued > 120:
                        return
                    timeout = aiohttp.ClientTimeout(total=20, connect=5)
                    async with aiohttp.ClientSession(timeout=timeout, trust_env=False) as client:
                        enabled = getattr(getattr(self, "research", None), "archive_rag", False)
                        info = await skills80.organize(client, self.key, grounded, self.usage, token_counts,
                                                       stamp if enabled else None)
                    # Allow concurrent inference but commit annotations in capture order.
                    if enabled and previous and not previous.done():
                        await asyncio.wait({previous})
                    if info and self.phone.generation == epoch:
                        # S4: apply the late AI annotation only when it is grounded
                        # in the original text and does not override a later human
                        # plan.  The guard returns counts/reason only.
                        try:
                            result = await asyncio.to_thread(self.day.annotate_guarded, stamp, row.uid, info[:3])
                            if (enabled and len(info) == 4 and result.get("applied")
                                    and (review is None or value == "memory")
                                    and self.phone.generation == epoch):
                                index = DiaryIndex(self.day, owner_id(self.phone))
                                await asyncio.to_thread(index.append, stamp, row.uid, text,
                                                        plans=info[3], ambient=True)
                            if isinstance(result, dict) and result.get("reason") not in (None, "applied"):
                                self.note("日记整理被 S4 校验拒绝 · " + str(result.get("reason")))
                        except Exception:
                            self.note("日记整理未通过校验，保留本地索引")
            except Exception:
                self.note("日记整理未完成，保留本地索引")
            finally:
                self.cloud_session(False)

        job = asyncio.create_task(run())
        self._pending_annotation = job
        self.index_jobs.add(job)
        job.add_done_callback(self.index_jobs.discard)

    def cloud_session(self, start):
        if start:
            self.cloud_sessions += 1
            if self.cloud_sessions == 1:
                self.usage("start")
        else:
            self.cloud_sessions -= 1
            if not self.cloud_sessions:
                self.usage("end")

    def usage(self, kind, value=None):
        if kind == "asr":
            self.metrics["asr_ms"] += value
            self.totals["asr_ms"] += value
        elif kind == "flash":
            self.totals["requests"] += 1
            if value is None:
                self.totals["missing_usage"] += 1
            else:
                hit, miss, output = value
                self.totals.update(input=hit+miss, cached=hit, output=output)
        if self.meter:
            try:
                self.meter(kind, value)
            except Exception:
                self.note("用量记录失败，不影响收音")

    def diagnostics(self):
        def probe(store):
            try:
                return bool(store and store.probe())
            except Exception:
                return False

        try:
            chat = Conversation()
            chat.activate(1)
            dialogue_ready = chat.ticket(2) is not None and chat.tick(2+chat.WINDOW)
        except Exception:
            dialogue_ready = False
        return dict(opus=self.opus is not None, assistant=True, drafts=bool(self.desk.folder), archive=probe(self.archive), memory=probe(self.memory),
                    archive_enabled=bool(self.archive), memory_enabled=bool(self.memory),
                    library=self.secretary is not None, cloud=bool(self.key), dialogue=dialogue_ready, wake=ADDRESS,
                    audio=bool(self.model and self.use_audio))

    async def record_plan(self, task, raw, stamp, row):
        if not row or not self.day or not self.research or not self.research.archive_rag:
            return web_answer.result("没有可核对的日记原话，未修改日程或提醒。")
        try:
            index = DiaryIndex(self.day, owner_id(self.phone))
            import reminder_plan
            if task["action"] == "event_alarm":
                if task.get("route"):
                    import travel_time
                    eta = await travel_time.estimate(self.root,owner_id(self.phone),task["route"])
                    task = dict(task,lead=task["prep"]+max(eta,task["travel"]),traffic=eta)
                request = await asyncio.to_thread(reminder_plan.link, index, stamp, row, raw, task)
                return await self.run_task(request)
            text = await asyncio.to_thread(index.append, stamp, row.uid, raw, plans=task["changes"])
            self.operations["schedule"] += 1
            reply = web_answer.result(text, f"[voice/{row.uid} · {stamp:%Y-%m-%d %H:%M:%S}]")
            changes = await asyncio.to_thread(reminder_plan.patches, index, uid=row.uid)
            if changes:
                reply["revisions"] = changes
            return reply
        except Exception:
            self.note("日程标注未完成")
            return web_answer.result("这次日程没有核对成功，请确认原事项和日期。没有设置提醒。")

    async def record_fact(self, decision, text, stamp, row):
        """Unify active text and voice notes, and stop ambiguous writes on both ends."""
        if not row or not decision.get("fact") or decision.get("ambient"):
            return None
        index = DiaryIndex(self.day, owner_id(self.phone))
        def store():
            with index.day.lock:
                if index.needs_identity(decision["fact"], decision.get("correction", False)):
                    return False
                index.append(stamp, row.uid, text, fact=decision["fact"])
                return True
        if not await asyncio.to_thread(store):
            return web_answer.result("这个姓名有歧义。请补充部门或身份，或明确更正原关系。原记忆没有改动。")
        return None

    async def run_task(self, task, *, refs=None, current_voice=""):
        if task["action"] in ("schedule", "event_alarm"):
            return web_answer.result("没有对应的日记记录，未修改日程。")
        if task["action"] == "archive":
            # S2: the model decided this is a question about the user's own
            # records and gave a free-form query.  Answer locally (archive,
            # documents) — no network, no extra model call.  Results are marked
            # private so the phone only shows them when unlocked.
            reply = None
            if self.research is not None:
                try:
                    options = {}
                    if "view" in task:
                        from archive_request import filters
                        options["scope"] = filters(task)
                        if current_voice and task["view"] == "speech":
                            options["scope"]["exclude_uid"] = current_voice
                    if refs is not None:
                        options["refs"] = refs
                    reply = await asyncio.to_thread(
                        self.research.local_lookup, str(task.get("query", "")),
                        datetime.datetime.now(), **options)
                except Exception:
                    reply = None
            if reply is None:
                reply = {"action": "result", "private": True,
                         "text": "在获准的本地资料里没有查到可核对的记录，不能据此推测。",
                         "sources": ""}
            self.operations["archive"] += 1
            audit = getattr(getattr(self, "desk", None), "audit", None)
            if audit is not None:
                try:
                    audit.record("archive", "result", reason="local_search")
                except Exception:
                    self.note("工具审计写入失败，已继续")
            return present(reply,task.get("focus") or task.get("query",""),task.get("view",""))
        if task["action"] == "personal" and self.secretary:
            result = await self.secretary.mobile(task, self.desk)
        else:
            result = await self.desk.execute(task)
        self.operations[task["action"]] += 1
        # S13: phone-executed intents (remember/recall/remind/phone/agenda) are
        # delegated to the handset.  Record that delegation as metadata only;
        # calculate/storage/draft are already audited inside Desk.execute.
        if task["action"] in ("phone", "remember", "recall", "remind", "alarm_control", "agenda"):
            if task["action"] == "remind" and getattr(self, "alarm_receipts", None):
                try:
                    result = dict(result, delivery=self.alarm_receipts.issue(owner_id(self.phone)))
                except Exception:
                    self.note("提醒回执记录不可用")
            audit = getattr(getattr(self, "desk", None), "audit", None)
            if audit is not None:
                try:
                    audit.record(task["action"], "result", reason="delegated_to_phone",
                                 ticket=result.get("delivery") if task["action"]=="remind" else None)
                except Exception:
                    self.note("工具审计写入失败，已继续交给手机")
        return result

    async def text_session(self, reader, writer, mode):
        confirm = mode == b"confirm/1"
        if not confirm and not self.key:
            writer.write(b"NO_KEY\n")
            return
        if not confirm and self.text_busy:
            writer.write(b"BUSY\n")
            return
        if not confirm:
            self.text_busy = True
        try:
            writer.write(b"READY " + mode + b"\n")
            await writer.drain()
            line = await asyncio.wait_for(reader.readline(), 8)
            if not line.endswith(b"\n") or len(line) > 4096:
                raise ValueError()
            data = json.loads(line.decode("utf8"), object_pairs_hook=skills80.unique)
            if type(data) is not dict:
                raise ValueError()
            if confirm:
                if set(data) != {"ticket"} or not re.fullmatch("[a-f0-9]{48}", data["ticket"]):
                    raise ValueError()
                code = await self.desk.confirm(data["ticket"])
                writer.write((code+"\n").encode())
                return
            if set(data) != {"text"}:
                raise ValueError()
            prompt = skills80.short(data["text"], 500)
            recalled = await asyncio.to_thread(speaker_memory.recall, self, prompt)
            if recalled:
                writer.write((json.dumps(present(recalled,prompt),ensure_ascii=False)+"\n").encode())
                return
            if (self.research and getattr(self.research, "long_memory", False)
                    and self.research.archive_rag and not lookup_plan(prompt)):
                local = await asyncio.to_thread(self.research.memory_basis, prompt, datetime.datetime.now(),
                                                follow=True, typed=True)
                if local:
                    writer.write((json.dumps(present(local, prompt), ensure_ascii=False)+"\n").encode())
                    return
            self.cloud_session(True)
            try:
                async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20, connect=5), trust_env=False) as client:
                    explicit = lookup_plan(prompt) if self.research and self.research.archive_rag else None
                    if explicit and explicit.kind == "clarify":
                        reply = web_answer.result(explicit.query)
                        writer.write((json.dumps(reply,ensure_ascii=False)+"\n").encode())
                        return
                    if mode==b"ask/1" or (explicit and explicit.kind == "local"):
                        # A signed read-only question never falls through to the tool dispatcher.
                        reply,_ = await self.research.answer(client,prompt,datetime.datetime.now(),
                                                             token_counts,typed=True)
                        reply = present(reply,prompt)
                        writer.write((json.dumps(reply,ensure_ascii=False)+"\n").encode())
                        return
                    request_time = datetime.datetime.now()
                    result = await skills80.reason(client, self.key,
                        [{"role": "user", "content": prompt}], False, self.usage, token_counts,
                        personal=self.secretary is not None, archive=bool(self.research and self.research.archive_rag),
                        stamp=request_time, mentions_fact=getattr(self.research, "mentions_fact", None),
                        project_count=getattr(self.research, "project_count", None))
            finally:
                self.cloud_session(False)
            if isinstance(result, Decision):
                task = dict(action="result", text=result.reply or "没有需要执行的操作")
            elif result["action"] in ("schedule","event_alarm") and self.day and self.research and self.research.archive_rag:
                row = await asyncio.to_thread(self.day.record, prompt, prompt, True, request_time, annotated=True)
                task = await self.record_plan(result, prompt, request_time, row)
            elif (result["action"] == "remember" and result.get("fact") and self.day
                  and self.research and self.research.archive_rag):
                row = await asyncio.to_thread(self.day.record, prompt, prompt, True, request_time, annotated=True)
                blocked = await self.record_fact(result, prompt, request_time, row)
                task = blocked or await self.run_task(result)
            else:
                task = await self.run_task(result)
            writer.write((json.dumps(present(task,prompt), ensure_ascii=False)+"\n").encode())
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            self.note("文字请求失败 · " + cloud_link.diagnostic(err))
            message = cloud_link.failure(err, "文字请求").replace("语音服务", "问答服务")
            writer.write((json.dumps(dict(action="result", text=message)) + "\n").encode())
        except Exception:
            writer.write(b"UNCONFIRMED\n")
        finally:
            if not confirm:
                self.text_busy = False

    async def memory_session(self, reader, writer):
        from memory_store import validate
        if not self.memory:
            writer.write(b"DISABLED\n")
            return
        if self.sync_busy:
            writer.write(b"BUSY\n")
            return
        self.sync_busy = True
        try:
            writer.write(b"READY memory/1\n")
            await writer.drain()
            line = await asyncio.wait_for(reader.readline(), 8)
            if not line.endswith(b"\n") or len(line) > 4096:
                raise ValueError()
            item = validate(json.loads(line.decode("utf8"), object_pairs_hook=skills80.unique))
            if self.phone:
                code = await asyncio.to_thread(self.memory.save, item, owner_id(self.phone))
            else:
                code = await asyncio.to_thread(self.memory.save, item)
            self.sync_counts[code] += 1
            self.note("记忆同步 · " + {"SAVED": "新增", "UPDATED": "更新", "EXISTS": "已存在",
                      "CONFLICT": "版本冲突", "DELETED": "此编号已删除"}[code])
            writer.write(f"{code} {item['id']} {item['revision']}\n".encode())
        except (ValueError, RecursionError, asyncio.TimeoutError):
            writer.write(b"INVALID\n")
        except Exception:
            writer.write(b"STORAGE\n")
        finally:
            self.sync_busy = False

    async def document_admin_session(self, reader, writer, mode):
        """Signed phone-side list of the PC's extracted documents for this owner.

        Only titles/page counts/dates are returned (no page text).  Documents
        live per owner under ``--document-dir``; no directory configured means
        DISABLED.
        """
        if mode != b"document-list/1":
            writer.write(b"INVALID\n")
            return
        owner = owner_id(self.phone) if self.phone else None
        if not owner:
            writer.write(b"NO_OWNER\n")
            return
        directory = getattr(getattr(self, "research", None), "document_dir", None)
        if not directory:
            writer.write(b"DISABLED\n")
            await writer.drain()
            return
        if self.sync_busy:
            writer.write(b"BUSY\n")
            return
        self.sync_busy = True
        try:
            writer.write(b"READY " + mode + b"\n")
            await writer.drain()
            line = await asyncio.wait_for(reader.readline(), 8)
            if not line.endswith(b"\n") or len(line) > 1024:
                raise ValueError()
            data = json.loads(line.decode("utf8"), object_pairs_hook=skills80.unique)
            if type(data) is not dict:
                raise ValueError()
            limit = data.get("limit", 50)
            if set(data) - {"limit"} or type(limit) is not int or not 1 <= limit <= 200:
                raise ValueError()
            from document_source import list_documents
            info = await asyncio.to_thread(list_documents, directory, owner, limit=limit)
            writer.write((json.dumps({"ok": True, **info}, ensure_ascii=False) + "\n").encode())
        except (ValueError, RecursionError, asyncio.TimeoutError):
            writer.write(b"INVALID\n")
        except Exception:
            writer.write(b"STORAGE\n")
        finally:
            self.sync_busy = False

    async def memory_admin_session(self, reader, writer, mode):
        """Signed phone-side management of the PC's copies of memory (S6).

        list returns the current owner's items; correct creates a new revision
        and forget tombstones the item.  Owner is always the currently paired
        phone; an id belonging to another owner is refused by memory_governance.
        """
        from memory_governance import MemoryGovernanceError, audit, correct, forget
        from contextlib import closing

        owner = owner_id(self.phone) if self.phone else None
        if not owner:
            writer.write(b"NO_OWNER\n")
            return
        if self.sync_busy:
            writer.write(b"BUSY\n")
            return
        self.sync_busy = True
        try:
            writer.write(b"READY " + mode + b"\n")
            await writer.drain()
            line = await asyncio.wait_for(reader.readline(), 8)
            if not line.endswith(b"\n") or len(line) > 8192:
                raise ValueError()
            data = json.loads(line.decode("utf8"), object_pairs_hook=skills80.unique)
            if type(data) is not dict:
                raise ValueError()
            if mode == b"memory-list/1":
                limit = data.get("limit", 50)
                if set(data) - {"limit"} or type(limit) is not int or not 1 <= limit <= 200:
                    raise ValueError()
                items = await asyncio.to_thread(self.memory.scoped, owner, limit)
                out = [dict(id=i["id"], text=i["text"], source=i["source"], revision=i["revision"],
                            confirmed=i["confirmed"]) for i in items]
                writer.write((json.dumps({"ok": True, "items": out}, ensure_ascii=False) + "\n").encode())
                return
            item_id = data.get("id")
            if type(item_id) is not str or not re.fullmatch(r"[a-f0-9]{32}", item_id):
                raise ValueError()
            audit_path = getattr(self, "memory_audit_path", None)
            if mode == b"memory-correct/1":
                if set(data) != {"id", "text"} or type(data["text"]) is not str:
                    raise ValueError()
                text = data["text"].strip()
                if not text or len(text.encode("utf-16-le")) > 1000:
                    raise ValueError()
                new_item = await asyncio.to_thread(correct, self.memory, item_id, text, owner=owner)
                if audit_path:
                    await asyncio.to_thread(audit, self.memory, audit_path, "correct", item_id, owner=owner)
                self.note("记忆管理 · 已更正")
                writer.write((json.dumps({"ok": True, "item": new_item}, ensure_ascii=False) + "\n").encode())
                return
            if mode == b"memory-forget/1":
                if set(data) != {"id"}:
                    raise ValueError()
                await asyncio.to_thread(forget, self.memory, item_id, owner=owner)
                if audit_path:
                    await asyncio.to_thread(audit, self.memory, audit_path, "forget", item_id, owner=owner)
                self.note("记忆管理 · 已遗忘")
                writer.write((json.dumps({"ok": True}, ensure_ascii=False) + "\n").encode())
                return
            raise ValueError()
        except MemoryGovernanceError:
            writer.write(b"NOT_FOUND\n")
        except (ValueError, RecursionError, asyncio.TimeoutError):
            writer.write(b"INVALID\n")
        except PermissionError:
            writer.write(b"DENIED\n")
        except Exception:
            writer.write(b"STORAGE\n")
        finally:
            self.sync_busy = False

    async def queue_backup(self, path):
        if not getattr(self, "services", None):
            return
        try:
            await asyncio.to_thread(self.services.queue, path)
            self.services.wake.set()
        except Exception:
            self.services.queue_error = True
            self.note("备份排队失败，原件仍在电脑")

    async def recover_audio(self, reader, writer):
        if not self.archive or not self.opus or self.recovering:
            writer.write(b"DISABLED\n")
            await writer.drain()
            return
        self.recovering = True
        try:
            writer.write(b"READY offline/1\n")
            await writer.drain()
            header = await asyncio.wait_for(reader.readexactly(36), 8)
            clip_id = header[:32]
            size = int.from_bytes(header[32:], "big")
            if not re.fullmatch(b"[a-f0-9]{32}", clip_id) or not 10 < size <= 64210:
                raise ValueError("Invalid recovery header")
            body = await asyncio.wait_for(reader.readexactly(size), 12)
            self.voice_usage.add(36+size, offline=True)
            stamp, count = struct.unpack(">QH", body[:10])
            full = bool(count & 0x8000)
            count &= 0x7fff
            if not 1 <= count <= 50 or stamp > 253402300799000:
                raise ValueError("Invalid recovery length")
            data = asyncio.StreamReader()
            data.feed_data(body[10:])
            data.feed_eof()
            dec = self.opus.decoder()
            pcm = bytearray()
            for seq in range(1, count + 1):
                packet, _ = await dec.read(data)
                if int.from_bytes(packet[:4], "big") != seq:
                    raise ValueError("Invalid recovery sequence")
                pcm.extend(packet[4:])
            if not data.at_eof():
                raise ValueError("Extra recovery frames")
            await asyncio.to_thread(self.archive.recover, clip_id.decode(), wav_bytes(pcm), stamp)
            if full:
                await self.queue_backup(self.archive.path / "offline" / (clip_id.decode() + ".s80"))
            writer.write(b"SAVED " + clip_id + b"\n")
            await writer.drain()
        finally:
            self.recovering = False

    async def accept_relay(self, reader, writer):
        await self.accept(reader, writer, relay=True)

    async def accept(self, reader, writer, relay=False):
        owns = False
        try:
            peer = ipaddress.ip_address(writer.get_extra_info("peername")[0])
            if relay:
                if not (peer.is_loopback and self.phone and self.relay_address):
                    return
            elif peer not in self.network:
                return
            now = time.monotonic()
            while self.failures and self.failures[0] < now - 60:
                self.failures.popleft()
            auth = await asyncio.wait_for(reader.readline(), 5)
            if len(self.failures) >= 5:
                writer.write(b"WAIT\n")
                return
            if not auth:
                return  # Startup TLS probe, no credentials or session.
            pin, _, mode = auth.strip().partition(b" ")
            if self.phone:
                allowed = pin == b"device/1" and await self.phone.verify(
                    mode, reader, writer, allow_first=self.relay_address is None, relay=relay)
            else:
                allowed = hmac.compare_digest(pin, self.pin.encode())
            if not allowed:
                self.failures.append(time.monotonic())
                writer.write(b"FAIL\n")
                await writer.drain()
                return
            if self.phone and mode.startswith(b"join/1/"):
                writer.write(b"LINKED\n")
                await writer.drain()
                return
            if self.phone and mode == b"headset/1":
                writer.write(b"OFF\n")  # Legacy single-question client must update.
                await writer.drain()
                return
            if self.phone and mode == b"wechat/1":
                generation = self.phone.generation
                await self.wechat.accept(reader, writer, lambda: (
                    generation == self.phone.generation and not self.stop.is_set()
                    and not self.metrics.get("chat_active") and not self.metrics.get("chat_busy")))
                return
            if self.phone and mode == b"alarm-revisions/1":
                import reminder_plan
                owner, generation = owner_id(self.phone), self.phone.generation
                writer.write(b"READY alarm-revisions/1\n")
                await writer.drain()
                ids = json.loads(await asyncio.wait_for(reader.readline(),6))
                if (self.day and isinstance(ids,dict) and 0 < len(ids) <= 48
                        and all(len(i)==32 and isinstance(v,str) and len(v) in (0,32) for i,v in ids.items())):
                    data = await asyncio.to_thread(reminder_plan.patches, DiaryIndex(self.day,owner), ids)
                    import travel_time
                    for patch in data:
                        route = ids[patch["series"]]
                        if route and time.time()*1000 < patch["event"] <= (time.time()+86400)*1000:
                            patch["traffic"] = await travel_time.estimate(self.root,owner,route)
                            patch["route"] = route
                    if generation == self.phone.generation and owner == owner_id(self.phone):
                        writer.write((json.dumps(data)+"\n").encode())
                        await writer.drain()
                return
            if self.phone and mode == b"alarm-ack/1":
                owner = owner_id(self.phone)
                generation = self.phone.generation
                writer.write(b"READY alarm-ack/1\n")
                await writer.drain()
                packet = await asyncio.wait_for(reader.readline(), 6)
                if generation == self.phone.generation and owner == owner_id(self.phone):
                    writer.write(self.alarm_receipts.accept(owner, packet, self.desk.audit))
                    await writer.drain()
                return
            if self.phone and mode in (b"headset-link/1", b"headset-check/1"):
                import headset_link
                await headset_link.serve(self, reader, writer, mode == b"headset-check/1")
                return
            if self.phone and mode == b"update/1":
                if self.release and not self.updating and not self.stop.is_set():
                    self.updating = True
                    try:
                        await asyncio.wait_for(app_update.send(self.root, self.release, reader, writer), 240)
                    finally:
                        self.updating = False
                return
            if self.phone and mode == b"agent/1":
                if self.agent:
                    page_owner = owner_id(self.phone)
                    def read_page(token):
                        if self.phone and owner_id(self.phone) == page_owner:
                            return self.pages.get(page_owner, token)
                        return {"error": True}
                    await self.agent.session(reader, writer, read_page)
                    await writer.drain()
                return
            if self.phone and mode in speaker_live.MODES:
                await speaker_live.session(self, mode, reader, writer)
                return
            if self.phone and mode == b"status/1":
                info = {"wake": ADDRESS}
                if self.release:
                    info["update"] = self.release
                writer.write((json.dumps(info) + "\n").encode())
                await writer.drain()
                return
            if mode == b"document-list/1":
                if not self.phone:
                    return
                await self.document_admin_session(reader, writer, mode)
                await writer.drain()
                return
            if mode in (b"memory-list/1", b"memory-correct/1", b"memory-forget/1"):
                if not self.memory:
                    writer.write(b"DISABLED\n")
                    await writer.drain()
                    return
                await self.memory_admin_session(reader, writer, mode)
                return
            if mode in (b"memory/1", b"check/1", b"text/1", b"confirm/1", b"ask/1"):
                if mode==b"ask/1" and not self.phone:
                    return
                if mode in (b"text/1", b"confirm/1", b"ask/1"):
                    await self.text_session(reader, writer, mode)
                elif mode == b"memory/1":
                    await self.memory_session(reader, writer)
                else:
                    status = await asyncio.to_thread(self.diagnostics)
                    if self.phone and self.release:
                        status["update"] = self.release
                    writer.write((json.dumps(status) + "\n").encode())
                await writer.drain()
                return
            if mode == b"offline/1" and self.phone:
                await self.recover_audio(reader, writer)
                return
            decoder = None
            quiet = mode.startswith(b"quiet1/")
            if quiet or mode.startswith(b"opus1/"):
                mode = mode.split(b"/", 1)[1]
                if not self.phone or mode not in VOICE_MODES or not self.opus:
                    writer.write(b"NO_CODEC\n")
                    await writer.drain()
                    return
                decoder = QuietDecoder(self.opus) if quiet else self.opus.decoder()
            if not self.phone and (mode in DAY_MODES or mode in (b"assist/2", b"assist-auto/2", b"talk/2")):
                return
            assistant_mode = mode if mode in DAY_MODES or mode in (b"assist/1", b"assist-auto/1", b"assist/2", b"assist-auto/2", b"talk/2") else None
            if assistant_mode in (b"assist-full/3", b"assist-full/4") and not self.archive:
                writer.write(b"NO_ARCHIVE\n")
                return
            if assistant_mode == b"talk/2":
                mode = b"cloud-barge-chat"
            elif assistant_mode:
                mode = b"auto-cloud-barge-chat"
            multi = mode in (b"cloud-barge-chat", b"record-cloud-barge-chat", b"auto-cloud-barge-chat")
            if multi:
                mode = mode.removesuffix(b"-chat")
                if mode == b"auto-cloud-barge":
                    mode = b"record-cloud-barge" if self.archive else b"cloud-barge"
            barge = mode in (b"cloud-barge", b"record-cloud-barge")
            if barge:
                mode = mode.removesuffix(b"-barge")
            if mode not in [b"local", b"cloud", b"record", b"record-cloud"]:
                self.failures.append(time.monotonic())
                writer.write(b"FAIL\n")
                return
            if self.busy or getattr(self, "enrolling", False):
                writer.write(b"BUSY\n")
                return
            record = mode in (b"record", b"record-cloud")
            if record and not self.archive:
                writer.write(b"NO_ARCHIVE\n")
                return
            cloud = mode in (b"cloud", b"record-cloud")
            if cloud and not self.key:
                writer.write(b"NO_KEY\n")
                return
            self.busy = owns = True
            self.connection = writer
            started = time.monotonic()
            self.metrics = dict(frames=0, segments=0, lost=0, db=-96, gap_ms=0, replies=0, saved=0, asr_ms=0,
                                voice_status="等待说话", voice_error="")
            if cloud:
                self.cloud_session(True)
            source = "电脑自测" if str(peer) == self.host else "局域网终端"
            self.note(source + "已连接 · " + ("云端转写" if cloud else "仅局域网") +
                      (" · 电脑加密记录" if record else " · 不存录音"))
            writer.write((b"OK record\n" if record else b"OK cloud\n") if multi else b"OK\n")
            await writer.drain()
            await self.stream(reader, writer, cloud, started, record, barge, multi, assistant_mode, decoder)
        except (ValueError, OSError, asyncio.IncompleteReadError, asyncio.TimeoutError):
            pass
        finally:
            if owns:
                self.voice_usage.flush()
                self.metrics.update(chat_active=False, chat_busy=False, voice_status="本轮已结束")
                self.busy = False
                self.connection = None
                if cloud:
                    self.cloud_session(False)
                self.note(("本轮结束 · %.1f 秒 · " % (time.monotonic() - started)) +
                          ("%(frames)d 帧 · 缺 %(lost)d 帧 · %(segments)d 段 · "
                           "最大帧间隔 %(gap_ms)d ms · 回答 %(replies)d 次 · 保存 %(saved)d 段" % self.metrics))
            writer.close()

    async def stream(self, reader, writer, cloud, started, record=False, barge=False, multi=False,
                     assistant_mode=None, decoder=None):
        research = self.research if assistant_mode in RESEARCH_MODES else None
        if assistant_mode in RESEARCH_MODES:
            assistant_mode = assistant_mode[:-1]+b"3"
        full = assistant_mode == b"assist-full/3"
        if full:
            assistant_mode = b"assist-both/3"
        day = self.day if assistant_mode in DAY_MODES and record else None
        review_session = (information_value.Session(self, token_counts)
                          if day and assistant_mode in (b"assist-both/3", b"assist-ai/3", b"assist-auto/3")
                          else None)
        captions = assistant_mode in DAY_MODES or assistant_mode in (b"assist/2", b"assist-auto/2", b"talk/2")
        sparse = isinstance(decoder, QuietDecoder)
        self.metrics.update(silent=0, local_wakes=0, codec="Opus" if decoder else "PCM", audio_bytes=0)
        queue = asyncio.Queue(maxsize=12 if captions else 3)
        detector = Segmenter(sensitive=sparse and captions)
        previous = None
        last = 0
        duration = DAY if record else SHORT_SESSION
        last_turn = pending = None
        expires = pending_until = 0
        generation = 0
        chat = Conversation() if multi else None
        voice_owner = owner_id(self.phone) if self.phone and chat and assistant_mode else None
        voice_dir = getattr(self.research, "document_dir", None)
        clock_file = voice_turn.preference(voice_dir, voice_owner) if voice_owner and voice_dir else None
        processing = False
        quiet_since = time.monotonic()
        receipts = Receipts(self)
        local_hit = False
        kws = None
        if chat and self.model and self.use_audio:
            kws = self.model.headset_session() if self.headset_link else self.model.session()
        if chat:
            self.metrics["wake_word"] = ADDRESS
            self.note("唤醒路径 · " + ("声音优先 + " if kws else "") +
                      ("完整读音" if SYLLABLES else "逐字转写"))
        onset = None
        clip_generation = 0

        async def archive_clip(clip):
            try:
                path = await asyncio.to_thread(self.archive.save, wav_bytes(clip))
            except Exception as error:
                self.note("电脑存储失败，停止本轮，请检查权限与剩余空间")
                raise OSError("Archive unavailable") from error
            if full:
                await self.queue_backup(path)
            self.metrics["saved"] += 1
            return path

        def announce(clip_id, source, ms):
            msg = receipts.wake(clip_id, source, ms)
            if msg:
                if voice_owner:
                    msg["voice_token"] = self.voice_snapshot.start(voice_owner)
                self.metrics.update(voice_status="已唤醒", voice_error="")
                writer.write((json.dumps(msg, ensure_ascii=False) + "\n").encode())

        async def send(obj):
            if "assistant" in obj:
                obj = dict(obj, assistant=present(obj["assistant"]))
            writer.write((json.dumps(obj, ensure_ascii=False) + "\n").encode())
            await asyncio.wait_for(writer.drain(), 3)

        live = (speaker_live.Drafts(self, send) if captions and cloud and self.phone and
                os.getenv("SECRETARY_LIVE_MODELS") else None)
        preview = asyncio.create_task(live.run()) if live else None

        async def emit(text, answer=None, *, screen="", reading=""):
            msg = {"text": text}
            if reading:
                msg["reading"] = reading
            if answer:
                from quiet_reply import brief
                msg["answer"] = answer + ("\n\n" + screen if screen else "")
                spoken = brief(answer)
                if spoken != msg["answer"]:
                    msg["brief"] = spoken
            await send(msg)
            if answer:
                self.metrics["replies"] += 1
                self.note("已下发对话回答" if multi else "已下发唤醒回答")

        async def progress(stage, title, transcript="", error=False, audible=False, clip_id=None):
            self.metrics.update(voice_status=title, voice_error=title if error else "")
            event = {"text": title, "voice_stage": stage}
            if clip_id is not None:
                event["clip_id"] = clip_id
            if transcript:
                event["transcript"] = transcript
            if audible:
                # Older handsets render only answers. Keep errors out of reply counters.
                event["answer"] = title
            await send(event)

        source_times = None
        date_context = None
        from memory_basis import Focus
        focus = Focus()
        focus_epoch = None
        clarification = Followup()
        passive_jobs = set()

        async def ambient(client, text, epoch, number, shown, review):
            try:
                edits = [] if captions else None
                result = await skills80.reason(client, self.key, [{"role": "user", "content": text}],
                                               True, self.usage, token_counts, caption_edits=edits)
                # Key revisions to the original clip even after a subsequent phrase.
                if edits and shown == polish.light(text) and epoch == generation:
                    await send(dict(text="转写已整理", revise=edits[-1], clip_id=number))
                if isinstance(result, dict) and review_session:
                    if review is None:
                        return
                    value, quote = await asyncio.shield(review)
                    if value != "memory" or not review_session.current():
                        return
                    if quote != text:
                        # Never persist the rejected parts or ungrounded tags from a mixed utterance.
                        result = await skills80.reason(client, self.key, [{"role":"user","content":quote}],
                                                       True, self.usage, token_counts)
                if isinstance(result, dict) and epoch == generation and not chat.active:
                    await send({"assistant": await self.run_task(result)})
            except Exception:
                self.note("自动记忆筛选未完成，本段跳过")

        async def transcribe():
            nonlocal last_turn, expires, processing, generation
            aside = standalone_wake = None
            prior_generation = 0
            follow_session = voice_turn.FollowSession()
            tasks = SpokenTasks()
            page_offers = reading_pages.Offers()
            follow_clip = None
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20, connect=5), trust_env=False) as client:
                while True:
                    clip, path, prior, turn, clip_id, confirmed, closed = await queue.get()
                    if turn != prior_generation:
                        aside = standalone_wake = follow_session.pending = None
                        tasks = SpokenTasks()
                        page_offers.pending = None
                        prior_generation = turn
                    processing = True
                    ts = time.monotonic()
                    phase = "语音转写"
                    prompted = False
                    calls = 0
                    caption = prefix = ""
                    follow_person = None
                    displayed = ""
                    speaker = await live.identify(clip, closed) if live else ""
                    if speaker != "self" or follow_clip != clip_id - 1:
                        follow_session.pending = None
                    corrected = False
                    control = False

                    def measured(kind, value):
                        nonlocal phase, calls
                        if kind == "flash":
                            calls += 1
                        self.usage(kind, value)
                        phase = "转写解析" if kind == "asr" else "回答格式校验"

                    def prepare(text):
                        nonlocal phase, prompted, caption, prefix, corrected, control, follow_person, focus_epoch, standalone_wake
                        if turn != generation:
                            return []
                        old_epoch = chat.epoch
                        at = time.monotonic()
                        # An immediately following clip can start while the first wake is
                        # still being transcribed. Only accept it for that pending turn.
                        ticket = prior
                        if (ticket is None and clip_id == receipts.last_id + 1
                                and (chat.unfinished or standalone_wake == (chat.epoch, clip_id-1))):
                            ticket = chat.ticket(at)
                        if speaker == "different":
                            return []
                        messages = chat.plan(text, ticket, at, confirmed)
                        prompted = bool(messages)
                        if not prompted and chat.active and spoken_request(text) == "":
                            standalone_wake = (chat.epoch, clip_id)
                        if semantic:
                            if focus_epoch != chat.epoch:
                                focus.subject = ""
                                focus_epoch = chat.epoch
                            # Addressed turns are observed only after classification.
                            if not (voice_owner and prompted):
                                follow_person = focus.observe(
                                    messages[-1]["content"] if prompted else polish.repair(text),
                                    stamp, asking=prompted)
                        if prompted:
                            prompt = messages[-1]["content"]
                            fixed = polish.in_context(messages)
                            corrected = fixed != prompt
                            control = (direct_reply(prompt) is not None or
                                       len(messages) >= 2 and messages[-2]["role"] == "user")
                            prefix = text[:-len(prompt)] if text.endswith(prompt) else ""
                            caption = polish.light(prefix + focus.display(fixed))
                        if chat.epoch != old_epoch and chat.active:
                            announce(clip_id, "转写", round(1000*(at-closed)))
                        phase = "对话请求"
                        return messages

                    stamp = datetime.datetime.now() - datetime.timedelta(seconds=ts-closed)

                    # The caption arrives before journaling. Reserve the same identity for both.
                    source_uid = secrets.token_hex(8) if day else None
                    journal_uid = source_uid
                    review = None

                    async def add_entry(*args, **kwargs):
                        nonlocal journal_uid, review
                        uid, journal_uid = journal_uid, None
                        # Explicit schedule actions have their own validated transaction.
                        assess = review_session is not None and not kwargs.get("annotated")
                        row = await asyncio.to_thread(day.record, *args, uid=uid, review=assess, **kwargs)
                        if assess:
                            review = review_session.add(row, args[0], stamp, speaker)
                        elif review_session and speaker != "different":
                            review_session.observe(args[0], stamp, speaker)
                        return row

                    semantic = bool(research and getattr(research, "archive_rag", False))
                    pending_diary = None

                    blocked = False
                    task_turn = False

                    async def route(messages, text):
                        nonlocal blocked, follow_person, aside, follow_clip
                        addressed = (confirmed or spoken_request(text) is not None or
                                     standalone_wake == (chat.epoch, clip_id-1))
                        background = (aside[2] if aside and aside[0] == chat.epoch and
                                      closed-aside[1] < chat.WINDOW else None)
                        aside = None
                        epoch = chat.epoch
                        def current():
                            return (turn == generation and chat.active and chat.epoch == epoch
                                    and owner_id(self.phone) == voice_owner)
                        follow_state = follow_session.state(epoch, messages)
                        pc_state = tasks.begin(epoch, clip_id, speaker) if self.agent else None

                        async def pc_task(command):
                            nonlocal task_turn
                            task_turn = True
                            return await asyncio.to_thread(tasks.handle, self.agent, voice_owner, command,
                                                           messages[-1]["content"], current)

                        async def follow(kind):
                            from proactive_research import DeepSeek
                            engine = getattr(self.agent, "proactive", None)
                            def permitted():
                                if not current() or speaker != "self" or engine is None:
                                    raise PermissionError()
                                with engine.lock:
                                    _, state = engine.load(voice_owner)
                                    if not (state["enabled"] and state.get("voice_follow") and self.research.archive_rag):
                                        raise PermissionError()
                            async def guard():
                                await asyncio.to_thread(permitted)
                            return await follow_session.handle(kind, epoch, messages, voice_owner,
                                engine, DeepSeek(self, client, guard), current)
                        previous_page = page_offers.begin(epoch, clip_id, messages, speaker, background)
                        recent = False

                        async def think():
                            nonlocal recent
                            context = await self.voice_snapshot.for_turn(voice_owner)
                            recent = reading_pages.pc_recent(context)
                            style = await voice_turn.preferred_style(clock_file, speaker)
                            if not current():
                                return "unknown", ""
                            return await voice_turn.classify(client, self.key, messages, addressed, speaker,
                                                           context, measured, token_counts, background, follow_state, pc_state, style,
                                                           offered=("asked" if page_offers.asked else "screen")
                                                           if previous_page else "")
                        async def discussion(plan):
                            return await voice_turn.discuss(client, self.key, messages, plan, measured, token_counts)

                        def reading(kind, answer):
                            def submit(topic):
                                return self.pages.start(voice_owner, topic, lambda t: reading_pages.compose(
                                    self.key, t, self.usage, token_counts))
                            return page_offers.respond(kind, answer, epoch=epoch, clip=clip_id,
                                prompt=messages[-1]["content"], previous=previous_page, recent=recent,
                                available=bool(current() and self.agent and self.key and voice_owner),
                                submit=submit)

                        decision = await voice_turn.route(messages, addressed, speaker, clock_file, think, current,
                                                          background=background, follow=follow, pc_task=pc_task,
                                                          discussion=discussion, reading=reading)
                        if not task_turn:
                            tasks.pending = tasks.last = None
                        follow_clip = clip_id
                        if not decision or not follow_session.pending or decision.reply != follow_session.pending["question"]:
                            follow_session.pending = None
                        if not current():
                            return Decision("ignore", "", text)
                        if decision is None and semantic:
                            follow_person = focus.observe(messages[-1]["content"], stamp, asking=True)
                        blocked = decision is not None and decision.action == "ignore"
                        if blocked and speaker != "different":
                            aside = (chat.epoch, closed, messages[-1]["content"])
                        if day and path and decision and not control and journal_uid:
                            # Background remarks are evidence for the opted-in diary only.
                            try:
                                passive = blocked and speaker == "self" and not addressed and review_session is not None
                                await add_entry(text, text, not passive, stamp, speech_only=not passive)
                            except Exception:
                                self.note("日记不可用，未写入明文")
                        return decision

                    async def daily(prompt, raw):
                        nonlocal source_times, pending_diary
                        if turn != generation:
                            return None
                        sources = []
                        followup = SourceTimes.followup(prompt, stamp, source_times)
                        reply = followup
                        task = None
                        if day and not reply:
                            task = await asyncio.to_thread(speaker_memory.recall, self, prompt)
                            if task:
                                reply = task["text"]
                        if research:
                            prompt = clarification.resolve(prompt, stamp)
                        lookup = None
                        if research:
                            lookup = lookup_plan(prompt) if semantic else web_answer.plan(prompt)
                        # An exact, supported local read can skip the cloud decision.
                        # The previous clip has finished journaling on this same queue.
                        if (not reply and day and semantic and not lookup and speaker != "different"
                                and getattr(research, "long_memory", False)):
                            try:
                                task = await asyncio.to_thread(research.memory_basis, prompt, stamp, follow=True)
                                if task:
                                    reply = task["text"]
                            except (OSError, ValueError):
                                task = web_answer.result("暂时无法核对原始记录。")
                                reply = task["text"]
                        if not reply and semantic and lookup and lookup.kind == "clarify":
                            task = web_answer.result(lookup.query)
                            clarification.remember(task, prompt, stamp)
                            reply = task["text"]
                        if not reply and day and not semantic and (
                                not lookup or lookup.kind=="local" and
                                not web_answer.LOCAL.match(prompt)):
                            try:
                                reply = await asyncio.to_thread(day.answer, prompt, stamp, sources)
                            except Exception:
                                self.note("日记暂时无法读取")
                        if not reply and lookup and turn==generation:
                            self.metrics.update(voice_status="正在核对资料",voice_error="")
                            try:
                                task,ref = await research.answer(client,prompt,stamp,token_counts,
                                                                 live=lambda:turn==generation)
                                if ref:
                                    sources.append(ref)
                            except Exception:
                                task=web_answer.result("暂时无法核实资料，请稍后再试。")
                            if not task and lookup.kind == "local":
                                task = web_answer.result("本地没有可核对的记录。")
                            if task:
                                if turn==generation:
                                    clarification.remember(task,prompt,stamp)
                                reply=task["text"]
                        if day and semantic and not reply and not lookup and not corrected:
                            # Do not index the question as its own evidence while the model decides.
                            pending_diary = (raw, prompt)
                        elif day:
                            try:
                                row = await add_entry(raw, prompt, True, stamp,
                                                              speech_only=bool(reply or lookup))
                                if not reply and not lookup:
                                    reply = day.confirm(row, prompt)
                                    if reply:
                                        sources.append(SourceTimes.from_rows(stamp.date(), [row], stamp))
                            except Exception:
                                self.note("日记不可用，未写入明文")
                        if turn != generation:
                            return None
                        if not followup:
                            source_times = sources[0] if reply and sources else None
                        if not reply:
                            return None
                        self.metrics["replies"] += 1
                        self.metrics.update(voice_status="已在本机回答", voice_error="")
                        await send({"assistant": task or dict(action="result", private=True, text=reply)})
                        # Only a placeholder enters subsequent online conversations.
                        return Decision("reply", "已在本机处理。", "已核对资料" if task else prompt)

                    async def assistant(client, messages, text):
                        nonlocal phase, source_times, date_context
                        if turn != generation:
                            return None
                        if not messages:
                            if speaker != "different" and assistant_mode in (b"assist-auto/1", b"assist-auto/2", b"assist-auto/3", b"assist-both/3") and not chat.active:
                                if len(passive_jobs) < 2:
                                    job = asyncio.create_task(ambient(client, text, turn, clip_id, displayed, review))
                                    passive_jobs.add(job)
                                    job.add_done_callback(passive_jobs.discard)
                                else:
                                    self.note("记忆筛选繁忙，本段跳过")
                            return None
                        phase = "秘书意图"
                        decision = None
                        confirmation = None
                        row = None
                        try:
                            decision = await skills80.reason(client, self.key, messages, False, measured, token_counts,
                                                             personal=self.secretary is not None, voice=True,
                                                             archive=semantic, stamp=stamp,
                                                             mentions_fact=getattr(research, "mentions_fact", None),
                                                             project_count=getattr(research, "project_count", None),
                                                             date_context=(date_context[1] if date_context and
                                                                           date_context[0] == chat.epoch else ""))
                            # Refine only an ordinary reply or an unscoped factual read.
                            # Never use a caption correction to select a write or remote action.
                            if follow_person and (
                                    isinstance(decision, dict) and decision.get("action") == "archive" and
                                    decision.get("view") in (None, "facts", "search") or
                                    isinstance(decision, Decision) and decision.action == "reply"):
                                person, field = follow_person
                                if person:
                                    decision = dict(action="archive", view="facts", query=person, field=field)
                                else:
                                    decision = Decision("reply", "你指的是哪一位？", messages[-1]["content"])
                        finally:
                            if pending_diary:
                                raw, prompt = pending_diary
                                question = (decision is None or isinstance(decision, dict) and
                                            decision.get("action") in ("archive", "agenda", "recall", "personal", "phone"))
                                try:
                                    marked = isinstance(decision, dict) and (
                                        decision.get("action") in ("schedule", "event_alarm") or
                                        (decision.get("action") == "remember" and not review_session))
                                    row = await add_entry(raw, prompt, True, stamp,
                                                                  speech_only=question, annotated=marked)
                                    if isinstance(decision, Decision) and decision.action == "reply":
                                        confirmation = day.confirm(row, prompt)
                                        if confirmation:
                                            source_times = SourceTimes.from_rows(stamp.date(), [row], stamp)
                                except Exception:
                                    self.note("日记不可用，未写入明文")
                        if turn != generation:
                            return None
                        previous_date = date_context[1] if date_context and date_context[0] == chat.epoch else ""
                        date_context = (chat.epoch, diary_semantics.context(decision, previous_date))
                        if confirmation:
                            await send({"assistant": web_answer.result(confirmation)})
                            self.metrics["replies"] += 1
                            return Decision("reply", "已在本机处理。", "已核对资料")
                        if isinstance(decision, Decision):
                            if decision.action == "reply":
                                await deliver_reply(deliver, decision)
                            return decision
                        phase = "电脑工具"
                        refs = []
                        if decision["action"] in ("schedule","event_alarm"):
                            result = await self.record_plan(decision, text, stamp, row)
                        elif decision["action"] == "archive":
                            result = await self.run_task(decision, refs=refs, current_voice=row.uid if row else "")
                        else:
                            blocked = None
                            if review_session and decision["action"] == "remember":
                                value, evidence = await asyncio.shield(review) if review else ("wait", "")
                                if turn != generation or not review_session.current():
                                    return None
                                fact = decision.get("fact")
                                if value != "memory" or (fact and (fact["subject"] not in evidence
                                                                  or fact["value"] not in evidence)):
                                    blocked = web_answer.result("这条还不能确认为长期记忆，本次没有写入。")
                                else:
                                    decision = dict(decision, text=evidence)
                            if (not blocked and semantic and row and decision["action"] == "remember"
                                    and decision.get("fact") and not decision.get("ambient")):
                                try:
                                    blocked = await self.record_fact(decision, text, stamp, row)
                                except Exception:
                                    self.note("日记事实标注未完成")
                                    blocked = web_answer.result("未能核对原记忆，本次没有向手机提交更改。")
                                if turn != generation:
                                    return None
                            result = blocked or await self.run_task(decision)
                        if turn != generation:
                            return None
                        self.metrics["replies"] += 1
                        if decision["action"] in ("archive", "schedule"):
                            source_times = refs[0] if refs else None
                            self.metrics.update(voice_status="已在本机回答", voice_error="")
                            await send({"assistant": result})
                            receipt = "已核对日程。" if decision["action"] == "schedule" else "已在本机处理。"
                            return Decision("reply", receipt, messages[-1]["content"])
                        self.metrics.update(voice_status="已交给手机处理", voice_error="")
                        await send({"assistant": result})
                        # Do not send device search results, tool output or drafts in later prompts.
                        return Decision("reply", "已转交设备处理，结果以设备回执为准。", messages[-1]["content"])

                    async def deliver(text, answer=None, *, screen="", reading=""):
                        nonlocal displayed, speaker
                        if captions and text.startswith("转写 · "):
                            # Even when a later wake/cut invalidates a command, keep the speech record.
                            display = caption or polish.light(focus.display(polish.food(polish.repair(text[5:]))))
                            displayed = display
                            # Keep the old wire label for older phones. Revisions
                            # are display-only, never a command or a replay.
                            label, updates, people = speaker, [], None
                            if live:
                                try:
                                    label, updates = live.review(clip_id, closed, text[5:], speaker)
                                except Exception:
                                    self.note("本段未能复核发言人，保留转写")
                            if full and live and source_uid and live.learning and live.learning.owner == owner_id(self.phone):
                                try:
                                    label, updates, people = await asyncio.to_thread(
                                        live.learning.review, live.turns, clip_id, stamp, source_uid, text[5:], label, updates)
                                except Exception:
                                    self.note("本次声纹学习不可用，已保留原话")
                            if label.startswith(("guest_", "person_")):
                                speaker = "different"
                                focus.subject = ""
                            await send({"text": "转写完成", "spoken": text[5:], "clip_id": clip_id,
                                        "display": display, "source_uid": source_uid or "",
                                        "said_at": int(stamp.timestamp()*1000), "speaker": speaker,
                                        "speaker_display": label, "speaker_updates": updates,
                                        "speaker_book": people})
                            self.metrics.update(voice_status="已转写", voice_error="")
                        elif turn == generation:
                            if chat and text.startswith("转写 · "):
                                if prompted:
                                    await progress("thinking", "正在想怎么回答", text[5:])
                                elif chat.active:
                                    await progress("ready", "已唤醒，请说")
                                else:
                                    await emit("转写完成")
                            elif captions and text == "没有识别出文字":
                                await progress("unclear", "没听清，请再说一次", error=True, clip_id=clip_id)
                            else:
                                if answer:
                                    if review_session:
                                        review_session.reply(answer, stamp)
                                    self.metrics.update(voice_status="已回答", voice_error="")
                                await emit(text, answer, screen=screen, reading=reading)
                        if path and text.startswith("转写 · "):
                            try:
                                await asyncio.to_thread(self.archive.transcript, path, text[5:])
                                if full:
                                    await self.queue_backup(path.with_suffix(".t80"))
                            except Exception:
                                self.note("文字存储失败，录音已保留")
                        if (day and path and text.startswith("转写 · ") and
                                (control or not prompted and
                                 (confirmed or prior is not None or wake_prompt(text[5:]) is not None))):
                            try:
                                await add_entry(text[5:], text[5:], True, stamp,
                                                        speech_only=True)
                            except Exception:
                                self.note("日记不可用，未写入明文")
                        # An early wake may supersede a queued passive clip. Keep its note,
                        # but never authorize a reply or an action on that stale generation.
                        if (day and path and text.startswith("转写 · ") and not prompted and
                                not confirmed and prior is None and wake_prompt(text[5:]) is None):
                            raw = text[5:]
                            try:
                                row = await add_entry(raw, raw, False, stamp, speech_only=speaker=="different")
                                if speaker != "different":
                                    self.enqueue_index(assistant_mode, row, raw, stamp, review)
                            except Exception:
                                self.note("日记不可用，未写入明文")
                    try:
                        if chat:
                            if not captions and chat.active and turn == generation:
                                await progress("recognizing", "正在识别语音")
                            options = {"assistant": assistant} if assistant_mode and assistant_mode != b"talk/2" else {}
                            if voice_owner:
                                options["route"] = route
                            if (day and path) or research:
                                options["daily"] = daily
                            result = await deepseek(client, self.key, clip, deliver, usage=measured,
                                                    prepare=prepare, **options)
                            if result and turn == generation:
                                if blocked:
                                    self.metrics.update(voice_status="等待说话", voice_error="")
                                    continue
                                if (corrected or polish.restatement(result.prompt)) and result.action in ("wait","ignore"):
                                    result = Decision("wait", "", result.prompt, failed=True)
                                # Keep locally read titles out of later cloud prompts. Only
                                # the state flags and the user's own utterances are needed.
                                if task_turn and result.action == "reply":
                                    receipt = "电脑待办等待确认。" if tasks.pending else "电脑待办已回应，状态以清单为准。"
                                    chat.apply(Decision("reply", receipt, result.prompt), time.monotonic())
                                else:
                                    chat.apply(result, time.monotonic())
                                if captions and result.display and caption:
                                    final = polish.light(prefix + focus.display(result.display))
                                    if final != caption:
                                        await send({"text":"转写已整理", "revise":final, "clip_id":clip_id})
                                outcome = "未获得有效回答" if result.failed else {
                                    "reply":"回答", "wait":"等待补充", "ignore":"忽略", "pause":"暂停", "end":"结束"
                                }.get(result.action, "其他")
                                self.note(f"片段 {clip_id} · {outcome} · 问答请求 {calls} 次")
                                if result.action == "end":
                                    generation += 1
                                    self.note("语义判断 · 结束对话")
                                    self.metrics.update(chat.status(time.monotonic(), False))
                                    await send({"text": "已结束对话，仍在收音", "left_chat": True, "answer": "我退下了。"})
                                elif result.action == "wait":
                                    self.metrics.update(voice_status="等待补充",
                                                        voice_error="未获得有效回答" if result.failed else "")
                                elif result.action == "pause":
                                    self.note("语义判断 · 暂停播报")
                                    await emit("已暂停播报，可以继续说")
                        else:
                            result = await deepseek(client, self.key, clip, deliver, prior, self.usage)
                        if not chat and barge and result and result.action == "reply" and not prior and turn == generation:
                            last_turn = (result.prompt, result.reply)
                            expires = time.monotonic() + 60
                        self.note("云端处理完成 · %.1f 秒" % (time.monotonic()-ts))
                    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, KeyError, IndexError, TypeError,
                            RecursionError, ArithmeticError, OSError) as err:
                        self.note(f"{phase}失败 · {cloud_link.diagnostic(err)}")
                        if turn == generation:
                            message = cloud_link.failure(err, phase)
                            if phase == "回答格式校验":
                                message = "我没能回答这句话，请再说一次。"
                            await progress("error", message, error=True, clip_id=clip_id,
                                           audible=bool(chat and chat.active))
                    finally:
                        processing = False
                        del clip

        async def submit_clip(clip, now):
            nonlocal pending, local_hit
            prior, pending = pending, None
            confirmed, local_hit = local_hit, False
            if kws:
                kws.reset()
            self.metrics["segments"] += 1
            if live:
                live.closed = self.metrics["segments"]
                await send(dict(text="正在转写", transcribing=True, clip_id=live.closed))
            secs = len(clip)/32000
            label = "片段 %d · %.1f 秒" % (self.metrics["segments"], secs)
            path = await archive_clip(clip) if record else None
            if path:
                label += " · 电脑已加密保存"
            self.note(label)
            if cloud:
                if queue.full():
                    label += " · 转写拥堵，本段未上传"
                    if captions or chat and chat.active:
                        await progress("error", "转写排队已满，这段没能转写。", error=True,
                                       clip_id=self.metrics["segments"])
                else:
                    queue.put_nowait((clip, path, onset if chat else prior,
                                      clip_generation if chat else generation,
                                      self.metrics["segments"], confirmed, now))
                    label += " · 等待转写"
            await emit(label)

        worker = asyncio.create_task(transcribe()) if cloud else None
        try:
            while time.monotonic() - started < duration:
                try:
                    if decoder is not None:
                        packet, received = await asyncio.wait_for(decoder.read(reader), 6)
                    else:
                        packet = await asyncio.wait_for(reader.readexactly(4 + FRAME), 6)
                        received = len(packet)
                except asyncio.TimeoutError:
                    self.note("连续 6 秒未收到完整帧，已断开")
                    break
                now = time.monotonic()
                if previous is not None and not sparse:
                    gap = round((now - previous) * 1000)
                    self.metrics["gap_ms"] = max(self.metrics["gap_ms"], gap)
                    if gap >= 1000:
                        self.note(f"接收停顿 · {gap} ms")
                previous = now
                seq = struct.unpack(">I", packet[:4])[0]
                playing = multi and bool(seq & 0x40000000)
                leave = multi and bool(seq & 0x20000000)
                if multi:
                    if seq & 0x10000000:
                        receipts.receive(seq)
                        seq &= ~0x1ff00000
                    seq &= ~0x60000000
                cut = barge and bool(seq & 0x80000000)
                if cut:
                    seq &= 0x7fffffff
                if seq <= last or seq > duration * 10 + 500 or self.metrics["frames"] > 10*(time.monotonic()-started)+30:
                    self.note("帧序或速率异常，已断开")
                    break
                self.metrics["lost"] += seq - last - 1
                last = seq
                self.metrics["frames"] += 1
                self.metrics["audio_bytes"] += received
                self.voice_usage.add(received)
                if sparse and decoder.silent:
                    self.metrics["silent"] += 1
                if leave:
                    generation += 1
                    chat.close()
                    self.note("按键结束对话 · 等待唤醒")
                    await send({"text": "已退出对话，仍在收音", "left_chat": True})
                elif cut and chat:
                    generation += 1
                    # A cut belongs to a new utterance. Archive the previous
                    # fragment as usual, but invalidate its reply before any await.
                    if detector.frames:
                        await submit_clip(detector.finish(), now)
                    detector.before.clear()
                    detector.loud = 0
                    chat.unfinished = ""
                    chat.clarify_at = 0
                    self.note("手机已打断播报 · 连续对话")
                elif cut:
                    generation += 1
                    pending = last_turn if now <= expires else None
                    last_turn = None
                    pending_until = now + 4
                    self.note("手机已打断播报" + (" · 等待更正" if pending else " · 需重新唤醒"))
                if pending and not detector.frames and now > pending_until:
                    pending = None
                if chat and not detector.frames and not detector.loud:
                    onset = chat.ticket(now)
                    clip_generation = generation
                opening = not detector.frames
                clip = detector.feed(packet[4:], cut=cut and multi)
                if live and detector.frames and not playing:
                    live.feed(self.metrics["segments"]+1, b"".join(detector.frames) if opening else packet[4:])
                self.metrics["db"] = detector.db
                if (sparse and decoder.wake and chat and not playing and not local_hit
                        and not chat.active and not leave):
                    generation += 1
                    clip_generation = generation
                    chat.activate(now)
                    onset = chat.epoch
                    local_hit = True
                    self.metrics["local_wakes"] += 1
                    source = decoder.wake_source
                    if source != 4:
                        detector.wake()
                    field = {4: "button_wakes", 5: "keyword_wakes"}.get(source, "legacy_wakes")
                    self.metrics[field] = self.metrics.get(field, 0) + 1
                    label = {4: "手机按键", 5: "手机唤醒词"}.get(source, "手机（旧版，来源未区分）")
                    announce(self.metrics["segments"] + 1, label, 0)
                    await asyncio.wait_for(writer.drain(), 3)
                if (kws and detector.frames and not local_hit and not playing and
                        clip_generation == generation):
                    try:
                        lag = kws.feed(packet[4:], detector)
                    except Exception as exc:
                        self.note("声音检测已降级为转写 · " + type(exc).__name__)
                        kws = self.model = None
                        lag = None
                    if lag is not None:
                        # Invalidate any old answer still in the cloud. An early
                        # activation also lets the next clip get a ticket immediately.
                        generation += 1
                        clip_generation = generation
                        chat.activate(now)
                        onset = chat.epoch
                        local_hit = True
                        announce(self.metrics["segments"] + 1, "声音", lag)
                        await asyncio.wait_for(writer.drain(), 3)
                        # Notify immediately, but let the audio decide the boundary.
                        detector.wake()
                if clip:
                    await submit_clip(clip, now)
                if chat:
                    busy = processing or not queue.empty() or bool(detector.frames)
                    if busy or chat.active or playing or detector.loud or cut or leave:
                        quiet_since = now
                    self.listening_idle = bool(voice_owner and now-quiet_since >= 15)
                    if chat.tick(now, playing and not cut, busy):
                        self.note("对话超时 · 等待唤醒")
                    hint = chat.clarification(now, busy or playing or cut or detector.loud or leave)
                    if hint:
                        await emit("补充提示", hint)
                        self.metrics.update(voice_status="等待补充", voice_error="")
                    self.metrics.update(chat.status(now, busy))
                if seq == 1 or (sparse and decoder.silent and not decoder.remaining) or (self.metrics["frames"] % 5 == 0 and not (sparse and decoder.silent)):
                    await send(self.metrics)
                    if chat and self.metrics["frames"] == 1:
                        await emit(f"本轮唤醒词「{ADDRESS}」· 听到双响后再提问")
        finally:
            self.listening_idle = False
            if voice_owner:
                self.voice_snapshot = voice_turn.Snapshot()
            if preview:
                preview.cancel()
                await asyncio.gather(preview, return_exceptions=True)
            for job in passive_jobs:
                job.cancel()
            if passive_jobs:
                await asyncio.gather(*passive_jobs, return_exceptions=True)
            if worker:
                worker.cancel()
                await asyncio.gather(worker, return_exceptions=True)
            if record and detector.frames:
                await archive_clip(b"".join(detector.frames))
                self.metrics["segments"] += 1
                self.note("已保存结束前的未完片段，未上传")

    async def apk(self, request):
        if (ipaddress.ip_address(request.remote) not in self.network
                or request.path != "/" + self.download + "/Secretary.apk"
                or time.monotonic() - self.started > 3600):
            raise web.HTTPNotFound()
        self.note("电脑自检下载" if request.remote == self.host else "局域网请求下载测试包")
        return web.FileResponse(self.root / "Secretary.apk", headers={
            "Content-Type": "application/vnd.android.package-archive",
            "Cache-Control": "no-store", "Content-Disposition": 'attachment; filename="Secretary.apk"'})

    def maintenance_summary(self):
        """Read-only counts for the maintenance page; no record text is returned."""
        try:
            from maintenance import summary
            audit_path = getattr(getattr(self, "desk", None), "audit", None)
            audit_path = getattr(audit_path, "path", None)
            owner = None
            if self.phone:
                try:
                    owner = owner_id(self.phone)
                except Exception:
                    owner = None
            return summary(self, index_dir=getattr(self, "archive_index_dir", None), audit=audit_path,
                           memory_audit=getattr(self, "memory_audit_path", None),
                           document_dir=getattr(getattr(self, "research", None), "document_dir", None),
                           owner=owner, snapshot_dir=getattr(self, "snapshot_dir", None),
                           mcp_export_dir=getattr(self, "mcp_export_dir", None),
                           portable_dir=getattr(self, "portable_dir", None),
                           restore_dir=getattr(self, "restore_dir", None),
                           mcp_audit=getattr(self, "mcp_audit_path", None))
        except Exception:
            return {"error": "unavailable"}

    async def monitor(self, request):
        if request.host != "127.0.0.1:18445":
            raise web.HTTPForbidden()
        headers = {"Cache-Control": "no-store", "X-Frame-Options": "DENY",
                   "Content-Security-Policy": "default-src 'self'; img-src 'self' blob:; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'"}
        if request.path == "/reading" or request.path.startswith("/reading/"):
            if not self.phone or not self.phone.file.is_file():
                raise web.HTTPNotFound()
            owner = owner_id(self.phone)
            if request.path == "/reading":
                body = await asyncio.to_thread(self.pages.index, owner)
            else:
                token = request.path[len("/reading/"):]
                if not re.fullmatch("[a-f0-9]{32}", token):
                    raise web.HTTPNotFound()
                row = await asyncio.to_thread(self.pages.get, owner, token)
                if row["state"] != "ready":
                    raise web.HTTPNotFound()
                body = row["html"]
            if not self.phone or owner_id(self.phone) != owner:
                raise web.HTTPNotFound()
            headers["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'"
            return web.Response(text=body, content_type="text/html", headers=headers)
        if request.path in ("/services", "/services-data"):
            svc = getattr(self, "services", None)
            if not svc:
                raise web.HTTPNotFound()
            if request.path == "/services":
                html = Path(__file__).with_name("services.html").read_text(encoding="utf8")
                return web.Response(text=html, content_type="text/html", headers=headers)
            if request.method == "POST":
                if (request.headers.get("Origin") != "http://127.0.0.1:18445"
                        or request.headers.get("X-Services") != "save" or request.content_type != "application/json"):
                    raise web.HTTPForbidden()
                try:
                    values = await request.json()
                    if (self.busy or self.cloud_sessions or self.text_busy or self.index_jobs or self.sync_busy
                            or self.updating or self.recovering or svc.sending
                            or (self.agent and (self.agent.busy or self.agent.receiver.status in ("waiting", "retry")))):
                        raise web.HTTPConflict()
                    # No await between the idle check and applying the new credentials.
                    key = svc.save(values)
                    if key:
                        self.key = key
                    if self.agent:
                        self.agent.receiver.configured = bool(svc.obs())
                    svc.wake.set()
                except ValueError:
                    raise web.HTTPBadRequest() from None
                except PermissionError:
                    raise web.HTTPConflict() from None
                except web.HTTPException:
                    raise
                except Exception:
                    raise web.HTTPServiceUnavailable() from None
                return web.json_response({"saved": True}, headers=headers)
            status = await asyncio.to_thread(svc.status, bool(self.key))
            return web.json_response(status, headers=headers)
        if request.path == "/state":
            counts = {}
            if getattr(self, "alarm_receipts", None) and self.phone.file.exists():
                try:
                    counts = self.alarm_receipts.counts(owner_id(self.phone))
                except Exception:
                    counts = {"unavailable": True}
            return web.json_response({"personal": bool(self.phone), "relay": bool(self.relay_address),
                                      "alarm_receipts": counts,
                                      "wechat": self.wechat.status(),
                                      "proactive": bool(getattr(self.agent, "proactive", None)),
                                      "agent": self.agent.diagnostics() if self.agent else None,
                                      "version": self.release["name"] if self.release else "",
                                      "updating": self.updating, "lan": self.lan_ready, "install": time.monotonic() - self.started < 3600,
                                      "uplink": self.voice_usage.snapshot(),
                                      "linked": bool(self.phone and self.phone.file.exists()),
                                      "index_pending": len(self.index_jobs),
                                      "semantic_ready": bool(self.research and self.research.encoder),
                                      "long_memory": bool(getattr(self.research, "long_memory", False)),
                                      "archive_rag": bool(self.research and self.research.archive_rag),
                                      "archive_index": bool(self.research and getattr(self.research, "archive_index_dir", None)),
                                      "maintenance": self.maintenance_summary(),
                                      "busy": self.busy, "events": list(self.events), "wake_word": ADDRESS,
                                      "audio_ready": bool(self.model), "audio_enabled": self.use_audio,
                                      "phonetic": bool(SYLLABLES),
                                      "archive": bool(self.archive), "memory": bool(self.memory),
                                      "sync": dict(self.sync_counts), "operations": dict(self.operations),
                                      "totals": dict(self.totals), "startup": getattr(self, "startup", {}),
                                      **self.metrics},
                                     headers=headers)
        if (request.path == "/wake-mode" and request.method == "POST"
                and request.headers.get("X-Wake") in ("audio", "text")):
            if self.busy or not self.model:
                raise web.HTTPConflict()
            self.use_audio = request.headers["X-Wake"] == "audio"
            self.note("下轮唤醒 · " + ("声音优先" if self.use_audio else "仅转写"))
            return web.Response(text="OK")
        if (self.phone and request.path == "/link-phone" and request.method == "POST"
                and (request.headers.get("X-Invite") == "combined"
                     or (self.relay_address and request.headers.get("X-Invite") == "yes"))):
            import segno
            data = io.BytesIO()
            invite = self.phone.issue()
            if request.headers["X-Invite"] == "combined":
                # URL fragments are not sent to the LAN HTTP installation endpoint.
                code = self.url + "#s80/" + (self.relay_address or "home") + "/" + invite.split("/")[-1]
            else:
                code = "secretary80 " + self.relay_address + " " + invite
            qr = segno.make_qr(code, error="m")
            qr.save(data, kind="png", scale=7)
            return web.Response(body=data.getvalue(), content_type="image/png", headers=headers)
        if (self.phone and request.path == "/forget-phone" and request.method == "POST"
                and request.headers.get("X-Forget") == "yes"):
            if self.enrolling or self.index_jobs or self.headset_link or self.busy or self.text_busy or self.sync_busy or self.recovering or self.updating or (self.agent and self.agent.busy):
                raise web.HTTPConflict()
            # Capture the old owner before forgetting the key, then drop any
            # per-owner archive index files so a revoked device cannot read them.
            try:
                old_owner = owner_id(self.phone)
                if getattr(self, "archive_index_dir", None):
                    from archive_index import purge_owner_index
                    purge_owner_index(self.archive_index_dir, old_owner)
                # Per-owner derived stores must not survive a revocation:
                # documents (pages), relations (encrypted file), and the
                # in-memory relation handle / open index in Research.
                if self.research is not None:
                    try:
                        self.research.close_archive_index()
                    except Exception:
                        pass
                    self.research.relations = None
                docs_dir = getattr(getattr(self, "research", None), "document_dir", None)
                if docs_dir:
                    from document_source import purge_owner_documents
                    purge_owner_documents(docs_dir, old_owner)
                if getattr(self, "relations_dir", None):
                    from relations_source import purge_owner_relations
                    purge_owner_relations(self.relations_dir, old_owner)
            except Exception:
                self.note("旧设备索引清理未完成，请检查")
            if getattr(self, "alarm_receipts", None):
                try:
                    self.alarm_receipts.path.unlink(missing_ok=True)
                except OSError:
                    self.note("旧设备提醒回执清理未完成")
            self.phone.forget()
            self.nightly = {}
            self.desk.pending.clear()
            self.note("已解除手机关联")
            return web.Response(text="OK")
        if request.path == "/consistency":
            if not self.day:
                return web.json_response({"available": False, "rows": 0, "stale": 0, "late_plan": 0,
                                          "overview_ok": True}, headers=headers)
            try:
                from daybook_consistency import audit_daybook
                report = await asyncio.to_thread(audit_daybook, self.day, datetime.datetime.now())
            except Exception:
                raise web.HTTPInternalServerError()
            return web.json_response(report, headers=headers)
        if (request.path == "/mcp-export" and request.method == "POST"
                and request.headers.get("X-Mcp-Export") == "yes"):
            export_dir = getattr(self, "mcp_export_dir", None)
            if (not export_dir or not self.phone or not self.archive or self.busy or self.text_busy
                    or self.sync_busy or self.updating or self.recovering or (self.agent and self.agent.busy)):
                raise web.HTTPConflict()
            try:
                from archive_mcp_bridge import export_dataset
                owner = owner_id(self.phone)
                info = await asyncio.to_thread(
                    export_dataset, self, owner, Path(export_dir) / "dataset.json", days=7,
                    now=datetime.datetime.now().replace(microsecond=0))
            except Exception:
                raise web.HTTPInternalServerError()
            self.note("MCP 只读数据集已导出")
            return web.json_response({"records": info["records"], "sources": info["sources"],
                                      "truncated": info["truncated"]}, headers=headers)
        if (request.path in ("/portable-snapshot", "/portable-verify", "/portable-restore", "/portable-remove")
                and request.method == "POST"
                and request.headers.get("X-Portable") == "yes"):
            portable_dir = getattr(self, "portable_dir", None)
            if (not portable_dir or self.busy or self.text_busy or self.sync_busy or self.updating
                    or self.recovering or (self.agent and self.agent.busy)):
                raise web.HTTPConflict()
            archive_dir = getattr(self.archive, "path", None) if self.archive else None
            try:
                body = await asyncio.wait_for(request.json(), 5)
            except Exception:
                raise web.HTTPBadRequest()
            if not isinstance(body, dict):
                raise web.HTTPBadRequest()
            if request.path == "/portable-remove":
                # Deleting a portable snapshot needs only its name (no password);
                # it never touches the archive or any encrypted DPAPI snapshot.
                try:
                    from portable_service import remove_portable
                    removed = await asyncio.to_thread(remove_portable, portable_dir, body.get("name"))
                except ValueError:
                    raise web.HTTPBadRequest()
                except Exception:
                    raise web.HTTPInternalServerError()
                if removed:
                    self.note("可移植快照已删除")
                return web.json_response({"ok": bool(removed), "removed": bool(removed)}, headers=headers)
            password = body.get("password")
            if not isinstance(password, str) or not 4 <= len(password) <= 256:
                raise web.HTTPBadRequest()
            try:
                if request.path == "/portable-snapshot":
                    if not archive_dir:
                        raise web.HTTPConflict()
                    from portable_service import create_portable
                    info = await asyncio.to_thread(create_portable, archive_dir, portable_dir, password,
                                                   now=datetime.datetime.now().replace(microsecond=0))
                    self.note("可移植加密快照已创建并验证")
                    return web.json_response({"ok": True, **info}, headers=headers)
                if request.path == "/portable-restore":
                    from portable_service import restore_portable
                    name = body.get("name")
                    restored = await asyncio.to_thread(restore_portable, portable_dir, password, name=name)
                    self.note("可移植快照已恢复到本机私有目录")
                    return web.json_response(restored, headers=headers)
                from portable_service import verify_latest_portable
                name = body.get("name")
                report = await asyncio.to_thread(verify_latest_portable, portable_dir, password, name)
                self.note("可移植快照校验" + ("通过" if report.get("ok") else "未通过"))
                return web.json_response(report, headers=headers)
            except Exception as exc:
                from portable_snapshot import PortableSnapshotError
                if isinstance(exc, PortableSnapshotError):
                    raise web.HTTPBadRequest(text=str(exc)[:300])
                raise
        if (request.path == "/snapshot-restore" and request.method == "POST"
                and request.headers.get("X-Snapshot-Restore") == "yes"):
            snapshots = getattr(self, "snapshot_dir", None)
            restore_root = getattr(self, "restore_dir", None)
            if (not snapshots or not restore_root or self.busy or self.text_busy or self.sync_busy
                    or self.updating or self.recovering or (self.agent and self.agent.busy)):
                raise web.HTTPConflict()
            try:
                body = await asyncio.wait_for(request.json(), 5) if getattr(request, "can_read_body", False) else {}
            except Exception:
                body = {}
            name = body.get("name") if isinstance(body, dict) else None
            try:
                from snapshot_service import restore_snapshot
                archive_dir = getattr(self.archive, "path", None) if self.archive else None
                info = await asyncio.to_thread(restore_snapshot, snapshots, restore_root, name=name,
                                               now=datetime.datetime.now().replace(microsecond=0),
                                               archive_dir=archive_dir)
            except ValueError:
                raise web.HTTPBadRequest()
            except Exception:
                raise web.HTTPInternalServerError()
            self.note("本机加密快照已恢复到一个新目录")
            return web.json_response(info, headers=headers)
        if (request.path == "/snapshot-rotate" and request.method == "POST"
                and request.headers.get("X-Snapshot-Rotate") == "yes"):
            snapshots = getattr(self, "snapshot_dir", None)
            if (not snapshots or self.busy or self.text_busy or self.sync_busy or self.updating
                    or self.recovering or (self.agent and self.agent.busy)):
                raise web.HTTPConflict()
            try:
                keep_raw = request.headers.get("X-Keep", "3")
                keep = int(keep_raw) if str(keep_raw).isdigit() else 3
                from snapshot_service import rotate_snapshots
                report = await asyncio.to_thread(rotate_snapshots, snapshots, keep)
            except ValueError:
                raise web.HTTPBadRequest()
            except Exception:
                raise web.HTTPInternalServerError()
            self.note("本机快照已轮转 · 保留 %d 个" % report.get("kept", 0))
            return web.json_response(report, headers=headers)
        if (request.path == "/snapshot-verify" and request.method == "POST"
                and request.headers.get("X-Snapshot-Verify") == "yes"):
            snapshots = getattr(self, "snapshot_dir", None)
            if not snapshots or self.busy or self.updating or self.recovering or (self.agent and self.agent.busy):
                raise web.HTTPConflict()
            try:
                from snapshot_service import verify_snapshot
                report = await asyncio.to_thread(verify_snapshot, snapshots)
            except Exception:
                raise web.HTTPInternalServerError()
            if report.get("ok"):
                self.note("快照校验通过")
            else:
                self.note("快照校验未通过")
            return web.json_response(report, headers=headers)
        if (request.path == "/snapshot" and request.method == "POST"
                and request.headers.get("X-Snapshot") == "yes"):
            snapshots = getattr(self, "snapshot_dir", None)
            archive_dir = getattr(self.archive, "path", None) if self.archive else None
            if not snapshots or not archive_dir or self.busy or self.text_busy or self.sync_busy or self.updating or self.recovering or (self.agent and self.agent.busy):
                raise web.HTTPConflict()
            try:
                from snapshot_service import create_snapshot
                info = await asyncio.to_thread(create_snapshot, archive_dir, snapshots)
            except Exception:
                raise web.HTTPInternalServerError()
            self.note("本机加密快照已创建")
            return web.json_response(info, headers=headers)
        if (request.path == "/rebuild-index" and request.method == "POST"
                and request.headers.get("X-Rebuild") == "yes"):
            if (not self.research or not getattr(self.research, "archive_index_dir", None)
                    or self.busy or self.text_busy or self.sync_busy or self.updating
                    or self.index_jobs or self.recovering or (self.agent and self.agent.busy)):
                raise web.HTTPConflict()
            try:
                generation = await asyncio.to_thread(self.research.rebuild_archive_index, datetime.datetime.now())
            except Exception:
                raise web.HTTPInternalServerError()
            self.note("索引已重建")
            return web.Response(text=f"OK {generation}")
        if request.path == "/stop" and request.method == "POST" and request.headers.get("X-Stop") == "yes":
            self.stop.set()
            return web.Response(text="OK")
        if self.agent and request.path == "/renew" and request.method == "POST" and request.headers.get("X-Renew") == "yes":
            self.download = secrets.token_urlsafe(16)
            self.started = time.monotonic()
            (self.root / "download.txt").write_text(self.url, encoding="ascii")
            return web.Response(text="OK")
        if self.agent and request.path == "/qr.svg":
            import segno
            data = io.BytesIO()
            segno.make_qr(self.url).save(data, kind="svg", scale=6)
            return web.Response(body=data.getvalue(), content_type="image/svg+xml", headers=headers)
        if request.path == "/qr.svg" and (self.root / "qr.svg").is_file():
            return web.FileResponse(self.root / "qr.svg", headers=headers)
        if request.path != "/":
            raise web.HTTPNotFound()
        page = Path(__file__).with_name("monitor.html").read_text(encoding="utf-8")
        return web.Response(text=page.replace("@PIN@", "" if self.phone else self.pin).replace("@URL@", self.url),
                            headers=headers, content_type="text/html")

    @property
    def url(self):
        return f"http://{self.host}:18444/{self.download}/Secretary.apk"

    def context(self):
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(self.root / "server.pem", self.root / "server.key")
        return ctx

    async def serve_lan(self, ready):
        # A logon can precede DHCP. Bind only the address pinned in the APK.
        warned = False
        while not self.stop.is_set():
            app = web.Application(client_max_size=2048)
            app.router.add_get("/{path:.*}", self.apk)
            runner = web.AppRunner(app, access_log=None)
            await runner.setup()
            try:
                async with await asyncio.start_server(self.accept, self.host, 18443, ssl=self.context(),
                                                      ssl_handshake_timeout=5, limit=8192):
                    await web.TCPSite(runner, self.host, 18444).start()
                    self.lan_ready = True
                    ready.set()
                    await self.stop.wait()
            except OSError:
                if not self.agent:
                    raise
                if not warned:
                    self.note("正在等待家庭网络或本机端口，后台会自动重试")
                    warned = True
                try:
                    await asyncio.wait_for(self.stop.wait(), 15)
                except asyncio.TimeoutError:
                    pass
            finally:
                self.lan_ready = False
                await runner.cleanup()

    async def serve(self):
        if self.phone:
            self.release = await asyncio.to_thread(app_update.release, self.root)
        self.startup = await asyncio.to_thread(self.diagnostics)
        for name, title in [("archive", "录音归档"), ("memory", "记忆库"), ("dialogue", "对话状态")]:
            state = "通过" if self.startup[name] else (
                "异常" if self.startup.get(name+"_enabled", True) else "未启用")
            self.note("启动自检 · " + title + " · " + state)
        remote = worker = nightly = thinking = None
        app = web.Application(client_max_size=2048)
        app.router.add_get("/{path:.*}", self.monitor)
        for path in ("services-data", "renew", "link-phone", "forget-phone", "stop", "wake-mode", "rebuild-index", "snapshot", "snapshot-verify", "snapshot-rotate",
                     "snapshot-restore", "mcp-export",
                     "portable-snapshot", "portable-verify", "portable-restore", "portable-remove"):
            app.router.add_post("/" + path, self.monitor)
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        ready = asyncio.Event()
        backups = asyncio.create_task(self.services.worker()) if self.services else None
        lan = asyncio.create_task(self.serve_lan(ready))
        try:
            if not self.agent:
                online = asyncio.create_task(ready.wait())
                await asyncio.wait([online, lan], return_when=asyncio.FIRST_COMPLETED)
                if lan.done():
                    online.cancel()
                    await lan
                    return
            if self.relay_address:
                remote = await asyncio.start_server(self.accept_relay, "127.0.0.1", 18446, ssl=self.context(),
                                                    ssl_handshake_timeout=5, limit=8192)
            await web.TCPSite(runner, "127.0.0.1", 18445).start()
            (self.root / "download.txt").write_text(self.url, encoding="ascii")
            if self.agent:
                worker = asyncio.create_task(self.agent.run())
                if self.phone and getattr(self.research,"document_dir",None):
                    from daily_work import scheduler
                    nightly = asyncio.create_task(scheduler(self))
                    if self.day and self.research.archive_rag:
                        from proactive import Proactive
                        self.agent.proactive = Proactive(self)
                        thinking = asyncio.create_task(self.agent.proactive.run())
            self.note("服务就绪 · " + ("后台运行" if self.archive or self.agent else "两小时后自动退出"))
            try:
                await asyncio.wait_for(asyncio.shield(lan), None if self.archive or self.agent else 7200)
            except asyncio.TimeoutError:
                pass
        finally:
            self.stop.set()
            pending_pages = list(self.pages.jobs.values())
            for job in pending_pages:
                job.cancel()
            await asyncio.gather(*pending_pages, return_exceptions=True)
            if thinking:
                thinking.cancel()
                await asyncio.gather(thinking, return_exceptions=True)
            if nightly:
                await nightly
            await asyncio.gather(lan, return_exceptions=True)
            if worker:
                self.agent.halt.set()
            if remote:
                remote.close()
                await remote.wait_closed()
            if self.headset_link:
                self.headset_link.close()
                while self.headset_link:
                    await asyncio.sleep(.05)
            if self.connection:
                self.connection.close()
                while self.busy:
                    await asyncio.sleep(.05)
            if worker:
                await worker
            while self.sync_busy or self.text_busy or self.recovering or self.updating or (self.agent and self.agent.busy):
                await asyncio.sleep(.05)
            if self.index_jobs:
                _, pending = await asyncio.wait(tuple(self.index_jobs), timeout=22)
                for job in pending:
                    job.cancel()
                await asyncio.gather(*pending, return_exceptions=True)
            if backups:
                backups.cancel()
                await asyncio.gather(backups, return_exceptions=True)
            await runner.cleanup()
            self.note("服务退出")


def main(meter=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("work", type=Path)
    parser.add_argument("--key-file", type=Path)
    parser.add_argument("--opus-dll", type=Path, help="Trusted locally built libopus DLL")
    parser.add_argument("--wake-model", type=Path)
    parser.add_argument("--hybrid-model", type=Path)
    parser.add_argument("--archive-rag", action="store_true",
                        help="Opt in to evidence-first local RAG over this phone's archive")
    parser.add_argument("--long-memory", action="store_true",
                        help="Use all paired journal dates for local memory questions (requires archive RAG)")
    parser.add_argument("--archive-days", type=int, default=7,
                        help="Lookback days for --archive-rag (1..180, default 7)")
    parser.add_argument("--archive-index-dir", type=Path,
                        help="Opt in to a persistent per-owner SQLite index under this private directory")
    parser.add_argument("--action-audit", type=Path,
                        help="Opt in to a JSONL audit log for restricted tool proposals and confirmations")
    parser.add_argument("--memory-audit", type=Path,
                        help="Opt in to a JSONL audit log for PC-side memory correction/forget (no text)")
    parser.add_argument("--document-dir", type=Path,
                        help="Opt in to explicitly extracted document pages (json/txt) for local page-level answers")
    parser.add_argument("--relations-dir", type=Path,
                        help="Opt in to a per-owner encrypted people/item relation store (explicit facts only)")
    parser.add_argument("--snapshot-dir", type=Path,
                        help="Opt in to local DPAPI-encrypted snapshots of the archive (maintenance button)")
    parser.add_argument("--mcp-export-dir", type=Path,
                        help="Opt in to one-click export of the read-only MCP dataset (plaintext, private dir)")
    parser.add_argument("--portable-dir", type=Path,
                        help="Opt in to maintenance-page password-protected portable snapshots (private dir)")
    parser.add_argument("--restore-dir", type=Path,
                        help="Private directory where maintenance-page snapshot restores go (new subdir per restore)")
    parser.add_argument("--mcp-audit", type=Path,
                        help="Read-only MCP server tool-call audit JSONL path (displayed as counts on maintenance page)")
    parser.add_argument("--archive-dir", type=Path)
    parser.add_argument("--memory-dir", type=Path)
    parser.add_argument("--background", action="store_true", help="Run phone jobs for the selected profile")
    parser.add_argument("--library-dir", type=Path, help="Opt in to the selected desktop profile")
    parser.add_argument("--relay", help="FRP public DNS:port. Enable QR enrollment and local relay-only port 18446")
    parser.add_argument("--personal", action="store_true", help="Automatically trust the first phone on this private network")
    args = parser.parse_args()
    key = None
    if args.background and args.personal:
        from assistant_services import credentials
        key = credentials(args.work).get("api")
    if not key and args.key_file and (not args.background or args.key_file.is_file()):
        key = args.key_file.read_text(encoding="utf-8-sig").strip()
        if args.background and not re.fullmatch(r"sk-[a-zA-Z0-9_-]{20,128}", key):
            key = None
    if key and not re.fullmatch(r"sk-[a-zA-Z0-9_-]{20,128}", key):
        raise SystemExit("Invalid key file")
    archive = None
    if args.archive_dir:
        from pc_archive import Archive
        archive = Archive(args.archive_dir)
    from memory_store import MemoryStore
    memory = MemoryStore(args.memory_dir) if args.memory_dir else None
    lab = Lab(args.work, key, archive, meter, memory, personal=args.personal)
    lab.wechat.key_file = args.key_file
    if args.action_audit:
        from action_audit import AuditLog
        lab.desk.audit = AuditLog(args.action_audit)
    lab.memory_audit_path = args.memory_audit
    lab.snapshot_dir = args.snapshot_dir
    lab.relations_dir = args.relations_dir
    lab.mcp_export_dir = args.mcp_export_dir
    lab.portable_dir = args.portable_dir
    lab.restore_dir = args.restore_dir
    lab.mcp_audit_path = args.mcp_audit
    if lab.research:
        lab.research.document_dir = args.document_dir
        if args.relations_dir:
            try:
                from relations_source import RelationsStore
                lab.research.relations = RelationsStore(args.relations_dir, owner_id(lab.phone))
            except Exception:
                lab.research.relations = None
    lab.archive_index_dir = args.archive_index_dir
    if lab.research:
        lab.research.archive_rag = bool(args.archive_rag or args.archive_index_dir)
        lab.research.archive_days = max(1, min(180, args.archive_days))
        lab.research.archive_index_dir = args.archive_index_dir
    if args.hybrid_model and lab.research:
        try:
            lab.research=Research(lab,args.hybrid_model, archive_rag=bool(args.archive_rag or args.archive_index_dir),
                                  archive_days=max(1, min(180, args.archive_days)))
            lab.research.archive_index_dir = args.archive_index_dir
            lab.research.document_dir = args.document_dir
            if args.relations_dir:
                try:
                    from relations_source import RelationsStore
                    lab.research.relations = RelationsStore(args.relations_dir, owner_id(lab.phone))
                except Exception:
                    lab.research.relations = None
        except Exception:
            lab.note("本地向量模型未就绪，使用关键词检索")
    if lab.research:
        lab.research.long_memory = bool(args.long_memory and lab.research.archive_rag)
    if args.background and not (args.library_dir and args.personal):
        parser.error("--background requires --personal and --library-dir")
    if args.library_dir:
        from personal import Library
        from knowledge import Knowledge
        from secretary import Secretary
        library = Library(args.library_dir)
        if not library.path.is_file():
            parser.error("Initialize a profile first (see docs/demo23.md)")
        notes = MemoryStore(library.root / "notes")
        # Only the selected profile and its own notes participate. The phone archive
        # remains independent, including when an example profile is being evaluated.
        knowledge = Knowledge(library, lambda: (notes,))
        if args.background:
            import segno
            from agent import Agent
            from assistant_services import Services
            lab.services = Services(args.work, archive, library.root)
            lab.agent = Agent(knowledge, lab.services.cloud)
            lab.agent.receiver.configured = bool(lab.services.obs())
            if not lab.meter:
                lab.meter = lab.services.meter
            lab.agent.day = lab.day
            knowledge.stores = lab.agent.stores
        lab.secretary = Secretary(knowledge)
    if args.relay:
        import segno
        if not args.personal or not re.fullmatch(r"[a-zA-Z0-9.-]{1,253}:[0-9]{1,5}", args.relay) or not (
                1 <= int(args.relay.rsplit(":", 1)[1]) <= 65535):
            parser.error("Use --personal and --relay host:port")
        lab.relay_address = args.relay
    if args.opus_dll:
        from voice_codec import Opus
        lab.opus = Opus(args.opus_dll)
    if args.wake_model:
        try:
            lab.model = Model(args.wake_model)
            lab.note("本地声音模型已预热")
        except Exception as exc:
            lab.note("声音检测不可用，使用转写唤醒 · " + type(exc).__name__)
    asyncio.run(lab.serve())


if __name__ == "__main__":
    main()
