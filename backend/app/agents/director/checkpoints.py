"""Checkpoint / artifact persistence (docs section 7.2).

Every expensive stage writes a checkpoint so a crash resumes from the last
*completed act* rather than re-paying for earlier model calls. Writes are
atomic (``.part`` + ``os.replace``) and all paths are confined to the
project's ``editing/`` directory.
"""

from __future__ import annotations

import json
import logging
import os
import re
import uuid
from pathlib import Path
from typing import Any

from app.core.exceptions import StorageError

logger = logging.getLogger(__name__)

PROJECT_ID_PATTERN = re.compile(r"^project_[a-f0-9]{12}$")


def editing_root(storage_root: Path, project_id: str) -> Path:
    """Resolve ``storage/projects/{project_id}/editing`` with the same
    project-id validation as the rest of the storage layer."""

    if not PROJECT_ID_PATTERN.fullmatch(project_id):
        raise StorageError("项目 ID 格式无效")
    root = (storage_root / project_id / "editing").resolve()
    storage = storage_root.resolve()
    if storage not in root.parents:
        raise StorageError("editing 路径越界")
    return root


class CheckpointStore:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.checkpoint_dir = self.root / "_checkpoint"
        self.acts_dir = self.checkpoint_dir / "acts"
        self.prompts_dir = self.root / "_logs" / "prompts"
        for directory in (self.root, self.checkpoint_dir, self.acts_dir, self.prompts_dir):
            directory.mkdir(parents=True, exist_ok=True)

    # -- path safety ----------------------------------------------------

    def _resolve(self, relative: str, *, checkpoint: bool) -> Path:
        candidate = Path(relative)
        if candidate.is_absolute() or ".." in candidate.parts:
            raise StorageError("产物路径无效")
        base = self.checkpoint_dir if checkpoint else self.root
        resolved = (base / candidate).resolve()
        if base.resolve() not in resolved.parents:
            raise StorageError("产物路径越界")
        resolved.parent.mkdir(parents=True, exist_ok=True)
        return resolved

    @staticmethod
    def _atomic_write(path: Path, payload: Any) -> None:
        part = path.with_name(f".{uuid.uuid4().hex}.part")
        text = (
            payload
            if isinstance(payload, str)
            else json.dumps(payload, ensure_ascii=False, indent=2)
        )
        try:
            part.write_text(text, encoding="utf-8")
            os.replace(part, path)
        finally:
            part.unlink(missing_ok=True)

    # -- checkpoint api -------------------------------------------------

    def write_checkpoint(self, name: str, payload: Any) -> Path:
        path = self._resolve(name, checkpoint=True)
        self._atomic_write(path, payload)
        return path

    def read_checkpoint(self, name: str) -> Any | None:
        path = self._resolve(name, checkpoint=True)
        if not path.is_file():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            logger.warning("Checkpoint %s 损坏，将重新生成", name)
            return None

    def has_checkpoint(self, name: str) -> bool:
        return self._resolve(name, checkpoint=True).is_file()

    def write_artifact(self, name: str, payload: Any) -> Path:
        path = self._resolve(name, checkpoint=False)
        self._atomic_write(path, payload)
        return path

    def read_artifact(self, name: str) -> Any | None:
        path = self._resolve(name, checkpoint=False)
        if not path.is_file():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None

    # -- act-level helpers ----------------------------------------------

    def write_act(self, act_id: str, payload: Any) -> Path:
        if not re.fullmatch(r"act_[A-Za-z0-9_-]+", act_id):
            raise StorageError("act_id 格式无效")
        return self.write_checkpoint(f"acts/{act_id}.json", payload)

    def read_act(self, act_id: str) -> Any | None:
        return self.read_checkpoint(f"acts/{act_id}.json")

    def completed_act_ids(self) -> list[str]:
        if not self.acts_dir.is_dir():
            return []
        return sorted(path.stem for path in self.acts_dir.glob("*.json"))

    def clear_acts(self) -> None:
        for path in self.acts_dir.glob("*.json"):
            path.unlink(missing_ok=True)

    def reset(self) -> None:
        """Drop stage checkpoints before a brand-new job.

        Checkpoints are project-scoped (they exist so a crashed job can
        resume). A new input hash must never inherit the previous job's
        structure/acts, so the service resets them when it creates a new job.
        Published artifacts (``director_plan.json`` etc.) are left alone; they
        are overwritten on completion and remain useful for inspection.
        """

        for name in ("structure.json", "shots.raw.json", "validation.json"):
            self._resolve(name, checkpoint=True).unlink(missing_ok=True)
        self.clear_acts()

    def write_prompt_snapshot(self, seq: int, payload: Any) -> Path:
        self.prompts_dir.mkdir(parents=True, exist_ok=True)
        path = self.prompts_dir / f"{int(seq)}.json"
        self._atomic_write(path, payload)
        return path
