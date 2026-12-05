from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
from PIL import Image

from app.editing.effect_catalog import get_effect_spec
from app.editing.schema import ClipItem
from app.effect_library.expressions import (
    ExpressionError,
    compile_expression,
    evaluate_expression,
)

LUT_SIZE = 256
IDENTITY_MATRIX = [
    1.0, 0.0, 0.0, 0.0, 0.0,
    0.0, 1.0, 0.0, 0.0, 0.0,
    0.0, 0.0, 1.0, 0.0, 0.0,
    0.0, 0.0, 0.0, 1.0, 0.0,
]


@dataclass(frozen=True)
class CompiledFilter:
    matrix: tuple[float, ...] | None
    curves: tuple[tuple[float, ...], tuple[float, ...], tuple[float, ...]] | None


def _effect_variables(effect) -> dict[str, float]:
    variables: dict[str, float] = {}
    for name, param in effect.params.items():
        if isinstance(param.value, (int, float)) and not isinstance(
            param.value, bool
        ):
            variables[f"p_{name}"] = float(param.value)
    return variables


def _mix_value(effect, renderer: dict[str, Any], variables: dict[str, float]) -> float:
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


def compile_filter_chain(
    item: ClipItem, cache: dict[str, list[CompiledFilter]] | None = None
) -> list[CompiledFilter]:
    key = item.id
    if cache is not None and key in cache:
        return cache[key]
    chain: list[CompiledFilter] = []
    for effect in item.effects:
        if not effect.enabled:
            continue
        spec = get_effect_spec(effect.type)
        if spec is None or spec.get("kind") != "filter":
            continue
        renderer = spec.get("renderer") or {}
        variables = _effect_variables(effect)
        for name, definition in (spec.get("params") or {}).items():
            if definition.get("type") == "number" and f"p_{name}" not in variables:
                variables[f"p_{name}"] = float(definition["default"])
        mix = _mix_value(effect, renderer, variables)
        try:
            matrix = (
                _resolve_matrix(renderer["matrix"], variables, mix)
                if renderer.get("matrix") is not None
                else None
            )
            raw_curves = renderer.get("curves") or {}
            curves = None
            if raw_curves:
                curves = tuple(
                    _resolve_curve(raw_curves.get(channel, channel), channel, variables, mix)
                    for channel in ("r", "g", "b")
                )
        except (ExpressionError, KeyError, TypeError, ValueError):
            continue
        chain.append(CompiledFilter(matrix=matrix, curves=curves))
    if cache is not None:
        cache[key] = chain
    return chain


def apply_filter_chain(frame: Image.Image, chain: list[CompiledFilter]) -> Image.Image:
    if not chain:
        return frame
    array = np.asarray(frame.convert("RGBA"), dtype=np.float32) / 255.0
    rgb = array[..., :3]
    for compiled in chain:
        if compiled.matrix is not None:
            matrix = compiled.matrix
            red = rgb[..., 0] * matrix[0] + rgb[..., 1] * matrix[1] + rgb[..., 2] * matrix[2] + matrix[4]
            green = rgb[..., 0] * matrix[5] + rgb[..., 1] * matrix[6] + rgb[..., 2] * matrix[7] + matrix[9]
            blue = rgb[..., 0] * matrix[10] + rgb[..., 1] * matrix[11] + rgb[..., 2] * matrix[12] + matrix[14]
            rgb = np.stack([red, green, blue], axis=-1)
        if compiled.curves is not None:
            positions = np.linspace(0.0, 1.0, LUT_SIZE, dtype=np.float32)
            rgb = np.stack(
                [
                    np.interp(rgb[..., index], positions, compiled.curves[index])
                    for index in range(3)
                ],
                axis=-1,
            )
        rgb = np.clip(rgb, 0.0, 1.0)
    array[..., :3] = rgb
    result = np.clip(array * 255.0 + 0.5, 0.0, 255.0).astype(np.uint8)
    return Image.fromarray(result)