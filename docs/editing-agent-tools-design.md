# 剪辑 Agent 工具设计稿（v1）

> 状态：设计稿；Phase 0 五项前置能力、首剪闭环与细节修订工具已实现（2026-12-08），Agent 编排层尚未实现
>
> 执行计划与实现状态见 [editing-agent-executor-plan.md](editing-agent-executor-plan.md)。
> 编排层设计见 [editing-agent-orchestration-design.md](editing-agent-orchestration-design.md)。
> 前提：剪辑工作台 schema 1.6、导演 Agent 与导演会话已实现，剪辑 Agent 尚未接入
> 范围：定义剪辑 Agent 可以调用的工具契约，不包含 Agent 编排、提示词、模型选择
> 原则：工具是工作台稳定能力的薄适配层；先在 workbench 补能力，再做工具，最后做 Agent

---

## 0. 一句话结论

剪辑 Agent 的第一版工具不应是现有 HTTP 接口的一比一封装，而应是**少量、任务级、原子、确定性**的工具：

- 读：给 Agent 一个紧凑的工程摘要和时间线视图，而不是整份 `project.json`；
- 写：一次工具调用完成一个剪辑动作，一次 revision、一次撤销、失败全回滚；
- 算：时间线位置、联动音频、帧对齐、转场余量由工具内部确定性计算，不交给模型；
- 验：执行前可 dry-run，执行后可验收，用户修改默认受保护。

首版建议 12 个 P0 工具 + 4 个 P1 工具。其中 `assemble_first_cut`、`apply_detail_instruction`、`edit_items` 是核心；`apply_storyboard_revision` 放 P1，因为它依赖工作台补齐“区间重建/换素材”原语。

---

## 1. 设计边界

### 1.1 本稿做什么

- 定义工具名称、职责、输入、输出、错误、原子性、幂等、撤销、并发语义。
- 定义导演方案（DirectorPlan）和导演修订产物（StoryboardRevision / DetailEditInstruction）到工作台操作的映射规则。
- 定义每条工具与现有 `EditingService` / REST 路由的对应关系。
- 定义工具实现前必须补齐的工作台能力。

### 1.2 本稿不做什么

- 不设计剪辑 Agent 的对话流程、状态机、提示词。
- 不实现工具代码。
- 不扩展工作台 UI。
- 不做多序列、蒙版、跟踪、专业调色、专业音频处理。
- 不把“只有 Agent 需要”的逻辑塞进工作台；凡是工具需要的能力，先在 workbench 做成人和 Agent 都能用的稳定契约。

### 1.3 工具运行位置

v1 建议**进程内运行**，与导演 Agent 一样直接依赖 `EditingService`：

```text
剪辑 Agent
  └── ToolRegistry（Pydantic 参数 schema）
        └── ToolExecutor
              ├── ContextTools   → EditingService / projection
              ├── EditTools      → EditingService / PlanApplier
              ├── VerifyTools    → validation / render service
              └── DeliveryTools  → render service
```

原因：

- 避免每次写操作返回整条 sequence，工具层可以直接返回紧凑结果；
- 可以复用 `EditingService` 的锁、revision、幂等、undo、快照；
- 首剪需要“候选文档 + 一次写盘”，HTTP 单操作接口做不到原子；
- 后续如果剪辑 Agent 独立部署，再加 HTTP adapter，工具契约不变。

---

## 2. 设计原则

1. **按剪辑动作命名，不按接口命名。**
   - 好：`insert_shot`、`replace_shot_source`、`duck_music_under_dialogue`。
   - 不好：`patch_sequence_item`、`post_transaction`。

2. **一次调用 = 一个可解释的动作 = 一次 revision = 一次撤销。**
   - 一个镜头通常包含画面、原声、调色、转场、字幕；这些不能被拆成五次独立写操作。

3. **确定性计算放在工具内部。**
   - 模型决定“用哪段素材、什么风格、什么转场”；
   - 工具计算“放在第几毫秒、哪条轨、联动音频怎么建、转场是否够余量、是否吸附帧”。

4. **默认紧凑返回。**
   - 默认只返回 ID、新 revision、变更计数、warnings、issues；
   - 需要细节时显式 `include_items=true`；
   - 永远不要把整条 sequence 塞回模型上下文。

5. **dry-run 优先。**
   - 所有写工具都支持 `dry_run=true`；
   - dry-run 不产生 revision、不写盘、不产生撤销点。

6. **用户修改默认受保护。**
   - `provenance.updated_by == "user"` 的片段，默认不覆盖；
   - 需要覆盖时必须显式 `allow_user_edit_overwrite=true`，并在结果里报告冲突。

7. **Agent 与人的来源必须分开。**
   - 工具写入 `actor="agent"`、`created_by/updated_by="agent"`；
   - 工作台 UI 写入 `actor="user"`；
   - 导演的“保护用户修改”逻辑只认 `user`。

8. **输出有界。**
   - 时间线读取分页、按窗口、按镜头；
   - 文本默认截断，显式请求全文；
   - 单次返回 item 数有上限。

9. **不绕过工作台校验。**
   - 工具不能直接改 JSON 文件；
   - 所有写入走 `EditingService` 的候选文档 + `validate_document` + 一次写盘；
   - 禁止在循环里调用会自己 lock/finalize 的公开方法。

---

## 3. 工具总表

### 3.1 分层

| 层 | 工具 | 作用 |
| --- | --- | --- |
| 读上下文 | `get_project_brief` | 工程级摘要：revision、序列、轨道、素材、绑定状态 |
| 读上下文 | `read_timeline` | 按窗口/轨道/镜头读取紧凑时间线 |
| 读上下文 | `read_item` | 单个片段的完整细节 |
| 读上下文 | `read_binding` | 导演 shot_map、act_id、悬空引用 |
| 读上下文 | `resolve_plan` | 导演方案 → 工作台可执行解析，不写盘 |
| 读上下文 | `list_capabilities` | 可用效果、转场、文字动画、混合模式、限制 |
| 原子编辑 | `assemble_first_cut` | 导演方案 → 首版时间线，写绑定 |
| 原子编辑 | `apply_detail_instruction` | 细节修订指令 → 原子修改 |
| 原子编辑 | `edit_items` | 通用批量编辑（转义口） |
| 原子编辑 | `mix_audio` | 音乐/音效/原声/闪避/TTS |
| 原子编辑 | `edit_text` | 字幕/文字/叠加/样式/动画 |
| 校验交付 | `validate_edit` | 结构、时长、绑定、用户修改、验收检查 |
| 校验交付 | `render` | 帧预览、草稿渲染、最终导出、状态查询 |
| P1 | `apply_storyboard_revision` | 新镜头列表 → 重建受影响镜头 |
| P1 | `edit_shot` | 插入/删除/换素材等镜头级结构编辑 |
| P1 | `checkpoint` / `restore_checkpoint` | Agent 自己的安全点 |
| P1 | `get_change_feed` | 感知人与其他 Agent 的修改 |

### 3.2 优先级

**P0（首版必须）**

```text
get_project_brief
read_timeline
read_item
resolve_plan
list_capabilities
assemble_first_cut
apply_detail_instruction
edit_items
mix_audio
edit_text
validate_edit
render
```

**P1（首剪跑通后）**

```text
apply_storyboard_revision
edit_shot
checkpoint / restore_checkpoint
get_change_feed
```

---

## 4. 通用契约

### 4.1 时间与 ID

- 所有时间参数为整数毫秒，半开区间 `[start, end)`。
- 所有写工具默认吸附到序列帧网格；`snap_to_frame=false` 才允许非帧时间。
- `timeline_start_ms` 是序列绝对时间；`source_in_ms/source_out_ms` 是素材内时间。
- ID 由服务端生成，工具返回真实 ID；模型不得自行编造。
- 工具内部可以使用 `local_id` 别名组织一次批量操作，但返回给模型的一律是真实 ID。

三个容易混的“镜头 ID”必须分开命名：

| 名称 | 含义 | 示例 |
| --- | --- | --- |
| `shot_key` | 导演方案的稳定镜头键，跨方案修订不变 | `shk_a1b2c3` |
| `plan_shot_id` | 导演方案里的显示序号，会随重排变化 | `shot_3` |
| `storyboard_shot_id` | 工作台故事板镜头的 `sht_*` ID；`item.shot_id` 引用它 | `sht_...` |

持久化到 `extensions.director.shot_map` 时，按现有导演契约使用 `shot_id` 字段，其值等于 `storyboard_shot_id`。工具入参/出参优先用 `storyboard_shot_id`，避免和 `plan_shot_id` 混淆。

### 4.2 revision

- `get_project_brief` 返回 `revision`（工程 meta）和 `sequence.revision`。
- 所有写工具接受 `expected_revision`；未提供时，工具运行时使用会话最近一次读到的 `sequence.revision`。
- 写成功后返回新的 `revision` 和 `sequence_revision`。
- 冲突返回：

```json
{
  "ok": false,
  "code": "REVISION_CONFLICT",
  "message": "时间线已被其他人修改",
  "current_revision": 44,
  "expected_revision": 42,
  "changed": [
    { "item_id": "itm_...", "field": "timeline_start_ms", "old": 3000, "new": 3500 }
  ],
  "retryable": true
}
```

