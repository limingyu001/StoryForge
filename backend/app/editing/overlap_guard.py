"""Transaction-scoped overlap deferral.

A single transaction may temporarily overlap items while several updates are
applied in sequence, as long as the final state is valid. ``update_item``
operations normally validate against the current track immediately, which makes
"extend this clip, then move the next one" fail on the first operation.

During ``_apply_transaction_operations`` we therefore ignore items that are
also being mutated later in the same transaction. The final document is still
validated by ``validate_document`` before the draft step is committed, so an
invalid batch cannot land.
"""

from __future__ import annotations

from contextvars import ContextVar

TRANSACTION_MUTATED_IDS: ContextVar[frozenset[str]] = ContextVar(
    "storyforge_transaction_mutated_ids",
    default=frozenset(),
)