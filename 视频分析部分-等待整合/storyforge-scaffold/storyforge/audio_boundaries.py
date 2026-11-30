"""Conservative, local boundary refinement. Energy identifies activity, not sound classes."""

import math
import wave
from dataclasses import dataclass, replace

from .config import AudioConfig
from .contracts import SoundEvent, TimeSpan, Track
from .telemetry import increment, timed


@dataclass(frozen=True)
class BoundaryDecision:
    event_id: str
    original_event_id: str
    label: str
    coarse_span: TimeSpan
    refined_span: TimeSpan
    method: str
    reason: str
    analysis_hop_ms: int | None


def is_speech_label(label: str, config: AudioConfig) -> bool:
    return label in config.refine_speech_labels


def _validate(config: AudioConfig) -> None:
    if type(config.enable_boundary_refinement) is not bool:
        raise RuntimeError("audio.enable_boundary_refinement must be boolean")
    for name in ("refine_hop_ms", "refine_min_active_ms", "refine_min_silence_ms", "speech_clip_max_extension_ms"):
        value = getattr(config, name)
        if type(value) is not int or value < (1 if name == "refine_hop_ms" else 0):
            raise RuntimeError(f"audio.{name} must be a valid nonnegative integer")
    if config.refine_hop_ms > 100:
        raise RuntimeError("audio.refine_hop_ms must not exceed 100 ms")
    if not math.isfinite(config.refine_min_rms) or config.refine_min_rms <= 0:
        raise RuntimeError("audio.refine_min_rms must be positive")
    if not math.isfinite(config.refine_noise_ratio) or config.refine_noise_ratio <= 1:
        raise RuntimeError("audio.refine_noise_ratio must exceed 1")
    if not isinstance(config.refine_speech_labels, (tuple, list)) or any(
        not isinstance(label, str) or not label for label in config.refine_speech_labels
    ):
        raise RuntimeError("audio.refine_speech_labels must be an array of labels")


def _envelope(audio: Track, config: AudioConfig) -> list[float]:
    import numpy as np

    values = []
    with wave.open(str(audio.file), "rb") as reader:
        if reader.getnchannels() != 1 or reader.getsampwidth() != 2:
            raise RuntimeError("Boundary refinement requires mono PCM16 WAV")
        hop = max(1, round(reader.getframerate() * config.refine_hop_ms / 1000))
        # About one second per block at the default hop, not the whole recording.
        while raw := reader.readframes(hop * 100):
            samples = np.frombuffer(raw, dtype="<i2").astype(np.float64) / 32768.0
            complete = len(samples) // hop * hop
            if complete:
                values.extend(np.sqrt(np.mean(samples[:complete].reshape(-1, hop) ** 2, axis=1)).tolist())
            if complete < len(samples):
                values.append(float(np.sqrt(np.mean(samples[complete:] ** 2))))
    return values


