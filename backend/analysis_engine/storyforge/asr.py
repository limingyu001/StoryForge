"""MiMo-V2.5-ASR over VAD utterances, routed through the unified model gateway.

The ASR endpoint, model, API key and request parameters (language, payload_style,
timeout, retries, max_base64_bytes) now come from storage/model_settings.json via
`model_gateway` (purpose "asr"). The engine no longer reads api_keys.json and no
longer derives the endpoint from config; config speech.* model fields are
deprecated fallbacks only. A missing ASR key is a hard error (ModelNotConfiguredError),
never a silent "unavailable" result.
"""

import math
import wave
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import replace
from pathlib import Path

from .cache import file_sha256, fingerprint, load_cache, merge_cache
from .config import SpeechConfig
from .contracts import SpeechResult, TimeSpan, Track, Utterance
from .keys import ApiKeys
from .llm import (
    describe_purpose,
    ensure_models_configured,
    get_model_gateway,
    is_model_gateway_error,
    is_model_not_configured,
)
from .telemetry import increment, submit_with_context, timed

_CACHE_FILE = "cache/asr_transcripts.json"
_PROMPT_VERSION = "asr-utterance-v1"


class ASRError(RuntimeError):
    def __init__(self, message: str, retryable: bool) -> None:
        super().__init__(message)
        self.retryable = retryable


def _asr_info() -> dict:
    info = describe_purpose("asr")
    return info if isinstance(info, dict) else {}


def _asr_params() -> dict:
    params = _asr_info().get("params")
    return params if isinstance(params, dict) else {}


def _asr_language(config: SpeechConfig) -> str:
    value = _asr_params().get("language")
    return value.strip() if isinstance(value, str) and value.strip() else config.language


def _asr_model(config: SpeechConfig) -> str:
    value = _asr_info().get("model")
    if isinstance(value, str) and value.strip():
        return value.strip()
    return config.model


def _asr_endpoint() -> str:
    value = _asr_info().get("base_url")
    return value if isinstance(value, str) else ""


def _asr_concurrency(config: SpeechConfig) -> int:
    host = _asr_info().get("params")
    params = host if isinstance(host, dict) else {}
    try:
        value = int(params.get("concurrency") or config.concurrency)
    except (TypeError, ValueError):
        value = config.concurrency
    return max(1, value)


class MimoASRClient:
    """Gateway-backed ASR client.

    Kept under its historical name so existing call sites and tests keep working;
    the constructor signature (config, api_key) is unchanged but `api_key` is
    deprecated and ignored — the key never leaves model_settings.json.
    Retries, payload style and size limits are applied by the gateway.
    """

    def __init__(self, config: SpeechConfig, api_key: str = "") -> None:
        self.config = config
        self.api_key = ""
        self.language = _asr_language(config)

    def transcribe(self, audio_bytes: bytes) -> str:
        increment("asr_requests")
        try:
            return get_model_gateway().transcribe(
                audio=audio_bytes,
                mime="audio/wav",
                language=self.language,
            )
        except Exception as error:  # noqa: BLE001 - translated below
            if is_model_not_configured(error):
                # Missing model/key/base URL must fail hard, never be softened.
                raise
            if is_model_gateway_error(error):
                raise ASRError(
                    f"ASR 失败：{error}",
                    retryable=bool(getattr(error, "retryable", False)),
                ) from error
            raise


def _clamp_ranges(
    ranges: list[TimeSpan], lower: int, upper: int
) -> list[TimeSpan]:
    result = []
    for span in ranges:
        start = max(lower, span.start_ms)
        end = min(upper, span.end_ms)
        if end > start:
            result.append(TimeSpan(start, end))
    return sorted(result, key=lambda item: item.start_ms)


def _groups(ranges: list[TimeSpan], gap_ms: int) -> list[list[TimeSpan]]:
    groups: list[list[TimeSpan]] = []
    for span in ranges:
        if groups and span.start_ms - groups[-1][-1].end_ms <= gap_ms:
            groups[-1].append(span)
        else:
            groups.append([span])
    return groups


