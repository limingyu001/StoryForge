"""Deterministic validation rules R01-R14 (docs section 5).

No model calls, no I/O, no clocks. The validator reads structured fields only,
so ``validating`` finishes in seconds and its output can be replayed.

``parse_plan`` also covers R01's "JSON parseable / no extra top-level keys"
half by turning a Pydantic failure into a structured E010 issue.
"""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from app.agents.director.contracts import PLAN_SCHEMA_VERSION, DirectorInput, DirectorPlan
from app.agents.director.errors import ValidationReport
from app.agents.director.index_view import IndexView


def parse_plan(raw: str | dict[str, Any]) -> tuple[DirectorPlan | None, ValidationReport]:
    """R01: parse a model output. Returns ``(plan, report_with_E010_on_failure)``."""

    report = ValidationReport()
    try:
        if isinstance(raw, str):
            plan = DirectorPlan.model_validate_json(raw)
        else:
            plan = DirectorPlan.model_validate(raw)
    except ValidationError as exc:
        report.add(
            "R01",
            "E010",
            "方案 JSON 无法解析或含多余/非法字段: " + _first_error(exc),
        )
        return None, report
    except (TypeError, ValueError) as exc:  # pragma: no cover - defensive
        report.add("R01", "E010", f"方案 JSON 无法解析: {exc}")
        return None, report
    return plan, report


def _first_error(exc: ValidationError) -> str:
    for error in exc.errors():
        location = ".".join(str(part) for part in error.get("loc", ()))
        return f"{location}: {error.get('msg', 'invalid')}"
    return "invalid"


def _subtitle_window(shot_source_ms: int, in_offset: int, out_offset: int) -> tuple[int, int]:
    """Resolve offsets; a non-positive ``out_offset`` counts back from the end."""

    effective_out = shot_source_ms + out_offset if out_offset <= 0 else out_offset
    return in_offset, effective_out


def validate_plan(
    plan: DirectorPlan,
    inp: DirectorInput,
    view: IndexView,
) -> ValidationReport:
    report = ValidationReport()
    constraints = inp.constraints
    target = inp.intent.target_duration_ms

    _r01(plan, report)
    _r02_r03(plan, inp, view, report)
    _r04(plan, report)
    _r05_r13(plan, view, report)
    _r06(plan, report)
    _r07(plan, inp, report)
    _r08(plan, inp, report)
    _r09_r14(plan, report)
    _r10(plan, inp, report)
    _r11(plan, inp, report)
    _r12(plan, report)
    return report


# -- individual rules ----------------------------------------------------


def _r01(plan: DirectorPlan, report: ValidationReport) -> None:
    if plan.schema_version != PLAN_SCHEMA_VERSION:
        report.add("R01", "E010", f"schema_version 应为 {PLAN_SCHEMA_VERSION}")
    if not plan.shots:
        report.add("R01", "E010", "shots 不能为空")
    if not plan.story.acts:
        report.add("R01", "E010", "story.acts 不能为空")
    if plan.status == "degraded" and not plan.degraded_reason:
        report.add("R01", "E010", "degraded 方案缺少 degraded_reason")
    keys = [shot.shot_key for shot in plan.shots]
    if any(not key for key in keys):
        report.add("R01", "E010", "每个镜头都必须有 shot_key")
    if len(keys) != len(set(keys)):
        report.add("R01", "E010", "shot_key 不能重复")


def _r02_r03(
    plan: DirectorPlan,
    inp: DirectorInput,
    view: IndexView,
    report: ValidationReport,
) -> None:
    for shot in plan.shots:
        duration = view.duration_of(shot.source.media_id)
        if duration is None:
            report.add(
                "R02",
                "E011",
                f"media_id {shot.source.media_id!r} 不在 index 素材清单中",
                shot_id=shot.shot_id,
                act_id=shot.act_id,
            )
        elif shot.source.out_ms > duration:
            report.add(
                "R02",
                "E011",
                f"out_ms={shot.source.out_ms} 超出素材时长 {duration}",
                shot_id=shot.shot_id,
                act_id=shot.act_id,
            )
        screen = shot.screen_ms
        if screen < inp.constraints.min_shot_ms or screen > inp.constraints.max_shot_ms:
            report.add(
                "R03",
                "E012",
                f"镜头时长 {screen:.0f}ms 超出 "
                f"[{inp.constraints.min_shot_ms}, {inp.constraints.max_shot_ms}]",
                shot_id=shot.shot_id,
                act_id=shot.act_id,
            )


