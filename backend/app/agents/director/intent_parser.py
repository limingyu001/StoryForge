"""Parse a user's conversation turn into a structured revision intent."""

from __future__ import annotations

from typing import Any

from app.agents.director.json_utils import parse_json_object
from app.agents.director.llm import DirectorLLM
from app.agents.director.prompts import revision_intent_prompt
from app.agents.director.revision_context import RevisionContext
from app.agents.director.revision_contracts import (
    DesiredOutcome,
    EditTarget,
    RevisionIntent,
)

_CATEGORIES = {
    "structure",
    "asset",
    "pacing",
    "subtitle",
    "text_overlay",
    "color",
    "audio",
    "transition",
    "framing",
    "style",
    "other",
}
_SCOPES = {"framework", "detail", "mixed", "unclear"}
_PERSISTENCE = {"this_turn", "session", "project"}
_TARGET_TYPES = {"act", "shot", "item", "time_range", "global", "text_overlay"}


def parse_revision_intent(
    text: str,
    context: RevisionContext,
    llm: DirectorLLM,
) -> RevisionIntent:
    prompt = revision_intent_prompt(text, context.to_prompt_payload())
    result = llm.complete(
        stage="revision_intent",
        prompt=prompt,
        context={"intent": {}},
    )
    payload = parse_json_object(result.text)
    if payload is None:
        return fallback_intent(
            text,
            "我没完全理解这次要改什么，能说得更具体一点吗？比如改哪个镜头、哪段字幕或哪个时间范围。",
        )
    return coerce_intent(payload, text, context)


def fallback_intent(text: str, question: str) -> RevisionIntent:
    return RevisionIntent(
        raw_text=text,
        summary=text.strip()[:200],
        category="other",
        scope="unclear",
        targets=[],
        desired_outcome=DesiredOutcome(description=text.strip()),
        needs_clarification=True,
        clarification_question=question,
        confidence=0.2,
    )


def coerce_intent(
    payload: dict[str, Any],
    text: str,
    context: RevisionContext,
) -> RevisionIntent:
    category = str(payload.get("category") or "other")
    if category not in _CATEGORIES:
        category = "other"
    scope = str(payload.get("scope") or "unclear")
    if scope not in _SCOPES:
        scope = "unclear"
    persistence = str(payload.get("persistence") or "this_turn")
    if persistence not in _PERSISTENCE:
        persistence = "this_turn"

    raw_targets = payload.get("targets")
    targets: list[EditTarget] = []
    if isinstance(raw_targets, list):
        for item in raw_targets:
            target = _coerce_target(item, context)
            if target is not None:
                targets.append(target)

    desired = _coerce_desired(payload.get("desired_outcome"))
    requested_operations = _string_list(payload.get("requested_operations"))
    assumptions = _string_list(payload.get("assumptions"))
    needs_clarification = bool(payload.get("needs_clarification"))
    question = (
        str(payload.get("clarification_question"))
        if payload.get("clarification_question")
        else None
    )

    dropped_targets = (
        isinstance(raw_targets, list) and bool(raw_targets) and not targets
    )
    if dropped_targets:
        needs_clarification = True
        question = question or "我没找到你说的片段，能先选中它，或者告诉我它在第几幕/大概什么时间吗？"

    if not targets and context.selection is None and scope != "unclear":
        # Global detail requests such as colour/audio/style do not need an
        # explicit target. Other requests do.
        if scope == "detail" and category in {
            "color",
            "audio",
            "style",
            "pacing",
        }:
            targets = [
                EditTarget(type="global", description=desired.description or "全片")
            ]
        elif scope == "framework":
            needs_clarification = True
            question = question or "你想改的是哪一幕或哪几个镜头？我需要在镜头列表里定位它。"

    if not targets and context.selection is None and not desired.description:
        needs_clarification = True
        question = question or "你这次想改什么？可以选中片段，或者描述一下位置和效果。"

    confidence = _clamp_float(payload.get("confidence"), 0.5)
    summary = str(payload.get("summary") or text).strip()[:200]

    return RevisionIntent(
        raw_text=text,
        summary=summary,
        category=category,  # type: ignore[arg-type]
        scope=scope,  # type: ignore[arg-type]
        targets=targets,
        desired_outcome=desired,
        requested_operations=requested_operations,
        persistence=persistence,  # type: ignore[arg-type]
        assumptions=assumptions,
        needs_clarification=needs_clarification,
        clarification_question=question,
        confidence=confidence,
    )


