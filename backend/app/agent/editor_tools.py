"""Editor-only timeline write tools.

Every write goes through ``DraftMixin`` -> ``MutationCore``; the formal document
is untouched until the orchestrator commits a checkpoint. Each successful call
emits ``draft.updated`` / ``draft.diff`` events for the workbench.
"""

from __future__ import annotations

import math
import time
from typing import Any

from pydantic import ValidationError

from app.agent.errors import AgentToolError
from app.agent.operation_registry import operation_registry
from app.agent.shot_list import (
    ShotListError,
    apply_in_memory,
    compare_applied,
    compile_shot_list,
    contract_from_plan,
)
from app.asset_library.client import IMPORT_DEADLINE_MONOTONIC
from app.core.exceptions import (
    AssetLibraryTimeoutError,
    EditingItemOverlapError,
    EditingValidationError,
)
from app.agent.tools import AgentContext, ToolSpec, Toolbox, ok
from app.editing.schema import (
    item_timeline_duration_ms,
    sequence_duration_ms,
)
from app.editing.text_layout import (
    absolute_position_pct,
    default_position_pct,
    transform_for_position,
)
from app.schemas.editing import (
    GenerateSubtitlesRequest,
    TransactionOperation,
    UpdateTextStyleRequest,
)


_OPERATION_TOP_LEVEL_KEYS = {
    "op",
    "local_id",
    "item_id",
    "effect_id",
    "transition_id",
    "track_id",
    "group_id",
    "payload",
}

_TRANSFORM_UNIT_FIELDS = {
    # Explicit percentage/ratio aliases. ``x``/``y`` themselves stay in
    # composition pixels; these names make the model's intent unambiguous.
    "x_pct": ("x", 100.0),
    "y_pct": ("y", 100.0),
    "x_ratio": ("x", 1.0),
    "y_ratio": ("y", 1.0),
}
_TRANSFORM_FIELDS = {
    "x",
    "y",
    "scale",
    "rotation",
    "opacity",
    "anchor",
    "keyframes",
    *_TRANSFORM_UNIT_FIELDS,
}
_TRANSFORM_ALIASES = {
    "pos_x": "x",
    "position_x": "x",
    "pos_y": "y",
    "position_y": "y",
}
_PLACEHOLDER_TRANSFORM_VALUES = {
    "?",
    "？",
    "",
    "null",
    "none",
    "nil",
    "undefined",
    "n/a",
    "na",
    "...",
    "…",
}
_CLIP_SOURCE_ALIASES = {
    "source_start_ms": "source_in_ms",
    "source_end_ms": "source_out_ms",
    "source_start": "source_in_ms",
    "source_end": "source_out_ms",
    "asset_in_ms": "source_in_ms",
    "asset_out_ms": "source_out_ms",
    "clip_in_ms": "source_in_ms",
    "clip_out_ms": "source_out_ms",
}


def _normalize_add_item_payload(payload: dict[str, Any]) -> None:
    """Accept common clip source aliases and require an explicit out point.

    Models frequently write ``source_start_ms`` / ``source_end_ms``. Those
    used to be ignored by ``AddItemRequest``; the missing out point then
    defaulted to the entire asset, silently producing a huge clip and an
    overlap on every later add. Normalize the aliases and reject a clip that
    still has no source out point instead of guessing "whole asset".
    """

    if payload.get("kind") != "clip":
        return
    for alias, target in _CLIP_SOURCE_ALIASES.items():
        if alias not in payload:
            continue
        value = payload.pop(alias)
        payload.setdefault(target, value)
    if "start_ms" in payload and "timeline_start_ms" not in payload:
        payload["timeline_start_ms"] = payload.pop("start_ms")
    if "end_ms" in payload:
        end_ms = payload.pop("end_ms")
        if (
            "duration_ms" not in payload
            and "timeline_start_ms" in payload
        ):
            try:
                duration = int(end_ms) - int(payload["timeline_start_ms"])
            except (TypeError, ValueError):
                duration = 0
            if duration > 0:
                payload["duration_ms"] = duration
    unknown_source = [
        key
        for key in payload
        if (
            "source" in str(key).lower()
            or str(key).lower().startswith("clip_")
        )
        and key not in {"source_in_ms", "source_out_ms"}
    ]
    if unknown_source:
        raise AgentToolError(
            "add_item 使用了不支持的素材入出点字段："
            f"{sorted(unknown_source)}。请写成 source_in_ms / source_out_ms。",
            code="AGENT_OPERATION_INVALID",
            hint=(
                "示例：{\"kind\":\"clip\",\"asset_id\":\"ast_...\","
                "\"source_in_ms\":1000,\"source_out_ms\":4000}"
            ),
        )
    if payload.get("source_out_ms") is None and payload.get("duration_ms") is not None:
        try:
            source_in = int(payload.get("source_in_ms") or 0)
            payload["source_out_ms"] = source_in + int(payload["duration_ms"])
        except (TypeError, ValueError):
            pass
    if payload.get("source_out_ms") is None:
        raise AgentToolError(
            "add_item clip 必须提供 source_out_ms。"
            "source_start_ms/source_end_ms 不是有效字段名，"
            "请写成 source_in_ms/source_out_ms；"
            "不要让系统默认取整段素材，否则后续片段会全部重叠。",
            code="AGENT_OPERATION_INVALID",
            hint=(
                "示例：{\"kind\":\"clip\",\"asset_id\":\"ast_...\","
                "\"timeline_start_ms\":0,\"source_in_ms\":1000,"
                "\"source_out_ms\":4000}"
            ),
        )


_TRANSFORM_HINT = (
    'transform 只允许 x/y/scale/rotation/opacity/anchor/keyframes，'
    '值必须是真实数字（例如 {"x": 0, "scale": 1.1, "opacity": 0.9}）。'
    '注意 x/y 是画面像素，不是 0–1 比例，也不是百分比；'
    '不知道像素时改用 x_pct/y_pct（如 y_pct=-10 表示上移 10% 画面高度）'
    '或 x_ratio/y_ratio（如 y_ratio=-0.1 等价）。'
    '不要使用 pos_x/scale_x 等字段，也不要用 "?" 占位。'
)


def _clean_transform(raw: dict[str, Any]) -> dict[str, Any]:
    """Reject schema-shaped placeholders before they become silent no-ops.

    ``ItemTransform`` allows extra fields, so ``{"pos_x": "?"}`` used to be
    accepted as an empty transform: the draft only bumped ``updated_at`` and
    the model repeated the same "successful" call forever. Validate the keys
    and placeholder values at the agent boundary instead.
    """

    cleaned: dict[str, Any] = {}
    unknown: list[str] = []
    for key, value in raw.items():
        target = _TRANSFORM_ALIASES.get(key, key)
        if target not in _TRANSFORM_FIELDS:
            unknown.append(str(key))
            continue
        if (
            isinstance(value, str)
            and value.strip().lower() in _PLACEHOLDER_TRANSFORM_VALUES
        ):
            raise AgentToolError(
                f"transform.{key} 的值 {value!r} 不是有效值。"
                f"{_TRANSFORM_HINT}",
                code="AGENT_OPERATION_INVALID",
            )
        if target in cleaned:
            raise AgentToolError(
                f"transform 同时包含 {key} 和 {target}，请只保留一个。"
                f"{_TRANSFORM_HINT}",
                code="AGENT_OPERATION_INVALID",
            )
        cleaned[target] = value
    if unknown:
        raise AgentToolError(
            "transform 包含不支持或不存在的字段："
            + "、".join(unknown)
            + "。"
            + _TRANSFORM_HINT,
            code="AGENT_OPERATION_INVALID",
        )
    return cleaned


def _validate_transform_payload(
    op: str, payload: dict[str, Any]
) -> None:
    if op not in {"add_item", "update_item"} or "transform" not in payload:
        return
    transform = payload["transform"]
    if transform is None:
        payload.pop("transform", None)
    elif not isinstance(transform, dict):
        raise AgentToolError(
            f"transform 必须是对象。{_TRANSFORM_HINT}",
            code="AGENT_OPERATION_INVALID",
        )
    elif not transform:
        if op == "update_item":
            raise AgentToolError(
                "transform 不能为空对象；不修改位置/缩放时请省略该字段。"
                f"{_TRANSFORM_HINT}",
                code="AGENT_OPERATION_INVALID",
            )
        payload.pop("transform", None)
    else:
        payload["transform"] = _clean_transform(transform)


def _normalize_transaction_operation(
    item: dict[str, Any],
) -> dict[str, Any]:
    """Fold model-shaped extra fields into ``payload``.

    Models often put ``type`` / ``params`` / ``start_ms`` / ``mode`` on the
    operation instead of inside ``payload``. The transaction schema only reads
    ``payload`` for those, so lift them instead of failing the whole batch.
    """

    raw = dict(item)
    name_as_op = False
    if not raw.get("op") and isinstance(raw.get("name"), str):
        # Some models use {"name": "add_item", "args": {...}}.
        raw["op"] = raw["name"]
        name_as_op = True
    payload = raw.get("payload")
    payload = dict(payload) if isinstance(payload, dict) else {}
    for alias in ("args", "arguments", "input"):
        candidate = raw.get(alias)
        if isinstance(candidate, dict):
            for key, value in candidate.items():
                payload.setdefault(key, value)
    for key, value in raw.items():
        if key in _OPERATION_TOP_LEVEL_KEYS or key in {
            "args",
            "arguments",
            "input",
        }:
            continue
        if key == "name" and name_as_op:
            continue
        payload.setdefault(key, value)

    op = str(raw.get("op") or "")
    if op == "add_item" and "kind" not in payload:
        candidate_kind = payload.get("item_type") or payload.get("type")
        if candidate_kind in {"clip", "text", "overlay"}:
            payload["kind"] = candidate_kind
    if op == "add_item":
        _normalize_add_item_payload(payload)
    if op == "update_item":
        if "start_ms" in payload:
            payload.setdefault("timeline_start_ms", payload["start_ms"])
            payload.pop("start_ms", None)
        payload.pop("end_ms", None)
        for alias in ("text_content", "text", "new_text"):
            if alias in payload and "content" not in payload:
                payload["content"] = payload[alias]
    if op == "add_transition":
        if "item_a_id" in payload:
            payload.setdefault("from_item_id", payload["item_a_id"])
        if "item_b_id" in payload:
            payload.setdefault("to_item_id", payload["item_b_id"])
    _validate_transform_payload(op, payload)

    for id_key in (
        "item_id",
        "effect_id",
        "transition_id",
        "track_id",
        "group_id",
    ):
        if not raw.get(id_key) and isinstance(payload.get(id_key), str):
            raw[id_key] = payload[id_key]

    normalized = {
        key: raw[key] for key in _OPERATION_TOP_LEVEL_KEYS if key in raw
    }
    normalized["payload"] = payload
    return normalized


