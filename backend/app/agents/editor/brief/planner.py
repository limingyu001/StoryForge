"""Bounded brief planner: deterministic candidates + one constrained LLM call.

The free-form tool loop is replaced for build briefs by:

1. deterministic candidate retrieval per beat (analysis chunks + asset
   fallbacks), ranked by keyword overlap and narrative priority;
2. one LLM call (plus at most one repair) that chooses one candidate per beat
   and outputs a compact ``clip_plan``;
3. deterministic expansion into ``AddClip`` / ``AddText`` operations, then the
   normal compile + dry-run + acceptance checker.

The model never sees or calls tools here, so a stage cannot burn its budget in
a search loop. Thinking is explicitly disabled by the adapter when supported.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy import select

from app.agents.editor.brief.budget import BriefBudget
from app.agents.editor.brief.contracts import (
    AddClip,
    AddText,
    Beat,
    StorylineBrief,
)
from app.agents.editor.brief.prompts import build_brief_planner_prompt
from app.agents.editor.orchestration.budget import (
    BudgetedEditPlanLLM,
    BudgetExceeded,
)
from app.agents.editor.orchestration.interpreter import extract_json_object
from app.agents.editor.orchestration.llm import EditPlanLLM
from app.agents.editor.tools.retrieval import make_segment_id
from app.editing.schema import EditingAsset, TextRole
from app.models.analysis import AnalysisChunk

_KIND_PRIORITY = {
    "moment": 0,
    "scene": 1,
    "utterance": 2,
    "frame": 3,
}
_CANDIDATE_KINDS = tuple(_KIND_PRIORITY)
_PUNCTUATION = re.compile(r"[，。；、,.;:!?！？\s]+")


class _PlanModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PlannedClip(_PlanModel):
    beat_id: str = Field(min_length=1, max_length=64)
    segment_id: str | None = Field(default=None, max_length=300)
    media_id: str | None = Field(default=None, max_length=64)
    source_in_ms: int | None = Field(default=None, ge=0)
    source_out_ms: int | None = Field(default=None, ge=0)
    speed: float = Field(default=1.0, ge=0.25, le=4.0)
    reason: str = ""

    @model_validator(mode="after")
    def has_source(self) -> "PlannedClip":
        if not self.segment_id and not self.media_id:
            raise ValueError("clip 需要 segment_id 或 media_id")
        if (
            self.source_in_ms is not None
            and self.source_out_ms is not None
            and self.source_out_ms <= self.source_in_ms
        ):
            raise ValueError("source_out_ms 必须大于 source_in_ms")
        return self


class PlannedText(_PlanModel):
    beat_id: str = Field(min_length=1, max_length=64)
    content: str = Field(min_length=1, max_length=5000)
    role: TextRole = "caption"
    position: Literal["bottom", "center", "top"] = "bottom"
    duration_ms: int = Field(default=3000, gt=0, le=60_000)


class ClipPlanResponse(_PlanModel):
    action: Literal["clip_plan"] = "clip_plan"
    summary: str = ""
    clips: list[PlannedClip] = Field(default_factory=list, max_length=80)
    texts: list[PlannedText] = Field(default_factory=list, max_length=80)


@dataclass
class PlannerResult:
    plan: ClipPlanResponse | None = None
    attempts: int = 0
    errors: list[str] = field(default_factory=list)
    raw_text: str = ""
    tokens_in: int = 0
    tokens_out: int = 0
    reasoning_tokens: int = 0
    cost_usd: float = 0.0
    budget: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.plan is not None


# ---------------------------------------------------------------------------
# Deterministic candidate retrieval
# ---------------------------------------------------------------------------


def build_beat_candidates(
    db,
    *,
    project_id: str,
    document,
    beat: Beat,
    exclude_ranges: list[tuple[str, int, int]] | None = None,
    limit: int = 5,
) -> list[dict[str, Any]]:
    """Return a short, compact candidate list for one beat.

    ``exclude_ranges`` are ``(media_id, start_ms, end_ms)`` already used by
    earlier stages; overlapping candidates are dropped when possible.
    """

    exclude = list(exclude_ranges or [])
    assets = {
        str(asset.source.media_id): asset
        for asset in document.assets.items
        if asset.source.media_id
    }
    media_ids = [mid for mid in beat.preferred_media_ids if mid in assets]
    if not media_ids:
        media_ids = [
            str(asset.source.media_id)
            for asset in document.assets.items
            if asset.type == "video" and asset.source.media_id
        ][:3]
    if not media_ids:
        return []

    beat_tokens = _keywords(
        " ".join(
            [
                beat.purpose,
                beat.description,
                beat.mood,
                beat.notes,
            ]
        )
    )
    rows = db.execute(
        select(AnalysisChunk)
        .where(
            AnalysisChunk.project_id == project_id,
            AnalysisChunk.is_active.is_(True),
            AnalysisChunk.media_id.in_(media_ids),
            AnalysisChunk.kind.in_(_CANDIDATE_KINDS),
            AnalysisChunk.start_ms.is_not(None),
            AnalysisChunk.end_ms.is_not(None),
        )
        .limit(400)
    ).scalars().all()

    ranked: list[tuple[float, int, AnalysisChunk]] = []
    for chunk in rows:
        if chunk.start_ms is None or chunk.end_ms is None:
            continue
        if chunk.end_ms <= chunk.start_ms:
            continue
        if _overlaps_excluded(chunk.media_id, chunk.start_ms, chunk.end_ms, exclude):
            continue
        score = len(beat_tokens & _keywords(chunk.text))
        if chunk.kind == "moment":
            score += 1
        ranked.append((score, _KIND_PRIORITY.get(chunk.kind, 9), chunk))
    ranked.sort(
        key=lambda item: (-item[0], item[1], item[2].start_ms or 0)
    )

    candidates: list[dict[str, Any]] = []
    # Reserve slots for one long asset window per media. A beat's target may
    # be 10-15s while individual semantic chunks are 2-3s; the planner must
    # still have at least one way to fill the beat duration.
    asset_slots = min(
        max(1, limit - 1), max(2, len(media_ids) * 4)
    )
    chunk_limit = max(1, limit - asset_slots)
    for score, _priority, chunk in ranked:
        if len(candidates) >= chunk_limit:
            break
        candidates.append(
            {
                "segment_id": make_segment_id(chunk.run_id, chunk.chunk_key),
                "media_id": chunk.media_id,
                "start_ms": chunk.start_ms,
                "end_ms": chunk.end_ms,
                "kind": chunk.kind,
                "description": _short(chunk.text, 160),
                "score": round(float(score), 2),
            }
        )

    # Asset-level fallbacks cover projects with no usable analysis chunks.
    # Offer several non-overlapping windows so later stages still have room.
    per_media_asset = max(1, asset_slots // max(1, len(media_ids)))
    for media_id in media_ids:
        if len(candidates) >= limit:
            break
        asset = assets.get(media_id)
        if asset is None:
            continue
        duration = _asset_duration(asset)
        suggested = max(1000, int(beat.target_duration_ms or 3000))
        starts = [0]
        if duration:
            starts = list(range(0, max(1, duration), suggested))[:20]
        added_for_media = 0
        for start in starts:
            if len(candidates) >= limit or added_for_media >= per_media_asset:
                break
            end = (
                min(duration, start + suggested)
                if duration
                else start + suggested
            )
            if end <= start:
                continue
            if _overlaps_excluded(media_id, start, end, exclude):
                continue
            candidates.append(
                {
                    "segment_id": None,
                    "media_id": media_id,
                    "start_ms": start,
                    "end_ms": end,
                    "kind": "asset",
                    "description": asset.name,
                    "score": 0.0,
                }
            )
            added_for_media += 1
    return candidates[:limit]


def validate_clip_plan(
    plan: ClipPlanResponse,
    brief: StorylineBrief,
    candidates_by_beat: dict[str, list[dict[str, Any]]],
) -> list[str]:
    beats = [beat for act in brief.acts for beat in act.beats]
    beat_ids = {beat.beat_id for beat in beats}
    issues: list[str] = []
    if not plan.clips:
        issues.append("clip_plan.clips 不能为空")
    covered: set[str] = set()
    resolved_ranges: list[tuple[str, str, int, int]] = []
    for clip in plan.clips:
        if clip.beat_id not in beat_ids:
            issues.append(f"未知 beat_id：{clip.beat_id}")
            continue
        covered.add(clip.beat_id)
        candidates = candidates_by_beat.get(clip.beat_id) or []
        matched = None
        if clip.segment_id:
            matched = next(
                (
                    item
                    for item in candidates
                    if item.get("segment_id") == clip.segment_id
                ),
                None,
            )
            if matched is None:
                issues.append(
                    f"beat {clip.beat_id} 的 segment_id 不在候选里："
                    f"{clip.segment_id}"
                )
                continue
            if clip.media_id and clip.media_id != matched.get("media_id"):
                issues.append(
                    f"beat {clip.beat_id} 的 segment/media 不一致"
                )
        elif clip.media_id:
            if clip.source_in_ms is None or clip.source_out_ms is None:
                issues.append(
                    f"beat {clip.beat_id} 使用 media_id 时必须给入出点"
                )
                continue
            # Several asset windows may share one media_id; match the one
            # that actually contains the requested range.
            matched = next(
                (
                    item
                    for item in candidates
                    if item.get("media_id") == clip.media_id
                    and item.get("start_ms") is not None
                    and item.get("end_ms") is not None
                    and int(item["start_ms"]) <= clip.source_in_ms
                    and clip.source_out_ms <= int(item["end_ms"])
                ),
                None,
            )
            if matched is None:
                issues.append(
                    f"beat {clip.beat_id} 的入出点不在候选范围内："
                    f"{clip.media_id} "
                    f"{clip.source_in_ms}-{clip.source_out_ms}"
                )
                continue
        else:
            issues.append(f"beat {clip.beat_id} 的 clip 没有来源")
            continue

        if matched is not None:
            start = matched.get("start_ms")
            end = matched.get("end_ms")
            in_ms = (
                clip.source_in_ms
                if clip.source_in_ms is not None
                else start
            )
            out_ms = (
                clip.source_out_ms
                if clip.source_out_ms is not None
                else end
            )
            if in_ms is None or out_ms is None or out_ms <= in_ms:
                issues.append(f"beat {clip.beat_id} 的入出点无效")
            elif start is not None and end is not None and (
                in_ms < start or out_ms > end
            ):
                issues.append(
                    f"beat {clip.beat_id} 的入出点超出候选范围 "
                    f"{start}-{end}"
                )
            if (
                in_ms is not None
                and out_ms is not None
                and out_ms > in_ms
                and matched.get("media_id")
            ):
                resolved_ranges.append(
                    (
                        clip.beat_id,
                        str(matched["media_id"]),
                        int(in_ms),
                        int(out_ms),
                    )
                )
    # Per-beat duration is deliberately *not* a hard rejection: a 2.5s beat
    # may legitimately use a 1s insert. The stage-level total (checked by the
    # acceptance pass) is the real pacing constraint.
    for index, left in enumerate(resolved_ranges):
        for right in resolved_ranges[index + 1 :]:
            if left[1] != right[1]:
                continue
            overlap = min(left[3], right[3]) - max(left[2], right[2])
            if overlap <= 0:
                continue
            shorter = min(left[3] - left[2], right[3] - right[2])
            if shorter <= 0 or overlap / shorter < 0.8:
                # A small shared context is usually intentional; only
                # near-identical reuse counts as a duplicate.
                continue
            issues.append(
                f"beat {left[0]} 与 beat {right[0]} "
                "使用了几乎相同的素材区间"
            )
    missing = sorted(beat_ids - covered)
    if missing:
        issues.append("以下 beat 没有选择片段：" + ", ".join(missing))
    for text in plan.texts:
        if text.beat_id not in beat_ids:
            issues.append(f"文字引用了未知 beat_id：{text.beat_id}")
    return issues


def plan_to_operations(plan: ClipPlanResponse) -> list[Any]:
    clips = [
        AddClip(
            segment_id=clip.segment_id,
            media_id=clip.media_id,
            source_in_ms=clip.source_in_ms,
            source_out_ms=clip.source_out_ms,
            target_beat_id=clip.beat_id,
            target_track="v1",
            speed=clip.speed,
            reason=clip.reason,
        )
        for clip in plan.clips
    ]
    texts = [
        AddText(
            content=text.content,
            target_beat_id=text.beat_id,
            role=text.role,
            position=text.position,
            duration_ms=text.duration_ms,
        )
        for text in plan.texts
    ]
    # Clips first so target_beat_id text placement can resolve beat windows.
    return [*clips, *texts]


# ---------------------------------------------------------------------------
# Planner
# ---------------------------------------------------------------------------


class BriefPlanner:
    def __init__(
        self,
        llm: EditPlanLLM,
        *,
        budget: BriefBudget | None = None,
        max_attempts: int = 2,
    ) -> None:
        self.llm = llm
        self.budget_template = budget or BriefBudget(
            max_llm_calls=3,
            max_tool_calls=0,
            max_searches=0,
            max_total_tokens=60_000,
            max_cost_usd=0.60,
        )
        self.max_attempts = max(1, max_attempts)

    def plan_stage(
        self,
        brief: StorylineBrief,
        candidates_by_beat: dict[str, list[dict[str, Any]]],
        *,
        used_ranges: list[str] | None = None,
        validator: Callable[[ClipPlanResponse], list[str]] | None = None,
    ) -> PlannerResult:
        budget = self.budget_template.fresh()
        budget.start()
        budgeted = BudgetedEditPlanLLM(self.llm, budget)
        errors: list[str] = []
        raw_text = ""
        tokens_in = 0
        tokens_out = 0
        reasoning_tokens = 0
        cost = 0.0
        repair_error: str | None = None

        for attempt in range(1, self.max_attempts + 1):
            prompt = build_brief_planner_prompt(
                brief,
                candidates_by_beat,
                used_ranges or [],
                repair_error=repair_error,
            )
            try:
                result = budgeted.complete(
                    stage="brief_planner",
                    prompt=prompt,
                    context={
                        "brief": brief.model_dump(mode="json"),
                        "candidates": candidates_by_beat,
                        "used_ranges": list(used_ranges or []),
                    },
                )
            except BudgetExceeded as exc:
                errors.append(f"预算耗尽：{exc.message}")
                break
            except Exception as exc:  # noqa: BLE001 - model boundary
                errors.append(f"模型调用失败：{exc}")
                repair_error = errors[-1]
                continue

            raw_text = result.text
            tokens_in += result.tokens_in
            tokens_out += result.tokens_out
            reasoning_tokens += int(
                getattr(result, "reasoning_tokens", 0) or 0
            )
            cost += result.cost_usd
            payload = extract_json_object(result.text)
            if payload is None:
                errors.append("模型输出不是合法 JSON 对象")
                repair_error = errors[-1]
                continue
            try:
                plan = ClipPlanResponse.model_validate(payload)
            except ValidationError as exc:
                errors.append(_format_validation_error(exc))
                repair_error = errors[-1]
                continue

            issues = validate_clip_plan(plan, brief, candidates_by_beat)
            if not issues and validator is not None:
                issues = list(validator(plan))
            if issues:
                errors.append("；".join(issues))
                repair_error = errors[-1]
                continue
            return PlannerResult(
                plan=plan,
                attempts=attempt,
                errors=errors,
                raw_text=raw_text,
                tokens_in=tokens_in,
                tokens_out=tokens_out,
                reasoning_tokens=reasoning_tokens,
                cost_usd=round(cost, 6),
                budget=budget.snapshot(),
            )

        return PlannerResult(
            plan=None,
            attempts=self.max_attempts,
            errors=errors,
            raw_text=raw_text,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            reasoning_tokens=reasoning_tokens,
            cost_usd=round(cost, 6),
            budget=budget.snapshot(),
        )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _keywords(text: str) -> set[str]:
    cleaned = (text or "").casefold()
    tokens: set[str] = set()
    for part in _PUNCTUATION.split(cleaned):
        if len(part) < 2:
            continue
        if any("一" <= char <= "鿿" for char in part):
            tokens.update(
                part[index : index + 2] for index in range(len(part) - 1)
            )
        else:
            tokens.add(part)
    return tokens


def _short(text: str, limit: int) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[:limit] + "…"


def _asset_duration(asset: EditingAsset) -> int | None:
    if asset.analysis.duration_ms is not None:
        return asset.analysis.duration_ms
    if asset.source.probe is not None:
        return asset.source.probe.duration_ms
    return None


def _overlaps_excluded(
    media_id: str,
    start_ms: int,
    end_ms: int,
    excluded: list[tuple[str, int, int]],
) -> bool:
    shorter = end_ms - start_ms
    if shorter <= 0:
        return False
    for media, used_start, used_end in excluded:
        if media != media_id:
            continue
        overlap = min(end_ms, used_end) - max(start_ms, used_start)
        used_shorter = used_end - used_start
        if overlap <= 0 or used_shorter <= 0:
            continue
        if overlap / min(shorter, used_shorter) >= 0.8:
            return True
    return False


def _format_validation_error(exc: ValidationError) -> str:
    lines: list[str] = []
    for error in exc.errors()[:10]:
        location = ".".join(str(part) for part in error.get("loc", ()))
        message = str(error.get("msg", "参数错误"))
        lines.append(f"{location}: {message}" if location else message)
    return "；".join(lines)


__all__ = [
    "BriefPlanner",
    "ClipPlanResponse",
    "PlannedClip",
    "PlannedText",
    "PlannerResult",
    "build_beat_candidates",
    "plan_to_operations",
    "validate_clip_plan",
]