"""Resolve IDs and JSON Pointers against analysis_detail.json / search_index.json."""

import argparse
import json
import sys
from pathlib import Path


def _load(path: Path) -> dict:
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise ValueError(f"无法读取 JSON：{path}（{error}）") from error
    if not isinstance(payload, dict):
        raise ValueError(f"JSON 根节点不是对象：{path}")
    return payload


def _pointer_parts(pointer: str) -> list[str]:
    if not pointer:
        return []
    if not pointer.startswith("/"):
        raise ValueError("JSON Pointer 必须以 / 开头")
    return [
        part.replace("~1", "/").replace("~0", "~")
        for part in pointer[1:].split("/")
    ]


def resolve_ref(document, pointer: str):
    current = document
    for part in _pointer_parts(pointer):
        if isinstance(current, list):
            try:
                index = int(part)
            except ValueError as error:
                raise ValueError(f"JSON Pointer 中的数组下标无效：{part}") from error
            if not 0 <= index < len(current):
                raise ValueError(f"JSON Pointer 越界：{pointer}")
            current = current[index]
        elif isinstance(current, dict):
            if part not in current:
                raise ValueError(f"JSON Pointer 不存在：{pointer}")
            current = current[part]
        else:
            raise ValueError(f"JSON Pointer 无法继续解析：{pointer}")
    return current


def _find_in(items, key: str, value: str):
    for item in items:
        if isinstance(item, dict) and item.get(key) == value:
            return item
    return None


def _visual(detail: dict) -> dict:
    return detail.get("dimensions", {}).get("visual", {})


def _audio(detail: dict) -> dict:
    return detail.get("dimensions", {}).get("audio", {})


def _speech(detail: dict) -> dict:
    return detail.get("dimensions", {}).get("speech", {})


def find_object(detail: dict, kind: str, identifier: str):
    if kind == "scene":
        item = _find_in(detail.get("scenes", []), "scene_id", identifier)
    elif kind == "segment":
        item = _find_in(_visual(detail).get("segments", []), "segment_id", identifier)
    elif kind == "change":
        item = _find_in(_visual(detail).get("changes", []), "change_id", identifier)
    elif kind == "signal":
        item = _find_in(_visual(detail).get("change_signals", []), "signal_id", identifier)
    elif kind == "event":
        item = _find_in(_audio(detail).get("events", []), "event_id", identifier)
    elif kind == "clip":
        item = _find_in(_audio(detail).get("clips", []), "clip_id", identifier)
    elif kind == "utterance":
        item = _find_in(_speech(detail).get("utterances", []), "utterance_id", identifier)
    elif kind == "moment":
        item = _find_in(detail.get("key_moments", []), "moment_id", identifier)
    elif kind == "frame":
        frames = [
            frame
            for segment in _visual(detail).get("segments", [])
            for frame in segment.get("frames", [])
        ]
        item = _find_in(frames, "frame_id", identifier)
    else:
        raise ValueError(f"未知对象类型：{kind}")
    if item is None:
        raise ValueError(f"找不到 {kind}：{identifier}")
    return item


def _kind_from_id(identifier: str) -> str:
    prefixes = (
        ("change_", "change"),
        ("signal_", "signal"),
        ("event_", "event"),
        ("clip_", "clip"),
        ("uttr_", "utterance"),
        ("moment_", "moment"),
        ("scene_", "scene"),
    )
    for prefix, kind in prefixes:
        if identifier.startswith(prefix):
            return kind
    if identifier.startswith("f") and identifier[1:].isdigit():
        return "frame"
    raise ValueError(f"无法从 ID 判断类型：{identifier}")


def scene_view(detail: dict, scene_id: str) -> dict:
    scene = find_object(detail, "scene", scene_id)
    segment = _find_in(_visual(detail).get("segments", []), "scene_id", scene_id)
    changes = [
        item
        for item in _visual(detail).get("changes", [])
        if item.get("change_id") in set(scene.get("visual_change_ids", []))
    ]
    events = [
        item
        for item in _audio(detail).get("events", [])
        if item.get("event_id") in set(scene.get("audio_event_ids", []))
    ]
    utterances = [
        item
        for item in _speech(detail).get("utterances", [])
        if item.get("utterance_id") in set(scene.get("utterance_ids", []))
    ]
    return {
        "scene": scene,
        "visual_segment": segment,
        "changes": changes,
        "audio_events": events,
        "utterances": utterances,
    }


def moment_view(detail: dict, moment_id: str) -> dict:
    moment = find_object(detail, "moment", moment_id)
    result = {"moment": moment}
    scene_id = moment.get("scene_id")
    if scene_id:
        result["scene"] = _find_in(detail.get("scenes", []), "scene_id", scene_id)
        result["visual_segment"] = _find_in(
            _visual(detail).get("segments", []), "scene_id", scene_id
        )
    return result


