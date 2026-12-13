"""Instruction execution and verification.

A shot-list turn hands the editor a contract to apply; an instruction turn hands
it one resolved operation. The director has already turned "这段 / 这个字幕"
into concrete item ids or a time range, so there is no need for a multi-step
planning loop. We execute the operation directly on the draft, read the target
back, and verify the expected change.

Composite operations that need more than a parameter merge (TTS, online asset
import, subtitle generation) fall back to the short editor loop in the
orchestrator.
"""

from __future__ import annotations

from typing import Any

from app.agent.errors import AgentToolError
from app.agent.tools import AgentContext
from app.editing.schema import EditingDocument, EditingItem

# Where an instruction belongs in the five-stage model. It is used for event
# labels and for the checkpoint record; instructions do not run a full stage.
_OPERATION_STAGE = {
    "add_item": "first_cut",
    "update_item": "fine_cut",
    "delete_item": "fine_cut",
    "split_item": "fine_cut",
    "move_item_to_track": "fine_cut",
    "add_track": "first_cut",
    "update_track": "first_cut",
    "delete_track": "first_cut",
    "link_group": "first_cut",
    "unlink_group": "first_cut",
    "add_transition": "fine_cut",
    "update_transition": "fine_cut",
    "remove_transition": "fine_cut",
    "add_effect": "visual",
    "update_effect": "visual",
    "remove_effect": "visual",
    "animate": "visual",
    "add_text": "subtitles",
    "update_text_style": "subtitles",
    "audio_edit": "audio",
    "duck_audio": "audio",
    "tts": "audio",
    "import_transcript": "subtitles",
    "generate_subtitles": "subtitles",
    "import_asset": "visual",
    "replace_clip_source": "fine_cut",
}

# Operations that do not need an existing item/time target.
TARGET_OPTIONAL_OPERATIONS = {
    "add_item",
    "add_text",
    "add_track",
    "update_text_style",
    "import_asset",
    "tts",
    "import_transcript",
    "generate_subtitles",
    "replace_clip_source",
}

# Composite operations need an LLM step because they fan out (asset search,
# subtitle generation, audio envelope math). Everything else is a direct
# transaction atom.
COMPOSITE_OPERATIONS = {
    "add_text",
    "audio_edit",
    "duck_audio",
    "tts",
    "import_asset",
    "import_transcript",
    "generate_subtitles",
    "update_text_style",
    "replace_clip_source",
    # Animation is intentionally implemented by the editor agent, which
    # chooses text_style.animation for text and transform.keyframes for
    # art-text overlays.
    "animate",
}


def stage_for_operation(operation: str) -> str:
    return _OPERATION_STAGE.get(operation, "fine_cut")


def _all_items(document: EditingDocument) -> dict[str, tuple[Any, EditingItem]]:
    return {
        item.id: (track, item)
        for sequence in document.sequences
        for track in sequence.tracks
        for item in track.items
    }


def _item_snapshot(document: EditingDocument) -> dict[str, dict[str, Any]]:
    return {
        item_id: item.model_dump(mode="json")
        for item_id, (_, item) in _all_items(document).items()
    }


def snapshot_items(document: EditingDocument) -> dict[str, dict[str, Any]]:
    """Public snapshot used by the orchestrator around an editor turn."""

    return _item_snapshot(document)


