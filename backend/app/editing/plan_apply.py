"""Atomic timeline build from a fully resolved editing plan.

The applier works on one candidate document, validates it once and writes once.
It never calls public mutation methods that would lock/finalize per item, which
is what makes a 30- or 150-shot first cut a single revision and a single undo.

The director-plan compiler lives above this module; it produces
``PlanApplyRequest`` and owns semantic mapping (media ids, transitions, styles).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.core.exceptions import (
    EditingError,
    EditingNotFoundError,
    EditingSourceRangeError,
    EditingTimeRangeError,
    EditingValidationError,
)
from app.editing.animation import normalize_transform
from app.editing.core import MutationResult, asset_duration_ms, current_actor
from app.editing.ids import new_id
from app.editing.mutation_core import MutationCore
from app.editing.schema import (
    ArtTextContent,
    ClipItem,
    ClipSource,
    EditingItem,
    ItemTransform,
    LinkedGroup,
    OverlayItem,
    Provenance,
    TextItem,
    TextItemText,
    Transition,
    item_timeline_duration_ms,
)
from app.editing.text_layout import (
    default_item_transform,
    normalize_style_position,
)
from app.editing.time import utc_now_iso
from app.models.project import Project
from app.schemas.plan import (
    PlanApplyRequest,
    PlanClipSpec,
    PlanDirectorBinding,
    PlanOverlaySpec,
    PlanTextSpec,
)


@dataclass
class PlanApplyBuffer:
    created_items: list[EditingItem] = field(default_factory=list)
    updated_items: list[EditingItem] = field(default_factory=list)
    deleted_item_ids: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    local_ids: dict[str, str] = field(default_factory=dict)


class PlanApplyMixin:
    def apply_plan(
        self,
        db,
        project: Project,
        request: PlanApplyRequest,
    ):
        with self.store.lock(project.id):
            loaded, replay = self._begin_any_write(
                db, project, idempotency_key=request.idempotency_key
            )
            sequence = self._plan_sequence(loaded.document, request.sequence_id)
            if replay:
                return self._replay_result(loaded, sequence)
            if sequence.revision != request.expected_revision:
                self._raise_conflict(
                    loaded,
                    expected=request.expected_revision,
                    current=sequence.revision,
                    sequence_id=sequence.id,
                )

            if request.dry_run:
                candidate = loaded.document.model_copy(deep=True)
                candidate_sequence = self._plan_sequence(
                    candidate, request.sequence_id
                )
                issues: list[str] = []
                warnings: list[str] = []
                try:
                    self._build_plan(candidate, candidate_sequence, request)
                    warnings = self._validate_plan_candidate(candidate)
                except EditingValidationError as exc:
                    issues = list(exc.issues)
                except EditingError as exc:
                    issues = [exc.message]
                return _plan_result(
                    loaded.document,
                    sequence=None,
                    warnings=warnings,
                    payload={
                        "dry_run": True,
                        "valid": not issues,
                        "issues": issues,
                        "mode": request.mode,
                    },
                )

            self._ensure_sequence_unlocked(sequence)
            core = MutationCore(
                self,
                loaded.document,
                actor=current_actor(),
                compute_diff=False,
            )
            outcome = core.apply_plan(sequence.id, request)
            return self._finalize(
                loaded,
                sequence=sequence,
                bump_sequence=True,
                operation="apply_plan",
                summary=(
                    f"应用剪辑方案（{request.mode}，"
                    f"{len(outcome.created_items)} 个片段）"
                ),
                idempotency_key=request.idempotency_key,
                created_items=outcome.created_items,
                updated_items=outcome.updated_items,
                deleted_item_ids=outcome.deleted_item_ids,
                warnings_extra=outcome.warnings,
                change_extra={
                    "mode": request.mode,
                    "created_count": len(outcome.created_items),
                    "deleted_count": len(outcome.deleted_item_ids),
                },
                payload={
                    "created_item_ids": [
                        item.id for item in outcome.created_items
                    ]
                },
            )

    # --- Build -----------------------------------------------------------

    def _plan_sequence(self, document, sequence_id: str | None):
        if sequence_id is not None:
            return self._find_sequence(document, sequence_id)
        if not document.sequences:
            raise EditingValidationError(["工程至少需要一条序列"])
        return document.sequences[0]

    def _build_plan(
        self,
        document,
        sequence,
        request: PlanApplyRequest,
    ) -> PlanApplyBuffer:
        self._ensure_sequence_unlocked(sequence)
        buffer = PlanApplyBuffer()

        if request.mode == "replace":
            preserved = set(request.preserve_item_ids)
            unlinked = 0
            for track in sequence.tracks:
                kept = [item for item in track.items if item.id in preserved]
                buffer.deleted_item_ids.extend(
                    item.id for item in track.items if item.id not in preserved
                )
                for item in kept:
                    if item.linked_group_id is not None:
                        item.linked_group_id = None
                        unlinked += 1
                track.items = kept
            if unlinked:
                buffer.warnings.append(
                    f"replace 保留了 {unlinked} 个联动片段，已解除其联动组"
                )
            sequence.transitions = []
            sequence.linked_groups = []
        elif request.mode not in {"append", "merge"}:
            raise EditingValidationError([f"不支持的 plan mode：{request.mode}"])

        track_map = self._resolve_plan_tracks(sequence, request)
        now = utc_now_iso()

        for spec in request.clips:
            item = self._build_clip(document, sequence, track_map, spec, now)
            buffer.created_items.append(item)
            buffer.local_ids[spec.local_id] = item.id

        for spec in request.texts:
            item = self._build_text(document, sequence, track_map, spec, now)
            buffer.created_items.append(item)
            buffer.local_ids[spec.local_id] = item.id

        for spec in request.overlays:
            item = self._build_overlay(document, sequence, track_map, spec, now)
            buffer.created_items.append(item)
            buffer.local_ids[spec.local_id] = item.id

        self._build_transitions(document, sequence, request, buffer)
        self._build_linked_groups(sequence, request, buffer)
        if request.director_binding is not None:
            binding = self._resolve_plan_binding(
                request.director_binding, buffer, sequence
            )
            document.extensions["director"] = self._normalize_director_binding(
                document, binding
            )
        return buffer

    def _resolve_plan_tracks(self, sequence, request: PlanApplyRequest):
        track_map = {}
        for spec in request.tracks:
            if spec.track_id is not None:
                track = self._find_track(sequence, spec.track_id)
                if track.type != spec.type:
                    raise EditingValidationError(
                        [
                            f"轨道 {spec.track_id} 类型是 {track.type}，"
                            f"与 plan 的 {spec.type} 不一致"
                        ]
                    )
            else:
                track = self._create_track(
                    sequence,
                    spec.type,
                    name=spec.name,
                    index=spec.index,
                )
            track_map[spec.key] = track
        return track_map

    def _track_for(self, track_map, key: str):
        track = track_map.get(key)
        if track is None:
            raise EditingValidationError([f"plan 引用了未定义的轨道：{key}"])
        return track

    def _build_clip(self, document, sequence, track_map, spec: PlanClipSpec, now: str):
        track = self._track_for(track_map, spec.track)
        if track.type not in {"video", "audio"}:
            raise EditingValidationError(["视频/音频片段只能放在视频轨或音频轨"])
        asset = self._find_asset(document, spec.asset_id)
        if asset.type == "art_text":
            raise EditingValidationError(["艺术字只能作为叠加片段使用"])
        if track.type == "audio" and asset.type not in {"audio", "video"}:
            raise EditingValidationError(["音频轨只能使用音频素材或视频素材的音轨"])
        if track.type == "video" and asset.type not in {"video", "image"}:
            raise EditingValidationError(["视频轨只能使用视频或图片素材"])
        if track.type != "audio" and (
            spec.fade_in_ms or spec.fade_out_ms or spec.audio_envelope is not None
        ):
            raise EditingValidationError(["淡入淡出/音量包络只能用于音频片段"])

        known = asset_duration_ms(asset)
        if known is not None:
            if spec.source_in_ms > known:
                raise EditingSourceRangeError(
                    "素材入点超出素材时长",
                    path=f"/tracks/{track.id}/items/source_in_ms",
                    current_revision=sequence.revision,
                )
            if spec.source_out_ms > known:
                raise EditingSourceRangeError(
                    "素材出点超出素材时长",
                    path=f"/tracks/{track.id}/items/source_out_ms",
                    current_revision=sequence.revision,
                )
        if spec.source_out_ms <= spec.source_in_ms:
            raise EditingTimeRangeError("素材出点必须大于入点")

        item = ClipItem(
            id=new_id("itm"),
            kind="clip",
            name=spec.name,
            timeline_start_ms=spec.timeline_start_ms,
            speed=spec.speed,
            speed_curve=(
                spec.speed_curve.model_copy(deep=True)
                if spec.speed_curve is not None
                else None
            ),
            blend_mode=spec.blend_mode,
            enabled=spec.enabled,
            source=ClipSource(
                asset_id=asset.id,
                in_ms=spec.source_in_ms,
                out_ms=spec.source_out_ms,
            ),
            transform=(
                spec.transform.model_copy(deep=True)
                if spec.transform is not None
                else ItemTransform()
            ),
            linked_group_id=None,
            shot_id=spec.shot_id,
            beat_id=spec.beat_id,
            effects=self._clone_effects(spec.effects, target=track.type),
            fade_in_ms=spec.fade_in_ms if track.type == "audio" else 0,
            fade_out_ms=spec.fade_out_ms if track.type == "audio" else 0,
            audio_envelope=(
                [point.model_copy(deep=True) for point in spec.audio_envelope]
                if spec.audio_envelope is not None and track.type == "audio"
                else None
            ),
            provenance=Provenance(
                created_by=current_actor(), rationale=spec.rationale
            ),
            created_at=now,
            updated_at=now,
        )
        duration = item_timeline_duration_ms(item)
        if duration <= 0:
            raise EditingTimeRangeError("变速后的片段时长必须大于 0 毫秒")
        item.transform = normalize_transform(item.transform, duration)
        self._assert_no_overlap(
            track, item, current_revision=sequence.revision
        )
        track.items.append(item)
        self._sort_track(track)
        return item

    def _build_text(self, document, sequence, track_map, spec: PlanTextSpec, now: str):
        track = self._track_for(track_map, spec.track)
        if track.type != "subtitle":
            raise EditingValidationError(["字幕片段只能放在字幕轨"])
        style_id = spec.style_id or document.settings.default_text_style_id
        if spec.style is None:
            if not style_id:
                raise EditingValidationError(["工程缺少默认文本样式"])
            self._find_style(document, style_id)
        elif style_id is not None:
            self._find_style(document, style_id)
        content = spec.content.strip()
        if not content:
            raise EditingValidationError(["字幕内容不能为空"])

        inline_style = None
        if spec.style is not None:
            inline_style = spec.style.model_copy(deep=True)
            normalize_style_position(inline_style)
        if spec.transform is not None:
            transform = spec.transform.model_copy(deep=True)
        else:
            transform = default_item_transform(
                spec.role,
                sequence.format.width,
                sequence.format.height,
            )
        item = TextItem(
            id=new_id("itm"),
            kind="text",
            name=spec.name,
            timeline_start_ms=spec.timeline_start_ms,
            duration_ms=spec.duration_ms,
            speed=1.0,
            enabled=spec.enabled,
            text=TextItemText(
                content=content,
                role=spec.role,
                style_id=style_id,
                style=inline_style,
                language=document.settings.language,
                source_ref=None,
            ),
            transform=transform,
            linked_group_id=None,
            shot_id=None,
            beat_id=spec.beat_id,
            effects=self._clone_effects(spec.effects, target="text"),
            provenance=Provenance(
                created_by=current_actor(), rationale=spec.rationale
            ),
            created_at=now,
            updated_at=now,
        )
        item.transform = normalize_transform(item.transform, item.duration_ms)
        self._assert_no_overlap(
            track, item, current_revision=sequence.revision
        )
        track.items.append(item)
        self._sort_track(track)
        return item

    def _build_overlay(
        self, document, sequence, track_map, spec: PlanOverlaySpec, now: str
    ):
        track = self._track_for(track_map, spec.track)
        if track.type != "overlay":
            raise EditingValidationError(["叠加片段只能放在叠加轨"])
        asset_id = None
        art_text = None
        if spec.art_text is not None:
            try:
                art_text = ArtTextContent.model_validate(spec.art_text)
            except Exception as exc:
                raise EditingValidationError(
                    [f"艺术字内容格式错误：{exc}"]
                ) from exc
            template = self._find_asset(document, art_text.template_asset_id)
            if template.type != "art_text":
                raise EditingValidationError(
                    ["art_text.template_asset_id 必须指向艺术字模板"]
                )
        else:
            asset = self._find_asset(document, spec.asset_id or "")
            if asset.type not in {"image", "video"}:
                raise EditingValidationError(["叠加片段只支持图片或视频素材"])
            asset_id = asset.id

        item = OverlayItem(
            id=new_id("itm"),
            kind="overlay",
            name=spec.name,
            timeline_start_ms=spec.timeline_start_ms,
            duration_ms=spec.duration_ms,
            speed=1.0,
            enabled=spec.enabled,
            asset_id=asset_id,
            art_text=art_text,
            transform=(
                spec.transform.model_copy(deep=True)
                if spec.transform is not None
                else ItemTransform()
            ),
            blend_mode=spec.blend_mode,
            fit=spec.fit,
            linked_group_id=None,
            shot_id=None,
            beat_id=spec.beat_id,
            effects=self._clone_effects(spec.effects, target="video"),
            provenance=Provenance(
                created_by=current_actor(), rationale=spec.rationale
            ),
            created_at=now,
            updated_at=now,
        )
        item.transform = normalize_transform(item.transform, item.duration_ms)
        self._assert_no_overlap(
            track, item, current_revision=sequence.revision
        )
        track.items.append(item)
        self._sort_track(track)
        return item

    def _resolve_ref(self, ref: str, buffer: PlanApplyBuffer, sequence) -> str:
        item_id = buffer.local_ids.get(ref, ref)
        try:
            self._find_item(sequence, item_id)
        except EditingNotFoundError as exc:
            raise EditingValidationError([f"plan 引用了不存在的片段：{ref}"]) from exc
        return item_id

    def _build_transitions(
        self, document, sequence, request: PlanApplyRequest, buffer: PlanApplyBuffer
    ) -> None:
        for spec in request.transitions:
            from_id = self._resolve_ref(spec.from_ref, buffer, sequence)
            to_id = self._resolve_ref(spec.to_ref, buffer, sequence)
            from_track, from_item = self._find_item(sequence, from_id)
            to_track, to_item = self._find_item(sequence, to_id)
            if from_track.id != to_track.id:
                raise EditingValidationError(["转场两端必须在同一轨道"])
            track = from_track
            params = self._check_transition(
                document,
                sequence,
                track,
                from_item,
                to_item,
                spec.type,
                spec.duration_ms,
                spec.alignment,
                spec.params,
            )
            sequence.transitions.append(
                Transition(
                    id=new_id("trn"),
                    track_id=track.id,
                    from_item_id=from_id,
                    to_item_id=to_id,
                    type=spec.type,
                    duration_ms=spec.duration_ms,
                    alignment=spec.alignment,
                    params=params,
                    created_at=utc_now_iso(),
                )
            )

    def _build_linked_groups(
        self, sequence, request: PlanApplyRequest, buffer: PlanApplyBuffer
    ) -> None:
        for spec in request.linked_groups:
            ids = [self._resolve_ref(ref, buffer, sequence) for ref in spec.local_ids]
            located = [self._find_item(sequence, item_id) for item_id in ids]
            items = [item for _, item in located]
            if not all(item.kind == "clip" for item in items):
                raise EditingValidationError(["联动组只能包含 clip 片段"])
            videos = [item for track, item in located if track.type == "video"]
            audios = [item for track, item in located if track.type == "audio"]
            if len(videos) != 1 or len(audios) != 1:
                raise EditingValidationError(
                    ["联动组必须包含一个视频片段和一个音频片段"]
                )
            video = videos[0]
            audio = audios[0]
            if video.source.asset_id != audio.source.asset_id:
                raise EditingValidationError(["联动组片段必须来自同一素材"])
            if (
                video.source.in_ms != audio.source.in_ms
                or video.source.out_ms != audio.source.out_ms
            ):
                raise EditingValidationError(["联动组片段必须使用同一素材区间"])
            group_id = new_id("lnk")
            video.linked_group_id = group_id
            audio.linked_group_id = group_id
            sequence.linked_groups.append(
                LinkedGroup(
                    id=group_id,
                    type="av",
                    item_ids=[video.id, audio.id],
                    created_at=utc_now_iso(),
                )
            )

    def _resolve_plan_binding(
        self, binding: PlanDirectorBinding, buffer: PlanApplyBuffer, sequence
    ) -> dict[str, Any]:
        shot_map: dict[str, dict[str, Any]] = {}
        for shot_key, entry in binding.shot_map.items():
            clip_ids = [
                self._resolve_ref(ref, buffer, sequence) for ref in entry.clip_refs
            ]
            text_ids = [
                self._resolve_ref(ref, buffer, sequence) for ref in entry.text_refs
            ]
            item_ids = [
                self._resolve_ref(ref, buffer, sequence) for ref in entry.item_refs
            ]
            data: dict[str, Any] = {
                "clip_item_ids": clip_ids,
                "text_item_ids": text_ids,
                "item_ids": item_ids,
                "status": entry.status,
            }
            if entry.act_id:
                data["act_id"] = entry.act_id
            if entry.storyboard_id:
                data["storyboard_id"] = entry.storyboard_id
            if entry.storyboard_shot_id:
                data["storyboard_shot_id"] = entry.storyboard_shot_id
                data["shot_id"] = entry.storyboard_shot_id
            shot_map[shot_key] = data

        beat_map: dict[str, dict[str, Any]] = {}
        for beat_key, entry in binding.beat_map.items():
            clip_ids = [
                self._resolve_ref(ref, buffer, sequence) for ref in entry.clip_refs
            ]
            text_ids = [
                self._resolve_ref(ref, buffer, sequence) for ref in entry.text_refs
            ]
            item_ids = [
                self._resolve_ref(ref, buffer, sequence) for ref in entry.item_refs
            ]
            data: dict[str, Any] = {
                "clip_item_ids": clip_ids,
                "text_item_ids": text_ids,
                "item_ids": item_ids,
                "status": entry.status,
            }
            if entry.storyboard_id:
                data["storyboard_id"] = entry.storyboard_id
            if entry.storyboard_beat_id:
                data["storyboard_beat_id"] = entry.storyboard_beat_id
                data["beat_id"] = entry.storyboard_beat_id
            beat_map[beat_key] = data

        return {
            "session_id": binding.session_id,
            "plan_job_id": binding.plan_job_id,
            "plan_revision": binding.plan_revision,
            "first_cut_at": binding.first_cut_at or utc_now_iso(),
            "shot_map": shot_map,
            "beat_map": beat_map,
            "applied_detail_instruction_ids": list(
                binding.applied_detail_instruction_ids
            ),
            **(
                {"last_shot_list_id": binding.last_shot_list_id}
                if binding.last_shot_list_id
                else {}
            ),
        }

    def _validate_plan_candidate(self, document) -> list[str]:
        from app.editing.validation import collect_warnings, validate_document

        validate_document(
            document,
            storage=self.storage,
            expected_project_id=document.project_id,
        )
        return collect_warnings(document, storage=self.storage)


def _plan_result(document, *, sequence, warnings, payload):
    return MutationResult(
        document=document,
        sequence=sequence,
        warnings=warnings,
        payload=payload,
    )