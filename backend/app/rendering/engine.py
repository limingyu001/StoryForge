from __future__ import annotations

"""Single FFmpeg export engine.

All video frames are decoded, transformed, transitioned, composited and
encoded in one FFmpeg filter graph. Python only prepares static raster assets
(text blocks, SVG overlays, gradient masks), plans the graph, and mixes audio
samples. There is no Python per-frame compositor and no alternate video engine.
"""

import math
import shutil
import subprocess
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from PIL import Image

from app.editing.animation import evaluate_number, evaluate_transform
from app.editing.schema import (
    ClipItem,
    EditingDocument,
    EditingSequence,
    EditingTrack,
    OverlayItem,
    TextItem,
    item_timeline_duration_ms,
    sequence_duration_ms,
)
from app.editing.speed import source_position_ms, timeline_local_ms
from app.editing.transition_catalog import renderer_kind
from app.rendering.audio_mix import render_audio_mix, transition_window
from app.rendering.ffmpeg_filters import build_ffmpeg_filter_plan
from app.rendering.filters import compile_filter_chain
from app.rendering.layers import (
    LayerBuilder,
    alpha_bbox,
    apply_static_transform,
)
from app.rendering.media import ffmpeg_bin
from app.rendering.resources import asset_duration_ms, effect_number
from app.rendering.stats import RenderStats
from app.rendering.text_render import evaluate_text_animation

ProgressCallback = Callable[[float, str], None]
AUDIO_BITRATE_KBPS = 192
ENGINE_NAME = "ffmpeg"
# Preparation (graph planning + audio mixing) owns the first 10% of the
# progress bar; FFmpeg timestamp progress fills the rest up to 98%.
PREP_PROGRESS_START = 0.01
PREP_PROGRESS_END = 0.10
FFMPEG_PROGRESS_END = 0.98
BLEND_MODES = (
    "normal",
    "multiply",
    "screen",
    "overlay",
    "darken",
    "lighten",
    "color-dodge",
    "color-burn",
    "hard-light",
    "soft-light",
    "difference",
    "exclusion",
)


class RenderError(RuntimeError):
    """Raised when the FFmpeg graph cannot be planned or executed."""


@dataclass
class EnginePlan:
    inputs: list[tuple[str, ...]]
    filter_complex: str
    video_label: str
    duration_ms: int
    width: int
    height: int
    fps: int
    total_frames: int
    cwd: Path
    workdir: tempfile.TemporaryDirectory
    layer_count: int = 0
    segment_count: int = 0

    def cleanup(self) -> None:
        self.workdir.cleanup()


@dataclass
class RenderResult:
    engine: str = ENGINE_NAME
    stats_path: Path | None = None


def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


def _c(value: float) -> str:
    """Compact numeric literal for FFmpeg expressions."""
    if abs(value) < 1e-12:
        return "0"
    return f"{value:.9g}"


def _q(expression: str) -> str:
    """Quote an FFmpeg expression for use inside a filtergraph."""
    return "'" + expression.replace("'", "") + "'"


def _ease_expr(u: str, easing: str) -> str:
    if easing == "linear":
        return u
    uu = f"clip({u},0,1)"
    if easing == "ease_in":
        return f"pow({uu},3)"
    if easing == "ease_out":
        return f"(1-pow(1-{uu},3))"
    if easing == "ease_in_out":
        return (
            f"if(lt({uu},0.5),4*pow({uu},3),"
            f"1-pow(-2*{uu}+2,3)/2)"
        )
    return uu


def _curve_progress_expr(curve: str, p: str) -> str:
    if curve == "ease_in_out":
        pp = f"clip({p},0,1)"
        return f"({pp}*{pp}*(3-2*{pp}))"
    return f"clip({p},0,1)"


def _property_expr(
    transform: Any,
    prop: str,
    *,
    time_at_t0_ms: float,
    factor: float = 1.0,
) -> str:
    """Piecewise expression matching evaluate_number() in expression time t.

    `time_at_t0_ms` is the item-local millisecond time when the expression's
    t is zero. Keyframes before/after the range clamp to the edge values,
    exactly like evaluate_number().
    """
    frames = sorted(
        transform.keyframes.get(prop) or [], key=lambda frame: frame.at_ms
    )
    if not frames:
        return _c(float(getattr(transform, prop)) * factor)
    values = [float(frame.value) * factor for frame in frames]
    if len(frames) == 1:
        return _c(values[0])
    tail = _c(values[-1])
    for index in range(len(frames) - 2, -1, -1):
        left = frames[index]
        right = frames[index + 1]
        t0 = (left.at_ms - time_at_t0_ms) / 1000.0
        span = (right.at_ms - left.at_ms) / 1000.0
        if span <= 0:
            segment = _c(values[index])
        else:
            u = f"((t-{_c(t0)})/{_c(span)})"
            eased = _ease_expr(u, left.easing)
            segment = (
                f"({_c(values[index])}+({_c(values[index + 1])}"
                f"-{_c(values[index])})*{eased})"
            )
        before = _c(values[index])
        tail = (
            f"if(lt(t,{_c(t0)}),{before},"
            f"if(lt(t,{_c(t0 + span)}),{segment},{tail}))"
        )
    return tail


def _sample_property(
    transform: Any,
    prop: str,
    *,
    time_at_t0_ms: float,
    frames: int,
    fps: int,
    factor: float = 1.0,
) -> list[float]:
    base = float(getattr(transform, prop))
    keyframes = sorted(
        transform.keyframes.get(prop) or [], key=lambda frame: frame.at_ms
    )
    values: list[float] = []
    for index in range(frames):
        local_ms = time_at_t0_ms + index * 1000.0 / fps
        value = evaluate_number(base, keyframes, local_ms)
        values.append(value * factor)
    return values


def _text_animation_params(
    animation: Any, duration_ms: int
) -> tuple[int, int, str]:
    if animation is None or animation.preset == "none":
        return 0, 0, "none"
    duration = max(0, int(duration_ms))
    if duration <= 0:
        return 0, 0, animation.preset
    in_ms = min(int(animation.in_ms), duration)
    out_ms = min(int(animation.out_ms), max(0, duration - in_ms))
    if in_ms + out_ms > duration and in_ms + out_ms > 0:
        ratio = duration / (in_ms + out_ms)
        in_ms = int(in_ms * ratio)
        out_ms = duration - in_ms
    return in_ms, out_ms, animation.preset


def _text_animation_progress_expr(
    animation: Any,
    *,
    duration_ms: int,
    item_start_rel_s: float,
) -> str:
    if animation is None or animation.preset == "none":
        return "1"
    in_ms, out_ms, _preset = _text_animation_params(animation, duration_ms)
    if in_ms <= 0 and out_ms <= 0:
        return "1"
    parts: list[str] = []
    if in_ms > 0:
        u_in = f"((t-{_c(item_start_rel_s)})*1000/{in_ms})"
        parts.append(_ease_expr(u_in, animation.easing))
    else:
        parts.append("1")
    if out_ms > 0:
        end_rel_s = item_start_rel_s + duration_ms / 1000.0
        u_out = f"(({_c(end_rel_s)}-t)*1000/{out_ms})"
        parts.append(_ease_expr(u_out, animation.easing))
    else:
        parts.append("1")
    if parts[0] == "1" and parts[1] == "1":
        return "1"
    return f"min({parts[0]},{parts[1]})"


def _text_offset_y_expr(
    animation: Any,
    *,
    duration_ms: int,
    item_start_rel_s: float,
) -> str | None:
    if animation is None or animation.preset not in {"slide_up", "slide_down"}:
        return None
    distance = float(animation.distance_px)
    if distance <= 0:
        return None
    progress = _text_animation_progress_expr(
        animation, duration_ms=duration_ms, item_start_rel_s=item_start_rel_s
    )
    sign = "" if animation.preset == "slide_up" else "-"
    return f"{sign}{_c(distance)}*(1-({progress}))"


def _text_animation_scale_expr(
    animation: Any,
    *,
    duration_ms: int,
    item_start_rel_s: float,
) -> str:
    if animation is None or animation.preset != "pop":
        return "1"
    progress = _text_animation_progress_expr(
        animation, duration_ms=duration_ms, item_start_rel_s=item_start_rel_s
    )
    return f"(0.85+0.15*({progress}))"


def _blend_mode_expr(mode: str, base: str, top: str) -> str:
    b = f"({base}/255)"
    t = f"({top}/255)"
    if mode == "multiply":
        return f"({b}*{t})"
    if mode == "screen":
        return f"({b}+{t}-{b}*{t})"
    if mode == "overlay":
        return (
            f"if(lte({b},0.5),2*{b}*{t},"
            f"1-2*(1-{b})*(1-{t}))"
        )
    if mode == "darken":
        return f"min({b},{t})"
    if mode == "lighten":
        return f"max({b},{t})"
    if mode == "color-dodge":
        dodge = f"min(1,{b}/max(1-{t},0.000001))"
        return f"if(lte({b},0),0,if(gte({t},1),1,{dodge}))"
    if mode == "color-burn":
        burn = f"(1-min(1,(1-{b})/max({t},0.000001)))"
        return f"if(gte({b},1),1,if(lte({t},0),0,{burn}))"
    if mode == "hard-light":
        return (
            f"if(lte({t},0.5),2*{b}*{t},"
            f"1-2*(1-{b})*(1-{t}))"
        )
    if mode == "soft-light":
        softened = (
            f"if(lte({b},0.25),((16*{b}-12)*{b}+4)*{b},"
            f"sqrt(max({b},0)))"
        )
        return (
            f"if(lte({t},0.5),{b}-(1-2*{t})*{b}*(1-{b}),"
            f"{b}+(2*{t}-1)*({softened}-{b}))"
        )
    if mode == "difference":
        return f"abs({b}-{t})"
    if mode == "exclusion":
        return f"({b}+{t}-2*{b}*{t})"
    return t


def _encoder_args(config: Any, bitrate_kbps: int | None, fps: int) -> list[str]:
    args: list[str] = ["-r", str(fps), "-c:v:0"]
    encoder = str(
        getattr(config, "render_video_encoder", "libx264") or "libx264"
    )
    preset = str(
        getattr(config, "render_video_preset", "veryfast") or "veryfast"
    )
    args.extend([encoder, "-pix_fmt:v:0", "yuv420p"])
    if encoder == "libx264":
        args.extend(["-preset:v:0", preset])
    if bitrate_kbps:
        target = max(100, int(bitrate_kbps))
        args.extend(
            [
                "-b:v:0",
                f"{target}k",
                "-maxrate:v:0",
                f"{int(target * 1.15)}k",
                "-bufsize:v:0",
                f"{int(target * 2)}k",
            ]
        )
    else:
        args.extend(["-crf:v:0", "18"])
    return args


