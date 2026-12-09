"""Durable storage for director conversation artifacts.

The existing ``CheckpointStore`` owns the one-shot generation checkpoints. This
store owns the files that survive across conversation turns:

* ``_revisions/{plan_job_id}/plan.v{N}.json`` — immutable plan revisions;
* ``_instructions/{instruction_id}.json`` — detail edit instructions;
* ``_instructions/{instruction_id}.report.json`` — editing-agent reports;
* ``director_plan.json`` — the currently applied plan (compatibility entry).

Per-job revision directories keep a newly generated director job from
overwriting an older session's plan.v1.json.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from app.agents.director.contracts import DirectorPlan
from app.core.exceptions import StorageError
from app.editing.atomic import atomic_write_json, read_json_file

_COMPONENT = re.compile(r"^[A-Za-z0-9_-]+$")
_REVISION_FILE = re.compile(r"^plan\.v(\d+)\.json$")


class DirectorArtifactStore:
    def __init__(self, editing_dir: Path) -> None:
        self.root = editing_dir.resolve()
        self.revisions_dir = self.root / "_revisions"
        self.instructions_dir = self.root / "_instructions"

    # -- path safety -----------------------------------------------------

    @staticmethod
    def _check_component(value: str, label: str) -> str:
        if not value or not _COMPONENT.fullmatch(value):
            raise StorageError(f"{label} 格式无效")
        return value

    def _resolve(self, *parts: str) -> Path:
        path = self.root.joinpath(*parts).resolve()
        if self.root not in path.parents:
            raise StorageError("导演产物路径越界")
        return path

    def _job_dir(self, plan_job_id: str) -> Path:
        return self._resolve(
            "_revisions", self._check_component(plan_job_id, "plan_job_id")
        )

    def _instruction_path(self, instruction_id: str) -> Path:
        return self._resolve(
            "_instructions",
            f"{self._check_component(instruction_id, 'instruction_id')}.json",
        )

    # -- plan revisions --------------------------------------------------

    def next_plan_revision(self, plan_job_id: str) -> int:
        directory = self._job_dir(plan_job_id)
        if not directory.is_dir():
            return 1
        revisions: list[int] = []
        for path in directory.glob("plan.v*.json"):
            match = _REVISION_FILE.fullmatch(path.name)
            if match:
                revisions.append(int(match.group(1)))
        return max(revisions, default=0) + 1

    def write_plan_revision(
        self, plan: DirectorPlan, *, overwrite: bool = False
    ) -> Path:
        """Persist one immutable plan revision.

        Revisions are allocated with :meth:`next_plan_revision`; an existing
        file is never silently replaced, because two pending artifacts would
        otherwise share (and clobber) the same ``plan.v{N}.json``.
        """

        job_dir = self._job_dir(plan.job_id)
        job_dir.mkdir(parents=True, exist_ok=True)
        revision = int(plan.plan_revision)
        path = job_dir / f"plan.v{revision}.json"
        if path.exists() and not overwrite:
            raise StorageError(
                f"导演方案版本 {revision} 已存在，禁止覆盖；"
                "请使用 next_plan_revision() 分配新版本"
            )
        atomic_write_json(path, plan.model_dump(mode="json"))
        return path

    def read_plan_revision(
        self, plan_job_id: str, revision: int
    ) -> DirectorPlan | None:
        if revision < 1:
            return None
        path = self._job_dir(plan_job_id) / f"plan.v{revision}.json"
        payload = read_json_file(path, None)
        if not isinstance(payload, dict):
            return None
        try:
            return DirectorPlan.model_validate(payload)
        except ValueError:
            return None

    def list_plan_revisions(self, plan_job_id: str) -> list[int]:
        directory = self._job_dir(plan_job_id)
        if not directory.is_dir():
            return []
        revisions = [
            int(match.group(1))
            for path in directory.glob("plan.v*.json")
            if (match := _REVISION_FILE.fullmatch(path.name))
        ]
        return sorted(revisions)

    def write_current_plan(self, plan: DirectorPlan) -> Path:
        """Update the compatibility entry point read by existing panels."""

        path = self._resolve("director_plan.json")
        atomic_write_json(path, plan.model_dump(mode="json"))
        return path

    # -- instructions / reports -----------------------------------------

    def write_instruction(self, instruction_id: str, payload: dict[str, Any]) -> Path:
        path = self._instruction_path(instruction_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(path, payload)
        return path

    def read_instruction(self, instruction_id: str) -> dict[str, Any] | None:
        payload = read_json_file(self._instruction_path(instruction_id), None)
        return payload if isinstance(payload, dict) else None

    def write_report(self, artifact_id: str, payload: dict[str, Any]) -> Path:
        path = self._resolve(
            "_instructions",
            f"{self._check_component(artifact_id, 'artifact_id')}.report.json",
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(path, payload)
        return path

    def read_report(self, artifact_id: str) -> dict[str, Any] | None:
        path = self._resolve(
            "_instructions",
            f"{self._check_component(artifact_id, 'artifact_id')}.report.json",
        )
        payload = read_json_file(path, None)
        return payload if isinstance(payload, dict) else None

    # -- diagnostics -----------------------------------------------------

    def dump_debug(self) -> dict[str, Any]:
        return {
            "root": str(self.root),
            "revisions": (
                sorted(path.name for path in self.revisions_dir.glob("*"))
                if self.revisions_dir.is_dir()
                else []
            ),
            "instructions": (
                sorted(path.name for path in self.instructions_dir.glob("*"))
                if self.instructions_dir.is_dir()
                else []
            ),
        }


def read_json_text(path: Path) -> dict[str, Any] | None:
    """Small helper for callers that store JSON as text."""

    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None