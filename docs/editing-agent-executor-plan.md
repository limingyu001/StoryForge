# 剪辑 Agent 工具执行器实现计划（v1）

> 状态：执行计划
> 前置：Phase 0（actor / binding / PlanApplier / compact DTO / 能力声明）已完成
> 范围：工具运行时 + 首剪闭环；不包含 LLM Agent 编排、细节修订工具、故事板重剪
>
> **开工交接**：[editing-agent-handoff.md](editing-agent-handoff.md)

---

## 0. 这次要交付什么

一条确定性闭环：

```text
导演方案 JSON
  → resolve_plan（解析素材/转场/构图/字幕/音频）
  → assemble_first_cut（编译成 PlanApplyRequest）
  → EditingService.apply_plan（一次写盘 + 绑定）
  → validate_edit
  → render(preview_frame / draft)
```

同时提供工具运行时，让后续剪辑 Agent 可以直接注册和调用：

```text
ToolRegistry
  → ToolExecutor
      → 参数校验
      → project_id 注入
      → actor="agent"
      → 错误归一化
      → 紧凑返回
```

---

## 1. 文件布局

```text
backend/app/agents/editor/
├── tools/
│   ├── __init__.py
│   ├── common.py          # ToolSpec / ToolRegistry / ToolError / ToolResult
│   ├── executor.py        # ToolExecutor
│   ├── context.py         # get_project_brief / read_timeline / read_item / list_capabilities
│   ├── plan.py            # resolve_plan / assemble_first_cut
│   └── verify.py          # validate_edit / render
├── plan_resolver.py       # DirectorPlan → ResolvedPlan（只读）
├── first_cut.py           # ResolvedPlan → PlanApplyRequest
├── audio_plan.py          # 音乐 cue / 闪避包络
└── service.py             # EditingAgentService（实现 EditingAgentPort，后续接导演会话）
```

---

## 2. 工具运行时

### 2.1 `ToolSpec`

```python
@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    input_model: type[BaseModel]
    handler: Callable[[ToolContext, BaseModel], Any]
    read_only: bool = False
    requires_confirmation: bool = False
    cost: Literal["low", "medium", "high"] = "low"
```

### 2.2 `ToolRegistry`

- `register(spec)`
- `get(name)`
- `list_specs()`
- `llm_schemas()`：返回 `{name, description, parameters}`，由 Pydantic 生成 JSON Schema。

### 2.3 `ToolExecutor`

```python
class ToolExecutor:
    def __init__(self, *, db, project, editing_service, render_service=None):
        ...

    def execute(self, name: str, args: dict) -> dict:
        ...
```

执行流程：

1. 查 registry；未知工具返回 `TOOL_NOT_FOUND`。
2. 用 `input_model.model_validate(args)` 校验；失败返回 `INVALID_ARGUMENTS`。
3. 构造 `ToolContext`（db / project / service / render）。
4. 写工具包在 `editing_service.write_as("agent")` 里执行。
5. 捕获 `EditingError` → 映射为 `ToolError`。
6. 返回 Pydantic 模型或 dict；不返回整条 sequence。

### 2.4 统一返回

```json
{
  "ok": true,
  "tool": "get_project_brief",
  "result": {}
}
```

错误：

```json
{
  "ok": false,
  "tool": "assemble_first_cut",
  "error": {
    "code": "ASSET_NOT_FOUND",
    "message": "导演方案引用的素材不在项目里",
    "issues": ["shot shk_a1: media_id media_xxx"],
    "hint": "先导入素材或重新生成导演方案",
    "retryable": false
  }
}
```

错误码映射：

| 异常 | code |
| --- | --- |
| `EditingNotFoundError` | `NOT_FOUND` |
| `EditingRevisionConflictError` | `REVISION_CONFLICT` |
| `EditingValidationError` | `VALIDATION_FAILED` |
| `EditingItemOverlapError` | `ITEM_OVERLAP` |
| `EditingSourceRangeError` | `SOURCE_RANGE_INVALID` |
| `EditingTimeRangeError` | `TIME_RANGE_INVALID` |
| `EditingTransitionInvalidCutError` | `TRANSITION_INVALID` |
| `EditingSequenceLockedError` / `EditingTrackLockedError` | `LOCKED` |
| 其他 `EditingError` | `EDITING_ERROR` |

---

## 3. 本批工具

### 3.1 读工具

