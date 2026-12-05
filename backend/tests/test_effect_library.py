from __future__ import annotations

import json
from pathlib import Path

import pytest
from PIL import Image

from app.editing.effect_catalog import effect_specs, get_effect_spec
from app.editing.schema import EffectInstance
from app.effect_library.expressions import (
    ExpressionError,
    compile_expression,
    evaluate_expression,
)
from app.effect_library.registry import PACKAGE_ROOT, set_effect_library
from app.rendering.filters import apply_filter_chain, compile_filter_chain
from app.schemas.editing import EffectParam
from editing_helpers import make_item


@pytest.fixture
def custom_library(tmp_path):
    filters = tmp_path / "filters"
    transitions = tmp_path / "transitions"
    filters.mkdir()
    transitions.mkdir()
    (filters / "sepia_soft.json").write_text(
        json.dumps(
            {
                "schema": "storyforge.filter/1",
                "id": "sepia_soft",
                "label": "柔和棕调",
                "description": "library filter",
                "author": "test",
                "version": "1.2.3",
                "targets": ["video"],
                "params": {
                    "strength": {
                        "label": "强度",
                        "type": "number",
                        "min": 0,
                        "max": 1,
                        "default": 0.8,
                    }
                },
                "renderer": {
                    "kind": "color_pipeline",
                    "matrix": [
                        "0.9 + 0.1 * p_strength", 0, 0, 0, 0,
                        0, 0.82, 0, 0, 0,
                        0, 0, 0.62, 0, 0,
                        0, 0, 0, 1, 0,
                    ],
                    "curves": {"r": "clamp(pow(r, 0.95), 0, 1)"},
                    "mix_param": "strength",
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (transitions / "soft_wipe.json").write_text(
        json.dumps(
            {
                "schema": "storyforge.transition/1",
                "type": "soft_wipe",
                "label": "柔和擦除",
                "description": "library transition",
                "author": "test",
                "version": "2.0.0",
                "track_types": ["video"],
                "renderer": {"kind": "wipe"},
                "default_duration_ms": 700,
                "min_duration_ms": 200,
                "max_duration_ms": 2500,
                "default_alignment": "center",
                "alignments": ["center", "start", "end"],
                "params": {
                    "direction": {
                        "label": "方向",
                        "type": "enum",
                        "options": ["left", "right"],
                        "default": "left",
                    },
                    "softness_px": {
                        "label": "柔化",
                        "type": "number",
                        "min": 0,
                        "max": 64,
                        "default": 24,
                    },
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    from app.effect_library.registry import EffectLibrary

    library = EffectLibrary(
        filters_dirs=[
            PACKAGE_ROOT / "manifests" / "filters",
            filters,
        ],
        transitions_dirs=[
            PACKAGE_ROOT / "manifests" / "transitions",
            transitions,
        ],
    )
    set_effect_library(library)
    yield library
    set_effect_library(None)


def test_builtin_filters_and_transitions_are_manifests() -> None:
    specs = effect_specs()
    assert {"warm_film", "mono", "cool_tone", "vivid"} <= set(specs)
    assert specs["mono"]["kind"] == "filter"
    assert specs["mono"]["renderer"]["matrix"]
    assert get_effect_spec("missing_filter") is None


def test_user_filter_manifest_is_merged(custom_library) -> None:
    spec = get_effect_spec("sepia_soft")
    assert spec is not None
    assert spec["source"] == "library"
    assert spec["version"] == "1.2.3"
    assert spec["params"]["strength"]["default"] == 0.8
    assert spec["renderer"]["mix_param"] == "strength"


def test_user_transition_manifest_is_merged(custom_library) -> None:
    from app.editing.transition_catalog import (
        catalog_payload,
        get_spec,
        renderer_kind,
        validate_transition_params,
    )

    spec = get_spec("soft_wipe")
    assert spec is not None
    assert spec["source"] == "library"
    assert renderer_kind("soft_wipe") == "wipe"
    assert validate_transition_params("soft_wipe", {"direction": "left"}) == []
    assert validate_transition_params("soft_wipe", {"direction": "up"})
    payload = catalog_payload()
    entry = next(item for item in payload["types"] if item["type"] == "soft_wipe")
    assert entry["description"] == "library transition"
    assert entry["source"] == "library"


def test_invalid_manifest_is_reported_not_loaded(custom_library) -> None:
    directory = custom_library.filters_dirs[1]
    (directory / "broken.json").write_text(
        json.dumps(
            {
                "schema": "storyforge.filter/1",
                "id": "broken",
                "label": "坏滤镜",
                "renderer": {"kind": "color_pipeline", "matrix": [1]},
            }
        ),
        encoding="utf-8",
    )
    custom_library.ensure_loaded()
    assert get_effect_spec("broken") is None
    assert any("broken.json" in error for error in custom_library.errors)


def test_duplicate_library_id_is_rejected(custom_library) -> None:
    directory = custom_library.filters_dirs[1]
    (directory / "mono_again.json").write_text(
        json.dumps(
            {
                "schema": "storyforge.filter/1",
                "id": "mono",
                "label": "重复黑白",
                "renderer": {
                    "kind": "color_pipeline",
                    "matrix": [1, 0, 0, 0, 0] * 4,
                },
            }
        ),
        encoding="utf-8",
    )
    custom_library.ensure_loaded()
    assert any("重复" in error or "重复" in error for error in custom_library.errors)


def test_expression_whitelist() -> None:
    compiled = compile_expression("clamp(r * 2 + p_amount, 0, 1)", {"r", "p_amount"})
    assert evaluate_expression(compiled, {"r": 0.3, "p_amount": 0.1}) == pytest.approx(0.7)
    with pytest.raises(ExpressionError):
        compile_expression("__import__('os').system('whoami')", set())
    with pytest.raises(ExpressionError):
        compile_expression("r.__class__", {"r"})
    with pytest.raises(ExpressionError):
        compile_expression("unknown_func(r)", {"r"})


def test_filter_matrix_and_curve_render() -> None:
    item = make_item()
    item.effects = [
        EffectInstance(
            id="fx_0123456789ab",
            type="mono",
            enabled=True,
            params={
                "strength": EffectParam(mode="static", value=1.0),
            },
        )
    ]
    chain = compile_filter_chain(item)
    frame = Image.new("RGBA", (1, 1), (255, 0, 0, 255))
    result = apply_filter_chain(frame, chain).getpixel((0, 0))
    # Rec.709 red luma = 0.2126 -> 54/255 after rounding.
    assert result[0] == result[1] == result[2] == pytest.approx(54, abs=1)
    assert result[3] == 255

    item.effects[0].params["strength"] = EffectParam(mode="static", value=0.0)
    chain = compile_filter_chain(item)
    assert apply_filter_chain(frame, chain).getpixel((0, 0)) == (255, 0, 0, 255)

def test_add_library_filter_effect(
    sqlite_factory, project_media, analysis_run, editing_service
) -> None:
    from app.models.project import Project
    from app.schemas.editing import AddEffectRequest, AddItemRequest

    project_id, _ = project_media
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        loaded = editing_service.ensure_document(db, project)
        asset_id = loaded.document.assets.items[0].id
        sequence_id = loaded.document.sequences[0].id
        revision = loaded.document.sequences[0].revision

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        added = editing_service.add_item(
            db,
            project,
            sequence_id,
            AddItemRequest(
                asset_id=asset_id,
                source_out_ms=3000,
                link_audio=False,
                expected_revision=revision,
            ),
        )
    assert added.created_item is not None
    item_id = added.created_item.id

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        result = editing_service.add_effect(
            db,
            project,
            sequence_id,
            item_id,
            AddEffectRequest(
                type="mono",
                params={"strength": EffectParam(mode="static", value=0.5)},
                expected_revision=revision + 1,
            ),
        )
    effect = result.updated_items[0].effects[0]
    assert effect.type == "mono"
    assert effect.params["strength"].value == 0.5


def test_add_custom_transition(
    custom_library,
    sqlite_factory,
    project_media,
    analysis_run,
    editing_service,
) -> None:
    from app.models.project import Project
    from app.schemas.editing import AddItemRequest, AddTransitionRequest

    project_id, _ = project_media
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        loaded = editing_service.ensure_document(db, project)
        asset_id = loaded.document.assets.items[0].id
        sequence_id = loaded.document.sequences[0].id
        revision = loaded.document.sequences[0].revision

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        editing_service.add_item(
            db,
            project,
            sequence_id,
            AddItemRequest(
                asset_id=asset_id,
                source_in_ms=0,
                source_out_ms=2000,
                timeline_start_ms=0,
                link_audio=False,
                expected_revision=revision,
            ),
        )
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        second = editing_service.add_item(
            db,
            project,
            sequence_id,
            AddItemRequest(
                asset_id=asset_id,
                source_in_ms=2000,
                source_out_ms=4000,
                timeline_start_ms=2000,
                link_audio=False,
                expected_revision=revision + 1,
            ),
        )
    assert second.created_item is not None
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        loaded = editing_service.ensure_document(db, project)
        track = next(t for t in loaded.document.sequences[0].tracks if t.type == "video")
        first_item, second_item = track.items[0], track.items[1]
        result = editing_service.add_transition(
            db,
            project,
            sequence_id,
            AddTransitionRequest(
                track_id=track.id,
                from_item_id=first_item.id,
                to_item_id=second_item.id,
                type="soft_wipe",
                duration_ms=700,
                alignment="center",
                params={"direction": "right", "softness_px": 30},
                expected_revision=revision + 2,
            ),
        )
    transition = result.sequence.transitions[0]
    assert transition.type == "soft_wipe"
    assert transition.params["direction"] == "right"
