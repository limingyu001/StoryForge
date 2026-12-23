"""Process-wide wiring for the unified model gateway (FastAPI process).

Keeps the shared httpx client, binds the settings store to
Settings.model_settings_file and runs the one-time legacy migration. Workers
that migrate existing call sites only need get_model_gateway() from
app.api.deps (or this module).
"""

from __future__ import annotations

import logging
import threading

import certifi
import httpx

from app.core.config import Settings, get_settings
from model_gateway import (
    Gateway,
    HttpxTransport,
    ModelSettingsStore,
    configure_gateway,
    configure_store,
    get_gateway,
    migrate_legacy_model_settings,
)

logger = logging.getLogger(__name__)

_CLIENT_LOCK = threading.Lock()
_SHARED_CLIENT: httpx.Client | None = None
_SETUP_LOCK = threading.Lock()
_SETUP_DONE = False


def shared_httpx_client() -> httpx.Client:
    """One HTTP client for all model calls.

    Creating an httpx.Client per call is expensive on Windows (proxy discovery
    and the system certificate store can stall). Use the bundled CA file, skip
    environment proxies and reuse the connection pool.
    """

    global _SHARED_CLIENT
    with _CLIENT_LOCK:
        if _SHARED_CLIENT is None:
            _SHARED_CLIENT = httpx.Client(
                verify=certifi.where(),
                trust_env=False,
                timeout=httpx.Timeout(120.0, connect=10.0),
                limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
            )
        return _SHARED_CLIENT


def run_legacy_migration(settings: Settings, store: ModelSettingsStore) -> bool:
    """Migrate .env / api_keys.json / config.json once, if the file is absent."""

    return migrate_legacy_model_settings(
        store,
        settings=settings,
        api_keys_file=settings.analysis_api_keys_file,
        engine_config_file=settings.analysis_config,
    )


def ensure_model_gateway(settings: Settings | None = None) -> Gateway:
    """Configure the store + gateway once; never copy developer keys.

    A missing model_settings.json in a fresh data directory is initialised with
    the default schema-v2 template (preset base URLs/models, empty API keys).
    The legacy .env / api_keys.json migration is only run explicitly by the
    legacy-data import flow, never automatically on startup.
    """

    global _SETUP_DONE
    settings = settings or get_settings()
    with _SETUP_LOCK:
        if _SETUP_DONE:
            return get_gateway()
        store = configure_store(settings.model_settings_file)
        created = False
        if not store.exists():
            try:
                from model_gateway.legacy_migrate import build_default_settings

                store.write_atomic(build_default_settings())
                created = True
            except Exception:  # noqa: BLE001 - never block startup on defaults
                logger.exception("Could not create default model settings")
        configure_gateway(Gateway(store=store, transport=HttpxTransport(shared_httpx_client())))
        _SETUP_DONE = True
        if created:
            logger.info(
                "Default model settings created at %s (no API keys configured)",
                store.path,
            )
        elif not store.exists():
            logger.warning(
                "Model settings file %s does not exist; model calls will report "
                "MODEL_NOT_CONFIGURED until it is created in the settings panel",
                store.path,
            )
        return get_gateway()


def reset_model_gateway_for_tests() -> None:
    """Test helper: forget the binding so a fresh temp file can be configured."""

    global _SETUP_DONE
    with _SETUP_LOCK:
        _SETUP_DONE = False


def invalidate_model_clients() -> None:
    """Drop cached clients after model settings change."""

    try:
        get_gateway().clear_runtime_state()
    except Exception:  # noqa: BLE001
        logger.debug("No gateway to invalidate", exc_info=True)


__all__ = [
    "ensure_model_gateway",
    "invalidate_model_clients",
    "reset_model_gateway_for_tests",
    "run_legacy_migration",
    "shared_httpx_client",
]
