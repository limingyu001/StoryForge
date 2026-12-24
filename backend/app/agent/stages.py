"""Fixed post-production stages and the rules that decide which ones run.

The first cut (S1) is always run by the orchestrator. Later stages are planned
from two inputs:

* explicit user intent in the turn text ("加个字幕", "配个轻快的音乐",
  "只粗剪"), and
* the storyboard's ``constraints`` switches written by the director
  (``music.enabled`` / ``subtitles.enabled`` / ``visual.look`` /
  ``fine_cut.enabled``).

A stage that has nothing to do is never started, so it cannot produce an empty
checkpoint.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

POST_STAGE_ORDER = ["fine_cut", "visual", "audio", "subtitles"]


@dataclass(frozen=True)
class StageSpec:
    name: str
    code: str
    label: str
    goal: str
    allowed_operations: tuple[str, ...] = field(default_factory=tuple)
    rules: tuple[str, ...] = field(default_factory=tuple)
    checkpoint: str = ""

    def describe(self) -> dict[str, Any]:
        return {
            "stage": self.name,
            "code": self.code,
            "label": self.label,
            "goal": self.goal,
            "allowed_operations": list(self.allowed_operations),
            "checkpoint": self.checkpoint or self.name,
        }


STAGE_SPECS: dict[str, StageSpec] = {
    "first_cut": StageSpec(
        name="first_cut",
        code="S1",
        label="粗剪",
        goal=(
            "按 storyboard 把 V1/A1 铺出来，每个 beat 至少落地一次，"
            "顺序正确，总时长在故事板范围内。"
        ),
        allowed_operations=(
            "add_item",
            "update_item",
            "delete_item",
            "split_item",
            "add_track",
            "delete_track",
            "move_item_to_track",
            "link_group",
            "unlink_group",
            "add_text",
        ),
        rules=(
            "每个 beat 写 beat_id；视频素材需要原声时用 link_audio=true。",
            "add_item 的 clip 素材入出点写 source_in_ms / source_out_ms，"
            "不要写 source_start_ms / source_end_ms；clip 必须给出点。",
            "如果 V1/A1 已有旧粗剪片段，先用 delete_item 清空旧视频和原声，"
            "再按 storyboard 重建；不要在旧片段上直接叠加新片段。",
            "beat 起点由前面 beat 的实际时长累加，不要写死绝对时间。",
            "同类片段一次事务批量落下，避免一步一个片段。",
            "改 source_in_ms/source_out_ms 前先看 read_window/read_item 里的 "
            "asset.duration_ms；入点/出点不能超过素材时长，超了就换素材"
            "或保留原区间。",
            "reconcile_storyboard 显示所有 beat 已落地、总时长在目标范围内时，"
            "单个 beat 的小偏差写进 report_stage 的 warnings/issues 即可，"
            "不要为它反复改素材入出点。",
            "总时长以 V1 视频内容为准；BGM 不能单独把序列撑到目标时长。"
            "你的核心职责是为每个 beat 选对素材并落到正确 beat_id；每次写入"
            "后的 data.stage_check 是提交时的权威硬性校验。valid=true 时系统"
            "自动提交，绝不继续微调。hard_defect_score 只有严格下降才算进展。",
            "S1 硬约束：每个 beat 的 V1 时长在 duration_range_ms 内；V1 至少覆盖"
            "target_duration_ms 的 90%；总时长在故事板范围内且 V1 连续无空洞。"
            "source_out_ms 是素材绝对出点，不是成片时长；不要手工猜毫秒值。",
            "如果 stage_check 只差少量时长、某段超长、或收到 convergence / "
            "loop_guard，立即 report_stage，让系统确定性排程器保留你选的素材，"
            "在素材与 beat 硬范围内重新分配时长、同步联动音频并连续铺片。"
            "只有缺少 beat、需要换素材时，程序才会返回不可行并交回给你决策。",
        ),
        checkpoint="first_cut",
    ),
    "instruction": StageSpec(
        name="instruction",
        code="IX",
        label="指令",
        goal=(
            "把导演的 instruction 目标落成草稿：解析目标、选择正确实现、"
            "执行、读回验证；不顺手改其他片段，不重排故事结构。"
        ),
        allowed_operations=(
            "execute_operations",
            "add_text",
            "run_operation",
            "report_stage",
        ),
        rules=(
            "INSTRUCTION 给出 goal、target、expected_outcome；如果带 operation/"
            "params，按它执行；不要重新规划故事。",
            "先读目标片段确认它还在、类型匹配、轨道未锁；再执行操作。",
            "operation=animate 时按对象类型实现：文字/字幕用 update_item 的 "
            "text_style.animation；艺术字/叠加用 transform.keyframes。"
            "add_effect 只支持静态参数，不能做动画。",
            "写后读回目标，确认 expected_outcome；不要改非目标片段。",
            "目标不存在、指代有歧义、依赖断了：写进 report_stage 的 issues，"
            "不要自己猜或扩大修改范围。系统会把问题反馈给导演决定。",
            "小指令不跑完整阶段；完成后 report_stage，提交由系统做。",
        ),
        checkpoint="turn_end",
    ),
    "turn_end": StageSpec(
        name="turn_end",
        code="E",
        label="任务收尾",
        goal="提交本轮尚未提交的草稿变更。",
        checkpoint="turn_end",
    ),
    "fine_cut": StageSpec(
        name="fine_cut",
        code="S2",
        label="精剪",
        goal=(
            "修出入点、删停顿、调节奏、分割片段、加转场、变速，"
            "让切点更顺，但保持 beat 顺序和总时长稳定。"
        ),
        allowed_operations=(
            "update_item",
            "split_item",
            "delete_item",
            "move_item_to_track",
            "add_transition",
            "update_transition",
            "remove_transition",
        ),
        rules=(
            "修剪用 update_item 的 source_in_ms / source_out_ms，"
            "时间线位置用 timeline_start_ms。",
            "修剪/延长片段会改变时长时，用 update_item 的 ripple=true 顺移同轨和"
            "联动轨的后续片段；source_in_ms / source_out_ms 同量增减则保持时长不变。"
            "视频与原声是联动片段，改任一方会同步另一方，读/写都用同一轨的 item_id。",
            "删停顿优先 delete_item 且 mode=ripple，让后续片段前移，"
            "避免留下空洞。",
            "加转场前先用 read_capabilities(stage=...) 看可用类型和时长范围；"
            "转场两端必须同轨、首尾相接。"
            "BGM/SFX 属于 audio 阶段：本阶段不要往音频轨加片段（add_item 的 clip "
            "按素材类型入轨，视频素材不能放音频轨）；本轮后续有 audio 阶段时把 "
            "BGM 留给它处理。",
            "validate_timeline 报转场素材余量不足时，可用 update_item 把两端片段的 "
            "source_in_ms 前移 / source_out_ms 后移留出余量（保持片段时长不变，或用 "
            "ripple=true）；素材不够或需要缩短片段时改用 update_transition 调 alignment"
            "（start 只需 from 右侧余量、end 只需 to 左侧余量）或缩短 duration_ms，"
            "或保留 warning 直接 report_stage——余量 warning 不阻断提交，"
            "不要为了清 warning 反复改同一批片段。",
            "变速用 update_item 的 speed（0.25–4.0）；带转场的片段不能直接 split。",
            "read_window 已经给出片段列表；只对真正要改的片段用 read_item，"
            "不要逐条遍历整条时间线，也不要反复读同一个 item。",
            "精剪可以按需使用 probe_asset 核实切点所需的画面/台词证据；"
            "同一素材窗口已有结果时直接复用，不要重复请求相同信息。",
            "精剪应以当前阶段的具体目标或明确问题为出发点；没有明确可改进项"
            "或所需信息已经足够时，直接 report_stage，不需要为了填满阶段"
            "而继续探索或制造修改。",
            "结束前调用 analyze_timeline_gaps；存在 internal/lead/tail 空洞"
            "时先前移片段/延长素材/补片，不要只靠加转场绕过重叠错误。",
            "不要改 beat 顺序、不要改故事板结构。",
        ),
        checkpoint="fine_cut",
    ),
    "visual": StageSpec(
        name="visual",
        code="S3",
        label="视觉",
        goal=(
            "加滤镜/调色/曝光、透明度/混合/构图、叠加素材和艺术字，"
            "统一画面风格。"
        ),
        allowed_operations=(
            "add_effect",
            "update_effect",
            "remove_effect",
            "update_item",
            "add_item",
            "add_track",
            "import_asset",
            "update_text_style",
        ),
        rules=(
            "先用 read_capabilities(stage=\"visual\") 看效果目录；"
            "add_effect 的 type 必须来自目录。",
            "改具体字幕/艺术字的字号、位置或动画时，用 update_item 的 "
            "text_style / position / transform；text_style 是完整快照，"
            "先 read_item 取当前值再改。只有用户明确说“所有字幕/全部字幕”"
            "时才用 update_text_style 改共享样式。",
            "效果参数写在 payload.params，结构是 "
            '{"参数名": {"value": 值}}；只支持静态参数，不要写 keyframes。',
            "文字入场动画用 update_item 的 text_style.animation="
            '{"preset":"fade","in_ms":300}；艺术字/叠加入场动画用 '
            "transform.keyframes（如 opacity 0→1）。",
            "构图/透明度优先用 update_item 的 transform / blend_mode，"
            "不要为同一效果叠加多个滤镜。",
            "transform 只允许 x/y/scale/rotation/opacity/anchor/keyframes，"
            "值必须是真实数字；动效写 keyframes，"
            "不要写 pos_x/scale_x 等字段，也不要用 \"?\" 占位。"
            "x/y 是画面像素，不是比例；移动前看 frame.width_px/height_px，"
            "上移 10% 画面高度用 y=-0.1*height_px，或显式写 y_pct=-10。"
            "文字绝对位置用 position={x_pct,y_pct}；不要改 text_style.position，"
            "role 只表示语义、不定位。"
            "工具返回 no_change=true 时不要重复同一调用。",
            "叠加素材用 add_item kind=overlay；艺术字用 art_text 模板，"
            "不要用普通字幕代替。",
            "内置效果不够时，search_library(intent=\"...\", type=\"filters\") 找到后用 "
            "import_asset 导入；intent 必填写清用途/风格/画面需求，结果多时用 next_cursor 翻页；"
            "叠加/艺术字同理。",
            "艺术字流程：search_library(intent=\"...\", type=\"art_text\") → import_asset，"
            "从返回的 asset.art_text.slots 取槽位 → add_item kind=overlay，"
            "art_text={template_asset_id: <asset_id>, slots: {...}}；"
            "改字用 update_item 的 art_text，必须保留 template_asset_id。",
            "不要改片段顺序、出入点和 beat 结构。",
        ),
        checkpoint="visual",
    ),
    "audio": StageSpec(
        name="audio",
        code="S4",
        label="音频",
        goal=(
            "铺 BGM/SFX/TTS，调音量、淡入淡出、闪避，保证人声清晰、"
            "没有削波。"
        ),
        allowed_operations=(
            "audio_edit",
            "duck_audio",
            "tts",
            "import_asset",
            "add_item",
            "update_item",
            "delete_item",
            "move_item_to_track",
            "add_track",
        ),
        rules=(
            "BGM/SFX 只能放在音频轨；现有工程没有合适素材时，"
            "先 search_library(intent=\"...\", type=\"bgm\" 或 \"sfx\") 再 import_asset；"
            "intent 必填写清场景/情绪/节奏/时长，已知的 genre/mood/bpm_min/bpm_max/时长作为条件传入；"
            "结果每页 Top 6，description 是摘要、structured 含 genre/bpm/mood 等事实，"
            "候选多时带 next_cursor 翻页，不要重复相同 intent。"
            "search_library 返回 0 条且工程里也没有音频素材时，不要用视频素材充当 "
            "BGM 加到音频轨（add_item 按素材类型入轨，视频素材只能进视频轨）；"
            "跳过该项，把“缺少可用音频素材”写进 report_stage 的 issues/warnings。",
            "A1 通常是原声/对白轨；BGM/SFX 放独立音频轨。"
            "add_item 不传 track_id 时会自动找空轨或建新轨，"
            "不要直接把 BGM 叠到已满的 A1 上。",
            "音频片段用 audio_edit 改 fade_in_ms / fade_out_ms / audio_envelope；"
            "增益写 audio_envelope 的 gain_db。",
            "有人声时对 BGM 调 duck_audio（默认 -12dB），"
            "不要靠整体压低 BGM 音量。",
            "先调 gain/fade，最后再 duck_audio；duck_audio 会整体重写包络。",
            "TTS 用 tts 工具，它会把生成的配音作为音频素材放到指定时间。",
            "BGM/音频不要单独把时间线撑到视频内容之后；"
            "如果 BGM 比视频长，先在 report_stage 的 issues 说明"
            "“视频轨只到 X 秒，尾部只有 BGM”，不要默默提交黑屏尾部。",
            "不要改视频片段的结构和出入点。",
        ),
        checkpoint="audio",
    ),
    "subtitles": StageSpec(
        name="subtitles",
        code="S5",
        label="字幕",
        goal=(
            "对最终时间线音频做 VAD/ASR 生成字幕（由系统字幕阶段内部完成），"
            "或调整现有字幕/手动增删文本；字幕不重叠、跟语音区间对齐。"
        ),
        allowed_operations=(
            "add_text",
            "update_text_style",
            "update_item",
            "delete_item",
        ),
        rules=(
            "自动口播字幕由系统先对最终音轨做 VAD/ASR 并按时间线生成；"
            "样式和文案编辑阶段只处理用户明确要求的文字或样式。",
            "先 read_dependencies 看已有字幕和文本样式。",
            "不要从素材转录或分析窗口切分字幕；需要自动生成口播字幕时"
            "在 subtitles 阶段触发系统时间线字幕生成，否则根据现有字幕用 "
            "update_item / add_text / delete_item 调整或增删文本。",
            "字幕阶段不要用 probe_asset 找台词：它只返回分析窗口，"
            "不会生成字幕。无可识别语音时用 add_text 写文案或 report_stage。",
            "只改目标字幕时用 update_item 的 text_style 写独立样式；"
            "text_style 是完整快照，先 read_item 取当前 style 再改，"
            "未写的字段会回到默认值。",
            "字幕位置用 update_item 的 position={x_pct,y_pct}（绝对百分比），"
            "不要改 text_style.position；改 role 不会移动字幕。",
            "用户明确说“所有字幕”时才用 update_text_style 改共享样式。",
            "字幕必须落在字幕轨；不要改片段顺序和出入点。",
            "add_text 省略 track_id 会自动选有空位的字幕轨，必要时新建；"
            "需要同时显示的标题/字幕不要硬塞同一条轨。",
            "add_text 支持 items 批量；read_window 的 start_ms/end_ms 可直接作为 "
            "start_ms/end_ms 使用。",
            "文字过长换行时，优先把 safe_area.width_pct 调大（最多 100），"
            "再减小 background.padding_px 或字号；不要擅自删句子。"
            "共享样式用 update_text_style 的 safe_area，单条用 "
            "update_item 的 text_style.safe_area。"
            "100% 已经是画面全宽；如果仍然换行，不要再加宽，"
            "改为缩小字号或把长句拆成多条字幕。",
        ),
        checkpoint="subtitles",
    ),
}


_STAGE_ALIASES = {
    "s1": "first_cut",
    "s2": "fine_cut",
    "s3": "visual",
    "s4": "audio",
    "s5": "subtitles",
    "粗剪": "first_cut",
    "精剪": "fine_cut",
    "视觉": "visual",
    "音频": "audio",
    "字幕": "subtitles",
}


def normalize_stage(stage: str | None) -> str:
    value = str(stage or "").strip().lower()
    value = _STAGE_ALIASES.get(value, value)
    return value if value in STAGE_SPECS else "first_cut"


def stage_spec(stage: str) -> StageSpec:
    return STAGE_SPECS.get(stage) or STAGE_SPECS["first_cut"]


def inspect_stage(stage: str) -> dict[str, Any]:
    return stage_spec(stage).describe()


# --- Intent parsing -------------------------------------------------------

_FIRST_CUT_ONLY = re.compile(
    r"(只|仅|先)(要|做|需|剪)?(粗剪|初剪)|"
    r"只剪|先粗剪|不用后期|不要后期|无需后期|不做后期|只做粗剪"
)
_NEGATION = re.compile(
    r"(不要|不用|别|无需|不加|不需要|去掉|取消|不做|无)[^，。；,.;\n]{0,8}"
)
_EXCLUSIVE = re.compile(r"(只|仅|只要|只需要)[^，。；,.;\n]{0,6}")

_STAGE_KEYWORDS: dict[str, re.Pattern[str]] = {
    "fine_cut": re.compile(
        r"精剪|细剪|修剪|出入点|节奏|删停顿|卡点|转场|变速|慢动作|快放|调整切点|"
        r"顺序|排序|重排|调换|交换|前后|位置不对|放错|对不上|不匹配"
    ),
    "visual": re.compile(
        r"滤镜|调个?色|调下色|调一下色|色调|曝光|亮度|对比度|饱和度|"
        r"画面风格|视觉效果|叠加|艺术字|标题特效|特效|贴纸|合成"
    ),
    "audio": re.compile(
        r"音乐|BGM|bgm|配个?乐|配段?乐|来点音乐|加个?音乐|音效|音量|"
        r"淡入|淡出|闪避|旁白|配音|TTS|tts|人声|声音|原声|静音"
    ),
    "subtitles": re.compile(
        r"字幕|转录|台词|文字|花字|文案|标题|听写|srt|SRT|双语|逐字稿"
    ),
}

_NEGATED_KEYWORDS: dict[str, re.Pattern[str]] = {
    "fine_cut": re.compile(
        r"不精剪|不用精剪|不要精剪|不修剪|不要转场|不用转场|不加转场"
    ),
    "visual": re.compile(r"不要效果|不用效果|不要滤镜|不用滤镜|不要调色|不用调色"),
    "audio": re.compile(
        r"不要音乐|不用音乐|不要BGM|不要bgm|别配乐|不要配乐|不配乐|"
        r"不要音效|不用音效|不要声音|不加音乐"
    ),
    "subtitles": re.compile(
        r"不要字幕|不用字幕|不加字幕|别加字幕|无需字幕|无字幕|"
        r"不要文字|不加文字|别加文字"
    ),
}

# Fine-cut polish is intentionally narrower than the fine-cut routing keywords.
# Reordering/removing/replacing scenes is resolved by the director and S1 in a
# rebuild; only an explicit pacing/trim/transition request asks for an extra S2
# pass after that rebuild.
_FINE_CUT_POLISH_REQUEST = re.compile(
    r"精剪|细剪|修剪|出入点|节奏|停顿|卡点|转场|变速|慢动作|快放|"
    r"调整切点|剪紧|剪紧凑|紧凑|拖沓|衔接"
)


def requests_fine_cut_polish(text: str) -> bool:
    return bool(_FINE_CUT_POLISH_REQUEST.search(str(text or "")))


_SUBTITLE_REMOVAL = re.compile(
    r"(?:去掉|去除|删除|删掉|移除|清除|清空|取消|隐藏|关闭|关掉|不显示|别显示|"
    r"不要|别出现)[^，。；,.;\n]{0,12}字幕|"
    r"(?:对白|口播|画面|现有|原有|全部|所有)?字幕[^，。；,.;\n]{0,10}"
    r"(?:去掉|去除|删除|删掉|移除|清除|清空|取消|隐藏|关闭|关掉|不显示|别显示|"
    r"不要了|不要|别出现)"
)

_SUBTITLE_REGENERATION = re.compile(
    r"(?:重新|再次)?(?:添加|加上?|生成|制作|重做|重新识别|重新转录|重新生成)"
    r"[^，。；,.;\n]{0,10}字幕|"
    r"字幕[^，。；,.;\n]{0,10}(?:重做|重新生成|重新识别|重新转录|生成|补齐|补上)"
)


def requests_subtitle_removal(text: str) -> bool:
    """True when the user wants captions gone rather than regenerated.

    Phrases such as “删除旧字幕并重新生成” contain a removal verb but ask
    for new captions, so generation intent wins.
    """

    value = str(text or "")
    if _SUBTITLE_REGENERATION.search(value):
        return False
    return bool(_SUBTITLE_REMOVAL.search(value))

_POST_STAGE_ALIASES = {
    "fine_cut": {"fine_cut", "fine-cut", "s2", "精剪"},
    "visual": {"visual", "s3", "视觉"},
    "audio": {"audio", "s4", "音频"},
    "subtitles": {"subtitles", "subtitle", "s5", "字幕"},
}


def _constraint_enabled(value: Any) -> bool:
    if value is True:
        return True
    if isinstance(value, dict):
        if value.get("enabled") is False:
            return False
        return bool(value.get("enabled"))
    return False


def _constraints_stages(constraints: dict[str, Any]) -> set[str]:
    stages: set[str] = set()
    if _constraint_enabled(constraints.get("fine_cut")):
        stages.add("fine_cut")
    visual = constraints.get("visual")
    if (
        _constraint_enabled(visual)
        or (isinstance(visual, str) and visual.strip())
        or (
            isinstance(visual, dict)
            and visual.get("enabled") is not False
            and str(visual.get("look") or "").strip()
        )
    ):
        stages.add("visual")
    if _constraint_enabled(constraints.get("music")) or _constraint_enabled(
        constraints.get("sfx")
    ) or _constraint_enabled(constraints.get("voiceover")):
        stages.add("audio")
    if _constraint_enabled(constraints.get("subtitles")):
        stages.add("subtitles")

    explicit = constraints.get("post_stages")
    if isinstance(explicit, list):
        # An explicit list replaces the inferred switches.
        stages = set()
        for raw in explicit:
            name = str(raw or "").strip().lower()
            for stage, aliases in _POST_STAGE_ALIASES.items():
                if name in aliases:
                    stages.add(stage)
    if constraints.get("skip_post_stages") is True:
        return set()
    return stages


def _user_stages(text: str) -> set[str]:
    if not text:
        return set()
    stages: set[str] = set()
    for stage, pattern in _STAGE_KEYWORDS.items():
        match = pattern.search(text)
        if match is None:
            continue
        if _NEGATED_KEYWORDS.get(stage) and _NEGATED_KEYWORDS[stage].search(text):
            continue
        prefix = text[max(0, match.start() - 8) : match.start()]
        if _NEGATION.search(prefix):
            continue
        stages.add(stage)
    return stages


def _negated_stages(text: str) -> set[str]:
    """Stages the user explicitly asked not to do in this turn."""

    if not text:
        return set()
    stages: set[str] = set()
    for stage, pattern in _STAGE_KEYWORDS.items():
        match = pattern.search(text)
        if match is None:
            continue
        if _NEGATED_KEYWORDS.get(stage) and _NEGATED_KEYWORDS[stage].search(text):
            stages.add(stage)
            continue
        prefix = text[max(0, match.start() - 8) : match.start()]
        if _NEGATION.search(prefix):
            stages.add(stage)
    return stages


def _exclusive_stage(text: str) -> str | None:
    """Return the single stage named after 只/仅, if one is unambiguous."""

    if not text:
        return None
    matched: set[str] = set()
    for stage, pattern in _STAGE_KEYWORDS.items():
        for match in pattern.finditer(text):
            prefix = text[max(0, match.start() - 8) : match.start()]
            if _EXCLUSIVE.search(prefix):
                matched.add(stage)
    if len(matched) == 1:
        return next(iter(matched))
    return None


def plan_post_stages(
    *,
    user_text: str,
    constraints: dict[str, Any] | None = None,
) -> list[str]:
    """Return the ordered post-production stages that should run.

    Explicit user intent wins over storyboard switches; a user who says
    "只粗剪" gets no post stages, and "只加字幕" gets only S5.
    """

    text = str(user_text or "")
    inferred = _constraints_stages(dict(constraints or {}))
    from_user = _user_stages(text)
    if _FIRST_CUT_ONLY.search(text):
        # "只粗剪" (or "先粗剪，不要后期") suppresses storyboard switches,
        # but "先粗剪，再加字幕" still names an explicit post stage.
        inferred = set()
        stages = from_user - _negated_stages(text)
    else:
        stages = (inferred | from_user) - _negated_stages(text)
    exclusive = _exclusive_stage(text)
    if exclusive is not None:
        stages = {exclusive}
    if constraints and constraints.get("skip_post_stages") is True:
        stages = set()
    return [stage for stage in POST_STAGE_ORDER if stage in stages]


def is_post_stage(stage: str) -> bool:
    return stage in POST_STAGE_ORDER
