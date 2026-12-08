"""Cached audio peak extraction for timeline waveforms."""

from __future__ import annotations

import json
import logging
import subprocess
import uuid
from pathlib import Path
from typing import Any

import numpy as np

from app.core.config import get_settings
from app.core.exceptions import MediaNotFoundError, StorageError
from app.editing.media_probe import probe_media_file
from app.models.media_file import MediaFile
from app.models.project import Project
from app.storage.local import LocalStorageService

logger = logging.getLogger(__name__)

WAVEFORM_MIN_POINTS = 64
WAVEFORM_MAX_POINTS = 4000
WAVEFORM_SAMPLE_RATE = 4000


class WaveformService:
    def __init__(
        self,
        storage: LocalStorageService,
        config: Any | None = None,
    ) -> None:
        self.storage = storage
        self.config = config if config is not None else get_settings()

    @property
    def ffmpeg_bin(self) -> str:
        return str(getattr(self.config, "ffmpeg_bin", "ffmpeg") or "ffmpeg")

    @property
    def ffprobe_bin(self) -> str | None:
        return getattr(self.config, "ffprobe_bin", None)

    def get(
        self,
        db,
        project: Project,
        media_id: str,
        points: int = 2000,
    ) -> dict[str, Any]:
        points = max(
            WAVEFORM_MIN_POINTS, min(WAVEFORM_MAX_POINTS, int(points))
        )
        media = db.get(MediaFile, media_id)
        if media is None or media.project_id != project.id:
            raise MediaNotFoundError(media_id)
        try:
            path = self.storage.get_media_path(project.id, media.file_path)
        except StorageError as exc:
            raise MediaNotFoundError(media_id) from exc
        stat = path.stat()

        cache_path = (
            self.storage.project_dir(project.id)
            / "assets"
            / "waveforms"
            / f"{media_id}-{points}.json"
        )
        cached = self._read_cache(cache_path, stat)
        if cached is not None:
            cached["cached"] = True
            return cached

        peaks, duration_ms, warnings = self._generate(path, points)
        payload = {
            "media_id": media_id,
            "points": points,
            "duration_ms": duration_ms,
            "peaks": peaks,
            "warnings": warnings,
            "cached": False,
            "source_mtime_ns": stat.st_mtime_ns,
            "source_size": stat.st_size,
        }
        self._write_cache(cache_path, payload)
        payload.pop("source_mtime_ns", None)
        payload.pop("source_size", None)
        return payload

    # --- Internals -------------------------------------------------------

    def _generate(
        self, path: Path, points: int
    ) -> tuple[list[float], int | None, list[str]]:
        warnings: list[str] = []
        try:
            completed = subprocess.run(
                [
                    self.ffmpeg_bin,
                    "-v",
                    "error",
                    "-i",
                    str(path),
                    "-vn",
                    "-ac",
                    "1",
                    "-ar",
                    str(WAVEFORM_SAMPLE_RATE),
                    "-f",
                    "f32le",
                    "-",
                ],
                capture_output=True,
                timeout=300,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            completed = None
        samples = np.zeros((0,), dtype=np.float32)
        if completed is not None and completed.returncode == 0 and completed.stdout:
            samples = np.frombuffer(completed.stdout, dtype="<f4")
        if samples.size == 0:
            warnings.append("素材没有可解码的音频")
            return [0.0] * points, None, warnings

        boundaries = np.linspace(0, samples.size, points + 1).astype(int)
        peaks: list[float] = []
        for index in range(points):
            start = int(boundaries[index])
            end = int(boundaries[index + 1])
            if end <= start:
                peaks.append(0.0)
                continue
            peaks.append(float(np.max(np.abs(samples[start:end]))))
        maximum = max(peaks, default=0.0)
        if maximum > 0:
            peaks = [round(min(1.0, value / maximum), 4) for value in peaks]
        else:
            peaks = [0.0] * points

        duration_ms = int(
            round(samples.size / WAVEFORM_SAMPLE_RATE * 1000)
        )
        probe = probe_media_file(path, self.ffprobe_bin)
        if probe.duration_ms is not None:
            duration_ms = probe.duration_ms
        return peaks, duration_ms, warnings

    @staticmethod
    def _read_cache(path: Path, stat) -> dict[str, Any] | None:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if (
            payload.get("source_mtime_ns") != stat.st_mtime_ns
            or payload.get("source_size") != stat.st_size
        ):
            return None
        if not isinstance(payload.get("peaks"), list):
            return None
        return payload

    @staticmethod
    def _write_cache(path: Path, payload: dict[str, Any]) -> None:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            part = path.with_name(f".{uuid.uuid4().hex}.part")
            part.write_text(
                json.dumps(payload, ensure_ascii=False), encoding="utf-8"
            )
            part.replace(path)
        except OSError:
            logger.warning("Failed to cache waveform at %s", path, exc_info=True)