"""Embedding providers, cache and batching.

The HTTP call itself (endpoint resolution, protocol, retry, text_type fallback
and dimension validation) lives in ``model_gateway.embed()``. This module keeps
the business side: the provider protocol, the SQL cache, batching, vector
normalisation and the ``EmbeddingError`` contract the API already maps.

Nothing here logs the key, request bodies or full responses.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Protocol

from sqlalchemy import insert, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.models.analysis import EmbeddingCache
from model_gateway import (
    EmbeddingDimMismatchError,
    ModelGatewayError,
    ModelNotConfiguredError,
    Purpose,
)

logger = logging.getLogger(__name__)

#: Shown whenever the gateway reports the embedding purpose is not configured.
_NOT_CONFIGURED_MESSAGE = (
    "未配置「向量」模型的 API Key：请在「设置 → 模型服务」填写后重试"
)


class EmbeddingError(RuntimeError):
    """Raised when an embedding cannot be produced."""


class EmbeddingProvider(Protocol):
    def embed(self, texts: list[str], text_type: str) -> list[list[float]]:
        ...


def text_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def normalize(vector: list[float]) -> list[float]:
    norm = math.sqrt(sum(float(value) * float(value) for value in vector))
    if not math.isfinite(norm) or norm <= 0:
        raise EmbeddingError("Embedding 向量无法归一化")
    return [float(value) / norm for value in vector]


@dataclass(slots=True)
class EmbeddingResult:
    vectors: list[list[float]]
    cache_hits: int = 0
    api_calls: int = 0
    dim: int = 1024


@dataclass(slots=True)
class FakeEmbeddingProvider:
    """Deterministic provider used by tests and offline smoke checks."""

    dim: int = 1024
    calls: list[int] = field(default_factory=list)

    def embed(self, texts: list[str], text_type: str) -> list[list[float]]:
        self.calls.append(len(texts))
        vectors: list[list[float]] = []
        for text in texts:
            seed = hashlib.sha256(text.encode("utf-8")).digest()
            values: list[float] = []
            counter = 0
            while len(values) < self.dim:
                block = hashlib.sha256(seed + counter.to_bytes(4, "big")).digest()
                for byte in block:
                    values.append((byte / 127.5) - 1.0)
                counter += 1
            vectors.append(normalize(values[: self.dim]))
        return vectors


class DashScopeEmbeddingProvider:
    """Gateway-backed embedding provider.

    The class name, constructor signature and ``embed(texts, text_type)``
    protocol are kept so every existing call site keeps working; the request
    itself (protocol selection, retry, text_type fallback, dimension check) is
    delegated to ``model_gateway.embed(purpose=EMBEDDING)``.

    ``api_key``, ``api_key_getter``, ``endpoint``, ``instruct``, ``timeout_seconds``
    and ``max_retries`` are accepted for backwards compatibility only: the
    gateway resolves endpoint, key, model and timeouts from
    storage/model_settings.json.
    """

    def __init__(
        self,
        *,
        api_key: str = "",
        api_key_getter: Callable[[], str] | None = None,
        model: str,
        dim: int,
        endpoint: str = "",
        instruct: str = "",
        timeout_seconds: float = 60.0,
        max_retries: int = 3,
        gateway: Any = None,
    ) -> None:
        self.api_key = api_key
        self.api_key_getter = api_key_getter
        self.model = model
        self.dim = dim
        self.endpoint = endpoint
        self.instruct = instruct
        self.timeout_seconds = timeout_seconds
        self.max_retries = max(1, max_retries)
        self._gateway = gateway

    def _gateway_or_default(self) -> Any:
        if self._gateway is not None:
            return self._gateway
        # Imported lazily: the provider must stay importable in the analysis
        # helper scripts that never build the FastAPI dependency graph.
        from app.api.deps import get_model_gateway

        gateway = get_model_gateway()
        self._gateway = gateway
        return gateway

    @staticmethod
    def _translate(error: ModelGatewayError) -> EmbeddingError:
        if isinstance(error, ModelNotConfiguredError):
            message = str(error.message or "").strip()
            if message and "设置 → 模型服务" in message:
                return EmbeddingError(message)
            return EmbeddingError(_NOT_CONFIGURED_MESSAGE)
        if isinstance(error, EmbeddingDimMismatchError):
            # The gateway message already carries "期望 N，实际 M" plus the
            # "向量列固定 1024 维" migration hint; keep it verbatim.
            message = str(error.message or "").strip()
            if message.startswith("Embedding 维度不符"):
                return EmbeddingError(message)
            return EmbeddingError(f"Embedding 维度不符：{message}")
        return EmbeddingError(f"Embedding 请求失败：{error.message}")

    def embed(self, texts: list[str], text_type: str) -> list[list[float]]:
        if not texts:
            return []
        gateway = self._gateway_or_default()
        try:
            result = gateway.embed(
                texts=list(texts),
                purpose=Purpose.EMBEDDING,
                text_type=text_type,
            )
        except ModelNotConfiguredError as error:
            logger.info("embedding model is not configured: %s", error.code)
            raise self._translate(error) from error
        except EmbeddingDimMismatchError as error:
            logger.warning("embedding dimension mismatch")
            raise self._translate(error) from error
        except ModelGatewayError as error:
            logger.warning("embedding gateway call failed: %s", error.code)
            raise self._translate(error) from error
        vectors = [list(vector) for vector in result.vectors]
        if len(vectors) != len(texts):
            raise EmbeddingError(
                f"Embedding 数量不符：期望 {len(texts)}，实际 {len(vectors)}"
            )
        for vector in vectors:
            if len(vector) != self.dim:
                raise EmbeddingError(
                    f"Embedding 维度不符：期望 {self.dim}，实际 {len(vector)}"
                )
        return [normalize([float(value) for value in vector]) for vector in vectors]


class EmbeddingService:
    def __init__(
        self,
        *,
        provider: EmbeddingProvider,
        session_factory: sessionmaker[Session],
        model: str,
        dim: int,
        batch_size: int = 16,
        enable_cache: bool = True,
    ) -> None:
        self.provider = provider
        self.session_factory = session_factory
        self.model = model
        self.dim = dim
        self.batch_size = max(1, batch_size)
        self.enable_cache = enable_cache

    def embed_texts(self, texts: list[str], text_type: str = "document") -> EmbeddingResult:
        if not texts:
            return EmbeddingResult(vectors=[], dim=self.dim)
        normalized_texts = [str(text) for text in texts]
        unique: dict[str, str] = {}
        for text in normalized_texts:
            unique.setdefault(text_sha256(text), text)
        hashes = list(unique)

        cached: dict[str, list[float]] = {}
        cache_hits = 0
        if self.enable_cache:
            with self.session_factory() as db:
                rows = db.scalars(
                    select(EmbeddingCache).where(
                        EmbeddingCache.text_sha256.in_(hashes),
                        EmbeddingCache.model == self.model,
                        EmbeddingCache.dim == self.dim,
                    )
                ).all()
                for row in rows:
                    cached[row.text_sha256] = [float(value) for value in row.embedding]
            cache_hits = len(cached)

        missing = [digest for digest in hashes if digest not in cached]
        api_calls = 0
        if missing:
            for start in range(0, len(missing), self.batch_size):
                batch_hashes = missing[start : start + self.batch_size]
                batch_texts = [unique[digest] for digest in batch_hashes]
                vectors = self.provider.embed(batch_texts, text_type)
                api_calls += 1
                if len(vectors) != len(batch_texts):
                    raise EmbeddingError("Embedding 返回数量与请求不一致")
                prepared: list[tuple[str, str, list[float]]] = []
                for digest, text, vector in zip(batch_hashes, batch_texts, vectors):
                    if len(vector) != self.dim:
                        raise EmbeddingError(
                            f"Embedding 维度不符：期望 {self.dim}，实际 {len(vector)}"
                        )
                    normalized = normalize([float(value) for value in vector])
                    cached[digest] = normalized
                    prepared.append((digest, text, normalized))
                if self.enable_cache:
                    self._store_cache(prepared)

        vectors = [cached[text_sha256(text)] for text in normalized_texts]
        return EmbeddingResult(
            vectors=vectors,
            cache_hits=cache_hits,
            api_calls=api_calls,
            dim=self.dim,
        )

    def _store_cache(self, prepared: list[tuple[str, str, list[float]]]) -> None:
        if not prepared:
            return
        with self.session_factory() as db:
            # One batched lookup instead of one SELECT per row. A full ingest
            # can prepare thousands of chunks, and the old per-row db.get()
            # dominated the cache write.
            digests = [digest for digest, _text, _vector in prepared]
            existing = set(
                db.scalars(
                    select(EmbeddingCache.text_sha256).where(
                        EmbeddingCache.text_sha256.in_(digests),
                        EmbeddingCache.model == self.model,
                        EmbeddingCache.dim == self.dim,
                    )
                ).all()
            )
            rows = [
                {
                    "text_sha256": digest,
                    "model": self.model,
                    "dim": self.dim,
                    "embedding": vector,
                }
                for digest, _text, vector in prepared
                if digest not in existing
            ]
            if rows:
                # Core executemany avoids the ORM unit-of-work overhead for
                # what is a pure append-only cache table.
                db.execute(insert(EmbeddingCache), rows)
            try:
                db.commit()
            except Exception:
                # A concurrent worker may have inserted the same text. The
                # vector is already available for this run; a cache miss on
                # the next run is acceptable.
                db.rollback()
                logger.warning("Embedding cache write skipped after a conflict")


def resolve_embedding_api_key(settings: Settings) -> str:
    """Legacy credential lookup kept for compatibility.

    .. deprecated::
        Embedding credentials now live in storage/model_settings.json and are
        resolved by ``model_gateway``. This helper reads ``EMBEDDING_API_KEY``
        and analysis_engine/api_keys.json, which the runtime no longer uses
        (only the one-time legacy migration does). It is kept so external
        scripts and older tests keep importing.
    """

    if settings.embedding_api_key.strip():
        return settings.embedding_api_key.strip()
    path = Path(settings.analysis_api_keys_file)
    if not path.is_file():
        raise EmbeddingError(
            f"未配置 EMBEDDING_API_KEY，且找不到 {path.name}"
        )
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise EmbeddingError("读取 Embedding API key 失败") from error
    dashscope = payload.get("dashscope") if isinstance(payload, dict) else None
    key = dashscope.get("api_key") if isinstance(dashscope, dict) else None
    if isinstance(key, str) and key.strip():
        return key.strip()
    raise EmbeddingError("api_keys.json 中缺少 dashscope.api_key")


def _describe_embedding() -> dict[str, Any]:
    """``gateway.describe("embedding")`` when the gateway is already wired.

    Never calls ``ensure_model_gateway()``: building the service must not
    trigger the first-start legacy migration, and unit tests build it without
    any configured store. Returns ``{}`` when the gateway is unavailable.
    """

    try:
        from model_gateway import get_gateway, get_store

        get_store()  # raises RuntimeError when no store was configured
        payload = get_gateway().describe("embedding")
    except Exception:  # noqa: BLE001 - "not wired yet" is a normal state here
        return {}
    return payload if isinstance(payload, dict) else {}


def _embedding_runtime_params(settings: Settings) -> tuple[str, int, int]:
    """Resolve (model, dim, batch_size) from the gateway, falling back to Settings.

    The gateway store is the source of truth once wired; the Settings fields
    remain the fallback so tests (and tools) can construct the service from a
    bare Settings object.
    """

    described = _describe_embedding()
    params = described.get("params")
    params = params if isinstance(params, dict) else {}

    model = str(described.get("model") or "").strip() or str(
        getattr(settings, "embedding_model", "") or ""
    ).strip()

    dim = 1024
    for candidate in (
        params.get("embedding_dim"),
        getattr(settings, "embedding_dim", None),
        described.get("capability", {}).get("embedding_dim")
        if isinstance(described.get("capability"), dict)
        else None,
    ):
        if candidate:
            try:
                dim = max(1, int(candidate))
                break
            except (TypeError, ValueError):
                continue

    batch_size = 16
    for candidate in (params.get("batch_size"), getattr(settings, "embedding_batch_size", None)):
        if candidate:
            try:
                batch_size = max(1, int(candidate))
                break
            except (TypeError, ValueError):
                continue
    return model, dim, batch_size


def create_embedding_service(
    settings: Settings,
    session_factory: sessionmaker[Session],
) -> EmbeddingService:
    provider_name = (getattr(settings, "embedding_provider", "") or "dashscope").lower()
    if provider_name == "fake":
        # Offline / test provider: nothing gateway-backed, keep the Settings
        # values exactly as before.
        return EmbeddingService(
            provider=FakeEmbeddingProvider(dim=settings.embedding_dim),
            session_factory=session_factory,
            model=settings.embedding_model,
            dim=settings.embedding_dim,
            batch_size=settings.embedding_batch_size,
        )

    provider: EmbeddingProvider = DashScopeEmbeddingProvider(
        model=settings.embedding_model,
        dim=settings.embedding_dim,
        endpoint=settings.embedding_endpoint,
        instruct=settings.embedding_instruct,
    )
    # The gateway store is the source of truth once wired; Settings fields are
    # the fallback when it is not.
    model, dim, batch_size = _embedding_runtime_params(settings)
    return EmbeddingService(
        provider=provider,
        session_factory=session_factory,
        model=model or settings.embedding_model,
        dim=dim,
        batch_size=batch_size,
    )