from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from PIL import Image

from app.editing.ids import new_id
from app.editing.media_probe import probe_media_file
from app.editing.schema import (
    CURRENT_SCHEMA_VERSION,
    AssetAnalysis,
    AssetLibrary,
    AssetProbe,
    AssetSource,
    EditingAsset,
    EditingDocument,
    EditingMeta,
    EditingResolution,
    EditingSequence,
    EditingSettings,
    EditingTrack,
    SequenceFormat,
    TrackState,
    build_default_text_style,
)
from app.editing.text_layout import (
    TEXT_LAYOUT_EXTENSION,
    text_layout_marker,
)
from app.editing.time import utc_now_iso
from app.models.analysis import AnalysisRun
from app.models.media_file import MediaFile
from app.models.project import Project


def resolution_for_orientation(
    orientation: str, width: int, height: int
) -> tuple[int, int]:
    """Return the sequence canvas for the project's chosen orientation."""
    short, long = sorted((max(1, width), max(1, height)))
    if orientation == "portrait":
        return short, long
    if orientation == "square":
        return short, short
    return long, short


def build_settings(
    config: Any, *, orientation: str = "landscape"
) -> EditingSettings:
    """Map backend configuration onto the document's creative defaults."""
    width = getattr(config, "editing_default_width", 1920)
    height = getattr(config, "editing_default_height", 1080)
    width, height = resolution_for_orientation(orientation, width, height)
    return EditingSettings(
        default_fps=getattr(config, "editing_default_fps", 30),
        default_resolution=EditingResolution(width=width, height=height),
        audio_sample_rate=getattr(config, "editing_default_sample_rate", 48000),
        color_space=getattr(config, "editing_default_color_space", "sdr_rec709"),
        language=getattr(config, "editing_default_language", "zh-CN"),
        frame_snap=True,
        default_text_style_id=None,
    )


def _analysis_status(run: AnalysisRun | None) -> str:
    if run is None:
        return "missing"
    if run.engine_status == "queued":
        return "queued"
    if run.engine_status == "running":
        return "running"
    if run.engine_status == "failed":
        return "failed"
    if run.engine_status in ("succeeded", "partial"):
        if run.index_status == "ready":
            return "ready"
        if run.index_status == "failed":
            return "failed"
        return "running"
    return "missing"


def _probe_duration_ms(
    path: Path | None,
    ffprobe_bin: str | None,
    *,
    can_background: bool = True,
) -> int | None:
    if path is None or not path.is_file():
        return None
    # One ffprobe implementation for bootstrap, waveform and asset probing.
    # Read-only document loads must not hold the project lock while a slow
    # video probe runs; they schedule a background probe and use the cached
    # value on the next load. Audio probes are small and stay synchronous so
    # an upload's duration is visible immediately.
    from app.editing.media_probe import PROBE_BACKGROUND, probe_media_file_async

    if can_background and PROBE_BACKGROUND.get():
        probe = probe_media_file_async(path, ffprobe_bin)
        return probe.duration_ms if probe is not None else None
    return probe_media_file(path, ffprobe_bin).duration_ms


def _probe_image_size(
    path: Path | None,
) -> tuple[int | None, int | None]:
    if path is None or not path.is_file():
        return None, None
    try:
        with Image.open(path) as image:
            return int(image.width), int(image.height)
    except Exception:
        pass
    try:
        root = ET.parse(path).getroot()
        width = root.get("width")
        height = root.get("height")
        view_box = root.get("viewBox")
        if view_box:
            parts = view_box.replace(",", " ").split()
            if len(parts) == 4:
                return (
                    max(1, int(round(float(parts[2])))),
                    max(1, int(round(float(parts[3])))),
                )
        if width and height:
            return (
                max(1, int(round(float(str(width).replace("px", ""))))),
                max(1, int(round(float(str(height).replace("px", ""))))),
            )
    except Exception:
        pass
    return None, None


