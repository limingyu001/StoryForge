"""Validate analysis_detail.json and search_index.json without calling models.

Run: .venv/Scripts/python.exe scripts/validate_outputs.py outputs/<video>
"""

import argparse
import json
import sys
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from storyforge.lookup import resolve_ref, verify  # noqa: E402


def _span(value, lower: int, upper: int) -> None:
    if not isinstance(value, dict):
        raise ValueError(f"span 不是对象：{value}")
    start, end = value.get("start_ms"), value.get("end_ms")
    if type(start) is not int or type(end) is not int:
        raise ValueError(f"时间必须是整数毫秒：{value}")
    if not lower <= start < end <= upper:
        raise ValueError(f"时间越界：{value}")


def _file(root: Path, value) -> Path:
    if not isinstance(value, str) or not value or Path(value).is_absolute():
        raise ValueError(f"文件路径必须是相对路径：{value}")
    path = (root / value).resolve()
    if not path.is_relative_to(root.resolve()) or not path.is_file():
        raise ValueError(f"文件不存在或不安全：{value}")
    return path


def validate_frames_manifest(root: Path) -> dict:
    root = root.resolve()
    path = root / "frames_manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    if manifest.get("schema_version") != "1.0" or manifest.get("mode") != "frames_only":
        raise ValueError("frames_manifest.json schema/mode 不正确")
    if manifest.get("time_unit") != "ms":
        raise ValueError("frames_manifest.json 时间单位不正确")
    duration = manifest.get("duration_ms")
    if type(duration) is not int or duration <= 0:
        raise ValueError("frames_manifest.json duration_ms 不正确")
    segments = manifest.get("segments", [])
    if not isinstance(segments, list) or not segments:
        raise ValueError("frames_manifest.json 没有 segments")
    segment_ids = [item.get("segment_id") for item in segments]
    if any(not value for value in segment_ids) or len(segment_ids) != len(set(segment_ids)):
        raise ValueError("segment_id 缺失或重复")
    frame_ids = set()
    change_frames = anchor_frames = representative_frames = 0
    for segment in segments:
        _span(segment.get("span"), 0, duration)
        for frame in segment.get("frames", []):
            _span({"start_ms": frame["timestamp_ms"], "end_ms": frame["timestamp_ms"] + 1},
                  segment["span"]["start_ms"], segment["span"]["end_ms"] + 1)
            if frame.get("frame_id") in frame_ids:
                raise ValueError("frames_manifest.json frame_id 重复")
            frame_ids.add(frame.get("frame_id"))
            _file(root, frame.get("file"))
            if frame.get("reason") == "change":
                change_frames += 1
            elif frame.get("reason") == "anchor":
                anchor_frames += 1
            elif frame.get("reason") == "representative":
                representative_frames += 1
        signal_ids = set()
        for signal in segment.get("change_signals", []):
            if signal.get("signal_id") in signal_ids:
                raise ValueError("change_signal_id 重复")
            signal_ids.add(signal.get("signal_id"))
            if not set(signal.get("selected_frame_ids", [])) <= frame_ids:
                raise ValueError("change signal 引用了不存在的 frame")
    for excluded in manifest.get("excluded_ranges", []):
        _span(excluded.get("span"), 0, duration)
    sampling = manifest.get("sampling", {})
    if sampling.get("frames_total") != len(frame_ids):
        raise ValueError("frames_manifest.json sampling.frames_total 不匹配")
    if sampling.get("frames_change") != change_frames:
        raise ValueError("frames_manifest.json sampling.frames_change 不匹配")
    if sampling.get("frames_anchor") != anchor_frames:
        raise ValueError("frames_manifest.json sampling.frames_anchor 不匹配")
    if sampling.get("frames_representative") != representative_frames:
        raise ValueError("frames_manifest.json sampling.frames_representative 不匹配")
    return {
        "mode": "frames_only",
        "duration_ms": duration,
        "segments": len(segments),
        "frames": len(frame_ids),
        "change_frames": change_frames,
        "anchor_frames": anchor_frames,
        "representative_frames": representative_frames,
    }


