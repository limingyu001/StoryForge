from __future__ import annotations

import pytest

from app.core.exceptions import (
    EditingEffectUnsupportedError,
    EditingKeyframesNotSupportedError,
    EditingValidationError,
)
from app.editing.schema import EffectParam
from app.models.project import Project
from app.schemas.editing import (
    AddEffectRequest,
    AddItemRequest,
    AddTransitionRequest,
    SplitClipRequest,
    UpdateEffectRequest,
    UpdateItemRequest,
    UpdateTransitionRequest,
)


def _call(service, session_factory, project_id, operation):
    with session_factory() as db:
        project = db.get(Project, project_id)
        return operation(db, project)


def _bootstrap(service, session_factory, project_id):
    with session_factory() as db:
        project = db.get(Project, project_id)
        loaded = service.ensure_document(db, project)
        document = loaded.document
        return (
            document.assets.items[0].id,
            document.sequences[0].id,
            document.sequences[0].revision,
        )


@pytest.mark.parametrize("kind", ["clip", "text"])
def test_split_clones_effects_for_independent_edits(
    sqlite_factory, project_media, analysis_run, editing_service, kind
) -> None:
    project_id, _ = project_media
    asset_id, sequence_id, revision = _bootstrap(editing_service, sqlite_factory, project_id)
    fields = (
        {"asset_id": asset_id, "source_out_ms": 4000}
        if kind == "clip" else {"content": "字幕", "duration_ms": 4000}
    )
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        added = editing_service.add_item(
            db, project, sequence_id,
            AddItemRequest(
                kind=kind, expected_revision=revision, **fields,
                effects=[{"type": "opacity", "params": {"opacity": {"value": 0.8}}}],
            ),
        )
        original = added.created_items[0]
        if kind == "clip":
            editing_service.add_effect(
                db, project, sequence_id, added.created_items[1].id,
                AddEffectRequest(type="audio_gain", expected_revision=revision + 1),
            )
            revision += 1
        split = editing_service.split_item(
            db, project, sequence_id, original.id,
            SplitClipRequest(at_ms=2000, expected_revision=revision + 1),
        )
        assert split.updated_items[0].effects[0].id == original.effects[0].id
        for left, right in zip(split.updated_items, split.created_items, strict=True):
            assert left.effects[0].id != right.effects[0].id
            assert left.effects[0].params == right.effects[0].params
        right = split.created_items[0]
        changed = editing_service.update_effect(
            db, project, sequence_id, right.id, right.effects[0].id,
            UpdateEffectRequest(enabled=False, expected_revision=split.sequence.revision),
        )
        items = {i.id: i for track in changed.sequence.tracks for i in track.items}
        assert items[original.id].effects[0].enabled
        assert not items[right.id].effects[0].enabled


