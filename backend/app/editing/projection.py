from __future__ import annotations

from app.core.config import get_settings
from app.core.exceptions import StorageError
from app.editing.schema import (
    ClipItem,
    EditingAsset,
    EditingDocument,
    EditingFont,
    EditingItem,
    EditingSequence,
    TextItem,
    item_timeline_duration_ms,
    sequence_duration_ms,
)
from app.editing.validation import collect_warnings
from app.schemas.editing import (
    EditingArtTextRead,
    EditingAssetRead,
    EditingClipSourceRead,
    EditingDirectorBindingRead,
    EditingEffectRead,
    EditingFontRead,
    EditingItemRead,
    EditingOverlayRead,
    EditingMutationRead,
    EditingProjectRead,
    EditingResolutionRead,
    EditingSequenceFormatRead,
    EditingSequenceRead,
    EditingSettingsRead,
    EditingTextRead,
    EditingTrackRead,
    EditingTrackStateRead,
    LibrarySourceRead,
)
from app.storage.local import LocalStorageService


def _asset_duration_ms(asset: EditingAsset) -> int | None:
    if asset.analysis.duration_ms is not None:
        return asset.analysis.duration_ms
    if asset.source.probe is not None:
        return asset.source.probe.duration_ms
    return None


def _availability(
    asset: EditingAsset, document: EditingDocument, storage: LocalStorageService
) -> str:
    relative_path = asset.source.relative_path
    if not relative_path:
        return "offline"
    try:
        path = storage.resolve_project_relative_path(document.project_id, relative_path)
    except StorageError:
        return "offline"
    return "online" if path.is_file() else "offline"


def _library_read(source) -> LibrarySourceRead | None:
    if source is None:
        return None
    return LibrarySourceRead(
        asset_id=source.asset_id,
        type=source.type,
        version=source.version,
        sha256=source.sha256,
        license=source.license,
        attribution=source.attribution,
    )


def _font_content_url(project_id: str, font_id: str) -> str:
    prefix = get_settings().api_prefix.rstrip("/")
    return f"{prefix}/projects/{project_id}/fonts/{font_id}/content"


def build_font_read(font: EditingFont, project_id: str) -> EditingFontRead:
    return EditingFontRead(
        id=font.id,
        name=font.name,
        family=font.family,
        format=font.format,
        size_bytes=font.size_bytes,
        license=font.license,
        attribution=font.attribution,
        library=_library_read(font.library),
        content_url=_font_content_url(project_id, font.id),
    )


def build_asset_read(
    asset: EditingAsset, document: EditingDocument, storage: LocalStorageService
) -> EditingAssetRead:
    probe = asset.source.probe
    return EditingAssetRead(
        id=asset.id,
        type=asset.type,
        name=asset.name,
        media_id=asset.source.media_id,
        size_bytes=asset.source.size_bytes,
        duration_ms=_asset_duration_ms(asset),
        width=probe.width if probe is not None else None,
        height=probe.height if probe is not None else None,
        fps=probe.fps if probe is not None else None,
        has_audio=probe.has_audio if probe is not None else None,
        availability=_availability(asset, document, storage),
        analysis_status=asset.analysis.status,
        tags=list(asset.tags),
        rating=asset.rating,
        library=_library_read(asset.source.library),
        art_text=dict(asset.text) if asset.type == "art_text" and asset.text else None,
    )


def build_item_read(item: EditingItem) -> EditingItemRead:
    duration_ms = item_timeline_duration_ms(item)
    effects = [
        EditingEffectRead(
            id=effect.id,
            type=effect.type,
            enabled=effect.enabled,
            params={
                name: param.model_dump(mode="json")
                for name, param in effect.params.items()
            },
        )
        for effect in item.effects
    ]
    common = dict(
        id=item.id,
        kind=item.kind,
        name=item.name,
        timeline_start_ms=item.timeline_start_ms,
        timeline_end_ms=item.timeline_start_ms + duration_ms,
        duration_ms=duration_ms,
        speed=item.speed,
        enabled=item.enabled,
        shot_id=item.shot_id,
        linked_group_id=item.linked_group_id,
        effects=effects,
        transform=item.transform.model_dump(mode="json"),
        blend_mode=getattr(item, "blend_mode", None),
        speed_curve=(
            item.speed_curve.model_dump(mode="json")
            if item.kind == "clip" and item.speed_curve is not None
            else None
        ),
        fade_in_ms=getattr(item, "fade_in_ms", 0),
        fade_out_ms=getattr(item, "fade_out_ms", 0),
        audio_envelope=(
            [
                point.model_dump(mode="json")
                for point in item.audio_envelope
            ]
            if item.kind == "clip" and item.audio_envelope is not None
            else None
        ),
    )
    if item.kind == "clip":
        return EditingItemRead(
            **common,
            source=EditingClipSourceRead(
                asset_id=item.source.asset_id,
                in_ms=item.source.in_ms,
                out_ms=item.source.out_ms,
            ),
        )
    if item.kind == "overlay":
        return EditingItemRead(
            **common,
            overlay=EditingOverlayRead(
                asset_id=item.asset_id,
                art_text=(
                    EditingArtTextRead(
                        template_asset_id=item.art_text.template_asset_id,
                        slots=dict(item.art_text.slots),
                    )
                    if item.art_text is not None
                    else None
                ),
                fit=item.fit,
            ),
        )
    return EditingItemRead(
        **common,
        text=EditingTextRead(
            content=item.text.content,
            role=item.text.role,
            style_id=item.text.style_id,
            style=(
                item.text.style.model_dump(mode="json")
                if item.text.style is not None
                else None
            ),
            language=item.text.language,
            speaker=item.text.speaker,
            source_ref=(
                item.text.source_ref.model_dump(mode="json")
                if item.text.source_ref is not None
                else None
            ),
        ),
    )


