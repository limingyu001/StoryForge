"""Text positioning helpers.

Text is positioned by ``ItemTransform.x/y`` only.  The old
``TextVisualStyle.position.x_pct/y_pct`` anchor was baked into item transforms
by ``migrate_text_positions``; ``position.anchor`` remains because it selects
whether the block's left edge, center, or right edge sits on the item point.
"""

from __future__ import annotations

from typing import Any

from app.editing.ids import new_id
from app.editing.schema import (
    EditingDocument,
    ItemTransform,
    LastWrite,
    TextItem,
    TextStyle,
    TextVisualStyle,
)
from app.editing.time import utc_now_iso

TEXT_LAYOUT_EXTENSION = "text_layout"
TEXT_POSITION_ITEM = "item"
SUBTITLE_DEFAULT_Y_PCT = 82.0
_TEXT_OFFSET_LIMIT = 100_000.0


def is_text_position_migrated(document: EditingDocument) -> bool:
    marker = document.extensions.get(TEXT_LAYOUT_EXTENSION)
    return (
        isinstance(marker, dict)
        and marker.get("position") == TEXT_POSITION_ITEM
    )


def text_layout_marker() -> dict[str, Any]:
    return {"position": TEXT_POSITION_ITEM, "version": 1}


def normalize_style_position(
    style: TextStyle | TextVisualStyle,
) -> None:
    """Keep the legacy anchor fields neutral; preserve ``anchor``."""

    style.position.x_pct = 50.0
    style.position.y_pct = 50.0


def transform_for_position(
    x_pct: float, y_pct: float, width: int, height: int
) -> tuple[float, float]:
    return (
        x_pct / 100.0 * width - width / 2.0,
        y_pct / 100.0 * height - height / 2.0,
    )


def absolute_position_pct(
    transform: ItemTransform, width: int, height: int
) -> tuple[float, float]:
    return (
        50.0 + transform.x / width * 100.0,
        50.0 + transform.y / height * 100.0,
    )


def default_position_pct(role: str) -> tuple[float, float]:
    if role == "subtitle":
        return 50.0, SUBTITLE_DEFAULT_Y_PCT
    return 50.0, 50.0


def default_item_transform(
    role: str, width: int, height: int
) -> ItemTransform:
    x_pct, y_pct = default_position_pct(role)
    x, y = transform_for_position(x_pct, y_pct, width, height)
    return ItemTransform(x=x, y=y)


def effective_text_style(
    document: EditingDocument, item: TextItem
) -> TextStyle | TextVisualStyle | None:
    if item.text.style is not None:
        return item.text.style
    styles = {style.id: style for style in document.text_styles}
    if item.text.style_id:
        style = styles.get(item.text.style_id)
        if style is not None:
            return style
    default = styles.get(document.settings.default_text_style_id or "")
    if default is not None:
        return default
    return next(iter(styles.values()), None)


def _clamp_offset(value: float) -> float:
    return max(-_TEXT_OFFSET_LIMIT, min(_TEXT_OFFSET_LIMIT, value))


def _shift_transform(
    transform: ItemTransform, delta_x: float, delta_y: float
) -> None:
    transform.x = _clamp_offset(transform.x + delta_x)
    transform.y = _clamp_offset(transform.y + delta_y)
    for frame in transform.keyframes.get("x", []):
        frame.value = _clamp_offset(frame.value + delta_x)
    for frame in transform.keyframes.get("y", []):
        frame.value = _clamp_offset(frame.value + delta_y)


def migrate_text_positions(
    document: EditingDocument, *, stamp: bool = True
) -> tuple[EditingDocument, bool]:
    """Bake style anchors into per-item transforms once.

    Existing documents stored text at ``style.position`` + ``transform.x/y``.
    After this migration the style anchor is neutral and the transform alone
    keeps the same on-screen position.  The marker in ``extensions`` keeps the
    operation idempotent.

    ``stamp=False`` is used by snapshot/undo restore paths: they migrate the
    content but let the restore code manage revision and ``last_write``.
    """

    if is_text_position_migrated(document):
        return document, False

    migrated = document.model_copy(deep=True)
    for sequence in migrated.sequences:
        width = int(sequence.format.width)
        height = int(sequence.format.height)
        for track in sequence.tracks:
            for item in track.items:
                if item.kind != "text":
                    continue
                style = effective_text_style(migrated, item)
                if style is None:
                    delta_x = 0.0
                    delta_y = 0.0
                else:
                    delta_x = (
                        style.position.x_pct / 100.0 * width - width / 2.0
                    )
                    delta_y = (
                        style.position.y_pct / 100.0 * height - height / 2.0
                    )
                _shift_transform(item.transform, delta_x, delta_y)

    for style in migrated.text_styles:
        normalize_style_position(style)
    for sequence in migrated.sequences:
        for track in sequence.tracks:
            for item in track.items:
                if item.kind == "text" and item.text.style is not None:
                    normalize_style_position(item.text.style)

    marker = migrated.extensions.get(TEXT_LAYOUT_EXTENSION)
    marker = dict(marker) if isinstance(marker, dict) else {}
    marker.update(text_layout_marker())
    marker["migrated_at"] = utc_now_iso()
    migrated.extensions[TEXT_LAYOUT_EXTENSION] = marker

    if stamp:
        now = utc_now_iso()
        migrated.meta.revision += 1
        migrated.meta.updated_at = now
        migrated.meta.last_write = LastWrite(
            revision=migrated.meta.revision,
            transaction_id=new_id("txn"),
            idempotency_key=None,
            actor="system",
            result={
                "operation": "migrate_text_position",
                "from": "style_anchor",
                "to": "item_transform",
            },
        )
    return migrated, True