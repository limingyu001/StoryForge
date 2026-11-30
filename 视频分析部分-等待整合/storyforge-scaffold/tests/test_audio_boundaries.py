import array
import math
import os
import random
import tempfile
import unittest
import wave
from dataclasses import replace
from pathlib import Path

from storyforge.audio import _clip_span, extract_event_clips
from storyforge.audio_boundaries import refine_event_boundaries
from storyforge.config import load_config
from storyforge.contracts import SoundEvent, SoundLabel, TimeSpan, Track
from tests.test_core import ROOT


def write_signal(path, duration_ms, bursts=(), rate=16000, noise=0):
    total = round(duration_ms * rate / 1000)
    rng = random.Random(42)
    samples = array.array("h", (round(rng.uniform(-noise, noise) * 32767) for _ in range(total))) if noise else array.array("h", [0]) * total
    for start, end, amplitude in bursts:
        first, last = round(start * rate / 1000), min(total, round(end * rate / 1000))
        for index in range(first, last):
            samples[index] = max(-32768, min(32767, samples[index] + round(amplitude * 32767 * math.sin(index * math.tau * 440 / rate))))
    if os.sys.byteorder != "little":
        samples.byteswap()
    with wave.open(str(path), "wb") as writer:
        writer.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        writer.writeframes(samples.tobytes())


class BoundaryCoreTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.path = self.root / "audio.wav"
        write_signal(self.path, 10000)
        self.track = Track(self.path, TimeSpan(0, 10000))
        self.config = load_config(ROOT / "config.json").audio

    def test_speech_uses_vad_first_and_last_evidence(self):
        event = SoundEvent("old", TimeSpan(0, 10000), "Speech", .9, 1)
        refined, audit = refine_event_boundaries(self.track, [event], [TimeSpan(1230, 2010), TimeSpan(4020, 6780)], self.config)
        self.assertEqual(refined[0].span, TimeSpan(1230, 6780))
        self.assertEqual(audit[0].coarse_span, event.span)
        self.assertEqual((audit[0].method, audit[0].analysis_hop_ms), ("vad", 30))

    def test_speech_without_vad_is_not_invented_or_deleted(self):
        event = SoundEvent("old", TimeSpan(0, 10000), "Speech", .9, 1)
        refined, audit = refine_event_boundaries(self.track, [event], [], self.config)
        self.assertEqual(refined[0].span, event.span)
        self.assertEqual(audit[0].reason, "no_speech_evidence")

    def test_mixed_classes_do_not_use_total_energy_as_class_evidence(self):
        events = [SoundEvent("speech", TimeSpan(0, 10000), "Speech", .9, 1),
                  SoundEvent("bird", TimeSpan(1000, 8000), "Bird", .6, 1)]
        refined, audit = refine_event_boundaries(self.track, events, [TimeSpan(500, 9500)], self.config)
        bird = next(e for e in refined if e.label == "Bird")
        decision = next(e for e in audit if e.label == "Bird")
        self.assertEqual(bird.span, events[1].span)
        self.assertEqual((decision.method, decision.reason), ("coarse", "overlapping_sound_classes"))

    def test_disabled_refinement_preserves_historical_events(self):
        events = [SoundEvent("event_0000", TimeSpan(0, 10000), "Bird", .8, 1)]
        refined, audit = refine_event_boundaries(self.track, events, [], replace(self.config, enable_boundary_refinement=False))
        self.assertEqual(refined, events)
        self.assertEqual(audit[0].reason, "disabled")

    def test_no_events_needs_no_file(self):
        self.assertEqual(refine_event_boundaries(Track(Path("missing"), TimeSpan(0, 1)), [], [], self.config), ([], []))

    def test_track_offset_is_applied_once_for_vad(self):
        track = Track(self.path, TimeSpan(5000, 15000))
        event = SoundEvent("old", track.span, "Speech", .9, 1)
        refined, _ = refine_event_boundaries(track, [event], [TimeSpan(6230, 11780)], self.config)
        self.assertEqual(refined[0].span, TimeSpan(6230, 11780))

    def test_refinement_does_not_expand_to_vad_outside_coarse_span(self):
        event = SoundEvent("old", TimeSpan(2000, 3000), "Speech", .9, 1)
        refined, _ = refine_event_boundaries(self.track, [event], [TimeSpan(0, 10000)], self.config)
        self.assertEqual(refined[0].span, event.span)

    def test_event_order_ids_and_audit_remain_linked_after_trimming(self):
        events = [SoundEvent("old_speech", TimeSpan(0, 10000), "Speech", .9, 1),
                  SoundEvent("old_bird", TimeSpan(5000, 6000), "Bird", .8, 1)]
        refined, audit = refine_event_boundaries(self.track, events, [TimeSpan(8000, 9000)], self.config)
        self.assertEqual([e.label for e in refined], ["Bird", "Speech"])
        self.assertEqual([e.event_id for e in refined], [e.event_id for e in audit])
        self.assertEqual([e.original_event_id for e in audit], ["old_bird", "old_speech"])

    def test_non_speech_clip_keeps_padding_without_vad_extension(self):
        event = SoundEvent("e", TimeSpan(2000, 3000), "Clapping", .8, 1)
        clips = extract_event_clips(self.track, [event], [TimeSpan(0, 10000)], self.root, self.config)
        self.assertEqual(clips[0].trim_span, TimeSpan(1995, 3005))

    def test_speech_clip_extension_is_bounded(self):
        event = SoundEvent("e", TimeSpan(2000, 3000), "Speech", .8, 1)
        clips = extract_event_clips(self.track, [event], [TimeSpan(0, 10000)], self.root, self.config)
        self.assertEqual(clips[0].trim_span, TimeSpan(1795, 3205))

    def test_zero_speech_extension_still_keeps_five_ms_padding(self):
        event = SoundEvent("e", TimeSpan(2000, 3000), "Speech", .8, 1)
        clips = extract_event_clips(self.track, [event], [TimeSpan(0, 10000)], self.root,
                                    replace(self.config, speech_clip_max_extension_ms=0))
        self.assertEqual(clips[0].trim_span, TimeSpan(1995, 3005))

    def test_padding_is_clamped_at_track_edges(self):
        self.assertEqual(_clip_span(TimeSpan(0, 10000), [], 0, 10000, 5,
                         max_speech_extension_ms=200), TimeSpan(0, 10000))

    def test_invalid_refinement_parameters_fail_clearly(self):
        for key, value in (("refine_hop_ms", 0), ("refine_hop_ms", 101),
                           ("refine_min_active_ms", -1), ("refine_noise_ratio", 1),
                           ("refine_min_rms", math.nan), ("speech_clip_max_extension_ms", -1)):
            with self.subTest(parameter=key), self.assertRaisesRegex(RuntimeError, key):
                refine_event_boundaries(self.track, [], [], replace(self.config, **{key: value}))

    def test_outside_track_event_is_rejected(self):
        with self.assertRaisesRegex(RuntimeError, "outside track"):
            refine_event_boundaries(self.track, [SoundEvent("e", TimeSpan(11000, 12000), "Speech", .8, 1)], [], self.config)


