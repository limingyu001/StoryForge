"""Iterative, tool-using editing agent for brief mode.

Protocol (provider-agnostic JSON; no reliance on native tool calling)::

    {"action": "tool", "tool": "search_material", "args": {...}}
    {"action": "proposal", "proposal": {...}}
    {"action": "clarification", "question": "..."}
    {"action": "unsupported", "missing_capabilities": ["..."]}

The loop never writes to a project. It gathers observations, builds an
:class:`EditProposal`, and optionally hands it to a ``proposal_checker`` that
Phase 3 implements as compile + dry-run + candidate inspection. A rejected
proposal's issues are fed back as the next repair hint within the same budget.

Design reference: ``docs/editing-agent-agentic-redesign.md`` §6.2.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from typing import Annotated, Any, Callable, Literal, Union

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    TypeAdapter,
    ValidationError,
)

from app.agents.editor.brief.budget import BriefBudget
from app.agents.editor.brief.contracts import (
    EditProposal,
    StorylineBrief,
    parse_edit_proposal,
)
from app.agents.editor.brief.prompts import build_brief_agent_prompt
from app.agents.editor.orchestration.budget import (
    BudgetedEditPlanLLM,
    BudgetExceeded,
)
from app.agents.editor.orchestration.interpreter import extract_json_object
from app.agents.editor.orchestration.llm import EditPlanLLM

# Tools the loop may call. Everything that writes or renders is deliberately
# absent: writes only happen after the user confirms a proposal.
BRIEF_READ_TOOL_NAMES = frozenset(
    {
        "get_project_brief",
        "read_timeline",
        "read_item",
        "read_binding",
        "list_capabilities",
        "list_text_styles",
        "list_transcripts",
        "search_material",
        "search_transcripts",
        "list_media_segments",
        "read_material_segment",
        "list_assets",
        "search_library_assets",
    }
)
SEARCH_TOOL_NAMES = frozenset(
    {"search_material", "search_transcripts", "search_library_assets"}
)

_MAX_OBSERVATION_CHARS = 3_500


# ---------------------------------------------------------------------------
# Model decisions
# ---------------------------------------------------------------------------


class _Decision(BaseModel):
    # Extra keys are ignored so a model that adds ``reason`` is not punished,
    # but the action-specific fields are still validated.
    model_config = ConfigDict(extra="ignore")


class ToolDecision(_Decision):
    action: Literal["tool"] = "tool"
    tool: str = Field(min_length=1, max_length=80)
    args: dict[str, Any] = Field(default_factory=dict)


class ProposalDecision(_Decision):
    action: Literal["proposal"] = "proposal"
    proposal: dict[str, Any]


class ClarificationDecision(_Decision):
    action: Literal["clarification"] = "clarification"
    question: str = Field(min_length=1, max_length=2000)


class UnsupportedDecision(_Decision):
    action: Literal["unsupported"] = "unsupported"
    missing_capabilities: list[str] = Field(default_factory=list)


Decision = Annotated[
    Union[
        ToolDecision,
        ProposalDecision,
        ClarificationDecision,
        UnsupportedDecision,
    ],
    Field(discriminator="action"),
]

_DECISION_ADAPTER = TypeAdapter(Decision)


# ---------------------------------------------------------------------------
# Proposal checker (Phase 3 hook)
# ---------------------------------------------------------------------------


@dataclass
class ProposalCheck:
    ok: bool
    issues: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    candidate_id: str | None = None
    payload: dict[str, Any] = field(default_factory=dict)


ProposalChecker = Callable[[EditProposal, list[dict[str, Any]]], ProposalCheck]


# ---------------------------------------------------------------------------
# Result
# ---------------------------------------------------------------------------


Outcome = Literal["proposal", "clarification", "unsupported", "failed"]


@dataclass
class BriefLoopResult:
    outcome: Outcome
    proposal: EditProposal | None = None
    question: str = ""
    missing_capabilities: list[str] = field(default_factory=list)
    message: str = ""
    observations: list[dict[str, Any]] = field(default_factory=list)
    state_history: list[str] = field(default_factory=list)
    budget: dict[str, Any] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    raw_text: str = ""
    proposal_check: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.outcome != "failed"

    def payload(self) -> dict[str, Any]:
        return {
            "status": self.outcome,
            "outcome": self.outcome,
            "message": self.message,
            "proposal": (
                self.proposal.model_dump(mode="json")
                if self.proposal is not None
                else None
            ),
            "clarification_question": self.question or None,
            "missing_capabilities": list(self.missing_capabilities),
            "observations": list(self.observations),
            "state_history": list(self.state_history),
            "budget": dict(self.budget),
            "errors": list(self.errors),
            "raw_text": self.raw_text,
            "proposal_check": dict(self.proposal_check),
        }


class BriefLoopState:
    RECEIVING = "receiving"
    LOADING_BRIEF = "load_brief"
    PLANNING = "planning"
    TOOL_CALLS = "tool_calls"
    PROPOSAL = "proposal"
    AWAITING_APPROVAL = "awaiting_approval"
    CLARIFICATION = "clarification"
    UNSUPPORTED = "unsupported"
    BUDGET_EXHAUSTED = "budget_exhausted"
    FAILED = "failed"


# ---------------------------------------------------------------------------
# Loop
# ---------------------------------------------------------------------------


class BriefAgentLoop:
    def __init__(
        self,
        llm: EditPlanLLM,
        *,
        budget: BriefBudget | None = None,
        proposal_checker: ProposalChecker | None = None,
        max_prompt_chars: int = 24_000,
        max_decision_errors: int = 2,
        max_model_errors: int = 2,
        read_tools: frozenset[str] | None = None,
    ) -> None:
        self.llm = llm
        self.budget_template = budget or BriefBudget()
        self.proposal_checker = proposal_checker
        self.max_prompt_chars = max_prompt_chars
        self.max_decision_errors = max(0, max_decision_errors)
        self.max_model_errors = max(1, max_model_errors)
        self.read_tools = read_tools or BRIEF_READ_TOOL_NAMES

    def run(
        self,
        brief: StorylineBrief,
        executor,
        *,
        seed_observations: list[dict[str, Any]] | None = None,
    ) -> BriefLoopResult:
        state: list[str] = [BriefLoopState.RECEIVING]
        budget = self.budget_template.fresh()
        budget.start()
        observations: list[dict[str, Any]] = []
        errors: list[str] = []
        try:
            return self._run(
                brief,
                executor,
                budget=budget,
                state=state,
                observations=observations,
                errors=errors,
                seed_observations=seed_observations,
            )
        except BudgetExceeded as exc:
            state.append(BriefLoopState.BUDGET_EXHAUSTED)
            return BriefLoopResult(
                outcome="failed",
                message=f"预算耗尽：{exc.message}",
                observations=observations,
                state_history=list(state),
                budget=budget.snapshot(),
                errors=errors,
            )
        except Exception as exc:  # noqa: BLE001 - loop boundary
            state.append(BriefLoopState.FAILED)
            errors.append(f"Agent 循环异常：{exc}")
            return BriefLoopResult(
                outcome="failed",
                message=f"Agent 循环异常：{exc}",
                observations=observations,
                state_history=list(state),
                budget=budget.snapshot(),
                errors=errors,
            )

    # -- pipeline ---------------------------------------------------------

    def _run(
        self,
        brief: StorylineBrief,
        executor,
        *,
        budget: BriefBudget,
        state: list[str],
        observations: list[dict[str, Any]],
        errors: list[str],
        seed_observations: list[dict[str, Any]] | None = None,
    ) -> BriefLoopResult:
        if brief.project_id != executor.project.id:
            state.append(BriefLoopState.FAILED)
            return self._failed(
                "brief 不属于当前项目", budget, state, observations, errors
            )

        state.append(BriefLoopState.LOADING_BRIEF)
        project_response = executor.execute("get_project_brief", {})
        if not project_response.get("ok"):
            error = project_response.get("error") or {}
            state.append(BriefLoopState.FAILED)
            return self._failed(
                error.get("message") or "读取工程摘要失败",
                budget,
                state,
                observations,
                errors,
            )
        project_brief = dict(project_response.get("result") or {})
        warnings = project_brief.get("warnings")
        if isinstance(warnings, list) and len(warnings) > 10:
            project_brief["warnings"] = [
                *warnings[:10],
                f"…另有 {len(warnings) - 10} 条警告",
            ]
        observations.append(
            {
                "step": 0,
                "tool": "get_project_brief",
                "ok": True,
                "result": project_brief,
            }
        )
        for seed in seed_observations or []:
            observations.append(seed)

        tools = [
            schema
            for schema in executor.schemas()
            if schema.get("name") in self.read_tools
        ]
        if not tools:
            state.append(BriefLoopState.FAILED)
            return self._failed(
                "剪辑 Agent 没有可用的只读工具",
                budget,
                state,
                observations,
                errors,
            )

        budgeted_llm = BudgetedEditPlanLLM(self.llm, budget)
        repair_error: str | None = None
        decision_errors = 0
        model_errors = 0
        raw_text = ""
        max_steps = (
            budget.max_llm_calls
            + self.max_decision_errors
            + self.max_model_errors
            + 2
        )

        for step in range(1, max_steps + 1):
            budget.ensure_wall_clock()
            state.append(BriefLoopState.PLANNING)
            prompt = build_brief_agent_prompt(
                brief,
                project_brief,
                observations,
                tools,
                step=step,
                repair_error=repair_error,
                max_chars=self.max_prompt_chars,
            )
            try:
                llm_result = budgeted_llm.complete(
                    stage="brief_agent",
                    prompt=prompt,
                    context={
                        "brief": brief.model_dump(mode="json"),
                        "project": project_brief,
                        "observations": observations,
                        "step": step,
                        "repair_error": repair_error,
                    },
                )
            except BudgetExceeded:
                raise
            except Exception as exc:  # noqa: BLE001 - model boundary
                model_errors += 1
                message = f"模型调用失败：{exc}"
                errors.append(message)
                repair_error = message
                if model_errors >= self.max_model_errors:
                    state.append(BriefLoopState.FAILED)
                    return self._failed(
                        message,
                        budget,
                        state,
                        observations,
                        errors,
                        raw_text=raw_text,
                    )
                continue

            raw_text = llm_result.text
            payload = extract_json_object(raw_text)
            decision, parse_error = self._parse_decision(payload)
            if decision is None:
                decision_errors += 1
                message = parse_error or "模型输出不是合法的协议 JSON"
                errors.append(message)
                repair_error = message
                if decision_errors > self.max_decision_errors:
                    state.append(BriefLoopState.FAILED)
                    return self._failed(
                        message,
                        budget,
                        state,
                        observations,
                        errors,
                        raw_text=raw_text,
                    )
                continue

            repair_error = None

            if isinstance(decision, ToolDecision):
                if decision.tool not in self.read_tools:
                    decision_errors += 1
                    message = (
                        f"brief 模式不允许调用工具：{decision.tool}；"
                        "只能使用只读工具"
                    )
                    errors.append(message)
                    observations.append(
                        {
                            "step": step,
                            "tool": decision.tool,
                            "ok": False,
                            "error": {
                                "code": "TOOL_NOT_ALLOWED",
                                "message": message,
                            },
                        }
                    )
                    repair_error = message
                    if decision_errors > self.max_decision_errors:
                        state.append(BriefLoopState.FAILED)
                        return self._failed(
                            message,
                            budget,
                            state,
                            observations,
                            errors,
                            raw_text=raw_text,
                        )
                    continue

                budget.ensure_tool()
                budget.record_tool()
                if decision.tool in SEARCH_TOOL_NAMES:
                    budget.ensure_search()
                    budget.record_search()
                response = executor.execute(decision.tool, decision.args)
                observations.append(
                    _observation(step, decision.tool, response)
                )
                state.append(BriefLoopState.TOOL_CALLS)
                continue

            if isinstance(decision, ProposalDecision):
                normalized = _normalize_proposal_payload(
                    decision.proposal,
                    brief=brief,
                    project_brief=project_brief,
                )
                try:
                    proposal = parse_edit_proposal(normalized)
                except ValidationError as exc:
                    decision_errors += 1
                    message = _format_validation_error(exc)
                    errors.append(message)
                    observations.append(
                        {
                            "step": step,
                            "tool": "proposal",
                            "ok": False,
                            "error": {
                                "code": "INVALID_PROPOSAL",
                                "message": message,
                            },
                        }
                    )
                    repair_error = message
                    if decision_errors > self.max_decision_errors:
                        state.append(BriefLoopState.FAILED)
                        return self._failed(
                            message,
                            budget,
                            state,
                            observations,
                            errors,
                            raw_text=raw_text,
                        )
                    continue

                budget.ensure_work(
                    operations=proposal.operation_count,
                    affected_items=proposal.operation_count,
                )

                checker_payload: dict[str, Any] = {}
                if self.proposal_checker is not None:
                    budget.ensure_candidate()
                    budget.record_candidate()
                    check = self.proposal_checker(proposal, observations)
                    checker_payload = {
                        "ok": check.ok,
                        "issues": list(check.issues),
                        "warnings": list(check.warnings),
                        "candidate_id": check.candidate_id,
                        "payload": dict(check.payload),
                    }
                    if not check.ok:
                        decision_errors += 1
                        message = "；".join(check.issues) or "候选时间线校验失败"
                        errors.extend(check.issues)
                        observations.append(
                            {
                                "step": step,
                                "tool": "proposal_check",
                                "ok": False,
                                "error": {
                                    "code": "PROPOSAL_INVALID",
                                    "message": message,
                                    "issues": list(check.issues),
                                },
                            }
                        )
                        repair_error = message
                        if decision_errors > self.max_decision_errors:
                            state.append(BriefLoopState.FAILED)
                            return self._failed(
                                message,
                                budget,
                                state,
                                observations,
                                errors,
                                raw_text=raw_text,
                            )
                        continue

                state.append(BriefLoopState.PROPOSAL)
                state.append(BriefLoopState.AWAITING_APPROVAL)
                message = proposal.summary or "已生成剪辑提案，等待确认"
                return BriefLoopResult(
                    outcome="proposal",
                    proposal=proposal,
                    message=message,
                    observations=observations,
                    state_history=list(state),
                    budget=budget.snapshot(),
                    errors=errors,
                    raw_text=raw_text,
                    proposal_check=checker_payload,
                )

            if isinstance(decision, ClarificationDecision):
                state.append(BriefLoopState.CLARIFICATION)
                return BriefLoopResult(
                    outcome="clarification",
                    question=decision.question,
                    message=decision.question,
                    observations=observations,
                    state_history=list(state),
                    budget=budget.snapshot(),
                    errors=errors,
                    raw_text=raw_text,
                )

            # UnsupportedDecision is the only remaining union member.
            state.append(BriefLoopState.UNSUPPORTED)
            message = "当前能力不支持该请求"
            if decision.missing_capabilities:
                message += "（缺少：" + ", ".join(
                    decision.missing_capabilities
                ) + "）"
            return BriefLoopResult(
                outcome="unsupported",
                missing_capabilities=list(decision.missing_capabilities),
                message=message,
                observations=observations,
                state_history=list(state),
                budget=budget.snapshot(),
                errors=errors,
                raw_text=raw_text,
            )

        state.append(BriefLoopState.BUDGET_EXHAUSTED)
        return self._failed(
            "Agent 循环达到步数上限，未产出提案",
            budget,
            state,
            observations,
            errors,
            raw_text=raw_text,
        )

    # -- helpers ----------------------------------------------------------

    @staticmethod
    def _parse_decision(
        payload: dict[str, Any] | None,
    ) -> tuple[Decision | None, str | None]:
        if payload is None:
            return None, "模型输出不是合法 JSON 对象"
        try:
            return _DECISION_ADAPTER.validate_python(payload), None
        except ValidationError as exc:
            return None, _format_validation_error(exc)

    def _failed(
        self,
        message: str,
        budget: BriefBudget,
        state: list[str],
        observations: list[dict[str, Any]],
        errors: list[str],
        *,
        raw_text: str = "",
    ) -> BriefLoopResult:
        return BriefLoopResult(
            outcome="failed",
            message=message,
            observations=observations,
            state_history=list(state),
            budget=budget.snapshot(),
            errors=errors,
            raw_text=raw_text,
        )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _observation(
    step: int, tool: str, response: dict[str, Any]
) -> dict[str, Any]:
    observation: dict[str, Any] = {
        "step": step,
        "tool": tool,
        "ok": bool(response.get("ok")),
    }
    if response.get("ok"):
        observation["result"] = response.get("result")
    else:
        observation["error"] = response.get("error")
    text = json.dumps(observation, ensure_ascii=False, default=str)
    if len(text) > _MAX_OBSERVATION_CHARS:
        return {
            "step": step,
            "tool": tool,
            "ok": bool(response.get("ok")),
            "truncated": True,
            "preview": text[:_MAX_OBSERVATION_CHARS] + "…",
        }
    return observation


def _normalize_proposal_payload(
    raw: dict[str, Any],
    *,
    brief: StorylineBrief,
    project_brief: dict[str, Any],
) -> dict[str, Any]:
    """Server owns identity and base revisions; the model only edits content."""

    payload = dict(raw)
    payload["proposal_id"] = f"prp_{uuid.uuid4().hex[:12]}"
    payload["brief_id"] = brief.brief_id
    payload["session_id"] = brief.session_id
    payload["project_id"] = brief.project_id
    payload["base_editing_revision"] = int(
        project_brief.get("revision") or brief.base_editing_revision or 0
    )
    sequence = project_brief.get("sequence") or {}
    payload["base_sequence_revision"] = int(sequence.get("revision") or 0)
    return payload


def _format_validation_error(exc: ValidationError) -> str:
    lines: list[str] = []
    for error in exc.errors()[:10]:
        location = ".".join(str(part) for part in error.get("loc", ()))
        message = str(error.get("msg", "参数错误"))
        lines.append(f"{location}: {message}" if location else message)
    return "；".join(lines)


__all__ = [
    "BRIEF_READ_TOOL_NAMES",
    "SEARCH_TOOL_NAMES",
    "BriefAgentLoop",
    "BriefLoopResult",
    "BriefLoopState",
    "ClarificationDecision",
    "ProposalCheck",
    "ProposalChecker",
    "ProposalDecision",
    "ToolDecision",
    "UnsupportedDecision",
]