"""Audio branch: CED SED events, Silero VAD ranges, and MiMo ASR."""

import math
import tempfile
import wave
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path

from .asr import transcribe
from .audio_boundaries import is_speech_label, refine_event_boundaries
from .cache import atomic_json
from .config import AudioConfig, SpeechConfig, VadConfig
from .contracts import (
    AudioClip,
    AudioResult,
    SedWindow,
    SoundEvent,
    SoundLabel,
    SpeechResult,
    TimeSpan,
    Track,
)
from .keys import ApiKeys
from .llm import is_model_not_configured
from .media import run_command
from .telemetry import increment, submit_with_context, timed
from .vad import detect_speech_silero


def _check_tools(config: AudioConfig) -> None:
    for name, path in (("ced_cli", config.ced_cli), ("ced_model", config.ced_model)):
        if not Path(path).is_file():
            raise RuntimeError(f"找不到 {name}：{path}，请检查 config.json")


def _rms(raw: bytes) -> float:
    import numpy as np

    samples = np.frombuffer(raw, dtype="<i2")
    if samples.size == 0:
        return 0.0
    values = samples.astype(np.float64) / 32768.0
    return float(np.sqrt(np.mean(values * values)))


def _classify(config: AudioConfig, wav_path: Path) -> list[SoundLabel]:
    increment("sed_classifications")
    command = [
        str(config.ced_cli),
        "classify",
        str(config.ced_model),
        str(wav_path),
        "--top-k",
        str(config.top_k),
        "--threads",
        str(config.ced_threads),
    ]
    output = run_command(command).stdout
    labels = []
    for line in output.splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) != 2:
            continue
        try:
            score = float(parts[0])
        except ValueError:
            continue
        labels.append(SoundLabel(parts[1].strip(), score))
    return labels


def _write_window(path: Path, params, raw: bytes) -> Path:
    with wave.open(str(path), "wb") as writer:
        writer.setparams(params)
        writer.writeframes(raw)
    return path


@timed("audio.sed")
def scan_sed_windows(audio: Track, config: AudioConfig) -> list[SedWindow]:
    """按 window_ms / hop_ms 切片，静音窗跳过分类，其余交给 ced-cli。"""
    _check_tools(config)
    windows = []
    with wave.open(str(audio.file), "rb") as reader:
        rate = reader.getframerate()
        total = reader.getnframes()
        params = reader.getparams()
        window_frames = max(1, round(config.window_ms * rate / 1000))
        hop_frames = max(1, round(config.hop_ms * rate / 1000))
        min_tail_frames = max(1, round(0.2 * rate))

        with tempfile.TemporaryDirectory(prefix="storyforge_sed_") as tmp_dir:
            window_path = Path(tmp_dir) / "window.wav"
            start = 0
            while start < total:
                end = min(total, start + window_frames)
                if end - start < min_tail_frames:
                    break
                reader.setpos(start)
                raw = reader.readframes(end - start)
                rms = _rms(raw)
                if rms < config.min_rms:
                    increment("sed_silent_windows")
                labels = (
                    []
                    if rms < config.min_rms
                    else _classify(config, _write_window(window_path, params, raw))
                )
                windows.append(
                    SedWindow(
                        span=TimeSpan(
                            audio.span.start_ms + round(start * 1000 / rate),
                            audio.span.start_ms + round(end * 1000 / rate),
                        ),
                        rms=rms,
                        labels=labels,
                    )
                )
                start += hop_frames
    return windows


def merge_sed_windows(
    windows: list[SedWindow], config: AudioConfig
) -> list[SoundEvent]:
    """同标签且相接或重叠的窗口合并，记录最高分和命中窗口数。"""
    per_label: dict[str, list[tuple[int, int, float]]] = {}
    for window in windows:
        for label in window.labels:
            if label.score >= config.min_score:
                per_label.setdefault(label.label, []).append(
                    (window.span.start_ms, window.span.end_ms, label.score)
                )

    merged: list[tuple[int, int, str, float, int]] = []
    for label, hits in per_label.items():
        hits.sort()
        groups: list[list] = []
        for start, end, score in hits:
            if groups and start <= groups[-1][1]:
                groups[-1][1] = max(groups[-1][1], end)
                groups[-1][2] = max(groups[-1][2], score)
                groups[-1][3] += 1
            else:
                groups.append([start, end, score, 1])
        for start, end, score, count in groups:
            merged.append((start, end, label, score, count))

    merged.sort(key=lambda item: (item[0], item[2]))
    return [
        SoundEvent(
            event_id=f"event_{index:04d}",
            span=TimeSpan(start, end),
            label=label,
            score=score,
            window_count=count,
        )
        for index, (start, end, label, score, count) in enumerate(merged)
    ]


def _overlap_fraction(left: TimeSpan, right: TimeSpan) -> float:
    """重叠占较长区间的比例，防止短事件被长事件完全包含时误判为同一时段。"""
    overlap = min(left.end_ms, right.end_ms) - max(left.start_ms, right.start_ms)
    if overlap <= 0:
        return 0.0
    longer = max(
        left.end_ms - left.start_ms, right.end_ms - right.start_ms
    )
    return overlap / longer if longer > 0 else 0.0