def _coerce_target(
    raw: Any, context: RevisionContext
) -> EditTarget | None:
    if not isinstance(raw, dict):
        return None
    target_type = str(raw.get("type") or "")
    if target_type not in _TARGET_TYPES:
        if raw.get("time_range_ms"):
            target_type = "time_range"
        elif raw.get("item_id"):
            target_type = "item"
        elif raw.get("shot_key"):
            target_type = "shot"
        elif raw.get("act_id"):
            target_type = "act"
        else:
            target_type = "global"

    raw_scope = str(raw.get("scope") or "")
    target_scope = raw_scope if raw_scope in _SCOPES else None

    act_id = str(raw.get("act_id")) if raw.get("act_id") else None
    if act_id and context.find_act(act_id) is None:
        act_id = None
    shot_key = str(raw.get("shot_key")) if raw.get("shot_key") else None
    if shot_key and context.find_shot(shot_key) is None:
        shot_key = None
    item_id = str(raw.get("item_id")) if raw.get("item_id") else None
    if item_id and context.editing.find_item(item_id) is None:
        item_id = None
    media_id = str(raw.get("media_id")) if raw.get("media_id") else None
    if media_id and media_id not in context.view.media:
        media_id = None

    time_range = raw.get("time_range_ms")
    time_range_ms: list[int] | None = None
    if isinstance(time_range, list) and len(time_range) == 2:
        try:
            time_range_ms = [int(time_range[0]), int(time_range[1])]
        except (TypeError, ValueError):
            time_range_ms = None

    if target_type == "global":
        return EditTarget(
            type="global",
            scope=target_scope,  # type: ignore[arg-type]
            description=str(raw.get("description") or "全片"),
        )
    if target_type == "act" and act_id:
        return EditTarget(
            type="act",
            scope=target_scope,  # type: ignore[arg-type]
            act_id=act_id,
            description=str(raw.get("description") or ""),
        )
    if target_type == "shot" and (shot_key or item_id):
        return EditTarget(
            type="shot",
            scope=target_scope,  # type: ignore[arg-type]
            shot_key=shot_key,
            item_id=item_id,
            description=str(raw.get("description") or ""),
        )
    if target_type in {"item", "text_overlay"} and item_id:
        return EditTarget(
            type=target_type,  # type: ignore[arg-type]
            scope=target_scope,  # type: ignore[arg-type]
            item_id=item_id,
            description=str(raw.get("description") or ""),
        )
    if target_type == "time_range" and time_range_ms:
        return EditTarget(
            type="time_range",
            scope=target_scope,  # type: ignore[arg-type]
            time_range_ms=time_range_ms,
            description=str(raw.get("description") or ""),
        )
    if media_id:
        return EditTarget(
            type="global",
            scope=target_scope,  # type: ignore[arg-type]
            media_id=media_id,
            description=str(raw.get("description") or f"素材 {media_id}"),
        )
    return None


def _coerce_desired(raw: Any) -> DesiredOutcome:
    if not isinstance(raw, dict):
        return DesiredOutcome()
    return DesiredOutcome(
        description=str(raw.get("description") or ""),
        content=(str(raw.get("content")) if raw.get("content") else None),
        examples=_string_list(raw.get("examples")),
        must_keep=_string_list(raw.get("must_keep")),
        must_avoid=_string_list(raw.get("must_avoid")),
    )


def _string_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item).strip() for item in value if str(item).strip()]


def _clamp_float(value: Any, default: float) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    return max(0.0, min(1.0, parsed))