def _parse_operations(raw: Any) -> list[TransactionOperation]:
    if not isinstance(raw, list) or not raw:
        raise AgentToolError(
            "operations 必须是非空数组",
            code="AGENT_INVALID_ARGUMENT",
        )
    if len(raw) > 200:
        raise AgentToolError(
            "单次事务最多 200 个操作",
            code="AGENT_INVALID_ARGUMENT",
        )
    parsed: list[TransactionOperation] = []
    transaction_ops = operation_registry.transaction_ops()
    for index, item in enumerate(raw, start=1):
        if not isinstance(item, dict):
            raise AgentToolError(
                f"第 {index} 个操作必须是对象",
                code="AGENT_INVALID_ARGUMENT",
            )
        item = _normalize_transaction_operation(item)
        op_name = str(item.get("op") or "").strip()
        if (
            op_name
            and op_name not in transaction_ops
            and operation_registry.get(op_name) is not None
        ):
            raise AgentToolError(
                f"{op_name} 不是事务操作，execute_operations 只接收"
                " add_item/update_item/delete_item 等时间线操作",
                code="AGENT_OPERATION_COMPOSITE",
                hint=(
                    f"改用 run_operation："
                    f'{{"name":"{op_name}","params":{{...}}}}'
                ),
            )
        try:
            parsed.append(TransactionOperation.model_validate(item))
        except ValidationError as exc:
            messages = [
                f"{'.'.join(str(part) for part in error.get('loc', ()))}: "
                f"{error.get('msg')}"
                for error in exc.errors()
            ]
            raise AgentToolError(
                f"第 {index} 个操作参数错误：" + "；".join(messages),
                code="AGENT_OPERATION_INVALID",
            ) from exc
    return parsed


def _item_ids(items) -> list[str]:
    return [item.id for item in items]


_FLAT_STYLE_ALIASES = {
    "font_size_px": ("font", "size_px"),
    "font_family": ("font", "family"),
    "font_weight": ("font", "weight"),
    "font_italic": ("font", "italic"),
    "color": ("fill", "color"),
    "fill_color": ("fill", "color"),
    "fill_opacity": ("fill", "opacity"),
    "stroke_color": ("stroke", "color"),
    "outline_color_hex": ("stroke", "color"),
    "stroke_width_px": ("stroke", "width_px"),
    "outline_width_px": ("stroke", "width_px"),
    "stroke_opacity": ("stroke", "opacity"),
    "background_color": ("background", "color"),
    "background_opacity": ("background", "opacity"),
    "background_alpha": ("background", "opacity"),
    "padding_px": ("background", "padding_px"),
    "background_padding_px": ("background", "padding_px"),
    "position_x_pct": ("position", "x_pct"),
    "position_y_pct": ("position", "y_pct"),
}


def _merge_text_style(
    base: dict[str, Any], patch: dict[str, Any]
) -> dict[str, Any]:
    from copy import deepcopy

    merged = deepcopy(base)
    for key in _FLAT_STYLE_ALIASES:
        merged.pop(key, None)
    nested_keys = {
        "font",
        "fill",
        "stroke",
        "shadow",
        "background",
        "position",
        "safe_area",
    }
    for key, value in patch.items():
        if key in nested_keys and isinstance(value, dict):
            current = merged.get(key)
            current = dict(current) if isinstance(current, dict) else {}
            current.update(value)
            merged[key] = current
        elif key == "animation":
            if value is None:
                merged["animation"] = None
            elif isinstance(value, str):
                merged["animation"] = {"preset": value}
            elif isinstance(value, dict):
                current = merged.get("animation")
                current = dict(current) if isinstance(current, dict) else {}
                current.update(value)
                merged["animation"] = current
            else:
                merged["animation"] = value
        elif key in _FLAT_STYLE_ALIASES:
            group, field = _FLAT_STYLE_ALIASES[key]
            current = merged.get(group)
            current = dict(current) if isinstance(current, dict) else {}
            current[field] = value
            merged[group] = current
        else:
            merged[key] = value
    return merged


_STYLE_POSITION_HINT = (
    "文字位置现在由每条文字的 transform 控制："
    '用 position={"x_pct": 50, "y_pct": 82}（绝对百分比）。'
    "text_style.position 的 x_pct/y_pct 已不再影响排版，"
    "只有 anchor（left/center/right）仍用于对齐。"
)


def _check_style_position_patch(patch: dict[str, Any]) -> None:
    """Reject layout-bearing style position writes before merging.

    The merged style always carries a ``position`` object even when the model
    did not send one, so the check must look at the raw patch.  A 50/50
    position is accepted as harmless style-snapshot noise; anything else would
    silently not move the text and must become a clear retry.
    """

    nested = patch.get("position")
    if isinstance(nested, dict):
        for axis in ("x_pct", "y_pct"):
            if axis not in nested:
                continue
            value = nested[axis]
            if isinstance(value, bool):
                raise AgentToolError(
                    f"text_style.position.{axis} 必须是数字。"
                    f"{_STYLE_POSITION_HINT}",
                    code="AGENT_OPERATION_INVALID",
                )
            try:
                number = float(value)
            except (TypeError, ValueError) as exc:
                raise AgentToolError(
                    f"text_style.position.{axis} 必须是数字。"
                    f"{_STYLE_POSITION_HINT}",
                    code="AGENT_OPERATION_INVALID",
                ) from exc
            if not math.isfinite(number):
                raise AgentToolError(
                    f"text_style.position.{axis} 必须是有限数字。"
                    f"{_STYLE_POSITION_HINT}",
                    code="AGENT_OPERATION_INVALID",
                )
            if abs(number - 50.0) > 1e-6:
                raise AgentToolError(
                    f"text_style.position.{axis}={number:g} 不会移动文字。"
                    f"{_STYLE_POSITION_HINT}",
                    code="AGENT_OPERATION_INVALID",
                )
            nested[axis] = 50.0
    for alias, axis in (
        ("position_x_pct", "x_pct"),
        ("position_y_pct", "y_pct"),
    ):
        if alias not in patch:
            continue
        value = patch[alias]
        if isinstance(value, bool):
            raise AgentToolError(
                f"text_style.{alias} 必须是数字。{_STYLE_POSITION_HINT}",
                code="AGENT_OPERATION_INVALID",
            )
        try:
            number = float(value)
        except (TypeError, ValueError) as exc:
            raise AgentToolError(
                f"text_style.{alias} 必须是数字。{_STYLE_POSITION_HINT}",
                code="AGENT_OPERATION_INVALID",
            ) from exc
        if not math.isfinite(number) or abs(number - 50.0) > 1e-6:
            raise AgentToolError(
                f"text_style.{alias}={value!r} 不会移动文字。"
                f"{_STYLE_POSITION_HINT}",
                code="AGENT_OPERATION_INVALID",
            )
        patch[alias] = 50.0


def _item_by_id(ctx: AgentContext, item_id: str):
    sequence = ctx.current_sequence()
    if sequence is None:
        return None
    for track in sequence.tracks:
        for item in track.items:
            if item.id == item_id:
                return item
    return None


def _prepare_text_styles(
    ctx: AgentContext, operations: list[TransactionOperation]
) -> None:
    """Merge partial/flat text_style patches into the item's current style.

    Models often send ``{"font_size_px": 72, "outline_width_px": 4}``. Without
    a merge this becomes a fresh TextVisualStyle with default values, which
    shrinks/reset an existing style. Merge instead.
    """

    document = ctx.current_document()
    shared = {style.id: style for style in document.text_styles}
    for operation in operations:
        raw_patch = operation.payload.get("text_style")
        if isinstance(raw_patch, dict):
            _check_style_position_patch(raw_patch)
        if operation.op != "update_item":
            continue
        patch = raw_patch
        if not isinstance(patch, dict) or not patch:
            continue
        item_id = operation.item_id or operation.payload.get("item_id")
        if not isinstance(item_id, str):
            continue
        item = _item_by_id(ctx, item_id)
        if item is None or item.kind != "text":
            continue
        if item.text.style is not None:
            base = item.text.style.model_dump(mode="json")
        elif item.text.style_id and item.text.style_id in shared:
            base = shared[item.text.style_id].model_dump(mode="json")
        else:
            base = {}
        operation.payload["text_style"] = _merge_text_style(base, patch)


def _frame_size(ctx: AgentContext) -> tuple[int, int]:
    sequence = ctx.current_sequence()
    fmt = getattr(sequence, "format", None)
    width = int(getattr(fmt, "width", 1920) or 1920)
    height = int(getattr(fmt, "height", 1080) or 1080)
    return width, height


def _transform_ratio_warnings(
    ctx: AgentContext, operations: list[TransactionOperation]
) -> list[str]:
    """Warn when a canonical x/y looks like the model meant a ratio.

    ``y=-0.32`` is a third of a pixel on a 1920-high canvas. It is legal, but
    in practice it almost always means "up 32%". Keep the write (sub-pixel
    nudges are valid) and tell the model the pixel/percentage equivalent.
    """

    width, height = _frame_size(ctx)
    warnings: list[str] = []
    for operation in operations:
        if operation.op not in {"add_item", "update_item"}:
            continue
        transform = operation.payload.get("transform")
        if not isinstance(transform, dict):
            continue
        for axis, size, label in (
            ("x", width, "宽"),
            ("y", height, "高"),
        ):
            value = transform.get(axis)
            if (
                isinstance(value, (int, float))
                and not isinstance(value, bool)
                and 0 < abs(value) < 1
            ):
                pct = value / size * 100
                warnings.append(
                    f"transform.{axis}={value:g} 按像素处理，"
                    f"只有画面{label}的 {pct:.3f}%；这不是比例。"
                    f"若本意是 {value * 100:g}%，请写 "
                    f"{axis}_pct={value * 100:g} 或 "
                    f"{axis}={round(value * size, 2)}。"
                )
    return warnings


