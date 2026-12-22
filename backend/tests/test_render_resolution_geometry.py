from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from app.editing.schema import (
    ArtTextContent,
    AssetAnalysis,
    AssetProbe,
    AssetSource,
    EditingAsset,
    EditingTrack,
    ItemTransform,
    OverlayItem,
    TextItem,
    TextItemText,
    TextStyle,
    TextStyleFont,
    Transition,
)
from app.rendering.engine import render_frame, render_video
from app.rendering.filters import CompiledFilter, SpatialOperation
from app.rendering.ffmpeg_filters import build_ffmpeg_filter_plan
from app.rendering.service import RenderService, aspect_ratio_matches
from editing_helpers import (
    NOW,
    PROJECT_ID,
    make_asset,
    make_document,
    make_item,
)

requires_ffmpeg = pytest.mark.skipif(
    shutil.which("ffmpeg") is None, reason="ffmpeg is required"
)
RESVG_BIN = Path(__file__).resolve().parents[1] / "bin" / "resvg.exe"


def _frame(
    document,
    storage,
    config,
    *,
    width: int,
    height: int,
    time_ms: int = 500,
):
    return render_frame(
        document,
        project_id=document.project_id,
        storage=storage,
        config=config,
        time_ms=time_ms,
        width=width,
        height=height,
    )


def _horizontal_document() -> tuple:
    document = make_document()
    document.sequences[0].format.width = 1920
    document.sequences[0].format.height = 1080
    style = TextStyle(
        id="sty_000000000001",
        name="默认字幕",
        font=TextStyleFont(size_px=48),
    )
    document.text_styles = [style]
    document.settings.default_text_style_id = style.id
    item = TextItem(
        id="itm_000000000001",
        kind="text",
        timeline_start_ms=0,
        duration_ms=2000,
        text=TextItemText(
            content="横屏字幕定位", role="subtitle", style_id=style.id
        ),
        transform=ItemTransform(x=120, y=-160),
        created_at=NOW,
        updated_at=NOW,
    )
    subtitle_track = next(
        track
        for track in document.sequences[0].tracks
        if track.type == "subtitle"
    )
    subtitle_track.items.append(item)
    return document, item


def _bright_bbox(image) -> tuple[int, int, int, int]:
    array = np.asarray(image.convert("RGB"), dtype=np.int16)
    ys, xs = np.where(array.max(axis=2) > 40)
    assert len(xs) > 0
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def _red_bbox(image) -> tuple[int, int, int, int]:
    array = np.asarray(image.convert("RGB"), dtype=np.int16)
    mask = (array[..., 0] > 100) & (array[..., 1] < 40) & (array[..., 2] < 40)
    ys, xs = np.where(mask)
    assert len(xs) > 0
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def test_horizontal_text_bbox_survives_reduced_resolution(
    storage, editing_config
) -> None:
    document, _ = _horizontal_document()
    original_box = _bright_bbox(
        _frame(
            document, storage, editing_config, width=1920, height=1080, time_ms=1000
        )
    )
    reduced_box = _bright_bbox(
        _frame(
            document, storage, editing_config, width=960, height=540, time_ms=1000
        )
    )
    assert all(
        abs(a / 2 - b) <= 4 for a, b in zip(original_box, reduced_box)
    )


def _overlay_document(
    storage,
    *,
    size: tuple[int, int] = (400, 100),
    fit: str = "original",
    transform: ItemTransform | None = None,
) -> tuple:
    document = make_document(items=[])
    project_dir = storage.project_dir(document.project_id)
    (project_dir / "assets").mkdir(parents=True, exist_ok=True)
    image_path = project_dir / "assets" / "overlay.png"
    Image.new("RGBA", size, (255, 0, 0, 255)).save(image_path)
    asset = EditingAsset(
        id="ast_000000000010",
        type="image",
        name="overlay.png",
        source=AssetSource(
            relative_path="assets/overlay.png",
            probe=AssetProbe(width=size[0], height=size[1]),
        ),
        analysis=AssetAnalysis(status="missing"),
        created_at=NOW,
        updated_at=NOW,
    )
    document.assets.items.append(asset)
    item = OverlayItem(
        id="itm_000000000010",
        kind="overlay",
        timeline_start_ms=0,
        duration_ms=2000,
        asset_id=asset.id,
        fit=fit,
        transform=transform or ItemTransform(),
        created_at=NOW,
        updated_at=NOW,
    )
    document.sequences[0].tracks.append(
        EditingTrack(
            id="trk_000000000007",
            type="overlay",
            name="O1",
            index=0,
            items=[item],
            created_at=NOW,
            updated_at=NOW,
        )
    )
    return document, item


