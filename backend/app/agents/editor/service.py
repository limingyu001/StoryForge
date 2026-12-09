"""Editing-agent service behind ``EditingAgentPort``.

v1 supports deterministic detail edits (subtitle text/style, color, existing
transition replacement) through the tool executor. Storyboard revisions and
fully semantic instructions remain unsupported until the agent orchestration
layer exists.
"""

from __future__ import annotations

from typing import Any

from app.agents.director.revision_contracts import (
    DetailEditInstruction,
    DirectorArtifact,
    StoryboardRevision,
    artifact_id,
)
from app.agents.editor.contracts import (
    AppliedOperation,
    ApplyReport,
    Deviation,
    DryRunResult,
    EditingAgentCapabilities,
    ShotListDiff,
)
from app.agents.editor.orchestration.budget import RunBudget
from app.agents.editor.orchestration.orchestrator import (
    EditingAgentOrchestrator,
)
from app.agents.editor.tools.executor import ToolExecutor
from app.editing.service import EditingService
from app.editing.time import utc_now_iso
from app.models.project import Project


def _apply_mode_supported(artifact: DirectorArtifact) -> str | None:
    """v1 only executes atomic plans; ``best_effort`` is a silent-partial trap."""

    if artifact.apply.mode != "atomic":
        return (
            f"v1 只支持 atomic 应用策略，不支持 {artifact.apply.mode}；"
            "请拆成明确的原子指令"
        )
    return None