def _convert_transform_units(
    ctx: AgentContext, operations: list[TransactionOperation]
) -> None:
    """Resolve explicit percentage/ratio aliases to composition pixels.

    ``x`` / ``y`` are pixels on the sequence canvas. Models often reason in
    ratios (``y=-0.1`` meant "up 10%") which moved an item by less than one
    pixel. Keep pixels canonical, but accept ``x_pct`` / ``y_pct`` and
    ``x_ratio`` / ``y_ratio`` so the unit is explicit and never guessed.
    """

    width, height = _frame_size(ctx)
    for operation in operations:
        transform = operation.payload.get("transform")
        if not isinstance(transform, dict):
            continue
        resolved: dict[str, float] = {}
        for key, (axis, divisor) in _TRANSFORM_UNIT_FIELDS.items():
            if key not in transform:
                continue
            if axis in transform or axis in resolved:
                raise AgentToolError(
                    f"transform 同时包含 {axis} 和 {key}，只能保留一个。"
                    f"{_TRANSFORM_HINT}",
                    code="AGENT_OPERATION_INVALID",
                )
            raw = transform.pop(key)
            try:
                number = float(raw)
            except (TypeError, ValueError) as exc:
                raise AgentToolError(
                    f"transform.{key} 必须是数字，收到 {raw!r}。"
                    f"{_TRANSFORM_HINT}",
                    code="AGENT_OPERATION_INVALID",
                ) from exc
            size = width if axis == "x" else height
            resolved[axis] = round(number * size / divisor, 2)
        transform.update(resolved)


def _prepare_transforms(
    ctx: AgentContext, operations: list[TransactionOperation]
) -> None:
    """Merge partial transform patches into the item's current transform.

    ``update_item`` replaces the whole transform object when the field is
    present. A model that only wants to move an item would otherwise reset
    ``scale`` and drop keyframes (including entrance animations). Merge the
    patch with the item's current transform instead.
    """

    for operation in operations:
        if operation.op != "update_item":
            continue
        patch = operation.payload.get("transform")
        if not isinstance(patch, dict) or not patch:
            continue
        item_id = operation.item_id or operation.payload.get("item_id")
        if not isinstance(item_id, str):
            continue
        item = _item_by_id(ctx, item_id)
        if item is None:
            continue
        merged = item.transform.model_dump(mode="json")
        merged.update(patch)
        operation.payload["transform"] = merged


_POSITION_KEYS = {
    "x",
    "y",
    "x_pct",
    "y_pct",
    "x_ratio",
    "y_ratio",
    "pos_x",
    "position_x",
    "pos_y",
    "position_y",
}
_TEXT_POSITION_HINT = (
    '文字位置用 position={"x_pct": 50, "y_pct": 82}（绝对画面百分比，'
    "0–100）。不要同时传 transform.x/y；transform 的 x/y 是相对画面"
    "中心的像素偏移，主要给关键帧动画使用。"
)


def _parse_text_position(raw: Any) -> dict[str, float]:
    if not isinstance(raw, dict):
        raise AgentToolError(
            f"position 必须是对象，例如 {{\"x_pct\": 50, \"y_pct\": 82}}。"
            f"{_TEXT_POSITION_HINT}",
            code="AGENT_OPERATION_INVALID",
        )
    unknown = set(raw) - {"x_pct", "y_pct"}
    if unknown:
        raise AgentToolError(
            f"position 只支持 x_pct / y_pct，不支持 {sorted(unknown)}。"
            f"{_TEXT_POSITION_HINT}",
            code="AGENT_OPERATION_INVALID",
        )
    parsed: dict[str, float] = {}
    for axis in ("x_pct", "y_pct"):
        if axis not in raw:
            continue
        value = raw[axis]
        if isinstance(value, bool):
            raise AgentToolError(
                f"position.{axis} 必须是数字。{_TEXT_POSITION_HINT}",
                code="AGENT_OPERATION_INVALID",
            )
        try:
            number = float(value)
        except (TypeError, ValueError) as exc:
            raise AgentToolError(
                f"position.{axis} 必须是数字。{_TEXT_POSITION_HINT}",
                code="AGENT_OPERATION_INVALID",
            ) from exc
        if not math.isfinite(number) or number < 0 or number > 100:
            raise AgentToolError(
                f"position.{axis} 必须在 0–100 之间。{_TEXT_POSITION_HINT}",
                code="AGENT_OPERATION_INVALID",
            )
        parsed[axis] = number
    if not parsed:
        raise AgentToolError(
            f"position 至少需要 x_pct 或 y_pct。{_TEXT_POSITION_HINT}",
            code="AGENT_OPERATION_INVALID",
        )
    return parsed


def _reject_position_conflict(transform: dict[str, Any]) -> None:
    if set(transform) & _POSITION_KEYS:
        raise AgentToolError(
            "position 与 transform 的位置字段不能同时出现；"
            "只保留一种。" + _TEXT_POSITION_HINT,
            code="AGENT_OPERATION_INVALID",
        )
    keyframes = transform.get("keyframes")
    if isinstance(keyframes, dict) and (
        "x" in keyframes or "y" in keyframes
    ):
        raise AgentToolError(
            "position 不能和 transform.keyframes 的 x/y 同时使用；"
            "需要动画时直接写关键帧。" + _TEXT_POSITION_HINT,
            code="AGENT_OPERATION_INVALID",
        )


def _shift_keyframes_for_position(
    transform: dict[str, Any],
    item,
    delta_x: float,
    delta_y: float,
) -> None:
    frames: dict[str, Any] = {
        prop: [frame.model_dump(mode="json") for frame in values]
        for prop, values in item.transform.keyframes.items()
    }
    for prop, delta in (("x", delta_x), ("y", delta_y)):
        for frame in frames.get(prop, []):
            frame["value"] = max(
                -100_000.0, min(100_000.0, float(frame["value"]) + delta)
            )
    patch_keyframes = transform.get("keyframes")
    if isinstance(patch_keyframes, dict):
        frames.update(patch_keyframes)
    if frames:
        transform["keyframes"] = frames


def _resolve_text_positions(
    ctx: AgentContext, operations: list[TransactionOperation]
) -> None:
    width, height = _frame_size(ctx)
    for operation in operations:
        payload = operation.payload
        raw_position = payload.get("position")
        if raw_position is not None:
            payload.pop("position", None)
        item = None
        is_text = False
        if operation.op == "add_item":
            is_text = payload.get("kind") == "text"
        elif operation.op == "update_item":
            item_id = operation.item_id or payload.get("item_id")
            if isinstance(item_id, str):
                item = _item_by_id(ctx, item_id)
            is_text = item is not None and item.kind == "text"

        if raw_position is None:
            if operation.op == "add_item" and is_text:
                transform = payload.get("transform")
                transform = dict(transform) if isinstance(transform, dict) else {}
                if not (set(transform) & {"x", "y"}):
                    role = str(payload.get("role") or "subtitle")
                    x_pct, y_pct = default_position_pct(role)
                    x, y = transform_for_position(
                        x_pct, y_pct, width, height
                    )
                    transform["x"] = x
                    transform["y"] = y
                    payload["transform"] = transform
            continue

        if operation.op == "update_item" and item is None:
            raise AgentToolError(
                "片段不存在，无法设置 position",
                code="AGENT_ITEM_NOT_FOUND",
                hint="先用 read_window / find_items 确认 item_id",
            )
        if not is_text:
            raise AgentToolError(
                "position 只用于 text 片段；其他片段请用 transform。"
                f"{_TEXT_POSITION_HINT}",
                code="AGENT_OPERATION_INVALID",
            )
        transform = payload.get("transform")
        transform = dict(transform) if isinstance(transform, dict) else {}
        _reject_position_conflict(transform)
        parsed = _parse_text_position(raw_position)

        if operation.op == "add_item":
            x_pct = parsed.get("x_pct", 50.0)
            y_pct = parsed.get("y_pct", 50.0)
        else:
            if item is None:
                raise AgentToolError(
                    "文字片段不存在，无法设置 position",
                    code="AGENT_ITEM_NOT_FOUND",
                    hint="先用 read_window / find_items 确认 item_id",
                )
            current_x_pct, current_y_pct = absolute_position_pct(
                item.transform, width, height
            )
            x_pct = parsed.get("x_pct", current_x_pct)
            y_pct = parsed.get("y_pct", current_y_pct)
            old_x, old_y = item.transform.x, item.transform.y
        new_x, new_y = transform_for_position(x_pct, y_pct, width, height)
        if operation.op == "update_item" and item is not None:
            _shift_keyframes_for_position(
                transform, item, new_x - old_x, new_y - old_y
            )
        transform["x"] = new_x
        transform["y"] = new_y
        payload["transform"] = transform