def build_sequence_read(sequence: EditingSequence) -> EditingSequenceRead:
    tracks = []
    for track in sequence.tracks:
        items = sorted(
            track.items, key=lambda item: (item.timeline_start_ms, item.id)
        )
        tracks.append(
            EditingTrackRead(
                id=track.id,
                type=track.type,
                name=track.name,
                index=track.index,
                state=EditingTrackStateRead(
                    locked=track.state.locked,
                    muted=track.state.muted,
                    solo=track.state.solo,
                    hidden=track.state.hidden,
                ),
                items=[build_item_read(item) for item in items],
            )
        )

    return EditingSequenceRead(
        id=sequence.id,
        name=sequence.name,
        revision=sequence.revision,
        locked=sequence.locked,
        duration_ms=sequence_duration_ms(sequence),
        storyboard_ref=(
            sequence.storyboard_ref.model_dump(mode="json")
            if sequence.storyboard_ref is not None
            else None
        ),
        format=EditingSequenceFormatRead(
            fps=sequence.format.fps,
            width=sequence.format.width,
            height=sequence.format.height,
            sample_rate=sequence.format.sample_rate,
            color_space=sequence.format.color_space,
        ),
        tracks=tracks,
        transitions=[
            transition.model_dump(mode="json")
            for transition in sequence.transitions
        ],
        linked_groups=[
            group.model_dump(mode="json") for group in sequence.linked_groups
        ],
        markers=[marker.model_dump(mode="json") for marker in sequence.markers],
    )


def build_director_binding(
    document: EditingDocument,
) -> EditingDirectorBindingRead | None:
    """Project ``extensions.director`` without requiring a schema change."""

    raw = document.extensions.get("director") if document.extensions else None
    if not isinstance(raw, dict):
        return None
    shot_map = raw.get("shot_map")
    return EditingDirectorBindingRead(
        session_id=(
            str(raw.get("session_id")) if raw.get("session_id") else None
        ),
        plan_job_id=(
            str(raw.get("plan_job_id")) if raw.get("plan_job_id") else None
        ),
        plan_revision=(
            int(raw.get("plan_revision"))
            if isinstance(raw.get("plan_revision"), (int, float))
            else None
        ),
        first_cut_at=(
            str(raw.get("first_cut_at")) if raw.get("first_cut_at") else None
        ),
        shot_map=shot_map if isinstance(shot_map, dict) else {},
        applied_detail_instruction_ids=[
            str(item)
            for item in (
                raw.get("applied_detail_instruction_ids")
                or raw.get("applied_detail_instructions")
                or []
            )
            if item
        ],
    )


def build_projection(
    document: EditingDocument,
    storage: LocalStorageService,
    *,
    recovered_from: str | None = None,
) -> EditingProjectRead:
    settings = document.settings
    return EditingProjectRead(
        schema_version=document.schema_version,
        project_id=document.project_id,
        project_name=document.meta.name,
        revision=document.meta.revision,
        recovered_from=(
            recovered_from if recovered_from in ("backup", "snapshot") else None
        ),
        settings=EditingSettingsRead(
            default_fps=settings.default_fps,
            default_resolution=EditingResolutionRead(
                width=settings.default_resolution.width,
                height=settings.default_resolution.height,
            ),
            audio_sample_rate=settings.audio_sample_rate,
            color_space=settings.color_space,
            language=settings.language,
            frame_snap=settings.frame_snap,
            default_text_style_id=settings.default_text_style_id,
        ),
        assets=[
            build_asset_read(asset, document, storage) for asset in document.assets.items
        ],
        fonts=[
            build_font_read(font, document.project_id) for font in document.fonts
        ],
        sequences=[build_sequence_read(sequence) for sequence in document.sequences],
        storyboards=[
            storyboard.model_dump(mode="json") for storyboard in document.storyboards
        ],
        text_styles=[
            style.model_dump(mode="json") for style in document.text_styles
        ],
        transcripts=[
            transcript.model_dump(mode="json") for transcript in document.transcripts
        ],
        director_binding=build_director_binding(document),
        warnings=collect_warnings(document, storage=storage),
    )


def build_mutation_read(
    document: EditingDocument,
    sequence: EditingSequence,
    *,
    created_item: EditingItem | None,
    updated_items: list[EditingItem],
    deleted_item_id: str | None,
    warnings: list[str],
    recovered_from: str | None,
    idempotent_replay: bool,
    created_items: list[EditingItem] | None = None,
    deleted_item_ids: list[str] | None = None,
) -> EditingMutationRead:
    created_list = list(created_items or ([] if created_item is None else [created_item]))
    deleted_list = list(deleted_item_ids or ([] if deleted_item_id is None else [deleted_item_id]))
    return EditingMutationRead(
        revision=document.meta.revision,
        sequence=build_sequence_read(sequence),
        created_item=build_item_read(created_item) if created_item is not None else None,
        created_items=[build_item_read(item) for item in created_list],
        updated_items=[build_item_read(item) for item in updated_items],
        deleted_item_id=deleted_item_id,
        deleted_item_ids=deleted_list,
        warnings=warnings,
        recovered_from=(
            recovered_from if recovered_from in ("backup", "snapshot") else None
        ),
        idempotent_replay=idempotent_replay,
    )


def find_sequence(document: EditingDocument, sequence_id: str) -> EditingSequence | None:
    return next(
        (sequence for sequence in document.sequences if sequence.id == sequence_id), None
    )