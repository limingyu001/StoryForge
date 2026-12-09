from __future__ import annotations

from app.agents.editor.audio_plan import build_duck_envelope
from app.agents.editor.first_cut import compile_first_cut
from app.agents.editor.plan_resolver import resolve_director_plan
from app.models.project import Project
from editing_agent_helpers import make_director_plan


def _document(service, session_factory, project_id: str):
    with session_factory() as db:
        project = db.get(Project, project_id)
        assert project is not None
        return service.ensure_document(db, project).document


def test_duck_envelope_uses_dialogue_intervals() -> None:
    points, warnings = build_duck_envelope(
        1000, 10000, [(3000, 5000)], -10.0
    )
    assert warnings == []
    assert points is not None
    assert [(point.at_ms, point.gain_db) for point in points] == [
        (1800, 0.0),
        (2000, -10.0),
        (4000, -10.0),
        (4400, 0.0),
    ]

    empty, empty_warnings = build_duck_envelope(
        0, 10000, [], -10.0
    )
    assert empty is None
    assert empty_warnings


def test_resolve_plan_maps_media_transitions_and_framing(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, media_id = project_media
    document = _document(editing_service, sqlite_factory, project_id)
    plan = make_director_plan(project_id, media_id)

    resolved = resolve_director_plan(document, plan, storage=storage)

    assert len(resolved.shots) == 3
    assert [shot.asset_id for shot in resolved.shots] == [
        document.assets.items[0].id
    ] * 3
    assert resolved.estimated_duration_ms == 9000
    assert resolved.shots[0].transition_type is None
    assert resolved.shots[1].transition_type == "cross_dissolve"
    assert resolved.shots[1].transition_ms == 500
    assert resolved.shots[2].transition_type == "cross_dissolve"
    assert resolved.shots[1].framing.mode == "crop_center"
    assert resolved.shots[1].framing.scale == 1.2
    assert resolved.shots[2].framing.mode == "kenburns"
    assert resolved.shots[0].subtitle is not None
    assert resolved.shots[0].subtitle.duration_ms == 3000
    assert resolved.shots[0].audio.keep_native is True
    assert resolved.shots[0].has_audio is True
    assert any("fade 转场" in warning for warning in resolved.warnings)
    assert resolved.status == "degraded"


def test_resolve_plan_blocks_missing_asset(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    document = _document(editing_service, sqlite_factory, project_id)
    plan = make_director_plan(project_id, "media_" + "f" * 12)

    resolved = resolve_director_plan(document, plan, storage=storage)

    assert resolved.status == "blocked"
    assert resolved.missing_asset_ids
    assert any("素材不存在" in issue for issue in resolved.issues)


def test_compile_first_cut_builds_clips_texts_transitions_and_binding(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, media_id = project_media
    document = _document(editing_service, sqlite_factory, project_id)
    plan = make_director_plan(project_id, media_id)
    resolved = resolve_director_plan(document, plan, storage=storage)

    compiled = compile_first_cut(
        document,
        plan,
        resolved,
        expected_revision=document.sequences[0].revision,
    )
    request = compiled.request

    assert len([clip for clip in request.clips if clip.track == "v1"]) == 3
    assert len([clip for clip in request.clips if clip.track == "a1"]) == 3
    assert len(request.texts) == 3
    assert len(request.transitions) == 2
    assert len(request.linked_groups) == 3
    assert set(request.director_binding.shot_map) == {
        "shk_a1",
        "shk_b2",
        "shk_c3",
    }
    assert request.texts[0].timeline_start_ms == 0
    assert request.texts[0].duration_ms == 3000
    assert request.texts[1].timeline_start_ms == 3000
    first = next(clip for clip in request.clips if clip.local_id == "clip_shk_a1")
    second = next(clip for clip in request.clips if clip.local_id == "clip_shk_b2")
    third = next(clip for clip in request.clips if clip.local_id == "clip_shk_c3")
    assert first.timeline_start_ms == 0
    assert second.timeline_start_ms == 3000
    assert third.timeline_start_ms == 6000
    assert second.transform is not None and second.transform.scale == 1.2
    assert third.transform is not None
    assert "scale" in third.transform.keyframes
    assert request.transitions[0].from_ref == "clip_shk_a1"
    assert request.transitions[0].to_ref == "clip_shk_b2"


def test_compiled_first_cut_applies_in_one_revision(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, media_id = project_media
    document = _document(editing_service, sqlite_factory, project_id)
    plan = make_director_plan(project_id, media_id)
    resolved = resolve_director_plan(document, plan, storage=storage)
    revision = document.sequences[0].revision
    compiled = compile_first_cut(
        document,
        plan,
        resolved,
        expected_revision=revision,
        idempotency_key="tool-plan-apply-1",
    )

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        with editing_service.write_as("agent"):
            result = editing_service.apply_plan(db, project, compiled.request)

    assert result.sequence is not None
    assert result.sequence.revision == revision + 1
    assert len(result.created_items) == 9
    binding = result.document.extensions["director"]
    assert binding["shot_map"]["shk_a1"]["clip_item_ids"]
    assert binding["shot_map"]["shk_a1"]["text_item_ids"]
    assert binding["shot_map"]["shk_a1"]["status"] == "landed"