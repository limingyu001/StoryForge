from __future__ import annotations

import math
import wave
from io import BytesIO
from pathlib import Path
from typing import Any, Callable

import numpy as np
from PIL import Image

from app.editing.animation import evaluate_transform
from app.editing.schema import (
    ClipItem,
    EditingAsset,
    EditingDocument,
    EditingSequence,
    EditingTrack,
    OverlayItem,
    TextItem,
    TextVisualStyle,
    item_timeline_duration_ms,
    item_timeline_end_ms,
    sequence_duration_ms,
)
from app.editing.speed import (
    curve_progress_array,
    edge_speed,
    source_position_ms,
)
from app.editing.transition_catalog import renderer_kind
from app.rendering.art_text import (
    apply_art_text_fonts,
    apply_art_text_slots,
)
from app.rendering.audio_envelope import audio_gain_factor_array
from app.rendering.blending import composite_layer
from app.rendering.filters import apply_filter_chain, compile_filter_chain
from app.rendering.media import ClipFrameDecoder, VideoEncoder, decode_audio
from app.rendering.svg_raster import ResvgRasterizer
from app.rendering.text_render import TextBlock, render_text_block, render_text_layer

ProgressCallback = Callable[[float, str], None]
# Audio is mixed in fixed-size blocks and written incrementally, so a long
# export never needs a full-timeline float32 mix buffer.
AUDIO_RENDER_BLOCK_SECONDS = 30
AUDIO_DECODE_MARGIN_MS = 10


def _clamp(value: float, minimum: float, maximum: float) -> float:
    return max(minimum, min(maximum, value))


def _asset_duration_ms(asset: EditingAsset | None) -> int | None:
    if asset is None:
        return None
    if asset.analysis.duration_ms is not None:
        return asset.analysis.duration_ms
    if asset.source.probe is not None:
        return asset.source.probe.duration_ms
    return None


def _effect_number(item: ClipItem, effect_type: str, param: str, fallback: float) -> float:
    for effect in item.effects:
        if not effect.enabled or effect.type != effect_type:
            continue
        value = effect.params.get(param)
        if value is not None and isinstance(value.value, (int, float)):
            return float(value.value)
    return fallback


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
    """Map decoded asset audio onto the clip's timeline span.

    Constant speed is the historical linear remap. A speed curve maps the
    source range across a timeline duration derived from the curve's average
    speed, and transition handles keep using the curve's edge rate.
    """
    if samples.size == 0 or output_samples <= 0:
        return np.zeros((0, 2), dtype=np.float32)
    speed = item.speed if item.speed > 0 else 1.0
    times_ms = place_ms + np.arange(output_samples, dtype=np.float64) / sample_rate * 1000.0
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


def _transition_window(
    transition, cut_ms: int
) -> tuple[int, int]:
    duration = max(1, transition.duration_ms)
    if transition.alignment == "center":
        before = after = duration / 2
    elif transition.alignment == "end":
        before, after = duration, 0
    else:
        before, after = 0, duration
    return max(0, int(round(cut_ms - before))), int(round(cut_ms + after))


def _curve_progress(curve: str, progress: float) -> float:
    p = _clamp(progress, 0.0, 1.0)
    if curve == "ease_in_out":
        return p * p * (3 - 2 * p)
    return p


def _scale_alpha(image: Image.Image, opacity: float) -> Image.Image:
    if opacity >= 0.999:
        return image
    alpha = image.getchannel("A").point(lambda value: int(value * opacity))
    result = image.copy()
    result.putalpha(alpha)
    return result


