from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from app.editing.atomic import atomic_write_json, read_json_file
from app.editing.time import utc_now_iso
from app.storage.local import LocalStorageService

logger = logging.getLogger(__name__)

MAX_ENTRIES = 512
TTL_SECONDS = 24 * 60 * 60


def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


class IdempotencyLedger:
    def __init__(
        self,
        storage: LocalStorageService,
        *,
        max_entries: int = MAX_ENTRIES,
        ttl_seconds: int = TTL_SECONDS,
    ) -> None:
        self.storage = storage
        self.max_entries = max_entries
        self.ttl_seconds = ttl_seconds

    def _load(self, project_id: str) -> dict[str, dict[str, Any]]:
        raw = read_json_file(self.storage.editing_idempotency_path(project_id), {})
        if not isinstance(raw, dict):
            return {}
        entries = raw.get("entries", raw)
        if not isinstance(entries, dict):
            return {}
        return {
            key: value
            for key, value in entries.items()
            if isinstance(key, str) and isinstance(value, dict)
        }

    def lookup(self, project_id: str, key: str | None) -> dict[str, Any] | None:
        if not key:
            return None
        entry = self._load(project_id).get(key)
        if entry is None:
            return None
        expires = _parse_time(entry.get("expires_at"))
        if expires is not None and expires <= datetime.now(timezone.utc):
            return None
        return entry

    def delete(self, project_id: str, key: str | None) -> None:
        """Forget one key so a rolled-back apply can be retried.

        Acceptance failures undo the transaction; the key must not keep
        replaying a write that no longer exists on disk.
        """

        if not key:
            return
        entries = self._load(project_id)
        if key not in entries:
            return
        entries.pop(key, None)
        try:
            atomic_write_json(
                self.storage.editing_idempotency_path(project_id),
                {"schema_version": "1.0", "entries": entries},
            )
        except OSError:
            logger.warning(
                "Unable to delete idempotency key for %s",
                project_id,
                exc_info=True,
            )

    def record(
        self,
        project_id: str,
        key: str | None,
        *,
        revision: int,
        result: dict[str, Any],
    ) -> None:
        if not key:
            return
        entries = self._load(project_id)
        now = datetime.now(timezone.utc)
        entries[key] = {
            "revision": revision,
            "result": result,
            "created_at": utc_now_iso(),
            "expires_at": (now + timedelta(seconds=self.ttl_seconds))
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z"),
        }

        if len(entries) > self.max_entries:
            ordered = sorted(
                entries.items(),
                key=lambda item: _parse_time(item[1].get("created_at"))
                or datetime.min.replace(tzinfo=timezone.utc),
                reverse=True,
            )
            entries = dict(ordered[: self.max_entries])

        try:
            atomic_write_json(
                self.storage.editing_idempotency_path(project_id),
                {"schema_version": "1.0", "entries": entries},
            )
        except OSError:
            logger.warning("Unable to write idempotency ledger for %s", project_id, exc_info=True)