def resolve_target_items(
    ctx: AgentContext, instruction: dict[str, Any]
) -> list[EditingItem]:
    """Resolve the instruction target to concrete current items."""

    target = dict(instruction.get("target") or {})
    document = ctx.current_document()
    index = _all_items(document)
    item_ids = [
        str(item_id)
        for item_id in (target.get("item_ids") or [])
        if item_id
    ]
    missing = [item_id for item_id in item_ids if item_id not in index]
    if missing:
        raise AgentToolError(
            f"指令目标片段不存在：{', '.join(missing[:5])}",
            code="AGENT_INSTRUCTION_TARGET_MISSING",
            hint=(
                "目标可能已被删除或修改；重新 read_timeline / find_items，"
                "或改为向用户确认。"
            ),
            retryable=True,
            details={"missing_item_ids": missing},
        )

    items: list[EditingItem] = []
    seen_item_ids: set[str] = set()
    for item_id in item_ids:
        item = index[item_id][1]
        if item.id not in seen_item_ids:
            items.append(item)
            seen_item_ids.add(item.id)
    track_ids = {
        str(track_id)
        for track_id in (target.get("track_ids") or [])
        if track_id
    }
    beat_ids = {
        str(beat_id)
        for beat_id in (target.get("beat_ids") or [])
        if beat_id
    }
    if beat_ids:
        for item_id, (track, item) in index.items():
            if getattr(item, "beat_id", None) in beat_ids:
                if item.id not in seen_item_ids:
                    items.append(item)
                    seen_item_ids.add(item.id)
    time_range = target.get("time_range") or target.get("time_range_ms")
    if isinstance(time_range, dict):
        start = int(time_range.get("start_ms") or 0)
        end = int(time_range.get("end_ms") or 0)
    elif isinstance(time_range, (list, tuple)) and len(time_range) == 2:
        start, end = int(time_range[0]), int(time_range[1])
    else:
        start = end = None
    if start is not None and end is not None:
        for item_id, (track, item) in index.items():
            if track_ids and track.id not in track_ids:
                continue
            item_end = item.timeline_start_ms + _duration(item)
            if item.timeline_start_ms < end and item_end > start:
                if item.id not in seen_item_ids:
                    items.append(item)
                    seen_item_ids.add(item.id)
    if track_ids and not items:
        for item_id, (track, item) in index.items():
            if track.id in track_ids and item.id not in seen_item_ids:
                items.append(item)
                seen_item_ids.add(item.id)
    return items


def _duration(item: EditingItem) -> int:
    from app.editing.schema import item_timeline_duration_ms

    return item_timeline_duration_ms(item)


def _strip_target_keys(params: dict[str, Any]) -> dict[str, Any]:
    return {
        key: value
        for key, value in params.items()
        if key
        not in {
            "item_id",
            "item_ids",
            "track_id",
            "track_ids",
            "group_id",
            "effect_id",
            "transition_id",
        }
    }


def _build_transaction_operations(
    operation: str,
    params: dict[str, Any],
    items: list[EditingItem],
    instruction: dict[str, Any],
):
    from app.schemas.editing import TransactionOperation

    target = dict(instruction.get("target") or {})
    payload = _strip_target_keys(params)
    item_ids = [item.id for item in items]

    if operation in {
        "add_item",
        "add_transition",
        "add_track",
        "link_group",
        "unlink_group",
    }:
        return [
            TransactionOperation(
                op=operation,
                item_id=params.get("item_id"),
                track_id=params.get("track_id"),
                group_id=params.get("group_id"),
                payload=params,
            )
        ]

    if operation in {"delete_track", "update_track"}:
        track_id = (
            params.get("track_id")
            or next(iter(target.get("track_ids") or []), None)
        )
        if not track_id:
            raise AgentToolError(
                f"{operation} 需要 track_id",
                code="AGENT_INSTRUCTION_TARGET_MISSING",
                retryable=True,
            )
        return [
            TransactionOperation(
                op=operation, track_id=str(track_id), payload=payload
            )
        ]

    if operation == "remove_transition":
        transition_id = params.get("transition_id")
        if not transition_id:
            raise AgentToolError(
                "remove_transition 需要 transition_id",
                code="AGENT_INSTRUCTION_TARGET_MISSING",
                retryable=True,
            )
        return [
            TransactionOperation(
                op=operation,
                transition_id=str(transition_id),
                payload=payload,
            )
        ]

    if operation in {"update_effect", "remove_effect"}:
        effect_id = params.get("effect_id")
        if not effect_id:
            raise AgentToolError(
                f"{operation} 需要 effect_id",
                code="AGENT_INSTRUCTION_TARGET_MISSING",
                retryable=True,
            )
        return [
            TransactionOperation(
                op=operation,
                item_id=item_id,
                effect_id=str(effect_id),
                payload=payload,
            )
            for item_id in item_ids
        ]

    if not item_ids:
        item_id = params.get("item_id")
        if item_id:
            item_ids = [str(item_id)]
        else:
            raise AgentToolError(
                f"{operation} 需要具体 item_id 或时间范围",
                code="AGENT_INSTRUCTION_TARGET_MISSING",
                hint=(
                    "先 read_selection / find_items / read_timeline_summary "
                    "把指代解析成 item_id；解析不了就 ask_user。"
                ),
                retryable=True,
            )
    if operation == "delete_item":
        # Deleting one member of an A/V linked group expands to the whole
        # group; deleting the sibling again in the same transaction would fail.
        seen_groups: set[str] = set()
        filtered: list[str] = []
        item_index = {item.id: item for item in items}
        for item_id in item_ids:
            item = item_index.get(item_id)
            group_id = getattr(item, "linked_group_id", None) if item else None
            if group_id:
                if group_id in seen_groups:
                    continue
                seen_groups.add(group_id)
            filtered.append(item_id)
        item_ids = filtered
    return [
        TransactionOperation(op=operation, item_id=item_id, payload=payload)
        for item_id in item_ids
    ]


