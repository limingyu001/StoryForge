import logging
import os
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.deps import get_storage_service
from app.core.config import get_settings
from app.db.session import get_db
from app.storage.local import LocalStorageService

logger = logging.getLogger(__name__)
router = APIRouter(tags=["system"])


class HealthResponse(BaseModel):
    status: Literal["ok", "degraded"]
    service: str
    version: str
    database: Literal["ok", "error"]
    storage: Literal["ok", "error"]
    image_analysis_enabled: bool = False


@router.get("/health", response_model=HealthResponse)
def health_check(
    db: Session = Depends(get_db),
    storage: LocalStorageService = Depends(get_storage_service),
) -> HealthResponse:
    settings = get_settings()
    database_status: Literal["ok", "error"] = "ok"
    storage_status: Literal["ok", "error"] = "ok"

    try:
        db.execute(text("SELECT 1"))
    except SQLAlchemyError:
        logger.exception("Health check: database connection failed")
        database_status = "error"

    try:
        storage.ensure_root()
        if not os.access(storage.root, os.W_OK):
            raise OSError("Storage root is not writable")
    except OSError:
        logger.exception("Health check: storage is unavailable")
        storage_status = "error"

    overall = "ok" if database_status == "ok" and storage_status == "ok" else "degraded"
    return HealthResponse(
        status=overall,
        service=settings.app_name,
        version=settings.app_version,
        database=database_status,
        storage=storage_status,
        image_analysis_enabled=settings.enable_image_analysis,
    )