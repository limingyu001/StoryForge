from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse

from app.api.deps import get_asset_catalog, get_asset_library_client
from app.asset_library.catalog import AssetCatalog
from app.asset_library.client import AssetLibraryClient
from app.asset_library.installs import InstallRegistry
from app.asset_library.schemas import (
    LibraryAssetCard,
    LibraryRefreshResult,
    LibrarySearchResult,
    LibraryTypesResult,
)
from app.core.config import get_settings

router = APIRouter(prefix="/asset-library", tags=["asset-library"])


@router.get("/types", response_model=LibraryTypesResult)
def list_asset_types(
    refresh: bool = Query(default=False),
    catalog: AssetCatalog = Depends(get_asset_catalog),
) -> LibraryTypesResult:
    return catalog.get_types(refresh=refresh)


@router.get("/assets", response_model=LibrarySearchResult)
def search_assets(
    type: str | None = Query(default=None, max_length=40),
    kind: str | None = Query(default=None, max_length=20),
    q: str | None = Query(default=None, max_length=200),
    tag: str | None = Query(default=None, max_length=80),
    format: str | None = Query(default=None, max_length=20),
    category: str | None = Query(default=None, max_length=80),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    refresh: bool = Query(default=False),
    catalog: AssetCatalog = Depends(get_asset_catalog),
) -> LibrarySearchResult:
    return catalog.search(
        asset_type=type,
        kind=kind,
        q=q,
        tag=tag,
        format=format,
        category=category,
        page=page,
        page_size=page_size,
        refresh=refresh,
    )


@router.get("/assets/{asset_id}", response_model=LibraryAssetCard)
def get_asset(
    asset_id: str,
    catalog: AssetCatalog = Depends(get_asset_catalog),
) -> LibraryAssetCard:
    return catalog.get_card(asset_id)


@router.get("/assets/{asset_id}/content")
def stream_asset_content(
    asset_id: str,
    request: Request,
    client: AssetLibraryClient = Depends(get_asset_library_client),
) -> StreamingResponse:
    range_header = request.headers.get("range")
    status_code, headers, iterator = client.open_content(
        asset_id, range_header
    )
    media_type = headers.get("content-type", "application/octet-stream")
    response_headers = {
        key: value
        for key, value in headers.items()
        if key != "content-type"
    }
    response_headers["Cache-Control"] = "private, max-age=60"
    return StreamingResponse(
        iterator,
        status_code=status_code,
        media_type=media_type,
        headers=response_headers,
    )


@router.post("/refresh", response_model=LibraryRefreshResult)
def refresh_asset_library(
    catalog: AssetCatalog = Depends(get_asset_catalog),
) -> LibraryRefreshResult:
    return LibraryRefreshResult(**catalog.refresh())


@router.get("/installs")
def list_installed_effects() -> dict:
    settings = get_settings()
    return InstallRegistry(settings.asset_library_dir).summary()