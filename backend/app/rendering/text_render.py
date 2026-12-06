from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageColor, ImageDraw, ImageFilter, ImageFont

from app.editing.animation import evaluate_transform
from app.editing.schema import TextItem, TextStyle, TextVisualStyle

WINDOWS_FONTS = Path("C:/Windows/Fonts")
SYSTEM_FONT_DIRS = (
    WINDOWS_FONTS,
    Path("/usr/share/fonts/truetype/noto"),
    Path("/usr/share/fonts/opentype/noto"),
    Path("/usr/share/fonts/truetype/wqy"),
    Path("/usr/share/fonts/truetype/dejavu"),
    Path("/System/Library/Fonts"),
    Path("/Library/Fonts"),
)
FONT_FAMILIES: dict[str, tuple[str, str, str]] = {
    "Noto Sans SC": ("msyh.ttc", "msyhbd.ttc", "msyh.ttc"),
    "Microsoft YaHei": ("msyh.ttc", "msyhbd.ttc", "msyh.ttc"),
    "PingFang SC": ("msyh.ttc", "msyhbd.ttc", "msyh.ttc"),
    "Source Han Sans SC": ("msyh.ttc", "msyhbd.ttc", "msyh.ttc"),
    "SimSun": ("simsun.ttc", "simsun.ttc", "simsun.ttc"),
    "KaiTi": ("simkai.ttf", "simkai.ttf", "simkai.ttf"),
    "Arial": ("arial.ttf", "arialbd.ttf", "ariali.ttf"),
    "Georgia": ("georgia.ttf", "georgiab.ttf", "georgiai.ttf"),
    "Impact": ("impact.ttf", "impact.ttf", "impact.ttf"),
}
FALLBACK_FONTS = ("msyh.ttc", "arial.ttf", "DejaVuSans.ttf")
# CJK-capable fonts checked after the legacy family map. This keeps export
# usable on Linux deployments that do not have Windows fonts installed.
FALLBACK_FONT_PATHS = (
    WINDOWS_FONTS / "msyh.ttc",
    WINDOWS_FONTS / "simhei.ttf",
    WINDOWS_FONTS / "arial.ttf",
    Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
    Path("/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc"),
    Path("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc"),
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
    Path("/System/Library/Fonts/PingFang.ttc"),
)


@dataclass
class TextBlock:
    image: Image.Image
    width: int
    height: int


def _rgba(color: str, opacity: float) -> tuple[int, int, int, int]:
    try:
        red, green, blue = ImageColor.getrgb(color)[:3]
    except ValueError:
        red, green, blue = 255, 255, 255
    return red, green, blue, max(0, min(255, int(round(opacity * 255))))


def _load_font(
    path: Path | None, size_px: int
) -> ImageFont.FreeTypeFont | None:
    if path is None:
        return None
    try:
        if path.is_file():
            return ImageFont.truetype(str(path), size=max(8, int(size_px)))
    except OSError:
        return None
    return None


def resolve_font(
    family: str,
    size_px: int,
    weight: int,
    italic: bool,
    *,
    font_path: Path | None = None,
    default_font_path: Path | None = None,
) -> ImageFont.FreeTypeFont:
    """Resolve a usable font, preferring an explicit project font file.

    Order:
    1. explicit ``font_path`` (project font imported from the library);
    2. legacy family map (Windows names, also searched in common system dirs);
    3. configured default CJK font;
    4. common CJK fallbacks;
    5. Pillow's bundled default.
    """

    explicit = _load_font(font_path, size_px)
    if explicit is not None:
        return explicit

    candidates = FONT_FAMILIES.get(family, ())
    names: list[str] = []
    if italic:
        names.append(candidates[2] if len(candidates) > 2 else candidates[-1] if candidates else "")
    if weight >= 600:
        names.append(candidates[1] if len(candidates) > 1 else "")
    if candidates:
        names.append(candidates[0])
    names.extend(FALLBACK_FONTS)
    for name in names:
        if not name:
            continue
        for directory in SYSTEM_FONT_DIRS:
            loaded = _load_font(directory / name, size_px)
            if loaded is not None:
                return loaded
        loaded = _load_font(Path(name), size_px)
        if loaded is not None:
            return loaded

    configured = _load_font(default_font_path, size_px)
    if configured is not None:
        return configured
    for path in FALLBACK_FONT_PATHS:
        loaded = _load_font(path, size_px)
        if loaded is not None:
            return loaded
    return ImageFont.load_default()


def _wrap_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.FreeTypeFont,
    max_width: int,
) -> list[str]:
    lines: list[str] = []
    for paragraph in text.split("\n"):
        if not paragraph:
            lines.append("")
            continue
        current = ""
        for character in paragraph:
            candidate = current + character
            if current and draw.textlength(candidate, font=font) > max_width:
                lines.append(current)
                current = character
            else:
                current = candidate
        if current:
            lines.append(current)
    return lines or [""]


