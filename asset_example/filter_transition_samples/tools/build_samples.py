"""Build sample filter/transition manifests, LUT and upload bundles.

Run from the repository root:
    python asset_example/filter_transition_samples/tools/build_samples.py

The generated files are intentionally plain data. No executable code is
included in manifests or bundles.
"""

from __future__ import annotations

import csv
import json
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
AUTHOR = "StoryForge Samples"
VERSION = "1.0.0"

FILTERS = [
    {
        "schema": "storyforge.filter/1",
        "id": "cinema_teal_orange",
        "label": "青橙电影",
        "description": "暗部偏青、高光偏橙的电影感调色；强度可调，适合人物和城市夜景。",
        "author": AUTHOR,
        "version": VERSION,
        "category": "film",
        "tags": ["cinematic", "teal-orange", "portrait", "city"],
        "targets": ["video"],
        "params": {
            "strength": {
                "label": "强度",
                "type": "number",
                "min": 0,
                "max": 1,
                "default": 0.8,
            }
        },
        "renderer": {
            "kind": "color_pipeline",
            "matrix": [
                1.06, -0.03, 0.01, 0, 0.01,
                -0.01, 1.01, 0.02, 0, 0,
                -0.02, 0.03, 0.95, 0, 0.015,
                0, 0, 0, 1, 0,
            ],
            "curves": {
                "r": "clamp(pow(r, 0.96), 0, 1)",
                "g": "clamp(pow(g, 1.0), 0, 1)",
                "b": "clamp(pow(b, 1.04), 0, 1)",
            },
            "mix_param": "strength",
        },
    },
    {
        "schema": "storyforge.filter/1",
        "id": "faded_memory",
        "label": "褪色回忆",
        "description": "抬高黑位、降低饱和度的复古胶片感，适合回忆、旧物和抒情段落。",
        "author": AUTHOR,
        "version": VERSION,
        "category": "vintage",
        "tags": ["faded", "film", "nostalgia", "low-contrast"],
        "targets": ["video"],
        "params": {
            "strength": {
                "label": "强度",
                "type": "number",
                "min": 0,
                "max": 1,
                "default": 0.7,
            }
        },
        "renderer": {
            "kind": "color_pipeline",
            "matrix": [
                0.86, 0.11, 0.03, 0, 0.025,
                0.08, 0.87, 0.05, 0, 0.02,
                0.06, 0.10, 0.84, 0, 0.035,
                0, 0, 0, 1, 0,
            ],
            "curves": {
                "r": "clamp(0.05 + r * 0.90, 0, 1)",
                "g": "clamp(0.05 + g * 0.90, 0, 1)",
                "b": "clamp(0.06 + b * 0.88, 0, 1)",
            },
            "mix_param": "strength",
        },
    },
    {
        "schema": "storyforge.filter/1",
        "id": "night_neon",
        "label": "夜雨霓虹",
        "description": "压暗红通道、提亮蓝青通道的夜景风格，适合霓虹、雨夜和赛博题材。",
        "author": AUTHOR,
        "version": VERSION,
        "category": "night",
        "tags": ["night", "neon", "cyan", "moody"],
        "targets": ["video"],
        "params": {
            "strength": {
                "label": "强度",
                "type": "number",
                "min": 0,
                "max": 1,
                "default": 0.75,
            }
        },
        "renderer": {
            "kind": "color_pipeline",
            "matrix": [
                0.92, 0.02, 0.06, 0, -0.01,
                -0.02, 1.00, 0.06, 0, 0,
                0.02, 0.05, 1.12, 0, 0.01,
                0, 0, 0, 1, 0,
            ],
            "curves": {
                "r": "clamp(pow(r, 1.06), 0, 1)",
                "g": "clamp(pow(g, 1.02), 0, 1)",
                "b": "clamp(pow(b, 0.92), 0, 1)",
            },
            "mix_param": "strength",
        },
    },
    {
        "schema": "storyforge.filter/1",
        "id": "dream_halo",
        "label": "梦境柔光",
        "description": "轻微提亮配合高斯模糊，制造梦境、回忆和柔光滤镜感。",
        "author": AUTHOR,
        "version": VERSION,
        "category": "blur",
        "tags": ["dream", "soft", "glow", "blur"],
        "targets": ["video"],
        "params": {
            "radius": {
                "label": "柔光半径",
                "type": "number",
                "min": 0,
                "max": 24,
                "default": 6,
            }
        },
        "renderer": {
            "kind": "color_pipeline",
            "matrix": [
                1.03, 0, 0, 0, 0.02,
                0, 1.03, 0, 0, 0.02,
                0, 0, 1.03, 0, 0.02,
                0, 0, 0, 1, 0,
            ],
            "spatial": [{"kind": "gaussian_blur", "param": "radius"}],
        },
    },
    {
        "schema": "storyforge.filter/1",
        "id": "detail_crisp",
        "label": "细节增强",
        "description": "轻度对比与 3x3 锐化，适合产品、风景和需要突出纹理的画面。",
        "author": AUTHOR,
        "version": VERSION,
        "category": "sharpen",
        "tags": ["detail", "sharpen", "landscape", "product"],
        "targets": ["video"],
        "params": {
            "amount": {
                "label": "锐化强度",
                "type": "number",
                "min": 0,
                "max": 2,
                "default": 0.7,
            }
        },
        "renderer": {
            "kind": "color_pipeline",
            "matrix": [
                1.04, 0, 0, 0, -0.01,
                0, 1.04, 0, 0, -0.01,
                0, 0, 1.04, 0, -0.01,
                0, 0, 0, 1, 0,
            ],
            "spatial": [{"kind": "sharpen", "param": "amount"}],
        },
    },
    {
        "schema": "storyforge.filter/1",
        "id": "golden_hour_lut",
        "label": "黄金时刻 LUT",
        "description": "内置 17^3 .cube LUT 的暖金色调，演示 LUT 滤镜的发布方式。",
        "author": AUTHOR,
        "version": VERSION,
        "category": "lut",
        "tags": ["warm", "golden-hour", "lut", "film"],
        "targets": ["video"],
        "params": {
            "strength": {
                "label": "强度",
                "type": "number",
                "min": 0,
                "max": 1,
                "default": 0.85,
            }
        },
        "renderer": {
            "kind": "color_pipeline",
            "lut": "../luts/golden_hour.cube",
            "mix_param": "strength",
        },
    },
]

