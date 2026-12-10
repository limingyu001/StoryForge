from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.agents.editor.brief.contracts import (
    AddClip,
    AddPip,
    Beat,
    EditProposal,
    MaterialSegment,
    StorylineBrief,
    TrimClip,
    parse_edit_proposal,
    parse_storyline_brief,
)


def _brief_payload() -> dict:
    return {
        "brief_id": "brf_abc123",
        "session_id": "dsn_test",
        "project_id": "project_" + "a" * 12,
        "base_editing_revision": 3,
        "human_summary": "夜市收摊的短片",
        "acts": [
            {
                "act_id": "act_1",
                "purpose": "开场",
                "target_duration_ms": 8000,
                "beats": [
                    {
                        "beat_id": "beat_1",
                        "purpose": "建立氛围",
                        "target_duration_ms": 4000,
                        "mood": "安静",
                        "locked_media_ids": ["media_" + "b" * 12],
                    }
                ],
            }
        ],
        "style": {"pace": "slow", "music_mood": "lo-fi"},
    }


def test_storyline_brief_roundtrip_and_defaults() -> None:
    brief = parse_storyline_brief(_brief_payload())
    assert brief.beat_count == 1
    assert brief.apply.mode == "atomic"
    assert brief.apply.confirm_required is True
    assert brief.acts[0].beats[0].mood == "安静"
    # Briefs carry no shot order or source in/out points.
    dumped = brief.model_dump(mode="json")
    assert "shots" not in dumped
    assert "source_in_ms" not in dumped


def test_storyline_brief_rejects_shot_payload_and_duplicate_ids() -> None:
    payload = _brief_payload()
    payload["media_id"] = "media_" + "b" * 12
    with pytest.raises(ValidationError):
        parse_storyline_brief(payload)

    payload = _brief_payload()
    payload["acts"][0]["beats"].append(
        {"beat_id": "beat_1", "purpose": "重复"}
    )
    with pytest.raises(ValidationError):
        parse_storyline_brief(payload)

    with pytest.raises(ValidationError):
        Beat(beat_id="beat_1", source_in_ms=0)


def test_proposal_discriminated_union() -> None:
    proposal = parse_edit_proposal(
        {
            "proposal_id": "prp_abc123",
            "brief_id": "brf_abc123",
            "session_id": "dsn_test",
            "project_id": "project_" + "a" * 12,
            "summary": "铺三段时间线",
            "operations": [
                {
                    "op": "add_clip",
                    "segment_id": "seg_run_abc:scene_1",
                    "target_beat_id": "beat_1",
                    "target_track": "v1",
                },
                {
                    "op": "trim_clip",
                    "item_id": "itm_000000000001",
                    "source_out_ms": 2000,
                },
            ],
        }
    )
    assert isinstance(proposal.operations[0], AddClip)
    assert isinstance(proposal.operations[1], TrimClip)
    assert proposal.operation_count == 2
    assert proposal.needs_confirmation is True


def test_proposal_rejects_unknown_or_empty_operations() -> None:
    base = {
        "proposal_id": "prp_x",
        "brief_id": "brf_x",
        "session_id": "dsn_x",
        "project_id": "project_" + "a" * 12,
    }
    with pytest.raises(ValidationError):
        EditProposal(**base, operations=[])
    with pytest.raises(ValidationError):
        EditProposal(**base, operations=[{"op": "teleport_clip"}])
    with pytest.raises(ValidationError):
        AddClip()  # neither segment_id nor media_id
    with pytest.raises(ValidationError):
        AddClip(media_id="media_x", source_in_ms=1000, source_out_ms=500)
    with pytest.raises(ValidationError):
        TrimClip(item_id="itm_x")
    with pytest.raises(ValidationError):
        AddPip(item_id="itm_x", scale="huge")


def test_material_segment_shape() -> None:
    segment = MaterialSegment(
        segment_id="seg_run_abc:scene_1",
        run_id="run_abc",
        media_id="media_" + "b" * 12,
        kind="scene",
        start_ms=0,
        end_ms=1000,
        description="厨房特写",
        tags=["食物"],
    )
    assert segment.asset_id is None
    assert segment.has_audio is None
    with pytest.raises(ValidationError):
        MaterialSegment(
            segment_id="seg_run_abc:scene_1",
            run_id="run_abc",
            media_id="media_" + "b" * 12,
            kind="scene",
            start_ms=1000,
            end_ms=500,
        )