"""LLM interpretation: DetailEditInstruction + context -> EditPlan.

All-or-nothing: the response is parsed as one ``EditPlan``. If any operation
is malformed, the whole plan is rejected and retried once with the error (when
budget allows). Valid operations are never kept from an invalid response.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from pydantic import ValidationError

from app.agents.director.revision_contracts import DetailEditInstruction
from app.agents.editor.orchestration.budget import BudgetExceeded
from app.agents.editor.orchestration.context import AgentContext
from app.agents.editor.orchestration.contracts import EditPlan, parse_edit_plan
from app.agents.editor.orchestration.llm import EditPlanLLM, LLMResult
from app.agents.editor.orchestration.prompts import build_edit_plan_prompt

_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)


def extract_json_object(text: str) -> dict | None:
    """Pull the first JSON object out of model output.

    Handles fenced blocks and leading prose. Returns ``None`` instead of
    raising so the interpreter can retry with a repair hint.
    """

    if not isinstance(text, str) or not text.strip():
        return None
    cleaned = text.strip()
    fenced = _FENCE.search(cleaned)
    if fenced:
        cleaned = fenced.group(1).strip()
    decoder = json.JSONDecoder()
    starts = [match.start() for match in re.finditer(r"\{", cleaned)][:20]
    for start in starts:
        try:
            payload, _end = decoder.raw_decode(cleaned[start:])
        except ValueError:
            continue
        if isinstance(payload, dict):
            return payload
    return None


def _format_validation_error(exc: ValidationError) -> str:
    lines: list[str] = []
    for error in exc.errors()[:10]:
        location = ".".join(str(part) for part in error.get("loc", ()))
        message = str(error.get("msg", "参数错误"))
        lines.append(f"{location}: {message}" if location else message)
    return "；".join(lines)


def _format_error(exc: Exception) -> str:
    if isinstance(exc, ValidationError):
        return _format_validation_error(exc)
    return str(exc) or exc.__class__.__name__


@dataclass
class InterpretationResult:
    plan: EditPlan | None
    attempts: int = 0
    errors: list[str] = field(default_factory=list)
    raw_text: str = ""
    model: str = ""
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0

    @property
    def ok(self) -> bool:
        return self.plan is not None


class EditPlanInterpreter:
    def __init__(
        self,
        llm: EditPlanLLM,
        *,
        max_attempts: int = 2,
        max_prompt_chars: int = 24_000,
    ) -> None:
        if max_attempts < 1:
            raise ValueError("max_attempts 必须 >= 1")
        self.llm = llm
        self.max_attempts = max_attempts
        self.max_prompt_chars = max_prompt_chars

    def interpret(
        self,
        instruction: DetailEditInstruction,
        context: AgentContext,
    ) -> InterpretationResult:
        errors: list[str] = []
        raw_text = ""
        model = ""
        tokens_in = 0
        tokens_out = 0
        cost = 0.0
        repair_error: str | None = None

        for attempt in range(1, self.max_attempts + 1):
            prompt = build_edit_plan_prompt(
                instruction,
                context,
                repair_error=repair_error,
                max_chars=self.max_prompt_chars,
            )
            result: LLMResult
            try:
                result = self.llm.complete(
                    stage="edit_plan",
                    prompt=prompt,
                    context={
                        "instruction": instruction.model_dump(mode="json"),
                        "context": context.model_dump(mode="json"),
                    },
                )
            except BudgetExceeded:
                # Budget exhaustion is not a model error; stop the turn.
                raise
            except Exception as exc:  # noqa: BLE001 - model boundary
                errors.append(f"模型调用失败：{_format_error(exc)}")
                repair_error = errors[-1]
                continue

            raw_text = result.text
            model = result.model or model
            tokens_in += result.tokens_in
            tokens_out += result.tokens_out
            cost += result.cost_usd

            payload = extract_json_object(result.text)
            if payload is None:
                errors.append("模型输出不是合法 JSON 对象")
                repair_error = errors[-1]
                continue

            try:
                plan = parse_edit_plan(payload)
            except ValidationError as exc:
                errors.append(_format_error(exc))
                repair_error = errors[-1]
                continue

            plan = _normalize_identity(plan, instruction)
            return InterpretationResult(
                plan=plan,
                attempts=attempt,
                errors=errors,
                raw_text=raw_text,
                model=model,
                tokens_in=tokens_in,
                tokens_out=tokens_out,
                cost_usd=round(cost, 6),
            )

        return InterpretationResult(
            plan=None,
            attempts=self.max_attempts,
            errors=errors,
            raw_text=raw_text,
            model=model,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            cost_usd=round(cost, 6),
        )


def _normalize_identity(
    plan: EditPlan, instruction: DetailEditInstruction
) -> EditPlan:
    updates: dict[str, object] = {"instruction_id": instruction.instruction_id}
    if not plan.summary:
        updates["summary"] = (
            instruction.human_summary or instruction.intent.summary
        )
    return plan.model_copy(update=updates)


__all__ = [
    "EditPlanInterpreter",
    "InterpretationResult",
    "extract_json_object",
]