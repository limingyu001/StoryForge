"""Framework-level revision: regenerate only the affected acts."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from app.agents.director.contracts import (
    Act,
    DirectorPlan,
    Shot,
    Story,
)
from app.agents.director.json_utils import parse_json_object
from app.agents.director.llm import DirectorLLM
from app.agents.director.planning import (
    build_act_evidence,
    coerce_shots,
    dump,
)
from app.agents.director.prompts import story_revision_prompt
from app.agents.director.revision_context import RevisionContext
from app.agents.director.revision_contracts import (
    ChangeDecision,
    PlanBase,
    RevisionIntent,
    RevisionPreserve,
    StoryboardRevision,
)
from app.agents.director.validator import normalize_plan, validate_plan


@dataclass
class StoryboardRevisionResult:
    artifact: StoryboardRevision
    plan: DirectorPlan


def plan_storyboard_revision(
    intent: RevisionIntent,
    decision: ChangeDecision,
    context: RevisionContext,
    llm: DirectorLLM,
) -> StoryboardRevisionResult | None:
    affected_act_ids = _affected_act_ids(decision, intent, context)
    if not affected_act_ids:
        return None

    story = context.plan.story.model_copy(deep=True)
    new_shots_by_act: dict[str, list[dict[str, Any]]] = {}
    warnings: list[str] = []

    for act in story.acts:
        if act.act_id not in affected_act_ids:
            continue
        current_shots = [
            shot.model_dump(mode="json")
            for shot in context.plan.shots
            if shot.act_id == act.act_id
        ]
        evidence = build_act_evidence(act, context.inp.index, context.view)
        prompt = story_revision_prompt(
            intent.model_dump(mode="json"),
            act.model_dump(mode="json"),
            current_shots,
            evidence,
            context.inp.constraints.model_dump(mode="json"),
        )
        result = llm.complete(
            stage="story_revision",
            prompt=prompt,
            context={"revision": {}},
        )
        payload = parse_json_object(result.text)
        if payload is None:
            warnings.append(f"{act.act_id} 没有返回可解析的修订结果，保留原镜头")
            new_shots_by_act[act.act_id] = current_shots
            continue

        raw_shots = payload.get("shots")
        shots = coerce_shots(raw_shots, act.act_id)
        if not shots:
            warnings.append(f"{act.act_id} 没有返回合法镜头，保留原镜头")
            shots = current_shots
        new_shots_by_act[act.act_id] = shots

        raw_act = payload.get("act")
        if isinstance(raw_act, dict):
            _merge_act(act, raw_act, shots)

    # Merge shots act by act, preserving global order and renumbering display
    # ids while keeping each shot's stable key where the model supplied one.
    merged: list[dict[str, Any]] = []
    for act in story.acts:
        if act.act_id in affected_act_ids:
            merged.extend(new_shots_by_act.get(act.act_id, []))
        else:
            merged.extend(
                shot.model_dump(mode="json")
                for shot in context.plan.shots
                if shot.act_id == act.act_id
            )

    renumbered: list[dict[str, Any]] = []
    for index, shot in enumerate(merged, start=1):
        data = dict(shot)
        data["shot_id"] = f"shot_{index:04d}"
        data["act_id"] = str(data.get("act_id") or "")
        renumbered.append(data)

    # A newly generated act may not sum exactly to its old target. Keep the
    # declared target and let R07 decide whether the whole film drifted.
    for act in story.acts:
        if act.act_id in affected_act_ids:
            shot_duration = sum(
                float(shot.get("source", {}).get("out_ms", 0))
                - float(shot.get("source", {}).get("in_ms", 0))
                for shot in renumbered
                if shot.get("act_id") == act.act_id
            )
            if act.target_ms <= 0 and shot_duration > 0:
                act.target_ms = int(shot_duration)

    new_plan = _build_plan(context, story, renumbered, intent)
    report = validate_plan(new_plan, context.inp, context.view)
    if not report.ok:
        warnings.extend(
            f"{issue.code}: {issue.message}" for issue in report.errors[:5]
        )

    affected_keys = sorted(
        {
            shot.shot_key
            for shot in context.plan.shots
            if shot.act_id in affected_act_ids
        }
        | {
            shot.shot_key
            for shot in new_plan.shots
            if shot.act_id in affected_act_ids
        }
    )
    artifact = StoryboardRevision(
        revision_id=f"rev_{uuid.uuid4().hex[:12]}",
        session_id=context.session_id,
        project_id=context.project_id,
        base=PlanBase(
            plan_job_id=context.plan.job_id,
            plan_revision=context.plan.plan_revision,
            editing_revision=context.editing_revision,
        ),
        intent=intent,
        story=new_plan.story,
        shots=new_plan.shots,
        affected_shot_keys=affected_keys,
        preserve=RevisionPreserve(
            user_edits=True,
            unaffected_shots=True,
            total_duration_ms=context.inp.intent.target_duration_ms,
        ),
        human_summary=(
            f"重规划 {len(affected_act_ids)} 幕，涉及 {len(affected_keys)} 个镜头；"
            f"成片时长 {new_plan.render_spec.total_duration_ms}ms"
        ),
        warnings=list(dict.fromkeys(warnings)),
    )
    return StoryboardRevisionResult(artifact=artifact, plan=new_plan)


def _affected_act_ids(
    decision: ChangeDecision,
    intent: RevisionIntent,
    context: RevisionContext,
) -> list[str]:
    acts: list[str] = []
    valid_acts = {act.act_id for act in context.plan.story.acts}
    for act_id in decision.affected_act_ids:
        if act_id in valid_acts:
            acts.append(act_id)
    for shot_key in decision.affected_shot_keys:
        shot = context.find_shot(shot_key)
        if shot is not None:
            acts.append(shot.act_id)
    if not acts:
        for resolved in context.resolve_targets(intent):
            if resolved.target.scope == "detail":
                continue
            for act_id in resolved.act_ids:
                if act_id in valid_acts:
                    acts.append(act_id)
            for shot_key in resolved.shot_keys:
                shot = context.find_shot(shot_key)
                if shot is not None:
                    acts.append(shot.act_id)
    return list(dict.fromkeys(acts))


def _merge_act(act: Act, raw: dict[str, Any], shots: list[dict[str, Any]]) -> None:
    purpose = raw.get("purpose")
    if isinstance(purpose, str) and purpose.strip():
        act.purpose = purpose.strip()[:200]
    target_ms = raw.get("target_ms")
    if isinstance(target_ms, int) and target_ms > 0:
        act.target_ms = target_ms
    media_ids = raw.get("media_ids")
    if isinstance(media_ids, list):
        cleaned = [str(item) for item in media_ids if item]
        if cleaned:
            act.media_ids = cleaned
    scene_ids = raw.get("scene_ids")
    if isinstance(scene_ids, list):
        act.scene_ids = [str(item) for item in scene_ids if item]


def _build_plan(
    context: RevisionContext,
    story: Story,
    shots: list[dict[str, Any]],
    intent: RevisionIntent,
) -> DirectorPlan:
    base = context.plan.model_dump(mode="json")
    base["session_id"] = context.session_id
    base["plan_revision"] = context.plan.plan_revision + 1
    base["parent_plan_revision"] = context.plan.plan_revision
    base["revision_reason"] = intent.summary
    base["story"] = story.model_dump(mode="json")
    base["shots"] = shots
    provenance = base.get("provenance")
    if not isinstance(provenance, dict):
        provenance = {}
        base["provenance"] = provenance
    provenance["model"] = provenance.get("model") or "director-revision"
    provenance["prompt_version"] = "director-revision-v1"
    plan = DirectorPlan.model_validate(base)
    return normalize_plan(plan, context.view)


def current_act_shots(context: RevisionContext, act_id: str) -> list[dict[str, Any]]:
    """Small diagnostic helper used by tests."""

    return [
        shot.model_dump(mode="json")
        for shot in context.plan.shots
        if shot.act_id == act_id
    ]


def preview_payload(result: StoryboardRevisionResult) -> dict[str, Any]:
    return {
        "plan_revision": result.plan.plan_revision,
        "story": result.plan.story.model_dump(mode="json"),
        "shots": dump(
            [shot.model_dump(mode="json") for shot in result.plan.shots], 20_000
        ),
    }