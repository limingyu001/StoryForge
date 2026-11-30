import unittest
from pathlib import Path

from storyforge.config import load_config
from storyforge.contracts import (
    ChangeSignal,
    ExcludedVisualRange,
    Segment,
    TimeSpan,
    Track,
)
from storyforge.visual import (
    FrameStat,
    _select_points,
    build_change_signals,
)
from tests.test_core import ROOT


class ChangeSignalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = load_config(ROOT / "config.json").visual

    def signal(self, before=4000, after=5000, strength=50.0):
        return ChangeSignal(
            signal_id="signal_0001",
            segment_id="scene_0001",
            source="diff_peak",
            peak_ms=after,
            span=TimeSpan(before, after),
            strength=strength,
            before_ms=before,
            after_ms=after,
            pair_complete=True,
        )

    def test_change_pair_is_selected_and_anchor_yields(self):
        segment = Segment("scene_0001", TimeSpan(0, 10000))
        points = _select_points(segment, [self.signal()], [], self.config)
        by_time = {point.timestamp_ms: point for point in points}
        self.assertEqual(by_time[4000].reason, "change")
        self.assertEqual(by_time[5000].reason, "change")
        self.assertEqual(by_time[4000].signal_id, "signal_0001")
        self.assertLessEqual(len(points), self.config.max_frames_per_segment)

    def test_budget_is_respected(self):
        segment = Segment("scene_0001", TimeSpan(0, 10000))
        signals = [
            ChangeSignal(
                signal_id=f"signal_{index:04d}",
                segment_id="scene_0001",
                source="diff_peak",
                peak_ms=index * 500,
                span=TimeSpan(max(0, index * 500 - 500), index * 500),
                strength=float(index),
                before_ms=max(0, index * 500 - 500),
                after_ms=index * 500,
                pair_complete=True,
            )
            for index in range(20)
        ]
        points = _select_points(segment, signals, [], self.config)
        self.assertLessEqual(len(points), self.config.max_frames_per_segment)

    def test_all_excluded_still_yields_representative(self):
        segment = Segment("scene_0001", TimeSpan(0, 1000))
        excluded = [ExcludedVisualRange(TimeSpan(0, 500), "black_screen")]
        points = _select_points(segment, [], excluded, self.config)
        self.assertEqual(len(points), 1)
        self.assertEqual(points[0].reason, "representative")

    def test_diff_peak_builds_before_after_pair(self):
        segment = Segment("scene_0001", TimeSpan(0, 10000))
        video = Track(Path("unused.mp4"), TimeSpan(0, 10000))
        stats = [FrameStat(t, 0.0, 50, 100) for t in range(0, 10000, 1000)]
        stats[3] = FrameStat(3000, 50.0, 50, 100)
        signals = build_change_signals(stats, [], [segment], video, [], self.config)
        self.assertEqual(len(signals), 1)
        signal = signals[0]
        self.assertEqual(signal.source, "diff_peak")
        self.assertEqual(signal.span, TimeSpan(2000, 3000))
        self.assertTrue(signal.pair_complete)

    def test_scene_cut_is_split_across_segments(self):
        segments = [
            Segment("scene_0001", TimeSpan(0, 5000)),
            Segment("scene_0002", TimeSpan(5000, 10000)),
        ]
        video = Track(Path("unused.mp4"), TimeSpan(0, 10000))
        stats = [FrameStat(t, 30.0, 50, 100) for t in range(1000, 10000, 1000)]
        signals = build_change_signals(stats, [5000], segments, video, [], self.config)
        cuts = [signal for signal in signals if signal.source == "scene_cut"]
        self.assertEqual({signal.segment_id for signal in cuts}, {"scene_0001", "scene_0002"})
        self.assertTrue(all(not signal.pair_complete for signal in cuts))

    def test_excluded_change_points_are_not_selected(self):
        segment = Segment("scene_0001", TimeSpan(0, 10000))
        excluded = [ExcludedVisualRange(TimeSpan(4000, 6000), "black_screen")]
        points = _select_points(segment, [self.signal()], excluded, self.config)
        self.assertTrue(all(not 4000 <= point.timestamp_ms < 6000 for point in points))

    def test_change_cap_keeps_strongest_signals(self):
        segment = Segment("scene_0001", TimeSpan(0, 30000))
        signals = [
            ChangeSignal(
                signal_id=f"signal_{index:04d}",
                segment_id="scene_0001",
                source="diff_peak",
                peak_ms=index * 2000 + 1000,
                span=TimeSpan(index * 2000, index * 2000 + 1000),
                strength=float(index),
                before_ms=index * 2000,
                after_ms=index * 2000 + 1000,
                pair_complete=True,
            )
            for index in range(1, 13)
        ]
        points = _select_points(segment, signals, [], self.config)
        changes = [point for point in points if point.reason == "change"]
        self.assertLessEqual(len(changes), self.config.max_change_frames_per_segment)
        self.assertLessEqual(len(points), self.config.max_frames_per_segment)
        # Strongest signals are 12, 11, 10, 9: with 8 change slots each gets a pair.
        self.assertEqual(
            {point.signal_id for point in changes},
            {f"signal_{index:04d}" for index in (9, 10, 11, 12)},
        )


if __name__ == "__main__":
    unittest.main()