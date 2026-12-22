from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from app.rendering.filters import (
    CompiledFilter,
    bake_color_lut_cube,
)

# FFmpeg's convolution filter parses integer matrix coefficients and
# auto-normalizes by their sum. Scaling our 3x3 sharpen kernel by 1000
# preserves fractional weights (e.g. amount=0.7 -> -700/3800) while matching
# Pillow's ImageFilter.Kernel output.
SHARPEN_MATRIX_SCALE = 1000
IDENTITY_3X3 = "0 0 0 0 1 0 0 0 0"
FFMPEG_LUT_SIZE = 33

_PROBE_CACHE: dict[tuple[str, str], bool] = {}


@dataclass(frozen=True)
class FFmpegFilterPlan:
    """Extra FFmpeg filters applied after format=rgba in the render graph."""

    filters: tuple[str, ...]
    cwd: Path | None = None
    cube_path: Path | None = None


def sharpen_kernel(amount: float) -> list[float]:
    return [
        0.0,
        -amount,
        0.0,
        -amount,
        1.0 + 4.0 * amount,
        -amount,
        0.0,
        -amount,
        0.0,
    ]


def _convolution_filter(amount: float) -> str:
    matrix = " ".join(
        str(int(round(value * SHARPEN_MATRIX_SCALE)))
        for value in sharpen_kernel(amount)
    )
    return (
        f"convolution=0m='{matrix}':1m='{matrix}':2m='{matrix}'"
        f":3m='{IDENTITY_3X3}'"
    )


def _matrix_channelmixer(matrix: tuple[float, ...]) -> str | None:
    """Translate one affine color matrix into a fast colorchannelmixer.

    The 20-entry matrix is row-major RGBA x (RGBA + offset).  Offsets are
    applied through the alpha channel, which is 1 for opaque video frames.
    Returns None when a coefficient exceeds FFmpeg's [-2, 2] option range so
    the caller keeps the exact 3D-LUT path.
    """
    coefficients = (
        matrix[0], matrix[1], matrix[2], matrix[4],
        matrix[5], matrix[6], matrix[7], matrix[9],
        matrix[10], matrix[11], matrix[12], matrix[14],
    )
    if any(abs(value) > 2.0 or value != value for value in coefficients):
        return None
    def c(value: float) -> str:
        return f"{value:.9g}"
    return (
        f"colorchannelmixer=rr={c(matrix[0])}:rg={c(matrix[1])}"
        f":rb={c(matrix[2])}:ra={c(matrix[4])}"
        f":gr={c(matrix[5])}:gg={c(matrix[6])}:gb={c(matrix[7])}"
        f":ga={c(matrix[9])}"
        f":br={c(matrix[10])}:bg={c(matrix[11])}:bb={c(matrix[12])}"
        f":ba={c(matrix[14])}"
        f":ar=0:ag=0:ab=0:aa=1"
    )


def _fast_color_filters(color_ops: list) -> list[str] | None:
    """Matrix-only chains use per-pixel linear mixing instead of lut3d.

    lut3d performs a 3D interpolation per pixel and dominates export time for
    the common matrix filters (e.g. warm_film/color_correct).  Pure affine
    matrices are exactly expressible as colorchannelmixer coefficients.
    Chains containing curves or real 3D LUTs keep the cube path.
    """
    if not color_ops:
        return []
    filters: list[str] = []
    for operation in color_ops:
        if operation.kind != "matrix" or operation.matrix is None:
            return None
        mixer = _matrix_channelmixer(operation.matrix)
        if mixer is None:
            return None
        filters.append(mixer)
    return filters


def build_ffmpeg_filter_plan(
    chain: list[CompiledFilter],
    *,
    pixel_scale: float,
    directory: Path,
    stem: str,
) -> FFmpegFilterPlan:
    """Translate a compiled filter chain into FFmpeg -vf entries.

    Pure affine color matrices use colorchannelmixer (fast per-pixel linear
    mixing). Curves and real 3D LUTs are baked into one 33^3 .cube file,
    preserving per-op clipping and mix semantics; spatial ops use gblur /
    convolution in original order. Alpha is preserved throughout: gblur uses
    planes=7, colorchannelmixer keeps aa=1, and convolution's fourth plane
    stays identity.
    """
    color_ops = [op for compiled in chain for op in compiled.color_ops]
    spatial_ops = [op for compiled in chain for op in compiled.spatial_ops]
    filters: list[str] = []
    cube_path: Path | None = None
    fast_color = _fast_color_filters(color_ops)
    if fast_color is not None:
        filters.extend(fast_color)
    elif color_ops:
        directory.mkdir(parents=True, exist_ok=True)
        safe_stem = "".join(
            character
            for character in stem
            if character.isalnum() or character in {"-", "_"}
        ) or "item"
        cube_name = f"{safe_stem}.cube"
        cube_path = directory / cube_name
        cube_text = bake_color_lut_cube(color_ops, size=FFMPEG_LUT_SIZE)
        cube_path.write_text(cube_text, encoding="utf-8")
        filters.append(f"lut3d=file={cube_name}:interp=tetrahedral")
    scale = max(0.0001, float(pixel_scale))
    for operation in spatial_ops:
        if operation.kind == "gaussian_blur":
            radius = max(0.0, min(128.0, operation.value * scale))
            if radius > 0:
                filters.append(f"gblur=sigma={radius:.6g}:planes=7")
        elif operation.kind == "sharpen":
            amount = max(0.0, min(4.0, operation.value))
            if amount > 0:
                filters.append(_convolution_filter(amount))
    return FFmpegFilterPlan(
        filters=tuple(filters),
        cwd=directory if cube_path is not None else None,
        cube_path=cube_path,
    )


def validate_ffmpeg_filter_plan(
    ffmpeg_bin: str, plan: FFmpegFilterPlan
) -> bool:
    """Run a one-frame probe to verify the FFmpeg build supports the plan."""
    if not plan.filters:
        return True
    vf = "format=rgba," + ",".join(plan.filters)
    cache_key = (ffmpeg_bin, vf)
    cached = _PROBE_CACHE.get(cache_key)
    if cached is not None:
        return cached
    binary = shutil.which(ffmpeg_bin) or ffmpeg_bin
    command = [
        binary,
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        "color=c=gray:s=16x16:d=0.04",
        "-vf",
        vf,
        "-frames:v",
        "1",
        "-f",
        "null",
        "-",
    ]
    try:
        completed = subprocess.run(
            command,
            cwd=str(plan.cwd) if plan.cwd is not None else None,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    ok = completed.returncode == 0
    _PROBE_CACHE[cache_key] = ok
    return ok
