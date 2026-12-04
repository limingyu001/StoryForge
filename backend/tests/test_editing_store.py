from __future__ import annotations

import json
import threading

import pytest

from app.core.exceptions import (
    EditingDocumentTooLargeError,
    EditingDocumentUnrecoverableError,
    EditingProjectBusyError,
)
from editing_helpers import PROJECT_ID, make_document, make_store


def test_first_write_creates_main_without_backup(storage) -> None:
    store = make_store(storage)
    document = make_document()
    store.write(document)

    main = storage.editing_document_path(PROJECT_ID)
    backup = storage.editing_backup_path(PROJECT_ID)
    assert main.is_file()
    assert not backup.exists()
    payload = json.loads(main.read_text(encoding="utf-8"))
    assert payload["document_type"] == "storyforge.editing_project"
    assert payload["project_id"] == PROJECT_ID


def test_unknown_fields_survive_store_roundtrip(storage) -> None:
    store = make_store(storage)
    document = make_document()
    document.extensions["future"] = {"x": 1}
    document.future_top_level = {"keep": True}

    store.write(document)
    restored, recovered_from = store.read_or_recover(PROJECT_ID)

    assert recovered_from is None
    dumped = restored.model_dump(mode="json")
    assert dumped["extensions"]["future"] == {"x": 1}
    assert dumped["future_top_level"] == {"keep": True}


def test_second_write_creates_backup(storage) -> None:
    store = make_store(storage)
    document = make_document()
    store.write(document)

    document.meta.revision = 2
    store.write(document)

    backup = storage.editing_backup_path(PROJECT_ID)
    assert backup.is_file()
    backup_payload = json.loads(backup.read_text(encoding="utf-8"))
    assert backup_payload["meta"]["revision"] == 1


def test_failed_replace_keeps_original_file(storage, monkeypatch) -> None:
    store = make_store(storage)
    document = make_document()
    store.write(document)
    main = storage.editing_document_path(PROJECT_ID)
    original = main.read_text(encoding="utf-8")

    document.meta.revision = 2

    def boom(source, destination):
        raise OSError("replace failed")

    monkeypatch.setattr("app.editing.store.os.replace", boom)
    with pytest.raises(OSError):
        store.write(document)

    assert main.read_text(encoding="utf-8") == original
    assert not list(storage.editing_dir(PROJECT_ID).glob("project.json.tmp.*"))


def test_corrupt_main_recovers_from_backup(storage) -> None:
    store = make_store(storage)
    document = make_document()
    store.write(document)
    document.meta.revision = 2
    store.write(document)

    main = storage.editing_document_path(PROJECT_ID)
    main.write_text("{ not json", encoding="utf-8")

    restored, recovered_from = store.read_or_recover(PROJECT_ID)
    assert recovered_from == "backup"
    assert restored.meta.revision == 1


def test_recovery_write_does_not_overwrite_good_backup(storage) -> None:
    store = make_store(storage)
    document = make_document()
    store.write(document)
    document.meta.revision = 2
    store.write(document)

    main = storage.editing_document_path(PROJECT_ID)
    main.write_text("{ broken", encoding="utf-8")
    restored, recovered_from = store.read_or_recover(PROJECT_ID)
    assert recovered_from == "backup"

    recovered = store.recovered_document(restored)
    store.write(recovered, backup_current=False)

    reloaded_main = json.loads(
        storage.editing_document_path(PROJECT_ID).read_text(encoding="utf-8")
    )
    reloaded_backup = json.loads(
        storage.editing_backup_path(PROJECT_ID).read_text(encoding="utf-8")
    )
    assert reloaded_main["meta"]["revision"] == 2
    assert reloaded_main["sequences"][0]["revision"] == 2
    assert reloaded_main["assets"]["revision"] == 2
    assert reloaded_backup["meta"]["revision"] == 1


def test_lock_timeout_raises_busy(storage) -> None:
    store = make_store(storage, timeout=0.2)
    started = threading.Event()
    release = threading.Event()

    def hold_lock() -> None:
        with store.lock(PROJECT_ID):
            started.set()
            release.wait(2)

    thread = threading.Thread(target=hold_lock)
    thread.start()
    try:
        assert started.wait(2)
        with pytest.raises(EditingProjectBusyError):
            with store.lock(PROJECT_ID):
                pass
    finally:
        release.set()
        thread.join(timeout=2)


def test_document_too_large_is_rejected(storage) -> None:
    store = make_store(storage, max_document_bytes=200)
    with pytest.raises(EditingDocumentTooLargeError):
        store.write(make_document())
    assert not storage.editing_document_path(PROJECT_ID).exists()


def test_stale_temp_files_are_cleaned(storage) -> None:
    store = make_store(storage)
    editing_dir = storage.ensure_editing_dir(PROJECT_ID)
    stale = editing_dir / "project.json.tmp.deadbeef"
    stale.write_text("stale", encoding="utf-8")
    backup = editing_dir / "project.json.bak"
    backup.write_text("{}", encoding="utf-8")

    store.cleanup_temp_files(PROJECT_ID)

    assert not stale.exists()
    assert backup.exists()


def test_read_tolerates_bom(storage) -> None:
    document = make_document()
    main = storage.editing_document_path(PROJECT_ID)
    main.parent.mkdir(parents=True, exist_ok=True)
    main.write_text(
        json.dumps(document.model_dump(mode="json"), ensure_ascii=False),
        encoding="utf-8-sig",
    )

    store = make_store(storage)
    restored, recovered_from = store.read_or_recover(PROJECT_ID)
    assert recovered_from is None
    assert restored.project_id == PROJECT_ID


def test_missing_main_and_backup_is_unrecoverable(storage) -> None:
    store = make_store(storage)
    with pytest.raises(EditingDocumentUnrecoverableError):
        store.read_or_recover(PROJECT_ID)