def test_bitmap_overlay_xy_and_fit_original_scale_with_resolution(
    storage, editing_config
):
    document, _item = _overlay_document(
        storage,
        size=(400, 100),
        fit="original",
        transform=ItemTransform(x=300, y=324),
    )
    for width, height in ((1920, 1080), (1280, 720), (960, 540)):
        box = _red_bbox(
            _frame(
                document,
                storage,
                editing_config,
                width=width,
                height=height,
                time_ms=500,
            )
        )
        kx = width / 1920
        ky = height / 1080
        assert abs((box[2] - box[0]) - round(400 * kx)) <= 1
        assert abs((box[3] - box[1]) - round(100 * ky)) <= 1
        center_x = (box[0] + box[2]) / 2
        center_y = (box[1] + box[3]) / 2
        expected_x = width / 2 + 300 * kx
        expected_y = height / 2 + 324 * ky
        assert abs(center_x - expected_x) <= 1.5
        assert abs(center_y - expected_y) <= 1.5


@pytest.mark.skipif(not RESVG_BIN.is_file(), reason="bundled resvg is required")
def test_art_text_overlay_xy_scales_with_resolution(storage, editing_config):
    document = make_document(items=[])
    document.sequences[0].format.width = 1080
    document.sequences[0].format.height = 1920
    project_dir = storage.project_dir(document.project_id)
    assets_dir = project_dir / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="400" '
        'viewBox="0 0 1200 400"><rect x="0" y="0" width="1200" height="400" '
        'fill="#ff0000"/></svg>'
    )
    (assets_dir / "art.svg").write_text(svg, encoding="utf-8")
    template = EditingAsset(
        id="ast_000000000011",
        type="art_text",
        name="art.svg",
        source=AssetSource(relative_path="assets/art.svg"),
        analysis=AssetAnalysis(status="missing"),
        text={"slots": [], "fonts": []},
        created_at=NOW,
        updated_at=NOW,
    )
    document.assets.items.append(template)
    item = OverlayItem(
        id="itm_000000000011",
        kind="overlay",
        timeline_start_ms=0,
        duration_ms=2000,
        art_text=ArtTextContent(template_asset_id=template.id, slots={}),
        transform=ItemTransform(x=-162, y=-768),
        fit="contain",
        created_at=NOW,
        updated_at=NOW,
    )
    document.sequences[0].tracks.append(
        EditingTrack(
            id="trk_000000000007",
            type="overlay",
            name="O1",
            index=0,
            items=[item],
            created_at=NOW,
            updated_at=NOW,
        )
    )
    config = SimpleNamespace(**vars(editing_config))
    config.resvg_bin = str(RESVG_BIN)
    config.resolved_resvg_bin = str(RESVG_BIN)
    config.resvg_timeout_seconds = 20.0
    boxes = {}
    for size in ((1080, 1920), (540, 960)):
        boxes[size] = _red_bbox(
            _frame(
                document,
                storage,
                config,
                width=size[0],
                height=size[1],
                time_ms=500,
            )
        )
    assert all(
        abs(a * 0.5 - b) <= 2
        for a, b in zip(boxes[(1080, 1920)], boxes[(540, 960)])
    )


def test_gaussian_blur_radius_scales_with_pixel_scale() -> None:
    with tempfile.TemporaryDirectory(prefix="sf-filter-scale-") as directory:
        root = Path(directory)
        chain = [
            CompiledFilter(
                color_ops=(),
                spatial_ops=(SpatialOperation("gaussian_blur", 8.0),),
            )
        ]
        scaled = build_ffmpeg_filter_plan(
            chain, pixel_scale=0.5, directory=root, stem="a"
        ).filters
        explicit = build_ffmpeg_filter_plan(
            [
                CompiledFilter(
                    color_ops=(),
                    spatial_ops=(SpatialOperation("gaussian_blur", 4.0),),
                )
            ],
            pixel_scale=1.0,
            directory=root,
            stem="b",
        ).filters
        assert scaled == explicit


def _solid_video(path: Path, color: str, seconds: float = 1.2) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"color=c={color}:s=320x180:r=30:d={seconds}",
            "-c:v",
            "libx264",
            "-g",
            "1",
            "-pix_fmt",
            "yuv420p",
            str(path),
        ],
        check=True,
    )


