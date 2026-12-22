from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image

from app.core.exceptions import EditingValidationError
from app.editing.schema import (
    AssetAnalysis,
    AssetProbe,
    AssetSource,
    EditingAsset,
    EditingTrack,
    EffectInstance,
    EffectParam,
    OverlayItem,
)
from app.editing.validation import validate_document
from app.rendering.engine import render_frame
from editing_helpers import NOW, PROJECT_ID, make_document

OVERLAY_TRACK_ID = "trk_" + "7" * 12
OVERLAY_ITEM_ID = "itm_" + "8" * 12
ASSET_ID = "ast_" + "1" * 12
MEDIA_ID = "media_" + "b" * 12


def _document_with_overlay(*, effect: EffectInstance | None = None):
    asset = EditingAsset(
        id=ASSET_ID,
        type="image",
        name="red.png",
        source=AssetSource(
            kind="uploaded",
            media_id=MEDIA_ID,
            relative_path="source/red.png",
            size_bytes=128,
            probe=AssetProbe(width=100, height=100, has_audio=False),
        ),
        analysis=AssetAnalysis(status="missing"),
        created_at=NOW,
        updated_at=NOW,
    )
    document = make_document(assets=[asset])
    item = OverlayItem(
        id=OVERLAY_ITEM_ID,
        timeline_start_ms=0,
        duration_ms=1000,
        asset_id=ASSET_ID,
        fit="original",
        effects=[effect] if effect is not None else [],
        created_at=NOW,
        updated_at=NOW,
    )
    document.sequences[0].tracks.append(
        EditingTrack(
            id=OVERLAY_TRACK_ID,
            type="overlay",
            name="O1",
            index=0,
            items=[item],
        )
    )
    return document


def _mono_effect() -> EffectInstance:
    return EffectInstance(
        id="fx_" + "9" * 12,
        type="mono",
        enabled=True,
        params={"strength": EffectParam(mode="static", value=1.0)},
    )


def _write_red_square(storage) -> Path:
    storage.create_project_structure(PROJECT_ID)
    path = storage.project_dir(PROJECT_ID) / "source" / "red.png"
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGBA", (100, 100), (255, 0, 0, 255)).save(path)
    return path


def test_overlay_effects_are_valid() -> None:
    document = _document_with_overlay(effect=_mono_effect())
    validate_document(document)


def test_overlay_rejects_unknown_effect() -> None:
    document = _document_with_overlay(
        effect=EffectInstance(
            id="fx_" + "9" * 12,
            type="does_not_exist",
            params={},
        )
    )
    with pytest.raises(EditingValidationError):
        validate_document(document)


def test_overlay_effect_is_rendered(storage, editing_config) -> None:
    _write_red_square(storage)
    plain = _document_with_overlay()
    frame = render_frame(
        plain,
        project_id=PROJECT_ID,
        storage=storage,
        config=editing_config,
        time_ms=500,
        width=1920,
        height=1080,
    )
    red = frame.getpixel((960, 540))
    assert red[0] > 200 and red[1] < 20 and red[2] < 20

    filtered = _document_with_overlay(effect=_mono_effect())
    mono = render_frame(
        filtered,
        project_id=PROJECT_ID,
        storage=storage,
        config=editing_config,
        time_ms=500,
        width=1920,
        height=1080,
    ).getpixel((960, 540))
    assert mono[0] > 40
    assert abs(mono[0] - mono[1]) <= 2
    assert abs(mono[1] - mono[2]) <= 2