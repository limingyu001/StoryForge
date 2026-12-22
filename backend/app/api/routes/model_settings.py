"""Model settings API: read, save and probe the six model purposes.

The panel never receives a raw API key: GET returns only a masked hint, PUT
accepts a new key (or clear_api_key) and never echoes it back.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel

from app.api.deps import get_model_gateway, get_model_settings_store
from app.schemas.model_settings import (
    ModelProbeRead,
    ModelSettingsRead,
    ModelSettingsUpdate,
    PurposeModelSettingsRead,
    PurposeSettingsTest,
)
from model_gateway import catalog, describe_all, describe_purpose, validate_entry
from model_gateway.purposes import PURPOSE_DESCRIPTIONS, normalize_purpose
from model_gateway.resolve import resolve

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/settings/models", tags=["settings"])


class ModelCatalogRead(BaseModel):
    providers: list[dict]
    unknown_capability: dict
    embedding_dim_locked: int


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _read_payload(store) -> ModelSettingsRead:
    payload = describe_all(store)
    for item in payload["purposes"]:
        item["description"] = PURPOSE_DESCRIPTIONS.get(item["purpose"], "")
    return ModelSettingsRead(**payload)


@router.get("", response_model=ModelSettingsRead, summary="读取六个模型用途的当前配置（脱敏）")
def read_model_settings() -> ModelSettingsRead:
    return _read_payload(get_model_settings_store())


@router.get("/catalog", response_model=ModelCatalogRead, summary="厂商预设与已知模型目录")
def read_model_catalog() -> ModelCatalogRead:
    payload = catalog.catalog_payload()
    return ModelCatalogRead(
        providers=payload["providers"],
        unknown_capability=payload["unknown_capability"],
        embedding_dim_locked=payload["embedding_dim_locked"],
    )


@router.put("", response_model=ModelSettingsRead, summary="保存模型配置")
def update_model_settings(payload: ModelSettingsUpdate) -> ModelSettingsRead:
    store = get_model_settings_store()
    errors: list[str] = []
    prepared: list[tuple[str, dict]] = []
    for item in payload.purposes:
        try:
            name = normalize_purpose(item.purpose)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
        current = store.purpose(name)
        entry = dict(current)
        if item.provider is not None:
            entry["provider"] = item.provider.strip().lower()
        if item.protocol is not None:
            entry["protocol"] = item.protocol.strip().lower()
        if item.base_url is not None:
            entry["base_url"] = item.base_url.strip().rstrip("/")
        if item.model is not None:
            entry["model"] = item.model.strip()
        if item.custom_model is not None:
            entry["custom_model"] = bool(item.custom_model)
        if item.params is not None:
            merged = dict(current.get("params") or {})
            for key, value in item.params.items():
                if value is None:
                    merged.pop(key, None)
                else:
                    merged[key] = value
            entry["params"] = merged
        if item.capability_overrides is not None:
            entry["capability_overrides"] = item.capability_overrides or None
        if item.clear_api_key:
            entry["api_key"] = ""
        elif item.api_key is not None and item.api_key.strip():
            entry["api_key"] = item.api_key.strip()
        errors.extend(f"{name}: {message}" for message in validate_entry(name, entry))
        entry["updated_at"] = _now_iso()
        entry["source"] = "settings"
        prepared.append((name, entry))
    if errors:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="；".join(errors),
        )
    store.replace_purposes(dict(prepared))
    gateway = get_model_gateway()
    gateway.clear_runtime_state()
    logger.info(
        "model settings saved for purposes: %s", ", ".join(name for name, _ in prepared)
    )
    return _read_payload(store)


@router.post("/test", response_model=ModelProbeRead, summary="测试连接（不落盘）")
def test_model_connection(payload: PurposeSettingsTest) -> ModelProbeRead:
    try:
        name = normalize_purpose(payload.purpose)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    draft = {
        "provider": payload.provider,
        "protocol": payload.protocol,
        "base_url": payload.base_url,
        "model": payload.model,
        "params": payload.params or {},
        "capability_overrides": payload.capability_overrides,
    }
    if payload.api_key and payload.api_key.strip():
        draft["api_key"] = payload.api_key.strip()
    gateway = get_model_gateway()
    probe = gateway.test_connection(name, draft)
    return ModelProbeRead(**probe.to_dict())


__all__ = ["router"]