def _zoom_image(image: Image.Image, scale: float, width: int, height: int) -> Image.Image:
    if abs(scale - 1.0) < 0.001:
        return image
    if scale > 1.0:
        # Magnifying and then cropping to the canvas is equivalent (and
        # pixel-identical with bicubic here) to cropping the source region
        # first and resizing it to the canvas. The latter never allocates an
        # image larger than the output, which matters at scale 4-10.
        crop_width = max(1, int(round(image.width / scale)))
        crop_height = max(1, int(round(image.height / scale)))
        left = max(0, (image.width - crop_width) // 2)
        top = max(0, (image.height - crop_height) // 2)
        cropped = image.crop(
            (left, top, left + crop_width, top + crop_height)
        )
        return cropped.resize(
            (width, height), Image.Resampling.BICUBIC
        )
    resized = image.resize(
        (max(1, int(width * scale)), max(1, int(height * scale))),
        Image.Resampling.BICUBIC,
    )
    canvas = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    canvas.alpha_composite(
        resized,
        (
            int(round((width - resized.width) / 2)),
            int(round((height - resized.height) / 2)),
        ),
    )
    return canvas


class TimelineRenderer:
    def __init__(
        self,
        document: EditingDocument,
        *,
        project_id: str,
        storage,
        config: Any,
        width: int | None = None,
        height: int | None = None,
        fps: int | None = None,
    ) -> None:
        self.document = document
        self.project_id = project_id
        self.storage = storage
        self.config = config
        self.sequence: EditingSequence = document.sequences[0]
        self.width = int(width or self.sequence.format.width)
        self.height = int(height or self.sequence.format.height)
        self.fps = max(1, int(fps or self.sequence.format.fps))
        self.sample_rate = self.sequence.format.sample_rate
        self.duration_ms = sequence_duration_ms(self.sequence)
        self.assets: dict[str, EditingAsset] = {
            asset.id: asset for asset in document.assets.items
        }
        # Rendering asks "which clip/transition is active at t?" for every
        # frame. Pre-index the immutable render-time sequence so those lookups
        # do not rescan every track and transition.
        self.items_by_id: dict[str, Any] = {
            item.id: item
            for track in self.sequence.tracks
            for item in track.items
        }
        self.item_start_ms: dict[str, int] = {
            item.id: item.timeline_start_ms
            for track in self.sequence.tracks
            for item in track.items
        }
        self.track_item_ids: dict[str, set[str]] = {
            track.id: {item.id for item in track.items}
            for track in self.sequence.tracks
        }
        self.transitions_by_track: dict[str, list[Any]] = {}
        self.transitions_by_item: dict[str, list[Any]] = {}
        for transition in self.sequence.transitions:
            self.transitions_by_track.setdefault(
                transition.track_id, []
            ).append(transition)
            self.transitions_by_item.setdefault(
                transition.from_item_id, []
            ).append(transition)
            self.transitions_by_item.setdefault(
                transition.to_item_id, []
            ).append(transition)
        # Precompute the transition handles for every item once. The old
        # implementation rescanned the whole track for each transition for
        # every item, which made a 600-clip / 599-transition audio mix spend
        # seconds in lookups alone. The render-time sequence is immutable, so
        # this table stays valid for the whole render.
        self.transition_handles_by_item = self._build_transition_handles()
        self.styles: dict[str, TextVisualStyle] = {
            style.id: style for style in document.text_styles
        }
        self.fonts = {font.id: font for font in document.fonts}
        self.default_font_path = getattr(
            config, "resolved_editing_default_font_path", None
        )
        if self.default_font_path is None:
            raw = getattr(config, "editing_default_font_path", "")
            self.default_font_path = Path(raw) if raw else None
        self.decoders: dict[str, ClipFrameDecoder] = {}
        self.decoder_last_used: dict[str, int] = {}
        self.text_blocks: dict[str, TextBlock] = {}
        self.filter_cache: dict[str, list] = {}
        self._effect_specs: dict[str, dict] | None = None
        self.overlay_cache: dict[str, Image.Image] = {}
        self.overlay_geometry_cache: dict[
            str, tuple[tuple, Image.Image]
        ] = {}
        self._font_paths: list[Path] | None = None
        self.rasterizer = ResvgRasterizer(
            binary=(
                getattr(config, "resolved_resvg_bin", None)
                or getattr(config, "resvg_bin", "resvg")
            ),
            timeout=float(
                getattr(config, "resvg_timeout_seconds", 20.0)
            ),
        )

    # --- Lookups ---------------------------------------------------------

    def asset_path(self, item: ClipItem) -> Path | None:
        asset = self.assets.get(item.source.asset_id)
        if asset is None or not asset.source.relative_path:
            return None
        try:
            path = self.storage.get_media_path(
                self.project_id, asset.source.relative_path
            )
        except Exception:
            return None
        return path if path.is_file() else None

    def item_at(self, track: EditingTrack, time_ms: float):
        """Binary-search the sorted, non-overlapping items on one track."""
        items = track.items
        low, high = 0, len(items) - 1
        found = -1
        while low <= high:
            middle = (low + high) // 2
            item = items[middle]
            if item.timeline_start_ms <= time_ms:
                found = middle
                low = middle + 1
            else:
                high = middle - 1
        if found < 0:
            return None
        item = items[found]
        if not getattr(item, "enabled", False):
            return None
        if isinstance(item, ClipItem):
            end_ms = item_timeline_end_ms(item)
        else:
            end_ms = item.timeline_start_ms + int(item.duration_ms)
        return item if time_ms < end_ms else None

    def clip_at(self, track: EditingTrack, time_ms: float) -> ClipItem | None:
        item = self.item_at(track, time_ms)
        return item if isinstance(item, ClipItem) else None

    def active_transition(self, track: EditingTrack, time_ms: float):
        track_ids = self.track_item_ids.get(track.id, set())
        for transition in self.transitions_by_track.get(track.id, ()):
            if (
                transition.from_item_id not in track_ids
                or transition.to_item_id not in track_ids
            ):
                continue
            from_item = self.items_by_id.get(transition.from_item_id)
            to_item = self.items_by_id.get(transition.to_item_id)
            if not isinstance(from_item, ClipItem) or not isinstance(
                to_item, ClipItem
            ):
                continue
            start, end = _transition_window(
                transition, to_item.timeline_start_ms
            )
            if start <= time_ms < end:
                return transition, from_item, to_item, start, end
        return None

    def source_ms(self, item: ClipItem, time_ms: float) -> float:
        local_ms = time_ms - item.timeline_start_ms
        duration = item_timeline_duration_ms(item)
        desired = source_position_ms(item, local_ms, duration)
        asset = self.assets.get(item.source.asset_id)
        asset_duration = _asset_duration_ms(asset)
        if desired < 0:
            return 0.0
        if asset_duration is not None:
            return min(float(desired), float(max(0, asset_duration - 20)))
        return float(desired)

    def decoder_for(self, item: ClipItem, source_ms: float, frame_index: int):
        path = self.asset_path(item)
        if path is None:
            return None
        decoder = self.decoders.get(item.id)
        if decoder is None:
            decoder = ClipFrameDecoder(
                path,
                start_ms=int(source_ms),
                fps=self.fps,
                width=self.width,
                height=self.height,
                config=self.config,
            )
            self.decoders[item.id] = decoder
        self.decoder_last_used[item.id] = frame_index
        return decoder

    def cleanup_decoders(self, frame_index: int) -> None:
        stale = [
            item_id
            for item_id, last_used in self.decoder_last_used.items()
            if frame_index - last_used > self.fps * 5
        ]
        for item_id in stale:
            decoder = self.decoders.pop(item_id, None)
            if decoder is not None:
                decoder.close()
            self.decoder_last_used.pop(item_id, None)

    # --- Video -----------------------------------------------------------

    def effect_spec_map(self) -> dict[str, dict]:
        if self._effect_specs is None:
            from app.editing.effect_catalog import effect_specs

            self._effect_specs = effect_specs()
        return self._effect_specs

    def apply_video_filters(self, frame: Image.Image, item: ClipItem) -> Image.Image:
        if not item.effects:
            return frame
        chain = compile_filter_chain(
            item, self.filter_cache, specs=self.effect_spec_map()
        )
        return apply_filter_chain(frame, chain)

    def _apply_transform(
        self,
        frame: Image.Image,
        transform,
        local_ms: float,
        *,
        opacity_multiplier: float = 1.0,
    ) -> Image.Image:
        values = evaluate_transform(transform, local_ms)
        opacity = _clamp(
            values["opacity"] * opacity_multiplier,
            0.0,
            1.0,
        )
        image = frame
        if abs(values["scale"] - 1.0) > 0.001:
            image = _zoom_image(image, values["scale"], self.width, self.height)
        if abs(values["rotation"]) > 0.01:
            rotated = image.rotate(
                values["rotation"],
                resample=Image.Resampling.BICUBIC,
                expand=True,
            )
            canvas = Image.new("RGBA", (self.width, self.height), (0, 0, 0, 0))
            canvas.alpha_composite(
                rotated,
                (
                    int(round((self.width - rotated.width) / 2)),
                    int(round((self.height - rotated.height) / 2)),
                ),
            )
            image = canvas
        image = _scale_alpha(image, opacity)
        if abs(values["x"]) < 0.01 and abs(values["y"]) < 0.01:
            return image
        canvas = Image.new("RGBA", (self.width, self.height), (0, 0, 0, 0))
        canvas.alpha_composite(
            image,
            (
                int(round(values["x"])),
                int(round(values["y"])),
            ),
        )
        return canvas

    def apply_video_transform(
        self, frame: Image.Image, item: ClipItem, local_ms: float
    ) -> Image.Image:
        return self._apply_transform(
            frame,
            item.transform,
            local_ms,
            opacity_multiplier=_effect_number(
                item, "opacity", "opacity", 1.0
            ),
        )

    def transition_image(
        self,
        kind: str,
        outgoing: Image.Image,
        incoming: Image.Image,
        progress: float,
        params: dict[str, Any],
    ) -> Image.Image:
        p = _clamp(progress, 0.0, 1.0)
        if kind == "dissolve":
            p = _curve_progress(str(params.get("curve", "linear")), p)
            return Image.blend(outgoing, incoming, p)
        if kind == "slide":
            direction = str(params.get("direction", "left"))
            fade = bool(params.get("fade", False))
            out_img = _scale_alpha(outgoing, 1 - p) if fade else outgoing
            in_img = _scale_alpha(incoming, p) if fade else incoming
            canvas = Image.new("RGBA", (self.width, self.height), (0, 0, 0, 0))
            if direction == "right":
                out_offset = (int(p * self.width), 0)
                in_offset = (int(-(1 - p) * self.width), 0)
            elif direction == "up":
                out_offset = (0, int(-p * self.height))
                in_offset = (0, int((1 - p) * self.height))
            elif direction == "down":
                out_offset = (0, int(p * self.height))
                in_offset = (0, int(-(1 - p) * self.height))
            else:
                out_offset = (int(-p * self.width), 0)
                in_offset = (int((1 - p) * self.width), 0)
            canvas.alpha_composite(out_img, out_offset)
            canvas.alpha_composite(in_img, in_offset)
            return canvas
        if kind == "wipe":
            direction = str(params.get("direction", "right"))
            softness = max(1.0, float(params.get("softness_px", 16)))
            if direction in {"left", "right"}:
                positions = np.arange(self.width, dtype=np.float32)
                if direction == "left":
                    alpha = np.clip((p * self.width - positions) / softness, 0, 1)
                else:
                    alpha = np.clip(
                        (positions - (1 - p) * self.width) / softness, 0, 1
                    )
                mask_array = np.tile(alpha * 255, (self.height, 1))
            else:
                positions = np.arange(self.height, dtype=np.float32)
                if direction == "up":
                    alpha = np.clip((p * self.height - positions) / softness, 0, 1)
                else:
                    alpha = np.clip(
                        (positions - (1 - p) * self.height) / softness, 0, 1
                    )
                mask_array = np.tile((alpha * 255)[:, None], (1, self.width))
            mask = Image.fromarray(mask_array.astype(np.uint8), "L")
            return Image.composite(incoming, outgoing, mask)
        if kind == "zoom_dissolve":
            p = _curve_progress(str(params.get("curve", "ease_in_out")), p)
            zoom_from = float(params.get("zoom_from", 1.15))
            out_img = _zoom_image(outgoing, 1 + p * 0.04, self.width, self.height)
            in_img = _zoom_image(
                incoming, zoom_from + (1 - zoom_from) * p, self.width, self.height
            )
            out_img = _scale_alpha(out_img, 1 - p)
            in_img = _scale_alpha(in_img, p)
            return Image.alpha_composite(out_img, in_img)
        return Image.blend(outgoing, incoming, p)

    def video_track_frame(
        self, track: EditingTrack, time_ms: float, frame_index: int
    ) -> tuple[Image.Image | None, str]:
        if track.type != "video" or track.state.hidden:
            return None, "normal"
        transition = self.active_transition(track, time_ms)
        if transition is not None:
            transition_obj, from_item, to_item, start, end = transition
            progress = (time_ms - start) / max(1, end - start)
            from_decoder = self.decoder_for(
                from_item,
                self.source_ms(from_item, time_ms),
                frame_index,
            )
            to_decoder = self.decoder_for(
                to_item,
                self.source_ms(to_item, time_ms),
                frame_index,
            )
            if from_decoder is None and to_decoder is None:
                return None, "normal"
            from_frame = (
                from_decoder.frame_at(self.source_ms(from_item, time_ms))
                if from_decoder is not None
                else None
            )
            to_frame = (
                to_decoder.frame_at(self.source_ms(to_item, time_ms))
                if to_decoder is not None
                else None
            )
            outgoing = (
                self.apply_video_transform(
                    self.apply_video_filters(from_frame, from_item),
                    from_item,
                    time_ms - from_item.timeline_start_ms,
                )
                if from_frame is not None
                else Image.new("RGBA", (self.width, self.height), (0, 0, 0, 0))
            )
            incoming = (
                self.apply_video_transform(
                    self.apply_video_filters(to_frame, to_item),
                    to_item,
                    time_ms - to_item.timeline_start_ms,
                )
                if to_frame is not None
                else Image.new("RGBA", (self.width, self.height), (0, 0, 0, 0))
            )
            kind = renderer_kind(transition_obj.type) or transition_obj.type
            return (
                self.transition_image(
                    kind,
                    outgoing,
                    incoming,
                    progress,
                    transition_obj.params or {},
                ),
                to_item.blend_mode,
            )

        item = self.clip_at(track, time_ms)
        if item is None:
            return None, "normal"
        decoder = self.decoder_for(
            item, self.source_ms(item, time_ms), frame_index
        )
        if decoder is None:
            return None, "normal"
        frame = decoder.frame_at(self.source_ms(item, time_ms))
        if frame is None:
            return None, "normal"
        return (
            self.apply_video_transform(
                self.apply_video_filters(frame, item),
                item,
                time_ms - item.timeline_start_ms,
            ),
            item.blend_mode,
        )

    # --- Overlays --------------------------------------------------------

    def _asset_file_path(self, asset: EditingAsset | None) -> Path | None:
        if asset is None or not asset.source.relative_path:
            return None
        try:
            path = self.storage.resolve_project_relative_path(
                self.project_id, asset.source.relative_path
            )
        except Exception:
            return None
        return path if path.is_file() else None

    def project_font_paths(self) -> list[Path]:
        if self._font_paths is not None:
            return self._font_paths
        paths: list[Path] = []
        for font in self.fonts.values():
            try:
                path = self.storage.resolve_project_relative_path(
                    self.project_id, font.relative_path
                )
            except Exception:
                continue
            if path.is_file() and path not in paths:
                paths.append(path)
        if (
            self.default_font_path is not None
            and self.default_font_path.is_file()
            and self.default_font_path not in paths
        ):
            paths.append(self.default_font_path)
        self._font_paths = paths
        return paths

    def _fit_overlay_image(
        self, image: Image.Image, fit: str
    ) -> Image.Image:
        frame = Image.new(
            "RGBA", (self.width, self.height), (0, 0, 0, 0)
        )
        if fit == "original":
            frame.alpha_composite(
                image,
                (
                    int(round((self.width - image.width) / 2)),
                    int(round((self.height - image.height) / 2)),
                ),
            )
            return frame
        scale = (
            max(self.width / image.width, self.height / image.height)
            if fit == "cover"
            else min(self.width / image.width, self.height / image.height)
        )
        width = max(1, int(round(image.width * scale)))
        height = max(1, int(round(image.height * scale)))
        resized = image.resize((width, height), Image.Resampling.LANCZOS)
        if fit == "cover":
            left = max(0, (width - self.width) // 2)
            top = max(0, (height - self.height) // 2)
            resized = resized.crop(
                (left, top, left + self.width, top + self.height)
            )
            frame.alpha_composite(resized, (0, 0))
        else:
            frame.alpha_composite(
                resized,
                (
                    int(round((self.width - width) / 2)),
                    int(round((self.height - height) / 2)),
                ),
            )
        return frame

    def _overlay_image(self, item: OverlayItem) -> Image.Image | None:
        cached = self.overlay_cache.get(item.id)
        if cached is not None:
            return cached

        image: Image.Image | None = None
        if item.art_text is not None:
            template = self.assets.get(item.art_text.template_asset_id)
            path = self._asset_file_path(template)
            if path is None:
                return None
            meta = template.text if template is not None else None
            slots = (
                meta.get("slots")
                if isinstance(meta, dict)
                and isinstance(meta.get("slots"), list)
                else []
            )
            replacements: dict[str, str] = {}
            for slot in slots:
                if not isinstance(slot, dict):
                    continue
                original = slot.get("original")
                slot_id = slot.get("id")
                if not isinstance(original, str) or not isinstance(slot_id, str):
                    continue
                replacements[original] = item.art_text.slots.get(
                    slot_id, original
                )
            svg = apply_art_text_slots(path.read_bytes(), replacements)
            fonts_meta = (
                meta.get("fonts")
                if isinstance(meta, dict)
                and isinstance(meta.get("fonts"), list)
                else []
            )
            family_map = {
                str(font.get("family")): str(
                    font.get("project_font_family")
                )
                for font in fonts_meta
                if isinstance(font, dict)
                and font.get("family")
                and font.get("project_font_family")
            }
            svg = apply_art_text_fonts(svg, family_map)
            missing_font = any(
                isinstance(font, dict) and font.get("missing")
                for font in fonts_meta
            )
            png = self.rasterizer.render(
                svg,
                fonts=self.project_font_paths(),
                width=self.width,
                skip_system_fonts=not missing_font,
            )
            art = Image.open(BytesIO(png)).convert("RGBA")
            frame = Image.new(
                "RGBA", (self.width, self.height), (0, 0, 0, 0)
            )
            frame.alpha_composite(
                art,
                (
                    int(round((self.width - art.width) / 2)),
                    int(round((self.height - art.height) / 2)),
                ),
            )
            image = frame
        elif item.asset_id is not None:
            asset = self.assets.get(item.asset_id)
            path = self._asset_file_path(asset)
            if path is None:
                return None
            if path.suffix.lower() == ".svg":
                png = self.rasterizer.render(
                    path.read_bytes(),
                    fonts=self.project_font_paths(),
                    width=self.width,
                )
                overlay = Image.open(BytesIO(png)).convert("RGBA")
            else:
                with Image.open(path) as loaded:
                    overlay = loaded.convert("RGBA")
            image = self._fit_overlay_image(overlay, item.fit)
        if image is None:
            return None
        if item.effects:
            chain = compile_filter_chain(
                item, self.filter_cache, specs=self.effect_spec_map()
            )
            if chain:
                image = apply_filter_chain(image, chain)
        self.overlay_cache[item.id] = image
        return image

    def _overlay_layer(self, item: OverlayItem, image: Image.Image, local_ms: float) -> Image.Image:
        """Cache static overlay geometry; only animate opacity per frame.

        A full-length art-text overlay with a constant scale/position would
        otherwise resize and recomposite the whole 1080×1920 transparent
        canvas on every frame. Geometry (x/y/scale/rotation) is cached; when
        only opacity is keyframed, the per-frame work is one alpha multiply.
        """

        transform = item.transform
        animated_geometry = set(transform.keyframes) & {
            "x",
            "y",
            "scale",
            "rotation",
        }
        if animated_geometry:
            return self._apply_transform(image, transform, local_ms)
        key = (
            transform.x,
            transform.y,
            transform.scale,
            transform.rotation,
            transform.anchor,
        )
        cached = self.overlay_geometry_cache.get(item.id)
        if cached is None or cached[0] != key:
            geometry_transform = transform.model_copy(deep=True)
            geometry_transform.opacity = 1.0
            geometry_transform.keyframes = {
                prop: frames
                for prop, frames in geometry_transform.keyframes.items()
                if prop != "opacity"
            }
            cached = (
                key,
                self._apply_transform(image, geometry_transform, local_ms),
            )
            self.overlay_geometry_cache[item.id] = cached
        values = evaluate_transform(transform, local_ms)
        return _scale_alpha(cached[1], _clamp(values["opacity"], 0.0, 1.0))

    def overlay_frame(
        self,
        time_ms: float,
        base: Image.Image | None = None,
    ) -> Image.Image | None:
        tracks = sorted(
            (
                track
                for track in self.sequence.tracks
                if track.type == "overlay" and not track.state.hidden
            ),
            key=lambda track: track.index,
        )
        canvas = (
            base
            if base is not None
            else Image.new("RGBA", (self.width, self.height), (0, 0, 0, 0))
        )
        rendered = False
        for track in tracks:
            active = self.item_at(track, time_ms)
            if not isinstance(active, OverlayItem):
                continue
            image = self._overlay_image(active)
            if image is None:
                continue
            layer = self._overlay_layer(
                active, image, time_ms - active.timeline_start_ms
            )
            canvas = composite_layer(canvas, layer, active.blend_mode)
            rendered = True
        return canvas if rendered else None

    # --- Text ------------------------------------------------------------

    def text_style(self, item: TextItem) -> TextVisualStyle | None:
        return (
            item.text.style
            or self.styles.get(item.text.style_id or "")
            or self.styles.get(self.document.settings.default_text_style_id or "")
            or next(iter(self.styles.values()), None)
        )

    def font_path_for_style(self, style: TextVisualStyle) -> Path | None:
        font_id = getattr(style.font, "asset_id", None)
        if not font_id:
            return None
        font = self.fonts.get(font_id)
        if font is None:
            return None
        try:
            path = self.storage.resolve_project_relative_path(
                self.project_id, font.relative_path
            )
        except Exception:
            return None
        return path if path.is_file() else None

    def text_frame(self, time_ms: float) -> Image.Image | None:
        # Text transforms, animation offsets and font sizes are authored in
        # sequence pixels. Compose in that space before scaling to an export
        # resolution so a lower-resolution export keeps subtitles on-screen.
        text_width = self.sequence.format.width
        text_height = self.sequence.format.height
        canvas = None
        tracks = sorted(
            (
                track
                for track in self.sequence.tracks
                if track.type == "subtitle" and not track.state.hidden
            ),
            key=lambda track: track.index,
        )
        for track in tracks:
            item = self.item_at(track, time_ms)
            if not isinstance(item, TextItem):
                continue
            style = self.text_style(item)
            if style is None:
                continue
            if canvas is None:
                canvas = Image.new("RGBA", (text_width, text_height), (0, 0, 0, 0))
            font_path = self.font_path_for_style(style)
            block = self.text_blocks.get(item.id)
            if block is None:
                block = render_text_block(
                    item,
                    style,
                    text_width,
                    text_height,
                    font_path=font_path,
                    default_font_path=self.default_font_path,
                )
                self.text_blocks[item.id] = block
            layer = render_text_layer(
                item,
                style,
                text_width,
                text_height,
                time_ms - item.timeline_start_ms,
                block,
                font_path=font_path,
                default_font_path=self.default_font_path,
            )
            canvas = Image.alpha_composite(canvas, layer)
        if canvas is None:
            return None
        if canvas.size != (self.width, self.height):
            canvas = canvas.resize((self.width, self.height), Image.Resampling.LANCZOS)
        return canvas

    # --- Audio -----------------------------------------------------------

    def _build_transition_handles(self) -> dict[str, tuple[int, int]]:
        handles: dict[str, tuple[int, int]] = {}
        for transitions in self.transitions_by_track.values():
            for transition in transitions:
                to_item = self.items_by_id.get(transition.to_item_id)
                from_item = self.items_by_id.get(transition.from_item_id)
                to_start = (
                    to_item.timeline_start_ms
                    if isinstance(to_item, ClipItem)
                    else 0
                )
                start, end = _transition_window(transition, to_start)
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

    def transition_handles(self, track: EditingTrack, item: ClipItem) -> tuple[int, int]:
        return self.transition_handles_by_item.get(item.id, (0, 0))

    def render_audio(
        self, output_path: Path, duration_ms: int, *, start_ms: int = 0
    ) -> bool:
        tracks = [
            track
            for track in self.sequence.tracks
            if track.type == "audio" and not track.state.muted
        ]
        if not tracks:
            return False
        total_samples = max(
            1, int(round(duration_ms / 1000 * self.sample_rate))
        )
        start_samples = int(round(start_ms / 1000 * self.sample_rate))
        block_samples = max(1, self.sample_rate * AUDIO_RENDER_BLOCK_SECONDS)

        # Resolve the immutable per-item render state once. The block loop below
        # only re-decodes the source range that intersects each output block.
        entries: list[tuple] = []
        for track in tracks:
            for item in track.items:
                if not isinstance(item, ClipItem) or not item.enabled:
                    continue
                path = self.asset_path(item)
                if path is None:
                    continue
                asset = self.assets.get(item.source.asset_id)
                asset_duration = _asset_duration_ms(asset)
                left_handle, right_handle = self.transition_handles(track, item)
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
                        track,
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

        with wave.open(str(output_path), "wb") as handle:
            handle.setnchannels(2)
            handle.setsampwidth(2)
            handle.setframerate(self.sample_rate)
            for block_start in range(0, total_samples, block_samples):
                block_len = min(block_samples, total_samples - block_start)
                mix = np.zeros((block_len, 2), dtype=np.float32)
                block_start_ms = (
                    start_ms
                    + block_start * 1000.0 / self.sample_rate
                )
                block_end_ms = (
                    start_ms
                    + (block_start + block_len) * 1000.0 / self.sample_rate
                )
                for (
                    track,
                    item,
                    path,
                    asset_duration,
                    place_ms,
                    span_end_ms,
                    source_start,
                    source_end,
                    item_duration_ms,
                ) in entries:
                    range_start = max(place_ms, block_start_ms)
                    range_end = min(span_end_ms, block_end_ms)
                    if range_end <= range_start:
                        continue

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
                        continue
                    samples = decode_audio(
                        path,
                        start_ms=decode_start,
                        duration_ms=decode_duration,
                        sample_rate=self.sample_rate,
                        config=self.config,
                    )
                    if samples.size == 0:
                        continue
                    output_samples = max(
                        0,
                        int(
                            round(
                                (range_end - range_start)
                                / 1000
                                * self.sample_rate
                            )
                        ),
                    )
                    samples = _audio_timeline_samples(
                        samples,
                        item,
                        decode_start_ms=decode_start,
                        place_ms=range_start,
                        output_samples=output_samples,
                        sample_rate=self.sample_rate,
                        item_duration_ms=item_duration_ms,
                    )
                    absolute_offset = int(
                        round(range_start / 1000 * self.sample_rate)
                    )
                    offset = absolute_offset - start_samples - block_start
                    skip = max(0, -offset)
                    start_out = max(0, offset)
                    length = min(
                        max(0, samples.shape[0] - skip),
                        block_len - start_out,
                    )
                    if length <= 0:
                        continue
                    samples = samples[skip : skip + length]
                    gain = _effect_number(item, "audio_gain", "gain_db", 0.0)
                    base_gain = _clamp(10 ** (gain / 20), 0, 1)
                    envelope = np.full(length, base_gain, dtype=np.float32)
                    times = (
                        np.arange(
                            absolute_offset + skip,
                            absolute_offset + skip + length,
                            dtype=np.float64,
                        )
                        / self.sample_rate
                        * 1000
                    )
                    for transition in self.transitions_by_item.get(item.id, ()):
                        transition_start, transition_end = _transition_window(
                            transition,
                            self.item_start_ms.get(
                                transition.to_item_id, 0
                            ),
                        )
                        if transition_start >= transition_end:
                            continue
                        curve = str(
                            transition.params.get("curve", "equal_power")
                        )
                        progress = np.clip(
                            (times - transition_start)
                            / max(1, transition_end - transition_start),
                            0,
                            1,
                        )
                        if curve == "equal_power":
                            factors = (
                                np.sqrt(progress)
                                if item.id == transition.to_item_id
                                else np.sqrt(1 - progress)
                            )
                        else:
                            factors = (
                                progress
                                if item.id == transition.to_item_id
                                else 1 - progress
                            )
                        in_window = (
                            (times >= transition_start)
                            & (times < transition_end)
                        )
                        envelope = np.where(
                            in_window, envelope * factors, envelope
                        )
                    local_ms = times - item.timeline_start_ms
                    envelope = envelope * audio_gain_factor_array(
                        item, local_ms
                    ).astype(np.float32)
                    envelope = np.clip(envelope, 0.0, 1.0)
                    mix[start_out : start_out + length] += (
                        samples * envelope[:, None]
                    )

                audio = np.clip(mix, -1.0, 1.0)
                pcm = (audio * 32767.0).astype("<i2")
                handle.writeframes(pcm.tobytes())
        return True

    # --- Render loop -----------------------------------------------------

    def compose_frame(self, time_ms: float, frame_index: int) -> Image.Image:
        canvas = Image.new("RGBA", (self.width, self.height), (0, 0, 0, 0))
        video_tracks = sorted(
            (
                track
                for track in self.sequence.tracks
                if track.type == "video" and not track.state.hidden
            ),
            key=lambda track: track.index,
        )
        for track in video_tracks:
            layer, blend_mode = self.video_track_frame(
                track, time_ms, frame_index
            )
            if layer is not None:
                canvas = composite_layer(canvas, layer, blend_mode)
        overlay_layer = self.overlay_frame(time_ms, canvas)
        if overlay_layer is not None:
            canvas = overlay_layer
        text_layer = self.text_frame(time_ms)
        if text_layer is not None:
            canvas = Image.alpha_composite(canvas, text_layer)
        return canvas

    def flatten(self, canvas: Image.Image) -> Image.Image:
        base = Image.new("RGB", (self.width, self.height), (0, 0, 0))
        base.paste(canvas, mask=canvas.getchannel("A"))
        return base

    def render_cover_frame(self, time_ms: float) -> Image.Image:
        duration = max(0, self.duration_ms)
        clamped = max(0.0, min(float(max(0, duration - 1)), float(time_ms)))
        frame_index = int(round(clamped * self.fps / 1000))
        canvas = self.compose_frame(clamped, frame_index)
        return self.flatten(canvas)

    def close(self) -> None:
        for decoder in self.decoders.values():
            decoder.close()
        self.decoders.clear()

    def render(
        self,
        output_path: Path,
        progress: ProgressCallback,
        *,
        cover_path: Path | None = None,
        video_bitrate_kbps: int | None = None,
        start_ms: int = 0,
        end_ms: int | None = None,
    ) -> None:
        timeline_duration = max(0, self.duration_ms)
        range_start = max(0, min(int(start_ms), timeline_duration))
        range_end = (
            timeline_duration
            if end_ms is None
            else max(range_start, min(int(end_ms), timeline_duration))
        )
        duration_ms = range_end - range_start
        if duration_ms <= 0:
            raise RuntimeError("导出区间为空，无法导出")
        total_frames = max(1, int(math.ceil(duration_ms / 1000 * self.fps)))
        audio_path = output_path.with_suffix(".wav")
        has_audio = self.render_audio(
            audio_path, duration_ms, start_ms=range_start
        )
        if has_audio:
            progress(0.02, "混音完成，开始逐帧合成")
        log_path = output_path.with_suffix(".ffmpeg.log")
        encoder = VideoEncoder(
            output_path,
            width=self.width,
            height=self.height,
            fps=self.fps,
            audio_path=audio_path if has_audio else None,
            cover_path=cover_path,
            log_path=log_path,
            config=self.config,
            video_bitrate_kbps=video_bitrate_kbps,
        )
        try:
            for frame_index in range(total_frames):
                time_ms = range_start + frame_index * 1000 / self.fps
                base = self.flatten(
                    self.compose_frame(time_ms, frame_index)
                )
                encoder.write(base)
                if frame_index % 5 == 0:
                    progress(
                        0.05
                        + 0.9 * (frame_index + 1) / total_frames,
                        f"合成第 {frame_index + 1}/{total_frames} 帧",
                    )
                if frame_index % 30 == 0:
                    self.cleanup_decoders(frame_index)
        except BaseException:
            encoder.abort()
            raise
        finally:
            self.close()
        encoder.close()
        if audio_path.exists():
            audio_path.unlink(missing_ok=True)
        log_path.unlink(missing_ok=True)
        progress(1.0, "导出完成")


def to_start(track: EditingTrack, item_id: str) -> int:
    for item in track.items:
        if item.id == item_id:
            return item.timeline_start_ms
    return 0
