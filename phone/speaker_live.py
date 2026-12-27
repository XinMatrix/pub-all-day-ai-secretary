"""Local streaming drafts and optional, device-scoped speaker similarity.
Enrolment is independent of the diary, backup queue and network ASR.
"""
import asyncio
from dataclasses import dataclass
import functools
import math
import os
from pathlib import Path
import threading

from pc_archive import protect, unprotect
import speaker_memory

SECONDS = 6
PART = 32000 * SECONDS
MODES = {b"speaker-edit/1", b"speaker-status/1", b"speaker-enroll/1", b"speaker-forget/1"}


class Models:
    def __init__(self, root):
        import numpy
        import sherpa_onnx as s
        self.np = numpy
        self.asr = s.OnlineRecognizer.from_transducer(
            tokens=str(root/"tokens.txt"), encoder=str(root/"encoder.int8.onnx"),
            decoder=str(root/"decoder.onnx"), joiner=str(root/"joiner.int8.onnx"),
            num_threads=2)
        cfg = s.SpeakerEmbeddingExtractorConfig(
            model=str(root/"3dspeaker_speech_campplus_sv_zh-cn_16k-common.onnx"), num_threads=1)
        self.speaker = s.SpeakerEmbeddingExtractor(cfg)
        self.lock = threading.Lock()

    def samples(self, pcm):
        return self.np.frombuffer(pcm, dtype="<i2").astype("float32") / 32768

    def recognize(self, stream, pcm, finish=False):
        with self.lock:
            if stream is None:
                stream = self.asr.create_stream()
            stream.accept_waveform(16000, self.samples(pcm))
            if finish:
                stream.accept_waveform(16000, self.np.zeros(12800, dtype="float32"))
                stream.input_finished()
            while self.asr.is_ready(stream):
                self.asr.decode_stream(stream)
            return stream, self.asr.get_result(stream).strip()[-120:]

    def vector(self, pcm, enrollment=False):
        x = self.samples(pcm)
        levels = self.np.sqrt((x.reshape(-1, 800)**2).mean(axis=1))
        voiced = self.np.flatnonzero(levels > max(.002, float(levels.max())*.05))
        if len(voiced) < (34 if enrollment else 14) or (abs(x) > .995).mean() > .04:
            raise ValueError("weak or clipped speech")
        if enrollment and len(self.recognize(None, pcm, True)[1]) < 4:
            raise ValueError("too little speech")
        return self._extract(x, voiced)

    def _extract(self, x, voiced):
        x = x[max(0, voiced[0]-2)*800:(voiced[-1]+3)*800]
        with self.lock:
            stream = self.speaker.create_stream()
            stream.accept_waveform(16000, x)
            stream.input_finished()
            if not self.speaker.is_ready(stream):
                raise ValueError("insufficient audio")
            return self.unit(self.speaker.compute(stream))

    def unit(self, values):
        v = self.np.asarray(values, dtype="<f4")
        norm = self.np.linalg.norm(v)
        if v.shape != (self.speaker.dim,) or not self.np.isfinite(norm) or norm < 1e-6:
            raise ValueError("invalid embedding")
        return v / norm

    def enroll(self, audio):
        if len(audio) != 3 * PART:
            raise ValueError("duration")
        samples = [self.vector(audio[i:i+PART], True) for i in range(0, len(audio), PART)]
        if any(a @ b < .50 for i, a in enumerate(samples) for b in samples[:i]):
            raise ValueError("inconsistent speaker")
        return self.unit(sum(samples))

    def match(self, profile, audio, context=None, at=None, observe=None):
        if profile is None:
            return ""
        try:
            x = self.samples(audio)
            levels = self.np.sqrt((x.reshape(-1, 800)**2).mean(axis=1))
            if len(levels) < 10:
                return "short"
            if (abs(x) > .995).mean() > .04:
                return "unknown"
            # Count voiced 50 ms blocks, not the pre-roll and quiet tail. A
            # single loud click must not set the threshold for the whole clip.
            low, high = self.np.percentile(levels, [15, 90])
            if high < .0015:
                return "quiet"
            voiced = self.np.flatnonzero(levels > max(.001, high*.10))
            seconds = len(voiced)*.05
            if seconds < .65 and (observe is None or seconds < .45):
                return "short"
            if high < .003:
                return "quiet"
            if high < 2.5*low:
                # Continuous speech or noise suppression can remove every long
                # pause. Require modulation inside the 50 ms windows instead.
                fine = self.np.sqrt((x.reshape(-1, 160)**2).mean(axis=1))
                floor, peak = self.np.percentile(fine, [10, 90])
                if seconds < 1.2 or peak < 3*floor:
                    return "unknown"
            vector = self._extract(x, voiced)
            score = float(vector @ profile)
            if observe is not None:
                observe(Sample(vector, score, seconds, 20*math.log10(high)))
            if seconds < .65:
                return "short"
            return decide(score, seconds, high < .04, vector, context, at)
        except Exception:
            return "unknown"


