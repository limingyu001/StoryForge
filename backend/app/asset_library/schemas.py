from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class LibrarySourceRead(BaseModel):
    asset_id: str
    type: str
    version: str | None = None
    sha256: str | None = None
    license: str | None = None
    attribution: str | None = None


class LibraryEmbeddingStatus(BaseModel):
    available: bool = False
    configured: bool = False
    degraded: bool = True
    reason: str | None = None
    model: str | None = None


class LibraryAssetCard(BaseModel):
    """Normalised catalog item returned by the workbench API."""

    id: str
    type: str
    kind: str = "file"
    name: str
    description: str | None = None
    tags: list[str] = Field(default_factory=list)
    format: str | None = None
    mime_type: str | None = None
    size: int | None = None
    duration_ms: int | None = None
    family: str | None = None
    manifest_id: str | None = None
    license: str | None = None
    attribution: str | None = None
    structured: dict[str, Any] = Field(default_factory=dict)
    recall_reason: str | None = None
    imported: bool = False
    installed: bool = False
    preview_url: str
    content_url: str


class LibraryTypeInfo(BaseModel):
    type: str
    display_name: str
    supported_kinds: list[str] = Field(default_factory=list)
    allowed_formats: list[str] = Field(default_factory=list)
    preview_type: str | None = None
    manifest_kind: str | None = None
    manifest_schema_id: str | None = None
    asset_count: int = 0


class LibrarySearchResult(BaseModel):
    items: list[LibraryAssetCard]
    total: int
    page: int
    page_size: int
    cached_at: str
    stale: bool = False


class LibraryTypesResult(BaseModel):
    items: list[LibraryTypeInfo]
    cached_at: str
    stale: bool = False
    total_assets: int = 0
    embedding: LibraryEmbeddingStatus | None = None


class LibraryRefreshResult(BaseModel):
    asset_count: int
    cached_at: str
    stale: bool = False
    embedding: LibraryEmbeddingStatus | None = None


class LibraryHybridSearchResult(BaseModel):
    items: list[LibraryAssetCard]
    has_more: bool = False
    next_cursor: str | None = None
    candidate_count: int = 0
    degraded: bool = False
    degraded_reason: str | None = None
    filters_applied: dict[str, Any] = Field(default_factory=dict)
    cached_at: str = ""
    stale: bool = False


class LibraryBrowseResult(BaseModel):
    items: list[LibraryAssetCard]
    total: int = 0
    has_more: bool = False
    next_cursor: str | None = None
    cached_at: str = ""
    stale: bool = False


class ImportLibraryAssetRequest(BaseModel):
    library_asset_id: str = Field(min_length=1, max_length=80)
    replace: bool = False


class ImportLibraryAssetResult(BaseModel):
    kind: Literal["asset", "font", "effect"]
    library_asset_id: str
    already_imported: bool = False
    replaced: bool = False
    asset: Any | None = None
    font: Any | None = None
    effect: dict[str, Any] | None = None
    warnings: list[str] = Field(default_factory=list)
    affected_item_ids: list[str] = Field(default_factory=list)