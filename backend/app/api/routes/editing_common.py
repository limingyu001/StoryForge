from __future__ import annotations

from app.editing.projection import build_mutation_read
from app.editing.service import MutationResult
from app.schemas.editing import (
    EditingMutationRead,
    StoryboardMutationRead,
    TranscriptMutationRead,
)


def mutation_read(result: MutationResult) -> EditingMutationRead:
    assert result.sequence is not None
    return build_mutation_read(
        result.document,
        result.sequence,
        created_item=result.created_item,
        created_items=result.created_items,
        updated_items=result.updated_items,
        deleted_item_id=result.deleted_item_id,
        deleted_item_ids=result.deleted_item_ids,
        warnings=result.warnings,
        recovered_from=result.recovered_from,
        idempotent_replay=result.idempotent_replay,
    )


def storyboard_mutation_read(result: MutationResult) -> StoryboardMutationRead:
    payload = result.payload or {}
    return StoryboardMutationRead(
        revision=result.document.meta.revision,
        storyboard_revision=int(payload.get("revision", 1)),
        storyboard=payload,
        warnings=result.warnings,
        recovered_from=result.recovered_from,
        idempotent_replay=result.idempotent_replay,
    )


def transcript_mutation_read(result: MutationResult) -> TranscriptMutationRead:
    return TranscriptMutationRead(
        revision=result.document.meta.revision,
        transcript=result.payload or {},
        warnings=result.warnings,
        idempotent_replay=result.idempotent_replay,
    )