def _execute(
    ctx: AgentContext,
    operations: list[TransactionOperation],
    *,
    tool: str,
) -> dict[str, Any]:
    for operation in operations:
        _validate_transform_payload(operation.op, operation.payload)
    unit_warnings = _transform_ratio_warnings(ctx, operations)
    _convert_transform_units(ctx, operations)
    _resolve_text_positions(ctx, operations)
    _prepare_transforms(ctx, operations)
    _prepare_text_styles(ctx, operations)
    draft = ctx.require_draft()
    try:
        result = ctx.editing_service.apply_draft_operations(
            ctx.project.id,
            draft.draft_id,
            operations,
            sequence_id=draft.sequence_id,
        )
    except EditingItemOverlapError as exc:
        conflict = exc.conflict_item_id
        candidate = exc.candidate_item_id
        message = "片段会与同轨已有片段重叠"
        if conflict:
            message = (
                f"片段 {candidate or '当前片段'} 在 "
                f"{exc.candidate_start_ms}–{exc.candidate_end_ms}ms "
                f"与 {conflict} 的 "
                f"{exc.conflict_start_ms}–{exc.conflict_end_ms}ms 重叠"
            )
        hint = (
            "目标轨道该时间段已有片段：换时间或换轨道；"
            "字幕/标题可省略 track_id 自动新建字幕轨；"
            "BGM/SFX 可省略 track_id 让系统自动找空轨/建新轨。"
        )
        if conflict and any(
            (operation.item_id or operation.payload.get("item_id"))
            == conflict
            and operation.op
            in {"update_item", "delete_item", "move_item_to_track", "split_item"}
            for operation in operations
        ):
            hint = (
                f"冲突片段 {conflict} 也在本次事务里。事务按顺序逐个校验："
                f"先把 {conflict} 移走或删除/修剪，腾出 "
                f"{exc.conflict_start_ms}–{exc.conflict_end_ms}ms，"
                f"再修改 {candidate or '当前片段'}；"
                "不能靠排在后面的操作消除前面已经产生的重叠。"
            )
        raise AgentToolError(
            message,
            code="EDITING_ITEM_OVERLAP",
            hint=hint,
            details=exc.to_detail(),
            issues=[
                message,
            ],
        ) from exc
    except EditingValidationError as exc:
        issues = list(exc.issues)
        hint = "按 issues 修正参数；不要原样重复同一批操作。"
        if any(
            "效果参数" in issue
            and ("必须是数字" in issue or "keyframes" in issue)
            for issue in issues
        ):
            hint = (
                "add_effect 只支持静态参数："
                '{"参数名":{"value":值}}，不支持 keyframes。'
                "入场动画改用 update_item：文字用 text_style.animation="
                '{"preset":"fade","in_ms":300}；艺术字/叠加用 '
                'transform.keyframes={"opacity":[{"at_ms":0,"value":0},'
                '{"at_ms":300,"value":1}]}。'
            )
        raise AgentToolError(
            "工程文档校验失败：" + "；".join(issues[:5]),
            code=exc.code,
            hint=hint,
            issues=issues,
            retryable=True,
        ) from exc
    created_ids = _item_ids(result.created_items)
    updated_ids = _item_ids(result.updated_items)
    # ``updated_at`` always changes when an item is touched, so a mutation
    # that only rewrites the timestamp is not real progress. Treating it as a
    # no-op lets the loop guard stop schema-shaped garbage calls (e.g. a
    # transform full of "?" placeholders) instead of running to the step cap.
    meaningful_changes = [
        change
        for change in result.changed
        if not str(change.get("path", "")).endswith(
            ("/updated_at", "/provenance/updated_by")
        )
    ]
    no_change = not (
        created_ids or result.deleted_item_ids or meaningful_changes
    )
    ctx.store.append_event(
        ctx.db,
        job_id=ctx.job.id,
        event="draft.updated",
        payload={
            "draft_id": draft.draft_id,
            "draft_revision": result.draft_revision,
            "sequence_id": result.sequence_id,
            "created_item_ids": created_ids,
            "updated_item_ids": updated_ids,
            "deleted_item_ids": list(result.deleted_item_ids),
            "operation_count": len(operations),
            "no_change": no_change,
        },
        from_state="running",
        to_state="running",
    )
    if meaningful_changes:
        ctx.store.append_event(
            ctx.db,
            job_id=ctx.job.id,
            event="draft.diff",
            payload={
                "draft_id": draft.draft_id,
                "draft_revision": result.draft_revision,
                "changes": meaningful_changes[:20],
                "ops": result.ops[:20],
            },
            from_state="running",
            to_state="running",
        )
    sequence = ctx.current_sequence()
    warnings = [*result.warnings, *unit_warnings]
    data = {
        "draft_id": draft.draft_id,
        "draft_revision": result.draft_revision,
        "created_item_ids": created_ids,
        "updated_item_ids": updated_ids,
        "deleted_item_ids": list(result.deleted_item_ids),
        "operation_log": list(result.ops),
        "changed": meaningful_changes[:20],
        "no_change": no_change,
        "warnings": warnings,
        "total_duration_ms": (
            sequence_duration_ms(sequence) if sequence is not None else 0
        ),
        "item_count": sum(
            len(track.items) for track in sequence.tracks
        )
        if sequence is not None
        else 0,
    }
    if no_change:
        summary = (
            f"草稿 r{result.draft_revision}：本次操作没有产生有效变更"
            "（只更新了时间戳）。"
        )
        next_hint = (
            "这次调用没有改变任何内容，不要用相同参数重复调用。"
            "请按 read_item / describe_operation 的字段说明换成真实值重试；"
            "transform 不能写 \"?\" 占位。若本阶段已无需改动，"
            "直接调用 report_stage。"
        )
    else:
        summary = (
            f"草稿 r{result.draft_revision}：新增 {len(created_ids)}，"
            f"修改 {len(updated_ids)}，删除 {len(result.deleted_item_ids)}；"
            f"总时长 {data['total_duration_ms'] / 1000:.1f}s"
        )
        next_hint = "继续下一个 beat，或调用 report_stage 结束本阶段"
    return ok(
        tool,
        summary,
        data,
        warnings=warnings,
        next_hint=next_hint,
    )


def _execute_operations(
    ctx: AgentContext, args: dict[str, Any]
) -> dict[str, Any]:
    operations = _parse_operations(args.get("operations"))
    return _execute(ctx, operations, tool="execute_operations")


def _text_payload(
    ctx: AgentContext, raw: dict[str, Any]
) -> dict[str, Any]:
    content = str(raw.get("content") or raw.get("text") or "").strip()
    if not content:
        raise AgentToolError("content 不能为空", code="AGENT_TEXT_EMPTY")
    start = int(
        raw.get("timeline_start_ms")
        if raw.get("timeline_start_ms") is not None
        else (raw.get("start_ms") or 0)
    )
    if start < 0:
        raise AgentToolError(
            "timeline_start_ms 不能为负",
            code="AGENT_INVALID_ARGUMENT",
        )
    duration = raw.get("duration_ms")
    if duration is None and raw.get("end_ms") is not None:
        duration = int(raw["end_ms"]) - start
    duration_ms = int(duration or 0)
    if duration_ms <= 0:
        raise AgentToolError(
            "加文字需要 duration_ms 或 end_ms",
            code="AGENT_INVALID_ARGUMENT",
            hint="例如 start_ms=1000, end_ms=4000，或 duration_ms=3000",
        )
    payload: dict[str, Any] = {
        "kind": "text",
        "timeline_start_ms": start,
        "duration_ms": duration_ms,
        "content": content,
    }
    # A requested track is only a preference: if it is missing, locked, not a
    # subtitle track, or already occupied at this time, drop it so MutationCore
    # picks a free subtitle track (or creates one). This lets simultaneous
    # titles/subtitles coexist instead of failing with an overlap.
    track_id = raw.get("track_id")
    if track_id:
        sequence = ctx.current_sequence()
        track = next(
            (
                item
                for item in (sequence.tracks if sequence else [])
                if item.id == track_id
            ),
            None,
        )
        usable = (
            track is not None
            and track.type == "subtitle"
            and not track.state.locked
            and ctx.editing_service._track_has_room(
                track, start, duration_ms
            )
        )
        if usable:
            payload["track_id"] = track_id
    for key in (
        "role",
        "style_id",
        "text_style",
        "beat_id",
        "position",
        "transform",
    ):
        if raw.get(key) is not None:
            payload[key] = raw[key]
    return payload


def _add_text(ctx: AgentContext, args: dict[str, Any]) -> dict[str, Any]:
    item_id = args.get("item_id")
    if item_id:
        payload: dict[str, Any] = {"item_id": item_id}
        for key in (
            "content",
            "role",
            "style_id",
            "text_style",
            "position",
            "transform",
        ):
            if key in args and args[key] is not None:
                payload[key] = args[key]
        start = args.get("timeline_start_ms")
        if start is None:
            start = args.get("start_ms")
        if start is not None:
            payload["timeline_start_ms"] = int(start)
        duration = args.get("duration_ms")
        if duration is None and args.get("end_ms") is not None and start is not None:
            duration = int(args["end_ms"]) - int(start)
        if duration is not None:
            payload["duration_ms"] = int(duration)
        if len(payload) == 1:
            raise AgentToolError(
                "只给了 item_id，没有要修改的文本字段",
                code="AGENT_INVALID_ARGUMENT",
            )
        operation = TransactionOperation(
            op="update_item", item_id=str(item_id), payload=payload
        )
        return _execute(ctx, [operation], tool="add_text")

    items = args.get("items")
    if isinstance(items, list) and items:
        if len(items) > 200:
            raise AgentToolError(
                "单次最多添加 200 条文字",
                code="AGENT_INVALID_ARGUMENT",
            )
        operations: list[TransactionOperation] = []
        for raw in items:
            if not isinstance(raw, dict):
                continue
            target_id = raw.get("item_id")
            if target_id:
                payload: dict[str, Any] = {}
                content = raw.get("content")
                if content is None:
                    content = raw.get("text")
                if content is not None:
                    payload["content"] = str(content)
                for key in (
                    "role",
                    "style_id",
                    "text_style",
                    "position",
                    "transform",
                ):
                    if raw.get(key) is not None:
                        payload[key] = raw[key]
                start = raw.get("timeline_start_ms")
                if start is None:
                    start = raw.get("start_ms")
                if start is not None:
                    payload["timeline_start_ms"] = int(start)
                duration = raw.get("duration_ms")
                if duration is None and raw.get("end_ms") is not None and start is not None:
                    duration = int(raw["end_ms"]) - int(start)
                if duration is not None:
                    payload["duration_ms"] = int(duration)
                if not payload:
                    raise AgentToolError(
                        f"文字条目 {target_id} 没有要修改的字段",
                        code="AGENT_INVALID_ARGUMENT",
                    )
                operations.append(
                    TransactionOperation(
                        op="update_item",
                        item_id=str(target_id),
                        payload=payload,
                    )
                )
            else:
                operations.append(
                    TransactionOperation(
                        op="add_item", payload=_text_payload(ctx, raw)
                    )
                )
        if not operations:
            raise AgentToolError(
                "items 里没有有效的文字条目",
                code="AGENT_INVALID_ARGUMENT",
            )
        return _execute(ctx, operations, tool="add_text")

    return _execute(
        ctx,
        [TransactionOperation(op="add_item", payload=_text_payload(ctx, args))],
        tool="add_text",
    )


def _announce_draft(ctx: AgentContext, result) -> None:
    draft = ctx.require_draft()
    created_ids = _item_ids(result.created_items)
    updated_ids = _item_ids(result.updated_items)
    ctx.store.append_event(
        ctx.db,
        job_id=ctx.job.id,
        event="draft.updated",
        payload={
            "draft_id": draft.draft_id,
            "draft_revision": result.draft_revision,
            "sequence_id": result.sequence_id,
            "created_item_ids": created_ids,
            "updated_item_ids": updated_ids,
            "deleted_item_ids": list(result.deleted_item_ids),
        },
        from_state="running",
        to_state="running",
    )


