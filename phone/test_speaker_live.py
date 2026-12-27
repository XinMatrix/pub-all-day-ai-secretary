"""Only synthetic speech and isolated, authenticated loopback fixtures."""
import asyncio
import datetime as dt
import os
from pathlib import Path
import struct
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import bridge
from memory_basis import Evidence, resolve
import speaker_live as live
import transcript_polish as polish


class VoiceDraftTest(unittest.IsolatedAsyncioTestCase):
    def test_restarts_and_original_proof(self):
        now = dt.datetime.now()
        for subject in ("我表姐", "我的同学", "我弟弟"):
            raw = f"{subject}在，{subject}叫林禾，他。"
            self.assertEqual(polish.light(raw), f"{subject}叫林禾。")
            got = resolve(("林禾", "位置"), [
                Evidence("[voice/a]", now, raw),
                Evidence("[voice/b]", now + dt.timedelta(seconds=8), "他在泉州工作。")])
            self.assertIn("泉州", got["brief"])
            self.assertEqual(got["basis"]["entries"][0]["quote"], raw)
        for raw in ("我弟在广州，我弟叫林禾，他在工作", "我妹在，我妹不在", "他说“她在，她叫小叶”", "他有2个，他有3个"):
            self.assertEqual(polish.repair(raw), raw)

    def test_quiet_start_and_silence(self):
        d = bridge.Segmenter(sensitive=True)
        for _ in range(30):
            self.assertIsNone(d.feed(bytes(3200)))
        for _ in range(6):
            d.feed(struct.pack("<h", 115)*1600)
        for _ in range(8):
            clip = d.feed(bytes(3200))
        self.assertIn(struct.pack("<h", 115)*1600, clip)

    async def test_enrollment_does_not_overwrite_on_failure(self):
        import numpy as np
        out = []
        async def drain():
            pass
        engine = SimpleNamespace(enroll=lambda _: np.array([1., 0.], dtype="<f4"))
        writer = SimpleNamespace(write=out.append, drain=drain)
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, SECRETARY_LIVE_MODELS="fixture",
                SECRETARY_VOICE_PROFILES=tmp), patch.object(live, "models", return_value=engine):
            key = Path(tmp)/"phone"
            key.write_bytes(b"fake")
            lab = SimpleNamespace(busy=False, updating=False, phone=SimpleNamespace(file=key, generation=0))
            async def run(mode, data=b""):
                reader = asyncio.StreamReader()
                reader.feed_data(data)
                reader.feed_eof()
                await live.session(lab, mode, reader, writer)
                return out[-1]
            self.assertEqual(await run(b"speaker-status/1"), b"EMPTY\n")
            self.assertEqual(await run(b"speaker-enroll/1", b"short"), b"READY\n")
            self.assertEqual(await run(b"speaker-status/1"), b"EMPTY\n")
            with patch.object(live, "protect", lambda data: b"sealed"):
                self.assertEqual(await run(b"speaker-enroll/1", bytes(3*live.PART)), b"SET\n")
            engine.enroll = lambda _: (_ for _ in ()).throw(ValueError())
            self.assertEqual(await run(b"speaker-enroll/1", bytes(3*live.PART)), b"RETRY\n")
            key.write_bytes(b"other")
            self.assertEqual(await run(b"speaker-status/1"), b"EMPTY\n")
            key.write_bytes(b"fake")
            self.assertEqual(await run(b"speaker-status/1"), b"SET\n")
            self.assertEqual(await run(b"speaker-forget/1"), b"EMPTY\n")
            self.assertEqual(list(Path(tmp).glob("*.v1")), [])

    async def test_preview_is_separate_and_never_reopens_finished_clip(self):
        seen, sent = asyncio.Event(), []
        async def send(msg):
            sent.append(msg)
            seen.set()
        engine = SimpleNamespace(recognize=lambda stream, pcm: (1, "字幕"))
        with patch.object(live, "models", return_value=engine), patch.dict(os.environ, SECRETARY_VOICE_PROFILES=""):
            drafts = live.Drafts(SimpleNamespace(), send)
            task = asyncio.create_task(drafts.run())
            try:
                drafts.feed(1, b"first")
                await asyncio.wait_for(seen.wait(), 3)
                drafts.closed = 1
                drafts.feed(1, b"late")
                drafts.feed(2, b"new")
                seen.clear()
                await asyncio.wait_for(seen.wait(), 3)
                self.assertEqual([s["clip_id"] for s in sent], [1, 2])
                self.assertTrue(all("spoken" not in s and "assistant" not in s for s in sent))
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)


    async def test_model_display_changes_only_reading_copy(self):
        import aiohttp
        from skills80 import reason
        from test_skills80 import Response, choice
        text = "今天嗯天气很好"
        for display in ("今天天气很好", "明天天气很好", "今天天气不好"):
            edits = []
            picked = choice(dict(action="remember", tags=["天气"], display=display))
            with patch("aiohttp.ClientSession.post", return_value=Response(dict(choices=[picked]))):
                async with aiohttp.ClientSession() as client:
                    result = await reason(client, "test", [{"role":"user","content":text}],
                                          True, None, None, caption_edits=edits)
            self.assertEqual(result["text"], text)
            self.assertEqual(edits, ["今天天气很好。"] if display=="今天天气很好" else [])

    def test_speech_quality_and_conservative_negative(self):
        import numpy as np
        m = live.Models.__new__(live.Models)
        m.np = np
        m._extract = lambda samples, blocks: np.array([1.,0.])
        p = np.array([1.,0.])
        for signal, expected in ((bytes(64000),"quiet"), (struct.pack("<h",900)*8000,"short"),
                                 (struct.pack("<h",800)*48000,"unknown"),
                                 (struct.pack("<h",240)*16000+bytes(32000),"self")):
            self.assertEqual(m.match(p, signal), expected)
        self.assertEqual(live.decide(.58, 3, True, p), "self")
        self.assertNotEqual(live.decide(.58, 3, False, p), "self")
        self.assertNotEqual(live.decide(.58, 1.5, True, p), "self")
        self.assertEqual(live.decide(.12, 4, False, p), "different")
        self.assertNotEqual(live.decide(.12, 4, True, p), "different")
        self.assertNotEqual(live.decide(.12, .7, False, p), "different")

    def test_recent_match_expires_and_cannot_chain_or_override_a_new_voice(self):
        import numpy as np
        c = live.RecentVoice()
        a, b = np.eye(2)
        self.assertEqual(live.decide(.7, 3, False, a, c, 0), "self")
        self.assertEqual(live.decide(.45, 1.4, False, a, c, 17), "self")
        self.assertNotEqual(live.decide(.45, 1.4, False, b, c, 20), "self")
        self.assertNotEqual(live.decide(.45, 1.4, False, a, c, 27), "self")
        self.assertEqual(live.decide(.7, 3, False, a, c, 30), "self")
        self.assertEqual(live.decide(.19, 3, False, b, c, 32), "different")
        self.assertNotEqual(live.decide(.45, 1.4, False, a, c, 35), "self")
        self.assertIsNone(live.RecentVoice().example)


