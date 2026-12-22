from __future__ import annotations

"""Timeline audio mixing.

Audio stays a sample-accurate DSP helper (decoding via FFmpeg, envelope and
speed-curve resampling via NumPy). Video frames are rendered exclusively by
the FFmpeg graph engine; this module only produces the mixed WAV that the
engine muxes into the output.
"""

import math
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable

import numpy as np

from app.editing.schema import (
    ClipItem,
    EditingDocument,
    EditingTrack,
    item_timeline_duration_ms,
    item_timeline_end_ms,
)
from app.editing.speed import curve_progress_array, edge_speed, source_position_ms
from app.rendering.audio_envelope import audio_gain_factor_array
from app.rendering.media import decode_audio
from app.rendering.resources import asset_duration_ms, asset_file_path, effect_number

AUDIO_RENDER_BLOCK_SECONDS = 30
AUDIO_DECODE_MARGIN_MS = 10


def transition_window(transition: Any, cut_ms: int) -> tuple[int, int]:
    duration = max(1, transition.duration_ms)
    if transition.alignment == "center":
        before = after = duration / 2
    elif transition.alignment == "end":
        before, after = duration, 0
    else:
        before, after = 0, duration
    return max(0, int(round(cut_ms - before))), int(round(cut_ms + after))


def build_transition_handles(
    sequence: Any,
) -> dict[str, tuple[int, int]]:
    items_by_id = {
        item.id: item
        for track in sequence.tracks
        for item in track.items
    }
    handles: dict[str, tuple[int, int]] = {}
    for transition in sequence.transitions:
        to_item = items_by_id.get(transition.to_item_id)
        from_item = items_by_id.get(transition.from_item_id)
        to_start = (
            to_item.timeline_start_ms if isinstance(to_item, ClipItem) else 0
        )
        start, end = transition_window(transition, to_start)
        if isinstance(to_item, ClipItem):
            left, right = handles.get(to_item.id, (0, 0))
            handles[to_item.id] = (
                max(left, int(round(to_item.timeline_start_ms - start))),
                right,
            )
        if isinstance(from_item, ClipItem):
            left, right = handles.get(from_item.id, (0, 0))
            handles[from_item.id] = (
                left,
                max(right, int(round(end - item_timeline_end_ms(from_item)))),
            )
    return handles


def _audio_timeline_samples(
    samples: np.ndarray,
    item: ClipItem,
    *,
    decode_start_ms: int,
    place_ms: int,
    output_samples: int,
    sample_rate: int,
    item_duration_ms: int,
) -> np.ndarray:
    if samples.size == 0 or output_samples <= 0:
        return np.zeros((0, 2), dtype=np.float32)
    speed = item.speed if item.speed > 0 else 1.0
    times_ms = (
        place_ms
        + np.arange(output_samples, dtype=np.float64) / sample_rate * 1000.0
    )
    local_ms = times_ms - item.timeline_start_ms
    duration = max(1, item_duration_ms)
    if item.speed_curve is None:
        source_ms = item.source.in_ms + local_ms * speed
    else:
        progress = local_ms / duration
        source_ms = item.source.in_ms + (
            item.source.out_ms - item.source.in_ms
        ) * curve_progress_array(item.speed_curve, progress)
        left = local_ms < 0
        right = local_ms > duration
        if np.any(left):
            source_ms[left] = item.source.in_ms + local_ms[left] * speed * (
                edge_speed(item.speed_curve, start=True)
            )
        if np.any(right):
            source_ms[right] = item.source.out_ms + (
                local_ms[right] - duration
            ) * speed * edge_speed(item.speed_curve, start=False)
    positions = (source_ms - decode_start_ms) / 1000.0 * sample_rate
    positions = np.clip(positions, 0.0, max(0, samples.shape[0] - 1))
    base = np.arange(samples.shape[0])
    channels = [
        np.interp(positions, base, samples[:, channel])
        for channel in range(samples.shape[1])
    ]
    return np.stack(channels, axis=1).astype(np.float32)