class _GraphBuilder:
    def __init__(
        self,
        document: EditingDocument,
        *,
        project_id: str,
        storage: Any,
        config: Any,
        width: int,
        height: int,
        fps: int,
        start_ms: int,
        end_ms: int,
        stats: RenderStats | None = None,
        progress: ProgressCallback | None = None,
    ) -> None:
        self.document = document
        self.project_id = project_id
        self.storage = storage
        self.config = config
        self.sequence: EditingSequence = document.sequences[0]
        self.width = int(width)
        self.height = int(height)
        self.fps = max(1, int(fps))
        sequence = self.sequence
        timeline_duration = sequence_duration_ms(sequence)
        self.range_start = max(0, min(int(start_ms), timeline_duration))
        self.range_end = max(
            self.range_start, min(int(end_ms), timeline_duration)
        )
        self.duration_ms = self.range_end - self.range_start
        if self.duration_ms <= 0:
            raise RenderError("导出区间为空，无法导出")
        self.step_ms = 1000.0 / self.fps
        self.total_frames = max(
            1, int(math.ceil(self.duration_ms / 1000.0 * self.fps))
        )
        self.stats = stats
        self._progress: ProgressCallback = progress or (
            lambda _value, _message: None
        )
        self._workdir = tempfile.TemporaryDirectory(
            prefix="sf-render-", ignore_cleanup_errors=True
        )
        self.workdir = Path(self._workdir.name)
        self.layers = LayerBuilder(
            document,
            project_id=project_id,
            storage=storage,
            config=config,
            width=self.width,
            height=self.height,
            fps=self.fps,
        )
        self.scale_x = self.layers.scale_x
        self.scale_y = self.layers.scale_y
        self.inputs: list[tuple[str, ...]] = []
        self.filters: list[str] = []
        self._counter = 0
        self.layer_count = 0
        self.segment_count = 0
        self._mask_cache: dict[tuple, Path] = {}

    # --- Low level graph helpers ---------------------------------------

    def _emit_progress(self, value: float, message: str) -> None:
        self._progress(max(0.0, min(1.0, float(value))), message)

    def fresh(self, prefix: str) -> str:
        self._counter += 1
        return f"{prefix}{self._counter}"

    def add_input(self, *args: str) -> int:
        self.inputs.append(tuple(args))
        return len(self.inputs) - 1

    def frame_time_abs_ms(self, frame_index: int) -> float:
        return self.range_start + frame_index * self.step_ms

    def frame_ceil(self, rel_ms: float) -> int:
        if rel_ms <= 0:
            return 0
        value = math.ceil(rel_ms * self.fps / 1000.0 - 1e-9)
        return max(0, min(self.total_frames, int(value)))

    def _write_png(self, image: Image.Image, stem: str) -> Path:
        path = self.workdir / f"{stem}_{self.fresh('f')}.png"
        image.save(path, format="PNG", compress_level=1)
        return path

    def _write_cmd(self, lines: list[str]) -> str:
        name = f"cmd_{self.fresh('c')}.txt"
        body = ";\n".join(lines) + (";\n" if lines else "")
        (self.workdir / name).write_text(
            body,
            encoding="utf-8",
            newline="\n",
        )
        return name

    def transparent_source(self, frames: int, *, prefix: str = "trans") -> str:
        label = self.fresh(prefix)
        duration_s = frames / self.fps + 0.05
        self.filters.append(
            f"color=c=black@0.0:s={self.width}x{self.height}:r={self.fps}"
            f":d={duration_s:.6f},trim=end_frame={frames},"
            f"setpts=PTS-STARTPTS,format=rgba[{label}]"
        )
        return label

    def black_source(
        self, frames: int, *, prefix: str = "black", yuv: bool = False
    ) -> str:
        label = self.fresh(prefix)
        duration_s = frames / self.fps + 0.05
        fmt = "format=yuv420p" if yuv else "format=rgba"
        self.filters.append(
            f"color=c=black:s={self.width}x{self.height}:r={self.fps}"
            f":d={duration_s:.6f},trim=end_frame={frames},"
            f"setpts=PTS-STARTPTS,{fmt}[{label}]"
        )
        return label

    def _alpha_filters(self, values: list[float], prefix: str) -> list[str]:
        if not values:
            return []
        vals = [_clamp01(value) for value in values]
        if all(abs(value - 1.0) < 1e-4 for value in vals):
            return []
        if all(abs(value - vals[0]) < 1e-4 for value in vals):
            if abs(vals[0] - 1.0) <= 1e-4:
                return []
            return [f"colorchannelmixer=aa={_c(vals[0])}"]
        name = f"a{self.fresh('x')}"
        lines: list[str] = []
        for index in range(1, len(vals)):
            # sendcmd applies a command on the first frame strictly after its
            # timestamp; schedule at the previous frame's PTS so frame N gets
            # vals[N] without a one-frame lag or a duplicated first frame.
            instant = (index - 1) / self.fps
            lines.append(
                f"{instant:.6f} colorchannelmixer@{name} aa {_c(vals[index])}"
            )
        command = self._write_cmd(lines)
        return [
            f"colorchannelmixer@{name}=aa={_c(vals[0])}",
            f"sendcmd=f={command}",
        ]

    def _color_scale_filters(
        self, values: list[float], prefix: str
    ) -> list[str]:
        if not values:
            return []
        vals = [_clamp01(value) for value in values]
        if all(abs(value - 1.0) < 1e-4 for value in vals):
            return []
        options = ("rr", "gg", "bb", "aa")
        if all(abs(value - vals[0]) < 1e-4 for value in vals):
            value = _c(vals[0])
            body = ":".join(f"{option}={value}" for option in options)
            return [f"colorchannelmixer={body}"]
        name = f"s{self.fresh('x')}"
        lines: list[str] = []
        for index in range(1, len(vals)):
            instant = (index - 1) / self.fps
            for option in options:
                lines.append(
                    f"{instant:.6f} colorchannelmixer@{name} "
                    f"{option} {_c(vals[index])}"
                )
        command = self._write_cmd(lines)
        initial = ":".join(f"{option}={_c(vals[0])}" for option in options)
        return [
            f"colorchannelmixer@{name}={initial}",
            f"sendcmd=f={command}",
        ]

    def _geometry_filters(
        self,
        *,
        scale_expr: str,
        scale_values: list[float],
        scale_animated: bool,
        rotation_expr: str,
        rotation_values: list[float],
        rotation_animated: bool,
    ) -> list[str]:
        parts: list[str] = []
        width, height = self.width, self.height
        if not scale_animated:
            scale = scale_values[0] if scale_values else 1.0
            if abs(scale - 1.0) > 0.001:
                if scale > 1.0:
                    crop_w = max(1, int(round(width / scale)))
                    crop_h = max(1, int(round(height / scale)))
                    parts.append(
                        f"crop={crop_w}:{crop_h}:(iw-ow)/2:(ih-oh)/2"
                    )
                    parts.append(
                        f"scale={width}:{height}:flags=bicubic"
                    )
                else:
                    scaled_w = max(1, int(width * scale))
                    scaled_h = max(1, int(height * scale))
                    parts.append(
                        f"scale={scaled_w}:{scaled_h}:flags=bicubic"
                    )
                    parts.append(
                        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2"
                        ":color=0x00000000"
                    )
        else:
            max_scale = max(max(scale_values or [1.0]), 0.01)
            # Animate zoom on a supersampled canvas and downscale once per
            # frame; integer scale dimensions at 1x make slow zooms visibly
            # step every other frame (judder).
            supersample = 3 if width * height <= 2_500_000 else 1
            canvas_w = width * supersample
            canvas_h = height * supersample
            pad_w = max(canvas_w, int(math.ceil(canvas_w * max_scale)) + 2)
            pad_h = max(canvas_h, int(math.ceil(canvas_h * max_scale)) + 2)
            w_expr = f"max(2,round({canvas_w}*({scale_expr})))"
            h_expr = f"max(2,round({canvas_h}*({scale_expr})))"
            parts.append(
                f"scale=w={_q(w_expr)}:h={_q(h_expr)}"
                ":eval=frame:flags=bicubic"
            )
            parts.append(
                f"pad={pad_w}:{pad_h}:(ow-iw)/2:(oh-ih)/2"
                ":color=0x00000000:eval=frame"
            )
            parts.append(
                f"crop={canvas_w}:{canvas_h}:(iw-ow)/2:(ih-oh)/2"
            )
            if supersample != 1:
                parts.append(
                    f"scale={width}:{height}:flags=bicubic"
                )
        rotation = rotation_values[0] if rotation_values else 0.0
        if rotation_animated or abs(rotation) > 0.01:
            # FFmpeg's rotate filter is clockwise-positive, matching CSS.
            angle_expr = f"({rotation_expr})*PI/180"
            parts.append(
                f"rotate=angle={_q(angle_expr)}:ow=iw:oh=ih"
                ":c=none:bilinear=1"
            )
        return parts

    def _speed_mapping_expr(
        self,
        clip: ClipItem,
        src_start_ms: float,
        read_duration_s: float,
        time_at_t0_ms: float,
    ) -> str:
        span = max(0.001, read_duration_s)
        steps = 16 if read_duration_s <= 12 else 24
        xs: list[float] = []
        ys: list[float] = []
        for index in range(steps + 1):
            x = span * index / steps
            source_ms = src_start_ms + x * 1000.0
            local_ms = timeline_local_ms(clip, source_ms)
            rel_sec = (
                clip.timeline_start_ms + local_ms - time_at_t0_ms
            ) / 1000.0
            xs.append(x)
            ys.append(rel_sec)
        xvar = "(PTS*TB)"
        tail = _c(ys[-1])
        for index in range(steps - 1, -1, -1):
            x0, x1 = xs[index], xs[index + 1]
            y0, y1 = ys[index], ys[index + 1]
            if x1 - x0 <= 1e-12:
                segment = _c(y0)
            else:
                segment = (
                    f"({_c(y0)}+({_c(y1)}-{_c(y0)})"
                    f"*({xvar}-{_c(x0)})/{_c(x1 - x0)})"
                )
            tail = (
                f"if(lt({xvar},{_c(x0)}),{_c(y0)},"
                f"if(lt({xvar},{_c(x1)}),{segment},{tail}))"
            )
        return f"({tail})/TB"

    # --- Video clip streams --------------------------------------------

    def build_clip_stream(
        self,
        clip: ClipItem | None,
        k0: int,
        frames: int,
        *,
        allow_missing: bool = False,
    ) -> str | None:
        if clip is None:
            return self.transparent_source(frames, prefix="empty") if allow_missing else None
        asset = self.layers.assets.get(clip.source.asset_id)
        path = self.layers.asset_path(asset)
        if path is None:
            return self.transparent_source(frames, prefix="missing") if allow_missing else None
        asset_duration = asset_duration_ms(asset)
        t0_abs = self.frame_time_abs_ms(k0)
        step_ms = self.step_ms
        local0 = t0_abs - clip.timeline_start_ms
        local1 = local0 + frames * step_ms
        clip_duration = item_timeline_duration_ms(clip)

        def clamp_source(value: float) -> float:
            if value < 0:
                value = 0.0
            if asset_duration is not None:
                value = min(value, max(0.0, float(asset_duration) - 20.0))
            return value

        src0 = clamp_source(
            source_position_ms(clip, local0, clip_duration)
        )
        src1 = clamp_source(
            source_position_ms(clip, local1, clip_duration)
        )
        if asset_duration is not None:
            asset_fps = 30.0
            if asset is not None and asset.source.probe is not None:
                asset_fps = float(asset.source.probe.fps or 30.0)
            last_frame_ms = float(asset_duration) - 1000.0 / max(1.0, asset_fps)
            if src0 > last_frame_ms + 1.0:
                return self.transparent_source(frames, prefix="empty")
        if src1 <= src0:
            src1 = src0 + max(1.0, step_ms)
        source_duration_ms = max(1.0, src1 - src0)
        read_duration_s = max(0.05, source_duration_ms / 1000.0 + 0.15)
        speed = clip.speed if clip.speed > 0 else 1.0
        if asset is not None and asset.type == "image":
            # Still images decode as a single frame by default; loop them at
            # the project fps for the clip segment so trim/tpad can fill the
            # whole interval (including transition segments).
            idx = self.add_input(
                "-loop",
                "1",
                "-framerate",
                str(self.fps),
                "-t",
                f"{read_duration_s:.6f}",
                "-i",
                str(path.resolve()),
            )
        else:
            idx = self.add_input(
                "-ss",
                f"{src0 / 1000.0:.6f}",
                "-t",
                f"{read_duration_s:.6f}",
                "-i",
                str(path.resolve()),
            )
        parts: list[str] = ["setpts=PTS-STARTPTS"]
        if clip.speed_curve is not None:
            mapping = self._speed_mapping_expr(
                clip, src0, read_duration_s, t0_abs
            )
            parts.append(f"setpts={_q(mapping)}")
        elif abs(speed - 1.0) > 1e-9:
            parts.append(f"setpts=PTS/{_c(speed)}")
        parts.append(f"fps={self.fps}")
        parts.extend(
            [
                (
                    f"scale={self.width}:{self.height}:"
                    "force_original_aspect_ratio=decrease:flags=bicubic"
                ),
                (
                    f"pad={self.width}:{self.height}:"
                    "(ow-iw)/2:(oh-ih)/2:color=0x00000000"
                ),
                "setsar=1",
                "format=rgba",
            ]
        )
        chain = compile_filter_chain(
            clip,
            self.layers.filter_cache,
            specs=self.layers.effect_spec_map(),
        )
        if chain:
            plan = build_ffmpeg_filter_plan(
                chain,
                pixel_scale=self.scale_x,
                directory=self.workdir,
                stem=clip.id,
            )
            if plan.filters:
                parts.extend(plan.filters)
        parts.extend(
            [
                "tpad=stop_mode=clone:stop_duration=0.5",
                f"trim=end_frame={frames}",
                "setpts=PTS-STARTPTS",
            ]
        )
        local0 = t0_abs - clip.timeline_start_ms
        scale_frames = clip.transform.keyframes.get("scale") or []
        rotation_frames = clip.transform.keyframes.get("rotation") or []
        scale_values = _sample_property(
            clip.transform,
            "scale",
            time_at_t0_ms=local0,
            frames=frames,
            fps=self.fps,
        )
        scale_expr = _property_expr(
            clip.transform, "scale", time_at_t0_ms=local0
        )
        rotation_values = _sample_property(
            clip.transform,
            "rotation",
            time_at_t0_ms=local0,
            frames=frames,
            fps=self.fps,
        )
        rotation_expr = _property_expr(
            clip.transform, "rotation", time_at_t0_ms=local0
        )
        parts.extend(
            self._geometry_filters(
                scale_expr=scale_expr,
                scale_values=scale_values,
                scale_animated=bool(scale_frames),
                rotation_expr=rotation_expr,
                rotation_values=rotation_values,
                rotation_animated=bool(rotation_frames),
            )
        )
        effect_opacity = effect_number(clip, "opacity", "opacity", 1.0)
        opacity_values = [
            value * effect_opacity
            for value in _sample_property(
                clip.transform,
                "opacity",
                time_at_t0_ms=local0,
                frames=frames,
                fps=self.fps,
            )
        ]
        parts.extend(self._alpha_filters(opacity_values, "clip"))
        label = self.fresh("clip")
        self.filters.append(f"[{idx}:v]{','.join(parts)}[{label}]")
        self.segment_count += 1

        x_frames = clip.transform.keyframes.get("x") or []
        y_frames = clip.transform.keyframes.get("y") or []
        base_x = clip.transform.x * self.scale_x
        base_y = clip.transform.y * self.scale_y
        if (
            x_frames
            or y_frames
            or abs(base_x) > 0.001
            or abs(base_y) > 0.001
        ):
            background = self.transparent_source(frames, prefix="shift")
            if x_frames:
                x_arg = _q(
                    f"round({_property_expr(clip.transform, 'x', time_at_t0_ms=local0, factor=self.scale_x)})"
                )
            else:
                x_arg = str(int(round(base_x)))
            if y_frames:
                y_arg = _q(
                    f"round({_property_expr(clip.transform, 'y', time_at_t0_ms=local0, factor=self.scale_y)})"
                )
            else:
                y_arg = str(int(round(base_y)))
            shifted = self.fresh("shift")
            self.filters.append(
                f"[{background}][{label}]overlay=x={x_arg}:y={y_arg}"
                f":shortest=1:format=auto[{shifted}]"
            )
            label = shifted
        return label

    # --- Overlay and text layer streams ---------------------------------

    def _animated_props(self, transform: Any) -> set[str]:
        return {
            prop
            for prop, frames in (transform.keyframes or {}).items()
            if frames
        }

    def _layer_xy_arg(
        self,
        transform: Any,
        prop: str,
        *,
        time_at_t0_ms: float,
        factor: float,
        offset: int,
    ) -> str:
        frames = transform.keyframes.get(prop) or []
        if not frames:
            value = int(round(float(getattr(transform, prop)) * factor))
            return str(value + offset)
        expr = _property_expr(
            transform, prop, time_at_t0_ms=time_at_t0_ms, factor=factor
        )
        return _q(f"round({expr})+{offset}")

    def _build_overlay_layer(
        self, item: OverlayItem, k0: int, frames: int
    ) -> tuple[str, str, str, bool] | None:
        """Returns (label, x_arg, y_arg, full_canvas)."""
        base = self.layers.overlay_base_image(item)
        if base is None:
            return None
        if item.effects:
            base = self.layers.apply_overlay_filter_effects(
                item, base, self.workdir
            )
        transform = item.transform
        t0_abs = self.frame_time_abs_ms(k0)
        local0 = t0_abs - item.timeline_start_ms
        global0 = self.range_start - item.timeline_start_ms
        animated = self._animated_props(transform)
        dynamic_geo = bool(animated & {"scale", "rotation"})
        opacity_values = [
            _clamp01(
                evaluate_transform(
                    transform, local0 + index * self.step_ms
                )["opacity"]
            )
            for index in range(frames)
        ]
        if dynamic_geo:
            png = self._write_png(base, "ovdyn")
            idx = self.add_input(
                "-loop",
                "1",
                "-framerate",
                str(self.fps),
                "-t",
                f"{frames / self.fps + 0.1:.6f}",
                "-i",
                str(png.resolve()),
            )
            scale_frames = transform.keyframes.get("scale") or []
            rotation_frames = transform.keyframes.get("rotation") or []
            scale_values = _sample_property(
                transform,
                "scale",
                time_at_t0_ms=local0,
                frames=frames,
                fps=self.fps,
            )
            scale_expr = _property_expr(
                transform, "scale", time_at_t0_ms=local0
            )
            rotation_values = _sample_property(
                transform,
                "rotation",
                time_at_t0_ms=local0,
                frames=frames,
                fps=self.fps,
            )
            rotation_expr = _property_expr(
                transform, "rotation", time_at_t0_ms=local0
            )
            parts: list[str] = [
                f"trim=end_frame={frames}",
                "setpts=PTS-STARTPTS",
                "format=rgba",
            ]
            parts.extend(
                self._geometry_filters(
                    scale_expr=scale_expr,
                    scale_values=scale_values,
                    scale_animated=bool(scale_frames),
                    rotation_expr=rotation_expr,
                    rotation_values=rotation_values,
                    rotation_animated=bool(rotation_frames),
                )
            )
            parts.extend(self._alpha_filters(opacity_values, "ov"))
            label = self.fresh("ov")
            self.filters.append(f"[{idx}:v]{','.join(parts)}[{label}]")
            x_arg = self._layer_xy_arg(
                transform,
                "x",
                time_at_t0_ms=global0,
                factor=self.scale_x,
                offset=0,
            )
            y_arg = self._layer_xy_arg(
                transform,
                "y",
                time_at_t0_ms=global0,
                factor=self.scale_y,
                offset=0,
            )
            self.layer_count += 1
            return label, x_arg, y_arg, True

        geometry = transform.model_copy(deep=True)
        geometry.x = 0.0
        geometry.y = 0.0
        geometry.opacity = 1.0
        geometry.keyframes = {}
        layer_full = apply_static_transform(
            base,
            geometry,
            0.0,
            self.width,
            self.height,
            self.scale_x,
            self.scale_y,
            opacity_multiplier=1.0,
        )
        bbox = alpha_bbox(layer_full)
        if bbox is None:
            return None
        png = self._write_png(layer_full.crop(bbox), "ov")
        idx = self.add_input(
            "-loop",
            "1",
            "-framerate",
            str(self.fps),
            "-t",
            f"{frames / self.fps + 0.1:.6f}",
            "-i",
            str(png.resolve()),
        )
        parts = [
            f"trim=end_frame={frames}",
            "setpts=PTS-STARTPTS",
            "format=rgba",
            *self._alpha_filters(opacity_values, "ov"),
        ]
        label = self.fresh("ov")
        self.filters.append(f"[{idx}:v]{','.join(parts)}[{label}]")
        x_arg = self._layer_xy_arg(
            transform,
            "x",
            time_at_t0_ms=global0,
            factor=self.scale_x,
            offset=bbox[0],
        )
        y_arg = self._layer_xy_arg(
            transform,
            "y",
            time_at_t0_ms=global0,
            factor=self.scale_y,
            offset=bbox[1],
        )
        self.layer_count += 1
        return label, x_arg, y_arg, False

    def _build_overlay_top_stream(
        self, item: OverlayItem, k0: int, frames: int
    ) -> tuple[str, str] | None:
        """Build a full-canvas translated RGBA layer for non-normal blends."""
        transform = item.transform
        t0_abs = self.frame_time_abs_ms(k0)
        local0 = t0_abs - item.timeline_start_ms
        # Reuse the layer builder, but translate locally before returning.
        # Its global x/y args use export-relative time; for this n-frame
        # stream we need layer-local time.
        base = self.layers.overlay_base_image(item)
        if base is None:
            return None
        if item.effects:
            base = self.layers.apply_overlay_filter_effects(
                item, base, self.workdir
            )
        animated = self._animated_props(transform)
        dynamic_geo = bool(animated & {"scale", "rotation"})
        opacity_values = [
            _clamp01(
                evaluate_transform(
                    transform, local0 + index * self.step_ms
                )["opacity"]
            )
            for index in range(frames)
        ]
        if dynamic_geo:
            png = self._write_png(base, "ovdyn")
            idx = self.add_input(
                "-loop",
                "1",
                "-framerate",
                str(self.fps),
                "-t",
                f"{frames / self.fps + 0.1:.6f}",
                "-i",
                str(png.resolve()),
            )
            scale_frames = transform.keyframes.get("scale") or []
            rotation_frames = transform.keyframes.get("rotation") or []
            parts = [
                f"trim=end_frame={frames}",
                "setpts=PTS-STARTPTS",
                "format=rgba",
                *self._geometry_filters(
                    scale_expr=_property_expr(
                        transform, "scale", time_at_t0_ms=local0
                    ),
                    scale_values=_sample_property(
                        transform,
                        "scale",
                        time_at_t0_ms=local0,
                        frames=frames,
                        fps=self.fps,
                    ),
                    scale_animated=bool(scale_frames),
                    rotation_expr=_property_expr(
                        transform, "rotation", time_at_t0_ms=local0
                    ),
                    rotation_values=_sample_property(
                        transform,
                        "rotation",
                        time_at_t0_ms=local0,
                        frames=frames,
                        fps=self.fps,
                    ),
                    rotation_animated=bool(rotation_frames),
                ),
                *self._alpha_filters(opacity_values, "ovb"),
            ]
            raw = self.fresh("ovb")
            self.filters.append(f"[{idx}:v]{','.join(parts)}[{raw}]")
            x_local = int(round(transform.x * self.scale_x))
            y_local = int(round(transform.y * self.scale_y))
            x_arg = (
                _q(
                    f"round({_property_expr(transform, 'x', time_at_t0_ms=local0, factor=self.scale_x)})"
                )
                if (transform.keyframes.get("x") or [])
                else str(x_local)
            )
            y_arg = (
                _q(
                    f"round({_property_expr(transform, 'y', time_at_t0_ms=local0, factor=self.scale_y)})"
                )
                if (transform.keyframes.get("y") or [])
                else str(y_local)
            )
        else:
            geometry = transform.model_copy(deep=True)
            geometry.x = 0.0
            geometry.y = 0.0
            geometry.opacity = 1.0
            geometry.keyframes = {}
            layer_full = apply_static_transform(
                base,
                geometry,
                0.0,
                self.width,
                self.height,
                self.scale_x,
                self.scale_y,
                opacity_multiplier=1.0,
            )
            bbox = alpha_bbox(layer_full)
            if bbox is None:
                return None
            png = self._write_png(layer_full.crop(bbox), "ovb")
            idx = self.add_input(
                "-loop",
                "1",
                "-framerate",
                str(self.fps),
                "-t",
                f"{frames / self.fps + 0.1:.6f}",
                "-i",
                str(png.resolve()),
            )
            parts = [
                f"trim=end_frame={frames}",
                "setpts=PTS-STARTPTS",
                "format=rgba",
                *self._alpha_filters(opacity_values, "ovb"),
            ]
            raw = self.fresh("ovb")
            self.filters.append(f"[{idx}:v]{','.join(parts)}[{raw}]")
            x_local = int(round(transform.x * self.scale_x)) + bbox[0]
            y_local = int(round(transform.y * self.scale_y)) + bbox[1]
            x_arg = (
                _q(
                    f"round({_property_expr(transform, 'x', time_at_t0_ms=local0, factor=self.scale_x)})+{bbox[0]}"
                )
                if (transform.keyframes.get("x") or [])
                else str(x_local)
            )
            y_arg = (
                _q(
                    f"round({_property_expr(transform, 'y', time_at_t0_ms=local0, factor=self.scale_y)})+{bbox[1]}"
                )
                if (transform.keyframes.get("y") or [])
                else str(y_local)
            )
        background = self.transparent_source(frames, prefix="ovshift")
        top = self.fresh("ovtop")
        self.filters.append(
            f"[{background}][{raw}]overlay=x={x_arg}:y={y_arg}"
            f":shortest=1:format=auto[{top}]"
        )
        self.layer_count += 1
        return top, item.blend_mode

    def _build_text_layer(
        self, item: TextItem, k0: int, frames: int
    ) -> tuple[str, str, str] | None:
        data = self.layers.text_block(item)
        if data is None:
            return None
        block, scaled_item, scaled_style, _font_path = data
        animation = scaled_style.animation
        transform = scaled_item.transform
        t0_abs = self.frame_time_abs_ms(k0)
        local0 = t0_abs - item.timeline_start_ms
        global0 = self.range_start - item.timeline_start_ms
        animated = self._animated_props(transform)
        pop_animated = (
            animation is not None
            and animation.preset == "pop"
            and any(
                abs(
                    evaluate_text_animation(
                        animation, local0 + index * self.step_ms, item.duration_ms
                    )["scale"]
                    - 1.0
                )
                > 1e-4
                for index in range(frames)
            )
        )
        dynamic_geo = bool(animated & {"scale", "rotation"}) or pop_animated
        opacity_values = [
            _clamp01(
                evaluate_transform(transform, local0 + index * self.step_ms)[
                    "opacity"
                ]
                * evaluate_text_animation(
                    animation, local0 + index * self.step_ms, item.duration_ms
                )["opacity"]
            )
            for index in range(frames)
        ]
        anchor = scaled_style.position.anchor
        if dynamic_geo:
            full = self.layers.centered_full_canvas(
                block.image, self.width, self.height
            )
            png = self._write_png(full, "textdyn")
            idx = self.add_input(
                "-loop",
                "1",
                "-framerate",
                str(self.fps),
                "-t",
                f"{frames / self.fps + 0.1:.6f}",
                "-i",
                str(png.resolve()),
            )
            scale_frames = transform.keyframes.get("scale") or []
            rotation_frames = transform.keyframes.get("rotation") or []
            scale_samples = _sample_property(
                transform,
                "scale",
                time_at_t0_ms=local0,
                frames=frames,
                fps=self.fps,
            )
            animation_samples = [
                evaluate_text_animation(
                    animation, local0 + index * self.step_ms, item.duration_ms
                )["scale"]
                for index in range(frames)
            ]
            total_scale_values = [
                scale_samples[index] * animation_samples[index]
                for index in range(frames)
            ]
            scale_expr_local = _property_expr(
                transform, "scale", time_at_t0_ms=local0
            )
            anim_scale_local = _text_animation_scale_expr(
                animation,
                duration_ms=item.duration_ms,
                item_start_rel_s=-local0 / 1000.0,
            )
            total_scale_expr_local = (
                f"({scale_expr_local})*({anim_scale_local})"
            )
            rotation_values = _sample_property(
                transform,
                "rotation",
                time_at_t0_ms=local0,
                frames=frames,
                fps=self.fps,
            )
            rotation_expr_local = _property_expr(
                transform, "rotation", time_at_t0_ms=local0
            )
            parts: list[str] = [
                f"trim=end_frame={frames}",
                "setpts=PTS-STARTPTS",
                "format=rgba",
                *self._geometry_filters(
                    scale_expr=total_scale_expr_local,
                    scale_values=total_scale_values,
                    scale_animated=bool(scale_frames) or pop_animated,
                    rotation_expr=rotation_expr_local,
                    rotation_values=rotation_values,
                    rotation_animated=bool(rotation_frames),
                ),
                *self._alpha_filters(opacity_values, "txt"),
            ]
            label = self.fresh("txt")
            self.filters.append(f"[{idx}:v]{','.join(parts)}[{label}]")

            # Position the block centre on the anchor point. In the
            # legacy renderer: centre_x = W/2 + x + (0.5-anchor)*width_r.
            anchor_factor = (
                0.0 if anchor == "left" else 1.0 if anchor == "right" else 0.5
            )
            scale_expr_global = _property_expr(
                transform, "scale", time_at_t0_ms=global0
            )
            anim_scale_global = _text_animation_scale_expr(
                animation,
                duration_ms=item.duration_ms,
                item_start_rel_s=(item.timeline_start_ms - self.range_start)
                / 1000.0,
            )
            rotation_expr_global = _property_expr(
                transform, "rotation", time_at_t0_ms=global0
            )
            total_scale_global = (
                f"({scale_expr_global})*({anim_scale_global})"
            )
            angle = f"(({rotation_expr_global})*PI/180)"
            width_rot = (
                f"({block.image.width}*({total_scale_global})"
                f"*abs(cos({angle}))+{block.image.height}"
                f"*({total_scale_global})*abs(sin({angle})))"
            )
            x_frames = transform.keyframes.get("x") or []
            x_expr = (
                _property_expr(transform, "x", time_at_t0_ms=global0)
                if x_frames
                else _c(transform.x)
            )
            dx_expr = (
                f"({x_expr})+{_c(0.5 - anchor_factor)}*({width_rot})"
            )
            x_arg = _q(f"round({dx_expr})")
            y_frames = transform.keyframes.get("y") or []
            y_expr = (
                _property_expr(transform, "y", time_at_t0_ms=global0)
                if y_frames
                else _c(transform.y)
            )
            offset_y = _text_offset_y_expr(
                animation,
                duration_ms=item.duration_ms,
                item_start_rel_s=(item.timeline_start_ms - self.range_start)
                / 1000.0,
            )
            y_expr_full = f"({y_expr})"
            if offset_y:
                y_expr_full = f"({y_expr_full}+({offset_y}))"
            y_arg = _q(f"round({y_expr_full})")
            self.layer_count += 1
            return label, x_arg, y_arg

        # Static geometry: bake scale/rotation/anchor with Pillow once.
        total_scale = transform.scale
        image = block.image
        if abs(total_scale - 1.0) > 1e-9:
            image = image.resize(
                (
                    max(1, int(image.width * total_scale)),
                    max(1, int(image.height * total_scale)),
                ),
                Image.Resampling.LANCZOS,
            )
        rotation = transform.rotation
        if abs(rotation) > 0.01:
            image = image.rotate(
                -rotation, resample=Image.Resampling.BICUBIC, expand=True
            )
        anchor_x = self.width / 2
        anchor_y = self.height / 2
        if anchor == "left":
            base_left = anchor_x
        elif anchor == "right":
            base_left = anchor_x - image.width
        else:
            base_left = anchor_x - image.width / 2
        base_top = anchor_y - image.height / 2
        layer_full = Image.new(
            "RGBA", (self.width, self.height), (0, 0, 0, 0)
        )
        layer_full.alpha_composite(
            image,
            (int(round(base_left)), int(round(base_top))),
        )
        bbox = alpha_bbox(layer_full)
        if bbox is None:
            return None
        delta_x = bbox[0] - int(round(base_left))
        delta_y = bbox[1] - int(round(base_top))
        png = self._write_png(layer_full.crop(bbox), "txt")
        idx = self.add_input(
            "-loop",
            "1",
            "-framerate",
            str(self.fps),
            "-t",
            f"{frames / self.fps + 0.1:.6f}",
            "-i",
            str(png.resolve()),
        )
        parts = [
            f"trim=end_frame={frames}",
            "setpts=PTS-STARTPTS",
            "format=rgba",
            *self._alpha_filters(opacity_values, "txt"),
        ]
        label = self.fresh("txt")
        self.filters.append(f"[{idx}:v]{','.join(parts)}[{label}]")
        x_frames = transform.keyframes.get("x") or []
        x_expr = (
            _property_expr(transform, "x", time_at_t0_ms=global0)
            if x_frames
            else _c(transform.x)
        )
        x_arg = _q(f"round({_c(base_left)}+({x_expr}))+{delta_x}")
        y_frames = transform.keyframes.get("y") or []
        y_expr = (
            _property_expr(transform, "y", time_at_t0_ms=global0)
            if y_frames
            else _c(transform.y)
        )
        offset_y = _text_offset_y_expr(
            animation,
            duration_ms=item.duration_ms,
            item_start_rel_s=(item.timeline_start_ms - self.range_start)
            / 1000.0,
        )
        y_total = f"{_c(base_top)}+({y_expr})"
        if offset_y:
            y_total = f"{y_total}+({offset_y})"
        y_arg = _q(f"round({y_total})+{delta_y}")
        self.layer_count += 1
        return label, x_arg, y_arg

    # --- Transitions ----------------------------------------------------

    def _gradient_mask_path(
        self, direction: str, softness: float
    ) -> Path:
        key = (
            direction,
            round(softness, 3),
            self.width,
            self.height,
        )
        cached = self._mask_cache.get(key)
        if cached is not None:
            return cached
        soft = max(1.0, float(softness))
        if direction == "left":
            width = self.width + int(math.ceil(soft)) + 1
            row = [
                int(round(_clamp01((self.width - i) / soft) * 255))
                for i in range(width)
            ]
            data = bytes(row) * self.height
            mask = Image.frombytes("L", (width, self.height), data)
        elif direction == "up":
            height = self.height + int(math.ceil(soft)) + 1
            column = [
                int(round(_clamp01((self.height - j) / soft) * 255))
                for j in range(height)
            ]
            data = bytes(v for v in column for _ in range(self.width))
            mask = Image.frombytes("L", (self.width, height), data)
        elif direction == "down":
            height = self.height + int(math.ceil(soft)) + 1
            column = [
                int(round(_clamp01((j - self.height) / soft) * 255))
                for j in range(height)
            ]
            data = bytes(v for v in column for _ in range(self.width))
            mask = Image.frombytes("L", (self.width, height), data)
        else:  # right
            width = self.width + int(math.ceil(soft)) + 1
            row = [
                int(round(_clamp01((i - self.width) / soft) * 255))
                for i in range(width)
            ]
            data = bytes(row) * self.height
            mask = Image.frombytes("L", (width, self.height), data)
        rgba = Image.merge(
            "RGBA",
            (mask, mask, mask, Image.new("L", mask.size, 255)),
        )
        path = self._write_png(rgba, f"mask_{direction}")
        self._mask_cache[key] = path
        return path

    def _transition_progress_frames(
        self,
        transition: Any,
        to_item: ClipItem,
        k0: int,
        frames: int,
    ) -> tuple[list[float], float, float]:
        win_start, win_end = transition_window(
            transition, to_item.timeline_start_ms
        )
        win_duration = max(1, win_end - win_start)
        t0_abs = self.frame_time_abs_ms(k0)
        values: list[float] = []
        for index in range(frames):
            abs_ms = t0_abs + index * self.step_ms
            raw = _clamp01((abs_ms - win_start) / win_duration)
            values.append(raw)
        # Window coordinates relative to export start, used by expressions.
        return values, win_start - self.range_start, win_end - self.range_start

    def _transition_progress_expr(
        self,
        k0: int,
        window_start_rel_ms: float,
        window_end_rel_ms: float,
    ) -> str:
        start_offset = k0 * self.step_ms - window_start_rel_ms
        duration = max(1.0, window_end_rel_ms - window_start_rel_ms)
        return (
            f"clip(({_c(start_offset)}+t*1000)/{_c(duration)},0,1)"
        )

    def build_transition_stream(
        self,
        transition: Any,
        from_item: ClipItem,
        to_item: ClipItem,
        k0: int,
        frames: int,
    ) -> tuple[str, str]:
        out_label = self.build_clip_stream(
            from_item, k0, frames, allow_missing=True
        )
        in_label = self.build_clip_stream(
            to_item, k0, frames, allow_missing=True
        )
        assert out_label is not None and in_label is not None
        kind = renderer_kind(transition.type) or transition.type
        params = transition.params or {}
        raw_progress, window_start_rel, window_end_rel = (
            self._transition_progress_frames(transition, to_item, k0, frames)
        )

        if kind == "dissolve":
            curve = str(params.get("curve", "linear"))
            progress = [
                _clamp01(
                    (
                        value * value * (3 - 2 * value)
                        if curve == "ease_in_out"
                        else value
                    )
                )
                for value in raw_progress
            ]
            return (
                self._dissolve_stream(
                    out_label, in_label, progress, k0, window_start_rel, window_end_rel
                ),
                to_item.blend_mode,
            )
        if kind == "slide":
            direction = str(params.get("direction", "left"))
            fade = bool(params.get("fade", False))
            return (
                self._slide_stream(
                    out_label,
                    in_label,
                    raw_progress,
                    direction=direction,
                    fade=fade,
                    k0=k0,
                    window_start_rel=window_start_rel,
                    window_end_rel=window_end_rel,
                    frames=frames,
                ),
                to_item.blend_mode,
            )
        if kind == "wipe":
            direction = str(params.get("direction", "right"))
            softness = max(
                1.0, float(params.get("softness_px", 16)) * self.scale_x
            )
            return (
                self._wipe_stream(
                    out_label,
                    in_label,
                    direction=direction,
                    softness=softness,
                    k0=k0,
                    window_start_rel=window_start_rel,
                    window_end_rel=window_end_rel,
                    frames=frames,
                ),
                to_item.blend_mode,
            )
        if kind == "zoom_dissolve":
            curve = str(params.get("curve", "ease_in_out"))
            zoom_from = float(params.get("zoom_from", 1.15))
            progress = [
                _clamp01(
                    (
                        value * value * (3 - 2 * value)
                        if curve == "ease_in_out"
                        else value
                    )
                )
                for value in raw_progress
            ]
            return (
                self._zoom_dissolve_stream(
                    out_label,
                    in_label,
                    progress,
                    zoom_from=zoom_from,
                    k0=k0,
                    window_start_rel=window_start_rel,
                    window_end_rel=window_end_rel,
                ),
                to_item.blend_mode,
            )
        # Unknown transition kinds fell back to a plain image blend in the
        # preview/compositor contract; do the same with linear progress.
        return (
            self._dissolve_stream(
                out_label,
                in_label,
                raw_progress,
                k0,
                window_start_rel,
                window_end_rel,
            ),
            to_item.blend_mode,
        )

    def _dissolve_stream(
        self,
        out_label: str,
        in_label: str,
        progress: list[float],
        k0: int,
        window_start_rel: float,
        window_end_rel: float,
    ) -> str:
        out_parts = self._color_scale_filters(
            [1.0 - value for value in progress], "dout"
        ) + ["format=rgba"]
        in_parts = self._color_scale_filters(progress, "din") + [
            "format=rgba"
        ]
        scaled_out = self.fresh("dout")
        self.filters.append(
            f"[{out_label}]{','.join(out_parts)}[{scaled_out}]"
        )
        scaled_in = self.fresh("din")
        self.filters.append(
            f"[{in_label}]{','.join(in_parts)}[{scaled_in}]"
        )
        out_label = scaled_out
        in_label = scaled_in
        result = self.fresh("diss")
        self.filters.append(
            f"[{out_label}][{in_label}]blend=all_mode=addition"
            f":shortest=1,format=rgba[{result}]"
        )
        return result

    def _slide_stream(
        self,
        out_label: str,
        in_label: str,
        progress: list[float],
        *,
        direction: str,
        fade: bool,
        k0: int,
        window_start_rel: float,
        window_end_rel: float,
        frames: int,
    ) -> str:
        if fade:
            out_parts = self._alpha_filters(
                [1.0 - value for value in progress], "slout"
            )
            in_parts = self._alpha_filters(progress, "slin")
            if out_parts:
                scaled = self.fresh("slout")
                self.filters.append(
                    f"[{out_label}]{','.join(out_parts)}[{scaled}]"
                )
                out_label = scaled
            if in_parts:
                scaled = self.fresh("slin")
                self.filters.append(
                    f"[{in_label}]{','.join(in_parts)}[{scaled}]"
                )
                in_label = scaled
        p_expr = self._transition_progress_expr(
            k0, window_start_rel, window_end_rel
        )
        w = self.width
        h = self.height
        if direction == "right":
            out_x, out_y = f"trunc(({p_expr})*{w})", "0"
            in_x, in_y = f"trunc((1-({p_expr}))*{-w})", "0"
        elif direction == "up":
            out_x, out_y = "0", f"trunc(({p_expr})*{-h})"
            in_x, in_y = "0", f"trunc((1-({p_expr}))*{h})"
        elif direction == "down":
            out_x, out_y = "0", f"trunc(({p_expr})*{h})"
            in_x, in_y = "0", f"trunc((1-({p_expr}))*{-h})"
        else:  # left
            out_x, out_y = f"trunc(({p_expr})*{-w})", "0"
            in_x, in_y = f"trunc((1-({p_expr}))*{w})", "0"
        background = self.transparent_source(frames, prefix="slide")
        first = self.fresh("slide")
        self.filters.append(
            f"[{background}][{out_label}]overlay=x={_q(out_x)}"
            f":y={_q(out_y)}:shortest=1:format=auto[{first}]"
        )
        result = self.fresh("slide")
        self.filters.append(
            f"[{first}][{in_label}]overlay=x={_q(in_x)}"
            f":y={_q(in_y)}:shortest=1:format=auto[{result}]"
        )
        return result

    def _wipe_stream(
        self,
        out_label: str,
        in_label: str,
        *,
        direction: str,
        softness: float,
        k0: int,
        window_start_rel: float,
        window_end_rel: float,
        frames: int,
    ) -> str:
        sprite = self._gradient_mask_path(direction, softness)
        idx = self.add_input(
            "-loop",
            "1",
            "-framerate",
            str(self.fps),
            "-t",
            f"{frames / self.fps + 0.1:.6f}",
            "-i",
            str(sprite.resolve()),
        )
        p_expr = self._transition_progress_expr(
            k0, window_start_rel, window_end_rel
        )
        if direction == "left":
            x_arg = f"({p_expr})*{self.width}-{self.width}"
            y_arg = "0"
        elif direction == "up":
            x_arg = "0"
            y_arg = f"({p_expr})*{self.height}-{self.height}"
        elif direction == "down":
            x_arg = "0"
            y_arg = f"-({p_expr})*{self.height}"
        else:  # right
            x_arg = f"-({p_expr})*{self.width}"
            y_arg = "0"
        background = self.black_source(frames, prefix="maskbg")
        mask = self.fresh("mask")
        mask_src = self.fresh("masksrc")
        self.filters.append(
            f"[{idx}:v]trim=end_frame={frames},setpts=PTS-STARTPTS,"
            f"format=rgba[{mask_src}]"
        )
        self.filters.append(
            f"[{background}][{mask_src}]overlay=x={_q(x_arg)}"
            f":y={_q(y_arg)}:shortest=1:format=auto[{mask}]"
        )
        result = self.fresh("wipe")
        self.filters.append(
            f"[{out_label}][{in_label}][{mask}]maskedmerge=planes=15,"
            f"format=rgba[{result}]"
        )
        return result

    def _zoom_dissolve_stream(
        self,
        out_label: str,
        in_label: str,
        progress: list[float],
        *,
        zoom_from: float,
        k0: int,
        window_start_rel: float,
        window_end_rel: float,
    ) -> str:
        def scale_chain(label: str, scale_expr: str, scale_values: list[float]) -> str:
            parts: list[str] = []
            max_scale = max(max(scale_values or [1.0]), 0.01)
            if max(abs(value - 1.0) for value in scale_values) > 1e-4:
                pad_w = max(
                    self.width,
                    int(math.ceil(self.width * max_scale)) + 2,
                )
                pad_h = max(
                    self.height,
                    int(math.ceil(self.height * max_scale)) + 2,
                )
                w_expr = f"max(2,round({self.width}*({scale_expr})))"
                h_expr = f"max(2,round({self.height}*({scale_expr})))"
                parts.extend(
                    [
                        f"scale=w={_q(w_expr)}:h={_q(h_expr)}"
                        ":eval=frame:flags=bicubic",
                        f"pad={pad_w}:{pad_h}:(ow-iw)/2:(oh-ih)/2"
                        ":color=0x00000000:eval=frame",
                        f"crop={self.width}:{self.height}:(iw-ow)/2:(ih-oh)/2",
                    ]
                )
            if not parts:
                return label
            result = self.fresh("zoom")
            self.filters.append(f"[{label}]{','.join(parts)}[{result}]")
            return result

        # Caller passes the per-frame progress already shaped by the
        # transition curve (linear or ease_in_out).
        out_scale_values = [1.0 + value * 0.04 for value in progress]
        in_scale_values = [
            zoom_from + (1.0 - zoom_from) * value for value in progress
        ]
        # Build scale expressions using local t via smoothstep; for linear
        # curve a caller-side approximation is handled by sampling below.
        # Determine eased vs linear by comparing to raw progress is not
        # possible here; callers pass eased values for ease_in_out and raw
        # for linear. We pass the same progress into an expression by using
        # a piecewise-linear time interpolation of the sampled curve.
        def sampled_scale_expr(values: list[float]) -> str:
            if len(values) == 1:
                return _c(values[0])
            duration_s = max(1e-6, (len(values)) / self.fps)
            tail = _c(values[-1])
            for index in range(len(values) - 2, -1, -1):
                t0 = index / self.fps
                t1 = (index + 1) / self.fps
                v0, v1 = values[index], values[index + 1]
                segment = (
                    f"({_c(v0)}+({_c(v1)}-{_c(v0)})"
                    f"*(t-{_c(t0)})/{_c(t1 - t0)})"
                )
                tail = (
                    f"if(lt(t,{_c(t0)}),{_c(v0)},"
                    f"if(lt(t,{_c(t1)}),{segment},{tail}))"
                )
            return tail

        out_scaled = scale_chain(
            out_label,
            sampled_scale_expr(out_scale_values),
            out_scale_values,
        )
        in_scaled = scale_chain(
            in_label,
            sampled_scale_expr(in_scale_values),
            in_scale_values,
        )
        out_alpha = self._alpha_filters(
            [1.0 - value for value in progress], "zout"
        )
        in_alpha = self._alpha_filters(progress, "zin")
        if out_alpha:
            scaled = self.fresh("zout")
            self.filters.append(
                f"[{out_scaled}]{','.join(out_alpha)}[{scaled}]"
            )
            out_scaled = scaled
        if in_alpha:
            scaled = self.fresh("zin")
            self.filters.append(f"[{in_scaled}]{','.join(in_alpha)}[{scaled}]")
            in_scaled = scaled
        result = self.fresh("zoom")
        self.filters.append(
            f"[{out_scaled}][{in_scaled}]overlay=x=0:y=0"
            f":shortest=1:format=auto[{result}]"
        )
        return result

    # --- Timeline lookup and compositing --------------------------------

    @staticmethod
    def _item_at(track: EditingTrack, time_ms: float):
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
            end_ms = item.timeline_start_ms + item_timeline_duration_ms(item)
        else:
            end_ms = item.timeline_start_ms + int(item.duration_ms)
        return item if time_ms < end_ms else None

    def _active_transition(self, track: EditingTrack, time_ms: float):
        track_ids = {item.id for item in track.items}
        for transition in self.sequence.transitions:
            if transition.track_id != track.id:
                continue
            if (
                transition.from_item_id not in track_ids
                or transition.to_item_id not in track_ids
            ):
                continue
            from_item = self._items_by_id.get(transition.from_item_id)
            to_item = self._items_by_id.get(transition.to_item_id)
            if not isinstance(from_item, ClipItem) or not isinstance(
                to_item, ClipItem
            ):
                continue
            start, end = transition_window(
                transition, to_item.timeline_start_ms
            )
            if start <= time_ms < end:
                return transition, from_item, to_item
        return None

    def _visible_tracks(self, track_type: str) -> list[EditingTrack]:
        return sorted(
            (
                track
                for track in self.sequence.tracks
                if track.type == track_type and not track.state.hidden
            ),
            key=lambda track: track.index,
        )

    def _item_in_range(self, item: Any) -> bool:
        if not getattr(item, "enabled", False):
            return False
        start = item.timeline_start_ms
        if isinstance(item, ClipItem):
            end = start + item_timeline_duration_ms(item)
        else:
            end = start + int(item.duration_ms)
        return end > self.range_start and start < self.range_end

    def _needs_rgba_canvas(self, video_tracks: list[EditingTrack]) -> bool:
        for track in video_tracks:
            for item in track.items:
                if (
                    isinstance(item, ClipItem)
                    and self._item_in_range(item)
                    and item.blend_mode != "normal"
                ):
                    return True
        for track in self._visible_tracks("overlay"):
            for item in track.items:
                if (
                    isinstance(item, OverlayItem)
                    and self._item_in_range(item)
                    and item.blend_mode != "normal"
                ):
                    return True
        return False

    def _blend_geq_stream(
        self, base_label: str, top_label: str, mode: str
    ) -> str:
        hs = self.fresh("hs")
        self.filters.append(
            f"[{base_label}][{top_label}]hstack=inputs=2,"
            f"format=rgba[{hs}]"
        )
        width = self.width
        base = {
            "r": "r(X,Y)",
            "g": "g(X,Y)",
            "b": "b(X,Y)",
            "a": "alpha(X,Y)",
        }
        top = {
            "r": f"r(X+{width},Y)",
            "g": f"g(X+{width},Y)",
            "b": f"b(X+{width},Y)",
            "a": f"alpha(X+{width},Y)",
        }
        ba = f"({base['a']}/255)"
        ta = f"({top['a']}/255)"
        out_a = f"({ta}+{ba}*(1-{ta}))"
        expressions: dict[str, str] = {}
        for channel in ("r", "g", "b"):
            blend = _blend_mode_expr(mode, base[channel], top[channel])
            numerator = (
                f"({ta}*(1-{ba})*{top[channel]}"
                f"+{ta}*{ba}*({blend})*255"
                f"+(1-{ta})*{ba}*{base[channel]})"
            )
            expressions[channel] = (
                f"clip(({numerator})/max({out_a},0.000001),0,255)"
            )
        expressions["a"] = f"clip(255*({out_a}),0,255)"
        result = self.fresh("blend")
        geq = (
            f"geq=r={_q(expressions['r'])}:g={_q(expressions['g'])}"
            f":b={_q(expressions['b'])}:a={_q(expressions['a'])}"
        )
        self.filters.append(
            f"[{hs}]{geq},crop={self.width}:{self.height}:0:0,"
            f"format=rgba[{result}]"
        )
        return result

    def _overlay_rgba_stream(
        self, base_label: str, layer_label: str
    ) -> str:
        result = self.fresh("comp")
        self.filters.append(
            f"[{base_label}][{layer_label}]overlay=x=0:y=0"
            f":shortest=1:format=auto[{result}]"
        )
        return result

    def _overlay_layer_on_canvas(
        self,
        canvas_label: str,
        layer_label: str,
        k0: int,
        frames: int,
        x_arg: str,
        y_arg: str,
        *,
        rgba_canvas: bool,
    ) -> str:
        start_s = k0 / self.fps
        end_s = (k0 + frames) / self.fps
        # Shift by an exact rounded tick count (fractional PTS shifts truncate
        # down by one frame and skip frame 0), while padding the enable window
        # by a quarter frame so formatted seconds never miss a boundary frame.
        pad = 0.25 / self.fps
        window_start = start_s - pad
        window_end = end_s - pad
        shifted = self.fresh("shift")
        self.filters.append(
            f"[{layer_label}]setpts=PTS+round({start_s:.9f}/TB)[{shifted}]"
        )
        result = self.fresh("ov")
        fmt = ":format=auto" if rgba_canvas else ""
        enable = f"gte(t,{window_start:.9f})*lt(t,{window_end:.9f})"
        self.filters.append(
            f"[{canvas_label}][{shifted}]overlay=x={x_arg}:y={y_arg}"
            f":enable={_q(enable)}:eof_action=repeat:repeatlast=1"
            f"{fmt}[{result}]"
        )
        return result

    def _blend_layer_onto_canvas(
        self,
        canvas_label: str,
        layer_label: str,
        k0: int,
        frames: int,
        mode: str,
    ) -> str:
        start_s = k0 / self.fps
        end_s = (k0 + frames) / self.fps
        pad = 0.25 / self.fps
        window_start = start_s - pad
        window_end = end_s - pad
        shifted = self.fresh("shift")
        self.filters.append(
            f"[{layer_label}]setpts=PTS+round({start_s:.9f}/TB)[{shifted}]"
        )
        top_base = self.transparent_source(
            self.total_frames, prefix="blendtop"
        )
        top = self.fresh("blendtop")
        enable = f"gte(t,{window_start:.9f})*lt(t,{window_end:.9f})"
        self.filters.append(
            f"[{top_base}][{shifted}]overlay=x=0:y=0"
            f":enable={_q(enable)}:eof_action=repeat:repeatlast=1"
            f":format=auto[{top}]"
        )
        return self._blend_geq_stream(canvas_label, top, mode)

    # --- Graph planning -------------------------------------------------

    def _video_boundaries(
        self, video_tracks: list[EditingTrack]
    ) -> list[int]:
        boundaries = {0, self.total_frames}
        items_by_id = self._items_by_id
        for track in video_tracks:
            track_ids = {item.id for item in track.items}
            for item in track.items:
                if isinstance(item, ClipItem) and item.enabled:
                    start_rel = item.timeline_start_ms - self.range_start
                    end_rel = (
                        item.timeline_start_ms
                        + item_timeline_duration_ms(item)
                        - self.range_start
                    )
                    boundaries.add(self.frame_ceil(start_rel))
                    boundaries.add(self.frame_ceil(end_rel))
            for transition in self.sequence.transitions:
                if transition.track_id != track.id:
                    continue
                if (
                    transition.from_item_id not in track_ids
                    or transition.to_item_id not in track_ids
                ):
                    continue
                from_item = items_by_id.get(transition.from_item_id)
                to_item = items_by_id.get(transition.to_item_id)
                if not isinstance(from_item, ClipItem) or not isinstance(
                    to_item, ClipItem
                ):
                    continue
                start, end = transition_window(
                    transition, to_item.timeline_start_ms
                )
                if end <= self.range_start or start >= self.range_end:
                    continue
                boundaries.add(self.frame_ceil(start - self.range_start))
                boundaries.add(self.frame_ceil(end - self.range_start))
        return sorted(
            value
            for value in boundaries
            if 0 <= value <= self.total_frames
        )

    def _build_video_canvas(
        self,
        video_tracks: list[EditingTrack],
        rgba_canvas: bool,
        *,
        progress_base: float = 0.0,
        progress_span: float = 1.0,
    ) -> str:
        canvas = (
            self.transparent_source(self.total_frames, prefix="canvas")
            if rgba_canvas
            else self.black_source(
                self.total_frames, prefix="canvas", yuv=True
            )
        )
        boundaries = self._video_boundaries(video_tracks)
        intervals = [
            (first, last)
            for first, last in zip(boundaries, boundaries[1:])
            if last > first
        ]
        total = max(1, len(intervals))
        for index, (first, last) in enumerate(intervals):
            self._emit_progress(
                progress_base + progress_span * index / total,
                "构建视频与转场",
            )
            frames = last - first
            t_abs = self.frame_time_abs_ms(first)
            interval_layers: list[tuple[str, str]] = []
            for track in video_tracks:
                transition_hit = self._active_transition(track, t_abs)
                if transition_hit is not None:
                    transition, from_item, to_item = transition_hit
                    layer, blend_mode = self.build_transition_stream(
                        transition, from_item, to_item, first, frames
                    )
                    interval_layers.append((layer, blend_mode))
                    continue
                active = self._item_at(track, t_abs)
                if not isinstance(active, ClipItem):
                    continue
                layer = self.build_clip_stream(
                    active, first, frames, allow_missing=False
                )
                if layer is None:
                    continue
                interval_layers.append((layer, active.blend_mode))
            if not interval_layers:
                continue
            interval_canvas = interval_layers[0][0]
            for layer, blend_mode in interval_layers[1:]:
                if blend_mode == "normal":
                    interval_canvas = self._overlay_rgba_stream(
                        interval_canvas, layer
                    )
                else:
                    interval_canvas = self._blend_geq_stream(
                        interval_canvas, layer, blend_mode
                    )
            canvas = self._overlay_layer_on_canvas(
                canvas,
                interval_canvas,
                first,
                frames,
                "0",
                "0",
                rgba_canvas=rgba_canvas,
            )
        self._emit_progress(progress_base + progress_span, "视频与转场就绪")
        return canvas

    def _item_window(self, start_ms: int, end_ms: int) -> tuple[int, int]:
        k0 = self.frame_ceil(start_ms - self.range_start)
        k1 = self.frame_ceil(end_ms - self.range_start)
        return max(0, k0), min(self.total_frames, k1)

    def _add_overlay_tracks(
        self,
        canvas: str,
        rgba_canvas: bool,
        *,
        progress_base: float = 0.0,
        progress_span: float = 1.0,
    ) -> str:
        candidates: list[tuple[OverlayItem, int, int]] = []
        for track in self._visible_tracks("overlay"):
            for item in sorted(
                track.items, key=lambda entry: entry.timeline_start_ms
            ):
                if not isinstance(item, OverlayItem) or not item.enabled:
                    continue
                k0, k1 = self._item_window(
                    item.timeline_start_ms,
                    item.timeline_start_ms + int(item.duration_ms),
                )
                if k1 > k0:
                    candidates.append((item, k0, k1 - k0))
        total = max(1, len(candidates))
        for index, (item, k0, frames) in enumerate(candidates):
            self._emit_progress(
                progress_base + progress_span * index / total,
                "准备叠加图层",
            )
            if item.blend_mode != "normal":
                top_data = self._build_overlay_top_stream(item, k0, frames)
                if top_data is None:
                    continue
                top_stream, mode = top_data
                canvas = self._blend_layer_onto_canvas(
                    canvas, top_stream, k0, frames, mode
                )
                continue
            built = self._build_overlay_layer(item, k0, frames)
            if built is None:
                continue
            label, x_arg, y_arg, _full = built
            canvas = self._overlay_layer_on_canvas(
                canvas,
                label,
                k0,
                frames,
                x_arg,
                y_arg,
                rgba_canvas=rgba_canvas,
            )
        self._emit_progress(progress_base + progress_span, "叠加图层就绪")
        return canvas

    def _add_text_tracks(
        self,
        canvas: str,
        rgba_canvas: bool,
        *,
        progress_base: float = 0.0,
        progress_span: float = 1.0,
    ) -> str:
        candidates: list[tuple[TextItem, int, int]] = []
        for track in self._visible_tracks("subtitle"):
            for item in sorted(
                track.items, key=lambda entry: entry.timeline_start_ms
            ):
                if not isinstance(item, TextItem) or not item.enabled:
                    continue
                k0, k1 = self._item_window(
                    item.timeline_start_ms,
                    item.timeline_start_ms + int(item.duration_ms),
                )
                if k1 > k0:
                    candidates.append((item, k0, k1 - k0))
        total = max(1, len(candidates))
        for index, (item, k0, frames) in enumerate(candidates):
            self._emit_progress(
                progress_base + progress_span * index / total,
                "准备文字图层",
            )
            built = self._build_text_layer(item, k0, frames)
            if built is None:
                continue
            label, x_arg, y_arg = built
            canvas = self._overlay_layer_on_canvas(
                canvas,
                label,
                k0,
                frames,
                x_arg,
                y_arg,
                rgba_canvas=rgba_canvas,
            )
        self._emit_progress(progress_base + progress_span, "文字图层就绪")
        return canvas

    def build(self) -> EnginePlan:
        self._items_by_id = {
            item.id: item
            for track in self.sequence.tracks
            for item in track.items
        }
        self._emit_progress(0.0, "规划渲染图")
        video_tracks = self._visible_tracks("video")
        rgba_canvas = self._needs_rgba_canvas(video_tracks)
        canvas = self._build_video_canvas(
            video_tracks,
            rgba_canvas,
            progress_base=0.02,
            progress_span=0.56,
        )
        canvas = self._add_overlay_tracks(
            canvas,
            rgba_canvas,
            progress_base=0.58,
            progress_span=0.20,
        )
        canvas = self._add_text_tracks(
            canvas,
            rgba_canvas,
            progress_base=0.78,
            progress_span=0.18,
        )
        if rgba_canvas:
            black = self.black_source(
                self.total_frames, prefix="flatten", yuv=True
            )
            final = "vout"
            self.filters.append(
                f"[{black}][{canvas}]overlay=x=0:y=0:shortest=1"
                f":format=auto,format=yuv420p[{final}]"
            )
        else:
            final = "vout"
            self.filters.append(f"[{canvas}]format=yuv420p[{final}]")
        self._emit_progress(1.0, "渲染图就绪")
        return EnginePlan(
            inputs=self.inputs,
            filter_complex=";".join(self.filters),
            video_label=final,
            duration_ms=self.duration_ms,
            width=self.width,
            height=self.height,
            fps=self.fps,
            total_frames=self.total_frames,
            cwd=self.workdir,
            workdir=self._workdir,
            layer_count=self.layer_count,
            segment_count=self.segment_count,
        )