def _asset_from_media(
    media: MediaFile,
    run: AnalysisRun | None,
    *,
    now: str,
    media_path: Path | None = None,
    ffprobe_bin: str | None = None,
) -> EditingAsset:
    duration_ms = run.duration_ms if run is not None else None
    if media.file_type == "audio":
        media_type = "audio"
    elif media.file_type == "image":
        media_type = "image"
    elif media.file_type == "art_text":
        media_type = "art_text"
    else:
        media_type = "video"
    if duration_ms is None and media_type not in {"image", "art_text"}:
        duration_ms = _probe_duration_ms(
            media_path,
            ffprobe_bin,
            can_background=media_type == "video",
        )
    image_width, image_height = (
        _probe_image_size(media_path)
        if media_type in {"image", "art_text"}
        else (None, None)
    )
    return EditingAsset(
        id=new_id("ast"),
        type=media_type,
        name=media.file_name,
        source=AssetSource(
            kind="uploaded",
            media_id=media.id,
            relative_path=media.file_path,
            sha256=None,
            size_bytes=media.file_size,
            probe=AssetProbe(
                duration_ms=duration_ms,
                width=image_width,
                height=image_height,
                has_audio=(
                    True
                    if media_type == "audio"
                    else (
                        False
                        if media_type in {"image", "art_text"}
                        else (run.has_audio if run is not None else None)
                    )
                ),
            ),
        ),
        analysis=AssetAnalysis(
            run_id=run.id if run is not None else None,
            status=_analysis_status(run),
            duration_ms=duration_ms,
        ),
        text=None,
        tags=[],
        rating=None,
        flag=None,
        notes=[],
        marked_ranges=[],
        created_at=now,
        updated_at=now,
    )


def build_default_sequence(settings: EditingSettings, *, now: str) -> EditingSequence:
    return EditingSequence(
        id=new_id("seq"),
        name="主时间线",
        revision=1,
        locked=False,
        storyboard_ref=None,
        format=SequenceFormat(
            fps=settings.default_fps,
            width=settings.default_resolution.width,
            height=settings.default_resolution.height,
            sample_rate=settings.audio_sample_rate,
            color_space=settings.color_space,
        ),
        tracks=[
            EditingTrack(
                id=new_id("trk"),
                type="video",
                name="V1",
                index=0,
                state=TrackState(),
                effects=[],
                items=[],
            ),
            EditingTrack(
                id=new_id("trk"),
                type="audio",
                name="A1",
                index=0,
                state=TrackState(),
                effects=[],
                items=[],
            ),
            EditingTrack(
                id=new_id("trk"),
                type="subtitle",
                name="S1",
                index=0,
                state=TrackState(),
                effects=[],
                items=[],
            ),
        ],
        transitions=[],
        linked_groups=[],
        markers=[],
        effects=[],
        created_at=now,
        updated_at=now,
    )


def build_document(
    project: Project,
    media_files: list[MediaFile],
    active_runs: dict[str, AnalysisRun],
    config: Any,
    *,
    media_paths: dict[str, Path] | None = None,
) -> EditingDocument:
    """Create the first editing document from database state."""
    now = utc_now_iso()
    settings = build_settings(
        config, orientation=getattr(project, "orientation", "landscape")
    )
    default_style = build_default_text_style()
    settings.default_text_style_id = default_style.id
    ffprobe_bin = getattr(config, "ffprobe_bin", None)
    paths = media_paths or {}
    assets = [
        _asset_from_media(
            media,
            active_runs.get(media.id),
            now=now,
            media_path=paths.get(media.id),
            ffprobe_bin=ffprobe_bin,
        )
        for media in media_files
    ]

    return EditingDocument(
        schema_version=CURRENT_SCHEMA_VERSION,
        document_type="storyforge.editing_project",
        project_id=project.id,
        meta=EditingMeta(
            name=project.name,
            description=None,
            status="active",
            revision=1,
            created_at=now,
            updated_at=now,
            created_by="system",
            app_version=getattr(config, "app_version", "0.1.0"),
            last_write=None,
        ),
        settings=settings,
        assets=AssetLibrary(revision=1, items=assets),
        collections=[],
        text_styles=[default_style],
        transcripts=[],
        storyboards=[],
        sequences=[build_default_sequence(settings, now=now)],
        extensions={TEXT_LAYOUT_EXTENSION: text_layout_marker()},
    )


