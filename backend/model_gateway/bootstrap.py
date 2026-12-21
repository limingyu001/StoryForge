"""Small bootstrap helper so both processes configure the gateway the same way.

FastAPI wires the shared httpx client in app/core/model_gateway_runtime.py.
The analysis engine (a subprocess) calls bootstrap_gateway(path) from main.py.
"""

from __future__ import annotations

from pathlib import Path

from model_gateway.gateway import Gateway, configure_gateway, get_gateway
from model_gateway.settings_store import ModelSettingsStore, configure_store
from model_gateway.transport import RequestsTransport, Transport


def bootstrap_gateway(path: Path | str, transport: Transport | None = None) -> Gateway:
    """Bind the process-wide store to path and return a ready Gateway."""

    store = configure_store(Path(path))
    if transport is None:
        try:
            transport = RequestsTransport()
        except Exception:  # noqa: BLE001
            from model_gateway.transport import StdlibTransport

            transport = StdlibTransport()
    gateway = Gateway(store=store, transport=transport)
    return configure_gateway(gateway)


def current_gateway() -> Gateway:
    return get_gateway()


def bootstrap_store(path: Path | str) -> ModelSettingsStore:
    return configure_store(Path(path))


__all__ = ["bootstrap_gateway", "bootstrap_store", "current_gateway"]
