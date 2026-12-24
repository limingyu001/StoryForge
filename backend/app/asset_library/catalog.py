from __future__ import annotations

import inspect
import json
import logging
import re
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from app.asset_library.client import AssetLibraryClient
from app.asset_library.index_store import (
    LocalLibraryIndex,
    as_utc,
    build_fallback_factory,
    iso_utc,
    resolve_embedding_runtime,
)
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

CANONICAL_LIBRARY_TYPES: tuple[dict[str, Any], ...] = (
    {
        "type": "bgm",
        "display_name": "背景音乐",
        "supported_kinds": ["file"],
        "allowed_formats": ["mp3", "wav", "flac", "ogg", "m4a"],
        "preview_type": "audio",
    },
    {
        "type": "sfx",
        "display_name": "音效",
        "supported_kinds": ["file"],
        "allowed_formats": ["mp3", "wav", "ogg", "m4a", "flac"],
        "preview_type": "audio",
    },
    {
        "type": "fonts",
        "display_name": "字体",
        "supported_kinds": ["file"],
        "allowed_formats": ["ttf", "otf", "woff", "woff2"],
        "preview_type": "font",
    },
    {
        "type": "art_text",
        "display_name": "艺术字",
        "supported_kinds": ["file"],
        "allowed_formats": ["svg"],
        "preview_type": "image",
    },
    {
        "type": "filters",
        "display_name": "滤镜",
        "supported_kinds": ["structured"],
        "allowed_formats": [],
        "preview_type": "json",
        "manifest_kind": "filter",
        "manifest_schema_id": "storyforge.filter/1",
    },
    {
        "type": "transitions",
        "display_name": "转场",
        "supported_kinds": ["structured"],
        "allowed_formats": [],
        "preview_type": "json",
        "manifest_kind": "transition",
        "manifest_schema_id": "storyforge.transition/1",
    },
    {
        "type": "overlays",
        "display_name": "视觉叠加",
        "supported_kinds": ["file"],
        "allowed_formats": ["png", "jpg", "jpeg", "webp", "svg", "mp4", "webm", "mov", "gif"],
        "preview_type": "media",
    },
    {
        "type": "motion_graphics",
        "display_name": "动态图形",
        "supported_kinds": ["file", "structured"],
        "allowed_formats": ["mp4", "mov", "webm", "gif"],
        "preview_type": "media",
    },
)


def _iso_utc(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _as_positive_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)) and value >= 0:
        return int(value)
    return None


def _duration_ms(extra: dict[str, Any]) -> int | None:
    # The upstream extra.duration is in seconds.
    value = extra.get("duration")
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)) and value >= 0:
        return int(round(float(value) * 1000))
    return None


