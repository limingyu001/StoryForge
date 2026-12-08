from __future__ import annotations

import pytest

from app.editing.schema import (
    TextAnimation,
    TextItem,
    TextItemText,
    TextStyleFont,
    TextVisualStyle,
)
from app.rendering.text_render import (
    evaluate_text_animation,
    render_text_block,
    render_text_layer,
)
from editing_helpers import NOW


def _item(duration_ms: int = 2000) -> TextItem:
    return TextItem(
        id="itm_000000000001",
        kind="text",
        timeline_start_ms=0,
        duration_ms=duration_ms,
        text=TextItemText(content="动画测试"),
        created_at=NOW,
        updated_at=NOW,
    )


def test_animation_none_is_identity() -> None:
    assert evaluate_text_animation(None, 0, 2000) == {
        "opacity": 1.0,
        "offset_y": 0.0,
        "scale": 1.0,
    }
    assert evaluate_text_animation(
        TextAnimation(preset="none"), 0, 2000
    ) == {"opacity": 1.0, "offset_y": 0.0, "scale": 1.0}


def test_fade_preset_curve() -> None:
    animation = TextAnimation(
        preset="fade", in_ms=400, out_ms=400, easing="linear"
    )
    assert evaluate_text_animation(animation, 0, 2000)["opacity"] == pytest.approx(0)
    assert evaluate_text_animation(animation, 200, 2000)["opacity"] == pytest.approx(0.5)
    assert evaluate_text_animation(animation, 500, 2000)["opacity"] == pytest.approx(1)
    assert evaluate_text_animation(animation, 1600, 2000)["opacity"] == pytest.approx(1)
    assert evaluate_text_animation(animation, 1800, 2000)["opacity"] == pytest.approx(0.5)
    assert evaluate_text_animation(animation, 2000, 2000)["opacity"] == pytest.approx(0)


def test_slide_presets_offset_direction() -> None:
    up = TextAnimation(
        preset="slide_up", in_ms=1000, out_ms=0, distance_px=60, easing="linear"
    )
    down = TextAnimation(
        preset="slide_down", in_ms=1000, out_ms=0, distance_px=60, easing="linear"
    )
    assert evaluate_text_animation(up, 0, 2000)["offset_y"] == pytest.approx(60)
    assert evaluate_text_animation(up, 500, 2000)["offset_y"] == pytest.approx(30)
    assert evaluate_text_animation(up, 1000, 2000)["offset_y"] == pytest.approx(0)
    assert evaluate_text_animation(down, 0, 2000)["offset_y"] == pytest.approx(-60)
    assert evaluate_text_animation(down, 500, 2000)["offset_y"] == pytest.approx(-30)


def test_pop_scales_up() -> None:
    animation = TextAnimation(
        preset="pop", in_ms=1000, out_ms=0, easing="linear"
    )
    assert evaluate_text_animation(animation, 500, 2000)["scale"] == pytest.approx(0.925)
    assert evaluate_text_animation(animation, 1000, 2000)["scale"] == pytest.approx(1)


def test_fades_are_clamped_to_item_duration() -> None:
    animation = TextAnimation(
        preset="fade", in_ms=1500, out_ms=1500, easing="linear"
    )
    # out_ms is clamped to duration - in_ms, so 1500 + 500 on a 2000ms item.
    assert evaluate_text_animation(animation, 0, 2000)["opacity"] == pytest.approx(0)
    assert evaluate_text_animation(animation, 1499, 2000)["opacity"] < 1
    assert evaluate_text_animation(animation, 1500, 2000)["opacity"] == pytest.approx(1)
    assert evaluate_text_animation(animation, 1750, 2000)["opacity"] == pytest.approx(0.5)
    assert evaluate_text_animation(animation, 2000, 2000)["opacity"] == pytest.approx(0)


def test_zero_length_fades_do_not_divide_by_zero() -> None:
    animation = TextAnimation(preset="fade", in_ms=0, out_ms=0)
    assert evaluate_text_animation(animation, 0, 2000)["opacity"] == 1


