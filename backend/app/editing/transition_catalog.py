from __future__ import annotations

from typing import Any

from app.effect_library.registry import get_effect_library

CATALOG_VERSION = "1.1"


def transition_specs() -> dict[str, dict[str, Any]]:
    return get_effect_library().transitions


def get_spec(transition_type: str) -> dict[str, Any] | None:
    return transition_specs().get(transition_type)


def catalog_payload() -> dict[str, Any]:
    library = get_effect_library()
    types: list[dict[str, Any]] = []
    for transition_type, spec in library.transitions.items():
        types.append(
            {
                "type": transition_type,
                "label": spec["label"],
                "description": spec.get("description", ""),
                "author": spec.get("author", ""),
                "version": spec.get("version", "1.0.0"),
                "category": spec.get("category", ""),
                "tags": list(spec.get("tags", [])),
                "thumbnail": spec.get("thumbnail", ""),
                "source": spec.get("source", "builtin"),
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
    return {
        "version": CATALOG_VERSION,
        "types": types,
        "errors": list(library.errors),
    }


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
            minimum = definition.get("min")
            maximum = definition.get("max")
            if minimum is not None and value < minimum:
                issues.append(f"转场参数 {name} 小于最小值 {minimum}")
            if maximum is not None and value > maximum:
                issues.append(f"转场参数 {name} 大于最大值 {maximum}")
        elif param_type == "boolean":
            if not isinstance(value, bool):
                issues.append(f"转场参数 {name} 必须是布尔值")
        elif param_type == "enum":
            if value not in (definition.get("options") or []):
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