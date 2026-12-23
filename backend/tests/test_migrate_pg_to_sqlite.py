from __future__ import annotations

from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from app.models.analysis import EMBEDDING_BYTES, EMBEDDING_DIM, embedding_to_bytes
from app.db.session import Base
from scripts.migrate_pg_to_sqlite import (
    MigrationError,
    canonical_value,
    normalize_datetime,
    parse_vector_text,
    rows_digest,
)


def test_parse_vector_text_matches_float32_blob() -> None:
    values = np.linspace(-1.0, 1.0, EMBEDDING_DIM, dtype=np.float32)
    text = "[" + ",".join(repr(float(value)) for value in values) + "]"
    packed = parse_vector_text(text)
    assert isinstance(packed, bytes) and len(packed) == EMBEDDING_BYTES
    assert packed == embedding_to_bytes(values)
    assert parse_vector_text(None) is None
    with pytest.raises(MigrationError):
        parse_vector_text("[1,2,3]")
    with pytest.raises(MigrationError):
        parse_vector_text("not-a-vector")


def test_canonical_value_types_and_digest_stability() -> None:
    chunks = Base.metadata.tables["analysis_chunks"]
    embedding_column = chunks.c.embedding
    vector = [0.25] * EMBEDDING_DIM
    packed = embedding_to_bytes(vector)
    assert canonical_value(embedding_column, packed) == canonical_value(
        embedding_column, vector
    )

    runs = Base.metadata.tables["analysis_runs"]
    warnings_column = runs.c.warnings
    assert canonical_value(warnings_column, {"b": 1, "a": [2, 3]}) == canonical_value(
        warnings_column, '{"a": [2, 3], "b": 1}'
    )

    utc = timezone(timedelta(hours=8))
    aware = datetime(2026, 1, 2, 3, 4, 5, 123456, tzinfo=utc)
    naive = datetime(2026, 1, 1, 19, 4, 5, 123456)
    created_column = runs.c.created_at
    assert canonical_value(created_column, aware) == canonical_value(created_column, naive)
    assert normalize_datetime(aware) == naive

    columns = [embedding_column, warnings_column]
    left = rows_digest(columns, [(packed, {"a": 1})])
    right = rows_digest(columns, [(vector, '{"a": 1}')])
    assert left == right
    assert left[0] == 1 and len(left[1]) == 64
