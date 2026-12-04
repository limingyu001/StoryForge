from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.editing.schema import (
    AssetAnalysis,
    AssetLibrary,
    AssetSource,
    ClipItem,
    ClipSource,
    EditingAsset,
    EditingDocument,
    EditingMeta,
    EditingSequence,
    EditingSettings,
    EditingTrack,
    Provenance,
    SequenceFormat,
)

PROJECT_ID = "project_" + "a" * 12
ASSET_ID = "ast_" + "1" * 12
SEQUENCE_ID = "seq_" + "2" * 12
TRACK_ID = "trk_" + "3" * 12
ITEM_ID = "itm_" + "4" * 12
NOW = "2026-12-03T06:30:12.481Z"


def make_asset() -> EditingAsset:
    return EditingAsset(
        id=ASSET_ID,
        type="video",
        name="video.mp4",
        source=AssetSource(
            kind="uploaded",
            media_id="media_" + "b" * 12,
            relative_path="source/video.mp4",
            size_bytes=1024,
        ),
        analysis=AssetAnalysis(status="missing"),
        created_at=NOW,
        updated_at=NOW,
    )


def make_item() -> ClipItem:
    return ClipItem(
        id=ITEM_ID,
        kind="clip",
        timeline_start_ms=0,
        speed=1.0,
        enabled=True,
        source=ClipSource(asset_id=ASSET_ID, in_ms=0, out_ms=6000),
        provenance=Provenance(created_by="user"),
        created_at=NOW,
        updated_at=NOW,
    )


def make_document() -> EditingDocument:
    return EditingDocument(
        schema_version="1.0",
        document_type="storyforge.editing_project",
        project_id=PROJECT_ID,
        meta=EditingMeta(
            name="毕业短片",
            revision=1,
            created_at=NOW,
            updated_at=NOW,
            created_by="system",
        ),
        settings=EditingSettings(),
        assets=AssetLibrary(revision=1, items=[make_asset()]),
        sequences=[
            EditingSequence(
                id=SEQUENCE_ID,
                name="主时间线",
                revision=1,
                format=SequenceFormat(
                    fps=30, width=1920, height=1080, sample_rate=48000
                ),
                tracks=[
                    EditingTrack(
                        id=TRACK_ID,
                        type="video",
                        name="V1",
                        index=0,
                        items=[make_item()],
                    ),
                    EditingTrack(
                        id="trk_" + "5" * 12,
                        type="audio",
                        name="A1",
                        index=0,
                    ),
                    EditingTrack(
                        id="trk_" + "6" * 12,
                        type="subtitle",
                        name="S1",
                        index=0,
                    ),
                ],
                created_at=NOW,
                updated_at=NOW,
            )
        ],
    )


def test_document_roundtrip() -> None:
    document = make_document()
    dumped = document.model_dump(mode="json")
    restored = EditingDocument.model_validate(dumped)
    assert restored.model_dump(mode="json") == dumped


def test_unknown_fields_are_preserved() -> None:
    payload = make_document().model_dump(mode="json")
    payload["future_top_level"] = {"keep": True}
    payload["meta"]["future_meta"] = 42
    payload["sequences"][0]["tracks"][0]["items"][0]["future_item"] = ["x"]

    restored = EditingDocument.model_validate(payload)
    dumped = restored.model_dump(mode="json")
    assert dumped["future_top_level"] == {"keep": True}
    assert dumped["meta"]["future_meta"] == 42
    assert dumped["sequences"][0]["tracks"][0]["items"][0]["future_item"] == ["x"]


def test_invalid_entity_id_is_rejected() -> None:
    with pytest.raises(ValidationError):
        ClipItem(
            id="itm_bad",
            kind="clip",
            timeline_start_ms=0,
            source=ClipSource(asset_id=ASSET_ID, in_ms=0, out_ms=100),
            created_at=NOW,
            updated_at=NOW,
        )


def test_invalid_revision_is_rejected() -> None:
    with pytest.raises(ValidationError):
        EditingMeta(name="x", revision=0, created_at=NOW, updated_at=NOW)
    document = make_document()
    document.sequences[0].revision = 0
    with pytest.raises(ValidationError):
        EditingSequence.model_validate(document.sequences[0].model_dump())


def test_invalid_source_range_is_rejected() -> None:
    with pytest.raises(ValidationError):
        ClipSource(asset_id=ASSET_ID, in_ms=100, out_ms=100)
    with pytest.raises(ValidationError):
        ClipSource(asset_id=ASSET_ID, in_ms=200, out_ms=100)


def test_kind_must_be_clip_in_p0() -> None:
    payload = make_item().model_dump()
    payload["kind"] = "still"
    with pytest.raises(ValidationError):
        ClipItem.model_validate(payload)


def test_negative_timeline_start_is_rejected() -> None:
    payload = make_item().model_dump()
    payload["timeline_start_ms"] = -1
    with pytest.raises(ValidationError):
        ClipItem.model_validate(payload)