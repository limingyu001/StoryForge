from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
from PIL import Image, ImageFilter

from app.editing.effect_catalog import effect_specs
from app.editing.schema import ClipItem, OverlayItem
from app.effect_library.expressions import (
    ExpressionError,
    compile_expression,
    evaluate_expression,
)
from app.effect_library.lut import Lut3D, apply_lut3d

LUT_SIZE = 256
IDENTITY_MATRIX = [
    1.0, 0.0, 0.0, 0.0, 0.0,
    0.0, 1.0, 0.0, 0.0, 0.0,
    0.0, 0.0, 1.0, 0.0, 0.0,
    0.0, 0.0, 0.0, 1.0, 0.0,
]


@dataclass(frozen=True)
class ColorOperation:
    kind: str
    matrix: tuple[float, ...] | None = None
    curves: tuple[tuple[float, ...], tuple[float, ...], tuple[float, ...]] | None = None
    lut: Lut3D | None = None
    mix: float = 1.0


@dataclass(frozen=True)
class SpatialOperation:
    kind: str
    value: float


@dataclass(frozen=True)
class CompiledFilter:
    color_ops: tuple[ColorOperation, ...]
    spatial_ops: tuple[SpatialOperation, ...]


def _effect_variables(effect) -> dict[str, float]:
    variables: dict[str, float] = {}
    for name, param in effect.params.items():
        if isinstance(param.value, (int, float)) and not isinstance(
            param.value, bool
        ):
            variables[f"p_{name}"] = float(param.value)
    return variables


def _mix_value(
    renderer: dict[str, Any], variables: dict[str, float]
) -> float:
    mix_param = renderer.get("mix_param")
    if mix_param:
        value = variables.get(f"p_{mix_param}", renderer.get("mix", 1.0))
    else:
        value = renderer.get("mix", 1.0)
    return max(0.0, min(1.0, float(value)))


def _resolve_matrix(
    raw: list[Any], variables: dict[str, float], mix: float
) -> tuple[float, ...]:
    values = list(IDENTITY_MATRIX)
    for index, entry in enumerate(raw):
        if isinstance(entry, str):
            compiled = compile_expression(entry, set(variables))
            value = evaluate_expression(compiled, variables)
        else:
            value = float(entry)
        values[index] = value
    mixed = [
        IDENTITY_MATRIX[index] * (1.0 - mix) + values[index] * mix
        for index in range(20)
    ]
    # Color filters keep the source alpha; letterbox transparency must survive.
    mixed[3] = 0.0
    mixed[8] = 0.0
    mixed[13] = 0.0
    mixed[15:20] = [0.0, 0.0, 0.0, 1.0, 0.0]
    return tuple(mixed)


def _resolve_curve(
    expression: str,
    channel: str,
    variables: dict[str, float],
    mix: float,
) -> tuple[float, ...]:
    compiled = compile_expression(expression, set(variables) | {channel})
    samples = []
    for index in range(LUT_SIZE):
        x = index / (LUT_SIZE - 1)
        value = evaluate_expression(compiled, {**variables, channel: x})
        samples.append(x * (1.0 - mix) + max(0.0, min(1.0, value)) * mix)
    return tuple(samples)


def _resolve_value(
    operation: dict[str, Any], variables: dict[str, float], field: str
) -> float:
    param = operation.get("param")
    if param:
        return float(variables.get(f"p_{param}", operation.get(field, 0.0)))
    return float(operation.get(field, 0.0))