- 高层工具（`assemble_first_cut` / `apply_detail_instruction`）在 `retry_on_conflict=true` 且操作可重算时，允许自动刷新并重试一次；第二次仍冲突则返回。

### 4.3 幂等

- 每个写工具都接受 `idempotency_key`。
- 未提供时，运行时按 `session_id + tool_name + normalized_args` 生成稳定 key。
- 重放返回原结果，并带 `idempotent_replay=true`。
- 不同参数不得复用 key。

### 4.4 原子性与撤销

- 每个写工具默认原子：全部成功才写盘；任一操作失败整次不写。
- 一次工具调用只产生一个 revision、一个 undo 快照、一个 change log 事务。
- 首剪、故事板重剪这类长操作在 apply 前自动创建检查点（`checkpoint`），结果里返回 `checkpoint_id`。
- 失败时返回 `issues`，并说明没有写盘。

### 4.5 actor 与 provenance

- 工具运行时设置写入 actor：

```python
with editing_service.write_as("agent"):
    ...
```

- 新建片段：`provenance.created_by = "agent"`。
- 修改片段：`provenance.updated_by = "agent"`。
- change log 与 `meta.last_write.actor` 同样为 `agent`。
- 工作台 UI 仍然写 `user`。
- 导演侧 `user_modified` 只在 actor 为 `user` 时为真。

### 4.6 统一返回信封

```json
{
  "ok": true,
  "status": "applied",
  "revision": 45,
  "sequence_revision": 43,
  "changed": {
    "created_items": ["itm_..."],
    "updated_items": ["itm_..."],
    "deleted_items": []
  },
  "counts": { "created": 2, "updated": 1, "deleted": 0 },
  "warnings": [],
  "issues": [],
  "idempotent_replay": false,
  "checkpoint_id": "ckp_...",
  "undo_version_id": null
}
```

`status` 取值：

| status | 含义 |
| --- | --- |
| `applied` | 已写盘 |
| `dry_run` | 只预演，未写盘 |
| `rejected` | 校验失败，未写盘 |
| `partial` | 仅限显式允许分块的操作；必须返回 `remaining` 和 `checkpoint_id` |
| `conflict` | revision 或用户修改冲突 |
| `unsupported` | 当前能力不支持该请求 |

### 4.7 错误模型

```json
{
  "ok": false,
  "code": "VALIDATION_FAILED",
  "message": "第 3 个镜头的转场时长超过相邻片段",
  "issues": [
    "shot shk_a3: transition_ms 900 超过前一片段时长 600"
  ],
  "field": "shots[2].transition_ms",
  "hint": "把转场缩短到 600ms 以内，或增加前后片段时长",
  "retryable": false,
  "details": {}
}
```

错误码：

| code | 场景 | Agent 处理 |
| --- | --- | --- |
| `VALIDATION_FAILED` | 参数/结构/时间线非法 | 修正参数后重试 |
| `REVISION_CONFLICT` | 时间线被别人改过 | 重新读取后重试 |
| `NOT_FOUND` | 工程/序列/素材/片段/镜头不存在 | 刷新上下文 |
| `ASSET_NOT_FOUND` | 导演方案引用的 media 没有对应 asset | 重新导入/换素材 |
| `ASSET_OFFLINE` | 素材文件缺失 | 重连/替换 |
| `SHOT_NOT_BOUND` | 导演镜头没有时间线绑定 | 先首剪或重新绑定 |
| `USER_EDIT_PROTECTED` | 目标片段有用户修改 | 询问用户或显式覆盖 |
| `TRANSITION_NEEDS_HANDLE` | 转场素材余量不足 | 缩短转场/改对齐/加 handle |
| `UNSUPPORTED_CAPABILITY` | 当前工作台不支持该效果/转场/操作 | 换方案或报告不支持 |
| `PLAN_ALREADY_APPLIED` | 同一 plan revision 已铺过 | 使用 replace 模式或返回已有绑定 |
| `PARTIAL_APPLY` | 仅分块模式 | 从 checkpoint 继续 |
| `RENDER_FAILED` | 渲染失败 | 看日志/降质量重试 |

### 4.8 工具注册与描述

每个工具对模型暴露四个部分：

```json
{
  "name": "assemble_first_cut",
  "description": "把一份已完成的导演方案铺成首版时间线。会创建视频/音频/字幕片段、转场和导演镜头绑定。默认整次原子执行；dry_run=true 只预演。时间线非空时 replace 模式需要 allow_replace=true。",
  "parameters": { "...": "由 Pydantic 模型生成 JSON Schema" },
  "returns": "统一信封 + shot_map + summary",
  "side_effects": "写时间线、写 extensions.director、产生一个 revision 和一个撤销点",
  "requires_confirmation": "replace 模式或影响超过 20 个镜头时建议确认",
  "cost": "medium"
}
```

描述规范：

- 用剪辑动作描述，不用 HTTP 路径；
- 必须说明：做什么、前置条件、原子性、返回什么、常见错误；
- 不要在 description 里写实现细节（表名、锁、文件路径）；
- 对高影响工具明确写出“会删除/替换什么”。

风险分级：

| 工具 | 副作用 | 建议确认 | 成本 |
| --- | --- | --- | --- |
| `get_project_brief` / `read_timeline` / `read_item` / `resolve_plan` / `list_capabilities` / `validate_edit` | 只读 | 不需要 | low |
| `assemble_first_cut` | 重建时间线、写绑定 | replace/append 且时间线非空时 | high |
| `apply_detail_instruction` | 改片段/文字/音频/转场 | 影响镜头数超过阈值时 | medium |
| `edit_items` | 批量改时间线 | 删除/换素材时 | medium |
| `mix_audio` / `edit_text` | 增删音频/文字 | 不需要 | low–medium |
| `apply_storyboard_revision` | 重建受影响镜头 | 总是建议确认 | high |
| `render` | 生成文件、占用 CPU | export 时 | high |

---

## 5. 读工具

### 5.1 `get_project_brief`

**用途**：Agent 每次开工先读一次，建立上下文。不返回完整时间线。

**输入**

```json
{
  "include": ["sequence", "tracks", "assets", "director_binding", "warnings"]
}
```

`project_id` 由 Agent 会话注入，不由模型填写。

**输出**

```json
{
  "ok": true,
  "project": {
    "id": "project_...",
    "name": "城市夜行",
    "revision": 42,
    "schema_version": "1.6"
  },
  "sequence": {
    "id": "seq_...",
    "name": "主序列",
    "revision": 40,
    "duration_ms": 123456,
    "format": { "fps": 30, "width": 1920, "height": 1080, "sample_rate": 48000 },
    "locked": false
  },
  "tracks": [
    {
      "id": "trk_...",
      "type": "video",
      "name": "V1",
      "index": 0,
      "state": { "locked": false, "muted": false, "solo": false, "hidden": false },
      "item_count": 30
    }
  ],
  "assets": {
    "total": 12,
    "video": 5,
    "audio": 3,
    "image": 2,
    "art_text": 2,
    "offline": 0,
    "unanalyzed_video": 0
  },
  "director_binding": {
    "ready": true,
    "plan_job_id": "job_...",
    "plan_revision": 3,
    "first_cut_at": "2026-12-08T10:00:00Z",
    "bound_shots": 30,
    "missing_shots": 1
  },
  "warnings": []
}
```

**原子性**：只读。

**实现**：`EditingService.ensure_document` + 新的紧凑 projection；不要直接返回 `build_projection`。

---

### 5.2 `read_timeline`

**用途**：按窗口、轨道、镜头读取时间线，默认摘要。

**输入**

```json
{
  "sequence_id": "seq_...",
  "view": "summary",
  "window": { "start_ms": 0, "end_ms": 60000 },
  "track_ids": [],
  "track_types": ["video", "audio"],
  "kinds": ["clip", "text", "overlay"],
  "shot_key": null,
  "include": ["source", "effects", "transitions"],
  "page": 1,
  "page_size": 100
}
```

`view`：

- `summary`：只返回片段骨架（id、轨道、kind、起止、时长、asset、source、speed、shot_key、效果类型、是否有转场）；
- `items`：返回完整 item DTO（不含整条 sequence）；
- `item`：只返回 `item_id` 指定项（与 `read_item` 等价）。

**输出**

```json
{
  "ok": true,
  "sequence_revision": 40,
  "total_duration_ms": 123456,
  "page": 1,
  "page_size": 100,
  "total": 120,
  "has_more": true,
  "tracks": [
    {
      "id": "trk_...",
      "type": "video",
      "name": "V1",
      "index": 0,
      "items": [
        {
          "id": "itm_...",
          "kind": "clip",
          "start_ms": 0,
          "end_ms": 6000,
          "duration_ms": 6000,
          "asset_id": "ast_...",
          "source_in_ms": 1000,
          "source_out_ms": 7000,
          "speed": 1.0,
          "shot_key": "shk_a1",
          "effect_types": ["warm_film"],
          "transition_in": null,
          "transition_out": "trn_..."
        }
      ]
    }
  ],
  "warnings": []
}
```

**约束**

- `page_size` 最大 200。
- 文本内容默认截断到 200 字符；`include` 加 `full_text` 才返回全文。
- `include` 中的 `transform` / `effects` / `audio_envelope` 只在 `view=items` 或 `read_item` 返回。
- 不返回整条序列；不返回 `project.json`。

