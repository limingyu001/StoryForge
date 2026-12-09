"""Compose and validate detail-level edit instructions."""

from __future__ import annotations

import re
import uuid
from typing import Any

from app.agents.director.errors import ValidationReport
from app.agents.director.json_utils import parse_json_object
from app.agents.director.llm import DirectorLLM
from app.agents.director.prompts import detail_instruction_prompt
from app.agents.director.revision_context import RevisionContext
from app.agents.director.revision_contracts import (
    AcceptanceCheck,
    ApplyPolicy,
    DesiredOutcome,
    DetailEditInstruction,
    EditTarget,
    InstructionConstraints,
    PlanBase,
    RevisionIntent,
)
from app.agents.editor.contracts import EditingAgentCapabilities

_INSTRUCTION_ID = re.compile(r"^ins_[0-9a-f]{12}$")

_STRUCTURAL_FORBIDDEN = [
    "add_remove_shots",
    "reorder_shots",
    "replace_source",
]
_CATEGORY_ALLOWED = {
    "subtitle": ["update_subtitle", "update_subtitle_style"],
    "text_overlay": ["add_text_overlay", "update_text_overlay"],
    "color": ["color_grade"],
    "audio": ["audio_mix", "add_music_cue"],
    "transition": ["transition"],
    "framing": ["framing"],
    "pacing": ["retime_shots", "speed", "transition"],
    "style": ["style"],
}
_CAPABILITY_NAMES = {
    "subtitle": {"subtitle_text", "subtitle_style"},
    "text_overlay": {"text_overlay"},
    "color": {"color_grade"},
    "audio": {"audio_mix"},
    "transition": {"transition"},
    "framing": {"framing"},
    "pacing": {"pacing"},
    "style": {"style"},
}
_OPERATION_CATEGORY = {
    "update_subtitle": "subtitle",
    "update_subtitle_style": "subtitle",
    "add_text_overlay": "text_overlay",
    "update_text_overlay": "text_overlay",
    "remove_text_overlay": "text_overlay",
    "color_grade": "color",
    "audio_mix": "audio",
    "add_music_cue": "audio",
    "transition": "transition",
    "framing": "framing",
    "retime_shots": "pacing",
    "speed": "pacing",
    "trim": "pacing",
    "style": "style",
}
_DETAIL_CATEGORIES = {
    "subtitle",
    "text_overlay",
    "color",
    "audio",
    "transition",
    "framing",
    "pacing",
    "style",
}


def compose_detail_instruction(
    intent: RevisionIntent,
    context: RevisionContext,
    llm: DirectorLLM,
) -> DetailEditInstruction:
    effective_intent = _effective_detail_intent(intent)
    capabilities = context.capabilities or EditingAgentCapabilities.default()
    prompt = detail_instruction_prompt(
        effective_intent.model_dump(mode="json"),
        context.to_prompt_payload(),
        capabilities.model_dump(mode="json"),
    )
    result = llm.complete(
        stage="detail_instruction",
        prompt=prompt,
        context={"instruction": {}},
    )
    payload = parse_json_object(result.text)
    instruction = _coerce_instruction(
        payload, effective_intent, context, capabilities
    )
    return normalize_instruction(instruction)


def _effective_detail_intent(intent: RevisionIntent) -> RevisionIntent:
    """Keep the detail artifact's category/scope honest in mixed requests."""

    category = intent.category
    if category not in _DETAIL_CATEGORIES:
        for operation in intent.requested_operations:
            mapped = _OPERATION_CATEGORY.get(operation)
            if mapped:
                category = mapped  # type: ignore[assignment]
                break
    explicit_detail = [
        target for target in intent.targets if target.scope == "detail"
    ]
    targets = explicit_detail or [
        target for target in intent.targets if target.scope != "framework"
    ] or intent.targets
    return intent.model_copy(
        update={
            "category": category,
            "scope": "detail",
            "targets": targets,
        }
    )


