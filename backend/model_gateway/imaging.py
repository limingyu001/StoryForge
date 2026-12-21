"""Local image -> base64 data URI encoding (vision inputs).

The gateway always sends images as data URIs. Resizing uses Pillow when it is
available (FastAPI process) or OpenCV (analysis engine venv); neither is a hard
requirement, in which case the image is sent unchanged if it is within limits.
"""

from __future__ import annotations

import base64
import urllib.request
from pathlib import Path
from typing import Any

from model_gateway.errors import ModelCapabilityError

_MAGIC = (
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
)


def sniff_mime(data: bytes, fallback: str = "image/jpeg") -> str:
    for magic, mime in _MAGIC:
        if data.startswith(magic):
            return mime
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return fallback


def to_data_uri(data: bytes, mime: str | None = None) -> str:
    resolved = mime or sniff_mime(data)
    encoded = base64.b64encode(data).decode("ascii")
    return f"data:{resolved};base64,{encoded}"


def read_source(source: Any) -> bytes:
    """Read bytes from Path / str path / bytes / bytearray / data URI."""

    if isinstance(source, (bytes, bytearray)):
        return bytes(source)
    if isinstance(source, Path):
        return source.read_bytes()
    if isinstance(source, str):
        text = source.strip()
        if text.startswith("data:"):
            _, _, b64 = text.partition(",")
            return base64.b64decode(b64)
        if text.startswith("file://"):
            return Path(urllib.request.url2pathname(text[7:])).read_bytes()
        if text.startswith("http://") or text.startswith("https://"):
            with urllib.request.urlopen(text, timeout=30) as response:
                return response.read()
        return Path(text).read_bytes()
    raise ModelCapabilityError(f"不支持的图片输入类型：{type(source).__name__}")


def downsample(data: bytes, mime: str, max_edge: int, max_bytes: int) -> bytes:
    """Try to bring an image under the edge / byte limits. No-op when impossible."""

    if max_edge <= 0 and max_bytes <= 0:
        return data
    try:
        from PIL import Image  # type: ignore
        import io

        with Image.open(io.BytesIO(data)) as image:
            image = image.convert("RGB")
            longest = max(image.size)
            if max_edge > 0 and longest > max_edge:
                ratio = max_edge / longest
                image = image.resize(
                    (max(1, int(image.width * ratio)), max(1, int(image.height * ratio)))
                )
            for quality in (90, 85, 80, 70, 60, 50, 40):
                buffer = io.BytesIO()
                image.save(buffer, format="JPEG", quality=quality, optimize=True)
                candidate = buffer.getvalue()
                if max_bytes <= 0 or len(candidate) <= max_bytes:
                    return candidate
            return candidate
    except ImportError:
        pass
    except Exception:  # noqa: BLE001 - a broken image is reported by the caller
        return data
    try:
        import cv2  # type: ignore
        import numpy as np

        array = np.frombuffer(data, dtype=np.uint8)
        image = cv2.imdecode(array, cv2.IMREAD_COLOR)
        if image is None:
            return data
        height, width = image.shape[:2]
        longest = max(height, width)
        if max_edge > 0 and longest > max_edge:
            ratio = max_edge / longest
            image = cv2.resize(
                image, (max(1, int(width * ratio)), max(1, int(height * ratio)))
            )
        for quality in (90, 85, 80, 70, 60, 50, 40):
            ok, buffer = cv2.imencode(".jpg", image, [int(cv2.IMWRITE_JPEG_QUALITY), quality])
            if not ok:
                break
            candidate = buffer.tobytes()
            if max_bytes <= 0 or len(candidate) <= max_bytes:
                return candidate
        return candidate
    except ImportError:
        return data
    except Exception:  # noqa: BLE001
        return data


def build_content(
    segments: list[tuple[str, Any]],
    *,
    max_edge_px: int = 0,
    max_bytes: int = 0,
) -> list[dict[str, Any]]:
    """Build an interleaved content array from (kind, value) segments.

    kind is "text" (value: str) or "image" (value: Path/bytes/url). Business code
    uses this to label N frames in one batch without touching the HTTP shape.
    """

    content: list[dict[str, Any]] = []
    for kind, value in segments:
        if kind == "text":
            content.append({"type": "text", "text": str(value)})
        elif kind == "image":
            content.append(
                build_image_part(value, max_edge_px=max_edge_px, max_bytes=max_bytes)
            )
        else:
            raise ModelCapabilityError(f"未知的 content 段类型：{kind}")
    return content


def build_image_part(source: Any, *, max_edge_px: int, max_bytes: int) -> dict[str, Any]:
    """Return one OpenAI-style image content part for a local image."""

    data = read_source(source)
    mime = sniff_mime(data)
    if len(data) > max_bytes or max_edge_px > 0:
        resized = downsample(data, mime, max_edge_px, max_bytes)
        if resized is not data:
            data = resized
            mime = sniff_mime(data, "image/jpeg")
    if len(data) > max_bytes > 0:
        raise ModelCapabilityError(
            f"图片压缩后仍有 {len(data)} 字节，超过该模型 {max_bytes} 字节上限；"
            "请调小 model_frame_max_width 或 model_frame_jpeg_quality。"
        )
    return {"type": "image_url", "image_url": {"url": to_data_uri(data, mime)}}


__all__ = [
    "build_content",
    "build_image_part",
    "downsample",
    "read_source",
    "sniff_mime",
    "to_data_uri",
]
