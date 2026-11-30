import itertools
import json
import math
import random
import unittest
from dataclasses import replace

from storyforge.audio import collapse_primary_labels, merge_sed_windows
from storyforge.config import load_config
from storyforge.contracts import SedWindow, SoundEvent, SoundLabel, TimeSpan
from tests.test_core import ROOT


def event(label, start, end, score=.8):
    return SoundEvent("original", TimeSpan(start, end), label, score, 1)


def signature(events):
    return [(e.event_id, e.label, e.span, e.score,
             [(a.label, a.score) for a in e.alternatives]) for e in events]


class AudioMergeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = load_config(ROOT / "config.json").audio

    def test_short_bird_survives_long_speech(self):
        inputs = [event("Speech", 0, 60000, .95), event("Bird", 10000, 11000, .6)]
        result = collapse_primary_labels(inputs, self.config)
        self.assertEqual([(e.label, e.span) for e in result], [(e.label, e.span) for e in inputs])

    def test_coincident_different_sounds_remain_independent(self):
        result = collapse_primary_labels([event("Speech", 0, 10000, .9), event("Clapping", 0, 10000, .7)], self.config)
        self.assertEqual({e.label for e in result}, {"Speech", "Clapping"})
        self.assertTrue(all(not e.alternatives for e in result))

    def test_same_family_same_span_becomes_alternatives(self):
        result = collapse_primary_labels([event("Speech", 0, 10000, .9),
            event("Female speech, woman speaking", 0, 10000, .6), event("Conversation", 0, 10000, .4)], self.config)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].label, "Speech")
        self.assertEqual([a.label for a in result[0].alternatives], ["Female speech, woman speaking", "Conversation"])

    def test_near_coincident_contained_alias_does_not_extend_primary(self):
        result = collapse_primary_labels([event("Speech", 0, 20000, .9),
            event("Female speech, woman speaking", 1000, 19000, .7)], self.config)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].span, TimeSpan(0, 20000))

    def test_short_same_family_occurrence_keeps_its_time_range(self):
        result = collapse_primary_labels([event("Speech", 0, 60000, .9),
            event("Child speech, kid speaking", 10000, 15000, .7)], self.config)
        self.assertEqual(len(result), 2)
        self.assertEqual(result[1].span, TimeSpan(10000, 15000))

    def test_alias_extension_keeps_both_original_spans(self):
        inputs = [event("Speech", 0, 10000, .9), event("Conversation", 4000, 14000, .8)]
        result = collapse_primary_labels(inputs, self.config)
        self.assertEqual([e.span for e in result], [e.span for e in inputs])

    def test_chained_overlaps_do_not_create_giant_union(self):
        inputs = [event("Speech", 0, 10000, .9), event("Conversation", 4000, 14000, .8),
                  event("Female speech, woman speaking", 8000, 18000, .7)]
        result = collapse_primary_labels(inputs, self.config)
        self.assertEqual({e.span for e in result}, {e.span for e in inputs})

    def test_unknown_labels_are_not_assumed_synonyms(self):
        result = collapse_primary_labels([event("Door", 0, 10000, .9), event("Tap", 0, 10000, .6)], self.config)
        self.assertEqual(len(result), 2)

    def test_zero_threshold_does_not_merge_touching_events(self):
        config = replace(self.config, primary_overlap_ratio=0)
        result = collapse_primary_labels([event("Speech", 0, 1000, .9), event("Conversation", 1000, 2000, .6)], config)
        self.assertEqual(len(result), 2)

    def test_ties_and_ids_are_independent_of_input_order(self):
        inputs = [event("Speech", 0, 10000), event("Conversation", 0, 10000), event("Bird", 0, 10000)]
        expected = signature(collapse_primary_labels(inputs, self.config))
        for permutation in itertools.permutations(inputs):
            self.assertEqual(signature(collapse_primary_labels(list(permutation), self.config)), expected)

    def test_duplicate_alternatives_keep_maximum_score(self):
        result = collapse_primary_labels([event("Speech", 0, 10000, .9),
            event("Conversation", 0, 10000, .6), event("Conversation", 0, 10000, .5)], self.config)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].alternatives, [SoundLabel("Conversation", .6)])

    def test_alternative_cap_does_not_discard_overflow_labels(self):
        config = replace(self.config, max_alternatives=1)
        result = collapse_primary_labels([event("Speech", 0, 10000, .9),
            event("Conversation", 0, 10000, .7), event("Female speech, woman speaking", 0, 10000, .6)], config)
        labels = {e.label for e in result} | {a.label for e in result for a in e.alternatives}
        self.assertEqual(labels, {"Speech", "Conversation", "Female speech, woman speaking"})
        self.assertTrue(all(len(e.alternatives) <= 1 for e in result))

    def test_zero_alternative_cap_keeps_distinct_labels(self):
        result = collapse_primary_labels([event("Speech", 0, 10000, .9), event("Conversation", 0, 10000, .7)],
            replace(self.config, max_alternatives=0))
        self.assertEqual(len(result), 2)

    def test_continuous_speech_stays_continuous_while_bird_is_preserved(self):
        windows = [SedWindow(TimeSpan(t, t + 10000), .1,
            [SoundLabel("Speech", .9)] + ([SoundLabel("Bird", .7)] if t == 10000 else []))
            for t in (0, 10000, 20000)]
        result = collapse_primary_labels(merge_sed_windows(windows, self.config), self.config)
        self.assertEqual([(e.label, e.span) for e in result],
                         [("Speech", TimeSpan(0, 30000)), ("Bird", TimeSpan(10000, 20000))])

    def test_configuration_can_disable_family_grouping(self):
        config = replace(self.config, primary_label_groups=())
        self.assertEqual(len(collapse_primary_labels([event("Speech", 0, 10000, .9),
            event("Conversation", 0, 10000, .6)], config)), 2)

    def test_ambiguous_family_configuration_is_rejected(self):
        config = replace(self.config, primary_label_groups=(("Speech", "Conversation"), ("Conversation", "Bird")))
        with self.assertRaisesRegex(RuntimeError, "primary_label_groups"):
            collapse_primary_labels([], config)

    def test_invalid_overlap_ratio_is_rejected(self):
        for ratio in (-.1, 1.1, math.nan):
            with self.subTest(ratio=ratio), self.assertRaisesRegex(RuntimeError, "primary_overlap_ratio"):
                collapse_primary_labels([], replace(self.config, primary_overlap_ratio=ratio))

    def test_input_events_are_not_mutated(self):
        inputs = [event("Speech", 0, 10000, .9), event("Conversation", 0, 10000, .6)]
        before = signature(inputs)
        collapse_primary_labels(inputs, self.config)
        self.assertEqual(signature(inputs), before)

    def test_recorded_scene_act3_retains_applause_and_door_ranges(self):
        payload = json.loads((ROOT / "tests/fixtures/audio_sed/scene_act3_windows.json").read_text(encoding="utf-8"))
        windows = [SedWindow(TimeSpan(**w["span"]), w["rms"], [SoundLabel(**s) for s in w["labels"]])
                   for w in payload["windows"]]
        result = collapse_primary_labels(merge_sed_windows(windows, self.config), self.config)
        spans = {(e.label, e.span) for e in result}
        self.assertEqual(len(result), 10)
        self.assertIn(("Speech", TimeSpan(0, 46997)), spans)
        self.assertIn(("Clapping", TimeSpan(30000, 40000)), spans)
        self.assertIn(("Door", TimeSpan(40000, 46997)), spans)

    def test_randomized_inputs_never_expand_or_drop_uncovered_evidence(self):
        randomizer = random.Random(42)
        labels = ["Speech", "Conversation", "Bird", "Chirp, tweet", "Clapping", "Door"]
        for case in range(100):
            inputs = [event(randomizer.choice(labels), start, start + randomizer.randint(1, 10) * 1000,
                            randomizer.random())
                      for start in (randomizer.randint(0, 20) * 1000 for _ in range(12))]
            result = collapse_primary_labels(inputs, replace(self.config, max_alternatives=case % 4))
            with self.subTest(case=case):
                self.assertTrue(all(any(e.label == original.label and e.span == original.span
                                        for original in inputs) for e in result))
                for original in inputs:
                    self.assertTrue(any(
                        (original.label == e.label or original.label in {a.label for a in e.alternatives})
                        and e.span.start_ms <= original.span.start_ms and original.span.end_ms <= e.span.end_ms
                        for e in result))


if __name__ == "__main__":
    unittest.main()
