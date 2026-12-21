"""Engine <-> unified model gateway integration (in-memory transport).

These tests pin the phase-2-C contracts:
  a) vision calls (single frame and labelled batches) send base64 data URIs,
     never file:// URIs or local paths;
  b) an aggregation failure is explicit: status == "failed" + warning
     aggregation_failed (and a missing key is a hard error, not a fallback);
  c) ASR without a configured key raises ModelNotConfiguredError;
  d) a vision call without a configured key raises instead of returning "",
     so the caller can never mistake it for a model answer.

The gateway is configured through the process-wide binding, exactly like
main.py does (bootstrap_gateway) but with an in-memory transport.
"""

import json
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT.parent
for _path in (str(ROOT), str(BACKEND)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from model_gateway import Gateway, MockTransport, configure_gateway, reset_gateway  # noqa: E402
from model_gateway.errors import ModelNotConfiguredError  # noqa: E402
from model_gateway.settings_store import ModelSettingsStore  # noqa: E402
from model_gateway.transport import TransportResponse  # noqa: E402
from model_gateway.vision_messages import vision_messages  # noqa: E402

from storyforge.aggregation import aggregate  # noqa: E402
from storyforge.config import load_config  # noqa: E402
from storyforge.contracts import Frame, TimeSpan  # noqa: E402
from storyforge.keys import ApiKeys  # noqa: E402
from storyforge.llm import DashScopeClient, ModelError  # noqa: E402
from storyforge.visual import _describe_frames_separate, _vision_client  # noqa: E402

JPEG = b"\xff\xd8\xff\xe0" + b"0" * 48


def _write_json(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def chat_reply(content: str = "ok", model: str = "qwen3.8-flash") -> dict:
    return {
        "model": model,
        "choices": [
            {"message": {"role": "assistant", "content": content}, "finish_reason": "stop"}
        ],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5},
    }


def vision_entry(**overrides):
    entry = {
        "provider": "dashscope",
        "base_url": "https://dashscope.example/v1",
        "api_key": "sk-test-key-1234567890",
        "model": "qwen3.8-flash",
    }
    entry.update(overrides)
    return entry


def asr_entry(**overrides):
    entry = {
        "provider": "xiaomimimo",
        "base_url": "https://api.xiaomimimo.com/v1",
        "api_key": "mimo-test-key-1234567890",
        "model": "mimo-v2.5-asr",
    }
    entry.update(overrides)
    return entry


class GatewayCase(unittest.TestCase):
    """Bind a gateway to a temp settings file and an in-memory transport."""

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="storyforge_gateway_")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.addCleanup(reset_gateway)

    def install(self, purposes, handler):
        store = ModelSettingsStore(self.root / "model_settings.json")
        store.write_atomic({"schema_version": 1, "purposes": purposes})
        transport = MockTransport(handler)
        gateway = Gateway(store, transport, sleep=lambda *_: None)
        configure_gateway(gateway)
        return gateway, transport


