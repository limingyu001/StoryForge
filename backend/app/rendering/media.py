from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image


def ffmpeg_bin(config: Any) -> str:
    return str(getattr(config, "ffmpeg_bin", "ffmpeg") or "ffmpeg")


def ffprobe_bin(config: Any) -> str:
    return str(getattr(config, "ffprobe_bin", "ffprobe") or "ffprobe")


def probe_duration_ms(path: Path, config: Any) -> int | None:
    try:
        completed = subprocess.run(
            [
                ffprobe_bin(config),
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(path),
            ],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        seconds = float(completed.stdout.strip())
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    if seconds <= 0:
        return None
    return int(seconds * 1000)


class ClipFrameDecoder:
    """Sequential RGBA frame decoder for one clip.

    Output frames are already letterboxed into the sequence frame size, so the
    compositor only has to apply the element transform.
    """

    def __init__(
        self,
        path: Path,
        *,
        start_ms: int,
        fps: int,
        width: int,
        height: int,
        config: Any,
    ) -> None:
        self.path = path
        self.start_ms = max(0, start_ms)
        self.fps = max(1, fps)
        self.width = width
        self.height = height
        self.config = config
        self.frame_size = width * height * 4
        self.process: subprocess.Popen[bytes] | None = None
        self.current_index = -1
        self.last_frame: Image.Image | None = None
        self.finished = False

    def _start(self) -> None:
        filters = (
            f"fps={self.fps},"
            f"scale={self.width}:{self.height}:force_original_aspect_ratio=decrease:flags=bicubic,"
            f"pad={self.width}:{self.height}:(ow-iw)/2:(oh-ih)/2:color=0x00000000,"
            "format=rgba"
        )
        command = [
            ffmpeg_bin(self.config),
            "-v",
            "error",
            "-ss",
            f"{self.start_ms / 1000:.3f}",
            "-i",
            str(self.path),
            "-an",
            "-vf",
            filters,
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgba",
            "-",
        ]
        self.process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )

    def _read_next(self) -> None:
        if self.finished:
            return
        if self.process is None:
            self._start()
        assert self.process is not None and self.process.stdout is not None
        payload = self.process.stdout.read(self.frame_size)
        if len(payload) < self.frame_size:
            self.finished = True
            return
        self.current_index += 1
        self.last_frame = Image.frombytes(
            "RGBA", (self.width, self.height), payload
        )

    def frame_at(self, source_ms: float) -> Image.Image | None:
        if source_ms < self.start_ms:
            target = 0
        else:
            target = int(round((source_ms - self.start_ms) * self.fps / 1000))
        target = max(0, target)
        if target < self.current_index:
            target = self.current_index
        guard = 0
        while self.current_index < target and not self.finished:
            self._read_next()
            guard += 1
            if guard > self.fps * 30:
                break
        if self.last_frame is None and not self.finished:
            self._read_next()
        return self.last_frame

    def close(self) -> None:
        process = self.process
        self.process = None
        if process is None:
            return
        try:
            if process.stdout is not None:
                process.stdout.close()
        except OSError:
            pass
        try:
            process.terminate()
            process.wait(timeout=2)
        except (OSError, subprocess.TimeoutExpired):
            try:
                process.kill()
            except OSError:
                pass


def decode_audio(
    path: Path,
    *,
    start_ms: int,
    duration_ms: int,
    sample_rate: int,
    config: Any,
) -> np.ndarray:
    if duration_ms <= 0:
        return np.zeros((0, 2), dtype=np.float32)
    command = [
        ffmpeg_bin(config),
        "-v",
        "error",
        "-ss",
        f"{max(0, start_ms) / 1000:.3f}",
        "-t",
        f"{duration_ms / 1000:.3f}",
        "-i",
        str(path),
        "-vn",
        "-ac",
        "2",
        "-ar",
        str(sample_rate),
        "-f",
        "f32le",
        "-",
    ]
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            timeout=max(30, int(duration_ms / 1000) + 30),
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return np.zeros((0, 2), dtype=np.float32)
    if completed.returncode != 0 or not completed.stdout:
        return np.zeros((0, 2), dtype=np.float32)
    samples = np.frombuffer(completed.stdout, dtype="<f4")
    if samples.size < 2:
        return np.zeros((0, 2), dtype=np.float32)
    if samples.size % 2:
        samples = samples[:-1]
    return samples.reshape(-1, 2).astype(np.float32, copy=True)


