"""Embedding providers, cache and batching.

The provider abstraction keeps the vector pipeline testable without network
access. Credentials are resolved from ``EMBEDDING_API_KEY`` first, then from
the analysis engine's ``api_keys.json``. Nothing here logs the key, request
bodies or full responses.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Protocol

import httpx
from sqlalchemy import insert, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.models.analysis import EmbeddingCache

logger = logging.getLogger(__name__)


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
    def __init__(
        self,
        *,
        api_key: str = "",
        api_key_getter: Callable[[], str] | None = None,
        model: str,
        dim: int,
        endpoint: str,
        instruct: str = "",
        timeout_seconds: float = 60.0,
        max_retries: int = 3,
    ) -> None:
        self.api_key = api_key
        self.api_key_getter = api_key_getter
        self.model = model
        self.dim = dim
        self.endpoint = endpoint
        self.instruct = instruct
        self.timeout_seconds = timeout_seconds
        self.max_retries = max(1, max_retries)
        self._supports_text_type = True

    def _resolve_api_key(self) -> str:
        if self.api_key:
            return self.api_key
        if self.api_key_getter is not None:
            self.api_key = self.api_key_getter()
        if not self.api_key:
            raise EmbeddingError("缺少 Embedding API key")
        return self.api_key

    def embed(self, texts: list[str], text_type: str) -> list[list[float]]:
        if not texts:
            return []
        self._resolve_api_key()
        last_error: Exception | None = None
        for attempt in range(1, self.max_retries + 1):
            try:
                return self._request(texts, text_type)
            except EmbeddingError:
                raise
            except httpx.HTTPStatusError as error:
                status = error.response.status_code
                last_error = error
                # A model that predates text_type should still be usable.
                if status == 400 and self._supports_text_type:
                    logger.info("Embedding endpoint rejected text_type; retrying without it")
                    self._supports_text_type = False
                    continue
                if status not in (408, 429) and status < 500:
                    raise EmbeddingError(f"Embedding 请求失败（HTTP {status}）") from error
                logger.warning(
                    "embedding request failed status=%s attempt=%s/%s",
                    status,
                    attempt,
                    self.max_retries,
                )
            except (httpx.HTTPError, ValueError) as error:
                last_error = error
                logger.warning(
                    "embedding request failed type=%s attempt=%s/%s",
                    type(error).__name__,
                    attempt,
                    self.max_retries,
                )
            if attempt < self.max_retries:
                time.sleep(2.0 * (2 ** (attempt - 1)))
        raise EmbeddingError("Embedding 请求多次失败") from last_error

    def _request(self, texts: list[str], text_type: str) -> list[list[float]]:
        parameters: dict[str, Any] = {}
        if self._supports_text_type:
            parameters["text_type"] = text_type
        if self.instruct:
            parameters["instruct"] = self.instruct
        body: dict[str, Any] = {
            "model": self.model,
            "input": {"texts": texts},
        }
        if parameters:
            body["parameters"] = parameters
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        logger.info(
            "embedding request model=%s batch=%d text_type=%s",
            self.model,
            len(texts),
            text_type,
        )
        with httpx.Client(timeout=self.timeout_seconds) as client:
            response = client.post(self.endpoint, headers=headers, json=body)
            response.raise_for_status()
            payload = response.json()
        return self._parse(payload, len(texts))

    def _parse(self, payload: dict[str, Any], expected: int) -> list[list[float]]:
        output = payload.get("output") if isinstance(payload, dict) else None
        candidates: Any = None
        if isinstance(output, dict):
            candidates = output.get("embeddings")
            if candidates is None:
                candidates = output.get("data")
        if candidates is None and isinstance(payload, dict):
            candidates = payload.get("data")
        if not isinstance(candidates, list):
            raise EmbeddingError("Embedding 响应缺少 embeddings")
        ordered: list[tuple[int, list[float]]] = []
        for index, item in enumerate(candidates):
            text_index = index
            vector: Any = item
            if isinstance(item, dict):
                if isinstance(item.get("text_index"), int):
                    text_index = item["text_index"]
                elif isinstance(item.get("index"), int):
                    text_index = item["index"]
                vector = item.get("embedding")
            if not isinstance(vector, list) or not vector:
                raise EmbeddingError("Embedding 响应向量为空")
            if len(vector) != self.dim:
                raise EmbeddingError(
                    f"Embedding 维度不符：期望 {self.dim}，实际 {len(vector)}"
                )
            ordered.append((text_index, [float(value) for value in vector]))
        if len(ordered) != expected:
            raise EmbeddingError(
                f"Embedding 数量不符：期望 {expected}，实际 {len(ordered)}"
            )
        ordered.sort(key=lambda item: item[0])
        return [normalize(vector) for _, vector in ordered]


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


def create_embedding_service(
    settings: Settings,
    session_factory: sessionmaker[Session],
) -> EmbeddingService:
    provider_name = (settings.embedding_provider or "dashscope").lower()
    if provider_name == "fake":
        provider: EmbeddingProvider = FakeEmbeddingProvider(dim=settings.embedding_dim)
    else:
        provider = DashScopeEmbeddingProvider(
            api_key=settings.embedding_api_key.strip(),
            api_key_getter=lambda: resolve_embedding_api_key(settings),
            model=settings.embedding_model,
            dim=settings.embedding_dim,
            endpoint=settings.embedding_endpoint,
            instruct=settings.embedding_instruct,
        )
    return EmbeddingService(
        provider=provider,
        session_factory=session_factory,
        model=settings.embedding_model,
        dim=settings.embedding_dim,
        batch_size=settings.embedding_batch_size,
    )