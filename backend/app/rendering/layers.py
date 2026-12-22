from __future__ import annotations

"""Static layer preparation for the FFmpeg render engine.

Text blocks, SVG/art-text and bitmap overlays are rasterised once into PNG
inputs. Per-frame composition, animation and transforms are executed by
FFmpeg; this module only creates the source images.
"""

import shutil
import subprocess
from io import BytesIO
from pathlib import Path
from typing import Any

from PIL import Image

from app.editing.animation import evaluate_transform
from app.editing.effect_catalog import effect_specs
from app.editing.schema import (
    EditingAsset,
    EditingDocument,
    OverlayItem,
    TextItem,
    TextVisualStyle,
)
from app.rendering.art_text import apply_art_text_fonts, apply_art_text_slots
from app.rendering.filters import compile_filter_chain
from app.rendering.ffmpeg_filters import (
    build_ffmpeg_filter_plan,
    validate_ffmpeg_filter_plan,
)
from app.rendering.media import ffmpeg_bin
from app.rendering.resources import asset_file_path
from app.rendering.svg_raster import ResvgRasterizer
from app.rendering.text_render import TextBlock, render_text_block

FFMPEG_FILTER_NAMES = {"opacity", "audio_gain"}


def _safe_stem(value: str) -> str:
    cleaned = "".join(
        character
        for character in value
        if character.isalnum() or character in {"-", "_"}
    )
    return cleaned or "item"


def scale_alpha(image: Image.Image, opacity: float) -> Image.Image:
    if opacity >= 0.999:
        return image
    alpha = image.getchannel("A").point(lambda value: int(value * opacity))
    result = image.copy()
    result.putalpha(alpha)
    return result