class VisionDataUriTests(GatewayCase):
    def test_call_vision_sends_base64_data_uri_not_file_uri(self):
        _gateway, transport = self.install(
            {"vision": vision_entry()},
            lambda url, headers, payload: chat_reply("画面描述"),
        )
        frame = self.root / "frame.jpg"
        frame.write_bytes(JPEG)

        client = DashScopeClient("", "qwen3.8-flash")
        text = client.call_vision(frame, "描述这张图", "第 0 ms 画面描述")

        self.assertEqual(text, "画面描述")
        payload = transport.calls[0]["payload"]
        serialized = json.dumps(payload, ensure_ascii=False)
        self.assertNotIn("file://", serialized)
        self.assertNotIn(str(frame), serialized)
        content = payload["messages"][0]["content"]
        image_parts = [part for part in content if part.get("type") == "image_url"]
        self.assertEqual(len(image_parts), 1)
        self.assertTrue(
            image_parts[0]["image_url"]["url"].startswith("data:image/jpeg;base64,")
        )
        self.assertEqual([part["type"] for part in content], ["image_url", "text"])

    def test_call_vision_accepts_file_uri_string(self):
        _gateway, transport = self.install(
            {"vision": vision_entry()},
            lambda url, headers, payload: chat_reply("ok"),
        )
        frame = self.root / "frame.jpg"
        frame.write_bytes(JPEG)

        DashScopeClient("", "qwen3.8-flash").call_vision(
            frame.as_uri(), "描述这张图", "第 0 ms 画面描述"
        )
        serialized = json.dumps(transport.calls[0]["payload"], ensure_ascii=False)
        self.assertNotIn("file://", serialized)
        self.assertIn("data:image/jpeg;base64,", serialized)

    def test_batch_messages_encode_every_image_as_data_uri(self):
        _gateway, transport = self.install(
            {"vision": vision_entry()},
            lambda url, headers, payload: chat_reply("ok"),
        )
        first = self.root / "a.jpg"
        second = self.root / "b.jpg"
        first.write_bytes(JPEG)
        second.write_bytes(JPEG)

        messages = vision_messages(
            [
                ("text", "帧 f1（0 ms）："),
                ("image", first),
                ("text", "帧 f2（2000 ms）："),
                ("image", second),
            ]
        )
        DashScopeClient("", "qwen3.8-flash").call_messages(messages, "批量帧描述 2 张")

        payload = transport.calls[0]["payload"]
        serialized = json.dumps(payload, ensure_ascii=False)
        self.assertNotIn("file://", serialized)
        content = payload["messages"][0]["content"]
        self.assertEqual(
            [part["type"] for part in content],
            ["text", "image_url", "text", "image_url"],
        )
        for part in content:
            if part["type"] == "image_url":
                self.assertTrue(
                    part["image_url"]["url"].startswith("data:image/jpeg;base64,")
                )

    def test_describe_frames_separate_builds_data_uri_batch(self):
        reply = json.dumps(
            [
                {"frame_id": "f00000000", "description": "第一帧"},
                {"frame_id": "f00002000", "description": "第二帧"},
            ],
            ensure_ascii=False,
        )
        _gateway, transport = self.install(
            {"vision": vision_entry()},
            lambda url, headers, payload: chat_reply(reply),
        )
        config = load_config(ROOT / "config.json").visual
        from dataclasses import replace

        config = replace(config, enable_model_frame_compression=False)
        frames = []
        batch = []
        for index, timestamp in enumerate((0, 2000)):
            path = self.root / f"frame_{index}.jpg"
            path.write_bytes(JPEG)
            frame = Frame(
                timestamp, path.name, None, f"f{timestamp:08d}", "anchor"
            )
            frames.append(frame)
            batch.append((frame, path))

        client = DashScopeClient("", "qwen3.8-flash")
        descriptions = _describe_frames_separate(
            client, batch, config, self.root, "ffmpeg"
        )

        self.assertEqual(
            descriptions, {"f00000000": "第一帧", "f00002000": "第二帧"}
        )
        payload = transport.calls[0]["payload"]
        serialized = json.dumps(payload, ensure_ascii=False)
        self.assertNotIn("file://", serialized)
        content = payload["messages"][0]["content"]
        self.assertEqual(
            [part["type"] for part in content],
            ["text", "image_url", "text", "image_url", "text"],
        )
        # max_tokens is translated to the model's max_tokens field.
        self.assertEqual(payload["max_tokens"], 512)

    def test_vision_call_without_key_raises_instead_of_silent_empty(self):
        _gateway, transport = self.install(
            {"vision": vision_entry(api_key="")}, lambda *_: chat_reply("x")
        )
        config = load_config(ROOT / "config.json").visual
        frame = self.root / "frame.jpg"
        frame.write_bytes(JPEG)

        with self.assertRaises(ModelNotConfiguredError):
            _vision_client(ApiKeys(), config)
        with self.assertRaises(ModelNotConfiguredError):
            DashScopeClient("", "qwen3.8-flash").call_vision(
                frame, "描述", "画面描述"
            )
        # No request may reach the provider when the key is missing.
        self.assertEqual(transport.calls, [])


def write_wav(path: Path, duration_ms: int = 5000) -> None:
    frames = round(duration_ms * 16000 / 1000)
    with wave.open(str(path), "wb") as writer:
        writer.setnchannels(1)
        writer.setsampwidth(2)
        writer.setframerate(16000)
        writer.writeframes(bytes(frames * 2))


class AsrGatewayTests(GatewayCase):
    def test_asr_transcribe_uses_gateway_and_data_uri_input_audio(self):
        from storyforge.asr import MimoASRClient

        _gateway, transport = self.install(
            {"asr": asr_entry()},
            lambda url, headers, payload: chat_reply("你好"),
        )
        config = load_config(ROOT / "config.json").speech
        text = MimoASRClient(config, "key").transcribe(b"abc")

        self.assertEqual(text, "你好")
        call = transport.calls[0]
        self.assertEqual(call["url"], "https://api.xiaomimimo.com/v1/chat/completions")
        audio = call["payload"]["messages"][0]["content"][0]["input_audio"]
        self.assertTrue(audio["data"].startswith("data:audio/wav;base64,"))

    def test_missing_asr_key_raises_model_not_configured(self):
        from storyforge.asr import transcribe

        self.install({"asr": asr_entry(api_key="")}, lambda *_: chat_reply("x"))
        config = load_config(ROOT / "config.json").speech
        audio_path = self.root / "audio.wav"
        write_wav(audio_path)
        from storyforge.contracts import Track

        with self.assertRaises(ModelNotConfiguredError):
            transcribe(
                Track(audio_path, TimeSpan(0, 5000)),
                [TimeSpan(1000, 3000)],
                self.root,
                config,
                ApiKeys(),
            )

    def test_unconfigured_gateway_raises_for_asr(self):
        from storyforge.asr import MimoASRClient

        self.install({}, lambda *_: chat_reply("x"))
        config = load_config(ROOT / "config.json").speech
        with self.assertRaises(ModelNotConfiguredError):
            MimoASRClient(config, "key").transcribe(b"abc")


