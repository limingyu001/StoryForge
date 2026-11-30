import tempfile
import unittest
import wave
from pathlib import Path

from storyforge.config import load_config
from storyforge.contracts import TimeSpan, Track
from storyforge.vad import _ranges_from_probabilities, detect_speech_silero
from tests.test_core import ROOT


class VadStateMachineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = load_config(ROOT / "config.json").vad

    def test_silent_probabilities_yield_no_ranges(self):
        self.assertEqual(
            _ranges_from_probabilities([0.1] * 30, 32, self.config, 0, 1000),
            [],
        )

    def test_speech_run_and_silence_onset(self):
        probs = [0.1] * 2 + [0.7] * 10 + [0.1] * 12
        ranges = _ranges_from_probabilities(probs, 32, self.config, 0, 2000)
        self.assertEqual(len(ranges), 1)
        self.assertEqual(ranges[0].start_ms, 64)
        self.assertEqual(ranges[0].end_ms, 64 + 10 * 32)

    def test_hysteresis_keeps_low_probability_inside_speech(self):
        probs = [0.1] * 2 + [0.7] * 10 + [0.4] * 4 + [0.1] * 12
        ranges = _ranges_from_probabilities(probs, 32, self.config, 0, 2000)
        self.assertEqual(len(ranges), 1)
        self.assertEqual(ranges[0].end_ms, 64 + 14 * 32)

    def test_track_offset_is_applied_once(self):
        probs = [0.7] * 10 + [0.1] * 12
        ranges = _ranges_from_probabilities(probs, 32, self.config, 5000, 9000)
        self.assertEqual(ranges[0].start_ms, 5000)

    def test_silence_wav_has_no_ranges(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "silence.wav"
            with wave.open(str(path), "wb") as writer:
                writer.setnchannels(1)
                writer.setsampwidth(2)
                writer.setframerate(16000)
                writer.writeframes(bytes(32000))
            self.assertEqual(
                detect_speech_silero(Track(path, TimeSpan(0, 1000)), self.config),
                [],
            )


if __name__ == "__main__":
    unittest.main()