class SpeakerReviewTest(unittest.TestCase):
    def setUp(self):
        import numpy as np
        self.turns = live.VoiceTurns()
        self.owner, self.a, self.b = np.eye(3)

    def add(self, i, v, score, label="unknown", secs=3, db=-19, text="陈述。", at=None):
        return self.turns.add(i, i*3 if at is None else at, text, label, live.Sample(v, score, secs, db))

    def test_later_owner_resolves_short_and_never_trains_from_revision(self):
        self.add(1, self.owner, .48, "short", .55)
        self.assertEqual(self.add(2, self.owner, .82, "self"),
                         ("self", [{"clip_id": 1, "speaker":"self"}]))
        self.assertFalse(self.turns.recent[0].anchor)
        self.assertEqual(self.add(3, self.owner, .43, at=32), ("unknown", []))

    def test_conversation_and_relative_level_need_voice_evidence(self):
        import numpy as np
        match = .67*self.owner + np.sqrt(1-.67**2)*self.a
        self.add(1, self.owner, .82, "self", text="你什么时候出发？")
        self.assertEqual(self.add(2, match, .45)[0], "unknown")
        self.assertEqual(self.add(3, self.b, .45)[0], "unknown")
        self.assertEqual(self.add(4, match, .45, db=-40)[0], "unknown")
        self.assertEqual(self.add(5, match, .45)[0], "self")

    def test_different_speakers_never_merge_or_inherit_owner_from_text(self):
        self.assertEqual(self.add(1, self.a, .12, "different")[0], "guest_A")
        self.assertEqual(self.add(2, self.b, .10, "different")[0], "guest_B")
        self.assertEqual(self.add(3, self.a, .31, "short", .8)[0], "guest_A")
        self.assertEqual(self.add(4, self.b, .24)[0], "guest_B")
        self.assertEqual(self.add(5, self.owner, .8, "self"), ("self", []))
        self.assertEqual(live.VoiceTurns().add(1,1,"", "short",None), ("short",[]))

    def test_guest_pair_and_boundary(self):
        self.assertEqual(self.add(1, self.b, .38), ("unknown",[]))
        self.assertEqual(self.add(2, self.b, .39),
                         ("guest_A",[{"clip_id":1, "speaker":"guest_A"}]))
        self.assertEqual(self.add(1, self.b, .39), ("unknown",[]))
        self.assertFalse(self.turns.guests)
        for i in range(2,33):
            self.add(i,self.a,.5,at=4+i/10)
        self.assertLessEqual(len(self.turns.recent),16)

    def test_no_retag_without_clear_acoustic_separation(self):
        self.add(1,self.owner,.88,"self")
        self.add(2,self.owner,.51,"unknown",db=-44)
        self.assertFalse(self.turns.guests)
        self.assertEqual(self.add(3,self.a,.52)[0],"unknown")
        self.assertEqual(self.add(4,self.a,.53)[0],"guest_A")
        self.assertEqual(self.add(5,self.b,.51)[0],"unknown")
        self.assertEqual(self.add(6,self.b,.53)[0],"guest_B")

    def test_tiny_or_missing_audio_does_not_inherit_identity(self):
        self.add(1, self.owner,.82,"self")
        for i,label in enumerate(["quiet", "short", "unknown", ""],2):
            self.assertEqual(self.turns.add(i,i*3,"我",label,None), (label,[]))

    def test_two_independent_turns_can_resolve_but_not_train(self):
        import numpy as np
        weak=.615*self.owner + np.sqrt(1-.615**2)*self.b
        self.add(1,self.owner,.8,"self")
        self.assertEqual(self.add(2,weak,.51)[0],"unknown")
        self.assertEqual(self.add(3,self.owner,.82,"self")[1],[{"clip_id":2,"speaker":"self"}])
        self.assertFalse(self.turns.recent[1].anchor)
        self.assertNotEqual(self.add(4,weak,.51,at=35)[0],"self")

    def test_similar_guest_blocks_consensus(self):
        import numpy as np
        weak=.615*self.owner + np.sqrt(1-.615**2)*self.b
        self.add(1,self.owner,.8,"self")
        self.add(2,self.b,.1,"different")
        self.add(3,self.owner,.82,"self")
        self.assertNotEqual(self.add(4,weak,.51)[0],"self")

    def test_moderate_soft_phrase_requires_strong_similarity(self):
        self.assertEqual(live.decide(.63,1.8,True,self.owner),"self")
        for score,secs,soft in [(.6,1.8,True),(.63,1.,True),(.63,1.8,False)]:
            self.assertNotEqual(live.decide(score,secs,soft,self.owner),"self")
