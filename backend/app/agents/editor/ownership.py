"""Classify who owns the current timeline before a first cut replaces it.

"``shot_map`` is empty" is not a safe first-cut signal: a user-built or mixed
timeline would be wiped just as readily as a pristine one. Callers must
classify first, then decide whether replace is allowed.
"""

from __future__ import annotations

from dataclasses import dataclass

EMPTY = "empty"
DIRECTOR_FIRST_CUT = "director_first_cut"
USER_BUILT = "user_built"
MIXED = "mixed"
UNBOUND = "unbound"

# Replace-mode first cut is only implicit on an empty timeline.
REPLACE_BLOCKED_STATES = frozenset(
    {DIRECTOR_FIRST_CUT, USER_BUILT, MIXED, UNBOUND}
)


@dataclass(frozen=True)
class TimelineOwnership:
    state: str
    item_count: int
    user_item_count: int
    director_item_count: int
    other_item_count: int
    shot_count: int
    binding_plan_job_id: str | None = None
    binding_plan_revision: int | None = None
    first_cut_at: str | None = None

    @property
    def is_empty(self) -> bool:
        return self.state == EMPTY

    @property
    def requires_allow_replace(self) -> bool:
        return self.state in REPLACE_BLOCKED_STATES

    def summary(self) -> str:
        if self.state == EMPTY:
            return "时间线是空的"
        if self.state == DIRECTOR_FIRST_CUT:
            return (
                f"时间线已由导演方案铺设（{self.shot_count} 个镜头），"
                "再次铺设是修订而不是首剪"
            )
        if self.state == USER_BUILT:
            return (
                f"时间线有 {self.item_count} 个片段，但没有导演绑定，"
                "看起来是手工搭建"
            )
        if self.state == MIXED:
            return (
                f"时间线混合了导演片段和用户/其他片段"
                f"（导演 {self.director_item_count}，用户 {self.user_item_count}，"
                f"其它 {self.other_item_count}）"
            )
        return f"时间线有 {self.item_count} 个未绑定片段"


def _director_item_ids(shot_map: dict, linked_groups) -> set[str]:
    ids: set[str] = set()
    for entry in shot_map.values():
        if not isinstance(entry, dict):
            continue
        for key in ("clip_item_ids", "text_item_ids", "item_ids"):
            values = entry.get(key)
            if isinstance(values, list):
                ids.update(str(value) for value in values)
    # Native audio created by the first cut is linked to the bound video clip
    # but not listed in shot_map; it still belongs to the director's cut.
    for group in linked_groups:
        if ids.intersection(group.item_ids):
            ids.update(group.item_ids)
    return ids


def classify_timeline_ownership(document, sequence=None) -> TimelineOwnership:
    sequences = [sequence] if sequence is not None else list(document.sequences)
    items = [
        item
        for seq in sequences
        for track in seq.tracks
        for item in track.items
    ]
    binding = (
        document.extensions.get("director")
        if document.extensions
        else None
    )
    binding = binding if isinstance(binding, dict) else {}
    shot_map = binding.get("shot_map")
    shot_map = shot_map if isinstance(shot_map, dict) else {}
    first_cut_at = binding.get("first_cut_at")
    linked_groups = [
        group for seq in sequences for group in seq.linked_groups
    ]
    director_ids = _director_item_ids(shot_map, linked_groups)

    user_count = 0
    director_count = 0
    other_count = 0
    for item in items:
        if item.id in director_ids:
            director_count += 1
        elif (
            item.provenance.created_by == "user"
            or item.provenance.updated_by == "user"
        ):
            user_count += 1
        else:
            other_count += 1

    plan_job_id = binding.get("plan_job_id")
    plan_revision = binding.get("plan_revision")

    if not items:
        state = EMPTY
    elif shot_map and first_cut_at:
        state = DIRECTOR_FIRST_CUT if other_count == 0 else MIXED
    elif shot_map:
        state = MIXED
    elif user_count:
        state = USER_BUILT
    else:
        state = UNBOUND

    return TimelineOwnership(
        state=state,
        item_count=len(items),
        user_item_count=user_count,
        director_item_count=director_count,
        other_item_count=other_count,
        shot_count=len(shot_map),
        binding_plan_job_id=(
            str(plan_job_id) if isinstance(plan_job_id, str) else None
        ),
        binding_plan_revision=(
            plan_revision if isinstance(plan_revision, int) else None
        ),
        first_cut_at=first_cut_at if isinstance(first_cut_at, str) else None,
    )


__all__ = [
    "DIRECTOR_FIRST_CUT",
    "EMPTY",
    "MIXED",
    "REPLACE_BLOCKED_STATES",
    "TimelineOwnership",
    "UNBOUND",
    "USER_BUILT",
    "classify_timeline_ownership",
]