def _split_group(spans: list[TimeSpan], max_ms: int) -> list[tuple[TimeSpan, list[TimeSpan]]]:
    pieces: list[tuple[TimeSpan, list[TimeSpan]]] = []
    current_start = None
    current_end = None
    current_spans: list[TimeSpan] = []
    for span in spans:
        duration = span.end_ms - span.start_ms
        if duration > max_ms:
            if current_start is not None:
                pieces.append((TimeSpan(current_start, current_end), current_spans))
                current_start = current_end = None
                current_spans = []
            count = max(1, math.ceil(duration / max_ms))
            step = max(1, math.ceil(duration / count))
            start = span.start_ms
            while start < span.end_ms:
                end = min(span.end_ms, start + step)
                pieces.append((TimeSpan(start, end), [TimeSpan(start, end)]))
                start = end
            continue
        if current_start is None:
            current_start, current_end = span.start_ms, span.end_ms
            current_spans = [span]
        elif span.end_ms - current_start <= max_ms:
            current_end = span.end_ms
            current_spans.append(span)
        else:
            pieces.append((TimeSpan(current_start, current_end), current_spans))
            current_start, current_end = span.start_ms, span.end_ms
            current_spans = [span]
    if current_start is not None:
        pieces.append((TimeSpan(current_start, current_end), current_spans))
    return pieces


def _write_clip(audio: Track, span: TimeSpan, target: Path, output_dir: Path) -> str:
    target.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(audio.file), "rb") as reader:
        if reader.getnchannels() != 1 or reader.getsampwidth() != 2:
            raise RuntimeError("ASR requires mono PCM16 WAV")
        rate = reader.getframerate()
        total = reader.getnframes()
        params = reader.getparams()
        start_frame = max(0, round((span.start_ms - audio.span.start_ms) * rate / 1000))
        end_frame = min(total, round((span.end_ms - audio.span.start_ms) * rate / 1000))
        if end_frame <= start_frame:
            raise RuntimeError("ASR utterance has no audio frames")
        reader.setpos(start_frame)
        raw = reader.readframes(end_frame - start_frame)
    with wave.open(str(target), "wb") as writer:
        writer.setparams(params)
        writer.writeframes(raw)
    return target.relative_to(output_dir).as_posix()