def _coerce_instruction(
    payload: dict[str, Any] | None,
    intent: RevisionIntent,
    context: RevisionContext,
    capabilities: EditingAgentCapabilities,
) -> DetailEditInstruction:
    data = payload if isinstance(payload, dict) else {}
    raw_targets = data.get("targets")
    targets = _targets(raw_targets, intent, context)

    desired = intent.desired_outcome
    raw_desired = data.get("desired_outcome")
    if isinstance(raw_desired, dict):
        desired = DesiredOutcome(
            description=str(
                raw_desired.get("description") or desired.description
            ),
            content=(
                str(raw_desired.get("content"))
                if raw_desired.get("content")
                else desired.content
            ),
            examples=_strings(raw_desired.get("examples")) or desired.examples,
            must_keep=_strings(raw_desired.get("must_keep")) or desired.must_keep,
            must_avoid=_strings(raw_desired.get("must_avoid"))
            or desired.must_avoid,
        )

    raw_constraints = data.get("constraints")
    constraints = _constraints(raw_constraints, intent)

    acceptance = _acceptance(data.get("acceptance"))
    if not acceptance:
        acceptance = _default_acceptance()

    raw_apply = data.get("apply")
    apply_policy = _apply_policy(raw_apply)

    instruction_id = str(data.get("instruction_id") or "")
    if not _INSTRUCTION_ID.fullmatch(instruction_id):
        # Never trust a model-supplied placeholder such as "ins_temp"; artifact
        # ids are database primary keys and must be unique.
        instruction_id = f"ins_{uuid.uuid4().hex[:12]}"

    human_summary = str(
        data.get("human_summary") or intent.summary or desired.description
    )[:512]

    return DetailEditInstruction(
        instruction_id=instruction_id,
        session_id=context.session_id,
        project_id=context.project_id,
        base=PlanBase(
            plan_job_id=context.plan.job_id,
            plan_revision=context.plan.plan_revision,
            editing_revision=context.editing_revision,
        ),
        intent=intent,
        targets=targets,
        desired_outcome=desired,
        constraints=constraints,
        acceptance=acceptance,
        apply=apply_policy,
        human_summary=human_summary,
    )


def _targets(
    raw: Any,
    intent: RevisionIntent,
    context: RevisionContext,
) -> list[EditTarget]:
    if isinstance(raw, list):
        coerced: list[EditTarget] = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            try:
                candidate = EditTarget.model_validate(item)
            except ValueError:
                continue
            if _target_exists(candidate, context):
                coerced.append(candidate)
        if coerced:
            return coerced
    if intent.targets:
        return [target for target in intent.targets if _target_exists(target, context)]
    return [
        resolved.target
        for resolved in context.resolve_targets(intent)
        if _target_exists(resolved.target, context)
    ]


def _target_exists(target: EditTarget, context: RevisionContext) -> bool:
    if target.type == "global":
        return True
    if target.type == "act":
        return bool(target.act_id and context.find_act(target.act_id))
    if target.type == "shot":
        return bool(
            (target.shot_key and context.find_shot(target.shot_key))
            or (target.item_id and context.editing.find_item(target.item_id))
        )
    if target.type in {"item", "text_overlay"}:
        return bool(target.item_id and context.editing.find_item(target.item_id))
    if target.type == "time_range":
        return bool(target.time_range_ms and len(target.time_range_ms) == 2)
    return False


def _constraints(
    raw: Any, intent: RevisionIntent
) -> InstructionConstraints:
    data = raw if isinstance(raw, dict) else {}
    allowed = _strings(data.get("allowed_changes"))
    if not allowed:
        allowed = _CATEGORY_ALLOWED.get(intent.category, list(intent.requested_operations))
    forbidden = set(_strings(data.get("forbidden_changes")))
    forbidden.update(_STRUCTURAL_FORBIDDEN)
    return InstructionConstraints(
        preserve_shot_list=True,
        preserve_shot_order=True,
        preserve_total_duration=bool(data.get("preserve_total_duration", True)),
        protect_user_edits=bool(data.get("protect_user_edits", True)),
        allowed_changes=allowed,
        forbidden_changes=sorted(forbidden),
        max_affected_shots=(
            int(data["max_affected_shots"])
            if isinstance(data.get("max_affected_shots"), int)
            else None
        ),
    )


def _acceptance(raw: Any) -> list[AcceptanceCheck]:
    if not isinstance(raw, list):
        return []
    result: list[AcceptanceCheck] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        check = str(item.get("check") or "")
        if not check:
            continue
        result.append(
            AcceptanceCheck(
                check=check,
                target_ms=(
                    int(item["target_ms"])
                    if isinstance(item.get("target_ms"), int)
                    else None
                ),
                tolerance_ms=(
                    int(item["tolerance_ms"])
                    if isinstance(item.get("tolerance_ms"), int)
                    else None
                ),
                note=str(item.get("note") or ""),
            )
        )
    return result


def _default_acceptance() -> list[AcceptanceCheck]:
    return [
        AcceptanceCheck(check="shot_list_unchanged"),
        AcceptanceCheck(check="total_duration_unchanged"),
        AcceptanceCheck(check="target_updated"),
    ]


