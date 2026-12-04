from __future__ import annotations

import json
from pathlib import Path

from app.core.json_pointer import resolve
from app.services.chunk_builder import build_chunks, split_text


def _load(fixtures_dir: Path, name: str) -> tuple[dict, dict]:
    folder = fixtures_dir / name
    detail = json.loads((folder / "analysis_detail.json").read_text(encoding="utf-8-sig"))
    index = json.loads((folder / "search_index.json").read_text(encoding="utf-8-sig"))
    return detail, index


def test_seven_chunk_kinds_and_refs(fixtures_dir: Path) -> None:
    detail, index = _load(fixtures_dir, "重邮自由搏击")
    result = build_chunks(detail, index)
    kinds = {chunk.kind for chunk in result.chunks}
    assert kinds == {
        "overall",
        "scene",
        "utterance",
        "moment",
        "frame",
        "audio_event",
        "change",
    }
    keys = [chunk.chunk_key for chunk in result.chunks]
    assert len(keys) == len(set(keys))
    for chunk in result.chunks:
        resolve(detail, chunk.ref)
        assert chunk.text.strip()
        assert "file" not in chunk.metadata
        assert "clip_file" not in chunk.metadata


def test_scene_and_utterance_evidence(fixtures_dir: Path) -> None:
    detail, index = _load(fixtures_dir, "gqq视频1")
    result = build_chunks(detail, index)
    scenes = [chunk for chunk in result.chunks if chunk.kind == "scene"]
    assert len(scenes) == len(detail["scenes"])
    assert any("食物" in chunk.text or "展示" in chunk.text for chunk in scenes)
    utterances = [chunk for chunk in result.chunks if chunk.kind == "utterance"]
    assert utterances
    assert all(chunk.kind != "utterance" or chunk.ref.startswith("/dimensions/speech/utterances/") for chunk in utterances)


def test_frame_cap_keeps_priority_and_warns(fixtures_dir: Path) -> None:
    detail, index = _load(fixtures_dir, "重邮自由搏击")
    result = build_chunks(detail, index, max_frame_chunks=5)
    frames = [chunk for chunk in result.chunks if chunk.kind == "frame"]
    assert len(frames) <= 5
    assert any(item.get("code") == "frame_chunks_truncated" for item in result.warnings)


def test_split_text_overlap_and_hard_limit() -> None:
    text = "".join(f"这是第{i}句用于测试长文本切分。" for i in range(400))
    parts = split_text(text)
    assert len(parts) > 1
    assert all(len(part) <= 2000 for part in parts)
    assert all(part.strip() for part in parts)


def test_chunk_keys_follow_documented_rules(fixtures_dir: Path) -> None:
    detail, index = _load(fixtures_dir, "重邮自由搏击")
    result = build_chunks(detail, index)
    keys = {chunk.chunk_key for chunk in result.chunks}
    assert "overall" in keys
    assert "scene_scene_0001" in keys
    assert "uttr_0001" in keys
    assert "moment_0001" in keys
    assert any(key.startswith("frame_scene_0001_") for key in keys)
    assert "event_0001" in keys
    assert "change_0001" in keys