from __future__ import annotations

import json
import threading
import uuid

import numpy as np
import pytest
from sqlalchemy import select, text

from app.models.analysis import (
    EMBEDDING_BYTES,
    EMBEDDING_DIM as DIM,
    AnalysisChunk,
    AnalysisRun,
    EmbeddingCache,
    EngineStatus,
    IndexStatus,
    embedding_from_bytes,
    embedding_to_bytes,
)
from app.models.media_file import MediaFile
from app.models.project import Project, ProjectStatus
from app.services.asset_content_service import AssetContentService
from app.services.embedding_service import EmbeddingService, normalize
from app.services.media_service import MediaService
from app.services.project_service import ProjectService
from app.services.retrieval_service import RetrievalService
from app.services.vector_cache import (
    VectorMatrixCache,
    build_project_matrix,
)


def _basis(index: int) -> list[float]:
    vector = [0.0] * DIM
    vector[index] = 1.0
    return vector


def _random_vector(seed: int) -> list[float]:
    rng = np.random.default_rng(seed)
    values = rng.standard_normal(DIM).astype(np.float32)
    return normalize([float(value) for value in values])


class FixedProvider:
    def __init__(self, query_vector: list[float]) -> None:
        self.query_vector = query_vector
        self.calls = 0

    def embed(self, texts: list[str], text_type: str) -> list[list[float]]:
        self.calls += len(texts)
        if text_type == "query":
            return [self.query_vector for _ in texts]
        return [_basis(0) for _ in texts]


def _embedding_service(session_factory, query_vector) -> EmbeddingService:
    return EmbeddingService(
        provider=FixedProvider(query_vector),
        session_factory=session_factory,
        model="test",
        dim=DIM,
        batch_size=8,
        enable_cache=False,
    )


def _service(session_factory, query_vector, **kwargs) -> RetrievalService:
    kwargs.setdefault("cache", VectorMatrixCache(max_projects=1))
    return RetrievalService(
        embedding_service=_embedding_service(session_factory, query_vector), **kwargs
    )


def seed_chunks(session_factory, chunks):
    suffix = uuid.uuid4().hex[:12]
    project_id = f"project_{suffix}"
    media_labels = sorted({chunk.get("media", "m0") for chunk in chunks})
    media_ids = {label: f"media_{uuid.uuid4().hex[:12]}" for label in media_labels}
    run_ids = {label: f"run_{uuid.uuid4().hex[:12]}" for label in media_labels}
    with session_factory() as db:
        db.add(
            Project(
                id=project_id,
                name="retrieval-test",
                status=ProjectStatus.ANALYZED.value,
            )
        )
        for label in media_labels:
            db.add(
                MediaFile(
                    id=media_ids[label],
                    project_id=project_id,
                    file_name=f"{label}.mp4",
                    file_path=f"source/{label}.mp4",
                    file_type="video",
                    file_size=1,
                )
            )
        db.commit()
        for label in media_labels:
            db.add(
                AnalysisRun(
                    id=run_ids[label],
                    project_id=project_id,
                    media_id=media_ids[label],
                    engine_status=EngineStatus.SUCCEEDED.value,
                    index_status=IndexStatus.READY.value,
                    progress=100,
                    is_active=True,
                    warnings=[],
                )
            )
        db.commit()
        for index, chunk in enumerate(chunks):
            label = chunk.get("media", "m0")
            db.add(
                AnalysisChunk(
                    run_id=run_ids[label],
                    project_id=project_id,
                    media_id=media_ids[label],
                    chunk_key=chunk.get("key", f"chunk_{index:04d}"),
                    kind=chunk["kind"],
                    ref=chunk.get("ref", f"/ref/{index}"),
                    text=chunk["text"],
                    text_sha256=uuid.uuid4().hex + uuid.uuid4().hex,
                    chunk_metadata=chunk.get(
                        "metadata",
                        {"source_video": f"{label}.mp4", "file": "should-not-leak"},
                    ),
                    embedding=chunk["vector"],
                    embedding_model="test",
                    embedding_dim=DIM,
                    is_active=chunk.get("active", True),
                    start_ms=chunk.get("start"),
                    end_ms=chunk.get("end"),
                )
            )
        db.commit()
    return project_id, media_ids, run_ids