def _energy_span(span: TimeSpan, audio: Track, values: list[float], config: AudioConfig):
    import numpy as np

    hop = config.refine_hop_ms
    first = max(0, (span.start_ms - audio.span.start_ms) // hop)
    last = min(len(values), math.ceil((span.end_ms - audio.span.start_ms) / hop))
    levels = values[first:last]
    if not levels:
        return span, "no_energy_samples"
    noise = float(np.quantile(levels, .2))
    # The cap also handles a burst occupying >80% of the coarse window.
    # A continuous signal remains active throughout and therefore is not trimmed.
    threshold = max(config.refine_min_rms, min(noise * config.refine_noise_ratio, max(levels) * .2))
    active = [level >= threshold for level in levels]
    ranges = []
    start = None
    for index, enabled in enumerate(active + [False]):
        if enabled and start is None:
            start = index
        elif not enabled and start is not None:
            if (index - start) * hop >= config.refine_min_active_ms:
                ranges.append((start, index))
            start = None
    if not ranges:
        return span, "no_reliable_energy_contrast"
    onset = max(span.start_ms, audio.span.start_ms + (first + ranges[0][0]) * hop)
    offset = min(span.end_ms, audio.span.start_ms + (first + ranges[-1][1]) * hop)
    # Keep internal gaps: refining endpoints must not discard later bursts.
    onset = onset if onset - span.start_ms >= config.refine_min_silence_ms else span.start_ms
    offset = offset if span.end_ms - offset >= config.refine_min_silence_ms else span.end_ms
    if onset >= offset:
        return span, "no_reliable_energy_contrast"
    refined = TimeSpan(onset, offset)
    return refined, "activity_edges" if refined != span else "no_quiet_edges"


@timed("audio.refine_boundaries")
def refine_event_boundaries(audio: Track, events: list[SoundEvent], speech_ranges: list[TimeSpan],
                            config: AudioConfig) -> tuple[list[SoundEvent], list[BoundaryDecision]]:
    _validate(config)
    if not events:
        return [], []
    if not config.enable_boundary_refinement:
        increment("audio_boundaries_kept", len(events))
        return list(events), [BoundaryDecision(e.event_id, e.event_id, e.label, e.span, e.span,
                             "coarse", "disabled", None) for e in events]
    with wave.open(str(audio.file), "rb") as reader:
        if reader.getnchannels() != 1 or reader.getsampwidth() != 2:
            raise RuntimeError("Boundary refinement requires mono PCM16 WAV")
        if reader.getframerate() not in (8000, 16000, 32000, 48000):
            raise RuntimeError("Boundary refinement requires an 8/16/32/48 kHz WAV")
        upper = min(audio.span.end_ms, audio.span.start_ms + round(reader.getnframes() * 1000 / reader.getframerate()))
    envelope = None
    decisions = []
    for event in events:
        coarse = event.span
        span = TimeSpan(max(audio.span.start_ms, coarse.start_ms), min(upper, coarse.end_ms))
        if span.start_ms >= span.end_ms:
            raise RuntimeError(f"Audio event outside track: {event.event_id}")
        refined, method, reason, hop = span, "coarse", "unchanged", None
        if is_speech_label(event.label, config):
            overlaps = [s for s in speech_ranges if s.start_ms < span.end_ms and span.start_ms < s.end_ms]
            if overlaps:
                refined = TimeSpan(max(span.start_ms, min(s.start_ms for s in overlaps)),
                                   min(span.end_ms, max(s.end_ms for s in overlaps)))
                if refined != span:
                    method, reason, hop = "vad", "speech_evidence", 30
                else:
                    reason = "vad_does_not_narrow"
            else:
                reason = "no_speech_evidence"
        elif any(other is not event and other.label != event.label
                 and other.span.start_ms < span.end_ms and span.start_ms < other.span.end_ms for other in events):
            # Total energy cannot locate Bird/Clapping edges inside continuous speech.
            reason = "overlapping_sound_classes"
        else:
            if envelope is None:
                envelope = _envelope(audio, config)
            refined, reason = _energy_span(span, audio, envelope, config)
            if refined != span:
                method, hop = "energy", config.refine_hop_ms
        if method == "coarse" and refined != coarse:
            reason = "track_clamped"
        if refined != coarse:
            increment("audio_boundaries_refined")
        else:
            increment("audio_boundaries_kept")
        decisions.append((replace(event, span=refined), BoundaryDecision(
            event.event_id, event.event_id, event.label, coarse, refined, method, reason, hop)))
    decisions.sort(key=lambda pair: (pair[0].span.start_ms, pair[0].span.end_ms, pair[0].label))
    refined_events, audit = [], []
    for index, (event, decision) in enumerate(decisions):
        identifier = f"event_{index + 1:04d}"
        refined_events.append(replace(event, event_id=identifier))
        audit.append(replace(decision, event_id=identifier))
    return refined_events, audit