def _apply_policy(raw: Any) -> ApplyPolicy:
    data = raw if isinstance(raw, dict) else {}
    mode = str(data.get("mode") or "atomic")
    if mode not in {"atomic", "best_effort"}:
        mode = "atomic"
    on_conflict = str(data.get("on_conflict") or "abort_and_report")
    if on_conflict not in {"abort_and_report", "ask"}:
        on_conflict = "abort_and_report"
    return ApplyPolicy(
        mode=mode,  # type: ignore[arg-type]
        on_conflict=on_conflict,  # type: ignore[arg-type]
        dry_run=bool(data.get("dry_run")),
        confirm_required=bool(data.get("confirm_required")),
    )


def normalize_instruction(
    instruction: DetailEditInstruction,
) -> DetailEditInstruction:
    data = instruction.model_dump(mode="json")
    constraints = data["constraints"]
    constraints["preserve_shot_list"] = True
    constraints["preserve_shot_order"] = True
    constraints["forbidden_changes"] = sorted(
        set(constraints.get("forbidden_changes") or []) | set(_STRUCTURAL_FORBIDDEN)
    )
    checks = {item.get("check") for item in data.get("acceptance") or []}
    if "shot_list_unchanged" not in checks:
        data["acceptance"].append({"check": "shot_list_unchanged"})
    if constraints.get("preserve_total_duration") and (
        "total_duration_unchanged" not in checks
    ):
        data["acceptance"].append({"check": "total_duration_unchanged"})
    return DetailEditInstruction.model_validate(data)


def validate_instruction(
    instruction: DetailEditInstruction,
    context: RevisionContext,
    capabilities: EditingAgentCapabilities | None = None,
) -> ValidationReport:
    report = ValidationReport()
    caps = capabilities or context.capabilities or EditingAgentCapabilities.default()

    if instruction.kind != "detail_edit":
        report.add("C01", "E702", "细节指令的 kind 必须是 detail_edit")
    if not instruction.constraints.preserve_shot_list:
        report.add("C02", "E702", "细节指令不能允许改变镜头列表")
    missing = set(_STRUCTURAL_FORBIDDEN) - set(
        instruction.constraints.forbidden_changes
    )
    if missing:
        report.add(
            "C02",
            "E702",
            f"细节指令缺少禁止项：{', '.join(sorted(missing))}",
        )
    if not instruction.targets:
        report.add("C03", "E701", "细节指令没有可定位的目标")
    for target in instruction.targets:
        if not _target_exists(target, context):
            report.add(
                "C03",
                "E701",
                f"目标不存在：{target.type} {target.shot_key or target.item_id or target.act_id or ''}",
            )

    category = instruction.intent.category
    capability_names = _CAPABILITY_NAMES.get(category, {category})
    if category != "other" and not (
        capability_names & set(caps.supported_detail_categories)
    ):
        report.add(
            "C04",
            "E702",
            f"剪辑 Agent 不支持 {category} 类修改",
        )

    if instruction.desired_outcome.content:
        limit = caps.limits.get("max_text_chars")
        if isinstance(limit, int) and len(instruction.desired_outcome.content) > limit:
            report.add(
                "C05",
                "E702",
                f"文字内容超过剪辑 Agent 上限 {limit} 字",
                severity="warning",
            )

    total_ms = context.plan.render_spec.total_duration_ms
    for target in instruction.targets:
        if target.type == "time_range" and target.time_range_ms:
            start, end = target.time_range_ms
            if start < 0 or end <= start or end > total_ms:
                report.add("C06", "E701", "目标时间范围越出成片")

    if instruction.constraints.protect_user_edits:
        protected = context.protected_item_ids()
        touched = _target_item_ids(instruction, context)
        if touched & protected:
            report.add(
                "C07",
                "E704",
                "目标包含用户修改或锁定项，应用前需要确认",
                severity="warning",
            )
    return report


def should_confirm(
    instruction: DetailEditInstruction,
    context: RevisionContext,
    *,
    max_auto_items: int = 5,
) -> bool:
    if instruction.apply.confirm_required:
        return True
    item_ids = _target_item_ids(instruction, context)
    if len(item_ids) > max_auto_items:
        return True
    if instruction.constraints.protect_user_edits and (
        item_ids & context.protected_item_ids()
    ):
        return True
    return False


def _target_item_ids(
    instruction: DetailEditInstruction, context: RevisionContext
) -> set[str]:
    item_ids: set[str] = set()
    for target in instruction.targets:
        if target.item_id:
            item_ids.add(target.item_id)
        if target.shot_key:
            shot = next(
                (
                    view
                    for view in context.editing.shots
                    if view.director_shot_key == target.shot_key
                ),
                None,
            )
            if shot is not None:
                item_ids.update(shot.item_ids)
    return item_ids


def _strings(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item).strip() for item in value if str(item).strip()]