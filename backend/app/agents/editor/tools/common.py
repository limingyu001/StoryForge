"""Shared tool runtime types for the editing agent."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Literal

from pydantic import BaseModel, Field

from app.core.exceptions import (
    EditingEffectUnsupportedError,
    EditingError,
    EditingItemOverlapError,
    EditingKeyframesNotSupportedError,
    EditingLinkedGroupInvalidError,
    EditingNotFoundError,
    EditingProjectBusyError,
    EditingRevisionConflictError,
    EditingSequenceLockedError,
    EditingTimelineNotEmptyError,
    EditingSourceRangeError,
    EditingTimeRangeError,
    EditingTrackLockedError,
    EditingTransitionInvalidCutError,
    EditingValidationError,
)
from app.editing.service import EditingService
from app.models.project import Project


@dataclass
class ToolContext:
    db: Any
    project: Project
    editing_service: EditingService
    render_service: Any | None = None
    session_id: str | None = None
    # Optional brief-mode dependencies. Legacy tools ignore them; retrieval
    # tools degrade to a structured "not configured" payload when absent.
    retrieval_service: Any | None = None
    asset_catalog: Any | None = None
    asset_importer: Any | None = None

    @property
    def storage(self):
        return self.editing_service.storage


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    input_model: type[BaseModel]
    handler: Callable[[ToolContext, Any], Any]
    read_only: bool = False
    requires_confirmation: bool = False
    cost: Literal["low", "medium", "high"] = "low"

    def llm_schema(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "parameters": self.input_model.model_json_schema(),
            "read_only": self.read_only,
            "requires_confirmation": self.requires_confirmation,
            "cost": self.cost,
        }


class ToolRegistry:
    def __init__(self) -> None:
        self._specs: dict[str, ToolSpec] = {}

    def register(self, spec: ToolSpec) -> None:
        if spec.name in self._specs:
            raise ValueError(f"工具已注册：{spec.name}")
        self._specs[spec.name] = spec

    def get(self, name: str) -> ToolSpec | None:
        return self._specs.get(name)

    def list_specs(self) -> list[ToolSpec]:
        return list(self._specs.values())

    def llm_schemas(self) -> list[dict[str, Any]]:
        return [spec.llm_schema() for spec in self._specs.values()]


class ToolErrorPayload(BaseModel):
    code: str
    message: str
    issues: list[str] = Field(default_factory=list)
    hint: str | None = None
    retryable: bool = False
    details: dict[str, Any] = Field(default_factory=dict)


class ToolResponse(BaseModel):
    ok: bool
    tool: str
    result: Any | None = None
    error: ToolErrorPayload | None = None


def ok_response(tool: str, result: Any) -> ToolResponse:
    if isinstance(result, BaseModel):
        result = result.model_dump(mode="json")
    return ToolResponse(ok=True, tool=tool, result=result)


def error_response(
    tool: str,
    *,
    code: str,
    message: str,
    issues: list[str] | None = None,
    hint: str | None = None,
    retryable: bool = False,
    details: dict[str, Any] | None = None,
) -> ToolResponse:
    return ToolResponse(
        ok=False,
        tool=tool,
        error=ToolErrorPayload(
            code=code,
            message=message,
            issues=list(issues or []),
            hint=hint,
            retryable=retryable,
            details=dict(details or {}),
        ),
    )


_ERROR_CODES: tuple[tuple[type[EditingError], str], ...] = (
    (EditingRevisionConflictError, "REVISION_CONFLICT"),
    (EditingTimelineNotEmptyError, "TIMELINE_NOT_EMPTY"),
    (EditingItemOverlapError, "ITEM_OVERLAP"),
    (EditingSourceRangeError, "SOURCE_RANGE_INVALID"),
    (EditingTimeRangeError, "TIME_RANGE_INVALID"),
    (EditingTransitionInvalidCutError, "TRANSITION_INVALID"),
    (EditingEffectUnsupportedError, "UNSUPPORTED_CAPABILITY"),
    (EditingKeyframesNotSupportedError, "UNSUPPORTED_CAPABILITY"),
    (EditingLinkedGroupInvalidError, "VALIDATION_FAILED"),
    (EditingSequenceLockedError, "LOCKED"),
    (EditingTrackLockedError, "LOCKED"),
    (EditingValidationError, "VALIDATION_FAILED"),
    (EditingNotFoundError, "NOT_FOUND"),
    (EditingProjectBusyError, "PROJECT_BUSY"),
)


def error_from_exception(tool: str, exc: Exception) -> ToolResponse:
    if not isinstance(exc, EditingError):
        return error_response(
            tool,
            code="TOOL_ERROR",
            message=str(exc) or exc.__class__.__name__,
        )

    code = "EDITING_ERROR"
    for exception_type, candidate in _ERROR_CODES:
        if isinstance(exc, exception_type):
            code = candidate
            break

    issues = list(getattr(exc, "issues", []) or [])
    details = {}
    try:
        details = dict(exc.to_detail())
    except Exception:  # pragma: no cover - defensive
        details = {}
    retryable = code in {"REVISION_CONFLICT", "PROJECT_BUSY", "LOCKED"}
    hints = {
        "REVISION_CONFLICT": "重新读取时间线后重试",
        "ITEM_OVERLAP": "调整片段起点或目标轨道",
        "SOURCE_RANGE_INVALID": "检查素材入出点是否在素材时长内",
        "TIME_RANGE_INVALID": "检查片段/转场时长",
        "TRANSITION_INVALID": "检查转场两端是否同轨首尾相接，或缩短转场",
        "LOCKED": "先解锁序列或轨道",
        "NOT_FOUND": "刷新工程上下文后重试",
        "PROJECT_BUSY": "稍后重试",
        "TIMELINE_NOT_EMPTY": "确认要替换现有时间线后显式设置 allow_replace=true",
    }
    return error_response(
        tool,
        code=code,
        message=exc.message,
        issues=issues,
        hint=hints.get(code),
        retryable=retryable,
        details=details,
    )