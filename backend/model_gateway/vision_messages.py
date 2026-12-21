"""Helper to build interleaved text/image content arrays for vision batches."""

from __future__ import annotations

from typing import Any

from model_gateway.imaging import build_content as _build


def vision_messages(
    segments: list[tuple[str, Any]],
    *,
    max_edge_px: int = 0,
    max_bytes: int = 0,
) -> list[dict[str, Any]]:
    """Return a one-message conversation with labelled images inline.

    Example (mirrors visual._describe_frames_separate):
        vision_messages([("text", "帧 f1："), ("image", Path("a.jpg")), ...])
    """

    return [
        {
            "role": "user",
            "content": _build(segments, max_edge_px=max_edge_px, max_bytes=max_bytes),
        }
    ]


__all__ = ["vision_messages"]