@dataclass
class Sample:
    vector: object
    score: float
    seconds: float
    db: float


@dataclass
class Turn:
    number: int
    at: float
    sample: Sample
    question: bool
    label: str
    anchor: bool = False


class VoiceTurns:
    """One connection only. Keep acoustic features and turn shape, never words or PCM."""
    def __init__(self):
        self.recent = []
        self.guests = {}

    def _guest(self, sample, create):
        # Only strong independent evidence may start a new cluster. A weak
        # match never trains the registered profile or a guest prototype.
        matches = sorted(((float(sample.vector @ vector), key)
                          for key, vector in self.guests.items()), reverse=True)
        if matches and matches[0][0] >= .64 and matches[0][0] >= sample.score + .18:
            if len(matches) == 1 or matches[0][0] - matches[1][0] >= .09:
                return matches[0][1]
        elif create and len(matches) < 8 and (not matches or matches[0][0] < .50):
            key = "guest_" + chr(65 + len(matches))
            self.guests[key] = sample.vector
            return key
        return ""

    def _resolve(self, turn):
        sample = turn.sample
        choices = {}
        owner_support = []
        rival = 0.
        for ref in self.recent:
            if not ref.anchor or ref is turn:
                continue
            owner = ref.label == "self"
            sim = float(sample.vector @ ref.sample.vector)
            if not owner:
                rival = max(rival, sim)
            if (owner and sample.score < .35) or (not owner and sample.score > .59):
                continue
            if (owner and sample.score >= .49 and sample.seconds >= .85 and
                    abs(sample.db-ref.sample.db) <= 8 and sim >= .58 and
                    not (ref.question and ref.number+1 == turn.number)):
                owner_support.append(sim)
            if sim < (.64 if sample.seconds >= 1 else .70):
                continue
            if not owner and sim < sample.score + .18:
                continue
            # Relative level is a weak cue, not an estimate of distance.
            gap = abs(sample.db - ref.sample.db)
            weight = sim + (.035 if gap <= 5 else -.05 if gap > 13 else 0)
            earlier, later = sorted((ref, turn), key=lambda t: t.number)
            if later.number == earlier.number + 1 and earlier.question and not later.question:
                weight -= .06
            elif owner and sample.score >= .45:
                weight += .02
            choices[ref.label] = max(choices.get(ref.label, 0), weight)
        # Two independent nearby owner turns, never an inference chain.
        if len(owner_support) >= 2:
            first, second = sorted(owner_support, reverse=True)[:2]
            if first + second >= 1.22 and second - rival >= .12:
                choices["self"] = max(choices.get("self", 0.), .78)
        ranking = sorted(((v, k) for k, v in choices.items()), reverse=True)
        if ranking and ranking[0][0] >= (.70 if sample.seconds >= 1 else .77):
            if len(ranking) == 1 or ranking[0][0] - ranking[1][0] >= .09:
                return ranking[0][1]
        return ""

    def add(self, number, at, text, label, sample):
        if self.recent and (number <= self.recent[-1].number or at < self.recent[-1].at):
            self.recent.clear()
            self.guests.clear()
        self.recent = [t for t in self.recent[-15:] if at - t.at <= 25]
        if sample is None:
            return label, []
        question = text.rstrip(" 。.！!").endswith(("?", "？", "吗", "么", "呢"))
        turn = Turn(number, at, sample, question, label)
        self.recent.append(turn)
        if label == "self":
            turn.anchor = sample.seconds >= 2 and decide(
                sample.score, sample.seconds, sample.db < 20*math.log10(.04), sample.vector) == "self"
        elif sample.seconds >= 1.3 and sample.score < .59:
            guest = self._guest(sample, label == "different")
            if not guest and sample.seconds >= 1.8:
                # Two independently clear utterances well away from the owner
                # can establish another voice, even when quiet on a headset.
                for prev in self.recent[:-1]:
                    if prev.anchor or prev.label == "self" or prev.sample.seconds < 1.8:
                        continue
                    other = prev.sample
                    similarity = float(other.vector @ sample.vector)
                    separate = other.score < .45 and sample.score < .45 and other.score + sample.score < .82
                    # For voices closer to the profile require a clear contrast
                    # with actual, independently recognised speech nearby.
                    if not separate and other.score < .59:
                        owners = [r.sample.vector for r in self.recent if r.anchor and r.label == "self"]
                        if owners:
                            nearest = max(max(float(v @ other.vector), float(v @ sample.vector)) for v in owners)
                            separate = nearest < .60 and similarity >= .78 and similarity - max(
                                nearest, other.score, sample.score) >= .21
                    if separate and similarity >= .71:
                        guest = self._guest(sample, True)
                        break
            if guest:
                turn.label, turn.anchor = guest, sample.seconds >= 1.8
        updates = []
        for item in self.recent:
            if item.anchor or item.label == "self" or item.label.startswith("guest_"):
                continue
            resolved = self._resolve(item)
            if resolved and (item.label != "different" or resolved != "self"):
                item.label = resolved
                if item is not turn:
                    updates.append({"clip_id": item.number, "speaker": resolved})
        return turn.label, updates


