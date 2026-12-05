from __future__ import annotations

from io import BytesIO

from PIL import Image, ImageOps, UnidentifiedImageError

MAX_COVER_SOURCE_EDGE = 4096


class CoverImageError(ValueError):
    pass


def normalize_cover_upload(data: bytes) -> bytes:
    """Validate an uploaded image and return a normalised JPEG."""
    if not data:
        raise CoverImageError("封面图片为空")
    try:
        with Image.open(BytesIO(data)) as opened:
            opened.load()
            if opened.width < 16 or opened.height < 16:
                raise CoverImageError("封面图片尺寸太小")
            if opened.width > MAX_COVER_SOURCE_EDGE or opened.height > MAX_COVER_SOURCE_EDGE:
                opened.thumbnail(
                    (MAX_COVER_SOURCE_EDGE, MAX_COVER_SOURCE_EDGE),
                    Image.Resampling.LANCZOS,
                )
            rgba = opened.convert("RGBA")
    except CoverImageError:
        raise
    except (
        UnidentifiedImageError,
        Image.DecompressionBombError,
        OSError,
        ValueError,
    ) as exc:
        raise CoverImageError("无法识别封面图片，请使用 JPG、PNG 或 WebP") from exc

    background = Image.new("RGBA", rgba.size, (0, 0, 0, 255))
    flattened = Image.alpha_composite(background, rgba).convert("RGB")
    output = BytesIO()
    flattened.save(output, format="JPEG", quality=92, optimize=True)
    return output.getvalue()


def fit_cover(path, width: int, height: int) -> Image.Image:
    with Image.open(path) as opened:
        opened.load()
        return ImageOps.fit(
            opened.convert("RGB"),
            (max(1, width), max(1, height)),
            method=Image.Resampling.LANCZOS,
        ).copy()