| 工具 | 实现 |
| --- | --- |
| `get_project_brief` | `build_brief(document, storage)` |
| `read_timeline` | `build_timeline_page(sequence, ...)` |
| `read_item` | `build_item_read` + 关联转场/联动 |
| `list_capabilities` | effect catalog + transition catalog + text animations + limits |

### 3.2 首剪工具

| 工具 | 实现 |
| --- | --- |
| `resolve_plan` | `plan_resolver.resolve_director_plan`，只读 |
| `assemble_first_cut` | `first_cut.compile_first_cut` → `PlanApplyRequest` → `apply_plan` |

### 3.3 校验/渲染

| 工具 | 实现 |
| --- | --- |
| `validate_edit` | `validate_sequence` + 时长/shot list/绑定检查 |
| `render` | `preview_frame` / `draft` / `export` / `status` |

---

## 4. 导演方案解析规则

### 4.1 素材

- `shot.source.media_id` → `EditingAsset.source.media_id` 匹配；
- 找不到 → `ASSET_NOT_FOUND`；
- 素材离线 → `ASSET_OFFLINE`；
- 素材时长短于 `out_ms` → `SOURCE_RANGE_INVALID`。

### 4.2 布局

```text
cursor = 0
for shot in plan.shots:
    screen_ms = int((out_ms - in_ms) / speed + 0.5)
    timeline_start = cursor
    cursor += screen_ms
```

- 按序列 fps 吸附；
- 相邻片段首尾相接；
- 转场不改变片段起点。

### 4.3 转场

| 导演值 | 工作台 |
| --- | --- |
| `cut` | 无 |
| `dissolve` | `cross_dissolve` |
| `fade` | `cross_dissolve` + warning（v1 近似） |
| `whip` | `slide` + warning（v1 近似） |

- `transition_ms=0` → 不加；
- 转场时长夹到 `[min_duration_ms, max_duration_ms]`；
- 素材余量不足 → warning，交给渲染冻结处理。

### 4.4 构图

| 导演值 | 工作台 |
| --- | --- |
| `original` | identity |
| `crop_center` | `scale = clamp(framing.scale, 1.0, 10.0)` |
| `kenburns` | `scale` 关键帧 1.0 → clamp(scale, 1.0, 10.0) |

### 4.5 字幕/文字

- `shot.subtitle` → 字幕轨 text item；
- `text_plan.subtitles` → 按 `shot_id` 映射到镜头；
- `chapter_cards` / `lower_thirds` → 绝对时间 text item；
- `title` → 片头 text item；
- 样式：
  - 按名字/ID 找现有 `TextStyle`；
  - 找不到用默认样式 + warning；
  - `position` 通过独立 `TextVisualStyle` 快照覆盖 `y_pct`。

### 4.6 音频

- `keep_native=true` → 视频片段 + A1 联动音频；
- `keep_native=false` / `mute_original` → 不建联动音频；
- `native_gain_db != 0` → audio clip 加 `audio_gain` 效果；
- `music_cues` → A2 音频片段；
- `audio_plan.mode=native_only` → 不加音乐；
- `ducked_mix` → 基于字幕区间生成包络；
- 素材库音频未导入 → `needs_import` issue（v1 不在工具内自动导入）。

### 4.7 绑定

- 每个 shot 写 `PlanDirectorShotBinding`：
  - `clip_refs=[video_local_id]`
  - `text_refs=[subtitle_local_ids]`
  - `status="landed"`
- `storyboard_id` / `storyboard_shot_id` v1 不写；
- 绑定与时间线在同一次 `apply_plan` 写盘。

---

## 5. `assemble_first_cut` 选项

```json
{
  "plan_job_id": null,
  "plan": {},
  "mode": "replace",
  "options": {
    "link_audio": "auto",
    "preserve_user_items": true,
    "subtitle_source": "plan",
    "duck_music": true,
    "snap_to_frame": true
  },
  "dry_run": false,
  "expected_revision": 12,
  "idempotency_key": "..."
}
```

v1 只实现：

- `mode=replace` / `append`；
- `subtitle_source=plan`；
- `preserve_user_items`：把 `provenance.created_by/updated_by == "user"` 的 item 放进 `preserve_item_ids`；
- `duck_music`：基于字幕区间生成包络。

---

## 6. 测试

### 6.1 工具运行时

- 未注册工具；
- 参数校验失败；
- 读工具返回紧凑结构；
- 写工具 actor=agent；
- `EditingError` 映射。

### 6.2 解析器

