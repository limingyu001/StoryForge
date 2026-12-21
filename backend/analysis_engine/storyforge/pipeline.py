"""Run visual, audio, and speech branches concurrently, then aggregate."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .aggregation import aggregate
from .audio import analyze_audio_branch
from .config import Config
from .contracts import AnalysisResult, AudioResult, SpeechResult, VisualResult
from .indexing import build_change_records
from .llm import ensure_models_configured
from .media import probe_media, split_tracks
from .output import write_frames_manifest
from .telemetry import increment, stage, submit_with_context
from .visual import analyze_visual, build_frames_manifest, prepare_visual


def _merge_warnings(*groups) -> list[dict]:
    merged: list[dict] = []
    for group in groups:
        for item in group:
            if isinstance(item, dict) and item not in merged:
                merged.append(item)
    return merged


def _visual_branch(video, output_dir: Path, config: Config) -> VisualResult:
    with stage("visual"):
        return analyze_visual(
            video,
            output_dir,
            config.visual,
            config.media.ffmpeg,
            config.api_keys,
        )


def _audio_branch(
    audio,
    output_dir: Path,
    config: Config,
) -> tuple[AudioResult, SpeechResult]:
    with stage("audio"):
        return analyze_audio_branch(
            audio,
            output_dir,
            config.audio,
            config.vad,
            config.speech,
            config.api_keys,
        )


def analyze_video(source: Path, output_dir: Path, config: Config) -> AnalysisResult:
    with stage("probe_media"):
        media = probe_media(source, config.media)
    with stage("split_tracks"):
        tracks = split_tracks(media, output_dir, config.media)

    # Fail fast when a model purpose is not configured in
    # storage/model_settings.json: a missing key must stop the run instead of
    # degrading into fallback/partial results. (No gateway bootstrapped ->
    # skipped, so offline helpers and unit tests keep working.)
    ensure_models_configured("vision")
    if media.has_audio:
        ensure_models_configured("asr")

    with ThreadPoolExecutor(max_workers=2) as pool:
        visual_future = submit_with_context(
            pool, _visual_branch, tracks.video, output_dir, config
        )
        audio_future = submit_with_context(
            pool, _audio_branch, tracks.audio, output_dir, config
        )
        try:
            visual = visual_future.result()
        except BaseException:
            # Do not leave the audio branch silently running after a visual failure.
            try:
                audio_future.result()
            except BaseException:
                pass
            raise
        audio, speech = audio_future.result()

    increment("visual_segments", len(visual.segments))
    increment("audio_events", len(audio.events))
    increment("audio_clips", len(audio.clips))
    increment("speech_utterances", len(speech.utterances))

    change_records = build_change_records(visual)
    # aggregate() is already decorated with @timed("aggregation"), which emits
    # the stage_start/stage_end progress events; do not wrap it twice.
    aggregation = aggregate(
        media,
        visual,
        audio,
        speech,
        change_records,
        config.aggregation,
        config.api_keys,
        output_dir,
    )
    increment("key_moments", len(aggregation.key_moments))

    warnings = _merge_warnings(
        audio.warnings, speech.warnings, aggregation.warnings
    )
    status = "ok"
    if aggregation.overall.source != "model":
        status = "partial"
    if getattr(aggregation, "status", "ok") == "failed":
        # An aggregation fallback is an explicit failure, never a full success.
        status = "partial"
    if audio.status == "partial" or (media.has_audio and audio.status != "ok"):
        status = "partial"
    if media.has_audio and speech.status in ("partial", "unavailable"):
        status = "partial"
    if aggregation.warnings:
        status = "partial"

    return AnalysisResult(
        media=media,
        visual=visual,
        audio=audio,
        speech=speech,
        aggregation=aggregation,
        status=status,
        warnings=warnings,
    )


def extract_frames_only(source: Path, output_dir: Path, config: Config) -> Path:
    """Local visual sampling only: no audio, no VAD/ASR, no model calls."""
    with stage("probe_media"):
        media = probe_media(source, config.media)
    with stage("split_tracks"):
        tracks = split_tracks(
            media, output_dir, config.media, include_audio=False
        )
    with stage("frames"):
        prepared = prepare_visual(
            tracks.video, output_dir, config.visual, config.media.ffmpeg
        )
        increment("visual_segments", len(prepared.segments))
        manifest = build_frames_manifest(
            prepared,
            config.visual,
            source_video=media.source_video.name,
            duration_ms=media.duration_ms,
            has_audio=media.has_audio,
        )
        manifest["audio_extracted"] = False
    with stage("write_frames_manifest"):
        return write_frames_manifest(output_dir, manifest)