def test_retrieval_filters_order_and_metadata(sqlite_factory) -> None:
    chunks = [
        {
            "key": "overall",
            "kind": "scene",
            "text": "食物展示场景",
            "vector": _basis(0),
            "start": 0,
            "end": 2000,
        },
        {
            "key": "frame",
            "kind": "frame",
            "text": "无关画面",
            "vector": _basis(1),
            "start": 0,
            "end": 1000,
        },
        {
            "key": "other",
            "kind": "scene",
            "text": "另一个视频",
            "vector": _basis(2),
            "media": "m1",
            "start": 0,
            "end": 1000,
        },
        {
            "key": "inactive",
            "kind": "scene",
            "text": "停用块",
            "vector": _basis(0),
            "active": False,
            "start": 0,
            "end": 1000,
        },
        {
            "key": "null_end",
            "kind": "scene",
            "text": "缺结束时间",
            "vector": _basis(3),
            "start": 0,
            "end": None,
        },
        {
            "key": "null_start",
            "kind": "scene",
            "text": "缺开始时间",
            "vector": _basis(4),
            "start": None,
            "end": 1000,
        },
    ]
    project_id, media_ids, _runs = seed_chunks(sqlite_factory, chunks)
    service = _service(sqlite_factory, _basis(0))

    with sqlite_factory() as db:
        results = service.search(db, project_id=project_id, query="食物", top_k=5)
        assert results
        assert results[0]["text"] == "食物展示场景"
        assert results[0]["score"] > 0.99
        assert any(item["media_id"] == media_ids["m0"] for item in results)
        assert all("file" not in item["metadata"] for item in results)
        assert all(item["chunk_key"] != "inactive" for item in results)

        frames = service.search(db, project_id=project_id, query="食物", kinds=["frame"])
        assert frames and all(item["kind"] == "frame" for item in frames)

        by_media = service.search(db, project_id=project_id, query="食物", media_id=media_ids["m1"])
        assert by_media and all(item["media_id"] == media_ids["m1"] for item in by_media)

        # start_ms/end_ms must exclude rows with NULL boundaries like the old SQL.
        by_time = service.search(
            db, project_id=project_id, query="食物", start_ms=1500, end_ms=2500
        )
        assert [item["text"] for item in by_time] == ["食物展示场景"]
        assert all(
            item["span"]["start_ms"] is not None
            and item["span"]["end_ms"] is not None
            and item["span"]["end_ms"] > 1500
            and item["span"]["start_ms"] < 2500
            for item in by_time
        )
        empty = service.search(
            db, project_id=project_id, query="食物", start_ms=5000, end_ms=6000
        )
        assert empty == []
        only_start = service.search(db, project_id=project_id, query="食物", start_ms=500)
        assert all(
            item["span"]["end_ms"] is not None and item["span"]["end_ms"] > 500
            for item in only_start
        )
        assert all(item["text"] != "缺结束时间" for item in only_start)
        only_end = service.search(db, project_id=project_id, query="食物", end_ms=500)
        assert all(
            item["span"]["start_ms"] is not None and item["span"]["start_ms"] < 500
            for item in only_end
        )
        assert all(item["text"] != "缺开始时间" for item in only_end)

        assert service.search(db, project_id=project_id, query="  ") == []
        assert service.search(db, project_id="project_missing", query="食物") == []


def test_retrieval_top_k_quota_and_backfill_order(sqlite_factory) -> None:
    chunks = [
        {
            "key": f"scene_{index:02d}",
            "kind": "scene",
            "text": f"场景{index}",
            "vector": _basis(0),
            "start": 0,
            "end": 1000,
        }
        for index in range(10)
    ]
    chunks.append(
        {
            "key": "frame_low",
            "kind": "frame",
            "text": "低分画面",
            "vector": _basis(1),
            "start": 0,
            "end": 1000,
        }
    )
    project_id, _media_ids, _runs = seed_chunks(sqlite_factory, chunks)
    service = _service(sqlite_factory, _basis(0))
    with sqlite_factory() as db:
        results = service.search(
            db, project_id=project_id, query="食物", kinds=["scene", "frame"], top_k=4
        )
    kinds = [item["kind"] for item in results]
    # quota = ceil(4 / 2) = 2 per modality; only one frame exists, scenes backfill.
    assert kinds.count("frame") == 1
    assert kinds.count("scene") == 3
    scores = [item["score"] for item in results]
    assert scores == sorted(scores, reverse=True)
    assert round(scores[0], 4) == 1.0


