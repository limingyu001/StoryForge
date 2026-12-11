from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from app.core.exceptions import (
    EditingNotFoundError,
    EditingStoryboardNotApprovedError,
    EditingValidationError,
)
from app.editing.core import asset_duration_ms
from app.editing.ids import new_id
from app.editing.schema import (
    Beat,
    Shot,
    Storyboard,
    StoryboardRef,
    item_timeline_duration_ms,
)
from app.editing.time import utc_now_iso
from app.schemas.editing import (
    AddShotRequest,
    ApproveStoryboardRequest,
    BeatInput,
    BindStoryboardRequest,
    CreateStoryboardRequest,
    UpdateShotRequest,
    UpdateStoryboardRequest,
)
from app.models.project import Project


class StoryboardMixin:
    """Storyboard CRUD plus pure in-memory mutation helpers.

    The ``_apply_*`` methods only mutate the supplied document. Public methods
    add locking, revision checks and one final write; draft sessions call the
    same helpers without touching disk.
    """

    def create_storyboard(
        self, db, project: Project, request: CreateStoryboardRequest
    ):
        with self.store.lock(project.id):
            loaded, replay = self._begin_document_write(
                db,
                project,
                expected_revision=request.expected_revision,
                idempotency_key=request.idempotency_key,
            )
            if replay:
                return self._replay_result(loaded)
            storyboard = self._apply_create_storyboard(loaded.document, request)
            return self._finalize(
                loaded,
                operation="create_storyboard",
                summary=f"创建故事板 {storyboard.id}",
                idempotency_key=request.idempotency_key,
                payload=storyboard.model_dump(mode="json"),
                change_extra={
                    "storyboard_id": storyboard.id,
                    "storyboard_revision": storyboard.revision,
                },
            )

    def update_storyboard(
        self,
        db,
        project: Project,
        storyboard_id: str,
        request: UpdateStoryboardRequest,
    ):
        with self.store.lock(project.id):
            loaded, replay = self._begin_any_write(
                db, project, idempotency_key=request.idempotency_key
            )
            storyboard = self._find_storyboard(loaded.document, storyboard_id)
            if replay:
                return self._replay_result(
                    loaded, payload=storyboard.model_dump(mode="json")
                )
            if storyboard.revision != request.expected_revision:
                self._raise_conflict(
                    loaded,
                    expected=request.expected_revision,
                    current=storyboard.revision,
                    target_kind="storyboard",
                    target_id=storyboard.id,
                )
            storyboard = self._apply_update_storyboard(
                loaded.document, storyboard.id, request
            )
            return self._finalize(
                loaded,
                operation="update_storyboard",
                summary=f"修改故事板 {storyboard.id}",
                idempotency_key=request.idempotency_key,
                payload=storyboard.model_dump(mode="json"),
                change_extra={
                    "storyboard_id": storyboard.id,
                    "storyboard_revision": storyboard.revision,
                },
            )

    def add_shot(
        self,
        db,
        project: Project,
        storyboard_id: str,
        request: AddShotRequest,
    ):
        with self.store.lock(project.id):
            loaded, replay = self._begin_any_write(
                db, project, idempotency_key=request.idempotency_key
            )
            storyboard = self._find_storyboard(loaded.document, storyboard_id)
            if replay:
                return self._replay_result(
                    loaded, payload=storyboard.model_dump(mode="json")
                )
            if storyboard.revision != request.expected_revision:
                self._raise_conflict(
                    loaded,
                    expected=request.expected_revision,
                    current=storyboard.revision,
                    target_kind="storyboard",
                    target_id=storyboard.id,
                )
            storyboard, shot = self._apply_add_shot(
                loaded.document, storyboard.id, request
            )
            payload = storyboard.model_dump(mode="json")
            payload["shot"] = shot.model_dump(mode="json")
            return self._finalize(
                loaded,
                operation="add_shot",
                summary=f"给 {storyboard.id} 添加镜头 {shot.id}",
                idempotency_key=request.idempotency_key,
                payload=payload,
                change_extra={
                    "storyboard_id": storyboard.id,
                    "storyboard_revision": storyboard.revision,
                    "shot_id": shot.id,
                },
            )

    def update_shot(
        self,
        db,
        project: Project,
        storyboard_id: str,
        shot_id: str,
        request: UpdateShotRequest,
    ):
        with self.store.lock(project.id):
            loaded, replay = self._begin_any_write(
                db, project, idempotency_key=request.idempotency_key
            )
            storyboard = self._find_storyboard(loaded.document, storyboard_id)
            self._find_shot(storyboard, shot_id)
            if replay:
                return self._replay_result(
                    loaded, payload=storyboard.model_dump(mode="json")
                )
            if storyboard.revision != request.expected_revision:
                self._raise_conflict(
                    loaded,
                    expected=request.expected_revision,
                    current=storyboard.revision,
                    target_kind="storyboard",
                    target_id=storyboard.id,
                )
            storyboard = self._apply_update_shot(
                loaded.document, storyboard.id, shot_id, request
            )
            return self._finalize(
                loaded,
                operation="update_shot",
                summary=f"修改镜头 {shot_id}",
                idempotency_key=request.idempotency_key,
                payload=storyboard.model_dump(mode="json"),
                change_extra={
                    "storyboard_id": storyboard.id,
                    "storyboard_revision": storyboard.revision,
                    "shot_id": shot_id,
                },
            )

    def delete_shot(
        self,
        db,
        project: Project,
        storyboard_id: str,
        shot_id: str,
        *,
        expected_revision: int,
        idempotency_key: str | None,
    ):
        with self.store.lock(project.id):
            loaded, replay = self._begin_any_write(
                db, project, idempotency_key=idempotency_key
            )
            storyboard = self._find_storyboard(loaded.document, storyboard_id)
            if replay:
                return self._replay_result(
                    loaded, payload=storyboard.model_dump(mode="json")
                )
            if storyboard.revision != expected_revision:
                self._raise_conflict(
                    loaded,
                    expected=expected_revision,
                    current=storyboard.revision,
                    target_kind="storyboard",
                    target_id=storyboard.id,
                )
            storyboard = self._apply_delete_shot(
                loaded.document, storyboard.id, shot_id
            )
            return self._finalize(
                loaded,
                operation="delete_shot",
                summary=f"删除镜头 {shot_id}",
                idempotency_key=idempotency_key,
                payload=storyboard.model_dump(mode="json"),
                change_extra={
                    "storyboard_id": storyboard.id,
                    "storyboard_revision": storyboard.revision,
                    "shot_id": shot_id,
                },
            )

    def validate_storyboard(self, db, project: Project, storyboard_id: str):
        loaded = self.ensure_document(db, project)
        storyboard = self._find_storyboard(loaded.document, storyboard_id)
        if storyboard.mode == "beats":
            return self._validate_beat_storyboard(loaded.document, storyboard)
        return self._validate_shot_storyboard(loaded.document, storyboard)

    def approve_storyboard(
        self,
        db,
        project: Project,
        storyboard_id: str,
        request: ApproveStoryboardRequest,
    ):
        with self.store.lock(project.id):
            loaded, replay = self._begin_any_write(
                db, project, idempotency_key=request.idempotency_key
            )
            storyboard = self._find_storyboard(loaded.document, storyboard_id)
            if replay:
                return self._replay_result(
                    loaded, payload=storyboard.model_dump(mode="json")
                )
            if storyboard.revision != request.expected_revision:
                self._raise_conflict(
                    loaded,
                    expected=request.expected_revision,
                    current=storyboard.revision,
                    target_kind="storyboard",
                    target_id=storyboard.id,
                )
            storyboard = self._apply_approve_storyboard(
                loaded.document, storyboard.id
            )
            return self._finalize(
                loaded,
                operation="approve_storyboard",
                summary=f"批准故事板 {storyboard.id}",
                idempotency_key=request.idempotency_key,
                payload=storyboard.model_dump(mode="json"),
                change_extra={
                    "storyboard_id": storyboard.id,
                    "storyboard_revision": storyboard.revision,
                },
            )

    def bind_sequence(
        self,
        db,
        project: Project,
        sequence_id: str,
        request: BindStoryboardRequest,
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
            storyboard = self._find_storyboard(
                loaded.document, request.storyboard_id
            )
            if storyboard.status != "approved":
                raise EditingStoryboardNotApprovedError()
            revision = request.storyboard_revision or storyboard.revision
            if revision > storyboard.revision:
                raise EditingNotFoundError("storyboard", storyboard.id)
            sequence.storyboard_ref = StoryboardRef(
                id=storyboard.id, revision=revision
            )
            return self._finalize(
                loaded,
                sequence=sequence,
                bump_sequence=True,
                operation="bind_storyboard",
                summary=f"序列绑定故事板 {storyboard.id}@{revision}",
                idempotency_key=request.idempotency_key,
                change_extra={
                    "storyboard_id": storyboard.id,
                    "storyboard_revision": revision,
                },
            )

    def reconcile_sequence(self, db, project: Project, sequence_id: str):
        loaded = self.ensure_document(db, project)
        sequence = self._find_sequence(loaded.document, sequence_id)
        storyboard = None
        if sequence.storyboard_ref is not None:
            storyboard = next(
                (
                    item
                    for item in loaded.document.storyboards
                    if item.id == sequence.storyboard_ref.id
                ),
                None,
            )
        if storyboard is None and loaded.document.storyboards:
            storyboard = loaded.document.storyboards[0]
        if storyboard is None:
            raise EditingNotFoundError("storyboard", "current")

        if storyboard.mode == "beats":
            return self._reconcile_beats(sequence, storyboard)
        return self._reconcile_shots(sequence, storyboard)

    # --- Pure mutation helpers ------------------------------------------

    @staticmethod
    def _build_beat(spec: BeatInput) -> Beat:
        try:
            return Beat(
                id=spec.id or new_id("bt"),
                order=spec.order,
                purpose=spec.purpose,
                narrative_role=spec.narrative_role,
                duration_target_ms=spec.duration_target_ms,
                duration_range_ms=list(spec.duration_range_ms),
                preferred_asset_ids=list(spec.preferred_asset_ids),
                locked_asset_ids=list(spec.locked_asset_ids),
                must_include=list(spec.must_include),
                must_avoid=list(spec.must_avoid),
                notes=spec.notes,
            )
        except ValidationError as exc:
            raise EditingValidationError(_validation_issues(exc)) from exc

    def _replace_beats(
        self, storyboard: Storyboard, specs: list[BeatInput]
    ) -> None:
        """Replace the beat list while preserving supplied existing ids."""

        existing = {beat.id: beat for beat in storyboard.beats}
        ordered = sorted(specs, key=lambda item: item.order)
        beats: list[Beat] = []
        seen: set[str] = set()
        for spec in ordered:
            beat_id = spec.id or new_id("bt")
            if beat_id in seen:
                raise EditingValidationError([f"beat id 重复：{beat_id}"])
            seen.add(beat_id)
            beat = existing.get(beat_id)
            if beat is None:
                beat = self._build_beat(
                    spec.model_copy(update={"id": beat_id})
                )
            else:
                beat.order = spec.order
                beat.purpose = spec.purpose
                beat.narrative_role = spec.narrative_role
                beat.duration_target_ms = spec.duration_target_ms
                beat.duration_range_ms = list(spec.duration_range_ms)
                beat.preferred_asset_ids = list(spec.preferred_asset_ids)
                beat.locked_asset_ids = list(spec.locked_asset_ids)
                beat.must_include = list(spec.must_include)
                beat.must_avoid = list(spec.must_avoid)
                beat.notes = spec.notes
            beats.append(beat)
        storyboard.beats = beats

    def _apply_create_storyboard(
        self, document, request: CreateStoryboardRequest
    ) -> Storyboard:
        now = utc_now_iso()
        try:
            storyboard = Storyboard(
                id=new_id("sbd"),
                name=request.name,
                revision=1,
                status="draft",
                mode=request.mode,
                brief=request.brief,
                platform=request.platform,
                target_duration_ms=request.target_duration_ms,
                duration_range_ms=list(request.duration_range_ms),
                constraints=dict(request.constraints),
                beats=[self._build_beat(spec) for spec in request.beats],
                shots=[],
                approved_by=None,
                approved_at=None,
                created_at=now,
                updated_at=now,
            )
        except ValidationError as exc:
            raise EditingValidationError(_validation_issues(exc)) from exc
        document.storyboards.append(storyboard)
        return storyboard

    def _apply_update_storyboard(
        self,
        document,
        storyboard_id: str,
        request: UpdateStoryboardRequest,
    ) -> Storyboard:
        storyboard = self._find_storyboard(document, storyboard_id)
        if request.name is not None:
            storyboard.name = request.name
        if request.brief is not None:
            storyboard.brief = request.brief
        if request.platform is not None:
            storyboard.platform = request.platform
        if request.mode is not None:
            storyboard.mode = request.mode
        if request.target_duration_ms is not None:
            storyboard.target_duration_ms = request.target_duration_ms
        if request.duration_range_ms is not None:
            if len(request.duration_range_ms) != 2:
                raise EditingValidationError(
                    ["duration_range_ms 必须包含两个值"]
                )
            storyboard.duration_range_ms = list(request.duration_range_ms)
        if request.constraints is not None:
            storyboard.constraints = dict(request.constraints)
        if request.beats is not None:
            self._replace_beats(storyboard, request.beats)
        storyboard.revision += 1
        storyboard.updated_at = utc_now_iso()
        return storyboard

    def _apply_add_shot(
        self,
        document,
        storyboard_id: str,
        request: AddShotRequest,
    ) -> tuple[Storyboard, Shot]:
        storyboard = self._find_storyboard(document, storyboard_id)
        now = utc_now_iso()
        shot = Shot(
            id=new_id("sht"),
            order=len(storyboard.shots) + 1,
            intent=request.intent,
            duration_target_ms=request.duration_target_ms,
            duration_range_ms=list(request.duration_range_ms),
            must_include=list(request.must_include),
            must_avoid=list(request.must_avoid),
            candidate_refs=list(request.candidate_refs),
            status=request.status,
            notes=request.notes,
            created_at=now,
            updated_at=now,
        )
        storyboard.shots.append(shot)
        self._renumber_shots(storyboard)
        storyboard.revision += 1
        storyboard.updated_at = now
        return storyboard, shot

    def _apply_update_shot(
        self,
        document,
        storyboard_id: str,
        shot_id: str,
        request: UpdateShotRequest,
    ) -> Storyboard:
        storyboard = self._find_storyboard(document, storyboard_id)
        shot = self._find_shot(storyboard, shot_id)
        if request.intent is not None:
            shot.intent = request.intent
        if request.duration_target_ms is not None:
            shot.duration_target_ms = request.duration_target_ms
        if request.duration_range_ms is not None:
            if len(request.duration_range_ms) != 2:
                raise EditingValidationError(
                    ["duration_range_ms 必须包含两个值"]
                )
            shot.duration_range_ms = list(request.duration_range_ms)
        if request.must_include is not None:
            shot.must_include = list(request.must_include)
        if request.must_avoid is not None:
            shot.must_avoid = list(request.must_avoid)
        if request.candidate_refs is not None:
            shot.candidate_refs = list(request.candidate_refs)
        if request.status is not None:
            shot.status = request.status
        if request.notes is not None:
            shot.notes = request.notes
        shot.updated_at = utc_now_iso()
        storyboard.revision += 1
        storyboard.updated_at = shot.updated_at
        return storyboard

    def _apply_delete_shot(
        self, document, storyboard_id: str, shot_id: str
    ) -> Storyboard:
        storyboard = self._find_storyboard(document, storyboard_id)
        self._find_shot(storyboard, shot_id)
        storyboard.shots = [
            shot for shot in storyboard.shots if shot.id != shot_id
        ]
        self._renumber_shots(storyboard)
        storyboard.revision += 1
        storyboard.updated_at = utc_now_iso()
        return storyboard

    def _apply_approve_storyboard(
        self, document, storyboard_id: str
    ) -> Storyboard:
        storyboard = self._find_storyboard(document, storyboard_id)
        now = utc_now_iso()
        storyboard.status = "approved"
        storyboard.approved_by = "user"
        storyboard.approved_at = now
        storyboard.revision += 1
        storyboard.updated_at = now
        return storyboard

    # --- Validation / reconciliation ------------------------------------

    def _validate_shot_storyboard(self, document, storyboard: Storyboard):
        issues: list[str] = []
        warnings: list[str] = []
        orders = [shot.order for shot in storyboard.shots]
        if sorted(orders) != list(range(1, len(orders) + 1)):
            issues.append("镜头 order 必须从 1 连续排列")
        if storyboard.status == "approved" and (
            not storyboard.approved_by or not storyboard.approved_at
        ):
            issues.append("已批准故事板缺少批准信息")
        total_target = sum(shot.duration_target_ms for shot in storyboard.shots)
        if len(storyboard.duration_range_ms) == 2:
            low, high = storyboard.duration_range_ms
            if total_target < low or total_target > high:
                warnings.append(
                    f"故事板总目标时长 {total_target}ms 超出范围 [{low}, {high}]"
                )
        for shot in storyboard.shots:
            if shot.duration_target_ms <= 0:
                issues.append(f"镜头 {shot.id} 目标时长必须大于 0")
            if len(shot.duration_range_ms) != 2:
                issues.append(f"镜头 {shot.id} 时长范围必须包含两个值")
            elif shot.duration_range_ms[0] > shot.duration_range_ms[1]:
                issues.append(f"镜头 {shot.id} 时长范围非法")
            if not shot.candidate_refs:
                warnings.append(f"镜头 {shot.id} 还没有候选区间")
            for candidate in shot.candidate_refs:
                asset = next(
                    (
                        item
                        for item in document.assets.items
                        if item.id == candidate.asset_id
                    ),
                    None,
                )
                if asset is None:
                    issues.append(f"镜头 {shot.id} 候选素材不存在")
                    continue
                if candidate.out_ms <= candidate.in_ms:
                    issues.append(f"镜头 {shot.id} 候选区间非法")
                duration = asset_duration_ms(asset)
                if duration is not None and candidate.out_ms > duration:
                    issues.append(f"镜头 {shot.id} 候选区间超出素材时长")
                if shot.duration_target_ms > 0:
                    deviation = abs(
                        (candidate.out_ms - candidate.in_ms)
                        - shot.duration_target_ms
                    )
                    if deviation / shot.duration_target_ms > 0.2:
                        warnings.append(
                            f"镜头 {shot.id} 候选时长与目标偏差超过 20%"
                        )
            if storyboard.status == "approved" and shot.status == "draft":
                warnings.append(f"已批准故事板仍有草稿镜头 {shot.id}")
        return {"valid": not issues, "issues": issues, "warnings": warnings}

    def _validate_beat_storyboard(self, document, storyboard: Storyboard):
        issues: list[str] = []
        warnings: list[str] = []
        if not storyboard.beats:
            issues.append("beats 模式故事板至少需要一个 beat")
        if storyboard.shots:
            issues.append("beats 模式故事板不能包含 shots")
        orders = [beat.order for beat in storyboard.beats]
        if sorted(orders) != list(range(1, len(orders) + 1)):
            issues.append("beat order 必须从 1 连续排列")
        if storyboard.status == "approved" and (
            not storyboard.approved_by or not storyboard.approved_at
        ):
            issues.append("已批准故事板缺少批准信息")
        asset_map = {asset.id: asset for asset in document.assets.items}
        total_min = 0
        total_max = 0
        total_target = 0
        for beat in storyboard.beats:
            if len(beat.duration_range_ms) != 2:
                issues.append(f"beat {beat.id} 时长范围必须包含两个值")
            else:
                low, high = beat.duration_range_ms
                if low <= 0 or high < low:
                    issues.append(f"beat {beat.id} 时长范围非法")
                else:
                    total_min += low
                    total_max += high
            total_target += beat.duration_target_ms
            for asset_id in [
                *beat.preferred_asset_ids,
                *beat.locked_asset_ids,
            ]:
                asset = asset_map.get(asset_id)
                if asset is None:
                    issues.append(f"beat {beat.id} 引用的素材不存在")
                elif asset.type == "video" and asset.analysis.status != "ready":
                    warnings.append(
                        f"beat {beat.id} 引用了尚未分析完成的视频素材"
                    )
        if len(storyboard.duration_range_ms) == 2:
            low, high = storyboard.duration_range_ms
            if low <= 0:
                issues.append("beats 模式故事板必须有有效的总时长范围")
            elif total_min > high or total_max < low:
                issues.append("各 beat 时长范围总和与故事板总范围不相交")
            if total_target < low or total_target > high:
                warnings.append(
                    f"故事板 beat 目标时长合计 {total_target}ms 超出范围"
                )
        if len(storyboard.beats) > 12:
            warnings.append(
                f"故事板有 {len(storyboard.beats)} 个 beat，建议控制在 3–8 个"
            )
        return {"valid": not issues, "issues": issues, "warnings": warnings}

    @staticmethod
    def _reconcile_shots(sequence, storyboard: Storyboard) -> dict[str, Any]:
        video_items = [
            item
            for track in sequence.tracks
            if track.type == "video"
            for item in track.items
            if item.kind == "clip" and item.shot_id is not None
        ]
        by_shot: dict[str, list[Any]] = {}
        for item in video_items:
            by_shot.setdefault(item.shot_id, []).append(item)

        shots = []
        for shot in sorted(storyboard.shots, key=lambda entry: entry.order):
            items = by_shot.get(shot.id, [])
            actual = sum(item_timeline_duration_ms(item) for item in items)
            if not items:
                status = "missing"
            elif (
                len(shot.duration_range_ms) == 2
                and shot.duration_range_ms[1] > 0
                and not (
                    shot.duration_range_ms[0]
                    <= actual
                    <= shot.duration_range_ms[1]
                )
            ):
                status = "deviation"
            else:
                status = "landed"
            shots.append(
                {
                    "shot_id": shot.id,
                    "order": shot.order,
                    "status": status,
                    "item_ids": [item.id for item in items],
                    "actual_duration_ms": actual,
                    "target_duration_ms": shot.duration_target_ms,
                    "deviation_ms": actual - shot.duration_target_ms,
                    "missing": not items,
                }
            )
        shot_ids = {shot.id for shot in storyboard.shots}
        orphans = [
            item.id for item in video_items if item.shot_id not in shot_ids
        ]
        return {
            "storyboard_id": storyboard.id,
            "storyboard_revision": storyboard.revision,
            "sequence_id": sequence.id,
            "mode": "shots",
            "shots": shots,
            "beats": [],
            "orphan_item_ids": orphans,
        }

    @staticmethod
    def _reconcile_beats(sequence, storyboard: Storyboard) -> dict[str, Any]:
        video_item_ids = {
            item.id
            for track in sequence.tracks
            if track.type == "video"
            for item in track.items
        }
        bound_items: dict[str, list[Any]] = {}
        for track in sequence.tracks:
            for item in track.items:
                beat_id = getattr(item, "beat_id", None)
                if beat_id is not None:
                    bound_items.setdefault(beat_id, []).append(item)

        beats = []
        for beat in sorted(storyboard.beats, key=lambda entry: entry.order):
            items = bound_items.get(beat.id, [])
            video_items = [
                item
                for item in items
                if item.kind == "clip" and item.id in video_item_ids
            ]
            actual = sum(
                item_timeline_duration_ms(item) for item in video_items
            )
            if not items:
                status = "missing"
            elif (
                len(beat.duration_range_ms) == 2
                and beat.duration_range_ms[1] > 0
                and not (
                    beat.duration_range_ms[0]
                    <= actual
                    <= beat.duration_range_ms[1]
                )
            ):
                status = "deviation"
            else:
                status = "landed"
            beats.append(
                {
                    "beat_id": beat.id,
                    "order": beat.order,
                    "status": status,
                    "item_ids": [item.id for item in items],
                    "actual_duration_ms": actual,
                    "target_duration_ms": beat.duration_target_ms,
                    "range_ms": list(beat.duration_range_ms),
                    "deviation_ms": actual - beat.duration_target_ms,
                    "missing": not items,
                }
            )
        beat_ids = {beat.id for beat in storyboard.beats}
        video_items = [
            item
            for track in sequence.tracks
            if track.type == "video"
            for item in track.items
            if getattr(item, "beat_id", None) is not None
        ]
        orphans = [
            item.id
            for item in video_items
            if getattr(item, "beat_id", None) not in beat_ids
        ]
        return {
            "storyboard_id": storyboard.id,
            "storyboard_revision": storyboard.revision,
            "sequence_id": sequence.id,
            "mode": "beats",
            "shots": [],
            "beats": beats,
            "orphan_item_ids": orphans,
        }

    @staticmethod
    def _renumber_shots(storyboard: Storyboard) -> None:
        storyboard.shots.sort(key=lambda shot: shot.order)
        for index, shot in enumerate(storyboard.shots, start=1):
            shot.order = index


def _validation_issues(exc: ValidationError) -> list[str]:
    issues: list[str] = []
    for error in exc.errors():
        location = ".".join(str(part) for part in error.get("loc", ()))
        message = str(error.get("msg", "参数错误"))
        issues.append(f"{location}: {message}" if location else message)
    return issues