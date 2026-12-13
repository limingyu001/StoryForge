"""ffprobe helpers shared by asset replacement and re-linking."""

from __future__ import annotations

import hashlib
import json
import subprocess
import threading
import time
from contextvars import ContextVar
from pathlib import Path

from app.editing.schema import AssetProbe

# A missing/corrupt file makes ffprobe fail. Without a cache every project
# read retries the same (possibly 60 s) probe. Successful probes are cached
# briefly too, so a background probe can be picked up by the next read.
_PROBE_FAILURE_TTL_SECONDS = 60.0
_PROBE_SUCCESS_TTL_SECONDS = 300.0
_PROBE_CACHE_MAX_ENTRIES = 512
_probe_cache: dict[tuple[str, int, int, str], tuple[float, AssetProbe]] = {}
_probe_inflight: set[tuple[str, int, int, str]] = set()
_probe_cache_lock = threading.Lock()

# Set by read-only document loads: schedule a probe in a daemon thread and
# return immediately instead of holding the project lock for up to 60 s.
PROBE_BACKGROUND: ContextVar[bool] = ContextVar(
    "probe_background", default=False
)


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
    """Synchronous cached probe (used by write paths and asset replacement)."""
    key = _probe_key(path, ffprobe_bin)
    if key is not None:
        cached = _probe_cache_get(key)
        if cached is not None:
            return cached
    probe = _probe_media_file(path, ffprobe_bin)
    if key is not None:
        _probe_cache_put(
            key,
            probe,
            _PROBE_FAILURE_TTL_SECONDS
            if _is_empty_probe(probe)
            else _PROBE_SUCCESS_TTL_SECONDS,
        )
    return probe


def probe_media_file_async(
    path: Path, ffprobe_bin: str | None = None
) -> AssetProbe | None:
    """Return a cached probe, or schedule one and return None immediately."""
    key = _probe_key(path, ffprobe_bin)
    if key is None:
        return None
    cached = _probe_cache_get(key)
    if cached is not None:
        return cached
    with _probe_cache_lock:
        if key in _probe_inflight:
            return None
        _probe_inflight.add(key)

    def run() -> None:
        try:
            probe = _probe_media_file(path, ffprobe_bin)
            _probe_cache_put(
                key,
                probe,
                _PROBE_FAILURE_TTL_SECONDS
                if _is_empty_probe(probe)
                else _PROBE_SUCCESS_TTL_SECONDS,
            )
        finally:
            with _probe_cache_lock:
                _probe_inflight.discard(key)

    threading.Thread(
        target=run,
        name=f"probe-{path.name}",
        daemon=True,
    ).start()
    return None


def _probe_key(
    path: Path, ffprobe_bin: str | None
) -> tuple[str, int, int, str] | None:
    try:
        stat = path.stat()
    except OSError:
        return None
    return (str(path), stat.st_mtime_ns, stat.st_size, str(ffprobe_bin or ""))


def _is_empty_probe(probe: AssetProbe) -> bool:
    return (
        probe.duration_ms is None
        and probe.fps is None
        and probe.width is None
        and probe.height is None
        and probe.has_audio is None
    )


def _probe_cache_get(key: tuple[str, int, int, str]) -> AssetProbe | None:
    now = time.monotonic()
    with _probe_cache_lock:
        cached = _probe_cache.get(key)
        if cached is None:
            return None
        expires_at, probe = cached
        if now >= expires_at:
            _probe_cache.pop(key, None)
            return None
        return probe.model_copy(deep=True)


def _probe_cache_put(
    key: tuple[str, int, int, str], probe: AssetProbe, ttl_seconds: float
) -> None:
    expires_at = time.monotonic() + ttl_seconds
    with _probe_cache_lock:
        if len(_probe_cache) >= _PROBE_CACHE_MAX_ENTRIES:
            oldest = min(
                _probe_cache.items(), key=lambda item: item[1][0]
            )[0]
            _probe_cache.pop(oldest, None)
        _probe_cache[key] = (expires_at, probe.model_copy(deep=True))


def _probe_media_file(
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