def _resolve_binary(config: Any) -> str:
    binary = ffmpeg_bin(config)
    return shutil.which(binary) or str(Path(binary).resolve())


def _append_filter_script(command: list[str], plan: EnginePlan) -> None:
    """Pass the filter graph via a file to avoid Windows' 32k command limit."""
    script_path = (plan.cwd / "filter_complex.txt").resolve()
    script_path.write_text(plan.filter_complex, encoding="utf-8")
    command.extend(["-/filter_complex", str(script_path)])


def execute_plan(
    plan: EnginePlan,
    *,
    output_path: Path,
    config: Any,
    audio_path: Path | None,
    cover_path: Path | None,
    video_bitrate_kbps: int | None,
    progress: ProgressCallback | None = None,
) -> None:
    output_path = output_path.resolve()
    temp_output = output_path.with_name(
        f"{output_path.stem}.rendering{output_path.suffix or '.mp4'}"
    )
    temp_output.unlink(missing_ok=True)
    log_path = output_path.with_suffix(".engine.log")
    with log_path.open("wb") as log_file:
        command: list[str] = [
            _resolve_binary(config),
            "-y",
            "-v",
            "error",
            "-nostats",
            "-progress",
            "pipe:1",
        ]
        for entry in plan.inputs:
            command.extend(entry)
        input_count = len(plan.inputs)
        audio_index = None
        cover_index = None
        if audio_path is not None:
            audio_index = input_count
            command.extend(["-i", str(audio_path.resolve())])
            input_count += 1
        if cover_path is not None:
            cover_index = input_count
            command.extend(["-i", str(cover_path.resolve())])
            input_count += 1
        _append_filter_script(command, plan)
        command.extend(["-map", f"[{plan.video_label}]"])
        if audio_index is not None:
            command.extend(["-map", f"{audio_index}:a:0"])
        if cover_index is not None:
            command.extend(["-map", f"{cover_index}:v:0"])
        command.extend(["-t", f"{plan.duration_ms / 1000.0:.6f}"])
        command.extend(_encoder_args(config, video_bitrate_kbps, plan.fps))
        if cover_index is not None:
            command.extend(
                [
                    "-c:v:1",
                    "mjpeg",
                    "-q:v",
                    "2",
                    "-disposition:v:1",
                    "attached_pic",
                    "-metadata:s:v:1",
                    "title=Cover",
                ]
            )
        if audio_index is not None:
            command.extend(
                ["-c:a:0", "aac", "-b:a", f"{AUDIO_BITRATE_KBPS}k"]
            )
        command.extend(
            ["-movflags", "+faststart", str(temp_output)]
        )
        if progress is not None:
            progress(PREP_PROGRESS_END, "FFmpeg 合成中")
        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=log_file,
            cwd=str(plan.cwd),
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        try:
            assert process.stdout is not None
            for line in process.stdout:
                if not progress or not line.startswith("out_time_us="):
                    continue
                value = line.split("=", 1)[1].strip()
                try:
                    elapsed_us = int(value)
                except ValueError:
                    continue
                ratio = max(
                    0.0,
                    min(
                        1.0,
                        elapsed_us / max(1, plan.duration_ms * 1000),
                    ),
                )
                progress(
                    PREP_PROGRESS_END
                    + (FFMPEG_PROGRESS_END - PREP_PROGRESS_END) * ratio,
                    "FFmpeg 合成中",
                )
            return_code = process.wait()
        except BaseException:
            if process.poll() is None:
                try:
                    process.kill()
                    process.wait(timeout=3)
                except (OSError, subprocess.SubprocessError):
                    pass
            temp_output.unlink(missing_ok=True)
            raise
    if return_code != 0:
        tail = ""
        try:
            tail = log_path.read_text(encoding="utf-8", errors="replace")[-2000:]
        except OSError:
            pass
        temp_output.unlink(missing_ok=True)
        log_path.unlink(missing_ok=True)
        raise RenderError(f"FFmpeg 渲染失败：{tail or return_code}")
    temp_output.replace(output_path)
    log_path.unlink(missing_ok=True)
    if progress is not None:
        progress(1.0, "导出完成")