def zoom_image(
    image: Image.Image, scale: float, width: int, height: int
) -> Image.Image:
    if abs(scale - 1.0) < 0.001:
        return image
    if scale > 1.0:
        crop_width = max(1, int(round(image.width / scale)))
        crop_height = max(1, int(round(image.height / scale)))
        left = max(0, (image.width - crop_width) // 2)
        top = max(0, (image.height - crop_height) // 2)
        cropped = image.crop(
            (left, top, left + crop_width, top + crop_height)
        )
        return cropped.resize((width, height), Image.Resampling.BICUBIC)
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


def apply_static_transform(
    image: Image.Image,
    transform: Any,
    local_ms: float,
    width: int,
    height: int,
    scale_x: float,
    scale_y: float,
    *,
    opacity_multiplier: float = 1.0,
) -> Image.Image:
    values = evaluate_transform(transform, local_ms)
    opacity = max(
        0.0, min(1.0, values["opacity"] * opacity_multiplier)
    )
    result = image
    if abs(values["scale"] - 1.0) > 0.001:
        result = zoom_image(result, values["scale"], width, height)
    if abs(values["rotation"]) > 0.01:
        # Preview CSS uses clockwise-positive degrees; Pillow's rotate() is
        # counter-clockwise-positive, so invert to keep preview and export aligned.
        rotated = result.rotate(
            -values["rotation"], resample=Image.Resampling.BICUBIC, expand=True
        )
        canvas = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        canvas.alpha_composite(
            rotated,
            (
                int(round((width - rotated.width) / 2)),
                int(round((height - rotated.height) / 2)),
            ),
        )
        result = canvas
    result = scale_alpha(result, opacity)
    if abs(values["x"]) < 0.01 and abs(values["y"]) < 0.01:
        return result
    canvas = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    canvas.alpha_composite(
        result,
        (
            int(round(values["x"] * scale_x)),
            int(round(values["y"] * scale_y)),
        ),
    )
    return canvas


def alpha_bbox(image: Image.Image) -> tuple[int, int, int, int] | None:
    return image.getchannel("A").getbbox()


class LayerBuilder:
    """Resolves project resources and rasterises static text/overlay layers."""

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
    ) -> None:
        self.document = document
        self.project_id = project_id
        self.storage = storage
        self.config = config
        self.width = int(width)
        self.height = int(height)
        self.fps = max(1, int(fps))
        sequence = document.sequences[0]
        self.sequence = sequence
        self.scale_x = self.width / max(1, sequence.format.width)
        self.scale_y = self.height / max(1, sequence.format.height)
        self.assets: dict[str, EditingAsset] = {
            asset.id: asset for asset in document.assets.items
        }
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
        self.filter_cache: dict[str, list] = {}
        self._effect_specs: dict[str, dict] | None = None
        self._font_paths: list[Path] | None = None
        self._font_path_cache: dict[str, Path | None] = {}
        self._scaled_text_cache: dict[
            str, tuple[TextItem, TextVisualStyle, Path | None]
        ] = {}
        self._text_block_cache: dict[str, TextBlock] = {}
        self._overlay_base_cache: dict[str, Image.Image | None] = {}
        self.rasterizer = ResvgRasterizer(
            binary=(
                getattr(config, "resolved_resvg_bin", None)
                or getattr(config, "resvg_bin", "resvg")
            ),
            timeout=float(getattr(config, "resvg_timeout_seconds", 20.0)),
        )

    # --- Resource lookup ------------------------------------------------

    def asset_path(self, asset: EditingAsset | None) -> Path | None:
        return asset_file_path(self.storage, self.project_id, asset)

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

    def effect_spec_map(self) -> dict[str, dict]:
        if self._effect_specs is None:
            self._effect_specs = effect_specs()
        return self._effect_specs

    # --- Text -----------------------------------------------------------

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
        if font_id in self._font_path_cache:
            return self._font_path_cache[font_id]
        font = self.fonts.get(font_id)
        if font is None:
            self._font_path_cache[font_id] = None
            return None
        try:
            path = self.storage.resolve_project_relative_path(
                self.project_id, font.relative_path
            )
        except Exception:
            self._font_path_cache[font_id] = None
            return None
        resolved = path if path.is_file() else None
        self._font_path_cache[font_id] = resolved
        return resolved

    def scaled_text_resources(
        self, item: TextItem, style: TextVisualStyle
    ) -> tuple[TextItem, TextVisualStyle, Path | None]:
        cached = self._scaled_text_cache.get(item.id)
        if cached is not None:
            return cached
        font_path = self.font_path_for_style(style)
        sx, sy = self.scale_x, self.scale_y
        scaled_item = item.model_copy(deep=True)
        scaled_style = style.model_copy(deep=True)
        if abs(sx - 1.0) > 1e-9 or abs(sy - 1.0) > 1e-9:
            scaled_item.transform.x *= sx
            scaled_item.transform.y *= sy
            for prop, factor in (("x", sx), ("y", sy)):
                frames = scaled_item.transform.keyframes.get(prop)
                if frames:
                    for frame in frames:
                        frame.value *= factor
            scaled_style.font.size_px = max(
                1, int(round(scaled_style.font.size_px * sx))
            )
            scaled_style.stroke.width_px = max(
                0, int(round(scaled_style.stroke.width_px * sx))
            )
            scaled_style.background.padding_px = max(
                0, int(round(scaled_style.background.padding_px * sx))
            )
            scaled_style.shadow.blur_px *= sx
            scaled_style.shadow.offset_x_px *= sx
            scaled_style.shadow.offset_y_px *= sy
            if scaled_style.animation is not None:
                scaled_style.animation.distance_px = max(
                    0, int(round(scaled_style.animation.distance_px * sy))
                )
        resources = (scaled_item, scaled_style, font_path)
        self._scaled_text_cache[item.id] = resources
        return resources

    def text_block(
        self, item: TextItem
    ) -> tuple[TextBlock, TextItem, TextVisualStyle, Path | None] | None:
        style = self.text_style(item)
        if style is None:
            return None
        scaled_item, scaled_style, font_path = self.scaled_text_resources(
            item, style
        )
        block = self._text_block_cache.get(item.id)
        if block is None:
            rest_item = scaled_item.model_copy(deep=True)
            rest_style = scaled_style.model_copy(deep=True)
            rest_style.animation = None
            rest_item.transform.keyframes = {}
            block = render_text_block(
                rest_item,
                rest_style,
                self.width,
                self.height,
                font_path=font_path,
                default_font_path=self.default_font_path,
            )
            self._text_block_cache[item.id] = block
        return block, scaled_item, scaled_style, font_path

    # --- Overlays -------------------------------------------------------

    def _fit_overlay_image(self, image: Image.Image, fit: str) -> Image.Image:
        frame = Image.new("RGBA", (self.width, self.height), (0, 0, 0, 0))
        if fit == "original":
            scaled = image
            if (
                abs(self.scale_x - 1.0) > 0.001
                or abs(self.scale_y - 1.0) > 0.001
            ):
                scaled = image.resize(
                    (
                        max(1, int(round(image.width * self.scale_x))),
                        max(1, int(round(image.height * self.scale_y))),
                    ),
                    Image.Resampling.LANCZOS,
                )
            frame.alpha_composite(
                scaled,
                (
                    int(round((self.width - scaled.width) / 2)),
                    int(round((self.height - scaled.height) / 2)),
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

    def overlay_base_image(self, item: OverlayItem) -> Image.Image | None:
        if item.id in self._overlay_base_cache:
            cached = self._overlay_base_cache[item.id]
            return cached.copy() if cached is not None else None
        image: Image.Image | None = None
        if item.art_text is not None:
            template = self.assets.get(item.art_text.template_asset_id)
            path = self.asset_path(template)
            if path is None:
                self._overlay_base_cache[item.id] = None
                return None
            meta = template.text if template is not None else None
            slots = (
                meta.get("slots")
                if isinstance(meta, dict) and isinstance(meta.get("slots"), list)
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
                if isinstance(meta, dict) and isinstance(meta.get("fonts"), list)
                else []
            )
            family_map = {
                str(font.get("family")): str(font.get("project_font_family"))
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
            frame = Image.new("RGBA", (self.width, self.height), (0, 0, 0, 0))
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
            path = self.asset_path(asset)
            if path is None:
                self._overlay_base_cache[item.id] = None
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
        self._overlay_base_cache[item.id] = image
        return image.copy() if image is not None else None

    # --- Filter effects -------------------------------------------------

    def apply_overlay_filter_effects(
        self,
        item: OverlayItem,
        image: Image.Image,
        fx_dir: Path,
    ) -> Image.Image:
        chain = compile_filter_chain(
            item, self.filter_cache, specs=self.effect_spec_map()
        )
        if not chain:
            return image
        plan = build_ffmpeg_filter_plan(
            chain,
            pixel_scale=self.scale_x,
            directory=fx_dir,
            stem=item.id,
        )
        if not plan.filters:
            return image
        if not validate_ffmpeg_filter_plan(ffmpeg_bin(self.config), plan):
            raise RuntimeError("叠加层滤镜不受当前 FFmpeg 构建支持")
        stem = _safe_stem(item.id)
        source_path = fx_dir / f"overlay_base_{stem}.png"
        output_path = fx_dir / f"overlay_filtered_{stem}.png"
        image.save(source_path, format="PNG", compress_level=1)
        binary = ffmpeg_bin(self.config)
        cwd = str(plan.cwd) if plan.cwd is not None else None
        if plan.cwd is not None:
            binary = shutil.which(binary) or str(Path(binary).resolve())
        command = [
            binary,
            "-y",
            "-v",
            "error",
            "-i",
            str(source_path.resolve()),
            "-vf",
            ",".join(["format=rgba", *plan.filters]),
            "-frames:v",
            "1",
            "-update",
            "1",
            str(output_path.resolve()),
        ]
        completed = subprocess.run(
            command,
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        if completed.returncode != 0 or not output_path.is_file():
            tail = (completed.stderr or "").strip()[-1000:]
            raise RuntimeError(f"叠加层滤镜处理失败：{tail or completed.returncode}")
        with Image.open(output_path) as opened:
            return opened.convert("RGBA").copy()

    @staticmethod
    def centered_full_canvas(
        image: Image.Image, width: int, height: int
    ) -> Image.Image:
        frame = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        frame.alpha_composite(
            image,
            (
                int(round((width - image.width) / 2)),
                int(round((height - image.height) / 2)),
            ),
        )
        return frame
