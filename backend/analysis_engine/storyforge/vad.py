"""Silero VAD ONNX wrapper (numpy + onnxruntime, no torch)."""

import wave
from pathlib import Path

from .config import VadConfig
from .contracts import TimeSpan, Track
from .telemetry import increment, timed

_SAMPLE_RATE = 16000
_CHUNK_SAMPLES = 512  # 32 ms at 16 kHz.
_CONTEXT_SAMPLES = 64


class SileroVAD:
    def __init__(
        self,
        model_path: Path,
        *,
        threshold: float = 0.5,
        neg_threshold: float = 0.35,
        threads: int = 1,
    ) -> None:
        import numpy as np
        import onnxruntime as ort

        if not Path(model_path).is_file():
            raise RuntimeError(f"找不到 Silero VAD 模型：{model_path}")
        options = ort.SessionOptions()
        options.inter_op_num_threads = 1
        options.intra_op_num_threads = max(1, threads)
        options.log_severity_level = 3
        self._np = np
        self.session = ort.InferenceSession(
            str(model_path),
            sess_options=options,
            providers=["CPUExecutionProvider"],
        )
        self.inputs = {item.name: item for item in self.session.get_inputs()}
        self.outputs = [item.name for item in self.session.get_outputs()]
        self.threshold = threshold
        self.neg_threshold = neg_threshold
        self.reset()

    def reset(self) -> None:
        np = self._np
        self.state = np.zeros((2, 1, 128), dtype=np.float32)
        self.context = np.zeros((1, _CONTEXT_SAMPLES), dtype=np.float32)

    def probability(self, chunk) -> float:
        np = self._np
        if chunk.ndim != 1 or chunk.shape[0] != _CHUNK_SAMPLES:
            raise RuntimeError("Silero VAD requires 512-sample float32 chunks")
        x = np.concatenate([self.context, chunk[None, :]], axis=1).astype(np.float32)
        feeds = {"input": x, "state": self.state}
        if "sr" in self.inputs:
            sr_shape = self.inputs["sr"].shape
            sr = np.array(_SAMPLE_RATE, dtype=np.int64)
            if sr_shape and len(sr_shape) == 1:
                sr = sr.reshape(1)
            feeds["sr"] = sr
        outputs = self.session.run(self.outputs, feeds)
        probability = float(np.asarray(outputs[0]).reshape(-1)[0])
        self.state = np.asarray(outputs[1], dtype=np.float32)
        self.context = x[:, -_CONTEXT_SAMPLES:]
        return probability


def _merge(ranges: list[list[int]], gap_ms: int, chunk_ms: int) -> list[list[int]]:
    merged: list[list[int]] = []
    for start, end in sorted(ranges):
        if merged and start * chunk_ms - merged[-1][1] * chunk_ms <= gap_ms:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return merged


def _ranges_from_probabilities(
    probs: list[float],
    chunk_ms: int,
    config: VadConfig,
    lower: int,
    upper: int,
) -> list[TimeSpan]:
    ranges: list[list[int]] = []
    triggered = False
    candidate_start = None
    speech_start = None
    silence_start = None
    last_active = None
    for index, probability in enumerate(probs):
        if not triggered:
            if probability >= config.threshold:
                if candidate_start is None:
                    candidate_start = index
                if (index - candidate_start + 1) * chunk_ms >= config.min_speech_ms:
                    triggered = True
                    speech_start = candidate_start
                    silence_start = None
                    last_active = index
            else:
                candidate_start = None
            continue
        if probability >= config.neg_threshold:
            last_active = index
            silence_start = None
        elif silence_start is None:
            silence_start = index
        if (
            silence_start is not None
            and (index - silence_start + 1) * chunk_ms >= config.min_silence_ms
        ):
            ranges.append([speech_start, silence_start])
            triggered = False
            candidate_start = None
            speech_start = None
            silence_start = None
            last_active = None
    if triggered and speech_start is not None:
        ranges.append([speech_start, (last_active if last_active is not None else speech_start) + 1])

    ranges = _merge(ranges, config.min_silence_ms, chunk_ms)
    ranges = [
        item for item in ranges if (item[1] - item[0]) * chunk_ms >= config.min_speech_ms
    ]
    padded: list[TimeSpan] = []
    for start, end in ranges:
        start_ms = max(lower, lower + start * chunk_ms - config.speech_pad_ms)
        end_ms = min(upper, lower + end * chunk_ms + config.speech_pad_ms)
        if end_ms > start_ms:
            padded.append(TimeSpan(start_ms, end_ms))
    padded.sort(key=lambda item: item.start_ms)
    merged: list[TimeSpan] = []
    for span in padded:
        if merged and span.start_ms <= merged[-1].end_ms:
            merged[-1] = TimeSpan(merged[-1].start_ms, max(merged[-1].end_ms, span.end_ms))
        else:
            merged.append(span)
    increment("vad_speech_ranges", len(merged))
    return merged


@timed("audio.vad")
def detect_speech_silero(audio: Track, config: VadConfig) -> list[TimeSpan]:
    """Return VAD speech ranges in the original video timebase."""
    if config.chunk_ms != 32:
        raise RuntimeError("vad.chunk_ms must be 32 for the 16 kHz Silero model")
    model = SileroVAD(
        config.model_path,
        threshold=config.threshold,
        neg_threshold=config.neg_threshold,
        threads=config.threads,
    )
    chunk_ms = config.chunk_ms
    probs: list[float] = []
    real_samples = 0
    with wave.open(str(audio.file), "rb") as reader:
        if reader.getnchannels() != 1 or reader.getsampwidth() != 2:
            raise RuntimeError("Silero VAD requires mono PCM16 WAV")
        if reader.getframerate() != _SAMPLE_RATE:
            raise RuntimeError("Silero VAD requires a 16 kHz WAV")
        while True:
            raw = reader.readframes(_CHUNK_SAMPLES)
            if not raw:
                break
            samples = model._np.frombuffer(raw, dtype="<i2").astype(model._np.float32) / 32768.0
            real_samples += len(samples)
            if len(samples) < _CHUNK_SAMPLES:
                samples = model._np.pad(samples, (0, _CHUNK_SAMPLES - len(samples)))
            probs.append(model.probability(samples))

    increment("vad_chunks", len(probs))
    if not probs or real_samples < _CHUNK_SAMPLES:
        return []
    return _ranges_from_probabilities(
        probs, chunk_ms, config, audio.span.start_ms, audio.span.end_ms
    )