from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.core.exceptions import EditingValidationError
from app.editing.transition_catalog import (
    catalog_payload,
    default_params,
    get_spec,
    validate_transition_params,
)
from app.models.project import Project
from app.schemas.editing import (
    AddItemRequest,
    AddTransitionRequest,
    UpdateTransitionRequest,
)

from test_editing_service import _call


def test_catalog_shape_and_defaults() -> None:
    payload = catalog_payload()
    assert payload["version"] == "1.1"
    types = {entry["type"]: entry for entry in payload["types"]}
    assert set(types) == {
        "cross_dissolve",
        "slide",
        "wipe",
        "zoom_dissolve",
        "audio_crossfade",
    }
    assert types["slide"]["renderer"]["kind"] == "slide"
    assert types["wipe"]["params"][1]["default"] == 16
    assert default_params("audio_crossfade") == {"curve": "equal_power"}
    assert get_spec("unknown") is None


def test_catalog_snapshot_matches_docs() -> None:
    path = Path(__file__).resolve().parents[2] / "docs" / "transition-catalog.json"
    snapshot = json.loads(path.read_text(encoding="utf-8"))
    assert snapshot == catalog_payload()


def test_parameter_validation() -> None:
    assert validate_transition_params("slide", {"direction": "left"}) == []
    assert validate_transition_params("slide", {"direction": "diagonal"})
    assert validate_transition_params("wipe", {"softness_px": 200})
    assert validate_transition_params("slide", {"unknown": 1})


def _setup_two_assets(
    service, session_factory, project_id: str, second_media_id: str
):
    with session_factory() as db:
        project = db.get(Project, project_id)
        loaded = service.ensure_document(db, project)
        sequence = loaded.document.sequences[0]
        assets = {asset.source.media_id: asset for asset in loaded.document.assets.items}
        first_asset = next(
            asset
            for asset in loaded.document.assets.items
            if asset.source.media_id != second_media_id
        )
        second_asset = assets[second_media_id]
        return first_asset.id, second_asset.id, sequence.id, sequence.revision


def test_add_transition_between_different_assets(
    sqlite_factory, storage, project_media, analysis_run, second_media, editing_service
) -> None:
    project_id, _ = project_media
    first_asset, second_asset, sequence_id, rev = _setup_two_assets(
        editing_service, sqlite_factory, project_id, second_media
    )
    first = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.add_item(
            db,
            project,
            sequence_id,
            AddItemRequest(
                asset_id=first_asset,
                source_in_ms=1000,
                source_out_ms=6000,
                link_audio=False,
                timeline_start_ms=0,
                expected_revision=rev,
            ),
        ),
    )
    second = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.add_item(
            db,
            project,
            sequence_id,
            AddItemRequest(
                asset_id=second_asset,
                source_in_ms=0,
                source_out_ms=5000,
                link_audio=False,
                timeline_start_ms=5000,
                expected_revision=rev + 1,
            ),
        ),
    )
    transition = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.add_transition(
            db,
            project,
            sequence_id,
            AddTransitionRequest(
                track_id=first.sequence.tracks[0].id,
                from_item_id=first.created_item.id,
                to_item_id=second.created_item.id,
                type="slide",
                duration_ms=600,
                alignment="center",
                params={"direction": "right", "fade": True},
                expected_revision=rev + 2,
            ),
        ),
    )
    added = transition.sequence.transitions[-1]
    assert added.type == "slide"
    assert added.params == {"direction": "right", "fade": True}

    updated = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.update_transition(
            db,
            project,
            sequence_id,
            added.id,
            UpdateTransitionRequest(
                type="wipe",
                params={"direction": "up", "softness_px": 24},
                expected_revision=rev + 3,
            ),
        ),
    )
    changed = updated.sequence.transitions[-1]
    assert changed.type == "wipe"
    assert changed.params == {"direction": "up", "softness_px": 24}


def test_invalid_params_rejected(
    sqlite_factory, storage, project_media, analysis_run, second_media, editing_service
) -> None:
    project_id, _ = project_media
    first_asset, second_asset, sequence_id, rev = _setup_two_assets(
        editing_service, sqlite_factory, project_id, second_media
    )
    first = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.add_item(
            db,
            project,
            sequence_id,
            AddItemRequest(
                asset_id=first_asset,
                source_in_ms=0,
                source_out_ms=4000,
                link_audio=False,
                timeline_start_ms=0,
                expected_revision=rev,
            ),
        ),
    )
    second = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.add_item(
            db,
            project,
            sequence_id,
            AddItemRequest(
                asset_id=second_asset,
                source_in_ms=0,
                source_out_ms=4000,
                link_audio=False,
                timeline_start_ms=4000,
                expected_revision=rev + 1,
            ),
        ),
    )
    with pytest.raises(EditingValidationError):
        _call(
            editing_service,
            sqlite_factory,
            project_id,
            lambda db, project: editing_service.add_transition(
                db,
                project,
                sequence_id,
                AddTransitionRequest(
                    track_id=first.sequence.tracks[0].id,
                    from_item_id=first.created_item.id,
                    to_item_id=second.created_item.id,
                    type="wipe",
                    params={"softness_px": 999},
                    expected_revision=rev + 2,
                ),
            ),
        )


def test_catalog_endpoint(api_client, project_media) -> None:
    project_id, _ = project_media
    api_client.get(f"/api/projects/{project_id}/editing")
    response = api_client.get(
        f"/api/projects/{project_id}/editing/transitions/catalog"
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["version"] == "1.1"
    assert len(payload["types"]) == 5