from __future__ import annotations

import hashlib
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.api.deps import (
    get_asset_catalog,
    get_asset_library_client,
    get_editing_service,
    get_project_service,
)
from app.asset_library.catalog import AssetCatalog
from app.asset_library.client import AssetLibraryClient
from app.asset_library.installs import InstallRegistry
from app.asset_library.index_store import AssetRecord
from app.asset_library.retrieval import decode_cursor, encode_cursor
from app.asset_library.schemas import (
    LibraryAssetCard,
    LibraryBrowseResult,
    LibraryHybridSearchResult,
    LibraryRefreshResult,
    LibrarySearchResult,
    LibraryTypesResult,
)
from app.core.config import get_settings
from app.db.session import get_db
from app.editing.service import EditingService
from app.services.project_service import ProjectService

router = APIRouter(prefix="/asset-library", tags=["asset-library"])

_SEARCH_FILTER_KEYS = (
    "genre",
    "mood",
    "bpm",
    "bpm_min",
    "bpm_max",
    "duration_min_ms",
    "duration_max_ms",
    "category",
    "family",
    "style",
)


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


def _project_flags(
    db: Session,
    project_id: str | None,
    catalog: AssetCatalog,
    project_service: ProjectService,
    editing_service: EditingService,
) -> tuple[set[str], set[str]]:
    installed_ids: set[str] = set()
    try:
        settings = get_settings()
        installs = InstallRegistry(settings.asset_library_dir).summary()
        for group in ("filters", "transitions"):
            for record in (installs.get(group) or {}).values():
                if isinstance(record, dict) and record.get("library_asset_id"):
                    installed_ids.add(str(record["library_asset_id"]))
    except Exception:
        installed_ids = set()
    imported_ids: set[str] = set()
    if not project_id:
        return imported_ids, installed_ids
    try:
        imported_ids |= catalog.store.project_used_ids(project_id)
    except Exception:
        pass
    try:
        project = project_service.get_project(db, project_id)
        document = editing_service.ensure_document(db, project).document
        for asset in getattr(getattr(document, "assets", None), "items", []) or []:
            library = getattr(getattr(asset, "source", None), "library", None)
            asset_id = getattr(library, "asset_id", None) if library is not None else None
            if asset_id:
                imported_ids.add(str(asset_id))
        for font in getattr(document, "fonts", []) or []:
            library = getattr(font, "library", None)
            asset_id = getattr(library, "asset_id", None) if library is not None else None
            if asset_id:
                imported_ids.add(str(asset_id))
    except Exception:
        pass
    return imported_ids, installed_ids


def _page_card(
    record: AssetRecord,
    *,
    catalog: AssetCatalog,
    imported: bool,
    installed: bool,
    description: str | None = None,
    recall_reason: str | None = None,
) -> LibraryAssetCard:
    structured = dict(record.structured or {})
    extra = record.extra or {}
    raw = record.raw or {}
    api_prefix = str(getattr(catalog.settings, "api_prefix", "/api")).rstrip("/")
    preview_url = f"{api_prefix}/asset-library/assets/{record.id}/content"
    license_value = (
        structured.get("license")
        or extra.get("license")
        or raw.get("license")
    )
    attribution_value = (
        structured.get("attribution")
        or extra.get("attribution")
        or raw.get("attribution")
    )
    family_value = structured.get("family") or extra.get("family")
    duration_ms = record.duration_ms
    if duration_ms is None:
        candidate = structured.get("duration_ms")
        if isinstance(candidate, (int, float)) and not isinstance(candidate, bool):
            duration_ms = int(candidate)
    return LibraryAssetCard(
        id=record.id,
        type=record.type,
        kind=record.kind,
        name=record.name,
        description=description if description is not None else record.description,
        tags=list(record.tags or []),
        format=record.format,
        mime_type=record.mime_type,
        size=record.size,
        duration_ms=duration_ms,
        family=str(family_value) if family_value else None,
        manifest_id=record.manifest_id,
        license=str(license_value) if license_value else None,
        attribution=str(attribution_value) if attribution_value else None,
        structured=structured,
        recall_reason=recall_reason,
        imported=bool(imported),
        installed=bool(installed),
        preview_url=preview_url,
        content_url=preview_url,
    )


