import json
import tempfile
import unittest
from pathlib import Path

from scripts.validate_outputs import validate
from storyforge.config import load_config
from storyforge.demo import build_demo
from storyforge.indexing import _measure, fit_index
from storyforge.lookup import resolve_ref, scene_view, verify
from storyforge.output import write_results
from tests.test_core import ROOT


class OutputSchemaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = load_config(ROOT / "config.json")

    def test_demo_outputs_two_documents_and_verifies(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            paths = write_results(
                build_demo(), root, "demo", self.config,
                generated_at="2026-11-29T00:00:00+00:00",
            )
            self.assertEqual([path.name for path in paths], ["analysis_detail.json", "search_index.json"])
            detail = json.loads((root / "analysis_detail.json").read_text(encoding="utf-8"))
            index = json.loads((root / "search_index.json").read_text(encoding="utf-8"))
            self.assertEqual(detail["schema_version"], "2.0")
            self.assertEqual(index["schema_version"], "1.0")
            self.assertLessEqual((root / "search_index.json").stat().st_size, 8192)
            self.assertTrue(verify(detail, index, root / "search_index.json")["ok"])
            self.assertEqual(resolve_ref(detail, "/scenes/0")["scene_id"], "scene_0001")
            self.assertIn("visual_segment", scene_view(detail, "scene_0001"))
            self.assertTrue(validate(root)["ok"])

    def test_index_budget_trims_many_scenes(self):
        index = {
            "schema_version": "1.0",
            "time_unit": "ms",
            "detail_file": "analysis_detail.json",
            "detail_ref_format": "json_pointer",
            "lookup_hint": "",
            "source_video": "x.mp4",
            "duration_ms": 100000,
            "status": "ok",
            "generated_at_utc": "2026-11-29T00:00:00+00:00",
            "warnings": [],
            "truncated": {"scenes": False, "transcript": False, "facets": False, "overall": False, "key_moments": False},
            "overall": {
                "title": "x", "one_line_summary": "x", "content_type": "x", "tone": ["x"],
                "keywords": ["x"], "main_subjects": [], "locations": [],
            },
            "scenes": [
                {
                    "scene_id": f"scene_{number:04d}",
                    "status": "ok",
                    "span": {"start_ms": number * 500, "end_ms": number * 500 + 500},
                    "summary": "很长的场景摘要" * 10,
                    "tags": ["标签一", "标签二", "标签三", "标签四"],
                    "narrative_role": "开场",
                    "highlight": True,
                    "detail_ref": f"/scenes/{number}",
                }
                for number in range(200)
            ],
            "key_moments": [
                {"moment_id": f"moment_{number:04d}", "span": {"start_ms": number * 500, "end_ms": number * 500 + 500},
                 "title": "关键瞬间", "reason": "测试", "scene_id": f"scene_{number:04d}",
                 "detail_ref": f"/key_moments/{number}"}
                for number in range(30)
            ],
            "facets": {key: [{"name": "项目", "scene_ids": ["scene_0001", "scene_0002"]}] for key in
                       ("people", "places", "objects", "actions", "emotions", "topics")},
            "transcript_outline": [
                {"scene_id": f"scene_{number:04d}", "span": {"start_ms": number * 500, "end_ms": number * 500 + 500},
                 "gist": "转写摘要" * 10, "utterance_ids": ["uttr_0001"]}
                for number in range(50)
            ],
            "stats": {"scene_count": 200, "utterance_count": 1, "audio_event_count": 0, "key_moment_count": 30},
        }
        fitted = fit_index(index, self.config)
        self.assertLessEqual(_measure(fitted), self.config.output.search_index_max_bytes)
        self.assertTrue(fitted["truncated"]["scenes"])
        self.assertLessEqual(len(fitted["scenes"]), self.config.output.index_max_scenes)


if __name__ == "__main__":
    unittest.main()