def test_effect_catalog_static_params_and_keyframe_rejection(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    asset_id, sequence_id, seq_rev = _bootstrap(
        editing_service, sqlite_factory, project_id
    )
    added = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.add_item(
            db,
            project,
            sequence_id,
            AddItemRequest(
                asset_id=asset_id,
                source_out_ms=6000,
                expected_revision=seq_rev,
            ),
        ),
    )
    video_id = added.created_items[0].id
    audio_id = added.created_items[1].id
    catalog = editing_service.effect_catalog()
    types = {entry["type"] for entry in catalog["types"]}
    assert {"opacity", "audio_gain", "color_correct"} <= types
    assert {"warm_film", "mono", "cool_tone", "vivid"} <= types
    assert catalog["version"] == "1.1"

    opacity = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.add_effect(
            db,
            project,
            sequence_id,
            video_id,
            AddEffectRequest(
                type="opacity",
                params={"opacity": EffectParam(mode="static", value=0.8)},
                expected_revision=seq_rev + 1,
            ),
        ),
    )
    effect = opacity.updated_items[0].effects[0]
    assert effect.type == "opacity"
    assert effect.params["opacity"].value == 0.8

    updated = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.update_effect(
            db,
            project,
            sequence_id,
            video_id,
            effect.id,
            UpdateEffectRequest(
                params={"opacity": EffectParam(mode="static", value=0.5)},
                expected_revision=seq_rev + 2,
            ),
        ),
    )
    assert updated.updated_items[0].effects[0].params["opacity"].value == 0.5

    with pytest.raises(EditingKeyframesNotSupportedError):
        _call(
            editing_service,
            sqlite_factory,
            project_id,
            lambda db, project: editing_service.add_effect(
                db,
                project,
                sequence_id,
                video_id,
                AddEffectRequest(
                    type="opacity",
                    params={
                        "opacity": EffectParam(
                            mode="keyframes",
                            keyframes=[{"at_ms": 0, "value": 1}],
                        )
                    },
                    expected_revision=seq_rev + 3,
                ),
            ),
        )
    with pytest.raises(EditingEffectUnsupportedError):
        _call(
            editing_service,
            sqlite_factory,
            project_id,
            lambda db, project: editing_service.add_effect(
                db,
                project,
                sequence_id,
                video_id,
                AddEffectRequest(
                    type="unknown",
                    expected_revision=seq_rev + 3,
                ),
            ),
        )

    audio_gain = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.add_effect(
            db,
            project,
            sequence_id,
            audio_id,
            AddEffectRequest(
                type="audio_gain",
                params={"gain_db": EffectParam(mode="static", value=-18)},
                expected_revision=seq_rev + 3,
            ),
        ),
    )
    audio_item = next(
        item for item in audio_gain.updated_items if item.id == audio_id
    )
    assert audio_item.effects[0].params["gain_db"].value == -18


def test_transition_lifecycle_and_handle_check(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    asset_id, sequence_id, seq_rev = _bootstrap(
        editing_service, sqlite_factory, project_id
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
                asset_id=asset_id,
                source_out_ms=5000,
                link_audio=False,
                expected_revision=seq_rev,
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
                asset_id=asset_id,
                source_in_ms=5000,
                source_out_ms=10000,
                link_audio=False,
                expected_revision=seq_rev + 1,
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
                type="cross_dissolve",
                duration_ms=500,
                alignment="center",
                expected_revision=seq_rev + 2,
            ),
        ),
    )
    transition_id = transition.sequence.transitions[0].id
    assert transition.sequence.transitions[0].duration_ms == 500

    updated = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.update_transition(
            db,
            project,
            sequence_id,
            transition_id,
            UpdateTransitionRequest(
                duration_ms=1000, expected_revision=seq_rev + 3
            ),
        ),
    )
    assert updated.sequence.transitions[0].duration_ms == 1000

    removed = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.remove_transition(
            db,
            project,
            sequence_id,
            transition_id,
            expected_revision=seq_rev + 4,
            idempotency_key=None,
        ),
    )
    assert removed.sequence.transitions == []


def test_transition_accepts_insufficient_handle_with_warning(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    asset_id, sequence_id, seq_rev = _bootstrap(
        editing_service, sqlite_factory, project_id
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
                asset_id=asset_id,
                source_in_ms=0,
                source_out_ms=59900,
                link_audio=False,
                expected_revision=seq_rev,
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
                asset_id=asset_id,
                source_in_ms=55000,
                source_out_ms=60000,
                link_audio=False,
                expected_revision=seq_rev + 1,
            ),
        ),
    )
    added = _call(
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
                type="cross_dissolve",
                duration_ms=500,
                alignment="center",
                expected_revision=seq_rev + 2,
            ),
        ),
    )
    assert added.sequence.transitions
    assert any("冻结画面" in warning for warning in added.warnings)


