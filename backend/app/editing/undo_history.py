from __future__ import annotations

import logging
import shutil
import time
from pathlib import Path

from app.storage.local import LocalStorageService

logger = logging.getLogger(__name__)

MAX_UNDO_ENTRIES = 50


class UndoHistory:
    """Previous-document snapshots used by project-level undo.

    Each user mutation copies the current ``project.json`` into
    ``editing/undo/`` before it is replaced. Files are named with a
    nanosecond timestamp so lexicographic order is chronological. All calls
    happen while the project file lock is held.
    """

    def __init__(self, storage: LocalStorageService) -> None:
        self.storage = storage

    def record(self, project_id: str, document_path: Path) -> Path | None:
        if not document_path.is_file() or document_path.stat().st_size == 0:
            return None
        try:
            undo_dir = self.storage.editing_undo_dir(project_id)
            undo_dir.mkdir(parents=True, exist_ok=True)
            target = undo_dir / f"{time.time_ns():020d}.json"
            shutil.copy2(document_path, target)
            self._prune(undo_dir)
            return target
        except OSError:
            # Undo history is a convenience; never block a legitimate edit.
            logger.warning("Failed to record undo entry for %s", project_id, exc_info=True)
            return None

    def pop(self, project_id: str) -> Path | None:
        """Return the newest entry without deleting it.

        The caller reads/validates the document first and then calls
        :meth:`discard`. Keeping the file until the restore succeeds means a
        read or validation failure does not silently consume the undo point.
        """
        undo_dir = self.storage.editing_undo_dir(project_id)
        if not undo_dir.is_dir():
            return None
        entries = sorted(undo_dir.glob("*.json"))
        return entries[-1] if entries else None

    def discard(self, path: Path | None) -> None:
        if path is None:
            return
        try:
            path.unlink(missing_ok=True)
        except OSError:
            logger.warning("Failed to discard undo entry %s", path.name, exc_info=True)

    @staticmethod
    def _prune(undo_dir: Path) -> None:
        entries = sorted(undo_dir.glob("*.json"))
        overflow = len(entries) - MAX_UNDO_ENTRIES
        for path in entries[: max(0, overflow)]:
            try:
                path.unlink()
            except OSError:
                logger.warning("Failed to prune undo entry %s", path.name, exc_info=True)