**实现**：`build_sequence_read` 之后在工具层裁剪；或新增 compact projection。

---

### 5.3 `read_item`

**用途**：读取单个片段的完整细节，用于精修和排障。

**输入**

```json
{
  "item_id": "itm_...",
  "include": ["source", "transform", "effects", "text", "audio", "linked_group", "shot"]
}
```

**输出**：完整 `EditingItemRead` + 相关信息：

```json
{
  "ok": true,
  "item": {
    "id": "itm_...",
    "kind": "clip",
    "track_id": "trk_...",
    "track_type": "video",
    "start_ms": 0,
    "end_ms": 6000,
    "duration_ms": 6000,
    "source": { "asset_id": "ast_...", "in_ms": 1000, "out_ms": 7000 },
    "speed": 1.0,
    "speed_curve": null,
    "transform": { "x": 0, "y": 0, "scale": 1.0, "rotation": 0, "opacity": 1.0, "keyframes": {} },
    "effects": [
      { "id": "fx_...", "type": "warm_film", "enabled": true, "params": { "strength": { "mode": "static", "value": 0.8 } } }
    ],
    "storyboard_shot_id": "sht_...",
    "shot_key": "shk_a1",
    "linked_group_id": "lnk_...",
    "audio": { "fade_in_ms": 0, "fade_out_ms": 0, "audio_envelope": [] }
  },
  "transitions": [
    { "id": "trn_...", "from_item_id": "itm_...", "to_item_id": "itm_...", "type": "cross_dissolve", "duration_ms": 500 }
  ],
  "linked_items": ["itm_..."],
  "warnings": []
}
```

**实现**：`build_item_read` + 关联查询。

---

### 5.4 `resolve_plan`

**用途**：把导演方案解析成工作台可执行的结构，只读，不写盘。它回答：

- 每个 `media_id` 对应哪个 `asset_id`，素材是否在线；
- 每个镜头落在哪个素材区间、屏幕时长多少；
- 转场、构图、字幕样式、音频策略怎么映射；
- 有没有缺失素材、超时长、转场余量不足。

**输入**

```json
{
  "plan_job_id": "job_...",
  "plan": null,
  "options": {
    "create_storyboard": true,
    "subtitle_source": "plan",
    "default_subtitle_style": "caption_bottom",
    "link_audio": "auto"
  }
}
```

`plan_job_id` 与 `plan` 二选一。`plan` 用于导演会话刚返回、尚未落库的场景。

**输出**

```json
{
  "ok": true,
  "status": "ok",
  "plan_revision": 3,
  "total_shots": 30,
  "estimated_duration_ms": 123456,
  "resolved_shots": [
    {
      "shot_key": "shk_a1",
      "plan_shot_id": "shot_1",
      "act_id": "act_1",
      "storyboard_shot_id": "sht_...",
      "media_id": "media_...",
      "asset_id": "ast_...",
      "asset_available": true,
      "source_in_ms": 1000,
      "source_out_ms": 7000,
      "speed": 1.0,
      "screen_ms": 6000,
      "transition_in": "cross_dissolve",
      "transition_ms": 500,
      "framing": { "mode": "crop_center", "scale": 1.2 },
      "subtitle": { "text": "...", "style_id": "sty_...", "in_offset_ms": 0, "out_offset_ms": 0 },
      "audio": { "keep_native": true, "native_gain_db": 0, "music_cue_id": "cue_1", "duck_db": -8 },
      "warnings": []
    }
  ],
  "mappings": {
    "transitions": { "cut": null, "dissolve": "cross_dissolve", "fade": "opacity_keyframes", "whip": "slide" },
    "styles": { "caption_bottom": "sty_..." },
    "music_cues": { "cue_1": { "asset_id": "ast_...", "available": true } }
  },
  "missing_assets": [],
  "missing_styles": [],
  "issues": [],
  "warnings": []
}
```

**状态**

- `ok`：可以执行；
- `blocked`：有缺失素材/样式/音乐，或时长严重不符；
- `degraded`：可以执行但有 warning（例如 whip 用 slide 近似）。

**实现**：新增 `backend/app/agents/editor/plan_resolver.py`，只读。它依赖 `EditingService` 的文档和资产目录。

---

### 5.5 `list_capabilities`

**用途**：让 Agent 知道当前工作台真实支持什么，避免向导演/用户承诺不存在的能力。

**输入**

```json
{
  "domains": ["effects", "transitions", "text", "audio", "blend_modes", "limits"]
}
```

**输出**

```json
{
  "ok": true,
  "effects": [
    {
      "type": "warm_film",
      "label": "暖调胶片",
      "targets": ["video"],
      "params": [
        { "name": "strength", "type": "number", "min": 0, "max": 1, "default": 1 }
      ],
      "supports_keyframes": false
    }
  ],
  "transitions": [
    {
      "type": "cross_dissolve",
      "track_types": ["video"],
      "default_duration_ms": 500,
      "min_duration_ms": 100,
      "max_duration_ms": 5000,
      "params": [{ "name": "curve", "type": "enum", "options": ["linear", "ease_in_out"], "default": "linear" }]
    }
  ],
  "text_animations": ["none", "fade", "slide_up", "slide_down", "pop"],
  "blend_modes": ["normal", "multiply", "screen", "overlay", "darken", "lighten", "color-dodge", "color-burn", "hard-light", "soft-light", "difference", "exclusion"],
  "track_types": ["video", "audio", "subtitle", "overlay"],
  "limits": {
    "speed_range": [0.25, 4.0],
    "max_items_per_read": 200,
    "max_transaction_operations": 200,
    "max_text_chars": 5000
  }
}
```

**重要**：`EditingAgentCapabilities.default` 里现有的 `float` 动画和 `fade` 转场与实际不符。实现本工具时必须以工作台真实清单为准，并修正默认能力声明。

**实现**：`GET /effects/catalog`、`GET /transitions/catalog` + schema 常量。

---

## 6. 写工具

### 6.1 `assemble_first_cut`

**用途**：把一份导演方案铺成首版时间线。这是剪辑 Agent 最重要的工具。

**输入**

```json
{
  "plan_job_id": "job_...",
  "plan": null,
  "mode": "replace",
  "options": {
    "link_audio": "auto",
    "create_storyboard": true,
    "create_tracks": true,
    "snap_to_frame": true,
    "duck_music": true,
    "subtitle_source": "plan",
    "preserve_orphans": true,
    "allow_replace": false
  },
  "dry_run": false,
  "expected_revision": 42,
  "idempotency_key": "session:assemble_first_cut:hash"
}
```

`mode`：

| mode | 行为 |
| --- | --- |
| `replace` | 清空当前序列中由导演绑定的片段/文字后重铺；首次铺设（尚无绑定）时清空当前序列的片段/文字/转场。用户新增内容默认保留并报告 orphan；序列非空时需 `allow_replace=true` |
| `append` | 在时间线末尾追加，不删除已有内容；plan 中的绝对时间字段整体加上追加偏移 |
| `fill_missing` | 只补 `shot_map` 中 missing 的镜头；没有绑定则返回 `SHOT_NOT_BOUND` |

补充：

- `replace` 清空当前序列的 `items`、`transitions`、`linked_groups`；`markers` 默认保留。
- `append` 模式下，`music_cues`、`chapter_cards`、`lower_thirds` 等绝对时间全部加 `append_offset_ms`；镜头顺序布局本身不受影响。
- 无论哪种模式，`preserve_orphans=true` 时用户新增的片段/文字默认保留，并写入 `orphans`。

**执行步骤（工具内部）**

1. `resolve_plan`，得到 resolved shots、mappings、issues。
2. 若有 `blocked` 级问题，直接 `rejected`，不写盘。
3. 建立布局：
   - `timeline_cursor = 0`；
   - 每个镜头 `screen_ms = item_timeline_duration_ms(candidate)`，即 `int(源区间 / speed + 0.5)`；有速度曲线时再除以曲线积分平均速度；
   - `timeline_start = timeline_cursor`；
   - `timeline_cursor += screen_ms`（转场按工作台语义处理，不改变片段起点；转场是切点叠加）；
   - 所有时间按序列 fps 吸附到帧网格，且保证相邻片段首尾相接，不产生 1–2ms 空隙。
4. 选轨：
   - 主画面放 V1；若 V1 在该区间被用户片段占用，按 `mode` 处理或补 V2；
   - 原声放 A1；音乐放 A2；TTS/旁白放 A3；字幕放 S1；
   - 轨道不够时按 `create_tracks=true` 自动补轨。
5. 建故事板（可选）：
   - `create_storyboard=true` 时，创建/更新工作台故事板，为每个导演镜头建立 workbench `Shot`；
   - 写 `order`、`intent`、`duration_target_ms`、`candidate_refs`；
   - 记录 `storyboard_id` / `storyboard_shot_id`，供 `item.shot_id` 和持久化绑定使用。
6. 建片段：
   - 视频片段 `add`：`asset_id`、`source_in/out`、`timeline_start`、`speed`、`link_audio`、`transform`、`effects`、`shot_id`（= `storyboard_shot_id`）；
   - `link_audio` 策略：
     - `keep_native=false` → `link_audio=false`；
     - `keep_native=true` → `link_audio=true`；
     - `auto` → 素材 `has_audio` 为真才建。
