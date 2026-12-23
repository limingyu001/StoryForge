"""One-shot PostgreSQL -> SQLite migration for StoryForge development data.

Reads the source PostgreSQL database in a read-only transaction, copies all
SQLAlchemy tables in foreign-key order into a fresh SQLite database, and
verifies row counts plus a canonical per-row digest for every table.

Vector columns (``vector(1024)`` in PostgreSQL, ``EmbeddingBlob`` in SQLite)
are read as text and stored as little-endian float32 BLOB bytes. JSONB becomes
plain JSON. This script is a development/migration tool: it is never part of the
runtime dependency set and requires ``psycopg2-binary`` (see
``requirements-dev.txt``).

Examples:
    python scripts/migrate_pg_to_sqlite.py --source-url <postgres url> \\
        --target build/phase2/storyforge-migrated.db --replace
"""

from __future__ import annotations

import argparse
from contextlib import nullcontext
import hashlib
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator

import numpy as np
from sqlalchemy import JSON, Boolean, DateTime, select

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

# The app session module builds its default engine at import time from
# Settings.database_url (backend/.env still holds the legacy PostgreSQL URL
# until stage 3). This migration tool only uses an explicit SQLite target, so
# make sure importing the app package does not try to open PostgreSQL.
_ENV_DATABASE_URL = os.environ.get("DATABASE_URL", "")
os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///:memory:")

from app.db.init_db import init_db  # noqa: E402
from app.db.session import Base, build_sqlite_engine  # noqa: E402
from app.models.analysis import (  # noqa: E402
    EMBEDDING_DIM,
    EmbeddingBlob,
    embedding_to_bytes,
)


class MigrationError(RuntimeError):
    pass


def parse_vector_text(value: str | bytes | bytearray | memoryview | None) -> bytes | None:
    """Convert a PostgreSQL vector literal like [0.1,-0.2,...] to float32 bytes."""
    if value is None:
        return None
    if isinstance(value, (bytes, bytearray, memoryview)):
        return embedding_to_bytes(bytes(value))
    text = str(value).strip()
    if text.startswith("[") and text.endswith("]"):
        text = text[1:-1]
    if not text:
        raise MigrationError("空向量文本")
    try:
        values = [float(part) for part in text.split(",")]
    except ValueError as error:
        raise MigrationError(f"向量文本无法解析：{error}") from error
    if len(values) != EMBEDDING_DIM:
        raise MigrationError(
            f"向量维度不符：期望 {EMBEDDING_DIM}，实际 {len(values)}"
        )
    array = np.asarray(values, dtype=np.float32)
    try:
        return embedding_to_bytes(array)
    except ValueError as error:
        raise MigrationError(str(error)) from error


def normalize_datetime(value: Any) -> Any:
    """Normalise aware datetimes to naive UTC (SQLite stores naive UTC values)."""
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            value = value.astimezone(timezone.utc).replace(tzinfo=None)
        return value
    return value


def canonical_value(column, value: Any) -> Any:
    """Return a JSON-serialisable, type-tagged canonical value for digests."""
    if value is None:
        return None
    column_type = column.type
    if isinstance(column_type, EmbeddingBlob):
        if isinstance(value, (bytes, bytearray, memoryview)):
            packed = bytes(value)
        else:
            packed = embedding_to_bytes(value)
        return ["bytes", packed.hex()]
    if isinstance(column_type, JSON):
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except json.JSONDecodeError:
                pass
        return [
            "json",
            json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
        ]
    if isinstance(column_type, DateTime):
        if isinstance(value, datetime):
            value = normalize_datetime(value)
            return ["dt", value.isoformat(timespec="microseconds")]
        return ["dt", str(value)]
    if isinstance(column_type, Boolean):
        return ["bool", bool(value)]
    if isinstance(value, bool):
        return ["bool", value]
    if isinstance(value, int):
        return ["int", int(value)]
    if isinstance(value, float):
        return ["float", repr(float(value))]
    if isinstance(value, (bytes, bytearray, memoryview)):
        return ["bytes", bytes(value).hex()]
    return ["str", str(value)]


def rows_digest(columns: list, rows: Iterable[tuple]) -> tuple[int, str]:
    digest = hashlib.sha256()
    count = 0
    for row in rows:
        canonical = [canonical_value(column, value) for column, value in zip(columns, row)]
        line = json.dumps(canonical, ensure_ascii=False, separators=(",", ":"))
        digest.update(line.encode("utf-8"))
        digest.update(b"\n")
        count += 1
    return count, digest.hexdigest()


def transform_source_row(columns: list, row: tuple) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for column, value in zip(columns, row):
        if value is None:
            result[column.name] = None
        elif isinstance(column.type, EmbeddingBlob):
            result[column.name] = parse_vector_text(value)
        elif isinstance(column.type, DateTime):
            result[column.name] = normalize_datetime(value)
        elif isinstance(column.type, JSON) and isinstance(value, str):
            try:
                result[column.name] = json.loads(value)
            except json.JSONDecodeError:
                result[column.name] = value
        else:
            result[column.name] = value
    return result