@router.get("/browse", response_model=LibraryBrowseResult)
def browse_assets(
    type: str | None = Query(default=None, max_length=40),
    cursor: str | None = Query(default=None, max_length=400),
    limit: int = Query(default=12, ge=1, le=48),
    project_id: str | None = Query(default=None, max_length=80),
    db: Session = Depends(get_db),
    catalog: AssetCatalog = Depends(get_asset_catalog),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
) -> LibraryBrowseResult:
    catalog.ensure_ready()
    records = catalog.store.load_records(asset_type=type)
    records.sort(key=lambda record: (record.type, record.name.casefold(), record.id))
    signature = hashlib.sha256(f"browse|{type or ''}".encode("utf-8")).hexdigest()
    try:
        offset = decode_cursor(cursor, signature) if cursor else 0
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    total = len(records)
    page_records = records[offset : offset + limit]
    next_offset = offset + len(page_records)
    has_more = next_offset < total
    imported_ids, installed_ids = _project_flags(
        db, project_id, catalog, project_service, editing_service
    )
    items = [
        _page_card(
            record,
            catalog=catalog,
            imported=record.id in imported_ids,
            installed=record.id in installed_ids,
        )
        for record in page_records
    ]
    return LibraryBrowseResult(
        items=items,
        total=total,
        has_more=has_more,
        next_cursor=encode_cursor(next_offset, signature) if has_more else None,
        cached_at=catalog.cached_at,
        stale=catalog.stale,
    )


@router.get("/search", response_model=LibraryHybridSearchResult)
def search_library_hybrid(
    intent: str = Query(min_length=1, max_length=400),
    type: str | None = Query(default=None, max_length=40),
    genre: str | None = Query(default=None, max_length=80),
    mood: str | None = Query(default=None, max_length=120),
    bpm: float | None = Query(default=None),
    bpm_min: float | None = Query(default=None),
    bpm_max: float | None = Query(default=None),
    duration_min_ms: int | None = Query(default=None, ge=0),
    duration_max_ms: int | None = Query(default=None, ge=0),
    category: str | None = Query(default=None, max_length=80),
    family: str | None = Query(default=None, max_length=120),
    style: str | None = Query(default=None, max_length=80),
    tags: list[str] | None = Query(default=None),
    cursor: str | None = Query(default=None, max_length=400),
    project_id: str | None = Query(default=None, max_length=80),
    db: Session = Depends(get_db),
    catalog: AssetCatalog = Depends(get_asset_catalog),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
) -> LibraryHybridSearchResult:
    raw_filters: dict[str, Any] = {}
    for key in _SEARCH_FILTER_KEYS:
        value = locals().get(key)
        if value is not None and value != "":
            raw_filters[key] = value
    if tags:
        raw_filters["tags"] = tags
    try:
        result = catalog.search_hybrid(
            intent=intent,
            asset_type=type,
            filters=raw_filters,
            project_id=project_id or "",
            cursor=cursor,
            diversity=False,
            exclude_project_imported=False,
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    ids = [str(item.get("library_asset_id") or "") for item in result.get("items", [])]
    records = catalog.store.load_records_by_ids(ids)
    imported_ids, installed_ids = _project_flags(
        db, project_id, catalog, project_service, editing_service
    )
    cards: list[LibraryAssetCard] = []
    for item in result.get("items", []):
        asset_id = str(item.get("library_asset_id") or "")
        record = records.get(asset_id)
        if record is None:
            continue
        cards.append(
            _page_card(
                record,
                catalog=catalog,
                imported=asset_id in imported_ids,
                installed=asset_id in installed_ids,
                description=item.get("description"),
                recall_reason=item.get("recall_reason"),
            )
        )
    return LibraryHybridSearchResult(
        items=cards,
        has_more=bool(result.get("has_more")),
        next_cursor=result.get("next_cursor"),
        candidate_count=int(result.get("candidate_count") or 0),
        degraded=bool(result.get("degraded")),
        degraded_reason=result.get("degraded_reason"),
        filters_applied=result.get("filters_applied") or {},
        cached_at=catalog.cached_at,
        stale=bool(result.get("stale")),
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
    result = catalog.refresh()
    return LibraryRefreshResult(
        **result,
        embedding=catalog.embedding_status(),
    )


@router.get("/installs")
def list_installed_effects() -> dict:
    settings = get_settings()
    return InstallRegistry(settings.asset_library_dir).summary()