def render_audio_mix(
    document: EditingDocument,
    *,
    project_id: str,
    storage: Any,
    config: Any,
    output_path: Path,
    duration_ms: int,
    start_ms: int = 0,
    on_progress: Callable[[float, str], None] | None = None,
) -> bool:
    """Mix all audible tracks into a stereo PCM16 WAV for the export range.

    Decoding of independent clips inside one render block runs in parallel;
    sample mixing remains deterministic in track/item order.
    """

    sequence = document.sequences[0]
    sample_rate = int(sequence.format.sample_rate)
    tracks: list[EditingTrack] = [
        track
        for track in sequence.tracks
        if track.type == "audio" and not track.state.muted
    ]
    if not tracks:
        return False
    transitions_by_item: dict[str, list[Any]] = {}
    for transition in sequence.transitions:
        transitions_by_item.setdefault(transition.from_item_id, []).append(
            transition
        )
        transitions_by_item.setdefault(transition.to_item_id, []).append(
            transition
        )
    assets = {asset.id: asset for asset in document.assets.items}
    item_start_ms = {
        item.id: item.timeline_start_ms
        for track in sequence.tracks
        for item in track.items
    }
    handles_by_item = build_transition_handles(sequence)

    total_samples = max(1, int(round(duration_ms / 1000 * sample_rate)))
    start_samples = int(round(start_ms / 1000 * sample_rate))
    block_samples = max(1, int(sample_rate * AUDIO_RENDER_BLOCK_SECONDS))
    n_blocks = max(1, math.ceil(total_samples / block_samples))

    entries: list[tuple] = []
    for track in tracks:
        for item in track.items:
            if not isinstance(item, ClipItem) or not item.enabled:
                continue
            asset = assets.get(item.source.asset_id)
            path = asset_file_path(storage, project_id, asset)
            if path is None:
                continue
            asset_duration = asset_duration_ms(asset)
            left_handle, right_handle = handles_by_item.get(item.id, (0, 0))
            place_ms = max(0, item.timeline_start_ms - left_handle)
            span_end_ms = item_timeline_end_ms(item) + right_handle
            if span_end_ms <= start_ms or place_ms >= start_ms + duration_ms:
                continue
            source_start = max(0, item.source.in_ms - left_handle)
            source_end = item.source.out_ms + right_handle
            if asset_duration is not None:
                source_end = min(source_end, asset_duration)
            entries.append(
                (
                    item,
                    path,
                    asset_duration,
                    place_ms,
                    span_end_ms,
                    source_start,
                    source_end,
                    item_timeline_duration_ms(item),
                )
            )

    total_units = max(1, n_blocks * max(1, len(entries)))
    if on_progress is not None:
        on_progress(0.0, "准备音频混音")

    def notify(units_done: int) -> None:
        if on_progress is not None:
            on_progress(
                max(0.0, min(1.0, units_done / total_units)),
                "混音中",
            )

    def build_decode_job(
        entry: tuple, block_start_ms: float, block_end_ms: float
    ) -> dict[str, Any] | None:
        (
            item,
            path,
            asset_duration,
            place_ms,
            span_end_ms,
            source_start,
            source_end,
            item_duration_ms,
        ) = entry
        range_start = max(place_ms, block_start_ms)
        range_end = min(span_end_ms, block_end_ms)
        if range_end <= range_start:
            return None
        decode_start = source_start
        decode_end = source_end
        if range_start > item.timeline_start_ms:
            mapped = source_position_ms(
                item,
                range_start - item.timeline_start_ms,
                item_duration_ms,
            )
            decode_start = max(
                source_start,
                int(math.floor(mapped)) - AUDIO_DECODE_MARGIN_MS,
            )
        if range_end < span_end_ms:
            mapped = source_position_ms(
                item,
                range_end - item.timeline_start_ms,
                item_duration_ms,
            )
            decode_end = min(
                source_end,
                int(math.ceil(mapped)) + AUDIO_DECODE_MARGIN_MS,
            )
        if asset_duration is not None:
            decode_end = min(decode_end, asset_duration)
        decode_end = max(decode_start, decode_end)
        decode_duration = decode_end - decode_start
        if decode_duration <= 0:
            return None
        return {
            "item": item,
            "path": path,
            "range_start": range_start,
            "range_end": range_end,
            "decode_start": decode_start,
            "decode_duration": decode_duration,
            "item_duration_ms": item_duration_ms,
        }

    workers = min(8, max(1, len(entries)))
    units_done = 0
    with ThreadPoolExecutor(
        max_workers=workers, thread_name_prefix="sf-audio-decode"
    ) as executor, wave.open(str(output_path), "wb") as handle:
        handle.setnchannels(2)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        for block_index, block_start in enumerate(
            range(0, total_samples, block_samples)
        ):
            block_len = min(block_samples, total_samples - block_start)
            mix = np.zeros((block_len, 2), dtype=np.float32)
            block_start_ms = (
                start_ms + block_start * 1000.0 / sample_rate
            )
            block_end_ms = (
                start_ms
                + (block_start + block_len) * 1000.0 / sample_rate
            )
            block_floor = block_index * max(1, len(entries))
            pending: list[tuple[dict[str, Any], Any]] = []
            for entry in entries:
                job = build_decode_job(entry, block_start_ms, block_end_ms)
                if job is None:
                    continue
                future = executor.submit(
                    decode_audio,
                    job["path"],
                    start_ms=job["decode_start"],
                    duration_ms=job["decode_duration"],
                    sample_rate=sample_rate,
                    config=config,
                )
                pending.append((job, future))

            for pending_index, (job, future) in enumerate(pending):
                samples = future.result()
                units_done = block_floor + pending_index + 1
                notify(units_done)
                if samples.size != 0:
                    item: ClipItem = job["item"]
                    range_start = job["range_start"]
                    range_end = job["range_end"]
                    decode_start = job["decode_start"]
                    item_duration_ms = job["item_duration_ms"]
                    output_samples = max(
                        0,
                        int(
                            round(
                                (range_end - range_start)
                                / 1000
                                * sample_rate
                            )
                        ),
                    )
                    samples = _audio_timeline_samples(
                        samples,
                        item,
                        decode_start_ms=decode_start,
                        place_ms=range_start,
                        output_samples=output_samples,
                        sample_rate=sample_rate,
                        item_duration_ms=item_duration_ms,
                    )
                    absolute_offset = int(
                        round(range_start / 1000 * sample_rate)
                    )
                    offset = absolute_offset - start_samples - block_start
                    skip = max(0, -offset)
                    start_out = max(0, offset)
                    length = min(
                        max(0, samples.shape[0] - skip),
                        block_len - start_out,
                    )
                    if length > 0:
                        samples = samples[skip : skip + length]
                        gain = effect_number(
                            item, "audio_gain", "gain_db", 0.0
                        )
                        base_gain = max(0.0, min(1.0, 10 ** (gain / 20)))
                        envelope = np.full(
                            length, base_gain, dtype=np.float32
                        )
                        times = (
                            np.arange(
                                absolute_offset + skip,
                                absolute_offset + skip + length,
                                dtype=np.float64,
                            )
                            / sample_rate
                            * 1000
                        )
                        for transition in transitions_by_item.get(
                            item.id, ()
                        ):
                            transition_start, transition_end = transition_window(
                                transition,
                                item_start_ms.get(
                                    transition.to_item_id, 0
                                ),
                            )
                            if transition_start >= transition_end:
                                continue
                            curve = str(
                                transition.params.get(
                                    "curve", "equal_power"
                                )
                            )
                            transition_progress = np.clip(
                                (
                                    times - transition_start
                                )
                                / max(
                                    1, transition_end - transition_start
                                ),
                                0,
                                1,
                            )
                            if curve == "equal_power":
                                factors = (
                                    np.sqrt(transition_progress)
                                    if item.id == transition.to_item_id
                                    else np.sqrt(1 - transition_progress)
                                )
                            else:
                                factors = (
                                    transition_progress
                                    if item.id == transition.to_item_id
                                    else 1 - transition_progress
                                )
                            in_window = (
                                (times >= transition_start)
                                & (times < transition_end)
                            )
                            envelope = np.where(
                                in_window,
                                envelope * factors,
                                envelope,
                            )
                        local_ms = times - item.timeline_start_ms
                        envelope = envelope * audio_gain_factor_array(
                            item, local_ms
                        ).astype(np.float32)
                        envelope = np.clip(envelope, 0.0, 1.0)
                        mix[start_out : start_out + length] += (
                            samples * envelope[:, None]
                        )

            units_done = block_floor + max(1, len(entries))
            notify(units_done)
            audio = np.clip(mix, -1.0, 1.0)
            pcm = (audio * 32767.0).astype("<i2")
            handle.writeframes(pcm.tobytes())
    if on_progress is not None:
        on_progress(1.0, "混音完成")
    return True
