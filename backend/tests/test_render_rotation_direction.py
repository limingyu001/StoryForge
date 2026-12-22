from __future__ import annotations

import shutil

import numpy as np
import pytest
from PIL import Image

from app.editing.schema import (
    AssetAnalysis,
    AssetProbe,
    AssetSource,
    EditingAsset,
    EditingTrack,
    ItemTransform,
    OverlayItem,
    TransformKeyframe,
)
from app.rendering.engine import render_frame
from editing_helpers import NOW, make_document

requires_ffmpeg = pytest.mark.skipif(
    shutil.which("ffmpeg") is None, reason="ffmpeg is required"
)


def _rotated_overlay_document(storage, *, animated: bool):
    document = make_document(items=[])
    document.sequences[0].format.width = 400
    document.sequences[0].format.height = 400
    project_dir = storage.project_dir(document.project_id)
    assets_dir = project_dir / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)
    image_path = assets_dir / "split.png"
    image = Image.new("RGBA", (200, 100), (0, 0, 255, 255))
    image.paste((255, 0, 0, 255), (0, 0, 100, 100))
    image.save(image_path)

    asset = EditingAsset(
        id="ast_000000000020",
        type="image",
        name="split.png",
        source=AssetSource(
            relative_path="assets/split.png",
            probe=AssetProbe(width=200, height=100),
        ),
        analysis=AssetAnalysis(status="missing"),
        created_at=NOW,
        updated_at=NOW,
    )
    document.assets.items.append(asset)
    if animated:
        transform = ItemTransform(
            rotation=0,
            keyframes={
                "rotation": [
                    TransformKeyframe(at_ms=0, value=90, easing="linear")
                ]
            },
        )
    else:
        transform = ItemTransform(rotation=90)
    item = OverlayItem(
        id="itm_000000000020",
        kind="overlay",
        timeline_start_ms=0,
        duration_ms=2000,
        asset_id=asset.id,
        fit="contain",
        transform=transform,
        created_at=NOW,
        updated_at=NOW,
    )
    document.sequences[0].tracks.append(
        EditingTrack(
            id="trk_000000000020",
            type="overlay",
            name="O1",
            index=0,
            items=[item],
            created_at=NOW,
            updated_at=NOW,
        )
    )
    return document


def _centroid(image, *, red: bool) -> tuple[float, float]:
    array = np.asarray(image.convert("RGB"), dtype=np.int16)
    if red:
        mask = (array[..., 0] > 150) & (array[..., 1] < 80) & (array[..., 2] < 80)
    else:
        mask = (array[..., 2] > 150) & (array[..., 0] < 80) & (array[..., 1] < 80)
    ys, xs = np.where(mask)
    assert len(xs) > 0
    return float(xs.mean()), float(ys.mean())


@requires_ffmpeg
@pytest.mark.parametrize("animated", [False, True])
def test_overlay_rotation_is_clockwise_like_css(
    storage, editing_config, animated: bool
) -> None:
    document = _rotated_overlay_document(storage, animated=animated)
    frame = render_frame(
        document,
        project_id=document.project_id,
        storage=storage,
        config=editing_config,
        time_ms=500,
        width=200,
        height=200,
    )
    red_x, red_y = _centroid(frame, red=True)
    blue_x, blue_y = _centroid(frame, red=False)
    # The source image is red on the left and blue on the right. CSS rotate(90deg)
    # is clockwise, so the red half must end up above the blue half.
    assert red_y < blue_y - 20
    assert abs(red_x - blue_x) < 15
