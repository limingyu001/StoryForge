"""Director boundary metadata.

The director conversation keeps a ``shot_key -> timeline item`` map in
``document.extensions.director``. The map is written by the first-cut editor and
read by the director to resolve detail instructions. It is not a timeline
mutation, so it only bumps the document revision.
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
        """Persist director shot bindings without touching timeline items.

        ``binding`` is the ``extensions.director`` payload. The method validates
        every referenced item/storyboard/shot so a broken map cannot make later
        director revisions silently target nothing.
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
            normalized = self._normalize_director_binding(document, binding)
            document.extensions["director"] = normalized
            return self._finalize(
                loaded,
                operation="bind_director",
                summary="更新导演镜头绑定",
                idempotency_key=idempotency_key,
                payload={"binding": normalized},
                change_extra={
                    "plan_revision": normalized.get("plan_revision"),
                },
            )

    @staticmethod
    def _normalize_director_binding(document, binding: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(binding, dict):
            raise EditingValidationError(["导演绑定必须是对象"])

        shot_map = binding.get("shot_map")
        if shot_map is None:
            shot_map = {}
        if not isinstance(shot_map, dict):
            raise EditingValidationError(["shot_map 必须是对象"])

        item_ids = {
            item.id
            for sequence in document.sequences
            for track in sequence.tracks
            for item in track.items
        }
        storyboards = {storyboard.id: storyboard for storyboard in document.storyboards}
        shot_ids = {
            shot.id
            for storyboard in document.storyboards
            for shot in storyboard.shots
        }

        normalized: dict[str, Any] = dict(binding)
        normalized_map: dict[str, dict[str, Any]] = {}
        for shot_key, raw_entry in shot_map.items():
            if not isinstance(shot_key, str) or not shot_key.strip():
                raise EditingValidationError(["shot_map 的 key 必须是非空字符串"])
            if not isinstance(raw_entry, dict):
                raise EditingValidationError(
                    [f"shot_map[{shot_key}] 必须是对象"]
                )
            entry = dict(raw_entry)

            clip_ids = _string_list(entry.get("clip_item_ids"), shot_key, "clip_item_ids")
            text_ids = _string_list(entry.get("text_item_ids"), shot_key, "text_item_ids")
            generic_ids = _string_list(entry.get("item_ids"), shot_key, "item_ids")
            for item_id in [*clip_ids, *text_ids, *generic_ids]:
                if item_id not in item_ids:
                    raise EditingValidationError(
                        [f"shot_map[{shot_key}] 引用了不存在的片段：{item_id}"]
                    )

            storyboard_id = entry.get("storyboard_id")
            if storyboard_id is not None:
                if not isinstance(storyboard_id, str) or not storyboard_id:
                    raise EditingValidationError(
                        [f"shot_map[{shot_key}].storyboard_id 不合法"]
                    )
                if storyboard_id not in storyboards:
                    raise EditingNotFoundError("storyboard", storyboard_id)

            shot_id = entry.get("shot_id") or entry.get("storyboard_shot_id")
            if shot_id is not None:
                if not isinstance(shot_id, str) or not shot_id:
                    raise EditingValidationError(
                        [f"shot_map[{shot_key}].shot_id 不合法"]
                    )
                if shot_id not in shot_ids:
                    raise EditingNotFoundError("shot", shot_id)

            status = entry.get("status") or "landed"
            if status not in _BINDING_STATUSES:
                raise EditingValidationError(
                    [
                        f"shot_map[{shot_key}].status 不合法：{status}；"
                        f"允许 {sorted(_BINDING_STATUSES)}"
                    ]
                )

            entry["clip_item_ids"] = clip_ids
            entry["text_item_ids"] = text_ids
            entry["item_ids"] = generic_ids
            if shot_id is not None:
                # The director contract stores ``shot_id``; keep the explicit
                # ``storyboard_shot_id`` alias for tool callers.
                entry["shot_id"] = shot_id
                entry["storyboard_shot_id"] = shot_id
            entry["status"] = status
            normalized_map[shot_key] = entry

        normalized["shot_map"] = normalized_map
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


def _string_list(value: Any, shot_key: str, field: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or any(
        not isinstance(item, str) or not item for item in value
    ):
        raise EditingValidationError(
            [f"shot_map[{shot_key}].{field} 必须是字符串数组"]
        )
    return list(value)