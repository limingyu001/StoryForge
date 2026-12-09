"""Bounded initial context for one editing-agent turn.

Read tools are authoritative; this module only packages their compact results.
It never loads the full ``project.json`` into the prompt:
``target_items`` are capped, the timeline window is capped, and act/global
targets stay selector-level (the compiler expands them deterministically).
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.agents.director.revision_contracts import DetailEditInstruction, EditTarget


class ContextLimits(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_target_items: int = Field(default=20, ge=1, le=200)
    max_window_items: int = Field(default=80, ge=0, le=400)
    item_window_ms: int = Field(default=5000, ge=0)
    time_range_window_ms: int = Field(default=2000, ge=0)
    shot_window_shots: int = Field(default=1, ge=0, le=5)
    max_transcript_summaries: int = Field(default=10, ge=0, le=100)
    max_user_edits: int = Field(default=100, ge=0, le=500)
    max_pages: int = Field(default=5, ge=1, le=20)


class ContextProject(BaseModel):
    id: str
    name: str = ""
    revision: int = 0
    schema_version: str = ""


class ContextSequence(BaseModel):
    id: str
    name: str = ""
    revision: int = 0
    duration_ms: int = 0
    fps: int = 30
    locked: bool = False


class ContextBinding(BaseModel):
    ready: bool = False
    plan_job_id: str | None = None
    plan_revision: int | None = None
    first_cut_at: str | None = None
    shot_count: int = 0
    needs_reconcile: bool = False


class ContextTargets(BaseModel):
    selectors: list[dict[str, Any]] = Field(default_factory=list)
    shot_keys: list[str] = Field(default_factory=list)
    item_ids: list[str] = Field(default_factory=list)
    counts: dict[str, int] = Field(default_factory=dict)
    truncated: bool = False
    unresolved: list[str] = Field(default_factory=list)


class ContextTimelineWindow(BaseModel):
    start_ms: int = 0
    end_ms: int = 0
    items: list[dict[str, Any]] = Field(default_factory=list)
    truncated: bool = False


class ContextLocks(BaseModel):
    sequence_locked: bool = False
    locked_track_ids: list[str] = Field(default_factory=list)
    muted_track_ids: list[str] = Field(default_factory=list)
    hidden_track_ids: list[str] = Field(default_factory=list)


class AgentContext(BaseModel):
    project: ContextProject
    sequence: ContextSequence
    binding: ContextBinding = Field(default_factory=ContextBinding)
    targets: ContextTargets = Field(default_factory=ContextTargets)
    target_items: list[dict[str, Any]] = Field(default_factory=list)
    timeline_window: ContextTimelineWindow = Field(
        default_factory=ContextTimelineWindow
    )
    capabilities: dict[str, Any] = Field(default_factory=dict)
    text_styles: list[dict[str, Any]] = Field(default_factory=list)
    transcripts: list[dict[str, Any]] = Field(default_factory=list)
    locks: ContextLocks = Field(default_factory=ContextLocks)
    user_edits: list[dict[str, Any]] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class ContextBuildError(RuntimeError):
    def __init__(self, tool: str, error: dict[str, Any]) -> None:
        message = error.get("message") or f"{tool} 失败"
        super().__init__(message)
        self.tool = tool
        self.error = error


def _call(executor, tool: str, args: dict[str, Any] | None = None) -> Any:
    response = executor.execute(tool, args or {})
    if not response.get("ok"):
        raise ContextBuildError(tool, response.get("error") or {})
    return response.get("result") or {}


def _flatten_timeline(payload: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        item
        for track in payload.get("tracks", [])
        for item in track.get("items", [])
    ]


def _load_timeline(executor, limits: ContextLimits) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for page in range(1, limits.max_pages + 1):
        payload = _call(
            executor,
            "read_timeline",
            {"page": page, "page_size": 200},
        )
        items.extend(_flatten_timeline(payload))
        if not payload.get("has_more"):
            break
    return items


def _instruction_targets(instruction: DetailEditInstruction) -> list[EditTarget]:
    targets = list(instruction.targets)
    seen = {target.model_dump_json() for target in targets}
    for target in instruction.intent.targets:
        key = target.model_dump_json()
        if key not in seen:
            targets.append(target)
            seen.add(key)
    return targets


def _resolve_target_ids(
    *,
    instruction: DetailEditInstruction,
    shots: list[dict[str, Any]],
    items: list[dict[str, Any]],
) -> tuple[set[str], set[str], list[str], list[dict[str, Any]]]:
    by_id = {item["id"]: item for item in items}
    shots_by_key = {str(shot["shot_key"]): shot for shot in shots}
    target_ids: set[str] = set()
    shot_keys: set[str] = set()
    unresolved: list[str] = []
    selectors: list[dict[str, Any]] = []

    for target in _instruction_targets(instruction):
        selectors.append(target.model_dump(mode="json"))
        if target.type == "item" and target.item_id:
            if target.item_id in by_id:
                target_ids.add(target.item_id)
            else:
                unresolved.append(target.item_id)
        elif target.type == "shot" and target.shot_key:
            entry = shots_by_key.get(target.shot_key)
            if entry is None:
                unresolved.append(target.shot_key)
                continue
            shot_keys.add(target.shot_key)
            for key in ("clip_item_ids", "text_item_ids", "item_ids"):
                for item_id in entry.get(key) or []:
                    if item_id in by_id:
                        target_ids.add(str(item_id))
        elif target.type == "act" and target.act_id:
            matched = [
                shot
                for shot in shots
                if shot.get("act_id") == target.act_id
            ]
            if not matched:
                unresolved.append(target.act_id)
            for shot in matched:
                shot_keys.add(str(shot["shot_key"]))
                for key in ("clip_item_ids", "text_item_ids", "item_ids"):
                    for item_id in shot.get(key) or []:
                        if item_id in by_id:
                            target_ids.add(str(item_id))
        elif target.type == "time_range" and target.time_range_ms:
            start, end = target.time_range_ms
            for item in items:
                if item["start_ms"] < end and item["end_ms"] > start:
                    target_ids.add(item["id"])
                    if item.get("shot_key"):
                        shot_keys.add(str(item["shot_key"]))
        elif target.type == "global":
            for item in items:
                target_ids.add(item["id"])
                if item.get("shot_key"):
                    shot_keys.add(str(item["shot_key"]))
        else:
            unresolved.append(target.type)

    return target_ids, shot_keys, unresolved, selectors


def _shot_ranges(items: list[dict[str, Any]]) -> list[tuple[str, int, int]]:
    ranges: dict[str, list[int]] = {}
    for item in items:
        shot_key = item.get("shot_key")
        if not shot_key:
            continue
        span = ranges.setdefault(str(shot_key), [item["start_ms"], item["end_ms"]])
        span[0] = min(span[0], item["start_ms"])
        span[1] = max(span[1], item["end_ms"])
    return sorted(
        ((key, span[0], span[1]) for key, span in ranges.items()),
        key=lambda entry: entry[1],
    )


def _window_for_targets(
    *,
    targets: ContextTargets,
    items: list[dict[str, Any]],
    limits: ContextLimits,
) -> tuple[int, int] | None:
    if not targets.item_ids and not targets.shot_keys:
        return None
    ranges = _shot_ranges(items)
    by_key = {key: (start, end) for key, start, end in ranges}
    selector_types = {selector["type"] for selector in targets.selectors}

    if "time_range" in selector_types:
        selected_ranges = [
            selector["time_range_ms"]
            for selector in targets.selectors
            if selector["type"] == "time_range"
            and selector.get("time_range_ms")
        ]
        if not selected_ranges:
            return None
        start = min(value[0] for value in selected_ranges)
        end = max(value[1] for value in selected_ranges)
        return (
            max(0, start - limits.time_range_window_ms),
            end + limits.time_range_window_ms,
        )

    if "global" in selector_types:
        return None

    starts: list[int] = []
    ends: list[int] = []
    if "shot" in selector_types or "act" in selector_types:
        keys = [key for key, _start, _end in ranges]
        wanted = [key for key in targets.shot_keys if key in by_key]
        for key in wanted:
            index = keys.index(key)
            low = max(0, index - limits.shot_window_shots)
            high = min(len(keys) - 1, index + limits.shot_window_shots)
            for nearby in keys[low : high + 1]:
                starts.append(by_key[nearby][0])
                ends.append(by_key[nearby][1])
    if not starts:
        for item in items:
            if item["id"] in targets.item_ids:
                starts.append(item["start_ms"])
                ends.append(item["end_ms"])
    if not starts:
        return None
    return (
        max(0, min(starts) - limits.item_window_ms),
        max(ends) + limits.item_window_ms,
    )


def _trim_item(item: dict[str, Any]) -> dict[str, Any]:
    """Long envelopes are summarized instead of pasted point by point."""

    points = item.get("audio_envelope")
    if item.get("kind") == "clip" and isinstance(points, list) and len(points) > 8:
        trimmed = dict(item)
        trimmed["audio_envelope"] = None
        trimmed["audio_envelope_summary"] = {
            "point_count": len(points),
            "first": points[0],
            "last": points[-1],
        }
        return trimmed
    return item


def _item_ref(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": item["id"],
        "kind": item["kind"],
        "track_id": item.get("track_id"),
        "track_type": item.get("track_type"),
        "start_ms": item.get("start_ms"),
        "end_ms": item.get("end_ms"),
        "shot_key": item.get("shot_key"),
        "text_preview": item.get("text_preview"),
        "text_role": item.get("text_role"),
        "effect_types": list(item.get("effect_types") or []),
    }


def build_agent_context(
    executor,
    instruction: DetailEditInstruction,
    *,
    limits: ContextLimits | None = None,
    include_capabilities: bool = True,
    include_transcripts: bool = True,
) -> AgentContext:
    limits = limits or ContextLimits()
    brief = _call(executor, "get_project_brief")
    binding_payload = _call(executor, "read_binding")
    timeline = _load_timeline(executor, limits)

    shots = list(binding_payload.get("shots") or [])
    target_ids, shot_keys, unresolved, selectors = _resolve_target_ids(
        instruction=instruction,
        shots=shots,
        items=timeline,
    )

    by_id = {item["id"]: item for item in timeline}
    ordered_target_ids = sorted(
        target_ids,
        key=lambda item_id: by_id[item_id]["start_ms"],
    )
    selected_ids = ordered_target_ids[: limits.max_target_items]
    truncated = len(ordered_target_ids) > len(selected_ids)

    warnings = list(brief.get("warnings") or [])
    warnings.extend(binding_payload.get("warnings") or [])
    if unresolved:
        warnings.append(
            "以下目标在时间线/绑定中不存在：" + ", ".join(unresolved)
        )
    if truncated:
        warnings.append(
            f"目标有 {len(ordered_target_ids)} 个，上下文只放入前 "
            f"{len(selected_ids)} 个；编译器会按选择器展开其余目标"
        )

    target_items = [
        _trim_item(_call(executor, "read_item", {"item_id": item_id}))
        for item_id in selected_ids
    ]

    targets = ContextTargets(
        selectors=selectors,
        shot_keys=sorted(shot_keys),
        item_ids=selected_ids,
        counts={
            "selectors": len(selectors),
            "shot_keys": len(shot_keys),
            "item_ids": len(target_ids),
        },
        truncated=truncated,
        unresolved=unresolved,
    )

    window = ContextTimelineWindow()
    window_range = _window_for_targets(
        targets=targets,
        items=timeline,
        limits=limits,
    )
    if window_range is not None:
        start_ms, end_ms = window_range
        payload = _call(
            executor,
            "read_timeline",
            {
                "start_ms": max(0, start_ms),
                "end_ms": max(0, end_ms),
                "page_size": 200,
            },
        )
        target_set = set(selected_ids)
        window_items = [
            _item_ref(item)
            for item in _flatten_timeline(payload)
            if item["id"] not in target_set
        ]
        if len(window_items) > limits.max_window_items:
            window_items = window_items[: limits.max_window_items]
            window.truncated = True
        window = ContextTimelineWindow(
            start_ms=start_ms,
            end_ms=end_ms,
            items=window_items,
            truncated=window.truncated,
        )

    user_edits = [
        {
            "item_id": item["id"],
            "shot_key": item.get("shot_key"),
            "kind": item["kind"],
            "track_type": item.get("track_type"),
            "start_ms": item.get("start_ms"),
            "end_ms": item.get("end_ms"),
            "created_by": item.get("created_by"),
            "updated_by": item.get("updated_by"),
        }
        for item in timeline
        if item.get("user_modified")
    ][: limits.max_user_edits]

    capabilities = (
        _call(executor, "list_capabilities") if include_capabilities else {}
    )
    styles_payload = _call(executor, "list_text_styles")
    transcripts_payload = (
        _call(executor, "list_transcripts") if include_transcripts else {}
    )

    sequence = brief.get("sequence") or {}
    project = {
        "id": brief.get("project_id", ""),
        "name": brief.get("project_name", ""),
        "revision": brief.get("revision", 0),
        "schema_version": brief.get("schema_version", ""),
    }
    tracks = list(brief.get("tracks") or [])
    format_info = sequence.get("format") or {}

    return AgentContext(
        project=ContextProject(**project),
        sequence=ContextSequence(
            id=sequence.get("id", ""),
            name=sequence.get("name", ""),
            revision=sequence.get("revision", 0),
            duration_ms=sequence.get("duration_ms", 0),
            fps=format_info.get("fps", 30),
            locked=bool(sequence.get("locked")),
        ),
        binding=ContextBinding(
            ready=bool(binding_payload.get("ready")),
            plan_job_id=binding_payload.get("plan_job_id"),
            plan_revision=binding_payload.get("plan_revision"),
            first_cut_at=binding_payload.get("first_cut_at"),
            shot_count=binding_payload.get("shot_count", 0),
            needs_reconcile=bool(binding_payload.get("needs_reconcile")),
        ),
        targets=targets,
        target_items=target_items,
        timeline_window=window,
        capabilities=capabilities,
        text_styles=list(styles_payload.get("styles") or []),
        transcripts=list(
            (transcripts_payload.get("transcripts") or [])
        )[: limits.max_transcript_summaries],
        locks=ContextLocks(
            sequence_locked=bool(sequence.get("locked")),
            locked_track_ids=[
                track["id"] for track in tracks if track["state"]["locked"]
            ],
            muted_track_ids=[
                track["id"] for track in tracks if track["state"]["muted"]
            ],
            hidden_track_ids=[
                track["id"] for track in tracks if track["state"]["hidden"]
            ],
        ),
        user_edits=user_edits,
        warnings=list(dict.fromkeys(warnings)),
    )


__all__ = [
    "AgentContext",
    "ContextBinding",
    "ContextBuildError",
    "ContextLimits",
    "ContextLocks",
    "ContextProject",
    "ContextSequence",
    "ContextTargets",
    "ContextTimelineWindow",
    "build_agent_context",
]