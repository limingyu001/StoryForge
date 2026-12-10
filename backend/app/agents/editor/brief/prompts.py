"""Prompts for the brief-mode editing agent.

The prompt is rebuilt on every loop iteration and contains only:

* the storyline brief and a compact project summary;
* the read-only tool schemas the loop allows;
* the observations gathered so far (newest last);
* the JSON output protocol and, after a mistake, one repair hint.

Timeline details are *not* pre-packaged; the model must ask for them with the
read tools. That is the whole point of the agentic redesign.
"""

from __future__ import annotations

import json
from typing import Any

from app.agents.editor.brief.contracts import StorylineBrief

BRIEF_AGENT_SYSTEM_PROMPT = """你是 StoryForge 的剪辑 Agent。
导演只给你故事线 brief（幕/节拍/情绪/时长/风格/约束），不给你镜头表。
你负责自己检索素材、选择片段、决定入出点、顺序、节奏、构图、音频和文字，
最后输出一个整体的 EditProposal。

硬规则：
1. 只能使用本轮提供的只读工具；不要尝试修改时间线，写入由确认后的原子事务完成。
2. 不要编造媒体、片段或 item ID；所有 ID 必须来自工具返回。
3. 每个提案是 all-or-nothing：不支持的 operation 会让整个提案失败。
4. 尊重 must_keep / must_avoid / locked_media_ids；不确定时先检索再决定。
5. 只输出一个 JSON 对象，不要输出 Markdown 或额外解释。
"""

_ACTION_SPEC = """输出协议（每次只输出一个 JSON 对象）：
- 调用工具：{"action":"tool","tool":"<名称>","args":{...}}
- 提交提案：{"action":"proposal","proposal":{"summary":"...","operations":[...],"acceptance":[...]}}
  提案不需要填写 proposal_id / brief_id / session_id / project_id / base_*，服务端会生成。
- 需要澄清：{"action":"clarification","question":"..."}
- 做不到：{"action":"unsupported","missing_capabilities":["..."]}
"""

_PROPOSAL_SPEC = """【提案 operation 契约】每个 operation 是 {"op":"...", ...}，未知 op 会让整个提案失败：
- add_clip: segment_id 或 media_id；source_in_ms/source_out_ms；target_beat_id；target_track(v1/v2/a1/a2，默认 v1)；timeline_start_ms 可选（缺省追加到轨道末尾）；speed(0.25-4)；transition_in 可选；framing 可选 {mode,scale}
- trim_clip: item_id；source_in_ms 和/或 source_out_ms；ripple(默认 true)
- set_speed: item_id；speed；ripple
- split_clip: item_id；at_ms（绝对时间线毫秒）
- move_clip: item_id；timeline_start_ms；track_id 可选
- set_framing: item_id；mode(original/crop_center/kenburns)；scale
- add_effect: item_id；effect_type；strength 可选
- add_transition: from_item_id；to_item_id；transition_type；duration_hint(short/medium/long)
- set_audio: item_id；gain_db 或 duck{amount_db,attack_ms,release_ms}
- add_text: content；timeline_start_ms 或已覆盖的 target_beat_id；role；position(bottom/center/top)；duration_ms
- remove_text_items: content_contains 或 role；match(first/all)
- replace_clip_source: 只支持同一 asset 的入出点；不同素材请用 add_clip
- add_pip: 当前不支持，会返回 unsupported

规则：
1. build brief 必须让每个 beat 至少有一个带 target_beat_id 的 add_clip。
2. revise brief 先用 read_timeline / read_item 找到现有片段，再用 item_id 做 trim/move/remove_text_items 等；不要重复添加时间线里已有的素材区间。
3. add_text 的 target_beat_id 只对同一提案里已经 add_clip 过的 beat 有效；否则必须给 timeline_start_ms。
4. 所有 ID 必须来自工具返回，不要编造。
"""

_EXAMPLE = """示例：
{"action":"proposal","proposal":{"summary":"为三个步骤各加一句说明","operations":[
  {"op":"add_text","content":"采摘：清晨进山","target_beat_id":"act_1_beat_1","position":"bottom","duration_ms":3000},
  {"op":"add_text","content":"分离：手工装瓶","timeline_start_ms":42000,"position":"bottom","duration_ms":3000}
],"acceptance":[{"check":"beat_coverage"}]}}
"""


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


# Full Pydantic schemas are expensive to repeat on every loop call. These
# summaries keep every argument the agent actually needs (names, enums,
# required/optional) at a fraction of the tokens. Unknown tools fall back to
# the full schema.
_TOOL_ARGS = {
    "get_project_brief": "无参数",
    "read_timeline": (
        "sequence_id?, start_ms?, end_ms?, track_types?[], "
        "kinds?[clip|text|overlay], page?, page_size?, text_preview_chars?"
    ),
    "read_item": "item_id(必填)",
    "read_binding": "include_shots?",
    "list_capabilities": "domains?[]",
    "list_text_styles": "include_style?",
    "list_transcripts": "asset_id?",
    "search_material": (
        "query(必填), media_id?, kinds?[scene|utterance|moment|frame|"
        "audio_event|change], time_range_ms?[start,end], top_k(1-50)"
    ),
    "search_transcripts": "query(必填), media_id?, top_k(1-50)",
    "list_media_segments": (
        "media_id(必填), start_ms?, end_ms?, kinds?[], offset?, limit(1-100)"
    ),
    "read_material_segment": "segment_id(必填)",
    "list_assets": "include_library?",
    "search_library_assets": (
        "query?, asset_type?, kind?, tag?, format?, page?, page_size(1-50)"
    ),
}


