"""Context assembled for one director conversation turn."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.agents.director.contracts import Act, DirectorInput, DirectorPlan
from app.agents.director.editing_view import EditingView
from app.agents.director.index_view import IndexView
from app.agents.director.revision_contracts import (
    EditTarget,
    ResolvedTarget,
    RevisionIntent,
    SelectionContext,
)
from app.agents.director.session_state import SessionState
from app.agents.editor.contracts import EditingAgentCapabilities


@dataclass
class RevisionContext:
    project_id: str
    session_id: str
    inp: DirectorInput
    plan: DirectorPlan
    view: IndexView
    editing: EditingView
    state: SessionState
    editing_revision: int = 0
    selection: SelectionContext | None = None
    recent_messages: list[dict[str, Any]] = field(default_factory=list)
    capabilities: EditingAgentCapabilities | None = None

    # -- lookups ---------------------------------------------------------

    def find_shot(self, shot_key: str):
        return next(
            (shot for shot in self.plan.shots if shot.shot_key == shot_key),
            None,
        )

    def find_act(self, act_id: str) -> Act | None:
        return next(
            (act for act in self.plan.story.acts if act.act_id == act_id),
            None,
        )

    def shots_for_act(self, act_id: str) -> list:
        return [shot for shot in self.plan.shots if shot.act_id == act_id]

    def protected_item_ids(self) -> set[str]:
        return {
            item.item_id
            for item in self.editing.items
            if item.user_modified or item.track_locked
        }

    # -- target resolution ----------------------------------------------

    def resolve_targets(self, intent: RevisionIntent) -> list[ResolvedTarget]:
        raw_targets = list(intent.targets)
        if not raw_targets and self.selection is not None:
            raw_targets = self._targets_from_selection(self.selection)

        resolved: list[ResolvedTarget] = []
        for target in raw_targets:
            item = self._resolve_one(target)
            if item is not None:
                resolved.append(item)
        return resolved

    def _targets_from_selection(self, selection: SelectionContext) -> list[EditTarget]:
        targets: list[EditTarget] = []
        for item_id in selection.item_ids:
            targets.append(EditTarget(type="item", item_id=item_id))
        for storyboard_shot_id in selection.storyboard_shot_ids:
            shot = next(
                (
                    view
                    for view in self.editing.shots
                    if view.storyboard_shot_id == storyboard_shot_id
                ),
                None,
            )
            if shot and shot.director_shot_key:
                targets.append(
                    EditTarget(type="shot", shot_key=shot.director_shot_key)
                )
        if selection.time_range_ms and len(selection.time_range_ms) == 2:
            targets.append(
                EditTarget(
                    type="time_range",
                    time_range_ms=list(selection.time_range_ms),
                )
            )
        if selection.act_id:
            targets.append(EditTarget(type="act", act_id=selection.act_id))
        return targets

    def _resolve_one(self, target: EditTarget) -> ResolvedTarget | None:
        if target.type == "global":
            return ResolvedTarget(
                target=target,
                description=target.description or "全片",
            )

        if target.type == "act":
            if not target.act_id or self.find_act(target.act_id) is None:
                return None
            shot_keys = [
                shot.shot_key for shot in self.shots_for_act(target.act_id)
            ]
            return ResolvedTarget(
                target=target,
                act_ids=[target.act_id],
                shot_keys=shot_keys,
                description=target.description or f"第 {target.act_id} 幕",
            )

        if target.type == "shot":
            if target.shot_key and self.find_shot(target.shot_key) is not None:
                shot = self.find_shot(target.shot_key)
                return ResolvedTarget(
                    target=target,
                    shot_keys=[target.shot_key],
                    act_ids=[shot.act_id] if shot else [],
                    description=target.description
                    or f"镜头 {target.shot_key}",
                )
            if target.item_id:
                return self._resolve_item(target, target.item_id)
            return None

        if target.type in {"item", "text_overlay"}:
            if not target.item_id:
                return None
            return self._resolve_item(target, target.item_id)

        if target.type == "time_range":
            if not target.time_range_ms or len(target.time_range_ms) != 2:
                return None
            start, end = int(target.time_range_ms[0]), int(target.time_range_ms[1])
            if end <= start:
                return None
            items = self.editing.items_overlapping(start, end)
            if not items:
                return None
            item_ids = [item.item_id for item in items]
            shot_keys = self._shot_keys_for_items(item_ids)
            return ResolvedTarget(
                target=target,
                item_ids=item_ids,
                shot_keys=shot_keys,
                description=target.description
                or f"时间范围 {start}–{end}ms",
            )

        return None

    def _resolve_item(
        self, target: EditTarget, item_id: str
    ) -> ResolvedTarget | None:
        item = self.editing.find_item(item_id)
        if item is None:
            return None
        shot_keys = self._shot_keys_for_items([item_id])
        return ResolvedTarget(
            target=target,
            item_ids=[item_id],
            shot_keys=shot_keys,
            description=target.description or f"片段 {item_id}",
        )

    def _shot_keys_for_items(self, item_ids: list[str]) -> list[str]:
        wanted = set(item_ids)
        return [
            shot.director_shot_key
            for shot in self.editing.shots
            if shot.director_shot_key
            and wanted.intersection(shot.item_ids)
        ]

    # -- prompt ----------------------------------------------------------

    def to_prompt_payload(self) -> dict[str, Any]:
        stats = self.inp.index.get("stats") or {}
        scenes = self.inp.index.get("scenes") or []
        return {
            "project_id": self.project_id,
            "plan": {
                "job_id": self.plan.job_id,
                "plan_revision": self.plan.plan_revision,
                "structure": self.plan.story.structure,
                "logline": self.plan.story.logline,
                "acts": [
                    {
                        "act_id": act.act_id,
                        "purpose": act.purpose,
                        "target_ms": act.target_ms,
                        "media_ids": act.media_ids,
                    }
                    for act in self.plan.story.acts
                ],
                "shots": [
                    {
                        "shot_key": shot.shot_key,
                        "shot_id": shot.shot_id,
                        "act_id": shot.act_id,
                        "role": shot.role,
                        "purpose": shot.purpose,
                        "source": {
                            "media_id": shot.source.media_id,
                            "in_ms": shot.source.in_ms,
                            "out_ms": shot.source.out_ms,
                        },
                        "duration_ms": round(shot.screen_ms),
                        "transition_in": shot.transition_in,
                        "has_subtitle": shot.subtitle is not None,
                    }
                    for shot in self.plan.shots
                ],
            },
            "index": {
                "stats": stats,
                "media": self.inp.index.get("media") or [],
                "scenes": scenes[:80],
                "key_moments": (self.inp.index.get("key_moments") or [])[:40],
                "utterances": (self.inp.index.get("utterances") or [])[:40],
                "overviews": self.inp.index.get("overviews") or {},
            },
            "editing": self.editing.to_prompt_payload(),
            "session_state": self.state.to_prompt_payload(),
            "selection": (
                self.selection.model_dump(mode="json")
                if self.selection is not None
                else None
            ),
            "recent_messages": self.recent_messages[-12:],
            "capabilities": (
                self.capabilities.model_dump(mode="json")
                if self.capabilities is not None
                else None
            ),
        }