def _label_families(config: AudioConfig) -> dict[str, int]:
    groups = config.primary_label_groups
    if not isinstance(groups, (tuple, list)):
        raise RuntimeError("audio.primary_label_groups 必须是标签分组数组")
    families = {}
    for index, group in enumerate(groups):
        if not isinstance(group, (tuple, list)) or len(group) < 2:
            raise RuntimeError("audio.primary_label_groups 每组至少需要两个标签")
        for label in group:
            if not isinstance(label, str) or not label.strip() or label in families:
                raise RuntimeError("audio.primary_label_groups 标签不能为空或在多处重复")
            families[label] = index
    return families


def collapse_primary_labels(
    events: list[SoundEvent], config: AudioConfig
) -> list[SoundEvent]:
    """仅归并同类、近似同时段且完全被主事件覆盖的标签。

    不同类声音独立保留，可以同时发生；主事件永远保持原始区间，不取并集。
    短时子类、超出主事件的尾部和超出 alternatives 上限的标签保留为独立事件。
    """
    threshold = config.primary_overlap_ratio
    if not isinstance(threshold, (int, float)) or not math.isfinite(threshold) or not 0 <= threshold <= 1:
        raise RuntimeError("audio.primary_overlap_ratio 必须在 0 到 1 之间")
    families = _label_families(config)
    limit = max(0, config.max_alternatives)

    def same_family(left: str, right: str) -> bool:
        return left == right or (left in families and families[left] == families.get(right))

    ordered = sorted(
        events,
        key=lambda event: (
            -event.score,
            -event.window_count,
            -(event.span.end_ms - event.span.start_ms),
            event.span.start_ms,
            event.span.end_ms,
            event.label,
        ),
    )

    primaries: list[dict] = []
    for event in ordered:
        target = next(
            (
                primary
                for primary in primaries
                if same_family(primary["event"].label, event.label)
                and primary["event"].span.start_ms <= event.span.start_ms
                and event.span.end_ms <= primary["event"].span.end_ms
                and _overlap_fraction(primary["event"].span, event.span) > 0
                and _overlap_fraction(primary["event"].span, event.span) >= threshold
                and (event.label == primary["event"].label
                     or event.label in primary["alternatives"]
                     or len(primary["alternatives"]) < limit)
            ),
            None,
        )
        if target is None:
            primaries.append(
                {"event": event, "alternatives": {}}
            )
            continue
        if event.label != target["event"].label:
            target["alternatives"][event.label] = max(
                event.score, target["alternatives"].get(event.label, event.score)
            )

    collapsed = []
    for primary in primaries:
        event = primary["event"]
        alternatives = sorted(
            [SoundLabel(label, score) for label, score in primary["alternatives"].items()],
            key=lambda item: (-item.score, item.label),
        )
        collapsed.append(
            SoundEvent(
                event_id=event.event_id,
                span=event.span,
                label=event.label,
                score=event.score,
                window_count=event.window_count,
                alternatives=alternatives,
            )
        )

    collapsed.sort(key=lambda event: (event.span.start_ms, event.span.end_ms, event.label))
    return [
        SoundEvent(
            event_id=f"event_{index:04d}",
            span=event.span,
            label=event.label,
            score=event.score,
            window_count=event.window_count,
            alternatives=event.alternatives,
        )
        for index, event in enumerate(collapsed)
    ]


def _clip_span(
    event_span: TimeSpan,
    speech_ranges: list[TimeSpan],
    lower: int,
    upper: int,
    padding_ms: int,
    *,
    max_speech_extension_ms: int | None = None,
) -> TimeSpan:
    """两端留边并限制在音轨内；可在给定上限内延伸到语音边缘。"""
    start = max(lower, event_span.start_ms - padding_ms)
    end = min(upper, event_span.end_ms + padding_ms)
    padded_start, padded_end = start, end
    for speech in speech_ranges:
        if speech.start_ms < start < speech.end_ms:
            start = max(lower, speech.start_ms)
        if speech.start_ms < end < speech.end_ms:
            end = min(upper, speech.end_ms)
    if max_speech_extension_ms is not None:
        start = max(start, padded_start - max_speech_extension_ms, lower)
        end = min(end, padded_end + max_speech_extension_ms, upper)
    return TimeSpan(start, max(start, end))


