"""Prompt templates for conversation revisions.

Keep prompts here so they can be versioned and inspected independently from the
orchestration code.
"""

from __future__ import annotations

import json
from typing import Any

from app.agents.director.planning import dump


def _json(payload: Any, limit: int = 30_000) -> str:
    return dump(payload, limit)


def revision_intent_prompt(text: str, context_payload: dict[str, Any]) -> str:
    return (
        "你是视频剪辑导演的意图理解模块。用户正在剪辑工作台里和你对话。\n"
        "你的任务不是直接改片子，而是把用户这句话解析成结构化意图。\n\n"
        f"用户原话：{text}\n\n"
        f"当前上下文（JSON）：{_json(context_payload)}\n\n"
        "要求：\n"
        "1. 所有 target 的 shot_key / item_id / act_id / media_id 必须原样来自上下文，禁止编造。\n"
        "2. 如果用户指的是当前选中的片段或时间范围，使用 selection 里的 ID。\n"
        "3. 如果目标不明确，needs_clarification=true，并在 clarification_question 里问一个具体问题。\n"
        "4. requested_operations 用短英文名描述用户想要的改动，例如：\n"
        "   add_remove_shots / replace_shots / reorder_shots / ban_media / retime_shots /\n"
        "   update_subtitle / add_text_overlay / color_grade / transition / audio_mix / framing\n"
        "5. scope 先给一个判断：framework（会改变镜头列表）/ detail（镜头列表不变）/ unclear。\n"
        "6. persistence：this_turn / session / project。用户说“以后都这样”用 session 或 project。\n"
        "7. 保留用户原话，不要只给摘要。\n\n"
        "只输出一个 JSON 对象，格式：\n"
        '{"raw_text":"...", "summary":"...", "category":"structure|asset|pacing|subtitle|text_overlay|color|audio|transition|framing|style|other", '
        '"scope":"framework|detail|unclear", '
        '"targets":[{"type":"act|shot|item|time_range|global|text_overlay","scope":"framework|detail|null","act_id":null,"shot_key":null,"item_id":null,"media_id":null,"time_range_ms":null,"description":"..."}], '
        '"desired_outcome":{"description":"...","content":null,"examples":[],"must_keep":[],"must_avoid":[]}, '
        '"requested_operations":[], "persistence":"this_turn|session|project", '
        '"assumptions":[], "needs_clarification":false, "clarification_question":null, "confidence":0.0}'
    )


def change_classify_prompt(
    intent_payload: dict[str, Any], context_payload: dict[str, Any]
) -> str:
    return (
        "你是视频剪辑导演的改动分级模块。请判断这次修改是框架级还是细节级。\n\n"
        "判断标准只有一个：这次修改是否会改变镜头列表本身。\n"
        "- 框架级：增加/删除/替换/重排镜头，改变幕结构或叙事线，显著改变总时长/镜头数量。\n"
        "- 细节级：镜头集合与顺序不变，只改镜头内部参数、字幕、文字层、音频、转场、调色、构图或整体风格。\n"
        "- 混合：同时包含两类。\n"
        "- unclear：目标不明确或无法判断。\n\n"
        f"结构化意图（JSON）：{_json(intent_payload)}\n"
        f"当前上下文（JSON）：{_json(context_payload)}\n\n"
        "注意：不要用关键词做固定映射；结合上下文和用户真正想改的东西判断。\n"
        "只输出一个 JSON 对象：\n"
        '{"scope":"framework|detail|mixed|unclear", "rationale":"...", '
        '"affected_act_ids":[], "affected_shot_keys":[], '
        '"requires_clarification":false, "question":null, "confidence":0.0}'
    )