7. 加转场：在第 N 与 N+1 个镜头之间，按映射规则加转场；转场时长、alignment、params 由 resolver 给出。
8. 加字幕/文字/章节卡/下三分之一：
   - `subtitle_source=plan`：使用 `shot.subtitle` 和 `text_plan`；
   - `subtitle_source=transcript`：对目标素材调用 `import_transcript` + `generate_subtitles`，再对齐到镜头；
   - `subtitle_source=none`：跳过。
9. 加音乐：来自 `audio_plan.music_cues`；必要时先导入素材库音频。
10. 加原声处理：`native_gain_db` → `audio_gain` 效果；`duck_db` → 基于对白区间生成包络。
11. 写绑定：`extensions.director = { session_id, plan_job_id, plan_revision, first_cut_at, shot_map }`。
12. 一次 `validate_document`，一次写盘，一次 change log，一次 undo 快照。

**输出**

```json
{
  "ok": true,
  "status": "applied",
  "revision": 43,
  "sequence_revision": 41,
  "shot_map": {
    "shk_a1": {
      "act_id": "act_1",
      "storyboard_id": "sbd_...",
      "storyboard_shot_id": "sht_...",
      "clip_item_ids": ["itm_..."],
      "text_item_ids": ["itm_..."],
      "status": "landed"
    }
  },
  "summary": {
    "shots": 30,
    "landed": 29,
    "missing": 1,
    "total_duration_ms": 123456,
    "tracks_created": 2,
    "transitions": 29,
    "text_items": 30,
    "music_cues": 3
  },
  "changed": {
    "created_items": ["itm_...", "..."],
    "updated_items": [],
    "deleted_items": []
  },
  "warnings": [],
  "issues": [],
  "checkpoint_id": "ckp_...",
  "undo_version_id": null
}
```

返回体使用 `storyboard_shot_id`；写入 `extensions.director.shot_map` 时按现有导演契约落成 `shot_id` 字段，二者值相同。

**原子性**

- 默认整次原子；失败不写盘。
- 如果超过事务/内存上限，必须使用专门的 `PlanApplier` 一次写盘，不得静默分块。
- 只有显式 `allow_partial=true` 才允许按幕分块，并在结果中返回 `status=partial`、`remaining`、`checkpoint_id`。

**幂等**

- 同一 `plan_job_id + plan_revision + mode` 重复调用返回已有绑定，`idempotent_replay=true`。
- `replace` 模式重复调用默认拒绝，除非 `allow_replace=true`。

**错误**

- `ASSET_NOT_FOUND` / `ASSET_OFFLINE`：拒绝；
- `TRANSITION_NEEDS_HANDLE`：拒绝，或在 `allow_freeze_handle=true` 时降级并 warning；
- `USER_EDIT_PROTECTED`：`replace` 模式下若会删除用户片段，拒绝；用户显式 `allow_user_edit_overwrite=true` 才继续；
- `PLAN_ALREADY_APPLIED`：返回已有 shot_map。

**实现**

首选新增 `backend/app/editing/plan_apply.py`：

```python
class PlanApplier:
    def apply(self, document, resolved_plan, options, *, actor="agent") -> CandidateResult:
        ...
```

它和事务执行器共用“候选文档 + 全量校验 + 一次写盘”的模式，但直接构建 `ClipItem` / `TextItem` / `OverlayItem` / `Transition` / `LinkedGroup`，避免 `add_item` 生成 ID 后无法在同一事务里被转场引用的问题。

工具层 `assemble_first_cut` 只负责读 plan、调 resolver、调 PlanApplier、写绑定、返回摘要。

---

### 6.2 `apply_detail_instruction`

**用途**：执行导演的 `DetailEditInstruction`。镜头列表不变，只改表现层。

**输入**

```json
{
  "instruction": { "...": "DetailEditInstruction payload" },
  "options": {
    "allow_user_edit_overwrite": false,
    "max_affected_shots": 150,
    "retry_on_conflict": false
  },
  "dry_run": false,
  "expected_revision": 43,
  "idempotency_key": "session:detail_instruction:hash"
}
```

**执行步骤**

1. 校验 `instruction.base.editing_revision` 与当前 revision；不一致返回 `REVISION_CONFLICT`。
2. 解析 targets：
   - `shot_key` → 通过 `extensions.director.shot_map` 找到 `clip_item_ids` / `text_item_ids`；
   - `item_id` → 直接定位；
   - `time_range` → 找重叠片段；
   - `act` → 展开该幕所有镜头；
   - `global` → 全片。
   - 没有绑定或目标为空 → `SHOT_NOT_BOUND`。
3. 类别 → 操作：
   - `subtitle` / `subtitle_text`：更新 TextItem 内容；必要时 split/合并；
   - `subtitle_style`：更新 `style_id` 或独立 `text.style`；
   - `text_overlay`：新增/更新/删除 TextItem 或 OverlayItem；
   - `color_grade`：给目标片段加/改滤镜效果；
   - `transition`：新增/更新/删除切点转场；
   - `audio_mix`：改增益/包络/淡入淡出，或加音乐 cue；
   - `pacing`：改入出点/速度；如果总时长必须不变，联动移动后续片段；
   - `framing`：改 transform / 关键帧；
   - `style`：全局滤镜/风格。
4. 保护用户修改：
   - 目标片段 `provenance.updated_by == "user"` 且 `protect_user_edits=true` 时，默认跳过并记 `conflict`；
   - 除非 `allow_user_edit_overwrite=true`。
5. 约束校验：
   - `preserve_shot_list`：不得 add/remove/reorder 镜头；
   - `preserve_shot_order`：顺序不变；
   - `preserve_total_duration`：总时长误差在容差内；
   - `max_affected_shots`。
6. 一次原子写盘。
7. 验收：
   - 重新计算 shot list、总时长；
   - 返回 `ApplyReport`。

**工作台约束（实现时必须处理）**

- 序列级/轨道级效果会被 `validate_document` 拒绝；全局调色/风格必须逐片段加 effect。目标片段超过 200 时，使用 `PlanApplier` 的批量模式或提高事务上限。
- 效果参数关键帧暂不支持；`motion` 类指令可能只能返回 `unsupported`。
- 修剪/变速会改变后续片段位置；`preserve_total_duration=true` 时必须联动移动后续片段，并重建切点转场。
- 目标片段有用户修改时默认跳过并记 `conflict`；不要静默覆盖。

**输出**

```json
{
  "ok": true,
  "status": "applied",
  "interpreted_as": "把 shk_a3 对应的字幕改成更口语的表达，镜头和时长不变",
  "applied_operations": [
    {
      "type": "update_subtitle",
      "target_item_ids": ["itm_..."],
      "target_shot_keys": ["shk_a3"],
      "summary": "更新 2 条字幕文案"
    }
  ],
  "shot_list_changed": false,
  "shot_list_diff": { "added": [], "removed": [], "reordered": [], "source_changed": [] },
  "deviations": [],
  "conflicts": [],
  "warnings": [],
  "total_duration_ms": 123456,
  "revision": 44,
  "checkpoint_id": "ckp_...",
  "undo_version_id": null
}
```

**不支持时**

```json
{
  "ok": false,
  "status": "unsupported",
  "code": "UNSUPPORTED_CAPABILITY",
  "message": "当前工作台不支持该构图模式",
  "hint": "支持 original / crop_center / kenburns；whip 转场只能用 slide 近似"
}
```

**实现**：`backend/app/agents/editor/interpreter.py`（语义 → 操作）+ `executor.py`（原子执行）+ `validation.py`（验收）。

---

### 6.3 `edit_items`

**用途**：通用批量编辑转义口。当高层工具覆盖不到时使用。

**输入**

```json
{
  "sequence_id": "seq_...",
  "operations": [
    { "op": "add_item", "payload": { "...": "AddItemRequest" } },
    { "op": "update_item", "item_id": "itm_...", "payload": { "...": "UpdateItemRequest" } },
    { "op": "delete_item", "item_id": "itm_...", "payload": { "mode": "lift", "ripple_scope": "linked" } },
    { "op": "add_effect", "item_id": "itm_...", "payload": { "type": "warm_film", "params": {} } },
    { "op": "update_effect", "item_id": "itm_...", "effect_id": "fx_...", "payload": { "enabled": false } },
    { "op": "remove_effect", "item_id": "itm_...", "effect_id": "fx_..." },
    { "op": "add_transition", "payload": { "track_id": "trk_...", "from_item_id": "itm_...", "to_item_id": "itm_...", "type": "cross_dissolve", "duration_ms": 500 } },
    { "op": "update_transition", "transition_id": "trn_...", "payload": { "duration_ms": 700 } },
    { "op": "remove_transition", "transition_id": "trn_..." },
    { "op": "move_item_to_track", "item_id": "itm_...", "payload": { "track_id": "trk_...", "timeline_start_ms": 0 } },
    { "op": "link_group", "payload": { "item_ids": ["itm_a", "itm_b"] } },
    { "op": "unlink_group", "group_id": "lnk_..." },
    { "op": "split_item", "item_id": "itm_...", "payload": { "at_ms": 3000, "linked": true } }
  ],
  "dry_run": false,
  "expected_revision": 44,
  "idempotency_key": "session:edit_items:hash"
}
```

**输出**：统一信封 + `issues` / `warnings`。

**原子性**：整次原子；最多 200 个操作；失败不写盘。

**注意**