def _audio_edit(
    ctx: AgentContext, args: dict[str, Any]
) -> dict[str, Any]:
    item_id = args.get("item_id")
    if not item_id:
        raise AgentToolError(
            "audio_edit 需要 item_id", code="AGENT_INVALID_ARGUMENT"
        )
    params: dict[str, Any] = {}
    nested = args.get("payload")
    if isinstance(nested, dict):
        params.update(nested)
    for key in ("fade_in_ms", "fade_out_ms", "audio_envelope", "gain_db"):
        if key in args:
            params.setdefault(key, args[key])
    payload = {
        key: params[key]
        for key in ("fade_in_ms", "fade_out_ms", "audio_envelope")
        if key in params
    }
    track = item = None
    if "gain_db" in params and "audio_envelope" not in payload:
        gain = max(-60.0, min(0.0, float(params["gain_db"])))
        track, item = _find_clip(ctx, str(item_id))
        if track.type != "audio":
            raise AgentToolError(
                "gain_db 只能作用于音频片段",
                code="AGENT_INVALID_ARGUMENT",
                hint="对视频片段请改它联动的 A1 音频片段",
            )
        duration = item_timeline_duration_ms(item)
        payload["audio_envelope"] = [
            {"at_ms": 0, "gain_db": gain},
            {"at_ms": max(1, duration), "gain_db": gain},
        ]
    if not payload:
        raise AgentToolError(
            "audio_edit 没有要修改的音频字段",
            code="AGENT_INVALID_ARGUMENT",
        )
    if "audio_envelope" not in payload and (
        "fade_in_ms" in payload or "fade_out_ms" in payload
    ):
        if item is None:
            track, item = _find_clip(ctx, str(item_id))
        fade_in_same = (
            "fade_in_ms" not in payload
            or int(payload["fade_in_ms"]) == item.fade_in_ms
        )
        fade_out_same = (
            "fade_out_ms" not in payload
            or int(payload["fade_out_ms"]) == item.fade_out_ms
        )
        if fade_in_same and fade_out_same:
            raise AgentToolError(
                "audio_edit 没有产生变化："
                f"fade_in_ms={item.fade_in_ms}ms，"
                f"fade_out_ms={item.fade_out_ms}ms 已经是当前值。"
                "duck_audio 只改音量包络，不会重置淡入淡出。",
                code="AGENT_NO_CHANGE",
                hint=(
                    "不需要再设置淡入淡出。直接 report_stage，"
                    "或用 audio_envelope 调整音量；不要重复同样的 audio_edit。"
                ),
                retryable=False,
            )
    return _execute(
        ctx,
        [
            TransactionOperation(
                op="update_item", item_id=str(item_id), payload=payload
            )
        ],
        tool="audio_edit",
    )


def _find_clip(ctx: AgentContext, item_id: str):
    sequence = ctx.current_sequence()
    if sequence is None:
        raise AgentToolError("工程缺少序列", code="AGENT_NO_SEQUENCE")
    for track in sequence.tracks:
        for item in track.items:
            if item.id == item_id:
                return track, item
    raise AgentToolError(
        f"找不到片段：{item_id}",
        code="AGENT_ITEM_NOT_FOUND",
        hint="先用 find_items / read_window 确认 id",
    )


def _duck_audio(
    ctx: AgentContext, args: dict[str, Any]
) -> dict[str, Any]:
    item_id = str(args.get("item_id") or "").strip()
    if not item_id:
        raise AgentToolError(
            "duck_audio 需要 item_id", code="AGENT_INVALID_ARGUMENT"
        )
    track, item = _find_clip(ctx, item_id)
    if track.type != "audio":
        raise AgentToolError(
            "duck_audio 只能作用于音频轨上的片段",
            code="AGENT_INVALID_ARGUMENT",
            hint="对视频片段请先找到它联动的 A1 音频片段",
        )
    from app.agent.read_tools import collect_agent_speech_intervals

    intervals, speech_warnings = collect_agent_speech_intervals(ctx)
    if not intervals:
        raise AgentToolError(
            "没有可用的人声区间，无法闪避",
            code="AGENT_NO_SPEECH_INTERVALS",
            hint="确认素材分析里有语音/字幕，或改用 audio_envelope 手动调音量",
            issues=speech_warnings,
        )
    duck_db = float(args.get("duck_db", -12))
    duck_db = max(-30.0, min(-3.0, duck_db))
    margin = max(0, min(1000, int(args.get("margin_ms", 150))))
    fade = max(0, min(1000, int(args.get("fade_ms", 100))))

    # Duck relative to the clip's existing level instead of flattening it to
    # 0 dB. A user who set -8 dB before ducking should hear -20 dB under
    # speech, not -12 dB; rewriting the envelope also used to silently erase
    # that gain and send the model into a pointless "restore gain" loop.
    base_gain = 0.0
    if item.audio_envelope:
        base_gain = max(
            -60.0, min(0.0, max(point.gain_db for point in item.audio_envelope))
        )
    ducked_gain = max(-60.0, min(0.0, base_gain + duck_db))

    start = item.timeline_start_ms
    duration = item_timeline_duration_ms(item)
    spans: list[tuple[int, int]] = []
    for raw_start, raw_end in intervals:
        local_start = max(0, raw_start - start - margin)
        local_end = min(duration, raw_end - start + margin)
        if local_end <= local_start:
            continue
        if spans and local_start <= spans[-1][1] + fade:
            spans[-1] = (spans[-1][0], max(spans[-1][1], local_end))
        else:
            spans.append((local_start, local_end))
    if not spans:
        raise AgentToolError(
            "人声区间与这个音频片段没有交集",
            code="AGENT_NO_SPEECH_INTERVALS",
            hint="确认片段位置和 read_speech_intervals 的区间",
        )

    points: list[tuple[int, float]] = [(0, base_gain)]
    for span_start, span_end in spans:
        ramp_in_at = max(0, span_start - fade)
        span_start = max(ramp_in_at, span_start)
        points.append((ramp_in_at, base_gain))
        points.append((span_start, ducked_gain))
        points.append((span_end, ducked_gain))
        ramp_out_at = min(duration, span_end + fade)
        points.append((ramp_out_at, base_gain))
    points.append((duration, base_gain))

    normalized: list[dict[str, Any]] = []
    for at_ms, gain in sorted(points):
        if normalized and at_ms <= normalized[-1]["at_ms"]:
            normalized[-1]["gain_db"] = gain
            continue
        normalized.append({"at_ms": int(at_ms), "gain_db": round(gain, 2)})
    if len(normalized) > 64:
        raise AgentToolError(
            f"人声区间太多，闪避需要 {len(normalized)} 个包络点（上限 64）",
            code="AGENT_AUDIO_ENVELOPE_TOO_COMPLEX",
            hint="先合并过碎的字幕，再对 BGM 做闪避",
        )
    return _execute(
        ctx,
        [
            TransactionOperation(
                op="update_item",
                item_id=item_id,
                payload={"audio_envelope": normalized},
            )
        ],
        tool="duck_audio",
    )


def _import_transcript(
    ctx: AgentContext, args: dict[str, Any]
) -> dict[str, Any]:
    asset_id = str(args.get("asset_id") or "").strip()
    if not asset_id:
        raise AgentToolError(
            "import_transcript 需要 asset_id",
            code="AGENT_INVALID_ARGUMENT",
        )
    draft = ctx.require_draft()
    result = ctx.editing_service.import_draft_transcript(
        ctx.db,
        ctx.project,
        draft.draft_id,
        asset_id=asset_id,
        force=bool(args.get("force")),
    )
    _announce_draft(ctx, result)
    transcript = result.payload.get("transcript") or {}
    return ok(
        "import_transcript",
        f"导入转录 {transcript.get('id')}，{len(transcript.get('segments') or [])} 个句段",
        {
            "draft_id": draft.draft_id,
            "draft_revision": result.draft_revision,
            "transcript": transcript,
        },
        warnings=list(result.warnings),
        next_hint="调用 generate_subtitles 生成字幕片段",
    )


def _generate_subtitles(
    ctx: AgentContext, args: dict[str, Any]
) -> dict[str, Any]:
    transcript_id = str(args.get("transcript_id") or "").strip()
    if not transcript_id:
        raise AgentToolError(
            "generate_subtitles 需要 transcript_id",
            code="AGENT_INVALID_ARGUMENT",
        )
    request = GenerateSubtitlesRequest(
        transcript_id=transcript_id,
        track_id=args.get("track_id"),
        max_chars=int(args.get("max_chars") or 18),
        max_cps=float(args.get("max_cps") or 9.0),
        min_duration_ms=int(args.get("min_duration_ms") or 800),
        max_duration_ms=int(args.get("max_duration_ms") or 6000),
        gap_ms=int(args.get("gap_ms") or 80),
        replace=bool(args.get("replace")),
        expected_revision=1,
    )
    draft = ctx.require_draft()
    result = ctx.editing_service.generate_draft_subtitles(
        ctx.project.id, draft.draft_id, request
    )
    _announce_draft(ctx, result)
    created_ids = _item_ids(result.created_items)
    return ok(
        "generate_subtitles",
        f"生成 {len(created_ids)} 条字幕（草稿 r{result.draft_revision}）",
        {
            "draft_id": draft.draft_id,
            "draft_revision": result.draft_revision,
            "transcript_id": transcript_id,
            "created_item_ids": created_ids,
            "deleted_item_ids": list(result.deleted_item_ids),
        },
        warnings=list(result.warnings),
        next_hint="检查字幕轨是否重叠；需要样式时用 update_text_style",
    )


_STYLE_REQUEST_KEYS = (
    "name",
    "font",
    "fill",
    "stroke",
    "shadow",
    "background",
    "position",
    "alignment",
    "line_height",
    "max_chars_per_line",
    "safe_area",
    "animation",
)


def _update_text_style(
    ctx: AgentContext, args: dict[str, Any]
) -> dict[str, Any]:
    style_id = str(args.get("style_id") or "").strip()
    if not style_id:
        raise AgentToolError(
            "update_text_style 需要 style_id",
            code="AGENT_INVALID_ARGUMENT",
            hint="先用 read_dependencies 看 style_id",
        )
    patch: dict[str, Any] = {
        key: value
        for key, value in args.items()
        if key not in {"style_id", "changes", "updates"}
    }
    for wrapper in ("changes", "updates"):
        if isinstance(args.get(wrapper), dict):
            patch.update(args[wrapper])
    recognized = set(_STYLE_REQUEST_KEYS) | set(_FLAT_STYLE_ALIASES)
    if not (recognized & set(patch)):
        raise AgentToolError(
            "update_text_style 没有可识别的样式字段",
            code="AGENT_INVALID_ARGUMENT",
            hint="传 font/fill/stroke/background 等字段，"
            "或 font_size_px / color / outline_width_px 等扁平字段",
        )
    _check_style_position_patch(patch)
    document = ctx.current_document()
    current = next(
        (style for style in document.text_styles if style.id == style_id),
        None,
    )
    base = current.model_dump(mode="json") if current is not None else {}
    merged = _merge_text_style(base, patch)
    request = UpdateTextStyleRequest(
        **{
            key: merged[key]
            for key in _STYLE_REQUEST_KEYS
            if key in merged
        },
        expected_revision=1,
    )
    draft = ctx.require_draft()
    result = ctx.editing_service.update_draft_text_style(
        ctx.project.id, draft.draft_id, style_id, request
    )
    _announce_draft(ctx, result)
    style = result.payload.get("text_style") or {}
    return ok(
        "update_text_style",
        f"修改共享文本样式 {style_id}（草稿 r{result.draft_revision}）",
        {
            "draft_id": draft.draft_id,
            "draft_revision": result.draft_revision,
            "style": style,
        },
    )