def _prepare_graph(
    document: EditingDocument,
    *,
    project_id: str,
    storage: Any,
    config: Any,
    width: int,
    height: int,
    fps: int,
    start_ms: int,
    end_ms: int,
    stats: RenderStats | None = None,
    progress: ProgressCallback | None = None,
) -> tuple[_GraphBuilder, EnginePlan, float]:
    started = time.perf_counter()
    builder = _GraphBuilder(
        document,
        project_id=project_id,
        storage=storage,
        config=config,
        width=width,
        height=height,
        fps=fps,
        start_ms=start_ms,
        end_ms=end_ms,
        stats=stats,
        progress=progress,
    )
    try:
        plan = builder.build()
    except BaseException:
        try:
            builder._workdir.cleanup()
        except Exception:
            pass
        raise
    return builder, plan, time.perf_counter() - started


def _run_audio_mix(
    document: EditingDocument,
    *,
    project_id: str,
    storage: Any,
    config: Any,
    audio_path: Path,
    duration_ms: int,
    range_start: int,
    progress: ProgressCallback | None = None,
) -> tuple[bool, float]:
    started = time.perf_counter()
    has_audio = render_audio_mix(
        document,
        project_id=project_id,
        storage=storage,
        config=config,
        output_path=audio_path,
        duration_ms=duration_ms,
        start_ms=range_start,
        on_progress=progress,
    )
    return has_audio, time.perf_counter() - started


