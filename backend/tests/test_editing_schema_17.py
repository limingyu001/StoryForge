from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.editing.schema import (
    Beat,
    ClipItem,
    ClipSource,
    OverlayItem,
    Provenance,
    Shot,
    Storyboard,
    TextItem,
    TextItemText,
)

NOW = "2026-12-03T06:30:12.481Z"
ASSET_ID = "ast_" + "1" * 12


def _beat(order: int, low: int = 4000, high: int = 6000) -> Beat:
    return Beat(
        id="bt_" + f"{order:012x}",
        order=order,
        purpose=f"beat {order}",
        duration_range_ms=[low, high],
    )


def _storyboard(**overrides) -> Storyboard:
    data = dict(
        id="sbd_" + "1" * 12,
        name="故事板",
        revision=1,
        target_duration_ms=10000,
        duration_range_ms=[9000, 12000],
        created_at=NOW,
        updated_at=NOW,
    )
    data.update(overrides)
    return Storyboard(**data)


def test_storyboard_defaults_to_shot_mode() -> None:
    storyboard = _storyboard()
    assert storyboard.mode == "shots"
    assert storyboard.beats == []
    assert storyboard.shots == []


def test_beat_storyboard_roundtrip() -> None:
    storyboard = _storyboard(
        mode="beats",
        beats=[_beat(1), _beat(2, 5000, 7000)],
    )
    dumped = storyboard.model_dump(mode="json")
    restored = Storyboard.model_validate(dumped)
    assert restored == storyboard
    assert [beat.id for beat in restored.beats] == [
        "bt_" + f"{1:012x}",
        "bt_" + f"{2:012x}",
    ]


def test_beat_storyboard_rejects_invalid_shapes() -> None:
    with pytest.raises(ValidationError):
        _storyboard(mode="beats", beats=[])

    shot = Shot(
        id="sht_" + "1" * 12,
        order=1,
        duration_target_ms=1000,
        duration_range_ms=[500, 2000],
        created_at=NOW,
        updated_at=NOW,
    )
    with pytest.raises(ValidationError):
        # shots and beats cannot coexist
        _storyboard(mode="beats", beats=[_beat(1)], shots=[shot])

    with pytest.raises(ValidationError):
        # order must be continuous from 1
        _storyboard(mode="beats", beats=[_beat(2)])

    with pytest.raises(ValidationError):
        # total beat range must intersect the storyboard range
        _storyboard(
            mode="beats",
            duration_range_ms=[10000, 12000],
            beats=[_beat(1, 1000, 2000)],
        )


def test_beat_requires_positive_range() -> None:
    with pytest.raises(ValidationError):
        Beat(
            id="bt_" + "1" * 12,
            order=1,
            purpose="bad",
            duration_range_ms=[0, 1000],
        )
    with pytest.raises(ValidationError):
        Beat(
            id="bt_" + "1" * 12,
            order=1,
            purpose="bad",
            duration_range_ms=[5000, 4000],
        )


def test_items_carry_beat_id() -> None:
    beat_id = "bt_" + "2" * 12
    clip = ClipItem(
        id="itm_" + "1" * 12,
        timeline_start_ms=0,
        source=ClipSource(asset_id=ASSET_ID, in_ms=0, out_ms=5000),
        beat_id=beat_id,
        provenance=Provenance(created_by="agent"),
        created_at=NOW,
        updated_at=NOW,
    )
    text = TextItem(
        id="itm_" + "2" * 12,
        timeline_start_ms=0,
        duration_ms=2000,
        text=TextItemText(content="字幕"),
        beat_id=beat_id,
        provenance=Provenance(created_by="agent"),
        created_at=NOW,
        updated_at=NOW,
    )
    overlay = OverlayItem(
        id="itm_" + "3" * 12,
        timeline_start_ms=0,
        duration_ms=2000,
        asset_id=ASSET_ID,
        beat_id=beat_id,
        provenance=Provenance(created_by="agent"),
        created_at=NOW,
        updated_at=NOW,
    )
    assert clip.beat_id == beat_id
    assert text.beat_id == beat_id
    assert overlay.beat_id == beat_id