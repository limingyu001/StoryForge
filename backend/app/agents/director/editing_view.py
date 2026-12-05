"""Read-only digest of the editing project for director revisions.

The director never mutates the editing project directly. It needs just enough
of the current timeline to answer three questions:

* which director shot is this timeline item part of;
* has the user manually changed it;
* what text overlays / orphan items already exist.

The input is a plain ``editing/project.json`` payload (already parsed), so this
module has no runtime dependency on ``app.editing``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.agents.director.contracts import DirectorPlan


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _as_int(value: Any, default: int = 0) -> int:
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    return default


def _item_duration_ms(item: dict[str, Any]) -> int:
    if item.get("kind") == "text":
        return max(0, _as_int(item.get("duration_ms")))
    source = _dict(item.get("source"))
    in_ms = max(0, _as_int(source.get("in_ms")))
    out_ms = max(0, _as_int(source.get("out_ms")))
    speed = float(item.get("speed") or 1.0)
    if speed <= 0:
        speed = 1.0
    curve = _dict(item.get("speed_curve"))
    points = _list(curve.get("points"))
    if points:
        speeds = [
            float(point.get("speed") or 1.0)
            for point in points
            if isinstance(point, dict)
        ]
        if speeds:
            speed = sum(speeds) / len(speeds)
            if speed <= 0:
                speed = 1.0
    return int(max(0, out_ms - in_ms) / speed)


@dataclass(frozen=True)
class EditingItemView:
    item_id: str
    kind: str
    track_id: str
    timeline_start_ms: int
    duration_ms: int
    asset_id: str | None
    source_in_ms: int | None
    source_out_ms: int | None
    speed: float
    shot_id: str | None
    created_by: str
    updated_by: str | None
    track_locked: bool

    @property
    def user_modified(self) -> bool:
        return self.created_by == "user" or self.updated_by == "user"


@dataclass(frozen=True)
class EditingShotView:
    director_shot_key: str | None
    storyboard_shot_id: str | None
    act_id: str | None
    item_ids: list[str]
    status: str
    actual_duration_ms: int
    source_media_id: str | None
    user_modified: bool
    locked: bool


@dataclass
class EditingView:
    total_duration_ms: int = 0
    shots: list[EditingShotView] = field(default_factory=list)
    items: list[EditingItemView] = field(default_factory=list)
    text_items: list[EditingItemView] = field(default_factory=list)
    orphans: list[EditingItemView] = field(default_factory=list)
    binding_ready: bool = False
    binding_plan_revision: int | None = None
    warnings: list[str] = field(default_factory=list)

    def find_shot(self, shot_key: str) -> EditingShotView | None:
        return next(
            (shot for shot in self.shots if shot.director_shot_key == shot_key),
            None,
        )

    def find_item(self, item_id: str) -> EditingItemView | None:
        return next((item for item in self.items if item.item_id == item_id), None)

    def items_overlapping(
        self, start_ms: int, end_ms: int
    ) -> list[EditingItemView]:
        return [
            item
            for item in self.items
            if item.timeline_start_ms < end_ms
            and item.timeline_start_ms + item.duration_ms > start_ms
        ]

    def to_prompt_payload(self) -> dict[str, Any]:
        return {
            "binding_ready": self.binding_ready,
            "binding_plan_revision": self.binding_plan_revision,
            "total_duration_ms": self.total_duration_ms,
            "shots": [
                {
                    "shot_key": shot.director_shot_key,
                    "act_id": shot.act_id,
                    "status": shot.status,
                    "actual_duration_ms": shot.actual_duration_ms,
                    "source_media_id": shot.source_media_id,
                    "item_ids": shot.item_ids,
                    "user_modified": shot.user_modified,
                    "locked": shot.locked,
                }
                for shot in self.shots
            ],
            "text_items": [
                {
                    "item_id": item.item_id,
                    "start_ms": item.timeline_start_ms,
                    "duration_ms": item.duration_ms,
                    "user_modified": item.user_modified,
                }
                for item in self.text_items
            ],
            "orphan_item_ids": [item.item_id for item in self.orphans],
            "warnings": list(self.warnings),
        }

    @classmethod
    def from_context(
        cls,
        document: dict[str, Any] | None,
        plan: DirectorPlan | None,
    ) -> "EditingView":
        """Build a digest from an already-parsed project payload."""

        view = cls()
        if not isinstance(document, dict) or not document:
            view.warnings.append("剪辑工程还不存在，当前只能生成指令，不能应用")
            return view

        binding = _dict(_dict(document.get("extensions")).get("director"))
        shot_map = _dict(binding.get("shot_map"))
        view.binding_ready = bool(shot_map)
        revision = binding.get("plan_revision")
        view.binding_plan_revision = (
            _as_int(revision, 1) if revision is not None else None
        )

        sequences = _list(document.get("sequences"))
        sequence = _dict(sequences[0]) if sequences else {}
        tracks = _list(sequence.get("tracks"))

        track_locks: dict[str, bool] = {}
        raw_items: list[tuple[dict[str, Any], dict[str, Any]]] = []
        for track in tracks:
            track_dict = _dict(track)
            track_id = str(track_dict.get("id") or "")
            state = _dict(track_dict.get("state"))
            track_locks[track_id] = bool(state.get("locked"))
            for item in _list(track_dict.get("items")):
                if isinstance(item, dict):
                    raw_items.append((track_dict, item))

        item_views: list[EditingItemView] = []
        for track, item in raw_items:
            track_id = str(track.get("id") or "")
            source = _dict(item.get("source"))
            provenance = _dict(item.get("provenance"))
            item_views.append(
                EditingItemView(
                    item_id=str(item.get("id") or ""),
                    kind=str(item.get("kind") or "clip"),
                    track_id=track_id,
                    timeline_start_ms=max(
                        0, _as_int(item.get("timeline_start_ms"))
                    ),
                    duration_ms=_item_duration_ms(item),
                    asset_id=(
                        str(source.get("asset_id"))
                        if source.get("asset_id")
                        else None
                    ),
                    source_in_ms=(
                        _as_int(source.get("in_ms"))
                        if source.get("in_ms") is not None
                        else None
                    ),
                    source_out_ms=(
                        _as_int(source.get("out_ms"))
                        if source.get("out_ms") is not None
                        else None
                    ),
                    speed=float(item.get("speed") or 1.0),
                    shot_id=(
                        str(item.get("shot_id"))
                        if item.get("shot_id")
                        else None
                    ),
                    created_by=str(provenance.get("created_by") or "unknown"),
                    updated_by=(
                        str(provenance.get("updated_by"))
                        if provenance.get("updated_by")
                        else None
                    ),
                    track_locked=track_locks.get(track_id, False),
                )
            )
        view.items = item_views
        view.text_items = [item for item in item_views if item.kind == "text"]
        view.total_duration_ms = max(
            (item.timeline_start_ms + item.duration_ms for item in item_views),
            default=0,
        )

        if plan is None:
            view.warnings.append("没有可用的导演方案，无法建立镜头映射")
            return view

        by_item_id = {item.item_id: item for item in item_views}
        mapped_storyboard_ids: set[str] = set()

        for shot in plan.shots:
            mapping = _dict(shot_map.get(shot.shot_key))
            storyboard_shot_id = (
                str(mapping.get("shot_id") or mapping.get("storyboard_shot_id"))
                if mapping.get("shot_id") or mapping.get("storyboard_shot_id")
                else None
            )
            if storyboard_shot_id:
                mapped_storyboard_ids.add(storyboard_shot_id)
            item_ids = [
                str(item_id)
                for item_id in (
                    mapping.get("clip_item_ids") or mapping.get("item_ids") or []
                )
                if str(item_id) in by_item_id
            ]
            items = [by_item_id[item_id] for item_id in item_ids]
            actual_duration = sum(item.duration_ms for item in items)
            status = str(mapping.get("status") or "")
            if not status:
                if not items:
                    status = "unbound" if not view.binding_ready else "missing"
                else:
                    status = "landed"
            view.shots.append(
                EditingShotView(
                    director_shot_key=shot.shot_key,
                    storyboard_shot_id=storyboard_shot_id,
                    act_id=shot.act_id,
                    item_ids=item_ids,
                    status=status,
                    actual_duration_ms=actual_duration,
                    source_media_id=shot.source.media_id,
                    user_modified=any(item.user_modified for item in items),
                    locked=any(item.track_locked for item in items),
                )
            )

        mapped_item_ids = {
            item_id for shot in view.shots for item_id in shot.item_ids
        }
        view.orphans = [
            item
            for item in item_views
            if item.kind == "clip"
            and item.item_id not in mapped_item_ids
            and (not item.shot_id or item.shot_id not in mapped_storyboard_ids)
        ]

        if not view.binding_ready:
            view.warnings.append(
                "剪辑工程还没有导演镜头绑定；可以生成指令，但不能可靠应用"
            )
        if view.orphans:
            view.warnings.append(
                f"有 {len(view.orphans)} 个片段不属于任何导演镜头，修改时默认保护"
            )
        if any(item.speed and item.speed != 1.0 for item in item_views):
            view.warnings.append("部分片段有变速，摘要时长按平均速度估算")
        return view