def test_render_text_layer_applies_slide_and_opacity() -> None:
    item = _item()
    style = TextVisualStyle(
        font=TextStyleFont(size_px=40),
        animation=TextAnimation(
            preset="slide_up",
            in_ms=1000,
            out_ms=0,
            distance_px=60,
            easing="linear",
        ),
    )
    block = render_text_block(item, style, 640, 360)
    mid = render_text_layer(item, style, 640, 360, 500, block)
    stable = render_text_layer(item, style, 640, 360, 1500, block)
    mid_bbox = mid.getbbox()
    stable_bbox = stable.getbbox()
    assert mid_bbox is not None and stable_bbox is not None
    assert mid_bbox[1] - stable_bbox[1] == pytest.approx(30, abs=2)
    assert mid.getchannel("A").getextrema()[1] == pytest.approx(128, abs=4)

    fade_style = TextVisualStyle(
        font=TextStyleFont(size_px=40),
        animation=TextAnimation(preset="fade", in_ms=300, out_ms=0),
    )
    fade_block = render_text_block(item, fade_style, 640, 360)
    first = render_text_layer(item, fade_style, 640, 360, 0, fade_block)
    assert first.getchannel("A").getextrema()[1] == 0


def test_legacy_empty_animation_dict_is_ignored() -> None:
    style = TextVisualStyle(animation={})
    assert style.animation is None
    unknown = TextVisualStyle(animation={"preset": "typewriter"})
    assert unknown.animation is not None
    assert unknown.animation.preset == "none"


def test_animation_roundtrip_via_item_and_shared_style(
    api_client, project_media, analysis_run
) -> None:
    project_id, _ = project_media
    document = api_client.get(f"/api/projects/{project_id}/editing").json()
    sequence_id = document["sequences"][0]["id"]
    base = (
        f"/api/projects/{project_id}/editing/sequences/{sequence_id}/items"
    )
    added = api_client.post(
        base,
        json={
            "kind": "text",
            "content": "动画测试",
            "duration_ms": 2000,
            "timeline_start_ms": 0,
            "expected_revision": document["revision"],
        },
    )
    assert added.status_code == 201, added.text
    item_id = added.json()["created_item"]["id"]
    revision = added.json()["revision"]

    style = dict(document["text_styles"][0])
    style["animation"] = {
        "preset": "slide_up",
        "in_ms": 500,
        "out_ms": 400,
        "distance_px": 60,
        "easing": "ease_out",
    }
    updated = api_client.patch(
        f"{base}/{item_id}",
        json={"text_style": style, "expected_revision": revision},
    )
    assert updated.status_code == 200, updated.text
    animation = updated.json()["updated_items"][0]["text"]["style"]["animation"]
    assert animation["preset"] == "slide_up"
    assert animation["distance_px"] == 60
    revision = updated.json()["revision"]

    cleared = api_client.patch(
        f"{base}/{item_id}",
        json={"text_style": None, "expected_revision": revision},
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["updated_items"][0]["text"]["style"] is None
    revision = cleared.json()["revision"]

    style_id = document["text_styles"][0]["id"]
    shared = api_client.patch(
        f"/api/projects/{project_id}/editing/text-styles/{style_id}",
        json={
            "animation": {
                "preset": "fade",
                "in_ms": 300,
                "out_ms": 300,
                "distance_px": 0,
                "easing": "linear",
            },
            "expected_revision": revision,
        },
    )
    assert shared.status_code == 200, shared.text
    assert shared.json()["text_style"]["animation"]["preset"] == "fade"
    revision = shared.json()["revision"]

    cleared_shared = api_client.patch(
        f"/api/projects/{project_id}/editing/text-styles/{style_id}",
        json={"animation": None, "expected_revision": revision},
    )
    assert cleared_shared.status_code == 200, cleared_shared.text
    assert cleared_shared.json()["text_style"]["animation"] is None