@unittest.skipUnless(os.environ.get("STORYFORGE_TEST_CONFIG"), "enable local signal/media tests")
class EnergyBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.path = self.root / "signal.wav"
        self.config = load_config(ROOT / "config.json").audio

    def check_burst(self, duration, bursts, expected, rate=16000, noise=0, offset=0):
        write_signal(self.path, duration, bursts, rate, noise)
        track = Track(self.path, TimeSpan(offset, offset + duration))
        coarse = SoundEvent("old", track.span, "Synthetic activity", .8, 1)
        result, audit = refine_event_boundaries(track, [coarse], [], self.config)
        span = result[0].span
        errors = (abs(span.start_ms - offset - expected[0]), abs(span.end_ms - offset - expected[1]))
        self.assertLess(max(errors), 200)
        self.assertEqual(audit[0].method, "energy" if span != coarse.span else "coarse")
        clips = extract_event_clips(track, result, [track.span], self.root, self.config)
        clip = clips[0]
        self.assertEqual(clip.trim_span.start_ms, max(offset, span.start_ms - 5))
        self.assertEqual(clip.trim_span.end_ms, min(offset + duration, span.end_ms + 5))
        with wave.open(str(self.root / clip.file), "rb") as reader:
            self.assertGreater(len(reader.readframes(reader.getnframes())), 0)
        return result, audit

    def test_known_non_grid_burst_edges(self):
        self.check_burst(10000, [(2127, 3437, .2)], (2127, 3437))

    def test_very_quiet_burst(self):
        self.check_burst(6000, [(1227, 2543, .004)], (1227, 2543))

    def test_low_stationary_noise(self):
        self.check_burst(6000, [(1227, 2543, .05)], (1227, 2543), noise=.0002)

    def test_multiple_bursts_keep_first_and_last(self):
        self.check_burst(10000, [(1127, 1443, .05), (7123, 8437, .3)], (1127, 8437))

    def test_long_activity_with_short_quiet_edges(self):
        self.check_burst(10000, [(217, 9673, .2)], (217, 9673))

    def test_activity_touching_track_start(self):
        self.check_burst(6000, [(0, 2543, .1)], (0, 2543))

    def test_activity_touching_track_end(self):
        self.check_burst(6000, [(3227, 6000, .1)], (3227, 6000))

    def test_continuous_signal_is_not_artificially_shortened(self):
        self.check_burst(6000, [(0, 6000, .1)], (0, 6000))

    def test_nonzero_original_video_offset(self):
        self.check_burst(6000, [(1227, 2543, .1)], (1227, 2543), offset=5000)

    def test_supported_sample_rates(self):
        for rate in (8000, 32000, 48000):
            with self.subTest(rate=rate):
                self.check_burst(6000, [(1227, 2543, .1)], (1227, 2543), rate=rate)

    def test_short_tail_and_partial_energy_bin(self):
        self.check_burst(6047, [(5907, 6047, .1)], (5907, 6047))

    def test_isolated_impulse_is_not_used_to_claim_precise_edges(self):
        write_signal(self.path, 6000, [(3000, 3005, .8)])
        event = SoundEvent("old", TimeSpan(0, 6000), "Synthetic activity", .8, 1)
        refined, audit = refine_event_boundaries(Track(self.path, event.span), [event], [], self.config)
        self.assertEqual(refined[0].span, event.span)
        self.assertEqual(audit[0].method, "coarse")

    def test_silence_does_not_invent_an_event_boundary(self):
        write_signal(self.path, 6000)
        event = SoundEvent("old", TimeSpan(0, 6000), "Synthetic activity", .8, 1)
        refined, audit = refine_event_boundaries(Track(self.path, event.span), [event], [], self.config)
        self.assertEqual(refined[0].span, event.span)
        self.assertEqual(audit[0].reason, "no_reliable_energy_contrast")

    def test_actual_wav_length_clamps_declared_track(self):
        write_signal(self.path, 6047, [(0, 6047, .1)])
        coarse = SoundEvent("old", TimeSpan(0, 10000), "Synthetic activity", .8, 1)
        refined, _ = refine_event_boundaries(Track(self.path, coarse.span), [coarse], [], self.config)
        self.assertEqual(refined[0].span.end_ms, 6047)


if __name__ == "__main__":
    unittest.main()
