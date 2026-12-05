from __future__ import annotations

from copy import deepcopy
from typing import Any

from app.editing.schema import EffectInstance, EffectParam
from app.effect_library.registry import get_effect_library

CATALOG_VERSION = "1.1"

CORE_EFFECT_CATALOG: dict[str, dict[str, Any]] = {
    "opacity": {
        "label": "不透明度",
        "description": "调整视频画面的整体透明度。",
        "targets": ["video", "text"],
        "params": {
            "opacity": {"type": "number", "min": 0.0, "max": 1.0, "default": 1.0}
        },
    },
    "audio_gain": {
        "label": "音量",
        "description": "调整音频片段的增益。",
        "targets": ["audio", "clip"],
        "params": {
            "gain_db": {"type": "number", "min": -60.0, "max": 12.0, "default": 0.0}
        },
    },
    "color_correct": {
        "label": "调色",
        "description": "基础调色参数；当前仅保存，尚未进入渲染。",
        "targets": ["video"],
        "params": {
            "exposure": {"type": "number", "min": -2.0, "max": 2.0, "default": 0.0},
            "contrast": {"type": "number", "min": 0.0, "max": 2.0, "default": 1.0},
            "saturation": {"type": "number", "min": 0.0, "max": 2.0, "default": 1.0},
            "temperature": {
                "type": "number",
                "min": -100.0,
                "max": 100.0,
                "default": 0.0,
            },
        },
    },
}

TARGET_ALIASES = {
    "video": {"video", "clip"},
    "audio": {"audio", "clip"},
    "text": {"text"},
}


def effect_specs() -> dict[str, dict[str, Any]]:
    specs: dict[str, dict[str, Any]] = {}
    for effect_type, spec in CORE_EFFECT_CATALOG.items():
        entry = deepcopy(spec)
        entry.update(
            {
                "kind": "core",
                "source": "builtin",
                "author": "StoryForge",
                "version": "1.0.0",
            }
        )
        specs[effect_type] = entry
    specs.update(get_effect_library().filters)
    return specs


def get_effect_spec(effect_type: str) -> dict[str, Any] | None:
    return effect_specs().get(effect_type)


def catalog_payload() -> dict[str, Any]:
    library = get_effect_library()
    types = []
    for effect_type, spec in effect_specs().items():
        types.append(
            {
                "type": effect_type,
                "label": spec["label"],
                "description": spec.get("description", ""),
                "author": spec.get("author", ""),
                "version": spec.get("version", "1.0.0"),
                "category": spec.get("category", ""),
                "tags": list(spec.get("tags", [])),
                "thumbnail": spec.get("thumbnail", ""),
                "source": spec.get("source", "builtin"),
                "kind": spec.get("kind", "core"),
                "targets": list(spec["targets"]),
                "params": [
                    {"name": name, **definition}
                    for name, definition in spec["params"].items()
                ],
                "supports_keyframes": False,
                "renderer": (
                    dict(spec["renderer"]) if "renderer" in spec else None
                ),
            }
        )
    return {
        "version": CATALOG_VERSION,
        "types": types,
        "errors": list(library.errors),
    }


def target_kind_for(track_type: str, item_kind: str) -> str:
    if item_kind == "text" or track_type == "subtitle":
        return "text"
    if track_type == "audio":
        return "audio"
    return "video"


def is_target_allowed(effect_type: str, target: str) -> bool:
    spec = get_effect_spec(effect_type)
    if spec is None:
        return False
    allowed = set(spec["targets"])
    return bool(allowed & TARGET_ALIASES.get(target, {target}))


def contains_keyframes(params: dict[str, EffectParam]) -> bool:
    return any(param.mode == "keyframes" for param in params.values())


def default_params(effect_type: str) -> dict[str, EffectParam]:
    spec = get_effect_spec(effect_type)
    if spec is None:
        return {}
    return {
        name: EffectParam(mode="static", value=definition["default"])
        for name, definition in spec["params"].items()
    }


def validate_effect_instance(
    effect: EffectInstance, *, target: str
) -> list[str]:
    issues: list[str] = []
    spec = get_effect_spec(effect.type)
    if spec is None:
        issues.append(f"不支持的效果类型：{effect.type}")
        return issues
    if not is_target_allowed(effect.type, target):
        issues.append(f"效果 {effect.type} 不能用在 {target} 上")
        return issues

    for name, param in effect.params.items():
        definition = spec["params"].get(name)
        if definition is None:
            issues.append(f"效果 {effect.type} 不支持参数 {name}")
            continue
        if param.mode != "static":
            issues.append(f"目前只支持静态效果参数（{effect.type}.{name}）")
            continue
        value = param.value
        param_type = definition.get("type", "number")
        if param_type == "number":
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                issues.append(f"效果参数 {effect.type}.{name} 必须是数字")
                continue
            if (
                definition.get("min") is not None
                and value < definition["min"]
            ):
                issues.append(
                    f"效果参数 {effect.type}.{name} 小于最小值 "
                    f"{definition['min']}"
                )
            if (
                definition.get("max") is not None
                and value > definition["max"]
            ):
                issues.append(
                    f"效果参数 {effect.type}.{name} 大于最大值 "
                    f"{definition['max']}"
                )
        elif param_type == "boolean":
            if not isinstance(value, bool):
                issues.append(f"效果参数 {effect.type}.{name} 必须是布尔值")
        elif param_type == "enum":
            if value not in (definition.get("options") or []):
                issues.append(f"效果参数 {effect.type}.{name} 取值不合法")
        elif param_type == "string" and not isinstance(value, str):
            issues.append(f"效果参数 {effect.type}.{name} 必须是字符串")
    return issues