class EditingAgentService:
    def __init__(
        self,
        *,
        editing_service: EditingService,
        render_service: Any | None = None,
        session_factory=None,
        llm=None,
        orchestrator: EditingAgentOrchestrator | None = None,
        max_llm_attempts: int = 2,
        budget: RunBudget | None = None,
        max_repair_attempts: int = 1,
        max_transaction_retries: int = 1,
        max_affected_shots: int = 150,
    ) -> None:
        self.editing_service = editing_service
        self.render_service = render_service
        self.session_factory = session_factory
        self.orchestrator = orchestrator or EditingAgentOrchestrator(
            llm=llm,
            max_llm_attempts=max_llm_attempts,
            budget=budget,
            max_repair_attempts=max_repair_attempts,
            max_transaction_retries=max_transaction_retries,
            max_affected_shots=max_affected_shots,
        )

    def capabilities(self) -> EditingAgentCapabilities:
        return EditingAgentCapabilities.default()

    def dry_run(
        self,
        artifact: DirectorArtifact,
        *,
        editing_revision: int,
    ) -> DryRunResult:
        supported = _apply_mode_supported(artifact)
        if supported is not None:
            return DryRunResult(
                artifact_id=artifact_id(artifact),
                shot_list_changed=False,
                conflicts=[supported],
                warnings=[supported],
            )
        if artifact.kind == "detail_edit":
            result = self._execute(artifact, editing_revision, dry_run=True)
        else:
            result = self._execute_storyboard(
                artifact, editing_revision, dry_run=True
            )
        return self._dry_run_result(artifact, result)

    def apply(
        self,
        artifact: DirectorArtifact,
        *,
        editing_revision: int,
    ) -> ApplyReport:
        unsupported = _apply_mode_supported(artifact)
        if unsupported is not None:
            return ApplyReport(
                artifact_id=artifact_id(artifact),
                status="unsupported",
                base_revision=editing_revision,
                new_revision=editing_revision,
                interpreted_as=unsupported,
                warnings=[unsupported],
            )
        if artifact.kind == "detail_edit":
            result = self._execute(artifact, editing_revision, dry_run=False)
        else:
            result = self._execute_storyboard(
                artifact, editing_revision, dry_run=False
            )
        return self._apply_report(artifact, editing_revision, result)

    # --- internals -------------------------------------------------------

    def _execute(
        self,
        artifact: DetailEditInstruction,
        editing_revision: int,
        *,
        dry_run: bool,
    ) -> dict[str, Any]:
        if self.session_factory is None:
            return {
                "ok": False,
                "error": {
                    "code": "AGENT_UNAVAILABLE",
                    "message": "剪辑 Agent 没有数据库会话",
                },
            }
        try:
            with self.session_factory() as db:
                project = db.get(Project, artifact.project_id)
                if project is None:
                    return {
                        "ok": False,
                        "error": {
                            "code": "NOT_FOUND",
                            "message": "项目不存在",
                        },
                    }
                loaded = self.editing_service.ensure_document(db, project)
                # ``meta.revision`` is the session baseline checked against
                # ``artifact.base.editing_revision``; ``sequence.revision`` is
                # the optimistic lock passed to the transaction layer. Keep
                # the two separate.
                meta_revision = loaded.document.meta.revision
                sequence = loaded.document.sequences[0]
                # Idempotency identity never contains a revision: after a
                # successful apply both revisions move on, and a retried
                # response must replay instead of writing the same new items
                # again.
                idempotency_key = f"director:{artifact.instruction_id}"
                if not dry_run:
                    replay = self.editing_service.idempotency.lookup(
                        artifact.project_id, idempotency_key
                    )
                    if replay is not None:
                        stored = replay.get("result") or {}
                        return {
                            "ok": True,
                            "tool": "apply_detail_instruction",
                            "result": {
                                "status": "applied",
                                "revision": replay.get("revision", meta_revision),
                                "created_item_ids": list(
                                    stored.get("created_item_ids", [])
                                ),
                                "updated_item_ids": list(
                                    stored.get("updated_item_ids", [])
                                ),
                                "deleted_item_ids": list(
                                    stored.get("deleted_item_ids", [])
                                ),
                                "idempotent_replay": True,
                                "warnings": [],
                            },
                        }
                if (
                    artifact.base.editing_revision
                    and artifact.base.editing_revision != meta_revision
                ):
                    return {
                        "ok": False,
                        "error": {
                            "code": "REVISION_CONFLICT",
                            "message": "时间线基线已变化，请重新生成修改",
                            "details": {
                                "expected": artifact.base.editing_revision,
                                "current": meta_revision,
                                "sequence_revision": sequence.revision,
                            },
                        },
                    }
                executor = ToolExecutor(
                    db=db,
                    project=project,
                    editing_service=self.editing_service,
                    render_service=self.render_service,
                    session_id=artifact.session_id,
                )
                outcome = self.orchestrator.run_detail(
                    artifact,
                    executor,
                    dry_run=dry_run,
                    idempotency_key=idempotency_key,
                )
                return {
                    "ok": True,
                    "tool": "edit_detail",
                    "result": outcome.payload,
                }
        except Exception as exc:  # noqa: BLE001 - port boundary
            return {
                "ok": False,
                "error": {
                    "code": "AGENT_ERROR",
                    "message": str(exc) or exc.__class__.__name__,
                    "retryable": False,
                },
            }

    def _execute_storyboard(
        self,
        artifact: DirectorArtifact,
        editing_revision: int,
        *,
        dry_run: bool,
    ) -> dict[str, Any]:
        if self.session_factory is None:
            return {
                "ok": False,
                "error": {
                    "code": "AGENT_UNAVAILABLE",
                    "message": "剪辑 Agent 没有数据库会话",
                },
            }
        if artifact.kind != "storyboard_revision":
            return {
                "ok": False,
                "error": {
                    "code": "UNSUPPORTED_CAPABILITY",
                    "message": "首剪路径只处理 storyboard_revision",
                },
            }
        storyboard: StoryboardRevision = artifact
        try:
            with self.session_factory() as db:
                project = db.get(Project, storyboard.project_id)
                if project is None:
                    return {
                        "ok": False,
                        "error": {"code": "NOT_FOUND", "message": "项目不存在"},
                    }
                loaded = self.editing_service.ensure_document(db, project)
                meta_revision = loaded.document.meta.revision
                sequence = (
                    loaded.document.sequences[0]
                    if loaded.document.sequences
                    else None
                )
                idempotency_key = f"director:{artifact_id(storyboard)}"
                if not dry_run:
                    replay = self.editing_service.idempotency.lookup(
                        storyboard.project_id, idempotency_key
                    )
                    if replay is not None:
                        binding = (
                            loaded.document.extensions.get("director")
                            if loaded.document.extensions
                            else None
                        )
                        shot_map = (
                            binding.get("shot_map", {})
                            if isinstance(binding, dict)
                            else {}
                        )
                        stored = replay.get("result") or {}
                        shot_keys = sorted(shot_map)
                        return {
                            "ok": True,
                            "tool": "storyboard_revision",
                            "result": {
                                "status": "applied",
                                "path": "first_cut",
                                "interpreted_as": "重放已应用的首剪",
                                "revision": replay.get(
                                    "revision", meta_revision
                                ),
                                "sequence_revision": (
                                    sequence.revision
                                    if sequence is not None
                                    else None
                                ),
                                "created_item_ids": list(
                                    stored.get("created_item_ids", [])
                                ),
                                "updated_item_ids": [],
                                "deleted_item_ids": [],
                                "shot_keys": shot_keys,
                                "applied_operations": [
                                    {
                                        "type": "assemble_first_cut",
                                        "target_item_ids": list(
                                            stored.get("created_item_ids", [])
                                        ),
                                        "target_shot_keys": shot_keys,
                                        "summary": "重放已应用的首剪",
                                    }
                                ],
                                "shot_list_changed": True,
                                "shot_list_diff": {
                                    "added": shot_keys,
                                    "removed": [],
                                    "reordered": [],
                                    "source_changed": [],
                                },
                                "warnings": [],
                                "conflicts": [],
                                "deviations": [],
                                "issues": [],
                                "total_duration_ms": 0,
                                "idempotent_replay": True,
                            },
                        }
                if (
                    storyboard.base.editing_revision
                    and storyboard.base.editing_revision != meta_revision
                ):
                    return {
                        "ok": False,
                        "error": {
                            "code": "REVISION_CONFLICT",
                            "message": "时间线基线已变化，请重新生成修改",
                            "details": {
                                "expected": storyboard.base.editing_revision,
                                "current": meta_revision,
                            },
                        },
                    }
                executor = ToolExecutor(
                    db=db,
                    project=project,
                    editing_service=self.editing_service,
                    render_service=self.render_service,
                    session_id=storyboard.session_id,
                )
                outcome = self.orchestrator.run_storyboard(
                    storyboard,
                    executor,
                    dry_run=dry_run,
                    idempotency_key=idempotency_key,
                )
                return {
                    "ok": True,
                    "tool": "storyboard_revision",
                    "result": outcome.payload,
                }
        except Exception as exc:  # noqa: BLE001 - port boundary
            return {
                "ok": False,
                "error": {
                    "code": "AGENT_ERROR",
                    "message": str(exc) or exc.__class__.__name__,
                    "retryable": False,
                },
            }

    def _dry_run_result(
        self, artifact: DirectorArtifact, result: dict[str, Any]
    ) -> DryRunResult:
        if not result.get("ok"):
            error = result.get("error") or {}
            return DryRunResult(
                artifact_id=artifact_id(artifact),
                shot_list_changed=False,
                conflicts=[error.get("message", "指令预演失败")],
                warnings=[error.get("message", "")] if error.get("message") else [],
            )
        payload = result.get("result") or {}
        status = payload.get("status", "")
        warnings = list(payload.get("warnings", []))
        estimated = list(payload.get("estimated_changes") or [])
        if not estimated:
            estimated = [
                {
                    "interpreted_as": payload.get("interpreted_as", ""),
                    "status": status,
                }
            ]
        conflicts = list(payload.get("conflicts") or payload.get("issues") or [])
        if status in {
            "unsupported",
            "needs_clarification",
            "conflict",
            "rejected",
            "failed",
        }:
            message = (
                payload.get("message")
                or payload.get("interpreted_as")
                or "指令预演失败"
            )
            if message and message not in conflicts:
                conflicts.append(message)
            if message and message not in warnings:
                warnings.append(message)
        return DryRunResult(
            artifact_id=artifact_id(artifact),
            shot_list_changed=bool(payload.get("shot_list_changed", False)),
            shot_list_diff=ShotListDiff(**(payload.get("shot_list_diff") or {})),
            estimated_changes=estimated,
            total_duration_ms=int(payload.get("total_duration_ms") or 0),
            conflicts=conflicts,
            warnings=warnings,
        )

    def _apply_report(
        self,
        artifact: DirectorArtifact,
        editing_revision: int,
        result: dict[str, Any],
    ) -> ApplyReport:
        if not result.get("ok"):
            error = result.get("error") or {}
            code = error.get("code", "AGENT_ERROR")
            if code in {
                "REVISION_CONFLICT",
                "PROJECT_BUSY",
                "LOCKED",
                "USER_EDIT_PROTECTED",
            }:
                status = "conflict"
            elif code in {"NOT_FOUND", "SHOT_NOT_BOUND"}:
                status = "needs_clarification"
            elif code in {
                "VALIDATION_FAILED",
                "INVALID_ARGUMENTS",
            }:
                status = "rejected"
            elif code in {
                "TOOL_NOT_FOUND",
                "UNSUPPORTED_CAPABILITY",
                "NO_TARGETS",
                "CONTENT_REQUIRED",
                "STYLE_REQUIRED",
                "EFFECT_REQUIRED",
                "TRANSITION_REQUIRED",
                "NO_TRANSITION_AT_TARGET",
                "UNSUPPORTED_CATEGORY",
                "NO_OPERATION",
            }:
                status = "unsupported"
            else:
                status = "failed"
            message = error.get("message", "指令执行失败")
            return ApplyReport(
                artifact_id=artifact_id(artifact),
                status=status,
                base_revision=editing_revision,
                new_revision=error.get("details", {}).get(
                    "current", editing_revision
                ),
                interpreted_as=message,
                conflicts=[message],
                warnings=[message],
            )

        payload = result.get("result") or {}
        status = payload.get("status", "")
        shot_list_diff = ShotListDiff(**(payload.get("shot_list_diff") or {}))
        deviations = [
            Deviation(**entry) for entry in payload.get("deviations", [])
        ]
        if status in {
            "unsupported",
            "needs_clarification",
            "conflict",
            "rejected",
            "failed",
        }:
            message = (
                payload.get("message")
                or payload.get("interpreted_as")
                or "指令执行失败"
            )
            warnings = list(payload.get("warnings", []))
            if message and message not in warnings:
                warnings.append(message)
            conflicts = list(payload.get("conflicts", []))
            if status == "conflict" and message not in conflicts:
                conflicts.append(message)
            return ApplyReport(
                artifact_id=artifact_id(artifact),
                status=status,
                base_revision=editing_revision,
                new_revision=payload.get("revision", editing_revision),
                interpreted_as=message,
                shot_list_changed=bool(payload.get("shot_list_changed", False)),
                shot_list_diff=shot_list_diff,
                deviations=deviations,
                conflicts=conflicts,
                warnings=warnings,
                total_duration_ms=int(payload.get("total_duration_ms") or 0),
                applied_at=utc_now_iso(),
            )

        updated_ids = list(payload.get("updated_item_ids", []))
        created_ids = list(payload.get("created_item_ids", []))
        shot_keys = list(payload.get("shot_keys", []))
        applied_entries = list(payload.get("applied_operations") or [])
        if applied_entries:
            applied_operations = [
                AppliedOperation(**entry) for entry in applied_entries
            ]
        else:
            applied_operations = [
                AppliedOperation(
                    type=artifact.intent.category,
                    target_item_ids=[*created_ids, *updated_ids],
                    target_shot_keys=shot_keys,
                    summary=payload.get("interpreted_as", ""),
                )
            ]
        return ApplyReport(
            artifact_id=artifact_id(artifact),
            status="applied",
            base_revision=editing_revision,
            new_revision=payload.get("revision", editing_revision),
            interpreted_as=payload.get("interpreted_as", ""),
            applied_operations=applied_operations,
            shot_list_changed=bool(payload.get("shot_list_changed", False)),
            shot_list_diff=shot_list_diff,
            deviations=deviations,
            conflicts=list(payload.get("conflicts", [])),
            warnings=list(payload.get("warnings", [])),
            total_duration_ms=int(payload.get("total_duration_ms") or 0),
            undo_version_id=payload.get("undo_version_id"),
            applied_at=utc_now_iso(),
        )