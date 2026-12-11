from __future__ import annotations

from app.core.config import get_settings
from app.core.exceptions import StorageError
from app.editing.schema import (
    EditingAsset,
    EditingDocument,
    EditingFont,
    EditingItem,
    EditingSequence,
    item_timeline_duration_ms,
    sequence_duration_ms,
)
from app.editing.validation import collect_warnings
from app.schemas.editing import (
    CompactMutationRead,
    EditingArtTextRead,
    EditingAssetCountsRead,
    EditingAssetRead,
    EditingBriefRead,
    EditingClipSourceRead,
    EditingDirectorBindingBriefRead,
    EditingDirectorBindingRead,
    EditingEffectRead,
    EditingFontRead,
    EditingItemRead,
    EditingMutationRead,
    EditingOverlayRead,
    EditingProjectRead,
    EditingResolutionRead,
    EditingSequenceBriefRead,
    EditingSequenceFormatRead,
    EditingSequenceRead,
    EditingSettingsRead,
    EditingTextRead,
    EditingTrackBriefRead,
    EditingTrackRead,
    EditingTrackStateRead,
    LibrarySourceRead,
    TimelineItemCompactRead,
    TimelinePageRead,
    TimelineTrackCompactRead,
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
        beat_id=getattr(item, "beat_id", None),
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
    beat_map = raw.get("beat_map")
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
        beat_map=beat_map if isinstance(beat_map, dict) else {},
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


def build_brief(
    document: EditingDocument,
    storage: LocalStorageService,
    *,
    recovered_from: str | None = None,
) -> EditingBriefRead:
    """Compact project context for agent tooling.

    Unlike :func:`build_projection`, this never returns item lists or transcript
    bodies. It is intentionally cheap enough to call before every agent step.
    """

    if not document.sequences:
        raise ValueError("编辑工程缺少序列")
    sequence = document.sequences[0]

    counts = EditingAssetCountsRead()
    for asset in document.assets.items:
        counts.total += 1
        if asset.type in {"video", "audio", "image", "art_text"}:
            setattr(counts, asset.type, getattr(counts, asset.type) + 1)
        if _availability(asset, document, storage) == "offline":
            counts.offline += 1
        if asset.type == "video" and asset.analysis.status != "ready":
            counts.unanalyzed_video += 1

    binding = document.extensions.get("director") if document.extensions else None
    binding_read = None
    if isinstance(binding, dict):
        shot_map = binding.get("shot_map")
        shot_map = shot_map if isinstance(shot_map, dict) else {}
        beat_map = binding.get("beat_map")
        beat_map = beat_map if isinstance(beat_map, dict) else {}

        def _count(entries: dict) -> tuple[int, int]:
            bound = 0
            missing = 0
            for entry in entries.values():
                if not isinstance(entry, dict):
                    continue
                status = str(entry.get("status") or "")
                if status in {"missing", "unbound"}:
                    missing += 1
                elif status in {"landed", "partial"} or entry.get(
                    "clip_item_ids"
                ):
                    bound += 1
            return bound, missing

        bound, missing = _count(shot_map)
        bound_beats, missing_beats = _count(beat_map)
        binding_read = EditingDirectorBindingBriefRead(
            ready=bool(shot_map or beat_map),
            plan_job_id=(
                str(binding.get("plan_job_id"))
                if binding.get("plan_job_id")
                else None
            ),
            plan_revision=(
                int(binding["plan_revision"])
                if isinstance(binding.get("plan_revision"), (int, float))
                else None
            ),
            first_cut_at=(
                str(binding.get("first_cut_at"))
                if binding.get("first_cut_at")
                else None
            ),
            bound_shots=bound,
            missing_shots=missing,
            bound_beats=bound_beats,
            missing_beats=missing_beats,
        )

    warnings = collect_warnings(document, storage=storage)
    if recovered_from in {"backup", "snapshot"}:
        warnings.append(f"工程从 {recovered_from} 恢复")
    return EditingBriefRead(
        project_id=document.project_id,
        project_name=document.meta.name,
        revision=document.meta.revision,
        schema_version=document.schema_version,
        sequence=EditingSequenceBriefRead(
            id=sequence.id,
            name=sequence.name,
            revision=sequence.revision,
            duration_ms=sequence_duration_ms(sequence),
            locked=sequence.locked,
            format=EditingSequenceFormatRead(
                fps=sequence.format.fps,
                width=sequence.format.width,
                height=sequence.format.height,
                sample_rate=sequence.format.sample_rate,
                color_space=sequence.format.color_space,
            ),
        ),
        tracks=[
            EditingTrackBriefRead(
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
                item_count=len(track.items),
            )
            for track in sequence.tracks
        ],
        assets=counts,
        director_binding=binding_read,
        warnings=warnings,
    )


def build_timeline_page(
    sequence: EditingSequence,
    *,
    start_ms: int | None = None,
    end_ms: int | None = None,
    track_types: set[str] | None = None,
    kinds: set[str] | None = None,
    page: int = 1,
    page_size: int = 100,
    text_preview_chars: int = 200,
    shot_keys: dict[str, str] | None = None,
) -> TimelinePageRead:
    """Windowed, paginated timeline view for agent context."""

    page = max(1, page)
    page_size = max(1, min(200, page_size))

    transition_in: dict[str, str] = {}
    transition_out: dict[str, str] = {}
    for transition in sequence.transitions:
        transition_in[transition.to_item_id] = transition.id
        transition_out[transition.from_item_id] = transition.id

    filtered: list[tuple[object, object]] = []
    for track in sequence.tracks:
        if track_types and track.type not in track_types:
            continue
        for item in track.items:
            item_start = item.timeline_start_ms
            item_end = item_start + item_timeline_duration_ms(item)
            if end_ms is not None and item_start >= end_ms:
                continue
            if start_ms is not None and item_end <= start_ms:
                continue
            if kinds and item.kind not in kinds:
                continue
            filtered.append((track, item))

    total = len(filtered)
    offset = (page - 1) * page_size
    page_items = filtered[offset : offset + page_size]
    has_more = offset + page_size < total

    grouped: dict[str, list[TimelineItemCompactRead]] = {}
    track_order: list[object] = []
    for track, item in page_items:
        if track.id not in grouped:
            grouped[track.id] = []
            track_order.append(track)
        duration = item_timeline_duration_ms(item)
        effect_types = [effect.type for effect in getattr(item, "effects", [])]
        asset_id = None
        source_in = None
        source_out = None
        text_preview = None
        text_role = None
        if item.kind == "clip":
            asset_id = item.source.asset_id
            source_in = item.source.in_ms
            source_out = item.source.out_ms
        elif item.kind == "overlay":
            asset_id = item.asset_id
        elif item.kind == "text":
            content = item.text.content
            text_role = item.text.role
            if text_preview_chars > 0 and len(content) > text_preview_chars:
                text_preview = content[:text_preview_chars] + "…"
            else:
                text_preview = content
        grouped[track.id].append(
            TimelineItemCompactRead(
                id=item.id,
                kind=item.kind,
                track_id=track.id,
                track_type=track.type,
                start_ms=item.timeline_start_ms,
                end_ms=item.timeline_start_ms + duration,
                duration_ms=duration,
                speed=getattr(item, "speed", 1.0),
                enabled=getattr(item, "enabled", True),
                asset_id=asset_id,
                source_in_ms=source_in,
                source_out_ms=source_out,
                shot_id=getattr(item, "shot_id", None),
                beat_id=getattr(item, "beat_id", None),
                shot_key=(shot_keys or {}).get(item.id),
                effect_types=effect_types,
                transition_in_id=transition_in.get(item.id),
                transition_out_id=transition_out.get(item.id),
                text_preview=text_preview,
                text_role=text_role,
                created_by=getattr(item.provenance, "created_by", None),
                updated_by=getattr(item.provenance, "updated_by", None),
                user_modified=(
                    getattr(item.provenance, "created_by", None) == "user"
                    or getattr(item.provenance, "updated_by", None) == "user"
                ),
            )
        )

    return TimelinePageRead(
        sequence_id=sequence.id,
        sequence_revision=sequence.revision,
        total_duration_ms=sequence_duration_ms(sequence),
        page=page,
        page_size=page_size,
        total=total,
        has_more=has_more,
        tracks=[
            TimelineTrackCompactRead(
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
                items=grouped[track.id],
            )
            for track in track_order
        ],
    )


def build_compact_mutation_read(
    document: EditingDocument,
    sequence: EditingSequence | None,
    *,
    created_items,
    updated_items,
    deleted_item_ids,
    warnings,
    issues,
    dry_run: bool,
    valid: bool,
    idempotent_replay: bool,
) -> CompactMutationRead:
    created_ids = [item.id for item in created_items]
    updated_ids = [item.id for item in updated_items]
    deleted_ids = list(deleted_item_ids or [])
    return CompactMutationRead(
        revision=document.meta.revision,
        sequence_revision=sequence.revision if sequence is not None else None,
        created_item_ids=created_ids,
        updated_item_ids=updated_ids,
        deleted_item_ids=deleted_ids,
        counts={
            "created": len(created_ids),
            "updated": len(updated_ids),
            "deleted": len(deleted_ids),
        },
        warnings=list(warnings or []),
        issues=list(issues or []),
        dry_run=dry_run,
        valid=valid,
        idempotent_replay=idempotent_replay,
    )