from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from app.core.exceptions import EditingChangeFeedGapError
from app.editing.time import utc_now_iso
from app.storage.local import LocalStorageService

logger = logging.getLogger(__name__)

MAX_FILE_BYTES = 10 * 1024 * 1024
ROTATED_FILES = 5
MAX_CHANGED_ITEMS = 200
MAX_VALUE_CHARS = 500


def _escape(token: str) -> str:
    return str(token).replace("~", "~0").replace("/", "~1")


def _join(path: str, token: str) -> str:
    return f"{path}/{_escape(token)}"


def diff_documents(
    before: Any, after: Any
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return (RFC6902 ops, changed[]). Arrays are compared by index."""
    ops: list[dict[str, Any]] = []
    changed: list[dict[str, Any]] = []
    _diff(before, after, "", ops, changed)
    return ops, changed


def _diff(
    before: Any,
    after: Any,
    path: str,
    ops: list[dict[str, Any]],
    changed: list[dict[str, Any]],
) -> None:
    # A large document has thousands of unchanged subtrees. Comparing them
    # in C (dict/list equality) and skipping recursion avoids building paths
    # and walking every item for a one-field edit.
    if before == after:
        return

    if isinstance(before, dict) and isinstance(after, dict):
        for key in sorted(set(before) - set(after)):
            child_path = _join(path, key)
            ops.append({"op": "remove", "path": child_path})
            changed.append({"path": child_path, "old": before[key], "new": None})
        for key in sorted(set(after) - set(before)):
            child_path = _join(path, key)
            ops.append({"op": "add", "path": child_path, "value": after[key]})
            changed.append({"path": child_path, "old": None, "new": after[key]})
        for key in sorted(set(before) & set(after)):
            if before[key] != after[key]:
                _diff(before[key], after[key], _join(path, key), ops, changed)
        return

    if isinstance(before, list) and isinstance(after, list):
        common = min(len(before), len(after))
        for index in range(common):
            if before[index] != after[index]:
                _diff(
                    before[index],
                    after[index],
                    _join(path, index),
                    ops,
                    changed,
                )
        for index in range(len(before) - 1, len(after) - 1, -1):
            child_path = _join(path, index)
            ops.append({"op": "remove", "path": child_path})
            changed.append({"path": child_path, "old": before[index], "new": None})
        for index in range(len(before), len(after)):
            child_path = _join(path, index)
            ops.append({"op": "add", "path": child_path, "value": after[index]})
            changed.append({"path": child_path, "old": None, "new": after[index]})
        return

    if before != after:
        ops.append({"op": "replace", "path": path, "value": after})
        changed.append({"path": path, "old": before, "new": after})


class ChangeLog:
    def __init__(self, storage: LocalStorageService) -> None:
        self.storage = storage

    def _paths(self, project_id: str) -> list[Path]:
        base = self.storage.editing_changes_path(project_id)
        return [base, *[base.with_name(f"{base.name}.{index}") for index in range(1, ROTATED_FILES + 1)]]

    def append(
        self,
        project_id: str,
        *,
        revision: int,
        actor: str,
        transaction_id: str,
        op: str,
        summary: str,
        ops: list[dict[str, Any]],
        changed: list[dict[str, Any]],
        extra: dict[str, Any] | None = None,
    ) -> None:
        path = self.storage.editing_changes_path(project_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        self._rotate_if_needed(path)
        record = {
            "revision": revision,
            "at": utc_now_iso(),
            "actor": actor,
            "transaction_id": transaction_id,
            "op": op,
            "summary": summary,
            "ops": ops,
            "changed": changed,
        }
        if extra:
            record.update(extra)
        try:
            with open(path, "a", encoding="utf-8", newline="\n") as handle:
                handle.write(json.dumps(record, ensure_ascii=False, allow_nan=False) + "\n")
        except OSError:
            logger.warning("Unable to append change log for %s", project_id, exc_info=True)

    def _rotate_if_needed(self, path: Path) -> None:
        try:
            if not path.is_file() or path.stat().st_size < MAX_FILE_BYTES:
                return
            for index in range(ROTATED_FILES, 0, -1):
                source = path.with_name(f"{path.name}.{index - 1}") if index > 1 else path
                target = path.with_name(f"{path.name}.{index}")
                if not source.is_file():
                    continue
                if target.exists():
                    target.unlink()
                source.replace(target)
        except OSError:
            logger.warning("Change log rotation failed", exc_info=True)

    def _read_all(self, project_id: str) -> list[dict[str, Any]]:
        records: list[dict[str, Any]] = []
        seen: set[int] = set()
        for path in self._paths(project_id):
            if not path.is_file():
                continue
            try:
                for line in path.read_text(encoding="utf-8-sig").splitlines():
                    if not line.strip():
                        continue
                    try:
                        record = json.loads(line)
                    except json.JSONDecodeError:
                        logger.warning("Skipping corrupt change log line in %s", path.name)
                        continue
                    revision = record.get("revision")
                    if not isinstance(revision, int) or revision in seen:
                        continue
                    seen.add(revision)
                    records.append(record)
            except OSError:
                logger.warning("Unable to read change log %s", path.name)
        records.sort(key=lambda item: item["revision"])
        return records

    def read_since(
        self,
        project_id: str,
        since_revision: int,
        *,
        current_revision: int,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        if since_revision >= current_revision:
            return []
        records: list[dict[str, Any]] | None = None
        if since_revision > 0:
            # The common case is "give me changes since the revision I already
            # have". If the newest tail reaches back to (or before) that
            # revision, older files cannot contain anything newer, so we can
            # avoid parsing the whole rotated feed.
            records = self._tail_records(project_id)
            if records:
                revisions = [record["revision"] for record in records]
                if min(revisions) > since_revision:
                    records = None
        if records is None:
            records = self._read_all(project_id)
        available = [record for record in records if record["revision"] > since_revision]
        if since_revision == 0:
            # Asking for the whole feed is safe even when the log starts after
            # revision 1 (e.g. a migrated P0 project).
            return available[:limit]
        if not available:
            if since_revision < current_revision:
                raise EditingChangeFeedGapError()
            return []
        if available[0]["revision"] > since_revision + 1:
            raise EditingChangeFeedGapError()
        return available[:limit]

    def _tail_records(self, project_id: str) -> list[dict[str, Any]]:
        """Parse the newest feed tail; callers verify it covers their window."""
        for path in self._paths(project_id):
            if not path.is_file():
                continue
            try:
                size = path.stat().st_size
                if size == 0:
                    continue
                with path.open("rb") as handle:
                    handle.seek(max(0, size - _TAIL_READ_BYTES))
                    chunk = handle.read()
            except OSError:
                return []
            records: list[dict[str, Any]] = []
            seen: set[int] = set()
            for line in chunk.decode("utf-8", errors="ignore").splitlines():
                if not line.strip():
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    continue
                revision = record.get("revision") if isinstance(record, dict) else None
                if not isinstance(revision, int) or revision in seen:
                    continue
                seen.add(revision)
                records.append(record)
            records.sort(key=lambda item: item["revision"])
            if records:
                return records
        return []

    def changed_for_conflict(
        self,
        project_id: str,
        *,
        expected_revision: int,
        current_revision: int,
    ) -> list[dict[str, Any]]:
        if expected_revision >= current_revision:
            return []
        try:
            records = self.read_since(
                project_id,
                expected_revision,
                current_revision=current_revision,
                limit=MAX_CHANGED_ITEMS,
            )
        except EditingChangeFeedGapError:
            raise
        except Exception:
            logger.warning("Unable to build conflict diff", exc_info=True)
            return []

        changed: list[dict[str, Any]] = []
        for record in records:
            for item in record.get("changed", [])[:MAX_CHANGED_ITEMS]:
                changed.append(
                    {
                        "path": item.get("path"),
                        "old": _truncate(item.get("old")),
                        "new": _truncate(item.get("new")),
                        "actor": record.get("actor"),
                        "at": record.get("at"),
                    }
                )
                if len(changed) >= MAX_CHANGED_ITEMS:
                    return changed
        return changed

    def latest_revision(self, project_id: str) -> int | None:
        # The workbench polls this on every project read. Reading and parsing
        # the whole (rotated) feed costs ~0.2 s once the log is a few MB, so
        # inspect only the tail of each file. Fall back to the full read when
        # a tail cannot be parsed (corrupt/HUGE last record).
        latest: int | None = None
        for path in self._paths(project_id):
            if not path.is_file():
                continue
            try:
                if path.stat().st_size == 0:
                    continue
            except OSError:
                continue
            revision = _tail_revision(path)
            if revision is None:
                records = self._read_all(project_id)
                return records[-1]["revision"] if records else None
            if latest is None or revision > latest:
                latest = revision
        return latest

    def all_records(self, project_id: str) -> list[dict[str, Any]]:
        return self._read_all(project_id)


_TAIL_READ_BYTES = 1024 * 1024


def _tail_revision(path: Path) -> int | None:
    """Return the newest valid revision in one feed file without reading it all."""
    try:
        size = path.stat().st_size
        with path.open("rb") as handle:
            handle.seek(max(0, size - _TAIL_READ_BYTES))
            chunk = handle.read()
    except OSError:
        return None
    for line in reversed(chunk.decode("utf-8", errors="ignore").splitlines()):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        revision = record.get("revision") if isinstance(record, dict) else None
        if isinstance(revision, int):
            return revision
    return None


def _truncate(value: Any) -> Any:
    if isinstance(value, str) and len(value) > MAX_VALUE_CHARS:
        return value[:MAX_VALUE_CHARS] + "…"
    return value