"""Local SQLite index for the online asset library.

The upstream service still exposes per-type indexes and id-based content
downloads. This module keeps a local copy with content-hash diffing, cached
embeddings under the current model configuration, and cross-project usage
history. Every write is tolerant of unknown upstream fields: they are ignored
for parsing/indexing but still included in the content hash.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

import numpy as np
from sqlalchemy import delete, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.db.session import build_sqlite_engine
from app.models.asset_library import (
    LIBRARY_TABLES,
    LibraryAsset,
    LibraryAssetUsage,
    LibraryAssetVector,
    LibrarySyncMeta,
    LibraryType,
)

logger = logging.getLogger(__name__)

EMBEDDING_DESCRIPTION_LIMIT = 600
EMBEDDING_TEXT_VERSION = "v1"


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def iso_utc(value: datetime | None) -> str:
    if value is None:
        return ""
    return as_utc(value).isoformat().replace("+00:00", "Z")


def _json_dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def canonical_content_hash(raw_item: dict[str, Any]) -> str:
    """Hash every field of the original upstream item, including unknown ones."""

    payload = json.dumps(
        raw_item,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _as_text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float, bool)):
        return str(value)
    return None


def _as_int(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)) and math.isfinite(float(value)) and value >= 0:
        return int(value)
    if isinstance(value, str):
        try:
            parsed = float(value.strip())
        except ValueError:
            return None
        if math.isfinite(parsed) and parsed >= 0:
            return int(parsed)
    return None


def _as_number(value: Any) -> int | float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)) and math.isfinite(float(value)):
        return value
    if isinstance(value, str):
        try:
            parsed = float(value.strip())
        except ValueError:
            return None
        if math.isfinite(parsed):
            return int(parsed) if parsed.is_integer() else parsed
    return None


def _normalize_tags(value: Any) -> list[str]:
    if isinstance(value, str):
        text = value.strip()
        return [text] if text else []
    if not isinstance(value, (list, tuple, set)):
        return []
    tags: list[str] = []
    for item in value:
        if isinstance(item, (str, int, float, bool)) and not isinstance(item, dict):
            text = str(item).strip()
            if text and text not in tags:
                tags.append(text)
    return tags


def _json_safe(value: Any) -> Any:
    try:
        json.dumps(value, ensure_ascii=False)
        return value
    except (TypeError, ValueError):
        if isinstance(value, dict):
            return {
                str(key): _json_safe(item)
                for key, item in value.items()
                if _json_safe(item) is not None
            }
        if isinstance(value, (list, tuple)):
            return [_json_safe(item) for item in value]
        return str(value)


def _flatten_scalars(value: Any, prefix: str = "") -> list[str]:
    out: list[str] = []
    if isinstance(value, dict):
        for key, item in value.items():
            out.extend(_flatten_scalars(item, f"{prefix}.{key}" if prefix else str(key)))
    elif isinstance(value, (list, tuple)):
        for item in value:
            out.extend(_flatten_scalars(item, prefix))
    elif value is not None and not isinstance(value, bool):
        out.append(str(value))
    return out


def _extract_structured(raw_item: dict[str, Any], extra: dict[str, Any], duration_ms: int | None) -> dict[str, Any]:
    structured: dict[str, Any] = {}
    for key, value in extra.items():
        if isinstance(key, str) and value is not None:
            structured[key] = _json_safe(value)
    # Normalise the structured filter fields without dropping extra fields.
    if "genre" in structured and structured["genre"] is not None:
        structured["genre"] = str(structured["genre"]).strip()
    if "mood" in structured and structured["mood"] is not None:
        structured["mood"] = str(structured["mood"]).strip()
    if "bpm" in structured:
        parsed_bpm = _as_number(structured["bpm"])
        if parsed_bpm is None:
            structured.pop("bpm", None)
        else:
            structured["bpm"] = parsed_bpm
    if duration_ms is not None:
        structured["duration_ms"] = duration_ms
    for key in ("manifest_id", "manifest_category", "manifest_schema", "manifest_version"):
        value = raw_item.get(key)
        if value is not None and str(value).strip():
            structured[key] = _json_safe(value)
    return structured


@dataclass(slots=True)
class NormalizedAsset:
    id: str
    type: str
    kind: str
    name: str
    description: str
    tags: list[str]
    format: str | None
    mime_type: str | None
    size: int | None
    duration_ms: int | None
    manifest_id: str | None
    manifest_category: str | None
    extra: dict[str, Any]
    structured: dict[str, Any]
    search_text: str
    content_hash: str
    raw_json: str


def normalize_item(raw_item: Any, *, fallback_type: str | None = None) -> NormalizedAsset | None:
    """Tolerant parser: unknown fields are ignored, malformed items return None."""

    if not isinstance(raw_item, dict):
        return None
    asset_id = _as_text(raw_item.get("id"))
    if not asset_id or not asset_id.strip():
        return None
    asset_id = asset_id.strip()
    asset_type = _as_text(raw_item.get("type")) or fallback_type or ""
    asset_type = asset_type.strip()
    if not asset_type:
        return None
    kind = (_as_text(raw_item.get("kind")) or "file").strip() or "file"
    name = (_as_text(raw_item.get("name")) or asset_id).strip() or asset_id
    description = _as_text(raw_item.get("description")) or ""
    tags = _normalize_tags(raw_item.get("tags"))
    extra_raw = raw_item.get("extra")
    extra = extra_raw if isinstance(extra_raw, dict) else {}
    duration_ms = None
    extra_duration_ms = _as_int(extra.get("duration_ms"))
    if extra_duration_ms is not None:
        duration_ms = extra_duration_ms
    else:
        duration_s = _as_number(extra.get("duration"))
        if duration_s is not None and duration_s >= 0:
            duration_ms = int(round(float(duration_s) * 1000))
    structured = _extract_structured(raw_item, extra, duration_ms)
    manifest_id = _as_text(raw_item.get("manifest_id"))
    manifest_category = _as_text(raw_item.get("manifest_category"))
    search_parts: list[str] = [name, description, *tags]
    search_parts.extend(_flatten_scalars(structured))
    search_parts.extend(
        value
        for value in (
            manifest_id,
            manifest_category,
            raw_item.get("manifest_schema"),
            raw_item.get("format"),
        )
        if value is not None
    )
    search_text = "\n".join(part for part in search_parts if part).casefold()
    return NormalizedAsset(
        id=asset_id,
        type=asset_type,
        kind=kind,
        name=name,
        description=description,
        tags=tags,
        format=_as_text(raw_item.get("format")),
        mime_type=_as_text(raw_item.get("mime_type")),
        size=_as_int(raw_item.get("size")),
        duration_ms=duration_ms,
        manifest_id=manifest_id,
        manifest_category=manifest_category,
        extra=_json_safe(extra),
        structured=structured,
        search_text=search_text,
        content_hash=canonical_content_hash(raw_item),
        raw_json=json.dumps(raw_item, ensure_ascii=False, default=str),
    )


def build_embedding_text(
    *,
    name: str,
    description: str | None,
    tags: Iterable[str],
    structured: dict[str, Any],
) -> str:
    parts: list[str] = [f"名称：{name}"]
    desc = (description or "").strip()
    if desc:
        parts.append(f"描述：{desc[:EMBEDDING_DESCRIPTION_LIMIT]}")
    tag_list = [str(tag) for tag in tags if str(tag).strip()]
    if tag_list:
        parts.append(f"标签：{'、'.join(tag_list)}")
    if structured:
        facts = [
            f"{key}={value}"
            for key, value in sorted(structured.items())
            if value is not None and not isinstance(value, (dict, list))
        ]
        if facts:
            parts.append(f"属性：{', '.join(facts)}")
    return "\n".join(parts)


def embedding_text_for_record(record: "AssetRecord") -> str:
    return build_embedding_text(
        name=record.name,
        description=record.description,
        tags=record.tags,
        structured=record.structured,
    )


def text_hash(text: str) -> str:
    return hashlib.sha256(f"{EMBEDDING_TEXT_VERSION}:{text}".encode("utf-8")).hexdigest()


@dataclass(slots=True)
class EmbeddingRuntime:
    signature: str
    model: str
    dim: int
    batch_size: int
    available: bool
    reason: str | None = None
    provider: Any = None
    config: dict[str, Any] = field(default_factory=dict)

    def embed(self, texts: list[str], text_type: str = "document") -> list[list[float]]:
        if not self.available or self.provider is None:
            raise RuntimeError(self.reason or "embedding_not_configured")
        if not texts:
            return []
        vectors_out: list[list[float]] = []
        batch_size = max(1, int(self.batch_size or 16))
        for start in range(0, len(texts), batch_size):
            batch = [str(text) for text in texts[start : start + batch_size]]
            vectors = self.provider.embed(batch, text_type)
            if len(vectors) != len(batch):
                raise RuntimeError("embedding_count_mismatch")
            for vector in vectors:
                values = [float(value) for value in vector]
                if len(values) != self.dim:
                    raise RuntimeError(
                        f"embedding_dim_mismatch: expected {self.dim}, got {len(values)}"
                    )
                norm = math.sqrt(sum(value * value for value in values))
                if not math.isfinite(norm) or norm <= 0:
                    raise RuntimeError("embedding_zero_norm")
                vectors_out.append([value / norm for value in values])
        return vectors_out


def resolve_embedding_runtime(settings: Any) -> EmbeddingRuntime:
    """Resolve the user-configured embedding model and a stable config signature."""

    provider_name_setting = str(getattr(settings, "embedding_provider", "") or "").lower()
    if provider_name_setting == "fake":
        model = str(getattr(settings, "embedding_model", "") or "fake-embed")
        dim = max(1, int(getattr(settings, "embedding_dim", 1024) or 1024))
        batch = max(1, int(getattr(settings, "embedding_batch_size", 16) or 16))
        config = {"provider": "fake", "model": model, "dim": dim}
        signature = hashlib.sha256(_json_dump(config).encode("utf-8")).hexdigest()
        from app.services.embedding_service import FakeEmbeddingProvider

        return EmbeddingRuntime(
            signature=signature,
            model=model,
            dim=dim,
            batch_size=batch,
            available=True,
            reason=None,
            provider=FakeEmbeddingProvider(dim=dim),
            config=config,
        )

    try:
        from model_gateway import describe_purpose, get_store

        store = get_store()
        described = describe_purpose("embedding", store)
        entry = store.purpose("embedding")
    except Exception:
        model = str(getattr(settings, "embedding_model", "") or "")
        config = {
            "provider": provider_name_setting or "dashscope",
            "model": model,
            "base_url": str(getattr(settings, "embedding_base_url", "") or ""),
            "dim": int(getattr(settings, "embedding_dim", 1024) or 1024),
            "configured": False,
        }
        signature = hashlib.sha256(_json_dump(config).encode("utf-8")).hexdigest()
        return EmbeddingRuntime(
            signature=signature,
            model=model,
            dim=config["dim"],
            batch_size=16,
            available=False,
            reason="embedding_not_configured",
            provider=None,
            config=config,
        )

    provider_name = str(described.get("provider") or "dashscope").strip().lower()
    protocol = described.get("protocol")
    base_url = described.get("base_url")
    model = str(described.get("model") or "").strip()
    params = described.get("params") if isinstance(described.get("params"), dict) else {}
    capability = described.get("capability") if isinstance(described.get("capability"), dict) else {}
    config = {
        "provider": provider_name,
        "protocol": protocol,
        "base_url": base_url,
        "model": model,
        "params": params,
        "capability": capability,
        "capability_overrides": described.get("capability_overrides"),
        "custom_model": bool(described.get("custom_model", False)),
    }
    signature = hashlib.sha256(_json_dump(config).encode("utf-8")).hexdigest()
    dim = 1024
    for candidate in (
        params.get("embedding_dim"),
        capability.get("embedding_dim"),
        getattr(settings, "embedding_dim", None),
    ):
        if candidate:
            try:
                dim = max(1, int(candidate))
                break
            except (TypeError, ValueError):
                continue
    batch = 16
    for candidate in (params.get("batch_size"), getattr(settings, "embedding_batch_size", None)):
        if candidate:
            try:
                batch = max(1, int(candidate))
                break
            except (TypeError, ValueError):
                continue
    api_key_set = bool(described.get("api_key_set"))
    raw_entry_key = str(entry.get("api_key") or "").strip() if isinstance(entry, dict) else ""
    available = bool(model) and (api_key_set or bool(raw_entry_key) or provider_name == "ollama")
    provider = None
    reason = None
    if available:
        from app.services.embedding_service import DashScopeEmbeddingProvider

        provider = DashScopeEmbeddingProvider(model=model, dim=dim)
    else:
        reason = "embedding_not_configured"
    return EmbeddingRuntime(
        signature=signature,
        model=model,
        dim=dim,
        batch_size=batch,
        available=available,
        reason=reason,
        provider=provider,
        config=config,
    )


@dataclass(slots=True)
class AssetRecord:
    id: str
    type: str
    kind: str
    name: str
    description: str
    tags: list[str]
    format: str | None
    mime_type: str | None
    size: int | None
    duration_ms: int | None
    manifest_id: str | None
    manifest_category: str | None
    extra: dict[str, Any]
    structured: dict[str, Any]
    search_text: str
    raw: dict[str, Any]
    content_hash: str


def _row_to_record(row: LibraryAsset) -> AssetRecord:
    def load_json(text: str | None, fallback: Any) -> Any:
        try:
            parsed = json.loads(text or "")
        except (TypeError, ValueError):
            return fallback
        return parsed if isinstance(parsed, type(fallback)) else fallback

    return AssetRecord(
        id=row.id,
        type=row.type,
        kind=row.kind,
        name=row.name,
        description=row.description or "",
        tags=load_json(row.tags_json, []),
        format=row.format,
        mime_type=row.mime_type,
        size=row.size,
        duration_ms=row.duration_ms,
        manifest_id=row.manifest_id,
        manifest_category=row.manifest_category,
        extra=load_json(row.extra_json, {}),
        structured=load_json(row.structured_json, {}),
        search_text=row.search_text or "",
        raw=load_json(row.raw_json, {}),
        content_hash=row.content_hash,
    )


def _row_embedding_text(row: LibraryAsset) -> str:
    try:
        tags = json.loads(row.tags_json or "[]")
    except (TypeError, ValueError):
        tags = []
    try:
        structured = json.loads(row.structured_json or "{}")
    except (TypeError, ValueError):
        structured = {}
    return build_embedding_text(
        name=row.name,
        description=row.description,
        tags=tags if isinstance(tags, list) else [],
        structured=structured if isinstance(structured, dict) else {},
    )


_ENGINE_LOCK = threading.Lock()
_FALLBACK_ENGINES: dict[str, Any] = {}


def build_fallback_factory(cache_dir: Path | str):
    """Local SQLite file used by AssetCatalog when no session factory is injected."""

    cache_path = Path(cache_dir)
    cache_path.mkdir(parents=True, exist_ok=True)
    db_path = (cache_path / "asset_library.db").resolve()
    key = db_path.as_posix()
    with _ENGINE_LOCK:
        engine = _FALLBACK_ENGINES.get(key)
        if engine is None:
            engine = build_sqlite_engine(f"sqlite+pysqlite:///{key}")
            from app.db.session import Base

            Base.metadata.create_all(bind=engine, tables=list(LIBRARY_TABLES))
            _FALLBACK_ENGINES[key] = engine
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


class LocalLibraryIndex:
    def __init__(self, session_factory, settings: Any) -> None:
        self.session_factory = session_factory
        self.settings = settings
        self._lock = threading.RLock()

    # --- Meta / reads ----------------------------------------------------

    def get_meta(self) -> dict[str, Any] | None:
        with self.session_factory() as db:
            row = db.get(LibrarySyncMeta, 1)
            if row is None:
                return None
            return {
                "base_url": row.base_url or "",
                "synced_at": as_utc(row.synced_at),
                "generated_at": row.generated_at,
            }

    def asset_count(self) -> int:
        with self.session_factory() as db:
            return int(db.query(LibraryAsset).count())

    def asset_counts_by_type(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        with self.session_factory() as db:
            rows = db.execute(
                select(LibraryAsset.type, LibraryAsset.id)
            ).all()
            for asset_type, _asset_id in rows:
                counts[asset_type] = counts.get(asset_type, 0) + 1
        return counts

    def list_type_rows(self) -> list[dict[str, Any]]:
        with self.session_factory() as db:
            rows = db.scalars(select(LibraryType).order_by(LibraryType.type)).all()
            result = []
            for row in rows:
                result.append(
                    {
                        "type": row.type,
                        "display_name": row.display_name,
                        "supported_kinds": self._load_list(row.supported_kinds_json),
                        "allowed_formats": self._load_list(row.allowed_formats_json),
                        "preview_type": row.preview_type,
                        "manifest_kind": row.manifest_kind,
                        "manifest_schema_id": row.manifest_schema_id,
                    }
                )
            return result

    @staticmethod
    def _load_list(text: str | None) -> list[str]:
        try:
            parsed = json.loads(text or "[]")
        except (TypeError, ValueError):
            return []
        return [str(item) for item in parsed] if isinstance(parsed, list) else []

    def get_raw(self, asset_id: str) -> dict[str, Any] | None:
        with self.session_factory() as db:
            row = db.get(LibraryAsset, asset_id)
            if row is None:
                return None
            try:
                parsed = json.loads(row.raw_json or "{}")
            except (TypeError, ValueError):
                return None
            return parsed if isinstance(parsed, dict) else None

    def load_records(self, asset_type: str | None = None) -> list[AssetRecord]:
        with self.session_factory() as db:
            stmt = select(LibraryAsset)
            if asset_type:
                stmt = stmt.where(LibraryAsset.type == asset_type)
            rows = db.scalars(stmt.order_by(LibraryAsset.id)).all()
            return [_row_to_record(row) for row in rows]

    def get_record(self, asset_id: str) -> AssetRecord | None:
        with self.session_factory() as db:
            row = db.get(LibraryAsset, asset_id)
            if row is None:
                return None
            return _row_to_record(row)

    def load_records_by_ids(self, asset_ids: list[str]) -> dict[str, AssetRecord]:
        if not asset_ids:
            return {}
        with self.session_factory() as db:
            rows = db.scalars(
                select(LibraryAsset).where(LibraryAsset.id.in_(list(asset_ids)))
            ).all()
            return {row.id: _row_to_record(row) for row in rows}

    # --- Sync ------------------------------------------------------------

    def sync_payload(
        self,
        *,
        assets_by_type: dict[str, dict[str, Any]],
        types_payload: dict[str, Any] | None,
        base_url: str,
        generated_at: str | None = None,
        synced_at: datetime | None = None,
        with_embeddings: bool = True,
    ) -> dict[str, Any]:
        now = as_utc(synced_at) or utc_now()
        normalized_by_id: dict[str, NormalizedAsset] = {}
        for fallback_type, payload in assets_by_type.items():
            if not isinstance(payload, dict):
                continue
            assets = payload.get("assets")
            if not isinstance(assets, list):
                continue
            for raw_item in assets:
                norm = normalize_item(raw_item, fallback_type=fallback_type)
                if norm is None:
                    logger.debug("Ignoring malformed asset library item")
                    continue
                normalized_by_id[norm.id] = norm

        added = updated = deleted = unchanged = 0
        with self._lock:
            with self.session_factory() as db:
                try:
                    old_meta = db.get(LibrarySyncMeta, 1)
                    if (
                        old_meta is not None
                        and old_meta.base_url
                        and old_meta.base_url != base_url
                    ):
                        db.execute(delete(LibraryAssetVector))
                    existing = {
                        row.id: row
                        for row in db.scalars(select(LibraryAsset)).all()
                    }
                    seen: set[str] = set()
                    for asset_id, norm in normalized_by_id.items():
                        seen.add(asset_id)
                        fields = {
                            "type": norm.type,
                            "kind": norm.kind,
                            "name": norm.name,
                            "description": norm.description,
                            "tags_json": json.dumps(norm.tags, ensure_ascii=False),
                            "format": norm.format,
                            "mime_type": norm.mime_type,
                            "size": norm.size,
                            "duration_ms": norm.duration_ms,
                            "manifest_id": norm.manifest_id,
                            "manifest_category": norm.manifest_category,
                            "extra_json": json.dumps(norm.extra, ensure_ascii=False, sort_keys=True),
                            "structured_json": json.dumps(
                                norm.structured, ensure_ascii=False, sort_keys=True
                            ),
                            "search_text": norm.search_text,
                            "content_hash": norm.content_hash,
                            "raw_json": norm.raw_json,
                            "synced_at": now,
                        }
                        row = existing.get(asset_id)
                        if row is None:
                            db.add(LibraryAsset(id=asset_id, updated_at=now, **fields))
                            added += 1
                            continue
                        if row.content_hash == norm.content_hash:
                            unchanged += 1
                            continue
                        old_embed_hash = text_hash(_row_embedding_text(row))
                        for key, value in fields.items():
                            setattr(row, key, value)
                        row.updated_at = now
                        new_embed_hash = text_hash(
                            build_embedding_text(
                                name=norm.name,
                                description=norm.description,
                                tags=norm.tags,
                                structured=norm.structured,
                            )
                        )
                        if old_embed_hash != new_embed_hash:
                            db.execute(
                                delete(LibraryAssetVector).where(
                                    LibraryAssetVector.asset_id == asset_id
                                )
                            )
                        updated += 1

                    for asset_id, row in existing.items():
                        if asset_id in seen:
                            continue
                        db.execute(
                            delete(LibraryAssetVector).where(
                                LibraryAssetVector.asset_id == asset_id
                            )
                        )
                        db.delete(row)
                        deleted += 1

                    if types_payload is not None and isinstance(types_payload, dict):
                        raw_types = types_payload.get("types")
                        if isinstance(raw_types, list):
                            seen_types: set[str] = set()
                            for raw_type in raw_types:
                                if not isinstance(raw_type, dict):
                                    continue
                                type_name = _as_text(raw_type.get("type"))
                                if not type_name or not type_name.strip():
                                    continue
                                type_name = type_name.strip()
                                seen_types.add(type_name)
                                type_row = db.get(LibraryType, type_name)
                                values = {
                                    "display_name": _as_text(raw_type.get("display_name"))
                                    or type_name,
                                    "supported_kinds_json": json.dumps(
                                        _normalize_tags(raw_type.get("supported_kinds")),
                                        ensure_ascii=False,
                                    ),
                                    "allowed_formats_json": json.dumps(
                                        _normalize_tags(raw_type.get("allowed_formats")),
                                        ensure_ascii=False,
                                    ),
                                    "preview_type": _as_text(raw_type.get("preview_type")),
                                    "manifest_kind": _as_text(raw_type.get("manifest_kind")),
                                    "manifest_schema_id": _as_text(
                                        raw_type.get("manifest_schema_id")
                                    ),
                                    "raw_json": json.dumps(raw_type, ensure_ascii=False),
                                    "last_synced_at": now,
                                }
                                if type_row is None:
                                    db.add(LibraryType(type=type_name, **values))
                                else:
                                    for key, value in values.items():
                                        setattr(type_row, key, value)
                            for stale_type in db.scalars(select(LibraryType)).all():
                                if stale_type.type not in seen_types:
                                    db.delete(stale_type)

                    meta = db.get(LibrarySyncMeta, 1)
                    if meta is None:
                        meta = LibrarySyncMeta(id=1, base_url=base_url)
                        db.add(meta)
                    meta.base_url = base_url
                    meta.synced_at = now
                    if generated_at is not None:
                        meta.generated_at = generated_at
                    db.commit()
                except Exception:
                    db.rollback()
                    raise

        embed_result = {"embedded": 0, "degraded": False, "reason": None}
        if with_embeddings:
            try:
                embed_result = self.recompute_embeddings()
            except Exception:
                logger.warning("Asset library embedding backfill failed", exc_info=True)
                embed_result = {
                    "embedded": 0,
                    "degraded": True,
                    "reason": "embedding_failed",
                }
        return {
            "added": added,
            "updated": updated,
            "deleted": deleted,
            "unchanged": unchanged,
            "total": len(normalized_by_id),
            **embed_result,
        }

    # --- Embeddings ------------------------------------------------------

    def recompute_embeddings(
        self,
        *,
        runtime: EmbeddingRuntime | None = None,
        limit: int | None = None,
    ) -> dict[str, Any]:
        runtime = runtime or resolve_embedding_runtime(self.settings)
        if not runtime.available:
            return {
                "embedded": 0,
                "degraded": True,
                "reason": runtime.reason or "embedding_not_configured",
                "signature": runtime.signature,
            }
        with self.session_factory() as db:
            rows = db.scalars(select(LibraryAsset)).all()
            vectors = {
                row.asset_id: (row.config_signature, row.text_hash)
                for row in db.scalars(select(LibraryAssetVector)).all()
            }
            missing: list[tuple[str, str, str]] = []
            for row in rows:
                embed_text = _row_embedding_text(row)
                digest = text_hash(embed_text)
                current = vectors.get(row.id)
                if (
                    current is not None
                    and current[0] == runtime.signature
                    and current[1] == digest
                ):
                    continue
                missing.append((row.id, embed_text, digest))
        if limit is not None:
            missing = missing[: max(0, int(limit))]
        if not missing:
            return {
                "embedded": 0,
                "degraded": False,
                "reason": None,
                "signature": runtime.signature,
            }
        try:
            embedded_vectors = runtime.embed([item[1] for item in missing], "document")
        except Exception as error:
            logger.warning("Asset library embedding unavailable: %s", error)
            return {
                "embedded": 0,
                "degraded": True,
                "reason": str(error) or type(error).__name__,
                "signature": runtime.signature,
            }
        now = utc_now()
        with self.session_factory() as db:
            try:
                for (asset_id, _text, digest), vector in zip(missing, embedded_vectors):
                    packed = np.asarray(vector, dtype="<f4").tobytes()
                    row = db.get(LibraryAssetVector, asset_id)
                    if row is None:
                        row = LibraryAssetVector(
                            asset_id=asset_id,
                            config_signature=runtime.signature,
                            model=runtime.model,
                            dim=runtime.dim,
                            text_hash=digest,
                            embedding=packed,
                            created_at=now,
                        )
                        db.add(row)
                    else:
                        row.config_signature = runtime.signature
                        row.model = runtime.model
                        row.dim = runtime.dim
                        row.text_hash = digest
                        row.embedding = packed
                        row.created_at = now
                db.commit()
            except Exception:
                db.rollback()
                raise
        return {
            "embedded": len(missing),
            "degraded": False,
            "reason": None,
            "signature": runtime.signature,
        }

    def load_vectors(self, signature: str) -> dict[str, np.ndarray]:
        vectors: dict[str, np.ndarray] = {}
        with self.session_factory() as db:
            rows = db.scalars(
                select(LibraryAssetVector).where(
                    LibraryAssetVector.config_signature == signature
                )
            ).all()
            for row in rows:
                array = np.frombuffer(row.embedding, dtype="<f4")
                if array.size != row.dim:
                    continue
                vectors[row.asset_id] = array.astype(np.float32, copy=True)
        return vectors

    def vector_count(self, signature: str | None = None) -> int:
        with self.session_factory() as db:
            stmt = select(LibraryAssetVector)
            if signature is not None:
                stmt = stmt.where(LibraryAssetVector.config_signature == signature)
            return len(db.scalars(stmt).all())

    # --- Usage history ---------------------------------------------------

    def project_used_ids(self, project_id: str) -> set[str]:
        if not project_id:
            return set()
        with self.session_factory() as db:
            rows = db.execute(
                select(LibraryAssetUsage.library_asset_id).where(
                    LibraryAssetUsage.project_id == project_id
                )
            ).all()
            return {row[0] for row in rows if row[0]}

    def all_usage(self) -> list[tuple[str, str, datetime]]:
        with self.session_factory() as db:
            rows = db.scalars(select(LibraryAssetUsage)).all()
            result: list[tuple[str, str, datetime]] = []
            for row in rows:
                used_at = as_utc(row.used_at)
                if used_at is None:
                    continue
                result.append((row.library_asset_id, row.project_id, used_at))
            return result


def record_asset_usage(
    db: Session,
    *,
    library_asset_id: str,
    project_id: str,
    asset_type: str | None = None,
    now: datetime | None = None,
) -> bool:
    """Record one (asset, project) usage; duplicate imports in a project are ignored."""

    if not library_asset_id or not project_id:
        return False
    used_at = as_utc(now) or utc_now()
    try:
        from sqlalchemy.dialects.sqlite import insert as sqlite_insert

        statement = (
            sqlite_insert(LibraryAssetUsage)
            .values(
                library_asset_id=library_asset_id,
                project_id=project_id,
                asset_type=asset_type,
                used_at=used_at,
            )
            .on_conflict_do_nothing(
                index_elements=["library_asset_id", "project_id"]
            )
        )
        result = db.execute(statement)
        db.commit()
        return bool(result.rowcount)
    except Exception:
        try:
            db.rollback()
        except Exception:
            pass
        logger.warning("Could not record asset usage history", exc_info=True)
        return False
