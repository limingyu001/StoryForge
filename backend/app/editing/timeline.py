from __future__ import annotations

from typing import Any

from app.core.exceptions import (
    EditingEffectUnsupportedError,
    EditingItemOverlapError,
    EditingKeyframesNotSupportedError,
    EditingLinkedGroupInvalidError,
    EditingNotFoundError,
    EditingSourceRangeError,
    EditingTimeRangeError,
    EditingTransitionInvalidCutError,
    EditingValidationError,
)
from app.editing.animation import normalize_transform, slice_transform
from app.editing.audio_controls import (
    fit_audio_controls,
    slice_envelope,
    split_fades,
    trim_envelope,
)
from app.editing.core import asset_duration_ms, current_actor
from app.editing.effect_catalog import (
    catalog_payload,
    contains_keyframes,
    default_params,
    effect_specs,
    get_effect_spec,
    target_kind_for,
    validate_effect_instance,
)
from app.editing.ids import new_id
from app.editing.speed import slice_speed_curve, source_position_ms
from app.editing.schema import (
    ArtTextContent,
    ClipItem,
    ClipSource,
    EditingItem,
    EditingTrack,
    EffectInstance,
    ItemTransform,
    LinkedGroup,
    Marker,
    OverlayItem,
    Provenance,
    TextItem,
    TextItemText,
    TrackState,
    Transition,
    item_timeline_duration_ms,
    item_timeline_end_ms,
    speed_curve_area,
)
from app.editing.text_layout import (
    default_item_transform,
    normalize_style_position,
)
from app.editing.time import utc_now_iso
from app.editing.transition_catalog import (
    default_type_for_track,
    get_spec,
    normalize_transition_params,
    validate_transition_duration,
    validate_transition_params,
)
from app.schemas.editing import (
    AddEffectRequest,
    AddItemRequest,
    AddMarkerRequest,
    AddTransitionRequest,
    BatchDeleteRequest,
    BatchMoveRequest,
    LinkGroupRequest,
    ReplaceClipSourceRequest,
    SplitClipRequest,
    UpdateEffectRequest,
    UpdateItemRequest,
    UpdateMarkerRequest,
    UpdateTrackRequest,
    UpdateTransitionRequest,
)
from app.models.project import Project


