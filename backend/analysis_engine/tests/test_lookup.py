import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from storyforge.config import load_config
from storyforge.demo import build_demo
from storyforge.lookup import find_object, moment_view, resolve_ref, scene_view, verify
from storyforge.output import write_results
from tests.test_core import ROOT


class LookupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._temp = tempfile.TemporaryDirectory()
        cls.root = Path(cls._temp.name)
        write_results(
            build_demo(), cls.root, "demo", load_config(ROOT / "config.json"),
            generated_at="2026-11-29T00:00:00+00:00",
        )
        cls.detail = json.loads((cls.root / "analysis_detail.json").read_text(encoding="utf-8"))
        cls.index = json.loads((cls.root / "search_index.json").read_text(encoding="utf-8"))

    @classmethod
    def tearDownClass(cls):
        cls._temp.cleanup()

    def test_resolve_pointer_and_object_lookup(self):
        self.assertEqual(resolve_ref(self.detail, "/scenes/0")["scene_id"], "scene_0001")
        self.assertEqual(find_object(self.detail, "utterance", "uttr_0001")["text"], "我先把门打开。")
        self.assertEqual(find_object(self.detail, "moment", "moment_0001")["title"], "打开门")
        with self.assertRaises(ValueError):
            resolve_ref(self.detail, "/missing/0")

    def test_scene_and_moment_views(self):
        view = scene_view(self.detail, "scene_0001")
        self.assertEqual(view["scene"]["scene_id"], "scene_0001")
        self.assertEqual(view["visual_segment"]["segment_id"], "scene_0001")
        self.assertEqual(len(view["changes"]), 1)
        self.assertEqual(len(view["audio_events"]), 1)
        self.assertEqual(len(view["utterances"]), 1)
        self.assertEqual(moment_view(self.detail, "moment_0001")["scene"]["scene_id"], "scene_0001")

    def test_verify_and_cli(self):
        self.assertTrue(verify(self.detail, self.index, self.root / "search_index.json")["ok"])
        result = subprocess.run(
            [sys.executable, "-m", "storyforge.lookup", "--index", str(self.root / "search_index.json"),
             "--scene", "scene_0001"],
            cwd=ROOT, capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", errors="replace"))
        payload = json.loads(result.stdout.decode("utf-8"))
        self.assertEqual(payload["scene"]["scene_id"], "scene_0001")

    def test_unknown_id_fails(self):
        with self.assertRaises(ValueError):
            find_object(self.detail, "scene", "scene_9999")


if __name__ == "__main__":
    unittest.main()