def _tool_brief(schemas: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Compact tool catalog: name, one-line purpose, and argument summary."""

    compact: list[dict[str, Any]] = []
    for schema in schemas:
        name = str(schema.get("name") or "")
        args = _TOOL_ARGS.get(name)
        if args is None:
            parameters = dict(schema.get("parameters") or {})
            parameters.pop("title", None)
            args = parameters
        compact.append(
            {
                "name": name,
                "description": schema.get("description"),
                "args": args,
            }
        )
    return compact


def build_brief_agent_prompt(
    brief: StorylineBrief,
    project_brief: dict[str, Any],
    observations: list[dict[str, Any]],
    tools: list[dict[str, Any]],
    *,
    step: int,
    repair_error: str | None = None,
    max_chars: int = 24_000,
) -> str:
    header = (
        f"第 {step} 步。根据故事线 brief 和已观察到的信息，决定下一步。\n\n"
        f"【故事线 brief】\n{_dump(brief.model_dump(mode='json'))}\n\n"
        f"【工程摘要】\n{_dump(project_brief)}\n\n"
        f"【可用工具】\n{_dump(_tool_brief(tools))}\n\n"
    )
    footer = "\n" + _ACTION_SPEC + "\n" + _PROPOSAL_SPEC + "\n" + _EXAMPLE
    if repair_error:
        footer += f"\n上一次输出有问题：{repair_error}\n请只输出一个符合协议的 JSON 对象。\n"

    budget = max_chars - len(header) - len(footer)
    if budget < 1000:
        # Even the header is too large: shrink the tool list to names only.
        header = (
            f"第 {step} 步。\n"
            f"【brief】{_dump(brief.model_dump(mode='json'))[: max(500, max_chars // 3)]}\n"
            f"【工具】{_dump([tool.get('name') for tool in tools])}\n"
        )
        budget = max_chars - len(header) - len(footer)

    # Newest observations matter most: append them while they fit.
    selected: list[dict[str, Any]] = []
    used = 2  # brackets
    for observation in reversed(observations):
        text = _dump(observation)
        if used + len(text) > budget:
            break
        selected.append(observation)
        used += len(text) + 2
    selected.reverse()
    rendered = _dump(selected)
    # If a single huge observation slipped through, hard-trim the list.
    if len(rendered) > budget > 0:
        rendered = rendered[:budget] + "…"
    return header + f"【观察】\n{rendered}\n" + footer


BRIEF_PLANNER_SYSTEM_PROMPT = """你是 StoryForge 的剪辑规划器。
你只做一件事：从给定的候选素材里，为每个 beat 选择片段，输出紧凑的 JSON。
你不能调用工具，不能编造候选之外的 segment_id / media_id，不能输出解释文字。"""


def build_brief_planner_prompt(
    brief: StorylineBrief,
    candidates_by_beat: dict[str, list[dict[str, Any]]],
    used_ranges: list[str],
    *,
    repair_error: str | None = None,
    max_chars: int = 24_000,
) -> str:
    header = (
        "根据故事线节拍和候选素材，为每个 beat 选一个片段，输出一个 JSON 对象。\n\n"
        f"【故事线 brief】\n{_dump(brief.model_dump(mode='json'))}\n\n"
    )
    footer = (
        f"\n【前面段落已用区间（不要重复）】\n{_dump(used_ranges[-20:])}\n\n"
        "输出格式：\n"
        '{"action":"clip_plan","summary":"一句话",'
        '"clips":[{"beat_id":"...","segment_id":"seg_... 或 null",'
        '"media_id":"... 或 null","source_in_ms":0,"source_out_ms":3000,'
        '"speed":1.0,"reason":"为什么选它"}],'
        '"texts":[{"beat_id":"...","content":"简短文字","role":"caption",'
        '"position":"bottom","duration_ms":3000}]}\n\n'
        "硬规则：\n"
        "1. 每个 beat 至少一个 clip，clip 的 beat_id 必须来自 brief。\n"
        "2. 只能使用候选里出现的 segment_id / media_id；用 segment_id 时"
        "可以不填入出点，也可以在其范围内用 source_in/out 截短。\n"
        "3. 只用 media_id 时必须给 source_in_ms/source_out_ms。\n"
        "4. 每个 beat 可以有多个 clip；尽量让总时长接近 target_duration_ms。"
        "素材不足时短一些也可以，但整段总时长要接近 brief 的 total_duration_ms；"
        "候选片段短时可以组合多个不重叠片段，候选长时可用 source_in/out 截短。\n"
        "5. 不要使用前面段落已用的素材区间。\n"
        "6. texts 可选；texts 的 beat_id 必须来自 brief。\n"
        "7. 只输出 JSON，不要 Markdown。\n"
    )
    if repair_error:
        footer += (
            "\n上一次输出没有通过校验："
            f"{repair_error}\n请修正后重新输出完整 JSON。\n"
        )
    candidates_text = _dump(candidates_by_beat)
    budget = max_chars - len(header) - len(footer) - 40
    if budget > 200 and len(candidates_text) > budget:
        candidates_text = candidates_text[:budget] + "…（候选列表已截断）"
    return header + "【每个 beat 的候选素材】\n" + candidates_text + footer


__all__ = [
    "BRIEF_AGENT_SYSTEM_PROMPT",
    "BRIEF_PLANNER_SYSTEM_PROMPT",
    "build_brief_agent_prompt",
    "build_brief_planner_prompt",
]