@requires_ffmpeg
def test_wipe_softness_scales_with_output_resolution(storage, editing_config):
    document = make_document(items=[])
    project_dir = storage.project_dir(document.project_id)
    _solid_video(project_dir / "source" / "red.mp4", "red")
    _solid_video(project_dir / "source" / "blue.mp4", "blue")
    red = make_asset(
        asset_id="ast_000000000001",
        name="red.mp4",
        relative_path="source/red.mp4",
        duration_ms=1200,
    )
    blue = make_asset(
        asset_id="ast_000000000002",
        media_id="media_000000000002",
        name="blue.mp4",
        relative_path="source/blue.mp4",
        duration_ms=1200,
    )
    document.assets.items = [red, blue]
    track = document.sequences[0].tracks[0]
    first = make_item(
        item_id="itm_000000000001",
        asset_id=red.id,
        start_ms=0,
        in_ms=0,
        out_ms=1000,
    )
    second = make_item(
        item_id="itm_000000000002",
        asset_id=blue.id,
        start_ms=1000,
        in_ms=0,
        out_ms=1000,
    )
    track.items = [first, second]
    document.sequences[0].transitions = [
        Transition(
            id="trn_000000000001",
            track_id=track.id,
            from_item_id=first.id,
            to_item_id=second.id,
            type="wipe",
            duration_ms=500,
            alignment="center",
            params={"direction": "right", "softness_px": 16},
            created_at=NOW,
        )
    ]
    counts = {}
    for width, height in ((1920, 1080), (960, 540)):
        frame = _frame(
            document,
            storage,
            editing_config,
            width=width,
            height=height,
            time_ms=1000,
        )
        row = np.asarray(frame.convert("RGB"), dtype=np.int16)[100]
        mask = (row[:, 0] > 15) & (row[:, 2] > 15)
        counts[width] = int(mask.sum())
    assert 12 <= counts[1920] <= 22, counts
    assert 4 <= counts[960] <= 14, counts
    assert abs(counts[960] - counts[1920] / 2) <= 3, counts


def test_aspect_ratio_guard_rejects_stretched_export(storage, editing_config):
    assert aspect_ratio_matches(1920, 1080, 1280, 720)
    assert aspect_ratio_matches(1920, 1080, 854, 480)
    assert not aspect_ratio_matches(1920, 1080, 640, 480)
    document = make_document(items=[make_item(out_ms=1000)])
    service = RenderService(storage, editing_config)
    with pytest.raises(ValueError, match="宽高比"):
        service.start(
            document.project_id, document, revision=1, width=640, height=480
        )


@requires_ffmpeg
def test_golden_frame_matches_downscaled_full_resolution(
    storage, editing_config
):
    document, _ = _horizontal_document()
    project_dir = storage.project_dir(document.project_id)
    source = project_dir / "source" / "video.mp4"
    source.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=320x180:rate=30",
            "-t",
            "1.5",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(source),
        ],
        check=True,
    )
    document.assets.items.append(
        make_asset(relative_path="source/video.mp4", duration_ms=1500)
    )
    document.sequences[0].tracks[0].items.append(
        make_item(in_ms=0, out_ms=1000)
    )
    assets_dir = project_dir / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)
    Image.new("RGBA", (240, 60), (255, 40, 40, 255)).save(
        assets_dir / "badge.png"
    )
    overlay_asset = EditingAsset(
        id="ast_000000000010",
        type="image",
        name="badge.png",
        source=AssetSource(
            relative_path="assets/badge.png",
            probe=AssetProbe(width=240, height=60),
        ),
        analysis=AssetAnalysis(status="missing"),
        created_at=NOW,
        updated_at=NOW,
    )
    document.assets.items.append(overlay_asset)
    overlay = OverlayItem(
        id="itm_000000000010",
        kind="overlay",
        timeline_start_ms=0,
        duration_ms=1000,
        asset_id=overlay_asset.id,
        fit="original",
        transform=ItemTransform(x=300, y=324),
        created_at=NOW,
        updated_at=NOW,
    )
    document.sequences[0].tracks.append(
        EditingTrack(
            id="trk_000000000007",
            type="overlay",
            name="O1",
            index=0,
            items=[overlay],
            created_at=NOW,
            updated_at=NOW,
        )
    )
    full_frame = _frame(
        document, storage, editing_config, width=1920, height=1080, time_ms=500
    )
    reduced_frame = _frame(
        document, storage, editing_config, width=960, height=540, time_ms=500
    )
    reference = full_frame.resize((960, 540), Image.Resampling.LANCZOS)
    diff = np.abs(
        np.asarray(reference, dtype=np.float32)
        - np.asarray(reduced_frame, dtype=np.float32)
    )
    assert float(diff.mean()) <= 8.0
    assert float(np.percentile(diff, 99)) <= 48.0


