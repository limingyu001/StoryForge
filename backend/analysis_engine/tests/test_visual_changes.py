import itertools
import json
import math
import re
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np

from storyforge.config import load_config
from storyforge.contracts import Frame, Segment, TimeSpan
from storyforge.keys import ApiKeys
from storyforge.visual import _summarize_descriptions, summarize_segment
from storyforge.visual_changes import parse_summary
from tests.test_core import ROOT


def candidate(**updates):
    item = dict(
        start_ms=0,
        end_ms=2000,
        frame_ids=["f0", "f2"],
        description="门从关闭变为打开",
        confidence=.9,
    )
    item.update(updates)
    return item


class FakeClient:
    def __init__(self, summary=None):
        self.calls = 0
        self.summary = summary or json.dumps({
            "summary": "固定摘要",
            "changes": [candidate()],
        }, ensure_ascii=False)

    def call_vision(self, image_uri, prompt, purpose):
        self.calls += 1
        return f"画面观察 {self.calls}"

    def call_messages(self, messages, purpose, *, max_tokens=None):
        self.calls += 1
        content = messages[0]["content"]
        text = " ".join(
            item.get("text", "") for item in content if isinstance(item, dict)
        )
        frame_ids = []
        for frame_id in re.findall(r"帧 (f\w+)", text):
            if frame_id not in frame_ids:
                frame_ids.append(frame_id)
        return json.dumps(
            [
                {"frame_id": frame_id, "description": f"批量观察 {self.calls}-{frame_id}"}
                for frame_id in frame_ids
            ],
            ensure_ascii=False,
        )

    def call_text(self, prompt, purpose, max_tokens=None):
        self.calls += 1
        return self.summary