def _batched(iterable: Iterable[tuple], size: int) -> Iterator[list[tuple]]:
    batch: list[tuple] = []
    for item in iterable:
        batch.append(item)
        if len(batch) >= size:
            yield batch
            batch = []
    if batch:
        yield batch


def _source_columns(source_conn, table_name: str) -> set[str]:
    with source_conn.cursor() as cursor:
        cursor.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = %s",
            (table_name,),
        )
        return {row[0] for row in cursor.fetchall()}


def _order_clause(table) -> str:
    keys = [column.name for column in table.primary_key.columns]
    if not keys:
        raise MigrationError(f"表 {table.name} 没有主键，无法按稳定顺序迁移")
    return ", ".join(f'"{name}" ASC' for name in keys)


def _select_sql(table, columns: list, prefix: str = "") -> str:
    parts = []
    for column in columns:
        if isinstance(column.type, EmbeddingBlob):
            parts.append(f'{prefix}"{column.name}"::text AS "{column.name}"')
        else:
            parts.append(f'{prefix}"{column.name}"')
    return ", ".join(parts)


def _default_dotenv_source() -> str | None:
    env_path = BACKEND_DIR / ".env"
    if not env_path.is_file():
        return None
    for line in env_path.read_text(encoding="utf-8", errors="replace").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        if key.strip().upper() == "DATABASE_URL":
            value = value.strip().strip('"').strip("'")
            if value.startswith("postgres"):
                return value
            return None
    return None


def normalize_psycopg2_url(url: str) -> str:
    """Accept SQLAlchemy-style postgres URL (postgresql+psycopg2://) for psycopg2."""
    for prefix, replacement in (
        ("postgresql+psycopg2://", "postgresql://"),
        ("postgres+psycopg2://", "postgres://"),
    ):
        if url.startswith(prefix):
            return replacement + url[len(prefix):]
    return url


def _connect_source(source_url: str):
    try:
        import psycopg2
    except ImportError as error:  # pragma: no cover - depends on dev env
        raise MigrationError(
            "缺少 psycopg2-binary：请先执行 pip install -r requirements-dev.txt"
        ) from error
    try:
        connection = psycopg2.connect(normalize_psycopg2_url(source_url))
    except Exception as error:  # noqa: BLE001 - never echo the DSN/credentials
        raise MigrationError("无法连接 PostgreSQL 源库，请检查 --source-url / 网络") from error
    connection.set_session(readonly=True, autocommit=False)
    with connection.cursor() as cursor:
        cursor.execute("SET TRANSACTION READ ONLY")
    return connection


