from __future__ import annotations

import json
import math
import shutil
import subprocess
import wave
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from app.editing.schema import (
    AssetAnalysis,
    AssetProbe,
    AssetSource,
    EditingAsset,
    EditingTrack,
    EffectInstance,
    EffectParam,
    ItemTransform,
    OverlayItem,
    TextAnimation,
    TextItem,
    TextItemText,
    TextStyle,
    TextStyleFont,
    Transition,
    TransformKeyframe,
)
from app.rendering.engine import render_frame, render_video
from editing_helpers import (
    NOW,
    PROJECT_ID,
    SUBTITLE_TRACK_ID,
    make_asset,
    make_document,
    make_item,
)

requires_ffmpeg = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="ffmpeg/ffprobe are required",
)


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


def _frame(
    document,
    storage,
    config,
    *,
    width: int = 160,
    height: int = 90,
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


def _two_clip_document(storage, *, transition_type: str, params: dict | None):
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
            type=transition_type,
            duration_ms=500,
            alignment="center",
            params=params or {},
            created_at=NOW,
        )
    ]
    return document


@requires_ffmpeg
def test_dissolve_ease_in_out_midpoint(storage, editing_config):
    document = _two_clip_document(
        storage,
        transition_type="quick_soft_cut",
        params={"curve": "ease_in_out"},
    )
    frame = _frame(document, storage, editing_config, time_ms=1000)
    pixel = frame.getpixel((80, 45))
    # 50/50 blend of red and blue; the eased midpoint is still 0.5.
    assert pixel[0] > 80 and pixel[2] > 80 and pixel[1] < 40, pixel


@requires_ffmpeg
def test_slide_transition_directions(storage, editing_config):
    document = _two_clip_document(
        storage,
        transition_type="slide",
        params={"direction": "left", "fade": False},
    )
    frame = _frame(document, storage, editing_config, time_ms=1000)
    left = frame.getpixel((40, 45))
    right = frame.getpixel((120, 45))
    assert left[0] > 150 and left[2] < 60, left
    assert right[2] > 150 and right[0] < 60, right


@requires_ffmpeg
def test_zoom_dissolve_midpoint(storage, editing_config):
    document = _two_clip_document(
        storage,
        transition_type="zoom_dissolve",
        params={"curve": "ease_in_out", "zoom_from": 1.15},
    )
    frame = _frame(document, storage, editing_config, time_ms=1000)
    pixel = frame.getpixel((80, 45))
    # Two half-transparent zoomed layers compose to alpha 0.75, then flatten
    # over black: (64, 0, 128) for pure red over pure blue.
    assert 45 <= pixel[0] <= 90 and pixel[2] > 100 and pixel[1] < 30, pixel


def _blend_document(storage, top_mode: str):
    document = make_document(items=[])
    document.sequences[0].format.width = 160
    document.sequences[0].format.height = 90
    project_dir = storage.project_dir(document.project_id)
    (project_dir / "assets").mkdir(parents=True, exist_ok=True)
    backdrop = project_dir / "assets" / "backdrop.png"
    layer = project_dir / "assets" / "layer.png"
    Image.new("RGBA", (160, 90), (100, 150, 200, 255)).save(backdrop)
    Image.new("RGBA", (160, 90), (200, 100, 50, 255)).save(layer)
    assets = []
    for index, (path, name) in enumerate(((backdrop, "backdrop.png"), (layer, "layer.png"))):
        asset = EditingAsset(
            id=f"ast_00000000000{index + 1}",
            type="image",
            name=name,
            source=AssetSource(
                relative_path=f"assets/{name}",
                probe=AssetProbe(width=160, height=90),
            ),
            analysis=AssetAnalysis(status="missing"),
            created_at=NOW,
            updated_at=NOW,
        )
        document.assets.items.append(asset)
        assets.append(asset)
    bottom = OverlayItem(
        id="itm_000000000001",
        kind="overlay",
        timeline_start_ms=0,
        duration_ms=1000,
        asset_id=assets[0].id,
        fit="contain",
        blend_mode="normal",
        created_at=NOW,
        updated_at=NOW,
    )
    top = OverlayItem(
        id="itm_000000000002",
        kind="overlay",
        timeline_start_ms=0,
        duration_ms=1000,
        asset_id=assets[1].id,
        fit="contain",
        blend_mode=top_mode,
        created_at=NOW,
        updated_at=NOW,
    )
    document.sequences[0].tracks = [
        EditingTrack(
            id="trk_000000000001",
            type="overlay",
            name="O1",
            index=0,
            items=[bottom],
            created_at=NOW,
            updated_at=NOW,
        ),
        EditingTrack(
            id="trk_000000000002",
            type="overlay",
            name="O2",
            index=1,
            items=[top],
            created_at=NOW,
            updated_at=NOW,
        ),
    ]
    return document


