"""Create the two director tables without Alembic.

Run from anywhere:

    python backend/scripts/migrate_director.py

The project's ``init_db()`` also creates them on startup when
``AUTO_CREATE_TABLES=true``; this script exists for environments where schema
changes are applied explicitly.
"""

from __future__ import annotations

import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from sqlalchemy import inspect  # noqa: E402

import app.models  # noqa: F401,E402  (registers every table on Base.metadata)
from app.db.session import Base, engine  # noqa: E402
from app.models.director_job import DirectorEventRecord, DirectorJob  # noqa: E402

TABLES = [DirectorJob.__table__, DirectorEventRecord.__table__]


def main() -> None:
    Base.metadata.create_all(bind=engine, tables=TABLES, checkfirst=True)
    present = set(inspect(engine).get_table_names())
    for table in TABLES:
        print(f"{table.name}: {'ok' if table.name in present else 'MISSING'}")
    print("Director tables are ready")


if __name__ == "__main__":
    main()
