"""ffprobe helpers shared by asset replacement and re-linking."""

from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

from app.editing.schema import AssetProbe


def _rate(value: str | None) -> float | None:
    if not value:
        return None
    if "/" in value:
        numerator, _, denominator = value.partition("/")
        try:
            result = float(numerator) / float(denominator or 1)
        except (TypeError, ValueError, ZeroDivisionError):
            return None
        return result if result > 0 else None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if result > 0 else None


def probe_media_file(
    path: Path, ffprobe_bin: str | None = None
) -> AssetProbe:
    """Read duration/resolution/audio metadata; never raises on probe failure."""
    try:
        completed = subprocess.run(
            [
                ffprobe_bin or "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration:stream=codec_type,width,height,"
                "avg_frame_rate,sample_rate,channels",
                "-of",
                "json",
                str(path),
            ],
            capture_output=True,
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return AssetProbe()
    if completed.returncode != 0:
        return AssetProbe()
    try:
        payload = json.loads(completed.stdout.decode("utf-8", errors="replace"))
    except (ValueError, UnicodeDecodeError):
        return AssetProbe()

    streams = payload.get("streams") or []
    video = next(
        (stream for stream in streams if stream.get("codec_type") == "video"),
        None,
    )
    audio = next(
        (stream for stream in streams if stream.get("codec_type") == "audio"),
        None,
    )
    duration_ms: int | None = None
    raw_duration = (payload.get("format") or {}).get("duration")
    if raw_duration not in (None, "", "N/A"):
        try:
            duration_ms = max(0, int(round(float(raw_duration) * 1000)))
        except (TypeError, ValueError):
            duration_ms = None

    sample_rate = None
    channels = None
    if audio is not None:
        try:
            sample_rate = int(audio.get("sample_rate"))
        except (TypeError, ValueError):
            sample_rate = None
        try:
            channels = int(audio.get("channels"))
        except (TypeError, ValueError):
            channels = None

    return AssetProbe(
        duration_ms=duration_ms,
        fps=_rate(video.get("avg_frame_rate")) if video else None,
        width=video.get("width") if video else None,
        height=video.get("height") if video else None,
        has_audio=audio is not None,
        audio_sample_rate=sample_rate,
        audio_channels=channels,
    )


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()