- 现有 `POST /editing/transactions` 只支持 add/update/delete item，不满足本工具；
- 需要扩展事务执行器，加入 effect / transition / track / link / split 操作；
- 为支持“新增片段后立刻加转场/效果”，需要引入 `local_id`：

```json
{ "op": "add_item", "local_id": "shot_1", "payload": { "...": "..." } },
{ "op": "add_effect", "target": { "local_id": "shot_1", "role": "clip" }, "payload": { "...": "..." } },
{ "op": "add_transition", "payload": { "from": { "local_id": "shot_1", "role": "clip" }, "to": { "local_id": "shot_2", "role": "clip" }, "...": "..." } }
```

- 如果 `local_id` 机制成本高，首剪/重剪走 `PlanApplier`，`edit_items` 只用于已有片段的修改，不跨新增项引用。

---

### 6.4 `mix_audio`

**用途**：把音频相关动作收成一个工具，避免 Agent 在“加音乐、调增益、闪避、TTS”之间反复拼底层调用。

**输入**

```json
{
  "action": "add_cue",
  "asset_id": "ast_...",
  "library_asset_id": null,
  "timeline_start_ms": 0,
  "source_in_ms": 0,
  "source_out_ms": 30000,
  "track_id": null,
  "gain_db": -6,
  "fade_in_ms": 500,
  "fade_out_ms": 1000,
  "duck": {
    "enabled": true,
    "under": "speech",
    "amount_db": -10,
    "attack_ms": 200,
    "release_ms": 400
  },
  "tts": null,
  "dry_run": false,
  "expected_revision": 44,
  "idempotency_key": "..."
}
```

`action`：

| action | 作用 |
| --- | --- |
| `add_cue` | 添加音乐/音效，可选闪避 |
| `update_mix` | 改音量、淡入淡出、包络 |
| `duck` | 按对白区间生成包络 |
| `tts` | 生成配音素材并放入时间线 |
| `set_native` | 设置某个镜头的原声保留/增益/静音 |

**输出**：创建/更新的 item id、revision、warnings。

**实现**

- `add_cue`：必要时 `AssetImporter.import_asset`，然后 `add_item`；
- `duck`：`speech_intervals` + `audio_controls` 生成包络，再 `update_item`；
- `tts`：`TTSService.synthesize` → `ensure_document` 同步素材 → `add_item`；
- 所有步骤合并为一次原子写；TTS 的外部调用在事务外完成，失败不写时间线。

---

### 6.5 `edit_text`

**用途**：字幕、文字、叠加、样式、动画。

**输入**

```json
{
  "action": "add",
  "kind": "text",
  "target": { "shot_key": "shk_a1", "item_id": null },
  "text": {
    "content": "凌晨两点，收摊",
    "role": "subtitle",
    "style_id": "sty_...",
    "style": null,
    "animation": { "preset": "fade", "in_ms": 300, "out_ms": 300 }
  },
  "timeline_start_ms": 1000,
  "duration_ms": 3000,
  "overlay": null,
  "patch": null,
  "generate_subtitles": null,
  "dry_run": false,
  "expected_revision": 44,
  "idempotency_key": "..."
}
```

`action`：

| action | 作用 |
| --- | --- |
| `add` | 新增 text 或 overlay |
| `update` | 改内容、样式、时间、动画 |
| `remove` | 删除 |
| `generate_subtitles` | 从转录生成字幕 |
| `apply_style` | 给一组 item 套共享样式或独立样式 |

**输出**：创建/更新/删除 id、revision、warnings。

**实现**：`add_item(kind=text/overlay)`、`update_item`、`delete_item`、`generate_subtitles`、`update_text_style`。

---

## 7. 校验与交付工具

### 7.1 `validate_edit`

**用途**：执行前/后的验收，不写盘。

**输入**

```json
{
  "sequence_id": "seq_...",
  "policy": {
    "expected_duration_ms": 123456,
    "duration_tolerance_ms": 500,
    "require_binding": true,
    "protect_user_edits": true,
    "checks": [
      "overlap",
      "missing_asset",
      "transition_handle",
      "duration",
      "binding",
      "shot_list",
      "text_overflow"
    ]
  }
}
```

**输出**

```json
{
  "ok": true,
  "valid": true,
  "issues": [],
  "warnings": [],
  "duration_ms": 123456,
  "duration_delta_ms": 0,
  "shot_list_diff": { "added": [], "removed": [], "reordered": [], "source_changed": [] },
  "affected_item_ids": [],
  "binding": { "ready": true, "bound_shots": 30, "missing_shots": 0 }
}
```

**实现**：`validate_sequence` + `validate_document` + 新的验收检查（时长、shot list、绑定、文本溢出）。

---

### 7.2 `render`

**用途**：帧预览、草稿渲染、最终导出、状态查询。

**输入**

```json
{
  "action": "preview_frame",
  "time_ms": 12000,
  "width": 960,
  "height": 540,
  "start_ms": null,
  "end_ms": null,
  "quality": "draft",
  "fps": null,
  "cover": null,
  "job_id": null
}
```

`action`：

| action | 作用 |
| --- | --- |
| `preview_frame` | 渲染时间线某一帧，返回 PNG |
| `draft` | 草稿质量渲染（可带区间） |
| `export` | 最终导出（可带区间、分辨率、码率、封面） |
| `status` | 查询渲染任务 |
| `cancel` | 取消任务（当前工作台没有取消接口，需要补） |

**输出**

- `preview_frame`：优先以工具结果中的图像内容块返回；退化为 `{ "image_url": "..." }`。不要把大体积 base64 塞进纯文本上下文；
- `draft` / `export`：`{ "job_id": "rnd_...", "status": "queued", "revision": 45 }`；
- `status`：`RenderJobRead`；
- `cancel`：`{ "ok": true, "canceled": true }`。

**注意**

- 渲染基于启动时的文档快照（`rendering/service.py` 已写 `snapshot.json`）；
- `export` 返回实际导出的 revision；
- `cancel` 需要补工作台能力；未补前返回 `UNSUPPORTED_CAPABILITY`。

### 7.3 P1 工具契约

#### `apply_storyboard_revision`

**用途**：执行导演的 `StoryboardRevision`，按新镜头列表重建受影响的镜头和时间线片段。

**输入**

```json
{
  "artifact": { "...": "StoryboardRevision payload" },
  "options": {
    "preserve_user_edits": true,
    "allow_user_edit_overwrite": false,
    "preserve_orphans": true,
    "rebuild_scope": "affected_range",
    "retry_on_conflict": false
  },
  "dry_run": false,
  "expected_revision": 44,
  "idempotency_key": "session:storyboard_revision:hash"
}
```

**执行语义**

1. 按 `shot_key` 对比当前 plan 与新 plan，得到 `added / removed / reordered / source_changed`。
2. 找到受影响镜头在时间线上的最小连续区间 `[range_start, range_end)`。
3. 保护该区间内的用户修改：
   - `provenance.updated_by == "user"` 的片段；
   - 用户新增的 text/overlay（不属于任何导演镜头）；
   - 默认不删除；冲突时返回 `USER_EDIT_PROTECTED`。
4. 只重建受影响区间：
   - 删除旧区间内由导演绑定的片段/文字/转场；
   - 按新镜头列表重新铺；
   - 把区间后的片段整体平移 `delta_ms`；
   - 重建区间边界的转场；
   - 区间外的用户片段/文字保留。
5. 更新 `extensions.director.shot_map`。
6. 一次校验、一次写盘、一次 undo。

**输出**

```json
{
  "ok": true,
  "status": "applied",
  "shot_list_changed": true,
  "shot_list_diff": {
    "added": ["shk_new1"],
    "removed": ["shk_old2"],
    "reordered": [],
    "source_changed": ["shk_a3"]
  },
  "rebuilt_range": { "start_ms": 12000, "end_ms": 30000, "delta_ms": 2000 },
  "preserved_user_items": ["itm_..."],
  "conflicts": [],
  "warnings": [],
  "revision": 45,
  "checkpoint_id": "ckp_...",
  "undo_version_id": null
}
```

**原子性**：整次原子；失败不写盘。

**错误**

- `UNSUPPORTED_CAPABILITY`：工作台还没有区间重建/换素材/整体移位原语时，直接返回，不允许 Agent 用“删了重铺整条”模拟；
- `USER_EDIT_PROTECTED`：受影响区间有用户修改且未允许覆盖；
- `SHOT_NOT_BOUND`：当前时间线没有绑定，无法计算受影响区间。

**实现**：`backend/app/agents/editor/storyboard_revision.py` + `editing/plan_apply.py`；依赖 P1 工作台原语。

#### `edit_shot`

**用途**：镜头级结构编辑。首版可以只实现 `replace_source`；`insert/remove` 依赖 ripple insert/range 原语。

**输入**

```json
{
  "action": "replace_source",
  "shot_key": "shk_a3",
  "item_id": "itm_...",
  "asset_id": "ast_...",
  "source_in_ms": 2000,
  "source_out_ms": 8000,
  "keep_effects": true,
  "keep_transitions": true,
  "keep_shot_binding": true,
  "ripple_scope": "linked",
  "dry_run": false,
  "expected_revision": 45,
  "idempotency_key": "..."
}
```

`action`：