def build_utterances(
    audio: Track,
    vad_ranges: list[TimeSpan],
    output_dir: Path,
    config: SpeechConfig,
    *,
    cut_points_ms: tuple[int, ...] = (),
) -> list[Utterance]:
    with wave.open(str(audio.file), "rb") as reader:
        rate = reader.getframerate()
        total = reader.getnframes()
    upper = min(audio.span.end_ms, audio.span.start_ms + round(total * 1000 / rate))
    boundaries = [audio.span.start_ms, *sorted({
        point for point in cut_points_ms if audio.span.start_ms < point < upper
    }), upper]
    pieces: list[tuple[TimeSpan, list[TimeSpan], int, int]] = []
    for lower, section_end in zip(boundaries, boundaries[1:]):
        ranges = _clamp_ranges(vad_ranges, lower, section_end)
        for group in _groups(ranges, config.merge_gap_ms):
            for span, source_spans in _split_group(group, config.max_utterance_ms):
                if span.end_ms - span.start_ms >= config.min_utterance_ms:
                    pieces.append((span, source_spans, lower, section_end))
    pieces.sort(key=lambda item: (item[0].start_ms, item[0].end_ms))

    utterances: list[Utterance] = []
    for index, (span, source_spans, section_start, section_end) in enumerate(pieces):
        previous_end = pieces[index - 1][0].end_ms if index > 0 else audio.span.start_ms
        next_start = pieces[index + 1][0].start_ms if index + 1 < len(pieces) else upper
        lower = max(section_start, span.start_ms - config.padding_ms)
        if index > 0:
            lower = max(lower, (previous_end + span.start_ms) // 2)
        upper_bound = min(section_end, span.end_ms + config.padding_ms)
        if index + 1 < len(pieces):
            upper_bound = min(upper_bound, (span.end_ms + next_start) // 2)
        asr_span = TimeSpan(lower, max(lower, upper_bound))
        clip_id = f"uttr_{index + 1:04d}"
        target = output_dir / "clips" / "speech" / f"{clip_id}.wav"
        relative = _write_clip(audio, asr_span, target, output_dir)
        utterances.append(
            Utterance(
                utterance_id=clip_id,
                span=span,
                text="",
                language=config.language,
                status="pending",
                source_vad_spans=source_spans,
                padding_ms=config.padding_ms,
                file=relative,
                asr_span=asr_span,
            )
        )
    return utterances


def _cache_key(utterance: Utterance, output_dir: Path, config: SpeechConfig) -> str:
    clip = output_dir / (utterance.file or "")
    params = _asr_params()
    return fingerprint(
        dict(
            sha256=file_sha256(clip) if clip.is_file() else "",
            model=_asr_model(config),
            language=_asr_language(config),
            endpoint=_asr_endpoint(),
            payload_style=params.get("payload_style") or config.payload_style,
            prompt=_PROMPT_VERSION,
        )
    )


@timed("speech.transcribe")
def transcribe(
    audio: Track,
    vad_ranges: list[TimeSpan],
    output_dir: Path,
    config: SpeechConfig,
    api_keys: ApiKeys,
    *,
    cut_points_ms: tuple[int, ...] = (),
) -> SpeechResult:
    language = _asr_language(config)
    if not vad_ranges:
        return SpeechResult(False, [], [], "", language, "ok", [])

    utterances = build_utterances(
        audio, vad_ranges, output_dir, config, cut_points_ms=cut_points_ms
    )
    if not utterances:
        return SpeechResult(
            True,
            vad_ranges,
            [],
            "",
            language,
            "partial",
            [dict(code="asr_no_utterances", dimension="speech", message="VAD 有语音但无法生成句段", count=1)],
        )

    # Missing ASR model / base URL / API key must fail hard: model configuration
    # lives in storage/model_settings.json and a silent "unavailable" result
    # would hide a misconfigured installation.
    ensure_models_configured("asr")

    if config.max_requests > 0 and len(utterances) > config.max_requests:
        ordered = sorted(
            utterances,
            key=lambda item: -(item.span.end_ms - item.span.start_ms),
        )
        keep = {item.utterance_id for item in ordered[: config.max_requests]}
        utterances = [
            item if item.utterance_id in keep else replace(item, status="skipped")
            for item in utterances
        ]

    cache = load_cache(output_dir, _CACHE_FILE) if config.enable_cache else {}
    keys = {item.utterance_id: _cache_key(item, output_dir, config) for item in utterances}
    pending: list[Utterance] = []
    updates: dict[str, dict] = {}
    results: dict[str, tuple[str, str, str | None]] = {}
    for utterance in utterances:
        if utterance.status == "skipped":
            results[utterance.utterance_id] = ("", "skipped", "max_requests")
            continue
        entry = cache.get(keys[utterance.utterance_id])
        if (
            isinstance(entry, dict)
            and isinstance(entry.get("text"), str)
            and entry.get("status") in ("ok", "empty")
        ):
            increment("asr_cache_hits")
            results[utterance.utterance_id] = (
                entry["text"],
                entry["status"],
                None,
            )
            continue
        increment("asr_cache_misses")
        pending.append(utterance)

    client = MimoASRClient(config, "")
    if pending:
        workers = min(_asr_concurrency(config), len(pending))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {}
            for utterance in pending:
                clip = output_dir / (utterance.file or "")
                futures[submit_with_context(pool, client.transcribe, clip.read_bytes())] = utterance
            for future in as_completed(futures):
                utterance = futures[future]
                try:
                    text = future.result()
                    status = "ok" if text.strip() else "empty"
                    results[utterance.utterance_id] = (text, status, None)
                    updates[keys[utterance.utterance_id]] = dict(
                        text=text, status=status, model=_asr_model(config), language=language
                    )
                    if not text.strip():
                        increment("asr_empty")
                except Exception as error:  # Per-utterance soft failure.
                    increment("asr_failures")
                    results[utterance.utterance_id] = ("", "failed", str(error)[:300])

    if config.enable_cache and updates:
        merge_cache(output_dir, _CACHE_FILE, updates)

    final: list[Utterance] = []
    for utterance in utterances:
        text, status, error = results.get(
            utterance.utterance_id, ("", "failed", "missing_result")
        )
        final.append(
            replace(utterance, text=text, status=status, error=error)
        )
    final.sort(key=lambda item: (item.span.start_ms, item.utterance_id))

    ok = [item for item in final if item.status == "ok"]
    failed = [item for item in final if item.status == "failed"]
    empty = [item for item in final if item.status == "empty"]
    skipped = [item for item in final if item.status == "skipped"]
    warnings = []
    if failed:
        warnings.append(dict(code="asr_partial", dimension="speech", message=f"{len(failed)} 个句段识别失败", count=len(failed)))
    if skipped:
        warnings.append(dict(code="asr_skipped", dimension="speech", message=f"{len(skipped)} 个句段被跳过", count=len(skipped)))
    if empty:
        warnings.append(dict(code="asr_empty", dimension="speech", message=f"{len(empty)} 个句段识别为空", count=len(empty)))

    if not ok and not empty:
        status = "unavailable"
    elif failed or skipped or empty:
        status = "partial"
    else:
        status = "ok"
    transcript = "\n".join(item.text.strip() for item in final if item.text.strip())
    return SpeechResult(
        True,
        vad_ranges,
        final,
        transcript,
        language,
        status,
        warnings,
    )
