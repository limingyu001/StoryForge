"""Decide whether a revision changes the shot list or only its presentation."""

from __future__ import annotations

from typing import Any

from app.agents.director.json_utils import parse_json_object
from app.agents.director.llm import DirectorLLM
from app.agents.director.prompts import change_classify_prompt
from app.agents.director.revision_context import RevisionContext
from app.agents.director.revision_contracts import (
    ChangeDecision,
    RevisionIntent,
)

STRUCTURAL_OPERATIONS = frozenset(
    {
        "add_shots",
        "remove_shots",
        "replace_shots",
        "reorder_shots",
        "change_structure",
        "change_act_structure",
        "ban_media",
        "add_remove_shots",
        "replace_source",
        "remove_shot",
        "insert_shot",
        "replace_shot",
    }
)
DETAIL_OPERATIONS = frozenset(
    {
        "retime_shots",
        "update_subtitle",
        "add_text_overlay",
        "update_text_overlay",
        "remove_text_overlay",
        "color_grade",
        "transition",
        "audio_mix",
        "add_music_cue",
        "framing",
        "style",
        "speed",
        "trim",
    }
)
_DETAIL_CATEGORIES = {
    "subtitle",
    "text_overlay",
    "color",
    "audio",
    "transition",
    "framing",
    "style",
    "pacing",
}
# ``structure`` / ``asset`` intents change the shot list even when the model
# forgot to name an explicit structural operation.
_STRUCTURAL_CATEGORIES = {"structure", "asset"}


def classify_change(
    intent: RevisionIntent,
    context: RevisionContext,
    llm: DirectorLLM,
) -> ChangeDecision:
    if intent.needs_clarification:
        return ChangeDecision(
            scope="unclear",
            rationale="用户意图需要先澄清",
            requires_clarification=True,
            question=intent.clarification_question
            or "你想改的是镜头本身，还是镜头里的表现？",
            confidence=intent.confidence,
        )

    prompt = change_classify_prompt(
        intent.model_dump(mode="json"), context.to_prompt_payload()
    )
    result = llm.complete(
        stage="change_classify",
        prompt=prompt,
        context={"decision": {}},
    )
    payload = parse_json_object(result.text)
    decision = _coerce_decision(payload)
    return _guard(intent, context, decision)


def _coerce_decision(payload: dict[str, Any] | None) -> ChangeDecision:
    if not isinstance(payload, dict):
        return ChangeDecision(scope="unclear", rationale="模型输出无法解析")
    scope = str(payload.get("scope") or "unclear")
    if scope not in {"framework", "detail", "mixed", "unclear"}:
        scope = "unclear"
    return ChangeDecision(
        scope=scope,  # type: ignore[arg-type]
        rationale=str(payload.get("rationale") or ""),
        affected_act_ids=[
            str(item)
            for item in payload.get("affected_act_ids") or []
            if item
        ],
        affected_shot_keys=[
            str(item)
            for item in payload.get("affected_shot_keys") or []
            if item
        ],
        requires_clarification=bool(payload.get("requires_clarification")),
        question=(
            str(payload.get("question")) if payload.get("question") else None
        ),
        confidence=_clamp_float(payload.get("confidence"), 0.5),
    )


def _guard(
    intent: RevisionIntent,
    context: RevisionContext,
    decision: ChangeDecision,
) -> ChangeDecision:
    """Deterministic guard against obvious misclassification.

    The model sees context, but the rule is simple enough to check: structural
    operations change the shot list, detail operations do not.
    """

    operations = set(intent.requested_operations)
    has_structural = bool(operations & STRUCTURAL_OPERATIONS)
    has_detail = bool(operations & DETAIL_OPERATIONS)

    if has_structural and has_detail:
        scope = "mixed"
    elif has_structural:
        scope = "framework"
    elif has_detail:
        scope = "detail"
    else:
        scope = decision.scope

    if scope != "mixed":
        if decision.scope == "detail" and has_structural:
            scope = "framework"
        elif decision.scope == "framework" and has_detail:
            scope = "detail"
    if intent.category in _STRUCTURAL_CATEGORIES and not has_detail:
        # "按现在的故事线开始剪辑 / 改镜头列表" must not be routed to the
        # detail validator, which would answer "不支持 structure 类修改".
        scope = "framework"
    if scope == "unclear" and intent.category in _DETAIL_CATEGORIES:
        # A global colour/audio/style request is a detail edit even when the
        # model forgot to name a target.
        if any(target.type == "global" for target in intent.targets):
            scope = "detail"

    resolved = context.resolve_targets(intent)
    affected_shot_keys = list(decision.affected_shot_keys)
    affected_act_ids = list(decision.affected_act_ids)
    for item in resolved:
        # In a mixed request, detail-scoped targets must not drag their acts
        # into the framework replan.
        if item.target.scope == "detail":
            continue
        affected_shot_keys.extend(item.shot_keys)
        affected_act_ids.extend(item.act_ids)
    affected_shot_keys = _dedupe(affected_shot_keys)
    affected_act_ids = _dedupe(affected_act_ids)

    requires_clarification = decision.requires_clarification or scope == "unclear"
    question = decision.question
    if scope in {"framework", "detail", "mixed"} and not resolved:
        requires_clarification = True
        question = question or (
            "我还没定位到你要改的部分。你可以在时间线里选中片段，"
            "或者告诉我它在第几幕、大概什么时间。"
        )

    rationale = decision.rationale or {
        "framework": "这次修改会改变镜头列表",
        "detail": "这次修改不改变镜头列表，只调整表现",
        "mixed": "这次修改同时包含镜头列表和表现层变化",
        "unclear": "还无法判断改动范围",
    }.get(scope, "")

    return ChangeDecision(
        scope=scope,  # type: ignore[arg-type]
        rationale=rationale,
        affected_act_ids=affected_act_ids,
        affected_shot_keys=affected_shot_keys,
        requires_clarification=requires_clarification,
        question=question,
        confidence=_clamp_float(decision.confidence, 0.5),
    )


def _dedupe(values: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        text = str(value).strip()
        if text and text not in seen:
            seen.add(text)
            result.append(text)
    return result


def _clamp_float(value: Any, default: float) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    return max(0.0, min(1.0, parsed))