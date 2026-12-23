"""Recording persistence and editing-asset rename helpers.

Browser recordings arrive as 48 kHz 16-bit PCM WAV blobs (the workbench
encodes them with Web Audio before upload). We validate the WAV header with
the standard library, persist the bytes through ``LocalStorageService`` as a
normal project audio asset, and let the editing bootstrap expose it as an
audio asset just like an uploaded or TTS-generated file.

The module also hosts the small editing-asset rename mutation used by the
workbench (``PATCH /editing/assets/{asset_id}``): it reuses EditingService's
project lock, revision CAS, validation, change feed, undo and atomic write.
"""

from __future__ import annotations

import io
import logging
import re
import wave
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from app.core.exceptions import (
    EditingNotFoundError,
    EditingValidationError,
    UnsupportedMediaTypeError,
)
from app.editing.schema import EditingAsset, EditingDocument
from app.editing.time import utc_now_iso
from app.models.media_file import MediaFile
from app.models.project import Project
from app.storage.local import LocalStorageService
from app.services.vector_cache import invalidate_project

if TYPE_CHECKING:
    from fastapi import UploadFile
    from sqlalchemy.orm import Session

    from app.editing.service import EditingService

logger = logging.getLogger(__name__)

WAV_SAMPLE_RATE = 48000
WAV_SAMPLE_WIDTH = 2
WAV_CHANNELS = (1, 2)
DEFAULT_MAX_RECORDING_DURATION_MS = 600_000
DEFAULT_MAX_RECORDING_BYTES = 100 * 1024 * 1024
_WAV_FORMAT_MESSAGE = "录音必须为 48000Hz 16-bit PCM WAV"
_UNSAFE_FILENAME_CHARS = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
_READ_CHUNK_SIZE = 1024 * 1024


class RecordingServiceError(Exception):
    """Base error for recording uploads; routes map it to HTTP responses."""

    http_status = 422


class RecordingTooLargeError(RecordingServiceError):
    """Uploaded recording exceeds the configured byte limit (HTTP 413)."""

    http_status = 413


class RecordingFormatError(RecordingServiceError):
    """Uploaded bytes are not a 48 kHz 16-bit PCM WAV (HTTP 415)."""

    http_status = 415


class RecordingValidationError(RecordingServiceError):
    """WAV is well formed but empty or longer than allowed (HTTP 422)."""

    http_status = 422


@dataclass(frozen=True, slots=True)
class WavInfo:
    duration_ms: int
    sample_rate: int
    channels: int
    frames: int


@dataclass(frozen=True, slots=True)
class RecordingResult:
    media_id: str
    file_name: str
    name: str
    duration_ms: int
    size_bytes: int
    sample_rate: int
    channels: int


@dataclass(frozen=True, slots=True)
class RenamedAssetResult:
    asset: EditingAsset
    document: EditingDocument


def _format_limit(max_bytes: int) -> str:
    if max_bytes >= 1024 * 1024:
        return f"{max_bytes / (1024 * 1024):g} MB"
    return f"{max_bytes} 字节"


def _format_duration(max_duration_ms: int) -> str:
    if max_duration_ms % 1000 == 0:
        return f"{max_duration_ms // 1000} 秒"
    return f"{max_duration_ms} 毫秒"


def inspect_recording_wav(data: bytes, *, max_duration_ms: int) -> WavInfo:
    """Validate the recording is 48 kHz 16-bit PCM WAV and return its timing."""

    if not data:
        raise RecordingFormatError(f"录音文件为空；{_WAV_FORMAT_MESSAGE}")
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise RecordingFormatError(
            f"{_WAV_FORMAT_MESSAGE}（文件头不是 RIFF/WAVE）"
        )
    try:
        with wave.open(io.BytesIO(data), "rb") as handle:
            comptype = handle.getcomptype()
            sample_width = handle.getsampwidth()
            sample_rate = handle.getframerate()
            channels = handle.getnchannels()
            frames = handle.getnframes()
    except (wave.Error, EOFError, OSError) as exc:
        raise RecordingFormatError(
            f"{_WAV_FORMAT_MESSAGE}（WAV 无法解析）"
        ) from exc

    if comptype != "NONE":
        raise RecordingFormatError(
            f"{_WAV_FORMAT_MESSAGE}（不支持压缩编码）"
        )
    if sample_width != WAV_SAMPLE_WIDTH:
        raise RecordingFormatError(
            f"{_WAV_FORMAT_MESSAGE}（位深必须为 16-bit）"
        )
    if sample_rate != WAV_SAMPLE_RATE:
        raise RecordingFormatError(
            f"{_WAV_FORMAT_MESSAGE}（采样率必须为 48000Hz）"
        )
    if channels not in WAV_CHANNELS:
        raise RecordingFormatError(
            f"{_WAV_FORMAT_MESSAGE}（声道数必须为 1 或 2）"
        )
    if frames <= 0:
        raise RecordingValidationError("录音内容为空，无法保存")
    duration_ms = int(round(frames * 1000 / sample_rate))
    if duration_ms <= 0:
        raise RecordingValidationError("录音内容为空，无法保存")
    if duration_ms > max_duration_ms:
        raise RecordingValidationError(
            f"录音时长超过上限（最长 {_format_duration(max_duration_ms)}）"
        )
    return WavInfo(
        duration_ms=duration_ms,
        sample_rate=sample_rate,
        channels=channels,
        frames=frames,
    )


