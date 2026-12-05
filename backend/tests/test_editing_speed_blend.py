from __future__ import annotations

import pytest
from PIL import Image

from app.editing.schema import (
    SpeedCurve,
    SpeedPoint,
    item_timeline_duration_ms,
)
from app.editing.speed import (
    curve_progress,
    source_position_ms,
    timeline_local_ms,
)
from app.models.project import Project
from app.rendering.blending import composite_layer
from app.schemas.editing import AddItemRequest, SplitClipRequest, UpdateItemRequest
from editing_helpers import make_item


def _call(service, session_factory, project_id, operation):
    with session_factory() as db:
        project = db.get(Project, project_id)
        return operation(db, project)


def test_curve_progress_is_normalized() -> None:
    curve = SpeedCurve(
        points=[
            SpeedPoint(at=0.0, speed=1.0, easing="linear"),
            SpeedPoint(at=0.5, speed=2.0, easing="linear"),
            SpeedPoint(at=1.0, speed=1.0, easing="linear"),
        ]
    )
    assert curve_progress(curve, 0.0) == pytest.approx(0.0)
    assert curve_progress(curve, 0.5) == pytest.approx(0.5)
    assert curve_progress(curve, 1.0) == pytest.approx(1.0)
    # The first quarter is slower than average: less than 25% source consumed.
    assert 0.15 < curve_progress(curve, 0.25) < 0.25


def test_curve_changes_total_timeline_duration() -> None:
    item = make_item(start_ms=0, in_ms=0, out_ms=4000)
    item.speed_curve = SpeedCurve(
        points=[
            SpeedPoint(at=0.0, speed=2.0, easing="linear"),
            SpeedPoint(at=1.0, speed=2.0, easing="linear"),
        ]
    )
    # A 4000 ms source at an average 2× curve lasts 2000 ms.
    assert item_timeline_duration_ms(item) == 2000

    item.speed_curve = SpeedCurve(
        points=[
            SpeedPoint(at=0.0, speed=0.5, easing="linear"),
            SpeedPoint(at=1.0, speed=0.5, easing="linear"),
        ]
    )
    assert item_timeline_duration_ms(item) == 8000

    # The constant speed multiplier stacks on top of the curve average.
    item.speed = 2.0
    assert item_timeline_duration_ms(item) == 4000


def test_timeline_source_mapping_round_trips() -> None:
    curve = SpeedCurve(
        points=[
            SpeedPoint(at=0.0, speed=0.5, easing="ease_in_out"),
            SpeedPoint(at=0.5, speed=1.0, easing="ease_in_out"),
            SpeedPoint(at=1.0, speed=2.0, easing="linear"),
        ]
    )
    item = make_item(start_ms=500, in_ms=1000, out_ms=5000)
    item.speed_curve = curve
    duration = item_timeline_duration_ms(item)
    for source_ms in (1000, 1500, 2500, 4000, 5000):
        local = timeline_local_ms(item, source_ms)
        mapped = source_position_ms(item, local, duration)
        assert mapped == pytest.approx(source_ms, abs=1.5)


def test_speed_curve_and_blend_mode_persist(
    sqlite_factory, project_media, editing_service
) -> None:
    project_id, _ = project_media
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        loaded = editing_service.ensure_document(db, project)
        document = loaded.document
        asset_id = document.assets.items[0].id
        sequence_id = document.sequences[0].id

    added = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.add_item(
            db,
            project,
            sequence_id,
            AddItemRequest(
                asset_id=asset_id,
                source_in_ms=0,
                source_out_ms=4000,
                link_audio=False,
                expected_revision=1,
            ),
        ),
    )
    assert added.created_item is not None
    item_id = added.created_item.id
    assert added.created_item.blend_mode == "normal"
    assert added.created_item.speed_curve is None

    curve = SpeedCurve(
        points=[
            SpeedPoint(at=0.0, speed=0.5, easing="ease_in"),
            SpeedPoint(at=1.0, speed=2.0, easing="linear"),
        ]
    )
    updated = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.update_item(
            db,
            project,
            sequence_id,
            item_id,
            UpdateItemRequest(
                speed_curve=curve,
                blend_mode="multiply",
                expected_revision=2,
            ),
        ),
    )
    assert updated.updated_items[0].blend_mode == "multiply"
    assert updated.updated_items[0].speed_curve is not None

    cleared = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.update_item(
            db,
            project,
            sequence_id,
            item_id,
            UpdateItemRequest(speed_curve=None, expected_revision=3),
        ),
    )
    assert cleared.updated_items[0].speed_curve is None


def test_split_slices_speed_curve(
    sqlite_factory, project_media, editing_service
) -> None:
    project_id, _ = project_media
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        loaded = editing_service.ensure_document(db, project)
        document = loaded.document
        asset_id = document.assets.items[0].id
        sequence_id = document.sequences[0].id

    curve = SpeedCurve(
        points=[
            SpeedPoint(at=0.0, speed=1.0, easing="linear"),
            SpeedPoint(at=0.5, speed=2.0, easing="linear"),
            SpeedPoint(at=1.0, speed=1.0, easing="linear"),
        ]
    )
    added = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.add_item(
            db,
            project,
            sequence_id,
            AddItemRequest(
                asset_id=asset_id,
                source_in_ms=0,
                source_out_ms=4000,
                link_audio=False,
                speed_curve=curve,
                expected_revision=1,
            ),
        ),
    )
    item_id = added.created_item.id
    split = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.split_item(
            db,
            project,
            sequence_id,
            item_id,
            SplitClipRequest(
                at_ms=1000,
                linked=False,
                expected_revision=2,
            ),
        ),
    )
    left = next(item for item in split.updated_items if item.id == item_id)
    right = split.created_items[0]
    assert left.speed_curve is not None
    assert right.speed_curve is not None
    assert left.speed_curve.points[0].at == pytest.approx(0.0)
    assert left.speed_curve.points[-1].at == pytest.approx(1.0)
    assert right.speed_curve.points[0].at == pytest.approx(0.0)
    assert right.speed_curve.points[-1].at == pytest.approx(1.0)
    assert right.source.in_ms > 0
    # The cut is continuous when evaluated from either side.
    assert source_position_ms(
        left, item_timeline_duration_ms(left), item_timeline_duration_ms(left)
    ) == pytest.approx(right.source.in_ms, abs=1.5)
    assert source_position_ms(right, 0, item_timeline_duration_ms(right)) == pytest.approx(
        right.source.in_ms, abs=0.01
    )


def test_composite_blend_modes() -> None:
    backdrop = Image.new("RGBA", (1, 1), (100, 150, 200, 255))
    layer = Image.new("RGBA", (1, 1), (200, 100, 50, 255))

    multiplied = composite_layer(backdrop, layer, "multiply").getpixel((0, 0))
    assert multiplied[:3] == pytest.approx((78, 59, 39), abs=1)

    screened = composite_layer(backdrop, layer, "screen").getpixel((0, 0))
    assert screened[:3] == pytest.approx((222, 191, 211), abs=1)

    differenced = composite_layer(backdrop, layer, "difference").getpixel((0, 0))
    assert differenced[:3] == pytest.approx((100, 50, 150), abs=1)

    normal = composite_layer(backdrop, layer, "normal").getpixel((0, 0))
    assert normal == (200, 100, 50, 255)