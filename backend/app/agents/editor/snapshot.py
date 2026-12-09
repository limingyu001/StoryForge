"""Before/after timeline snapshots and acceptance diffs.

``validate_edit`` can only see the persisted document; it cannot tell whether
a target field actually changed or whether the shot list moved. The editing
agent captures a snapshot before applying a plan, captures the next one after
the transaction, and verifies the expected changes against the diff.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.editing.projection import find_sequence
from app.editing.schema import (
    item_timeline_duration_ms,
    item_timeline_end_ms,
    sequence_duration_ms,
)


class _Snapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ItemState(_Snapshot):
    id: str
    kind: str
    track_id: str
    track_type: str
    start_ms: int
    end_ms: int
    duration_ms: int
    enabled: bool = True
    asset_id: str | None = None
    source_in_ms: int | None = None
    source_out_ms: int | None = None
    speed: float | None = None
    shot_id: str | None = None
    shot_key: str | None = None
    text_content: str | None = None
    style_id: str | None = None
    role: str | None = None
    effect_types: list[str] = Field(default_factory=list)
    audio_envelope: list[list[float]] | None = None
    linked_group_id: str | None = None
    created_by: str | None = None
    updated_by: str | None = None

    @property
    def user_edited(self) -> bool:
        return self.created_by == "user" or self.updated_by == "user"


class TransitionState(_Snapshot):
    id: str
    track_id: str
    from_item_id: str
    to_item_id: str
    type: str
    duration_ms: int


class LinkedGroupState(_Snapshot):
    id: str
    item_ids: list[str] = Field(default_factory=list)


class TimelineSnapshot(_Snapshot):
    schema_version: Literal["1.0"] = "1.0"
    meta_revision: int
    sequence_id: str
    sequence_revision: int
    duration_ms: int
    items: list[ItemState] = Field(default_factory=list)
    transitions: list[TransitionState] = Field(default_factory=list)
    linked_groups: list[LinkedGroupState] = Field(default_factory=list)
    shot_keys: list[str] = Field(default_factory=list)

    def item(self, item_id: str) -> ItemState | None:
        return next((item for item in self.items if item.id == item_id), None)


def _director_shot_map(document) -> dict[str, Any]:
    binding = (
        document.extensions.get("director")
        if document.extensions
        else None
    )
    if not isinstance(binding, dict):
        return {}
    shot_map = binding.get("shot_map")
    return shot_map if isinstance(shot_map, dict) else {}


def _shot_sources(document) -> dict[str, str]:
    """Map director shot keys onto the item ids that carry them."""

    shot_map = _director_shot_map(document)
    reverse: dict[str, str] = {}
    for shot_key, entry in shot_map.items():
        if not isinstance(entry, dict):
            continue
        for key in ("clip_item_ids", "text_item_ids", "item_ids"):
            values = entry.get(key)
            if isinstance(values, list):
                for item_id in values:
                    reverse[str(item_id)] = str(shot_key)
    return reverse


def capture_snapshot(document, sequence_id: str | None = None) -> TimelineSnapshot:
    if sequence_id is not None:
        sequence = find_sequence(document, sequence_id)
    else:
        sequence = document.sequences[0] if document.sequences else None
    if sequence is None:
        raise ValueError("序列不存在")

    shot_by_item = _shot_sources(document)
    items: list[ItemState] = []
    for track in sequence.tracks:
        for item in track.items:
            text = getattr(item, "text", None)
            source = getattr(item, "source", None)
            items.append(
                ItemState(
                    id=item.id,
                    kind=item.kind,
                    track_id=track.id,
                    track_type=track.type,
                    start_ms=item.timeline_start_ms,
                    end_ms=item_timeline_end_ms(item),
                    duration_ms=item_timeline_duration_ms(item),
                    enabled=bool(getattr(item, "enabled", True)),
                    asset_id=getattr(source, "asset_id", None),
                    source_in_ms=getattr(source, "in_ms", None),
                    source_out_ms=getattr(source, "out_ms", None),
                    speed=getattr(item, "speed", None),
                    shot_id=getattr(item, "shot_id", None),
                    shot_key=shot_by_item.get(item.id),
                    text_content=getattr(text, "content", None),
                    style_id=getattr(text, "style_id", None),
                    role=getattr(text, "role", None),
                    effect_types=[effect.type for effect in item.effects],
                    audio_envelope=(
                        [
                            [point.at_ms, point.gain_db]
                            for point in item.audio_envelope
                        ]
                        if getattr(item, "audio_envelope", None)
                        else None
                    ),
                    linked_group_id=getattr(item, "linked_group_id", None),
                    created_by=getattr(item.provenance, "created_by", None),
                    updated_by=getattr(item.provenance, "updated_by", None),
                )
            )

    return TimelineSnapshot(
        meta_revision=document.meta.revision,
        sequence_id=sequence.id,
        sequence_revision=sequence.revision,
        duration_ms=sequence_duration_ms(sequence),
        items=items,
        transitions=[
            TransitionState(
                id=transition.id,
                track_id=transition.track_id,
                from_item_id=transition.from_item_id,
                to_item_id=transition.to_item_id,
                type=transition.type,
                duration_ms=transition.duration_ms,
            )
            for transition in sequence.transitions
        ],
        linked_groups=[
            LinkedGroupState(id=group.id, item_ids=list(group.item_ids))
            for group in sequence.linked_groups
        ],
        shot_keys=sorted(str(key) for key in _director_shot_map(document)),
    )


class FieldChange(_Snapshot):
    item_id: str
    field: str
    before: Any = None
    after: Any = None


class TimelineDiff(_Snapshot):
    created_item_ids: list[str] = Field(default_factory=list)
    deleted_item_ids: list[str] = Field(default_factory=list)
    changes: list[FieldChange] = Field(default_factory=list)
    shot_list_changed: bool = False
    added_shot_keys: list[str] = Field(default_factory=list)
    removed_shot_keys: list[str] = Field(default_factory=list)
    duration_before_ms: int = 0
    duration_after_ms: int = 0
    duration_delta_ms: int = 0
    overwritten_user_item_ids: list[str] = Field(default_factory=list)

    @property
    def changed_item_ids(self) -> list[str]:
        return sorted({change.item_id for change in self.changes})


_DIFF_FIELDS = (
    "start_ms",
    "end_ms",
    "duration_ms",
    "enabled",
    "asset_id",
    "source_in_ms",
    "source_out_ms",
    "speed",
    "shot_id",
    "shot_key",
    "text_content",
    "style_id",
    "role",
    "effect_types",
    "audio_envelope",
    "linked_group_id",
)


def diff_snapshots(
    before: TimelineSnapshot, after: TimelineSnapshot
) -> TimelineDiff:
    before_items = {item.id: item for item in before.items}
    after_items = {item.id: item for item in after.items}
    created = sorted(set(after_items) - set(before_items))
    deleted = sorted(set(before_items) - set(after_items))

    changes: list[FieldChange] = []
    for item_id in sorted(set(before_items) & set(after_items)):
        old = before_items[item_id]
        new = after_items[item_id]
        for field in _DIFF_FIELDS:
            old_value = getattr(old, field)
            new_value = getattr(new, field)
            if old_value != new_value:
                changes.append(
                    FieldChange(
                        item_id=item_id,
                        field=field,
                        before=old_value,
                        after=new_value,
                    )
                )

    changed_ids = {change.item_id for change in changes}
    overwritten = sorted(
        item_id
        for item_id in changed_ids
        if item_id in before_items and before_items[item_id].user_edited
    )
    added_keys = sorted(set(after.shot_keys) - set(before.shot_keys))
    removed_keys = sorted(set(before.shot_keys) - set(after.shot_keys))

    return TimelineDiff(
        created_item_ids=created,
        deleted_item_ids=deleted,
        changes=changes,
        shot_list_changed=before.shot_keys != after.shot_keys,
        added_shot_keys=added_keys,
        removed_shot_keys=removed_keys,
        duration_before_ms=before.duration_ms,
        duration_after_ms=after.duration_ms,
        duration_delta_ms=after.duration_ms - before.duration_ms,
        overwritten_user_item_ids=overwritten,
    )


_FIELD_ALIASES = {
    "content": "text_content",
    "text": "text_content",
    "text_content": "text_content",
    "style": "style_id",
    "style_id": "style_id",
    "start": "start_ms",
    "start_ms": "start_ms",
    "end": "end_ms",
    "end_ms": "end_ms",
    "duration": "duration_ms",
    "duration_ms": "duration_ms",
    "speed": "speed",
    "effects": "effect_types",
    "effect_types": "effect_types",
    "envelope": "audio_envelope",
    "audio_envelope": "audio_envelope",
    "transition": "transition_type",
    "transition_type": "transition_type",
}


class ExpectedChange(_Snapshot):
    """One acceptance expectation.

    ``equals`` wins over ``changed`` when both are provided: the field must
    end up equal to that value. ``changed`` requires a before/after delta.
    ``field="transition_type"`` checks the transition entering the target shot.
    """

    item_id: str | None = None
    shot_key: str | None = None
    field: str = "content"
    changed: bool = True
    equals: Any = None

    @model_validator(mode="after")
    def one_target(self) -> "ExpectedChange":
        if bool(self.item_id) == bool(self.shot_key):
            raise ValueError("expected_change 需要且只能提供一个 item_id 或 shot_key")
        return self

    @property
    def normalized_field(self) -> str:
        return _FIELD_ALIASES.get(self.field, self.field)


class VerificationResult(_Snapshot):
    valid: bool = True
    issues: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    diff: TimelineDiff = Field(default_factory=TimelineDiff)


def _target_item_ids(
    snapshot: TimelineSnapshot, expectation: ExpectedChange
) -> list[str]:
    if expectation.item_id:
        return [expectation.item_id]
    return [
        item.id
        for item in snapshot.items
        if item.shot_key == expectation.shot_key
    ]


def _transition_type_for_shot(
    snapshot: TimelineSnapshot, shot_key: str
) -> list[str]:
    clip_ids = {
        item.id
        for item in snapshot.items
        if item.shot_key == shot_key and item.kind == "clip"
    }
    return sorted(
        transition.type
        for transition in snapshot.transitions
        if transition.to_item_id in clip_ids
    )


def _shot_signature(snapshot: TimelineSnapshot, shot_key: str) -> list[tuple]:
    return sorted(
        (
            item.asset_id,
            item.source_in_ms,
            item.source_out_ms,
            item.speed,
        )
        for item in snapshot.items
        if item.shot_key == shot_key and item.kind == "clip"
    )


def verify_snapshots(
    before: TimelineSnapshot,
    after: TimelineSnapshot,
    *,
    expected_changes: list[ExpectedChange] | None = None,
    unchanged_shot_keys: list[str] | None = None,
    preserve_shot_list: bool = True,
    protect_user_edits: bool = False,
    expected_duration_ms: int | None = None,
    duration_tolerance_ms: int = 0,
) -> VerificationResult:
    diff = diff_snapshots(before, after)
    issues: list[str] = []
    warnings: list[str] = []

    if preserve_shot_list and diff.shot_list_changed:
        issues.append(
            "镜头列表发生变化："
            f"新增 {diff.added_shot_keys}，移除 {diff.removed_shot_keys}"
        )

    for shot_key in unchanged_shot_keys or []:
        if shot_key not in after.shot_keys:
            issues.append(f"镜头 {shot_key} 在修改后不存在")
            continue
        if _shot_signature(before, shot_key) != _shot_signature(after, shot_key):
            issues.append(f"镜头 {shot_key} 的素材或源区间被修改")

    if protect_user_edits and diff.overwritten_user_item_ids:
        issues.append(
            "覆盖了用户修改的片段："
            + ", ".join(diff.overwritten_user_item_ids)
        )

    if expected_duration_ms is not None:
        delta = abs(diff.duration_after_ms - expected_duration_ms)
        if delta > duration_tolerance_ms:
            issues.append(
                f"总时长 {diff.duration_after_ms}ms 偏离目标 "
                f"{expected_duration_ms}ms 超过 {duration_tolerance_ms}ms"
            )

    for expectation in expected_changes or []:
        field = expectation.normalized_field
        if field == "transition_type":
            if expectation.shot_key is None:
                issues.append("transition_type 验收需要 shot_key")
                continue
            before_types = _transition_type_for_shot(before, expectation.shot_key)
            after_types = _transition_type_for_shot(after, expectation.shot_key)
            if expectation.equals is not None:
                if str(expectation.equals) not in after_types:
                    issues.append(
                        f"镜头 {expectation.shot_key} 进入转场期望 "
                        f"{expectation.equals}，实际 {after_types}"
                    )
            elif expectation.changed and before_types == after_types:
                issues.append(
                    f"镜头 {expectation.shot_key} 的转场没有变化"
                )
            continue

        target_ids = _target_item_ids(after, expectation)
        if not target_ids:
            issues.append(
                f"验收目标不存在："
                f"{expectation.item_id or expectation.shot_key}"
            )
            continue
        for item_id in target_ids:
            new_item = after.item(item_id)
            old_item = before.item(item_id)
            if new_item is None:
                issues.append(f"验收目标 {item_id} 在修改后不存在")
                continue
            if field not in _DIFF_FIELDS:
                issues.append(f"不支持的验收字段：{expectation.field}")
                continue
            new_value = getattr(new_item, field)
            if expectation.equals is not None:
                matched = (
                    expectation.equals in (new_value or [])
                    if field == "effect_types"
                    else new_value == expectation.equals
                )
                if not matched:
                    issues.append(
                        f"{item_id} 的 {expectation.field} 期望 "
                        f"{expectation.equals!r}，实际 {new_value!r}"
                    )
            elif expectation.changed:
                old_value = (
                    getattr(old_item, field) if old_item is not None else None
                )
                if old_item is not None and old_value == new_value:
                    issues.append(f"{item_id} 的 {expectation.field} 没有变化")
                elif old_item is None and field != "text_content":
                    # Newly created items count as changed for every field
                    # except empty text content.
                    if new_value in (None, "", []):
                        warnings.append(
                            f"{item_id} 是新增片段，{expectation.field} 仍为空"
                        )

    return VerificationResult(
        valid=not issues,
        issues=issues,
        warnings=warnings,
        diff=diff,
    )


__all__ = [
    "ExpectedChange",
    "FieldChange",
    "ItemState",
    "LinkedGroupState",
    "TimelineDiff",
    "TimelineSnapshot",
    "TransitionState",
    "VerificationResult",
    "capture_snapshot",
    "diff_snapshots",
    "verify_snapshots",
]