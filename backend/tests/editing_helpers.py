from __future__ import annotations

from app.editing.schema import (
    AssetAnalysis,
    AssetLibrary,
    AssetProbe,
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
from app.editing.store import EditingStore

PROJECT_ID = "project_" + "a" * 12
MEDIA_ID = "media_" + "b" * 12
ASSET_ID = "ast_" + "1" * 12
SEQUENCE_ID = "seq_" + "2" * 12
VIDEO_TRACK_ID = "trk_" + "3" * 12
AUDIO_TRACK_ID = "trk_" + "5" * 12
SUBTITLE_TRACK_ID = "trk_" + "6" * 12
ITEM_ID = "itm_" + "4" * 12
NOW = "2026-12-03T06:30:12.481Z"


def make_asset(
    *,
    asset_id: str = ASSET_ID,
    media_id: str = MEDIA_ID,
    name: str = "video.mp4",
    relative_path: str = "source/video.mp4",
    duration_ms: int | None = 60000,
    run_id: str | None = None,
    status: str = "missing",
) -> EditingAsset:
    return EditingAsset(
        id=asset_id,
        type="video",
        name=name,
        source=AssetSource(
            kind="uploaded",
            media_id=media_id,
            relative_path=relative_path,
            size_bytes=1024,
            probe=AssetProbe(duration_ms=duration_ms),
        ),
        analysis=AssetAnalysis(
            run_id=run_id, status=status, duration_ms=duration_ms
        ),
        created_at=NOW,
        updated_at=NOW,
    )


def make_item(
    *,
    item_id: str = ITEM_ID,
    asset_id: str = ASSET_ID,
    start_ms: int = 0,
    in_ms: int = 0,
    out_ms: int = 6000,
    speed: float = 1.0,
) -> ClipItem:
    return ClipItem(
        id=item_id,
        kind="clip",
        timeline_start_ms=start_ms,
        speed=speed,
        enabled=True,
        source=ClipSource(asset_id=asset_id, in_ms=in_ms, out_ms=out_ms),
        provenance=Provenance(created_by="user"),
        created_at=NOW,
        updated_at=NOW,
    )


def make_sequence(
    *, items: list[ClipItem] | None = None, sequence_id: str = SEQUENCE_ID
) -> EditingSequence:
    return EditingSequence(
        id=sequence_id,
        name="主时间线",
        revision=1,
        format=SequenceFormat(fps=30, width=1920, height=1080, sample_rate=48000),
        tracks=[
            EditingTrack(
                id=VIDEO_TRACK_ID,
                type="video",
                name="V1",
                index=0,
                items=items or [],
            ),
            EditingTrack(
                id=AUDIO_TRACK_ID, type="audio", name="A1", index=0
            ),
            EditingTrack(
                id=SUBTITLE_TRACK_ID, type="subtitle", name="S1", index=0
            ),
        ],
        created_at=NOW,
        updated_at=NOW,
    )


def make_document(
    *,
    project_id: str = PROJECT_ID,
    items: list[ClipItem] | None = None,
    assets: list[EditingAsset] | None = None,
) -> EditingDocument:
    return EditingDocument(
        schema_version="1.0",
        document_type="storyforge.editing_project",
        project_id=project_id,
        meta=EditingMeta(
            name="毕业短片",
            revision=1,
            created_at=NOW,
            updated_at=NOW,
            created_by="system",
        ),
        settings=EditingSettings(),
        assets=AssetLibrary(revision=1, items=assets or [make_asset()]),
        sequences=[make_sequence(items=items)],
    )


def make_store(
    storage, *, max_document_bytes: int = 1024 * 1024, timeout: float = 0.2
) -> EditingStore:
    return EditingStore(
        storage,
        lock_timeout_seconds=timeout,
        max_document_bytes=max_document_bytes,
    )