class AggregationFailureTests(GatewayCase):
    @classmethod
    def setUpClass(cls):
        cls.aggregation_config = load_config(ROOT / "config.json").aggregation

    def _aggregate(self, directory):
        from tests.test_aggregation import (
            make_audio,
            make_media,
            make_speech,
            make_visual,
        )

        visual = make_visual()
        return aggregate(
            make_media(),
            visual,
            make_audio(),
            make_speech(),
            __import__(
                "storyforge.indexing", fromlist=["build_change_records"]
            ).build_change_records(visual),
            self.aggregation_config,
            ApiKeys(),
            Path(directory),
        )

    def test_model_error_returns_failed_status_and_warning(self):
        class FailingClient:
            def __init__(self, *args, **kwargs):
                pass

            def call_text(self, prompt, purpose, max_tokens=None):
                raise ModelError("模型服务返回 500", retryable=True)

        with tempfile.TemporaryDirectory() as directory, patch(
            "storyforge.aggregation.DashScopeClient", FailingClient
        ):
            result = self._aggregate(directory)

        self.assertEqual(result.status, "failed")
        self.assertEqual(result.overall.source, "fallback")
        self.assertEqual(result.warnings[0]["code"], "aggregation_failed")
        self.assertEqual(result.warnings[0]["dimension"], "aggregation")

    def test_invalid_json_is_failed_not_ok(self):
        class BadJsonClient:
            def __init__(self, *args, **kwargs):
                pass

            def call_text(self, prompt, purpose, max_tokens=None):
                return "not JSON"

        with tempfile.TemporaryDirectory() as directory, patch(
            "storyforge.aggregation.DashScopeClient", BadJsonClient
        ):
            result = self._aggregate(directory)

        self.assertEqual(result.status, "failed")
        self.assertEqual(result.warnings[0]["code"], "aggregation_failed")

    def test_missing_vision_key_is_a_hard_error_not_a_fallback(self):
        self.install(
            {"vision": vision_entry(api_key="")}, lambda *_: chat_reply("x")
        )
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(ModelNotConfiguredError):
                self._aggregate(directory)

    def test_gateway_backed_aggregation_succeeds(self):
        from tests.test_aggregation import valid_payload

        self.install(
            {"vision": vision_entry()},
            lambda url, headers, payload: chat_reply(
                json.dumps(valid_payload(), ensure_ascii=False)
            ),
        )
        with tempfile.TemporaryDirectory() as directory:
            result = self._aggregate(directory)

        self.assertEqual(result.status, "ok")
        self.assertEqual(result.overall.source, "model")
        self.assertEqual(result.warnings, [])


class PipelineStatusTests(unittest.TestCase):
    """pipeline.analyze_video: failed aggregation must make the run partial."""

    def test_failed_aggregation_status_is_partial(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch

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

        config = load_config(ROOT / "config.json")
        overall = OverallAnalysis(
            "fallback", "t", "o", "s", "c", [], [], [], [], [], [], {}, []
        )
        failed = AggregationResult(
            overall, [], [], {}, [{"code": "aggregation_failed", "dimension": "aggregation", "message": "x", "count": 1}], status="failed"
        )
        with tempfile.TemporaryDirectory() as directory, \
             patch("storyforge.pipeline.probe_media", return_value=MediaInfo(Path("x.mp4"), 10000, False)), \
             patch("storyforge.pipeline.split_tracks", return_value=MediaTracks(
                 Track(Path("v"), TimeSpan(0, 10000)), None)), \
             patch("storyforge.pipeline.analyze_visual", return_value=VisualResult([], [])), \
             patch("storyforge.pipeline.analyze_audio_branch", return_value=(
                 AudioResult(False, [], [], status="unavailable", warnings=[]),
                 SpeechResult(False, [], [], "", "auto", "ok", []),
             )), \
             patch("storyforge.pipeline.aggregate", return_value=failed):
            result = analyze_video(Path("x.mp4"), Path(directory), config)

        self.assertEqual(result.status, "partial")
        self.assertEqual(result.aggregation.status, "failed")


if __name__ == "__main__":
    unittest.main()