@requires_ffmpeg
@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        ("normal", (200, 100, 50)),
        ("multiply", (78, 59, 39)),
        ("screen", (222, 191, 211)),
        ("difference", (100, 50, 150)),
    ],
)
def test_blend_modes_render(storage, editing_config, mode, expected):
    document = _blend_document(storage, mode)
    pixel = _frame(document, storage, editing_config).getpixel((80, 45))
    assert pixel[0] == pytest.approx(expected[0], abs=4)
    assert pixel[1] == pytest.approx(expected[1], abs=4)
    assert pixel[2] == pytest.approx(expected[2], abs=4)


def _text_animation_document(animation: TextAnimation, *, keyframes=None, transform=None):
    document = make_document(items=[])
    document.sequences[0].format.width = 320
    document.sequences[0].format.height = 180
    style = TextStyle(
        id="sty_000000000001",
        name="anim",
        font=TextStyleFont(size_px=40),
        animation=animation,
    )
    document.text_styles = [style]
    document.settings.default_text_style_id = style.id
    item = TextItem(
        id="itm_000000000001",
        kind="text",
        timeline_start_ms=0,
        duration_ms=1000,
        text=TextItemText(content="动画ABC", style_id=style.id),
        transform=transform
        or ItemTransform(keyframes=keyframes or {}),
        created_at=NOW,
        updated_at=NOW,
    )
    subtitle_track = next(
        track
        for track in document.sequences[0].tracks
        if track.type == "subtitle"
    )
    subtitle_track.items.append(item)
    return document


def _bright_bbox(image) -> tuple[int, int, int, int]:
    array = np.asarray(image.convert("RGB"), dtype=np.int16)
    ys, xs = np.where(array.max(axis=2) > 40)
    assert len(xs) > 0
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


@requires_ffmpeg
def test_text_fade_and_slide_animation(storage, editing_config):
    fade = _text_animation_document(
        TextAnimation(preset="fade", in_ms=1000, out_ms=0, easing="linear")
    )
    frame = _frame(fade, storage, editing_config, width=320, height=180, time_ms=500)
    array = np.asarray(frame.convert("RGB"), dtype=np.int16)
    assert 40 < array.max() < 200

    slide = _text_animation_document(
        TextAnimation(
            preset="slide_up",
            in_ms=1000,
            out_ms=0,
            distance_px=40,
            easing="linear",
        )
    )
    mid = _bright_bbox(
        _frame(slide, storage, editing_config, width=320, height=180, time_ms=500)
    )
    end = _bright_bbox(
        _frame(slide, storage, editing_config, width=320, height=180, time_ms=1000)
    )
    assert abs((mid[1] - end[1]) - 20) <= 3


@requires_ffmpeg
def test_text_pop_and_scale_keyframes(storage, editing_config):
    pop = _text_animation_document(
        TextAnimation(preset="pop", in_ms=500, out_ms=0, easing="linear")
    )
    early = _bright_bbox(
        _frame(pop, storage, editing_config, width=320, height=180, time_ms=250)
    )
    settled = _bright_bbox(
        _frame(pop, storage, editing_config, width=320, height=180, time_ms=500)
    )
    assert (settled[2] - settled[0]) > (early[2] - early[0]) + 4

    keyed = _text_animation_document(
        TextAnimation(preset="none"),
        keyframes={
            "scale": [
                TransformKeyframe(at_ms=0, value=0.6, easing="linear"),
                TransformKeyframe(at_ms=1000, value=1.2, easing="linear"),
            ]
        },
    )
    start_box = _bright_bbox(
        _frame(keyed, storage, editing_config, width=320, height=180, time_ms=0)
    )
    end_box = _bright_bbox(
        _frame(keyed, storage, editing_config, width=320, height=180, time_ms=1000)
    )
    assert (end_box[2] - end_box[0]) > (start_box[2] - start_box[0]) * 1.5


