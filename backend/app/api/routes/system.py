"""Data directory settings API (shared app-config.json contract with Electron)."""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field

from app.core import paths
from app.core.config import get_settings

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/system", tags=["system"])


class DataDirState(BaseModel):
    current: str
    default: str
    configured: str | None = None
    pending: str | None = None
    source: Literal["env", "config", "default"]
    env_override: bool = False
    restart_required: bool = False
    app_home: str
    app_config_file: str
    message: str = ""


class DataDirUpdate(BaseModel):
    data_dir: str = Field(min_length=1, max_length=4096)


def _configured_data_dir() -> Path | None:
    raw = paths.read_app_config().get("data_dir")
    if isinstance(raw, str) and raw.strip():
        candidate = Path(raw.strip()).expanduser()
        if candidate.is_absolute():
            return candidate.resolve()
    return None


def _state(message: str = "") -> DataDirState:
    settings = get_settings()
    current = Path(settings.data_dir).expanduser().resolve()
    default = paths.default_data_dir().resolve()
    configured = _configured_data_dir()
    env_override = bool(os.environ.get("STORYFORGE_DATA_DIR", "").strip())
    source: Literal["env", "config", "default"] = (
        "env" if env_override else ("config" if configured is not None else "default")
    )
    restart_required = configured is not None and configured != current
    if not message:
        if restart_required:
            message = "已保存新的数据目录，重启后生效（不会自动迁移现有数据）"
        elif source == "default":
            message = "当前使用默认数据目录"
        elif source == "config":
            message = "当前使用已记住的数据目录"
        else:
            message = "当前数据目录由启动环境变量指定"
    return DataDirState(
        current=str(current),
        default=str(default),
        configured=str(configured) if configured is not None else None,
        pending=str(configured) if configured is not None else None,
        source=source,
        env_override=env_override,
        restart_required=restart_required,
        app_home=str(Path(settings.app_home).resolve()),
        app_config_file=str(paths.default_app_config_path()),
        message=message,
    )


@router.get("/data-dir", response_model=DataDirState, summary="读取当前数据目录与记住的选择")
def read_data_dir() -> DataDirState:
    return _state()


@router.put("/data-dir", response_model=DataDirState, summary="保存数据目录选择（重启生效）")
def update_data_dir(payload: DataDirUpdate) -> DataDirState:
    settings = get_settings()
    try:
        validated = paths.validate_data_dir_candidate(
            payload.data_dir, app_home=Path(settings.app_home)
        )
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(error)
        ) from error
    paths.write_app_config({"data_dir": str(validated)})
    logger.info("Data directory preference saved: %s (restart required)", validated)
    if validated == Path(settings.data_dir).resolve():
        return _state("已保存，该目录即当前使用的数据目录")
    return _state("已保存数据目录，重启后生效；不会自动迁移现有数据")


@router.post("/shutdown", summary="请求桌面后端优雅退出（仅桌面入口可用）")
def shutdown_backend() -> dict[str, str]:
    from app.core import runtime_control

    if not runtime_control.request_shutdown():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="当前后端不是由桌面入口启动，无法优雅关闭",
        )
    return {"status": "shutting_down"}


__all__ = ["router"]