def _r04(plan: DirectorPlan, report: ValidationReport) -> None:
    act_map = {act.act_id: act for act in plan.story.acts}
    expected = 1
    for shot in plan.shots:
        if shot.shot_id != f"shot_{expected:04d}":
            report.add(
                "R04",
                "E013",
                f"shot_id 应为 shot_{expected:04d}，实际 {shot.shot_id}",
                shot_id=shot.shot_id,
                act_id=shot.act_id,
            )
        expected += 1
        act = act_map.get(shot.act_id)
        if act is None:
            report.add(
                "R04",
                "E013",
                f"act_id {shot.act_id!r} 不存在于 story.acts",
                shot_id=shot.shot_id,
                act_id=shot.act_id,
            )
        elif act.media_ids and shot.source.media_id not in act.media_ids:
            report.add(
                "R04",
                "E013",
                f"幕 {act.act_id} 的 media_ids 不含 {shot.source.media_id}",
                shot_id=shot.shot_id,
                act_id=shot.act_id,
            )


def _r05_r13(plan: DirectorPlan, view: IndexView, report: ValidationReport) -> None:
    for shot in plan.shots:
        refs = shot.evidence_refs
        if refs.empty():
            report.add(
                "R05",
                "E014",
                "evidence_refs 至少需要一个非空 ID",
                shot_id=shot.shot_id,
                act_id=shot.act_id,
            )
            continue
        for evidence_id in refs.all_ids():
            known = view.knows_id(evidence_id)
            if known is False:
                report.add(
                    "R05",
                    "E014",
                    f"证据 ID {evidence_id!r} 不在 index 中",
                    shot_id=shot.shot_id,
                    act_id=shot.act_id,
                )
            owner = view.owner_of(evidence_id)
            if owner and owner != shot.source.media_id:
                report.add(
                    "R13",
                    "E022",
                    f"证据 {evidence_id!r} 归属 {owner}，与 source.media_id "
                    f"{shot.source.media_id} 不一致",
                    shot_id=shot.shot_id,
                    act_id=shot.act_id,
                )


def _r06(plan: DirectorPlan, report: ValidationReport) -> None:
    order = {act.act_id: index for index, act in enumerate(plan.story.acts)}
    montage = plan.story.structure == "montage"
    last_act_rank = -1
    last_in: dict[str, int] = {}
    for shot in plan.shots:
        rank = order.get(shot.act_id)
        if rank is not None:
            if rank < last_act_rank and not montage:
                report.add(
                    "R06",
                    "E015",
                    "镜头跨幕交错但 story.structure 不是 montage",
                    shot_id=shot.shot_id,
                    act_id=shot.act_id,
                )
            last_act_rank = max(last_act_rank, rank)
        previous = last_in.get(shot.source.media_id)
        if previous is not None and shot.source.in_ms < previous and not montage:
            report.add(
                "R06",
                "E015",
                "同一素材内镜头时间点回退但 story.structure 不是 montage",
                shot_id=shot.shot_id,
                act_id=shot.act_id,
            )
        last_in[shot.source.media_id] = shot.source.in_ms


def _r07(plan: DirectorPlan, inp: DirectorInput, report: ValidationReport) -> None:
    target = inp.intent.target_duration_ms
    actual = plan.computed_duration_ms
    tolerance = target * 0.05
    if abs(actual - target) > tolerance:
        report.add(
            "R07",
            "E016",
            f"总时长 {actual:.0f}ms 与目标 {target}ms 偏差超过 ±5% "
            f"(差 {actual - target:+.0f}ms)",
        )
    # render_spec.total_duration_ms is advisory (4.6): the validator's
    # calculation wins and is written back by ``normalize_plan``. A mismatch is
    # therefore not an error here.