@requires_ffmpeg
def test_speed_curve_and_video_transform_keyframes(storage, editing_config):
    document = make_document(items=[])
    project_dir = storage.project_dir(document.project_id)
    _solid_video(project_dir / "source" / "red.mp4", "red", seconds=1.2)
    asset = make_asset(
        asset_id="ast_000000000001",
        name="red.mp4",
        relative_path="source/red.mp4",
        duration_ms=1200,
    )
    document.assets.items = [asset]
    clip = make_item(
        item_id="itm_000000000001",
        asset_id=asset.id,
        start_ms=0,
        in_ms=0,
        out_ms=1000,
    )
    from app.editing.schema import SpeedCurve, SpeedPoint

    clip.speed_curve = SpeedCurve(
        points=[
            SpeedPoint(at=0.0, speed=1.0, easing="linear"),
            SpeedPoint(at=1.0, speed=1.0, easing="linear"),
        ]
    )
    clip.transform = ItemTransform(
        scale=1.0,
        keyframes={
            "scale": [
                TransformKeyframe(at_ms=0, value=1.0, easing="linear"),
                TransformKeyframe(at_ms=1000, value=0.5, easing="linear"),
            ],
            "x": [
                TransformKeyframe(at_ms=0, value=0, easing="linear"),
                TransformKeyframe(at_ms=1000, value=40, easing="linear"),
            ],
        },
    )
    document.sequences[0].tracks[0].items = [clip]
    start = _frame(document, storage, editing_config, time_ms=0)
    end = _frame(document, storage, editing_config, time_ms=1000)
    assert start.getpixel((80, 45))[0] > 150
    # Scaled to 0.5 and moved right: the far-right edge is no longer red.
    assert end.getpixel((158, 45))[0] < 80
    assert end.getpixel((110, 45))[0] > 100


@requires_ffmpeg
def test_overlay_opacity_keyframes(storage, editing_config):
    document = make_document(items=[])
    document.sequences[0].format.width = 160
    document.sequences[0].format.height = 90
    project_dir = storage.project_dir(document.project_id)
    (project_dir / "assets").mkdir(parents=True, exist_ok=True)
    path = project_dir / "assets" / "red.png"
    Image.new("RGBA", (160, 90), (255, 0, 0, 255)).save(path)
    asset = EditingAsset(
        id="ast_000000000001",
        type="image",
        name="red.png",
        source=AssetSource(
            relative_path="assets/red.png",
            probe=AssetProbe(width=160, height=90),
        ),
        analysis=AssetAnalysis(status="missing"),
        created_at=NOW,
        updated_at=NOW,
    )
    document.assets.items.append(asset)
    overlay = OverlayItem(
        id="itm_000000000001",
        kind="overlay",
        timeline_start_ms=0,
        duration_ms=1000,
        asset_id=asset.id,
        fit="contain",
        transform=ItemTransform(
            opacity=1.0,
            keyframes={
                "opacity": [
                    TransformKeyframe(at_ms=0, value=0.0, easing="linear"),
                    TransformKeyframe(at_ms=1000, value=1.0, easing="linear"),
                ]
            },
        ),
        created_at=NOW,
        updated_at=NOW,
    )
    document.sequences[0].tracks.append(
        EditingTrack(
            id="trk_000000000001",
            type="overlay",
            name="O1",
            index=0,
            items=[overlay],
            created_at=NOW,
            updated_at=NOW,
        )
    )
    half = _frame(document, storage, editing_config, time_ms=500).getpixel((80, 45))
    full = _frame(document, storage, editing_config, time_ms=1000).getpixel((80, 45))
    assert 90 <= half[0] <= 170 and half[1] < 30
    assert full[0] > 200 and full[1] < 30


def _write_tone(path: Path, duration_ms: int = 1000) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    frames = int(48000 * duration_ms / 1000)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(2)
        handle.setsampwidth(2)
        handle.setframerate(48000)
        data = bytearray()
        for index in range(frames):
            value = int(8000 * math.sin(2 * math.pi * 440 * index / 48000))
            data += value.to_bytes(2, "little", signed=True) * 2
        handle.writeframes(bytes(data))


