"""Tool registry and the shared tool-call context."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Callable

from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.agent.errors import AgentToolError
from app.core.exceptions import EditingError
from app.agent.models import DirectorJob, DirectorSession
from app.agent.store import AgentStore
from app.editing.drafts import DraftSession
from app.editing.schema import EditingDocument
from app.editing.service import EditingService
from app.models.project import Project

ToolHandler = Callable[["AgentContext", dict[str, Any]], dict[str, Any]]

logger = logging.getLogger(__name__)


@dataclass
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]
    handler: ToolHandler
    category: str = "read"
    stage: list[str] = field(default_factory=list)

    def prompt_line(self) -> str:
        return f"- {self.name}: {self.description}"


@dataclass
class AgentContext:
    db: Session
    project: Project
    editing_service: EditingService
    analysis_service: Any
    retrieval_service: Any
    store: AgentStore
    session: DirectorSession
    job: DirectorJob
    document: EditingDocument
    asset_importer: Any = None
    tts_service: Any = None
    draft: DraftSession | None = None
    sequence_id: str | None = None
    selection: dict[str, Any] = field(default_factory=dict)
    playhead_ms: int | None = None
    stage: str = "first_cut"
    mode_hint: str | None = None
    summary: dict[str, Any] = field(default_factory=dict)

    def current_document(self) -> EditingDocument:
        return self.draft.document if self.draft is not None else self.document

    def current_sequence(self):
        document = self.current_document()
        if not document.sequences:
            return None
        if self.sequence_id:
            for sequence in document.sequences:
                if sequence.id == self.sequence_id:
                    return sequence
        if self.draft is not None:
            for sequence in document.sequences:
                if sequence.id == self.draft.sequence_id:
                    return sequence
        return document.sequences[0]

    def require_draft(self) -> DraftSession:
        if self.draft is None:
            raise AgentToolError(
                "该工具只能作用于草稿",
                code="AGENT_DRAFT_REQUIRED",
                retryable=False,
            )
        return self.draft


class Toolbox:
    def __init__(self) -> None:
        self._specs: dict[str, ToolSpec] = {}

    def register(self, spec: ToolSpec) -> "Toolbox":
        self._specs[spec.name] = spec
        return self

    def get(self, name: str) -> ToolSpec | None:
        return self._specs.get(name)

    def names(self) -> list[str]:
        return list(self._specs)

    def specs(self) -> list[ToolSpec]:
        return list(self._specs.values())

    def prompt_text(self) -> str:
        return "\n".join(spec.prompt_line() for spec in self._specs.values())

    def descriptions(self) -> dict[str, Any]:
        return {
            spec.name: {
                "description": spec.description,
                "parameters": spec.parameters,
                "category": spec.category,
                "stage": spec.stage,
            }
            for spec in self._specs.values()
        }

    def call(
        self, name: str, arguments: dict[str, Any], ctx: AgentContext
    ) -> dict[str, Any]:
        original_name = name
        spec = self._specs.get(name)
        if spec is None:
            # Models often call an operation name directly (``update_item``)
            # instead of wrapping it in run_operation. Auto-route known
            # operations so a small protocol mistake does not fail the turn.
            runner = self._specs.get("run_operation")
            if runner is not None and _is_known_operation(name):
                spec = runner
                arguments = {
                    "name": original_name,
                    "params": arguments or {},
                }
                name = "run_operation"
            else:
                error = AgentToolError(
                    f"未知工具：{original_name}",
                    code="AGENT_TOOL_NOT_FOUND",
                    hint=(
                        "先用 list_operations / read_capabilities 查看可用能力；"
                        "写操作要用 execute_operations 或 run_operation"
                    ),
                    retryable=True,
                )
                return error.to_tool_result(original_name)
        try:
            result = spec.handler(ctx, arguments or {})
        except AgentToolError as exc:
            return exc.to_tool_result(name)
        except EditingError as exc:
            code = getattr(exc, "code", "AGENT_EDITING_ERROR")
            hint = "按 issues 修正参数或目标后重试"
            details = getattr(exc, "details", None) or {}
            to_detail = getattr(exc, "to_detail", None)
            if callable(to_detail):
                details = {**details, **to_detail()}
            if code == "EDITING_SOURCE_RANGE_EXCEEDED":
                hint = (
                    "source_in_ms / source_out_ms 超出素材时长。"
                    "先看 details.asset_duration_ms，把入点/出点收进 "
                    "0–asset_duration_ms，或换一个更长的素材；"
                    "不要重复提交同一个越界区间。"
                )
            if code == "EDITING_ITEM_OVERLAP":
                hint = (
                    "目标轨道该时间段已有片段：换时间或换轨道；"
                    "字幕/标题可省略 track_id 自动新建字幕轨；"
                    "BGM/SFX 不要叠在 A1 原声轨，可省略 track_id 让系统"
                    "自动找空轨/建新轨，或先 add_track。"
                    "如果这是一次批量事务，注意每个操作都会立即校验："
                    "先移动/修剪冲突片段腾出空间，再延长或移动当前片段。"
                )
            error = AgentToolError(
                getattr(exc, "message", None) or str(exc),
                code=code,
                issues=list(getattr(exc, "issues", []) or []),
                hint=hint,
                details=details,
            )
            return error.to_tool_result(name)
        except ValidationError as exc:
            messages = [
                f"{'.'.join(str(part) for part in error.get('loc', ()))}: "
                f"{error.get('msg')}"
                for error in exc.errors()
            ]
            error = AgentToolError(
                "工具参数校验失败：" + "；".join(messages),
                code="AGENT_TOOL_INVALID_ARGUMENT",
            )
            return error.to_tool_result(name)
        except Exception as exc:  # a tool bug must not kill the turn
            logger.exception("Tool %s crashed", name)
            error = AgentToolError(
                f"工具执行失败：{type(exc).__name__}: {exc}",
                code="AGENT_TOOL_INTERNAL",
                retryable=False,
            )
            return error.to_tool_result(name)
        return result


def _is_known_operation(name: str) -> bool:
    try:
        from app.agent.operation_registry import operation_registry

        return operation_registry.get(name) is not None
    except Exception:
        return False


def ok(
    tool: str,
    summary: str,
    data: dict[str, Any] | None = None,
    *,
    warnings: list[str] | None = None,
    next_hint: str | None = None,
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "ok": True,
        "tool": tool,
        "summary": summary,
        "data": data or {},
    }
    if warnings:
        result["warnings"] = warnings
    if next_hint:
        result["next_hint"] = next_hint
    return result


def compact_lines(lines: list[str], limit: int) -> tuple[list[str], int]:
    if limit <= 0 or len(lines) <= limit:
        return lines, 0
    return lines[:limit], len(lines) - limit