def render_text_block(
    item: TextItem,
    style: TextVisualStyle | TextStyle,
    frame_width: int,
    frame_height: int,
    *,
    font_path: Path | None = None,
    default_font_path: Path | None = None,
) -> TextBlock:
    font = resolve_font(
        style.font.family,
        style.font.size_px,
        style.font.weight,
        style.font.italic,
        font_path=font_path,
        default_font_path=default_font_path,
    )
    measure = ImageDraw.Draw(Image.new("RGBA", (8, 8)))
    max_width = max(32, int(frame_width * style.safe_area.width_pct / 100))
    lines = _wrap_text(measure, item.text.content, font, max_width)
    line_height = max(
        1, int(round(style.font.size_px * style.line_height))
    )
    widths = [int(measure.textlength(line, font=font)) for line in lines]
    text_width = max(widths, default=1)
    text_height = max(1, line_height * len(lines))
    padding = max(0, int(style.background.padding_px))
    stroke = max(0, int(style.stroke.width_px))
    shadow = style.shadow
    margin = int(abs(shadow.offset_x_px)) + int(abs(shadow.offset_y_px))
    blur_margin = int(shadow.blur_px * 2)
    extra = padding + stroke + margin + blur_margin + 2
    block_width = text_width + extra * 2
    block_height = text_height + extra * 2
    image = Image.new("RGBA", (block_width, block_height), (0, 0, 0, 0))

    text_x = extra
    text_y = extra

    if style.background.opacity > 0 and padding > 0:
        draw = ImageDraw.Draw(image)
        draw.rounded_rectangle(
            (
                extra - padding,
                extra - padding,
                extra + text_width + padding,
                extra + text_height + padding,
            ),
            radius=max(0, padding // 2),
            fill=_rgba(style.background.color, style.background.opacity),
        )

    if shadow.opacity > 0:
        shadow_layer = Image.new("RGBA", image.size, (0, 0, 0, 0))
        shadow_draw = ImageDraw.Draw(shadow_layer)
        color = _rgba(shadow.color, shadow.opacity)
        for index, line in enumerate(lines):
            line_width = widths[index]
            if style.alignment == "left":
                x = text_x
            elif style.alignment == "right":
                x = text_x + text_width - line_width
            else:
                x = text_x + (text_width - line_width) / 2
            shadow_draw.text(
                (
                    x + shadow.offset_x_px,
                    text_y + index * line_height + shadow.offset_y_px,
                ),
                line,
                font=font,
                fill=color,
                stroke_width=stroke,
                stroke_fill=color,
            )
        if shadow.blur_px > 0:
            shadow_layer = shadow_layer.filter(
                ImageFilter.GaussianBlur(float(shadow.blur_px))
            )
        image = Image.alpha_composite(image, shadow_layer)

    draw = ImageDraw.Draw(image)
    fill = _rgba(style.fill.color, style.fill.opacity)
    stroke_fill = _rgba(style.stroke.color, style.stroke.opacity)
    for index, line in enumerate(lines):
        line_width = widths[index]
        if style.alignment == "left":
            x = text_x
        elif style.alignment == "right":
            x = text_x + text_width - line_width
        else:
            x = text_x + (text_width - line_width) / 2
        draw.text(
            (x, text_y + index * line_height),
            line,
            font=font,
            fill=fill,
            stroke_width=stroke,
            stroke_fill=stroke_fill if stroke > 0 else None,
        )
    return TextBlock(image=image, width=block_width, height=block_height)


def render_text_layer(
    item: TextItem,
    style: TextVisualStyle | TextStyle,
    frame_width: int,
    frame_height: int,
    local_ms: float,
    block: TextBlock | None = None,
    *,
    font_path: Path | None = None,
    default_font_path: Path | None = None,
) -> Image.Image:
    block = block or render_text_block(
        item,
        style,
        frame_width,
        frame_height,
        font_path=font_path,
        default_font_path=default_font_path,
    )
    values = evaluate_transform(item.transform, local_ms)
    image = block.image
    if values["scale"] != 1.0:
        image = image.resize(
            (
                max(1, int(image.width * values["scale"])),
                max(1, int(image.height * values["scale"])),
            ),
            Image.Resampling.LANCZOS,
        )
    if abs(values["rotation"]) > 0.01:
        image = image.rotate(
            values["rotation"], resample=Image.Resampling.BICUBIC, expand=True
        )
    if values["opacity"] < 1.0:
        alpha = image.getchannel("A").point(
            lambda value: int(value * values["opacity"])
        )
        image = image.copy()
        image.putalpha(alpha)

    anchor_x = style.position.x_pct / 100 * frame_width
    anchor_y = style.position.y_pct / 100 * frame_height
    if style.position.anchor == "left":
        left = anchor_x
    elif style.position.anchor == "right":
        left = anchor_x - image.width
    else:
        left = anchor_x - image.width / 2
    top = anchor_y - image.height / 2
    left += values["x"]
    top += values["y"]
    canvas = Image.new("RGBA", (frame_width, frame_height), (0, 0, 0, 0))
    canvas.alpha_composite(image, (int(round(left)), int(round(top))))
    return canvas