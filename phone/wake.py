"""Optional, preloaded detector for the existing 16 kHz mono feed. One stream per client."""
import hashlib
import time
from pathlib import Path

# sherpa-onnx-kws-zipformer-wenetspeech-3.3M-2024-01-01, int8 only.
_SUFFIX = "-epoch-99-avg-1-chunk-16-left-64.int8.onnx"
_DIGEST = {
    "encoder": "dd784973fc9d2fabb3b800d6dcd20fc3b0ca84f8e2415afe54b032878e447f4d",
    "decoder": "ed83454004d5bd16d831eaf00adcd181ed7734886aab6ef440f3ffa5aa3cfe3b",
    "joiner": "f79760052b87239e325f0567c752ad3130b30d92effb847d4307743c20c59a24",
    "tokens": "72316508d9119696145abc6f1f8cdc46287535c34e5ce7e595f845cb1499cf2e",
}


class Model:
    def __init__(self, folder):
        import numpy
        import sherpa_onnx
        self.np = numpy
        paths = {}
        for name, expected in _DIGEST.items():
            path = folder / ("tokens.txt" if name == "tokens" else name + _SUFFIX)
            if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
                raise ValueError("Unexpected KWS files")
            paths[name] = str(path)
        self.engine = sherpa_onnx.KeywordSpotter(
            **paths, keywords_file=str(Path(__file__).with_name("wake_tokens.txt")),
            num_threads=1, keywords_score=1., keywords_threshold=.25)
        self.engine.create_stream()

    def session(self):
        return Detector(self)

    def headset_session(self):
        return HeadsetDetector(self)


class HeadsetDetector:
    """BLE input has hard gated boundaries. Use two alignments at the same threshold."""
    def __init__(self, model):
        self.primary = Detector(model)
        self.alternate = Detector(model, 160)
        self.frames = 0

    def feed(self, frame, segment):
        self.frames += 1
        hit = self.primary.feed(frame, segment)
        if hit is not None or self.frames > 18:
            return hit
        return self.alternate.feed(frame, segment)

    def reset(self):
        self.frames = 0
        self.primary.reset()
        self.alternate.reset()


class Detector:
    def __init__(self, model, extra_ms=0):
        self.model = model
        self.extra_ms = extra_ms
        self.stream = None
        self.elapsed = self.onset = 0

    def reset(self):
        self.stream = None

    def feed(self, frame, segment):
        # Start with the segmenter's pre-roll, including the frame that confirmed onset.
        # Keep decoding through the first silence, then discard state at the clip boundary.
        if not segment.frames or (self.stream is None and len(segment.frames) > 4):
            return None
        m = self.model
        if self.stream is None:
            self.stream = m.engine.create_stream()
            # Normalize the analysis window only. No silence is inserted into
            # the audio sent to ASR, saved on disk or delivered to the user.
            onset_frames = max(0, len(segment.frames) - (1 if segment.loud == 1 else 2))
            frames = [bytes(len(frame))] * (4 - onset_frames) + segment.frames
            if self.extra_ms:
                frames.insert(0, bytes(32 * self.extra_ms))
            self.onset = 400 + self.extra_ms
            self.elapsed = 0
        else:
            frames = [frame]
        self.elapsed += sum(map(len, frames)) // 32
        data = m.np.frombuffer(b"".join(frames), "<i2").astype("float32") / 32768
        self.stream.accept_waveform(16000, data)
        while m.engine.is_ready(self.stream):
            m.engine.decode_stream(self.stream)
            hit = m.engine.keyword_spotter.get_result(self.stream)
            if hit.keyword and hit.timestamps:
                offset = round(hit.timestamps[0]*1000) - self.onset
                if -100 <= offset <= 400:
                    # Token timestamp is not the acoustic end or the phone playback time.
                    return max(0, self.elapsed - round(hit.timestamps[-1]*1000))
        return None


class Receipts:
    """Acknowledge one wake per clip. Mobile receipts are diagnostic only."""
    def __init__(self, lab):
        self.lab = lab
        self.last_id = 0
        self.pending = {}

    def wake(self, clip_id, source, ms):
        if clip_id <= self.last_id:
            return None
        self.last_id = clip_id
        if len(self.pending) >= 8:
            self.pending.pop(next(iter(self.pending)))
        self.pending[clip_id & 127] = (clip_id, time.monotonic())
        self.lab.metrics["wakes"] = self.lab.metrics.get("wakes", 0) + 1
        ref = "末音素后约" if source == "声音" else "切片完成后"
        text = f"已唤醒 #{clip_id} · {source} · {ref} {ms} ms"
        self.lab.note(text)
        return {"text": text, "wake_id": clip_id, "wake_source": source}

    def receive(self, flags):
        item = self.pending.pop((flags >> 20) & 127, None)
        if item:
            clip_id, start = item
            ok = not flags & 0x08000000
            field = "chimes" if ok else "chime_errors"
            self.lab.metrics[field] = self.lab.metrics.get(field, 0) + 1
            state = "播放完成" if ok else "静音或未完成"
            if ok and getattr(self.lab, 'headset_link', None):
                state = "蓝牙已发送，听感待确认"
            ms = round(1000*(time.monotonic()-start))
            self.lab.note(f"手机双响 #{clip_id} · {state} · 下发至回执 {ms} ms")
