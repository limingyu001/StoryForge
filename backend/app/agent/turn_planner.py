"""LLM-based turn routing.

The design gives the director/editor agents the job of understanding the user;
the orchestrator must not decide "rebuild vs post" with keyword tables. This
module asks the model for one small structured plan before any heavyweight
stage runs. Regex planning remains only as a fallback when the planner is
disabled or returns invalid output.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from app.agent.llm import LLMClient, LLMResponse
from app.agent.protocol import turn_plan_response_format
from app.agent.stages import POST_STAGE_ORDER

TURN_PLAN_MODES = {
    "rebuild",
    "post",
    "answer",
    "shot_list",
    "instruction",
}


@dataclass
class TurnPlan:
    mode: str
    stages: list[str] = field(default_factory=list)
    target_duration_ms: int | None = None
    reason: str = ""
    source: str = "llm"


def _json_payload(content: str) -> dict[str, Any]:
    text = (content or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        payload = json.loads(text)
    except ValueError:
        start = text.find("{")
        end = text.rfind("}")
        if start < 0 or end <= start:
            raise
        payload = json.loads(text[start : end + 1])
    if not isinstance(payload, dict):
        raise ValueError("turn plan must be a JSON object")
    return payload


def parse_turn_plan(content: str) -> TurnPlan:
    payload = _json_payload(content)
    mode = str(payload.get("mode") or "").strip().lower()
    if mode not in TURN_PLAN_MODES:
        raise ValueError(f"invalid turn plan mode: {mode or '<empty>'}")

    raw_stages = payload.get("stages") or []
    if not isinstance(raw_stages, list):
        raise ValueError("turn plan stages must be a list")
    stages = {
        str(stage or "").strip().lower()
        for stage in raw_stages
    }
    unknown = stages - set(POST_STAGE_ORDER)
    if unknown:
        raise ValueError(f"invalid turn plan stages: {sorted(unknown)}")
    ordered = [stage for stage in POST_STAGE_ORDER if stage in stages]
    if mode == "post" and not ordered:
        raise ValueError("post plan needs at least one stage")
    if mode in {"answer", "shot_list", "instruction"}:
        ordered = []

    target = payload.get("target_duration_ms")
    if target in (None, "", 0):
        target_ms = None
    else:
        try:
            target_ms = int(target)
        except (TypeError, ValueError) as exc:
            raise ValueError("target_duration_ms must be an integer") from exc
        if target_ms < 1000 or target_ms > 3_600_000:
            raise ValueError("target_duration_ms out of range")

    reason = str(payload.get("reason") or "").strip()[:500]
    return TurnPlan(
        mode=mode,
        stages=ordered,
        target_duration_ms=target_ms,
        reason=reason,
    )


def plan_turn(
    llm: LLMClient,
    *,
    model: str,
    system_prompt: str,
    user_message: str,
    temperature: float = 0.1,
    max_tokens: int = 800,
    timeout: float = 60.0,
) -> TurnPlan:
    response: LLMResponse = llm.chat(
        model=model,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_message},
        ],
        temperature=temperature,
        max_tokens=max_tokens,
        timeout=timeout,
        response_format=turn_plan_response_format(),
    )
    if response.finish_reason == "length":
        raise ValueError("turn planner output was truncated")
    return parse_turn_plan(response.content)