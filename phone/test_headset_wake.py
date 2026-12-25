"""The second analysis alignment must never extend the actual audio or trigger twice."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from wake import HeadsetDetector


class HeadsetWake(unittest.TestCase):
    def test_same_clip_two_alignments_and_single_result(self):
        model = Mock()
        model.np.frombuffer.side_effect = lambda raw, _: Samples(raw)
        stream1, stream2 = Mock(), Mock()
        model.engine.create_stream.side_effect = [stream1, stream2]
        model.engine.is_ready.side_effect = [False, True]
        model.engine.keyword_spotter.get_result.return_value = SimpleNamespace(
            keyword="wake", timestamps=[.56, .60])
        detector = HeadsetDetector(model)
        frames = [bytes(3200)]*4
        sample = SimpleNamespace(frames=frames, loud=2)
        self.assertIsNotNone(detector.feed(frames[-1], sample))
        raw1, raw2 = [s.accept_waveform.call_args.args[1] for s in (stream1, stream2)]
        self.assertEqual(raw2, bytes(160*32)+raw1)
        self.assertEqual(len(frames), 4)
        detector.reset()
        self.assertIsNone(detector.primary.stream)
        self.assertIsNone(detector.alternate.stream)

    def test_first_hit_wins_and_work_is_bounded(self):
        detector = HeadsetDetector(None)
        detector.primary.feed = Mock(return_value=0)
        detector.alternate.feed = Mock(return_value=None)
        self.assertEqual(detector.feed(None, None), 0)
        detector.alternate.feed.assert_not_called()
        detector.primary.feed.return_value = None
        detector.reset()
        for _ in range(60):
            detector.feed(None, None)
        self.assertEqual(detector.alternate.feed.call_count, 18)


class Samples:
    def __init__(self, raw):
        self.raw = raw

    def astype(self, _):
        return self

    def __truediv__(self, _):
        return self.raw
