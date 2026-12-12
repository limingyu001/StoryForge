"""Operation catalog exposed through list/describe/run tools.

The 16 atomic transaction operations stay the source of truth. A small number of
composite operations (``add_text``, ``audio_edit``) compile to those atoms so the
model does not need to remember every payload shape.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.schemas.editing import TransactionOp


def _obj(**properties: Any) -> dict[str, Any]:
    return {"type": "object", "properties": properties}


ALL_STAGES = ["first_cut", "fine_cut", "visual", "audio", "subtitles"]


@dataclass
class OperationSpec:
    name: str
    summary: str
    parameters_schema: dict[str, Any]
    category: str = "timeline"
    stage: list[str] = field(default_factory=lambda: list(ALL_STAGES))
    read_only: bool = False
    examples: list[dict[str, Any]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    recovery: str = ""

    def describe(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "summary": self.summary,
            "category": self.category,
            "stage": list(self.stage),
            "read_only": self.read_only,
            "parameters_schema": self.parameters_schema,
            "examples": list(self.examples),
            "errors": list(self.errors),
            "recovery": self.recovery,
        }


_ITEM_ID = {"type": "string"}

_TRANSFORM_SCHEMA = {
    "type": "object",
    "description": (
        "只允许 x/y/scale/rotation/opacity/anchor/keyframes 及显式单位别名 "
        "x_pct/y_pct（百分比）或 x_ratio/y_ratio（比例）；值必须是真实数字，"
        "不要用 pos_x/scale_x 等字段，也不要用 \"?\" 占位。"
        "x/y 是画面像素，不是 0–1 比例；上移 10% 画面高度可写 "
        "{\"y_pct\": -10} 或 {\"y\": -0.1 * frame.height_px}。"
    ),
    "properties": {
        "x": {
            "type": "number",
            "description": "水平位移，单位像素（右为正），不是比例",
        },
        "y": {
            "type": "number",
            "description": "垂直位移，单位像素（下为正），不是比例",
        },
        "x_pct": {
            "type": "number",
            "description": "水平位移，画面宽度的百分比（5 = 右移 5%）",
        },
        "y_pct": {
            "type": "number",
            "description": "垂直位移，画面高度的百分比（-10 = 上移 10%）",
        },
        "x_ratio": {
            "type": "number",
            "description": "水平位移，画面宽度的比例（0.05 = 右移 5%）",
        },
        "y_ratio": {
            "type": "number",
            "description": "垂直位移，画面高度的比例（-0.1 = 上移 10%）",
        },
        "scale": {"type": "number", "minimum": 0.01, "maximum": 10.0},
        "rotation": {
            "type": "number",
            "minimum": -3600,
            "maximum": 3600,
            "description": "旋转角度",
        },
        "opacity": {"type": "number", "minimum": 0.0, "maximum": 1.0},
        "anchor": {
            "type": "string",
            "enum": [
                "center",
                "top_left",
                "top_right",
                "bottom_left",
                "bottom_right",
            ],
        },
        "keyframes": {
            "type": "object",
            "description": (
                '按属性名给关键帧，例如 '
                '{"opacity": [{"at_ms": 0, "value": 0}, '
                '{"at_ms": 300, "value": 1}]}'
            ),
        },
    },
    "additionalProperties": False,
}

_TEXT_POSITION_SCHEMA = {
    "type": "object",
    "description": (
        "文字的绝对位置，单位是画面百分比（0–100）："
        "x_pct=50 为水平居中，y_pct=82 为下三分之一。"
        "只用于 kind=text；与 transform.x/y 互斥。"
        "改文字位置优先用这个字段。"
    ),
    "properties": {
        "x_pct": {
            "type": "number",
            "minimum": 0,
            "maximum": 100,
            "description": "文字锚点在画面中的水平百分比",
        },
        "y_pct": {
            "type": "number",
            "minimum": 0,
            "maximum": 100,
            "description": "文字锚点在画面中的垂直百分比（82 ≈ 下三分之一）",
        },
    },
    "additionalProperties": False,
}


class OperationRegistry:
    def __init__(self) -> None:
        self._specs: dict[str, OperationSpec] = {}
        self._build()

    def _add(self, spec: OperationSpec) -> None:
        self._specs[spec.name] = spec

    def get(self, name: str) -> OperationSpec | None:
        return self._specs.get(name)

    def list(
        self,
        *,
        category: str | None = None,
        stage: str | None = None,
        read_only: bool | None = None,
    ) -> list[OperationSpec]:
        specs = list(self._specs.values())
        if category:
            specs = [spec for spec in specs if spec.category == category]
        if stage:
            specs = [spec for spec in specs if stage in spec.stage]
        if read_only is not None:
            specs = [spec for spec in specs if spec.read_only == read_only]
        return specs

    def transaction_ops(self) -> set[str]:
        return {value for value in TransactionOp.__args__}  # type: ignore[attr-defined]

    def _build(self) -> None:
        self._add(
            OperationSpec(
                "add_track",
                "新建视频/音频/字幕/叠加轨",
                _obj(
                    type={
                        "type": "string",
                        "enum": ["video", "audio", "subtitle", "overlay"],
                    },
                    name={"type": "string"},
                    index={"type": "integer"},
                ),
                category="timeline",
                errors=["EDITING_TRACK_TYPE_INVALID"],
                recovery="先用 get_project_brief 看现有轨道",
            )
        )
        self._add(
            OperationSpec(
                "delete_track",
                "删除空轨道",
                _obj(track_id=_ITEM_ID),
                errors=["EDITING_TRACK_NOT_EMPTY", "EDITING_TRACK_LOCKED"],
                recovery="先删除或移动轨道内片段",
            )
        )
        self._add(
            OperationSpec(
                "update_track",
                "改轨道名称、顺序、锁定、静音、隐藏状态",
                _obj(track_id=_ITEM_ID, state={"type": "object"}),
                errors=["EDITING_TRACK_LOCKED"],
            )
        )
        self._add(
            OperationSpec(
                "add_item",
                "加片段/字幕/叠加层；clip 必须给 asset_id 和 source_in_ms/source_out_ms"
                "（不要写 source_start_ms/source_end_ms）；文字位置用 position",
                _obj(
                    kind={
                        "type": "string",
                        "enum": ["clip", "text", "overlay"],
                    },
                    asset_id={"type": "string"},
                    track_id={"type": "string"},
                    timeline_start_ms={"type": "integer"},
                    source_in_ms={
                        "type": "integer",
                        "description": "素材入点；不要写 source_start_ms",
                    },
                    source_out_ms={
                        "type": "integer",
                        "description": "素材出点；clip 必填，不要写 source_end_ms",
                    },
                    duration_ms={
                        "type": "integer",
                        "description": "可选；clip 无 source_out_ms 时由入点+时长推导出点",
                    },
                    beat_id={"type": "string"},
                    content={"type": "string"},
                    role={"type": "string"},
                    style_id={"type": "string"},
                    position=_TEXT_POSITION_SCHEMA,
                    art_text={"type": "object"},
                    fit={
                        "type": "string",
                        "enum": ["contain", "cover", "original"],
                    },
                    transform=_TRANSFORM_SCHEMA,
                    blend_mode={"type": "string"},
                    effects={"type": "array"},
                    link_audio={"type": "boolean"},
                    speed={"type": "number"},
                    fade_in_ms={"type": "integer"},
                    fade_out_ms={"type": "integer"},
                    audio_envelope={"type": "array"},
                ),
                examples=[
                    {
                        "op": "add_item",
                        "local_id": "s1",
                        "payload": {
                            "kind": "clip",
                            "asset_id": "ast_...",
                            "track_id": "trk_...",
                            "timeline_start_ms": 0,
                            "source_in_ms": 1200,
                            "source_out_ms": 7400,
                            "beat_id": "bt_...",
                        },
                    }
                ],
                errors=[
                    "EDITING_SOURCE_RANGE",
                    "EDITING_ITEM_OVERLAP",
                    "EDITING_ASSET_NOT_FOUND",
                    "EDITING_BEAT_NOT_FOUND",
                ],
                recovery="读 read_window 找空位；确认源范围在素材时长内",
            )
        )
        self._add(
            OperationSpec(
                "update_item",
                "改片段时间线位置、源出入点、速度、文本、样式、音频包络等；文字绝对位置用 position",
                _obj(
                    item_id=_ITEM_ID,
                    timeline_start_ms={"type": "integer"},
                    source_in_ms={
                        "type": "integer",
                        "description": "素材入点；不要写 source_start_ms",
                    },
                    source_out_ms={
                        "type": "integer",
                        "description": "素材出点；clip 必填，不要写 source_end_ms",
                    },
                    duration_ms={
                        "type": "integer",
                        "description": "可选；clip 无 source_out_ms 时由入点+时长推导出点",
                    },
                    speed={"type": "number", "minimum": 0.25, "maximum": 4.0},
                    speed_curve={"type": "object"},
                    transform=_TRANSFORM_SCHEMA,
                    position=_TEXT_POSITION_SCHEMA,
                    blend_mode={"type": "string"},
                    enabled={"type": "boolean"},
                    content={"type": "string"},
                    role={"type": "string"},
                    style_id={"type": "string"},
                    text_style={"type": "object"},
                    beat_id={"type": "string"},
                    rationale={"type": "string"},
                    fade_in_ms={"type": "integer"},
                    fade_out_ms={"type": "integer"},
                    audio_envelope={"type": "array"},
                ),
                examples=[
                    {
                        "op": "update_item",
                        "item_id": "itm_...",
                        "payload": {
                            "source_in_ms": 1200,
                            "source_out_ms": 7400,
                            "speed": 1.2,
                        },
                    },
                    {
                        "op": "update_item",
                        "payload": {
                            "item_id": "itm_...",
                            "transform": {
                                "scale": 1.05,
                                "opacity": 0.9,
                                "keyframes": {
                                    "opacity": [
                                        {"at_ms": 0, "value": 0},
                                        {"at_ms": 300, "value": 1},
                                    ]
                                },
                            },
                        },
                    },
                    {
                        "op": "update_item",
                        "payload": {
                            "item_id": "itm_...",
                            "position": {"x_pct": 50, "y_pct": 15},
                        },
                    },
                ],
                errors=["EDITING_ITEM_NOT_FOUND", "EDITING_ITEM_OVERLAP"],
                recovery="先用 read_item 确认 item id 和当前字段",
            )
        )
        self._add(
            OperationSpec(
                "delete_item",
                "删除片段；lift 留空洞，ripple 前移后续片段",
                _obj(
                    item_id=_ITEM_ID,
                    payload=_obj(
                        mode={"type": "string", "enum": ["lift", "ripple"]},
                        ripple_scope={
                            "type": "string",
                            "enum": ["linked", "track", "all_tracks"],
                        },
                    ),
                ),
                errors=["EDITING_ITEM_NOT_FOUND", "EDITING_TRANSITION_DEPENDENCY"],
                recovery="先删依赖转场，或换切点",
            )
        )
        self._add(
            OperationSpec(
                "move_item_to_track",
                "把片段移动到另一条兼容轨道",
                _obj(item_id=_ITEM_ID, track_id=_ITEM_ID, timeline_start_ms={"type": "integer"}),
                errors=["EDITING_TRACK_TYPE_MISMATCH", "EDITING_ITEM_OVERLAP"],
            )
        )
        self._add(
            OperationSpec(
                "split_item",
                "在时间线某点分割片段",
                _obj(item_id=_ITEM_ID, at_ms={"type": "integer"}, linked={"type": "boolean"}),
                errors=["EDITING_TRANSITION_DEPENDENCY", "EDITING_SPLIT_OUTSIDE"],
            )
        )
        self._add(
            OperationSpec(
                "link_group",
                "把同素材同区间的视频/音频片段联动",
                _obj(item_ids={"type": "array", "items": {"type": "string"}}),
            )
        )
        self._add(
            OperationSpec(
                "unlink_group",
                "解除联动组",
                _obj(group_id=_ITEM_ID),
            )
        )
        self._add(
            OperationSpec(
                "animate",
                "给文字/艺术字加入场或出场动画。导演只表达动画意图；"
                "剪辑按对象类型实现：文字写 text_style.animation，"
                "艺术字/叠加写 transform.keyframes",
                _obj(
                    item_id=_ITEM_ID,
                    preset={
                        "type": "string",
                        "enum": ["fade", "slide_up", "slide_down", "pop"],
                    },
                    in_ms={"type": "integer", "minimum": 0, "maximum": 10000},
                    out_ms={"type": "integer", "minimum": 0, "maximum": 10000},
                ),
                category="visual",
                stage=["visual", "subtitles"],
                examples=[
                    {
                        "op": "animate",
                        "item_id": "itm_...",
                        "payload": {"preset": "fade", "in_ms": 300},
                    }
                ],
                recovery="目标不存在时先 read_item；具体实现交给剪辑",
            )
        )
        self._add(
            OperationSpec(
                "add_effect",
                "给片段加效果（type 来自 read_capabilities 的效果目录）；"
                "只支持静态参数，不要写 keyframes；入场动画用 update_item 的 "
                "text_style.animation（文字）或 transform.keyframes（叠加/艺术字）",
                _obj(
                    item_id=_ITEM_ID,
                    type={"type": "string"},
                    enabled={"type": "boolean"},
                    params={
                        "type": "object",
                        "description": (
                            '{"参数名":{"value":静态值}}；不支持 keyframes'
                        ),
                    },
                ),
                category="effect",
                stage=["visual"],
                examples=[
                    {
                        "op": "add_effect",
                        "item_id": "itm_...",
                        "payload": {
                            "type": "opacity",
                            "params": {"opacity": {"value": 0.8}},
                        },
                    }
                ],
                errors=["EDITING_EFFECT_NOT_FOUND"],
                recovery="先用 read_capabilities(stage=\"visual\") 查效果名和参数",
            )
        )
        self._add(
            OperationSpec(
                "update_effect",
                "改效果参数或启用状态",
                _obj(
                    item_id=_ITEM_ID,
                    effect_id={"type": "string"},
                    enabled={"type": "boolean"},
                    params={"type": "object"},
                ),
                category="effect",
                stage=["visual"],
                errors=["EDITING_EFFECT_NOT_FOUND"],
                recovery="先用 read_item 看当前 effects[].id 和 params",
            )
        )
        self._add(
            OperationSpec(
                "remove_effect",
                "移除片段效果",
                _obj(item_id=_ITEM_ID, effect_id={"type": "string"}),
                category="effect",
                stage=["visual"],
                errors=["EDITING_EFFECT_NOT_FOUND"],
            )
        )
        self._add(
            OperationSpec(
                "add_transition",
                "在相邻片段间加转场",
                _obj(
                    track_id=_ITEM_ID,
                    from_item_id=_ITEM_ID,
                    to_item_id=_ITEM_ID,
                    type={"type": "string"},
                    duration_ms={"type": "integer"},
                    alignment={
                        "type": "string",
                        "enum": ["center", "start", "end"],
                    },
                    params={"type": "object"},
                ),
                category="transition",
                stage=["fine_cut"],
                examples=[
                    {
                        "op": "add_transition",
                        "payload": {
                            "track_id": "trk_...",
                            "from_item_id": "itm_a",
                            "to_item_id": "itm_b",
                            "type": "dissolve",
                            "duration_ms": 400,
                        },
                    }
                ],
                errors=["EDITING_TRANSITION_HANDLE"],
                recovery="先用 read_capabilities(stage=\"fine_cut\") 查类型和时长范围",
            )
        )
        self._add(
            OperationSpec(
                "update_transition",
                "改转场类型/时长/对齐/参数",
                _obj(
                    transition_id={"type": "string"},
                    type={"type": "string"},
                    duration_ms={"type": "integer"},
                    alignment={
                        "type": "string",
                        "enum": ["center", "start", "end"],
                    },
                    params={"type": "object"},
                ),
                category="transition",
                stage=["fine_cut"],
                errors=["EDITING_TRANSITION_HANDLE"],
            )
        )
        self._add(
            OperationSpec(
                "remove_transition",
                "移除转场",
                _obj(transition_id={"type": "string"}),
                category="transition",
                stage=["fine_cut"],
            )
        )
        self._add(
            OperationSpec(
                "replace_clip_source",
                "换片段素材/源区间，保留时间线位置、transform、效果和联动音频"
                "（内部 delete + add）",
                _obj(
                    item_id=_ITEM_ID,
                    asset_id={"type": "string"},
                    source_in_ms={"type": "integer"},
                    source_out_ms={"type": "integer"},
                    timeline_start_ms={"type": "integer"},
                    speed={"type": "number", "minimum": 0.25, "maximum": 4.0},
                    link_audio={"type": "boolean"},
                    preserve_effects={"type": "boolean"},
                    preserve_transform={"type": "boolean"},
                ),
                category="timeline",
                stage=["first_cut", "fine_cut"],
                examples=[
                    {
                        "op": "replace_clip_source",
                        "payload": {
                            "item_id": "itm_...",
                            "asset_id": "ast_...",
                            "source_in_ms": 1200,
                            "source_out_ms": 6400,
                        },
                    }
                ],
                errors=[
                    "EDITING_ITEM_NOT_FOUND",
                    "EDITING_SOURCE_RANGE",
                    "EDITING_ITEM_OVERLAP",
                ],
                recovery=(
                    "新源区间不能超过素材时长；如果新片段更长会与后一个片段"
                    "重叠，先移动/修剪后一个片段或缩短出点。"
                ),
            )
        )
        self._add(
            OperationSpec(
                "add_text",
                "加字幕/标题/叠加文字，或用 item_id + content/style/position 改文字；role 只表示语义，不定位",
                _obj(
                    content={"type": "string"},
                    text={"type": "string"},
                    timeline_start_ms={"type": "integer"},
                    start_ms={"type": "integer"},
                    end_ms={"type": "integer"},
                    duration_ms={"type": "integer"},
                    track_id={"type": "string"},
                    role={"type": "string"},
                    style_id={"type": "string"},
                    text_style={"type": "object"},
                    position=_TEXT_POSITION_SCHEMA,
                    beat_id={"type": "string"},
                    item_id={"type": "string"},
                    items={"type": "array", "items": {"type": "object"}},
                ),
                examples=[
                    {
                        "content": "顶部标题",
                        "role": "title",
                        "start_ms": 0,
                        "duration_ms": 3000,
                        "position": {"x_pct": 50, "y_pct": 15},
                    },
                    {
                        "content": "这句字幕",
                        "role": "subtitle",
                        "start_ms": 3000,
                        "end_ms": 6000,
                        "position": {"x_pct": 50, "y_pct": 82},
                    },
                ],
                category="subtitle",
                stage=["first_cut", "subtitles", "visual"],
                errors=["EDITING_TEXT_EMPTY", "EDITING_ITEM_OVERLAP"],
                recovery="字幕轨有冲突时先 read_window 找空隙",
            )
        )
        self._add(
            OperationSpec(
                "audio_edit",
                "改音频片段增益、淡入淡出、音量包络",
                _obj(
                    item_id=_ITEM_ID,
                    fade_in_ms={"type": "integer"},
                    fade_out_ms={"type": "integer"},
                    gain_db={"type": "number", "minimum": -60, "maximum": 0},
                    audio_envelope={"type": "array"},
                ),
                category="audio",
                stage=["audio"],
                errors=["EDITING_AUDIO_CONTROL_INVALID"],
            )
        )
        self._add(
            OperationSpec(
                "duck_audio",
                "按人声区间给音频片段自动闪避（写 audio_envelope）",
                _obj(
                    item_id=_ITEM_ID,
                    duck_db={"type": "number", "minimum": -30, "maximum": -3},
                    margin_ms={"type": "integer", "minimum": 0, "maximum": 1000},
                    fade_ms={"type": "integer", "minimum": 0, "maximum": 1000},
                ),
                category="audio",
                stage=["audio"],
                errors=["EDITING_AUDIO_CONTROL_INVALID"],
                examples=[
                    {
                        "op": "duck_audio",
                        "payload": {
                            "item_id": "itm_...",
                            "duck_db": -12,
                            "margin_ms": 150,
                        },
                    }
                ],
                recovery="先确认字幕/人声区间存在；没有人声时直接调低整体音量",
            )
        )
        self._add(
            OperationSpec(
                "import_transcript",
                "把素材分析里的语音句段导入为工程转录",
                _obj(
                    asset_id={"type": "string"},
                    force={"type": "boolean"},
                ),
                category="subtitle",
                stage=["subtitles"],
                errors=["EDITING_TRANSCRIPT_EXISTS", "EDITING_ANALYSIS_NOT_READY"],
                recovery="已有转录时传 force=true，或直接 generate_subtitles",
            )
        )
        self._add(
            OperationSpec(
                "generate_subtitles",
                "按转录和字幕轨规则生成字幕片段",
                _obj(
                    transcript_id={"type": "string"},
                    track_id={"type": "string"},
                    max_chars={"type": "integer"},
                    max_cps={"type": "number"},
                    min_duration_ms={"type": "integer"},
                    max_duration_ms={"type": "integer"},
                    gap_ms={"type": "integer"},
                    replace={"type": "boolean"},
                ),
                category="subtitle",
                stage=["subtitles"],
                errors=["EDITING_TRANSCRIPT_NOT_FOUND", "EDITING_ITEM_OVERLAP"],
                recovery="先用 read_dependencies 确认 transcript_id 和字幕轨；"
                "已有同一转录的字幕时传 replace=true",
            )
        )
        self._add(
            OperationSpec(
                "update_text_style",
                "改共享文本样式（字体、字号、颜色、描边、安全区等）；样式不再控制文字位置",
                _obj(
                    style_id={"type": "string"},
                    name={"type": "string"},
                    font={"type": "object"},
                    fill={"type": "object"},
                    stroke={"type": "object"},
                    shadow={"type": "object"},
                    background={"type": "object"},
                    alignment={"type": "string"},
                    line_height={"type": "number"},
                    max_chars_per_line={"type": "integer"},
                    safe_area={"type": "object"},
                    animation={"type": "object"},
                ),
                category="subtitle",
                stage=["subtitles", "visual"],
                errors=["EDITING_STYLE_NOT_FOUND"],
                recovery="先用 read_dependencies 确认 style_id；"
                "只改一条字幕时用 update_item 的 text_style；"
                "改文字位置用 update_item 的 position",
            )
        )
        self._add(
            OperationSpec(
                "tts",
                "把文字合成为配音素材，并放到音频轨",
                _obj(
                    text={"type": "string"},
                    voice={"type": "string"},
                    style={"type": "string"},
                    timeline_start_ms={"type": "integer"},
                    track_id={"type": "string"},
                ),
                category="audio",
                stage=["audio"],
                errors=["AGENT_TTS_NOT_CONFIGURED", "AGENT_TTS_FAILED"],
                recovery="没有配置 TTS 时改用已有音频素材或跳过配音",
            )
        )
        self._add(
            OperationSpec(
                "import_asset",
                "从在线素材库导入 BGM/音效/滤镜/叠加素材",
                _obj(
                    library_asset_id={"type": "string"},
                    replace={"type": "boolean"},
                ),
                category="asset",
                stage=["visual", "audio"],
                errors=["AGENT_ASSET_LIBRARY_UNAVAILABLE"],
                recovery="先用 search_library 找到 library_asset_id",
            )
        )


operation_registry = OperationRegistry()