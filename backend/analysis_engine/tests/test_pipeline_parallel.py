import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from storyforge.config import load_config
from storyforge.contracts import (
    AggregationResult,
    AudioResult,
    MediaInfo,
    MediaTracks,
    OverallAnalysis,
    SpeechResult,
    TimeSpan,
    Track,
    VisualResult,
)
from storyforge.pipeline import analyze_video
from tests.test_core import ROOT


def overall():
    return OverallAnalysis(
        "model", "t", "o", "s", "c", [], [], [], [], [], [], {}, []
    )


def aggregation():
    return AggregationResult(overall(), [], [], {}, [])


class ParallelPipelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = load_config(ROOT / "config.json")

    def test_visual_and_audio_overlap_and_aggregation_waits(self):
        events = []
        lock = threading.Lock()

        def rec(name, phase):
            with lock:
                events.append((name, phase, time.perf_counter()))

        def visual(*args, **kwargs):
            rec("visual", "start")
            time.sleep(0.15)
            rec("visual", "end")
            return VisualResult([], [])

        def audio(*args, **kwargs):
            rec("audio", "start")
            time.sleep(0.15)
            rec("audio", "end")
            return (
                AudioResult(True, [], [], status="ok", warnings=[]),
                SpeechResult(False, [], [], "", "auto", "ok", []),
            )

        def aggregate(*args, **kwargs):
            rec("aggregate", "start")
            return aggregation()

        with tempfile.TemporaryDirectory() as directory, \
             patch("storyforge.pipeline.probe_media", return_value=MediaInfo(Path("x.mp4"), 10000, True)), \
             patch("storyforge.pipeline.split_tracks", return_value=MediaTracks(
                 Track(Path("v"), TimeSpan(0, 10000)), Track(Path("a"), TimeSpan(0, 10000)))), \
             patch("storyforge.pipeline.analyze_visual", side_effect=visual), \
             patch("storyforge.pipeline.analyze_audio_branch", side_effect=audio), \
             patch("storyforge.pipeline.aggregate", side_effect=aggregate):
            result = analyze_video(Path("x.mp4"), Path(directory), self.config)

        times = {(name, phase): value for name, phase, value in events}
        self.assertLess(
            max(times[("visual", "start")], times[("audio", "start")]),
            min(times[("visual", "end")], times[("audio", "end")]),
        )
        self.assertGreaterEqual(
            times[("aggregate", "start")],
            max(times[("visual", "end")], times[("audio", "end")]),
        )
        self.assertEqual(result.status, "ok")

    def test_audio_degradation_makes_result_partial(self):
        with tempfile.TemporaryDirectory() as directory, \
             patch("storyforge.pipeline.probe_media", return_value=MediaInfo(Path("x.mp4"), 10000, True)), \
             patch("storyforge.pipeline.split_tracks", return_value=MediaTracks(
                 Track(Path("v"), TimeSpan(0, 10000)), Track(Path("a"), TimeSpan(0, 10000)))), \
             patch("storyforge.pipeline.analyze_visual", return_value=VisualResult([], [])), \
             patch("storyforge.pipeline.analyze_audio_branch", return_value=(
                 AudioResult(True, [], [], status="partial", warnings=[{"code": "x"}]),
                 SpeechResult(False, [], [], "", "auto", "partial", [{"code": "y"}]),
             )), \
             patch("storyforge.pipeline.aggregate", return_value=aggregation()):
            result = analyze_video(Path("x.mp4"), Path(directory), self.config)
        self.assertEqual(result.status, "partial")
        self.assertTrue(result.warnings)


if __name__ == "__main__":
    unittest.main()