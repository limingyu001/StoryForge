from __future__ import annotations

import json
import logging
import math
import os
import shutil
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from app.core.exceptions import (
    EditingDocumentTooLargeError,
    EditingDocumentUnrecoverableError,
    EditingProjectBusyError,
)
from app.editing.ids import new_id
from app.editing.paths import normalize_document_paths
from app.editing.schema import EditingDocument, LastWrite
from app.editing.time import utc_now_iso
from app.editing.undo_history import UndoHistory
from app.storage.local import LocalStorageService

logger = logging.getLogger(__name__)

_TMP_PREFIX = "project.json.tmp."


class EditingStore:
    """File lock, read, atomic write and backup recovery for project.json."""

    def __init__(
        self,
        storage: LocalStorageService,
        *,
        lock_timeout_seconds: float = 5.0,
        max_document_bytes: int = 32 * 1024 * 1024,
    ) -> None:
        self.storage = storage
        self.lock_timeout_seconds = lock_timeout_seconds
        self.max_document_bytes = max_document_bytes
        self._thread_locks: dict[str, threading.RLock] = {}
        self._thread_locks_guard = threading.Lock()
        self.undo = UndoHistory(storage)

    # --- Locking ---------------------------------------------------------

    def _thread_lock(self, project_id: str) -> threading.RLock:
        with self._thread_locks_guard:
            lock = self._thread_locks.get(project_id)
            if lock is None:
                lock = threading.RLock()
                self._thread_locks[project_id] = lock
            return lock

    @contextmanager
    def lock(self, project_id: str) -> Iterator[None]:
        """Hold both the in-process and cross-process lock for read-modify-write."""
        thread_lock = self._thread_lock(project_id)
        if not thread_lock.acquire(timeout=self.lock_timeout_seconds):
            raise EditingProjectBusyError()
        try:
            with self._file_lock(project_id):
                yield
        finally:
            thread_lock.release()

    @contextmanager
    def _file_lock(self, project_id: str) -> Iterator[None]:
        lock_path = self.storage.editing_lock_path(project_id)
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(lock_path, os.O_RDWR | os.O_CREAT)
        try:
            if os.fstat(fd).st_size == 0:
                os.write(fd, b"\0")
            self._acquire_os_lock(fd)
            try:
                yield
            finally:
                self._release_os_lock(fd)
        finally:
            os.close(fd)

    def _acquire_os_lock(self, fd: int) -> None:
        deadline = time.monotonic() + self.lock_timeout_seconds
        while True:
            try:
                _try_lock_fd(fd)
                return
            except OSError as exc:
                if time.monotonic() >= deadline:
                    raise EditingProjectBusyError() from exc
                time.sleep(0.05)

    def _release_os_lock(self, fd: int) -> None:
        try:
            _unlock_fd(fd)
        except OSError:
            logger.warning("Failed to release editing file lock", exc_info=True)

    # --- Read ------------------------------------------------------------

    def document_exists(self, project_id: str) -> bool:
        return (
            self.storage.editing_document_path(project_id).exists()
            or self.storage.editing_backup_path(project_id).exists()
        )

    def read_or_recover(self, project_id: str) -> tuple[EditingDocument, str | None]:
        """Return (document, recovered_from). ``recovered_from`` is None/backup."""
        main_path = self.storage.editing_document_path(project_id)
        backup_path = self.storage.editing_backup_path(project_id)

        document = self._read_one(main_path, project_id)
        if document is not None:
            return document, None

        document = self._read_one(backup_path, project_id)
        if document is not None:
            logger.warning(
                "Recovered editing document for %s from %s", project_id, backup_path.name
            )
            return document, "backup"

        raise EditingDocumentUnrecoverableError()

    def _read_one(self, path: Path, project_id: str) -> EditingDocument | None:
        try:
            if not path.is_file():
                return None
            size = path.stat().st_size
            if size > self.max_document_bytes:
                logger.warning(
                    "Editing document %s is too large (%s bytes), skipping", path.name, size
                )
                return None
            text = path.read_text(encoding="utf-8-sig")
            payload = json.loads(text)
            document = normalize_document_paths(EditingDocument.model_validate(payload))
            if document.project_id != project_id:
                logger.warning(
                    "Editing document project_id %s does not match directory %s",
                    document.project_id,
                    project_id,
                )
                return None
            return document
        except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValidationError, ValueError):
            logger.warning("Editing document %s is not readable", path.name, exc_info=True)
            return None

    # --- Write -----------------------------------------------------------

    def write(
        self,
        document: EditingDocument,
        *,
        backup_current: bool = True,
        record_undo: bool = False,
    ) -> dict[str, Any]:
        """Atomically replace project.json; keep the previous copy as .bak.

        ``record_undo`` copies the pre-write document into ``editing/undo/``
        so the last user mutation can be restored by the undo endpoint.

        Returns the serialized payload so callers that also need a diff/changelog
        do not have to ``model_dump`` the document a second time.
        """
        document = normalize_document_paths(document)
        payload = document.model_dump(mode="json")
        if _contains_nonfinite(payload):
            # pydantic would serialize NaN/Infinity as null, which cannot be
            # read back into a float field. Keep the old fail-fast behaviour.
            raise ValueError("文档包含 NaN/Infinity，无法序列化")
        # pydantic-core's Rust serializer is ~5x faster than json.dumps for
        # indent=2 and produces byte-identical output for this model.
        data = document.model_dump_json(indent=2) + "\n"
        encoded = data.encode("utf-8")
        del data
        if len(encoded) > self.max_document_bytes:
            raise EditingDocumentTooLargeError(len(encoded), self.max_document_bytes)

        editing_dir = self.storage.ensure_editing_dir(document.project_id)
        main_path = self.storage.editing_document_path(document.project_id)
        backup_path = self.storage.editing_backup_path(document.project_id)
        tmp_path = editing_dir / f"{_TMP_PREFIX}{uuid.uuid4().hex}"

        undo_path = None
        try:
            with open(tmp_path, "wb") as handle:
                handle.write(encoded)
                handle.flush()
                os.fsync(handle.fileno())

            if record_undo:
                undo_path = self.undo.record(document.project_id, main_path)

            if backup_current and main_path.is_file() and main_path.stat().st_size > 0:
                # A failed backup aborts the write before the main file changes.
                shutil.copy2(main_path, backup_path)

            _replace_with_retry(tmp_path, main_path)
        except Exception:
            # The mutation never landed; do not leave an undo point that would
            # restore a state which was never replaced.
            self.undo.discard(undo_path)
            raise
        finally:
            tmp_path.unlink(missing_ok=True)
        return payload

    def cleanup_temp_files(self, project_id: str) -> None:
        editing_dir = self.storage.editing_dir(project_id)
        if not editing_dir.is_dir():
            return
        for path in editing_dir.glob(f"{_TMP_PREFIX}*"):
            try:
                path.unlink()
            except OSError:
                logger.warning("Failed to remove stale temp file %s", path.name)

    # --- Recovery --------------------------------------------------------

    def recovered_document(self, document: EditingDocument) -> EditingDocument:
        """Copy a backup document and move every revision past the backup value."""
        recovered = document.model_copy(deep=True)
        now = utc_now_iso()
        recovered.meta.revision += 1
        recovered.meta.updated_at = now
        recovered.assets.revision += 1
        for sequence in recovered.sequences:
            sequence.revision += 1
            sequence.updated_at = now
        recovered.meta.last_write = LastWrite(
            revision=recovered.meta.revision,
            transaction_id=new_id("txn"),
            idempotency_key=None,
            actor="system",
            result={"recovered_from": "backup"},
        )
        return recovered


# --- POSIX / Windows advisory locks ----------------------------------------

if os.name == "nt":  # pragma: no cover - exercised on Windows
    import msvcrt

    def _try_lock_fd(fd: int) -> None:
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)

    def _unlock_fd(fd: int) -> None:
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)

else:  # pragma: no cover - exercised on POSIX
    import fcntl

    def _try_lock_fd(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _unlock_fd(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_UN)


def _contains_nonfinite(value: Any) -> bool:
    stack = [value]
    while stack:
        current = stack.pop()
        if isinstance(current, float):
            if not math.isfinite(current):
                return True
        elif isinstance(current, dict):
            stack.extend(current.values())
        elif isinstance(current, list):
            stack.extend(current)
    return False


def _replace_with_retry(source: Path, destination: Path) -> None:
    try:
        os.replace(source, destination)
    except PermissionError:
        # Windows antivirus/indexers can briefly hold the destination open.
        time.sleep(0.1)
        os.replace(source, destination)