def _ensure_draft_baseline(ctx: AgentContext) -> None:
    """Reject out-of-band writes before importing assets or synthesizing TTS.

    Those two paths touch the formal document outside the draft. If the user
    edited it in the meantime, rebasing the draft would silently overwrite
    their change, so stop and let the checkpoint conflict flow handle it.
    """

    draft = ctx.require_draft()
    document = ctx.editing_service.read_document_for_view(ctx.project.id)
    if document is None:
        return
    sequence = next(
        (
            item
            for item in document.sequences
            if item.id == draft.sequence_id
        ),
        None,
    )
    if (
        draft.base_editing_revision != document.meta.revision
        or (
            sequence is not None
            and draft.base_sequence_revision != sequence.revision
        )
    ):
        raise AgentToolError(
            "正式文档在任务期间被修改，草稿基线已过期",
            code="AGENT_DRAFT_CONFLICT",
            hint="先停止本 turn，基于最新版本重试",
            retryable=False,
        )


def _tts(ctx: AgentContext, args: dict[str, Any]) -> dict[str, Any]:
    service = getattr(ctx, "tts_service", None)
    if service is None:
        raise AgentToolError(
            "当前 agent 没有接入 TTS 服务",
            code="AGENT_TTS_NOT_CONFIGURED",
            hint="改用工程里已有的音频素材",
            retryable=False,
        )
    text = str(args.get("text") or "").strip()
    if not text:
        raise AgentToolError("tts 需要 text", code="AGENT_INVALID_ARGUMENT")
    _ensure_draft_baseline(ctx)
    from app.services.tts_service import (
        TTSNotConfiguredError,
        TTSServiceError,
    )

    try:
        result = service.synthesize(
            ctx.db,
            ctx.project,
            text=text,
            voice=args.get("voice"),
            style=args.get("style"),
        )
    except TTSNotConfiguredError as exc:
        raise AgentToolError(
            str(exc),
            code="AGENT_TTS_NOT_CONFIGURED",
            retryable=False,
        ) from exc
    except TTSServiceError as exc:
        raise AgentToolError(
            f"TTS 失败：{exc}",
            code="AGENT_TTS_FAILED",
            hint="检查 TTS 配置或稍后重试",
        ) from exc

    draft = ctx.require_draft()
    ctx.editing_service.rebase_draft_assets(
        ctx.db, ctx.project, draft.draft_id
    )
    asset = next(
        (
            item
            for item in draft.document.assets.items
            if item.source.media_id == result.media_id
        ),
        None,
    )
    if asset is None:
        raise AgentToolError(
            "配音已经生成，但素材还没有同步到工程",
            code="AGENT_ASSET_SYNC_FAILED",
            hint="稍后重试 tts，或让用户手动同步素材",
        )
    start = max(
        0,
        int(args.get("timeline_start_ms") or ctx.playhead_ms or 0),
    )
    duration_ms = int(result.duration_ms)
    asset_duration = asset.analysis.duration_ms or (
        asset.source.probe.duration_ms
        if asset.source.probe is not None
        else None
    )
    if asset_duration:
        duration_ms = min(duration_ms, int(asset_duration))
    payload: dict[str, Any] = {
        "kind": "clip",
        "asset_id": asset.id,
        "timeline_start_ms": start,
        "source_in_ms": 0,
        "source_out_ms": duration_ms,
        "link_audio": False,
    }
    if args.get("track_id"):
        payload["track_id"] = args["track_id"]
    executed = _execute(
        ctx,
        [TransactionOperation(op="add_item", payload=payload)],
        tool="tts",
    )
    data = dict(executed.get("data") or {})
    data.update(
        {
            "media_id": result.media_id,
            "asset_id": asset.id,
            "duration_ms": duration_ms,
            "timeline_start_ms": start,
        }
    )
    executed["data"] = data
    executed["summary"] = (
        f"生成配音 {duration_ms / 1000:.1f}s 并放到 "
        f"{start / 1000:.1f}s"
    )
    return executed


def _import_asset(
    ctx: AgentContext, args: dict[str, Any]
) -> dict[str, Any]:
    importer = getattr(ctx, "asset_importer", None)
    if importer is None:
        raise AgentToolError(
            "当前 agent 没有接入在线素材库",
            code="AGENT_ASSET_LIBRARY_UNAVAILABLE",
            hint="改用工程里已有的素材",
            retryable=False,
        )
    library_asset_id = str(args.get("library_asset_id") or "").strip()
    if not library_asset_id:
        raise AgentToolError(
            "import_asset 需要 library_asset_id",
            code="AGENT_INVALID_ARGUMENT",
        )
    _ensure_draft_baseline(ctx)
    timeout_seconds = float(
        getattr(
            getattr(importer, "settings", None),
            "agent_asset_import_timeout_seconds",
            60.0,
        )
        or 60.0
    )
    deadline_token = IMPORT_DEADLINE_MONOTONIC.set(
        time.monotonic() + timeout_seconds
    )
    try:
        imported = importer.import_asset(
            ctx.db,
            ctx.project,
            library_asset_id,
            replace=bool(args.get("replace")),
        )
    except AssetLibraryTimeoutError as exc:
        raise AgentToolError(
            f"在线素材导入超过 {timeout_seconds:.0f}s，已中止，草稿未受影响",
            code="AGENT_ASSET_IMPORT_TIMEOUT",
            hint=(
                "在线素材库响应太慢。跳过这个素材，用已有素材或普通文字继续；"
                "不要立刻重复导入同一个 library_asset_id。"
            ),
            retryable=True,
        ) from exc
    except Exception as exc:
        raise AgentToolError(
            f"素材导入失败：{exc}",
            code="AGENT_ASSET_IMPORT_FAILED",
            hint="换一个素材，或先用 search_library 确认 id",
        ) from exc
    finally:
        IMPORT_DEADLINE_MONOTONIC.reset(deadline_token)
    draft = ctx.require_draft()
    ctx.editing_service.rebase_draft_assets(
        ctx.db, ctx.project, draft.draft_id
    )
    asset = imported.get("asset") or {}
    warnings = list(imported.get("warnings") or [])
    if imported.get("kind") == "asset" and asset.get("type") == "audio":
        next_hint = (
            "用 asset_id add_item；不要指定 A1 原声轨，"
            "省略 track_id 会自动找空轨/建新轨，或先 add_track 建 A2。"
        )
    elif imported.get("kind") == "asset" and asset.get("type") == "art_text":
        next_hint = (
            "艺术字模板：用 add_item kind=overlay，"
            "art_text={template_asset_id: <asset_id>, slots: {...}}；"
            "改字用 update_item 的 art_text（保留 template_asset_id）。"
        )
    elif imported.get("kind") == "asset":
        next_hint = "用 asset_id 添加到对应的叠加/视频轨"
    else:
        next_hint = "该资源已登记到工程，可直接在后续操作里引用"
    return ok(
        "import_asset",
        f"导入 {imported.get('kind')}："
        f"{asset.get('name') or imported.get('library_asset_id')}",
        {
            "draft_id": draft.draft_id,
            "kind": imported.get("kind"),
            "already_imported": imported.get("already_imported"),
            "asset": asset,
            "font": imported.get("font"),
            "effect": imported.get("effect"),
        },
        warnings=warnings,
        next_hint=next_hint,
    )


def _resolve_shot_list_artifact(
    ctx: AgentContext, args: dict[str, Any]
) -> tuple[Any, dict[str, Any]]:
    direct = args.get("shot_list")
    if isinstance(direct, dict):
        return None, direct
    artifact_id = (
        args.get("artifact_id")
        or ctx.summary.get("shot_list_artifact_id")
        or ctx.summary.get("artifact_id")
    )
    if not artifact_id:
        try:
            import json

            state = json.loads(ctx.session.session_state_json or "{}")
        except (TypeError, ValueError):
            state = {}
        if isinstance(state, dict) and state.get("current_artifact_kind") == "shot_list":
            artifact_id = state.get("current_artifact_id")
    if not artifact_id:
        raise AgentToolError(
            "没有可应用的 shotsList",
            code="AGENT_SHOT_LIST_NOT_FOUND",
            hint="先由导演产出 shotsList，或传 artifact_id",
            retryable=False,
        )
    artifact = ctx.store.get_artifact(
        ctx.db, ctx.project.id, str(artifact_id)
    )
    if artifact.kind != "shot_list":
        raise AgentToolError(
            f"产物 {artifact_id} 不是 shotsList",
            code="AGENT_ARTIFACT_KIND_MISMATCH",
            retryable=False,
        )
    try:
        import json

        payload = json.loads(artifact.payload_json or "{}")
    except (TypeError, ValueError):
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    return artifact, payload