| action | 说明 |
| --- | --- |
| `replace_source` | 换素材/换源区间，保留位置、效果、转场、绑定 |
| `insert` | 在指定镜头前后插入片段；`ripple_scope` 决定后续是否前移 |
| `remove` | 删除镜头；`mode=lift|ripple` |
| `retime` | 只改入出点/速度；可选联动移动后续片段 |
| `move` | 移动镜头到新时间线位置/轨道 |

**输出**：更新后的 item/shot_map、受影响 item、revision、warnings。

**原子性**：一次 revision/undo；失败不写盘。

**错误**：`VALIDATION_FAILED`、`TRANSITION_NEEDS_HANDLE`、`USER_EDIT_PROTECTED`、`UNSUPPORTED_CAPABILITY`。

#### `checkpoint` / `restore_checkpoint`

- `checkpoint({ "name": "before_first_cut" })` → `{ "checkpoint_id": "ckp_...", "revision": 45 }`
- `restore_checkpoint({ "checkpoint_id": "ckp_..." })` → `{ "revision": 46, "warnings": [] }`

要求：

- checkpoint 是 Agent 的内部安全点，不是用户可见版本；
- 恢复会抬升所有 revision，不覆盖当前项目元信息；
- 恢复后绑定按工作台版本恢复规则处理。

#### `get_change_feed`

**输入**：`{ "since_revision": 42, "limit": 200 }`

**输出**：变更列表（revision、actor、op、summary、changed 字段）。

用途：

- Agent 发现用户在自己执行期间改了什么；
- 冲突重试前判断是否需要重新规划；
- 保护用户修改时查看具体字段变化。

---

## 8. 导演方案到工作台的映射规则

### 8.1 基础映射

| 导演字段 | 工作台字段 | 规则 |
| --- | --- | --- |
| `shot.source.media_id` | `ClipItem.source.asset_id` | 按 `EditingAsset.source.media_id` 反查；找不到 → `ASSET_NOT_FOUND` |
| `shot.source.in_ms/out_ms` | `ClipItem.source.in_ms/out_ms` | 直接映射；校验素材时长 |
| `shot.speed` | `ClipItem.speed` | 0.5–2.0；工作台允许 0.25–4.0 |
| `shot.framing` | `ClipItem.transform` | 见 8.3 |
| `shot.transition_in` + `transition_ms` | `Transition` | 见 8.2 |
| `shot.subtitle` | `TextItem` | 见 8.4 |
| `shot.audio` | 联动 audio `ClipItem` + effects/envelope | 见 8.5 |
| `plan.text_plan` | `TextItem` / `OverlayItem` | 见 8.4 |
| `plan.audio_plan` | audio `ClipItem` + envelope | 见 8.5 |
| `plan.render_spec` | 序列 format / 渲染参数 | 项目画幅优先；不一致给 warning |

### 8.2 转场映射

工作台真实转场：`cross_dissolve`、`slide`、`wipe`、`zoom_dissolve`、`audio_crossfade`。

| 导演值 | 工作台 | 规则 |
| --- | --- | --- |
| `cut` | 无 | 不加 Transition |
| `dissolve` | `cross_dissolve` | 时长 `transition_ms` 或默认 500；alignment=center |
| `fade` | 无直接类型 | 镜头头/尾用透明度关键帧：入场 0→1，出场 1→0；镜头之间用 `cross_dissolve` 近似 |
| `whip` | `slide` | 默认 `direction=left`，时长 `min(transition_ms, 500)`；结果带 warning“whip 用 slide 近似” |

约束：

- 转场两端必须同轨首尾相接；
- 转场时长不能超过相邻片段时长；
- 素材余量不足时工作台会在渲染时冻结画面；工具应返回 `TRANSITION_NEEDS_HANDLE` warning，或按 `allow_freeze_handle=true` 继续。

### 8.3 构图映射

工作台 `transform`：

- `x/y`：相对画幅中心的设计像素；
- `scale`：1.0 为原始；
- `rotation`；
- `opacity`；
- `keyframes`：`x/y/scale/rotation/opacity`。

| 导演 `framing.mode` | 工作台 | 规则 |
| --- | --- | --- |
| `original` | identity | 不加变换 |
| `crop_center` | `scale = clamp(framing.scale, 1.0, 10.0)`，anchor=center | 如果 scale <= 1，warning“crop_center 未放大”；中心裁切由 scale>1 实现 |
| `kenburns` | `scale` 关键帧 | t=0: scale=1.0；t=duration: scale=clamp(framing.scale, 1.0, 10.0)；easing=linear；x/y=0 |

注意：工作台的缩放是以画布中心为锚点的 zoom，不是任意裁切框。真正的自由裁切/蒙版不在 v1 范围。

### 8.4 字幕/文字映射

| 导演字段 | 工作台 |
| --- | --- |
| `subtitle.text` | `TextItem.text.content` |
| `subtitle.style` | `style_id` 或独立 `text.style` |
| `subtitle.position` | `TextStylePosition.y_pct`：bottom=82、center=50、top=18 |
| `subtitle.in_offset_ms/out_offset_ms` | `timeline_start = shot_start + in_offset_ms`；`duration = shot_screen_ms - in_offset_ms - out_offset_ms` |
| `text_plan.title` | `TextItem(role="title")`，放在片头 |
| `text_plan.chapter_cards` | `TextItem(role="caption")`，绝对时间 |
| `text_plan.subtitles` | `TextItem(role="subtitle")`，按 `plan_shot_id`/`shot_key` 定位 |
| `text_plan.lower_thirds` | `TextItem(role="lower_third")` 或 OverlayItem |

时长规则：

- `out_offset_ms` 表示从镜头末尾往回缩的量；
- `duration <= 0` 时 clamp 到 1 帧，并写 warning；
- 字幕文本为空时跳过，不创建空 TextItem。

样式解析：

- `caption_bottom` → 项目默认样式，或名为 `caption_bottom` 的样式；
- 找不到时 `resolve_plan` 返回 `missing_styles`，工具默认用工程默认样式并 warning；
- 需要新建样式时，`edit_text(action="apply_style")` 可创建，但首剪默认不创建，避免污染工程。

### 8.5 音频映射

| 导演字段 | 工作台 |
| --- | --- |
| `audio.keep_native=false` | `link_audio=false`，不建联动音频 |
| `audio.native_gain_db` | 联动 audio 片段加 `audio_gain` 效果 |
| `audio.music_cue_id` | 解析 `audio_plan.music_cues`，导入素材库音频或使用项目素材，添加 audio clip |
| `audio.duck_db` | 基于对白区间生成 `audio_envelope`；默认 attack=200ms、release=400ms |
| `audio_plan.mode=native_only` | 不加音乐；保留原声 |
| `audio_plan.mode=music_over` | 加音乐，原声保留；可选闪避 |
| `audio_plan.mode=music_only` | 原声 `link_audio=false`；只加音乐 |
| `audio_plan.mode=ducked_mix` | 原声保留 + 音乐 + 闪避 |
| `music_cues[].fade_in_ms/fade_out_ms` | `ClipItem.fade_in_ms/fade_out_ms` |
| `music_cues[].gain_db` | `audio_gain` 效果或包络基准 |

`music_cues[].asset_id` 可能有两种含义：

- 已经是项目 `ast_*`：直接使用；
- 素材库 `library_asset_id`：`resolve_plan` 标记 `needs_import`，由 `assemble_first_cut` 先导入，再铺时间线。

对白区间：

- 默认从字幕轨的 `speech_intervals` 读取；
- 没有字幕时回退到转录句段；
- 都没有时，`duck` 返回 warning，不做闪避。

---

## 9. 三条核心工作流

### 9.1 首剪

```text
get_project_brief
  → resolve_plan
  → assemble_first_cut(dry_run=true)
  → assemble_first_cut(dry_run=false)
  → validate_edit
  → render(action="preview_frame", time=开头/中段/结尾)
  → render(action="draft")
```

工具内部必须：

- 建立 `shot_map`；
- 一个 revision；
- 一个 undo；
- 返回 missing/deviations；
- 失败不写盘。

### 9.2 细节修订

```text
get_project_brief
  → read_timeline(view="summary")
  → apply_detail_instruction(dry_run=true)
  → apply_detail_instruction(dry_run=false)
  → validate_edit
  → render(action="preview_frame")
```

工具内部必须：

- 解析 shot_key → item_ids；
- 保护用户修改；
- 校验 shot list 不变；
- 返回 interpreted_as / applied_operations / deviations。

### 9.3 故事板修订（P1）

```text
get_project_brief
  → resolve_plan(new artifact)
  → apply_storyboard_revision(dry_run=true)
  → 用户确认（如果影响大）
  → apply_storyboard_revision(dry_run=false)
  → validate_edit
  → render(action="draft")
```

工具内部必须：

- 按 `shot_key` 做 shot list diff；
- 只重建受影响的连续区间；
- 保留区间外的用户片段/文字；
- 更新绑定；
- 返回 `shot_list_diff` 和 `deviations`。

**依赖的工作台能力**：

- 区间删除/插入；
- 整体移位；
- 单片段换素材；
- 转场重建；
- 用户修改保护。

在这些能力补齐前，`apply_storyboard_revision` 只能返回 `unsupported`，不要让 Agent 用“删了重铺整条时间线”来模拟，否则会丢用户修改和绑定。

---

## 10. 与现有实现的映射

