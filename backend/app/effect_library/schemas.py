from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.effect_library.expressions import (
    ExpressionError,
    compile_expression,
    evaluate_expression,
)

FILTER_ID_PATTERN = r"^[a-z][a-z0-9_]{1,39}$"
SUPPORTED_RENDERER_KINDS = {
    "dissolve",
    "slide",
    "wipe",
    "zoom_dissolve",
    "audio_crossfade",
}
VIDEO_RENDERER_KINDS = {"dissolve", "slide", "wipe", "zoom_dissolve"}
AUDIO_RENDERER_KINDS = {"audio_crossfade"}

RESERVED_FILTER_IDS = {"opacity", "audio_gain"}


class LibraryParamDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str = Field(min_length=1, max_length=80)
    type: Literal["number", "boolean", "enum", "string"] = "number"
    default: Any
    min: float | None = None
    max: float | None = None
    options: list[str] | None = None

    @model_validator(mode="after")
    def check_definition(self) -> "LibraryParamDefinition":
        if self.type == "number":
            if isinstance(self.default, bool) or not isinstance(
                self.default, (int, float)
            ):
                raise ValueError(f"{self.label} 的默认值必须是数字")
            if self.min is not None and self.max is not None and self.min > self.max:
                raise ValueError(f"{self.label} 的 min 不能大于 max")
            if self.min is not None and self.default < self.min:
                raise ValueError(f"{self.label} 的默认值低于 min")
            if self.max is not None and self.default > self.max:
                raise ValueError(f"{self.label} 的默认值高于 max")
        elif self.type == "boolean":
            if not isinstance(self.default, bool):
                raise ValueError(f"{self.label} 的默认值必须是布尔值")
        elif self.type == "enum":
            if not self.options:
                raise ValueError(f"{self.label} 必须提供 options")
            if self.default not in self.options:
                raise ValueError(f"{self.label} 的默认值不在 options 中")
        elif self.type == "string":
            if not isinstance(self.default, str):
                raise ValueError(f"{self.label} 的默认值必须是字符串")
        return self

    def payload(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "label": self.label,
            "type": self.type,
            "default": self.default,
        }
        if self.min is not None:
            data["min"] = self.min
        if self.max is not None:
            data["max"] = self.max
        if self.options is not None:
            data["options"] = list(self.options)
        return data


def _default_variables(
    params: dict[str, LibraryParamDefinition],
) -> dict[str, float]:
    variables: dict[str, float] = {}
    for name, definition in params.items():
        if definition.type == "number" and isinstance(definition.default, (int, float)):
            variables[f"p_{name}"] = float(definition.default)
        elif definition.type == "boolean":
            variables[f"p_{name}"] = 1.0 if definition.default else 0.0
    return variables


class SpatialOperation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["gaussian_blur", "sharpen"]
    param: str | None = None
    radius: float = Field(default=4.0, ge=0.0, le=128.0)
    amount: float = Field(default=0.5, ge=0.0, le=4.0)


class FilterRenderer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["color_pipeline"] = "color_pipeline"
    matrix: list[float | str] | None = None
    curves: dict[Literal["r", "g", "b"], str] | None = None
    lut: str | None = None
    spatial: list[SpatialOperation] = Field(default_factory=list)
    mix: float = Field(default=1.0, ge=0.0, le=1.0)
    mix_param: str | None = None

    @model_validator(mode="after")
    def check_renderer(self) -> "FilterRenderer":
        if self.matrix is not None and len(self.matrix) != 20:
            raise ValueError("matrix 必须是 4x5 共 20 个数")
        if self.matrix is None and not self.curves and not self.lut and not self.spatial:
            raise ValueError("滤镜至少需要 matrix、curves、lut 或 spatial 之一")
        if self.lut is not None:
            if not self.lut.strip().lower().endswith(".cube"):
                raise ValueError("lut 目前只支持 .cube 文件")
            if len(self.lut) > 512:
                raise ValueError("lut 路径过长")
        return self