def migrate(
    source_url: str,
    target_path: Path,
    *,
    replace: bool = False,
    dry_run: bool = False,
    batch_size: int = 500,
) -> dict[str, Any]:
    import app.models  # noqa: F401 - register every table

    target_path = Path(target_path)
    if not dry_run:
        if target_path.exists() and target_path.stat().st_size > 0 and not replace:
            raise MigrationError(
                f"目标文件已存在且非空：{target_path}（如确认覆盖请加 --replace）"
            )
        if replace:
            for suffix in ("", "-wal", "-shm"):
                candidate = Path(str(target_path) + suffix)
                candidate.unlink(missing_ok=True)
        target_path.parent.mkdir(parents=True, exist_ok=True)

    source = _connect_source(source_url)
    report: dict[str, Any] = {
        "source": "postgresql",
        "target": str(target_path),
        "dry_run": dry_run,
        "tables": {},
        "passed": True,
    }
    target_engine = None
    try:
        table_columns: dict[str, list] = {}
        for table in Base.metadata.sorted_tables:
            available = _source_columns(source, table.name)
            if not available:
                raise MigrationError(f"源库缺少表：{table.name}")
            columns = [column for column in table.columns if column.name in available]
            if not columns:
                raise MigrationError(f"表 {table.name} 没有可迁移的列")
            table_columns[table.name] = columns

        if not dry_run:
            target_engine = build_sqlite_engine(
                f"sqlite+pysqlite:///{target_path.as_posix()}"
            )
            init_db(target_engine)

        transaction_context = (
            target_engine.begin() if target_engine is not None else nullcontext(None)
        )
        with transaction_context as target_transaction:
            for table in Base.metadata.sorted_tables:
                columns = table_columns[table.name]
                order_by = _order_clause(table)
                select_list = _select_sql(table, columns)
                if target_transaction is not None:
                    # psycopg2 named cursors execute once: one per table.
                    with source.cursor(name=f"mig_{table.name}") as cursor:
                        cursor.itersize = batch_size
                        cursor.execute(
                            f'SELECT {select_list} FROM "public"."{table.name}" ORDER BY {order_by}'
                        )
                        while True:
                            remaining = cursor.fetchmany(batch_size)
                            if not remaining:
                                break
                            payload = [
                                transform_source_row(columns, row) for row in remaining
                            ]
                            target_transaction.execute(table.insert(), payload)
                with source.cursor() as count_cursor:
                    count_cursor.execute(
                        f'SELECT COUNT(*) FROM "public"."{table.name}"'
                    )
                    source_count = int(count_cursor.fetchone()[0])
                report["tables"][table.name] = {
                    "source_rows": source_count,
                    "copied": bool(not dry_run),
                    "columns": [column.name for column in columns],
                }
        source.rollback()

        if target_engine is not None:
            with target_engine.connect() as connection:
                for table in Base.metadata.sorted_tables:
                    columns = table_columns[table.name]
                    names = [column.name for column in columns]
                    order_statement = ", ".join(
                        f'"{name}" ASC' for name in [c.name for c in table.primary_key.columns]
                    )
                    target_count = int(
                        connection.exec_driver_sql(
                            f'SELECT COUNT(*) FROM "{table.name}"'
                        ).scalar()
                        or 0
                    )
                    # Typed select decodes JSON/DateTime/EmbeddingBlob like the app.
                    typed_rows = connection.execute(
                        select(*[table.c[name] for name in names]).order_by(
                            *[table.c[c.name].asc() for c in table.primary_key.columns]
                        )
                    ).all()
                    target_rows_count, target_digest = rows_digest(columns, typed_rows)
                    assert target_rows_count == target_count

                    with source.cursor() as cursor:
                        select_list = _select_sql(table, columns)
                        source_order = _order_clause(table)
                        cursor.execute(
                            f'SELECT {select_list} FROM "public"."{table.name}" ORDER BY {source_order}'
                        )
                        source_rows = cursor.fetchall()
                    transformed = [transform_source_row(columns, row) for row in source_rows]
                    # Digest source values through the same canonicalizer as target:
                    # wrap them back into column-ordered tuples with target column types.
                    source_digest_rows = []
                    for row_dict in transformed:
                        source_digest_rows.append(tuple(row_dict[name] for name in names))
                    source_rows_count, source_digest = rows_digest(columns, source_digest_rows)
                    matched = (
                        source_rows_count == target_rows_count
                        and source_digest == target_digest
                    )
                    report["tables"][table.name].update(
                        {
                            "target_rows": target_rows_count,
                            "source_digest": source_digest,
                            "target_digest": target_digest,
                            "match": matched,
                        }
                    )
                    report["passed"] = report["passed"] and matched
        else:
            # Dry run: still compute source digests for a reproducible report.
            with source.cursor(name="storyforge_digest") as cursor:
                cursor.itersize = batch_size
                for table in Base.metadata.sorted_tables:
                    columns = table_columns[table.name]
                    select_list = _select_sql(table, columns)
                    source_order = _order_clause(table)
                    cursor.execute(
                        f'SELECT {select_list} FROM "public"."{table.name}" ORDER BY {source_order}'
                    )
                    def transformed_rows():
                        while True:
                            rows = cursor.fetchmany(batch_size)
                            if not rows:
                                break
                            for row in rows:
                                row_dict = transform_source_row(columns, row)
                                yield tuple(row_dict[column.name] for column in columns)
                    count, digest = rows_digest(columns, transformed_rows())
                    report["tables"][table.name].update(
                        {"source_rows": count, "source_digest": digest}
                    )
            source.rollback()
    except Exception:
        source.rollback()
        raise
    finally:
        source.close()
        if target_engine is not None:
            target_engine.dispose()
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source-url",
        help="PostgreSQL 连接串；缺省依次取 STORYFORGE_PG_URL、backend/.env 的 DATABASE_URL",
    )
    parser.add_argument("--target", required=True, help="目标 SQLite 文件路径")
    parser.add_argument("--replace", action="store_true", help="允许覆盖已存在的目标文件")
    parser.add_argument("--dry-run", action="store_true", help="只统计源库行数与摘要，不写目标")
    parser.add_argument("--batch-size", type=int, default=500)
    parser.add_argument("--report", help="校验报告 JSON 路径（默认目标文件旁 .migration-report.json）")
    args = parser.parse_args(argv)

    source_url = (
        args.source_url
        or os.environ.get("STORYFORGE_PG_URL")
        or (_ENV_DATABASE_URL if _ENV_DATABASE_URL.startswith("postgres") else None)
        or _default_dotenv_source()
    )
    if not source_url:
        print("未找到 PostgreSQL 源连接串：请传 --source-url 或设置 STORYFORGE_PG_URL", file=sys.stderr)
        return 2
    target = Path(args.target).resolve()
    report_path = (
        Path(args.report).resolve()
        if args.report
        else target.with_suffix(".migration-report.json")
    )
    try:
        report = migrate(
            source_url,
            target,
            replace=args.replace,
            dry_run=args.dry_run,
            batch_size=max(1, args.batch_size),
        )
    except Exception as error:  # noqa: BLE001 - operator-facing CLI
        print(f"迁移失败：{error}", file=sys.stderr)
        return 1
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(f"migration {'PASS' if report['passed'] else 'FAIL'}; report: {report_path}")
    for name, item in report["tables"].items():
        if "target_rows" in item:
            print(
                f"  {name}: source={item['source_rows']} target={item['target_rows']} "
                f"match={item['match']}"
            )
        else:
            print(f"  {name}: source={item['source_rows']} (dry-run)")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
