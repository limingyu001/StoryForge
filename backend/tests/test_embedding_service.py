from __future__ import annotations

import math

import pytest
from sqlalchemy import select

from app.models.analysis import EmbeddingCache
from app.services.embedding_service import (
    EmbeddingError,
    EmbeddingService,
    FakeEmbeddingProvider,
    normalize,
)


def _service(sqlite_factory, provider, *, batch_size: int = 16) -> EmbeddingService:
    return EmbeddingService(
        provider=provider,
        session_factory=sqlite_factory,
        model="fake-embedding",
        dim=1024,
        batch_size=batch_size,
    )


def test_embedding_shape_and_normalization(sqlite_factory) -> None:
    provider = FakeEmbeddingProvider(dim=1024)
    service = _service(sqlite_factory, provider)
    result = service.embed_texts(["甲", "乙", "甲"])
    assert len(result.vectors) == 3
    assert all(len(vector) == 1024 for vector in result.vectors)
    for vector in result.vectors:
        assert math.isclose(sum(value * value for value in vector), 1.0, rel_tol=1e-6)
    assert result.vectors[0] == result.vectors[2]
    assert provider.calls == [2]


def test_cache_hit_avoids_second_api_call(sqlite_factory) -> None:
    provider = FakeEmbeddingProvider(dim=1024)
    service = _service(sqlite_factory, provider)
    first = service.embed_texts(["缓存文本"], text_type="document")
    assert first.api_calls == 1
    second = service.embed_texts(["缓存文本"], text_type="document")
    assert second.api_calls == 0
    assert second.cache_hits == 1
    with sqlite_factory() as db:
        rows = db.scalars(select(EmbeddingCache)).all()
    assert len(rows) == 1
    assert rows[0].dim == 1024


def test_batch_size(sqlite_factory) -> None:
    provider = FakeEmbeddingProvider(dim=1024)
    service = _service(sqlite_factory, provider, batch_size=16)
    service.embed_texts([f"文本-{index}" for index in range(33)])
    assert provider.calls == [16, 16, 1]


class WrongDimProvider:
    def embed(self, texts: list[str], text_type: str) -> list[list[float]]:
        return [[0.1] * 3 for _ in texts]


def test_wrong_dimension_is_rejected(sqlite_factory) -> None:
    service = _service(sqlite_factory, WrongDimProvider())
    with pytest.raises(EmbeddingError):
        service.embed_texts(["维度错误"])


def test_normalize_rejects_zero_vector() -> None:
    with pytest.raises(EmbeddingError):
        normalize([0.0, 0.0])