def recording_file_name(raw_name: str | None) -> str:
    """Sanitize the caller's素材名 into a safe ``.wav`` file name."""

    default = f"录音-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    candidate = (raw_name or "").strip()
    if candidate:
        candidate = Path(candidate.replace("\\", "/")).name
        candidate = _UNSAFE_FILENAME_CHARS.sub("_", candidate).strip(" .")
        if candidate.lower().endswith(".wav"):
            candidate = candidate[:-4].strip(" .")
    if not candidate:
        candidate = default
    if len(candidate) > 100:
        candidate = candidate[:100].rstrip(" .") or default
    return f"{candidate}.wav"


class RecordingService:
    def __init__(self, *, settings: Any, storage: LocalStorageService) -> None:
        self.settings = settings
        self.storage = storage

    def _max_duration_ms(self) -> int:
        try:
            value = int(
                getattr(
                    self.settings,
                    "max_recording_duration_ms",
                    DEFAULT_MAX_RECORDING_DURATION_MS,
                )
            )
        except (TypeError, ValueError):
            value = DEFAULT_MAX_RECORDING_DURATION_MS
        return max(1, value)

    def _max_bytes(self) -> int:
        try:
            value = int(
                getattr(
                    self.settings,
                    "max_recording_bytes",
                    DEFAULT_MAX_RECORDING_BYTES,
                )
            )
        except (TypeError, ValueError):
            value = DEFAULT_MAX_RECORDING_BYTES
        return max(1, value)

    async def save_recording(
        self,
        db: Session,
        project: Project,
        *,
        upload: UploadFile,
        name: str | None = None,
        duration_ms: int | None = None,
    ) -> RecordingResult:
        """Validate and persist an uploaded WAV as a project audio media."""

        # The client-reported duration is advisory only; the WAV header wins.
        del duration_ms
        max_bytes = self._max_bytes()
        buffer = bytearray()
        while True:
            chunk = await upload.read(_READ_CHUNK_SIZE)
            if not chunk:
                break
            buffer.extend(chunk)
            if len(buffer) > max_bytes:
                raise RecordingTooLargeError(
                    f"录音文件超过大小限制（{_format_limit(max_bytes)}）"
                )
        data = bytes(buffer)
        info = inspect_recording_wav(data, max_duration_ms=self._max_duration_ms())

        file_name = recording_file_name(name)
        try:
            stored = self.storage.save_generated_audio(
                project.id, data, file_name=file_name
            )
        except UnsupportedMediaTypeError as exc:
            raise RecordingFormatError(str(exc)) from exc

        media = MediaFile(
            project_id=project.id,
            file_name=stored.file_name,
            file_path=stored.relative_path,
            file_type="audio",
            file_size=stored.size,
        )
        try:
            db.add(media)
            db.commit()
            invalidate_project(project.id)
            db.refresh(media)
        except Exception:
            db.rollback()
            self.storage.remove_relative_file(project.id, stored.relative_path)
            logger.exception("Failed to persist recording media")
            raise

        return RecordingResult(
            media_id=media.id,
            file_name=media.file_name,
            name=Path(media.file_name).stem,
            duration_ms=info.duration_ms,
            size_bytes=stored.size,
            sample_rate=info.sample_rate,
            channels=info.channels,
        )


def rename_editing_asset(
    editing_service: EditingService,
    db: Session,
    project: Project,
    asset_id: str,
    *,
    name: str,
    expected_revision: int | None = None,
) -> RenamedAssetResult:
    """Rename one asset inside the editing document using EditingCore's write window."""

    clean_name = (name or "").strip()
    if not clean_name:
        raise EditingValidationError(["素材名称不能为空"])
    if len(clean_name) > 255:
        raise EditingValidationError(["素材名称不能超过 255 个字符"])

    with editing_service.store.lock(project.id):
        loaded, _replay = editing_service._begin_document_write(
            db,
            project,
            expected_revision=expected_revision,
            idempotency_key=None,
        )
        document = loaded.document
        asset = next(
            (item for item in document.assets.items if item.id == asset_id),
            None,
        )
        if asset is None:
            raise EditingNotFoundError("asset", asset_id)

        asset.name = clean_name
        asset.updated_at = utc_now_iso()
        document.assets.revision += 1
        result = editing_service._finalize(
            loaded,
            operation="rename_asset",
            summary=f"重命名素材 {asset.name}",
            idempotency_key=None,
            change_extra={"asset_id": asset.id},
            payload={"asset_id": asset.id, "name": asset.name},
        )
        return RenamedAssetResult(asset=asset, document=result.document)


__all__ = [
    "RecordingFormatError",
    "RecordingResult",
    "RecordingService",
    "RecordingServiceError",
    "RecordingTooLargeError",
    "RecordingValidationError",
    "RenamedAssetResult",
    "WavInfo",
    "inspect_recording_wav",
    "recording_file_name",
    "rename_editing_asset",
]
