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
import shutil
import subprocess
import tempfile

from app.rendering.ffmpeg_filters import build_ffmpeg_filter_plan
from app.rendering.filters import compile_filter_chain
from app.schemas.editing import EffectParam
from editing_helpers import make_item


def _render_filter_via_ffmpeg(frame: Image.Image, item) -> Image.Image:
    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg is required")
    with tempfile.TemporaryDirectory(prefix="sf-filter-test-") as directory:
        root = Path(directory)
        source = root / "in.png"
        target = root / "out.png"
        frame.convert("RGBA").save(source)
        plan = build_ffmpeg_filter_plan(
            compile_filter_chain(item),
            pixel_scale=1.0,
            directory=root,
            stem=item.id,
        )
        command = [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-i",
            str(source),
            "-vf",
            ",".join(["format=rgba", *plan.filters]),
            "-frames:v",
            "1",
            "-update",
            "1",
            str(target),
        ]
        subprocess.run(
            command,
            cwd=str(plan.cwd) if plan.cwd is not None else None,
            check=True,
        )
        with Image.open(target) as opened:
            return opened.convert("RGBA").copy()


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
    frame = Image.new("RGBA", (1, 1), (255, 0, 0, 255))
    result = _render_filter_via_ffmpeg(frame, item).getpixel((0, 0))
    # Rec.709 red luma = 0.2126 -> 54/255 after rounding.
    assert result[0] == result[1] == result[2] == pytest.approx(54, abs=1)
    assert result[3] == 255

    item.effects[0].params["strength"] = EffectParam(mode="static", value=0.0)
    assert _render_filter_via_ffmpeg(frame, item).getpixel((0, 0)) == (
        255,
        0,
        0,
        255,
    )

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


def test_builtin_spatial_and_lut_specs() -> None:
    specs = effect_specs()
    assert specs["soft_blur"]["renderer"]["spatial"][0]["kind"] == "gaussian_blur"
    assert specs["sharpen"]["renderer"]["spatial"][0]["kind"] == "sharpen"
    assert specs["warm_lut"]["renderer"]["lut_size"] == 17
    assert specs["color_correct"]["kind"] == "filter"


def test_blur_sharpen_lut_and_color_correct_render() -> None:
    def make_filter_item(type_name: str, **params):
        item = make_item()
        item.effects = [
            EffectInstance(
                id="fx_0123456789ab",
                type=type_name,
                enabled=True,
                params={
                    name: EffectParam(mode="static", value=value)
                    for name, value in params.items()
                },
            )
        ]
        return item

    blur_item = make_filter_item("soft_blur", radius=4)
    sharp_item = make_filter_item("sharpen", amount=1.0)
    lut_item = make_filter_item("warm_lut", strength=1.0)
    correct_item = make_filter_item(
        "color_correct",
        exposure=1.0,
        contrast=1.0,
        saturation=1.0,
        temperature=0,
    )

    canvas = Image.new("RGB", (41, 41), (20, 20, 20))
    canvas.putpixel((20, 20), (255, 255, 255))
    blurred = _render_filter_via_ffmpeg(canvas.convert("RGBA"), blur_item)
    assert blurred.getpixel((18, 20))[0] > 20
    assert blurred.getpixel((0, 0))[0] <= blurred.getpixel((18, 20))[0]

    sharpened = _render_filter_via_ffmpeg(canvas.convert("RGBA"), sharp_item)
    assert sharpened.getpixel((20, 20))[0] >= 255

    red = Image.new("RGBA", (1, 1), (255, 0, 0, 255))
    lutted = _render_filter_via_ffmpeg(red, lut_item).getpixel((0, 0))
    assert lutted[0] == 255
    assert lutted[1] < lutted[0]
    assert lutted[2] < lutted[1]

    grey = Image.new("RGBA", (1, 1), (64, 64, 64, 255))
    corrected = _render_filter_via_ffmpeg(grey, correct_item).getpixel((0, 0))
    assert corrected[0] == pytest.approx(128, abs=2)
    assert corrected[1] == pytest.approx(128, abs=2)
    assert corrected[2] == pytest.approx(128, abs=2)


def test_lut_binary_payload() -> None:
    from app.effect_library.registry import get_effect_library

    data = get_effect_library().filter_lut_bytes("warm_lut")
    assert data is not None
    assert len(data) == 17**3 * 4


def test_lut_api_endpoint(api_client, project_media) -> None:
    project_id, _ = project_media
    api_client.get(f"/api/projects/{project_id}/editing")
    response = api_client.get(
        f"/api/projects/{project_id}/editing/effects/luts/warm_lut"
    )
    assert response.status_code == 200
    assert response.headers["x-lut-size"] == "17"
    assert len(response.content) == 17**3 * 4

    missing = api_client.get(
        f"/api/projects/{project_id}/editing/effects/luts/mono"
    )
    assert missing.status_code == 404
