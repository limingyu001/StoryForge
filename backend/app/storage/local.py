from __future__ import annotations

import hashlib
import re
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path

from fastapi import UploadFile

from app.core.exceptions import (
    StorageError,
    UnsupportedMediaTypeError,
    UploadTooLargeError,
)

PROJECT_ID_PATTERN = re.compile(r"^project_[a-f0-9]{12}$")
MEDIA_ID_PATTERN = re.compile(r"^media_[a-f0-9]{12}$")
RUN_ID_PATTERN = re.compile(r"^run_[a-f0-9]{12}$")
_CLIENT_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_UNSAFE_FILENAME_CHARS = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
# Reserved device names remain special on Windows even when suffixed.
_WINDOWS_RESERVED_STEMS = {
    "con",
    "prn",
    "aux",
    "nul",
    *(f"com{index}" for index in range(1, 10)),
    *(f"lpt{index}" for index in range(1, 10)),
}


@dataclass(frozen=True, slots=True)
class StoredFile:
    file_name: str
    relative_path: str
    size: int
    media_type: str = "video"
    sha256: str | None = None


class LocalStorageService:
    """All project filesystem access goes through this service.

    The public API only exposes project and media IDs. Handlers and future
    agents ask this service to resolve paths, so storage can later be swapped
    for object storage without leaking paths into the API layer.
    """

    PROJECT_SUBDIRECTORIES = (
        "source",
        "analysis",
        "assets",
        "assets/frames",
        "assets/audio",
        "assets/library",
        "assets/library/bgm",
        "assets/library/sfx",
        "assets/library/image",
        "assets/library/video",
        "assets/library/art_text",
        "assets/fonts",
        "editing",
        "renders",
        "covers",
        "logs",
    )

    # Online-library imports are restricted to these server-side destinations.
    # Callers pass a logical kind; they never construct a filesystem path.
    LIBRARY_SUBDIRS = {
        "bgm": "assets/library/bgm",
        "sfx": "assets/library/sfx",
        "image": "assets/library/image",
        "video": "assets/library/video",
        "art_text": "assets/library/art_text",
        "font": "assets/fonts",
    }
    ANALYSIS_RUN_SUBDIRECTORIES = (
        "frames",
        "frames_model",
        "clips",
        "cache",
        "debug",
    )
    CHUNK_SIZE = 1024 * 1024

    def __init__(
        self,
        root: Path,
        max_upload_size_bytes: int,
        allowed_extensions: set[str],
        audio_extensions: set[str] | None = None,
        image_extensions: set[str] | None = None,
    ) -> None:
        self.root = root.resolve()
        self.max_upload_size_bytes = max_upload_size_bytes
        self.audio_extensions = {
            extension.lower() for extension in (audio_extensions or set())
        }
        self.image_extensions = {
            extension.lower() for extension in (image_extensions or set())
        }
        self.allowed_extensions = {
            extension.lower() for extension in allowed_extensions
        } | self.audio_extensions | self.image_extensions

    def ensure_root(self) -> Path:
        self.root.mkdir(parents=True, exist_ok=True)
        return self.root

    def create_project_structure(self, project_id: str) -> Path:
        project_dir = self._project_dir(project_id)
        project_dir.mkdir(parents=True, exist_ok=True)
        for relative_dir in self.PROJECT_SUBDIRECTORIES:
            (project_dir / relative_dir).mkdir(parents=True, exist_ok=True)
        return project_dir

    def remove_project_directory(self, project_id: str) -> None:
        """Rollback helper for a project whose database insert failed."""
        project_dir = self._project_dir(project_id)
        if project_dir.exists():
            shutil.rmtree(project_dir)

    def remove_relative_file(self, project_id: str, relative_path: str) -> None:
        try:
            self.get_media_path(project_id, relative_path).unlink(missing_ok=True)
        except StorageError:
            return

    def remove_media_artifacts(
        self,
        project_id: str,
        *,
        media_id: str,
        relative_path: str,
        run_ids: list[str],
    ) -> None:
        """Remove the source file, analysis dir and analysis logs for a media."""
        self.remove_relative_file(project_id, relative_path)
        project_dir = self._project_dir(project_id)
        if re.fullmatch(r"media_[a-f0-9]{12}", media_id):
            analysis_dir = project_dir / "analysis" / media_id
            if analysis_dir.is_dir():
                shutil.rmtree(analysis_dir, ignore_errors=True)
        logs_dir = project_dir / "logs"
        for run_id in run_ids:
            if not re.fullmatch(r"run_[a-f0-9]{12}", run_id):
                continue
            (logs_dir / f"analysis-{run_id}.log").unlink(missing_ok=True)

    def get_media_path(self, project_id: str, relative_path: str) -> Path:
        project_dir = self._project_dir(project_id)
        candidate = Path(relative_path)
        if candidate.is_absolute():
            raise StorageError("素材路径无效")

        resolved = (project_dir / candidate).resolve()
        if project_dir not in resolved.parents:
            raise StorageError("素材路径越界")
        if not resolved.is_file():
            raise StorageError("素材文件不存在")
        return resolved

    def hash_relative_file(self, project_id: str, relative_path: str) -> str:
        """SHA-256 of a stored project file, streamed in fixed-size chunks."""
        path = self.get_media_path(project_id, relative_path)
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            while chunk := stream.read(self.CHUNK_SIZE):
                digest.update(chunk)
        return digest.hexdigest()

    async def save_video_upload(self, project_id: str, upload: UploadFile) -> StoredFile:
        raw_name = upload.filename or ""
        # Browsers may send a full Windows path as filename; keep only the basename.
        base_name = Path(raw_name.replace("\\", "/")).name
        suffix = Path(base_name).suffix.lower()

        if not suffix or suffix not in self.allowed_extensions:
            allowed = ", ".join(sorted(self.allowed_extensions))
            raise UnsupportedMediaTypeError(f"不支持的文件类型，仅允许：{allowed}")

        file_name = self._sanitize_filename(base_name)
        header = await upload.read(512)
        if not header:
            raise UnsupportedMediaTypeError("文件为空，无法作为素材")
        if suffix in self.audio_extensions:
            media_type = "audio"
        elif suffix in self.image_extensions:
            media_type = "image"
        else:
            media_type = "video"
        if media_type == "audio":
            valid = self._looks_like_audio(header, suffix)
            mismatch = "文件内容与音频格式不匹配"
        elif media_type == "image":
            valid = self._looks_like_image(header, suffix)
            mismatch = "文件内容与图片格式不匹配"
        else:
            valid = self._looks_like_video(header, suffix)
            mismatch = "文件内容与视频格式不匹配"
        if not valid:
            raise UnsupportedMediaTypeError(mismatch)
        await upload.seek(0)

        project_dir = self.create_project_structure(project_id)
        source_dir = project_dir / "source"
        destination = self._unique_destination(source_dir, file_name)
        part_path = source_dir / f".{uuid.uuid4().hex}.part"

        size = 0
        hasher = hashlib.sha256()
        try:
            with part_path.open("wb") as output:
                while chunk := await upload.read(self.CHUNK_SIZE):
                    size += len(chunk)
                    if size > self.max_upload_size_bytes:
                        limit_mb = self.max_upload_size_bytes // (1024 * 1024)
                        raise UploadTooLargeError(f"文件超过大小限制（{limit_mb} MB）")
                    hasher.update(chunk)
                    output.write(chunk)

            if size == 0:
                raise UnsupportedMediaTypeError("文件为空，无法作为素材")

            part_path.replace(destination)
        except Exception:
            part_path.unlink(missing_ok=True)
            raise

        return StoredFile(
            file_name=file_name,
            relative_path=f"source/{destination.name}",
            size=size,
            media_type=media_type,
            sha256=hasher.hexdigest(),
        )

    def save_generated_audio(
        self, project_id: str, data: bytes, *, file_name: str
    ) -> StoredFile:
        """Persist a generated audio asset under ``assets/audio``.

        Used by TTS. The bytes are validated by the caller; this method only
        keeps them inside the project directory and returns a project-relative
        path that the editing document and media stream can resolve.
        """

        if not data:
            raise UnsupportedMediaTypeError("生成的音频为空")
        raw_name = Path(file_name.replace("\\", "/")).name
        suffix = Path(raw_name).suffix.lower()
        if suffix != ".wav":
            raise UnsupportedMediaTypeError("生成的音频只支持 WAV")
        sanitized = self._sanitize_filename(raw_name)
        project_dir = self.create_project_structure(project_id)
        audio_dir = project_dir / "assets" / "audio"
        audio_dir.mkdir(parents=True, exist_ok=True)
        destination = self._unique_destination(audio_dir, sanitized)
        part_path = audio_dir / f".{uuid.uuid4().hex}.part"
        try:
            part_path.write_bytes(data)
            part_path.replace(destination)
        except Exception:
            part_path.unlink(missing_ok=True)
            raise
        return StoredFile(
            file_name=sanitized,
            relative_path=f"assets/audio/{destination.name}",
            size=len(data),
            media_type="audio",
        )

    def save_library_file(
        self,
        project_id: str,
        data: bytes,
        *,
        file_name: str,
        kind: str,
        media_type: str = "application/octet-stream",
    ) -> StoredFile:
        """Persist an online-library import inside the project directory.

        ``kind`` is a logical bucket from :attr:`LIBRARY_SUBDIRS`; the caller
        never supplies a raw path. The write is atomic and the returned
        project-relative path is safe to store in ``project.json``.
        """

        if not data:
            raise UnsupportedMediaTypeError("素材内容为空")
        subdir = self.LIBRARY_SUBDIRS.get(kind)
        if subdir is None:
            raise StorageError(f"不支持的素材库存储类型：{kind}")

        raw_name = Path(file_name.replace("\\", "/")).name
        sanitized = self._sanitize_filename(raw_name)
        project_dir = self.create_project_structure(project_id)
        target_dir = project_dir / subdir
        target_dir.mkdir(parents=True, exist_ok=True)
        destination = self._unique_destination(target_dir, sanitized)
        part_path = target_dir / f".{uuid.uuid4().hex}.part"
        try:
            part_path.write_bytes(data)
            part_path.replace(destination)
        except Exception:
            part_path.unlink(missing_ok=True)
            raise

        return StoredFile(
            file_name=sanitized,
            relative_path=f"{subdir}/{destination.name}",
            size=len(data),
            media_type=media_type,
        )

    # --- Analysis run storage ------------------------------------------------

    def project_dir(self, project_id: str) -> Path:
        return self._project_dir(project_id)

    def ensure_project_directory(self, project_id: str) -> Path:
        return self.create_project_structure(project_id)

    def analysis_run_dir(self, project_id: str, media_id: str, run_id: str) -> Path:
        project_dir = self._project_dir(project_id)
        if not MEDIA_ID_PATTERN.fullmatch(media_id):
            raise StorageError("素材 ID 格式无效")
        if not RUN_ID_PATTERN.fullmatch(run_id):
            raise StorageError("分析任务 ID 格式无效")
        return project_dir / "analysis" / media_id / run_id

    def ensure_analysis_run_dir(self, project_id: str, media_id: str, run_id: str) -> Path:
        run_dir = self.analysis_run_dir(project_id, media_id, run_id)
        for relative_dir in (".", *self.ANALYSIS_RUN_SUBDIRECTORIES):
            (run_dir / relative_dir).mkdir(parents=True, exist_ok=True)
        return run_dir

    def resolve_analysis_path(self, project_id: str, relative_path: str) -> Path:
        """Resolve a project-relative path under an analysis directory.

        The path does not need to exist yet, but it must stay inside the
        project directory. This is the only way engine output paths are
        converted into filesystem paths.
        """
        project_dir = self._project_dir(project_id)
        candidate = Path(relative_path)
        if not relative_path or candidate.is_absolute():
            raise StorageError("分析文件路径无效")
        resolved = (project_dir / candidate).resolve()
        if resolved != project_dir and project_dir not in resolved.parents:
            raise StorageError("分析文件路径越界")
        return resolved

    def analysis_log_path(self, project_id: str, run_id: str) -> Path:
        if not RUN_ID_PATTERN.fullmatch(run_id):
            raise StorageError("分析任务 ID 格式无效")
        logs_dir = self._project_dir(project_id) / "logs"
        logs_dir.mkdir(parents=True, exist_ok=True)
        return logs_dir / f"analysis-{run_id}.log"

    def remove_analysis_intermediates(self, project_id: str, media_id: str, run_id: str) -> None:
        """Drop heavy engine artifacts while keeping the two product JSON files."""
        run_dir = self.analysis_run_dir(project_id, media_id, run_id)
        if not run_dir.exists():
            return
        for relative_dir in self.ANALYSIS_RUN_SUBDIRECTORIES:
            shutil.rmtree(run_dir / relative_dir, ignore_errors=True)

    # --- Editing workspace storage ------------------------------------------

    def renders_dir(self, project_id: str) -> Path:
        return self._project_dir(project_id) / "renders"

    def covers_dir(self, project_id: str) -> Path:
        return self._project_dir(project_id) / "covers"

    def cover_image_path(self, project_id: str, cover_id: str) -> Path:
        return self.covers_dir(project_id) / f"{cover_id}.jpg"

    def save_cover_image(
        self, project_id: str, cover_id: str, data: bytes
    ) -> Path:
        directory = self.covers_dir(project_id)
        directory.mkdir(parents=True, exist_ok=True)
        destination = directory / f"{cover_id}.jpg"
        part_path = directory / f".{uuid.uuid4().hex}.part"
        try:
            part_path.write_bytes(data)
            part_path.replace(destination)
        except Exception:
            part_path.unlink(missing_ok=True)
            raise
        return destination

    def render_job_dir(self, project_id: str, job_id: str) -> Path:
        if not re.fullmatch(r"rnd_[a-f0-9]{12}", job_id):
            raise StorageError("渲染任务编号无效")
        return self.renders_dir(project_id) / job_id

    def editing_dir(self, project_id: str) -> Path:
        return self._project_dir(project_id) / "editing"

    def ensure_editing_dir(self, project_id: str) -> Path:
        editing_dir = self.editing_dir(project_id)
        editing_dir.mkdir(parents=True, exist_ok=True)
        return editing_dir

    def editing_document_path(self, project_id: str) -> Path:
        return self.editing_dir(project_id) / "project.json"

    def editing_backup_path(self, project_id: str) -> Path:
        return self.editing_dir(project_id) / "project.json.bak"

    def editing_lock_path(self, project_id: str) -> Path:
        return self.editing_dir(project_id) / ".project.lock"

    def editing_snapshots_dir(self, project_id: str) -> Path:
        return self.editing_dir(project_id) / "snapshots"

    def editing_snapshot_index_path(self, project_id: str) -> Path:
        return self.editing_snapshots_dir(project_id) / "index.json"

    def editing_changes_path(self, project_id: str) -> Path:
        return self.editing_dir(project_id) / "changes.jsonl"

    def editing_undo_dir(self, project_id: str) -> Path:
        return self.editing_dir(project_id) / "undo"

    def editing_idempotency_path(self, project_id: str) -> Path:
        return self.editing_dir(project_id) / "idempotency.json"

    def editing_workspace_dir(self, project_id: str) -> Path:
        return self.editing_dir(project_id) / "workspace"

    def editing_workspace_path(self, project_id: str, client_id: str) -> Path:
        if not _CLIENT_ID_PATTERN.fullmatch(client_id):
            raise StorageError("client_id 格式无效")
        return self.editing_workspace_dir(project_id) / f"{client_id}.json"

    def resolve_editing_relative_path(self, project_id: str, relative_path: str) -> Path:
        """Resolve a path relative to editing/ and keep it inside that folder."""
        editing_dir = self.editing_dir(project_id).resolve()
        if not relative_path or "\\" in relative_path:
            raise StorageError("工程文件路径无效")
        candidate = Path(relative_path)
        if candidate.is_absolute():
            raise StorageError("工程文件路径无效")
        resolved = (editing_dir / candidate).resolve()
        if resolved != editing_dir and editing_dir not in resolved.parents:
            raise StorageError("工程文件路径越界")
        return resolved

    def resolve_project_relative_path(self, project_id: str, relative_path: str) -> Path:
        """Resolve a project-relative path that may not exist yet.

        Used by the editing document to check whether an asset file is still
        online without exposing filesystem paths through the API.
        """
        project_dir = self._project_dir(project_id)
        if not relative_path:
            raise StorageError("素材路径无效")
        candidate = Path(relative_path)
        if candidate.is_absolute():
            raise StorageError("素材路径无效")
        resolved = (project_dir / candidate).resolve()
        if project_dir not in resolved.parents:
            raise StorageError("素材路径越界")
        return resolved

    def _project_dir(self, project_id: str) -> Path:
        if not PROJECT_ID_PATTERN.fullmatch(project_id):
            raise StorageError("项目 ID 格式无效")
        return self.root / project_id

    @staticmethod
    def _sanitize_filename(raw_name: str) -> str:
        # Preserve Unicode (including Chinese names), but strip path and shell-
        # hostile characters. The result is only used inside a validated
        # project directory.
        name = _UNSAFE_FILENAME_CHARS.sub("_", raw_name).strip(" .")
        name = "".join(char for char in name if char.isprintable())
        if not name:
            raise UnsupportedMediaTypeError("文件名无效")

        suffix = Path(name).suffix.lower()
        stem = Path(name).stem.strip(" .") or "video"
        if stem.casefold() in _WINDOWS_RESERVED_STEMS:
            stem = f"_{stem}"
        if len(stem) > 100:
            stem = stem[:100].rstrip(" .")
        return f"{stem}{suffix}"

    @staticmethod
    def _unique_destination(directory: Path, file_name: str) -> Path:
        destination = directory / file_name
        if not destination.exists():
            return destination
        suffix = Path(file_name).suffix
        stem = Path(file_name).stem
        return directory / f"{stem}_{uuid.uuid4().hex[:6]}{suffix}"

    @staticmethod
    def _looks_like_image(header: bytes, suffix: str) -> bool:
        if suffix == ".png":
            return header.startswith(b"\x89PNG\r\n\x1a\n")
        if suffix in {".jpg", ".jpeg"}:
            return header.startswith(b"\xff\xd8\xff")
        if suffix == ".gif":
            return header.startswith(b"GIF87a") or header.startswith(
                b"GIF89a"
            )
        if suffix == ".webp":
            return (
                len(header) >= 12
                and header[:4] == b"RIFF"
                and header[8:12] == b"WEBP"
            )
        if suffix == ".svg":
            sample = header.lower()
            return b"<svg" in sample or (
                sample.startswith(b"<?xml") and b"<svg" in sample
            )
        return False

    @staticmethod
    def _looks_like_video(header: bytes, suffix: str) -> bool:
        """Lightweight container signature check, not full media validation."""
        if suffix in {".mp4", ".mov", ".m4v"}:
            return len(header) >= 12 and header[4:8] == b"ftyp"
        if suffix == ".avi":
            return len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"AVI "
        if suffix in {".mkv", ".webm"}:
            return header.startswith(b"\x1aE\xdf\xa3")
        return False

    @staticmethod
    def _looks_like_audio(header: bytes, suffix: str) -> bool:
        if suffix == ".mp3":
            return header.startswith(b"ID3") or (
                len(header) >= 2
                and header[0] == 0xFF
                and (header[1] & 0xE0) == 0xE0
            )
        if suffix == ".wav":
            return (
                len(header) >= 12
                and header[:4] == b"RIFF"
                and header[8:12] == b"WAVE"
            )
        if suffix in {".m4a", ".aac"}:
            return len(header) >= 8 and (
                header[4:8] == b"ftyp"
                or (header[0] == 0xFF and (header[1] & 0xF0) == 0xF0)
            )
        if suffix == ".flac":
            return header.startswith(b"fLaC")
        if suffix == ".ogg":
            return header.startswith(b"OggS")
        return False