def _r08(plan: DirectorPlan, inp: DirectorInput, report: ValidationReport) -> None:
    limit = inp.constraints.max_subtitle_chars
    shot_map = {shot.shot_id: shot for shot in plan.shots}

    def check(text: str, shot_id: str, in_offset: int, out_offset: int) -> None:
        shot = shot_map.get(shot_id)
        if shot is None:
            report.add("R08", "E017", f"字幕引用了不存在的 shot {shot_id!r}")
            return
        if len(text) > limit:
            report.add(
                "R08",
                "E017",
                f"字幕 {len(text)} 字超过上限 {limit} 字",
                shot_id=shot_id,
                act_id=shot.act_id,
            )
        start, end = _subtitle_window(shot.source_ms, in_offset, out_offset)
        if start < 0 or end > shot.source_ms or start >= end:
            report.add(
                "R08",
                "E017",
                f"字幕区间 [{start}, {end}) 越出镜头 [0, {shot.source_ms})",
                shot_id=shot_id,
                act_id=shot.act_id,
            )

    for shot in plan.shots:
        if shot.subtitle:
            check(
                shot.subtitle.text,
                shot.shot_id,
                shot.subtitle.in_offset_ms,
                shot.subtitle.out_offset_ms,
            )
    for cue in plan.text_plan.subtitles:
        check(cue.text, cue.shot_id, cue.in_offset_ms, cue.out_offset_ms)

    # Gap rule applies between subtitles of the *same* shot; offsets are local
    # to a shot, so comparing across different shots would be meaningless.
    windows_by_shot: dict[str, list[tuple[int, int]]] = {}
    for cue in plan.text_plan.subtitles:
        shot = shot_map.get(cue.shot_id)
        if shot is None:
            continue
        start, end = _subtitle_window(
            shot.source_ms, cue.in_offset_ms, cue.out_offset_ms
        )
        windows_by_shot.setdefault(cue.shot_id, []).append((start, end))
    for shot_id, windows in windows_by_shot.items():
        windows.sort()
        for (_, previous_end), (next_start, _) in zip(windows, windows[1:]):
            if next_start - previous_end < 300:
                report.add(
                    "R08",
                    "E017",
                    "相邻两条字幕间隔不足 300ms",
                    shot_id=shot_id,
                )


def _r09_r14(plan: DirectorPlan, report: ValidationReport) -> None:
    cue_ids = {cue.cue_id for cue in plan.audio_plan.music_cues}
    if plan.audio_plan.mode == "native_only" and plan.audio_plan.music_cues:
        report.add("R09", "E018", "native_only 模式下 music_cues 必须为空")
    for shot in plan.shots:
        cue_id = shot.audio.music_cue_id
        if cue_id and cue_id not in cue_ids:
            report.add(
                "R09",
                "E018",
                f"music_cue_id {cue_id!r} 未在 audio_plan.music_cues 中定义",
                shot_id=shot.shot_id,
                act_id=shot.act_id,
            )

    cues = sorted(plan.audio_plan.music_cues, key=lambda c: c.in_ms)
    total = plan.render_spec.total_duration_ms
    for cue in cues:
        if cue.out_ms > total or cue.in_ms < 0 or cue.out_ms <= cue.in_ms:
            report.add(
                "R14",
                "E023",
                f"cue {cue.cue_id} 越出成片时间轴 [0, {total})",
                act_id=cue.act_id,
            )
    if len(cues) > 1 and all(
        cue.fade_in_ms == 0 and cue.fade_out_ms == 0 for cue in cues
    ):
        report.add(
            "R14",
            "E023",
            "多段 cue 之间缺少 fade 交叠，长片配乐会出现硬断点",
        )


def _r10(plan: DirectorPlan, inp: DirectorInput, report: ValidationReport) -> None:
    for shot in plan.shots:
        if not inp.constraints.allow_speed_change and shot.speed != 1.0:
            report.add(
                "R10",
                "E019",
                "allow_speed_change=false 时 speed 必须为 1.0",
                shot_id=shot.shot_id,
                act_id=shot.act_id,
            )
        if shot.transition_in == "cut" and shot.transition_ms != 0:
            report.add(
                "R10",
                "E019",
                "transition_in=cut 时 transition_ms 必须为 0",
                shot_id=shot.shot_id,
                act_id=shot.act_id,
            )
        if not 0 <= shot.transition_ms <= 800:
            report.add(
                "R10",
                "E019",
                f"transition_ms={shot.transition_ms} 超出 [0, 800]",
                shot_id=shot.shot_id,
                act_id=shot.act_id,
            )