def detail_instruction_prompt(
    intent_payload: dict[str, Any],
    context_payload: dict[str, Any],
    capabilities_payload: dict[str, Any] | None,
) -> str:
    return (
        "你是视频剪辑导演。用户这次的修改属于细节级：镜头列表必须保持不变。\n"
        "你不要输出新的镜头列表，也不要把实现细节写死。你要产出一份编辑指令，"
        "把用户意图、目标、期望效果、边界和验收标准传达给剪辑 Agent。\n\n"
        f"结构化意图（JSON）：{_json(intent_payload)}\n"
        f"当前上下文（JSON）：{_json(context_payload)}\n"
        f"剪辑 Agent 能力（JSON）：{_json(capabilities_payload or {})}\n\n"
        "硬性要求：\n"
        "1. preserve_shot_list / preserve_shot_order / preserve_total_duration 默认 true。\n"
        "2. forbidden_changes 必须包含 add_remove_shots、reorder_shots、replace_source。\n"
        "3. 用户明确指定的效果原样保留；用户没指定的，不要替剪辑 Agent 写死实现。\n"
        "4. 不要编造上下文里不存在的 shot_key / item_id。\n"
        "5. 如果目标或效果不明确，在 intent.needs_clarification=true 并给出问题。\n"
        "6. instruction_id 由系统生成；不要输出该字段（输出了也会被忽略）。\n\n"
        "只输出一个 JSON 对象，格式：\n"
        '{"kind":"detail_edit", "schema_version":"1.0", '
        '"intent":{...同结构化意图...}, "targets":[...], '
        '"desired_outcome":{"description":"...","content":null,"examples":[],"must_keep":[],"must_avoid":[]}, '
        '"constraints":{"preserve_shot_list":true,"preserve_shot_order":true,"preserve_total_duration":true,'
        '"protect_user_edits":true,"allowed_changes":[],"forbidden_changes":[],"max_affected_shots":null}, '
        '"acceptance":[{"check":"shot_list_unchanged"},{"check":"total_duration_unchanged"},{"check":"target_updated"}], '
        '"apply":{"mode":"atomic","on_conflict":"abort_and_report","dry_run":false,"confirm_required":false}, '
        '"human_summary":"..."}'
    )


def story_revision_prompt(
    intent_payload: dict[str, Any],
    act_payload: dict[str, Any],
    current_shots: list[dict[str, Any]],
    evidence: dict[str, Any],
    constraints_payload: dict[str, Any],
) -> str:
    return (
        "你是视频剪辑导演。用户这次的修改属于框架级，需要重规划受影响的幕。\n"
        "只重写下面这一幕，不要动其他幕。未受影响的镜头会由系统保留。\n\n"
        f"结构化意图（JSON）：{_json(intent_payload)}\n"
        f"这一幕（JSON）：{_json(act_payload)}\n"
        f"这一幕当前的镜头（JSON）：{_json(current_shots)}\n"
        f"这一幕可用的素材与证据（JSON）：{_json(evidence, 40_000)}\n"
        f"约束（JSON）：{_json(constraints_payload)}\n\n"
        "要求：\n"
        "1. 只输出这一幕的镜头，按成片顺序排列。\n"
        "2. 如果某个镜头是在原有叙事位置上修改，请沿用它的 shot_key；新镜头给新的 shot_key 或留空。\n"
        "3. 所有素材/证据 ID 必须来自上下文，禁止编造。\n"
        "4. 镜头时长、入出点、证据引用必须合法。\n"
        "5. 本幕镜头总屏幕时长接近 act.target_ms（±15%）。\n\n"
        "只输出一个 JSON 对象：\n"
        '{"act":{"act_id":"act_1","purpose":"...","target_ms":100000,"media_ids":[],"scene_ids":[]}, '
        '"shots":[{"shot_key":"...","shot_id":"shot_temp","act_id":"act_1",'
        '"source":{"media_id":"...","in_ms":0,"out_ms":3000},'
        '"role":"hook|build|turn|payoff|outro","purpose":"...",'
        '"evidence_refs":{"scene_ids":[],"moment_ids":[],"utterance_ids":[]},'
        '"speed":1.0,"transition_in":"cut","transition_ms":0,'
        '"framing":{"mode":"original","scale":1.0},"subtitle":null,'
        '"audio":{"keep_native":true,"native_gain_db":0,"music_cue_id":null,"duck_db":-8},'
        '"confidence":0.8,"uncertain_reason":null}]}'
    )


def json_hint(payload: Any) -> str:
    """Small helper for tests/diagnostics."""

    return json.dumps(payload, ensure_ascii=False)