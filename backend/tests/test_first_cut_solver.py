from __future__ import annotations

from app.editing.first_cut import plan_first_cut_repair
from app.editing.schema import Beat, Storyboard
from editing_helpers import NOW, make_asset, make_document, make_item


BEAT_1 = "bt_" + "1" * 12
BEAT_2 = "bt_" + "2" * 12
STORYBOARD_ID = "sbd_" + "a" * 12
CLIP_1 = "itm_" + "3" * 12
CLIP_2 = "itm_" + "4" * 12


def _storyboard(
    beats: list[Beat], *, target_ms: int, duration_range: list[int]
) -> Storyboard:
    return Storyboard(
        id=STORYBOARD_ID,
        name="S1 solver",
        revision=1,
        status="approved",
        mode="beats",
        target_duration_ms=target_ms,
        duration_range_ms=duration_range,
        beats=beats,
        approved_by="test",
        approved_at=NOW,
        created_at=NOW,
        updated_at=NOW,
    )


def _item(
    item_id: str, *, start: int, out: int, beat_id: str | None
):
    item = make_item(
        item_id=item_id,
        start_ms=start,
        in_ms=0,
        out_ms=out,
    )
    item.provenance.created_by = "agent"
    item.beat_id = beat_id
    return item


def test_solver_clamps_only_the_out_of_range_beat() -> None:
    first = _item(CLIP_1, start=0, out=2200, beat_id=BEAT_1)
    second = _item(CLIP_2, start=2200, out=5300, beat_id=BEAT_2)
    document = make_document(items=[first, second])
    storyboard = _storyboard(
        [
            Beat(
                id=BEAT_1,
                order=1,
                purpose="开场",
                duration_target_ms=2500,
                duration_range_ms=[2000, 3000],
            ),
            Beat(
                id=BEAT_2,
                order=2,
                purpose="收尾",
                duration_target_ms=3000,
                duration_range_ms=[3000, 5000],
            ),
        ],
        target_ms=5500,
        duration_range=[4000, 8000],
    )

    plan = plan_first_cut_repair(
        document, document.sequences[0], storyboard
    )
    assert plan["feasible"] is True, plan
    assert plan["before"]["beat_durations_ms"][BEAT_2] == 5300
    assert plan["after"]["beat_durations_ms"] == {
        BEAT_1: 2200,
        BEAT_2: 5000,
    }
    assert plan["after"]["total_duration_ms"] == 7200
    assert len(plan["operations"]) == 1
    operation = plan["operations"][0]
    assert operation.item_id == CLIP_2
    assert operation.payload["source_out_ms"] == 5000
    assert "timeline_start_ms" not in operation.payload


def test_solver_does_not_invent_material_for_a_missing_beat() -> None:
    document = make_document(
        items=[_item(CLIP_1, start=0, out=2500, beat_id=BEAT_1)]
    )
    storyboard = _storyboard(
        [
            Beat(
                id=BEAT_1,
                order=1,
                purpose="开场",
                duration_target_ms=2500,
                duration_range_ms=[2000, 3000],
            ),
            Beat(
                id=BEAT_2,
                order=2,
                purpose="收尾",
                duration_target_ms=2500,
                duration_range_ms=[2000, 3000],
            ),
        ],
        target_ms=5000,
        duration_range=[4000, 6000],
    )

    plan = plan_first_cut_repair(
        document, document.sequences[0], storyboard
    )
    assert plan["feasible"] is False
    assert plan["code"] == "missing_beat"
    assert plan["operations"] == []
    assert "不能替模型决定素材" in plan["message"]


def test_solver_returns_explicit_infeasibility_when_beats_cannot_cover() -> None:
    document = make_document(
        items=[
            _item(CLIP_1, start=0, out=3000, beat_id=BEAT_1),
            _item(CLIP_2, start=3000, out=6000, beat_id=BEAT_2),
        ]
    )
    storyboard = _storyboard(
        [
            Beat(
                id=BEAT_1,
                order=1,
                purpose="开场",
                duration_target_ms=3000,
                duration_range_ms=[2000, 4000],
            ),
            Beat(
                id=BEAT_2,
                order=2,
                purpose="收尾",
                duration_target_ms=3000,
                duration_range_ms=[2000, 4000],
            ),
        ],
        # Even both beat caps combined reach only 8000ms, below 90% of 10s.
        target_ms=10_000,
        duration_range=[8000, 12_000],
    )

    plan = plan_first_cut_repair(
        document, document.sequences[0], storyboard
    )
    assert plan["feasible"] is False
    assert plan["code"] == "constraints_infeasible"
    assert plan["operations"] == []
    assert "换更长的素材" in plan["message"]
    assert "调整故事板" in plan["message"]


def test_solver_can_extend_image_clips_without_intrinsic_duration() -> None:
    image_asset = make_asset(
        asset_id="ast_" + "9" * 12,
        media_id="media_" + "9" * 12,
        name="poster.jpg",
        relative_path="source/poster.jpg",
        duration_ms=None,
    )
    image_asset.type = "image"
    first = _item(CLIP_1, start=0, out=2750, beat_id=BEAT_1)
    second = _item(CLIP_2, start=2750, out=2750, beat_id=BEAT_1)
    for item in (first, second):
        item.source.asset_id = image_asset.id
    document = make_document(items=[first, second], assets=[image_asset])
    storyboard = _storyboard(
        [
            Beat(
                id=BEAT_1,
                order=1,
                purpose="图片轮播",
                duration_target_ms=6000,
                duration_range_ms=[6000, 8000],
            ),
        ],
        target_ms=6000,
        duration_range=[5000, 8000],
    )

    plan = plan_first_cut_repair(document, document.sequences[0], storyboard)
    assert plan["feasible"] is True, plan
    assert plan["before"]["beat_durations_ms"][BEAT_1] == 5500
    assert plan["after"]["beat_durations_ms"][BEAT_1] == 6000
    payloads = [operation.payload for operation in plan["operations"]]
    assert {"linked": False, "source_out_ms": 3250} in payloads
    assert {"linked": False, "timeline_start_ms": 3250} in payloads
