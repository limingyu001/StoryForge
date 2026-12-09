"""Conversation-scoped director state.

The director must remember constraints such as "never use this clip again" and
pending artifacts, but the model prompt should stay small. This module keeps
the structured state and produces a compressed payload for prompts.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from app.agents.director.revision_contracts import RevisionIntent


def _dedupe(values: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        text = str(value).strip()
        if text and text not in seen:
            seen.add(text)
            result.append(text)
    return result


@dataclass
class SessionState:
    banned_media_ids: list[str] = field(default_factory=list)
    banned_shot_keys: list[str] = field(default_factory=list)
    style_hints: list[str] = field(default_factory=list)
    must_keep: list[str] = field(default_factory=list)
    must_avoid: list[str] = field(default_factory=list)
    preferences: dict[str, Any] = field(default_factory=dict)
    summary: str = ""
    pending_artifact_ids: list[str] = field(default_factory=list)
    applied_artifact_ids: list[str] = field(default_factory=list)
    last_applied_artifact_id: str | None = None
    last_apply_report: dict[str, Any] | None = None
    needs_reconcile: bool = False
    # The initial "lay the plan as the first cut" offer. It is pending, but it
    # must not block the user from asking for a revision before applying it.
    initial_first_cut_artifact_id: str | None = None

    def merge_intent(self, intent: RevisionIntent) -> None:
        """Persist only the parts the user asked to remember.

        ``this_turn`` changes are carried by the artifact itself; they must not
        leak into later revisions.
        """

        if intent.persistence == "this_turn":
            return

        for target in intent.targets:
            if target.media_id:
                self.banned_media_ids.append(target.media_id)
            if target.shot_key:
                self.banned_shot_keys.append(target.shot_key)
        self.must_keep.extend(intent.desired_outcome.must_keep)
        self.must_avoid.extend(intent.desired_outcome.must_avoid)
        self._dedupe_all()

    def mark_pending(self, artifact_id: str) -> None:
        if artifact_id not in self.pending_artifact_ids:
            self.pending_artifact_ids.append(artifact_id)

    def mark_applied(self, artifact_id: str) -> None:
        self.pending_artifact_ids = [
            item for item in self.pending_artifact_ids if item != artifact_id
        ]
        if artifact_id not in self.applied_artifact_ids:
            self.applied_artifact_ids.append(artifact_id)
        self.last_applied_artifact_id = artifact_id

    def to_prompt_payload(self) -> dict[str, Any]:
        return {
            "banned_media_ids": self.banned_media_ids,
            "banned_shot_keys": self.banned_shot_keys,
            "style_hints": self.style_hints,
            "must_keep": self.must_keep,
            "must_avoid": self.must_avoid,
            "preferences": self.preferences,
            "summary": self.summary,
            "pending_artifact_count": len(self.pending_artifact_ids),
            "last_applied_artifact_id": self.last_applied_artifact_id,
            "needs_reconcile": self.needs_reconcile,
        }

    def to_json(self) -> str:
        return json.dumps(
            {
                "banned_media_ids": self.banned_media_ids,
                "banned_shot_keys": self.banned_shot_keys,
                "style_hints": self.style_hints,
                "must_keep": self.must_keep,
                "must_avoid": self.must_avoid,
                "preferences": self.preferences,
                "summary": self.summary,
                "pending_artifact_ids": self.pending_artifact_ids,
                "applied_artifact_ids": self.applied_artifact_ids,
                "last_applied_artifact_id": self.last_applied_artifact_id,
                "last_apply_report": self.last_apply_report,
                "needs_reconcile": self.needs_reconcile,
                "initial_first_cut_artifact_id": (
                    self.initial_first_cut_artifact_id
                ),
            },
            ensure_ascii=False,
        )

    @classmethod
    def from_json(cls, value: str | None) -> "SessionState":
        if not value:
            return cls()
        try:
            payload = json.loads(value)
        except (TypeError, ValueError):
            return cls()
        if not isinstance(payload, dict):
            return cls()
        state = cls(
            preferences=(
                payload.get("preferences")
                if isinstance(payload.get("preferences"), dict)
                else {}
            ),
            summary=str(payload.get("summary") or ""),
            last_applied_artifact_id=(
                str(payload.get("last_applied_artifact_id"))
                if payload.get("last_applied_artifact_id")
                else None
            ),
            last_apply_report=(
                payload.get("last_apply_report")
                if isinstance(payload.get("last_apply_report"), dict)
                else None
            ),
            needs_reconcile=bool(payload.get("needs_reconcile")),
            initial_first_cut_artifact_id=(
                str(payload.get("initial_first_cut_artifact_id"))
                if payload.get("initial_first_cut_artifact_id")
                else None
            ),
        )
        for attribute in (
            "banned_media_ids",
            "banned_shot_keys",
            "style_hints",
            "must_keep",
            "must_avoid",
            "pending_artifact_ids",
            "applied_artifact_ids",
        ):
            raw = payload.get(attribute)
            if isinstance(raw, list):
                setattr(
                    state,
                    attribute,
                    [str(item) for item in raw if isinstance(item, str)],
                )
        state._dedupe_all()
        return state

    def _dedupe_all(self) -> None:
        self.banned_media_ids = _dedupe(self.banned_media_ids)
        self.banned_shot_keys = _dedupe(self.banned_shot_keys)
        self.style_hints = _dedupe(self.style_hints)
        self.must_keep = _dedupe(self.must_keep)
        self.must_avoid = _dedupe(self.must_avoid)
        self.pending_artifact_ids = _dedupe(self.pending_artifact_ids)
        self.applied_artifact_ids = _dedupe(self.applied_artifact_ids)