def _r11(plan: DirectorPlan, inp: DirectorInput, report: ValidationReport) -> None:
    if len(plan.shots) > inp.constraints.max_shots:
        report.add(
            "R11",
            "E020",
            f"镜头数 {len(plan.shots)} 超过 max_shots={inp.constraints.max_shots}",
        )
    per_act: dict[str, int] = {}
    for shot in plan.shots:
        per_act[shot.act_id] = per_act.get(shot.act_id, 0) + 1
    for act_id, count in per_act.items():
        if count > inp.constraints.max_shots_per_act:
            report.add(
                "R11",
                "E020",
                f"幕 {act_id} 镜头数 {count} 超过 max_shots_per_act",
                act_id=act_id,
            )
    acts = len(plan.story.acts)
    if abs(acts - inp.constraints.target_acts) > 1:
        report.add(
            "R11",
            "E020",
            f"幕数 {acts} 偏离 target_acts={inp.constraints.target_acts} 超过 ±1",
        )


def _r12(plan: DirectorPlan, report: ValidationReport) -> None:
    by_media: dict[str, list[tuple[int, int, str]]] = {}
    for shot in plan.shots:
        by_media.setdefault(shot.source.media_id, []).append(
            (shot.source.in_ms, shot.source.out_ms, shot.shot_id)
        )
    for media_id, ranges in by_media.items():
        ranges.sort()
        for (_, prev_end, prev_id), (next_start, _, _) in zip(ranges, ranges[1:]):
            if next_start < prev_end:
                report.add(
                    "R12",
                    "E021",
                    f"素材 {media_id} 的区间被 {prev_id} 与后续镜头重叠使用",
                    shot_id=prev_id,
                )


def normalize_plan(plan: DirectorPlan, view: IndexView) -> DirectorPlan:
    """Write back the fields the validator owns (docs 4.6 / 4.7).

    ``render_spec.total_duration_ms`` is advisory in the model output; the
    deterministic calculation wins. ``self_check`` numeric fields are likewise
    recomputed from the final shots so a plan cannot misreport its own balance.
    """

    updated = plan.model_copy(deep=True)
    updated.render_spec.total_duration_ms = int(round(plan.computed_duration_ms))

    used_by_media: dict[str, int] = {}
    used_by_act: dict[str, int] = {}
    used_highlights: set[str] = set()
    for shot in plan.shots:
        used_by_media[shot.source.media_id] = (
            used_by_media.get(shot.source.media_id, 0) + shot.source_ms
        )
        used_by_act[shot.act_id] = used_by_act.get(shot.act_id, 0) + shot.source_ms
        used_highlights.update(shot.evidence_refs.moment_ids)

    total_source = view.total_source_ms or 1
    updated.self_check.coverage = round(
        sum(used_by_media.values()) / total_source, 4
    )
    updated.self_check.media_balance = {
        media_id: round(ms / total_source, 4) for media_id, ms in used_by_media.items()
    }
    act_targets = {act.act_id: act.target_ms for act in plan.story.acts}
    updated.self_check.act_balance = {
        act_id: (round(ms / act_targets[act_id], 4) if act_targets.get(act_id) else 0.0)
        for act_id, ms in used_by_act.items()
    }
    highlights = view.moment_ids
    updated.self_check.highlights_used = (
        round(len(used_highlights & highlights) / len(highlights), 4)
        if highlights
        else 0.0
    )
    return updated


def issues_for_prompt(report: ValidationReport) -> str:
    """Compact, deterministic error list handed back to the repairing model."""

    lines = [
        f"- {issue.rule}/{issue.code}"
        + (f" [{issue.shot_id}]" if issue.shot_id else "")
        + f": {issue.message}"
        for issue in report.errors
    ]
    return "\n".join(lines) or "(无错误)"