def render_video(
    document: EditingDocument,
    *,
    project_id: str,
    storage: Any,
    config: Any,
    output_path: Path,
    width: int,
    height: int,
    fps: int,
    video_bitrate_kbps: int | None,
    start_ms: int,
    end_ms: int,
    cover_path: Path | None = None,
    progress: ProgressCallback | None = None,
    collect_stats: bool = False,
    stats_path: Path | None = None,
) -> RenderResult:
    progress_cb: ProgressCallback = progress or (
        lambda _value, _message: None
    )
    sequence = document.sequences[0]
    timeline_duration = sequence_duration_ms(sequence)
    range_start = max(0, min(int(start_ms), timeline_duration))
    range_end = max(range_start, min(int(end_ms), timeline_duration))
    duration_ms = range_end - range_start
    if duration_ms <= 0:
        raise RenderError("导出区间为空，无法导出")
    stats = RenderStats() if (collect_stats and stats_path is not None) else None
    render_started = time.perf_counter()
    audio_path = output_path.with_suffix(".render.wav")
    builder: _GraphBuilder | None = None
    plan: EnginePlan | None = None
    progress_lock = threading.Lock()
    prep_state = {"plan": 0.0, "audio": 0.0, "done": False}

    def emit_progress(value: float, message: str) -> None:
        with progress_lock:
            progress_cb(value, message)

    def report_prep(kind: str, fraction: float, message: str) -> None:
        with progress_lock:
            if prep_state["done"]:
                return
            prep_state[kind] = max(
                float(prep_state[kind]),
                max(0.0, min(1.0, float(fraction))),
            )
            plan_fraction = float(prep_state["plan"])
            audio_fraction = float(prep_state["audio"])
            if plan_fraction >= 0.999 and audio_fraction < 0.999:
                display_message = "混音中"
            elif audio_fraction >= 0.999 and plan_fraction < 0.999:
                display_message = "规划渲染图"
            else:
                display_message = "准备图层与混音"
            combined = min(
                1.0,
                0.35 * plan_fraction + 0.65 * audio_fraction,
            )
            value = PREP_PROGRESS_START + (
                PREP_PROGRESS_END - PREP_PROGRESS_START
            ) * combined
            progress_cb(value, display_message)

    emit_progress(PREP_PROGRESS_START, "准备图层与混音")
    executor = ThreadPoolExecutor(max_workers=1)
    audio_future = executor.submit(
        _run_audio_mix,
        document,
        project_id=project_id,
        storage=storage,
        config=config,
        audio_path=audio_path,
        duration_ms=duration_ms,
        range_start=range_start,
        progress=lambda f, m: report_prep("audio", f, m),
    )
    try:
        builder, plan, plan_seconds = _prepare_graph(
            document,
            project_id=project_id,
            storage=storage,
            config=config,
            width=width,
            height=height,
            fps=fps,
            start_ms=range_start,
            end_ms=range_end,
            stats=stats,
            progress=lambda f, m: report_prep("plan", f, m),
        )
        if stats is not None:
            stats.add("plan", plan_seconds)
        has_audio, audio_seconds = audio_future.result()
        audio_future = None
        if stats is not None:
            stats.add("audio", audio_seconds)
        with progress_lock:
            prep_state["plan"] = 1.0
            prep_state["audio"] = 1.0
            prep_state["done"] = True
        emit_progress(PREP_PROGRESS_END, "准备完成，FFmpeg 合成中")
        ffmpeg_started = time.perf_counter()
        execute_plan(
            plan,
            output_path=output_path,
            config=config,
            audio_path=audio_path if has_audio else None,
            cover_path=cover_path,
            video_bitrate_kbps=video_bitrate_kbps,
            progress=progress_cb,
        )
        if stats is not None:
            stats.add("ffmpeg", time.perf_counter() - ffmpeg_started)
        result = RenderResult(
            engine=ENGINE_NAME,
            stats_path=stats_path if stats is not None else None,
        )
    finally:
        with progress_lock:
            prep_state["done"] = True
        executor.shutdown(wait=True, cancel_futures=True)
        if plan is not None:
            try:
                plan.cleanup()
            except Exception:
                pass
        if builder is not None and plan is None:
            try:
                builder._workdir.cleanup()
            except Exception:
                pass
        try:
            audio_path.unlink(missing_ok=True)
        except OSError:
            pass
    if stats is not None and stats_path is not None:
        stats.write(
            stats_path,
            width=width,
            height=height,
            fps=fps,
            frames=max(1, int(math.ceil(duration_ms / 1000.0 * fps))),
            duration_ms=duration_ms,
            render_seconds=time.perf_counter() - render_started,
        )
    return result


