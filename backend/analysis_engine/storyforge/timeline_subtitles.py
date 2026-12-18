"""Transcribe the rendered dialogue mix in timeline milliseconds."""

import wave
import re
from dataclasses import replace
from pathlib import Path

from .asr import transcribe
from .cache import atomic_json
from .config import Config
from .contracts import TimeSpan, Track
from .vad import detect_speech_silero


def _caption_text(text: str) -> str:
    # Some ASR responses contain language or audio control tags rather than
    # spoken text. Never put those tokens on the user's subtitle track.
    cleaned = re.sub(
        r"<(?:chinese|english|auto|noise|music|silence|inaudible|unknown)>|<\|[^<>]+\|>",
        "", text, flags=re.IGNORECASE,
    ).strip()
    return cleaned if any(char.isalnum() for char in cleaned) else ""


def transcribe_timeline(
    source: Path,
    output_dir: Path,
    config: Config,
    cut_points_ms: tuple[int, ...] = (),
) -> Path:
    with wave.open(str(source), "rb") as reader:
        if (reader.getnchannels(), reader.getsampwidth(), reader.getframerate()) != (1, 2, 16000):
            raise ValueError("字幕转录要求 16 kHz 单声道 PCM16 WAV")
        duration_ms = round(reader.getnframes() * 1000 / reader.getframerate())

    audio = Track(source, TimeSpan(0, duration_ms))
    tuning = config.timeline_subtitles
    vad = replace(
        config.vad, min_silence_ms=tuning.min_silence_ms,
        min_speech_ms=tuning.min_speech_ms, speech_pad_ms=0,
    )
    speech = replace(
        config.speech,
        merge_gap_ms=tuning.merge_gap_ms,
        max_utterance_ms=tuning.max_utterance_ms,
        min_utterance_ms=1,
        padding_ms=tuning.padding_ms,
    )
    ranges = detect_speech_silero(audio, vad)
    result = transcribe(
        audio, ranges, output_dir, speech, config.api_keys,
        cut_points_ms=cut_points_ms,
    )
    segments = []
    rejected = 0
    for item in result.utterances:
        text = _caption_text(item.text)
        status = item.status
        if status == "ok" and not text:
            status = "empty"
            rejected += 1
        segments.append({
            "start_ms": item.span.start_ms,
            "end_ms": item.span.end_ms,
            "text": text,
            "status": status,
        })
    warnings = [warning["message"] for warning in result.warnings]
    status = result.status
    if rejected:
        warnings.append(f"{rejected} 个句段返回无有效台词，待人工校对")
        status = "partial" if any(item["status"] == "ok" for item in segments) else "unavailable"
    path = output_dir / "timeline_subtitles.json"
    # Provider errors may contain response details. Only the safe status and
    # speech evidence are needed by the editing service.
    atomic_json(path, {
        "duration_ms": duration_ms,
        "status": status,
        "has_speech": result.has_speech,
        "warnings": warnings,
        "language": result.language_requested,
        "segments": segments,
    })
    return path
