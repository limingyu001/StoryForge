"""Configuration loaded from config.json.

Runtime model configuration (model names, endpoint, API key, per-model params)
now lives in storage/model_settings.json and is resolved by model_gateway.
The model-related fields kept here are deprecated fallbacks and are no longer
used to pick the model at runtime; api_keys.json is not read at runtime either
(see keys.py: kept only for the historical loaders and tests).
"""

import json
import math
import os
from dataclasses import dataclass
from pathlib import Path

from .keys import ApiKeys  # noqa: F401 - ApiKeys is part of the public config surface


@dataclass(frozen=True)
class MediaConfig:
    ffmpeg: str
    ffprobe: str


@dataclass(frozen=True)
class VisualConfig:
    frame_interval_ms: int
    adaptive_threshold: float
    min_scene_len_frames: int
    adaptive_window_width: int
    frame_dedup_gap_ms: int
    enable_black_detection: bool
    black_min_duration_ms: int
    black_pixel_threshold: float
    black_pic_threshold: float
    scan_interval_ms: int
    max_segment_ms: int
    target_segment_ms: int
    split_snap_window_ms: int
    min_segment_ms: int
    motion_threshold: float
    max_frames_per_segment: int
    motion_sample_width: int
    enable_unusable_detection: bool
    unusable_flat_std: float
    unusable_blur_threshold: float
    unusable_frozen_diff: float
    unusable_min_duration_ms: int
    unusable_frozen_min_duration_ms: int
    describe_concurrency: int
    segment_concurrency: int
    #: deprecated: retry/timeout is configured per purpose in model_settings.json
    model_max_retries: int
    model_retry_backoff_ms: int
    #: deprecated: the vision model name is configured in model_settings.json
    #: (kept as the fingerprint fallback when no gateway is bootstrapped).
    dashscope_model: str
    change_min_confidence: float = 0.75
    change_min_span_ms: int = 1000
    change_max_frame_gap_ms: int = 10000
    enable_summary_cache: bool = True
    #: deprecated: temperature is configured per purpose in model_settings.json
    model_temperature: float = 0.0
    cache_namespace: str = "analysis"
    change_peak_min_gap_ms: int = 1500
    max_change_signals_per_segment: int = 8
    max_change_frames_per_segment: int = 8
    change_before_offset_ms: int = 1000
    change_after_offset_ms: int = 0
    scene_cut_guard_ms: int = 500
    change_relocate_search_ms: int = 1500
    frame_fallback_tolerance_ms: int = 1000
    describe_batch_size: int = 4
    describe_layout: str = "separate"
    enable_near_duplicate_filter: bool = True
    near_duplicate_max_diff: float = 0.02
    enable_model_frame_compression: bool = True
    model_frame_max_width: int = 960
    model_frame_jpeg_quality: int = 4


@dataclass(frozen=True)
class AudioConfig:
    ced_cli: Path
    ced_model: Path
    window_ms: int
    hop_ms: int
    top_k: int
    ced_threads: int
    min_rms: float
    min_score: float
    primary_overlap_ratio: float
    max_alternatives: int
    boundary_padding_ms: int
    primary_label_groups: tuple[tuple[str, ...], ...] = (
        ("Speech", "Female speech, woman speaking", "Male speech, man speaking",
         "Child speech, kid speaking", "Conversation"),
        ("Bird", "Bird vocalization, bird call, bird song", "Chirp, tweet"),
        ("Clapping", "Applause"),
    )
    enable_boundary_refinement: bool = True
    refine_hop_ms: int = 10
    refine_min_active_ms: int = 30
    refine_min_silence_ms: int = 100
    refine_min_rms: float = 0.001
    refine_noise_ratio: float = 3.0
    speech_clip_max_extension_ms: int = 200
    refine_speech_labels: tuple[str, ...] = (
        "Speech", "Female speech, woman speaking", "Male speech, man speaking",
        "Child speech, kid speaking", "Conversation",
    )
    sed_failure_policy: str = "hard"


@dataclass(frozen=True)
class VadConfig:
    model_path: Path
    threshold: float = 0.5
    neg_threshold: float = 0.35
    min_speech_ms: int = 250
    min_silence_ms: int = 300
    speech_pad_ms: int = 0
    chunk_ms: int = 32
    threads: int = 1
    model_sha256: str = ""


