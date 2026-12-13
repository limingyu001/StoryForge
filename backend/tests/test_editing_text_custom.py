from __future__ import annotations

import pytest

from app.editing.schema import (
    ItemTransform,
    TextStyleShadow,
    TextVisualStyle,
    TransformKeyframe,
)
from app.models.project import Project
from app.schemas.editing import AddItemRequest, UpdateItemRequest

from test_editing_service import _call


def _bootstrap(service, session_factory, project_id: str) -> str:
    with session_factory() as db:
        project = db.get(Project, project_id)
        loaded = service.ensure_document(db, project)
        return loaded.document.sequences[0].id


def _custom_style() -> TextVisualStyle:
    return TextVisualStyle(
        font={"family": "Georgia", "size_px": 96, "weight": 700, "italic": True},
        fill={"color": "#FFCC00", "opacity": 0.95},
        stroke={"color": "#101010", "width_px": 6, "opacity": 1.0},
        shadow=TextStyleShadow(
            color="#000000",
            opacity=0.7,
            blur_px=12,
            offset_x_px=4,
            offset_y_px=6,
        ),
        background={"color": "#112233", "opacity": 0.4, "padding_px": 18},
        position={"x_pct": 50, "y_pct": 50, "anchor": "center"},
        alignment="center",
        line_height=1.4,
        max_chars_per_line=12,
    )


def test_custom_text_with_independent_style_and_transform(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    sequence_id = _bootstrap(editing_service, sqlite_factory, project_id)
    result = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.add_item(
            db,
            project,
            sequence_id,
            AddItemRequest(
                kind="text",
                content="自定义标题",
                role="title",
                duration_ms=3200,
                text_style=_custom_style(),
                transform=ItemTransform(
                    x=60,
                    y=-120,
                    scale=1.4,
                    rotation=-8,
                    opacity=0.85,
                    keyframes={
                        "opacity": [
                            TransformKeyframe(at_ms=0, value=0.0),
                            TransformKeyframe(at_ms=800, value=0.85),
                        ]
                    },
                ),
                expected_revision=1,
            ),
        ),
    )
    item = result.created_item
    assert item.text.role == "title"
    assert item.text.style is not None
    assert item.text.style.shadow.opacity == 0.7
    assert item.text.style.font.family == "Georgia"
    assert item.transform.rotation == -8
    assert len(item.transform.keyframes["opacity"]) == 2


def test_cleared_colors_fall_back_to_defaults() -> None:
    style = TextVisualStyle(
        font={"family": "Arial", "size_px": 54, "weight": 400, "italic": False},
        fill={"color": None},
        stroke={"color": "", "width_px": 0},
        shadow={"color": None},
        background={"color": None},
    )

    assert style.fill.color == "#FFFFFF"
    assert style.stroke.color == "#000000"
    assert style.shadow.color == "#000000"
    assert style.background.color == "#000000"


def test_text_style_and_style_id_can_be_cleared(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    sequence_id = _bootstrap(editing_service, sqlite_factory, project_id)
    added = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.add_item(
            db,
            project,
            sequence_id,
            AddItemRequest(
                kind="text",
                content="清除样式",
                role="title",
                duration_ms=3000,
                text_style=_custom_style(),
                expected_revision=1,
            ),
        ),
    )
    assert added.created_item is not None
    item_id = added.created_item.id

    cleared_style = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.update_item(
            db,
            project,
            sequence_id,
            item_id,
            UpdateItemRequest(
                text_style=None,
                expected_revision=added.sequence.revision,
            ),
        ),
    )
    assert cleared_style.updated_items[0].text.style is None

    cleared_id = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.update_item(
            db,
            project,
            sequence_id,
            item_id,
            UpdateItemRequest(
                style_id=None,
                expected_revision=cleared_style.sequence.revision,
            ),
        ),
    )
    assert cleared_id.updated_items[0].text.style_id is None


def test_two_texts_can_share_the_same_time_on_different_tracks(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    sequence_id = _bootstrap(editing_service, sqlite_factory, project_id)
    first = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.add_item(
            db,
            project,
            sequence_id,
            AddItemRequest(
                kind="text",
                content="左上标题",
                role="title",
                duration_ms=3000,
                timeline_start_ms=1000,
                text_style=_custom_style(),
                expected_revision=1,
            ),
        ),
    )
    second = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.add_item(
            db,
            project,
            sequence_id,
            AddItemRequest(
                kind="text",
                content="右下字幕",
                role="caption",
                duration_ms=3000,
                timeline_start_ms=1000,
                expected_revision=2,
            ),
        ),
    )
    assert first.created_item.timeline_start_ms == 1000
    assert second.created_item.timeline_start_ms == 1000
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        loaded = editing_service.ensure_document(db, project)
        tracks = loaded.document.sequences[0].tracks
    subtitle_tracks = [track for track in tracks if track.type == "subtitle"]
    assert len(subtitle_tracks) == 2
    assert subtitle_tracks[0].items[0].id == first.created_item.id
    assert subtitle_tracks[1].items[0].id == second.created_item.id

def test_role_update_does_not_move_existing_text(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    sequence_id = _bootstrap(editing_service, sqlite_factory, project_id)
    added = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.add_item(
            db,
            project,
            sequence_id,
            AddItemRequest(
                kind="text",
                content="不动的位置",
                role="title",
                duration_ms=3000,
                text_style=_custom_style(),
                transform=ItemTransform(x=120, y=-80, rotation=-8),
                expected_revision=1,
            ),
        ),
    )
    item = added.created_item
    assert item is not None
    before = item.transform.model_dump()

    updated = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.update_item(
            db,
            project,
            sequence_id,
            item.id,
            UpdateItemRequest(
                role="subtitle",
                expected_revision=added.sequence.revision,
            ),
        ),
    )
    changed = updated.updated_items[0]
    assert changed.text.role == "subtitle"
    assert changed.transform.model_dump() == before


def test_text_creation_defaults_follow_role_only_on_create(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        loaded = editing_service.ensure_document(db, project)
        sequence_id = loaded.document.sequences[0].id
        height = loaded.document.sequences[0].format.height
        revision = loaded.document.sequences[0].revision

    subtitle = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.add_item(
            db,
            project,
            sequence_id,
            AddItemRequest(
                kind="text",
                content="默认字幕",
                role="subtitle",
                duration_ms=3000,
                expected_revision=revision,
            ),
        ),
    )
    assert subtitle.created_item.transform.y == pytest.approx(0.32 * height)

    title = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.add_item(
            db,
            project,
            sequence_id,
            AddItemRequest(
                kind="text",
                content="默认标题",
                role="title",
                duration_ms=3000,
                timeline_start_ms=3000,
                expected_revision=subtitle.sequence.revision,
            ),
        ),
    )
    assert title.created_item.transform.y == pytest.approx(0)
