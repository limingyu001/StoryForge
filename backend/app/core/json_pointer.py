"""Minimal RFC 6901 JSON Pointer support.

Chunk references such as ``/dimensions/visual/segments/0/frames/2`` point into
the stored ``analysis_detail.json`` payload. The retrieval layer never reads
files from disk; it resolves references against the JSONB document.
"""

from __future__ import annotations

from typing import Any


class JsonPointerError(ValueError):
    """Raised when a pointer is malformed or does not resolve."""


def parse_pointer(pointer: str) -> list[str]:
    if not isinstance(pointer, str):
        raise JsonPointerError("JSON Pointer 必须是字符串")
    if pointer == "":
        return []
    if not pointer.startswith("/"):
        raise JsonPointerError(f"JSON Pointer 必须以 / 开头：{pointer}")
    return [
        token.replace("~1", "/").replace("~0", "~")
        for token in pointer[1:].split("/")
    ]


def resolve(payload: Any, pointer: str) -> Any:
    current = payload
    for token in parse_pointer(pointer):
        if isinstance(current, dict):
            if token not in current:
                raise JsonPointerError(f"JSON Pointer 无法解析：{pointer}")
            current = current[token]
            continue
        if isinstance(current, list):
            if not token.isdigit():
                raise JsonPointerError(f"数组下标无效：{pointer}")
            index = int(token)
            if index >= len(current):
                raise JsonPointerError(f"数组下标越界：{pointer}")
            current = current[index]
            continue
        raise JsonPointerError(f"JSON Pointer 无法解析：{pointer}")
    return current


def resolves(payload: Any, pointer: str) -> bool:
    try:
        resolve(payload, pointer)
    except JsonPointerError:
        return False
    return True