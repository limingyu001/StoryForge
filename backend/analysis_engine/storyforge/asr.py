"""MiMo-V2.5-ASR over VAD utterances with file-based credentials."""

import base64
import json
import math
import time
import wave
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import replace
from pathlib import Path

from .cache import file_sha256, fingerprint, load_cache, merge_cache
from .config import SpeechConfig
from .contracts import SpeechResult, TimeSpan, Track, Utterance
from .keys import ApiKeys
from .llm import content_text
from .telemetry import increment, submit_with_context, timed

_CACHE_FILE = "cache/asr_transcripts.json"
_PROMPT_VERSION = "asr-utterance-v1"


class ASRError(RuntimeError):
    def __init__(self, message: str, retryable: bool) -> None:
        super().__init__(message)
        self.retryable = retryable


class MimoASRClient:
    def __init__(self, config: SpeechConfig, api_key: str) -> None:
        self.config = config
        self.api_key = api_key

    def _payload(self, audio_bytes: bytes, style: str) -> dict:
        encoded = base64.b64encode(audio_bytes).decode("ascii")
        if style == "raw_base64":
            audio = {"data": encoded, "format": "wav"}
        else:
            audio = {"data": f"data:audio/wav;base64,{encoded}"}
        return {
            "model": self.config.model,
            "messages": [{"role": "user", "content": [
                {"type": "input_audio", "input_audio": audio}
            ]}],
            "asr_options": {"language": self.config.language},
        }

    def _post(self, payload: dict) -> str:
        import requests

        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        if len(body) > self.config.max_base64_bytes:
            raise ASRError("ASR 请求体超过大小上限", retryable=False)
        headers = {"api-key": self.api_key, "Content-Type": "application/json"}
        try:
            response = requests.post(
                self.config.endpoint,
                headers=headers,
                data=body,
                timeout=(10, self.config.timeout_s),
            )
        except requests.RequestException as error:
            raise ASRError(f"ASR 网络错误：{error}", retryable=True) from error

        if response.status_code in (401, 403):
            headers = {
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            }
            try:
                response = requests.post(
                    self.config.endpoint,
                    headers=headers,
                    data=body,
                    timeout=(10, self.config.timeout_s),
                )
            except requests.RequestException as error:
                raise ASRError(f"ASR 网络错误：{error}", retryable=True) from error

        if response.status_code == 200:
            try:
                data = response.json()
                content = data["choices"][0]["message"]["content"]
            except (ValueError, KeyError, IndexError, TypeError) as error:
                raise ASRError("ASR 响应格式异常", retryable=True) from error
            return content_text(content)

        detail = response.text[:300].replace(self.api_key, "[redacted]")
        retryable = response.status_code in (408, 409, 425, 429) or response.status_code >= 500
        error = ASRError(
            f"ASR HTTP {response.status_code}: {detail}", retryable=retryable
        )
        setattr(error, "retry_after", response.headers.get("Retry-After"))
        raise error

    def transcribe(self, audio_bytes: bytes) -> str:
        last_error = None
        for attempt in range(max(1, self.config.max_retries)):
            style = self.config.payload_style
            try:
                increment("asr_requests")
                return self._post(self._payload(audio_bytes, style))
            except ASRError as error:
                last_error = error
                lowered = str(error).lower()
                if (
                    not error.retryable
                    and style == "data_uri"
                    and any(token in lowered for token in ("format", "data", "url", "audio"))
                ):
                    try:
                        increment("asr_payload_fallbacks")
                        return self._post(self._payload(audio_bytes, "raw_base64"))
                    except ASRError as fallback_error:
                        last_error = fallback_error
                        error = fallback_error
                        lowered = str(error).lower()
                if not error.retryable or attempt + 1 >= max(1, self.config.max_retries):
                    raise
                increment("asr_retries")
                retry_after = getattr(error, "retry_after", None)
                try:
                    delay = float(retry_after) if retry_after else 1.0 * (2**attempt)
                except (TypeError, ValueError):
                    delay = 1.0 * (2**attempt)
                time.sleep(min(30.0, max(0.2, delay)))
        raise last_error or RuntimeError("ASR failed")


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
    return fingerprint(
        dict(
            sha256=file_sha256(clip) if clip.is_file() else "",
            model=config.model,
            language=config.language,
            endpoint=config.endpoint,
            payload_style=config.payload_style,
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
    language = config.language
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

    if not api_keys.mimo:
        skipped = [replace(item, status="skipped") for item in utterances]
        return SpeechResult(
            True,
            vad_ranges,
            skipped,
            "",
            language,
            "unavailable",
            [dict(code="asr_key_missing", dimension="speech", message="api_keys.json 缺少 mimo.api_key", count=1)],
        )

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

    client = MimoASRClient(config, api_keys.mimo)
    if pending:
        workers = min(max(1, config.concurrency), len(pending))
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
                    if text.strip():
                        updates[keys[utterance.utterance_id]] = dict(
                            text=text, status=status, model=config.model, language=config.language
                        )
                    else:
                        updates[keys[utterance.utterance_id]] = dict(
                            text="", status=status, model=config.model, language=config.language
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
