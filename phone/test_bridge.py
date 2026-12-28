import asyncio
import json
import ssl
import struct
import tempfile
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from bridge import Lab, FRAME, dialogue, question, wav_bytes, token_counts
from identity import init
from conversation import Decision


class PhoneTest(unittest.IsolatedAsyncioTestCase):
    async def test_auto_cloud_multi_turn_and_exit(self):
        words = iter(["马斯克，介绍杭州", "换成苏州", "那里呢", "好了，先这样", "不该再回答"])
        prompts = []
        formats = []

        class Response:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                pass

            def raise_for_status(self):
                pass

            async def json(self):
                if self.payload is None:
                    return {"text": next(words)}
                prompts.append(self.payload["messages"][1:])
                formats.append(self.payload["response_format"])
                action = "end" if len(prompts) == 4 else "reply"
                data = {"action": action, "reply": "" if action == "end" else "示例回答" + str(len(prompts))}
                return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(data)}}]}

        def mock_post(url, **options):
            response = Response()
            response.payload = options.get("json")
            return response

        with patch("bridge.aiohttp.ClientSession.post", side_effect=mock_post):
            r, w, ack = await self.connect("auto-cloud-barge-chat")
            self.assertEqual(ack, b"OK cloud\n")
            farewells = []
            for i in range(1, 56):
                flags = 0x80000000 if i == 11 else (0x40000000 if i == 10 else 0)
                body = struct.pack("<h", 5000)*1600 if i <= 50 and (i-1)%10 < 2 else bytes(FRAME)
                w.write(struct.pack(">I", i | flags) + body)
                if i % 5 == 0:
                    while True:
                        msg = json.loads(await asyncio.wait_for(r.readline(), 3))
                        if msg.get("left_chat"):
                            farewells.append(msg.get("answer"))
                        if msg.get("frames") == i:
                            break
                    if i in (15,25,35):
                        self.assertEqual(msg["chat_turns"], i//10)
                    if i >= 45:
                        self.assertFalse(msg["chat_active"])
                await asyncio.sleep(.065)
            self.assertEqual(farewells, ["我退下了。"])
            self.assertEqual([len(p) for p in prompts], [1,3,5,7])
            self.assertEqual(formats, [{"type": "json_object"}]*4)
            self.assertEqual([p["content"] for p in prompts[2][::2]], ["介绍杭州","换成苏州","那里呢"])
            self.assertEqual(msg["lost"], 0)
            self.assertEqual(msg["replies"], 3)
            self.assertNotIn("苏州", (self.path/"events.log").read_text(encoding="utf-8"))
            w.close()
            await w.wait_closed()

    async def test_cut_while_old_audio_is_open_rejects_the_late_reply(self):
        ready, release, done = asyncio.Event(), asyncio.Event(), asyncio.Event()
        turns = []
        voice = struct.pack("<h", 2400)*1600
        lead = struct.pack("<h", 410)*1600
        quiet = bytes(FRAME)

        async def fake(client, key, clip, emit, usage, prepare):
            index = len(turns)
            text = ["马斯克，讲讲地理", "没说完的旧片段", "先换一个话题"][index]
            turns.append((clip, prepare(text)))
            if index == 0:
                ready.set()
                await release.wait()
                await emit("旧回答", "旧回答")
                return Decision("reply", "旧回答", text)
            if index == 2:
                await emit("好", "好")
                done.set()
                return Decision("reply", "好", text)

        with patch("bridge.deepseek", fake):
            r, w, _ = await self.connect("cloud-barge-chat")
            try:
                frames = [voice]*2+[quiet]*8+[voice]*2+[lead,voice,voice]+[quiet]*8
                for i, pcm in enumerate(frames, 1):
                    flags = 0x80000000 if i == 13 else 0
                    w.write(struct.pack(">I", i|flags)+pcm)
                    if i == 10:
                        await asyncio.wait_for(ready.wait(), 3)
                while not json.loads(await asyncio.wait_for(r.readline(), 3)).get("frames") == 20:
                    pass
                release.set()
                await asyncio.wait_for(done.wait(), 3)
                self.assertEqual(turns[1][1], [])
                self.assertEqual(turns[2][1], [dict(role="user", content="先换一个话题")])
                self.assertEqual(turns[2][0], b"".join(frames[12:]))
                while True:
                    msg = json.loads(await asyncio.wait_for(r.readline(), 3))
                    if "answer" in msg:
                        self.assertEqual(msg["answer"], "好")
                        break
            finally:
                release.set()
                w.close()
                await w.wait_closed()

    async def test_leave_cancels_late_answer_and_honors_storage_choice(self):
        self.lab.archive = unittest.mock.Mock()
        arrived, release = asyncio.Event(), asyncio.Event()
        async def slow(client, key, clip, emit, usage, prepare):
            self.assertTrue(prepare("马斯克，问个问题"))
            arrived.set()
            await release.wait()
            await emit("迟到的回答", "迟到的回答")
            return Decision("end", "", "问个问题")
        with patch("bridge.deepseek", slow):
            r, w, ack = await self.connect("cloud-barge-chat")
            self.assertEqual(ack, b"OK cloud\n")
            for i in range(1, 11):
                body = struct.pack("<h", 5000)*1600 if i <= 2 else bytes(FRAME)
                w.write(struct.pack(">I", i) + body)
            await asyncio.wait_for(arrived.wait(), 3)
            w.write(struct.pack(">I", 11 | 0x20000000) + bytes(FRAME))
            while not json.loads(await asyncio.wait_for(r.readline(), 3)).get("left_chat"):
                pass
            release.set()
            await asyncio.sleep(.05)
            for i in range(12,16):
                w.write(struct.pack(">I", i) + bytes(FRAME))
            msg = json.loads(await asyncio.wait_for(r.readline(), 3))
            self.assertEqual(msg["replies"], 0)
            self.assertFalse(msg["chat_active"])
            self.lab.archive.save.assert_not_called()
            w.close()
            await w.wait_closed()

    async def test_default_negotiates_record(self):
        self.lab.archive = unittest.mock.Mock()
        _, w, ack = await self.connect("auto-cloud-barge-chat")
        self.assertEqual(ack, b"OK record\n")
        w.close()
        await w.wait_closed()

    def test_token_counts(self):
        self.assertEqual(token_counts(dict(prompt_tokens=42, prompt_cache_hit_tokens=32,
                                           completion_tokens=9)), (32, 10, 9))
        self.assertEqual(token_counts(dict(prompt_tokens=42, completion_tokens=9)), (0, 42, 9))
        self.assertIsNone(token_counts(dict(prompt_tokens=1, prompt_cache_hit_tokens=2,
                                             completion_tokens=3)))
        self.assertIsNone(token_counts(None))

    def test_correction_needs_an_interrupted_turn(self):
        previous = ("讲个故事", "从前有一座山")
        self.assertFalse(dialogue("改成一句话"))
        self.assertEqual(dialogue("停！", previous)[-1]["content"], "停！")
        self.assertEqual(dialogue("从前有一座山。", previous)[-1]["content"], "从前有一座山。")
        self.assertEqual(len(dialogue("马斯克，重新开始", previous)), 1)
        self.assertEqual([m["content"] for m in dialogue("改成一句话", previous)],
                         [*previous, "改成一句话"])

    async def test_one_correction_per_wake(self):
        seen = []
        counters = []
        self.lab.meter = lambda kind, value: counters.append((kind, value))
        async def fake(client, key, clip, emit, prior, usage):
            seen.append(prior)
            usage("asr", len(clip)//32)
            if len(seen) == 1:
                await emit("回答 · 示例", "示例")
                return Decision("reply", "示例", "原问题")
            if prior:
                await emit("回答 · 更正", "更正")
        with patch("bridge.deepseek", fake):
            r, w, ack = await self.connect("cloud-barge")
            self.assertEqual(ack, b"OK\n")
            for i in range(1, 31):
                if i in (11, 21):
                    while "answer" not in json.loads(await asyncio.wait_for(r.readline(), 3)):
                        pass
                body = struct.pack("<h", 5000)*1600 if (i-1)%10 < 2 else bytes(FRAME)
                w.write(struct.pack(">I", i | (0x80000000 if i in (11,21) else 0))+body)
            await w.drain()
            while json.loads(await asyncio.wait_for(r.readline(), 3)).get("frames") != 30:
                pass
            for _ in range(100):
                if len(seen)==3:
                    break
                await asyncio.sleep(.01)
            w.close()
            await w.wait_closed()
        self.assertEqual(seen, [None, ("原问题", "示例"), None])
        self.assertEqual(self.lab.metrics["lost"], 0)
        self.assertEqual(self.lab.metrics["replies"], 2)
        for _ in range(100):
            if not self.lab.busy:
                break
            await asyncio.sleep(.01)
        self.assertEqual(counters, [("start",None), ("asr",1000), ("asr",1000),
                                    ("asr",1000), ("end",None)])
        self.assertNotIn("原问题", (self.path/"events.log").read_text(encoding="utf-8"))

    def test_wake_and_wav(self):
        self.assertEqual(question("马，斯克，十加七？"), "十加七？")
        self.assertFalse(question("他说马斯克，打开电脑"))
        self.assertTrue(wav_bytes(bytes(FRAME)).startswith(b"RIFF"))

    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name)
        init(self.path, "192.168.10.20")
        self.lab = Lab(self.path, "dummy")
        import ipaddress
        self.lab.network = ipaddress.ip_network("127.0.0.0/8")
        self.server = await asyncio.start_server(self.lab.accept, "127.0.0.1", 0, ssl=self.lab.context())
        self.port = self.server.sockets[0].getsockname()[1]
        self.context = ssl.create_default_context(cafile=str(self.path / "server.pem"))

    async def asyncTearDown(self):
        self.server.close()
        await self.server.wait_closed()
        for _ in range(100):
            if not self.lab.busy:
                break
            await asyncio.sleep(0.01)
        self.assertFalse(self.lab.busy)
        self.tmp.cleanup()

    async def connect(self, mode, pin=None):
        reader, writer = await asyncio.open_connection("127.0.0.1", self.port,
            ssl=self.context, server_hostname=self.lab.host)
        writer.write(((pin or self.lab.pin)+" "+mode+"\n").encode())
        return reader, writer, await asyncio.wait_for(reader.readline(), 2)

    async def test_bad_pin(self):
        _, w, ack = await self.connect("cloud", "no")
        self.assertEqual(ack, b"FAIL\n")
        w.close()

    async def wechat_pair(self):
        import base64
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        from trusted_phone import TrustedPhone
        if self.lab.phone is None:
            self.lab.phone = TrustedPhone(self.path)
            self.wx_key = ec.generate_private_key(ec.SECP256R1())
            self.wx_pub = self.wx_key.public_key().public_bytes(
                serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
            self.lab.phone.file.write_bytes(self.wx_pub)
            self.lab.wechat.adapter = self.lab.wechat.key_file = self.lab.phone.file.resolve()
        r,w,challenge = await self.connect("wechat/1","device/1")
        self.assertTrue(challenge.startswith(b"secretary-device-v1 wechat/1 "))
        proof = self.wx_key.sign(challenge.rstrip(),ec.ECDSA(hashes.SHA256()))
        w.write(base64.b64encode(self.wx_pub)+b" "+base64.b64encode(proof)+b"\n")
        await w.drain()
        return r,w,await r.readline()

    async def test_wechat_handoff(self):
        service = self.lab.wechat
        event = dict(id="a"*32, sender="虚构联系人", text="明天下午三点到图书馆门口见，记得带蓝色雨伞。", age=1000)
        async def send():
            r,w,ready = await self.wechat_pair()
            self.assertEqual(ready,b"READY wechat/1\n")
            w.write((json.dumps(event)+"\n").encode())
            return r,w
        with patch("wechat_broadcast.desktop",return_value=(81,601000)) as sample, \
                patch.object(service,"invoke",return_value=event["text"]) as model:
            r,w = await send()
            reply = json.loads(await r.readline())
            self.assertEqual(reply,dict(id=event["id"],speech=event["text"]))
            w.write(b"LOCKED\n")
            self.assertEqual(await r.readline(),b"PLAY\n")
            w.write(b"QUEUED\n")
            self.assertFalse(await r.readline())
            w.close()
            self.assertEqual(service.last,"headset_queued")
            r,w = await send()
            self.assertFalse(await r.readline())
            self.assertEqual(service.last,"duplicate")
            w.close()
            sample.return_value=(81,600999)
            event["id"]="b"*32
            r,w=await send()
            self.assertFalse(await r.readline())
            self.assertEqual(service.last,"desktop_active")
            w.close()
            model.assert_called_once()
            sample.return_value=(81,601000)
            for key in "bcde":
                event["id"]=key*32
                r,w=await send()
                self.assertTrue(await r.readline())
                if key=="b":sample.return_value=(82,0)
                if key=="c":self.lab.phone.generation+=1
                w.write(b"SKIP\n" if key=="d" else b"LOCKED\n")
                if key=="e":
                    self.assertEqual(await r.readline(),b"PLAY\n")
                    w.write(b"SKIP\n")
                self.assertFalse(await r.readline())
                self.assertIn(service.last,("interrupted","cancelled"))
                sample.return_value=(81,601000)
                w.close()
            self.assertNotIn(event["text"],str(service.status()))
            self.assertNotIn(event["sender"],str(service.status()))

    async def test_wechat_skips(self):
        with patch("wechat_broadcast.desktop",return_value=(42,599999)) as sample, \
                patch.object(self.lab.wechat,"invoke",return_value="") as model:
            r,w,ready=await self.wechat_pair()
            self.assertEqual(ready,b"IDLE_REQUIRED\n")
            w.close()
            sample.return_value=(42,700000)
            for age,expected in ((-1,"invalid"),(46000,"invalid"),(500,"filtered")):
                r,w,ready=await self.wechat_pair()
                self.assertEqual(ready,b"READY wechat/1\n")
                w.write((json.dumps(dict(age=age,id="f"*32,sender="测试",text="嗯"))+"\n").encode())
                self.assertFalse(await r.readline())
                self.assertEqual(self.lab.wechat.last,expected)
                w.close()
            model.assert_called_once()
        await w.wait_closed()
        self.assertFalse(self.lab.busy)

    async def test_archive_requires_pc_and_phone(self):
        _, w, ack = await self.connect("record")
        self.assertEqual(ack, b"NO_ARCHIVE\n")
        w.close()
        await w.wait_closed()
        from unittest.mock import Mock
        self.lab.archive = Mock()
        r, w, ack = await self.connect("local")
        self.assertEqual(ack, b"OK\n")
        for i in range(1, 16):
            body = struct.pack("<h", 4000)*1600 if i < 5 else bytes(FRAME)
            w.write(struct.pack(">I", i)+body)
        while json.loads(await asyncio.wait_for(r.readline(), 3)).get("frames") != 15:
            pass
        w.close()
        await w.wait_closed()
        self.lab.archive.save.assert_not_called()

    @unittest.skipUnless(sys.platform == "win32", "Windows account storage")
    async def test_record_and_tail(self):
        from pc_archive import Archive, unprotect
        folder = self.path / "archive"
        self.lab.archive = Archive(folder)
        async def fake(client, key, clip, emit, prior, usage):
            await emit("转写 · 模拟测试文本")
        with patch("bridge.deepseek", fake):
            r, w, ack = await self.connect("record-cloud")
            self.assertEqual(ack, b"OK\n")
            tone = struct.pack("<h", 4000)*1600
            for i in range(1, 16):
                w.write(struct.pack(">I", i)+(tone if i <= 4 or i > 12 else bytes(FRAME)))
            await w.drain()
            # Drain both responses before TLS shutdown, regardless of worker scheduling.
            seen_text = seen_tail = False
            while not (seen_text and seen_tail):
                line = await asyncio.wait_for(r.readline(), 5)
                self.assertTrue(line)
                item = json.loads(line)
                seen_text |= item.get("text") == "转写 · 模拟测试文本"
                if item.get("frames") == 15:
                    self.assertEqual(item["codec"], "PCM")
                    self.assertEqual(item["audio_bytes"], 15 * (FRAME + 4))
                    seen_tail = True
            for _ in range(150):
                if any("云端处理完成" in e for e in self.lab.events):
                    break
                await asyncio.sleep(.02)
            w.close()
            await w.wait_closed()
            for _ in range(150):
                if not self.lab.busy:
                    break
                await asyncio.sleep(.02)
        clips = list(folder.glob("*/*/*.s80"))
        self.assertEqual(self.lab.metrics["saved"], 2)
        self.assertEqual(len(clips), 2)
        self.assertEqual({unprotect(p.read_bytes()) for p in clips},
                         {wav_bytes(tone*4 + bytes(FRAME)*8), wav_bytes(tone*3)})
        [transcript] = folder.glob("*/*/*.t80")
        self.assertEqual(unprotect(transcript.read_bytes()).decode(), "模拟测试文本")
        self.assertNotIn("模拟测试文本", (self.path/"events.log").read_text(encoding="utf-8"))
        self.assertNotIn("模拟测试文本".encode(), transcript.read_bytes())
        for p in clips:
            self.assertNotIn(b"RIFF", p.read_bytes()[:4])

    async def test_single_session_and_audio(self):
        r, w, ack = await self.connect("local")
        self.assertEqual(ack, b"OK\n")
        _, w2, busy = await self.connect("local")
        self.assertEqual(busy, b"BUSY\n")
        w2.close()
        await w2.wait_closed()
        for i in range(1, 22):
            if i == 2:
                continue
            body = struct.pack("<h", 6000)*1600 if 4 <= i <= 9 else bytes(FRAME)
            w.write(struct.pack(">I", i)+body)
        await w.drain()
        while True:
            item = json.loads(await asyncio.wait_for(r.readline(), 3))
            if item.get("frames") == 20:
                break
        self.assertEqual((item["segments"],item["lost"]),(1,1))
        self.assertEqual(self.lab.metrics["asr_ms"], 0)
        w.close()
        await w.wait_closed()
        for _ in range(100):
            if not self.lab.busy:
                break
            await asyncio.sleep(.01)
        summary = self.lab.events[0]
        for field in ("20 帧", "缺 1 帧", "1 段", "最大帧间隔", "回答 0 次"):
            self.assertIn(field, summary)

    async def test_receive_pause_and_reconnect(self):
        r, w, ack = await self.connect("local")
        self.assertEqual(ack, b"OK\n")
        w.write(struct.pack(">I", 1) + bytes(FRAME))
        self.assertEqual(json.loads(await r.readline())["gap_ms"], 0)
        await asyncio.sleep(1.05)
        for i in range(2, 6):
            w.write(struct.pack(">I", i) + bytes(FRAME))
        item = json.loads(await asyncio.wait_for(r.readline(), 3))
        self.assertEqual(item["lost"], 0)
        self.assertGreaterEqual(item["gap_ms"], 1000)
        self.assertIn("接收停顿", self.lab.events[0])
        w.close()
        await w.wait_closed()
        for _ in range(100):
            if not self.lab.busy:
                break
            await asyncio.sleep(.01)
        r, w, ack = await self.connect("local")
        self.assertEqual(ack, b"OK\n")
        w.write(struct.pack(">I", 1) + bytes(FRAME))
        item = json.loads(await asyncio.wait_for(r.readline(), 3))
        self.assertEqual((item["frames"], item["gap_ms"], item["replies"]), (1, 0, 0))
        w.close()
        await w.wait_closed()

    async def test_opt_in_and_private_text(self):
        async def fake(client, key, clip, emit, prior, usage):
            await emit("测试原文", "测试短答")
        with patch("bridge.deepseek", fake):
            r, w, ack = await self.connect("cloud")
            self.assertEqual(ack, b"OK\n")
            for i in range(1, 15):
                body = struct.pack("<h", 4000)*1600 if i < 5 else bytes(FRAME)
                w.write(struct.pack(">I", i)+body)
            await w.drain()
            while True:
                item = json.loads(await asyncio.wait_for(r.readline(), 3))
                if "answer" in item:
                    break
            self.assertEqual(item["answer"], "测试短答")
            w.close()
            await w.wait_closed()
            log = (self.path/"events.log").read_text(encoding="utf-8")
            self.assertIn("已下发唤醒回答", log)
            self.assertNotIn("测试原文", log)
            self.assertNotIn("测试短答", log)


    async def test_long_answer_keeps_full_text_and_adds_short_brief(self):
        long = ("第一句说明来龙去脉，内容比较长一些，这里还有更多补充说明。"
                "第二句给出明确结论，并且把理由说得更清楚一些。"
                "第三句补充后，屏幕上的完整回答会继续展示，不受短答影响。"
                "第四句继续展开，确保整段回答超过短答阈值。")

        async def fake(client, key, clip, emit, prior, usage):
            from bridge import deliver_reply
            await deliver_reply(emit, Decision("reply", long, "讲清楚，附一张表", screen="表格正文"))

        with patch("bridge.deepseek", fake):
            r, w, ack = await self.connect("cloud")
            self.assertEqual(ack, b"OK\n")
            for i in range(1, 15):
                body = struct.pack("<h", 4000)*1600 if i < 5 else bytes(FRAME)
                w.write(struct.pack(">I", i)+body)
            await w.drain()
            while True:
                item = json.loads(await asyncio.wait_for(r.readline(), 3))
                if "answer" in item:
                    break
            self.assertEqual(item["answer"], long + "\n\n表格正文")
            self.assertEqual(item["brief"], long)
            w.close()
            await w.wait_closed()

    async def test_chime_does_not_split_a_breath(self):
        from unittest.mock import Mock
        stream = Mock()
        stream.feed.side_effect = [None, None, 420] + [None]*30
        self.lab.model = Mock()
        self.lab.model.session.return_value = stream
        seen = []
        ready = asyncio.Event()

        async def recognize(client, key, clip, emit, usage, prepare):
            seen.append((clip, prepare("能帮我换个说法吗")))
            ready.set()

        with patch("bridge.deepseek", recognize):
            reader, writer, _ = await self.connect("auto-cloud-barge-chat")
            try:
                tone = struct.pack("<h", 2000)*1600
                frames = [tone]*2 + [bytes(FRAME)]*9 + [tone]*3 + [bytes(FRAME)]*8
                for i, pcm in enumerate(frames, 1):
                    writer.write(struct.pack(">I", i)+pcm)
                    if i == 5:
                        while not json.loads(await asyncio.wait_for(reader.readline(), 2)).get("wake_id"):
                            pass
                        self.assertFalse(seen)
                await asyncio.wait_for(ready.wait(), 2)
                self.assertEqual([p[0] for p in seen], [b"".join(frames)])
                self.assertEqual("能帮我换个说法吗", seen[0][1][-1]["content"])
                self.assertEqual(self.lab.metrics["wakes"], 1)
            finally:
                writer.close()
                await writer.wait_closed()

    async def test_chime_before_transcription_and_immediate_question(self):
        # A deliberate longer pause starts a new clip even while ASR is held.
        from unittest.mock import Mock
        stream = Mock()
        stream.feed.side_effect = [None, None, 420] + [None]*30
        self.lab.model = Mock()
        self.lab.model.session.return_value = stream
        cloud_started = asyncio.Event()
        release = asyncio.Event()
        question = asyncio.Event()
        seen = []

        async def slow(client, key, clip, emit, usage, prepare):
            if not cloud_started.is_set():
                cloud_started.set()
                await release.wait()
                seen.append(prepare("马斯克"))
                return
            seen.append(prepare("听清我的第一句话了吗"))
            seen.append(clip)
            await emit("测试短答", "测试短答")
            question.set()
            return Decision("reply", "测试短答", "听清我的第一句话了吗")

        with patch("bridge.deepseek", slow):
            reader, writer, _ = await self.connect("auto-cloud-barge-chat")
            try:
                voice = struct.pack("<h", 4000)*1600
                lead = struct.pack("<h", 2300)*1600
                for i in range(1, 15):
                    writer.write(struct.pack(">I", i)+(voice if i<=2 else bytes(FRAME)))
                await writer.drain()
                while True:
                    msg = json.loads(await asyncio.wait_for(reader.readline(), 2))
                    if msg.get("wake_id"):
                        break
                self.assertEqual((msg["wake_id"], msg["wake_source"]), (1, "声音"))
                await asyncio.wait_for(cloud_started.wait(), 2)
                for i in range(15, 27):
                    flag = 0x10100000 if i == 15 else 0
                    body = lead if i == 16 else voice if i == 17 else bytes(FRAME)
                    writer.write(struct.pack(">I", flag | i) + body)
                await writer.drain()
                while True:
                    msg = json.loads(await asyncio.wait_for(reader.readline(), 2))
                    if msg.get("frames") == 20:
                        break
                self.assertEqual(msg["wake_word"], "马斯克")
                self.assertTrue(msg["chat_active"])
                self.assertEqual(msg["chimes"], 1)
                release.set()
                await asyncio.wait_for(question.wait(), 2)
                # The server event precedes delivery of the last TLS record.
                while True:
                    msg = json.loads(await asyncio.wait_for(reader.readline(), 2))
                    if "answer" in msg:
                        self.assertEqual(msg["answer"], "测试短答")
                        break
                self.assertEqual(seen[0], [])
                self.assertEqual(seen[1][-1]["content"], "听清我的第一句话了吗")
                self.assertIn(lead + voice, seen[2])
                self.assertEqual(self.lab.metrics["wakes"], 1)
                self.assertEqual(self.lab.metrics["lost"], 0)
            finally:
                release.set()
                writer.close()
                await writer.wait_closed()

    def test_receipts_and_prefix(self):
        from wake import Receipts
        from conversation import SYLLABLES, wake_prompt
        if SYLLABLES:
            for text in ("玛斯克", "马，思克。", "马斯科"):
                self.assertEqual(wake_prompt(text), "")
            self.assertEqual(wake_prompt("玛思克，问一下"), "问一下")
        for text in ("小智小智", "小职小职", "小志小志", "马赛克", "马克思", "他说马斯克", "马斯"):
            self.assertIsNone(wake_prompt(text))
        a = Receipts(self.lab)
        self.assertTrue(a.wake(129, "声音", 410))
        self.assertIsNone(a.wake(129, "转写", 970))
        a.receive(0x18100000)
        a.receive(0x10100000)
        self.assertEqual(self.lab.metrics["chime_errors"], 1)
        self.assertNotIn("chimes", self.lab.metrics)

    async def test_text_only_fallback_and_no_repeated_chime(self):
        from unittest.mock import Mock
        self.lab.model = Mock()
        self.lab.use_audio = False
        called = asyncio.Event()

        async def fallback(client, key, clip, emit, usage, prepare):
            prepare("马斯克。")
            called.set()
        with patch("bridge.deepseek", fallback):
            r, w, _ = await self.connect("cloud-barge-chat")
            try:
                for i in range(1, 13):
                    body = struct.pack("<h", 3000)*1600 if i <= 2 else bytes(FRAME)
                    w.write(struct.pack(">I", i)+body)
                await w.drain()
                await asyncio.wait_for(called.wait(), 2)
                while True:
                    msg = json.loads(await asyncio.wait_for(r.readline(), 2))
                    if msg.get("wake_id"):
                        break
                self.assertEqual(msg["wake_source"], "转写")
                self.lab.model.session.assert_not_called()
            finally:
                w.close()
                await w.wait_closed()


    async def test_usage_never_blocks_later_clips(self):
        # Simulate 41 full 15-second clips on a single archived connection.
        from unittest.mock import Mock
        import bridge
        usage = []
        self.lab.meter = lambda k, v: usage.append((k, v))
        self.lab.metrics = dict(frames=0, segments=0, lost=0, db=-96, gap_ms=0,
                                replies=0, saved=0, asr_ms=0)
        self.lab.archive = Mock()
        self.lab.archive.save.return_value = None
        clock = Mock()
        clock.monotonic.return_value = 0.
        voice = struct.pack("<h", 4000)*1600
        sent = 0
        count = 0

        async def fake(client, key, clip, emit, usage, prepare):
            nonlocal count
            count += 1
            usage("asr", len(clip)//32)
            prepare("马斯克")

        class Input:
            async def readexactly(self, size):
                nonlocal sent
                if sent == 150*41:
                    for _ in range(20):
                        if count == 41:
                            break
                        await asyncio.sleep(0)
                    raise asyncio.IncompleteReadError(b"", size)
                sent += 1
                clock.monotonic.return_value = sent/10
                return struct.pack(">I", sent)+voice

        class Output:
            def write(self, packet):
                pass

            async def drain(self):
                pass

        with patch.object(bridge, "time", clock), patch("bridge.deepseek", fake):
            with self.assertRaises(asyncio.IncompleteReadError):
                await self.lab.stream(Input(), Output(), True, 0, True, True, True)
        self.assertEqual(count, 41)
        self.assertEqual(self.lab.metrics["asr_ms"], 615000)
        self.assertEqual(len(usage), 41)
        self.assertEqual(self.lab.metrics["wakes"], 41)
        self.assertNotIn("quota_left", self.lab.metrics)