def _apply_shots_list(
    ctx: AgentContext, args: dict[str, Any]
) -> dict[str, Any]:
    draft = ctx.require_draft()
    artifact, payload = _resolve_shot_list_artifact(ctx, args)
    if not payload.get("items"):
        raise AgentToolError(
            "shotsList 没有 items",
            code="AGENT_SHOT_LIST_INVALID",
            retryable=False,
        )
    if ctx.summary.get("shot_list_applied"):
        raise AgentToolError(
            "本次任务已经应用过 shotsList，不要重复应用",
            code="AGENT_SHOT_LIST_ALREADY_APPLIED",
            retryable=False,
        )
    sequence = ctx.current_sequence()
    if sequence is None:
        raise AgentToolError("工程缺少序列", code="AGENT_NO_SEQUENCE")

    try:
        plan = compile_shot_list(
            payload,
            document=draft.document,
            sequence=sequence,
            expected_revision=sequence.revision,
            idempotency_key=f"shotlist:{payload.get('shot_list_id')}",
        )
    except ShotListError as exc:
        raise AgentToolError(
            "shotsList 无法编译：" + "；".join(exc.issues[:6]),
            code="AGENT_SHOT_LIST_INVALID",
            issues=exc.issues,
            retryable=False,
        ) from exc

    dry_run = bool(args.get("dry_run"))
    if dry_run:
        _, issues, warnings = apply_in_memory(
            ctx.editing_service, draft.document, plan
        )
        return ok(
            "apply_shots_list",
            (
                "shotsList dry-run 通过"
                if not issues
                else f"shotsList dry-run 发现 {len(issues)} 个问题"
            ),
            {
                "shot_list_id": payload.get("shot_list_id"),
                "dry_run": True,
                "valid": not issues,
                "issues": issues,
                "warnings": warnings,
            },
            warnings=warnings,
        )

    if artifact is not None:
        try:
            ctx.store.update_artifact(ctx.db, artifact, status="applying")
        except Exception:
            pass
    try:
        result = ctx.editing_service.apply_draft_plan(
            ctx.project.id, draft.draft_id, plan
        )
    except Exception as exc:
        if artifact is not None:
            try:
                ctx.store.update_artifact(
                    ctx.db, artifact, status="blocked"
                )
            except Exception:
                pass
        raise
    _announce_draft(ctx, result)

    payload = {
        **payload,
        "aligned_items": contract_from_plan(plan),
    }
    comparison = compare_applied(
        payload,
        draft.document,
        ctx.current_sequence(),
        created_item_ids=[
            item.id for item in result.created_items
        ],
    )
    ctx.summary["shot_list_applied"] = True
    ctx.summary["shot_list"] = payload
    ctx.summary["shot_list_result"] = comparison
    if artifact is not None:
        try:
            report = dict(comparison)
            ctx.store.update_artifact(
                ctx.db,
                artifact,
                status="issued",
                report=report,
            )
        except Exception:
            pass
    if comparison["issues"]:
        raise AgentToolError(
            "shotsList 应用后时间线不一致：" + "；".join(comparison["issues"][:6]),
            code="AGENT_SHOT_LIST_APPLY_MISMATCH",
            issues=comparison["issues"],
            hint=(
                "剪辑不得修改清单的素材、顺序或源出入点。"
                "请重读时间线并报告问题，由编排层交给导演处理。"
            ),
            retryable=False,
            details=comparison,
        )
    return ok(
        "apply_shots_list",
        f"shotsList 已应用：{comparison['item_count']} 段，"
        f"总时长 {comparison['total_duration_ms'] / 1000:.1f}s",
        {
            "artifact_id": artifact.id if artifact is not None else None,
            "shot_list_id": payload.get("shot_list_id"),
            "applied_item_ids": comparison["video_item_ids"],
            "audio_item_ids": comparison["audio_item_ids"],
            "total_duration_ms": comparison["total_duration_ms"],
            "comparison": comparison,
            "draft_revision": result.draft_revision,
            "no_change": False,
        },
        warnings=comparison["warnings"],
        next_hint="清单已严格落地，调用 report_stage 结束 S1；不要增删或改出入点",
    )


def _replace_clip_source(
    ctx: AgentContext, args: dict[str, Any]
) -> dict[str, Any]:
    item_id = str(args.get("item_id") or "").strip()
    if not item_id:
        raise AgentToolError(
            "replace_clip_source 需要 item_id",
            code="AGENT_INVALID_ARGUMENT",
        )
    found = None
    for sequence in ctx.current_document().sequences:
        for track in sequence.tracks:
            for item in track.items:
                if item.id == item_id:
                    found = (track, item)
                    break
            if found:
                break
        if found:
            break
    if found is None:
        raise AgentToolError(
            f"片段不存在：{item_id}",
            code="AGENT_ITEM_NOT_FOUND",
            retryable=True,
        )
    track, item = found
    if item.kind != "clip":
        raise AgentToolError(
            "replace_clip_source 只适用于 clip 片段",
            code="AGENT_OPERATION_UNSUPPORTED",
            retryable=False,
        )
    asset_id = str(args.get("asset_id") or item.source.asset_id)
    source_in = int(
        args.get("source_in_ms")
        if args.get("source_in_ms") is not None
        else item.source.in_ms
    )
    source_out = int(
        args.get("source_out_ms")
        if args.get("source_out_ms") is not None
        else item.source.out_ms
    )
    timeline_start = int(
        args.get("timeline_start_ms")
        if args.get("timeline_start_ms") is not None
        else item.timeline_start_ms
    )
    speed = float(args.get("speed") or item.speed)
    preserve_effects = args.get("preserve_effects", True) is not False
    preserve_transform = args.get("preserve_transform", True) is not False
    preserve_linked = args.get("link_audio")
    if preserve_linked is None:
        preserve_linked = item.linked_group_id is not None

    effects = (
        [
            {
                "type": effect.type,
                "enabled": effect.enabled,
                "params": effect.model_dump(mode="json").get("params", {}),
            }
            for effect in item.effects
        ]
        if preserve_effects
        else []
    )
    payload: dict[str, Any] = {
        "kind": "clip",
        "asset_id": asset_id,
        "track_id": track.id,
        "timeline_start_ms": timeline_start,
        "source_in_ms": source_in,
        "source_out_ms": source_out,
        "speed": speed,
        "name": item.name,
        "beat_id": getattr(item, "beat_id", None),
        "shot_id": getattr(item, "shot_id", None),
        "rationale": f"replace_clip_source:{item_id}",
        "link_audio": bool(preserve_linked) and track.type == "video",
        "effects": effects,
    }
    if preserve_transform:
        payload["transform"] = item.transform.model_dump(mode="json")
    if track.type == "audio":
        payload["fade_in_ms"] = getattr(item, "fade_in_ms", 0)
        payload["fade_out_ms"] = getattr(item, "fade_out_ms", 0)
        envelope = getattr(item, "audio_envelope", None)
        if envelope:
            payload["audio_envelope"] = [
                point.model_dump(mode="json") for point in envelope
            ]
    operations = _parse_operations(
        [
            {
                "op": "delete_item",
                "item_id": item_id,
                "payload": {"mode": "lift"},
            },
            {"op": "add_item", "local_id": "replacement", "payload": payload},
        ]
    )
    result = _execute(ctx, operations, tool="run_operation")
    result["summary"] = (
        f"已用 {asset_id} 的 {source_in}–{source_out}ms 替换片段 "
        f"{item_id}，保留时间线位置、效果和联动"
    )
    result.setdefault("data", {})["replaced_item_id"] = item_id
    result["data"]["preserved_effects"] = len(effects)
    result["data"]["preserved_linked_audio"] = bool(payload["link_audio"])
    return result


def _normalize_operation_params(
    name: str, params: dict[str, Any]
) -> dict[str, Any]:
    """Accept the common malformed shapes models produce.

    Models often put ``item_id`` inside ``payload`` or use ``item_a_id`` /
    ``item_b_id`` for transitions. Lift/alias those instead of failing a whole
    transaction and making the model retry.
    """

    normalized = dict(params)
    for alias in ("args", "arguments", "input"):
        candidate = normalized.get(alias)
        if isinstance(candidate, dict):
            merged = dict(candidate)
            for key, value in normalized.items():
                if key not in {"args", "arguments", "input"}:
                    merged.setdefault(key, value)
            normalized = merged
            break
    if name not in operation_registry.transaction_ops():
        # Composite operations (update_text_style / add_text / tts / ...) take
        # their fields directly, not under a transaction ``payload``.
        nested_payload = normalized.get("payload")
        if isinstance(nested_payload, dict):
            for key, value in nested_payload.items():
                normalized.setdefault(key, value)
            normalized.pop("payload", None)
    if name == "add_item" and "kind" not in normalized:
        candidate_kind = normalized.get("item_type") or normalized.get("type")
        if candidate_kind in {"clip", "text", "overlay"}:
            normalized["kind"] = candidate_kind
    if name == "add_item":
        nested_payload = normalized.get("payload")
        if isinstance(nested_payload, dict):
            _normalize_add_item_payload(nested_payload)
            if normalized.get("kind") is None and nested_payload.get("kind"):
                normalized["kind"] = nested_payload["kind"]
        else:
            _normalize_add_item_payload(normalized)
    if name == "update_item":
        if "start_ms" in normalized and "timeline_start_ms" not in normalized:
            normalized["timeline_start_ms"] = normalized.pop("start_ms")
        normalized.pop("end_ms", None)
        for alias in ("text_content", "text", "new_text"):
            if alias in normalized and "content" not in normalized:
                normalized["content"] = normalized[alias]
    nested = normalized.get("payload")
    if isinstance(nested, dict):
        if name == "update_item":
            if "start_ms" in nested and "timeline_start_ms" not in nested:
                nested["timeline_start_ms"] = nested.pop("start_ms")
            nested.pop("end_ms", None)
            for alias in ("text_content", "text", "new_text"):
                if alias in nested and "content" not in nested:
                    nested["content"] = nested[alias]
        for key in (
            "item_id",
            "effect_id",
            "transition_id",
            "group_id",
            "track_id",
        ):
            if not normalized.get(key) and nested.get(key):
                normalized[key] = nested[key]
    if name == "add_transition":
        nested = normalized.get("payload")
        if "from_item_id" not in normalized:
            if "item_a_id" in normalized:
                normalized["from_item_id"] = normalized["item_a_id"]
            elif isinstance(nested, dict) and "item_a_id" in nested:
                normalized["from_item_id"] = nested["item_a_id"]
        if "to_item_id" not in normalized:
            if "item_b_id" in normalized:
                normalized["to_item_id"] = normalized["item_b_id"]
            elif isinstance(nested, dict) and "item_b_id" in nested:
                normalized["to_item_id"] = nested["item_b_id"]
        if isinstance(nested, dict):
            if "from_item_id" not in nested and "item_a_id" in nested:
                nested["from_item_id"] = nested["item_a_id"]
            if "to_item_id" not in nested and "item_b_id" in nested:
                nested["to_item_id"] = nested["item_b_id"]
    return normalized