def test_add_transition_infers_track_when_omitted(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    asset_id, sequence_id, seq_rev = _bootstrap(
        editing_service, sqlite_factory, project_id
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
                asset_id=asset_id,
                source_out_ms=5000,
                link_audio=False,
                expected_revision=seq_rev,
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
                asset_id=asset_id,
                timeline_start_ms=5000,
                source_in_ms=5000,
                source_out_ms=10000,
                link_audio=False,
                expected_revision=seq_rev + 1,
            ),
        ),
    )
    track_id = next(
        track.id
        for track in first.sequence.tracks
        for item in track.items
        if item.id == first.created_item.id
    )
    added = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.add_transition(
            db,
            project,
            sequence_id,
            AddTransitionRequest(
                from_item_id=first.created_item.id,
                to_item_id=second.created_item.id,
                type="cross_dissolve",
                duration_ms=500,
                alignment="center",
                expected_revision=seq_rev + 2,
            ),
        ),
    )
    assert len(added.sequence.transitions) == 1
    assert added.sequence.transitions[0].track_id == track_id


def _two_adjacent_clips_with_transition(
    editing_service, sqlite_factory, project_id
):
    asset_id, sequence_id, seq_rev = _bootstrap(
        editing_service, sqlite_factory, project_id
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
                asset_id=asset_id,
                source_out_ms=5000,
                link_audio=False,
                expected_revision=seq_rev,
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
                asset_id=asset_id,
                timeline_start_ms=5000,
                source_in_ms=5000,
                source_out_ms=10000,
                link_audio=False,
                expected_revision=seq_rev + 1,
            ),
        ),
    )
    added = _call(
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
                type="cross_dissolve",
                duration_ms=500,
                alignment="center",
                expected_revision=seq_rev + 2,
            ),
        ),
    )
    return (
        sequence_id,
        first.created_item.id,
        second.created_item.id,
        seq_rev + 3,
    )


def test_trim_without_ripple_reports_transition_adjacency_detail(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    sequence_id, first_id, second_id, revision = (
        _two_adjacent_clips_with_transition(
            editing_service, sqlite_factory, project_id
        )
    )
    with pytest.raises(EditingValidationError) as excinfo:
        _call(
            editing_service,
            sqlite_factory,
            project_id,
            lambda db, project: editing_service.update_item(
                db,
                project,
                sequence_id,
                first_id,
                UpdateItemRequest(
                    source_out_ms=4500, expected_revision=revision
                ),
            ),
        )
    issues = "\n".join(excinfo.value.issues)
    assert "转场两端必须首尾相接" in issues
    assert first_id in issues
    assert second_id in issues
    assert "空隙 500ms" in issues


def test_trim_with_ripple_keeps_transition_adjacent(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    sequence_id, first_id, second_id, revision = (
        _two_adjacent_clips_with_transition(
            editing_service, sqlite_factory, project_id
        )
    )
    updated = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.update_item(
            db,
            project,
            sequence_id,
            first_id,
            UpdateItemRequest(
                source_out_ms=4500,
                ripple=True,
                expected_revision=revision,
            ),
        ),
    )
    items = {
        item.id: item
        for track in updated.sequence.tracks
        for item in track.items
    }
    assert items[first_id].source.out_ms == 4500
    assert items[second_id].timeline_start_ms == 4500
    assert len(updated.sequence.transitions) == 1


def test_delete_item_removes_related_transition(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    asset_id, sequence_id, seq_rev = _bootstrap(
        editing_service, sqlite_factory, project_id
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
                asset_id=asset_id,
                source_out_ms=5000,
                link_audio=False,
                expected_revision=seq_rev,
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
                asset_id=asset_id,
                source_in_ms=5000,
                source_out_ms=10000,
                link_audio=False,
                expected_revision=seq_rev + 1,
            ),
        ),
    )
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
                type="cross_dissolve",
                duration_ms=500,
                expected_revision=seq_rev + 2,
            ),
        ),
    )
    deleted = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.delete_item(
            db,
            project,
            sequence_id,
            second.created_item.id,
            expected_revision=seq_rev + 3,
            idempotency_key=None,
        ),
    )
    assert deleted.sequence.transitions == []
    assert any("转场" in warning for warning in deleted.warnings)