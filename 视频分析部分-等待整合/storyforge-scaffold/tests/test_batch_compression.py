import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

import cv2
import numpy as np

from storyforge.config import load_config
from storyforge.contracts import Frame, TimeSpan
from storyforge.visual import (
    _compose_grid,
    _describe_frames,
    _describe_frames_batch,
    _filter_near_duplicates,
    _imread_image,
    _near_duplicate_signature,
    _prepare_model_frame,
)
from tests.test_core import ROOT


class FakeBatchClient:
    def __init__(self, response=None):
        self.calls = 0
        self.response = response
        self.fallback_calls = 0

    def call_messages(self, messages, purpose, *, max_tokens=None):
        self.calls += 1
        if self.response is not None:
            return self.response
        text = " ".join(
            item.get("text", "") for item in messages[0]["content"]
            if isinstance(item, dict)
        )
        ids = []
        for frame_id in __import__("re").findall(r"\b(f\d{8})\b", text):
            if frame_id not in ids:
                ids.append(frame_id)
        return json.dumps(
            [{"frame_id": frame_id, "description": f"批量描述 {frame_id}"} for frame_id in ids],
            ensure_ascii=False,
        )

    def call_vision(self, image_uri, prompt, purpose):
        self.fallback_calls += 1
        return f"逐帧描述 {self.fallback_calls}"


class BatchAndCompressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = load_config(ROOT / "config.json").visual

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="storyforge_batch_")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.frames = []
        self.paths = []
        for index, color in enumerate(((0, 0, 255), (255, 0, 0))):
            path = self.root / "frames" / f"scene_0001_{index * 2000:08d}.jpg"
            path.parent.mkdir(parents=True, exist_ok=True)
            image = np.full((720, 1280, 3), color, dtype=np.uint8)
            cv2.imwrite(str(path), image)
            timestamp = index * 2000
            self.frames.append(Frame(timestamp, path.relative_to(self.root).as_posix(), "x", f"f{timestamp:08d}"))
            self.paths.append(path)

    def config_without_compression(self):
        return replace(self.config, enable_model_frame_compression=False, describe_batch_size=4)

    def test_model_copy_is_960_and_keeps_original(self):
        source = self.paths[0]
        target = _prepare_model_frame(source, self.root, self.config, "ffmpeg")
        self.assertEqual(target.parent.name, "frames_model")
        self.assertEqual(cv2.imread(str(source)).shape[1], 1280)
        self.assertEqual(cv2.imread(str(target)).shape[1], 960)
        self.assertLess(target.stat().st_size, source.stat().st_size)

    def test_disabled_compression_returns_original(self):
        target = _prepare_model_frame(
            self.paths[0], self.root,
            replace(self.config, enable_model_frame_compression=False), "ffmpeg",
        )
        self.assertEqual(target, self.paths[0])

    def test_batch_exact_coverage(self):
        client = FakeBatchClient()
        result = _describe_frames_batch(
            client, list(zip(self.frames, self.paths)),
            self.config_without_compression(), self.root, "ffmpeg",
        )
        self.assertEqual(client.calls, 1)
        self.assertEqual(set(result), {"f00000000", "f00002000"})
        self.assertIn("批量描述", result["f00000000"])

    def test_batch_missing_frame_falls_back_only_missing(self):
        client = FakeBatchClient(
            response=json.dumps([{"frame_id": "f00000000", "description": "批量第一张"}])
        )
        result = _describe_frames_batch(
            client, list(zip(self.frames, self.paths)),
            self.config_without_compression(), self.root, "ffmpeg",
        )
        self.assertEqual(result["f00000000"], "批量第一张")
        self.assertEqual(result["f00002000"], "逐帧描述 1")
        self.assertEqual(client.fallback_calls, 1)

    def test_invalid_batch_json_falls_back_all(self):
        client = FakeBatchClient(response="not JSON")
        result = _describe_frames_batch(
            client, list(zip(self.frames, self.paths)),
            self.config_without_compression(), self.root, "ffmpeg",
        )
        self.assertEqual(set(result), {"f00000000", "f00002000"})
        self.assertEqual(client.fallback_calls, 2)

    def grid_config(self):
        return replace(
            self.config,
            enable_model_frame_compression=False,
            describe_layout="grid",
            describe_batch_size=1,
        )

    def test_grid_composes_fixed_1920_by_1080(self):
        grid = _compose_grid(
            list(zip(self.frames, self.paths)), self.grid_config(), self.root, "ffmpeg"
        )
        self.assertIsNotNone(grid)
        self.assertEqual(grid.parent.name, "frames_grid")
        self.assertEqual(cv2.imread(str(grid)).shape[:2], (1080, 1920))

    def test_grid_and_signature_support_non_ascii_paths(self):
        output = self.root / "中文输出"
        grid = _compose_grid(
            list(zip(self.frames, self.paths)), self.grid_config(), output, "ffmpeg"
        )
        self.assertIsNotNone(grid)
        self.assertIn("中文输出", str(grid))
        self.assertEqual(_imread_image(grid, cv2.IMREAD_COLOR).shape[:2], (1080, 1920))
        self.assertIsNotNone(_near_duplicate_signature(self.paths[0]))

    def test_grid_batch_describes_all_frames_in_one_request(self):
        client = FakeBatchClient()
        result = _describe_frames_batch(
            client, list(zip(self.frames, self.paths)),
            self.grid_config(), self.root, "ffmpeg",
        )
        self.assertEqual(client.calls, 1)
        self.assertEqual(set(result), {"f00000000", "f00002000"})

    def test_near_duplicate_frames_are_filtered_and_reuse_description(self):
        duplicate_path = self.root / "frames" / "scene_0001_00001000.jpg"
        cv2.imwrite(str(duplicate_path), np.full((720, 1280, 3), (0, 0, 255), np.uint8))
        duplicate = Frame(
            1000, duplicate_path.relative_to(self.root).as_posix(), None, "f00001000"
        )
        pending = [
            (self.frames[0], self.paths[0]),
            (duplicate, duplicate_path),
            (self.frames[1], self.paths[1]),
        ]
        config = self.config_without_compression()
        unique, duplicate_of = _filter_near_duplicates(pending, config)
        self.assertEqual(
            [frame.frame_id for frame, _ in unique], ["f00000000", "f00002000"]
        )
        self.assertEqual(duplicate_of, {"f00001000": "f00000000"})

        client = FakeBatchClient()
        texts, mapping = _describe_frames(client, pending, config, self.root, "ffmpeg")
        self.assertEqual(client.calls, 1)
        self.assertEqual(len(texts), 3)
        self.assertEqual(texts[1], texts[0])
        self.assertEqual(mapping, duplicate_of)


if __name__ == "__main__":
    unittest.main()