def _run_operation(
    ctx: AgentContext, args: dict[str, Any]
) -> dict[str, Any]:
    name = str(args.get("name") or "").strip()
    spec = operation_registry.get(name)
    if spec is None:
        raise AgentToolError(
            f"未知操作：{name}",
            code="AGENT_OPERATION_NOT_FOUND",
            hint="先用 list_operations / describe_operation",
        )
    params = args.get("params")
    if not isinstance(params, dict):
        params = {}
    # Models often reuse the execute_operations shape here
    # ({"name": ..., "payload": {...}}) or pass the operation fields flat
    # ({"name": ..., "style_id": ...}). Accept both instead of silently
    # parsing empty params and failing with a misleading "missing field".
    nested_payload = args.get("payload")
    if isinstance(nested_payload, dict):
        merged = dict(nested_payload)
        for key, value in params.items():
            merged.setdefault(key, value)
        params = merged
    for key, value in args.items():
        if key in {"name", "params", "payload"}:
            continue
        params.setdefault(key, value)
    params = _normalize_operation_params(name, params)
    if name == "add_text":
        return _add_text(ctx, params)
    if name == "audio_edit":
        return _audio_edit(ctx, params)
    if name == "duck_audio":
        return _duck_audio(ctx, params)
    if name == "import_transcript":
        return _import_transcript(ctx, params)
    if name == "generate_subtitles":
        return _generate_subtitles(ctx, params)
    if name == "update_text_style":
        return _update_text_style(ctx, params)
    if name == "tts":
        return _tts(ctx, params)
    if name == "import_asset":
        return _import_asset(ctx, params)
    if name == "replace_clip_source":
        return _replace_clip_source(ctx, params)
    if name == "animate":
        raise AgentToolError(
            "animate 不能直接执行；请按目标类型改写实现",
            code="AGENT_OPERATION_COMPOSITE",
            hint=(
                "文字/字幕用 update_item 的 text_style.animation="
                '{"preset":"fade","in_ms":300}；艺术字/叠加用 '
                "update_item 的 transform.keyframes（如 opacity 0→1）。"
            ),
            retryable=True,
        )
    if name not in operation_registry.transaction_ops():
        raise AgentToolError(
            f"操作 {name} 暂未接入执行器",
            code="AGENT_OPERATION_UNSUPPORTED",
            retryable=False,
        )
    id_keys = {
        "local_id",
        "item_id",
        "effect_id",
        "transition_id",
        "track_id",
        "group_id",
    }
    # These operations carry track_id inside their payload rather than as the
    # transaction operation's top-level target.
    payload_track_ops = {"add_item", "move_item_to_track", "add_transition"}
    if name in payload_track_ops:
        payload_id_keys = {"track_id"}
    else:
        payload_id_keys = set()
    id_keys_for_payload = id_keys - payload_id_keys
    nested = params.get("payload")
    if isinstance(nested, dict):
        # Accept both the transaction shape (``payload`` nested) and the
        # flat run_operation shape, so a direct ``update_item`` call works.
        payload = dict(nested)
        for key, value in params.items():
            if key not in id_keys_for_payload and key != "payload":
                payload.setdefault(key, value)
    else:
        payload = {
            key: value
            for key, value in params.items()
            if key not in id_keys_for_payload
        }
    operation = TransactionOperation(
        op=name,
        local_id=params.get("local_id"),
        item_id=params.get("item_id"),
        effect_id=params.get("effect_id"),
        transition_id=params.get("transition_id"),
        track_id=params.get("track_id"),
        group_id=params.get("group_id"),
        payload=payload,
    )
    return _execute(ctx, [operation], tool="run_operation")


def _add_track_tool(
    ctx: AgentContext, args: dict[str, Any]
) -> dict[str, Any]:
    return _run_operation(ctx, {"name": "add_track", "params": args})


def _report_stage(
    ctx: AgentContext, args: dict[str, Any]
) -> dict[str, Any]:
    report = args.get("report") if isinstance(args.get("report"), dict) else args
    summary = str(report.get("summary") or report.get("human_summary") or "")
    return ok(
        "report_stage",
        summary or "阶段完成报告",
        {
            "report": report,
            "stage": str(report.get("stage") or ctx.stage),
            "terminal": True,
        },
        next_hint="由编排层校验并提交 checkpoint",
    )


def build_editor_toolbox(stage: str = "first_cut") -> Toolbox:
    from app.agent.read_tools import register_read_tools

    box = Toolbox()
    register_read_tools(box)
    box.register(
        ToolSpec(
            "execute_operations",
            "原子执行一批时间线操作，返回草稿 revision 和 diff",
            {
                "type": "object",
                "properties": {
                    "operations": {
                        "type": "array",
                        "items": {"type": "object"},
                    }
                },
                "required": ["operations"],
            },
            _execute_operations,
            category="write",
            stage=["first_cut", "fine_cut", "visual", "audio", "subtitles"],
        )
    )
    if stage == "first_cut":
        box.register(
            ToolSpec(
                "apply_shots_list",
                "严格按导演的 shotsList 铺片；只做帧对齐，不得改素材、顺序或"
                "源出入点。应用后程序会逐段比对。",
                {
                    "type": "object",
                    "properties": {
                        "artifact_id": {"type": "string"},
                        "shot_list": {"type": "object"},
                        "dry_run": {"type": "boolean"},
                    },
                },
                _apply_shots_list,
                category="write",
                stage=["first_cut"],
            )
        )
    box.register(
        ToolSpec(
            "add_text",
            "加字幕/标题/文字；items 批量添加，省略 track_id 会自动选/建字幕轨",
            {
                "type": "object",
                "properties": {
                    "item_id": {"type": "string"},
                    "content": {"type": "string"},
                    "text": {"type": "string"},
                    "timeline_start_ms": {"type": "integer"},
                    "start_ms": {"type": "integer"},
                    "end_ms": {"type": "integer"},
                    "duration_ms": {"type": "integer"},
                    "track_id": {"type": "string"},
                    "role": {"type": "string"},
                    "style_id": {"type": "string"},
                    "text_style": {"type": "object"},
                    "position": {
                        "type": "object",
                        "description": (
                            "文字绝对位置（画面百分比，0–100）："
                            '{"x_pct":50,"y_pct":82} 约为下三分之一居中'
                        ),
                        "properties": {
                            "x_pct": {"type": "number"},
                            "y_pct": {"type": "number"},
                        },
                        "additionalProperties": False,
                    },
                    "transform": {"type": "object"},
                    "beat_id": {"type": "string"},
                    "items": {"type": "array", "items": {"type": "object"}},
                },
            },
            _add_text,
            category="write",
            stage=["first_cut", "subtitles"],
        )
    )
    box.register(
        ToolSpec(
            "run_operation",
            "按操作目录执行一个低频操作；参数放 params（也可用 payload）",
            {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "params": {"type": "object"},
                    "payload": {"type": "object"},
                },
                "required": ["name"],
            },
            _run_operation,
            category="write",
        )
    )
    box.register(
        ToolSpec(
            "add_track",
            "新建视频/音频/字幕/叠加轨；并行字幕、BGM 独立轨时使用",
            {
                "type": "object",
                "properties": {
                    "type": {
                        "type": "string",
                        "enum": ["video", "audio", "subtitle", "overlay"],
                    },
                    "name": {"type": "string"},
                    "index": {"type": "integer"},
                },
                "required": ["type"],
            },
            _add_track_tool,
            category="write",
            stage=["first_cut", "fine_cut", "visual", "audio", "subtitles"],
        )
    )
    box.register(
        ToolSpec(
            "report_stage",
            "输出结构化阶段报告，结束当前阶段；提交由系统做",
            {
                "type": "object",
                "properties": {
                    "stage": {"type": "string"},
                    "summary": {"type": "string"},
                    "beats": {"type": "array"},
                    "issues": {"type": "array"},
                    "warnings": {"type": "array"},
                },
            },
            _report_stage,
            category="control",
        )
    )
    if stage in {"visual", "audio"}:
        box.register(
            ToolSpec(
                "import_asset",
                "从在线素材库导入 BGM/音效/滤镜/叠加素材",
                {
                    "type": "object",
                    "properties": {
                        "library_asset_id": {"type": "string"},
                        "replace": {"type": "boolean"},
                    },
                    "required": ["library_asset_id"],
                },
                _import_asset,
                category="write",
                stage=["visual", "audio"],
            )
        )
    if stage == "audio":
        box.register(
            ToolSpec(
                "audio_edit",
                "改音频片段的淡入淡出和音量包络",
                {
                    "type": "object",
                    "properties": {
                        "item_id": {"type": "string"},
                        "fade_in_ms": {"type": "integer"},
                        "fade_out_ms": {"type": "integer"},
                        "gain_db": {"type": "number"},
                        "audio_envelope": {"type": "array"},
                    },
                    "required": ["item_id"],
                },
                _audio_edit,
                category="write",
                stage=["audio"],
            )
        )
        box.register(
            ToolSpec(
                "duck_audio",
                "按人声区间给 BGM/音效自动闪避",
                {
                    "type": "object",
                    "properties": {
                        "item_id": {"type": "string"},
                        "duck_db": {"type": "number"},
                        "margin_ms": {"type": "integer"},
                        "fade_ms": {"type": "integer"},
                    },
                    "required": ["item_id"],
                },
                _duck_audio,
                category="write",
                stage=["audio"],
            )
        )
        box.register(
            ToolSpec(
                "tts",
                "把文字合成为配音素材并放到音频轨",
                {
                    "type": "object",
                    "properties": {
                        "text": {"type": "string"},
                        "voice": {"type": "string"},
                        "style": {"type": "string"},
                        "timeline_start_ms": {"type": "integer"},
                        "track_id": {"type": "string"},
                    },
                    "required": ["text"],
                },
                _tts,
                category="write",
                stage=["audio"],
            )
        )
    if stage in {"subtitles", "visual"}:
        box.register(
            ToolSpec(
                "update_text_style",
                "改共享文本样式（字体、字号、颜色、描边、安全区）；改文字位置用 update_item 的 position",
                {
                    "type": "object",
                    "properties": {
                        "style_id": {"type": "string"},
                        "name": {"type": "string"},
                        "font": {"type": "object"},
                        "fill": {"type": "object"},
                        "stroke": {"type": "object"},
                        "shadow": {"type": "object"},
                        "background": {"type": "object"},
                        "alignment": {"type": "string"},
                        "line_height": {"type": "number"},
                        "max_chars_per_line": {"type": "integer"},
                        "safe_area": {"type": "object"},
                        "animation": {"type": "object"},
                    },
                    "required": ["style_id"],
                },
                _update_text_style,
                category="write",
                stage=["subtitles", "visual"],
            )
        )
    if stage == "subtitles":
        box.register(
            ToolSpec(
                "import_transcript",
                "把素材分析的语音句段导入为工程转录",
                {
                    "type": "object",
                    "properties": {
                        "asset_id": {"type": "string"},
                        "force": {"type": "boolean"},
                    },
                    "required": ["asset_id"],
                },
                _import_transcript,
                category="write",
                stage=["subtitles"],
            )
        )
        box.register(
            ToolSpec(
                "generate_subtitles",
                "按转录生成字幕片段",
                {
                    "type": "object",
                    "properties": {
                        "transcript_id": {"type": "string"},
                        "track_id": {"type": "string"},
                        "max_chars": {"type": "integer"},
                        "max_cps": {"type": "number"},
                        "min_duration_ms": {"type": "integer"},
                        "max_duration_ms": {"type": "integer"},
                        "gap_ms": {"type": "integer"},
                        "replace": {"type": "boolean"},
                    },
                    "required": ["transcript_id"],
                },
                _generate_subtitles,
                category="write",
                stage=["subtitles"],
            )
        )
    return box