@timed("audio.extract_clips")
def extract_event_clips(
    audio: Track,
    events: list[SoundEvent],
    speech_ranges: list[TimeSpan],
    output_dir: Path,
    config: AudioConfig,
) -> list[AudioClip]:
    """按精修事件裁剪；只为人声做有上限的 VAD 延伸，非人声仅留边。"""
    clips_dir = output_dir / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)
    clips = []
    with wave.open(str(audio.file), "rb") as reader:
        rate = reader.getframerate()
        total = reader.getnframes()
        params = reader.getparams()
        file_end_ms = audio.span.start_ms + round(total * 1000 / rate)
        upper = min(audio.span.end_ms, file_end_ms)

        for index, event in enumerate(events):
            span = _clip_span(
                event.span,
                speech_ranges if is_speech_label(event.label, config) else [],
                audio.span.start_ms,
                upper,
                config.boundary_padding_ms,
                max_speech_extension_ms=(config.speech_clip_max_extension_ms
                                         if is_speech_label(event.label, config) else None),
            )
            start_frame = max(
                0, round((span.start_ms - audio.span.start_ms) * rate / 1000)
            )
            end_frame = min(
                total, round((span.end_ms - audio.span.start_ms) * rate / 1000)
            )
            if end_frame <= start_frame:
                continue
            clip_id = f"clip_{index + 1:04d}"
            target = clips_dir / f"{clip_id}.wav"
            reader.setpos(start_frame)
            raw = reader.readframes(end_frame - start_frame)
            with wave.open(str(target), "wb") as writer:
                writer.setparams(params)
                writer.writeframes(raw)
            clips.append(
                AudioClip(
                    clip_id=clip_id,
                    event_id=event.event_id,
                    trim_span=span,
                    file=target.relative_to(output_dir).as_posix(),
                )
            )
    return clips


def _warning(code: str, message: str, dimension: str, count: int = 1) -> dict:
    return dict(code=code, dimension=dimension, message=message, count=count)


def _write_boundary_audit(
    output_dir: Path, audit, config: AudioConfig, has_audio: bool
) -> None:
    atomic_json(
        output_dir / "debug/audio_boundaries.json",
        {
            "time_unit": "ms",
            "has_audio": has_audio,
            "enabled": config.enable_boundary_refinement,
            "note": "Energy edges are activity estimates, not class-specific ground truth; resolution is not accuracy.",
            "events": [asdict(item) for item in audit],
        },
    )


def _empty_speech(
    language: str, code: str | None = None, message: str = ""
) -> SpeechResult:
    warnings = [_warning(code, message, "speech")] if code else []
    status = "unavailable" if code else "ok"
    return SpeechResult(False, [], [], "", language, status, warnings)


def analyze_audio_branch(
    audio: Track | None,
    output_dir: Path,
    audio_config: AudioConfig,
    vad_config: VadConfig,
    speech_config: SpeechConfig,
    api_keys: ApiKeys,
) -> tuple[AudioResult, SpeechResult]:
    """Run SED and VAD concurrently, start ASR as soon as VAD finishes."""
    if audio is None:
        _write_boundary_audit(output_dir, [], audio_config, False)
        return (
            AudioResult(False, [], [], status="unavailable", warnings=[]),
            _empty_speech(speech_config.language),
        )

    warnings: list[dict] = []
    status = "ok"
    vad_failed = False
    vad_ranges: list[TimeSpan] = []
    with ThreadPoolExecutor(max_workers=2) as pool:
        sed_future = submit_with_context(pool, scan_sed_windows, audio, audio_config)
        vad_future = submit_with_context(pool, detect_speech_silero, audio, vad_config)
        try:
            vad_ranges = vad_future.result()
        except Exception as error:
            vad_failed = True
            status = "partial"
            warnings.append(
                _warning("vad_failed", str(error)[:300], "speech")
            )

        asr_future = None
        if vad_ranges:
            asr_future = submit_with_context(
                pool,
                transcribe,
                audio,
                vad_ranges,
                output_dir,
                speech_config,
                api_keys,
            )

        try:
            windows = sed_future.result()
            events = collapse_primary_labels(
                merge_sed_windows(windows, audio_config), audio_config
            )
        except Exception as error:
            if audio_config.sed_failure_policy == "hard":
                raise
            events = []
            status = "partial"
            warnings.append(
                _warning("sed_failed", str(error)[:300], "audio")
            )

        if asr_future is not None:
            try:
                speech = asr_future.result()
            except Exception as error:
                # A missing ASR key/model is a hard configuration error: never
                # hide it behind an "asr_failed partial" speech result.
                if is_model_not_configured(error):
                    raise
                speech = _empty_speech(
                    speech_config.language, "asr_failed", str(error)[:300]
                )
                status = "partial"
        elif vad_failed:
            speech = _empty_speech(
                speech_config.language, "vad_failed", "Silero VAD 执行失败"
            )
        else:
            speech = _empty_speech(speech_config.language)

    if events:
        try:
            events, audit = refine_event_boundaries(
                audio, events, vad_ranges, audio_config
            )
        except Exception as error:
            if audio_config.sed_failure_policy == "hard":
                raise
            audit = []
            status = "partial"
            warnings.append(
                _warning("audio_refine_failed", str(error)[:300], "audio")
            )
    else:
        audit = []
    _write_boundary_audit(output_dir, audit, audio_config, True)

    try:
        clips = extract_event_clips(
            audio, events, vad_ranges, output_dir, audio_config
        )
    except Exception as error:
        clips = []
        status = "partial"
        warnings.append(_warning("audio_clip_failed", str(error)[:300], "audio"))

    return (
        AudioResult(True, events, clips, status=status, warnings=warnings),
        speech,
    )
