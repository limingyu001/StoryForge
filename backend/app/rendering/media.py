from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import numpy as np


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


def decode_audio(
    path: Path,
    *,
    start_ms: int,
    duration_ms: int,
    sample_rate: int,
    config: Any,
) -> np.ndarray:
    """Decode an audio range into float32 stereo samples via FFmpeg."""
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
