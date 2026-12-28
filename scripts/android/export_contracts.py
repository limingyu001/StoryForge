#!/usr/bin/env python3
"""Export and verify the PC contracts consumed by Android Lite.

Run from any directory with a Python environment that has backend dependencies:
    python scripts/android/export_contracts.py
    python scripts/android/export_contracts.py --check

The snapshots live in android/contracts/ and are generated from the PC source:
  - sqlite-schema.json / .sql : real DDL produced by backend init_db on SQLite
  - editing-document.schema.json : EditingDocument model JSON Schema (schema 1.7)
  - agent-contract.json : prompts, tool schemas and protocol response formats

No PC runtime behavior is changed; this script only imports backend modules.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
OUT_DIR = ROOT / "android" / "contracts"
PROMPT_MAX_STEPS = 10

AGENT_SOURCES = [
    "backend/app/agent/prompts.py",
    "backend/app/agent/protocol.py",
    "backend/app/agent/tools.py",
    "backend/app/agent/director_tools.py",
    "backend/app/agent/editor_tools.py",
    "backend/app/agent/read_tools.py",
    "backend/app/agent/stages.py",
    "backend/app/agent/shot_list.py",
    "backend/app/agent/instruction.py",
    "backend/app/core/config.py",
]

SQLITE_SOURCES = [
    "backend/app/db/init_db.py",
    "backend/app/db/session.py",
    "backend/app/models/__init__.py",
    "backend/app/models/project.py",
    "backend/app/models/media_file.py",
    "backend/app/models/analysis.py",
    "backend/app/models/asset_library.py",
    "backend/app/agent/models.py",
]

EDITING_SOURCES = [
    "backend/app/editing/schema.py",
    "backend/app/editing/migrations.py",
    "backend/app/editing/paths.py",
    "backend/app/editing/ids.py",
]

EDITOR_STAGES = ["first_cut", "fine_cut", "visual", "audio", "subtitles", "instruction"]


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def source_hashes(paths: list[str]) -> dict[str, str]:
    return {name: sha256_file(ROOT / name) for name in paths}


def _ensure_backend_importable() -> None:
    backend = str(BACKEND)
    if backend not in sys.path:
        sys.path.insert(0, backend)


def build_sqlite_contract() -> tuple[dict[str, Any], str]:
    _ensure_backend_importable()
    import app.models  # noqa: F401  # registers every table on Base.metadata
    from app.db.init_db import SCHEMA_VERSION, init_db
    from sqlalchemy import create_engine

    with tempfile.TemporaryDirectory(prefix="storyforge-contract-") as temp_dir:
        db_path = Path(temp_dir) / "contract.db"
        engine = create_engine(f"sqlite:///{db_path.as_posix()}")
        try:
            init_db(engine)
        finally:
            engine.dispose()

        connection = sqlite3.connect(db_path)
        connection.row_factory = sqlite3.Row
        try:
            user_version = int(connection.execute("PRAGMA user_version").fetchone()[0])
            rows = connection.execute(
                "SELECT type, name, tbl_name, sql FROM sqlite_master "
                "WHERE sql IS NOT NULL AND name NOT LIKE 'sqlite_%' "
                "ORDER BY CASE type WHEN 'table' THEN 0 ELSE 1 END, name"
            ).fetchall()
            tables: list[dict[str, Any]] = []
            indexes: list[dict[str, Any]] = []
            for row in rows:
                name = row["name"]
                if row["type"] == "table":
                    columns = [
                        dict(column)
                        for column in connection.execute(f'PRAGMA table_info("{name}")').fetchall()
                    ]
                    foreign_keys = [
                        dict(fk)
                        for fk in connection.execute(f'PRAGMA foreign_key_list("{name}")').fetchall()
                    ]
                    tables.append(
                        {
                            "name": name,
                            "sql": row["sql"].strip(),
                            "columns": columns,
                            "foreign_keys": foreign_keys,
                        }
                    )
                elif row["type"] == "index":
                    indexes.append(
                        {
                            "name": name,
                            "table": row["tbl_name"],
                            "sql": row["sql"].strip(),
                        }
                    )
        finally:
            connection.close()

    payload = {
        "schema_version": int(SCHEMA_VERSION),
        "sqlite_user_version": user_version,
        "sources": source_hashes(SQLITE_SOURCES),
        "table_count": len(tables),
        "tables": tables,
        "indexes": indexes,
    }

    sql_lines = [
        "-- Generated by scripts/android/export_contracts.py from backend init_db() on SQLite.",
        f"-- PC schema_version={SCHEMA_VERSION}; PRAGMA user_version={user_version}.",
        f"PRAGMA user_version = {user_version};",
        "",
    ]
    for table in tables:
        sql_lines.append(table["sql"].rstrip(";") + ";")
    for index in indexes:
        sql_lines.append(index["sql"].rstrip(";") + ";")
    return payload, "\n".join(sql_lines) + "\n"


def build_editing_contract() -> dict[str, Any]:
    _ensure_backend_importable()
    from app.editing.schema import CURRENT_SCHEMA_VERSION, EditingDocument

    return {
        "schema_version": str(CURRENT_SCHEMA_VERSION),
        "document_type": "storyforge.editing_project",
        "sources": source_hashes(EDITING_SOURCES),
        "json_schema": EditingDocument.model_json_schema(),
    }


def _tool_snapshot(spec: Any) -> dict[str, Any]:
    return {
        "name": spec.name,
        "description": spec.description,
        "parameters": spec.parameters,
        "category": spec.category,
        "stage": list(spec.stage),
    }


def build_agent_contract() -> dict[str, Any]:
    _ensure_backend_importable()
    from app.agent import prompts, protocol
    from app.agent.director_tools import build_director_toolbox
    from app.agent.editor_tools import build_editor_toolbox

    config_text = (ROOT / "backend/app/core/config.py").read_text(encoding="utf-8")
    version_match = re.search(
        r'agent_prompt_version\s*(?::\s*str\s*)?=\s*["\']([^"\']+)["\']', config_text
    )
    if not version_match:
        raise RuntimeError("agent_prompt_version not found in backend/app/core/config.py")

    director_box = build_director_toolbox()
    editor_toolboxes = {stage: build_editor_toolbox(stage) for stage in EDITOR_STAGES}

    return {
        "prompt_version": version_match.group(1),
        "prompt_snapshot_max_steps": PROMPT_MAX_STEPS,
        "sources": source_hashes(AGENT_SOURCES),
        "protocol": {
            "decision_text": prompts._DECISION_PROTOCOL,
            "decision_response_format": protocol.decision_response_format(),
            "turn_plan_response_format": protocol.turn_plan_response_format(),
        },
        "prompts": {
            "turn_planner": prompts.turn_planner_system_prompt(),
            "director": prompts.director_system_prompt(director_box, max_steps=PROMPT_MAX_STEPS),
            "editor": {
                stage: prompts.editor_system_prompt(
                    toolbox, stage=stage, max_steps=PROMPT_MAX_STEPS
                )
                for stage, toolbox in editor_toolboxes.items()
            },
        },
        "tools": {
            "director": [_tool_snapshot(spec) for spec in director_box.specs()],
            "editor": {
                stage: [_tool_snapshot(spec) for spec in toolbox.specs()]
                for stage, toolbox in editor_toolboxes.items()
            },
        },
    }


def render_json(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def generate() -> dict[str, str]:
    sqlite_payload, sqlite_sql = build_sqlite_contract()
    return {
        "sqlite-schema.json": render_json(sqlite_payload),
        "sqlite-schema.sql": sqlite_sql,
        "editing-document.schema.json": render_json(build_editing_contract()),
        "agent-contract.json": render_json(build_agent_contract()),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="fail if snapshots differ from PC source")
    parser.add_argument("--out-dir", type=Path, default=OUT_DIR, help="snapshot output directory")
    args = parser.parse_args()

    generated = generate()
    out_dir: Path = args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)

    if args.check:
        stale: list[str] = []
        for name, content in generated.items():
            target = out_dir / name
            if not target.exists() or target.read_text(encoding="utf-8") != content:
                stale.append(name)
        if stale:
            print("Contract snapshots are stale: " + ", ".join(stale))
            print("Run: python scripts/android/export_contracts.py")
            return 1
        print(f"Contracts OK ({len(generated)} snapshots match PC source).")
        return 0

    for name, content in generated.items():
        target = out_dir / name
        target.write_text(content, encoding="utf-8", newline="\n")
        print(f"wrote {target.relative_to(ROOT)} ({len(content.encode('utf-8'))} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
