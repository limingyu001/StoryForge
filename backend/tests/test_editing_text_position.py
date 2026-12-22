from __future__ import annotations

import pytest

from app.editing.schema import (
    ItemTransform,
    TextItem,
    TextItemText,
    TextStyle,
    TextStyleFont,
    TextVisualStyle,
    TransformKeyframe,
)
from app.editing.text_layout import migrate_text_positions
from app.rendering.engine import render_frame
from editing_helpers import NOW, SUBTITLE_TRACK_ID, make_document


def _text_document(*, inline_style: TextVisualStyle | None = None):
    document = make_document()
    document.schema_version = "1.7"
    document.sequences[0].format.width = 1080
    document.sequences[0].format.height = 1920
    style = TextStyle(
        id="sty_000000000001",
        name="默认字幕",
        font=TextStyleFont(size_px=40),
    )
    style.position.x_pct = 30
    style.position.y_pct = 70
    style.position.anchor = "left"
    document.text_styles = [style]
    document.settings.default_text_style_id = style.id
    item = TextItem(
        id="itm_000000000001",
        kind="text",
        timeline_start_ms=0,
        duration_ms=2000,
        text=TextItemText(
            content="位置测试",
            role="subtitle",
            style_id=None if inline_style is not None else style.id,
            style=inline_style,
        ),
        transform=ItemTransform(
            x=10,
            y=20,
            keyframes={
                "x": [
                    TransformKeyframe(at_ms=0, value=0),
                    TransformKeyframe(at_ms=500, value=100),
                ],
                "y": [
                    TransformKeyframe(at_ms=0, value=0),
                    TransformKeyframe(at_ms=500, value=100),
                ],
            },
        ),
        created_at=NOW,
        updated_at=NOW,
    )
    track = next(
        track
        for track in document.sequences[0].tracks
        if track.id == SUBTITLE_TRACK_ID
    )
    track.items.append(item)
    return document, style, item


def test_migration_bakes_style_anchor_into_transform_and_keyframes() -> None:
    document, style, item = _text_document()
    revision = document.meta.revision

    migrated, changed = migrate_text_positions(document, stamp=True)

    assert changed is True
    assert migrated.meta.revision == revision + 1
    assert migrated.meta.last_write.result["operation"] == "migrate_text_position"
    assert migrated.extensions["text_layout"]["position"] == "item"
    migrated_style = migrated.text_styles[0]
    assert migrated_style.position.x_pct == 50
    assert migrated_style.position.y_pct == 50
    assert migrated_style.position.anchor == "left"

    migrated_item = migrated.sequences[0].tracks[2].items[0]
    assert migrated_item.transform.x == pytest.approx(10 - 216)
    assert migrated_item.transform.y == pytest.approx(20 + 384)
    assert [
        frame.value for frame in migrated_item.transform.keyframes["x"]
    ] == pytest.approx([-216, -116])
    assert [
        frame.value for frame in migrated_item.transform.keyframes["y"]
    ] == pytest.approx([384, 484])


def test_migration_is_idempotent_and_does_not_stamp_twice() -> None:
    document, _, _ = _text_document()
    migrated, _ = migrate_text_positions(document)
    revision = migrated.meta.revision
    txn = migrated.meta.last_write.transaction_id
    transform = migrated.sequences[0].tracks[2].items[0].transform.model_copy(
        deep=True
    )

    again, changed = migrate_text_positions(migrated)

    assert changed is False
    assert again.meta.revision == revision
    assert again.meta.last_write.transaction_id == txn
    assert (
        again.sequences[0].tracks[2].items[0].transform.model_dump()
        == transform.model_dump()
    )


def test_stamp_false_leaves_revision_for_restore_paths() -> None:
    document, _, _ = _text_document()
    revision = document.meta.revision

    migrated, changed = migrate_text_positions(document, stamp=False)

    assert changed is True
    assert migrated.meta.revision == revision
    assert migrated.extensions["text_layout"]["position"] == "item"


def test_inline_style_is_baked_and_keeps_anchor() -> None:
    inline = TextVisualStyle(font=TextStyleFont(size_px=40))
    inline.position.x_pct = 50
    inline.position.y_pct = 82
    inline.position.anchor = "right"
    document, shared_style, item = _text_document(inline_style=inline)
    # The inline style wins over the shared one.
    document.text_styles[0].position.x_pct = 10
    document.text_styles[0].position.y_pct = 10

    migrated, _ = migrate_text_positions(document)

    migrated_item = migrated.sequences[0].tracks[2].items[0]
    assert migrated_item.transform.x == pytest.approx(10)
    assert migrated_item.transform.y == pytest.approx(20 + 614.4)
    assert migrated_item.text.style.position.x_pct == 50
    assert migrated_item.text.style.position.y_pct == 50
    assert migrated_item.text.style.position.anchor == "right"
    # Shared styles are neutralized too, so later items cannot re-introduce
    # an anchor position.
    assert migrated.text_styles[0].position.x_pct == 50
    assert migrated.text_styles[0].position.y_pct == 50


def _bright_bbox(image) -> tuple[int, int, int, int]:
    import numpy as np

    array = np.asarray(image.convert("RGB"), dtype=np.int16)
    mask = array.max(axis=2) > 40
    ys, xs = np.where(mask)
    assert len(xs) > 0
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def _frame(document, storage, editing_config, *, width, height, time_ms=0):
    return render_frame(
        document,
        project_id=document.project_id,
        storage=storage,
        config=editing_config,
        time_ms=time_ms,
        width=width,
        height=height,
    )


def test_subtitle_position_survives_reduced_export_resolution(
    storage, editing_config
) -> None:
    document, style, item = _text_document()
    style.position.anchor = "center"
    item.transform = ItemTransform(y=614.4)
    original_box = _bright_bbox(
        _frame(document, storage, editing_config, width=1080, height=1920, time_ms=1000)
    )
    reduced_box = _bright_bbox(
        _frame(document, storage, editing_config, width=540, height=960, time_ms=1000)
    )
    assert all(
        abs(a / 2 - b) <= 4 for a, b in zip(original_box, reduced_box)
    )


def test_render_ignores_legacy_style_position(storage, editing_config) -> None:
    document, style, item = _text_document()
    document.sequences[0].format.width = 640
    document.sequences[0].format.height = 360
    item.transform = ItemTransform()
    style.position.anchor = "center"

    style.position.x_pct = 20
    style.position.y_pct = 82
    legacy = _frame(document, storage, editing_config, width=640, height=360)

    style.position.x_pct = 50
    style.position.y_pct = 50
    centered = _frame(document, storage, editing_config, width=640, height=360)
    assert legacy.tobytes() == centered.tobytes()

    centered_box = _bright_bbox(centered)
    item.transform.y = 0.32 * 360
    moved_box = _bright_bbox(
        _frame(document, storage, editing_config, width=640, height=360)
    )
    assert moved_box[1] - centered_box[1] == pytest.approx(0.32 * 360, abs=2)
