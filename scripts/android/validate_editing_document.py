"""Validate an EditingDocument JSON (editing/project.json) against the PC Pydantic model.

Usage: python validate_editing_document.py <project.json>
"""
from __future__ import annotations

import json
import pathlib
import sys

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "backend"))


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: validate_editing_document.py <project.json>")
        return 2
    path = pathlib.Path(sys.argv[1])
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as error:
        print(json.dumps({"ok": False, "error": f"无法读取 JSON：{error}"}, ensure_ascii=False))
        return 2
    try:
        from app.editing.schema import EditingDocument
    except Exception as error:
        print(json.dumps({"ok": False, "error": f"无法导入 PC schema：{error}"}, ensure_ascii=False))
        return 2
    try:
        doc = EditingDocument.model_validate(data)
    except Exception as error:
        print(json.dumps({"ok": False, "error": str(error)[:4000]}, ensure_ascii=False))
        return 1
    dumped = doc.model_dump(mode="json")
    sequences = dumped.get("sequences") or []
    tracks = (sequences[0].get("tracks") or []) if sequences else []
    items = [item for track in tracks for item in (track.get("items") or [])]
    summary = {
        "ok": True,
        "schema_version": dumped.get("schema_version"),
        "document_type": dumped.get("document_type"),
        "project_id": dumped.get("project_id"),
        "revision": (dumped.get("meta") or {}).get("revision"),
        "assets": len((dumped.get("assets") or {}).get("items") or []),
        "sequences": len(sequences),
        "tracks": len(tracks),
        "items": len(items),
        "clip_items": sum(1 for item in items if item.get("kind") == "clip"),
        "text_items": sum(1 for item in items if item.get("kind") == "text"),
        "storyboards": len(dumped.get("storyboards") or []),
    }
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
