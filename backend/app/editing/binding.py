"""Director boundary metadata.

The director conversation keeps ``shot_map`` / ``beat_map`` entries pointing at
timeline items in ``document.extensions.director``. The maps are written by the
first-cut editor and read by the director to resolve detail instructions. They
are not timeline mutations, so a binding write only bumps the document revision.
"""

from __future__ import annotations

from typing import Any

from app.core.exceptions import EditingNotFoundError, EditingValidationError
from app.editing.time import utc_now_iso
from app.models.project import Project

_BINDING_STATUSES = {"landed", "missing", "partial", "unbound"}


class BindingMixin:
    def write_director_binding(
        self,
        db,
        project: Project,
        binding: dict[str, Any],
        *,
        expected_revision: int | None = None,
        idempotency_key: str | None = None,
    ):
        """Persist director shot/beat bindings without touching timeline items.

        ``binding`` is the ``extensions.director`` payload. The method validates
        every referenced item/storyboard/shot/beat so a broken map cannot make
        later director revisions silently target nothing.
        """

        with self.store.lock(project.id):
            loaded, replay = self._begin_document_write(
                db,
                project,
                expected_revision=expected_revision,
                idempotency_key=idempotency_key,
            )
            if replay:
                return self._replay_result(loaded)

            document = loaded.document
            normalized = self._apply_director_binding(document, binding)
            return self._finalize(
                loaded,
                operation="bind_director",
                summary="更新导演片段绑定",
                idempotency_key=idempotency_key,
                payload={"binding": normalized},
                change_extra={
                    "plan_revision": normalized.get("plan_revision"),
                },
            )

    @classmethod
    def _apply_director_binding(
        cls, document, binding: dict[str, Any]
    ) -> dict[str, Any]:
        """Mutate ``document.extensions['director']`` and return the payload."""

        normalized = cls._normalize_director_binding(document, binding)
        document.extensions["director"] = normalized
        return normalized

    @staticmethod
    def _normalize_director_binding(document, binding: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(binding, dict):
            raise EditingValidationError(["导演绑定必须是对象"])

        item_ids = {
            item.id
            for sequence in document.sequences
            for track in sequence.tracks
            for item in track.items
        }
        storyboards = {
            storyboard.id: storyboard for storyboard in document.storyboards
        }
        shot_ids = {
            shot.id
            for storyboard in document.storyboards
            for shot in storyboard.shots
        }
        beat_ids = {
            beat.id
            for storyboard in document.storyboards
            for beat in storyboard.beats
        }

        normalized: dict[str, Any] = dict(binding)
        normalized["shot_map"] = _normalize_binding_map(
            binding.get("shot_map"),
            label="shot_map",
            target_label="shot_id",
            target_error="shot",
            item_ids=item_ids,
            storyboard_ids=set(storyboards),
            target_ids=shot_ids,
        )
        normalized["beat_map"] = _normalize_binding_map(
            binding.get("beat_map"),
            label="beat_map",
            target_label="beat_id",
            target_error="beat",
            item_ids=item_ids,
            storyboard_ids=set(storyboards),
            target_ids=beat_ids,
        )
        normalized.setdefault("first_cut_at", utc_now_iso())
        normalized.setdefault("applied_detail_instruction_ids", [])
        if not isinstance(normalized["applied_detail_instruction_ids"], list):
            raise EditingValidationError(
                ["applied_detail_instruction_ids 必须是数组"]
            )
        plan_revision = normalized.get("plan_revision")
        if plan_revision is not None and (
            isinstance(plan_revision, bool)
            or not isinstance(plan_revision, int)
            or plan_revision < 1
        ):
            raise EditingValidationError(["plan_revision 必须是正整数"])
        return normalized


def _normalize_binding_map(
    raw: Any,
    *,
    label: str,
    target_label: str,
    target_error: str,
    item_ids: set[str],
    storyboard_ids: set[str],
    target_ids: set[str],
) -> dict[str, dict[str, Any]]:
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise EditingValidationError([f"{label} 必须是对象"])

    normalized: dict[str, dict[str, Any]] = {}
    for key, raw_entry in raw.items():
        if not isinstance(key, str) or not key.strip():
            raise EditingValidationError([f"{label} 的 key 必须是非空字符串"])
        if not isinstance(raw_entry, dict):
            raise EditingValidationError([f"{label}[{key}] 必须是对象"])
        entry = dict(raw_entry)

        clip_ids = _string_list(
            entry.get("clip_item_ids"), label, key, "clip_item_ids"
        )
        text_ids = _string_list(
            entry.get("text_item_ids"), label, key, "text_item_ids"
        )
        generic_ids = _string_list(
            entry.get("item_ids"), label, key, "item_ids"
        )
        for item_id in [*clip_ids, *text_ids, *generic_ids]:
            if item_id not in item_ids:
                raise EditingValidationError(
                    [f"{label}[{key}] 引用了不存在的片段：{item_id}"]
                )

        storyboard_id = entry.get("storyboard_id")
        if storyboard_id is not None:
            if not isinstance(storyboard_id, str) or not storyboard_id:
                raise EditingValidationError(
                    [f"{label}[{key}].storyboard_id 不合法"]
                )
            if storyboard_id not in storyboard_ids:
                raise EditingNotFoundError("storyboard", storyboard_id)

        target_id = entry.get(target_label) or entry.get(
            f"storyboard_{target_label}"
        )
        if target_id is not None:
            if not isinstance(target_id, str) or not target_id:
                raise EditingValidationError(
                    [f"{label}[{key}].{target_label} 不合法"]
                )
            if target_id not in target_ids:
                raise EditingNotFoundError(target_error, target_id)

        status = entry.get("status") or "landed"
        if status not in _BINDING_STATUSES:
            raise EditingValidationError(
                [
                    f"{label}[{key}].status 不合法：{status}；"
                    f"允许 {sorted(_BINDING_STATUSES)}"
                ]
            )

        entry["clip_item_ids"] = clip_ids
        entry["text_item_ids"] = text_ids
        entry["item_ids"] = generic_ids
        if target_id is not None:
            # Keep the explicit alias for tool callers.
            entry[target_label] = target_id
            entry[f"storyboard_{target_label}"] = target_id
        entry["status"] = status
        normalized[key] = entry
    return normalized


def _string_list(value: Any, label: str, key: str, field: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or any(
        not isinstance(item, str) or not item for item in value
    ):
        raise EditingValidationError(
            [f"{label}[{key}].{field} 必须是字符串数组"]
        )
    return list(value)