| 工具 | 现有可用能力 | 还缺什么 |
| --- | --- | --- |
| `get_project_brief` | `ensure_document` + `build_projection` | 紧凑 brief projection |
| `read_timeline` | `build_sequence_read` | 窗口/分页/字段裁剪 |
| `read_item` | `build_item_read` | 关联 transition/linked group 查询 |
| `resolve_plan` | 导演 `DirectorPlan` + 素材目录 | 新 resolver |
| `list_capabilities` | `effect_catalog` + `transition_catalog` | 统一能力 DTO；修正默认能力声明 |
| `assemble_first_cut` | `add_item`、`add_effect`、`add_transition`、文本/字幕/音频 API | `PlanApplier`、绑定写入、actor、全量原子写 |
| `apply_detail_instruction` | `update_item`、`split_item`、`delete_item`、`add_effect`、`add_transition`、`update_text_style` | target 解析、用户修改保护、验收 |
| `edit_items` | `execute_transaction` + effect/transition API | 扩展事务 op、`local_id`、compact 返回 |
| `mix_audio` | `add_item`、`update_item`、`speech_intervals`、`AssetImporter`、`TTSService` | 组合逻辑、原子写 |
| `edit_text` | `add_item`、`update_item`、`delete_item`、`generate_subtitles`、`update_text_style` | 样式解析、组合逻辑 |
| `validate_edit` | `validate_sequence`、`validate_document` | 验收检查（时长、shot list、绑定、文本溢出） |
| `render` | `RenderService`、cover-preview | cancel、任务精简 DTO |
| `apply_storyboard_revision` | 无 | 区间重建、换素材、整体移位 |

与现有 `EditingAgentPort` 的关系：

- `backend/app/agents/editor/port.py` 的 `capabilities / dry_run / apply` 保留为导演侧调用的门面；
- 首轮剪辑：`apply(StoryboardRevision)` 内部走 `assemble_first_cut`；
- 细节修订：`apply(DetailEditInstruction)` 内部走 `apply_detail_instruction`；
- 框架修订：`apply(StoryboardRevision)` 且已有绑定时走 `apply_storyboard_revision`；
- `dry_run` 统一转成工具的 `dry_run=true`；
- `capabilities` 由 `list_capabilities` + 修正后的 `EditingAgentCapabilities` 生成。

工具层比 Port 更细；Port 只负责导演产物的分派与回执，不直接拼时间线。

---

## 11. 必须先补的工作台能力

### 11.1 P0：不做就无法让 Agent 顺利工作

#### 1. 导演绑定写入

新增：

```python
EditingService.write_director_binding(
    project_id,
    binding: DirectorBinding,
    *,
    expected_revision: int | None,
    idempotency_key: str | None,
)
```

要求：

- 校验 `shot_map` 形状：`shot_key -> {act_id, storyboard_id, shot_id, clip_item_ids, text_item_ids, status}`，其中 `shot_id` = `storyboard_shot_id`；
- 校验引用的 item_id 存在；
- 写入 `extensions.director`；
- 一次 revision、一次 change log（op=`bind_director`）；
- 与首剪在同一个事务里写，保证原子；
- undo 首剪时绑定一起回滚；版本恢复时按现有 `versions.py` 规则保留/校准。

#### 2. actor / provenance 分离

- `EditingService` 增加 `write_as(actor)` 上下文；
- `_finalize`、`provenance`、change log、`meta.last_write` 统一使用当前 actor；
- 默认 `user`，工具设为 `agent`；
- 导演侧 `user_modified` 只认 `user`。

#### 3. 计划级原子写入

新增 `PlanApplier`（建议放 `backend/app/editing/plan_apply.py`）：

- 输入：候选文档、resolved plan、options；
- 直接构建 items/tracks/transitions/linked groups/text/audio；
- 跑一次 `validate_document`；
- 一次 `store.write`、一次 change log、一次 undo；
- 支持 agent actor；
- 不调用会自己 lock/finalize 的公开方法。

#### 4. 紧凑读/写返回

- 新增 `EditingBriefRead`、`TimelinePageRead`、`CompactMutationRead`；
- 所有写工具默认返回 compact；
- 需要完整 item 时显式请求。

#### 5. 修正能力声明

- `EditingAgentCapabilities.default` 必须反映工作台真实能力；
- `text_animations` 应为 `none/fade/slide_up/slide_down/pop`，不是 `float`；
- `transition_types` 不应包含不存在的 `fade`，应包含 `cross_dissolve/slide/wipe/zoom_dissolve/audio_crossfade`；
- 速度范围、文字长度、受影响镜头上限以工作台实际校验为准。

### 11.2 P1：首剪跑通后、做重剪/精剪前

- **插入/覆盖**：`insert_items(mode=insert|overwrite, ripple_scope=...)`；
- **区间删除/闭合空隙**：`remove_range`、`close_gap`；
- **单片段换素材**：`replace_item_source(item_id, asset_id, in/out, keep_effects, keep_transitions)`；
- **整体移位**：`shift_range(start_ms, delta_ms, track_scope)`；
- **重排镜头**：`reorder_shots`；
- **事务扩展**：effect/transition/track/link/split op；
- **计划级 dry-run**：`validate_plan_application`。

### 11.3 P2：精剪/收尾

- 效果参数关键帧；
- 音频响度分析/归一化、静音检测/删除、EQ/压缩/降噪；
- 源素材帧预览；
- 渲染取消；
- 素材评分/标签/场记/选段；
- 评论/审批；
- 多序列/嵌套；
- 冻结帧；
- 蒙版/自由裁切。

### 11.4 素材导入、TTS 与时间线写入的原子性

`AssetImporter.import_asset` 和 `TTSService.synthesize` 都会创建 `MediaFile` + 项目素材，它们本身已经是一次文档写入（或数据库写入 + 文档同步），**不能和后续时间线写入共用同一个候选文档**。

处理规则：

1. `resolve_plan` 对素材库音频/字体返回 `needs_import=true`；
2. `assemble_first_cut` / `mix_audio` 在铺时间线前先完成导入，刷新 revision；
3. 时间线写入单独一次原子事务；
4. 结果里分别返回：
   - `asset_revision`：素材导入后的工程 revision；
   - `timeline_revision`：时间线写入后的 revision；
5. 一次 undo 只覆盖时间线写入；素材导入产生的工程素材不会自动删除。如果导入后时间线写入失败，工具应返回 `warnings`，提示“素材已导入但未使用”。

如果产品要求“素材导入 + 时间线写入”整体原子，需要把素材导入改成候选文档内的一部分，属于后续工作台增强，不在 v1。

---

## 12. 并发、幂等与长任务

### 12.1 并发

- Agent 每次开工读一次 `get_project_brief`，记录 `sequence_revision`。
- 每个写工具带 `expected_revision`。
- 用户在工作台修改后，Agent 的写会返回 `REVISION_CONFLICT`；工具返回 `changed[]`，Agent 重新读后再试。
- 首剪/重剪前创建 checkpoint；如果冲突，恢复到 checkpoint 不会影响用户修改（checkpoint 是 Agent 自己的安全点，不是项目版本）。
- 不长时间锁序列；CAS 足够。

### 12.2 长任务

- 首剪可能涉及数百个片段；必须使用 `PlanApplier` 一次写盘，不能循环调用公开写方法。
- 如果确实需要分块（超内存/外部资源限制），必须显式 `allow_partial=true`，每块写一个 checkpoint，返回 `status=partial` 和 `remaining`。
- 默认不允许分块，因为 `ApplyPolicy.mode="atomic"` 要求原子。

### 12.3 幂等键

- 运行时生成：`sha256(session_id + tool + canonical_json(args))`。
- 首剪 key 建议包含 `plan_job_id + plan_revision + mode`。
- 细节指令 key 包含 `instruction_id + base.editing_revision`。

---

## 13. 测试与验收

### 13.1 工具契约测试

每个写工具至少覆盖：

- dry-run 不写盘、不产生 revision；
- 正常写入一次 revision、一个 undo；
- 幂等重放返回原结果；
- 校验失败不写盘；
- revision 冲突返回 `changed[]`；
- 用户修改保护；
- actor 写入正确；
- 返回体不含整条 sequence。

### 13.2 首剪 golden

准备一个固定工程：

- 3 个视频素材，每个 10 秒；
- 1 个 BGM，30 秒；
- 1 个项目默认字幕样式；
- 一份 3 幕 9 镜头的 DirectorPlan。

断言：

- 时间线总时长 = Σ(screen_ms)；
- 每个镜头有 `shot_map`；
- 联动音频在该有原声的镜头下存在；
- 转场数量 = 镜头数 - 1（除 cut）；
- 字幕时间正确；
- BGM 在 A2；
- 一次 revision；
- undo 一次全部回退；
- 导出草稿能完成。

### 13.3 细节修订 golden

- “把第 2 个镜头字幕改短”：只改目标 TextItem，shot list 不变，总时长不变；
- “第 3 个镜头冷一点”：只加/改目标片段滤镜；
- “这段音乐轻一点”：只改目标 audio envelope；
- 用户手动改过的片段默认跳过并返回 conflict；
- 显式覆盖时报告 deviation。

### 13.4 故事板重剪 golden（P1）

