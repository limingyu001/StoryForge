from __future__ import annotations

from typing import Any

from app.editing.schema import EffectInstance, EffectParam

EFFECT_CATALOG: dict[str, dict[str, Any]] = {
    "opacity": {
        "label": "不透明度",
        "targets": ["video", "text"],
        "params": {
            "opacity": {"type": "number", "min": 0.0, "max": 1.0, "default": 1.0}
        },
    },
    "audio_gain": {
        "label": "音量",
        "targets": ["audio", "clip"],
        "params": {
            "gain_db": {"type": "number", "min": -60.0, "max": 12.0, "default": 0.0}
        },
    },
    "color_correct": {
        "label": "调色",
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


def catalog_payload() -> dict[str, Any]:
    types = []
    for effect_type, spec in EFFECT_CATALOG.items():
        types.append(
            {
                "type": effect_type,
                "label": spec["label"],
                "targets": list(spec["targets"]),
                "params": [
                    {"name": name, **definition}
                    for name, definition in spec["params"].items()
                ],
                "supports_keyframes": False,
            }
        )
    return {"types": types}


def target_kind_for(track_type: str, item_kind: str) -> str:
    if item_kind == "text" or track_type == "subtitle":
        return "text"
    if track_type == "audio":
        return "audio"
    return "video"


def is_target_allowed(effect_type: str, target: str) -> bool:
    spec = EFFECT_CATALOG.get(effect_type)
    if spec is None:
        return False
    allowed = set(spec["targets"])
    return bool(allowed & TARGET_ALIASES.get(target, {target}))


def contains_keyframes(params: dict[str, EffectParam]) -> bool:
    return any(param.mode == "keyframes" for param in params.values())


def default_params(effect_type: str) -> dict[str, EffectParam]:
    spec = EFFECT_CATALOG[effect_type]
    return {
        name: EffectParam(mode="static", value=definition["default"])
        for name, definition in spec["params"].items()
    }


def validate_effect_instance(
    effect: EffectInstance, *, target: str
) -> list[str]:
    issues: list[str] = []
    spec = EFFECT_CATALOG.get(effect.type)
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
            issues.append(f"P1 只支持静态效果参数（{effect.type}.{name}）")
            continue
        value = param.value
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            issues.append(f"效果参数 {effect.type}.{name} 必须是数字")
            continue
        if value < definition["min"] or value > definition["max"]:
            issues.append(
                f"效果参数 {effect.type}.{name} 超出范围 "
                f"[{definition['min']}, {definition['max']}]"
            )
    return issues