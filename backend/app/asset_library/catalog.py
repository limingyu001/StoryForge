from __future__ import annotations

import json
import logging
import re
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from app.asset_library.client import AssetLibraryClient
from app.asset_library.settings import current_asset_library_config
from app.asset_library.schemas import (
    LibraryAssetCard,
    LibrarySearchResult,
    LibraryTypeInfo,
    LibraryTypesResult,
)
from app.core.config import Settings
from app.core.exceptions import (
    AssetLibraryAgentKeyNotConfiguredError,
    AssetLibraryBaseUrlNotConfiguredError,
    AssetLibraryNotFoundError,
)
from model_gateway.settings_store import normalize_base_url

logger = logging.getLogger(__name__)

_QUERY_SPLIT = re.compile(r"[\s,，、;；|/]+")


def _iso_utc(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _as_positive_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)) and value >= 0:
        return int(value)
    return None


def _duration_ms(extra: dict[str, Any]) -> int | None:
    # The upstream ``extra.duration`` is in seconds.
    value = extra.get("duration")
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)) and value >= 0:
        return int(round(float(value) * 1000))
    return None


class AssetCatalog:
    """Cached, searchable view of the upstream asset index.

    The catalog is process-global and intentionally never written into a
    project document. It survives upstream outages by serving the last disk
    cache with ``stale=true``.
    """

    def __init__(
        self,
        *,
        client: AssetLibraryClient,
        settings: Settings,
    ) -> None:
        self.client = client
        self.settings = settings
        self.cache_dir = settings.asset_library_cache_dir
        self._lock = threading.RLock()
        self._index: dict[str, Any] | None = None
        self._types_payload: dict[str, Any] | None = None
        self._fetched_at: datetime | None = None
        self._stale = False
        self._loaded_base_url: str | None = None

    # --- Public API ------------------------------------------------------

    @property
    def stale(self) -> bool:
        return self._stale

    @property
    def cached_at(self) -> str:
        return _iso_utc(self._fetched_at) if self._fetched_at else ""

    def get_types(self, *, refresh: bool = False) -> LibraryTypesResult:
        with self._lock:
            self._ensure_loaded(force=refresh)
            assert self._index is not None
            counts: dict[str, int] = {}
            for item in self._index.get("assets", []):
                asset_type = str(item.get("type") or "")
                if asset_type:
                    counts[asset_type] = counts.get(asset_type, 0) + 1

            raw_types = (
                (self._types_payload or {}).get("types")
                if self._types_payload
                else None
            )
            items: list[LibraryTypeInfo] = []
            for raw in raw_types or []:
                if not isinstance(raw, dict) or not raw.get("type"):
                    continue
                asset_type = str(raw["type"])
                items.append(
                    LibraryTypeInfo(
                        type=asset_type,
                        display_name=str(
                            raw.get("display_name") or asset_type
                        ),
                        supported_kinds=[
                            str(kind)
                            for kind in (raw.get("supported_kinds") or [])
                        ],
                        allowed_formats=[
                            str(fmt)
                            for fmt in (raw.get("allowed_formats") or [])
                        ],
                        preview_type=(
                            str(raw["preview_type"])
                            if raw.get("preview_type")
                            else None
                        ),
                        manifest_kind=(
                            str(raw["manifest_kind"])
                            if raw.get("manifest_kind")
                            else None
                        ),
                        manifest_schema_id=(
                            str(raw["manifest_schema_id"])
                            if raw.get("manifest_schema_id")
                            else None
                        ),
                        asset_count=counts.get(asset_type, 0),
                    )
                )
            return LibraryTypesResult(
                items=items,
                cached_at=self.cached_at,
                stale=self._stale,
            )

    def search(
        self,
        *,
        asset_type: str | None = None,
        kind: str | None = None,
        q: str | None = None,
        tag: str | None = None,
        format: str | None = None,
        category: str | None = None,
        page: int = 1,
        page_size: int = 20,
        refresh: bool = False,
    ) -> LibrarySearchResult:
        with self._lock:
            self._ensure_loaded(force=refresh)
            assert self._index is not None
            items = [
                item
                for item in self._index.get("assets", [])
                if isinstance(item, dict)
            ]
            if asset_type:
                items = [
                    item for item in items if item.get("type") == asset_type
                ]
            if kind:
                items = [
                    item for item in items if item.get("kind") == kind
                ]
            tokens = self._query_tokens(q or "")
            if tokens:
                scored = [
                    (score, item)
                    for item in items
                    if (score := self._match_score(item, tokens)) > 0
                ]
                scored.sort(
                    key=lambda pair: (
                        -pair[0],
                        str(pair[1].get("type") or ""),
                        str(pair[1].get("name") or "").casefold(),
                    )
                )
                items = [item for _, item in scored]
            if tag:
                expected = tag.strip().casefold()
                items = [
                    item
                    for item in items
                    if any(
                        str(value).casefold() == expected
                        for value in (item.get("tags") or [])
                    )
                ]
            if format:
                expected = format.strip().casefold()
                items = [
                    item
                    for item in items
                    if str(item.get("format") or "").casefold() == expected
                ]
            if category:
                expected = category.strip().casefold()
                items = [
                    item
                    for item in items
                    if str(
                        item.get("manifest_category")
                        or item.get("category")
                        or ""
                    ).casefold()
                    == expected
                ]

            if not tokens:
                items.sort(
                    key=lambda item: (
                        str(item.get("type") or ""),
                        str(item.get("name") or "").casefold(),
                    )
                )
            total = len(items)
            page = max(1, int(page))
            page_size = max(1, min(100, int(page_size)))
            start = (page - 1) * page_size
            selected = items[start : start + page_size]

            return LibrarySearchResult(
                items=[self._to_card(item) for item in selected],
                total=total,
                page=page,
                page_size=page_size,
                cached_at=self.cached_at,
                stale=self._stale,
            )

    def get_card(self, asset_id: str) -> LibraryAssetCard:
        return self._to_card(self.get_raw(asset_id))

    def get_raw(self, asset_id: str) -> dict[str, Any]:
        with self._lock:
            self._ensure_loaded(force=False)
            assert self._index is not None
            for item in self._index.get("assets", []):
                if isinstance(item, dict) and item.get("id") == asset_id:
                    return item
        raise AssetLibraryNotFoundError(asset_id)

    def refresh(self) -> dict[str, Any]:
        with self._lock:
            self._require_runtime_base_url()
            self._fetch_and_store()
            assert self._index is not None
            return {
                "asset_count": len(self._index.get("assets", [])),
                "cached_at": self.cached_at,
                "stale": self._stale,
            }

    # --- Cache lifecycle -------------------------------------------------

    def _current_base_url(self) -> str:
        return current_asset_library_config().base_url

    def _require_runtime_base_url(self) -> str:
        config = current_asset_library_config()
        if not config.base_url:
            self._reset_memory_cache()
            raise AssetLibraryBaseUrlNotConfiguredError()
        if not config.agent_key:
            self._reset_memory_cache()
            raise AssetLibraryAgentKeyNotConfiguredError()
        return config.base_url

    def _reset_memory_cache(self) -> None:
        self._index = None
        self._types_payload = None
        self._fetched_at = None
        self._stale = False
        self._loaded_base_url = None

    def _ensure_loaded(self, *, force: bool) -> None:
        current_base_url = self._require_runtime_base_url()
        if (
            self._loaded_base_url is not None
            and current_base_url != self._loaded_base_url
        ):
            self._reset_memory_cache()
        if self._index is None:
            self._load_disk_cache(current_base_url)
        if force or self._is_expired():
            try:
                self._fetch_and_store()
            except Exception:
                if self._index is None:
                    raise
                self._stale = True
                logger.warning(
                    "Using stale asset library cache after refresh failure",
                    exc_info=True,
                )

    def _is_expired(self) -> bool:
        if (
            self._index is None
            or self._types_payload is None
            or self._fetched_at is None
        ):
            return True
        ttl = max(0, int(self.settings.asset_library_cache_ttl_seconds))
        if ttl == 0:
            return True
        return datetime.now(timezone.utc) - self._fetched_at > timedelta(
            seconds=ttl
        )

    def _fetch_and_store(self) -> None:
        base_url = self._current_base_url()
        self._types_payload = self.client.fetch_types()
        index = self.client.fetch_index()
        self._index = index
        self._fetched_at = datetime.now(timezone.utc)
        self._stale = False
        self._loaded_base_url = base_url
        self._write_disk_cache()

    # --- Disk cache ------------------------------------------------------

    def _load_disk_cache(self, base_url: str) -> None:
        if not base_url:
            return
        index_path = self.cache_dir / "index.json"
        types_path = self.cache_dir / "types.json"
        meta_path = self.cache_dir / "meta.json"
        try:
            index = json.loads(index_path.read_text(encoding="utf-8"))
            types_payload = json.loads(
                types_path.read_text(encoding="utf-8")
            )
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(index, dict) or "assets" not in index:
            return
        meta_base_url = (
            normalize_base_url(meta.get("base_url"))
            if isinstance(meta, dict)
            else ""
        )
        if meta_base_url != base_url:
            logger.info(
                "Ignoring asset library disk cache written for a different base URL"
            )
            return
        self._index = index
        self._types_payload = (
            types_payload if isinstance(types_payload, dict) else None
        )
        self._loaded_base_url = base_url
        fetched_at = meta.get("fetched_at") if isinstance(meta, dict) else None
        if isinstance(fetched_at, str):
            try:
                self._fetched_at = datetime.fromisoformat(
                    fetched_at.replace("Z", "+00:00")
                )
            except ValueError:
                self._fetched_at = None

    def _write_disk_cache(self) -> None:
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            self._atomic_write(
                self.cache_dir / "index.json", self._index or {}
            )
            self._atomic_write(
                self.cache_dir / "types.json", self._types_payload or {}
            )
            self._atomic_write(
                self.cache_dir / "meta.json",
                {
                    "fetched_at": self.cached_at,
                    "base_url": self._loaded_base_url
                    or self._current_base_url(),
                },
            )
        except OSError:
            logger.warning(
                "Could not write asset library cache to %s",
                self.cache_dir,
                exc_info=True,
            )

    @staticmethod
    def _atomic_write(path: Path, payload: dict[str, Any]) -> None:
        temp = path.with_suffix(path.suffix + ".tmp")
        temp.write_text(
            json.dumps(payload, ensure_ascii=False),
            encoding="utf-8",
        )
        temp.replace(path)

    # --- Normalisation ---------------------------------------------------

    @staticmethod
    def _query_tokens(text: str) -> list[str]:
        tokens: list[str] = []
        for token in _QUERY_SPLIT.split(str(text or "").casefold()):
            token = token.strip()
            if token and token not in tokens:
                tokens.append(token)
        return tokens

    @staticmethod
    def _match_score(item: dict[str, Any], tokens: list[str]) -> int:
        if not tokens:
            return 0
        extra = item.get("extra")
        extra = extra if isinstance(extra, dict) else {}
        haystacks = [
            item.get("name"),
            item.get("description"),
            item.get("manifest_id"),
            extra.get("family"),
            *list(item.get("tags") or []),
        ]
        folded = [
            str(value).casefold() for value in haystacks if value is not None
        ]
        return sum(
            1 for token in tokens if any(token in text for text in folded)
        )

    @classmethod
    def _matches_query(cls, item: dict[str, Any], needle: str) -> bool:
        return cls._match_score(item, cls._query_tokens(needle)) > 0

    def _to_card(self, item: dict[str, Any]) -> LibraryAssetCard:
        asset_id = str(item.get("id") or "")
        extra = item.get("extra")
        extra = extra if isinstance(extra, dict) else {}
        api_prefix = self.settings.api_prefix.rstrip("/")
        preview_url = (
            f"{api_prefix}/asset-library/assets/{asset_id}/content"
        )
        return LibraryAssetCard(
            id=asset_id,
            type=str(item.get("type") or ""),
            kind=str(item.get("kind") or "file"),
            name=str(item.get("name") or asset_id),
            description=(
                str(item["description"]) if item.get("description") else None
            ),
            tags=[str(tag) for tag in (item.get("tags") or [])],
            format=str(item["format"]) if item.get("format") else None,
            mime_type=(
                str(item["mime_type"]) if item.get("mime_type") else None
            ),
            size=_as_positive_int(item.get("size")),
            duration_ms=_duration_ms(extra),
            family=str(extra["family"]) if extra.get("family") else None,
            manifest_id=(
                str(item["manifest_id"])
                if item.get("manifest_id")
                else None
            ),
            license=(
                str(extra["license"]) if extra.get("license") else None
            ),
            attribution=(
                str(extra["attribution"])
                if extra.get("attribution")
                else None
            ),
            preview_url=preview_url,
            content_url=preview_url,
        )