class FilterManifest(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    schema_name: Literal["storyforge.filter/1"] = Field(alias="schema")
    id: str = Field(pattern=FILTER_ID_PATTERN)
    label: str = Field(min_length=1, max_length=80)
    description: str = ""
    author: str = ""
    version: str = "1.0.0"
    category: str = ""
    tags: list[str] = Field(default_factory=list)
    thumbnail: str = ""
    targets: list[Literal["video"]] = Field(default_factory=lambda: ["video"])
    params: dict[str, LibraryParamDefinition] = Field(default_factory=dict)
    renderer: FilterRenderer

    @property
    def schema(self) -> str:
        return self.schema_name

    @model_validator(mode="after")
    def check_manifest(self) -> "FilterManifest":
        if self.id in RESERVED_FILTER_IDS:
            raise ValueError(f"滤镜 ID 与内置效果冲突：{self.id}")
        if not self.targets:
            raise ValueError("targets 不能为空")
        for name, definition in self.params.items():
            if definition.type != "number":
                raise ValueError(f"滤镜参数 {name} 目前只支持 number")
        variables = _default_variables(self.params)
        matrix = self.renderer.matrix
        if matrix is not None:
            for index, value in enumerate(matrix):
                if isinstance(value, str):
                    try:
                        compiled = compile_expression(value, set(variables))
                        evaluate_expression(compiled, variables)
                    except ExpressionError as exc:
                        raise ValueError(
                            f"matrix[{index}] 表达式无效：{exc}"
                        ) from exc
        x = 0.5
        for channel, expression in (self.renderer.curves or {}).items():
            allowed = set(variables) | {channel}
            local_variables = {**variables, channel: x}
            try:
                compiled = compile_expression(expression, allowed)
                evaluate_expression(compiled, local_variables)
            except ExpressionError as exc:
                raise ValueError(
                    f"curves.{channel} 表达式无效：{exc}"
                ) from exc
        if self.renderer.mix_param is not None:
            definition = self.params.get(self.renderer.mix_param)
            if definition is None or definition.type != "number":
                raise ValueError("mix_param 必须引用一个数字参数")
            if definition.min is not None and definition.min < 0:
                raise ValueError("mix_param 的 min 不能小于 0")
            if definition.max is not None and definition.max > 1:
                raise ValueError("mix_param 的 max 不能大于 1")
        for operation in self.renderer.spatial:
            if operation.param is None:
                continue
            definition = self.params.get(operation.param)
            if definition is None or definition.type != "number":
                raise ValueError(
                    f"spatial.param 必须引用数字参数：{operation.param}"
                )
        return self

    def spec(self, *, source: str) -> dict[str, Any]:
        return {
            "kind": "filter",
            "label": self.label,
            "description": self.description,
            "author": self.author,
            "version": self.version,
            "category": self.category,
            "tags": list(self.tags),
            "thumbnail": self.thumbnail,
            "source": source,
            "targets": list(self.targets),
            "params": {
                name: definition.payload()
                for name, definition in self.params.items()
            },
            "renderer": self.renderer.model_dump(mode="json"),
        }


class TransitionManifest(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    schema_name: Literal["storyforge.transition/1"] = Field(alias="schema")
    type: str = Field(pattern=FILTER_ID_PATTERN)
    label: str = Field(min_length=1, max_length=80)
    description: str = ""
    author: str = ""
    version: str = "1.0.0"
    category: str = ""
    tags: list[str] = Field(default_factory=list)
    thumbnail: str = ""
    track_types: list[Literal["video", "audio"]] = Field(
        default_factory=lambda: ["video"]
    )
    renderer: dict[str, str]
    default_duration_ms: int = Field(default=500, ge=1)
    min_duration_ms: int = Field(default=100, ge=1)
    max_duration_ms: int = Field(default=5000, ge=1)
    default_alignment: Literal["center", "start", "end"] = "center"
    alignments: list[Literal["center", "start", "end"]] = Field(
        default_factory=lambda: ["center", "start", "end"]
    )
    params: dict[str, LibraryParamDefinition] = Field(default_factory=dict)

    @property
    def schema(self) -> str:
        return self.schema_name

    @model_validator(mode="after")
    def check_manifest(self) -> "TransitionManifest":
        if not self.track_types:
            raise ValueError("track_types 不能为空")
        if set(self.renderer) != {"kind"}:
            raise ValueError("renderer 目前只接受 kind 字段")
        kind = self.renderer.get("kind")
        if kind not in SUPPORTED_RENDERER_KINDS:
            raise ValueError(f"不支持的转场 renderer.kind：{kind}")
        if kind == "audio_crossfade":
            if set(self.track_types) != {"audio"}:
                raise ValueError("audio_crossfade 只能用于 audio 轨")
        elif set(self.track_types) != {"video"}:
            raise ValueError(f"{kind} 只能用于 video 轨")
        if self.min_duration_ms > self.default_duration_ms:
            raise ValueError("min_duration_ms 不能大于 default_duration_ms")
        if self.default_duration_ms > self.max_duration_ms:
            raise ValueError("default_duration_ms 不能大于 max_duration_ms")
        if not self.alignments:
            raise ValueError("alignments 不能为空")
        if self.default_alignment not in self.alignments:
            raise ValueError("default_alignment 必须在 alignments 中")
        return self

    def spec(self, *, source: str) -> dict[str, Any]:
        return {
            "label": self.label,
            "description": self.description,
            "author": self.author,
            "version": self.version,
            "category": self.category,
            "tags": list(self.tags),
            "thumbnail": self.thumbnail,
            "source": source,
            "track_types": list(self.track_types),
            "renderer": dict(self.renderer),
            "default_duration_ms": self.default_duration_ms,
            "min_duration_ms": self.min_duration_ms,
            "max_duration_ms": self.max_duration_ms,
            "default_alignment": self.default_alignment,
            "alignments": list(self.alignments),
            "params": {
                name: definition.payload()
                for name, definition in self.params.items()
            },
        }