class TimelineMixin:
    # --- Items -----------------------------------------------------------

    def add_item(
        self,
        db,
        project: Project,
        sequence_id: str,
        request: AddItemRequest,
    ):
        with self.store.lock(project.id):
            loaded, sequence, replay = self._begin_write(
                db,
                project,
                sequence_id,
                expected_revision=request.expected_revision,
                idempotency_key=request.idempotency_key,
            )
            if replay:
                return self._replay_result(loaded, sequence)
            return self._apply_add_item(loaded, sequence, request)

    def _apply_add_item(
        self, loaded, sequence, request: AddItemRequest
    ):
        self._ensure_sequence_unlocked(sequence)
        if request.beat_id and not self._beat_exists(
            loaded.document, request.beat_id
        ):
            raise EditingNotFoundError("beat", request.beat_id)
        if request.kind == "text":
            return self._add_text_locked(loaded, sequence, request)
        if request.kind == "overlay":
            return self._add_overlay_locked(loaded, sequence, request)
        return self._add_clip_locked(loaded, sequence, request)

    def _clone_effects(self, seeds, *, target: str) -> list[EffectInstance]:
        """Copy effect seeds with fresh IDs so pasted items stay independent."""
        cloned: list[EffectInstance] = []
        specs = effect_specs() if seeds else {}
        for seed in seeds or []:
            effect = EffectInstance(
                id=new_id("fx"),
                type=seed.type,
                enabled=seed.enabled,
                params={
                    name: param.model_copy(deep=True)
                    for name, param in seed.params.items()
                },
            )
            issues = validate_effect_instance(
                effect, target=target, specs=specs
            )
            if issues:
                raise EditingValidationError(issues)
            cloned.append(effect)
        return cloned

    def _add_overlay_locked(self, loaded, sequence, request: AddItemRequest):
        document = loaded.document
        if request.art_text is not None:
            try:
                art_text = ArtTextContent.model_validate(request.art_text)
            except Exception as exc:
                raise EditingValidationError(
                    [f"艺术字内容格式错误：{exc}"]
                ) from exc
            template = document.assets.items
            template_asset = next(
                (
                    asset
                    for asset in template
                    if asset.id == art_text.template_asset_id
                ),
                None,
            )
            if template_asset is None:
                raise EditingNotFoundError(
                    "asset", art_text.template_asset_id
                )
            if template_asset.type != "art_text":
                raise EditingValidationError(
                    ["art_text.template_asset_id 必须指向艺术字模板"]
                )
            asset_id = None
        else:
            template_asset = None
            art_text = None
            asset = self._find_asset(document, request.asset_id or "")
            if asset.type not in {"image", "video"}:
                raise EditingValidationError(
                    ["叠加片段只支持图片或视频素材"]
                )
            asset_id = asset.id

        if request.track_id is not None:
            track = self._find_track(sequence, request.track_id)
            if track.type != "overlay":
                raise EditingValidationError(["叠加片段只能放在叠加轨"])
        else:
            track = next(
                (
                    candidate
                    for candidate in sequence.tracks
                    if candidate.type == "overlay"
                ),
                None,
            )
            if track is None:
                existing = [
                    candidate
                    for candidate in sequence.tracks
                    if candidate.type == "overlay"
                ]
                index = max(
                    (candidate.index for candidate in existing),
                    default=-1,
                ) + 1
                track = EditingTrack(
                    id=new_id("trk"),
                    type="overlay",
                    name=f"O{index + 1}",
                    index=index,
                    state=TrackState(),
                    items=[],
                )
                sequence.tracks.append(track)
                self._sort_tracks(sequence)

        if request.timeline_start_ms is not None:
            timeline_start = request.timeline_start_ms
        else:
            timeline_start = max(
                (item_timeline_end_ms(item) for item in track.items),
                default=0,
            )
        duration = request.duration_ms or 3000
        if duration <= 0:
            raise EditingTimeRangeError("叠加片段时长必须大于 0")

        now = utc_now_iso()
        item = OverlayItem(
            id=new_id("itm"),
            name=request.name,
            timeline_start_ms=timeline_start,
            duration_ms=duration,
            enabled=request.enabled,
            asset_id=asset_id,
            art_text=art_text,
            transform=(
                request.transform.model_copy(deep=True)
                if request.transform is not None
                else ItemTransform()
            ),
            blend_mode=request.blend_mode or "normal",
            fit=request.fit,
            beat_id=request.beat_id,
            effects=self._clone_effects(request.effects, target="video"),
            provenance=Provenance(created_by=current_actor()),
            created_at=now,
            updated_at=now,
        )
        self._assert_no_overlap(
            track, item, current_revision=sequence.revision
        )
        track.items.append(item)
        self._sort_track(track)
        return self._finalize(
            loaded,
            sequence=sequence,
            bump_sequence=True,
            operation="add_overlay",
            summary=f"添加叠加 {item.id}",
            idempotency_key=request.idempotency_key,
            created_items=[item],
            change_extra={"item_id": item.id},
        )

    def _apply_replace_clip_source(
        self, loaded, sequence, item_id: str, request: ReplaceClipSourceRequest
    ):
        """Replace clips on the transaction candidate, keeping existing cut references."""
        track, original = self._find_item(sequence, item_id)
        self._ensure_track_unlocked(track)
        if original.kind != "clip":
            raise EditingValidationError(["只能替换视频或音频片段"])
        audio_track = None
        audio = None
        group = None
        if original.linked_group_id:
            if track.type != "video":
                raise EditingLinkedGroupInvalidError("请从联动组的视频片段替换素材")
            group = self._find_group(sequence, original.linked_group_id)
            audio_id = next(member for member in group.item_ids if member != item_id)
            audio_track, audio = self._find_item(sequence, audio_id)
            self._ensure_track_unlocked(audio_track)

        link_audio = request.link_audio
        if link_audio is None:
            link_audio = group is not None
        start = request.timeline_start_ms
        add = AddItemRequest(
            asset_id=request.asset_id or original.source.asset_id,
            track_id=track.id,
            timeline_start_ms=original.timeline_start_ms if start is None else start,
            source_in_ms=(
                original.source.in_ms if request.source_in_ms is None else request.source_in_ms
            ),
            source_out_ms=request.source_out_ms or original.source.out_ms,
            speed=request.speed or original.speed,
            speed_curve=original.speed_curve,
            blend_mode=original.blend_mode,
            enabled=original.enabled,
            name=original.name,
            beat_id=original.beat_id,
            shot_id=original.shot_id,
            link_audio=link_audio and track.type == "video",
            expected_revision=sequence.revision,
        )
        track.items.remove(original)
        replaced = [original]
        audio_offset = 0
        if group is not None:
            audio_offset = audio.timeline_start_ms - original.timeline_start_ms
            audio_track.items.remove(audio)
            replaced.append(audio)
            sequence.linked_groups.remove(group)

        result = self._add_clip_locked(
            loaded,
            sequence,
            add,
            audio_track=audio_track,
            audio_offset_ms=audio_offset,
            deleted_item_ids=[item.id for item in replaced],
        )
        if audio is not None and link_audio and len(result.created_items) < 2:
            raise EditingLinkedGroupInvalidError("新素材没有音轨，无法保留联动音频")
        remap: dict[str, str] = {}
        # Explicit link/unlink requests can add or remove the second (audio) item.
        for old, new in zip(replaced, result.created_items):
            remap[old.id] = new.id
            new.enabled = old.enabled
            duration = item_timeline_duration_ms(new)
            if request.preserve_transform:
                new.transform = normalize_transform(old.transform, duration)
            if request.preserve_effects:
                new.effects = old.effects
            if old is audio or track.type == "audio":
                new.fade_in_ms = old.fade_in_ms
                new.fade_out_ms = old.fade_out_ms
                new.audio_envelope = old.audio_envelope
                fit_audio_controls(new, duration)

        # Final document validation rejects any cut the new timing invalidates.
        for transition in sequence.transitions:
            if transition.from_item_id in remap:
                transition.from_item_id = remap[transition.from_item_id]
            if transition.to_item_id in remap:
                transition.to_item_id = remap[transition.to_item_id]
        for marker in sequence.markers:
            if marker.item_id in remap:
                marker.item_id = remap[marker.item_id]
        return result

    def _add_clip_locked(
        self,
        loaded,
        sequence,
        request: AddItemRequest,
        *,
        audio_track: EditingTrack | None = None,
        audio_offset_ms: int = 0,
        deleted_item_ids: list[str] | None = None,
    ):
        asset = self._find_asset(loaded.document, request.asset_id or "")
        track_type = "audio" if asset.type == "audio" else "video"
        if request.shot_id and not self._shot_exists(loaded.document, request.shot_id):
            raise EditingNotFoundError("shot", request.shot_id)
        if request.shot_id and track_type == "audio":
            raise EditingValidationError(["音频片段不支持 shot_id"])
        if track_type != "audio" and (
            request.fade_in_ms
            or request.fade_out_ms
            or request.audio_envelope is not None
        ):
            raise EditingValidationError(
                ["淡入淡出/音量包络只能用于音频片段"]
            )

        source_in, source_out = self._resolve_source_range(
            asset,
            request.source_in_ms,
            request.source_out_ms,
            request.track_id or track_type,
            sequence.revision,
        )
        speed = request.speed if request.speed is not None else 1.0
        area = (
            speed_curve_area(request.speed_curve)
            if request.speed_curve is not None
            else 1.0
        )
        item_duration = int(
            ((source_out - source_in) / max(0.1, speed * area)) + 0.5
        )
        if item_duration <= 0:
            raise EditingTimeRangeError("变速后的片段时长必须大于 0 毫秒")
        if request.timeline_start_ms is not None:
            timeline_start = request.timeline_start_ms
        elif request.track_id is not None:
            requested_track = self._find_track(sequence, request.track_id)
            timeline_start = max(
                (item_timeline_end_ms(item) for item in requested_track.items),
                default=0,
            )
        else:
            candidates = [
                track for track in sequence.tracks if track.type == track_type
            ]
            timeline_start = max(
                (
                    item_timeline_end_ms(item)
                    for track in candidates
                    for item in track.items
                ),
                default=0,
            )
        track = self._resolve_track(
            sequence,
            track_type,
            request.track_id,
            timeline_start,
            item_duration,
        )
        now = utc_now_iso()
        item = ClipItem(
            id=new_id("itm"),
            kind="clip",
            name=request.name,
            timeline_start_ms=timeline_start,
            speed=speed,
            speed_curve=(
                request.speed_curve.model_copy(deep=True)
                if request.speed_curve is not None
                else None
            ),
            blend_mode=request.blend_mode or "normal",
            enabled=request.enabled,
            source=ClipSource(
                asset_id=asset.id, in_ms=source_in, out_ms=source_out
            ),
            transform=(
                request.transform.model_copy(deep=True)
                if request.transform is not None
                else ItemTransform()
            ),
            linked_group_id=None,
            shot_id=request.shot_id,
            beat_id=request.beat_id,
            effects=self._clone_effects(
                request.effects, target=track_type
            ),
            fade_in_ms=request.fade_in_ms if track_type == "audio" else 0,
            fade_out_ms=request.fade_out_ms if track_type == "audio" else 0,
            audio_envelope=(
                [
                    point.model_copy(deep=True)
                    for point in request.audio_envelope
                ]
                if request.audio_envelope is not None and track_type == "audio"
                else None
            ),
            provenance=Provenance(created_by=current_actor()),
            created_at=now,
            updated_at=now,
        )
        self._assert_no_overlap(track, item, current_revision=sequence.revision)

        created: list[EditingItem] = [item]
        warnings: list[str] = []
        group: LinkedGroup | None = None

        if request.link_audio and track_type == "video":
            if (
                asset.source.probe is not None
                and asset.source.probe.has_audio is False
            ):
                warnings.append("视频素材没有音轨，未创建联动音频")
            else:
                audio_start = timeline_start + audio_offset_ms
                if audio_start < 0:
                    raise EditingTimeRangeError("联动音频起点不能为负")
                audio_track = audio_track or self._audio_track(
                    sequence, audio_start, item_duration
                )
                self._ensure_track_unlocked(audio_track)
                group_id = new_id("lnk")
                audio_item = ClipItem(
                    id=new_id("itm"),
                    kind="clip",
                    name=request.name,
                    timeline_start_ms=audio_start,
                    speed=speed,
                    speed_curve=(
                        request.speed_curve.model_copy(deep=True)
                        if request.speed_curve is not None
                        else None
                    ),
                    enabled=request.enabled,
                    source=ClipSource(
                        asset_id=asset.id, in_ms=source_in, out_ms=source_out
                    ),
                    linked_group_id=group_id,
                    shot_id=None,
                    beat_id=request.beat_id,
                    effects=[],
                    provenance=Provenance(created_by=current_actor()),
                    created_at=now,
                    updated_at=now,
                )
                self._assert_no_overlap(
                    audio_track, audio_item, current_revision=sequence.revision
                )
                item.linked_group_id = group_id
                group = LinkedGroup(
                    id=group_id,
                    type="av",
                    item_ids=[item.id, audio_item.id],
                    created_at=now,
                )
                created.append(audio_item)
                audio_track.items.append(audio_item)
                self._sort_track(audio_track)

        track.items.append(item)
        self._sort_track(track)
        if group is not None:
            sequence.linked_groups.append(group)

        return self._finalize(
            loaded,
            sequence=sequence,
            bump_sequence=True,
            operation="add_item",
            summary=f"添加片段 {item.id}",
            idempotency_key=request.idempotency_key,
            created_items=created,
            deleted_item_ids=deleted_item_ids,
            warnings_extra=warnings,
            change_extra={"item_id": item.id},
        )

    def _add_text_locked(self, loaded, sequence, request: AddItemRequest):
        style_id = request.style_id or loaded.document.settings.default_text_style_id
        if request.text_style is None:
            if not style_id:
                raise EditingValidationError(["工程缺少默认文本样式"])
            self._find_style(loaded.document, style_id)
        elif style_id is not None:
            self._find_style(loaded.document, style_id)
        content = (request.content or "").strip()
        if not content:
            raise EditingValidationError(["字幕内容不能为空"])
        duration = request.duration_ms or 3000
        if duration <= 0:
            raise EditingTimeRangeError("字幕时长必须大于 0")
        if request.timeline_start_ms is not None:
            timeline_start = request.timeline_start_ms
        elif request.track_id is not None:
            requested_track = self._find_track(sequence, request.track_id)
            timeline_start = max(
                (item_timeline_end_ms(item) for item in requested_track.items),
                default=0,
            )
        else:
            candidates = [
                track for track in sequence.tracks if track.type == "subtitle"
            ]
            timeline_start = max(
                (
                    item_timeline_end_ms(item)
                    for track in candidates
                    for item in track.items
                ),
                default=0,
            )
        track = self._resolve_subtitle_track(
            sequence, request.track_id, timeline_start, duration
        )
        now = utc_now_iso()
        inline_style = None
        if request.text_style is not None:
            inline_style = request.text_style.model_copy(deep=True)
            normalize_style_position(inline_style)
        if request.transform is not None:
            transform = request.transform.model_copy(deep=True)
        else:
            transform = default_item_transform(
                request.role,
                sequence.format.width,
                sequence.format.height,
            )
        item = TextItem(
            id=new_id("itm"),
            kind="text",
            name=request.name,
            timeline_start_ms=timeline_start,
            duration_ms=duration,
            speed=1.0,
            enabled=request.enabled,
            text=TextItemText(
                content=content,
                role=request.role,
                style_id=style_id,
                style=inline_style,
                language=request.language
                or loaded.document.settings.language,
                speaker=request.speaker,
                source_ref=None,
            ),
            transform=transform,
            linked_group_id=None,
            shot_id=None,
            beat_id=request.beat_id,
            effects=self._clone_effects(request.effects, target="text"),
            provenance=Provenance(created_by=current_actor()),
            created_at=now,
            updated_at=now,
        )
        self._assert_no_overlap(track, item, current_revision=sequence.revision)
        track.items.append(item)
        self._sort_track(track)
        return self._finalize(
            loaded,
            sequence=sequence,
            bump_sequence=True,
            operation="add_text",
            summary=f"添加字幕 {item.id}",
            idempotency_key=request.idempotency_key,
            created_items=[item],
            change_extra={"item_id": item.id},
        )

    # P0 compatibility wrapper.
    def add_clip(self, db, project, sequence_id, request: AddItemRequest):
        return self.add_item(db, project, sequence_id, request)

    def update_item(
        self,
        db,
        project: Project,
        sequence_id: str,
        item_id: str,
        request: UpdateItemRequest,
    ):
        with self.store.lock(project.id):
            loaded, sequence, replay = self._begin_write(
                db,
                project,
                sequence_id,
                expected_revision=request.expected_revision,
                idempotency_key=request.idempotency_key,
            )
            if replay:
                return self._replay_result(loaded, sequence)
            return self._apply_update_item(
                loaded, sequence, item_id, request
            )

    def _apply_update_item(
        self, loaded, sequence, item_id: str, request: UpdateItemRequest
    ):
        self._ensure_sequence_unlocked(sequence)
        track, item = self._find_item(sequence, item_id)
        self._ensure_track_unlocked(track)
        if item.kind == "text":
            return self._update_text_locked(
                loaded, sequence, track, item, request
            )
        if item.kind == "overlay":
            return self._update_overlay_locked(
                loaded, sequence, track, item, request
            )
        return self._update_clip_locked(loaded, sequence, track, item, request)

    def _update_text_locked(self, loaded, sequence, track, item: TextItem, request):
        # ``linked`` is a client default for clip edits; text items can never
        # belong to an A/V group, so it is simply ignored here.
        if request.ripple:
            raise EditingValidationError(["字幕片段不支持 ripple 顺移"])
        if request.source_in_ms is not None or request.source_out_ms is not None:
            raise EditingValidationError(["字幕片段没有素材入出点"])
        if request.speed is not None:
            raise EditingValidationError(["字幕片段不支持变速"])
        if "speed_curve" in request.model_fields_set:
            raise EditingValidationError(["字幕片段不支持速度曲线"])
        if "blend_mode" in request.model_fields_set:
            raise EditingValidationError(["字幕片段不支持混合模式"])
        if request.shot_id is not None:
            raise EditingValidationError(["字幕片段不支持 shot_id"])
        if request.beat_id is not None and not self._beat_exists(
            loaded.document, request.beat_id
        ):
            raise EditingNotFoundError("beat", request.beat_id)
        if (
            request.fade_in_ms is not None
            or request.fade_out_ms is not None
            or "audio_envelope" in request.model_fields_set
        ):
            raise EditingValidationError(["字幕片段不支持音频淡入淡出/音量包络"])
        candidate = item.model_copy(deep=True)
        if request.timeline_start_ms is not None:
            candidate.timeline_start_ms = request.timeline_start_ms
        if request.duration_ms is not None:
            candidate.duration_ms = request.duration_ms
        if request.content is not None:
            content = request.content.strip()
            if not content:
                raise EditingValidationError(["字幕内容不能为空"])
            candidate.text.content = content
        if "style_id" in request.model_fields_set:
            if request.style_id is not None:
                self._find_style(loaded.document, request.style_id)
            candidate.text.style_id = request.style_id
        if "text_style" in request.model_fields_set:
            if request.text_style is not None:
                inline_style = request.text_style.model_copy(deep=True)
                normalize_style_position(inline_style)
                candidate.text.style = inline_style
            else:
                candidate.text.style = None
        if request.role is not None:
            candidate.text.role = request.role
        if "speaker" in request.model_fields_set:
            candidate.text.speaker = request.speaker
        if "beat_id" in request.model_fields_set:
            candidate.beat_id = request.beat_id
        if request.enabled is not None:
            candidate.enabled = request.enabled
        if request.transform is not None:
            candidate.transform = request.transform.model_copy(deep=True)
        candidate.transform = normalize_transform(
            candidate.transform, candidate.duration_ms
        )
        if candidate.duration_ms <= 0:
            raise EditingTimeRangeError("字幕时长必须大于 0")
        self._assert_no_overlap(
            track,
            candidate,
            ignore_item_id=item.id,
            current_revision=sequence.revision,
        )

        now = utc_now_iso()
        item.timeline_start_ms = candidate.timeline_start_ms
        item.duration_ms = candidate.duration_ms
        item.text = candidate.text
        item.transform = candidate.transform
        item.enabled = candidate.enabled
        item.beat_id = candidate.beat_id
        item.updated_at = now
        item.provenance.updated_by = current_actor()
        self._sort_track(track)
        return self._finalize(
            loaded,
            sequence=sequence,
            bump_sequence=True,
            operation="update_text",
            summary=f"修改字幕 {item.id}",
            idempotency_key=request.idempotency_key,
            updated_items=[item],
            change_extra={"item_id": item.id},
        )

    def _update_overlay_locked(
        self, loaded, sequence, track, item: OverlayItem, request
    ):
        if request.ripple:
            raise EditingValidationError(["叠加片段不支持 ripple 顺移"])
        if request.source_in_ms is not None or request.source_out_ms is not None:
            raise EditingValidationError(["叠加片段没有素材入出点"])
        if request.speed is not None or "speed_curve" in request.model_fields_set:
            raise EditingValidationError(["叠加片段不支持变速"])
        if request.content is not None:
            raise EditingValidationError(["叠加片段不支持字幕内容"])
        if request.role is not None:
            raise EditingValidationError(["叠加片段不支持字幕角色"])
        if "style_id" in request.model_fields_set or "text_style" in request.model_fields_set:
            raise EditingValidationError(["叠加片段不支持字幕样式"])
        if request.shot_id is not None:
            raise EditingValidationError(["叠加片段不支持 shot_id"])
        if request.beat_id is not None and not self._beat_exists(
            loaded.document, request.beat_id
        ):
            raise EditingNotFoundError("beat", request.beat_id)
        if (
            request.fade_in_ms is not None
            or request.fade_out_ms is not None
            or "audio_envelope" in request.model_fields_set
        ):
            raise EditingValidationError(["叠加片段不支持音频淡入淡出/音量包络"])
        if request.speaker is not None:
            raise EditingValidationError(["叠加片段不支持 speaker"])

        candidate = item.model_copy(deep=True)
        if "beat_id" in request.model_fields_set:
            candidate.beat_id = request.beat_id
        if request.timeline_start_ms is not None:
            candidate.timeline_start_ms = request.timeline_start_ms
        if request.duration_ms is not None:
            candidate.duration_ms = request.duration_ms
        if request.fit is not None:
            candidate.fit = request.fit
        if request.enabled is not None:
            candidate.enabled = request.enabled
        if request.blend_mode is not None:
            candidate.blend_mode = request.blend_mode
        if request.transform is not None:
            candidate.transform = request.transform.model_copy(deep=True)
        if "art_text" in request.model_fields_set:
            if request.art_text is None:
                if candidate.asset_id is None:
                    raise EditingValidationError(
                        ["叠加片段必须保留 art_text 或 asset_id"]
                    )
                candidate.art_text = None
            else:
                try:
                    art_text = ArtTextContent.model_validate(
                        request.art_text
                    )
                except Exception as exc:
                    raise EditingValidationError(
                        [f"艺术字内容格式错误：{exc}"]
                    ) from exc
                template = next(
                    (
                        asset
                        for asset in loaded.document.assets.items
                        if asset.id == art_text.template_asset_id
                    ),
                    None,
                )
                if template is None:
                    raise EditingNotFoundError(
                        "asset", art_text.template_asset_id
                    )
                if template.type != "art_text":
                    raise EditingValidationError(
                        ["art_text.template_asset_id 必须指向艺术字模板"]
                    )
                candidate.art_text = art_text
                candidate.asset_id = None

        candidate.transform = normalize_transform(
            candidate.transform, candidate.duration_ms
        )
        if candidate.duration_ms <= 0:
            raise EditingTimeRangeError("叠加片段时长必须大于 0")
        self._assert_no_overlap(
            track,
            candidate,
            ignore_item_id=item.id,
            current_revision=sequence.revision,
        )

        now = utc_now_iso()
        item.timeline_start_ms = candidate.timeline_start_ms
        item.duration_ms = candidate.duration_ms
        item.asset_id = candidate.asset_id
        item.art_text = candidate.art_text
        item.transform = candidate.transform
        item.blend_mode = candidate.blend_mode
        item.fit = candidate.fit
        item.enabled = candidate.enabled
        item.beat_id = candidate.beat_id
        item.updated_at = now
        item.provenance.updated_by = current_actor()
        self._sort_track(track)
        return self._finalize(
            loaded,
            sequence=sequence,
            bump_sequence=True,
            operation="update_overlay",
            summary=f"修改叠加 {item.id}",
            idempotency_key=request.idempotency_key,
            updated_items=[item],
            change_extra={"item_id": item.id},
        )

    def _ripple_shift_after(
        self,
        track,
        anchor_item,
        old_end_ms: int,
        delta_ms: int,
        shifts: list[tuple[Any, Any]],
    ) -> None:
        """Shift items starting at/after the anchor's old end by delta."""
        for entry in track.items:
            if entry.id == anchor_item.id:
                continue
            if entry.timeline_start_ms < old_end_ms:
                continue
            entry.timeline_start_ms = max(0, entry.timeline_start_ms + delta_ms)
            shifts.append((track, entry))

    def _linked_overlap_as_primary(
        self,
        sequence,
        primary_track,
        primary_item,
        primary_candidate,
        exc: EditingItemOverlapError,
    ) -> EditingItemOverlapError:
        """Re-express a linked-twin overlap against the edited item's track.

        An update with ``linked=True`` is mirrored onto the twin clip. If the
        twin track overlaps, the raw error names the twin item id, which made
        the agent switch to the other track's ids and retry forever. Report
        the edited item and its own-track neighbour instead.
        """
        conflict_id = exc.conflict_item_id
        conflict_start = exc.conflict_start_ms
        conflict_end = exc.conflict_end_ms
        if conflict_id:
            conflict_item = None
            for candidate_track in sequence.tracks:
                for entry in candidate_track.items:
                    if entry.id == conflict_id:
                        conflict_item = entry
                        break
                if conflict_item is not None:
                    break
            group_id = getattr(conflict_item, "linked_group_id", None)
            if conflict_item is not None and group_id:
                for entry in primary_track.items:
                    if (
                        entry.id != primary_item.id
                        and getattr(entry, "linked_group_id", None) == group_id
                    ):
                        conflict_id = entry.id
                        conflict_start = entry.timeline_start_ms
                        conflict_end = item_timeline_end_ms(entry)
                        break
        return EditingItemOverlapError(
            path=(
                f"/tracks/{primary_track.id}/items/{primary_item.id}"
                "/timeline_start_ms"
            ),
            current_revision=exc.current_revision,
            track_id=primary_track.id,
            candidate_item_id=primary_item.id,
            conflict_item_id=conflict_id,
            conflict_start_ms=conflict_start,
            conflict_end_ms=conflict_end,
            candidate_start_ms=primary_candidate.timeline_start_ms,
            candidate_end_ms=item_timeline_end_ms(primary_candidate),
        )

    def _update_clip_locked(self, loaded, sequence, track, item: ClipItem, request):
        if request.content is not None or request.duration_ms is not None:
            raise EditingValidationError(["视频片段不支持字幕字段"])
        new_start = (
            request.timeline_start_ms
            if request.timeline_start_ms is not None
            else item.timeline_start_ms
        )
        new_in = (
            request.source_in_ms
            if request.source_in_ms is not None
            else item.source.in_ms
        )
        new_out = (
            request.source_out_ms
            if request.source_out_ms is not None
            else item.source.out_ms
        )
        new_speed = request.speed if request.speed is not None else item.speed
        if "speed_curve" in request.model_fields_set:
            new_curve = (
                request.speed_curve.model_copy(deep=True)
                if request.speed_curve is not None
                else None
            )
        else:
            new_curve = item.speed_curve
        new_blend = (
            request.blend_mode
            if request.blend_mode is not None
            else item.blend_mode
        )
        if new_out <= new_in:
            raise EditingTimeRangeError("素材出点必须大于入点")
        if new_speed <= 0:
            raise EditingTimeRangeError("速度必须大于 0")

        asset = self._find_asset(loaded.document, item.source.asset_id)
        known_duration = asset_duration_ms(asset)
        if known_duration is not None:
            if new_in > known_duration:
                raise EditingSourceRangeError(
                    f"素材入点 {new_in}ms 超出素材时长 "
                    f"{known_duration}ms",
                    path=f"/tracks/{track.id}/items/{item.id}/source_in_ms",
                    current_revision=sequence.revision,
                    asset_id=asset.id,
                    asset_duration_ms=known_duration,
                    source_in_ms=new_in,
                    source_out_ms=new_out,
                )
            if new_out > known_duration:
                raise EditingSourceRangeError(
                    f"素材出点 {new_out}ms 超出素材时长 "
                    f"{known_duration}ms",
                    path=f"/tracks/{track.id}/items/{item.id}/source_out_ms",
                    current_revision=sequence.revision,
                    asset_id=asset.id,
                    asset_duration_ms=known_duration,
                    source_in_ms=new_in,
                    source_out_ms=new_out,
                )
        if request.shot_id is not None and not self._shot_exists(
            loaded.document, request.shot_id
        ):
            raise EditingNotFoundError("shot", request.shot_id)
        if request.beat_id is not None and not self._beat_exists(
            loaded.document, request.beat_id
        ):
            raise EditingNotFoundError("beat", request.beat_id)

        frame_ms = 1000 / sequence.format.fps
        old_duration = item_timeline_duration_ms(item)
        candidate = item.model_copy(deep=True)
        candidate.timeline_start_ms = new_start
        candidate.source.in_ms = new_in
        candidate.source.out_ms = new_out
        candidate.speed = new_speed
        candidate.speed_curve = new_curve
        candidate.blend_mode = new_blend
        if request.transform is not None:
            candidate.transform = request.transform.model_copy(deep=True)
        if "beat_id" in request.model_fields_set:
            candidate.beat_id = request.beat_id
        if request.fade_in_ms is not None:
            candidate.fade_in_ms = request.fade_in_ms
        if request.fade_out_ms is not None:
            candidate.fade_out_ms = request.fade_out_ms
        if "audio_envelope" in request.model_fields_set:
            candidate.audio_envelope = (
                [
                    point.model_copy(deep=True)
                    for point in request.audio_envelope
                ]
                if request.audio_envelope is not None
                else None
            )
        new_duration = item_timeline_duration_ms(candidate)
        candidate.transform = normalize_transform(
            candidate.transform, new_duration
        )
        if new_duration < frame_ms:
            raise EditingTimeRangeError("片段时长至少需要 1 帧")
        if new_duration != old_duration:
            # Implicit trims (source/speed edits) keep existing automation
            # valid. Explicit fade/envelope values still validate strictly and
            # return 422 when they do not fit.
            if request.fade_in_ms is None and request.fade_out_ms is None:
                candidate.fade_in_ms = min(candidate.fade_in_ms, new_duration)
                candidate.fade_out_ms = min(
                    candidate.fade_out_ms,
                    max(0, new_duration - candidate.fade_in_ms),
                )
            if "audio_envelope" not in request.model_fields_set:
                candidate.audio_envelope = trim_envelope(
                    candidate.audio_envelope, new_duration
                )
        ripple_shifts: list[tuple[Any, Any]] = []
        ripple_delta = new_duration - old_duration if request.ripple else 0
        if ripple_delta:
            self._ripple_shift_after(
                track,
                item,
                item_timeline_end_ms(item),
                ripple_delta,
                ripple_shifts,
            )
        self._assert_no_overlap(
            track,
            candidate,
            ignore_item_id=item.id,
            current_revision=sequence.revision,
        )

        updated: list[EditingItem] = [item]
        group_updates: list[tuple[Any, Any, ClipItem]] = []
        if request.linked and item.linked_group_id:
            group = self._find_group(sequence, item.linked_group_id)
            if len(group.item_ids) != 2:
                raise EditingLinkedGroupInvalidError("联动组必须恰好包含两个片段")
            start_delta = new_start - item.timeline_start_ms
            in_delta = new_in - item.source.in_ms
            out_delta = new_out - item.source.out_ms
            for other_id in group.item_ids:
                if other_id == item.id:
                    continue
                other_track, other_item = self._find_item(sequence, other_id)
                if other_item.kind != "clip" or item.kind != "clip":
                    raise EditingLinkedGroupInvalidError()
                if other_item.source.asset_id != item.source.asset_id:
                    raise EditingLinkedGroupInvalidError("联动组片段素材不一致")
                if other_track.state.locked:
                    raise EditingLinkedGroupInvalidError("联动组包含锁定轨道")
                other_candidate = other_item.model_copy(deep=True)
                other_candidate.timeline_start_ms = max(
                    0, other_item.timeline_start_ms + start_delta
                )
                other_candidate.source.in_ms = other_item.source.in_ms + in_delta
                other_candidate.source.out_ms = other_item.source.out_ms + out_delta
                other_candidate.speed = new_speed
                other_candidate.speed_curve = new_curve
                if other_candidate.source.in_ms < 0:
                    raise EditingSourceRangeError("联动片段素材入点不能为负")
                if other_candidate.source.out_ms <= other_candidate.source.in_ms:
                    raise EditingTimeRangeError("联动片段素材范围非法")
                if known_duration is not None and other_candidate.source.out_ms > known_duration:
                    raise EditingSourceRangeError(
                        f"联动片段素材出点 "
                        f"{other_candidate.source.out_ms}ms 超出素材时长 "
                        f"{known_duration}ms",
                        asset_id=asset.id,
                        asset_duration_ms=known_duration,
                        source_in_ms=other_candidate.source.in_ms,
                        source_out_ms=other_candidate.source.out_ms,
                    )
                other_duration = item_timeline_duration_ms(other_candidate)
                if other_duration < frame_ms:
                    raise EditingTimeRangeError("联动片段时长至少需要 1 帧")
                fit_audio_controls(other_candidate, other_duration)
                other_ripple_delta = (
                    other_duration - item_timeline_duration_ms(other_item)
                    if request.ripple
                    else 0
                )
                if other_ripple_delta and other_track.id != track.id:
                    self._ripple_shift_after(
                        other_track,
                        other_item,
                        item_timeline_end_ms(other_item),
                        other_ripple_delta,
                        ripple_shifts,
                    )
                try:
                    self._assert_no_overlap(
                        other_track,
                        other_candidate,
                        ignore_item_id=other_item.id,
                        current_revision=sequence.revision,
                    )
                except EditingItemOverlapError as exc:
                    raise self._linked_overlap_as_primary(
                        sequence, track, item, candidate, exc
                    ) from exc
                group_updates.append((other_track, other_item, other_candidate))

        now = utc_now_iso()
        item.timeline_start_ms = new_start
        item.source.in_ms = new_in
        item.source.out_ms = new_out
        item.speed = new_speed
        item.speed_curve = new_curve
        item.blend_mode = new_blend
        item.transform = candidate.transform
        # Candidate carries explicit edits plus implicit trims; copying it back
        # keeps fade/envelope values valid after a duration change.
        item.fade_in_ms = candidate.fade_in_ms
        item.fade_out_ms = candidate.fade_out_ms
        item.audio_envelope = candidate.audio_envelope
        if request.enabled is not None:
            item.enabled = request.enabled
        if request.shot_id is not None:
            item.shot_id = request.shot_id
        item.beat_id = candidate.beat_id
        if request.rationale is not None:
            item.provenance.rationale = request.rationale
        if request.deviation_reason is not None:
            item.provenance.deviation_reason = request.deviation_reason
        item.updated_at = now
        item.provenance.updated_by = current_actor()

        for other_track, other_item, other_candidate in group_updates:
            other_item.timeline_start_ms = other_candidate.timeline_start_ms
            other_item.source.in_ms = other_candidate.source.in_ms
            other_item.source.out_ms = other_candidate.source.out_ms
            other_item.speed = other_candidate.speed
            other_item.speed_curve = other_candidate.speed_curve
            other_item.fade_in_ms = other_candidate.fade_in_ms
            other_item.fade_out_ms = other_candidate.fade_out_ms
            other_item.audio_envelope = other_candidate.audio_envelope
            other_item.updated_at = now
            other_item.provenance.updated_by = current_actor()
            self._sort_track(other_track)
            updated.append(other_item)

        for _shift_track, shifted_item in ripple_shifts:
            shifted_item.updated_at = now
            shifted_item.provenance.updated_by = current_actor()
            updated.append(shifted_item)
        for shift_track, _shifted_item in ripple_shifts:
            self._sort_track(shift_track)
        self._sort_track(track)
        return self._finalize(
            loaded,
            sequence=sequence,
            bump_sequence=True,
            operation="update_item",
            summary=f"修改片段 {item.id}",
            idempotency_key=request.idempotency_key,
            updated_items=updated,
            change_extra={"item_id": item.id},
        )

    def update_clip(
        self, db, project, sequence_id, item_id, request: UpdateItemRequest
    ):
        return self.update_item(db, project, sequence_id, item_id, request)

    # --- Split -----------------------------------------------------------

    def split_item(
        self,
        db,
        project: Project,
        sequence_id: str,
        item_id: str,
        request: SplitClipRequest,
    ):
        with self.store.lock(project.id):
            loaded, sequence, replay = self._begin_write(
                db,
                project,
                sequence_id,
                expected_revision=request.expected_revision,
                idempotency_key=request.idempotency_key,
            )
            if replay:
                return self._replay_result(loaded, sequence)
            self._ensure_sequence_unlocked(sequence)
            track, item = self._find_item(sequence, item_id)
            self._ensure_track_unlocked(track)
            if item.kind == "text":
                return self._split_text_locked(
                    loaded, sequence, track, item, request.at_ms, request.idempotency_key
                )
            return self._split_clip_locked(
                loaded,
                sequence,
                track,
                item,
                request.at_ms,
                linked=request.linked,
                idempotency_key=request.idempotency_key,
            )

    def _split_text_locked(
        self, loaded, sequence, track, item: TextItem, at_ms: int, idempotency_key
    ):
        start = item.timeline_start_ms
        end = start + item.duration_ms
        if not (start < at_ms < end):
            raise EditingTimeRangeError("分割点必须严格位于片段内部")
        if at_ms - start < 1 or end - at_ms < 1:
            raise EditingTimeRangeError("分割点距离片段边缘不足 1 毫秒")
        left_duration = at_ms - start
        right_duration = end - at_ms
        now = utc_now_iso()
        right = TextItem(
            id=new_id("itm"),
            kind="text",
            name=item.name,
            timeline_start_ms=at_ms,
            duration_ms=right_duration,
            speed=item.speed,
            enabled=item.enabled,
            text=item.text.model_copy(deep=True),
            transform=slice_transform(
                item.transform, left_duration, right_duration
            ),
            linked_group_id=None,
            shot_id=None,
            beat_id=item.beat_id,
            effects=self._clone_effects(item.effects, target="text"),
            provenance=Provenance(created_by=current_actor()),
            created_at=now,
            updated_at=now,
        )
        item.duration_ms = left_duration
        item.transform = normalize_transform(item.transform, left_duration)
        item.updated_at = now
        item.provenance.updated_by = current_actor()
        track.items.append(right)
        self._sort_track(track)
        return self._finalize(
            loaded,
            sequence=sequence,
            bump_sequence=True,
            operation="split_item",
            summary=f"分割字幕 {item.id}",
            idempotency_key=idempotency_key,
            created_items=[right],
            updated_items=[item],
        )

    def _split_clip_locked(
        self,
        loaded,
        sequence,
        track,
        item: ClipItem,
        at_ms: int,
        *,
        linked: bool,
        idempotency_key: str | None,
    ):
        group = None
        if linked and item.linked_group_id:
            group = self._find_group(sequence, item.linked_group_id)
            if len(group.item_ids) != 2:
                raise EditingLinkedGroupInvalidError("联动组必须恰好包含两个片段")

        if group is None:
            self._reject_split_transition(sequence, [item.id])
            right = self._split_clip_member(sequence, track, item, at_ms, None)
            track.items.append(right)
            self._sort_track(track)
            return self._finalize(
                loaded,
                sequence=sequence,
                bump_sequence=True,
                operation="split_item",
                summary=f"分割片段 {item.id}",
                idempotency_key=idempotency_key,
                created_items=[right],
                updated_items=[item],
            )

        members = []
        for member_id in group.item_ids:
            member_track, member_item = self._find_item(sequence, member_id)
            self._ensure_track_unlocked(member_track)
            if member_item.kind != "clip":
                raise EditingLinkedGroupInvalidError()
            if member_item.source.asset_id != item.source.asset_id:
                raise EditingLinkedGroupInvalidError("联动组片段素材不一致")
            members.append((member_track, member_item))
        self._reject_split_transition(sequence, [member.id for _, member in members])

        new_group_id = new_id("lnk")
        rights = []
        lefts = []
        for member_track, member_item in members:
            right = self._split_clip_member(
                sequence, member_track, member_item, at_ms, new_group_id
            )
            member_track.items.append(right)
            self._sort_track(member_track)
            rights.append(right)
            lefts.append(member_item)
        sequence.linked_groups.append(
            LinkedGroup(
                id=new_group_id,
                type="av",
                item_ids=[right.id for right in rights],
                created_at=utc_now_iso(),
            )
        )
        primary = next(
            (right for right in rights if right.shot_id is not None), rights[0]
        )
        return self._finalize(
            loaded,
            sequence=sequence,
            bump_sequence=True,
            operation="split_item",
            summary=f"分割联动片段 {item.id}",
            idempotency_key=idempotency_key,
            created_items=[primary, *[right for right in rights if right is not primary]],
            updated_items=lefts,
        )

    def _split_clip_member(
        self,
        sequence,
        track,
        item: ClipItem,
        at_ms: int,
        new_group_id: str | None,
    ) -> ClipItem:
        start = item.timeline_start_ms
        duration = item_timeline_duration_ms(item)
        end = start + duration
        if not (start < at_ms < end):
            raise EditingTimeRangeError("分割点必须严格位于片段内部")
        fps = sequence.format.fps
        frame_start = round(start * fps / 1000)
        frame_at = round(at_ms * fps / 1000)
        frame_end = round(end * fps / 1000)
        if frame_at - frame_start < 1 or frame_end - frame_at < 1:
            raise EditingTimeRangeError("分割点距离片段边缘不足 1 帧")
        local_ms = at_ms - start
        source_split = round(source_position_ms(item, local_ms, duration))
        if not (item.source.in_ms < source_split < item.source.out_ms):
            raise EditingTimeRangeError("分割后的素材范围不合法")
        left_curve, right_curve = slice_speed_curve(
            item.speed_curve, local_ms / max(1, duration)
        )
        left_duration = at_ms - start
        right_duration = end - at_ms
        left_fades, right_fades = split_fades(
            item.fade_in_ms,
            item.fade_out_ms,
            left_duration_ms=left_duration,
            right_duration_ms=right_duration,
        )
        left_envelope, right_envelope = slice_envelope(
            item.audio_envelope,
            split_ms=local_ms,
            left_duration_ms=left_duration,
            right_duration_ms=right_duration,
            original_duration_ms=duration,
        )

        now = utc_now_iso()
        right = ClipItem(
            id=new_id("itm"),
            kind="clip",
            name=item.name,
            timeline_start_ms=at_ms,
            speed=item.speed,
            speed_curve=right_curve,
            blend_mode=item.blend_mode,
            enabled=item.enabled,
            source=ClipSource(
                asset_id=item.source.asset_id,
                in_ms=source_split,
                out_ms=item.source.out_ms,
            ),
            transform=slice_transform(
                item.transform, at_ms - start, end - at_ms
            ),
            linked_group_id=new_group_id,
            shot_id=item.shot_id if track.type == "video" else None,
            beat_id=item.beat_id,
            effects=self._clone_effects(item.effects, target=track.type),
            fade_in_ms=right_fades[0],
            fade_out_ms=right_fades[1],
            audio_envelope=right_envelope,
            provenance=Provenance(created_by=current_actor()),
            created_at=now,
            updated_at=now,
        )
        item.source.out_ms = source_split
        item.speed_curve = left_curve
        item.fade_in_ms = left_fades[0]
        item.fade_out_ms = left_fades[1]
        item.audio_envelope = left_envelope
        item.transform = normalize_transform(item.transform, at_ms - start)
        item.updated_at = now
        item.provenance.updated_by = current_actor()
        return right

    @staticmethod
    def _reject_split_transition(sequence, item_ids: list[str]) -> None:
        for transition in sequence.transitions:
            if transition.from_item_id in item_ids:
                raise EditingTransitionInvalidCutError(
                    "片段末尾有转场，先删除转场再分割"
                )

    def split_clip(
        self, db, project, sequence_id, item_id, request: SplitClipRequest
    ):
        return self.split_item(db, project, sequence_id, item_id, request)

    # --- Delete ----------------------------------------------------------

    def delete_item(
        self,
        db,
        project: Project,
        sequence_id: str,
        item_id: str,
        *,
        expected_revision: int,
        idempotency_key: str | None,
        mode: str = "lift",
        ripple_scope: str = "linked",
    ):
        with self.store.lock(project.id):
            loaded, sequence, replay = self._begin_write(
                db,
                project,
                sequence_id,
                expected_revision=expected_revision,
                idempotency_key=idempotency_key,
            )
            if replay:
                return self._replay_result(loaded, sequence)
            return self._delete_item_locked(
                loaded,
                sequence,
                item_id,
                mode=mode,
                ripple_scope=ripple_scope,
                idempotency_key=idempotency_key,
            )

    def _delete_item_locked(
        self, loaded, sequence, item_id, *, mode, ripple_scope, idempotency_key
    ):
        self._ensure_sequence_unlocked(sequence)
        primary_track, primary_item = self._find_item(sequence, item_id)
        self._ensure_track_unlocked(primary_track)

        group = None
        if primary_item.linked_group_id:
            try:
                group = self._find_group(sequence, primary_item.linked_group_id)
            except EditingNotFoundError:
                group = None
        affected: list[tuple[Any, Any]] = []
        if group is not None:
            for member_id in group.item_ids:
                affected.append(self._find_item(sequence, member_id))
        else:
            affected.append((primary_track, primary_item))
        for track, _ in affected:
            self._ensure_track_unlocked(track)

        deleted_ids = [item.id for _, item in affected]
        warnings: list[str] = []
        remaining_transitions = []
        for transition in sequence.transitions:
            if (
                transition.from_item_id in deleted_ids
                or transition.to_item_id in deleted_ids
            ):
                warnings.append(f"已删除引用片段的转场 {transition.id}")
            else:
                remaining_transitions.append(transition)
        sequence.transitions = remaining_transitions

        deleted_by_track: dict[str, list[Any]] = {}
        for track, item in affected:
            deleted_by_track.setdefault(track.id, []).append(item)
        primary_duration = item_timeline_duration_ms(primary_item)

        for track, item in affected:
            track.items = [entry for entry in track.items if entry.id != item.id]
        if group is not None:
            sequence.linked_groups = [
                entry for entry in sequence.linked_groups if entry.id != group.id
            ]

        if mode == "ripple":
            if ripple_scope == "track":
                scope_ids = {primary_track.id}
            elif ripple_scope == "all_tracks":
                scope_ids = {track.id for track in sequence.tracks}
            else:
                scope_ids = {track.id for track, _ in affected}
            for track in sequence.tracks:
                if track.id not in scope_ids:
                    continue
                deleted_items = deleted_by_track.get(track.id, [])
                shift = (
                    sum(item_timeline_duration_ms(item) for item in deleted_items)
                    if deleted_items
                    else primary_duration
                )
                cutoff = (
                    max(item_timeline_end_ms(item) for item in deleted_items)
                    if deleted_items
                    else item_timeline_end_ms(primary_item)
                )
                for entry in track.items:
                    if entry.timeline_start_ms >= cutoff:
                        entry.timeline_start_ms = max(
                            0, entry.timeline_start_ms - shift
                        )
                self._sort_track(track)

        return self._finalize(
            loaded,
            sequence=sequence,
            bump_sequence=True,
            operation="delete_item",
            summary=f"删除片段 {item_id}（{mode}）",
            idempotency_key=idempotency_key,
            deleted_item_ids=deleted_ids,
            warnings_extra=warnings,
            change_extra={"mode": mode, "ripple_scope": ripple_scope},
        )

    def delete_clip(
        self,
        db,
        project,
        sequence_id,
        item_id,
        *,
        expected_revision: int,
        idempotency_key: str | None,
        mode: str = "lift",
        ripple_scope: str = "linked",
    ):
        return self.delete_item(
            db,
            project,
            sequence_id,
            item_id,
            expected_revision=expected_revision,
            idempotency_key=idempotency_key,
            mode=mode,
            ripple_scope=ripple_scope,
        )

    # --- Batch edit ------------------------------------------------------

    def batch_move_items(
        self,
        db,
        project: Project,
        sequence_id: str,
        request: BatchMoveRequest,
    ):
        with self.store.lock(project.id):
            loaded, sequence, replay = self._begin_write(
                db,
                project,
                sequence_id,
                expected_revision=request.expected_revision,
                idempotency_key=request.idempotency_key,
            )
            if replay:
                return self._replay_result(loaded, sequence)
            self._ensure_sequence_unlocked(sequence)

            explicit: dict[str, int] = {}
            located: dict[str, tuple[Any, Any]] = {}
            for move in request.moves:
                if move.item_id in explicit:
                    raise EditingValidationError(["片段不能重复移动"])
                track, item = self._find_item(sequence, move.item_id)
                self._ensure_track_unlocked(track)
                explicit[move.item_id] = move.timeline_start_ms
                located[move.item_id] = (track, item)

            effective = dict(explicit)
            group_deltas: dict[str, int] = {}
            for item_id, new_start in explicit.items():
                track, item = located[item_id]
                if not item.linked_group_id:
                    continue
                delta = new_start - item.timeline_start_ms
                previous = group_deltas.get(item.linked_group_id)
                if previous is not None and previous != delta:
                    raise EditingLinkedGroupInvalidError("联动片段必须保持相同的移动量")
                group_deltas[item.linked_group_id] = delta
                group = self._find_group(sequence, item.linked_group_id)
                for member_id in group.item_ids:
                    if member_id in effective:
                        continue
                    member_track, member = self._find_item(sequence, member_id)
                    self._ensure_track_unlocked(member_track)
                    member_start = member.timeline_start_ms + delta
                    if member_start < 0:
                        raise EditingValidationError(["联动片段起点不能为负"])
                    effective[member_id] = member_start
                    located[member_id] = (member_track, member)

            affected_tracks = {track.id: track for track, _ in located.values()}
            for track in affected_tracks.values():
                intervals = []
                for item in track.items:
                    start = effective.get(item.id, item.timeline_start_ms)
                    intervals.append(
                        (start, start + item_timeline_duration_ms(item), item.id)
                    )
                intervals.sort(key=lambda entry: (entry[0], entry[2]))
                for previous, current in zip(intervals, intervals[1:]):
                    if current[0] < previous[1]:
                        raise EditingItemOverlapError(
                            path=(
                                f"/tracks/{track.id}/items/"
                                f"{current[2]}/timeline_start_ms"
                            ),
                            current_revision=sequence.revision,
                            track_id=track.id,
                            candidate_item_id=current[2],
                            conflict_item_id=previous[2],
                            candidate_start_ms=current[0],
                            candidate_end_ms=current[1],
                            conflict_start_ms=previous[0],
                            conflict_end_ms=previous[1],
                        )

            now = utc_now_iso()
            updated = []
            for item_id, new_start in effective.items():
                _track, item = located[item_id]
                if item.timeline_start_ms != new_start:
                    item.timeline_start_ms = new_start
                    item.updated_at = now
                    item.provenance.updated_by = current_actor()
                updated.append(item)
            for track in affected_tracks.values():
                self._sort_track(track)

            return self._finalize(
                loaded,
                sequence=sequence,
                bump_sequence=True,
                operation="batch_move_items",
                summary=f"移动 {len(updated)} 个片段",
                idempotency_key=request.idempotency_key,
                updated_items=updated,
                change_extra={"moved_count": len(updated)},
            )

    def batch_delete_items(
        self,
        db,
        project: Project,
        sequence_id: str,
        request: BatchDeleteRequest,
    ):
        with self.store.lock(project.id):
            loaded, sequence, replay = self._begin_write(
                db,
                project,
                sequence_id,
                expected_revision=request.expected_revision,
                idempotency_key=request.idempotency_key,
            )
            if replay:
                return self._replay_result(loaded, sequence)
            self._ensure_sequence_unlocked(sequence)

            if len(set(request.item_ids)) != len(request.item_ids):
                raise EditingValidationError(["片段不能重复删除"])

            affected: dict[str, tuple[Any, Any]] = {}
            for item_id in request.item_ids:
                track, item = self._find_item(sequence, item_id)
                self._ensure_track_unlocked(track)
                member_ids = [item.id]
                if item.linked_group_id:
                    try:
                        group = self._find_group(sequence, item.linked_group_id)
                    except EditingNotFoundError:
                        group = None
                    if group is not None:
                        member_ids = list(group.item_ids)
                for member_id in member_ids:
                    member_track, member = self._find_item(sequence, member_id)
                    self._ensure_track_unlocked(member_track)
                    affected[member_id] = (member_track, member)

            deleted_ids = list(affected)
            warnings: list[str] = []
            remaining_transitions = []
            for transition in sequence.transitions:
                if (
                    transition.from_item_id in affected
                    or transition.to_item_id in affected
                ):
                    warnings.append(f"已删除引用片段的转场 {transition.id}")
                else:
                    remaining_transitions.append(transition)
            sequence.transitions = remaining_transitions

            deleted_by_track: dict[str, list[Any]] = {}
            group_ids: set[str] = set()
            for track, item in affected.values():
                deleted_by_track.setdefault(track.id, []).append(item)
                if item.linked_group_id:
                    group_ids.add(item.linked_group_id)
            for track, item in affected.values():
                track.items = [entry for entry in track.items if entry.id != item.id]
            if group_ids:
                sequence.linked_groups = [
                    entry
                    for entry in sequence.linked_groups
                    if entry.id not in group_ids
                ]

            now = utc_now_iso()
            shifted = []
            if request.mode == "ripple":
                if request.ripple_scope == "all_tracks":
                    scope_ids = {track.id for track in sequence.tracks}
                else:
                    scope_ids = set(deleted_by_track)
                for track in sequence.tracks:
                    if track.id not in scope_ids:
                        continue
                    deleted = deleted_by_track.get(track.id, [])
                    if not deleted:
                        continue
                    for entry in track.items:
                        shift = sum(
                            item_timeline_duration_ms(item)
                            for item in deleted
                            if item_timeline_end_ms(item) <= entry.timeline_start_ms
                        )
                        if not shift:
                            continue
                        entry.timeline_start_ms = max(
                            0, entry.timeline_start_ms - shift
                        )
                        entry.updated_at = now
                        entry.provenance.updated_by = current_actor()
                        shifted.append(entry)
                    self._sort_track(track)

            return self._finalize(
                loaded,
                sequence=sequence,
                bump_sequence=True,
                operation="batch_delete_items",
                summary=f"批量删除 {len(deleted_ids)} 个片段（{request.mode}）",
                idempotency_key=request.idempotency_key,
                deleted_item_ids=deleted_ids,
                updated_items=shifted,
                warnings_extra=warnings,
                change_extra={
                    "mode": request.mode,
                    "ripple_scope": request.ripple_scope,
                    "deleted_count": len(deleted_ids),
                },
            )

    # --- Tracks / linked groups -----------------------------------------

    def update_track(
        self,
        db,
        project: Project,
        sequence_id: str,
        track_id: str,
        request: UpdateTrackRequest,
    ):
        with self.store.lock(project.id):
            loaded, sequence, replay = self._begin_write(
                db,
                project,
                sequence_id,
                expected_revision=request.expected_revision,
                idempotency_key=request.idempotency_key,
            )
            if replay:
                return self._replay_result(loaded, sequence)
            return self._apply_update_track(loaded, sequence, track_id, request)

    def _apply_update_track(
        self,
        loaded,
        sequence,
        track_id: str,
        request: UpdateTrackRequest,
    ):
        self._ensure_sequence_unlocked(sequence)
        track = self._find_track(sequence, track_id)
        track.state = request.state.model_copy(deep=True)
        return self._finalize(
            loaded,
            sequence=sequence,
            bump_sequence=True,
            operation="update_track",
            summary=f"更新轨道 {track.id} 状态",
            idempotency_key=request.idempotency_key,
            change_extra={"track_id": track.id},
        )

    def link_group(
        self,
        db,
        project: Project,
        sequence_id: str,
        request: LinkGroupRequest,
    ):
        with self.store.lock(project.id):
            loaded, sequence, replay = self._begin_write(
                db,
                project,
                sequence_id,
                expected_revision=request.expected_revision,
                idempotency_key=request.idempotency_key,
            )
            if replay:
                return self._replay_result(loaded, sequence)
            return self._apply_link_group(loaded, sequence, request)

    def _apply_link_group(
        self, loaded, sequence, request: LinkGroupRequest
    ):
        self._ensure_sequence_unlocked(sequence)
        located = [self._find_item(sequence, item_id) for item_id in request.item_ids]
        for track, item in located:
            self._ensure_track_unlocked(track)
            if item.linked_group_id is not None:
                raise EditingLinkedGroupInvalidError("片段已经在联动组里")
            if item.kind != "clip":
                raise EditingLinkedGroupInvalidError("联动组只能包含视频片段")
        videos = [(track, item) for track, item in located if track.type == "video"]
        audios = [(track, item) for track, item in located if track.type == "audio"]
        if len(videos) != 1 or len(audios) != 1:
            raise EditingLinkedGroupInvalidError(
                "联动组必须包含一个视频片段和一个音频片段"
            )
        video_item = videos[0][1]
        audio_item = audios[0][1]
        if video_item.source.asset_id != audio_item.source.asset_id:
            raise EditingLinkedGroupInvalidError("联动组片段必须来自同一素材")
        if (
            video_item.source.in_ms != audio_item.source.in_ms
            or video_item.source.out_ms != audio_item.source.out_ms
        ):
            raise EditingLinkedGroupInvalidError("联动组片段必须使用同一素材区间")
        group_id = new_id("lnk")
        video_item.linked_group_id = group_id
        audio_item.linked_group_id = group_id
        sequence.linked_groups.append(
            LinkedGroup(
                id=group_id,
                type="av",
                item_ids=[video_item.id, audio_item.id],
                created_at=utc_now_iso(),
            )
        )
        return self._finalize(
            loaded,
            sequence=sequence,
            bump_sequence=True,
            operation="link_group",
            summary=f"建立联动组 {group_id}",
            idempotency_key=request.idempotency_key,
            updated_items=[video_item, audio_item],
            change_extra={"linked_group_id": group_id},
        )

    def unlink_group(
        self,
        db,
        project: Project,
        sequence_id: str,
        group_id: str,
        *,
        expected_revision: int,
        idempotency_key: str | None,
    ):
        with self.store.lock(project.id):
            loaded, sequence, replay = self._begin_write(
                db,
                project,
                sequence_id,
                expected_revision=expected_revision,
                idempotency_key=idempotency_key,
            )
            if replay:
                return self._replay_result(loaded, sequence)
            return self._apply_unlink_group(
                loaded, sequence, group_id, idempotency_key
            )

    def _apply_unlink_group(
        self,
        loaded,
        sequence,
        group_id: str,
        idempotency_key: str | None = None,
    ):
        self._ensure_sequence_unlocked(sequence)
        group = self._find_group(sequence, group_id)
        updated = []
        for item_id in group.item_ids:
            track, item = self._find_item(sequence, item_id)
            self._ensure_track_unlocked(track)
            item.linked_group_id = None
            item.updated_at = utc_now_iso()
            updated.append(item)
        sequence.linked_groups = [
            entry for entry in sequence.linked_groups if entry.id != group_id
        ]
        return self._finalize(
            loaded,
            sequence=sequence,
            bump_sequence=True,
            operation="unlink_group",
            summary=f"解除联动组 {group_id}",
            idempotency_key=idempotency_key,
            updated_items=updated,
            change_extra={"linked_group_id": group_id},
        )

    # --- Effects ---------------------------------------------------------

    def effect_catalog(self) -> dict[str, Any]:
        return catalog_payload()

    def _find_effect(self, item: EditingItem, effect_id: str) -> EffectInstance:
        effect = next(
            (entry for entry in item.effects if entry.id == effect_id), None
        )
        if effect is None:
            raise EditingNotFoundError("effect", effect_id)
        return effect

    def add_effect(
        self,
        db,
        project: Project,
        sequence_id: str,
        item_id: str,
        request: AddEffectRequest,
    ):
        with self.store.lock(project.id):
            loaded, sequence, replay = self._begin_write(
                db,
                project,
                sequence_id,
                expected_revision=request.expected_revision,
                idempotency_key=request.idempotency_key,
            )
            if replay:
                return self._replay_result(loaded, sequence)
            return self._apply_add_effect(loaded, sequence, item_id, request)

    def _apply_add_effect(
        self, loaded, sequence, item_id: str, request: AddEffectRequest
    ):
        self._ensure_sequence_unlocked(sequence)
        track, item = self._find_item(sequence, item_id)
        self._ensure_track_unlocked(track)
        spec = get_effect_spec(request.type)
        if spec is None:
            raise EditingEffectUnsupportedError(request.type)
        if contains_keyframes(request.params):
            raise EditingKeyframesNotSupportedError()
        params = default_params(request.type)
        params.update(request.params)
        effect = EffectInstance(
            id=new_id("fx"),
            type=request.type,
            enabled=True,
            params=params,
        )
        issues = validate_effect_instance(
            effect,
            target=target_kind_for(track.type, item.kind),
            specs={request.type: spec},
        )
        if issues:
            raise EditingValidationError(issues)
        item.effects.append(effect)
        return self._finalize(
            loaded,
            sequence=sequence,
            bump_sequence=True,
            operation="add_effect",
            summary=f"给 {item.id} 添加效果 {effect.type}",
            idempotency_key=request.idempotency_key,
            updated_items=[item],
            change_extra={"effect_id": effect.id, "item_id": item.id},
        )

    def update_effect(
        self,
        db,
        project: Project,
        sequence_id: str,
        item_id: str,
        effect_id: str,
        request: UpdateEffectRequest,
    ):
        with self.store.lock(project.id):
            loaded, sequence, replay = self._begin_write(
                db,
                project,
                sequence_id,
                expected_revision=request.expected_revision,
                idempotency_key=request.idempotency_key,
            )
            if replay:
                return self._replay_result(loaded, sequence)
            return self._apply_update_effect(
                loaded, sequence, item_id, effect_id, request
            )

    def _apply_update_effect(
        self,
        loaded,
        sequence,
        item_id: str,
        effect_id: str,
        request: UpdateEffectRequest,
    ):
        self._ensure_sequence_unlocked(sequence)
        track, item = self._find_item(sequence, item_id)
        self._ensure_track_unlocked(track)
        effect = self._find_effect(item, effect_id)
        if request.params is not None:
            if contains_keyframes(request.params):
                raise EditingKeyframesNotSupportedError()
            effect.params.update(request.params)
        if request.enabled is not None:
            effect.enabled = request.enabled
        issues = validate_effect_instance(
            effect, target=target_kind_for(track.type, item.kind)
        )
        if issues:
            raise EditingValidationError(issues)
        return self._finalize(
            loaded,
            sequence=sequence,
            bump_sequence=True,
            operation="update_effect",
            summary=f"修改效果 {effect.id}",
            idempotency_key=request.idempotency_key,
            updated_items=[item],
            change_extra={"effect_id": effect.id, "item_id": item.id},
        )

    def remove_effect(
        self,
        db,
        project,
        sequence_id: str,
        item_id: str,
        effect_id: str,
        *,
        expected_revision: int,
        idempotency_key: str | None,
    ):
        with self.store.lock(project.id):
            loaded, sequence, replay = self._begin_write(
                db,
                project,
                sequence_id,
                expected_revision=expected_revision,
                idempotency_key=idempotency_key,
            )
            if replay:
                return self._replay_result(loaded, sequence)
            return self._apply_remove_effect(
                loaded, sequence, item_id, effect_id, idempotency_key
            )

    def _apply_remove_effect(
        self,
        loaded,
        sequence,
        item_id: str,
        effect_id: str,
        idempotency_key: str | None = None,
    ):
        self._ensure_sequence_unlocked(sequence)
        track, item = self._find_item(sequence, item_id)
        self._ensure_track_unlocked(track)
        self._find_effect(item, effect_id)
        item.effects = [entry for entry in item.effects if entry.id != effect_id]
        return self._finalize(
            loaded,
            sequence=sequence,
            bump_sequence=True,
            operation="remove_effect",
            summary=f"删除效果 {effect_id}",
            idempotency_key=idempotency_key,
            updated_items=[item],
            change_extra={"effect_id": effect_id, "item_id": item.id},
        )

    # --- Transitions -----------------------------------------------------

    def _check_transition(
        self,
        document,
        sequence,
        track,
        from_item,
        to_item,
        transition_type: str,
        duration_ms: int,
        alignment: str,
        params: dict[str, Any] | None = None,
        *,
        ignore_id: str | None = None,
    ) -> dict[str, Any]:
        if from_item.kind != "clip" or to_item.kind != "clip":
            raise EditingTransitionInvalidCutError("转场两端必须是片段")
        if item_timeline_end_ms(from_item) != to_item.timeline_start_ms:
            raise EditingTransitionInvalidCutError(
                f"转场两端必须首尾相接：{from_item.id} 结束于 "
                f"{item_timeline_end_ms(from_item)}ms，{to_item.id} 起始于 "
                f"{to_item.timeline_start_ms}ms"
            )
        if track.type == "subtitle":
            raise EditingTransitionInvalidCutError("字幕轨不支持转场")
        spec = get_spec(transition_type)
        if spec is None:
            raise EditingTransitionInvalidCutError(
                f"不支持的转场类型：{transition_type}"
            )
        if track.type not in spec["track_types"]:
            raise EditingTransitionInvalidCutError(
                f"转场 {spec['label']} 不能用在 {track.type} 轨"
            )
        if alignment not in spec["alignments"]:
            raise EditingTransitionInvalidCutError("转场对齐方式不合法")
        duration_issues = validate_transition_duration(
            transition_type, duration_ms
        )
        if duration_issues:
            raise EditingTransitionInvalidCutError(duration_issues[0])
        normalized = normalize_transition_params(transition_type, params)
        param_issues = validate_transition_params(transition_type, normalized)
        if param_issues:
            raise EditingValidationError(param_issues)
        for existing in sequence.transitions:
            if existing.id == ignore_id:
                continue
            if (
                existing.from_item_id == from_item.id
                and existing.to_item_id == to_item.id
            ):
                raise EditingTransitionInvalidCutError("同一对切点只能有一个转场")
        if duration_ms > item_timeline_duration_ms(from_item) or duration_ms > item_timeline_duration_ms(to_item):
            raise EditingTransitionInvalidCutError("转场时长不能超过相邻片段时长")
        return normalized

    def _transition_targets(self, sequence, track_id, from_id, to_id):
        from_track, from_item = self._find_item(sequence, from_id)
        to_track, to_item = self._find_item(sequence, to_id)
        if from_track.id != to_track.id:
            raise EditingTransitionInvalidCutError("转场两端必须在同一轨道")
        if track_id:
            track = self._find_track(sequence, track_id)
            if from_track.id != track.id:
                raise EditingTransitionInvalidCutError("转场两端必须在同一轨道")
        else:
            # track_id may be omitted when the two items already pin one track.
            track = from_track
        return track, from_item, to_item

    def add_transition(
        self,
        db,
        project: Project,
        sequence_id: str,
        request: AddTransitionRequest,
    ):
        with self.store.lock(project.id):
            loaded, sequence, replay = self._begin_write(
                db,
                project,
                sequence_id,
                expected_revision=request.expected_revision,
                idempotency_key=request.idempotency_key,
            )
            if replay:
                return self._replay_result(loaded, sequence)
            return self._apply_add_transition(loaded, sequence, request)

    def _apply_add_transition(
        self, loaded, sequence, request: AddTransitionRequest
    ):
        self._ensure_sequence_unlocked(sequence)
        track, from_item, to_item = self._transition_targets(
            sequence, request.track_id, request.from_item_id, request.to_item_id
        )
        self._ensure_track_unlocked(track)
        transition_type = request.type or default_type_for_track(track.type)
        spec = get_spec(transition_type)
        if spec is None:
            raise EditingTransitionInvalidCutError(
                f"不支持的转场类型：{transition_type}"
            )
        duration_ms = (
            request.duration_ms
            if request.duration_ms is not None
            else spec["default_duration_ms"]
        )
        alignment = request.alignment or spec["default_alignment"]
        params = self._check_transition(
            loaded.document,
            sequence,
            track,
            from_item,
            to_item,
            transition_type,
            duration_ms,
            alignment,
            request.params,
        )
        transition = Transition(
            id=new_id("trn"),
            track_id=track.id,
            from_item_id=from_item.id,
            to_item_id=to_item.id,
            type=transition_type,
            duration_ms=duration_ms,
            alignment=alignment,
            params=params,
            created_at=utc_now_iso(),
        )
        sequence.transitions.append(transition)
        return self._finalize(
            loaded,
            sequence=sequence,
            bump_sequence=True,
            operation="add_transition",
            summary=f"添加转场 {transition.id}",
            idempotency_key=request.idempotency_key,
            change_extra={"transition_id": transition.id},
        )

    def update_transition(
        self,
        db,
        project: Project,
        sequence_id: str,
        transition_id: str,
        request: UpdateTransitionRequest,
    ):
        with self.store.lock(project.id):
            loaded, sequence, replay = self._begin_write(
                db,
                project,
                sequence_id,
                expected_revision=request.expected_revision,
                idempotency_key=request.idempotency_key,
            )
            if replay:
                return self._replay_result(loaded, sequence)
            return self._apply_update_transition(
                loaded, sequence, transition_id, request
            )

    def _apply_update_transition(
        self,
        loaded,
        sequence,
        transition_id: str,
        request: UpdateTransitionRequest,
    ):
        self._ensure_sequence_unlocked(sequence)
        transition = next(
            (
                entry
                for entry in sequence.transitions
                if entry.id == transition_id
            ),
            None,
        )
        if transition is None:
            raise EditingNotFoundError("transition", transition_id)
        track, from_item, to_item = self._transition_targets(
            sequence,
            transition.track_id,
            transition.from_item_id,
            transition.to_item_id,
        )
        self._ensure_track_unlocked(track)
        transition_type = request.type or transition.type
        duration = request.duration_ms or transition.duration_ms
        alignment = request.alignment or transition.alignment
        if (
            request.type is not None
            and request.type != transition.type
            and request.params is None
        ):
            params_source = None
        else:
            params_source = (
                request.params
                if request.params is not None
                else transition.params
            )
        params = self._check_transition(
            loaded.document,
            sequence,
            track,
            from_item,
            to_item,
            transition_type,
            duration,
            alignment,
            params_source,
            ignore_id=transition.id,
        )
        transition.type = transition_type
        transition.duration_ms = duration
        transition.alignment = alignment
        transition.params = params
        return self._finalize(
            loaded,
            sequence=sequence,
            bump_sequence=True,
            operation="update_transition",
            summary=f"修改转场 {transition.id}",
            idempotency_key=request.idempotency_key,
            change_extra={"transition_id": transition.id},
        )

    def remove_transition(
        self,
        db,
        project,
        sequence_id: str,
        transition_id: str,
        *,
        expected_revision: int,
        idempotency_key: str | None,
    ):
        with self.store.lock(project.id):
            loaded, sequence, replay = self._begin_write(
                db,
                project,
                sequence_id,
                expected_revision=expected_revision,
                idempotency_key=idempotency_key,
            )
            if replay:
                return self._replay_result(loaded, sequence)
            return self._apply_remove_transition(
                loaded, sequence, transition_id, idempotency_key
            )

    def _apply_remove_transition(
        self,
        loaded,
        sequence,
        transition_id: str,
        idempotency_key: str | None = None,
    ):
        self._ensure_sequence_unlocked(sequence)
        if not any(
            entry.id == transition_id for entry in sequence.transitions
        ):
            raise EditingNotFoundError("transition", transition_id)
        sequence.transitions = [
            entry
            for entry in sequence.transitions
            if entry.id != transition_id
        ]
        return self._finalize(
            loaded,
            sequence=sequence,
            bump_sequence=True,
            operation="remove_transition",
            summary=f"删除转场 {transition_id}",
            idempotency_key=idempotency_key,
            change_extra={"transition_id": transition_id},
        )

    # --- Markers ---------------------------------------------------------

    def add_marker(
        self,
        db,
        project: Project,
        sequence_id: str,
        request: AddMarkerRequest,
    ):
        with self.store.lock(project.id):
            loaded, sequence, replay = self._begin_write(
                db,
                project,
                sequence_id,
                expected_revision=request.expected_revision,
                idempotency_key=request.idempotency_key,
            )
            if replay:
                return self._replay_result(loaded, sequence)
            self._ensure_sequence_unlocked(sequence)
            marker = Marker(
                id=new_id("mkr"),
                time_ms=request.time_ms,
                name=request.name,
                color=request.color,
                note=request.note,
                item_id=request.item_id,
                created_at=utc_now_iso(),
            )
            sequence.markers.append(marker)
            return self._finalize(
                loaded,
                sequence=sequence,
                bump_sequence=True,
                operation="add_marker",
                summary=f"添加标记 {marker.id}",
                idempotency_key=request.idempotency_key,
                change_extra={"marker_id": marker.id},
            )

    def update_marker(
        self,
        db,
        project: Project,
        sequence_id: str,
        marker_id: str,
        request: UpdateMarkerRequest,
    ):
        with self.store.lock(project.id):
            loaded, sequence, replay = self._begin_write(
                db,
                project,
                sequence_id,
                expected_revision=request.expected_revision,
                idempotency_key=request.idempotency_key,
            )
            if replay:
                return self._replay_result(loaded, sequence)
            self._ensure_sequence_unlocked(sequence)
            marker = next(
                (entry for entry in sequence.markers if entry.id == marker_id), None
            )
            if marker is None:
                raise EditingNotFoundError("marker", marker_id)
            if request.time_ms is not None:
                marker.time_ms = request.time_ms
            if request.name is not None:
                marker.name = request.name
            if request.color is not None:
                marker.color = request.color
            if request.note is not None:
                marker.note = request.note
            if request.item_id is not None:
                marker.item_id = request.item_id
            return self._finalize(
                loaded,
                sequence=sequence,
                bump_sequence=True,
                operation="update_marker",
                summary=f"修改标记 {marker_id}",
                idempotency_key=request.idempotency_key,
                change_extra={"marker_id": marker_id},
            )

    def remove_marker(
        self,
        db,
        project,
        sequence_id: str,
        marker_id: str,
        *,
        expected_revision: int,
        idempotency_key: str | None,
    ):
        with self.store.lock(project.id):
            loaded, sequence, replay = self._begin_write(
                db,
                project,
                sequence_id,
                expected_revision=expected_revision,
                idempotency_key=idempotency_key,
            )
            if replay:
                return self._replay_result(loaded, sequence)
            self._ensure_sequence_unlocked(sequence)
            if not any(entry.id == marker_id for entry in sequence.markers):
                raise EditingNotFoundError("marker", marker_id)
            sequence.markers = [
                entry for entry in sequence.markers if entry.id != marker_id
            ]
            return self._finalize(
                loaded,
                sequence=sequence,
                bump_sequence=True,
                operation="remove_marker",
                summary=f"删除标记 {marker_id}",
                idempotency_key=idempotency_key,
                change_extra={"marker_id": marker_id},
            )

    def validate_sequence(self, db, project: Project, sequence_id: str) -> dict[str, Any]:
        from app.editing.validation import collect_warnings, validate_document
        from app.core.exceptions import EditingValidationError

        loaded = self.ensure_document(db, project)
        self._find_sequence(loaded.document, sequence_id)
        try:
            warnings = validate_document(
                loaded.document,
                storage=self.storage,
                expected_project_id=project.id,
            )
            return {"valid": True, "issues": [], "warnings": warnings}
        except EditingValidationError as exc:
            return {
                "valid": False,
                "issues": exc.issues,
                "warnings": collect_warnings(loaded.document, storage=self.storage),
            }

    # --- Source helpers --------------------------------------------------

    def _resolve_source_range(
        self,
        asset,
        source_in: int | None,
        source_out: int | None,
        track_id: str,
        revision: int,
    ) -> tuple[int, int]:
        known = asset_duration_ms(asset)
        in_ms = source_in if source_in is not None else 0
        if known is not None and in_ms > known:
            raise EditingSourceRangeError(
                f"素材入点 {in_ms}ms 超出素材时长 {known}ms",
                path=f"/tracks/{track_id}/items/source_in_ms",
                current_revision=revision,
                asset_id=asset.id,
                asset_duration_ms=known,
                source_in_ms=in_ms,
                source_out_ms=source_out,
            )
        if source_out is not None:
            out_ms = source_out
            if known is not None and out_ms > known:
                raise EditingSourceRangeError(
                    f"素材出点 {out_ms}ms 超出素材时长 {known}ms",
                    path=f"/tracks/{track_id}/items/source_out_ms",
                    current_revision=revision,
                    asset_id=asset.id,
                    asset_duration_ms=known,
                    source_in_ms=in_ms,
                    source_out_ms=out_ms,
                )
        elif known is not None:
            out_ms = known
        else:
            out_ms = in_ms + 5000
        if out_ms <= in_ms:
            raise EditingTimeRangeError("素材出点必须大于入点")
        return in_ms, out_ms