@dataclass(frozen=True)
class SpeechConfig:
    """Speech/ASR tuning.

    The ASR endpoint is no longer configured here: the gateway derives it from
    the purpose's base_url in storage/model_settings.json. The model-level
    fields below are deprecated fallbacks; utterance segmentation/caching fields
    are still used.
    """

    #: deprecated: the ASR model name is configured in model_settings.json
    model: str = "mimo-v2.5-asr"
    #: deprecated: language is a gateway purpose param (kept as fallback)
    language: str = "auto"
    merge_gap_ms: int = 500
    max_utterance_ms: int = 30000
    min_utterance_ms: int = 300
    padding_ms: int = 200
    #: deprecated: concurrency/retries/limits come from the gateway purpose params
    concurrency: int = 3
    #: deprecated
    max_retries: int = 3
    max_requests: int = 200
    #: deprecated
    max_base64_bytes: int = 9_500_000
    #: deprecated
    payload_style: str = "data_uri"
    #: deprecated: the gateway applies the purpose timeout_seconds
    timeout_s: int = 120
    enable_cache: bool = True


@dataclass(frozen=True)
class TimelineSubtitleConfig:
    min_silence_ms: int = 96
    min_speech_ms: int = 160
    merge_gap_ms: int = 64
    max_utterance_ms: int = 6000
    padding_ms: int = 60


@dataclass(frozen=True)
class AggregationConfig:
    #: deprecated: the model name is configured in model_settings.json
    model: str = "qwen3.8-flash"
    output_language: str = "zh"
    #: deprecated: temperature comes from the gateway purpose params
    temperature: float = 0.2
    #: deprecated: max output tokens come from the gateway purpose params
    max_tokens: int = 4096
    single_max_ms: int = 180000
    single_max_chars: int = 12000
    chunk_max_ms: int = 180000
    chunk_max_chars: int = 8000
    concurrency: int = 2
    max_retries: int = 2
    repair_attempts: int = 1
    enable_cache: bool = True
    max_scene_summary_chars: int = 120
    max_overall_chars: int = 600
    max_key_moments: int = 8


@dataclass(frozen=True)
class OutputConfig:
    search_index_max_bytes: int = 8192
    index_max_scenes: int = 24
    index_max_key_moments: int = 8
    index_max_utterances: int = 30
    index_scene_summary_chars: int = 80
    index_utterance_chars: int = 80


@dataclass(frozen=True)
class Config:
    media: MediaConfig
    visual: VisualConfig
    audio: AudioConfig
    vad: VadConfig
    speech: SpeechConfig
    aggregation: AggregationConfig
    output: OutputConfig
    api_keys: ApiKeys
    api_keys_path: Path
    timeline_subtitles: TimelineSubtitleConfig = TimelineSubtitleConfig()


def _resolve_tool(value: str, base: Path) -> str:
    if "/" in value or "\\" in value:
        return str(base / Path(value).expanduser())
    return value


def _positive(name: str, value) -> None:
    if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
        raise RuntimeError(f"{name} must be a positive number")