def render_frame(
    document: EditingDocument,
    *,
    project_id: str,
    storage: Any,
    config: Any,
    time_ms: float,
    width: int | None = None,
    height: int | None = None,
) -> Image.Image:
    sequence = document.sequences[0]
    timeline_duration = sequence_duration_ms(sequence)
    clamped = max(
        0.0,
        min(float(time_ms), float(max(0, timeline_duration - 1))),
    )
    start_ms = int(round(clamped))
    end_ms = min(timeline_duration, start_ms + 1)
    if end_ms <= start_ms:
        end_ms = start_ms + 1
    out_width = int(width or sequence.format.width)
    out_height = int(height or sequence.format.height)
    fps = int(sequence.format.fps)
    image_path = (
        Path(tempfile.mkdtemp(prefix="sf-frame-", dir=None))
        / "frame.png"
    )
    builder: _GraphBuilder | None = None
    plan: EnginePlan | None = None
    try:
        builder, plan, _plan_seconds = _prepare_graph(
            document,
            project_id=project_id,
            storage=storage,
            config=config,
            width=out_width,
            height=out_height,
            fps=fps,
            start_ms=start_ms,
            end_ms=end_ms,
        )
        command: list[str] = [
            _resolve_binary(config),
            "-y",
            "-v",
            "error",
            "-nostats",
        ]
        for entry in plan.inputs:
            command.extend(entry)
        _append_filter_script(command, plan)
        command.extend(
            [
                "-map",
                f"[{plan.video_label}]",
                "-frames:v",
                "1",
                "-update",
                "1",
                str(image_path.resolve()),
            ]
        )
        completed = subprocess.run(
            command,
            cwd=str(plan.cwd),
            capture_output=True,
            text=True,
            timeout=180,
            check=False,
        )
        if completed.returncode != 0 or not image_path.is_file():
            tail = (completed.stderr or "").strip()[-2000:]
            raise RenderError(f"封面帧渲染失败：{tail or completed.returncode}")
        with Image.open(image_path) as opened:
            return opened.convert("RGB").copy()
    finally:
        if plan is not None:
            try:
                plan.cleanup()
            except Exception:
                pass
        elif builder is not None:
            try:
                builder._workdir.cleanup()
            except Exception:
                pass
        try:
            image_path.unlink(missing_ok=True)
            image_path.parent.rmdir()
        except OSError:
            pass



