from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np

MAX_LUT_BYTES = 16 * 1024 * 1024
MIN_LUT_SIZE = 2
MAX_LUT_SIZE = 129


class LutError(ValueError):
    pass


@dataclass(frozen=True)
class Lut3D:
    size: int
    data: np.ndarray  # (size^3, 3), flat order red-fastest
    domain_min: tuple[float, float, float]
    domain_max: tuple[float, float, float]

    def rgba_bytes(self) -> bytes:
        values = np.clip(self.data * 255.0 + 0.5, 0, 255).astype(np.uint8)
        rgba = np.empty((values.shape[0], 4), dtype=np.uint8)
        rgba[:, :3] = values
        rgba[:, 3] = 255
        return rgba.tobytes()


def parse_cube(path: Path) -> Lut3D:
    try:
        if path.stat().st_size > MAX_LUT_BYTES:
            raise LutError("LUT 文件超过 16 MB")
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise LutError(f"无法读取 LUT 文件：{exc}") from exc

    size: int | None = None
    domain_min = (0.0, 0.0, 0.0)
    domain_max = (1.0, 1.0, 1.0)
    values: list[list[float]] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        keyword = parts[0].upper()
        if keyword == "TITLE":
            continue
        if keyword == "LUT_3D_SIZE":
            if len(parts) != 2:
                raise LutError("LUT_3D_SIZE 格式错误")
            size = int(parts[1])
            continue
        if keyword == "LUT_1D_SIZE":
            raise LutError("目前只支持 3D LUT（LUT_3D_SIZE）")
        if keyword == "DOMAIN_MIN":
            if len(parts) != 4:
                raise LutError("DOMAIN_MIN 格式错误")
            domain_min = tuple(float(value) for value in parts[1:4])  # type: ignore[assignment]
            continue
        if keyword == "DOMAIN_MAX":
            if len(parts) != 4:
                raise LutError("DOMAIN_MAX 格式错误")
            domain_max = tuple(float(value) for value in parts[1:4])  # type: ignore[assignment]
            continue
        try:
            values.append([float(parts[0]), float(parts[1]), float(parts[2])])
        except (IndexError, ValueError) as exc:
            raise LutError(f"LUT 数据行格式错误：{line[:80]}") from exc

    if size is None:
        raise LutError("缺少 LUT_3D_SIZE")
    if not (MIN_LUT_SIZE <= size <= MAX_LUT_SIZE):
        raise LutError(f"LUT_3D_SIZE 需在 {MIN_LUT_SIZE}–{MAX_LUT_SIZE} 之间")
    expected = size**3
    if len(values) != expected:
        raise LutError(f"LUT 数据量应为 {expected} 行，实际 {len(values)} 行")
    for low, high in zip(domain_min, domain_max):
        if high <= low:
            raise LutError("DOMAIN_MAX 必须大于 DOMAIN_MIN")
    if (
        any(abs(value) > 1e-6 for value in domain_min)
        or any(abs(value - 1.0) > 1e-6 for value in domain_max)
    ):
        raise LutError("目前只支持 0..1 的 DOMAIN_MIN/DOMAIN_MAX")

    data = np.asarray(values, dtype=np.float32)
    if not np.isfinite(data).all():
        raise LutError("LUT 数据包含非有限值")
    return Lut3D(
        size=size,
        data=data,
        domain_min=domain_min,
        domain_max=domain_max,
    )


def _index(r: np.ndarray, g: np.ndarray, b: np.ndarray, size: int) -> np.ndarray:
    return r + size * (g + size * b)


def apply_lut3d(rgb: np.ndarray, lut: Lut3D, *, chunk: int = 150_000) -> np.ndarray:
    """Apply a 3D LUT to a float RGB array in [0,1] with trilinear interpolation."""
    original_shape = rgb.shape
    flat = np.clip(rgb.reshape(-1, 3), 0.0, 1.0).astype(np.float32)
    output = np.empty_like(flat)
    low = np.asarray(lut.domain_min, dtype=np.float32)
    span = np.asarray(lut.domain_max, dtype=np.float32) - low
    normalized = np.clip((flat - low) / span, 0.0, 1.0)
    scaled = normalized * (lut.size - 1)
    base = np.floor(scaled).astype(np.int32)
    base = np.minimum(base, lut.size - 1)
    frac = (scaled - base).astype(np.float32)
    r, g, b = base[:, 0], base[:, 1], base[:, 2]

    for start in range(0, flat.shape[0], chunk):
        end = min(flat.shape[0], start + chunk)
        fr = frac[start:end, 0:1]
        fg = frac[start:end, 1:2]
        fb = frac[start:end, 2:3]
        r0 = r[start:end]
        g0 = g[start:end]
        b0 = b[start:end]
        r1 = np.minimum(r0 + 1, lut.size - 1)
        g1 = np.minimum(g0 + 1, lut.size - 1)
        b1 = np.minimum(b0 + 1, lut.size - 1)
        c000 = lut.data[_index(r0, g0, b0, lut.size)]
        c100 = lut.data[_index(r1, g0, b0, lut.size)]
        c010 = lut.data[_index(r0, g1, b0, lut.size)]
        c110 = lut.data[_index(r1, g1, b0, lut.size)]
        c001 = lut.data[_index(r0, g0, b1, lut.size)]
        c101 = lut.data[_index(r1, g0, b1, lut.size)]
        c011 = lut.data[_index(r0, g1, b1, lut.size)]
        c111 = lut.data[_index(r1, g1, b1, lut.size)]
        lower = c000 * (1 - fr) + c100 * fr
        upper = c010 * (1 - fr) + c110 * fr
        z0 = lower * (1 - fg) + upper * fg
        lower = c001 * (1 - fr) + c101 * fr
        upper = c011 * (1 - fr) + c111 * fr
        z1 = lower * (1 - fg) + upper * fg
        output[start:end] = z0 * (1 - fb) + z1 * fb

    return output.reshape(original_shape)