def execute_instruction(
    ctx: AgentContext, instruction: dict[str, Any]
) -> dict[str, Any]:
    """Execute one instruction on the draft and verify the result.

    Returns the tool result envelope plus ``verification``. Raises
    :class:`AgentToolError` when the instruction cannot be executed directly;
    the orchestrator may then fall back to the short editor loop.
    """

    from app.agent.editor_tools import build_editor_toolbox
    from app.agent.operation_registry import operation_registry

    batch = instruction.get("operations")
    if isinstance(batch, list) and batch:
        return _execute_batch(ctx, instruction, batch)

    operation = str(instruction.get("operation") or "").strip()
    spec = operation_registry.get(operation)
    if spec is None:
        raise AgentToolError(
            f"指令操作不在操作目录中：{operation}",
            code="AGENT_OPERATION_NOT_FOUND",
            hint="先用 list_operations / describe_operation 选择合法操作",
            retryable=True,
        )

    params = dict(instruction.get("params") or {})
    items = resolve_target_items(ctx, instruction)
    target = dict(instruction.get("target") or {})
    if (
        operation not in TARGET_OPTIONAL_OPERATIONS
        and not items
        and not params.get("item_id")
    ):
        raise AgentToolError(
            "指令目标为空，无法执行",
            code="AGENT_INSTRUCTION_TARGET_MISSING",
            hint="先解析具体 item_ids 或 time_range；解析不了就 ask_user",
            retryable=True,
        )

    box = build_editor_toolbox(stage_for_operation(operation))
    before = _item_snapshot(ctx.current_document())

    if operation in COMPOSITE_OPERATIONS:
        # Composite tools do their own fan-out (asset search, subtitle
        # generation, envelope math). Give them the resolved target and let the
        # short editor loop in the orchestrator take over if parameters are not
        # enough.
        call_params = dict(params)
        if items:
            if "item_id" not in call_params:
                call_params["item_id"] = items[0].id
            if operation == "add_text" and len(items) > 1:
                call_params["items"] = [
                    {"item_id": item.id, **params} for item in items
                ]
                call_params.pop("item_id", None)
        if operation == "replace_clip_source":
            call_params.setdefault("item_id", items[0].id if items else None)
        result = box.call("run_operation", {"name": operation, "params": call_params}, ctx)
    else:
        operations = _build_transaction_operations(
            operation, params, items, instruction
        )
        result = box.call(
            "execute_operations",
            {
                "operations": [
                    operation.model_dump(mode="json")
                    for operation in operations
                ]
            },
            ctx,
        )

    if not result.get("ok"):
        return result

    after = _item_snapshot(ctx.current_document())
    verification = verify_instruction(
        instruction,
        before,
        after,
        target_item_ids=[item.id for item in items],
        created_item_ids=(result.get("data") or {}).get("created_item_ids") or [],
        deleted_item_ids=(result.get("data") or {}).get("deleted_item_ids") or [],
    )
    result = dict(result)
    result["data"] = {
        **(result.get("data") or {}),
        "verification": verification,
        "instruction_id": instruction.get("instruction_id"),
        "operation": operation,
        "target_item_ids": [item.id for item in items],
    }
    if verification["issues"]:
        result["warnings"] = [
            *(result.get("warnings") or []),
            *verification["issues"],
        ]
    return result