def validate(root: Path, *, max_index_bytes: int = 8192) -> dict:
    root = root.resolve()
    if (root / "frames_manifest.json").is_file() and not (root / "analysis_detail.json").is_file():
        return validate_frames_manifest(root)
    detail_path = root / "analysis_detail.json"
    index_path = root / "search_index.json"
    detail = json.loads(detail_path.read_text(encoding="utf-8"))
    index = json.loads(index_path.read_text(encoding="utf-8"))
    if len(index_path.read_bytes()) > max_index_bytes:
        raise ValueError("search_index.json 超过字节预算")
    if detail.get("schema_version") != "2.0" or detail.get("time_unit") != "ms":
        raise ValueError("详细 JSON schema 或时间单位不正确")
    if index.get("schema_version") != "1.0" or index.get("time_unit") != "ms":
        raise ValueError("索引 schema 或时间单位不正确")
    if index.get("detail_file") != "analysis_detail.json":
        raise ValueError("索引 detail_file 不正确")

    meta = detail["meta"]
    duration = meta["duration_ms"]
    if not isinstance(meta.get("warnings"), list):
        raise ValueError("meta.warnings 必须是数组")
    demo = meta.get("processing_mode") == "demo"
    media_type = meta.get("media_type", "video")
    if media_type not in ("video", "image"):
        raise ValueError("meta.media_type 不安全")
    image = media_type == "image"

    scenes = detail["scenes"]
    visual = detail["dimensions"]["visual"]
    audio = detail["dimensions"]["audio"]
    speech = detail["dimensions"]["speech"]
    if image:
        if duration is not None:
            raise ValueError("图片结果 meta.duration_ms 必须为 null")
        if meta.get("has_audio") is not False:
            raise ValueError("图片结果 meta.has_audio 必须为 false")
        overall = detail.get("overall")
        if (
            not isinstance(overall, dict)
            or not isinstance(overall.get("summary"), str)
            or not overall["summary"].strip()
        ):
            raise ValueError("图片结果缺少 overall.summary")
        if index.get("media_type") != "image":
            raise ValueError("图片索引缺少 media_type=image")
        index_overall = index.get("overall")
        if (
            not isinstance(index_overall, dict)
            or not isinstance(index_overall.get("summary"), str)
            or not index_overall["summary"].strip()
        ):
            raise ValueError("图片索引缺少 overall.summary")
        if scenes or detail.get("key_moments") or detail.get("timeline"):
            raise ValueError("图片结果的 scenes/key_moments/timeline 必须为空数组")
        if (
            visual.get("segments")
            or visual.get("changes")
            or visual.get("change_signals")
            or audio.get("events")
            or audio.get("clips")
            or speech.get("utterances")
        ):
            raise ValueError("图片结果不应包含视频/音频/语音明细")
        if index.get("scenes") or index.get("key_moments") or index.get("transcript_outline"):
            raise ValueError("图片索引的 scenes/key_moments/transcript_outline 必须为空数组")
        stats = index.get("stats", {})
        if any(
            stats.get(key, 0) != 0
            for key in ("scene_count", "utterance_count", "audio_event_count", "key_moment_count")
        ):
            raise ValueError("图片索引 stats 必须全为 0")
    elif type(duration) is not int or duration < 0:
        raise ValueError("meta.duration_ms 必须是整数毫秒")
    scene_ids = [scene["scene_id"] for scene in scenes]
    if len(scene_ids) != len(set(scene_ids)):
        raise ValueError("scene_id 重复")
    for scene in scenes:
        _span(scene["span"], 0, duration)
        for usable in scene.get("usable_ranges", []):
            _span(usable, scene["span"]["start_ms"], scene["span"]["end_ms"])

    frame_ids = set()
    change_ids = []
    for segment in visual["segments"]:
        _span(segment["span"], 0, duration)
        if segment.get("status") not in ("ok", "no_usable_frames"):
            raise ValueError("segment.status 不安全")
        timestamps = []
        for frame in segment["frames"]:
            if frame["frame_id"] in frame_ids:
                raise ValueError("frame_id 重复")
            frame_ids.add(frame["frame_id"])
            timestamps.append(frame["timestamp_ms"])
            if not segment["span"]["start_ms"] <= frame["timestamp_ms"] < segment["span"]["end_ms"]:
                raise ValueError("frame 时间不在 segment 内")
            if not demo:
                _file(root, frame.get("file"))
            if frame.get("reason") not in ("anchor", "change", "representative"):
                raise ValueError("frame.reason 不安全")
        if timestamps != sorted(timestamps):
            raise ValueError("frames 未排序")
    for change in visual["changes"]:
        change_ids.append(change["change_id"])
        _span(change["span"], 0, duration)
        if not set(change.get("frame_ids", [])) <= frame_ids:
            raise ValueError("change 引用了不存在的 frame")
        if len({frame for frame in change.get("frame_ids", [])}) < 2:
            raise ValueError("change 需要至少两个不同帧")
    if len(change_ids) != len(set(change_ids)):
        raise ValueError("change_id 重复")
    for signal in visual.get("change_signals", []):
        _span(signal["span"], 0, duration)
        if not set(signal.get("selected_frame_ids", [])) <= frame_ids:
            raise ValueError("signal 引用了不存在的 frame")

    event_ids = set()
    for event in audio["events"]:
        _span(event["span"], 0, duration)
        event_ids.add(event["event_id"])
    if len(event_ids) != len(audio["events"]):
        raise ValueError("event_id 重复")
    for clip in audio["clips"]:
        _span(clip["trim_span"], 0, duration)
        if clip["event_id"] not in event_ids:
            raise ValueError("clip 引用了不存在的 event")
        if not demo:
            path = _file(root, clip.get("file"))
            with wave.open(str(path), "rb") as reader:
                if (reader.getnchannels(), reader.getframerate(), reader.getsampwidth()) != (1, 16000, 2):
                    raise ValueError("clip WAV 不是 16k 单声道 PCM16")
    for span in audio.get("speech_ranges", []):
        _span(span, 0, duration)

    utterance_ids = set()
    for utterance in speech["utterances"]:
        _span(utterance["span"], 0, duration)
        if utterance.get("asr_span"):
            _span(utterance["asr_span"], 0, duration)
        utterance_ids.add(utterance["utterance_id"])
        if utterance.get("status") not in ("ok", "empty", "failed", "skipped", "pending"):
            raise ValueError("utterance.status 不安全")
        if not demo and utterance.get("file"):
            _file(root, utterance["file"])
    if len(utterance_ids) != len(speech["utterances"]):
        raise ValueError("utterance_id 重复")

    for moment in detail["key_moments"]:
        _span(moment["span"], 0, duration)
        if moment.get("scene_id") not in set(scene_ids):
            raise ValueError("key moment 引用了不存在的 scene")
    for excluded in visual.get("excluded_ranges", []):
        _span(excluded["span"], 0, duration)
    previous = None
    for entry in detail["timeline"]:
        _span(entry["span"], 0, duration)
        key = (entry["span"]["start_ms"], entry["type"], entry["id"])
        if previous is not None and key < previous:
            raise ValueError("timeline 未排序")
        previous = key

    for scene in scenes:
        if not set(scene.get("visual_change_ids", [])) <= set(change_ids):
            raise ValueError("scene 引用了不存在的 change")
        if not set(scene.get("audio_event_ids", [])) <= event_ids:
            raise ValueError("scene 引用了不存在的 event")
        if not set(scene.get("utterance_ids", [])) <= utterance_ids:
            raise ValueError("scene 引用了不存在的 utterance")

    verified = verify(detail, index, index_path)
    return {
        **verified,
        "duration_ms": duration,
        "segments": len(visual["segments"]),
        "frames": len(frame_ids),
        "change_signals": len(visual.get("change_signals", [])),
        "speech_utterances": len(speech["utterances"]),
        "clips": len(audio["clips"]),
        "timeline": len(detail["timeline"]),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Validate StoryForge two-JSON outputs")
    parser.add_argument("output", type=Path)
    parser.add_argument("--max-index-bytes", type=int, default=8192)
    args = parser.parse_args()
    try:
        result = validate(args.output, max_index_bytes=args.max_index_bytes)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, wave.Error, json.JSONDecodeError) as error:
        parser.exit(1, f"FAIL: {error}\n")
    print("PASS: " + json.dumps(result, ensure_ascii=False))