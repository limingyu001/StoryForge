import json
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.validate_outputs import validate  # noqa: E402
from storyforge.audio import _clip_span  # noqa: E402
from storyforge.cache import atomic_json, load_cache, merge_cache  # noqa: E402
from storyforge.config import _validate, load_config  # noqa: E402
from storyforge.contracts import ExcludedVisualRange, TimeSpan  # noqa: E402
from storyforge.demo import build_demo  # noqa: E402
from storyforge.indexing import build_change_records  # noqa: E402
from storyforge.keys import ApiKeys, load_api_keys  # noqa: E402
from storyforge.llm import DashScopeClient, load_json_object  # noqa: E402
from storyforge.media import _first_stream, _relative_span  # noqa: E402
from storyforge.output import write_results  # noqa: E402
from storyforge.visual import _valid_ranges  # noqa: E402


class CoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = load_config(ROOT / "config.json")

    def test_config_has_new_sections(self):
        self.assertEqual(self.config.api_keys_path.name, "api_keys.json")
        self.assertEqual(self.config.vad.chunk_ms, 32)
        self.assertEqual(self.config.speech.model, "mimo-v2.5-asr")
        self.assertEqual(self.config.aggregation.model, "qwen3.8-flash")
        self.assertEqual(self.config.output.search_index_max_bytes, 8192)
        self.assertEqual(self.config.visual.describe_layout, "separate")
        self.assertTrue(self.config.visual.enable_near_duplicate_filter)
        self.assertAlmostEqual(self.config.visual.near_duplicate_max_diff, 0.02)
        self.assertTrue(self.config.vad.model_path.is_file())

    def test_grid_layout_config_is_validated(self):
        _validate(self.config)
        with self.assertRaises(RuntimeError):
            _validate(
                replace(
                    self.config,
                    visual=replace(self.config.visual, describe_layout="unknown"),
                )
            )
        with self.assertRaises(RuntimeError):
            _validate(
                replace(
                    self.config,
                    visual=replace(self.config.visual, near_duplicate_max_diff=2.0),
                )
            )

    def test_api_keys_are_loaded_from_file_without_env(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "keys.json"
            path.write_text(json.dumps({
                "dashscope": {"api_key": "ds-secret"},
                "mimo": {"api_key": "mimo-secret", "base_url": "https://example.test/v1/"},
            }), encoding="utf-8")
            keys = load_api_keys(path)
            self.assertEqual(keys.dashscope, "ds-secret")
            self.assertEqual(keys.mimo, "mimo-secret")
            self.assertEqual(keys.mimo_base_url, "https://example.test/v1")
            self.assertNotIn("ds-secret", repr(keys))
            self.assertNotIn("mimo-secret", repr(keys))

    def test_missing_or_placeholder_keys_are_empty(self):
        self.assertEqual(load_api_keys(Path("missing.json")), ApiKeys())
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "keys.json"
            path.write_text('{"dashscope":{"api_key":"REPLACE_ME"},"mimo":{"api_key":""}}', encoding="utf-8")
            keys = load_api_keys(path)
            self.assertFalse(keys.dashscope)
            self.assertFalse(keys.mimo)

    def test_client_repr_hides_key(self):
        client = DashScopeClient("sk-secret", "model")
        self.assertNotIn("sk-secret", repr(client))

    def test_clip_padding_clamps_to_track(self):
        self.assertEqual(_clip_span(TimeSpan(100, 900), [], 100, 900, 5), TimeSpan(100, 900))

    def test_valid_ranges_handle_unsorted_exclusions(self):
        excluded = [
            ExcludedVisualRange(TimeSpan(a, b), "black_screen")
            for a, b in ((500, 800), (200, 600), (1100, 1200))
        ]
        self.assertEqual(
            _valid_ranges(TimeSpan(0, 1000), excluded),
            [TimeSpan(0, 200), TimeSpan(800, 1000)],
        )

    def test_cover_art_is_not_selected_as_video(self):
        streams = [
            {"codec_type": "video", "disposition": {"attached_pic": 1}},
            {"codec_type": "video", "index": 2},
        ]
        self.assertEqual(_first_stream({"streams": streams}, "video")["index"], 2)

    def test_audio_stream_offset_is_relative_to_video(self):
        self.assertEqual(
            _relative_span({"start_time": "2.5", "duration": "3"}, 2, 5000),
            TimeSpan(500, 3500),
        )

    def test_json_object_parser_handles_fences_and_prose(self):
        self.assertEqual(load_json_object('```json\n{"a":1}\n```'), {"a": 1})
        self.assertEqual(load_json_object('前言 {"a": 2} 后记'), {"a": 2})
        self.assertIsNone(load_json_object("not json"))

    def test_cache_merge_and_corrupt_file(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            merge_cache(root, "cache/test.json", {"a": 1})
            merge_cache(root, "cache/test.json", {"b": 2})
            self.assertEqual(load_cache(root, "cache/test.json"), {"a": 1, "b": 2})
            (root / "cache/test.json").write_text("broken", encoding="utf-8")
            self.assertEqual(load_cache(root, "cache/test.json"), {})
            atomic_json(root / "cache/other.json", {"ok": True})
            self.assertEqual(load_cache(root, "cache/other.json"), {"ok": True})

    def test_demo_builds_change_records(self):
        self.assertEqual(len(build_change_records(build_demo().visual)), 1)

    def test_demo_outputs_validate(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            paths = write_results(
                build_demo(), root, "demo", self.config, generated_at="2026-11-29T00:00:00+00:00"
            )
            self.assertEqual([path.name for path in paths], ["analysis_detail.json", "search_index.json"])
            self.assertLessEqual((root / "search_index.json").stat().st_size, 8192)
            report = validate(root)
            self.assertTrue(report["ok"])
            self.assertEqual(report["scenes"], 1)

    def test_cli_demo_without_site_packages(self):
        with tempfile.TemporaryDirectory() as directory:
            result = subprocess.run(
                [sys.executable, "-S", "main.py", "--demo", "--output", directory],
                cwd=ROOT,
                capture_output=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", errors="replace"))
            root = Path(directory)
            self.assertTrue((root / "analysis_detail.json").is_file())
            self.assertTrue((root / "search_index.json").is_file())
            report = json.loads((root / "debug/run_metrics.json").read_text(encoding="utf-8"))
            self.assertEqual(report["status"], "success")
            self.assertEqual(report["counters"]["model_attempts"], 0)


if __name__ == "__main__":
    unittest.main()