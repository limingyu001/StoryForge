"""Local media tests. They require ffmpeg/ffprobe and the bundled Silero model."""

import shutil
import tempfile
import unittest
import wave
from pathlib import Path

from storyforge.audio import analyze_audio_branch
from storyforge.config import load_config
from storyforge.contracts import TimeSpan, Track
from storyforge.media import probe_media, run_command, split_tracks
from storyforge.vad import detect_speech_silero
from storyforge.visual import (
    _extract_frame,
    build_change_signals,
    detect_black_ranges,
    detect_segments,
    refine_segments,
    sample_frames,
    scan_frame_stats,
)
from tests.test_core import ROOT

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")


@unittest.skipUnless(FFMPEG and FFPROBE, "ffmpeg/ffprobe are required")
class MediaIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = load_config(ROOT / "config.json")

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="storyforge_test_")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)

    def make_video(self, expression="testsrc2=size=160x96:rate=10:duration=2", name="input.mp4", audio=False):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        command = [FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", expression]
        if audio:
            command += ["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=16000:duration=2"]
        command += ["-c:v", "mpeg4", "-pix_fmt", "yuv420p"]
        if audio:
            command += ["-c:a", "aac", "-shortest"]
        command.append(str(path))
        run_command(command)
        return path

    def test_split_tracks_without_audio(self):
        source = self.make_video()
        media = probe_media(source, self.config.media)
        self.assertFalse(media.has_audio)
        tracks = split_tracks(media, self.root / "out", self.config.media)
        self.assertTrue(tracks.video.file.is_file())
        self.assertIsNone(tracks.audio)

    def test_split_tracks_with_audio_is_16k_mono(self):
        source = self.make_video(audio=True)
        media = probe_media(source, self.config.media)
        self.assertTrue(media.has_audio)
        tracks = split_tracks(media, self.root / "out", self.config.media)
        self.assertIsNotNone(tracks.audio)
        with wave.open(str(tracks.audio.file), "rb") as reader:
            self.assertEqual((reader.getnchannels(), reader.getframerate(), reader.getsampwidth()), (1, 16000, 2))

    def test_chinese_path_and_spaces(self):
        source = self.make_video(name="中文 素材/输入 视频.mp4")
        media = probe_media(source, self.config.media)
        tracks = split_tracks(media, self.root / "中文 输出", self.config.media)
        self.assertTrue(tracks.video.file.is_file())
        self.assertIsNone(tracks.audio)

    def test_black_screen_boundaries(self):
        source = self.root / "black.mp4"
        run_command([
            FFMPEG, "-v", "error", "-y",
            "-f", "lavfi", "-i", "color=red:s=160x96:r=25:d=2",
            "-f", "lavfi", "-i", "color=black:s=160x96:r=25:d=2",
            "-f", "lavfi", "-i", "color=blue:s=160x96:r=25:d=2",
            "-filter_complex", "[0:v][1:v][2:v]concat=n=3:v=1:a=0[v]", "-map", "[v]",
            "-c:v", "mpeg4", "-pix_fmt", "yuv420p", str(source),
        ])
        track = Track(source, TimeSpan(0, 6000))
        excluded = detect_black_ranges(track, self.config.visual, FFMPEG)
        self.assertEqual(len(excluded), 1)
        self.assertLessEqual(abs(excluded[0].span.start_ms - 2000), 100)
        self.assertLessEqual(abs(excluded[0].span.end_ms - 4000), 100)

    def test_hard_cut_produces_change_frames(self):
        source = self.root / "cut.mp4"
        run_command([
            FFMPEG, "-v", "error", "-y",
            "-f", "lavfi", "-i", "color=red:s=160x96:r=25:d=2",
            "-f", "lavfi", "-i", "color=blue:s=160x96:r=25:d=2",
            "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v]", "-map", "[v]",
            "-c:v", "mpeg4", "-pix_fmt", "yuv420p", str(source),
        ])
        track = Track(source, TimeSpan(0, 4000))
        detected = detect_segments(track, self.config.visual)
        stats = scan_frame_stats(track, self.config.visual, FFMPEG)
        segments = refine_segments(detected, stats, self.config.visual)
        signals = build_change_signals(
            stats, [segment.span.start_ms for segment in detected[1:]], segments,
            track, [], self.config.visual,
        )
        frames = []
        for segment in segments:
            frames.extend(sample_frames(
                track, segment, [], signals, self.root, self.config.visual, FFMPEG
            ))
        change_frames = [frame for frame in frames if frame.reason == "change"]
        self.assertTrue(change_frames)
        self.assertTrue(any(1800 <= frame.timestamp_ms <= 2500 for frame in change_frames))

    def test_silence_has_no_vad_ranges(self):
        path = self.root / "silence.wav"
        with wave.open(str(path), "wb") as writer:
            writer.setnchannels(1)
            writer.setsampwidth(2)
            writer.setframerate(16000)
            writer.writeframes(bytes(32000))
        self.assertEqual(
            detect_speech_silero(Track(path, TimeSpan(0, 1000)), self.config.vad),
            [],
        )

    def test_low_frame_rate_tail_records_extracted_time(self):
        import cv2
        source = self.make_video("testsrc2=size=160x96:rate=1/5:duration=12")
        media = probe_media(source, self.config.media)
        frame = _extract_frame(
            Track(source, TimeSpan(0, media.duration_ms)),
            media.duration_ms - 1,
            "scene_0001",
            self.root,
            FFMPEG,
            "representative",
        )
        self.assertEqual(frame.timestamp_ms, media.duration_ms - 1)
        self.assertLessEqual(frame.extracted_ms, frame.timestamp_ms)
        self.assertIsNotNone(cv2.imread(str(self.root / frame.file)))

    def test_no_audio_branch_is_graceful(self):
        audio_result, speech = analyze_audio_branch(
            None, self.root, self.config.audio, self.config.vad,
            self.config.speech, self.config.api_keys,
        )
        self.assertFalse(audio_result.has_audio)
        self.assertFalse(speech.has_speech)
        self.assertTrue((self.root / "debug/audio_boundaries.json").is_file())


if __name__ == "__main__":
    unittest.main()