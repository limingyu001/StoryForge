from __future__ import annotations

from pathlib import Path
from typing import Any

from app.editing.schema import ClipItem, EditingAsset


def asset_duration_ms(asset: EditingAsset | None) -> int | None:
    if asset is None:
        return None
    if asset.analysis.duration_ms is not None:
        return asset.analysis.duration_ms
    if asset.source.probe is not None:
        return asset.source.probe.duration_ms
    return None


def asset_file_path(
    storage: Any, project_id: str, asset: EditingAsset | None
) -> Path | None:
    if asset is None or not asset.source.relative_path:
        return None
    try:
        path = storage.resolve_project_relative_path(
            project_id, asset.source.relative_path
        )
    except Exception:
        return None
    return path if path.is_file() else None


def effect_number(
    item: ClipItem, effect_type: str, param: str, fallback: float
) -> float:
    for effect in item.effects:
        if not effect.enabled or effect.type != effect_type:
            continue
        value = effect.params.get(param)
        if value is not None and isinstance(value.value, (int, float)):
            return float(value.value)
    return fallback