class AssetCatalog:
    """Local SQLite-backed view of the upstream asset index.

    The catalog lazily syncs per-type upstream indexes into SQLite with a TTL,
    keeps a content-hash diff (unchanged rows are untouched), caches embeddings
    under the current model configuration, and serves both the workbench search
    API and the agent's hybrid retrieval. It survives upstream outages by
    serving the last local sync with stale=true.
    """

    def __init__(
        self,
        *,
        client: AssetLibraryClient,
        settings: Settings,
        session_factory: Any | None = None,
    ) -> None:
        self.client = client
        self.settings = settings
        self.cache_dir = Path(settings.asset_library_cache_dir)
        self._lock = threading.RLock()
        self._stale = False
        self._fetched_at: datetime | None = None
        self._loaded_base_url: str | None = None
        factory = session_factory or build_fallback_factory(self.cache_dir)
        self._store = LocalLibraryIndex(factory, settings)

    # --- Public API ------------------------------------------------------

    @property
    def stale(self) -> bool:
        return self._stale

    @property
    def cached_at(self) -> str:
        return _iso_utc(self._fetched_at) if self._fetched_at else ""

    @property
    def store(self) -> LocalLibraryIndex:
        return self._store

    def ensure_ready(self) -> None:
        self._ensure_loaded(force=False)

    def embedding_status(self) -> dict[str, Any]:
        runtime = resolve_embedding_runtime(self.settings)
        return {
            "available": bool(runtime.available),
            "configured": bool(runtime.available),
            "degraded": not bool(runtime.available),
            "reason": runtime.reason,
            "model": runtime.model or None,
        }

    def get_types(self, *, refresh: bool = False) -> LibraryTypesResult:
        with self._lock:
            self._ensure_loaded(force=refresh)
            counts = self._store.asset_counts_by_type()
            rows_by_type = {
                str(row["type"]): row for row in self._store.list_type_rows()
            }
            ordered_types: list[dict[str, Any]] = []
            canonical_names: set[str] = set()
            for canonical in CANONICAL_LIBRARY_TYPES:
                type_name = str(canonical["type"])
                canonical_names.add(type_name)
                row = rows_by_type.get(type_name, {})
                ordered_types.append(
                    {
                        "type": type_name,
                        "display_name": str(
                            row.get("display_name")
                            or canonical.get("display_name")
                            or type_name
                        ),
                        "supported_kinds": list(
                            row.get("supported_kinds")
                            or canonical.get("supported_kinds")
                            or []
                        ),
                        "allowed_formats": list(
                            row.get("allowed_formats")
                            or canonical.get("allowed_formats")
                            or []
                        ),
                        "preview_type": row.get("preview_type")
                        or canonical.get("preview_type"),
                        "manifest_kind": row.get("manifest_kind")
                        or canonical.get("manifest_kind"),
                        "manifest_schema_id": row.get("manifest_schema_id")
                        or canonical.get("manifest_schema_id"),
                    }
                )
            for type_name in sorted(rows_by_type):
                if type_name in canonical_names:
                    continue
                row = rows_by_type[type_name]
                ordered_types.append(
                    {
                        "type": type_name,
                        "display_name": str(row.get("display_name") or type_name),
                        "supported_kinds": list(row.get("supported_kinds") or []),
                        "allowed_formats": list(row.get("allowed_formats") or []),
                        "preview_type": row.get("preview_type"),
                        "manifest_kind": row.get("manifest_kind"),
                        "manifest_schema_id": row.get("manifest_schema_id"),
                    }
                )
            items: list[LibraryTypeInfo] = []
            for row in ordered_types:
                asset_type = str(row["type"])
                items.append(
                    LibraryTypeInfo(
                        type=asset_type,
                        display_name=str(row.get("display_name") or asset_type),
                        supported_kinds=list(row.get("supported_kinds") or []),
                        allowed_formats=list(row.get("allowed_formats") or []),
                        preview_type=row.get("preview_type"),
                        manifest_kind=row.get("manifest_kind"),
                        manifest_schema_id=row.get("manifest_schema_id"),
                        asset_count=counts.get(asset_type, 0),
                    )
                )
            return LibraryTypesResult(
                items=items,
                cached_at=self.cached_at,
                stale=self._stale,
                total_assets=self._store.asset_count(),
                embedding=self.embedding_status(),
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
        """Legacy workbench keyword search backed by the local SQLite rows."""

        with self._lock:
            self._ensure_loaded(force=refresh)
            items = [record.raw for record in self._store.load_records()]
            items = [item for item in items if isinstance(item, dict)]
            if asset_type:
                items = [
                    item for item in items if item.get("type") == asset_type
                ]
            if kind:
                items = [item for item in items if item.get("kind") == kind]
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
                        item.get("manifest_category") or item.get("category") or ""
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

    def search_hybrid(
        self,
        *,
        intent: str,
        asset_type: str | None = None,
        filters: dict[str, Any] | None = None,
        project_id: str = "",
        excluded_ids: set[str] | None = None,
        cursor: str | None = None,
        now: datetime | None = None,
        diversity: bool = True,
        exclude_project_imported: bool = True,
    ) -> dict[str, Any]:
        with self._lock:
            self._ensure_loaded(force=False)
            from app.asset_library.retrieval import hybrid_search

            return hybrid_search(
                store=self._store,
                settings=self.settings,
                intent=intent,
                asset_type=asset_type,
                raw_filters=filters,
                project_id=project_id,
                excluded_ids=excluded_ids,
                cursor=cursor,
                stale=self._stale,
                now=now,
                diversity=diversity,
                exclude_project_imported=exclude_project_imported,
            )

    def get_card(self, asset_id: str) -> LibraryAssetCard:
        return self._to_card(self.get_raw(asset_id))

    def get_raw(self, asset_id: str) -> dict[str, Any]:
        with self._lock:
            self._ensure_loaded(force=False)
            raw = self._store.get_raw(asset_id)
        if raw is None:
            raise AssetLibraryNotFoundError(asset_id)
        return raw

    def refresh(self) -> dict[str, Any]:
        with self._lock:
            base_url = self._require_runtime_base_url()
            self._fetch_and_store(base_url)
            return {
                "asset_count": self._store.asset_count(),
                "cached_at": self.cached_at,
                "stale": self._stale,
            }

    # --- Load / sync lifecycle ------------------------------------------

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
        self._fetched_at = None
        self._stale = False
        self._loaded_base_url = None

    def _ttl_seconds(self) -> int:
        try:
            return max(0, int(self.settings.asset_library_cache_ttl_seconds))
        except (AttributeError, TypeError, ValueError):
            return 300

    @staticmethod
    def _same_base(url: str | None, current: str) -> bool:
        return normalize_base_url(url) == normalize_base_url(current)

    def _fresh_local(self, base_url: str) -> datetime | None:
        meta = self._store.get_meta()
        if not meta or not self._same_base(meta.get("base_url"), base_url):
            return None
        synced_at = as_utc(meta.get("synced_at"))
        if synced_at is None:
            return None
        ttl = self._ttl_seconds()
        if ttl == 0:
            return None
        if datetime.now(timezone.utc) - synced_at > timedelta(seconds=ttl):
            return None
        return synced_at

    def _ensure_loaded(self, *, force: bool) -> None:
        current_base_url = self._require_runtime_base_url()
        if self._loaded_base_url is not None and not self._same_base(
            current_base_url, self._loaded_base_url
        ):
            self._reset_memory_cache()
        if not force:
            synced_at = self._fresh_local(current_base_url)
            if synced_at is not None:
                self._fetched_at = synced_at
                self._stale = False
                self._loaded_base_url = current_base_url
                return
            disk_time = self._import_legacy_cache(
                current_base_url, require_fresh=True
            )
            if disk_time is not None:
                self._fetched_at = disk_time
                self._stale = False
                self._loaded_base_url = current_base_url
                return
        try:
            self._fetch_and_store(current_base_url)
        except Exception:
            meta = self._store.get_meta()
            local_matches = bool(
                meta and self._same_base(meta.get("base_url"), current_base_url)
            )
            if local_matches:
                self._fetched_at = as_utc(meta.get("synced_at"))
                self._stale = True
                self._loaded_base_url = current_base_url
                logger.warning(
                    "Using stale local asset library index after refresh failure",
                    exc_info=True,
                )
                return
            disk_time = self._import_legacy_cache(
                current_base_url, require_fresh=False
            )
            if disk_time is not None:
                self._fetched_at = disk_time
                self._stale = True
                self._loaded_base_url = current_base_url
                logger.warning(
                    "Using stale asset library disk cache after refresh failure",
                    exc_info=True,
                )
                return
            self._reset_memory_cache()
            raise

    def _import_legacy_cache(
        self, base_url: str, *, require_fresh: bool
    ) -> datetime | None:
        index_path = self.cache_dir / "index.json"
        types_path = self.cache_dir / "types.json"
        meta_path = self.cache_dir / "meta.json"
        try:
            index = json.loads(index_path.read_text(encoding="utf-8"))
            types_payload = json.loads(types_path.read_text(encoding="utf-8"))
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(index, dict) or not isinstance(index.get("assets"), list):
            return None
        if not isinstance(meta, dict) or not self._same_base(
            meta.get("base_url"), base_url
        ):
            return None
        fetched_at: datetime | None = None
        raw_fetched = meta.get("fetched_at")
        if isinstance(raw_fetched, str):
            try:
                fetched_at = datetime.fromisoformat(
                    raw_fetched.replace("Z", "+00:00")
                ).astimezone(timezone.utc)
            except ValueError:
                fetched_at = None
        if require_fresh:
            ttl = self._ttl_seconds()
            if fetched_at is None or ttl == 0:
                return None
            if datetime.now(timezone.utc) - fetched_at > timedelta(seconds=ttl):
                return None
        synced_at = fetched_at or datetime.now(timezone.utc)
        grouped: dict[str, list[Any]] = {}
        for item in index.get("assets", []):
            if not isinstance(item, dict):
                continue
            asset_type = str(item.get("type") or "")
            grouped.setdefault(asset_type, []).append(item)
        assets_by_type = {
            asset_type: {"assets": assets}
            for asset_type, assets in grouped.items()
        }
        self._store.sync_payload(
            assets_by_type=assets_by_type,
            types_payload=types_payload if isinstance(types_payload, dict) else None,
            base_url=base_url,
            generated_at=(
                str(index.get("generated_at"))
                if index.get("generated_at")
                else None
            ),
            synced_at=synced_at,
            with_embeddings=True,
        )
        return synced_at

    def _call_fetch_index(self, asset_type: str | None) -> dict[str, Any]:
        fn = self.client.fetch_index
        try:
            parameters = inspect.signature(fn).parameters
            accepts_type = "asset_type" in parameters
        except (TypeError, ValueError):
            accepts_type = True
        if accepts_type:
            payload = fn(asset_type)
            return payload if isinstance(payload, dict) else {"assets": []}
        payload = fn()
        if not isinstance(payload, dict):
            return {"assets": []}
        if asset_type is None:
            return payload
        filtered = [
            item
            for item in payload.get("assets", [])
            if isinstance(item, dict)
            and str(item.get("type") or asset_type) == asset_type
        ]
        return {**payload, "assets": filtered}

    def _fetch_and_store(self, base_url: str) -> dict[str, Any]:
        types_payload = self.client.fetch_types()
        if not isinstance(types_payload, dict):
            types_payload = {"types": []}
        raw_types = types_payload.get("types")
        if not isinstance(raw_types, list):
            raw_types = []
        assets_by_type: dict[str, dict[str, Any]] = {}
        all_assets: list[Any] = []
        generated_at: str | None = None
        if raw_types:
            for raw_type in raw_types:
                if not isinstance(raw_type, dict):
                    continue
                type_name = str(raw_type.get("type") or "").strip()
                if not type_name:
                    continue
                payload = self._call_fetch_index(type_name)
                assets = payload.get("assets")
                if not isinstance(assets, list):
                    assets = []
                fixed_assets: list[Any] = []
                for item in assets:
                    if isinstance(item, dict) and not item.get("type"):
                        item = {**item, "type": type_name}
                    fixed_assets.append(item)
                all_assets.extend(fixed_assets)
                assets_by_type[type_name] = {"assets": fixed_assets}
                if not generated_at and payload.get("generated_at"):
                    generated_at = str(payload.get("generated_at"))
        else:
            payload = self._call_fetch_index(None)
            assets = payload.get("assets")
            if not isinstance(assets, list):
                assets = []
            all_assets = assets
            grouped: dict[str, list[Any]] = {}
            for item in assets:
                if not isinstance(item, dict):
                    continue
                type_name = str(item.get("type") or "").strip()
                if not type_name:
                    continue
                grouped.setdefault(type_name, []).append(item)
            assets_by_type = {
                type_name: {"assets": items}
                for type_name, items in grouped.items()
            }
            if payload.get("generated_at"):
                generated_at = str(payload.get("generated_at"))

        now = datetime.now(timezone.utc)
        stats = self._store.sync_payload(
            assets_by_type=assets_by_type,
            types_payload=types_payload,
            base_url=base_url,
            generated_at=generated_at,
            synced_at=now,
            with_embeddings=True,
        )
        self._fetched_at = now
        self._stale = False
        self._loaded_base_url = base_url
        self._write_disk_cache(
            base_url=base_url,
            assets=all_assets,
            types_payload=types_payload,
            generated_at=generated_at,
            fetched_at=now,
        )
        return stats

    # --- Legacy disk cache (compatibility / migration) -------------------

    def _write_disk_cache(
        self,
        *,
        base_url: str,
        assets: list[Any],
        types_payload: dict[str, Any],
        generated_at: str | None,
        fetched_at: datetime,
    ) -> None:
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            self._atomic_write(
                self.cache_dir / "index.json",
                {
                    "schema_version": "1.0.0",
                    "generated_at": generated_at or _iso_utc(fetched_at),
                    "asset_count": len(assets),
                    "assets": assets,
                },
            )
            self._atomic_write(self.cache_dir / "types.json", types_payload)
            self._atomic_write(
                self.cache_dir / "meta.json",
                {"fetched_at": _iso_utc(fetched_at), "base_url": base_url},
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