- 删除一个镜头：总时长减少，后续片段前移，绑定更新；
- 替换一个镜头素材：位置、效果、转场保留，绑定更新；
- 重排两个镜头：只重建受影响区间；
- 用户新增的 overlay/subtitle 不在受影响区间时保留；
- 在受影响区间时返回 conflict。

### 13.5 长片测试

- 150 个镜头、每镜头 2 个 item、30 条字幕、3 段音乐；
- 验证首剪一次写盘；
- 验证返回体大小在预算内（例如 < 200KB）；
- 验证 10 分钟片长下不超时。

---

## 14. 实施顺序

```text
Phase 0：工作台前置（不做 Agent）
  0.1 actor / provenance
  0.2 导演绑定写入
  0.3 PlanApplier + 一次写盘
  0.4 紧凑读/写 DTO
  0.5 修正 EditingAgentCapabilities.default

Phase 1：首剪闭环
  1.1 get_project_brief
  1.2 read_timeline / read_item
  1.3 resolve_plan
  1.4 list_capabilities
  1.5 assemble_first_cut
  1.6 validate_edit
  1.7 render（preview_frame / draft / export / status）
  验收：导演方案 → 首剪 → 字幕 → BGM → 草稿 → 导出

Phase 2：细节修订
  2.1 apply_detail_instruction
  2.2 edit_items（扩展事务）
  2.3 mix_audio
  2.4 edit_text
  验收：字幕/调色/转场/音频/构图/节奏六类指令

Phase 3：结构编辑
  3.1 insert/remove/replace source
  3.2 edit_shot
  3.3 apply_storyboard_revision
  验收：增删镜头、换素材、重排，保留用户修改

Phase 4：剪辑 Agent
  4.1 工具注册与 JSON Schema
  4.2 编排状态机
  4.3 提示词与验收策略
```

---

## 15. 待确认问题

1. **首剪是否创建 workbench 故事板？**
   - 建议默认 `create_storyboard=true`，这样工作台的故事板面板和对账可用；
   - 但 `extensions.director.shot_map` 本身不依赖 workbench 故事板；
   - 如果创建，需要把 DirectorPlan 的 `Shot` 映射为 workbench `Shot`（order、intent、duration_target、candidate_refs）。

2. **首剪默认 `replace` 还是 `append`？**
   - 建议：时间线为空时 `replace`；非空时必须显式 `mode`，且 `replace` 需要 `allow_replace=true`。

3. **用户新增片段的默认处理？**
   - 建议默认保留并报告 orphan；
   - `replace` 模式下如果要删除用户片段，必须 `allow_user_edit_overwrite=true`。

4. **故事板重剪是否 P0？**
   - 建议 P1。首版先跑通“首剪 + 细节修订”，重剪依赖结构编辑原语，风险最高。

5. **工具是否暴露 HTTP？**
   - v1 进程内；如果剪辑 Agent 独立部署，再加 `http_adapter`，契约不变。

6. **音频闪避的对白来源？**
   - 默认字幕轨；没有字幕时回退转录；都没有则 warning，不做闪避。

7. **原子写上限？**
   - `PlanApplier` 一次写盘，不依赖 200 条事务上限；
   - `edit_items` 仍保留 200 条上限，超出时要求拆分。

---

## 16. 最小可用工具集（TL;DR）

如果只做第一版，按这个顺序实现：

```text
1. get_project_brief
2. read_timeline
3. resolve_plan
4. assemble_first_cut
5. validate_edit
6. render
7. apply_detail_instruction
8. edit_items
9. mix_audio
10. edit_text
```

配套必须先补：

```text
- actor / provenance 分离
- 导演绑定写入
- PlanApplier 一次写盘
- 紧凑读/写返回
- 修正能力声明（float / fade）
```

这 10 个工具 + 5 个前置能力，足够跑通：

```text
导演方案 → 首剪 → 字幕/配乐 → 草稿预览 → 导出
以及
用户细节修改 → 原子执行 → 验收 → 再预览
```

---

## 17. Phase 0 实现状态（2026-12-08）

五项前置能力已落地，工具层尚未实现。

### 17.1 actor / provenance

- `EditingCore.write_as(actor)` 上下文管理器；
- `WRITE_ACTOR` ContextVar，默认 `user`；
- `Provenance.created_by` / `updated_by`、`meta.last_write.actor`、change log actor 统一读取当前 actor；
- Agent 工具调用方式：

```python
with editing_service.write_as("agent"):
    editing_service.apply_plan(...)
```

- 未包上下文的现有工作台调用行为不变，仍写 `user`。

### 17.2 导演绑定写入

- 新增 `backend/app/editing/binding.py::BindingMixin.write_director_binding`；
- 新增 `PUT /projects/{id}/editing/director-binding`；
- 校验：
  - `shot_map` 结构；
  - 引用的 `clip_item_ids` / `text_item_ids` / `item_ids` 必须存在；
  - `storyboard_id` / `shot_id` 必须存在；
  - `status` 取值；
- 写入 `extensions.director`，一次 revision、一条 `bind_director` change log；
- undo/版本恢复时：
  - 仍保留 session/job/plan 元信息；
  - 引用已不存在的 item 会被裁剪；
  - 所有镜头都失去引用时清空 `shot_map` 并标记 `needs_reconcile=true`，让 `binding_ready` 变为 false。

### 17.3 PlanApplier 一次写盘

- 新增 `backend/app/editing/plan_apply.py::PlanApplyMixin.apply_plan`；
- 新增 `backend/app/schemas/plan.py`：
  - `PlanApplyRequest`
  - `PlanTrackSpec` / `PlanClipSpec` / `PlanTextSpec` / `PlanOverlaySpec`
  - `PlanTransitionSpec` / `PlanLinkedGroupSpec`
  - `PlanDirectorBinding` / `PlanDirectorShotBinding`
- 支持：
  - `replace` / `append` / `merge`；
  - 复用或创建轨道；
  - 视频/音频/图片/文字/叠加片段；
  - 转场；
  - A/V 联动组；
  - 用 `local_id` 引用同一次构建中的片段；
  - 首剪绑定与时间线同一次写盘；
  - `dry_run`。
- 一次 `validate_document`、一次 `store.write`、一个 revision、一个 undo；
- HTTP 入口：`POST /projects/{id}/editing/plan`，返回紧凑结果，支持 `dry_run`。

### 17.4 紧凑读/写

- `build_brief`：工程摘要，不含 item 列表；
- `build_timeline_page`：按窗口/轨道/类型过滤、分页，最多 200 条/页；
- `build_compact_mutation_read`：只返回 ID、revision、计数、warnings、issues；
- 新增：
  - `GET /projects/{id}/editing/brief`
  - `GET /projects/{id}/editing/sequences/{sequence_id}/timeline`
  - `POST /projects/{id}/editing/transactions?compact=true`
- 其他 item 级写接口默认仍返回完整 sequence，保证现有前端不变；未来工具层直接使用 `build_compact_mutation_read` 或在进程内裁剪。

### 17.5 能力声明

- `EditingAgentCapabilities.default` 已修正：
  - `text_animations = none/fade/slide_up/slide_down/pop`；
  - `transition_types = cross_dissolve/slide/wipe/zoom_dissolve/audio_crossfade`；
  - `speed_range = [0.25, 4.0]`。

### 17.6 测试

新增：

- `backend/tests/test_editing_actor_binding.py`
- `backend/tests/test_editing_plan_apply.py`
- `backend/tests/test_editing_compact.py`
- `backend/tests/test_editing_agent_stub.py` 增加能力断言

验证：

```text
380 passed, 1 skipped（2026-12-08）
```

### 17.7 首版工具执行器（2026-12-08）

已实现：

- `ToolRegistry` / `ToolExecutor` / 统一错误映射 / 紧凑返回；
- `get_project_brief` / `read_timeline` / `read_item` / `list_capabilities`；
- `resolve_plan` / `assemble_first_cut`；
- `validate_edit` / `render`；
- 导演方案编译器：media_id→asset_id、转场/构图/字幕/音乐映射、首剪布局、A/V 联动、绑定；
- 测试见 `test_editing_tool_plan.py` / `test_editing_tool_executor.py`。

Phase 2 细节修订工具（2026-12-08）已实现：

- `edit_items`：扩展事务 op（effect / transition / track / link / split / move / add_track / delete_track）+ `local_id`；
- `edit_text`：add / update / remove / generate_subtitles；
- `mix_audio`：add_cue / update_mix / duck / set_native；
- `apply_detail_instruction`：确定性执行字幕文案/样式、调色、现有转场替换；语义不明确的类别返回 `unsupported`；
- `list_text_styles` / `list_transcripts` 读工具。

Phase 3 导演会话接入（2026-12-08）已实现：

- `EditingAgentService` 实现 `EditingAgentPort`；
- `DetailEditInstruction` 走 `apply_detail_instruction`，返回 `DryRunResult` / `ApplyReport`；
- `StoryboardRevision` 仍返回 `unsupported`，等待故事板重剪原语；
- `deps.get_editing_agent` 默认使用真实服务，测试仍可覆盖为 stub。

仍未做：

- 完整语义指令的 LLM 解释（当前只执行确定性字段）；
- 工作台故事板创建（首剪绑定只写 clip/text item ids）；
- 素材库音乐自动导入；
- 严格帧网格吸附；
- TTS 配音；
- 故事板重剪所需的区间重建、换素材、整体移位原语。