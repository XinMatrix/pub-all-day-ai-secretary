"""Local streaming drafts and optional, device-scoped speaker similarity.
Enrolment is independent of the diary, backup queue and network ASR.
"""
import asyncio
import functools
import os
from pathlib import Path
import threading

from pc_archive import protect, unprotect

SECONDS = 6
PART = 32000 * SECONDS
MODES = {b"speaker-status/1", b"speaker-enroll/1", b"speaker-forget/1"}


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

    def match(self, profile, audio, context=None, at=None):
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
            if seconds < .65:
                return "short"
            if high < .003:
                return "quiet"
            if high < 2.5*low:
                return "unknown"
            vector = self._extract(x, voiced)
            score = float(vector @ profile)
            return decide(score, seconds, high < .04, vector, context, at)
        except Exception:
            return "unknown"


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
    independent = score >= .65 or (soft and seconds >= 2.5 and score >= .56)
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
    if lab.busy or lab.updating or getattr(lab, "enrolling", False):
        return await respond(b"BUSY")
    lab.enrolling = True
    try:
        owner, generation = owner_id(lab.phone), lab.phone.generation
        file = path(owner)
        if mode == b"speaker-status/1":
            return await respond(b"SET" if file.is_file() else b"EMPTY")
        if mode == b"speaker-forget/1":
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

    def feed(self, number, pcm):
        if not self.pending.full():
            self.pending.put_nowait((number, pcm))

    async def run(self):
        from research import owner_id
        try:
            self.engine = await asyncio.to_thread(models)
            if os.getenv("SECRETARY_VOICE_PROFILES"):
                try:
                    self.profile = await asyncio.to_thread(load, path(owner_id(self.lab.phone)), self.engine)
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
        if self.engine is not None and self.profile is not None:
            return await asyncio.to_thread(self.engine.match, self.profile, audio, self.recent, at)
        return ""
