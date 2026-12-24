"""Asset library settings API: read, save and test connection.

The panel never receives a raw Agent Key: GET returns only its masked hint,
PUT accepts a new key / clear_agent_key and never echoes it back. The test
endpoint only probes the saved server-side config and never accepts a key or
base URL from the browser.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status

from app.api.deps import (
    clear_asset_library_caches,
    get_asset_library_client,
    get_model_settings_store,
)
from app.asset_library.client import AssetLibraryClient
from app.asset_library.settings import (
    validate_asset_library_base_url,
    validate_asset_library_host_header,
)
from app.schemas.asset_library_settings import (
    AssetLibraryAgentKeySettingsRead,
    AssetLibraryBaseUrlSettingsRead,
    AssetLibrarySettingsRead,
    AssetLibrarySettingsUpdate,
    AssetLibraryTestResult,
)
from model_gateway import mask_key

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/settings/asset-library", tags=["settings"])


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _source(value: str | None) -> str:
    text = str(value or "").strip()
    return text if text in {"none", "env_migration", "settings"} else "none"


def _to_dto(store) -> AssetLibrarySettingsRead:
    data = store.snapshot().asset_library()
    base_url = str(data.get("base_url") or "")
    agent_key = str(data.get("agent_key") or "")
    sources = data.get("sources") if isinstance(data.get("sources"), dict) else {}
    return AssetLibrarySettingsRead(
        base_url=AssetLibraryBaseUrlSettingsRead(
            configured=bool(base_url),
            value=base_url,
            source=_source(sources.get("base_url")) if base_url else "none",
        ),
        agent_key=AssetLibraryAgentKeySettingsRead(
            configured=bool(agent_key),
            masked=mask_key(agent_key),
            source=_source(sources.get("agent_key")) if agent_key else "none",
        ),
        verify_tls=data.get("verify_tls") is not False,
        host_header=str(data.get("host_header") or ""),
        legacy_migrated_at=data.get("migrated_at"),
        updated_at=data.get("updated_at"),
        apply_mode="hot",
        restart_required=False,
    )


@router.get(
    "",
    response_model=AssetLibrarySettingsRead,
    summary="读取在线素材库地址与 AI Agent Key（脱敏）",
)
def read_asset_library_settings() -> AssetLibrarySettingsRead:
    return _to_dto(get_model_settings_store())


@router.put(
    "",
    response_model=AssetLibrarySettingsRead,
    summary="保存在线素材库地址与 AI Agent Key（热生效）",
)
def update_asset_library_settings(
    payload: AssetLibrarySettingsUpdate,
) -> AssetLibrarySettingsRead:
    store = get_model_settings_store()
    current = store.snapshot().asset_library()
    base_url = str(current.get("base_url") or "")
    agent_key = str(current.get("agent_key") or "")
    verify_tls = current.get("verify_tls") is not False
    host_header = str(current.get("host_header") or "")
    sources = dict(current.get("sources") or {})
    if not sources.get("base_url"):
        sources["base_url"] = "settings" if base_url else "none"
    if not sources.get("agent_key"):
        sources["agent_key"] = "settings" if agent_key else "none"

    if payload.base_url is not None:
        raw_base = payload.base_url.strip()
        if not raw_base:
            base_url = ""
            sources["base_url"] = "none"
        else:
            try:
                base_url = validate_asset_library_base_url(raw_base)
            except ValueError as exc:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=str(exc),
                ) from exc
            sources["base_url"] = "settings"

    if payload.clear_agent_key:
        agent_key = ""
        sources["agent_key"] = "none"
    elif payload.agent_key is not None:
        raw_key = payload.agent_key.strip()
        if not raw_key:
            agent_key = ""
            sources["agent_key"] = "none"
        else:
            if any(ord(char) < 0x20 or ord(char) == 0x7F for char in raw_key):
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="Agent Key 不能包含换行或控制字符",
                )
            agent_key = raw_key
            sources["agent_key"] = "settings"

    if payload.verify_tls is not None:
        verify_tls = bool(payload.verify_tls)

    if payload.host_header is not None:
        try:
            host_header = validate_asset_library_host_header(payload.host_header)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc

    store.save_asset_library(
        {
            "base_url": base_url,
            "agent_key": agent_key,
            "verify_tls": verify_tls,
            "host_header": host_header,
            "sources": sources,
            "migrated_at": current.get("migrated_at"),
            "updated_at": _now_iso(),
        }
    )
    clear_asset_library_caches()
    logger.info(
        "asset library settings saved (base_url_configured=%s, agent_key_configured=%s)",
        bool(base_url),
        bool(agent_key),
    )
    return _to_dto(store)


def _ensure_store_ready() -> None:
    try:
        from model_gateway import get_store

        get_store()
    except RuntimeError:
        get_model_settings_store()


@router.post(
    "/test",
    response_model=AssetLibraryTestResult,
    summary="测试已保存的在线素材库连接（不写缓存）",
)
def test_asset_library_connection(
    client: AssetLibraryClient = Depends(get_asset_library_client),
) -> AssetLibraryTestResult:
    _ensure_store_ready()
    return AssetLibraryTestResult(**client.test_connection())


__all__ = ["router"]