def _execute_batch(
    ctx: AgentContext,
    instruction: dict[str, Any],
    batch: list[Any],
) -> dict[str, Any]:
    """Execute a set of related instruction items in order.

    The director frequently needs several small edits for one user request
    (move two subtitles, resize both, add animations). Each item still goes
    through the same deterministic executor and verification; the whole set is
    committed as the single ``turn_end`` checkpoint.
    """

    results: list[dict[str, Any]] = []
    merged_issues: list[str] = []
    merged_warnings: list[str] = []
    changed: list[str] = []
    targets: list[str] = []
    created: list[str] = []
    deleted: list[str] = []
    for index, raw in enumerate(batch, start=1):
        if not isinstance(raw, dict):
            raise AgentToolError(
                f"operations[{index}] 必须是对象",
                code="AGENT_INVALID_ARGUMENT",
            )
        sub = {
            **{
                key: value
                for key, value in instruction.items()
                if key
                not in {
                    "operations",
                    "operation",
                    "target",
                    "params",
                    "constraints",
                    "expected_outcome",
                    "goal",
                }
            },
            **raw,
        }
        sub.setdefault(
            "instruction_id",
            f"{instruction.get('instruction_id') or 'ins'}:{index}",
        )
        try:
            result = execute_instruction(ctx, sub)
        except AgentToolError:
            raise
        results.append(result)
        if not result.get("ok"):
            error = result.get("error") or {}
            detail = "；".join(error.get("issues") or [])
            if error.get("hint"):
                detail = f"{detail}；{error['hint']}" if detail else error["hint"]
            merged_issues.append(
                f"第 {index} 条（{raw.get('operation')}）："
                f"{error.get('message') or '执行失败'}"
                + (f"（{detail}）" if detail else "")
            )
            break
        verification = (
            (result.get("data") or {}).get("verification") or {}
        )
        merged_issues.extend(verification.get("issues") or [])
        merged_warnings.extend(verification.get("warnings") or [])
        changed.extend(verification.get("changed_item_ids") or [])
        targets.extend(verification.get("target_item_ids") or [])
        created.extend(verification.get("created_item_ids") or [])
        deleted.extend(verification.get("deleted_item_ids") or [])

    verification = {
        "ok": not merged_issues,
        "issues": list(dict.fromkeys(merged_issues)),
        "warnings": list(dict.fromkeys(merged_warnings)),
        "changed_item_ids": sorted(set(changed)),
        "target_item_ids": sorted(set(targets)),
        "created_item_ids": sorted(set(created)),
        "deleted_item_ids": sorted(set(deleted)),
        "operations": [
            {
                "operation": (result.get("data") or {}).get("operation"),
                "ok": bool(result.get("ok")),
                "verification": (result.get("data") or {}).get(
                    "verification"
                ),
            }
            for result in results
        ],
    }
    ok_value = all(result.get("ok") for result in results) and not merged_issues
    data: dict[str, Any] = {
        "verification": verification,
        "instruction_id": instruction.get("instruction_id"),
        "operation": "batch",
        "target_item_ids": verification["target_item_ids"],
        "created_item_ids": verification["created_item_ids"],
        "deleted_item_ids": verification["deleted_item_ids"],
        "no_change": not (
            verification["changed_item_ids"]
            or verification["created_item_ids"]
            or verification["deleted_item_ids"]
        ),
        "operations": verification["operations"],
    }
    if ok_value:
        return {
            "ok": True,
            "tool": "execute_instructions",
            "summary": f"已执行 {len(results)} 条指令",
            "data": data,
            "warnings": verification["warnings"],
        }
    error = {
        "code": "AGENT_INSTRUCTION_BATCH_FAILED",
        "message": "；".join(verification["issues"][:6])
        or "批量指令执行失败",
        "issues": verification["issues"],
        "retryable": False,
        "details": {"operations": verification["operations"]},
    }
    return {"ok": False, "tool": "execute_instructions", "error": error, "data": data}


def _changed_keys(
    before: dict[str, Any], after: dict[str, Any]
) -> set[str]:
    keys = set(before) | set(after)
    changed = {
        key
        for key in keys
        if before.get(key) != after.get(key)
    }
    # Merely touching an item is not a meaningful edit.
    changed.discard("updated_at")
    if "provenance" in changed:
        before_prov = {
            key: value
            for key, value in (before.get("provenance") or {}).items()
            if key != "updated_by"
        }
        after_prov = {
            key: value
            for key, value in (after.get("provenance") or {}).items()
            if key != "updated_by"
        }
        if before_prov == after_prov:
            changed.discard("provenance")
    return changed


