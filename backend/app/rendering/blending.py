from __future__ import annotations

import numpy as np
from PIL import Image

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


def _blend_channel(mode: str, backdrop: np.ndarray, source: np.ndarray) -> np.ndarray:
    if mode == "multiply":
        return backdrop * source
    if mode == "screen":
        return backdrop + source - backdrop * source
    if mode == "overlay":
        return np.where(
            backdrop <= 0.5,
            2.0 * backdrop * source,
            1.0 - 2.0 * (1.0 - backdrop) * (1.0 - source),
        )
    if mode == "darken":
        return np.minimum(backdrop, source)
    if mode == "lighten":
        return np.maximum(backdrop, source)
    if mode == "color-dodge":
        dodge = np.minimum(1.0, backdrop / np.maximum(1.0 - source, 1e-6))
        return np.where(
            backdrop <= 0.0,
            0.0,
            np.where(source >= 1.0, 1.0, dodge),
        )
    if mode == "color-burn":
        burn = 1.0 - np.minimum(
            1.0, (1.0 - backdrop) / np.maximum(source, 1e-6)
        )
        return np.where(
            backdrop >= 1.0,
            1.0,
            np.where(source <= 0.0, 0.0, burn),
        )
    if mode == "hard-light":
        return np.where(
            source <= 0.5,
            2.0 * backdrop * source,
            1.0 - 2.0 * (1.0 - backdrop) * (1.0 - source),
        )
    if mode == "soft-light":
        softened = np.where(
            backdrop <= 0.25,
            ((16.0 * backdrop - 12.0) * backdrop + 4.0) * backdrop,
            np.sqrt(np.maximum(backdrop, 0.0)),
        )
        return np.where(
            source <= 0.5,
            backdrop - (1.0 - 2.0 * source) * backdrop * (1.0 - backdrop),
            backdrop + (2.0 * source - 1.0) * (softened - backdrop),
        )
    if mode == "difference":
        return np.abs(backdrop - source)
    if mode == "exclusion":
        return backdrop + source - 2.0 * backdrop * source
    return source


def composite_layer(
    backdrop: Image.Image,
    layer: Image.Image,
    mode: str = "normal",
) -> Image.Image:
    """Composite an RGBA layer over an RGBA backdrop.

    ``normal`` keeps the fast Pillow path. The other W3C separable blend modes
    match CSS ``mix-blend-mode`` and are evaluated with straight (non-premultiplied)
    alpha, including a transparent backdrop.
    """
    if mode not in BLEND_MODES or mode == "normal":
        return Image.alpha_composite(backdrop, layer)

    base = np.asarray(backdrop.convert("RGBA"), dtype=np.float32) / 255.0
    top = np.asarray(layer.convert("RGBA"), dtype=np.float32) / 255.0
    base_rgb = base[..., :3]
    top_rgb = top[..., :3]
    base_alpha = base[..., 3:4]
    top_alpha = top[..., 3:4]

    blend = _blend_channel(mode, base_rgb, top_rgb)
    out_alpha = top_alpha + base_alpha * (1.0 - top_alpha)
    numerator = (
        top_alpha * (1.0 - base_alpha) * top_rgb
        + top_alpha * base_alpha * blend
        + (1.0 - top_alpha) * base_alpha * base_rgb
    )
    safe_alpha = np.maximum(out_alpha, 1e-6)
    out_rgb = np.where(out_alpha > 1e-6, numerator / safe_alpha, 0.0)
    result = np.concatenate([out_rgb, out_alpha], axis=-1)
    result = np.clip(result * 255.0 + 0.5, 0.0, 255.0).astype(np.uint8)
    return Image.fromarray(result)