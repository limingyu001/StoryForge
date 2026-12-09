"""Framework-level revision: regenerate only the affected acts."""

from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from typing import Any, Callable

ProgressCallback = Callable[[str, str], None]

from app.agents.director.contracts import (
    Act,
    DirectorPlan,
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
    *,
    progress: ProgressCallback | None = None,
    max_parallel_acts: int = 3,
) -> StoryboardRevisionResult | None:
    affected_act_ids = _affected_act_ids(decision, intent, context)
    if not affected_act_ids:
        return None

    story = context.plan.story.model_copy(deep=True)
    warnings: list[str] = []
    affected_acts = [
        act for act in story.acts if act.act_id in affected_act_ids
    ]

    def _current_shots(act_id: str) -> list[dict[str, Any]]:
        return [
            shot.model_dump(mode="json")
            for shot in context.plan.shots
            if shot.act_id == act_id
        ]

    def _revise_act(act: Act):
        current_shots = _current_shots(act.act_id)
        try:
            evidence = build_act_evidence(
                act, context.inp.index, context.view
            )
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
                return (
                    act.act_id,
                    current_shots,
                    [f"{act.act_id} 没有返回可解析的修订结果，保留原镜头"],
                    None,
                )
            shots = coerce_shots(payload.get("shots"), act.act_id)
            if not shots:
                return (
                    act.act_id,
                    current_shots,
                    [f"{act.act_id} 没有返回合法镜头，保留原镜头"],
                    None,
                )
            raw_act = payload.get("act")
            return (
                act.act_id,
                shots,
                [],
                raw_act if isinstance(raw_act, dict) else None,
            )
        except Exception as exc:  # noqa: BLE001 - one act must not kill the turn
            return (
                act.act_id,
                current_shots,
                [f"{act.act_id} 修订失败，保留原镜头：{exc}"],
                None,
            )

    results: dict[str, tuple[str, list[dict[str, Any]], list[str], Any]] = {}
    if len(affected_acts) <= 1 or max_parallel_acts <= 1:
        for index, act in enumerate(affected_acts, start=1):
            if progress:
                progress(
                    "story_revision",
                    f"正在重规划第 {index}/{len(affected_acts)} 幕",
                )
            results[act.act_id] = _revise_act(act)
    else:
        workers = min(max_parallel_acts, len(affected_acts))
        if progress:
            progress(
                "story_revision",
                f"正在重规划 {len(affected_acts)} 幕（并发 {workers}）",
            )
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {
                pool.submit(_revise_act, act): act for act in affected_acts
            }
            for future in as_completed(futures):
                act = futures[future]
                try:
                    results[act.act_id] = future.result()
                except Exception as exc:  # noqa: BLE001 - defensive
                    results[act.act_id] = (
                        act.act_id,
                        _current_shots(act.act_id),
                        [f"{act.act_id} 修订失败，保留原镜头：{exc}"],
                        None,
                    )
                if progress:
                    progress(
                        "story_revision",
                        f"正在重规划镜头列表：已完成 "
                        f"{len(results)}/{len(affected_acts)} 幕",
                    )

    new_shots_by_act: dict[str, list[dict[str, Any]]] = {}
    for act in story.acts:
        if act.act_id not in affected_act_ids:
            continue
        _act_id, shots, act_warnings, raw_act = results.get(
            act.act_id,
            (
                act.act_id,
                _current_shots(act.act_id),
                [f"{act.act_id} 没有完成修订，保留原镜头"],
                None,
            ),
        )
        new_shots_by_act[act.act_id] = shots
        warnings.extend(act_warnings)
        if raw_act is not None:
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