def test_streaming_threshold_and_batches_match_full_cache(sqlite_factory) -> None:
    kinds = ("scene", "frame", "utterance")
    chunks = []
    for index in range(23):
        chunks.append(
            {
                "key": f"c{index:02d}",
                "kind": kinds[index % 3],
                "text": f"文本{index}",
                "vector": _random_vector(0) if index in (5, 6) else _random_vector(index),
                "media": "m1" if index % 4 == 0 else "m0",
                "start": None if index % 7 == 0 else index * 1000,
                "end": None if index % 7 == 1 else index * 1000 + 2500,
            }
        )
    project_id, media_ids, _runs = seed_chunks(sqlite_factory, chunks)
    query = _random_vector(99)
    full_cache = VectorMatrixCache()
    full = _service(
        sqlite_factory,
        query,
        cache=full_cache,
        chunk_threshold=1000,
        batch_size=5,
    )
    stream_cache = VectorMatrixCache()
    stream = _service(
        sqlite_factory,
        query,
        cache=stream_cache,
        chunk_threshold=1,
        batch_size=3,
    )
    filters = [
        {},
        {"kinds": ["scene"]},
        {"kinds": ["scene", "frame"]},
        {"media_id": media_ids["m1"]},
        {"start_ms": 3000},
        {"end_ms": 5000},
        {"start_ms": 1000, "end_ms": 6000},
        {
            "media_id": media_ids["m0"],
            "kinds": ["frame", "utterance"],
            "start_ms": 2000,
            "end_ms": 9000,
        },
    ]
    with sqlite_factory() as db:
        for criteria in filters:
            for top_k in (1, 5, 10):
                expected = full.search(
                    db, project_id=project_id, query="query", top_k=top_k, **criteria
                )
                actual = stream.search(
                    db, project_id=project_id, query="query", top_k=top_k, **criteria
                )
                assert actual == expected, (criteria, top_k)
    assert full_cache.hits > 0 and full_cache.misses >= 1
    assert stream_cache.hits == 0 and stream_cache.misses == 0


def test_threshold_boundary_cache_vs_stream(sqlite_factory) -> None:
    chunks = [
        {
            "key": f"c{index:02d}",
            "kind": "scene",
            "text": f"文本{index}",
            "vector": _random_vector(index + 10),
            "start": 0,
            "end": 1000,
        }
        for index in range(5)
    ]
    project_id, _media_ids, _runs = seed_chunks(sqlite_factory, chunks)
    query = _random_vector(7)
    at_threshold_cache = VectorMatrixCache()
    at_threshold = _service(
        sqlite_factory, query, cache=at_threshold_cache, chunk_threshold=5, batch_size=2
    )
    above_threshold_cache = VectorMatrixCache()
    above_threshold = _service(
        sqlite_factory, query, cache=above_threshold_cache, chunk_threshold=4, batch_size=2
    )
    with sqlite_factory() as db:
        left = at_threshold.search(db, project_id=project_id, query="q", top_k=5)
        right = above_threshold.search(db, project_id=project_id, query="q", top_k=5)
    assert left == right
    assert at_threshold_cache.misses == 1 and at_threshold_cache.peek(project_id) is not None
    assert above_threshold_cache.misses == 0 and above_threshold_cache.peek(project_id) is None


def test_vector_cache_hit_miss_invalidate_and_lru(sqlite_factory) -> None:
    chunks = [
        {"key": "a", "kind": "scene", "text": "甲", "vector": _basis(0), "start": 0, "end": 1000}
    ]
    project_a, _, _ = seed_chunks(sqlite_factory, chunks)
    project_b, _, _ = seed_chunks(sqlite_factory, chunks)
    cache = VectorMatrixCache(max_projects=1)
    calls: list[str] = []

    def counting_builder(db, project_id):
        calls.append(project_id)
        return build_project_matrix(db, project_id)

    with sqlite_factory() as db:
        entry, hit = cache.get_or_build(project_a, db, counting_builder)
        assert hit is False and cache.misses == 1 and cache.hits == 0
        assert entry.row_count == 1
        again, hit = cache.get_or_build(project_a, db, counting_builder)
        assert hit is True and again is entry and cache.hits == 1
        assert calls == [project_a]

        cache.invalidate(project_a)
        assert cache.peek(project_a) is None
        rebuilt, hit = cache.get_or_build(project_a, db, counting_builder)
        assert hit is False and calls.count(project_a) == 2
        assert rebuilt is not entry

        cache.get_or_build(project_b, db, counting_builder)
        assert cache.cached_projects() == [project_b]
        _evicted, hit = cache.get_or_build(project_a, db, counting_builder)
        assert hit is False and cache.cached_projects() == [project_a]
        assert calls.count(project_a) == 3


def test_invalidate_during_build_prevents_stale_cache(sqlite_factory) -> None:
    chunks = [
        {"key": "a", "kind": "scene", "text": "甲", "vector": _basis(0), "start": 0, "end": 1000}
    ]
    project_id, _, _ = seed_chunks(sqlite_factory, chunks)
    cache = VectorMatrixCache()
    started = threading.Event()
    release = threading.Event()
    calls: list[str] = []

    def racing_builder(db, pid):
        calls.append(pid)
        if len(calls) == 1:
            started.set()
            assert release.wait(5)
        return build_project_matrix(db, pid)

    result: dict = {}

    def worker():
        with sqlite_factory() as db:
            result["value"] = cache.get_or_build(project_id, db, racing_builder)

    thread = threading.Thread(target=worker)
    thread.start()
    assert started.wait(5)
    cache.invalidate(project_id)
    release.set()
    thread.join(5)
    assert not thread.is_alive()
    entry, hit = result["value"]
    assert hit is False
    assert len(calls) == 2
    assert cache.peek(project_id) is entry