class RecentVoice:
    """One independent match per listening session, never a profile update."""
    def __init__(self):
        self.example = None
        self.when = None

    def reset(self):
        self.example = self.when = None


def decide(score, seconds, soft, vector, context=None, at=None):
    # Similar timbres can overlap on short samples. Lower the threshold only
    # with substantial active speech under attenuation, not just low gain.
    independent = score >= .65 or (soft and (
        (seconds >= 2.5 and score >= .56) or (seconds >= 1.6 and score >= .62)))
    if independent:
        if context is not None and at is not None and seconds >= 2:
            context.example, context.when = vector, at
        return "self"
    if context is not None and context.example is not None:
        if at is None or not 0 <= at-context.when <= 25:
            context.reset()
        elif seconds >= 1.0 and score >= .35 and float(vector @ context.example) >= .62:
            # Cannot seed or prolong a match from a contextual decision.
            return "self"
    if seconds >= 2 and score < .25 and not soft:
        if context is not None:
            context.reset()
        return "different"
    if seconds < 1:
        return "short"
    return "quiet" if soft and score < .35 else "unknown"


@functools.lru_cache(maxsize=1)
def models():
    return Models(Path(os.environ["SECRETARY_LIVE_MODELS"]))


def path(owner):
    return Path(os.environ["SECRETARY_VOICE_PROFILES"]) / (owner + ".v1")


def save(file, vector):
    file.parent.mkdir(parents=True, exist_ok=True)
    temp = file.with_suffix(".stage")
    temp.write_bytes(protect(vector.tobytes()))
    temp.replace(file)