def _validate(config: Config) -> None:
    _positive("visual.frame_interval_ms", config.visual.frame_interval_ms)
    _positive("visual.scan_interval_ms", config.visual.scan_interval_ms)
    _positive("visual.motion_threshold", config.visual.motion_threshold)
    _positive("visual.max_frames_per_segment", config.visual.max_frames_per_segment)
    _positive("visual.max_change_signals_per_segment", config.visual.max_change_signals_per_segment)
    _positive("visual.max_change_frames_per_segment", config.visual.max_change_frames_per_segment)
    _positive("visual.change_min_span_ms", config.visual.change_min_span_ms)
    _positive("visual.change_peak_min_gap_ms", config.visual.change_peak_min_gap_ms)
    if config.visual.max_change_frames_per_segment > config.visual.max_frames_per_segment:
        raise RuntimeError("visual.max_change_frames_per_segment must not exceed max_frames_per_segment")
    if config.visual.max_change_signals_per_segment > config.visual.max_frames_per_segment:
        raise RuntimeError("visual.max_change_signals_per_segment must not exceed max_frames_per_segment")
    if type(config.visual.describe_batch_size) is not int or config.visual.describe_batch_size < 1:
        raise RuntimeError("visual.describe_batch_size must be a positive integer")
    if config.visual.describe_layout not in ("separate", "grid"):
        raise RuntimeError("visual.describe_layout must be separate or grid")
    if type(config.visual.enable_near_duplicate_filter) is not bool:
        raise RuntimeError("visual.enable_near_duplicate_filter must be boolean")
    if (
        type(config.visual.near_duplicate_max_diff) not in (int, float)
        or not 0 <= config.visual.near_duplicate_max_diff <= 1
    ):
        raise RuntimeError("visual.near_duplicate_max_diff must be between 0 and 1")
    if type(config.visual.enable_model_frame_compression) is not bool:
        raise RuntimeError("visual.enable_model_frame_compression must be boolean")
    if type(config.visual.model_frame_max_width) is not int or not 0 <= config.visual.model_frame_max_width <= 4096:
        raise RuntimeError("visual.model_frame_max_width must be an integer between 0 and 4096")
    if type(config.visual.model_frame_jpeg_quality) is not int or not 2 <= config.visual.model_frame_jpeg_quality <= 31:
        raise RuntimeError("visual.model_frame_jpeg_quality must be an integer between 2 and 31")
    if not 0 <= config.visual.change_min_confidence <= 1:
        raise RuntimeError("visual.change_min_confidence must be between 0 and 1")
    if config.audio.sed_failure_policy not in ("hard", "soft"):
        raise RuntimeError("audio.sed_failure_policy must be hard or soft")
    if not 0 <= config.vad.threshold <= 1 or not 0 <= config.vad.neg_threshold <= 1:
        raise RuntimeError("vad thresholds must be between 0 and 1")
    if config.vad.neg_threshold > config.vad.threshold:
        raise RuntimeError("vad.neg_threshold must not exceed vad.threshold")
    if config.vad.chunk_ms != 32:
        raise RuntimeError("vad.chunk_ms must be 32 for the 16 kHz Silero model")
    _positive("vad.min_speech_ms", config.vad.min_speech_ms)
    _positive("vad.min_silence_ms", config.vad.min_silence_ms)
    if config.speech.language not in ("auto", "zh", "en"):
        raise RuntimeError("speech.language must be auto, zh or en")
    if config.speech.payload_style not in ("data_uri", "raw_base64"):
        raise RuntimeError("speech.payload_style must be data_uri or raw_base64")
    if config.speech.max_requests < 0:
        raise RuntimeError("speech.max_requests must be >= 0")
    for name, minimum in (
        ("min_silence_ms", 1), ("min_speech_ms", 1), ("max_utterance_ms", 1),
        ("merge_gap_ms", 0), ("padding_ms", 0),
    ):
        value = getattr(config.timeline_subtitles, name)
        if type(value) is not int or value < minimum:
            raise RuntimeError(f"timeline_subtitles.{name} must be an integer >= {minimum}")
    if not 0 <= config.aggregation.temperature < 2:
        raise RuntimeError("aggregation.temperature must be >= 0 and < 2")
    if config.output.search_index_max_bytes < 1024:
        raise RuntimeError("output.search_index_max_bytes must be >= 1024")


def load_config(path: Path) -> Config:
    path = path.expanduser().resolve()
    values = json.loads(path.read_text(encoding="utf-8-sig"))
    base = path.parent

    media_values = dict(values["media"])
    for name in ("ffmpeg", "ffprobe"):
        media_values[name] = _resolve_tool(media_values[name], base)
    # Packaged desktop runs inject absolute bundled binaries via env.
    for env_name, field_name in (("FFMPEG_BIN", "ffmpeg"), ("FFPROBE_BIN", "ffprobe")):
        override = os.environ.get(env_name, "").strip()
        if override:
            media_values[field_name] = override

    audio_values = dict(values["audio"])
    # Do not resolve() ced-cli/ced-model: the executable only accepts ANSI
    # arguments, and resolving a junction can reintroduce a Chinese path.
    for name, env_name in (
        ("ced_cli", "STORYFORGE_CED_CLI"),
        ("ced_model", "STORYFORGE_CED_MODEL"),
    ):
        raw = os.environ.get(env_name, "").strip() or audio_values[name]
        candidate = Path(raw).expanduser()
        audio_values[name] = candidate if candidate.is_absolute() else base / candidate

    vad_values = dict(values["vad"])
    model_raw = os.environ.get("STORYFORGE_VAD_MODEL", "").strip() or vad_values["model_path"]
    model_path = Path(model_raw).expanduser()
    vad_values["model_path"] = model_path if model_path.is_absolute() else base / model_path

    # Deprecated: keys moved to storage/model_settings.json (purpose api_key).
    # The path is still resolved so the field/CLI/history keep working, but the
    # file is NOT read at runtime; ApiKeys stays empty.
    api_keys_path = Path(values.get("api_keys_file", "api_keys.json")).expanduser()
    if not api_keys_path.is_absolute():
        api_keys_path = base / api_keys_path

    config = Config(
        media=MediaConfig(**media_values),
        visual=VisualConfig(**values["visual"]),
        audio=AudioConfig(**audio_values),
        vad=VadConfig(**vad_values),
        speech=SpeechConfig(**values["speech"]),
        aggregation=AggregationConfig(**values["aggregation"]),
        output=OutputConfig(**values.get("output", {})),
        api_keys=ApiKeys(),
        api_keys_path=api_keys_path,
        timeline_subtitles=TimelineSubtitleConfig(**values.get("timeline_subtitles", {})),
    )
    _validate(config)
    return config