def test_embedding_blob_roundtrip_validation_and_json(sqlite_factory) -> None:
    vector = _random_vector(7)
    packed = embedding_to_bytes(vector)
    assert len(packed) == EMBEDDING_BYTES
    unpacked = embedding_from_bytes(packed)
    assert isinstance(unpacked, list) and len(unpacked) == DIM
    assert json.loads(json.dumps(unpacked)) == unpacked
    assert unpacked == np.asarray(vector, dtype=np.float32).tolist()

    with pytest.raises(ValueError):
        embedding_to_bytes([0.1] * (DIM - 1))
    with pytest.raises(ValueError):
        embedding_to_bytes([float("nan")] * DIM)
    with pytest.raises(ValueError):
        embedding_from_bytes(b"x" * 3)

    project_id, _media_ids, _runs = seed_chunks(
        sqlite_factory,
        [{"key": "a", "kind": "scene", "text": "甲", "vector": vector, "start": 0, "end": 1000}],
    )
    with sqlite_factory() as db:
        raw = db.execute(
            text("SELECT embedding FROM analysis_chunks WHERE project_id = :p"),
            {"p": project_id},
        ).scalar()
        assert isinstance(raw, (bytes, memoryview))
        assert len(raw) == EMBEDDING_BYTES
        chunk = db.scalars(
            select(AnalysisChunk).where(AnalysisChunk.project_id == project_id)
        ).one()
        assert isinstance(chunk.embedding, list)
        assert len(chunk.embedding) == DIM
        json.dumps(chunk.embedding)
        service = EmbeddingService(
            provider=FixedProvider(_basis(0)),
            session_factory=sqlite_factory,
            model="unit-model",
            dim=DIM,
            batch_size=8,
            enable_cache=True,
        )
        service.embed_texts(["缓存向量测试"], text_type="document")
    with sqlite_factory() as db:
        cache_row = db.scalars(
            select(EmbeddingCache).where(EmbeddingCache.model == "unit-model")
        ).one()
        assert isinstance(cache_row.embedding, list)
        assert len(cache_row.embedding) == DIM
        json.dumps(cache_row.embedding)
        raw_cache = db.execute(
            text("SELECT embedding FROM embedding_cache WHERE model = 'unit-model'")
        ).scalar()
        assert isinstance(raw_cache, (bytes, memoryview))
        assert len(raw_cache) == EMBEDDING_BYTES


def test_service_mutations_invalidate_default_cache(sqlite_factory, storage) -> None:
    from app.services import vector_cache

    vector_cache.reset_default_vector_cache()
    try:
        project_id, media_ids, _runs = seed_chunks(
            sqlite_factory,
            [
                {
                    "key": "overall",
                    "kind": "overall",
                    "text": "内容",
                    "vector": _random_vector(1),
                    "start": 0,
                    "end": 1000,
                }
            ],
        )
        storage.create_project_structure(project_id)
        retrieval = RetrievalService(
            embedding_service=_embedding_service(sqlite_factory, _random_vector(1))
        )
        default_cache = vector_cache.get_vector_cache()
        with sqlite_factory() as db:
            assert retrieval.search(db, project_id=project_id, query="q", top_k=3)
        assert default_cache.peek(project_id) is not None

        with sqlite_factory() as db:
            AssetContentService._deactivate_analysis(db, project_id, media_ids["m0"])
        assert default_cache.peek(project_id) is None

        with sqlite_factory() as db:
            # Chunks are now inactive: the rebuilt matrix is legitimately empty.
            assert retrieval.search(db, project_id=project_id, query="q", top_k=3) == []
        assert default_cache.peek(project_id) is not None

        with sqlite_factory() as db:
            project = db.get(Project, project_id)
            media = db.get(MediaFile, media_ids["m0"])
            MediaService(storage).delete_media(db, project, media)
        assert default_cache.peek(project_id) is None

        # Rebuild on another seed, then delete the whole project.
        project_two, _media_two, _runs_two = seed_chunks(
            sqlite_factory,
            [
                {
                    "key": "overall",
                    "kind": "overall",
                    "text": "内容",
                    "vector": _random_vector(1),
                    "start": 0,
                    "end": 1000,
                }
            ],
        )
        storage.create_project_structure(project_two)
        with sqlite_factory() as db:
            assert retrieval.search(db, project_id=project_two, query="q", top_k=3)
        assert default_cache.peek(project_two) is not None
        with sqlite_factory() as db:
            ProjectService(storage).delete_project(db, project_two)
        assert default_cache.peek(project_two) is None
    finally:
        vector_cache.reset_default_vector_cache()
