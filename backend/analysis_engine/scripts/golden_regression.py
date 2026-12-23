"""Offline golden regression harness for the analysis engine.

Runs the full video analysis pipeline with a deterministic in-memory model
transport (no cloud calls), then records two fingerprints:

* strict   - deterministic outputs: frame extraction (files + timestamps),
             scene segmentation, frame stats (diff/std/blur), change signals,
             excluded ranges, VAD ranges, CED events, and file hashes.
* structure- model-dependent outputs: only schema/shape/counts and the output
             validator result (never compare model semantics).

Usage (run with the interpreter under test):

    python scripts/golden_regression.py record --output-root <dir>
    python scripts/golden_regression.py compare --baseline <dir> --candidate <dir> --report-dir <dir>
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import re
import shutil
import sys
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch

ENGINE_ROOT = Path(__file__).resolve().parents[1]
BACKEND_ROOT = ENGINE_ROOT.parent
for _path in (str(ENGINE_ROOT), str(BACKEND_ROOT)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

MOCK_SETTINGS = {
    "schema_version": 1,
    "purposes": {
        "vision": {
            "provider": "dashscope",
            "base_url": "https://mock.invalid/v1",
            "api_key": "mock-replay-key-000000",
            "model": "qwen3.8-flash",
        },
        "asr": {
            "provider": "xiaomimimo",
            "base_url": "https://mock.invalid/v1",
            "api_key": "mock-replay-key-000000",
            "model": "mimo-v2.5-asr",
        },
    },
}

HASHED_DIRS = ("frames", "frames_model", "frames_grid", "media", "clips")


def _chat_reply(content: str, model: str) -> dict:
    return {
        "model": model,
        "choices": [
            {"message": {"role": "assistant", "content": content}, "finish_reason": "stop"}
        ],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1},
    }


def _message_text(messages: list) -> tuple[str, bool]:
    parts: list[str] = []
    has_audio = False
    for message in messages or []:
        content = message.get("content") if isinstance(message, dict) else None
        if isinstance(content, str):
            parts.append(content)
        elif isinstance(content, list):
            for item in content:
                if not isinstance(item, dict):
                    continue
                if item.get("type") == "text" and isinstance(item.get("text"), str):
                    parts.append(item["text"])
                elif item.get("type") == "input_audio":
                    has_audio = True
    return "\n".join(parts), has_audio


def replay_handler(url: str, headers: dict, payload: dict) -> dict:
    """Deterministic recorded-response replay keyed only on request content."""
    messages = payload.get("messages") or []
    text, has_audio = _message_text(messages)
    model = str(payload.get("model") or "mock-model")
    if has_audio:
        return _chat_reply("<chinese>固定回放语音转录文本。", model)
    if "必须恰好覆盖这些 frame_id：" in text:
        tail = text.split("必须恰好覆盖这些 frame_id：", 1)[1]
        ids = re.findall(r"f\d+", tail.split("\n", 1)[0])
        body = [
            {"frame_id": frame_id, "description": f"固定回放画面描述（{frame_id}）。"}
            for frame_id in ids
        ]
        return _chat_reply(json.dumps(body, ensure_ascii=False), model)
    if "镜头区间为" in text and '"changes"' in text:
        body = {"summary": "固定回放镜头摘要。", "changes": []}
        return _chat_reply(json.dumps(body, ensure_ascii=False), model)
    if "视频剪辑分析助手" in text:
        body = {
            "overall": {
                "title": "固定回放标题",
                "one_line_summary": "固定回放单行摘要",
                "summary": "固定回放整体汇总。",
                "content_type": "测试",
                "tone": ["平静"],
                "narrative_structure": [],
                "main_subjects": [],
                "locations": [],
                "keywords": [],
                "cross_modal_insights": [],
                "evidence": {
                    "scene_ids": [],
                    "change_ids": [],
                    "audio_event_ids": [],
                    "utterance_ids": [],
                },
                "editing_suggestions": [],
            },
            "chunk_summary": "固定回放片段汇总。",
            "scenes": [],
            "key_moments": [],
            "facets": {},
            "cross_modal_notes": [],
        }
        return _chat_reply(json.dumps(body, ensure_ascii=False), model)
    return _chat_reply("固定回放画面描述。", model)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _hash_outputs(output_dir: Path) -> dict:
    files: dict[str, dict] = {}
    for name in HASHED_DIRS:
        base = output_dir / name
        if not base.exists():
            continue
        for path in sorted(base.rglob("*")):
            if path.is_file():
                relative = path.relative_to(output_dir).as_posix()
                files[relative] = {
                    "sha256": _sha256(path),
                    "size": path.stat().st_size,
                }
    return files


def _shape(value, depth: int = 0):
    """Coarse type/shape summary; used only for model-dependent outputs."""
    if isinstance(value, dict):
        if depth >= 2:
            return {"type": "dict", "keys": sorted(value.keys())}
        return {
            "type": "dict",
            "keys": sorted(value.keys()),
            "children": {key: _shape(value[key], depth + 1) for key in sorted(value.keys())},
        }
    if isinstance(value, list):
        if not value:
            return {"type": "list", "len": 0}
        if depth >= 2:
            return {"type": "list", "len": len(value)}
        first = value[0]
        if isinstance(first, dict):
            keys = sorted({key for item in value if isinstance(item, dict) for key in item})
            return {"type": "list", "len": len(value), "item_keys": keys}
        return {"type": "list", "len": len(value), "item_type": type(first).__name__}
    return {"type": type(value).__name__}


def _span(span) -> list[int]:
    return [span.start_ms, span.end_ms]


def _signal_dict(signal) -> dict:
    item = asdict(signal)
    item["span"] = _span(signal.span)
    item["selected_frame_ids"] = list(signal.selected_frame_ids)
    return item


def _build_fingerprint(result, output_dir: Path, raw_segments: list, scan_stats: list) -> dict:
    from scripts.validate_outputs import validate

    visual = result.visual
    segments = []
    for segment in visual.segments:
        segments.append(
            {
                "segment_id": segment.segment_id,
                "span": _span(segment.span),
                "status": segment.status,
                "change_signals": [_signal_dict(signal) for signal in segment.change_signals],
                "frames": [
                    {
                        "frame_id": frame.frame_id,
                        "timestamp_ms": frame.timestamp_ms,
                        "file": frame.file,
                        "reason": frame.reason,
                        "change_signal_id": frame.change_signal_id,
                        "requested_ms": frame.requested_ms,
                        "extracted_ms": frame.extracted_ms,
                        "approximate": frame.approximate,
                        "near_duplicate_of": frame.near_duplicate_of,
                    }
                    for frame in segment.frames
                ],
            }
        )

    audio = result.audio
    speech = result.speech
    strict = {
        "media": {
            "duration_ms": result.media.duration_ms,
            "has_audio": result.media.has_audio,
        },
        "raw_scene_segments": raw_segments,
        "frame_stats": scan_stats,
        "segments": segments,
        "visual_change_signals": [_signal_dict(signal) for signal in visual.change_signals],
        "excluded_ranges": [
            {
                "span": _span(item.span),
                "reason": item.reason,
                "reasons": list(item.reasons),
            }
            for item in visual.excluded_ranges
        ],
        "audio": {
            "status": audio.status,
            "has_audio": audio.has_audio,
            "events": [
                {
                    **asdict(event),
                    "span": _span(event.span),
                    "alternatives": [
                        {"label": alt.label, "score": alt.score} for alt in event.alternatives
                    ],
                }
                for event in audio.events
            ],
            "clips": [
                {**asdict(clip), "trim_span": _span(clip.trim_span)} for clip in audio.clips
            ],
        },
        "speech": {
            "status": speech.status,
            "has_speech": speech.has_speech,
            "vad_ranges": [_span(span) for span in speech.vad_ranges],
            "utterances": [
                {
                    "utterance_id": utterance.utterance_id,
                    "span": _span(utterance.span),
                    "status": utterance.status,
                    "source_vad_spans": [_span(span) for span in utterance.source_vad_spans],
                    "padding_ms": utterance.padding_ms,
                    "file": utterance.file,
                    "asr_span": _span(utterance.asr_span) if utterance.asr_span else None,
                }
                for utterance in speech.utterances
            ],
        },
        "files": _hash_outputs(output_dir),
    }

    detail = json.loads((output_dir / "analysis_detail.json").read_text(encoding="utf-8"))
    index = json.loads((output_dir / "search_index.json").read_text(encoding="utf-8"))
    validation = validate(output_dir)
    structure = {
        "result_status": result.status,
        "aggregation_status": result.aggregation.status if result.aggregation else None,
        "aggregation_overall_source": result.aggregation.overall.source if result.aggregation else None,
        "warnings": sorted(
            str(item.get("code", "")) for item in result.warnings if isinstance(item, dict)
        ),
        "detail_shape": _shape(detail),
        "index_shape": _shape(index),
        "index_bytes": (output_dir / "search_index.json").stat().st_size,
        "validation": validation,
    }
    return {"strict": strict, "structure": structure}


def _sample_sources(explicit: list[str] | None) -> list[Path]:
    if explicit:
        paths = [Path(item).resolve() for item in explicit]
    else:
        paths = sorted((ENGINE_ROOT / "vedio").glob("*.mp4"))
    if not paths:
        raise SystemExit("no golden sample videos found")
    return paths


def record(args) -> int:
    from model_gateway import MockTransport, bootstrap_gateway, reset_gateway

    from storyforge.config import load_config
    from storyforge.output import write_results
    from storyforge.pipeline import analyze_video
    from storyforge import visual as visual_mod
    from storyforge.telemetry import run_session, stage

    output_root = Path(args.output_root).resolve()
    if output_root.exists():
        shutil.rmtree(output_root)
    output_root.mkdir(parents=True)
    samples_dir = output_root / "samples"
    fingerprints_dir = output_root / "fingerprints"
    fingerprints_dir.mkdir()
    settings_path = output_root / "_mock_model_settings.json"
    settings_path.write_text(json.dumps(MOCK_SETTINGS, ensure_ascii=False, indent=2), encoding="utf-8")

    config_path = Path(args.config).resolve() if args.config else ENGINE_ROOT / "config.json"
    config = load_config(config_path)
    sources = _sample_sources(args.samples)

    index: dict = {
        "python": sys.version.split()[0],
        "executable": sys.executable,
        "packages": {},
        "samples": {},
    }
    for name in ("numpy", "opencv-python", "scenedetect", "onnxruntime", "Pillow", "requests"):
        try:
            index["packages"][name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            index["packages"][name] = None

    for source in sources:
        stem = source.stem
        output_dir = samples_dir / stem
        output_dir.mkdir(parents=True)
        raw_segments: list[dict] = []
        scan_stats: list[dict] = []

        original_detect = visual_mod.detect_segments
        original_scan = visual_mod.scan_frame_stats

        def wrapped_detect(*a, **kw):
            detected = original_detect(*a, **kw)
            raw_segments.extend(
                {"segment_id": seg.segment_id, "span": _span(seg.span)} for seg in detected
            )
            return detected

        def wrapped_scan(*a, **kw):
            stats = original_scan(*a, **kw)
            scan_stats.extend(asdict(stat) for stat in stats)
            return stats

        with run_session(output_dir, "analysis"):
            with stage("model_gateway"):
                reset_gateway()
                bootstrap_gateway(settings_path, transport=MockTransport(replay_handler))
            with patch.object(visual_mod, "detect_segments", wrapped_detect), patch.object(
                visual_mod, "scan_frame_stats", wrapped_scan
            ):
                result = analyze_video(source, output_dir, config)
            with stage("write_results"):
                write_results(result, output_dir, "analysis", config)

        fingerprint = _build_fingerprint(result, output_dir, raw_segments, scan_stats)
        fingerprint = json.loads(json.dumps(fingerprint, ensure_ascii=False))
        fingerprint_path = fingerprints_dir / f"{stem}.json"
        fingerprint_path.write_text(
            json.dumps(fingerprint, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        index["samples"][stem] = {
            "source_sha256": _sha256(source),
            "fingerprint_sha256": _sha256(fingerprint_path),
            "strict_sha256": _sha256_value(fingerprint["strict"]),
            "structure_sha256": _sha256_value(fingerprint["structure"]),
        }
        print(f"recorded {stem}: {len(fingerprint['strict']['files'])} files", flush=True)

    (output_root / "index.json").write_text(
        json.dumps(index, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    write_hash_manifest(output_root)
    return 0


def _sha256_value(value) -> str:
    text = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def write_hash_manifest(root: Path) -> None:
    entries = {}
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(root).as_posix()
        if relative in ("sha256_manifest.json", "MANIFEST.sha256"):
            continue
        entries[relative] = {"sha256": _sha256(path), "size": path.stat().st_size}
    manifest = {"algorithm": "sha256", "file_count": len(entries), "files": entries}
    (root / "sha256_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    lines = [f"{item['sha256']}  {relative}" for relative, item in entries.items()]
    (root / "MANIFEST.sha256").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _float_close(left, right) -> bool:
    tolerance = max(1e-6, 1e-9 * max(abs(left), abs(right)))
    return abs(left - right) <= tolerance


def diff_values(left, right, path: str, diffs: list, tolerated: list) -> None:
    if isinstance(left, dict) and isinstance(right, dict):
        for key in sorted(set(left) | set(right)):
            child = f"{path}.{key}" if path else key
            if key not in left or key not in right:
                diffs.append({"path": child, "baseline": left.get(key), "candidate": right.get(key)})
            else:
                diff_values(left[key], right[key], child, diffs, tolerated)
        return
    if isinstance(left, list) and isinstance(right, list):
        if len(left) != len(right):
            diffs.append(
                {"path": f"{path}.length", "baseline": len(left), "candidate": len(right)}
            )
            return
        for index, (a, b) in enumerate(zip(left, right)):
            diff_values(a, b, f"{path}[{index}]", diffs, tolerated)
        return
    if (
        isinstance(left, (int, float))
        and isinstance(right, (int, float))
        and not isinstance(left, bool)
        and not isinstance(right, bool)
    ):
        if left == right:
            return
        if _float_close(float(left), float(right)):
            tolerated.append({"path": path, "baseline": left, "candidate": right})
            return
        diffs.append({"path": path, "baseline": left, "candidate": right})
        return
    if left != right:
        diffs.append({"path": path, "baseline": left, "candidate": right})


def compare(args) -> int:
    baseline = Path(args.baseline).resolve()
    candidate = Path(args.candidate).resolve()
    report_dir = Path(args.report_dir).resolve()
    report_dir.mkdir(parents=True, exist_ok=True)

    base_index = json.loads((baseline / "index.json").read_text(encoding="utf-8"))
    cand_index = json.loads((candidate / "index.json").read_text(encoding="utf-8"))
    samples = sorted(set(base_index["samples"]) | set(cand_index["samples"]))
    report: dict = {
        "baseline": str(baseline),
        "candidate": str(candidate),
        "baseline_versions": base_index.get("packages"),
        "candidate_versions": cand_index.get("packages"),
        "samples": {},
        "passed": True,
    }
    for stem in samples:
        base_fp = json.loads(
            (baseline / "fingerprints" / f"{stem}.json").read_text(encoding="utf-8")
        )
        cand_fp = json.loads(
            (candidate / "fingerprints" / f"{stem}.json").read_text(encoding="utf-8")
        )
        strict_diffs: list = []
        tolerated: list = []
        diff_values(base_fp["strict"], cand_fp["strict"], "", strict_diffs, tolerated)
        structure_diffs: list = []
        diff_values(base_fp["structure"], cand_fp["structure"], "", structure_diffs, [])
        sample_passed = not strict_diffs and not structure_diffs
        report["samples"][stem] = {
            "passed": sample_passed,
            "strict_diff_count": len(strict_diffs),
            "strict_diffs": strict_diffs[:200],
            "float_tolerated_count": len(tolerated),
            "float_tolerated": tolerated[:100],
            "structure_diff_count": len(structure_diffs),
            "structure_diffs": structure_diffs[:100],
        }
        report["passed"] = report["passed"] and sample_passed

    (report_dir / "compare_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    lines = [
        "# Golden regression comparison report",
        "",
        f"- baseline: {baseline}",
        f"- candidate: {candidate}",
        f"- baseline packages: {json.dumps(base_index.get('packages'), ensure_ascii=False)}",
        f"- candidate packages: {json.dumps(cand_index.get('packages'), ensure_ascii=False)}",
        f"- result: {'PASS' if report['passed'] else 'FAIL'}",
        "",
        "| sample | strict diffs | float tolerated | structure diffs | result |",
        "| --- | --- | --- | --- | --- |",
    ]
    for stem, item in report["samples"].items():
        lines.append(
            f"| {stem} | {item['strict_diff_count']} | {item['float_tolerated_count']} | "
            f"{item['structure_diff_count']} | {'PASS' if item['passed'] else 'FAIL'} |"
        )
    for stem, item in report["samples"].items():
        if item["strict_diffs"] or item["structure_diffs"]:
            lines += ["", f"## {stem} differences", "", "~~~json"]
            lines.append(
                json.dumps(
                    {
                        "strict_diffs": item["strict_diffs"],
                        "structure_diffs": item["structure_diffs"],
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            lines.append("~~~")
    (report_dir / "compare_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    write_hash_manifest(report_dir)
    print(f"comparison {'PASS' if report['passed'] else 'FAIL'}; report: {report_dir}")
    return 0 if report["passed"] else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    record_parser = sub.add_parser("record")
    record_parser.add_argument("--output-root", required=True)
    record_parser.add_argument("--config")
    record_parser.add_argument("--samples", nargs="*")
    record_parser.set_defaults(func=record)
    compare_parser = sub.add_parser("compare")
    compare_parser.add_argument("--baseline", required=True)
    compare_parser.add_argument("--candidate", required=True)
    compare_parser.add_argument("--report-dir", required=True)
    compare_parser.set_defaults(func=compare)
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
