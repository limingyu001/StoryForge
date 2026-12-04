from __future__ import annotations

import pytest

from app.editing.animation import (
    evaluate_number,
    evaluate_transform,
    normalize_transform,
    slice_transform,
)
from app.editing.schema import (
    ItemTransform,
    TransformKeyframe,
    item_timeline_duration_ms,
)
from app.models.project import Project
from app.schemas.editing import AddClipRequest, SplitClipRequest, UpdateClipRequest

from test_editing_service import _call


def _bootstrap(service, session_factory, project_id: str) -> tuple[str, str]:
    with session_factory() as db:
        project = db.get(Project, project_id)
        loaded = service.ensure_document(db, project)
        return loaded.document.assets.items[0].id, loaded.document.sequences[0].id


def test_evaluate_number_interpolates_and_holds_ends() -> None:
    frames = [
        TransformKeyframe(at_ms=1000, value=0.0, easing="linear"),
        TransformKeyframe(at_ms=2000, value=1.0, easing="linear"),
    ]
    assert evaluate_number(0.5, frames, 0) == 0.0
    assert evaluate_number(0.5, frames, 1500) == pytest.approx(0.5)
    assert evaluate_number(0.5, frames, 5000) == 1.0


def test_easing_curves() -> None:
    frames = [
        TransformKeyframe(at_ms=0, value=0.0, easing="ease_in"),
        TransformKeyframe(at_ms=1000, value=1.0, easing="linear"),
    ]
    assert evaluate_number(0.0, frames, 500) == pytest.approx(0.125)


def test_evaluate_transform_applies_keyframes_per_property() -> None:
    transform = ItemTransform(
        x=10,
        scale=2,
        keyframes={
            "opacity": [
                TransformKeyframe(at_ms=0, value=0.0),
                TransformKeyframe(at_ms=1000, value=1.0),
            ]
        },
    )
    values = evaluate_transform(transform, 500)
    assert values["x"] == 10
    assert values["scale"] == 2
    assert values["opacity"] == pytest.approx(0.5)


def test_normalize_drops_out_of_range_keyframes() -> None:
    transform = ItemTransform(
        keyframes={
            "x": [
                TransformKeyframe(at_ms=0, value=0),
                TransformKeyframe(at_ms=500, value=10),
                TransformKeyframe(at_ms=2000, value=20),
            ]
        }
    )
    normalized = normalize_transform(transform, 1000)
    assert [frame.at_ms for frame in normalized.keyframes["x"]] == [0, 500]


def test_slice_preserves_boundary_value() -> None:
    transform = ItemTransform(
        keyframes={
            "opacity": [
                TransformKeyframe(at_ms=0, value=0.0),
                TransformKeyframe(at_ms=1000, value=1.0),
                TransformKeyframe(at_ms=2000, value=0.0),
            ]
        }
    )
    right = slice_transform(transform, 1000, 1000)
    frames = right.keyframes["opacity"]
    assert frames[0].at_ms == 0
    assert frames[0].value == pytest.approx(1.0)
    assert frames[1].at_ms == 1000
    assert frames[1].value == pytest.approx(0.0)


def test_update_and_project_transform(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    asset_id, sequence_id = _bootstrap(
        editing_service, sqlite_factory, project_id
    )
    added = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.add_clip(
            db,
            project,
            sequence_id,
            AddClipRequest(
                asset_id=asset_id,
                link_audio=False,
                source_out_ms=6000,
                expected_revision=1,
            ),
        ),
    )
    item_id = added.created_item.id
    updated = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.update_item(
            db,
            project,
            sequence_id,
            item_id,
            UpdateClipRequest(
                transform=ItemTransform(
                    x=120,
                    y=-40,
                    scale=1.25,
                    rotation=15,
                    opacity=0.6,
                    keyframes={
                        "x": [
                            TransformKeyframe(at_ms=0, value=0),
                            TransformKeyframe(at_ms=2000, value=200),
                        ]
                    },
                ),
                expected_revision=2,
            ),
        ),
    )
    item = updated.updated_items[0]
    assert item.transform.x == 120
    assert item.transform.keyframes["x"][1].value == 200


def test_trim_normalizes_keyframes(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    asset_id, sequence_id = _bootstrap(
        editing_service, sqlite_factory, project_id
    )
    added = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.add_clip(
            db,
            project,
            sequence_id,
            AddClipRequest(
                asset_id=asset_id,
                link_audio=False,
                source_out_ms=6000,
                expected_revision=1,
            ),
        ),
    )
    item_id = added.created_item.id
    _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.update_item(
            db,
            project,
            sequence_id,
            item_id,
            UpdateClipRequest(
                source_out_ms=3000,
                transform=ItemTransform(
                    keyframes={
                        "opacity": [
                            TransformKeyframe(at_ms=0, value=0),
                            TransformKeyframe(at_ms=4000, value=1),
                        ]
                    }
                ),
                expected_revision=2,
            ),
        ),
    )
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        loaded = editing_service.ensure_document(db, project)
        item = next(
            entry
            for track in loaded.document.sequences[0].tracks
            for entry in track.items
            if entry.id == item_id
        )
    assert [frame.at_ms for frame in item.transform.keyframes["opacity"]] == [0]


def test_split_slices_transform(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    asset_id, sequence_id = _bootstrap(
        editing_service, sqlite_factory, project_id
    )
    added = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.add_clip(
            db,
            project,
            sequence_id,
            AddClipRequest(
                asset_id=asset_id,
                link_audio=False,
                source_out_ms=6000,
                expected_revision=1,
            ),
        ),
    )
    item_id = added.created_item.id
    _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.update_item(
            db,
            project,
            sequence_id,
            item_id,
            UpdateClipRequest(
                transform=ItemTransform(
                    keyframes={
                        "opacity": [
                            TransformKeyframe(at_ms=0, value=0),
                            TransformKeyframe(at_ms=3000, value=1),
                            TransformKeyframe(at_ms=6000, value=0),
                        ]
                    }
                ),
                expected_revision=2,
            ),
        ),
    )
    split = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.split_item(
            db,
            project,
            sequence_id,
            item_id,
            SplitClipRequest(at_ms=3000, linked=False, expected_revision=3),
        ),
    )
    left = split.updated_items[0]
    right = split.created_items[0]
    assert item_timeline_duration_ms(left) == 3000
    assert [frame.at_ms for frame in left.transform.keyframes["opacity"]] == [0, 3000]
    assert right.transform.keyframes["opacity"][0].at_ms == 0
    assert right.transform.keyframes["opacity"][0].value == pytest.approx(1.0)
    assert right.transform.keyframes["opacity"][1].at_ms == 3000
    assert right.transform.keyframes["opacity"][1].value == pytest.approx(0.0)