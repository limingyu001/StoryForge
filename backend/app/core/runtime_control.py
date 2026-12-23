"""Process control hooks shared between desktop_entry.py and API routes."""
from __future__ import annotations
from collections.abc import Callable

_shutdown_callback: Callable[[], None] | None = None


def set_shutdown_callback(callback: Callable[[], None] | None) -> None:
    global _shutdown_callback
    _shutdown_callback = callback


def request_shutdown() -> bool:
    callback = _shutdown_callback
    if callback is None:
        return False
    callback()
    return True