def _refresh_asset(
    asset: EditingAsset,
    run: AnalysisRun | None,
    *,
    media_path: Path | None = None,
    ffprobe_bin: str | None = None,
) -> bool:
    """Return True when cached analysis/probe data changed."""
    analysis_duration_ms = run.duration_ms if run is not None else None
    probe_duration_ms = analysis_duration_ms
    status = _analysis_status(run)
    run_id = run.id if run is not None else None
    has_audio = run.has_audio if run is not None else None
    if asset.type in {"image", "art_text"}:
        status = "missing"
        run_id = None
        analysis_duration_ms = None
        has_audio = False
        probe_duration_ms = None
    elif asset.type == "audio":
        status = "missing"
        run_id = None
        analysis_duration_ms = None
        has_audio = True
        if asset.source.probe is None or asset.source.probe.duration_ms is None:
            probe_duration_ms = _probe_duration_ms(
                media_path, ffprobe_bin, can_background=False
            )
        else:
            probe_duration_ms = asset.source.probe.duration_ms
    elif probe_duration_ms is None:
        existing_probe = (
            asset.source.probe.duration_ms
            if asset.source.probe is not None
            else None
        )
        probe_duration_ms = (
            existing_probe
            if existing_probe is not None
            else _probe_duration_ms(media_path, ffprobe_bin)
        )

    changed = False
    if asset.analysis.run_id != run_id:
        asset.analysis.run_id = run_id
        changed = True
    if asset.analysis.status != status:
        asset.analysis.status = status
        changed = True
    if asset.analysis.duration_ms != analysis_duration_ms:
        asset.analysis.duration_ms = analysis_duration_ms
        changed = True

    if asset.source.probe is None:
        asset.source.probe = AssetProbe()
        changed = True
    if asset.source.probe.duration_ms != probe_duration_ms:
        asset.source.probe.duration_ms = probe_duration_ms
        changed = True
    if asset.source.probe.has_audio != has_audio:
        asset.source.probe.has_audio = has_audio
        changed = True

    return changed


def sync_assets(
    document: EditingDocument,
    project: Project,
    media_files: list[MediaFile],
    active_runs: dict[str, AnalysisRun],
    *,
    media_paths: dict[str, Path] | None = None,
    ffprobe_bin: str | None = None,
) -> bool:
    """Merge newly uploaded media and refreshed analysis caches into the document.

    Existing assets are never removed: media that went offline keeps its asset
    and clips so the timeline does not silently lose references.
    """
    now = utc_now_iso()
    assets_changed = False
    meta_changed = False
    paths = media_paths or {}

    assets_by_media: dict[str, EditingAsset] = {
        asset.source.media_id: asset
        for asset in document.assets.items
        if asset.source.media_id
    }

    for media in media_files:
        run = active_runs.get(media.id)
        existing = assets_by_media.get(media.id)
        if existing is None:
            asset = _asset_from_media(
                media,
                run,
                now=now,
                media_path=paths.get(media.id),
                ffprobe_bin=ffprobe_bin,
            )
            document.assets.items.append(asset)
            assets_by_media[media.id] = asset
            assets_changed = True
            continue

        if _refresh_asset(
            existing,
            run,
            media_path=paths.get(media.id),
            ffprobe_bin=ffprobe_bin,
        ):
            existing.updated_at = now
            assets_changed = True

    if document.meta.name != project.name:
        document.meta.name = project.name
        meta_changed = True

    if assets_changed or meta_changed:
        document.meta.revision += 1
        document.meta.updated_at = now
    if assets_changed:
        document.assets.revision += 1

    return assets_changed or meta_changed