def load(file, engine):
    if file.is_file():
        return engine.unit(engine.np.frombuffer(unprotect(file.read_bytes()), dtype="<f4"))


async def session(lab, mode, reader, writer):
    from research import owner_id

    async def respond(value):
        writer.write(value + b"\n")
        await writer.drain()

    if not os.getenv("SECRETARY_LIVE_MODELS") or not os.getenv("SECRETARY_VOICE_PROFILES"):
        return await respond(b"OFF")
    if mode == b"speaker-edit/1":
        return await speaker_memory.request(lab, reader, writer)
    if lab.busy or lab.updating or getattr(lab, "enrolling", False):
        return await respond(b"BUSY")
    lab.enrolling = True
    try:
        owner, generation = owner_id(lab.phone), lab.phone.generation
        file = path(owner)
        if mode == b"speaker-status/1":
            return await respond(b"SET" if file.is_file() else b"EMPTY")
        if mode == b"speaker-forget/1":
            await asyncio.to_thread(speaker_memory.clear, owner, True)
            file.unlink(missing_ok=True)
            return await respond(b"EMPTY")
        if mode != b"speaker-enroll/1":
            return await respond(b"OFF")
        await respond(b"READY")
        audio = await asyncio.wait_for(reader.readexactly(3*PART), 30)
        engine = await asyncio.to_thread(models)
        try:
            vector = await asyncio.to_thread(engine.enroll, audio)
        except ValueError:
            return await respond(b"RETRY")
        if generation != lab.phone.generation or owner_id(lab.phone) != owner or lab.busy:
            return await respond(b"BUSY")
        if file.is_file():
            await asyncio.to_thread(speaker_memory.clear, owner, True)
        save(file, vector)
        await respond(b"SET")
    except (asyncio.IncompleteReadError, asyncio.TimeoutError, ConnectionError):
        return
    except Exception:
        await respond(b"ERROR")
    finally:
        lab.enrolling = False


class Drafts:
    """Skip previews, never original audio, if recognition cannot keep up."""
    def __init__(self, lab, send):
        self.lab, self.send = lab, send
        self.pending = asyncio.Queue(maxsize=48)
        self.closed = 0
        self.engine = self.profile = None
        self.recent = RecentVoice()
        self.turns = VoiceTurns()
        self.learning = None
        self.sample = None

    def feed(self, number, pcm):
        if not self.pending.full():
            self.pending.put_nowait((number, pcm))

    async def run(self):
        from research import owner_id
        try:
            self.engine = await asyncio.to_thread(models)
            if os.getenv("SECRETARY_VOICE_PROFILES"):
                try:
                    owner = owner_id(self.lab.phone)
                    self.profile = await asyncio.to_thread(load, path(owner), self.engine)
                    if self.profile is not None:
                        self.learning = speaker_memory.Learning(owner, self.engine)
                except Exception:
                    self.lab.note("无法读取声纹，请检查或重新录入")
            last, stream, shown = 0, None, ""
            while True:
                number, pcm = await self.pending.get()
                if number <= self.closed:
                    continue
                if number != last:
                    last, stream, shown = number, None, ""
                stream, text = await asyncio.to_thread(self.engine.recognize, stream, pcm)
                if text and text != shown and number > self.closed:
                    shown = text
                    await self.send(dict(text="实时字幕", draft=text, clip_id=number))
        except Exception:
            self.lab.note("本地字幕或声纹暂不可用，保留正常转写")

    async def identify(self, audio, at):
        self.sample = None
        if self.engine is not None and self.profile is not None:
            samples = []
            label = await asyncio.to_thread(self.engine.match, self.profile, audio,
                                            self.recent, at, samples.append)
            self.sample = samples[0] if samples else None
            return label
        return ""

    def review(self, number, at, text, label):
        sample, self.sample = self.sample, None
        return self.turns.add(number, at, text, label, sample)