def verify(detail: dict, index: dict, index_path: Path) -> dict:
    raw = index_path.read_bytes()
    if len(raw) > 8192:
        raise ValueError(f"索引为 {len(raw)} 字节，超过 8192 字节")
    detail_path = index_path.parent / index.get("detail_file", "analysis_detail.json")
    if not detail_path.is_file():
        raise ValueError(f"索引指向的详细 JSON 不存在：{detail_path}")

    scene_list = [item.get("scene_id") for item in detail.get("scenes", [])]
    segment_list = [item.get("segment_id") for item in _visual(detail).get("segments", [])]
    change_list = [item.get("change_id") for item in _visual(detail).get("changes", [])]
    signal_list = [item.get("signal_id") for item in _visual(detail).get("change_signals", [])]
    event_list = [item.get("event_id") for item in _audio(detail).get("events", [])]
    clip_list = [item.get("clip_id") for item in _audio(detail).get("clips", [])]
    utterance_list = [item.get("utterance_id") for item in _speech(detail).get("utterances", [])]
    moment_list = [item.get("moment_id") for item in detail.get("key_moments", [])]
    frame_list = [
        frame.get("frame_id")
        for segment in _visual(detail).get("segments", [])
        for frame in segment.get("frames", [])
    ]
    for name, values in (
        ("scene", scene_list), ("segment", segment_list), ("change", change_list),
        ("signal", signal_list), ("event", event_list), ("clip", clip_list),
        ("utterance", utterance_list), ("moment", moment_list), ("frame", frame_list),
    ):
        if any(not value for value in values) or len(values) != len(set(values)):
            raise ValueError(f"{name} ID 缺失或重复")
    scenes = set(scene_list)
    segments = set(segment_list)
    changes = set(change_list)
    signals = set(signal_list)
    events = set(event_list)
    clips = set(clip_list)
    utterances = set(utterance_list)
    moments = set(moment_list)
    frames = set(frame_list)

    for scene in detail.get("scenes", []):
        if not set(scene.get("visual_change_ids", [])) <= changes:
            raise ValueError(f"场景引用了不存在的 change：{scene.get('scene_id')}")
        if not set(scene.get("audio_event_ids", [])) <= events:
            raise ValueError(f"场景引用了不存在的 event：{scene.get('scene_id')}")
        if not set(scene.get("utterance_ids", [])) <= utterances:
            raise ValueError(f"场景引用了不存在的 utterance：{scene.get('scene_id')}")
    for change in _visual(detail).get("changes", []):
        if change.get("scene_id") not in scenes:
            raise ValueError(f"变化引用了不存在的 scene：{change.get('change_id')}")
        if not set(change.get("frame_ids", [])) <= frames:
            raise ValueError(f"变化引用了不存在的 frame：{change.get('change_id')}")
        if not set(change.get("audio_event_ids", [])) <= events:
            raise ValueError(f"变化引用了不存在的 event：{change.get('change_id')}")
        if not set(change.get("utterance_ids", [])) <= utterances:
            raise ValueError(f"变化引用了不存在的 utterance：{change.get('change_id')}")
    for moment in detail.get("key_moments", []):
        if moment.get("scene_id") and moment["scene_id"] not in scenes:
            raise ValueError(f"关键瞬间引用了不存在的 scene：{moment.get('moment_id')}")
    for entry in index.get("scenes", []):
        if entry.get("scene_id") not in scenes:
            raise ValueError(f"索引 scene 不存在：{entry.get('scene_id')}")
        resolve_ref(detail, entry.get("detail_ref", ""))
    for entry in index.get("key_moments", []):
        if entry.get("moment_id") not in moments:
            raise ValueError(f"索引 moment 不存在：{entry.get('moment_id')}")
        resolve_ref(detail, entry.get("detail_ref", ""))
    for facet, items in index.get("facets", {}).items():
        for item in items:
            if not set(item.get("scene_ids", [])) <= scenes:
                raise ValueError(f"索引分面 {facet} 引用了不存在的 scene")
    return {
        "ok": True,
        "index_bytes": len(raw),
        "scenes": len(scenes),
        "changes": len(changes),
        "events": len(events),
        "utterances": len(utterances),
        "key_moments": len(moments),
    }


def _load_detail(args) -> tuple[dict, Path | None]:
    if args.detail:
        return _load(args.detail), None
    if args.index:
        index = _load(args.index)
        detail_path = Path(args.index).parent / index.get("detail_file", "analysis_detail.json")
        return _load(detail_path), index
    raise ValueError("需要 --detail 或 --index")


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    parser = argparse.ArgumentParser(description="StoryForge 详细 JSON 检索")
    parser.add_argument("--detail", type=Path)
    parser.add_argument("--index", type=Path)
    parser.add_argument("--ref", help="JSON Pointer，例如 /scenes/0")
    parser.add_argument("--scene")
    parser.add_argument("--segment")
    parser.add_argument("--change")
    parser.add_argument("--signal")
    parser.add_argument("--event")
    parser.add_argument("--clip")
    parser.add_argument("--utterance")
    parser.add_argument("--moment")
    parser.add_argument("--frame")
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    try:
        detail, index = _load_detail(args)
        if args.verify:
            if index is None:
                if not args.index:
                    raise ValueError("--verify 需要配合 --index 使用")
                index = _load(args.index)
            result = verify(detail, index, args.index)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return
        if args.ref:
            payload = resolve_ref(detail, args.ref)
        elif args.scene:
            payload = scene_view(detail, args.scene)
        elif args.moment:
            payload = moment_view(detail, args.moment)
        elif args.utterance:
            payload = find_object(detail, "utterance", args.utterance)
        elif args.event:
            payload = find_object(detail, "event", args.event)
        elif args.change:
            payload = find_object(detail, "change", args.change)
        elif args.signal:
            payload = find_object(detail, "signal", args.signal)
        elif args.clip:
            payload = find_object(detail, "clip", args.clip)
        elif args.frame:
            payload = find_object(detail, "frame", args.frame)
        elif args.segment:
            payload = find_object(detail, "segment", args.segment)
        else:
            raise ValueError("需要 --ref 或一个 ID 选择参数")
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    except ValueError as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()