@requires_ffmpeg
def test_render_video_with_audio_overlay_text_and_cover(
    storage, editing_config, tmp_path
):
    document = make_document(items=[])
    document.sequences[0].format.width = 320
    document.sequences[0].format.height = 180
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
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=48000",
            "-t",
            "1.2",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            str(source),
        ],
        check=True,
    )
    document.assets.items.append(
        make_asset(relative_path="source/video.mp4", duration_ms=1200)
    )
    clip = make_item(in_ms=0, out_ms=1000)
    clip.effects = [
        EffectInstance(
            id="fx_000000000001",
            type="warm_film",
            enabled=True,
            params={"strength": EffectParam(mode="static", value=0.6)},
        ),
        EffectInstance(
            id="fx_000000000002",
            type="sharpen",
            enabled=True,
            params={"amount": EffectParam(mode="static", value=0.7)},
        ),
    ]
    document.sequences[0].tracks[0].items.append(clip)

    _write_tone(project_dir / "assets" / "tone.wav")
    tone = EditingAsset(
        id="ast_000000000020",
        type="audio",
        name="tone.wav",
        source=AssetSource(relative_path="assets/tone.wav"),
        analysis=AssetAnalysis(status="missing"),
        created_at=NOW,
        updated_at=NOW,
    )
    document.assets.items.append(tone)
    audio_track = next(
        track for track in document.sequences[0].tracks if track.type == "audio"
    )
    audio_track.items.append(
        make_item(
            item_id="itm_000000000020",
            asset_id=tone.id,
            in_ms=0,
            out_ms=1000,
        )
    )

    badge_path = project_dir / "assets" / "badge.png"
    Image.new("RGBA", (120, 36), (255, 40, 40, 255)).save(badge_path)
    badge = EditingAsset(
        id="ast_000000000010",
        type="image",
        name="badge.png",
        source=AssetSource(
            relative_path="assets/badge.png",
            probe=AssetProbe(width=120, height=36),
        ),
        analysis=AssetAnalysis(status="missing"),
        created_at=NOW,
        updated_at=NOW,
    )
    document.assets.items.append(badge)
    overlay = OverlayItem(
        id="itm_000000000010",
        kind="overlay",
        timeline_start_ms=0,
        duration_ms=1000,
        asset_id=badge.id,
        fit="original",
        transform=ItemTransform(x=20, y=-20),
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

    fade_style = TextStyle(
        id="sty_000000000001",
        name="fade",
        font=TextStyleFont(size_px=24),
        animation=TextAnimation(
            preset="fade", in_ms=200, out_ms=200, easing="linear"
        ),
    )
    slide_style = TextStyle(
        id="sty_000000000002",
        name="slide",
        font=TextStyleFont(size_px=22),
        animation=TextAnimation(
            preset="slide_up",
            in_ms=200,
            out_ms=200,
            distance_px=16,
            easing="ease_out",
        ),
    )
    document.text_styles = [fade_style, slide_style]
    document.settings.default_text_style_id = fade_style.id
    subtitle_track = next(
        track
        for track in document.sequences[0].tracks
        if track.id == SUBTITLE_TRACK_ID
    )
    subtitle_track.items.append(
        TextItem(
            id="itm_000000000030",
            kind="text",
            timeline_start_ms=0,
            duration_ms=1000,
            text=TextItemText(
                content="FAST 01", role="subtitle", style_id=fade_style.id
            ),
            transform=ItemTransform(y=-34),
            created_at=NOW,
            updated_at=NOW,
        )
    )

    cover_path = tmp_path / "cover.jpg"
    Image.new("RGB", (320, 180), (20, 40, 60)).save(
        cover_path, format="JPEG"
    )
    output = tmp_path / "out.mp4"
    stats_path = tmp_path / "stats.json"
    render_video(
        document,
        project_id=document.project_id,
        storage=storage,
        config=editing_config,
        output_path=output,
        width=320,
        height=180,
        fps=30,
        video_bitrate_kbps=1200,
        start_ms=0,
        end_ms=1000,
        cover_path=cover_path,
        collect_stats=True,
        stats_path=stats_path,
    )
    assert output.is_file() and output.stat().st_size > 0
    probe = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "stream=codec_type",
            "-of",
            "csv=p=0",
            str(output),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    kinds = [line.strip() for line in probe.stdout.splitlines() if line.strip()]
    assert "audio" in kinds
    assert kinds.count("video") >= 2
    stats = json.loads(stats_path.read_text(encoding="utf-8"))
    assert stats["frames"] == 30
    assert {"plan", "audio", "ffmpeg"} <= set(stats["stages"])

    mid = _frame(document, storage, editing_config, width=320, height=180, time_ms=500)
    badge_pixel = mid.getpixel((180, 70))
    assert badge_pixel[0] > 150 and badge_pixel[1] < 100