def verify_instruction(
    instruction: dict[str, Any],
    before: dict[str, dict[str, Any]],
    after: dict[str, dict[str, Any]],
    *,
    target_item_ids: list[str],
    created_item_ids: list[str],
    deleted_item_ids: list[str],
) -> dict[str, Any]:
    issues: list[str] = []
    warnings: list[str] = []
    operation = str(instruction.get("operation") or "")
    params = dict(instruction.get("params") or {})
    target_ids = [item_id for item_id in target_item_ids if item_id]

    if operation == "delete_item":
        remaining = [item_id for item_id in target_ids if item_id in after]
        if remaining:
            issues.append(f"指令要求删除，但这些片段仍然存在：{', '.join(remaining)}")
        if not deleted_item_ids and not target_ids:
            issues.append("删除指令没有删除任何片段")
    elif operation in {"add_item", "add_text"} and not target_ids:
        if not created_item_ids:
            issues.append("新增指令没有创建任何片段")
    elif operation == "animate":
        for item_id in target_ids:
            item_after = after.get(item_id)
            if item_after is None:
                issues.append(f"{item_id}: 动画目标片段不存在")
                continue
            if item_after.get("kind") == "text":
                animation = (
                    ((item_after.get("text") or {}).get("style") or {})
                    .get("animation")
                    or {}
                )
                if not animation.get("preset") or animation.get(
                    "preset"
                ) == "none":
                    issues.append(
                        f"{item_id}: 文字没有写入入场动画"
                        "（text_style.animation.preset）"
                    )
            else:
                keyframes = (
                    (item_after.get("transform") or {}).get("keyframes")
                    or {}
                )
                if not keyframes:
                    issues.append(
                        f"{item_id}: 艺术字/叠加没有写入关键帧动画"
                        "（transform.keyframes）"
                    )
    else:
        changed = [
            item_id
            for item_id in target_ids
            if item_id in before
            and item_id in after
            and _changed_keys(before[item_id], after[item_id])
        ]
        if target_ids and not changed and not created_item_ids:
            issues.append(
                "指令执行后目标片段没有变化；检查参数是否匹配当前字段"
            )

    # Verify the explicit keys named in params when the item still exists.
    for item_id in target_ids:
        item_before = before.get(item_id)
        item_after = after.get(item_id)
        if item_before is None or item_after is None:
            continue
        for key, value in params.items():
            if key in {
                "item_id",
                "track_id",
                "effect_id",
                "transition_id",
                "text_style",
                "position",
                "transform",
                "content",
            }:
                continue
            if key in item_before and item_before[key] != item_after[key]:
                continue
        if isinstance(params.get("content"), str):
            if (
                item_after.get("text", {}).get("content")
                != params["content"]
            ):
                issues.append(
                    f"{item_id}: 文字内容没有更新为指令要求的内容"
                )

    # Preserve-other-items is a hard expectation for every instruction.
    expected_touched = set(target_ids) | set(created_item_ids) | set(
        deleted_item_ids
    )
    touched = {
        item_id
        for item_id in set(before) | set(after)
        if before.get(item_id) != after.get(item_id)
    }
    unexpected = touched - expected_touched
    if unexpected:
        warnings.append(
            "指令意外改动了非目标片段："
            + ", ".join(sorted(unexpected)[:10])
        )

    return {
        "ok": not issues,
        "issues": issues,
        "warnings": warnings,
        "changed_item_ids": sorted(touched),
        "target_item_ids": target_ids,
        "created_item_ids": list(created_item_ids),
        "deleted_item_ids": list(deleted_item_ids),
    }


def verify_instruction_batch(
    instruction: dict[str, Any],
    before: dict[str, dict[str, Any]],
    after: dict[str, dict[str, Any]],
    *,
    resolved_targets: dict[int, list[str]] | None = None,
) -> dict[str, Any]:
    """Verify a single instruction or a batch after the editor has run."""

    batch = instruction.get("operations")
    entries = (
        [entry for entry in batch if isinstance(entry, dict)]
        if isinstance(batch, list) and batch
        else [instruction]
    )
    created = [item_id for item_id in after if item_id not in before]
    deleted = [item_id for item_id in before if item_id not in after]
    issues: list[str] = []
    warnings: list[str] = []
    changed: set[str] = set()
    targets: set[str] = set()
    per_operation: list[dict[str, Any]] = []
    for index, entry in enumerate(entries, start=1):
        target_ids = list(
            (entry.get("target") or {}).get("item_ids") or []
        )
        if not target_ids and resolved_targets:
            target_ids = list(resolved_targets.get(index - 1) or [])
        result = verify_instruction(
            entry,
            before,
            after,
            target_item_ids=target_ids,
            created_item_ids=created,
            deleted_item_ids=deleted,
        )
        issues.extend(result["issues"])
        warnings.extend(result["warnings"])
        changed.update(result["changed_item_ids"])
        targets.update(result["target_item_ids"])
        per_operation.append(
            {
                "operation": entry.get("operation"),
                "ok": bool(result["ok"]),
                "verification": result,
            }
        )
    return {
        "ok": not issues,
        "issues": list(dict.fromkeys(issues)),
        "warnings": list(dict.fromkeys(warnings)),
        "changed_item_ids": sorted(changed),
        "target_item_ids": sorted(targets),
        "created_item_ids": created,
        "deleted_item_ids": deleted,
        "operations": per_operation,
    }