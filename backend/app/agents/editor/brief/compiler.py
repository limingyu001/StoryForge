"""Compile an :class:`EditProposal` into one atomic transaction.

All-or-nothing: an unsupported operation, unresolved segment, protected user
edit or budget overflow aborts the whole proposal with an explicit outcome.
The compiler never drops an operation.

Mapping notes (v1):

* ``add_clip`` resolves ``segment_id`` or ``media_id`` to a project asset and
  emits ``add_item``; a missing target track is created with ``add_track`` and
  referenced by a local id.
* ``trim_clip`` / ``set_speed`` support ripple by shifting later items on the
  affected tracks. Extending moves downstream items first; shrinking updates
  the clip first, so neither direction transiently overlaps.
* ``replace_clip_source`` can only change the source range of the *same*
  asset; changing the asset is not a transaction primitive yet.
* ``add_pip`` is reported as unsupported until the renderer is verified.
* ``set_framing`` maps semantic mode/scale to ``ItemTransform`` numbers; the
  model never emits keyframes itself.

Design reference: ``docs/editing-agent-agentic-redesign.md`` §6.4.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Literal

from sqlalchemy import select

from app.agents.editor.audio_plan import build_duck_envelope
from app.agents.editor.brief.contracts import (
    AddClip,
    AddEffect,
    AddPip,
    AddText,
    AddTransition,
    EditProposal,
    MaterialSegment,
    MoveClip,
    RemoveTextItems,
    ReplaceClipSource,
    SetAudio,
    SetFraming,
    SetSpeed,
    SplitClip,
    TrimClip,
)
from app.agents.editor.tools.retrieval import parse_segment_id
from app.editing.effect_catalog import get_effect_spec
from app.editing.schema import (
    EditingAsset,
    EditingItem,
    ItemTransform,
    TextVisualStyle,
    TransformKeyframe,
    item_timeline_duration_ms,
    item_timeline_end_ms,
)
from app.editing.transition_catalog import get_spec as get_transition_spec
from app.models.analysis import AnalysisChunk
from app.schemas.editing import TransactionOperation

CompileOutcome = Literal[
    "needs_clarification", "unsupported", "conflict", "rejected"
]

_POSITION_Y = {"bottom": 82.0, "center": 50.0, "top": 18.0}
_TRACK_KEYS: dict[str, tuple[str, int, str]] = {
    "v1": ("video", 0, "V1"),
    "v2": ("video", 1, "V2"),
    "a1": ("audio", 0, "A1"),
    "a2": ("audio", 1, "A2"),
    "s1": ("subtitle", 0, "S1"),
}
_TRACK_TYPE_LABEL = {
    "video": "视频",
    "audio": "音频",
    "subtitle": "字幕",
    "overlay": "叠加",
}


class ProposalCompileError(Exception):
    def __init__(
        self,
        issues: list[str],
        *,
        outcome: CompileOutcome = "rejected",
        missing_capabilities: list[str] | None = None,
    ) -> None:
        super().__init__("；".join(issues) or outcome)
        self.issues = list(issues) or [outcome]
        self.outcome = outcome
        self.missing_capabilities = list(missing_capabilities or [])


@dataclass
class CompiledOperation:
    type: str
    target_item_ids: list[str] = field(default_factory=list)
    target_beat_ids: list[str] = field(default_factory=list)
    summary: str = ""


@dataclass
class CompiledProposal:
    operations: list[TransactionOperation]
    applied: list[CompiledOperation] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    beat_windows: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    created_count: int = 0
    affected_item_ids: list[str] = field(default_factory=list)
    deleted_item_ids: list[str] = field(default_factory=list)

    def summary(self) -> dict[str, Any]:
        return {
            "operation_count": len(self.operations),
            "created_count": self.created_count,
            "deleted_item_ids": list(self.deleted_item_ids),
            "affected_item_ids": list(self.affected_item_ids),
            "applied": [
                {
                    "type": entry.type,
                    "target_item_ids": list(entry.target_item_ids),
                    "target_beat_ids": list(entry.target_beat_ids),
                    "summary": entry.summary,
                }
                for entry in self.applied
            ],
            "beat_windows": {
                beat_id: list(windows)
                for beat_id, windows in self.beat_windows.items()
            },
            "warnings": list(self.warnings),
        }


def build_segment_resolver(
    db, project_id: str
) -> Callable[[str], MaterialSegment | None]:
    """Resolve an opaque ``segment_id`` to the analysis chunk behind it."""

    def resolve(segment_id: str) -> MaterialSegment | None:
        parsed = parse_segment_id(segment_id)
        if parsed is None:
            return None
        run_id, chunk_key = parsed
        chunk = db.execute(
            select(AnalysisChunk).where(
                AnalysisChunk.project_id == project_id,
                AnalysisChunk.run_id == run_id,
                AnalysisChunk.chunk_key == chunk_key,
            )
        ).scalar_one_or_none()
        if chunk is None:
            return None
        return MaterialSegment(
            segment_id=segment_id,
            run_id=chunk.run_id,
            media_id=chunk.media_id,
            kind=chunk.kind,
            start_ms=chunk.start_ms,
            end_ms=chunk.end_ms,
            description=chunk.text[:500],
        )

    return resolve


def compile_edit_proposal(
    proposal: EditProposal,
    *,
    document,
    sequence=None,
    resolve_segment: Callable[[str], MaterialSegment | None] | None = None,
    protect_user_edits: bool = True,
    max_operations: int = 200,
    max_affected_items: int = 150,
) -> CompiledProposal:
    sequence = sequence or (document.sequences[0] if document.sequences else None)
    if sequence is None:
        raise ProposalCompileError(
            ["工程没有序列"], outcome="unsupported"
        )
    state = _CompileState(
        document=document,
        sequence=sequence,
        resolve_segment=resolve_segment,
        protect_user_edits=protect_user_edits,
    )
    for operation in proposal.operations:
        state.compile(operation)

    if len(state.operations) > max_operations:
        raise ProposalCompileError(
            [
                f"提案编译出 {len(state.operations)} 个操作，"
                f"超过单次事务上限 {max_operations}；请合并或缩小目标"
            ],
            outcome="unsupported",
        )
    if len(state.affected_item_ids) > max_affected_items:
        raise ProposalCompileError(
            [
                f"提案影响 {len(state.affected_item_ids)} 个片段，"
                f"超过上限 {max_affected_items}"
            ],
            outcome="unsupported",
        )
    return CompiledProposal(
        operations=state.operations,
        applied=state.applied,
        warnings=state.warnings,
        beat_windows=state.beat_windows,
        created_count=state.created_count,
        affected_item_ids=sorted(state.affected_item_ids),
        deleted_item_ids=sorted(state.deleted_item_ids),
    )


# ---------------------------------------------------------------------------
# State
# ---------------------------------------------------------------------------


@dataclass
class _Indexed:
    track: Any
    item: EditingItem


class _CompileState:
    def __init__(
        self,
        *,
        document,
        sequence,
        resolve_segment: Callable[[str], MaterialSegment | None] | None,
        protect_user_edits: bool,
    ) -> None:
        self.document = document
        self.sequence = sequence
        self.resolve_segment = resolve_segment
        self.protect_user_edits = protect_user_edits
        self.index: dict[str, _Indexed] = {
            item.id: _Indexed(track=track, item=item)
            for track in sequence.tracks
            for item in track.items
        }
        self.asset_by_media: dict[str, EditingAsset] = {
            str(asset.source.media_id): asset
            for asset in document.assets.items
            if asset.source.media_id
        }
        self.asset_by_id: dict[str, EditingAsset] = {
            asset.id: asset for asset in document.assets.items
        }
        self.operations: list[TransactionOperation] = []
        self.applied: list[CompiledOperation] = []
        self.warnings: list[str] = []
        self.beat_windows: dict[str, list[dict[str, Any]]] = {}
        self.created_count = 0
        self.affected_item_ids: set[str] = set()
        self.deleted_item_ids: set[str] = set()
        self._local_counter = 0
        self._track_refs: dict[str, str] = {}
        self._track_ends: dict[str, int] = {}
        self._planned_tail: dict[str, str] = {}

    # -- dispatch ---------------------------------------------------------

    def compile(self, operation) -> None:
        if isinstance(operation, AddClip):
            self._add_clip(operation)
        elif isinstance(operation, ReplaceClipSource):
            self._replace_clip_source(operation)
        elif isinstance(operation, TrimClip):
            self._trim_clip(operation)
        elif isinstance(operation, SetSpeed):
            self._set_speed(operation)
        elif isinstance(operation, SplitClip):
            self._split_clip(operation)
        elif isinstance(operation, MoveClip):
            self._move_clip(operation)
        elif isinstance(operation, SetFraming):
            self._set_framing(operation)
        elif isinstance(operation, AddEffect):
            self._add_effect(operation)
        elif isinstance(operation, AddTransition):
            self._add_transition(operation)
        elif isinstance(operation, SetAudio):
            self._set_audio(operation)
        elif isinstance(operation, AddText):
            self._add_text(operation)
        elif isinstance(operation, RemoveTextItems):
            self._remove_text_items(operation)
        elif isinstance(operation, AddPip):
            raise ProposalCompileError(
                ["add_pip 需要经过渲染验证，当前版本不支持视频画中画"],
                outcome="unsupported",
                missing_capabilities=["video_pip_render"],
            )
        else:  # pragma: no cover - union is exhaustive
            raise ProposalCompileError(
                [f"不支持的提案操作：{getattr(operation, 'op', '?')}"],
                outcome="unsupported",
            )

    # -- add_clip ---------------------------------------------------------

    def _add_clip(self, operation: AddClip) -> None:
        track_key = operation.target_track
        track_ref = self._track_ref(track_key)
        track_type = _TRACK_KEYS[track_key][0]
        source = self._resolve_source(
            segment_id=operation.segment_id,
            media_id=operation.media_id,
            source_in_ms=operation.source_in_ms,
            source_out_ms=operation.source_out_ms,
            expected=track_type,
        )
        asset, in_ms, out_ms = source
        duration = int(round((out_ms - in_ms) / max(0.25, operation.speed)))
        if duration <= 0:
            raise ProposalCompileError(
                ["add_clip 的片段时长为 0"], outcome="rejected"
            )

        start_ms = operation.timeline_start_ms
        if start_ms is None:
            start_ms = self._track_end(track_key)
        beat_id = operation.target_beat_id or (
            operation.target.beat_id if operation.target else None
        )

        local_id = self._next_local("clip")
        payload: dict[str, Any] = {
            "kind": "clip",
            "asset_id": asset.id,
            "track_id": track_ref,
            "timeline_start_ms": start_ms,
            "source_in_ms": in_ms,
            "source_out_ms": out_ms,
            "speed": operation.speed,
            "link_audio": track_type == "video",
        }
        if operation.framing is not None:
            payload["transform"] = _framing_transform(
                operation.framing, duration_ms=duration
            ).model_dump(mode="json")

        self.operations.append(
            TransactionOperation(op="add_item", local_id=local_id, payload=payload)
        )
        self.created_count += 1
        self._track_ends[track_key] = max(
            self._track_ends.get(track_key, 0), start_ms + duration
        )
        if beat_id:
            self.beat_windows.setdefault(beat_id, []).append(
                {
                    "start_ms": start_ms,
                    "end_ms": start_ms + duration,
                    "local_id": local_id,
                }
            )
        self.applied.append(
            CompiledOperation(
                type="add_clip",
                target_beat_ids=[beat_id] if beat_id else [],
                summary=(
                    f"在 {start_ms}ms 添加 {duration}ms 片段"
                    f"（{in_ms}-{out_ms}ms，{operation.speed}x）"
                ),
            )
        )

        if operation.transition_in and operation.transition_in != "cut":
            previous = self._planned_tail.get(track_key) or _previous_item_id(
                self.sequence, track_ref, start_ms
            )
            if previous is None:
                raise ProposalCompileError(
                    [
                        f"片段起点 {start_ms}ms 前没有首尾相接的片段，"
                        f"无法添加 {operation.transition_in} 转场"
                    ],
                    outcome="needs_clarification",
                )
            duration_ms = _transition_duration_ms(
                operation.transition_in, "medium"
            )
            self.operations.append(
                TransactionOperation(
                    op="add_transition",
                    payload={
                        "track_id": track_ref,
                        "from_item_id": previous,
                        "to_item_id": local_id,
                        "type": operation.transition_in,
                        "duration_ms": duration_ms,
                    },
                )
            )
            self.applied.append(
                CompiledOperation(
                    type="add_transition",
                    summary=(
                        f"在新片段前添加 {operation.transition_in} 转场"
                    ),
                )
            )
        self._planned_tail[track_key] = local_id

    # -- source / trim / speed -------------------------------------------

    def _replace_clip_source(self, operation: ReplaceClipSource) -> None:
        indexed = self._require_item(operation.item_id)
        item = indexed.item
        if item.kind != "clip":
            raise ProposalCompileError(
                ["replace_clip_source 只能用于视频/音频片段"],
                outcome="rejected",
            )
        self._check_user_edit(item, operation.op)
        if not operation.keep_effects or not operation.keep_transitions:
            raise ProposalCompileError(
                ["v1 不支持在替换素材时丢弃效果或转场"],
                outcome="unsupported",
                missing_capabilities=["replace_source_drop_effects"],
            )
        asset, in_ms, out_ms = self._resolve_source(
            segment_id=operation.segment_id,
            media_id=operation.media_id,
            source_in_ms=operation.source_in_ms,
            source_out_ms=operation.source_out_ms,
            expected="clip",
        )
        if asset.id != item.source.asset_id:
            raise ProposalCompileError(
                [
                    "更换素材（不同 asset）还没有事务原语；"
                    "请继续使用当前素材，或用 add_clip 添加新片段"
                ],
                outcome="unsupported",
                missing_capabilities=["replace_source_asset"],
            )
        self._append_update(
            item,
            {
                "source_in_ms": in_ms,
                "source_out_ms": out_ms,
            },
            operation.op,
        )
        self.applied.append(
            CompiledOperation(
                type=operation.op,
                target_item_ids=[item.id],
                summary=f"把片段 {item.id} 的素材范围改为 {in_ms}-{out_ms}ms",
            )
        )

    def _trim_clip(self, operation: TrimClip) -> None:
        indexed = self._require_item(operation.item_id)
        item = indexed.item
        if item.kind != "clip":
            raise ProposalCompileError(
                ["trim_clip 只能用于视频/音频片段"], outcome="rejected"
            )
        self._check_user_edit(item, operation.op)
        new_in = (
            operation.source_in_ms
            if operation.source_in_ms is not None
            else item.source.in_ms
        )
        new_out = (
            operation.source_out_ms
            if operation.source_out_ms is not None
            else item.source.out_ms
        )
        if new_out <= new_in:
            raise ProposalCompileError(
                ["trim_clip 的出点必须大于入点"], outcome="rejected"
            )
        candidate = item.model_copy(deep=True)
        candidate.source.in_ms = new_in
        candidate.source.out_ms = new_out
        delta = item_timeline_duration_ms(candidate) - item_timeline_duration_ms(item)
        self._append_timed_update(
            indexed,
            {
                "source_in_ms": new_in,
                "source_out_ms": new_out,
            },
            delta,
            ripple=operation.ripple,
            operation=operation.op,
        )
        self.applied.append(
            CompiledOperation(
                type=operation.op,
                target_item_ids=[item.id],
                summary=(
                    f"修剪片段 {item.id} 到 {new_in}-{new_out}ms"
                    + (f"，后移 {delta}ms" if operation.ripple and delta else "")
                ),
            )
        )

    def _set_speed(self, operation: SetSpeed) -> None:
        indexed = self._require_item(operation.item_id)
        item = indexed.item
        if item.kind != "clip":
            raise ProposalCompileError(
                ["set_speed 只能用于视频/音频片段"], outcome="rejected"
            )
        self._check_user_edit(item, operation.op)
        candidate = item.model_copy(deep=True)
        candidate.speed = operation.speed
        delta = item_timeline_duration_ms(candidate) - item_timeline_duration_ms(item)
        self._append_timed_update(
            indexed,
            {"speed": operation.speed},
            delta,
            ripple=operation.ripple,
            operation=operation.op,
        )
        self.applied.append(
            CompiledOperation(
                type=operation.op,
                target_item_ids=[item.id],
                summary=f"把片段 {item.id} 速度设为 {operation.speed}x",
            )
        )

    def _append_timed_update(
        self,
        indexed: _Indexed,
        payload: dict[str, Any],
        delta: int,
        *,
        ripple: bool,
        operation: str,
    ) -> None:
        item, track = indexed.item, indexed.track
        update = TransactionOperation(
            op="update_item", item_id=item.id, payload=payload
        )
        if not ripple or delta == 0:
            self.operations.append(update)
            if delta and not ripple:
                self.warnings.append(
                    f"{operation} 改变片段时长但未开启 ripple；"
                    "后续片段若重叠会被事务拒绝"
                )
            return

        shifts = self._collect_ripple_shifts(indexed, delta, operation)
        if delta > 0:
            # Extend: make room before the clip grows. ``_collect_ripple_shifts``
            # already returns the farthest item first on each track.
            self.operations.extend(shifts)
            self.operations.append(update)
        else:
            self.operations.append(update)
            self.operations.extend(shifts)

    def _collect_ripple_shifts(
        self, indexed: _Indexed, delta: int, operation: str
    ) -> list[TransactionOperation]:
        item, track = indexed.item, indexed.track
        thresholds: dict[str, tuple[Any, int, str]] = {
            track.id: (track, item_timeline_end_ms(item), item.id)
        }
        excluded = {item.id}
        if item.linked_group_id:
            for other_id in _linked_item_ids(self.sequence, item):
                located = self.index.get(other_id)
                if located is None:
                    continue
                thresholds[located.track.id] = (
                    located.track,
                    item_timeline_end_ms(located.item),
                    located.item.id,
                )
                excluded.add(other_id)

        operations: list[TransactionOperation] = []
        for track_id, (track, threshold, anchor_id) in thresholds.items():
            candidates = [
                candidate
                for candidate in track.items
                if candidate.id not in excluded
                and candidate.timeline_start_ms >= threshold
            ]
            candidates.sort(
                key=lambda entry: entry.timeline_start_ms,
                reverse=delta > 0,
            )
            for candidate in candidates:
                self._check_user_edit(candidate, operation)
                operations.append(
                    TransactionOperation(
                        op="update_item",
                        item_id=candidate.id,
                        payload={
                            "timeline_start_ms": max(
                                0, candidate.timeline_start_ms + delta
                            ),
                            # ``linked`` would double-shift an A/V sibling.
                            "linked": False,
                        },
                    )
                )
                self.affected_item_ids.add(candidate.id)
        return operations

    # -- split / move / framing ------------------------------------------

    def _split_clip(self, operation: SplitClip) -> None:
        indexed = self._require_item(operation.item_id)
        item = indexed.item
        self._check_user_edit(item, operation.op)
        start = item.timeline_start_ms
        end = item_timeline_end_ms(item)
        if not (start < operation.at_ms < end):
            raise ProposalCompileError(
                [
                    f"分割点 {operation.at_ms}ms 必须严格位于片段 "
                    f"{start}-{end}ms 内部"
                ],
                outcome="rejected",
            )
        self.operations.append(
            TransactionOperation(
                op="split_item",
                item_id=item.id,
                payload={"at_ms": operation.at_ms},
            )
        )
        self.affected_item_ids.add(item.id)
        self.applied.append(
            CompiledOperation(
                type=operation.op,
                target_item_ids=[item.id],
                summary=f"在 {operation.at_ms}ms 分割片段 {item.id}",
            )
        )

    def _move_clip(self, operation: MoveClip) -> None:
        indexed = self._require_item(operation.item_id)
        item = indexed.item
        self._check_user_edit(item, operation.op)
        if operation.track_id:
            target = next(
                (
                    track
                    for track in self.sequence.tracks
                    if track.id == operation.track_id
                ),
                None,
            )
            if target is None:
                raise ProposalCompileError(
                    [f"目标轨道不存在：{operation.track_id}"],
                    outcome="needs_clarification",
                )
            allowed = {
                "clip": {"video", "audio"},
                "text": {"subtitle"},
                "overlay": {"overlay"},
            }.get(item.kind, set())
            if target.type not in allowed:
                raise ProposalCompileError(
                    [
                        f"{item.kind} 片段不能移动到"
                        f"{_TRACK_TYPE_LABEL.get(target.type, target.type)}轨"
                    ],
                    outcome="rejected",
                )
            self.operations.append(
                TransactionOperation(
                    op="move_item_to_track",
                    item_id=item.id,
                    payload={
                        "track_id": target.id,
                        "timeline_start_ms": operation.timeline_start_ms,
                    },
                )
            )
        else:
            self.operations.append(
                TransactionOperation(
                    op="update_item",
                    item_id=item.id,
                    payload={"timeline_start_ms": operation.timeline_start_ms},
                )
            )
        self.affected_item_ids.add(item.id)
        self.applied.append(
            CompiledOperation(
                type=operation.op,
                target_item_ids=[item.id],
                summary=f"把片段 {item.id} 移动到 {operation.timeline_start_ms}ms",
            )
        )

    def _set_framing(self, operation: SetFraming) -> None:
        indexed = self._require_item(operation.item_id)
        item = indexed.item
        if item.kind != "clip" or indexed.track.type != "video":
            raise ProposalCompileError(
                ["set_framing 只能用于视频片段"], outcome="rejected"
            )
        self._check_user_edit(item, operation.op)
        duration = item_timeline_duration_ms(item)
        transform = item.transform.model_copy(deep=True)
        if operation.mode == "original":
            transform.scale = 1.0
            transform.keyframes.pop("scale", None)
        else:
            transform.scale = operation.scale
            transform.keyframes.pop("scale", None)
            if operation.mode == "kenburns":
                transform.keyframes["scale"] = [
                    TransformKeyframe(at_ms=0, value=1.0),
                    TransformKeyframe(
                        at_ms=max(1, duration), value=operation.scale
                    ),
                ]
                transform.scale = 1.0
        if operation.anchor != "center":
            self.warnings.append(
                f"set_framing 的 anchor={operation.anchor} 暂未映射，按 center 处理"
            )
        self.operations.append(
            TransactionOperation(
                op="update_item",
                item_id=item.id,
                payload={"transform": transform.model_dump(mode="json")},
            )
        )
        self.affected_item_ids.add(item.id)
        self.applied.append(
            CompiledOperation(
                type=operation.op,
                target_item_ids=[item.id],
                summary=f"把片段 {item.id} 构图设为 {operation.mode}",
            )
        )

    # -- effects / transitions / audio -----------------------------------

    def _add_effect(self, operation: AddEffect) -> None:
        indexed = self._require_item(operation.item_id)
        item = indexed.item
        self._check_user_edit(item, operation.op)
        spec = get_effect_spec(operation.effect_type)
        if spec is None:
            raise ProposalCompileError(
                [f"不支持的效果类型：{operation.effect_type}"],
                outcome="unsupported",
                missing_capabilities=[f"effect:{operation.effect_type}"],
            )
        params: dict[str, Any] = {}
        if operation.strength is not None:
            if "strength" not in (spec.get("params") or {}):
                raise ProposalCompileError(
                    [f"效果 {operation.effect_type} 不支持强度参数"],
                    outcome="unsupported",
                )
            params = {
                "strength": {
                    "mode": "static",
                    "value": operation.strength,
                }
            }
        existing = next(
            (
                effect
                for effect in item.effects
                if effect.type == operation.effect_type
            ),
            None,
        )
        if existing is not None:
            self.operations.append(
                TransactionOperation(
                    op="update_effect",
                    item_id=item.id,
                    effect_id=existing.id,
                    payload={"params": params} if params else {"enabled": True},
                )
            )
        else:
            self.operations.append(
                TransactionOperation(
                    op="add_effect",
                    item_id=item.id,
                    payload={"type": operation.effect_type, "params": params},
                )
            )
        self.affected_item_ids.add(item.id)
        self.applied.append(
            CompiledOperation(
                type=operation.op,
                target_item_ids=[item.id],
                summary=f"给片段 {item.id} 应用 {operation.effect_type}",
            )
        )

    def _add_transition(self, operation: AddTransition) -> None:
        from_indexed = self._require_item(operation.from_item_id)
        to_indexed = self._require_item(operation.to_item_id)
        self._check_user_edit(from_indexed.item, operation.op)
        self._check_user_edit(to_indexed.item, operation.op)
        if from_indexed.track.id != to_indexed.track.id:
            raise ProposalCompileError(
                ["转场两端必须在同一轨道"], outcome="rejected"
            )
        duration = _transition_duration_ms(
            operation.transition_type, operation.duration_hint
        )
        self.operations.append(
            TransactionOperation(
                op="add_transition",
                payload={
                    "track_id": from_indexed.track.id,
                    "from_item_id": operation.from_item_id,
                    "to_item_id": operation.to_item_id,
                    "type": operation.transition_type,
                    "duration_ms": duration,
                },
            )
        )
        self.applied.append(
            CompiledOperation(
                type=operation.op,
                summary=(
                    f"在 {operation.from_item_id} → {operation.to_item_id} "
                    f"添加 {operation.transition_type} 转场"
                ),
            )
        )

    def _set_audio(self, operation: SetAudio) -> None:
        indexed = self._require_item(operation.item_id)
        target = self._audio_target(indexed)
        self._check_user_edit(target.item, operation.op)
        if operation.gain_db is not None:
            existing = next(
                (
                    effect
                    for effect in target.item.effects
                    if effect.type == "audio_gain"
                ),
                None,
            )
            params = {
                "gain_db": {"mode": "static", "value": operation.gain_db}
            }
            if existing is not None:
                self.operations.append(
                    TransactionOperation(
                        op="update_effect",
                        item_id=target.item.id,
                        effect_id=existing.id,
                        payload={"params": params},
                    )
                )
            else:
                self.operations.append(
                    TransactionOperation(
                        op="add_effect",
                        item_id=target.item.id,
                        payload={"type": "audio_gain", "params": params},
                    )
                )
            self.applied.append(
                CompiledOperation(
                    type=operation.op,
                    target_item_ids=[target.item.id],
                    summary=f"把 {target.item.id} 增益设为 {operation.gain_db} dB",
                )
            )
        if operation.duck is not None:
            duck = operation.duck or {}
            amount_db = _float(duck.get("amount_db"), -8.0)
            attack_ms = _int(duck.get("attack_ms"), 200)
            release_ms = _int(duck.get("release_ms"), 400)
            intervals = _speech_intervals(self.sequence)
            if not intervals:
                raise ProposalCompileError(
                    ["没有对白/字幕区间，无法生成闪避包络"],
                    outcome="unsupported",
                    missing_capabilities=["speech_intervals"],
                )
            envelope, warnings = build_duck_envelope(
                target.item.timeline_start_ms,
                item_timeline_duration_ms(target.item),
                intervals,
                amount_db,
                attack_ms=attack_ms,
                release_ms=release_ms,
            )
            self.warnings.extend(warnings)
            if envelope is None:
                raise ProposalCompileError(
                    ["音频片段与对白没有重叠，无法闪避"],
                    outcome="unsupported",
                )
            self.operations.append(
                TransactionOperation(
                    op="update_item",
                    item_id=target.item.id,
                    payload={
                        "audio_envelope": [
                            point.model_dump(mode="json")
                            for point in envelope
                        ]
                    },
                )
            )
            self.applied.append(
                CompiledOperation(
                    type=operation.op,
                    target_item_ids=[target.item.id],
                    summary=f"给 {target.item.id} 生成对白闪避包络",
                )
            )
        self.affected_item_ids.add(target.item.id)

    # -- text -------------------------------------------------------------

    def _add_text(self, operation: AddText) -> None:
        start_ms = operation.timeline_start_ms
        beat_id = operation.target_beat_id or (
            operation.target.beat_id if operation.target else None
        )
        if start_ms is None and beat_id:
            windows = self.beat_windows.get(beat_id) or []
            if windows:
                start_ms = min(window["start_ms"] for window in windows)
        if start_ms is None:
            raise ProposalCompileError(
                ["add_text 需要 timeline_start_ms 或已覆盖的 target_beat_id"],
                outcome="needs_clarification",
            )
        track_ref = self._track_ref("s1")
        style_id = self.document.settings.default_text_style_id
        base_style = _find_text_style(self.document, style_id=style_id)
        payload: dict[str, Any] = {
            "kind": "text",
            "track_id": track_ref,
            "timeline_start_ms": start_ms,
            "duration_ms": operation.duration_ms,
            "content": operation.content.strip(),
            "role": operation.role,
        }
        if base_style is not None:
            payload["style_id"] = base_style.id
            if operation.position != "bottom":
                visual = TextVisualStyle.model_validate(
                    {
                        name: getattr(base_style, name)
                        for name in TextVisualStyle.model_fields
                    }
                )
                visual.position.y_pct = _POSITION_Y[operation.position]
                payload["text_style"] = visual.model_dump(mode="json")
        elif not style_id:
            raise ProposalCompileError(
                ["工程没有默认文本样式"], outcome="unsupported"
            )
        else:
            payload["style_id"] = style_id

        local_id = self._next_local("text")
        self.operations.append(
            TransactionOperation(op="add_item", local_id=local_id, payload=payload)
        )
        self.created_count += 1
        self.applied.append(
            CompiledOperation(
                type=operation.op,
                target_beat_ids=[beat_id] if beat_id else [],
                summary=f"在 {start_ms}ms 添加文字「{operation.content[:20]}」",
            )
        )

    def _remove_text_items(self, operation: RemoveTextItems) -> None:
        candidates = self._text_candidates(operation)
        if operation.role is not None:
            candidates = [
                entry
                for entry in candidates
                if getattr(entry.item.text, "role", None) == operation.role
            ]
        if operation.content_contains:
            needle = operation.content_contains.strip()
            candidates = [
                entry
                for entry in candidates
                if needle and needle in entry.item.text.content
            ]
        if not candidates:
            raise ProposalCompileError(
                ["没有找到符合条件的文字片段"], outcome="needs_clarification"
            )
        if operation.match == "first":
            candidates = candidates[:1]
        bound_ids = _bound_text_ids(self.document)
        bound_hits = [
            entry.item.id for entry in candidates if entry.item.id in bound_ids
        ]
        if bound_hits:
            raise ProposalCompileError(
                [
                    "这些文字属于导演绑定内容，不能通过提案删除："
                    + ", ".join(bound_hits)
                ],
                outcome="unsupported",
            )
        for entry in candidates:
            self._check_user_edit(entry.item, operation.op)
            self.operations.append(
                TransactionOperation(
                    op="delete_item",
                    item_id=entry.item.id,
                    payload={"mode": "lift", "ripple_scope": "linked"},
                )
            )
            self.deleted_item_ids.add(entry.item.id)
            self.affected_item_ids.add(entry.item.id)
        self.applied.append(
            CompiledOperation(
                type=operation.op,
                target_item_ids=[entry.item.id for entry in candidates],
                summary=f"删除 {len(candidates)} 个文字片段",
            )
        )

    def _text_candidates(self, operation: RemoveTextItems) -> list[_Indexed]:
        entries = [
            entry
            for entry in self.index.values()
            if entry.item.kind == "text"
        ]
        target = operation.target
        if target is None:
            return entries
        if target.item_id:
            located = self.index.get(target.item_id)
            return (
                [located]
                if located is not None and located.item.kind == "text"
                else []
            )
        if target.time_range_ms:
            start, end = target.time_range_ms
            return [
                entry
                for entry in entries
                if entry.item.timeline_start_ms < end
                and item_timeline_end_ms(entry.item) > start
            ]
        if target.beat_id:
            windows = self.beat_windows.get(target.beat_id) or []
            return [
                entry
                for entry in entries
                if any(
                    entry.item.timeline_start_ms < window["end_ms"]
                    and item_timeline_end_ms(entry.item) > window["start_ms"]
                    for window in windows
                )
            ]
        if target.shot_key or target.act_id:
            shot_map = _shot_map(self.document)
            ids: set[str] = set()
            for shot_key, entry in shot_map.items():
                if not isinstance(entry, dict):
                    continue
                if target.shot_key and shot_key != target.shot_key:
                    continue
                if target.act_id and entry.get("act_id") != target.act_id:
                    continue
                ids.update(
                    str(item_id)
                    for item_id in (entry.get("text_item_ids") or [])
                )
            return [entry for entry in entries if entry.item.id in ids]
        return entries

    # -- resolution helpers ----------------------------------------------

    def _require_item(self, item_id: str) -> _Indexed:
        located = self.index.get(item_id)
        if located is None:
            raise ProposalCompileError(
                [f"片段不存在：{item_id}"], outcome="needs_clarification"
            )
        return located

    def _audio_target(self, indexed: _Indexed) -> _Indexed:
        if indexed.track.type == "audio" and indexed.item.kind == "clip":
            return indexed
        if indexed.item.kind == "clip" and indexed.item.linked_group_id:
            for other_id in _linked_item_ids(self.sequence, indexed.item):
                located = self.index.get(other_id)
                if located is not None and located.track.type == "audio":
                    return located
        raise ProposalCompileError(
            [
                "set_audio 需要音频片段或带联动音频的视频片段；"
                "请先创建联动音频"
            ],
            outcome="unsupported",
            missing_capabilities=["linked_audio"],
        )

    def _check_user_edit(self, item: EditingItem, operation: str) -> None:
        if not self.protect_user_edits:
            return
        provenance = item.provenance
        if (
            provenance.created_by == "user"
            or provenance.updated_by == "user"
        ):
            raise ProposalCompileError(
                [
                    f"操作 {operation} 会修改用户编辑过的片段 {item.id}；"
                    "如确需覆盖请显式授权"
                ],
                outcome="conflict",
            )

    def _resolve_source(
        self,
        *,
        segment_id: str | None,
        media_id: str | None,
        source_in_ms: int | None,
        source_out_ms: int | None,
        expected: str,
    ) -> tuple[EditingAsset, int, int]:
        segment: MaterialSegment | None = None
        if segment_id:
            if self.resolve_segment is None:
                raise ProposalCompileError(
                    ["当前环境无法解析 segment_id，请改用 media_id"],
                    outcome="unsupported",
                )
            segment = self.resolve_segment(segment_id)
            if segment is None:
                raise ProposalCompileError(
                    [f"素材片段不存在或未分析：{segment_id}"],
                    outcome="needs_clarification",
                )
            if media_id and media_id != segment.media_id:
                raise ProposalCompileError(
                    ["segment_id 与 media_id 指向不同素材"],
                    outcome="rejected",
                )
            media_id = segment.media_id
        if not media_id:
            raise ProposalCompileError(
                ["缺少 media_id 或 segment_id"], outcome="rejected"
            )
        asset = self.asset_by_media.get(media_id)
        if asset is None:
            raise ProposalCompileError(
                [
                    f"素材 {media_id} 不在项目中；"
                    "在线素材需要先 import_library_asset"
                ],
                outcome="needs_clarification",
            )
        if expected == "video" and asset.type not in {"video", "image"}:
            raise ProposalCompileError(
                [f"素材 {media_id} 不是视频/图片，不能放到视频轨"],
                outcome="rejected",
            )
        if expected == "audio" and asset.type != "audio":
            raise ProposalCompileError(
                [f"素材 {media_id} 不是音频，不能放到音频轨"],
                outcome="rejected",
            )
        in_ms = (
            source_in_ms
            if source_in_ms is not None
            else (segment.start_ms if segment is not None else None)
        )
        out_ms = (
            source_out_ms
            if source_out_ms is not None
            else (segment.end_ms if segment is not None else None)
        )
        if in_ms is None or out_ms is None:
            raise ProposalCompileError(
                ["缺少素材入点或出点；segment 需要同时带时间范围"],
                outcome="needs_clarification",
            )
        if out_ms <= in_ms:
            raise ProposalCompileError(
                ["素材出点必须大于入点"], outcome="rejected"
            )
        return asset, int(in_ms), int(out_ms)

    def _append_update(
        self, item: EditingItem, payload: dict[str, Any], operation: str
    ) -> None:
        self.operations.append(
            TransactionOperation(
                op="update_item", item_id=item.id, payload=payload
            )
        )
        self.affected_item_ids.add(item.id)

    # -- track helpers ----------------------------------------------------

    def _track_ref(self, key: str) -> str:
        if key in self._track_refs:
            return self._track_refs[key]
        if key not in _TRACK_KEYS:
            raise ProposalCompileError(
                [f"未知目标轨道：{key}"], outcome="unsupported"
            )
        track_type, index, name = _TRACK_KEYS[key]
        tracks = sorted(
            (
                track
                for track in self.sequence.tracks
                if track.type == track_type
            ),
            key=lambda track: (track.index, track.id),
        )
        if index < len(tracks):
            track = tracks[index]
            self._track_refs[key] = track.id
            self._track_ends[key] = max(
                (item_timeline_end_ms(item) for item in track.items),
                default=0,
            )
            return track.id

        local_id = f"track_{key}"
        self.operations.append(
            TransactionOperation(
                op="add_track",
                local_id=local_id,
                payload={"type": track_type, "name": name},
            )
        )
        self._track_refs[key] = local_id
        self._track_ends[key] = 0
        return local_id

    def _track_end(self, key: str) -> int:
        if key not in self._track_ends:
            self._track_ref(key)
        return self._track_ends.get(key, 0)

    def _next_local(self, prefix: str) -> str:
        self._local_counter += 1
        return f"{prefix}_{self._local_counter}"


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------


def _framing_transform(
    framing: dict[str, Any], *, duration_ms: int
) -> ItemTransform:
    mode = str(framing.get("mode") or "original")
    scale = _float(framing.get("scale"), 1.0)
    scale = min(10.0, max(0.1, scale))
    transform = ItemTransform()
    if mode == "original":
        return transform
    transform.scale = scale
    if mode == "kenburns":
        transform.keyframes["scale"] = [
            TransformKeyframe(at_ms=0, value=1.0),
            TransformKeyframe(at_ms=max(1, duration_ms), value=scale),
        ]
        transform.scale = 1.0
    return transform


def _find_text_style(document, *, style_id: str | None = None):
    for style in document.text_styles:
        if style_id is not None and style.id == style_id:
            return style
    if style_id is None and document.settings.default_text_style_id:
        for style in document.text_styles:
            if style.id == document.settings.default_text_style_id:
                return style
    return None


def _linked_item_ids(sequence, item: EditingItem) -> list[str]:
    if not item.linked_group_id:
        return []
    for group in sequence.linked_groups:
        if group.id == item.linked_group_id:
            return [str(value) for value in group.item_ids]
    return []


def _previous_item_id(sequence, track_ref: str, start_ms: int) -> str | None:
    track = next(
        (track for track in sequence.tracks if track.id == track_ref), None
    )
    if track is None:
        return None
    for candidate in track.items:
        if item_timeline_end_ms(candidate) == start_ms:
            return candidate.id
    return None


def _transition_duration_ms(transition_type: str, hint: str) -> int:
    spec = get_transition_spec(transition_type)
    if spec is None:
        raise ProposalCompileError(
            [f"不支持的转场类型：{transition_type}"],
            outcome="unsupported",
            missing_capabilities=[f"transition:{transition_type}"],
        )
    default = int(spec.get("default_duration_ms", 500))
    minimum = int(spec.get("min_duration_ms", 100))
    maximum = int(spec.get("max_duration_ms", 5000))
    if hint == "short":
        return max(minimum, default // 2)
    if hint == "long":
        return min(maximum, max(default, default * 2))
    return min(maximum, max(minimum, default))


def _speech_intervals(sequence) -> list[tuple[int, int]]:
    return [
        (item.timeline_start_ms, item_timeline_end_ms(item))
        for track in sequence.tracks
        if track.type == "subtitle"
        for item in track.items
        if item.kind == "text"
    ]


def _shot_map(document) -> dict[str, Any]:
    binding = document.extensions.get("director") if document.extensions else None
    if not isinstance(binding, dict):
        return {}
    shot_map = binding.get("shot_map")
    return shot_map if isinstance(shot_map, dict) else {}


def _bound_text_ids(document) -> set[str]:
    bound: set[str] = set()
    for entry in _shot_map(document).values():
        if not isinstance(entry, dict):
            continue
        for key in ("text_item_ids", "item_ids"):
            bound.update(str(value) for value in (entry.get(key) or []))
    return bound


def _float(value: Any, default: float) -> float:
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        return float(value)
    return default


def _int(value: Any, default: int) -> int:
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    return default


__all__ = [
    "CompiledOperation",
    "CompiledProposal",
    "ProposalCompileError",
    "build_segment_resolver",
    "compile_edit_proposal",
]