- media_id 缺失；
- 素材离线；
- 转场映射；
- 构图映射；
- 字幕时间；
- 音乐 cue；
- 闪避包络。

### 6.3 首剪 golden

- 3 镜头、2 转场、字幕、BGM；
- 一次 revision、一次 undo；
- shot_map 正确；
- dry-run 不写盘；
- validate 通过；
- preview_frame 可出图（可用 fake render service）。

### 6.4 验收

```text
resolve_plan → assemble_first_cut → validate_edit → render(preview_frame)
```

全部通过后，再进入细节修订工具和剪辑 Agent。

---

## 7. 不在本次范围

- LLM Agent 编排 / 提示词 / 状态机；
- `apply_detail_instruction` / `edit_items` / `edit_text` / `mix_audio`；
- 故事板重剪；
- 素材库音频自动导入；
- 视频叠加轨渲染；
- 高级 PiP（圆角/描边/阴影/蒙版）；
- 词级字幕 / ASS 导出。

---

## 8. 实施顺序

```text
1. tools/common.py + executor.py + 测试
2. tools/context.py（brief / timeline / item / capabilities）
3. plan_resolver.py + 测试
4. first_cut.py + 测试
5. tools/plan.py（resolve_plan / assemble_first_cut）
6. tools/verify.py（validate_edit / render）
7. EditingAgentService（Port 实现，接导演会话）
8. 全量测试
```

---

## 9. 实现状态（2026-12-08）

已完成：

- `backend/app/agents/editor/tools/`
  - `common.py`：ToolSpec / ToolRegistry / ToolContext / ToolResponse / 错误映射
  - `executor.py`：ToolExecutor（参数校验、project 注入、agent actor、紧凑返回）
  - `context.py`：`get_project_brief` / `read_timeline` / `read_item` / `list_capabilities`
  - `plan.py`：`resolve_plan` / `assemble_first_cut`
  - `verify.py`：`validate_edit` / `render`
- `backend/app/agents/editor/plan_resolver.py`
  - media_id → asset_id
  - 素材离线/越界检查
  - 转场/构图/字幕样式/音乐 cue 映射
- `backend/app/agents/editor/first_cut.py`
  - 镜头顺序布局
  - 视频/联动音频/字幕/音乐片段
  - 转场、A/V 联动、导演绑定
  - 字幕样式 position 快照
  - 音乐闪避包络
- Phase 2 细节修订：
  - `edit_items`：扩展事务 op（effect / transition / track / link / split / move / add_track / delete_track）+ `local_id`
  - `edit_text`：add / update / remove / generate_subtitles
  - `mix_audio`：add_cue / update_mix / duck / set_native
  - `apply_detail_instruction`：确定性执行字幕文案/样式、调色、现有转场替换；语义不明确的类别返回 `unsupported`
  - `list_text_styles` / `list_transcripts` 读工具
- Phase 3 导演会话接入：
  - `EditingAgentService` 实现 `EditingAgentPort`；
  - 细节指令走 `apply_detail_instruction`，返回 `DryRunResult` / `ApplyReport`；
  - 故事板修订仍返回 `unsupported`（依赖后续区间重建原语）；
  - `app/api/deps.py::get_editing_agent` 默认改为 `EditingAgentService`，测试仍可覆盖为 stub。
- 测试：
  - `backend/tests/editing_agent_helpers.py`
  - `backend/tests/test_editing_tool_plan.py`
  - `backend/tests/test_editing_tool_executor.py`
  - `backend/tests/test_editing_tool_edit.py`
  - `backend/tests/test_editing_transactions_extended.py`
  - `backend/tests/test_editing_agent_service.py`

验证：

```text
397 passed, 1 skipped（2026-12-08）
```

暂缓：

- 故事板修订的真实执行：需要区间重建、换素材、整体移位原语。
- 完整语义指令的 LLM 解释：当前 `apply_detail_instruction` 只执行确定性字段。
- 工作台故事板创建：首剪绑定目前只写 `clip_item_ids` / `text_item_ids`，不写 `storyboard_id` / `shot_id`。
- 素材库音乐自动导入：未在项目里的音乐 cue 返回 warning 并跳过。
- 帧网格吸附：当前按整数毫秒首尾相接，尚未严格按 fps 吸附。
- `render.preview_frame` 返回 base64；后续 Agent 运行时可以转成图像内容块。
- TTS 配音：`mix_audio` 暂未接 TTS，先把已有音频的混音/闪避跑通。
- 视频叠加轨渲染、高级 PiP、词级字幕不在本批范围。