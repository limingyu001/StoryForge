import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from storyforge.media import run_command
from tests.test_core import ROOT

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")


@unittest.skipUnless(FFMPEG and FFPROBE, "ffmpeg/ffprobe are required")
class FramesOnlyTests(unittest.TestCase):
    def test_frames_only_cli_writes_manifest_and_no_models(self):
        with tempfile.TemporaryDirectory(prefix="storyforge_frames_") as directory:
            root = Path(directory)
            source = root / "input.mp4"
            output = root / "out"
            run_command([
                FFMPEG, "-v", "error", "-y",
                "-f", "lavfi", "-i", "testsrc2=size=320x240:rate=25:duration=4",
                "-c:v", "mpeg4", "-pix_fmt", "yuv420p", str(source),
            ])
            result = subprocess.run(
                [sys.executable, "main.py", "--frames-only", str(source), "--output", str(output)],
                cwd=ROOT, capture_output=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", errors="replace"))
            manifest = json.loads((output / "frames_manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["mode"], "frames_only")
            self.assertFalse(manifest["audio_extracted"])
            self.assertTrue((output / "frames").is_dir())
            self.assertFalse((output / "analysis_detail.json").exists())
            self.assertFalse((output / "search_index.json").exists())
            self.assertFalse((output / "frames_model").exists())
            self.assertFalse((output / "media/audio.wav").exists())
            frame_files = list((output / "frames").glob("*.jpg"))
            self.assertTrue(frame_files)
            report = json.loads((output / "debug/run_metrics.json").read_text(encoding="utf-8"))
            self.assertEqual(report["counters"]["frame_description_requests"], 0)
            self.assertEqual(report["counters"]["asr_requests"], 0)


if __name__ == "__main__":
    unittest.main()