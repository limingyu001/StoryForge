from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from app.editing.time import utc_now_iso
from app.storage.local import LocalStorageService

JOB_ID_PATTERN = r"^rnd_[a-f0-9]{12}$"


class RenderJobStore:
    def __init__(self, storage: LocalStorageService) -> None:
        self.storage = storage

    def job_dir(self, project_id: str, job_id: str, *, create: bool = False) -> Path:
        directory = self.storage.render_job_dir(project_id, job_id)
        if create:
            directory.mkdir(parents=True, exist_ok=True)
        return directory

    def status_path(self, project_id: str, job_id: str) -> Path:
        return self.job_dir(project_id, job_id) / "status.json"

    def write_status(self, project_id: str, status: dict[str, Any]) -> None:
        directory = self.job_dir(project_id, status["job_id"], create=True)
        status["updated_at"] = utc_now_iso()
        payload = json.dumps(status, ensure_ascii=False, indent=2)
        temporary = directory / f".status.{os.getpid()}.tmp"
        temporary.write_text(payload, encoding="utf-8")
        temporary.replace(self.status_path(project_id, status["job_id"]))

    def read_status(self, project_id: str, job_id: str) -> dict[str, Any] | None:
        try:
            path = self.status_path(project_id, job_id)
        except Exception:
            return None
        if not path.is_file():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def list_statuses(self, project_id: str) -> list[dict[str, Any]]:
        directory = self.storage.renders_dir(project_id)
        if not directory.is_dir():
            return []
        statuses: list[dict[str, Any]] = []
        for entry in directory.iterdir():
            if not entry.is_dir():
                continue
            status = self.read_status(project_id, entry.name)
            if status is not None:
                statuses.append(status)
        statuses.sort(key=lambda item: item.get("created_at", ""), reverse=True)
        return statuses

    def write_snapshot(
        self, project_id: str, job_id: str, document: dict[str, Any]
    ) -> None:
        directory = self.job_dir(project_id, job_id, create=True)
        (directory / "snapshot.json").write_text(
            json.dumps(document, ensure_ascii=False),
            encoding="utf-8",
        )

    def read_snapshot(self, project_id: str, job_id: str) -> dict[str, Any] | None:
        path = self.job_dir(project_id, job_id) / "snapshot.json"
        if not path.is_file():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def output_path(self, project_id: str, job_id: str) -> Path:
        return self.job_dir(project_id, job_id) / "output.mp4"