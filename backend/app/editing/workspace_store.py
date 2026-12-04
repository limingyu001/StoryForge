from __future__ import annotations

import json
import logging
from typing import Any

from app.core.exceptions import EditingWorkspaceInvalidError, StorageError
from app.editing.atomic import atomic_write_json, read_json_file
from app.editing.time import utc_now_iso
from app.storage.local import LocalStorageService

logger = logging.getLogger(__name__)

MAX_WORKSPACE_BYTES = 256 * 1024


class WorkspaceStore:
    """Per-client view state; deliberately outside project revisions."""

    def __init__(self, storage: LocalStorageService) -> None:
        self.storage = storage

    def _path(self, project_id: str, client_id: str):
        try:
            return self.storage.editing_workspace_path(project_id, client_id)
        except StorageError as exc:
            raise EditingWorkspaceInvalidError(str(exc)) from exc

    def get(self, project_id: str, client_id: str) -> dict[str, Any]:
        path = self._path(project_id, client_id)
        raw = read_json_file(path, None)
        if not isinstance(raw, dict):
            return {"client_id": client_id, "state": {}, "updated_at": None}
        return {
            "client_id": client_id,
            "state": raw.get("state", {}) if isinstance(raw.get("state"), dict) else {},
            "updated_at": raw.get("updated_at"),
        }

    def save(
        self, project_id: str, client_id: str, state: dict[str, Any]
    ) -> dict[str, Any]:
        if not isinstance(state, dict):
            raise EditingWorkspaceInvalidError("state 必须是对象")
        path = self._path(project_id, client_id)
        updated_at = utc_now_iso()
        payload = {
            "schema_version": "1.0",
            "client_id": client_id,
            "project_id": project_id,
            "updated_at": updated_at,
            "state": state,
        }
        encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        if len(encoded) > MAX_WORKSPACE_BYTES:
            raise EditingWorkspaceInvalidError("workspace 超过 256KB")
        try:
            atomic_write_json(path, payload)
        except OSError as exc:
            raise EditingWorkspaceInvalidError("workspace 写入失败") from exc
        return {"client_id": client_id, "state": state, "updated_at": updated_at}