def compile_filter_chain(
    item: ClipItem | OverlayItem,
    cache: dict[str, list[CompiledFilter]] | None = None,
    specs: dict[str, dict] | None = None,
) -> list[CompiledFilter]:
    key = item.id
    if cache is not None and key in cache:
        return cache[key]
    compiled_filters: list[CompiledFilter] = []
    if specs is None:
        specs = effect_specs() if item.effects else {}
    for effect in item.effects:
        if not effect.enabled:
            continue
        spec = specs.get(effect.type)
        if spec is None or spec.get("kind") != "filter":
            continue
        renderer = spec.get("renderer") or {}
        variables = _effect_variables(effect)
        for name, definition in (spec.get("params") or {}).items():
            if definition.get("type") == "number" and f"p_{name}" not in variables:
                variables[f"p_{name}"] = float(definition["default"])
        mix = _mix_value(renderer, variables)
        color_ops: list[ColorOperation] = []
        try:
            if renderer.get("matrix") is not None:
                color_ops.append(
                    ColorOperation(
                        kind="matrix",
                        matrix=_resolve_matrix(
                            renderer["matrix"], variables, mix
                        ),
                    )
                )
            raw_curves = renderer.get("curves") or {}
            if raw_curves:
                color_ops.append(
                    ColorOperation(
                        kind="curves",
                        curves=tuple(
                            _resolve_curve(
                                raw_curves.get(channel, channel),
                                channel,
                                variables,
                                mix,
                            )
                            for channel in ("r", "g", "b")
                        ),
                    )
                )
            lut = spec.get("_lut")
            if isinstance(lut, Lut3D):
                color_ops.append(ColorOperation(kind="lut", lut=lut, mix=mix))
        except (ExpressionError, KeyError, TypeError, ValueError):
            continue
        spatial_ops = [
            SpatialOperation(
                kind=operation["kind"],
                value=max(
                    0.0,
                    _resolve_value(
                        operation,
                        variables,
                        "radius"
                        if operation["kind"] == "gaussian_blur"
                        else "amount",
                    ),
                ),
            )
            for operation in renderer.get("spatial", [])
        ]
        compiled_filters.append(
            CompiledFilter(
                color_ops=tuple(color_ops),
                spatial_ops=tuple(spatial_ops),
            )
        )
    if cache is not None:
        cache[key] = compiled_filters
    return compiled_filters


def _apply_color_ops(rgb: np.ndarray, ops: list[ColorOperation]) -> np.ndarray:
    for operation in ops:
        if operation.kind == "matrix" and operation.matrix is not None:
            matrix = operation.matrix
            red = (
                rgb[..., 0] * matrix[0]
                + rgb[..., 1] * matrix[1]
                + rgb[..., 2] * matrix[2]
                + matrix[4]
            )
            green = (
                rgb[..., 0] * matrix[5]
                + rgb[..., 1] * matrix[6]
                + rgb[..., 2] * matrix[7]
                + matrix[9]
            )
            blue = (
                rgb[..., 0] * matrix[10]
                + rgb[..., 1] * matrix[11]
                + rgb[..., 2] * matrix[12]
                + matrix[14]
            )
            rgb = np.stack([red, green, blue], axis=-1)
        elif operation.kind == "curves" and operation.curves is not None:
            positions = np.linspace(0.0, 1.0, LUT_SIZE, dtype=np.float32)
            rgb = np.stack(
                [
                    np.interp(rgb[..., index], positions, operation.curves[index])
                    for index in range(3)
                ],
                axis=-1,
            )
        elif operation.kind == "lut" and operation.lut is not None:
            before = rgb
            filtered = apply_lut3d(before, operation.lut)
            rgb = before * (1.0 - operation.mix) + filtered * operation.mix
        rgb = np.clip(rgb, 0.0, 1.0)
    return rgb


def _apply_spatial_ops(
    frame: Image.Image, ops: list[SpatialOperation]
) -> Image.Image:
    if not ops:
        return frame
    alpha = frame.getchannel("A")
    rgb = frame.convert("RGB")
    for operation in ops:
        if operation.kind == "gaussian_blur":
            radius = max(0.0, min(128.0, operation.value))
            if radius > 0:
                rgb = rgb.filter(ImageFilter.GaussianBlur(radius=radius))
        elif operation.kind == "sharpen":
            amount = max(0.0, min(4.0, operation.value))
            if amount > 0:
                kernel = [
                    0.0, -amount, 0.0,
                    -amount, 1.0 + 4.0 * amount, -amount,
                    0.0, -amount, 0.0,
                ]
                rgb = rgb.filter(ImageFilter.Kernel((3, 3), kernel, scale=1.0))
    result = rgb.convert("RGBA")
    result.putalpha(alpha)
    return result


def apply_filter_chain(frame: Image.Image, chain: list[CompiledFilter]) -> Image.Image:
    if not chain:
        return frame
    array = np.asarray(frame.convert("RGBA"), dtype=np.float32) / 255.0
    rgb = array[..., :3]
    color_ops = [op for compiled in chain for op in compiled.color_ops]
    spatial_ops = [op for compiled in chain for op in compiled.spatial_ops]
    rgb = _apply_color_ops(rgb, color_ops)
    array[..., :3] = rgb
    result = np.clip(array * 255.0 + 0.5, 0.0, 255.0).astype(np.uint8)
    image = Image.fromarray(result)
    return _apply_spatial_ops(image, spatial_ops)