TRANSITIONS = [
    {
        "schema": "storyforge.transition/1",
        "type": "soft_wipe_left",
        "label": "柔和擦除（左）",
        "description": "带柔边的横向擦除，默认从右向左揭示新画面。",
        "author": AUTHOR,
        "version": VERSION,
        "category": "wipe",
        "tags": ["wipe", "soft", "horizontal"],
        "track_types": ["video"],
        "renderer": {"kind": "wipe"},
        "default_duration_ms": 700,
        "min_duration_ms": 200,
        "max_duration_ms": 3000,
        "default_alignment": "center",
        "alignments": ["center", "start", "end"],
        "params": {
            "direction": {
                "label": "方向",
                "type": "enum",
                "options": ["left", "right", "up", "down"],
                "default": "left",
            },
            "softness_px": {
                "label": "边缘柔化",
                "type": "number",
                "min": 0,
                "max": 96,
                "default": 28,
            },
        },
    },
    {
        "schema": "storyforge.transition/1",
        "type": "slide_push_up",
        "label": "向上推入",
        "description": "新画面从下方推入并同时淡化，适合章节切换和短视频转场。",
        "author": AUTHOR,
        "version": VERSION,
        "category": "slide",
        "tags": ["slide", "push", "vertical"],
        "track_types": ["video"],
        "renderer": {"kind": "slide"},
        "default_duration_ms": 600,
        "min_duration_ms": 150,
        "max_duration_ms": 2500,
        "default_alignment": "center",
        "alignments": ["center", "start", "end"],
        "params": {
            "direction": {
                "label": "方向",
                "type": "enum",
                "options": ["left", "right", "up", "down"],
                "default": "up",
            },
            "fade": {
                "label": "同时淡化",
                "type": "boolean",
                "default": True,
            },
        },
    },
    {
        "schema": "storyforge.transition/1",
        "type": "drift_zoom",
        "label": "漂移缩放",
        "description": "新画面从略大的缩放比例缓入，适合强调情绪和场景转换。",
        "author": AUTHOR,
        "version": VERSION,
        "category": "zoom",
        "tags": ["zoom", "drift", "smooth"],
        "track_types": ["video"],
        "renderer": {"kind": "zoom_dissolve"},
        "default_duration_ms": 900,
        "min_duration_ms": 300,
        "max_duration_ms": 4000,
        "default_alignment": "center",
        "alignments": ["center", "start", "end"],
        "params": {
            "zoom_from": {
                "label": "起始缩放",
                "type": "number",
                "min": 1.0,
                "max": 1.35,
                "default": 1.08,
            },
            "curve": {
                "label": "曲线",
                "type": "enum",
                "options": ["linear", "ease_in_out"],
                "default": "ease_in_out",
            },
        },
    },
    {
        "schema": "storyforge.transition/1",
        "type": "quick_soft_cut",
        "label": "快速柔切",
        "description": "短时长缓入缓出叠化，适合采访、vlog 和快节奏剪辑。",
        "author": AUTHOR,
        "version": VERSION,
        "category": "dissolve",
        "tags": ["dissolve", "quick", "vlog"],
        "track_types": ["video"],
        "renderer": {"kind": "dissolve"},
        "default_duration_ms": 250,
        "min_duration_ms": 80,
        "max_duration_ms": 1200,
        "default_alignment": "center",
        "alignments": ["center", "start", "end"],
        "params": {
            "curve": {
                "label": "曲线",
                "type": "enum",
                "options": ["linear", "ease_in_out"],
                "default": "ease_in_out",
            }
        },
    },
    {
        "schema": "storyforge.transition/1",
        "type": "music_crossfade",
        "label": "音乐交叉淡化",
        "description": "等功率音频交叉淡化，适合 BGM 连续衔接和段落过渡。",
        "author": AUTHOR,
        "version": VERSION,
        "category": "audio",
        "tags": ["audio", "crossfade", "music"],
        "track_types": ["audio"],
        "renderer": {"kind": "audio_crossfade"},
        "default_duration_ms": 400,
        "min_duration_ms": 50,
        "max_duration_ms": 10000,
        "default_alignment": "center",
        "alignments": ["center", "start", "end"],
        "params": {
            "curve": {
                "label": "曲线",
                "type": "enum",
                "options": ["linear", "equal_power"],
                "default": "equal_power",
            }
        },
    },
]


