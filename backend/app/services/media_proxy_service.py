"""Background preview proxies for browser-incompatible source videos.

Only preview-facing playback and thumbnails use these files. Analysis and
export keep resolving the original stored source path and never call this
service.

Cache layout (inside the project directory):

    proxies/{content_sha256}-{params_version}.mp4
    proxies/{content_sha256}-{params_version}.failed.json

The parameter version is a hash of the transcoding contract, so changing the
proxy parameters invalidates old files automatically.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import subprocess
import threading
import time
import uuid
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Any

from app.core.config import get_settings
from app.core.exceptions import StorageError

logger = logging.getLogger(__name__)

PROXY_DIR_NAME = "proxies"
PIPELINE_VERSION = 2
ENCODER_ORDER = ("h264_mf", "libopenh264")
_PROXY_PIX_FMTS = {"yuv420p", "yuvj420p"}

# Direct-play whitelist: Chromium on a clean Windows install can decode these
# without any additional codecs.
_DIRECT_VIDEO_CODECS = {"h264"}
_DIRECT_PIX_FMTS = {"yuv420p"}
_DIRECT_PROFILES = {"constrained baseline", "baseline", "main", "high"}
_DIRECT_AUDIO_CODECS = {"aac"}
_DIRECT_CONTAINERS = {"mp4", "mov", "m4v"}
_DIRECT_SUFFIXES = {".mp4", ".mov", ".m4v"}

_STATUS_DIRECT = "direct"
_STATUS_QUEUED = "queued"
_STATUS_GENERATING = "generating"
_STATUS_READY = "ready"
_STATUS_FAILED = "failed"

_CREATION_FLAGS = (
    getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
)

# Encoder capability results are process-wide and keyed by the FFmpeg binary:
# probing costs two tiny encodes only once.
_encoder_cache: dict[str, list[str]] = {}
_encoder_lock = threading.Lock()


class ProxyProbeError(RuntimeError):
    """ffprobe could not describe the source."""


class ProxyEncodeError(RuntimeError):
    """No candidate encoder produced a valid H.264 preview."""


def _setting(config: Any, name: str, default: Any) -> Any:
    value = getattr(config, name, default)
    return default if value is None else value


def _resolve_binary(value: str) -> str:
    raw = str(value or "").strip()
    if not raw:
        return raw
    candidate = Path(raw)
    if candidate.is_file():
        return str(candidate)
    found = shutil.which(raw)
    return found or raw


def _to_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    if result != result or result in (float("inf"), float("-inf")):
        return None
    return result


def _parse_fraction(value: Any) -> Fraction | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text or text in {"0/0", "N/A"}:
        return None
    try:
        if "/" in text:
            numerator, denominator = text.split("/", 1)
            n = int(numerator)
            d = int(denominator)
            if n > 0 and d > 0:
                return Fraction(n, d)
            return None
        number = float(text)
        if number > 0:
            return Fraction(number).limit_denominator(1001)
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    return None


def _extract_rotation(stream: dict[str, Any]) -> float:
    for item in stream.get("side_data_list") or []:
        if not isinstance(item, dict):
            continue
        if "rotation" in item:
            value = _to_float(item.get("rotation"))
            if value is not None:
                return value
    tags = stream.get("tags") or {}
    if isinstance(tags, dict):
        value = _to_float(tags.get("rotate"))
        if value is not None:
            return value
    return 0.0


def _stream_duration(stream: dict[str, Any] | None) -> float | None:
    if not stream:
        return None
    duration = _to_float(stream.get("duration"))
    if duration is not None and duration > 0:
        return duration
    duration_ts = _to_float(stream.get("duration_ts"))
    time_base = _parse_fraction(stream.get("time_base"))
    if duration_ts is not None and duration_ts > 0 and time_base is not None:
        return duration_ts * float(time_base)
    return None


@dataclass
class ProxyDecision:
    required: bool
    reason: str
    video_index: int | None = None
    video_codec: str = ""
    pix_fmt: str = ""
    profile: str | None = None
    width: int = 0
    height: int = 0
    rotation: float = 0.0
    fps: Fraction = field(default_factory=lambda: Fraction(30, 1))
    vfr: bool = False
    duration: float = 0.0
    total_duration: float = 0.0
    start_time: float = 0.0
    has_audio: bool = False
    audio_index: int | None = None
    audio_codec: str | None = None
    audio_sample_rate: int | None = None
    audio_channels: int | None = None
    is_hdr: bool = False
    color_transfer: str | None = None


def _streams_of(probe: dict[str, Any]) -> list[dict[str, Any]]:
    streams = probe.get("streams")
    return [s for s in streams if isinstance(s, dict)] if isinstance(streams, list) else []


def _format_of(probe: dict[str, Any]) -> dict[str, Any]:
    fmt = probe.get("format")
    return fmt if isinstance(fmt, dict) else {}


def _pick_video_stream(streams: list[dict[str, Any]]) -> dict[str, Any] | None:
    for stream in streams:
        if stream.get("codec_type") != "video":
            continue
        disposition = stream.get("disposition") or {}
        if isinstance(disposition, dict) and disposition.get("attached_pic"):
            continue
        return stream
    return None


def classify_probe(probe: dict[str, Any], suffix: str = "") -> ProxyDecision:
    """Classify a probed file; direct-play files never need transcoding."""

    streams = _streams_of(probe)
    fmt = _format_of(probe)
    video = _pick_video_stream(streams)
    if video is None:
        return ProxyDecision(required=False, reason="no video stream")

    video_codec = str(video.get("codec_name") or "").lower()
    pix_fmt = str(video.get("pix_fmt") or "").lower()
    profile_raw = video.get("profile")
    profile = str(profile_raw).lower() if profile_raw is not None else None
    width = int(video.get("width") or 0)
    height = int(video.get("height") or 0)
    rotation = _extract_rotation(video)
    color_transfer = video.get("color_transfer")
    color_transfer_text = str(color_transfer).lower() if color_transfer else None
    is_hdr = color_transfer_text in {"smpte2084", "arib-std-b67"}

    avg_fps = _parse_fraction(video.get("avg_frame_rate"))
    raw_fps = _parse_fraction(video.get("r_frame_rate"))
    vfr = bool(
        avg_fps is not None
        and raw_fps is not None
        and abs(float(avg_fps) - float(raw_fps)) > 0.01
    )
    fps = avg_fps
    if fps is None or float(fps) > 240:
        fps = raw_fps
    if fps is None or float(fps) <= 0 or float(fps) > 240:
        fps = Fraction(30, 1)

    fmt_name = str(fmt.get("format_name") or "").lower()
    format_tokens = {token.strip() for token in fmt_name.split(",") if token.strip()}
    container_ok = bool(format_tokens & _DIRECT_CONTAINERS)
    suffix_norm = (suffix or "").lower()
    suffix_ok = not suffix_norm or suffix_norm in _DIRECT_SUFFIXES

    audio_streams = [
        stream for stream in streams if stream.get("codec_type") == "audio"
    ]
    has_audio = bool(audio_streams)
    audio = audio_streams[0] if audio_streams else None
    audio_codec = (
        str(audio.get("codec_name") or "").lower() if audio is not None else None
    )
    audio_codecs = {
        str(stream.get("codec_name") or "").lower() for stream in audio_streams
    }
    audio_ok = not audio_streams or audio_codecs.issubset(_DIRECT_AUDIO_CODECS)
    audio_sample_rate = (
        int(_to_float(audio.get("sample_rate")) or 0) or None
        if audio is not None
        else None
    )
    audio_channels = (
        int(audio.get("channels") or 0) or None if audio is not None else None
    )

    video_ok = (
        video_codec in _DIRECT_VIDEO_CODECS
        and pix_fmt in _DIRECT_PIX_FMTS
        and (profile is None or profile in _DIRECT_PROFILES)
        and not is_hdr
        and width > 0
        and height > 0
    )
    container_ok = container_ok and suffix_ok
    direct = video_ok and container_ok and audio_ok

    if direct:
        reason = "browser-direct h264 8-bit 4:2:0 + aac"
    else:
        reasons: list[str] = []
        if video_codec not in _DIRECT_VIDEO_CODECS:
            reasons.append(f"video codec {video_codec or 'unknown'}")
        elif pix_fmt not in _DIRECT_PIX_FMTS:
            reasons.append(f"pixel format {pix_fmt or 'unknown'}")
        elif profile is not None and profile not in _DIRECT_PROFILES:
            reasons.append(f"h264 profile {profile}")
        elif is_hdr:
            reasons.append("hdr transfer")
        if not container_ok:
            reasons.append(f"container {fmt_name or 'unknown'}")
        if not audio_ok:
            reasons.append(f"audio codec {audio_codec or 'unknown'}")
        reason = "; ".join(reasons) or "not in direct-play whitelist"

    fmt_start = _to_float(fmt.get("start_time"))
    video_start = _to_float(video.get("start_time"))
    audio_start = _to_float(audio.get("start_time")) if audio is not None else None
    starts = [
        value
        for value in (
            video_start,
            audio_start if audio is not None else None,
        )
        if value is not None
    ]
    if starts:
        reference = min(starts)
    elif fmt_start is not None:
        reference = fmt_start
    else:
        reference = 0.0

    fmt_duration = _to_float(fmt.get("duration"))
    video_duration = _stream_duration(video)
    audio_duration = _stream_duration(audio)
    if audio_duration is None and audio is not None:
        audio_duration = fmt_duration

    ends: list[float] = []
    if video_duration is not None and video_duration > 0:
        ends.append((video_start if video_start is not None else reference) + video_duration)
    if audio_duration is not None and audio_duration > 0:
        ends.append((audio_start if audio_start is not None else reference) + audio_duration)
    if fmt_duration is not None and fmt_duration > 0:
        ends.append((fmt_start if fmt_start is not None else reference) + fmt_duration)
    if ends:
        total_duration = max(ends) - reference
    else:
        total_duration = 0.0
    if total_duration <= 0 and fmt_duration is not None:
        total_duration = fmt_duration
    if total_duration <= 0 and video_duration is not None:
        total_duration = video_duration

    return ProxyDecision(
        required=not direct,
        reason=reason,
        video_index=int(video.get("index")) if video.get("index") is not None else None,
        video_codec=video_codec,
        pix_fmt=pix_fmt,
        profile=str(profile_raw) if profile_raw is not None else None,
        width=width,
        height=height,
        rotation=rotation,
        fps=fps,
        vfr=vfr,
        duration=video_duration or total_duration,
        total_duration=total_duration,
        start_time=reference,
        has_audio=has_audio,
        audio_index=int(audio.get("index")) if audio is not None and audio.get("index") is not None else None,
        audio_codec=audio_codec,
        audio_sample_rate=audio_sample_rate,
        audio_channels=audio_channels,
        is_hdr=is_hdr,
        color_transfer=color_transfer_text,
    )


@dataclass
class _Job:
    project_id: str
    media_id: str
    source_path: Path
    relative_path: str
    file_type: str
    content_sha256: str | None
    signature: tuple[str, int, int, str]
    state: str = _STATUS_QUEUED
    required: bool | None = None
    error: str | None = None
    revision: str | None = None
    progress: float | None = None
    resolved_sha256: str | None = None
    cache_key: str | None = None
    proxy_path: Path | None = None
    process: subprocess.Popen[str] | None = None
    future: Future[None] | None = None
    cancelled: bool = False
    force: bool = False
    decision: ProxyDecision | None = None


class MediaProxyService:
    """Detect, generate, cache and serve preview proxy status for project media."""

    def __init__(self, storage: Any, config: Any | None = None) -> None:
        self.storage = storage
        self.config = config if config is not None else get_settings()
        self.enabled = bool(_setting(self.config, "media_proxy_enabled", True))
        self.max_workers = max(1, int(_setting(self.config, "media_proxy_max_workers", 1)))
        self._lock = threading.RLock()
        self._jobs: dict[tuple[str, str], _Job] = {}
        self._key_locks: dict[str, threading.Lock] = {}
        self._classifications: dict[str, ProxyDecision] = {}
        self._executor: ThreadPoolExecutor | None = None
        self._closed = False

    # --- Config / binaries -------------------------------------------------

    @property
    def ffmpeg_bin(self) -> str:
        return _resolve_binary(
            _setting(self.config, "ffmpeg_bin", "ffmpeg")
        )

    @property
    def ffprobe_bin(self) -> str:
        return _resolve_binary(
            _setting(self.config, "ffprobe_bin", "ffprobe")
        )

    def proxy_params(self) -> dict[str, Any]:
        return {
            "pipeline_version": PIPELINE_VERSION,
            "container": "mp4",
            "video_codec": "h264",
            "pix_fmt": "yuv420p",
            "color_range": "tv",
            "audio_codec": "aac",
            "fps_mode": "cfr",
            "vfr_start_normalized": True,
            "rotation": "preserve_metadata",
            "max_long_edge": int(
                _setting(self.config, "media_proxy_max_long_edge", 1280)
            ),
            "max_bitrate_kbps": int(
                _setting(self.config, "media_proxy_max_bitrate_kbps", 3000)
            ),
            "min_bitrate_kbps": int(
                _setting(self.config, "media_proxy_min_bitrate_kbps", 600)
            ),
            "audio_bitrate_kbps": int(
                _setting(self.config, "media_proxy_audio_bitrate_kbps", 128)
            ),
            "audio_sample_rate_max": 48000,
            "audio_channels": 2,
            "gop_seconds": float(
                _setting(self.config, "media_proxy_gop_seconds", 1.0)
            ),
            "faststart": True,
        }

    def params_version(self) -> str:
        raw = json.dumps(
            self.proxy_params(), sort_keys=True, separators=(",", ":")
        )
        digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:10]
        return f"v{PIPELINE_VERSION}-{digest}"

    # --- Paths -------------------------------------------------------------

    def proxies_dir(self, project_id: str) -> Path:
        return self.storage.project_dir(project_id) / PROXY_DIR_NAME

    def _proxy_filename(self, sha256: str, version: str) -> str:
        return f"{sha256}-{version}.mp4"

    def _failed_filename(self, sha256: str, version: str) -> str:
        return f"{sha256}-{version}.failed.json"

    def _proxy_path(self, project_id: str, sha256: str, version: str) -> Path:
        return self.proxies_dir(project_id) / self._proxy_filename(sha256, version)

    def _failed_path(self, project_id: str, sha256: str, version: str) -> Path:
        return self.proxies_dir(project_id) / self._failed_filename(sha256, version)

    # --- Public status API -------------------------------------------------

    def direct_status(self, media_id: str, content_sha256: str | None = None) -> dict[str, Any]:
        return {
            "media_id": media_id,
            "required": False,
            "status": _STATUS_DIRECT,
            "error": None,
            "revision": f"direct-{content_sha256[:12]}" if content_sha256 else None,
            "progress": 100.0,
        }

    def get_status(
        self,
        project_id: str,
        media_id: str,
        *,
        relative_path: str,
        file_type: str = "video",
        content_sha256: str | None = None,
    ) -> dict[str, Any]:
        return self.schedule(
            project_id,
            media_id,
            relative_path=relative_path,
            file_type=file_type,
            content_sha256=content_sha256,
        )

    def retry(
        self,
        project_id: str,
        media_id: str,
        *,
        relative_path: str,
        file_type: str = "video",
        content_sha256: str | None = None,
    ) -> dict[str, Any]:
        return self.schedule(
            project_id,
            media_id,
            relative_path=relative_path,
            file_type=file_type,
            content_sha256=content_sha256,
            force=True,
        )

    def get_preview_file(
        self,
        project_id: str,
        media_id: str,
        *,
        relative_path: str,
        file_type: str = "video",
        content_sha256: str | None = None,
    ) -> tuple[Path | None, dict[str, Any]]:
        """Resolve the file the preview endpoint should stream.

        Returns (path, status). path is the original file for direct playback
        or non-video media, and the proxy file when ready; otherwise None
        while queued/generating/failed.
        """

        if file_type != "video" or not self.enabled:
            path = self.storage.resolve_project_relative_path(project_id, relative_path)
            return path, self.direct_status(media_id, content_sha256)
        try:
            original = self.storage.resolve_project_relative_path(
                project_id, relative_path
            )
        except StorageError:
            original = None
        status = self.schedule(
            project_id,
            media_id,
            relative_path=relative_path,
            file_type=file_type,
            content_sha256=content_sha256,
        )
        if status["status"] == _STATUS_DIRECT:
            if original is None or not original.is_file():
                raise StorageError("素材文件不存在")
            return original, status
        if status["status"] == _STATUS_READY:
            with self._lock:
                job = self._jobs.get((project_id, media_id))
                proxy_path = job.proxy_path if job is not None else None
            if proxy_path is not None and proxy_path.is_file():
                return proxy_path, status
            return None, self.retry(
                project_id,
                media_id,
                relative_path=relative_path,
                file_type=file_type,
                content_sha256=content_sha256,
            )
        return None, status

    def schedule(
        self,
        project_id: str,
        media_id: str,
        *,
        relative_path: str,
        file_type: str = "video",
        content_sha256: str | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        if file_type != "video":
            return self.direct_status(media_id, content_sha256)
        try:
            source_path = self.storage.resolve_project_relative_path(
                project_id, relative_path
            )
        except StorageError as exc:
            return self._failed_status(media_id, f"素材文件不存在: {exc}")
        if not source_path.is_file():
            return self._failed_status(media_id, "素材文件不存在或无法访问")
        if not self.enabled:
            return self.direct_status(media_id, content_sha256)

        stat = source_path.stat()
        sha_hint = content_sha256 if self._valid_sha(content_sha256) else ""
        signature = (str(source_path), stat.st_size, stat.st_mtime_ns, sha_hint)
        key = (project_id, media_id)
        version = self.params_version()

        with self._lock:
            existing = self._jobs.get(key)
            if existing is not None and existing.signature == signature and not force:
                if existing.state == _STATUS_READY:
                    if existing.proxy_path is not None and existing.proxy_path.is_file():
                        return self._status_from_job(existing)
                elif existing.state == _STATUS_DIRECT:
                    return self._status_from_job(existing)
                elif existing.state == _STATUS_FAILED:
                    return self._status_from_job(existing)
                elif existing.state in {_STATUS_QUEUED, _STATUS_GENERATING}:
                    return self._status_from_job(existing)
            if existing is not None and (
                existing.signature != signature or force
            ):
                self._cancel_job_locked(existing)
                self._jobs.pop(key, None)
                existing = None

            sha = sha_hint
            if sha:
                proxy_path = self._proxy_path(project_id, sha, version)
                if proxy_path.is_file() and proxy_path.stat().st_size > 0 and not force:
                    cached_decision = self._classifications.get(sha)
                    job = _Job(
                        project_id=project_id,
                        media_id=media_id,
                        source_path=source_path,
                        relative_path=relative_path,
                        file_type=file_type,
                        content_sha256=content_sha256,
                        signature=signature,
                        state=_STATUS_READY,
                        required=True,
                        revision=self._revision(sha, version),
                        progress=100.0,
                        resolved_sha256=sha,
                        cache_key=f"{sha}-{version}",
                        proxy_path=proxy_path,
                        decision=cached_decision,
                    )
                    self._jobs[key] = job
                    return self._status_from_job(job)
                if not force:
                    failed_path = self._failed_path(project_id, sha, version)
                    if failed_path.is_file():
                        error = self._read_failure(failed_path)
                        job = _Job(
                            project_id=project_id,
                            media_id=media_id,
                            source_path=source_path,
                            relative_path=relative_path,
                            file_type=file_type,
                            content_sha256=content_sha256,
                            signature=signature,
                            state=_STATUS_FAILED,
                            required=True,
                            error=error,
                            resolved_sha256=sha,
                            cache_key=f"{sha}-{version}",
                        )
                        self._jobs[key] = job
                        return self._status_from_job(job)
                decision = self._classifications.get(sha)
                if decision is not None and not decision.required:
                    job = _Job(
                        project_id=project_id,
                        media_id=media_id,
                        source_path=source_path,
                        relative_path=relative_path,
                        file_type=file_type,
                        content_sha256=content_sha256,
                        signature=signature,
                        state=_STATUS_DIRECT,
                        required=False,
                        revision=self._direct_revision(sha),
                        progress=100.0,
                        resolved_sha256=sha,
                        decision=decision,
                    )
                    self._jobs[key] = job
                    return self._status_from_job(job)

            job = _Job(
                project_id=project_id,
                media_id=media_id,
                source_path=source_path,
                relative_path=relative_path,
                file_type=file_type,
                content_sha256=content_sha256,
                signature=signature,
                state=_STATUS_QUEUED,
                force=force,
            )
            self._jobs[key] = job
            self._ensure_executor()
            try:
                job.future = self._executor.submit(self._run_job, job)
            except RuntimeError:
                self._jobs.pop(key, None)
                return self._failed_status(media_id, "预览代理服务已关闭")
            return self._status_from_job(job)

    # --- Worker ------------------------------------------------------------

    def _ensure_executor(self) -> None:
        if self._executor is None:
            self._executor = ThreadPoolExecutor(
                max_workers=self.max_workers,
                thread_name_prefix="media-proxy",
            )

    def _run_job(self, job: _Job) -> None:
        key_lock: threading.Lock | None = None
        temp_path: Path | None = None
        log_path: Path | None = None
        try:
            with self._lock:
                if job.cancelled:
                    return
                job.state = _STATUS_GENERATING
                job.progress = 0.0
            if not job.source_path.is_file():
                self._mark_failed(job, "素材文件不存在或无法访问")
                return

            sha = job.content_sha256 if self._valid_sha(job.content_sha256) else None
            if sha is None:
                sha = self._file_sha256(job.source_path, job)
            if sha is None:
                return
            version = self.params_version()
            cache_key = f"{sha}-{version}"
            with self._lock:
                if job.cancelled:
                    return
                job.resolved_sha256 = sha
                job.cache_key = cache_key

            key_lock = self._key_lock(cache_key)
            while not key_lock.acquire(timeout=0.2):
                if job.cancelled or self._is_cancelled(job):
                    return
            with self._lock:
                if job.cancelled:
                    return
            proxy_path = self._proxy_path(job.project_id, sha, version)
            if proxy_path.is_file() and proxy_path.stat().st_size > 0 and not job.force:
                with self._lock:
                    if not job.cancelled:
                        job.state = _STATUS_READY
                        job.required = True
                        job.revision = self._revision(sha, version)
                        job.proxy_path = proxy_path
                        job.progress = 100.0
                        job.error = None
                return
            failed_path = self._failed_path(job.project_id, sha, version)
            if failed_path.is_file() and not job.force:
                error = self._read_failure(failed_path)
                self._mark_failed(job, error, write_sidecar=False)
                return

            decision = self._classifications.get(sha)
            if decision is None:
                probe = self._probe(self.ffprobe_bin, job.source_path)
                decision = classify_probe(probe, job.source_path.suffix.lower())
                with self._lock:
                    self._classifications[sha] = decision

            with self._lock:
                if job.cancelled:
                    return
                job.decision = decision
                job.required = decision.required

            if not decision.required:
                with self._lock:
                    if not job.cancelled:
                        job.state = _STATUS_DIRECT
                        job.required = False
                        job.revision = self._direct_revision(sha)
                        job.progress = 100.0
                        job.error = None
                return

            if decision.width <= 0 or decision.height <= 0 or decision.total_duration <= 0:
                raise ProxyProbeError("无法读取视频尺寸或时长")

            directory = self.proxies_dir(job.project_id)
            directory.mkdir(parents=True, exist_ok=True)
            candidates = self._resolve_encoders()
            if not candidates:
                raise ProxyEncodeError("没有可用的 H.264 编码器（h264_mf / libopenh264 均不可用）")

            last_error = ""
            for encoder in candidates:
                if job.cancelled or self._is_cancelled(job):
                    return
                token = uuid.uuid4().hex
                temp_path = directory / f".{sha}-{version}.{token}.tmp.mp4"
                log_path = directory / f".{sha}-{version}.{token}.tmp.log"
                try:
                    with self._lock:
                        if job.cancelled:
                            return
                        job.state = _STATUS_GENERATING
                        job.error = None
                        job.progress = 0.0
                    self._encode(job, decision, encoder, temp_path, log_path)
                    with self._lock:
                        if job.cancelled:
                            return
                    self._validate_output(temp_path, decision)
                    with self._lock:
                        if job.cancelled:
                            return
                        os.replace(temp_path, proxy_path)
                        temp_path = None
                        self._cleanup_other_versions(
                            job.project_id,
                            sha,
                            keep_names={
                                proxy_path.name,
                                self._proxy_filename(sha, version),
                            },
                        )
                        self._remove_file_quiet(failed_path)
                        job.state = _STATUS_READY
                        job.required = True
                        job.revision = self._revision(sha, version)
                        job.proxy_path = proxy_path
                        job.progress = 100.0
                        job.error = None
                    return
                except ProxyEncodeError as exc:
                    last_error = str(exc)
                except Exception as exc:  # noqa: BLE001 - fallback to next encoder
                    last_error = f"{type(exc).__name__}: {exc}"
                    logger.warning(
                        "Proxy encode failed with %s for %s/%s: %s",
                        encoder,
                        job.project_id,
                        job.media_id,
                        last_error,
                    )
                finally:
                    if temp_path is not None:
                        self._remove_file_quiet(temp_path)
                    if log_path is not None:
                        self._remove_file_quiet(log_path)
                    temp_path = None
                    with self._lock:
                        job.process = None
                    if job.cancelled or self._is_cancelled(job):
                        return
            raise ProxyEncodeError(last_error or "预览代理生成失败")
        except ProxyProbeError as exc:
            self._mark_failed(job, f"无法解析素材编码信息：{exc}", sha=job.resolved_sha256)
        except ProxyEncodeError as exc:
            self._mark_failed(job, str(exc), sha=job.resolved_sha256)
        except Exception as exc:  # noqa: BLE001 - background worker must not die silently
            logger.exception("Preview proxy job crashed for %s/%s", job.project_id, job.media_id)
            self._mark_failed(job, f"预览代理生成失败：{exc}", sha=job.resolved_sha256)
        finally:
            if temp_path is not None:
                self._remove_file_quiet(temp_path)
            if log_path is not None:
                self._remove_file_quiet(log_path)
            if key_lock is not None:
                key_lock.release()

    def _is_cancelled(self, job: _Job) -> bool:
        with self._lock:
            return job.cancelled

    def _key_lock(self, cache_key: str) -> threading.Lock:
        with self._lock:
            lock = self._key_locks.get(cache_key)
            if lock is None:
                lock = threading.Lock()
                self._key_locks[cache_key] = lock
            return lock

    def _file_sha256(self, path: Path, job: _Job) -> str | None:
        digest = hashlib.sha256()
        try:
            with path.open("rb") as handle:
                while chunk := handle.read(1024 * 1024):
                    if self._is_cancelled(job):
                        return None
                    digest.update(chunk)
        except OSError as exc:
            raise ProxyProbeError(f"读取素材失败：{exc}") from exc
        return digest.hexdigest()

    def _probe(self, binary: str, path: Path, timeout: float = 30.0) -> dict[str, Any]:
        try:
            completed = subprocess.run(
                [
                    binary,
                    "-v",
                    "error",
                    "-print_format",
                    "json",
                    "-show_format",
                    "-show_streams",
                    str(path),
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                creationflags=_CREATION_FLAGS,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ProxyProbeError(f"ffprobe 执行失败：{exc}") from exc
        if completed.returncode != 0:
            detail = (completed.stderr or "").strip().splitlines()
            message = detail[-1] if detail else f"exit {completed.returncode}"
            raise ProxyProbeError(message[:300])
        try:
            data = json.loads(completed.stdout or "{}")
        except json.JSONDecodeError as exc:
            raise ProxyProbeError("ffprobe 输出无法解析") from exc
        if not isinstance(data, dict):
            raise ProxyProbeError("ffprobe 输出为空")
        return data

    # --- Encoder selection -------------------------------------------------

    def _resolve_encoders(self) -> list[str]:
        binary = self.ffmpeg_bin
        with _encoder_lock:
            cached = _encoder_cache.get(binary)
            if cached is not None:
                return list(cached)
            working: list[str] = []
            for encoder in ENCODER_ORDER:
                if self._probe_encoder(binary, encoder):
                    working.append(encoder)
            _encoder_cache[binary] = working
            if working:
                logger.info("Preview proxy encoders available: %s", ", ".join(working))
            else:
                logger.error("No preview proxy H.264 encoder available in %s", binary)
            return list(working)

    def _probe_encoder(self, binary: str, encoder: str) -> bool:
        try:
            completed = subprocess.run(
                [
                    binary,
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=c=black:s=64x64:r=25:d=0.2",
                    "-frames:v",
                    "1",
                    "-pix_fmt",
                    "yuv420p",
                    "-c:v",
                    encoder,
                    "-f",
                    "null",
                    "-",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=20,
                creationflags=_CREATION_FLAGS,
            )
        except (OSError, subprocess.TimeoutExpired):
            return False
        return completed.returncode == 0

    # --- Transcode ---------------------------------------------------------

    def _target_video_params(self, decision: ProxyDecision) -> tuple[int, int, int, int]:
        params = self.proxy_params()
        max_edge = max(160, int(params["max_long_edge"]))
        scale = min(1.0, max_edge / max(decision.width, decision.height))
        out_w = max(2, int(round(decision.width * scale)))
        out_h = max(2, int(round(decision.height * scale)))
        out_w -= out_w % 2
        out_h -= out_h % 2
        out_w = max(2, out_w)
        out_h = max(2, out_h)
        fps_value = float(decision.fps) or 30.0
        target_kbps = out_w * out_h * fps_value * 0.10 / 1000.0
        min_kbps = int(params["min_bitrate_kbps"])
        max_kbps = int(params["max_bitrate_kbps"])
        bitrate_kbps = max(min_kbps, min(max_kbps, int(round(target_kbps))))
        gop = max(1, int(round(fps_value * float(params["gop_seconds"]))))
        return out_w, out_h, bitrate_kbps, gop

    def _encode(
        self,
        job: _Job,
        decision: ProxyDecision,
        encoder: str,
        output_path: Path,
        log_path: Path,
    ) -> None:
        params = self.proxy_params()
        out_w, out_h, bitrate_kbps, gop = self._target_video_params(decision)
        reference = decision.start_time
        if abs(reference) > 1e-6:
            if reference >= 0:
                subtract = f"-{reference:.6f}/TB"
            else:
                subtract = f"+{abs(reference):.6f}/TB"
            video_pts = f"setpts=PTS{subtract}"
            audio_pts = f"asetpts=PTS{subtract}"
        else:
            video_pts = "setpts=PTS-STARTPTS"
            audio_pts = "asetpts=PTS-STARTPTS"
        vf = (
            f"{video_pts},scale={out_w}:{out_h}:flags=lanczos"
            ":in_range=auto:out_range=tv,format=yuv420p"
        )
        fps_text = f"{decision.fps.numerator}/{decision.fps.denominator}"
        cap_duration = max(decision.total_duration, decision.duration) + 0.1

        cmd: list[str] = [
            self.ffmpeg_bin,
            "-y",
            "-nostdin",
            "-hide_banner",
            "-loglevel",
            "error",
            "-noautorotate",
            "-copyts",
            "-i",
            str(job.source_path),
            "-map",
            f"0:{decision.video_index}" if decision.video_index is not None else "0:v:0",
        ]
        if decision.has_audio and decision.audio_index is not None:
            cmd.extend(["-map", f"0:{decision.audio_index}"])
        cmd.extend(["-sn", "-dn", "-vf", vf, "-fps_mode", "cfr", "-r", fps_text])
        cmd.extend(["-t", f"{cap_duration:.6f}"])
        cmd.extend(
            [
                "-c:v",
                encoder,
                "-pix_fmt",
                "yuv420p",
                "-b:v",
                f"{bitrate_kbps}k",
                "-maxrate",
                f"{bitrate_kbps}k",
                "-bufsize",
                f"{bitrate_kbps * 2}k",
                "-g",
                str(gop),
            ]
        )
        if decision.has_audio:
            audio_rate = 48000
            if decision.audio_sample_rate and 8000 <= decision.audio_sample_rate <= 48000:
                audio_rate = decision.audio_sample_rate
            cmd.extend(
                [
                    "-af",
                    audio_pts,
                    "-c:a",
                    "aac",
                    "-b:a",
                    f"{int(params['audio_bitrate_kbps'])}k",
                    "-ac",
                    "2",
                    "-ar",
                    str(audio_rate),
                ]
            )
        else:
            cmd.append("-an")
        cmd.extend(
            [
                "-movflags",
                "+faststart",
                "-progress",
                "pipe:1",
                "-nostats",
                str(output_path),
            ]
        )

        timeout_seconds = max(300.0, decision.total_duration * 12.0 + 60.0)
        started = time.monotonic()
        timed_out = False
        with log_path.open("wb") as log_file:
            try:
                process = subprocess.Popen(
                    cmd,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=log_file,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    creationflags=_CREATION_FLAGS,
                )
            except OSError as exc:
                raise ProxyEncodeError(f"无法启动 FFmpeg：{exc}") from exc
            with self._lock:
                job.process = process
            try:
                assert process.stdout is not None
                for line in process.stdout:
                    if job.cancelled or self._is_cancelled(job):
                        self._terminate_process(process)
                        raise ProxyEncodeError("预览代理任务已取消")
                    if time.monotonic() - started > timeout_seconds:
                        timed_out = True
                        self._terminate_process(process)
                        break
                    text = line.strip()
                    if not text or "=" not in text:
                        continue
                    name, _, value = text.partition("=")
                    if name in {"out_time_us", "out_time_ms"}:
                        micros = _to_float(value)
                        if micros is not None and decision.total_duration > 0:
                            seconds = micros / 1_000_000.0
                            percent = max(0.0, min(99.0, seconds / decision.total_duration * 100.0))
                            with self._lock:
                                if not job.cancelled:
                                    job.progress = round(percent, 1)
                returncode = process.wait()
            finally:
                with self._lock:
                    job.process = None
        if timed_out:
            raise ProxyEncodeError("预览代理生成超时")
        if returncode != 0:
            detail = ""
            try:
                raw = log_path.read_text(encoding="utf-8", errors="replace").strip()
                lines = [line.strip() for line in raw.splitlines() if line.strip()]
                detail = lines[-1] if lines else ""
            except OSError:
                detail = ""
            message = f"FFmpeg({encoder}) 转码失败"
            if detail:
                message += f"：{detail[:240]}"
            raise ProxyEncodeError(message)

    @staticmethod
    def _terminate_process(process: subprocess.Popen[Any]) -> None:
        try:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=3)
        except OSError:
            pass

    def _validate_output(self, path: Path, decision: ProxyDecision) -> None:
        if not path.is_file() or path.stat().st_size == 0:
            raise ProxyEncodeError("FFmpeg 未生成有效的代理文件")
        probe = self._probe(self.ffprobe_bin, path)
        streams = _streams_of(probe)
        video = _pick_video_stream(streams)
        if video is None:
            raise ProxyEncodeError("代理文件缺少视频流")
        codec = str(video.get("codec_name") or "").lower()
        pix_fmt = str(video.get("pix_fmt") or "").lower()
        if codec != "h264" or pix_fmt not in _PROXY_PIX_FMTS:
            raise ProxyEncodeError(f"代理编码不符合要求：{codec}/{pix_fmt}")
        audio_streams = [s for s in streams if s.get("codec_type") == "audio"]
        if decision.has_audio and not audio_streams:
            raise ProxyEncodeError("代理文件缺少音轨")
        if not decision.has_audio and audio_streams:
            raise ProxyEncodeError("代理文件出现了多余音轨")
        fmt = _format_of(probe)
        duration = _to_float(fmt.get("duration"))
        fps_value = float(decision.fps) or 30.0
        tolerance = max(0.35, 2.0 / fps_value)
        expected = max(decision.total_duration, decision.duration)
        if duration is None or duration <= 0:
            raise ProxyEncodeError("代理文件无法读取时长")
        if abs(duration - expected) > tolerance:
            raise ProxyEncodeError(
                f"代理时长偏差过大：{duration:.3f}s vs {expected:.3f}s"
            )
        src_rotation = decision.rotation % 360.0
        out_rotation = _extract_rotation(video) % 360.0
        diff = abs(src_rotation - out_rotation)
        diff = min(diff, 360.0 - diff)
        if diff > 1.5:
            raise ProxyEncodeError("代理文件未保留旋转信息")

    # --- Failure / status helpers -----------------------------------------

    def _failed_status(self, media_id: str, error: str) -> dict[str, Any]:
        return {
            "media_id": media_id,
            "required": True,
            "status": _STATUS_FAILED,
            "error": error,
            "revision": None,
            "progress": None,
        }

    def _status_from_job(self, job: _Job) -> dict[str, Any]:
        required = job.required
        if required is None:
            required = job.state in {_STATUS_QUEUED, _STATUS_GENERATING, _STATUS_FAILED}
        return {
            "media_id": job.media_id,
            "required": bool(required),
            "status": job.state,
            "error": job.error,
            "revision": job.revision,
            "progress": job.progress,
        }

    def _mark_failed(self, job: _Job, error: str, *, sha: str | None = None, write_sidecar: bool = True) -> None:
        message = str(error or "预览代理生成失败")[:500]
        with self._lock:
            if job.cancelled:
                return
            job.state = _STATUS_FAILED
            job.error = message
            job.revision = None
            job.progress = None
        if write_sidecar:
            resolved = sha or job.resolved_sha256
            if resolved and self._valid_sha(resolved):
                try:
                    directory = self.proxies_dir(job.project_id)
                    directory.mkdir(parents=True, exist_ok=True)
                    path = self._failed_path(job.project_id, resolved, self.params_version())
                    tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
                    tmp.write_text(
                        json.dumps(
                            {
                                "error": message,
                                "content_sha256": resolved,
                                "params_version": self.params_version(),
                                "failed_at": time.time(),
                            },
                            ensure_ascii=False,
                        ),
                        encoding="utf-8",
                    )
                    os.replace(tmp, path)
                except OSError:
                    logger.warning("Failed to persist preview proxy failure marker", exc_info=True)

    def _read_failure(self, path: Path) -> str:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(payload, dict):
                error = payload.get("error")
                if isinstance(error, str) and error.strip():
                    return error.strip()
        except (OSError, json.JSONDecodeError):
            pass
        return "预览代理生成失败，请重试"

    def _revision(self, sha256: str, version: str) -> str:
        return f"{sha256[:12]}-{version}"

    def _direct_revision(self, sha256: str) -> str:
        return f"direct-{sha256[:12]}"

    @staticmethod
    def _valid_sha(value: str | None) -> bool:
        if not isinstance(value, str):
            return False
        text = value.strip().lower()
        return len(text) == 64 and all(ch in "0123456789abcdef" for ch in text)

    def _cleanup_other_versions(self, project_id: str, sha256: str, keep_names: set[str]) -> None:
        directory = self.proxies_dir(project_id)
        if not directory.is_dir():
            return
        for item in directory.iterdir():
            if not item.is_file():
                continue
            if item.name in keep_names:
                continue
            if item.name.startswith(sha256 + "-"):
                self._remove_file_quiet(item)
            elif item.name.startswith(f".{sha256}-"):
                self._remove_file_quiet(item)

    @staticmethod
    def _remove_file_quiet(path: Path) -> None:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass

    # --- Lifecycle hooks ---------------------------------------------------

    def _cancel_job_locked(self, job: _Job) -> None:
        job.cancelled = True
        process = job.process
        if process is not None:
            self._terminate_process(process)

    def cancel_project(self, project_id: str) -> None:
        with self._lock:
            jobs = [
                job
                for (pid, _mid), job in self._jobs.items()
                if pid == project_id
            ]
            for job in jobs:
                self._cancel_job_locked(job)
            for key in [
                key for key in self._jobs if key[0] == project_id
            ]:
                self._jobs.pop(key, None)

    def replace_media(
        self,
        project_id: str,
        media_id: str,
        *,
        old_content_sha256: str | None,
        keep_old_hashes: set[str] | None = None,
        relative_path: str,
        file_type: str = "video",
        content_sha256: str | None = None,
    ) -> dict[str, Any]:
        same_content = bool(
            self._valid_sha(old_content_sha256)
            and self._valid_sha(content_sha256)
            and old_content_sha256 == content_sha256
        )
        if same_content:
            with self._lock:
                job = self._jobs.pop((project_id, media_id), None)
                if job is not None:
                    self._cancel_job_locked(job)
            return self.schedule(
                project_id,
                media_id,
                relative_path=relative_path,
                file_type=file_type,
                content_sha256=content_sha256,
            )
        self.remove_media(
            project_id,
            media_id,
            content_sha256=old_content_sha256,
            keep_hashes=keep_old_hashes or set(),
        )
        return self.schedule(
            project_id,
            media_id,
            relative_path=relative_path,
            file_type=file_type,
            content_sha256=content_sha256,
            force=True,
        )

    def remove_media(
        self,
        project_id: str,
        media_id: str,
        *,
        content_sha256: str | None = None,
        keep_hashes: set[str] | None = None,
    ) -> None:
        keep = {value for value in (keep_hashes or set()) if self._valid_sha(value)}
        hash_to_remove = content_sha256 if self._valid_sha(content_sha256) else None
        with self._lock:
            job = self._jobs.pop((project_id, media_id), None)
            if job is not None:
                if hash_to_remove is None and job.resolved_sha256:
                    hash_to_remove = job.resolved_sha256
                elif hash_to_remove is None and job.content_sha256 and self._valid_sha(job.content_sha256):
                    hash_to_remove = job.content_sha256
                self._cancel_job_locked(job)
                future = job.future
            else:
                future = None
        if future is not None and not future.done():
            try:
                future.result(timeout=4.0)
            except Exception:  # noqa: BLE001 - cancellation path
                pass
        if hash_to_remove and hash_to_remove not in keep:
            directory = self.proxies_dir(project_id)
            if directory.is_dir():
                for item in directory.iterdir():
                    if item.is_file() and (
                        item.name.startswith(f"{hash_to_remove}-")
                        or item.name.startswith(f".{hash_to_remove}-")
                    ):
                        self._remove_file_quiet(item)
        with self._lock:
            for cache_key in list(self._key_locks):
                if hash_to_remove and cache_key.startswith(hash_to_remove + "-"):
                    self._key_locks.pop(cache_key, None)

    def shutdown(self) -> None:
        with self._lock:
            self._closed = True
            jobs = list(self._jobs.values())
            for job in jobs:
                self._cancel_job_locked(job)
            self._jobs.clear()
            executor = self._executor
            self._executor = None
        if executor is not None:
            executor.shutdown(wait=False, cancel_futures=True)
