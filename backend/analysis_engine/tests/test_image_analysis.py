import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT.parent
for _path in (str(ROOT), str(BACKEND)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from model_gateway.errors import ModelNotConfiguredError  # noqa: E402
from scripts.validate_outputs import validate  # noqa: E402
from storyforge.config import load_config  # noqa: E402
from storyforge.image_analysis import analyze_image  # noqa: E402
from storyforge.llm import ModelError, resolved_model  # noqa: E402
from storyforge.output import write_results  # noqa: E402
from storyforge.telemetry import run_session  # noqa: E402

FALLBACK_WARNING = {
    "code": "image_analysis_fallback",
    "message": "图片描述模型返回无法解析，已使用兜底描述",
}

VALID_PAYLOAD = {
    "title": "标题" * 40,
    "one_line_summary": "摘要" * 50,
    "summary": "描述" * 400,
    "content_type": "摄影照片类型" * 10,
    "tone": ["温暖", "温暖", "宁静", "明亮", "活泼", "复古", "简洁", "寒冷"],
    "keywords": [f"标签{i}" for i in range(15)] + ["标签0"],
    "main_subjects": [f"主体{i}" for i in range(1, 11)]
    + [{"name": "猫", "description": "一只猫"}],
    "locations": [{"name": "公园", "description": "城市公园"}, "街道"]
    + [f"地点{i}" for i in range(1, 10)],
}
VALID_RESPONSE = json.dumps(VALID_PAYLOAD, ensure_ascii=False)


class FakeClient:
    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error
        self.calls = []

    def call_vision(self, image_uri, prompt, purpose):
        self.calls.append(
            {"image_uri": image_uri, "prompt": prompt, "purpose": purpose}
        )
        if self.error is not None:
            raise self.error
        return self.response


def make_image(path: Path, suffix: str) -> None:
    import cv2
    import numpy as np

    image = np.zeros((32, 48, 3), dtype=np.uint8)
    image[:, :, 1] = 120
    ok, buffer = cv2.imencode(suffix, image)
    if not ok:
        raise AssertionError("failed to encode test image")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(buffer.tobytes())


def assert_unavailable_branches(case: unittest.TestCase, result) -> None:
    case.assertEqual(result.visual.segments, [])
    case.assertEqual(result.visual.excluded_ranges, [])
    case.assertEqual(result.visual.change_signals, [])
    case.assertEqual(result.visual.status, "unavailable")
    case.assertFalse(result.audio.has_audio)
    case.assertEqual(result.audio.events, [])
    case.assertEqual(result.audio.clips, [])
    case.assertEqual(result.audio.status, "unavailable")
    case.assertFalse(result.speech.has_speech)
    case.assertEqual(result.speech.vad_ranges, [])
    case.assertEqual(result.speech.utterances, [])
    case.assertEqual(result.speech.transcript, "")
    case.assertEqual(result.speech.language_requested, "")
    case.assertEqual(result.speech.status, "unavailable")


class ImageAnalysisTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = load_config(ROOT / "config.json")

    def test_valid_png_and_jpg_call_vision_once_and_normalize(self):
        for suffix in (".png", ".jpg"):
            with self.subTest(suffix=suffix), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                source = root / "中文素材目录" / f"示例 图片{suffix}"
                make_image(source, suffix)
                output = root / "out"
                client = FakeClient(response=VALID_RESPONSE)
                with patch("sys.stderr", io.StringIO()):
                    with run_session(output, "image_analysis") as report:
                        result = analyze_image(
                            source, output, self.config, client=client
                        )

                self.assertEqual(len(client.calls), 1)
                call = client.calls[0]
                self.assertEqual(call["image_uri"], source)
                self.assertEqual(call["purpose"], "图片分析")
                for field in (
                    "title", "one_line_summary", "summary", "content_type",
                    "tone", "keywords", "main_subjects", "locations", "JSON",
                ):
                    self.assertIn(field, call["prompt"])
                self.assertEqual(report["stages"][0]["name"], "image")
                self.assertEqual(report["stages"][0]["status"], "success")
                self.assertEqual(report["counters"]["image_analysis_requests"], 1)

                self.assertEqual(result.media.media_type, "image")
                self.assertEqual(result.media.source_video, source)
                self.assertIsNone(result.media.duration_ms)
                self.assertFalse(result.media.has_audio)
                self.assertEqual(result.status, "ok")
                self.assertEqual(result.warnings, [])
                assert_unavailable_branches(self, result)

                aggregation = result.aggregation
                self.assertEqual(aggregation.status, "ok")
                self.assertEqual(aggregation.warnings, [])
                self.assertEqual(aggregation.scene_summaries, [])
                self.assertEqual(aggregation.key_moments, [])
                self.assertEqual(aggregation.facets, {})

                overall = aggregation.overall
                self.assertEqual(overall.source, "model")
                self.assertLessEqual(len(overall.title), 60)
                self.assertLessEqual(len(overall.one_line_summary), 80)
                self.assertLessEqual(
                    len(overall.summary), self.config.aggregation.max_overall_chars
                )
                self.assertLessEqual(len(overall.content_type), 40)
                self.assertEqual(
                    overall.tone, ["温暖", "宁静", "明亮", "活泼", "复古", "简洁"]
                )
                self.assertEqual(len(overall.keywords), 12)
                self.assertEqual(overall.keywords[0], "标签0")
                self.assertEqual(len(overall.main_subjects), 8)
                self.assertEqual(len(overall.locations), 8)
                for item in overall.main_subjects + overall.locations:
                    self.assertEqual(set(item), {"name", "description", "scene_ids"})
                    self.assertEqual(item["scene_ids"], [])
                self.assertEqual(overall.narrative_structure, [])
                self.assertEqual(overall.cross_modal_insights, [])
                self.assertEqual(overall.editing_suggestions, [])
                self.assertEqual(
                    overall.evidence,
                    {
                        "scene_ids": [],
                        "change_ids": [],
                        "audio_event_ids": [],
                        "utterance_ids": [],
                    },
                )

    def test_invalid_json_and_missing_keys_use_fallback_once(self):
        responses = (
            "这不是 JSON",
            '```json\n{"title": "只有标题"}\n```',
        )
        for response in responses:
            with self.subTest(response=response), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                source = root / "示例图片.png"
                make_image(source, ".png")
                client = FakeClient(response=response)
                result = analyze_image(
                    source, root / "out", self.config, client=client
                )

                self.assertEqual(len(client.calls), 1)
                self.assertEqual(result.status, "partial")
                self.assertEqual(result.aggregation.status, "failed")
                self.assertEqual(result.aggregation.warnings, [FALLBACK_WARNING])
                self.assertEqual(result.warnings, [FALLBACK_WARNING])
                assert_unavailable_branches(self, result)

                overall = result.aggregation.overall
                self.assertEqual(overall.source, "fallback")
                self.assertEqual(overall.title, source.stem[:60])
                self.assertEqual(overall.one_line_summary, f"图片素材：{source.name}"[:80])
                self.assertIn("48×32", overall.summary)
                self.assertIn("未能从模型返回解析出图片描述", overall.summary)
                self.assertLessEqual(
                    len(overall.summary), self.config.aggregation.max_overall_chars
                )
                self.assertEqual(overall.content_type, "image")
                self.assertEqual(overall.tone, [])
                self.assertEqual(overall.keywords, [])
                self.assertEqual(overall.main_subjects, [])
                self.assertEqual(overall.locations, [])
                self.assertEqual(overall.narrative_structure, [])
                self.assertEqual(overall.cross_modal_insights, [])
                self.assertEqual(overall.editing_suggestions, [])
                self.assertEqual(
                    overall.evidence,
                    {
                        "scene_ids": [],
                        "change_ids": [],
                        "audio_event_ids": [],
                        "utterance_ids": [],
                    },
                )

    def test_parses_fenced_and_prose_json(self):
        wrapped_responses = (
            f"```json\n{VALID_RESPONSE}\n```",
            f"以下是图片分析结果：{VALID_RESPONSE} 请查收。",
        )
        for response in wrapped_responses:
            with self.subTest(prefix=response[:12]), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                source = root / "示例图片.png"
                make_image(source, ".png")
                client = FakeClient(response=response)
                result = analyze_image(
                    source, root / "out", self.config, client=client
                )
                self.assertEqual(len(client.calls), 1)
                self.assertEqual(result.status, "ok")
                self.assertEqual(result.aggregation.overall.source, "model")

    def test_model_errors_propagate_without_fallback(self):
        errors = (
            ModelError("视觉调用失败", retryable=True),
            ModelNotConfiguredError("未配置 vision 模型"),
        )
        for error in errors:
            with self.subTest(error=type(error).__name__), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                source = root / "示例图片.png"
                make_image(source, ".png")
                client = FakeClient(error=error)
                with self.assertRaises(type(error)):
                    analyze_image(source, root / "out", self.config, client=client)
                self.assertEqual(len(client.calls), 1)

    def test_undecodable_files_raise_without_calling_client(self):
        cases = {
            "vector.svg": b'<svg xmlns="http://www.w3.org/2000/svg"></svg>',
            "garbage.png": b"\x00\x01not an image",
            "empty.jpg": b"",
        }
        for name, data in cases.items():
            with self.subTest(name=name), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                source = root / name
                source.write_bytes(data)
                client = FakeClient(response=VALID_RESPONSE)
                with self.assertRaisesRegex(RuntimeError, "图片无法解码或格式不支持"):
                    analyze_image(source, root / "out", self.config, client=client)
                self.assertEqual(client.calls, [])

    def test_default_client_uses_vision_config(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "示例图片.png"
            make_image(source, ".png")
            fake = FakeClient(response=VALID_RESPONSE)
            with (
                patch("storyforge.image_analysis.ensure_models_configured") as ensure,
                patch("storyforge.image_analysis.DashScopeClient", return_value=fake) as client_cls,
            ):
                result = analyze_image(source, root / "out", self.config)
            ensure.assert_called_once_with("vision")
            client_cls.assert_called_once_with(
                "",
                resolved_model("vision", self.config.visual.dashscope_model),
                temperature=self.config.visual.model_temperature,
                max_retries=self.config.visual.model_max_retries,
                backoff_ms=self.config.visual.model_retry_backoff_ms,
            )
            self.assertEqual(result.status, "ok")
            self.assertEqual(len(fake.calls), 1)

    def test_write_results_image_contract_and_validator(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "示例图片.png"
            make_image(source, ".png")
            result = analyze_image(
                source,
                root / "work",
                self.config,
                client=FakeClient(response=VALID_RESPONSE),
            )
            output = root / "out"
            paths = write_results(
                result,
                output,
                "image_analysis",
                self.config,
                generated_at="2026-12-21T00:00:00+00:00",
            )
            self.assertEqual(
                [path.name for path in paths],
                ["analysis_detail.json", "search_index.json"],
            )
            detail = json.loads((output / "analysis_detail.json").read_text(encoding="utf-8"))
            index = json.loads((output / "search_index.json").read_text(encoding="utf-8"))

            meta = detail["meta"]
            self.assertEqual(meta["media_type"], "image")
            self.assertEqual(meta["processing_mode"], "image_analysis")
            self.assertIsNone(meta["duration_ms"])
            self.assertFalse(meta["has_audio"])
            self.assertEqual(
                meta["models"],
                {"vision": resolved_model("vision", self.config.visual.dashscope_model)},
            )
            self.assertEqual(meta["time_basis"], {})
            self.assertEqual(
                meta["settings"],
                {"search_index_max_bytes": self.config.output.search_index_max_bytes},
            )
            self.assertEqual(meta["warnings"], [])

            self.assertEqual(detail["scenes"], [])
            self.assertEqual(detail["key_moments"], [])
            self.assertEqual(detail["timeline"], [])
            self.assertTrue(detail["overall"]["summary"])
            self.assertTrue(detail["overall"]["keywords"])
            dimensions = detail["dimensions"]
            self.assertEqual(dimensions["visual"]["segments"], [])
            self.assertEqual(dimensions["visual"]["changes"], [])
            self.assertEqual(dimensions["visual"]["change_signals"], [])
            self.assertEqual(dimensions["audio"]["events"], [])
            self.assertEqual(dimensions["audio"]["clips"], [])
            self.assertEqual(dimensions["speech"]["utterances"], [])

            self.assertEqual(index["media_type"], "image")
            self.assertEqual(index["overall"]["summary"], detail["overall"]["summary"])
            self.assertEqual(index["scenes"], [])
            self.assertEqual(index["key_moments"], [])
            self.assertEqual(index["transcript_outline"], [])
            self.assertEqual(
                index["stats"],
                {
                    "scene_count": 0,
                    "utterance_count": 0,
                    "audio_event_count": 0,
                    "key_moment_count": 0,
                },
            )
            self.assertLessEqual(
                (output / "search_index.json").stat().st_size,
                self.config.output.search_index_max_bytes,
            )
            self.assertLessEqual((output / "search_index.json").stat().st_size, 8192)

            validated = validate(output)
            self.assertTrue(validated["ok"])

    def test_cli_image_branch_writes_outputs_without_model(self):
        import main as engine_main

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "cli 图片.png"
            make_image(source, ".png")
            output = root / "out"
            result = analyze_image(
                source,
                root / "work",
                self.config,
                client=FakeClient(response=VALID_RESPONSE),
            )
            argv = ["main.py", "--image", str(source), "--output", str(output)]
            with (
                patch.object(engine_main, "_bootstrap_model_gateway") as bootstrap,
                patch.object(engine_main, "analyze_image", return_value=result) as analyze,
                patch.object(sys, "argv", argv),
                patch("sys.stdout", io.StringIO()),
                patch("sys.stderr", io.StringIO()),
            ):
                engine_main.main()

            bootstrap.assert_called_once()
            analyze.assert_called_once()
            call_args = analyze.call_args.args
            self.assertEqual(call_args[0], source.resolve())
            self.assertEqual(call_args[1], output)
            detail = json.loads(
                (output / "analysis_detail.json").read_text(encoding="utf-8")
            )
            self.assertEqual(detail["meta"]["processing_mode"], "image_analysis")
            self.assertEqual(detail["meta"]["media_type"], "image")
            self.assertTrue(validate(output)["ok"])


if __name__ == "__main__":
    unittest.main()