def write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def make_golden_hour_lut(path: Path, size: int = 17) -> None:
    def contrast(value: float, amount: float = 1.06) -> float:
        return (value - 0.5) * amount + 0.5

    def clamp(value: float) -> float:
        return min(1.0, max(0.0, value))

    lines = [
        'TITLE "Golden Hour"',
        f"LUT_3D_SIZE {size}",
        "DOMAIN_MIN 0.0 0.0 0.0",
        "DOMAIN_MAX 1.0 1.0 1.0",
    ]
    for blue in range(size):
        for green in range(size):
            for red in range(size):
                r = red / (size - 1)
                g = green / (size - 1)
                b = blue / (size - 1)
                # Gentle S-curve, lifted shadows and a warm golden tint.
                r = contrast(r * 0.94 + 0.05)
                g = contrast(g * 0.94 + 0.04)
                b = contrast(b * 0.92 + 0.02)
                r = clamp(r * 1.05 + 0.01)
                g = clamp(g * 1.01)
                b = clamp(b * 0.90)
                lines.append(f"{r:.6f} {g:.6f} {b:.6f}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def make_bundle(path: Path, entries: list[tuple[str, Path]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(
        path, "w", compression=zipfile.ZIP_DEFLATED
    ) as archive:
        for archive_name, source in entries:
            archive.write(source, arcname=archive_name)


def build() -> None:
    filters_dir = ROOT / "filters"
    transitions_dir = ROOT / "transitions"
    luts_dir = ROOT / "luts"
    luts_dir.mkdir(parents=True, exist_ok=True)
    make_golden_hour_lut(luts_dir / "golden_hour.cube")

    index_entries: list[dict] = []
    for manifest in FILTERS:
        filter_id = manifest["id"]
        manifest_path = filters_dir / f"{filter_id}.json"
        write_json(manifest_path, manifest)
        entries = [("filters/" + manifest_path.name, manifest_path)]
        if manifest.get("renderer", {}).get("lut"):
            entries.append(("luts/golden_hour.cube", luts_dir / "golden_hour.cube"))
        bundle_path = ROOT / "bundles" / "filters" / f"{filter_id}.zip"
        make_bundle(bundle_path, entries)
        index_entries.append(
            {
                "kind": "filter",
                "asset_type": "filters",
                "id": filter_id,
                "label": manifest["label"],
                "description": manifest["description"],
                "version": manifest["version"],
                "category": manifest.get("category", ""),
                "tags": manifest.get("tags", []),
                "manifest": f"filters/{manifest_path.name}",
                "bundle": f"bundles/filters/{bundle_path.name}",
                "has_lut": bool(manifest.get("renderer", {}).get("lut")),
            }
        )

    for manifest in TRANSITIONS:
        transition_id = manifest["type"]
        manifest_path = transitions_dir / f"{transition_id}.json"
        write_json(manifest_path, manifest)
        bundle_path = ROOT / "bundles" / "transitions" / f"{transition_id}.zip"
        make_bundle(
            bundle_path,
            [("transitions/" + manifest_path.name, manifest_path)],
        )
        index_entries.append(
            {
                "kind": "transition",
                "asset_type": "transitions",
                "id": transition_id,
                "label": manifest["label"],
                "description": manifest["description"],
                "version": manifest["version"],
                "category": manifest.get("category", ""),
                "tags": manifest.get("tags", []),
                "manifest": f"transitions/{manifest_path.name}",
                "bundle": f"bundles/transitions/{bundle_path.name}",
                "has_lut": False,
            }
        )

    write_json(
        ROOT / "index.json",
        {
            "name": "StoryForge 滤镜 / 转场示例素材",
            "version": VERSION,
            "note": "asset_type 必须为 filters 或 transitions；上传 bundle 或 manifest 二选一。",
            "assets": index_entries,
        },
    )

    csv_path = ROOT / "catalog.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "asset_type",
                "id",
                "label",
                "description",
                "category",
                "tags",
                "version",
                "bundle",
                "manifest",
                "has_lut",
            ]
        )
        for entry in index_entries:
            writer.writerow(
                [
                    entry["asset_type"],
                    entry["id"],
                    entry["label"],
                    entry["description"],
                    entry["category"],
                    "|".join(entry["tags"]),
                    entry["version"],
                    entry["bundle"],
                    entry["manifest"],
                    "yes" if entry["has_lut"] else "no",
                ]
            )
    print(f"Generated {len(index_entries)} assets in {ROOT}")


if __name__ == "__main__":
    build()