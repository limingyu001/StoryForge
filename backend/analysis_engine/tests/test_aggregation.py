import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from storyforge.aggregation import _chunks, aggregate, validate_payload
from storyforge.config import load_config
from storyforge.contracts import (
    AudioResult,
    Frame,
    MediaInfo,
    SpeechResult,
    TimeSpan,
    Utterance,
    VisualChange,
    VisualResult,
    VisualSegment,
)
from storyforge.indexing import build_change_records, build_scene_bundles
from storyforge.keys import ApiKeys
from tests.test_core import ROOT


def make_media():
    return MediaInfo(Path("test.mp4"), 10000, True)


def make_visual():
    return VisualResult(
        segments=[
            VisualSegment(
                segment_id="scene_0001",
                span=TimeSpan(0, 10000),
                frames=[Frame(0, None, "人物出现", "f00000000", "anchor")],
                summary="人物在画面中移动。",
                changes=[VisualChange(TimeSpan(1000, 4000), "人物移动", ["f00000000"], 0.9)],
            )
        ],
        excluded_ranges=[],
    )


def make_audio():
    from storyforge.contracts import SoundEvent

    return AudioResult(
        True, [SoundEvent("event_0001", TimeSpan(0, 10000), "Speech", 0.9, 1)], []
    )


def make_speech():
    return SpeechResult(
        True,
        [TimeSpan(0, 10000)],
        [Utterance("uttr_0001", TimeSpan(0, 10000), "大家好", "auto", "ok", [TimeSpan(0, 10000)], 200, None)],
        "大家好",
        "auto",
        "ok",
    )


def valid_payload():
    return {
        "overall": {
            "title": "测试视频",
            "one_line_summary": "人物移动并说话。",
            "summary": "人物在画面中移动，同时说话。",
            "content_type": "测试",
            "tone": ["平静"],
            "narrative_structure": [{"name": "开场", "start_ms": 0, "end_ms": 5000, "description": "人物出现"}],
            "main_subjects": [{"name": "人物", "description": "主体", "scene_ids": ["scene_0001"]}],
            "locations": [],
            "keywords": ["人物"],
            "cross_modal_insights": ["语音与动作一致"],
            "evidence": {"scene_ids": ["scene_0001"], "change_ids": ["change_0001"],
                         "audio_event_ids": ["event_0001"], "utterance_ids": ["uttr_0001"]},
            "editing_suggestions": [{"start_ms": 0, "end_ms": 5000, "suggestion": "可用作开场", "reason": "主体清晰"}],
        },
        "scenes": [{"scene_id": "scene_0001", "summary": "人物移动并说话。", "tags": ["人物"],
                    "narrative_role": "开场", "cross_modal": ["语音与动作一致"], "highlight": True}],
        "key_moments": [{"title": "人物出现", "description": "人物进入画面", "reason": "关键动作",
                         "start_ms": 1000, "end_ms": 4000, "scene_id": "scene_0001",
                         "modalities": ["visual"]}],
        "facets": {"people": [{"name": "人物", "scene_ids": ["scene_0001"]}], "places": [],
                   "objects": [], "actions": [], "emotions": [], "topics": []},
    }


class FakeClient:
    def __init__(self, *args, **kwargs):
        pass

    def call_text(self, prompt, purpose, max_tokens=None):
        return json.dumps(valid_payload(), ensure_ascii=False)


class BadClient(FakeClient):
    def call_text(self, prompt, purpose, max_tokens=None):
        return "not JSON"


class AggregationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = load_config(ROOT / "config.json").aggregation

    def make_bundles(self):
        visual = make_visual()
        return build_scene_bundles(
            make_media(), visual, make_audio(), make_speech(), build_change_records(visual)
        )

    def test_valid_payload_is_normalized(self):
        bundles = self.make_bundles()
        result = validate_payload(valid_payload(), bundles, make_media(), self.config)
        self.assertEqual(result.overall.title, "测试视频")
        self.assertEqual(result.scene_summaries[0].scene_id, "scene_0001")
        self.assertEqual(result.key_moments[0].modalities, ["visual", "audio", "speech"])
        self.assertEqual(result.facets["people"][0]["name"], "人物")

    def test_unknown_ids_are_dropped(self):
        payload = valid_payload()
        payload["scenes"][0]["scene_id"] = "unknown"
        payload["key_moments"][0]["scene_id"] = "unknown"
        payload["overall"]["main_subjects"][0]["scene_ids"] = ["unknown"]
        result = validate_payload(payload, self.make_bundles(), make_media(), self.config)
        self.assertEqual(result.scene_summaries[0].summary, "人物在画面中移动。")
        self.assertEqual(result.overall.main_subjects[0]["scene_ids"], [])
        # Invalid moments fall back to accepted visual changes.
        self.assertTrue(result.key_moments)

    def test_aggregate_uses_model_client(self):
        # api_keys is kept for signature compatibility only (keys live in
        # storage/model_settings.json and are resolved by model_gateway).
        with tempfile.TemporaryDirectory() as directory, patch("storyforge.aggregation.DashScopeClient", FakeClient):
            result = aggregate(
                make_media(), make_visual(), make_audio(), make_speech(),
                build_change_records(make_visual()), self.config,
                ApiKeys(), Path(directory),
            )
        self.assertEqual(result.overall.source, "model")
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.warnings, [])

    def test_invalid_json_falls_back_and_is_explicitly_failed(self):
        with tempfile.TemporaryDirectory() as directory, patch("storyforge.aggregation.DashScopeClient", BadClient):
            result = aggregate(
                make_media(), make_visual(), make_audio(), make_speech(),
                build_change_records(make_visual()), self.config,
                ApiKeys(), Path(directory),
            )
        self.assertEqual(result.overall.source, "fallback")
        # A fallback is a failure: never report it as a successful aggregation.
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.warnings[0]["code"], "aggregation_failed")
        self.assertEqual(result.warnings[0]["dimension"], "aggregation")
        self.assertTrue(result.scene_summaries)

    def test_upstream_failure_is_failed_with_warning(self):
        from storyforge.llm import ModelError

        class FailingClient:
            def __init__(self, *args, **kwargs):
                pass

            def call_text(self, prompt, purpose, max_tokens=None):
                raise ModelError("模型服务超时", retryable=True)

        with tempfile.TemporaryDirectory() as directory, patch(
            "storyforge.aggregation.DashScopeClient", FailingClient
        ):
            result = aggregate(
                make_media(), make_visual(), make_audio(), make_speech(),
                build_change_records(make_visual()), self.config,
                ApiKeys(), Path(directory),
            )
        self.assertEqual(result.overall.source, "fallback")
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.warnings[0]["code"], "aggregation_failed")

    def test_missing_model_key_is_not_swallowed_by_fallback(self):
        # ModelNotConfiguredError must propagate: a missing key is a
        # configuration error, not a model failure to degrade from.
        from model_gateway import Gateway, MockTransport, configure_gateway, reset_gateway
        from model_gateway.errors import ModelNotConfiguredError
        from model_gateway.settings_store import ModelSettingsStore

        with tempfile.TemporaryDirectory() as directory:
            store = ModelSettingsStore(Path(directory) / "model_settings.json")
            store.write_atomic({
                "schema_version": 1,
                "purposes": {"vision": {
                    "provider": "dashscope",
                    "base_url": "https://dashscope.example/v1",
                    "api_key": "",
                    "model": "qwen3.8-flash",
                }},
            })
            configure_gateway(
                Gateway(store, MockTransport(lambda *_: {"choices": []}), sleep=lambda *_: None)
            )
            self.addCleanup(reset_gateway)
            with self.assertRaises(ModelNotConfiguredError):
                aggregate(
                    make_media(), make_visual(), make_audio(), make_speech(),
                    build_change_records(make_visual()), self.config,
                    ApiKeys(), Path(directory),
                )

    def test_chunking_splits_by_time(self):
        bundles = self.make_bundles()
        config = replace(self.config, chunk_max_ms=5000)
        chunks = _chunks(bundles, config)
        self.assertEqual(len(chunks), 1)  # one scene cannot be split by chunking
        self.assertEqual(chunks[0][0].span, TimeSpan(0, 10000))

    def test_long_video_uses_local_and_global_calls(self):
        scene_ids = [f"scene_{index:04d}" for index in range(1, 11)]
        segments = [
            VisualSegment(
                segment_id=scene_id,
                span=TimeSpan((index - 1) * 30000, index * 30000),
                frames=[Frame((index - 1) * 30000, None, f"画面 {index}", f"f{index:08d}", "anchor")],
                summary=f"第 {index} 段画面。",
            )
            for index, scene_id in enumerate(scene_ids, start=1)
        ]
        visual = VisualResult(segments, [])
        media = MediaInfo(Path("long.mp4"), 300000, True)
        audio = AudioResult(True, [], [], status="ok")
        speech = SpeechResult(False, [], [], "", "auto", "ok")
        config = replace(
            self.config, single_max_ms=60000, single_max_chars=100000,
            chunk_max_ms=90000, chunk_max_chars=100000, concurrency=2,
        )
        calls = []

        class LongFakeClient:
            def __init__(self, *args, **kwargs):
                pass

            def call_text(self, prompt, purpose, max_tokens=None):
                calls.append(purpose)
                if "片段" in purpose:
                    return json.dumps({"chunk_summary": "局部", "scenes": [], "key_moments": [], "cross_modal_notes": []})
                payload = valid_payload()
                payload["overall"]["evidence"]["scene_ids"] = scene_ids
                payload["scenes"] = [
                    {"scene_id": scene_id, "summary": f"场景 {index}", "tags": [],
                     "narrative_role": "发展", "cross_modal": [], "highlight": False}
                    for index, scene_id in enumerate(scene_ids, start=1)
                ]
                payload["key_moments"] = []
                return json.dumps(payload, ensure_ascii=False)

        with tempfile.TemporaryDirectory() as directory, \
             patch("storyforge.aggregation.DashScopeClient", LongFakeClient):
            result = aggregate(
                media, visual, audio, speech, build_change_records(visual),
                config, ApiKeys(dashscope="fake"), Path(directory),
            )
        self.assertEqual(result.overall.source, "model")
        self.assertEqual(len(result.scene_summaries), 10)
        self.assertGreaterEqual(sum("片段" in purpose for purpose in calls), 2)
        self.assertTrue(any("全局" in purpose for purpose in calls))


if __name__ == "__main__":
    unittest.main()