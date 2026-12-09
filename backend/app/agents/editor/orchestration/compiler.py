"""Compile a semantic ``EditPlan`` into one atomic transaction.

All-or-nothing: any unsupported operation, unresolved target, protected user
edit or budget overflow aborts the whole plan with an explicit outcome. The
compiler never drops an operation and never silently applies a subset.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from app.agents.director.revision_contracts import DetailEditInstruction
from app.agents.editor.audio_plan import build_duck_envelope
from app.agents.editor.orchestration.contracts import (
    AddTextOverlay,
    DuckMusic,
    EditPlan,
    EditPlanOutcome,
    RemoveTextItems,
    ReplaceTransition,
    SemanticOperation,
    SetAudioGain,
    SetColorGrade,
    SetSubtitleStyle,
    SetSubtitleText,
    TargetSelector,
)
from app.agents.editor.snapshot import ExpectedChange
from app.editing.effect_catalog import get_effect_spec
from app.editing.schema import (
    TextVisualStyle,
    item_timeline_duration_ms,
    item_timeline_end_ms,
)
from app.editing.transition_catalog import get_spec as get_transition_spec
from app.schemas.editing import TransactionOperation

_POSITION_Y = {"bottom": 82.0, "center": 50.0, "top": 18.0}
_MIN_CONFIDENCE = 0.5

CompileOutcome = Literal[
    "needs_clarification", "unsupported", "conflict", "rejected"
]


class EditPlanCompileError(Exception):
    def __init__(
        self,
        outcome: CompileOutcome,
        issues: list[str],
        *,
        missing_capabilities: list[str] | None = None,
    ) -> None:
        super().__init__("；".join(issues) or outcome)
        self.outcome = outcome
        self.issues = issues
        self.missing_capabilities = list(missing_capabilities or [])


@dataclass
class CompiledOperation:
    type: str
    target_item_ids: list[str] = field(default_factory=list)
    target_shot_keys: list[str] = field(default_factory=list)
    summary: str = ""


@dataclass
class CompiledPlan:
    operations: list[TransactionOperation]
    applied: list[CompiledOperation] = field(default_factory=list)
    expected_changes: list[ExpectedChange] = field(default_factory=list)
    expected_deleted_item_ids: list[str] = field(default_factory=list)
    unchanged_shot_keys: list[str] = field(default_factory=list)
    affected_item_ids: list[str] = field(default_factory=list)
    affected_shot_keys: list[str] = field(default_factory=list)
    created_item_count: int = 0
    warnings: list[str] = field(default_factory=list)


@dataclass
class _ResolvedItem:
    item: Any
    track: Any
    shot_key: str | None = None


def compile_edit_plan(
    plan: EditPlan,
    *,
    document,
    sequence=None,
    instruction: DetailEditInstruction | None = None,
    protect_user_edits: bool = True,
    allow_user_edit_overwrite: bool = False,
    preserve_shot_list: bool = True,
    max_operations: int = 200,
    max_affected_items: int = 150,
) -> CompiledPlan:
    if plan.outcome != EditPlanOutcome.INTERPRETED:
        raise EditPlanCompileError(
            plan.outcome.value,
            [plan.clarification_question or plan.summary or "计划没有可执行内容"],
            missing_capabilities=plan.missing_capabilities,
        )
    if plan.confidence < _MIN_CONFIDENCE:
        raise EditPlanCompileError(
            "needs_clarification",
            [f"置信度 {plan.confidence:.2f} 低于 {_MIN_CONFIDENCE}"],
        )
    if not plan.operations:
        raise EditPlanCompileError(
            "needs_clarification", ["计划没有 operations"]
        )

    sequence = sequence or _first_sequence(document)
    index = _item_index(sequence)
    shot_map = _shot_map(document)
    shot_starts = _shot_starts(shot_map, index)
    reverse_shots = _reverse_shot_index(shot_map)
    speech_intervals = _speech_intervals(sequence)
    allowed = (
        _instruction_scope(
            instruction,
            index=index,
            shot_map=shot_map,
            sequence=sequence,
            reverse_shots=reverse_shots,
        )
        if instruction is not None
        else None
    )

    compiled = CompiledPlan(operations=[])
    target_ids: set[str] = set()
    shot_keys: set[str] = set()

    for operation in plan.operations:
        resolved = resolve_selector(
            operation.target,
            index=index,
            shot_map=shot_map,
            sequence=sequence,
            reverse_shots=reverse_shots,
        )
        resolved = _expand_linked(resolved, index, sequence)
        if not resolved:
            raise EditPlanCompileError(
                "needs_clarification",
                [f"操作 {operation.op} 没有定位到目标"],
            )
        if allowed is not None:
            allowed_ids, allowed_shot_keys = allowed
            outside_ids = [
                entry.item.id
                for entry in resolved
                if entry.item.id not in allowed_ids
            ]
            outside_shots = [
                entry.shot_key
                for entry in resolved
                if entry.shot_key and entry.shot_key not in allowed_shot_keys
            ]
            if outside_ids or outside_shots:
                raise EditPlanCompileError(
                    "rejected",
                    [
                        f"操作 {operation.op} 修改了指令未授权的目标："
                        + ", ".join(
                            sorted(set(outside_shots or outside_ids))
                        )
                    ],
                )
        _check_user_edits(
            _modified_items(operation, resolved),
            protect=protect_user_edits,
            allow_overwrite=allow_user_edit_overwrite,
            operation=operation.op,
        )
        result = _compile_operation(
            operation,
            resolved=resolved,
            document=document,
            sequence=sequence,
            shot_map=shot_map,
            shot_starts=shot_starts,
            speech_intervals=speech_intervals,
            index=index,
            protect_user_edits=protect_user_edits,
            allow_user_edit_overwrite=allow_user_edit_overwrite,
        )
        compiled.operations.extend(result.operations)
        compiled.applied.extend(result.applied)
        compiled.expected_changes.extend(result.expected_changes)
        compiled.expected_deleted_item_ids.extend(
            result.expected_deleted_item_ids
        )
        compiled.warnings.extend(result.warnings)
        compiled.created_item_count += result.created_item_count
        target_ids.update(result.target_item_ids)
        shot_keys.update(result.target_shot_keys)

    if len(compiled.operations) > max_operations:
        raise EditPlanCompileError(
            "unsupported",
            [
                f"计划编译出 {len(compiled.operations)} 个操作，"
                f"超过单次事务上限 {max_operations}；请合并或缩小目标"
            ],
        )
    if len(target_ids) > max_affected_items:
        raise EditPlanCompileError(
            "unsupported",
            [
                f"计划影响 {len(target_ids)} 个片段，"
                f"超过上限 {max_affected_items}"
            ],
        )

    compiled.affected_item_ids = sorted(target_ids)
    compiled.affected_shot_keys = sorted(shot_keys)
    if preserve_shot_list:
        compiled.unchanged_shot_keys = sorted(shot_map)
    return compiled


# --- Selectors ------------------------------------------------------------


def _first_sequence(document):
    if not document.sequences:
        raise EditPlanCompileError("unsupported", ["工程没有序列"])
    return document.sequences[0]


def _item_index(sequence) -> dict[str, _ResolvedItem]:
    return {
        item.id: _ResolvedItem(item=item, track=track)
        for track in sequence.tracks
        for item in track.items
    }


def _shot_map(document) -> dict[str, dict]:
    binding = (
        document.extensions.get("director")
        if document.extensions
        else None
    )
    if not isinstance(binding, dict):
        return {}
    shot_map = binding.get("shot_map")
    return shot_map if isinstance(shot_map, dict) else {}


def _reverse_shot_index(shot_map: dict[str, dict]) -> dict[str, str]:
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


def _to_selector(target) -> TargetSelector | None:
    target_type = getattr(target, "type", None)
    if target_type == "text_overlay":
        if getattr(target, "item_id", None):
            target_type = "item"
        elif getattr(target, "shot_key", None):
            target_type = "shot"
        else:
            return None
    if target_type not in {"item", "shot", "time_range", "act", "global"}:
        return None
    try:
        return TargetSelector(
            type=target_type,
            item_id=getattr(target, "item_id", None),
            shot_key=getattr(target, "shot_key", None),
            time_range_ms=getattr(target, "time_range_ms", None),
            act_id=getattr(target, "act_id", None),
            match="all",
        )
    except ValueError:
        # Malformed legacy target: ignore it instead of widening the scope.
        return None


def _instruction_scope(
    instruction: DetailEditInstruction,
    *,
    index: dict[str, _ResolvedItem],
    shot_map: dict[str, dict],
    sequence,
    reverse_shots: dict[str, str],
) -> tuple[set[str], set[str]] | None:
    """Items the instruction authorises; operations outside are rejected."""

    targets = list(instruction.targets)
    seen = {target.model_dump_json() for target in targets}
    for target in instruction.intent.targets:
        key = target.model_dump_json()
        if key not in seen:
            targets.append(target)
            seen.add(key)

    allowed_ids: set[str] = set()
    allowed_shots: set[str] = set()
    found = False
    for target in targets:
        selector = _to_selector(target)
        if selector is None:
            continue
        found = True
        try:
            resolved = resolve_selector(
                selector,
                index=index,
                shot_map=shot_map,
                sequence=sequence,
                reverse_shots=reverse_shots,
            )
        except EditPlanCompileError:
            continue
        resolved = _expand_linked(resolved, index, sequence)
        allowed_ids.update(entry.item.id for entry in resolved)
        allowed_shots.update(
            entry.shot_key for entry in resolved if entry.shot_key
        )
        # Act/shot/time-range instructions also authorise text items inside
        # that range (chapter cards / titles are not listed in shot_map).
        for text_entry in _text_items_in_scope(
            selector, index=index, shot_map=shot_map
        ):
            allowed_ids.add(text_entry.item.id)
            if text_entry.shot_key:
                allowed_shots.add(text_entry.shot_key)
    if not found:
        return None
    return allowed_ids, allowed_shots


def resolve_instruction_scope(
    instruction: DetailEditInstruction,
    *,
    document,
    sequence=None,
) -> tuple[set[str], set[str]] | None:
    """Public wrapper: the item/shot ids an instruction authorises."""

    sequence = sequence or _first_sequence(document)
    index = _item_index(sequence)
    shot_map = _shot_map(document)
    reverse_shots = _reverse_shot_index(shot_map)
    return _instruction_scope(
        instruction,
        index=index,
        shot_map=shot_map,
        sequence=sequence,
        reverse_shots=reverse_shots,
    )


def _entry_item_ids(entry: dict) -> list[str]:
    ids: list[str] = []
    for key in ("clip_item_ids", "text_item_ids", "item_ids"):
        values = entry.get(key)
        if isinstance(values, list):
            ids.extend(str(value) for value in values)
    return ids


def resolve_selector(
    selector: TargetSelector,
    *,
    index: dict[str, _ResolvedItem],
    shot_map: dict[str, dict],
    sequence,
    reverse_shots: dict[str, str],
) -> list[_ResolvedItem]:
    resolved: list[_ResolvedItem] = []

    if selector.type == "item":
        located = index.get(selector.item_id or "")
        if located is not None:
            located.shot_key = reverse_shots.get(located.item.id)
            resolved.append(located)
    elif selector.type == "shot":
        entry = shot_map.get(selector.shot_key or "")
        if isinstance(entry, dict):
            for item_id in _entry_item_ids(entry):
                located = index.get(item_id)
                if located is not None:
                    located.shot_key = selector.shot_key
                    resolved.append(located)
    elif selector.type == "act":
        for shot_key, entry in shot_map.items():
            if not isinstance(entry, dict) or entry.get("act_id") != selector.act_id:
                continue
            for item_id in _entry_item_ids(entry):
                located = index.get(item_id)
                if located is not None:
                    located.shot_key = shot_key
                    resolved.append(located)
    elif selector.type == "time_range":
        start, end = selector.time_range_ms or (0, 0)
        for located in index.values():
            if (
                located.item.timeline_start_ms < end
                and item_timeline_end_ms(located.item) > start
            ):
                located.shot_key = reverse_shots.get(located.item.id)
                resolved.append(located)
    elif selector.type == "global":
        for located in index.values():
            located.shot_key = reverse_shots.get(located.item.id)
            resolved.append(located)

    seen: set[str] = set()
    unique: list[_ResolvedItem] = []
    for located in resolved:
        if located.item.id in seen:
            continue
        seen.add(located.item.id)
        unique.append(located)
    unique.sort(key=lambda entry: entry.item.timeline_start_ms)
    return unique


def _expand_linked(resolved, index, sequence) -> list[_ResolvedItem]:
    """Include linked A/V siblings: editing one half must know the other."""

    groups = {group.id: group for group in sequence.linked_groups}
    out = list(resolved)
    seen = {entry.item.id for entry in out}
    for entry in resolved:
        group_id = getattr(entry.item, "linked_group_id", None)
        group = groups.get(group_id) if group_id else None
        if group is None:
            continue
        for item_id in group.item_ids:
            if item_id in seen:
                continue
            sibling = index.get(item_id)
            if sibling is not None:
                sibling.shot_key = entry.shot_key
                out.append(sibling)
                seen.add(item_id)
    return out


def _modified_items(operation: SemanticOperation, resolved) -> list[_ResolvedItem]:
    """Only the items an operation actually writes are user-edit protected.

    Reading a shot to place an overlay, or to find the cut entering it, must
    not block just because some other item in that shot was edited by hand.
    """

    if isinstance(operation, (SetSubtitleText, SetSubtitleStyle)):
        return _text_items(resolved)
    if isinstance(operation, SetColorGrade):
        return _clip_items(resolved)
    if isinstance(operation, (SetAudioGain, DuckMusic)):
        return _audio_items(resolved)
    # Removal targets non-bound text items, which are resolved by the op
    # itself; the generic shot-scoped check would be both incomplete and too
    # broad.
    return []


def _check_user_edits(
    resolved, *, protect: bool, allow_overwrite: bool, operation: str
) -> None:
    if not protect or allow_overwrite:
        return
    edited = [
        entry.item.id
        for entry in resolved
        if entry.item.provenance.updated_by == "user"
        or entry.item.provenance.created_by == "user"
    ]
    if edited:
        raise EditPlanCompileError(
            "conflict",
            [f"操作 {operation} 会覆盖用户修改的片段：{', '.join(edited)}"],
        )


# --- Operations -----------------------------------------------------------


@dataclass
class _OpResult:
    operations: list[TransactionOperation] = field(default_factory=list)
    applied: list[CompiledOperation] = field(default_factory=list)
    expected_changes: list[ExpectedChange] = field(default_factory=list)
    expected_deleted_item_ids: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    created_item_count: int = 0
    target_item_ids: list[str] = field(default_factory=list)
    target_shot_keys: list[str] = field(default_factory=list)


def _compile_operation(operation: SemanticOperation, **kwargs) -> _OpResult:
    if isinstance(operation, SetSubtitleText):
        return _set_subtitle_text(operation, **kwargs)
    if isinstance(operation, SetSubtitleStyle):
        return _set_subtitle_style(operation, **kwargs)
    if isinstance(operation, AddTextOverlay):
        return _add_text_overlay(operation, **kwargs)
    if isinstance(operation, RemoveTextItems):
        return _remove_text_items(operation, **kwargs)
    if isinstance(operation, SetColorGrade):
        return _set_color_grade(operation, **kwargs)
    if isinstance(operation, ReplaceTransition):
        return _replace_transition(operation, **kwargs)
    if isinstance(operation, SetAudioGain):
        return _set_audio_gain(operation, **kwargs)
    if isinstance(operation, DuckMusic):
        return _duck_music(operation, **kwargs)
    raise EditPlanCompileError(
        "unsupported", [f"不支持的语义操作：{getattr(operation, 'op', '?')}"]
    )


def _match(items, selector: TargetSelector, explicit=None):
    mode = explicit or selector.match
    return items if mode == "all" else items[:1]


def _text_items(resolved) -> list[_ResolvedItem]:
    return [entry for entry in resolved if entry.item.kind == "text"]


def _clip_items(resolved) -> list[_ResolvedItem]:
    return [
        entry
        for entry in resolved
        if entry.item.kind == "clip" and entry.track.type == "video"
    ]


def _audio_items(resolved) -> list[_ResolvedItem]:
    return [
        entry
        for entry in resolved
        if entry.item.kind == "clip" and entry.track.type == "audio"
    ]


def _shots(entries) -> list[str]:
    return sorted({entry.shot_key for entry in entries if entry.shot_key})


def _require(items, message: str, outcome: CompileOutcome = "needs_clarification"):
    if not items:
        raise EditPlanCompileError(outcome, [message])
    return items


def _set_subtitle_text(operation: SetSubtitleText, *, resolved, **_):
    targets = _match(_text_items(resolved), operation.target, operation.match)
    _require(targets, "目标里没有字幕片段")
    ids = [entry.item.id for entry in targets]
    result = _OpResult(
        operations=[
            TransactionOperation(
                op="update_item",
                item_id=entry.item.id,
                payload={"content": operation.content.strip()},
            )
            for entry in targets
        ],
        applied=[
            CompiledOperation(
                type=operation.op,
                target_item_ids=ids,
                target_shot_keys=_shots(targets),
                summary=f"更新 {len(targets)} 条字幕文案",
            )
        ],
        expected_changes=[
            ExpectedChange(
                item_id=entry.item.id,
                field="content",
                equals=operation.content.strip(),
            )
            for entry in targets
        ],
        target_item_ids=ids,
        target_shot_keys=_shots(targets),
    )
    return result


def _set_subtitle_style(operation: SetSubtitleStyle, *, document, resolved, **_):
    # Styles default to "all text in the target", per the orchestration design.
    targets = _match(_text_items(resolved), operation.target, "all")
    _require(targets, "目标里没有字幕片段")
    style = _find_text_style(
        document, style_id=operation.style_id, name=operation.style_name
    )
    if style is None:
        raise EditPlanCompileError(
            "needs_clarification",
            [
                "找不到字幕样式："
                f"{operation.style_id or operation.style_name}"
            ],
        )
    ids = [entry.item.id for entry in targets]
    return _OpResult(
        operations=[
            TransactionOperation(
                op="update_item",
                item_id=entry.item.id,
                payload={"style_id": style.id},
            )
            for entry in targets
        ],
        applied=[
            CompiledOperation(
                type=operation.op,
                target_item_ids=ids,
                target_shot_keys=_shots(targets),
                summary=f"套用字幕样式 {style.name}",
            )
        ],
        expected_changes=[
            ExpectedChange(
                item_id=entry.item.id, field="style_id", equals=style.id
            )
            for entry in targets
        ],
        target_item_ids=ids,
        target_shot_keys=_shots(targets),
    )


def _add_text_overlay(
    operation: AddTextOverlay,
    *,
    document,
    resolved,
    shot_map,
    shot_starts,
    **_,
):
    selector = operation.target
    if selector.type == "global":
        raise EditPlanCompileError(
            "needs_clarification",
            ["叠加文字需要指定镜头或时间范围"],
        )
    start_ms, end_ms = _placement_window(
        selector, resolved=resolved, shot_map=shot_map, shot_starts=shot_starts
    )
    duration = operation.duration_ms
    if end_ms is not None:
        duration = min(duration, max(1, end_ms - start_ms))
    if duration <= 0:
        raise EditPlanCompileError(
            "needs_clarification", ["叠加文字的时长必须大于 0"]
        )

    style = _find_text_style(document, name=operation.style_name)
    style_id = style.id if style is not None else document.settings.default_text_style_id
    if style is None and operation.style_name:
        raise EditPlanCompileError(
            "needs_clarification",
            [f"找不到文字样式：{operation.style_name}"],
        )
    if not style_id:
        raise EditPlanCompileError(
            "unsupported", ["工程没有默认文本样式"]
        )
    position_style = _position_style(document, style_id, operation.position)

    payload: dict[str, Any] = {
        "kind": "text",
        "timeline_start_ms": start_ms,
        "duration_ms": duration,
        "content": operation.content.strip(),
        "role": operation.role,
        "style_id": style_id,
    }
    if position_style is not None:
        payload["text_style"] = position_style.model_dump(mode="json")
    warnings: list[str] = []
    if selector.type == "shot":
        warnings.append(
            "v1 新增文字不会写入 extensions.director.shot_map，"
            "按 shot_key 读取时看不到这条文字"
        )
    return _OpResult(
        operations=[TransactionOperation(op="add_item", payload=payload)],
        applied=[
            CompiledOperation(
                type=operation.op,
                target_shot_keys=[selector.shot_key] if selector.shot_key else [],
                summary=f"在第 {start_ms}ms 添加文字「{operation.content[:20]}」",
            )
        ],
        warnings=warnings,
        created_item_count=1,
        target_shot_keys=[selector.shot_key] if selector.shot_key else [],
    )


def _selector_range(selector: TargetSelector, *, index, shot_map):
    if selector.type == "time_range":
        value = selector.time_range_ms or (0, 0)
        return value[0], value[1]
    if selector.type == "shot":
        entry = shot_map.get(selector.shot_key or "") or {}
        items = [
            index[item_id].item
            for item_id in _entry_item_ids(entry)
            if item_id in index
        ]
    elif selector.type == "act":
        items = [
            index[item_id].item
            for shot_key, entry in shot_map.items()
            if isinstance(entry, dict)
            and entry.get("act_id") == selector.act_id
            for item_id in _entry_item_ids(entry)
            if item_id in index
        ]
    else:
        return None
    if not items:
        return None
    return (
        min(item.timeline_start_ms for item in items),
        max(item_timeline_end_ms(item) for item in items),
    )


def _text_items_in_scope(
    selector: TargetSelector, *, index, shot_map
) -> list[_ResolvedItem]:
    """All text items (including non-bound chapter cards) in the target range."""

    if selector.type == "item":
        located = index.get(selector.item_id or "")
        return (
            [located]
            if located is not None and located.item.kind == "text"
            else []
        )
    if selector.type == "global":
        candidates = [
            entry for entry in index.values() if entry.item.kind == "text"
        ]
    else:
        span = _selector_range(selector, index=index, shot_map=shot_map)
        if span is None:
            return []
        start, end = span
        candidates = [
            entry
            for entry in index.values()
            if entry.item.kind == "text"
            and entry.item.timeline_start_ms < end
            and item_timeline_end_ms(entry.item) > start
        ]
    reverse = _reverse_shot_index(shot_map)
    for entry in candidates:
        entry.shot_key = reverse.get(entry.item.id)
    candidates.sort(key=lambda entry: entry.item.timeline_start_ms)
    return candidates


def _remove_text_items(
    operation: RemoveTextItems,
    *,
    index,
    shot_map,
    protect_user_edits: bool,
    allow_user_edit_overwrite: bool,
    **_,
):
    candidates = _text_items_in_scope(
        operation.target, index=index, shot_map=shot_map
    )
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
        raise EditPlanCompileError(
            "needs_clarification",
            ["没有找到符合条件的文字片段；请给出角色或文字内容"],
        )
    candidates = _match(candidates, operation.target, operation.match)

    bound_ids: set[str] = set()
    for entry in shot_map.values():
        if not isinstance(entry, dict):
            continue
        for key in ("text_item_ids", "item_ids"):
            bound_ids.update(
                str(item_id) for item_id in (entry.get(key) or [])
            )
    bound_hits = [
        entry.item.id for entry in candidates if entry.item.id in bound_ids
    ]
    if bound_hits:
        raise EditPlanCompileError(
            "unsupported",
            [
                "这些文字属于导演绑定的字幕，不能通过细节修订删除："
                + ", ".join(bound_hits)
                + "；请改用故事板修订"
            ],
        )
    if protect_user_edits and not allow_user_edit_overwrite:
        edited = [
            entry.item.id
            for entry in candidates
            if entry.item.provenance.updated_by == "user"
            or entry.item.provenance.created_by == "user"
        ]
        if edited:
            raise EditPlanCompileError(
                "conflict",
                ["目标文字有用户修改，未执行：" + ", ".join(edited)],
            )

    ids = [entry.item.id for entry in candidates]
    return _OpResult(
        operations=[
            TransactionOperation(
                op="delete_item",
                item_id=item_id,
                payload={"mode": "lift", "ripple_scope": "linked"},
            )
            for item_id in ids
        ],
        applied=[
            CompiledOperation(
                type=operation.op,
                target_item_ids=ids,
                target_shot_keys=_shots(candidates),
                summary=f"删除 {len(ids)} 个文字片段",
            )
        ],
        expected_deleted_item_ids=ids,
        target_item_ids=ids,
        target_shot_keys=_shots(candidates),
    )


def _set_color_grade(operation: SetColorGrade, *, document, resolved, **_):
    # Color grading defaults to every target clip in a shot/act/range.
    targets = _match(_clip_items(resolved), operation.target, "all")
    _require(targets, "目标里没有可调色的视频片段")
    spec = get_effect_spec(operation.effect_type)
    if spec is None:
        raise EditPlanCompileError(
            "unsupported",
            [f"不支持的效果类型：{operation.effect_type}"],
            missing_capabilities=[f"effect:{operation.effect_type}"],
        )
    if "video" not in spec.get("targets", []):
        raise EditPlanCompileError(
            "unsupported",
            [f"效果 {operation.effect_type} 不能用于视频片段"],
        )
    params: dict[str, Any] = {}
    if operation.strength != 1.0 or "strength" in spec.get("params", {}):
        if "strength" not in spec.get("params", {}):
            raise EditPlanCompileError(
                "unsupported",
                [f"效果 {operation.effect_type} 不支持强度参数"],
            )
        params = {
            "strength": {"mode": "static", "value": operation.strength}
        }

    operations: list[TransactionOperation] = []
    ids = [entry.item.id for entry in targets]
    for entry in targets:
        existing = next(
            (
                effect
                for effect in entry.item.effects
                if effect.type == operation.effect_type
            ),
            None,
        )
        if existing is not None:
            operations.append(
                TransactionOperation(
                    op="update_effect",
                    item_id=entry.item.id,
                    effect_id=existing.id,
                    payload={"params": params} if params else {"enabled": True},
                )
            )
        else:
            operations.append(
                TransactionOperation(
                    op="add_effect",
                    item_id=entry.item.id,
                    payload={"type": operation.effect_type, "params": params},
                )
            )
    return _OpResult(
        operations=operations,
        applied=[
            CompiledOperation(
                type=operation.op,
                target_item_ids=ids,
                target_shot_keys=_shots(targets),
                summary=f"给 {len(targets)} 个片段应用 {operation.effect_type}",
            )
        ],
        expected_changes=[
            ExpectedChange(
                item_id=entry.item.id,
                field="effect_types",
                equals=operation.effect_type,
            )
            for entry in targets
        ],
        target_item_ids=ids,
        target_shot_keys=_shots(targets),
    )


def _replace_transition(
    operation: ReplaceTransition,
    *,
    document,
    sequence,
    resolved,
    shot_map,
    **_,
):
    spec = get_transition_spec(operation.transition_type)
    if spec is None:
        raise EditPlanCompileError(
            "unsupported",
            [f"不支持的转场类型：{operation.transition_type}"],
            missing_capabilities=[f"transition:{operation.transition_type}"],
        )
    duration = _transition_duration(spec, operation.duration_hint)
    selector = operation.target
    if selector.type == "global":
        raise EditPlanCompileError(
            "unsupported", ["全局替换转场影响过大，请指定镜头或幕"]
        )
    if selector.type == "shot":
        shot_keys = [selector.shot_key]
    else:
        shot_keys = _shots(resolved)
    if not shot_keys:
        raise EditPlanCompileError("needs_clarification", ["没有定位到镜头"])
    if any(key not in shot_map for key in shot_keys):
        raise EditPlanCompileError(
            "needs_clarification",
            [f"镜头没有导演绑定：{key}" for key in shot_keys if key not in shot_map],
        )

    index = _item_index(sequence)
    operations: list[TransactionOperation] = []
    expectations: list[ExpectedChange] = []
    target_ids: list[str] = []
    for shot_key in shot_keys:
        entry = shot_map.get(shot_key) or {}
        clip_ids = [
            str(item_id)
            for item_id in entry.get("clip_item_ids", [])
            if str(item_id) in index
        ]
        if not clip_ids:
            raise EditPlanCompileError(
                "needs_clarification", [f"镜头 {shot_key} 没有绑定视频片段"]
            )
        incoming = next(
            (
                transition
                for transition in sequence.transitions
                if transition.to_item_id in clip_ids
            ),
            None,
        )
        if incoming is not None:
            operations.append(
                TransactionOperation(
                    op="update_transition",
                    transition_id=incoming.id,
                    payload={
                        "type": operation.transition_type,
                        "duration_ms": duration,
                    },
                )
            )
        else:
            first_item = min(
                (index[clip_id].item for clip_id in clip_ids),
                key=lambda item: item.timeline_start_ms,
            )
            previous = _previous_clip(index, sequence, first_item)
            if previous is None:
                raise EditPlanCompileError(
                    "needs_clarification",
                    [
                        f"镜头 {shot_key} 前没有首尾相接的片段，"
                        "无法新建转场"
                    ],
                )
            operations.append(
                TransactionOperation(
                    op="add_transition",
                    payload={
                        "track_id": previous.track_id,
                        "from_item_id": previous.id,
                        "to_item_id": first_item.id,
                        "type": operation.transition_type,
                        "duration_ms": duration,
                    },
                )
            )
        expectations.append(
            ExpectedChange(
                shot_key=shot_key,
                field="transition_type",
                equals=operation.transition_type,
            )
        )
        target_ids.extend(clip_ids)

    ids = sorted(set(target_ids))
    return _OpResult(
        operations=operations,
        applied=[
            CompiledOperation(
                type=operation.op,
                target_item_ids=ids,
                target_shot_keys=shot_keys,
                summary=(
                    f"把 {len(shot_keys)} 个镜头切点的转场改为 "
                    f"{operation.transition_type}"
                ),
            )
        ],
        expected_changes=expectations,
        target_item_ids=ids,
        target_shot_keys=shot_keys,
    )


def _set_audio_gain(operation: SetAudioGain, *, resolved, **_):
    targets = _match(_audio_items(resolved), operation.target)
    _require(
        targets,
        "目标里没有音频片段（画面片段的原声需要先建立联动音频）",
    )
    operations: list[TransactionOperation] = []
    for entry in targets:
        existing = next(
            (
                effect
                for effect in entry.item.effects
                if effect.type == "audio_gain"
            ),
            None,
        )
        params = {
            "gain_db": {"mode": "static", "value": operation.gain_db}
        }
        if existing is not None:
            operations.append(
                TransactionOperation(
                    op="update_effect",
                    item_id=entry.item.id,
                    effect_id=existing.id,
                    payload={"params": params},
                )
            )
        else:
            operations.append(
                TransactionOperation(
                    op="add_effect",
                    item_id=entry.item.id,
                    payload={"type": "audio_gain", "params": params},
                )
            )
    ids = [entry.item.id for entry in targets]
    return _OpResult(
        operations=operations,
        applied=[
            CompiledOperation(
                type=operation.op,
                target_item_ids=ids,
                target_shot_keys=_shots(targets),
                summary=f"把 {len(targets)} 个音频片段增益设为 "
                f"{operation.gain_db} dB",
            )
        ],
        expected_changes=[
            ExpectedChange(
                item_id=entry.item.id,
                field="effect_types",
                equals="audio_gain",
            )
            for entry in targets
        ],
        target_item_ids=ids,
        target_shot_keys=_shots(targets),
    )


def _duck_music(operation: DuckMusic, *, resolved, speech_intervals, **_):
    targets = _match(_audio_items(resolved), operation.target)
    _require(targets, "目标里没有音频片段")
    if not speech_intervals:
        raise EditPlanCompileError(
            "unsupported", ["没有对白区间（字幕/转录），无法生成闪避包络"]
        )
    operations: list[TransactionOperation] = []
    warnings: list[str] = []
    for entry in targets:
        envelope, envelope_warnings = build_duck_envelope(
            entry.item.timeline_start_ms,
            item_timeline_duration_ms(entry.item),
            speech_intervals,
            operation.amount_db,
            attack_ms=operation.attack_ms,
            release_ms=operation.release_ms,
        )
        warnings.extend(envelope_warnings)
        if envelope is None:
            warnings.append(
                f"片段 {entry.item.id} 与对白没有重叠，未生成闪避包络"
            )
            continue
        operations.append(
            TransactionOperation(
                op="update_item",
                item_id=entry.item.id,
                payload={
                    "audio_envelope": [
                        point.model_dump(mode="json") for point in envelope
                    ]
                },
            )
        )
    _require(
        operations,
        "所有目标片段都与对白没有重叠，无法闪避",
        "unsupported",
    )
    ids = sorted({operation.item_id for operation in operations})
    return _OpResult(
        operations=operations,
        applied=[
            CompiledOperation(
                type=operation.op,
                target_item_ids=ids,
                target_shot_keys=_shots(targets),
                summary=f"给 {len(operations)} 个音频片段生成对白闪避包络",
            )
        ],
        expected_changes=[
            ExpectedChange(item_id=item_id, field="audio_envelope")
            for item_id in ids
        ],
        warnings=warnings,
        target_item_ids=ids,
        target_shot_keys=_shots(targets),
    )


# --- Geometry / style helpers --------------------------------------------


def _shot_starts(shot_map: dict[str, dict], index: dict[str, _ResolvedItem]):
    starts: dict[str, int] = {}
    for shot_key, entry in shot_map.items():
        if not isinstance(entry, dict):
            continue
        items = [index[item_id].item for item_id in _entry_item_ids(entry) if item_id in index]
        if items:
            starts[shot_key] = min(item.timeline_start_ms for item in items)
    return starts


def _placement_window(selector, *, resolved, shot_map, shot_starts):
    if selector.type == "shot":
        shot_key = selector.shot_key or ""
        entry = shot_map.get(shot_key) or {}
        items = [
            entry_item
            for entry_item in resolved
            if entry_item.shot_key == shot_key
        ]
        if not items:
            raise EditPlanCompileError(
                "needs_clarification", [f"镜头 {shot_key} 没有可定位的片段"]
            )
        start = shot_starts.get(shot_key)
        if start is None:
            start = min(entry_item.item.timeline_start_ms for entry_item in items)
        end = max(item_timeline_end_ms(entry_item.item) for entry_item in items)
        return start, end
    if selector.type == "time_range":
        start, end = selector.time_range_ms or (0, 0)
        return start, end
    if selector.type == "item":
        located = resolved[0]
        return (
            located.item.timeline_start_ms,
            item_timeline_end_ms(located.item),
        )
    raise EditPlanCompileError(
        "needs_clarification", ["叠加文字需要镜头、时间范围或片段目标"]
    )


def _find_text_style(document, *, style_id=None, name=None):
    for style in document.text_styles:
        if style_id is not None and style.id == style_id:
            return style
        if name is not None and style.name == name:
            return style
    return None


def _position_style(document, style_id: str, position: str):
    if position == "bottom":
        return None
    base = _find_text_style(document, style_id=style_id)
    if base is None:
        return None
    data = {name: getattr(base, name) for name in TextVisualStyle.model_fields}
    style = TextVisualStyle.model_validate(data)
    style.position.y_pct = _POSITION_Y[position]
    return style


def _transition_duration(spec: dict, hint: str) -> int:
    default = int(spec.get("default_duration_ms", 500))
    minimum = int(spec.get("min_duration_ms", 100))
    maximum = int(spec.get("max_duration_ms", 5000))
    if hint == "short":
        return max(minimum, default // 2)
    if hint == "long":
        return min(maximum, max(default, default * 2))
    return min(maximum, max(minimum, default))


def _previous_clip(index, sequence, item):
    track = next(
        (track for track in sequence.tracks if track.id == _track_id(index, item)),
        None,
    )
    if track is None:
        return None
    candidates = [
        candidate
        for candidate in track.items
        if item_timeline_end_ms(candidate) == item.timeline_start_ms
    ]
    return candidates[0] if candidates else None


def _track_id(index, item) -> str | None:
    for located in index.values():
        if located.item.id == item.id:
            return located.track.id
    return None


def _speech_intervals(sequence) -> list[tuple[int, int]]:
    return [
        (item.timeline_start_ms, item_timeline_end_ms(item))
        for track in sequence.tracks
        if track.type == "subtitle"
        for item in track.items
        if item.kind == "text"
    ]


__all__ = [
    "CompiledOperation",
    "CompiledPlan",
    "EditPlanCompileError",
    "compile_edit_plan",
    "resolve_instruction_scope",
    "resolve_selector",
]