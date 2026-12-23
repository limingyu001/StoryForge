"""Cross-platform relative path normalisation at project.json boundaries.

Project files must stay portable: relative paths use "/" separators, never
Windows absolute paths or parent-directory escapes. EditingDocument's schema
is unchanged; only the two path-bearing fields are normalised in place when a
document is read from or written to editing/project.json.
"""

from __future__ import annotations

import re

from app.core.exceptions import EditingValidationError
from app.editing.schema import EditingDocument

_DRIVE_PREFIX = re.compile(r"^[A-Za-z]:")


def normalize_relative_path(value: str | None) -> str | None:
    if value is None:
        return None
    text = str(value).strip().replace("\\", "/")
    if not text:
        return text
    if text.startswith("/") or text.startswith("//") or _DRIVE_PREFIX.match(text):
        raise EditingValidationError([f"项目文件不能写入绝对路径：{value}"])
    parts = [part for part in text.split("/") if part not in ("", ".")]
    if ".." in parts:
        raise EditingValidationError([f"项目文件不能写入上级目录路径：{value}"])
    return "/".join(parts) if parts else text


def normalize_document_paths(document: EditingDocument) -> EditingDocument:
    for asset in document.assets.items:
        normalized = normalize_relative_path(asset.source.relative_path)
        if normalized != asset.source.relative_path:
            asset.source.relative_path = normalized
    for font in document.fonts:
        normalized = normalize_relative_path(font.relative_path)
        if normalized != font.relative_path:
            font.relative_path = normalized
    return document


__all__ = ["normalize_relative_path", "normalize_document_paths"]
