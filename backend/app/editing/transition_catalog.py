from __future__ import annotations

from typing import Any

CATALOG_VERSION = "1.0"

TRANSITION_CATALOG: dict[str, dict[str, Any]] = {
    "cross_dissolve": {
        "label": "交叉叠化",
        "track_types": ["video"],
        "renderer": {"kind": "dissolve"},
        "default_duration_ms": 500,
        "min_duration_ms": 100,
        "max_duration_ms": 5000,
        "default_alignment": "center",
        "alignments": ["center", "start", "end"],
        "params": {
            "curve": {
                "label": "曲线",
                "type": "enum",
                "options": ["linear", "ease_in_out"],
                "default": "linear",
            }
        },
    },
    "slide": {
        "label": "滑动",
        "track_types": ["video"],
        "renderer": {"kind": "slide"},
        "default_duration_ms": 500,
        "min_duration_ms": 100,
        "max_duration_ms": 5000,
        "default_alignment": "center",
        "alignments": ["center", "start", "end"],
        "params": {
            "direction": {
                "label": "方向",
                "type": "enum",
                "options": ["left", "right", "up", "down"],
                "default": "left",
            },
            "fade": {"label": "同时淡化", "type": "boolean", "default": False},
        },
    },
    "wipe": {
        "label": "擦除",
        "track_types": ["video"],
        "renderer": {"kind": "wipe"},
        "default_duration_ms": 600,
        "min_duration_ms": 100,
        "max_duration_ms": 5000,
        "default_alignment": "center",
        "alignments": ["center", "start", "end"],
        "params": {
            "direction": {
                "label": "方向",
                "type": "enum",
                "options": ["left", "right", "up", "down"],
                "default": "right",
            },
            "softness_px": {
                "label": "边缘柔化",
                "type": "number",
                "min": 0,
                "max": 128,
                "default": 16,
            },
        },
    },
    "zoom_dissolve": {
        "label": "缩放叠化",
        "track_types": ["video"],
        "renderer": {"kind": "zoom_dissolve"},
        "default_duration_ms": 700,
        "min_duration_ms": 100,
        "max_duration_ms": 5000,
        "default_alignment": "center",
        "alignments": ["center", "start", "end"],
        "params": {
            "zoom_from": {
                "label": "起始缩放",
                "type": "number",
                "min": 0.5,
                "max": 2.0,
                "default": 1.15,
            },
            "curve": {
                "label": "曲线",
                "type": "enum",
                "options": ["linear", "ease_in_out"],
                "default": "ease_in_out",
            },
        },
    },
    "audio_crossfade": {
        "label": "音频交叉淡化",
        "track_types": ["audio"],
        "renderer": {"kind": "audio_crossfade"},
        "default_duration_ms": 250,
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
}


def get_spec(transition_type: str) -> dict[str, Any] | None:
    return TRANSITION_CATALOG.get(transition_type)


def catalog_payload() -> dict[str, Any]:
    types: list[dict[str, Any]] = []
    for transition_type, spec in TRANSITION_CATALOG.items():
        types.append(
            {
                "type": transition_type,
                "label": spec["label"],
                "track_types": list(spec["track_types"]),
                "renderer": dict(spec["renderer"]),
                "default_duration_ms": spec["default_duration_ms"],
                "min_duration_ms": spec["min_duration_ms"],
                "max_duration_ms": spec["max_duration_ms"],
                "default_alignment": spec["default_alignment"],
                "alignments": list(spec["alignments"]),
                "params": [
                    {"name": name, **definition}
                    for name, definition in spec["params"].items()
                ],
            }
        )
    return {"version": CATALOG_VERSION, "types": types}


def default_params(transition_type: str) -> dict[str, Any]:
    spec = get_spec(transition_type)
    if spec is None:
        return {}
    return {
        name: definition["default"]
        for name, definition in spec["params"].items()
    }


def validate_transition_params(
    transition_type: str, params: dict[str, Any]
) -> list[str]:
    spec = get_spec(transition_type)
    if spec is None:
        return [f"不支持的转场类型：{transition_type}"]
    issues: list[str] = []
    definitions = spec["params"]
    for name, value in params.items():
        definition = definitions.get(name)
        if definition is None:
            issues.append(f"转场 {transition_type} 不支持参数 {name}")
            continue
        param_type = definition["type"]
        if param_type == "number":
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                issues.append(f"转场参数 {name} 必须是数字")
                continue
            if value < definition["min"] or value > definition["max"]:
                issues.append(
                    f"转场参数 {name} 超出范围 {definition['min']}–{definition['max']}"
                )
        elif param_type == "boolean":
            if not isinstance(value, bool):
                issues.append(f"转场参数 {name} 必须是布尔值")
        elif param_type == "enum":
            if value not in definition["options"]:
                issues.append(f"转场参数 {name} 取值不合法")
        elif param_type == "string":
            if not isinstance(value, str):
                issues.append(f"转场参数 {name} 必须是字符串")
    return issues


def normalize_transition_params(
    transition_type: str, params: dict[str, Any] | None
) -> dict[str, Any]:
    normalized = default_params(transition_type)
    if params:
        normalized.update(params)
    return normalized


def validate_transition_duration(
    transition_type: str, duration_ms: int
) -> list[str]:
    spec = get_spec(transition_type)
    if spec is None:
        return [f"不支持的转场类型：{transition_type}"]
    if duration_ms < spec["min_duration_ms"] or duration_ms > spec["max_duration_ms"]:
        return [
            f"转场时长需在 {spec['min_duration_ms']}–{spec['max_duration_ms']} ms 之间"
        ]
    return []


def default_type_for_track(track_type: str) -> str:
    if track_type == "audio":
        return "audio_crossfade"
    return "cross_dissolve"


def renderer_kind(transition_type: str) -> str | None:
    spec = get_spec(transition_type)
    return None if spec is None else spec["renderer"]["kind"]