@requires_ffmpeg
def test_render_reports_preparation_progress(storage, editing_config, tmp_path):
    document, _ = _video_document(storage)
    events: list[tuple[float, str]] = []
    render_video(
        document,
        project_id=document.project_id,
        storage=storage,
        config=editing_config,
        output_path=tmp_path / "progress.mp4",
        width=160,
        height=90,
        fps=30,
        video_bitrate_kbps=500,
        start_ms=0,
        end_ms=400,
        progress=lambda value, message: events.append((value, message)),
    )
    assert events
    assert events[0][0] <= 0.02
    first_ffmpeg = next(
        (index for index, (value, _message) in enumerate(events) if value >= 0.1),
        None,
    )
    assert first_ffmpeg is not None and first_ffmpeg > 0
    assert any(value < 0.1 for value, _message in events[:first_ffmpeg])
    assert events[-1][0] == pytest.approx(1.0)


def _video_document(storage) -> tuple:
    document = make_document(items=[])
    project_dir = storage.project_dir(document.project_id)
    project_dir.mkdir(parents=True, exist_ok=True)
    source = project_dir / "source" / "video.mp4"
    source.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=160x90:rate=30",
            "-t",
            "0.6",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(source),
        ],
        check=True,
    )
    document = make_document(
        assets=[make_asset(relative_path="source/video.mp4", duration_ms=600)],
        items=[make_item(in_ms=0, out_ms=400)],
    )
    return document, project_dir


@requires_ffmpeg
def test_render_stats_reports_stages(storage, editing_config, tmp_path):
    document, _ = _video_document(storage)
    output = tmp_path / "out.mp4"
    stats_path = tmp_path / "render_stats.json"
    render_video(
        document,
        project_id=document.project_id,
        storage=storage,
        config=editing_config,
        output_path=output,
        width=160,
        height=90,
        fps=30,
        video_bitrate_kbps=500,
        start_ms=0,
        end_ms=400,
        collect_stats=True,
        stats_path=stats_path,
    )
    assert output.is_file() and output.stat().st_size > 0
    stats = json.loads(stats_path.read_text(encoding="utf-8"))
    assert stats["schema"] == "storyforge.render_stats/1"
    assert stats["width"] == 160 and stats["height"] == 90
    assert stats["frames"] == 12
    stages = stats["stages"]
    for name in ("plan", "audio", "ffmpeg"):
        assert name in stages, name
        assert stages[name]["calls"] >= 1, name
    assert stats["render_seconds"] > 0
    assert stats["ms_per_frame"] > 0

    no_stats_path = tmp_path / "no_stats.json"
    render_video(
        document,
        project_id=document.project_id,
        storage=storage,
        config=editing_config,
        output_path=tmp_path / "out_disabled.mp4",
        width=160,
        height=90,
        fps=30,
        video_bitrate_kbps=500,
        start_ms=0,
        end_ms=400,
        collect_stats=False,
        stats_path=no_stats_path,
    )
    assert not no_stats_path.exists()


@requires_ffmpeg
def test_render_service_writes_stats_when_enabled(storage, editing_config):
    document, _ = _video_document(storage)
    config = SimpleNamespace(**vars(editing_config))
    config.render_stats_enabled = True
    service = RenderService(storage, config)
    created = service.start(
        document.project_id,
        document,
        revision=1,
        width=160,
        height=90,
        fps=30,
        video_bitrate_kbps=500,
        start_ms=0,
        end_ms=400,
    )
    current = created
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        loaded = service.get_job(document.project_id, created["job_id"])
        if loaded is not None:
            current = loaded
            if current["status"] in {"completed", "failed"}:
                break
        time.sleep(0.05)
    assert current["status"] == "completed", current.get("error")
    assert current["render_engine"] == "ffmpeg"
    stats_path = (
        storage.render_job_dir(document.project_id, created["job_id"])
        / "render_stats.json"
    )
    assert stats_path.is_file()
    payload = json.loads(stats_path.read_text(encoding="utf-8"))
    assert payload["schema"] == "storyforge.render_stats/1"
    assert payload["width"] == 160 and payload["height"] == 90
    for name in ("plan", "audio", "ffmpeg"):
        assert name in payload["stages"]