class VideoEncoder:
    def __init__(
        self,
        output_path: Path,
        *,
        width: int,
        height: int,
        fps: int,
        audio_path: Path | None,
        cover_path: Path | None,
        log_path: Path,
        config: Any,
        video_bitrate_kbps: int | None = None,
    ) -> None:
        self.output_path = output_path
        self.log_path = log_path
        self.log_file = log_path.open("wb")
        command = [
            ffmpeg_bin(config),
            "-y",
            "-v",
            "error",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-s",
            f"{width}x{height}",
            "-r",
            str(fps),
            "-i",
            "-",
        ]
        audio_index: int | None = None
        cover_index: int | None = None
        if audio_path is not None:
            audio_index = 1
            command.extend(["-i", str(audio_path)])
        if cover_path is not None:
            cover_index = 2 if audio_index is not None else 1
            command.extend(["-i", str(cover_path)])
        command.extend(["-map", "0:v:0"])
        if audio_index is not None:
            command.extend(["-map", f"{audio_index}:a:0"])
        if cover_index is not None:
            command.extend(["-map", f"{cover_index}:v:0"])
        command.extend(
            [
                "-c:v:0",
                "libx264",
                "-pix_fmt:v:0",
                "yuv420p",
                "-preset:v:0",
                "veryfast",
            ]
        )
        if video_bitrate_kbps:
            target = max(100, int(video_bitrate_kbps))
            command.extend(
                [
                    "-b:v:0",
                    f"{target}k",
                    "-maxrate:v:0",
                    f"{int(target * 1.15)}k",
                    "-bufsize:v:0",
                    f"{int(target * 2)}k",
                ]
            )
        else:
            command.extend(["-crf:v:0", "18"])
        if cover_index is not None:
            command.extend(
                [
                    "-c:v:1",
                    "mjpeg",
                    "-q:v",
                    "2",
                    "-disposition:v:1",
                    "attached_pic",
                    "-metadata:s:v:1",
                    "title=Cover",
                ]
            )
        if audio_index is not None:
            command.extend(
                [
                    "-c:a:0",
                    "aac",
                    "-b:a",
                    "192k",
                ]
            )
        command.extend(["-movflags", "+faststart", str(output_path)])
        self.process = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=self.log_file,
        )

    def write(self, frame: Image.Image) -> None:
        if self.process.stdin is None:
            raise RuntimeError("ffmpeg 编码器已关闭")
        try:
            self.process.stdin.write(frame.tobytes())
        except OSError as exc:
            self.log_file.flush()
            try:
                tail = self.log_path.read_text(
                    encoding="utf-8", errors="replace"
                )[-2000:]
            except OSError:
                tail = ""
            raise RuntimeError(
                f"FFmpeg 编码失败：{tail or exc}"
            ) from exc

    def abort(self) -> None:
        process = self.process
        if process.stdin is not None:
            try:
                process.stdin.close()
            except OSError:
                pass
        if process.poll() is None:
            try:
                process.terminate()
                process.wait(timeout=2)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    process.kill()
                except OSError:
                    pass
        try:
            self.log_file.close()
        except OSError:
            pass

    def close(self) -> None:
        process = self.process
        if process.stdin is not None:
            try:
                process.stdin.close()
            except OSError:
                pass
        return_code = process.wait()
        self.log_file.close()
        if return_code != 0:
            tail = ""
            try:
                tail = self.log_path.read_text(encoding="utf-8", errors="replace")[-2000:]
            except OSError:
                pass
            raise RuntimeError(f"FFmpeg 编码失败：{tail or return_code}")