class ChangePolicyTests(unittest.TestCase):
    def setUp(self):
        self.config = load_config(ROOT / "config.json").visual
        self.segment = Segment("s", TimeSpan(0, 10000))
        self.frames = [
            Frame(t, None, description, f"f{t // 1000}")
            for t, description in (
                (0, "门关闭，人物站在门边"),
                (2000, "门已打开，人物走入"),
                (4000, "人物沿小径走动"),
                (6000, "人物停在树旁"),
                (8000, "人物离开画面"),
            )
        ]

    def parse(self, changes, frames=None, config=None):
        return parse_summary(
            dict(summary="test summary", changes=changes),
            self.segment,
            self.frames if frames is None else frames,
            config or self.config,
        )

    def rejected(self, item, reason):
        _, result, audit = self.parse([item])
        self.assertEqual(result, [])
        self.assertEqual(audit[0]["reason"], reason)

    def test_supported_high_confidence_change(self):
        _, changes, audit = self.parse([candidate()])
        self.assertEqual(changes[0].confidence, .9)
        self.assertEqual(changes[0].span, TimeSpan(0, 2000))
        self.assertEqual(audit[0]["status"], "accepted")

    def test_missing_confidence_is_not_assumed_certain(self):
        item = candidate()
        item.pop("confidence")
        self.rejected(item, "missing_or_invalid_confidence")

    def test_invalid_confidence_values(self):
        for score in (True, "0.9", None, -.1, 1.1, math.nan, math.inf):
            with self.subTest(score=score):
                self.rejected(candidate(confidence=score), "missing_or_invalid_confidence")

    def test_low_confidence_is_filtered(self):
        self.rejected(candidate(confidence=.74), "low_confidence")

    def test_threshold_is_inclusive(self):
        self.assertEqual(len(self.parse([candidate(confidence=.75)])[1]), 1)

    def test_missing_frame_ids_are_not_repaired(self):
        self.rejected(candidate(frame_ids=None), "missing_or_unknown_frame_ids")

    def test_unknown_id_is_not_silently_removed(self):
        self.rejected(candidate(frame_ids=["f0", "f2", "invented"]), "missing_or_unknown_frame_ids")

    def test_duplicate_frame_ids_are_not_two_observations(self):
        self.rejected(candidate(frame_ids=["f0", "f0"]), "insufficient_distinct_frames")

    def test_outside_segment_is_rejected_not_clamped(self):
        self.rejected(candidate(start_ms=-1), "invalid_span")
        self.rejected(candidate(end_ms=10001), "invalid_span")

    def test_evidence_outside_model_claim_is_rejected(self):
        self.rejected(candidate(end_ms=1000), "evidence_outside_claimed_span")

    def test_too_short_evidence_is_rejected(self):
        frames = [Frame(0, None, "门关闭", "f0"), Frame(500, None, "门打开", "f500")]
        self.assertEqual(
            self.parse([candidate(end_ms=500, frame_ids=["f0", "f500"])], frames)[2][0]["reason"],
            "evidence_span_too_short",
        )

    def test_widely_separated_evidence_is_rejected(self):
        self.assertEqual(
            self.parse([candidate()], config=replace(self.config, change_max_frame_gap_ms=1000))[2][0]["reason"],
            "evidence_gap_too_large",
        )

    def test_span_is_canonicalized_to_actual_evidence(self):
        _, changes, _ = self.parse([candidate(end_ms=6000, frame_ids=["f2", "f4"])])
        self.assertEqual(changes[0].span, TimeSpan(2000, 4000))

    def test_duplicate_and_overlap_selection_is_order_independent(self):
        proposals = [
            candidate(),
            candidate(description="重复的开门", confidence=.8),
            candidate(start_ms=2000, end_ms=6000, frame_ids=["f2", "f6"], confidence=.95),
        ]
        expected = self.parse(proposals)[1]
        for permutation in itertools.permutations(proposals):
            self.assertEqual(self.parse(list(permutation))[1], expected)
        self.assertEqual(len(expected), 2)

    def test_identical_descriptions_do_not_support_change(self):
        frames = [
            replace(self.frames[0], description="小鸟站立。"),
            replace(self.frames[1], description=" 小鸟站立！ "),
        ]
        self.assertEqual(
            self.parse([candidate()], frames)[2][0]["reason"],
            "identical_evidence_descriptions",
        )

    def test_missing_description_is_not_evidence(self):
        frames = [self.frames[0], replace(self.frames[1], description=None)]
        self.assertEqual(
            self.parse([candidate()], frames)[2][0]["reason"],
            "missing_frame_description",
        )

    def test_invalid_summary_is_not_a_successful_empty_change_list(self):
        for payload in ({}, {"summary": "ok", "changes": {}}, {"summary": "", "changes": []}):
            with self.assertRaises(RuntimeError):
                parse_summary(payload, self.segment, self.frames, self.config)

    def test_malformed_model_json_is_an_explicit_failure(self):
        client = FakeClient(summary="not JSON")
        with self.assertRaises(RuntimeError):
            _summarize_descriptions(
                client, self.config, self.segment, self.frames, change_signals=[]
            )
        self.assertEqual(client.calls, 1)

    def test_invalid_policy_is_rejected(self):
        for key, value in (
            ("change_min_confidence", math.nan),
            ("change_min_confidence", 1.1),
            ("change_min_span_ms", 0),
            ("change_max_frame_gap_ms", 0),
            ("model_temperature", -1),
            ("model_temperature", 2),
            ("enable_summary_cache", "true"),
        ):
            with self.subTest(key=key), self.assertRaisesRegex(RuntimeError, key):
                self.parse([], config=replace(self.config, **{key: value}))


class VisualCacheTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.out = Path(self.temp.name)
        self.config = load_config(ROOT / "config.json").visual
        self.segment = Segment("s", TimeSpan(0, 4000))
        self.frames = [
            Frame(t, f"{t}.jpg", frame_id=f"f{t // 1000}") for t in (0, 2000)
        ]
        for frame in self.frames:
            (self.out / frame.file).write_bytes(b"AAAA")
        self.client = FakeClient()

    def run_summary(self, config=None, client=None):
        fake = client or self.client
        with patch("storyforge.visual._vision_client", return_value=fake):
            return summarize_segment(
                self.segment,
                self.frames,
                self.out,
                config or self.config,
                ApiKeys(dashscope="fake"),
            )

    def test_identical_warm_run_needs_no_model_client(self):
        first = self.run_summary()
        self.assertEqual(self.client.calls, 2)
        with patch("storyforge.visual._vision_client", side_effect=AssertionError("no model client on hit")):
            second = summarize_segment(
                self.segment, self.frames, self.out, self.config, ApiKeys(dashscope="fake")
            )
        self.assertEqual(first, second)
        self.assertEqual(self.client.calls, 2)

    def test_same_file_size_with_changed_bytes_invalidates_frame_cache(self):
        self.run_summary()
        (self.out / self.frames[0].file).write_bytes(b"BBBB")
        self.run_summary()
        self.assertEqual(self.client.calls, 4)

    def test_changed_timestamp_invalidates_description_even_with_same_file(self):
        self.run_summary()
        self.frames[0] = replace(self.frames[0], timestamp_ms=100)
        self.run_summary()
        self.assertEqual(self.client.calls, 4)

    def test_model_change_invalidates_frame_and_summary_cache(self):
        self.run_summary()
        self.run_summary(replace(self.config, dashscope_model="other-model"))
        self.assertEqual(self.client.calls, 4)

    def test_policy_change_only_recomputes_summary(self):
        self.run_summary()
        result = self.run_summary(replace(self.config, change_min_confidence=.95))
        self.assertEqual(result.changes, [])
        self.assertEqual(self.client.calls, 3)

    def test_legacy_size_only_cache_is_not_trusted(self):
        (self.out / "cache").mkdir()
        (self.out / "cache/frame_descriptions.json").write_text(
            json.dumps({frame.file: dict(size=4, description="stale") for frame in self.frames}),
            encoding="utf-8",
        )
        self.run_summary()
        self.assertEqual(self.client.calls, 2)

    def test_corrupt_summary_cache_is_a_miss(self):
        self.run_summary()
        (self.out / "cache/segment_summaries.json").write_text("broken", encoding="utf-8")
        self.run_summary()
        self.assertEqual(self.client.calls, 3)

    def test_offline_namespace_is_not_reused_for_production(self):
        self.run_summary(replace(self.config, cache_namespace="offline_review"))
        self.run_summary()
        self.assertEqual(self.client.calls, 4)

    def test_modified_cached_result_fails_integrity_check(self):
        self.run_summary()
        path = self.out / "cache/segment_summaries.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        next(iter(data.values()))["result"]["summary"] = "modified"
        path.write_text(json.dumps(data), encoding="utf-8")
        self.run_summary()
        self.assertEqual(self.client.calls, 3)

    def test_summary_cache_can_be_disabled(self):
        config = replace(self.config, enable_summary_cache=False)
        self.run_summary(config)
        self.run_summary(config)
        self.assertEqual(self.client.calls, 3)

    def test_rejected_result_is_cached_and_reasons_are_preserved(self):
        config = replace(self.config, change_min_confidence=.95)
        first = self.run_summary(config)
        second = self.run_summary(config)
        self.assertEqual(first, second)
        self.assertEqual(second.changes, [])
        self.assertEqual(self.client.calls, 2)
        audit = json.loads(
            (self.out / "debug/visual_change_audit.json").read_text(encoding="utf-8")
        )
        self.assertEqual(audit["segments"]["s"]["source"], "cache")
        self.assertEqual(audit["segments"]["s"]["decisions"][0]["reason"], "low_confidence")

    def test_empty_frame_response_is_not_cached_as_success(self):
        self.client.call_messages = lambda *args, **kwargs: "[]"
        self.client.call_vision = lambda *args, **kwargs: ""
        with self.assertRaisesRegex(RuntimeError, "Empty model frame"):
            self.run_summary()
        self.assertFalse((self.out / "cache/segment_summaries.json").exists())

    def test_summary_policy_version_invalidates_only_summary(self):
        self.run_summary()
        with patch("storyforge.visual.POLICY_VERSION", "changed-test-policy"):
            self.run_summary()
        self.assertEqual(self.client.calls, 3)

    def test_frame_prompt_version_invalidates_frame_descriptions(self):
        self.run_summary()
        with patch("storyforge.visual._FRAME_PROMPT_VERSION", "changed-test-prompt"):
            self.run_summary()
        self.assertEqual(self.client.calls, 4)


class NearDuplicateCacheTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.out = Path(self.temp.name)
        self.config = replace(
            load_config(ROOT / "config.json").visual,
            enable_model_frame_compression=False,
        )
        self.segment = Segment("s", TimeSpan(0, 4000))
        self.frames = self.make_frames()
        self.client = FakeClient(self.summary_payload())

    def make_frames(self):
        frames_dir = self.out / "frames"
        frames_dir.mkdir(parents=True, exist_ok=True)
        colors = ((0, 0, 255), (0, 0, 255), (255, 0, 0))
        frames = []
        for index, color in enumerate(colors):
            timestamp = index * 1000
            relative = f"frames/f{timestamp:08d}.jpg"
            image = np.full((180, 320, 3), color, dtype=np.uint8)
            ok, encoded = cv2.imencode(".jpg", image)
            self.assertTrue(ok)
            encoded.tofile(str(self.out / relative))
            frames.append(
                Frame(
                    timestamp,
                    relative,
                    frame_id=f"f{timestamp:08d}",
                )
            )
        return frames

    @staticmethod
    def summary_payload():
        return json.dumps(
            {
                "summary": "固定摘要",
                "changes": [
                    {
                        "start_ms": 0,
                        "end_ms": 2000,
                        "frame_ids": ["f00000000", "f00002000"],
                        "description": "画面由红变蓝",
                        "confidence": 0.9,
                    }
                ],
            },
            ensure_ascii=False,
        )

    def run_summary(self, config=None, client=None, *, no_client=False):
        fake = client or self.client
        if no_client:
            vision = patch(
                "storyforge.visual._vision_client",
                side_effect=AssertionError("no model client on hit"),
            )
        else:
            vision = patch(
                "storyforge.visual._vision_client", return_value=fake
            )
        with patch(
            "storyforge.visual._model_name",
            return_value=self.config.dashscope_model,
        ), vision:
            return summarize_segment(
                self.segment,
                self.frames,
                self.out,
                config or self.config,
                ApiKeys(dashscope="fake"),
            )

    def test_near_duplicate_warm_run_restores_mapping_and_hits_summary_cache(self):
        first = self.run_summary()
        self.assertEqual(self.client.calls, 2)
        first_by_id = {frame.frame_id: frame for frame in first.frames}
        self.assertEqual(
            first_by_id["f00001000"].near_duplicate_of, "f00000000"
        )
        self.assertIsNone(first_by_id["f00000000"].near_duplicate_of)
        self.assertIsNone(first_by_id["f00002000"].near_duplicate_of)
        self.assertEqual(
            first_by_id["f00001000"].description,
            first_by_id["f00000000"].description,
        )

        cache = json.loads(
            (self.out / "cache/frame_descriptions.json").read_text(encoding="utf-8")
        )
        self.assertEqual(
            cache["frames/f00001000.jpg"]["near_duplicate_of"], "f00000000"
        )
        self.assertIsNone(cache["frames/f00000000.jpg"]["near_duplicate_of"])

        calls_before = self.client.calls
        second = self.run_summary(no_client=True)
        self.assertEqual(self.client.calls, calls_before)
        self.assertEqual(second, first)
        second_by_id = {frame.frame_id: frame for frame in second.frames}
        self.assertEqual(
            second_by_id["f00001000"].near_duplicate_of, "f00000000"
        )
        audit = json.loads(
            (self.out / "debug/visual_change_audit.json").read_text(encoding="utf-8")
        )
        self.assertEqual(audit["segments"]["s"]["source"], "cache")

    def test_old_cache_entries_without_near_duplicate_field_still_hit(self):
        config = replace(self.config, enable_near_duplicate_filter=False)
        first = self.run_summary(config)
        self.assertEqual(self.client.calls, 2)
        path = self.out / "cache/frame_descriptions.json"
        cache = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(len(cache), 3)
        for entry in cache.values():
            entry.pop("near_duplicate_of", None)
        path.write_text(json.dumps(cache), encoding="utf-8")

        calls_before = self.client.calls
        second = self.run_summary(config, no_client=True)
        self.assertEqual(self.client.calls, calls_before)
        self.assertEqual(second, first)
        self.assertTrue(
            all(frame.near_duplicate_of is None for frame in second.frames)
        )
        audit = json.loads(
            (self.out / "debug/visual_change_audit.json").read_text(encoding="utf-8")
        )
        self.assertEqual(audit["segments"]["s"]["source"], "cache")


if __name__ == "__main__":
    unittest.main()