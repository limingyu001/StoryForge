"""Optional debug CLI: python -m app.scripts.search --project ... --query ..."""

from __future__ import annotations

import argparse
import json
import sys

from app.api.deps import get_retrieval_service
from app.db.session import SessionLocal


def main() -> int:
    parser = argparse.ArgumentParser(description="StoryForge 调试检索")
    parser.add_argument("--project", required=True, help="project_id")
    parser.add_argument("--query", required=True, help="检索语句")
    parser.add_argument("--media", default=None, help="可选 media_id")
    parser.add_argument("--kind", action="append", default=None, help="kind，可重复")
    parser.add_argument("--start-ms", type=int, default=None)
    parser.add_argument("--end-ms", type=int, default=None)
    parser.add_argument("--top-k", type=int, default=8)
    args = parser.parse_args()

    try:
        with SessionLocal() as db:
            results = get_retrieval_service().search(
                db,
                project_id=args.project,
                query=args.query,
                media_id=args.media,
                kinds=args.kind,
                start_ms=args.start_ms,
                end_ms=args.end_ms,
                top_k=args.top_k,
            )
    except Exception as error:  # noqa: BLE001
        print(f"检索失败：{error}", file=sys.stderr)
        return 1
    json.dump(
        {"query": args.query, "results": results},
        sys.stdout,
        ensure_ascii=False,
        indent=2,
    )
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())