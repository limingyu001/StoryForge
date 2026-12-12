from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime, timedelta, timezone

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.core.exceptions import EditingSnapshotCorruptError
from app.editing.atomic import atomic_write_bytes, atomic_write_json, read_json_file
from app.editing.ids import new_id
from app.editing.migrations import migrate_document
from app.editing.schema import EditingDocument
from app.editing.text_layout import migrate_text_positions
from app.editing.time import utc_now_iso
from app.storage.local import LocalStorageService

logger = logging.getLogger(__name__)

INDEX_SCHEMA_VERSION = "1.0"
MAX_CHECKPOINTS_PER_SESSION = 20
CHECKPOINT_TTL_DAYS = 7


class SnapshotEntry(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    name: str
    description: str | None = None
    revision: int
    snapshot_path: str
    sha256: str
    created_by: str = "user"
    created_at: str
    session_id: str | None = None
    expires_at: str | None = None


class SnapshotIndex(BaseModel):
    model_config = ConfigDict(extra="allow")

    schema_version: str = INDEX_SCHEMA_VERSION
    revision: int = 1
    versions: list[SnapshotEntry] = Field(default_factory=list)
    checkpoints: list[SnapshotEntry] = Field(default_factory=list)


def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


class SnapshotStore:
    """Project-level complete snapshots, stored under editing/snapshots/.

    All methods are expected to be called while holding the project file lock.
    """

    def __init__(self, storage: LocalStorageService) -> None:
        self.storage = storage

    # --- Index -----------------------------------------------------------

    def read_index(self, project_id: str) -> SnapshotIndex:
        raw = read_json_file(self.storage.editing_snapshot_index_path(project_id), None)
        if raw is None:
            return SnapshotIndex()
        try:
            return SnapshotIndex.model_validate(raw)
        except ValidationError:
            logger.warning("Snapshot index for %s is corrupt; treating as empty", project_id)
            return SnapshotIndex()

    def _write_index(self, project_id: str, index: SnapshotIndex) -> None:
        atomic_write_json(
            self.storage.editing_snapshot_index_path(project_id),
            index.model_dump(mode="json"),
        )

    def list_versions(self, project_id: str) -> list[SnapshotEntry]:
        return list(self.read_index(project_id).versions)

    def list_checkpoints(self, project_id: str) -> list[SnapshotEntry]:
        index = self.read_index(project_id)
        live = [
            entry
            for entry in index.checkpoints
            if _parse_time(entry.expires_at) is None
            or _parse_time(entry.expires_at) > datetime.now(timezone.utc)
        ]
        return live

    # --- Create ----------------------------------------------------------

    def create_version(
        self,
        project_id: str,
        document: EditingDocument,
        *,
        name: str,
        description: str | None = None,
        created_by: str = "user",
    ) -> tuple[SnapshotEntry, int]:
        return self._create(
            project_id,
            document,
            kind="version",
            name=name,
            description=description,
            created_by=created_by,
            session_id=None,
            expires_at=None,
        )

    def create_checkpoint(
        self,
        project_id: str,
        document: EditingDocument,
        *,
        name: str | None = None,
        session_id: str | None = None,
        created_by: str = "system",
    ) -> tuple[SnapshotEntry, int]:
        now = datetime.now(timezone.utc)
        return self._create(
            project_id,
            document,
            kind="checkpoint",
            name=name or "检查点",
            description=None,
            created_by=created_by,
            session_id=session_id,
            expires_at=(now + timedelta(days=CHECKPOINT_TTL_DAYS)).isoformat(
                timespec="milliseconds"
            ).replace("+00:00", "Z"),
        )

    def _create(
        self,
        project_id: str,
        document: EditingDocument,
        *,
        kind: str,
        name: str,
        description: str | None,
        created_by: str,
        session_id: str | None,
        expires_at: str | None,
    ) -> tuple[SnapshotEntry, int]:
        snapshot_id = new_id("ver" if kind == "version" else "ckp")
        subdir = "versions" if kind == "version" else "checkpoints"
        snapshots_dir = self.storage.editing_snapshots_dir(project_id)
        (snapshots_dir / subdir).mkdir(parents=True, exist_ok=True)
        relative_path = f"snapshots/{subdir}/{snapshot_id}.json"
        target = self.storage.resolve_editing_relative_path(project_id, relative_path)

        canonical = (
            json.dumps(
                document.model_dump(mode="json"),
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            )
            + "\n"
        ).encode("utf-8")
        digest = hashlib.sha256(canonical).hexdigest()
        atomic_write_bytes(target, canonical)

        entry = SnapshotEntry(
            id=snapshot_id,
            name=name,
            description=description,
            revision=document.meta.revision,
            snapshot_path=relative_path,
            sha256=digest,
            created_by=created_by,
            created_at=utc_now_iso(),
            session_id=session_id,
            expires_at=expires_at,
        )

        index = self.read_index(project_id)
        if kind == "version":
            index.versions.append(entry)
        else:
            index.checkpoints.append(entry)
            self._prune_checkpoints(index)
        index.revision += 1
        self._write_index(project_id, index)
        return entry, index.revision

    def _prune_checkpoints(self, index: SnapshotIndex) -> None:
        now = datetime.now(timezone.utc)
        kept: list[SnapshotEntry] = []
        per_session: dict[str, int] = {}
        for entry in reversed(index.checkpoints):
            expires = _parse_time(entry.expires_at)
            if expires is not None and expires <= now:
                continue
            session = entry.session_id or "default"
            per_session[session] = per_session.get(session, 0) + 1
            if per_session[session] > MAX_CHECKPOINTS_PER_SESSION:
                continue
            kept.append(entry)
        index.checkpoints = list(reversed(kept))

    # --- Read / delete ---------------------------------------------------

    def find_entry(
        self, project_id: str, kind: str, entry_id: str
    ) -> tuple[SnapshotEntry | None, SnapshotIndex]:
        index = self.read_index(project_id)
        entries = index.versions if kind == "version" else index.checkpoints
        return next((entry for entry in entries if entry.id == entry_id), None), index

    def load_snapshot(self, project_id: str, entry: SnapshotEntry) -> EditingDocument:
        try:
            path = self.storage.resolve_editing_relative_path(
                project_id, entry.snapshot_path
            )
            snapshots_root = self.storage.editing_snapshots_dir(project_id).resolve()
            if snapshots_root not in path.parents:
                raise EditingSnapshotCorruptError("快照路径不在 snapshots 目录内")
            if not path.is_file():
                raise EditingSnapshotCorruptError("快照文件不存在")
            data = path.read_bytes()
            digest = hashlib.sha256(data).hexdigest()
            if digest != entry.sha256:
                raise EditingSnapshotCorruptError("快照 sha256 不一致")
            document = EditingDocument.model_validate(json.loads(data.decode("utf-8")))
            if document.project_id != project_id:
                raise EditingSnapshotCorruptError("快照 project_id 不一致")
            document = migrate_document(document)
            document, _ = migrate_text_positions(document, stamp=False)
            return document
        except EditingSnapshotCorruptError:
            raise
        except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValidationError, ValueError) as exc:
            logger.warning("Snapshot %s is corrupt", entry.id, exc_info=True)
            raise EditingSnapshotCorruptError() from exc

    def delete(self, project_id: str, kind: str, entry_id: str) -> bool:
        entry, index = self.find_entry(project_id, kind, entry_id)
        if entry is None:
            return False
        try:
            path = self.storage.resolve_editing_relative_path(
                project_id, entry.snapshot_path
            )
            path.unlink(missing_ok=True)
        except OSError:
            logger.warning("Unable to remove snapshot file %s", entry.id)
        if kind == "version":
            index.versions = [item for item in index.versions if item.id != entry_id]
        else:
            index.checkpoints = [
                item for item in index.checkpoints if item.id != entry_id
            ]
        index.revision += 1
        self._write_index(project_id, index)
        return True

    def latest_entry(
        self, project_id: str, *, include_checkpoints: bool = True
    ) -> SnapshotEntry | None:
        index = self.read_index(project_id)
        entries = list(index.versions)
        if include_checkpoints:
            entries.extend(
                entry
                for entry in index.checkpoints
                if _parse_time(entry.expires_at) is None
                or _parse_time(entry.expires_at) > datetime.now(timezone.utc)
            )
        if not entries:
            return None
        return max(entries, key=lambda entry: (_parse_time(entry.created_at) or datetime.min.replace(tzinfo=timezone.utc)))