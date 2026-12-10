# 剪辑 Agent 核心执行逻辑重设计（brief-first / agentic editor）

> 状态：**Phase 0–5 已实现（2026-12-09）；Phase 6 待实现**
> 目标读者：接手实现的编程 Agent
> 当前代码基线：`554 passed, 1 skipped`（2026-12-09）；前端
> `vue-tsc --noEmit` 通过
> 仓库：`E:\Project\claude\Storyforge\main`，分支 `main`
> **工作区有大量未提交改动，不要自动 commit。**
>
> 已落地：`agents/editor/brief/`（contracts / agent_loop / budget / prompts /
> llm / compiler / candidate / acceptance / application）、
> `tools/retrieval.py`、`EditingAgentService.propose_brief/apply_brief`、
> `director/brief_planner.py`、`storyline_brief` / `edit_proposal` artifact、
> 导演会话 brief 流程、前端四类 artifact 卡片。
> 详细实现记录与已知边界见 `docs/editing-agent-handoff.md` §1A。
> 尚未完成：Phase 6 评估集、模型直写 brief、整条时间线重建。

---

## 0. 一句话结论

把现在的

```text
导演给出精确镜头表（media + source_in/out + 顺序）
  → 剪辑 Agent 一次性上下文
  → 只输出 8 类低风险语义操作
  → 按导演镜头表落事务
```

改成

```text
导演给出故事线 brief（幕/节拍/情绪/时长/风格/约束，不选具体素材）
  → 剪辑 Agent 迭代式检索素材与时间线
  → 自己决定选段、入出点、节奏、构图、音频、文字
  → 输出 EditProposal
  → 用户/导演确认
  → 一次原子事务 apply
  → 快照验收 + undo
```

核心变化是两件事，必须同时做：

1. **导演产物降级为 brief**：不再强制 `Shot[]` 和精确 `source_in/out`；
2. **剪辑 Agent 变成真正的 agentic editor**：在推理过程中**自己调用读/检索工具**，而不是依赖一次性打包的上下文。

旧的“精确镜头表”路径保留为兼容模式，直到 brief 模式通过评估。

### 0.1 预期功能覆盖检查

| 预期功能 | 文档位置 | 实现阶段 |
| --- | --- | --- |
| 1. 剪辑 Agent 能读取详细素材信息（关键时间点、内容、转录、标签、质量等） | §4.2 `MaterialSegment`；§6.1 `search_material` / `search_transcripts` / `list_media_segments` / `read_material_segment`；§8 Phase 1 | Phase 1 |
| 2. 剪辑 Agent 能检索在线素材库、自行选择合适的素材 | §2.1 复用 `AssetCatalog` / `AssetLibraryClient` / `AssetImporter`；§4.2 素材卡片；§6.1 `search_library_assets` / `import_library_asset`；§6.1.1 选材流程；§8 Phase 1（检索）/ Phase 4（导入） | Phase 1 / 4 |
| 3. 导演 Agent 不规定详细素材和精确时间线 | §3.1 角色划分；§3.3 brief 模式；§4.1 `StorylineBrief` 明确不含 `media_id/source_in/out/镜头顺序`；§5.4 “导演不再选段” | Phase 5 |

**结论：三点都已写入设计。** 其中第 2 点的在线素材库“检索 → 选择 → 导入 → 落时间线”流程在 §6.1.1 中明确；导入是一次独立原子写，不能和时间线事务混在一起。

---

## 1. 为什么必须改

### 1.1 当前真实的限制

- **导演定死镜头**：`Shot` 固定 `media_id`、`source_in/out`、speed、framing、顺序；`first_cut.py` 原样落地。剪辑 Agent 没有“换一段素材/换一个入出点”的表达。
- **剪辑操作太少**：`EditPlan` 只有字幕文案/样式、文字叠加、调色、转场、音频增益、闪避、删除非绑定文字。没有 trim/speed/split/move/replace-source/PiP。
- **一次性上下文**：`AgentContext` 由编排层预先打包（目标 item 最多 20，窗口最多 80），LLM 在推理过程中**不能自己决定再读什么**。
  - 注意：`read_timeline` / `read_item` / `read_binding` 等工具**已经存在**，但当前编排没有把它们暴露在“模型可迭代调用”的循环里。
- **验收绑死了“镜头列表不变”**：细节路径的硬约束是 `preserve_shot_list`，结构性修改只能走首剪/重剪，而 v1 重剪是整条时间线重建。

### 1.2 这带来的产品后果

- 剪辑 Agent 只能“给导演的镜头表加字幕/转场/调色”，无法真正选材、改节奏、做画中画和镜头处理；
- 导演必须同时承担叙事和精确选段，二者耦合；
- 用户提出“去掉重复片段/换一段素材/重排节奏/加画中画”时，系统只能拒绝或整条重铺；
- 复杂需求（例如“每个步骤配一段实拍、避免重复、加画中画”）会被 all-or-nothing 整条拒绝。

### 1.3 目标

- 导演负责**讲什么、什么情绪、什么节奏、什么风格、哪些必须保留/避免**；
- 剪辑 Agent 负责**从素材里找到合适片段、决定入出点/顺序/时长/构图/音频/文字**；
- 所有写入仍然满足：一次原子事务、一个 revision、一次 undo、失败全回滚、用户修改默认保护。

---

## 2. 现状快照（开工前必须知道）

### 2.1 已经完成并必须保留的能力

- `EditingService.write_as("actor")`、provenance、导演绑定、`PlanApplier` 一次写盘；
- 工具执行器：`get_project_brief` / `read_timeline` / `read_item` / `read_binding` / `list_capabilities` / `list_text_styles` / `list_transcripts` / `resolve_plan` / `assemble_first_cut` / `validate_edit` / `render` / `edit_items` / `edit_text` / `mix_audio` / `apply_detail_instruction`；
- 首剪、重剪 v1（整条时间线重建）、初始方案首剪卡片、mixed turn；
- 编排层 Phase 0–E：
  - `EditPlan` 语义操作 + 编译器；
  - `AgentContext` + prompts + LLM stub/OpenAI-compatible；
  - orchestrator：快路径 → LLM → dry-run → apply → 快照验收 → report；
  - `RunBudget`、重试矩阵、fallback；
  - 动作级进度：`GET /director/sessions/{id}/progress`；
  - 前端 auto 应用后 `editing.reload()` + 会话刷新；
- `remove_text_items`（仅删除非导演绑定文字）；
- 事务层：add/update/delete item、effect、transition、track、link、split、move、`local_id`；
- 快照 diff、用户修改/collateral 检查、undo；
- 素材分析索引、embedding、`RetrievalService.search`、在线素材库 `AssetCatalog` / `AssetLibraryClient` / `AssetImporter`。

### 2.2 当前链路（legacy plan mode）

```text
DirectorJob.plan_json (DirectorPlan + Shot[])
  → EditingAgentService.apply(StoryboardRevision)
      → run_storyboard / _run_recut
      → assemble_first_cut → PlanApplier（精确 in/out/顺序）
      → validate_edit + snapshot
  → EditingAgentService.apply(DetailEditInstruction)
      → deterministic fast path
      → LLM EditPlan（一次性上下文）
      → compiler（8 类语义操作）
      → edit_items dry-run → apply → verify
```

### 2.3 关键代码位置

```text
backend/app/agents/director/
├── contracts.py                 # DirectorPlan / Shot / TextPlan / AudioPlan
├── planning.py                  # 导演规划与 evidence
├── storyboard_revision.py       # 框架修订（重生成受影响的幕）
├── revision_orchestrator.py     # 对话修订编排
├── instruction.py               # DetailEditInstruction 生成
└── revision_contracts.py        # StoryboardRevision / DetailEditInstruction

backend/app/agents/editor/
├── tools/                       # ToolExecutor + 14+ 个工具
├── orchestration/
│   ├── contracts.py             # EditPlan / 8 个语义操作
│   ├── context.py               # AgentContext（一次性打包）
│   ├── prompts.py / llm.py
│   ├── interpreter.py            # 一次性 EditPlan
│   ├── compiler.py              # 语义操作 → TransactionOperation[]
│   ├── validator.py             # 编译前 + 快照验收
│   ├── budget.py
│   └── orchestrator.py          # 快路径/LLM/首剪/重剪/fallback
├── plan_resolver.py / first_cut.py / audio_plan.py
└── service.py                   # EditingAgentPort

backend/app/editing/
├── plan_apply.py                # PlanApplier 一次写盘
├── transactions.py              # 扩展事务
├── snapshot / undo / versions
└── projection.py

backend/app/services/retrieval_service.py
backend/app/asset_library/{client,catalog,importer}.py
backend/app/models/analysis.py   # AnalysisChunk（向量 + 时间 + 文本 + metadata）
```

前端：

```text
frontend/src/components/editor/DirectorChatPanel.vue
frontend/src/components/editor/DirectorArtifactCard.vue
frontend/src/components/editor/DirectorPlanPanel.vue
frontend/src/stores/directorConversation.ts
frontend/src/types/directorConversation.ts
```

---

## 3. 目标架构

### 3.1 角色重新划分

| 角色 | 负责 | 不负责 |
| --- | --- | --- |
| 导演 Agent | 故事线、幕/节拍、情绪、目标时长、风格、音乐 mood、must-keep/avoid、可选锁定素材 | 精确 source_in/out、具体镜头顺序、剪点 |
| 剪辑 Agent | 检索素材、选段、入出点、顺序/节奏、构图、画中画、转场、音频、文字 | 重新创作故事线、改变 must-keep/avoid |
| 工作台 | 原子事务、校验、undo、渲染 | 语义理解 |

### 3.2 执行流程

```text
StorylineBrief
  → Editor agent loop
      tool: search_material / search_transcripts
      tool: read_material_segment / list_media_segments
      tool: read_timeline / read_item / read_binding
      tool: list_assets / search_library_assets
      tool: dry_run_proposal（候选时间线）
      tool: read_candidate_timeline / read_candidate_item
  → EditProposal（结构操作 + 选材理由 + 证据）
  → 用户/导演确认
  → EditingService.apply_proposal（一次原子事务）
  → snapshot 验收 + report
  → 失败自动 undo
```

### 3.3 两种模式并存

| 模式 | 导演产物 | 剪辑 Agent | 用途 |
| --- | --- | --- | --- |
| `legacy_plan` | `DirectorPlan` + `Shot[]` | 现有的首剪/重剪/细节编译 | 老项目、需要确定性首剪 |
| `brief`（新） | `StorylineBrief` | agentic editor + `EditProposal` | 新项目、自由剪辑 |

通过项目/会话级 `editing_mode` 或配置切换；**不要删除 legacy 路径**，直到 brief 模式评估通过。

---

## 4. 核心契约

以下契约是建议实现，字段名可调整，但语义必须保留。建议新建模块：

```text
backend/app/agents/editor/brief/contracts.py
backend/app/agents/editor/brief/compiler.py
backend/app/agents/editor/brief/agent_loop.py
backend/app/agents/editor/brief/acceptance.py
```

### 4.1 `StorylineBrief`（导演产物）

```python
class Beat(BaseModel):
    beat_id: str
    purpose: str = ""
    description: str = ""
    target_duration_ms: int | None = None
    mood: str = ""
    must_keep: list[str] = Field(default_factory=list)
    must_avoid: list[str] = Field(default_factory=list)
    locked_media_ids: list[str] = Field(default_factory=list)
    preferred_media_ids: list[str] = Field(default_factory=list)
    notes: str = ""


class ActBrief(BaseModel):
    act_id: str
    purpose: str = ""
    target_duration_ms: int
    beats: list[Beat] = Field(default_factory=list)
    evidence_refs: EvidenceRefs = Field(default_factory=EvidenceRefs)


class StyleSpec(BaseModel):
    pace: Literal["slow", "medium", "fast"] = "medium"
    color: str = ""
    music_mood: str = ""
    text_style: str = ""
    references: list[str] = Field(default_factory=list)


class StorylineBrief(BaseModel):
    schema_version: Literal["1.0"] = "1.0"
    brief_id: str
    session_id: str
    project_id: str
    base_editing_revision: int = 0
    acts: list[ActBrief] = Field(default_factory=list)
    style: StyleSpec = Field(default_factory=StyleSpec)
    total_duration_ms: int | None = None
    must_keep: list[str] = Field(default_factory=list)
    must_avoid: list[str] = Field(default_factory=list)
    apply: ApplyPolicy = Field(default_factory=ApplyPolicy)
    human_summary: str = ""
```

规则：

- **不包含** `media_id`、`source_in/out`、镜头顺序；
- `locked_media_ids` / `preferred_media_ids` 是软约束，剪辑 Agent 必须尊重；
- `beat` 是最小叙事单元，剪辑 Agent 可以为每个 beat 选择 1–N 个片段；
- `brief_id` 由服务端生成，全局唯一；作为 artifact 主键时要防冲突（参考 `ins_temp` 事故）。

### 4.2 `MaterialSegment`（素材细节）

```python
class MaterialSegment(BaseModel):
    segment_id: str
    run_id: str
    media_id: str
    asset_id: str | None = None
    kind: str                  # frame / scene / moment / utterance / ...
    start_ms: int | None = None
    end_ms: int | None = None
    description: str = ""
    transcript: str | None = None
    tags: list[str] = Field(default_factory=list)
    entities: list[str] = Field(default_factory=list)
    key_moments: list[dict[str, Any]] = Field(default_factory=list)
    score: float | None = None
    has_audio: bool | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
```

来源：

- `AnalysisChunk`：`media_id`、`start_ms/end_ms`、`kind`、`text`、`chunk_metadata`、`embedding`；
- `MediaFile` / `EditingAsset`：`asset_id`、时长、音轨、在线状态；
- `list_transcripts` / utterance chunks：转录文本与时间；
- 素材库 `AssetCatalog.search`：在线素材卡片（导入前不能直接落时间线）。

### 4.3 `EditProposal`（剪辑 Agent 产物）

```python
class ProposalTarget(BaseModel):
    item_id: str | None = None
    beat_id: str | None = None
    shot_key: str | None = None
    time_range_ms: list[int] | None = None


class _ProposalOp(BaseModel):
    op: str
    target: ProposalTarget | None = None
    reason: str = ""
    evidence: list[str] = Field(default_factory=list)


class AddClip(_ProposalOp):
    op: Literal["add_clip"] = "add_clip"
    segment_id: str | None = None
    media_id: str | None = None
    source_in_ms: int | None = None
    source_out_ms: int | None = None
    target_beat_id: str | None = None
    target_track: Literal["v1", "v2", "a1", "a2"] = "v1"
    speed: float = 1.0
    transition_in: str | None = None
    framing: dict[str, Any] | None = None


class ReplaceClipSource(_ProposalOp):
    op: Literal["replace_clip_source"] = "replace_clip_source"
    item_id: str
    segment_id: str | None = None
    media_id: str | None = None
    source_in_ms: int | None = None
    source_out_ms: int | None = None
    keep_effects: bool = True
    keep_transitions: bool = True


class TrimClip(_ProposalOp):
    op: Literal["trim_clip"] = "trim_clip"
    item_id: str
    source_in_ms: int | None = None
    source_out_ms: int | None = None
    ripple: bool = True


class SetSpeed(_ProposalOp):
    op: Literal["set_speed"] = "set_speed"
    item_id: str
    speed: float
    ripple: bool = True


class SplitClip(_ProposalOp):
    op: Literal["split_clip"] = "split_clip"
    item_id: str
    at_ms: int


class MoveClip(_ProposalOp):
    op: Literal["move_clip"] = "move_clip"
    item_id: str
    track_id: str | None = None
    timeline_start_ms: int


class SetFraming(_ProposalOp):
    op: Literal["set_framing"] = "set_framing"
    item_id: str
    mode: Literal["original", "crop_center", "kenburns"]
    scale: float = 1.0
    anchor: Literal["center", "top", "bottom", "left", "right"] = "center"


class AddPip(_ProposalOp):
    op: Literal["add_pip"] = "add_pip"
    item_id: str
    source_segment_id: str | None = None
    layout: Literal["top_left", "top_right", "bottom_left", "bottom_right"] = "bottom_right"
    scale: Literal["small", "medium", "large"] = "small"
    # 渲染验证前必须返回 unsupported


class AddEffect(_ProposalOp):
    op: Literal["add_effect"] = "add_effect"
    item_id: str
    effect_type: str
    strength: float | None = None


class AddTransition(_ProposalOp):
    op: Literal["add_transition"] = "add_transition"
    from_item_id: str
    to_item_id: str
    transition_type: str
    duration_hint: Literal["short", "medium", "long"] = "medium"


class SetAudio(_ProposalOp):
    op: Literal["set_audio"] = "set_audio"
    item_id: str
    gain_db: float | None = None
    duck: dict[str, Any] | None = None


class AddText(_ProposalOp):
    op: Literal["add_text"] = "add_text"
    content: str
    target_beat_id: str | None = None
    role: str = "caption"
    position: str = "bottom"
    duration_ms: int = 3000


ProposalOperation = Annotated[
    Union[AddClip, ReplaceClipSource, TrimClip, SetSpeed, SplitClip,
          MoveClip, SetFraming, AddPip, AddEffect, AddTransition,
          SetAudio, AddText],
    Field(discriminator="op"),
]


class EditProposal(BaseModel):
    schema_version: Literal["1.0"] = "1.0"
    proposal_id: str
    brief_id: str
    session_id: str
    project_id: str
    base_editing_revision: int = 0
    base_sequence_revision: int = 0
    summary: str = ""
    operations: list[ProposalOperation]
    acceptance: list[AcceptanceCheckPlan] = Field(default_factory=list)
    confidence: float = 1.0
    needs_confirmation: bool = True
    warnings: list[str] = Field(default_factory=list)
```

硬规则：

- 整个 proposal all-or-nothing；
- 一个 proposal = 一个 `TransactionRequest` / 一次 `PlanApplier` 写盘；
- 不允许静默丢弃任何 operation；
- LLM 不输出关键帧/transform 数值；`SetFraming`/`AddPip` 只接受语义参数，编译器映射；
- 用户修改、锁定素材、must-keep/avoid 默认保护。

### 4.4 验收

```python
class AcceptanceCheckPlan(BaseModel):
    check: str
    target_ms: int | None = None
    tolerance_ms: int | None = None
    note: str = ""
```

v1 新增验收：

| check | 含义 |
| --- | --- |
| `beat_coverage` | 每个 beat 至少有一个片段覆盖 |
| `duration_within_tolerance` | 总时长在 brief 容差内 |
| `must_keep_present` | must-keep 素材出现 |
| `must_avoid_absent` | must-avoid 素材不出现 |
| `no_duplicate_segments` | 同一 segment 不被重复使用（可配置） |
| `locked_media_used` | 锁定素材仍被使用/保留 |
| `user_edits_preserved` | 用户修改未被覆盖 |
| `linked_groups_intact` | A/V 联动组完整 |
| `render_supported` | PiP/效果能被当前渲染器支持 |

`validate_edit` 可以扩展，也可以由 brief 验收模块实现；**不要在 dry-run 后读旧文档做验收**。

---

## 5. 导演 Agent 改造

### 5.1 新增 brief 模式

- 新增 `StorylineBrief` 契约（4.1）；
- 新增 `brief_planner.py`：从 `DirectorInput` + `IndexView` + 素材证据生成 brief；
- 新增 prompt、validator、normalizer；
- `DirectorPlan` / `Shot` **保持不变**，作为 legacy 模式；不要删除已有测试。

### 5.2 会话与 artifact

两种集成方式，推荐 A：

**A. 新 artifact kind**

- `StoryboardRevision` / `DetailEditInstruction` / `StorylineBrief` 作为判别联合；
- `DirectorArtifact` 增加 `kind="storyline_brief"`；
- `_persist_artifact` 处理 brief：生成唯一 `brief_id`（服务端），持久化到 `director_artifacts`（kind 字符串，无需 DB 迁移）；
- `EditingAgentService.apply(StorylineBrief)` 路由到新的 agent loop；
- `apply` 结果仍是 `ApplyReport`。

**B. 独立表/独立端点**

- 不进入现有 artifact 联合，新增 `director_briefs` 表和 `/director/briefs` API；
- 改动更大，不推荐。

### 5.3 对话修订

- brief 模式下，对话修订的是**幕/节拍/风格/约束**，不是镜头；
- `RevisionIntent` 需要新增 `ChangeCategory`（如 `beat` / `style` / `constraint`）；
- 变更分类：brief 修订 → `StorylineBrief` 新版本；细节（用户直接要求改时间线某处）→ 仍可走编辑 Agent 的 proposal；
- 旧模式下的 `StoryboardRevision` 逻辑继续保留。

### 5.4 导演不再选段

- `StorylineBrief` 不包含 `media_id/in_out`；
- 只允许 `locked_media_ids` / `preferred_media_ids` 作为软约束；
- 导演的 evidence/index 仍用于 brief 的理由和 must-keep/avoid；
- **不要**让导演继续输出“精确镜头表”作为 brief 的隐藏字段。

---

## 6. 剪辑 Agent 改造

### 6.1 工具集

在 `backend/app/agents/editor/tools/` 新增 `retrieval.py`，注册：

| 工具 | 输入 | 输出 |
| --- | --- | --- |
| `search_material` | `query`, `media_id?`, `kinds?`, `time_range_ms?`, `top_k` | `MaterialSegment[]` |
| `search_transcripts` | `query`, `media_id?`, `top_k` | utterance segments |
| `list_media_segments` | `media_id`, `start_ms?`, `end_ms?`, `limit` | segment summaries |
| `read_material_segment` | `segment_id` | 完整 `MaterialSegment`（含关键时间点/转录/质量） |
| `list_assets` | `include_library?` | 项目素材 + 在线素材摘要 |
| `search_library_assets` | `query`, `top_k` | 在线素材卡片 |
| `import_library_asset` | `library_asset_id` | 导入后的 `asset_id`（独立原子写，不和时间线混） |
| `dry_run_proposal` | 编译后的 operations / proposal | `valid/issues/warnings/candidate_document` |
| `read_candidate_timeline` | `candidate_id`, window | 候选时间线（不写盘） |
| `read_candidate_item` | `candidate_id`, `item_id` | 候选 item 细节 |

现有工具继续可用：`get_project_brief`、`read_timeline`、`read_item`、`read_binding`、`list_capabilities`、`list_text_styles`、`list_transcripts`。

实现要点：

- `search_material` 复用 `RetrievalService.search`；把 `AnalysisChunk` 映射成 `MaterialSegment`；
- `asset_id` 由 `EditingAsset.source.media_id == media_id` 反查；在线素材未导入时 `asset_id=None`；
- `search_library_assets` 复用 `AssetCatalog.search`，**只读**；
- `import_library_asset` 复用 `AssetImporter`，导入是一次独立写；导入后再 `read_timeline`/`get_project_brief` 刷新 revision；
- 所有读工具走 `ToolExecutor`，保持紧凑返回、分页、上限。

### 6.1.1 在线素材库：检索 → 选择 → 导入 → 落时间线

剪辑 Agent 对在线素材库拥有**选择权**，导演只能用 `locked_media_ids` /
`preferred_media_ids` 做软约束。推荐流程：

```text
search_library_assets(query, type?, tags?, top_k)
  → 返回 LibraryAssetCard 列表（id / 名称 / 类型 / 时长 / 标签 / 格式 / 预览信息）
  → Agent 比较候选，结合 brief 的 beat/mood/must-keep/avoid 选择
  → import_library_asset(library_asset_id)
       独立原子写：创建 MediaFile/项目素材，拿到 project asset_id/media_id
  → get_project_brief / read_timeline 重新读取 revision
  → AddClip(media_id=导入后的 media_id, source range, target beat)
  → dry_run_proposal → 用户确认 → 时间线原子 apply
```

规则：

- `search_library_assets` **只读**，不导入；
- `import_library_asset` 是**独立写**，不能和时间线写入合并成一个事务；
- 导入成功后，时间线写入失败时要报告“素材已导入但未使用”，不要静默；
- 如果 `AssetCatalog` 的卡片没有版权/许可字段，不要编造；按现有卡片元数据选择；
- 在线素材不能直接落时间线，必须先导入成项目素材；
- 选择理由（为什么选这个卡片/片段）写入 `EditProposal` 的 `reason` / `evidence`。

### 6.2 Agent 循环

新增 `backend/app/agents/editor/brief/agent_loop.py`。

建议协议（不依赖 provider 的 tool calling，兼容 qwen）：

```json
{"action": "tool", "tool": "search_material", "args": {"query": "深夜街道 收摊", "top_k": 8}}
{"action": "tool", "tool": "read_material_segment", "args": {"segment_id": "seg_..."}}
{"action": "tool", "tool": "read_timeline", "args": {"window": {"start_ms": 0, "end_ms": 30000}}}
{"action": "proposal", "proposal": {...}}
{"action": "clarification", "question": "..."}
{"action": "unsupported", "missing_capabilities": ["..."]}
```

循环：

```text
load brief + project brief
while budget and not done:
  LLM decision
  if tool: execute tool, append observation, continue
  if proposal: compile → dry-run → candidate inspection
      if invalid: feed issues back, continue
      if valid: build acceptance result
      if acceptance fails: feed failures back, continue
      else: emit proposal
  if clarification/unsupported: emit
```

状态：

```text
receiving → load_brief → planning → tool_calls
  → candidate_dry_run → proposal → awaiting_approval
  → applying → verifying → reporting
```

预算：

- `max_llm_calls`（建议 8–12）
- `max_tool_calls`（建议 30–60）
- `max_searches`（建议 10）
- `max_candidate_attempts`（建议 3）
- `max_operations`（200）
- `max_affected_items`（150）
- token / cost / wall-clock 上限

每次工具/LLM 调用前检查预算。

上下文：

- 不再一次性打包完整 context；
- 初始 prompt 只给 brief、项目摘要、能力、约束、预算；
- 其余靠工具；
- `target_items`/窗口上限只在“工具返回”时生效，由模型自己决定看多少。

### 6.3 候选时间线

- `dry_run_proposal` 在内存中构建候选文档（复用 `PlanApplier`/交易 dry-run）；
- 候选不写盘、不产生 revision/undo；
- 返回 `candidate_id`（内存句柄，TTL 短），模型可用 `read_candidate_timeline` / `read_candidate_item` 检查；
- 候选与当前时间线的 diff 用于验收：
  - 新增/删除/移动 item；
  - beat 覆盖；
  - 总时长；
  - must-keep/avoid；
  - 重复 segment；
  - 用户修改是否被覆盖。

> **实现说明（2026-12-09）**：Phase 3 的候选 dry-run 通过
> `brief/candidate.py::make_proposal_checker` 在服务端执行，并作为
> `BriefAgentLoop` 的 `proposal_checker` 钩子；`read_candidate_timeline` /
> `read_candidate_item` 已实现为模块函数，但**尚未注册**成模型可见工具。
> 若后续需要模型在循环里主动检查候选，再注册 `dry_run_proposal` /
> `read_candidate_*` 只读工具，并加入 `BRIEF_READ_TOOL_NAMES`。

### 6.4 结构操作编译器

新增 `backend/app/agents/editor/brief/compiler.py`：

| proposal op | 工作台实现 |
| --- | --- |
| `add_clip` | `PlanClipSpec`/`add_item`（含 source、speed、transform、transition） |
| `replace_clip_source` | `update_item`（source/timeline 不变）+ 重建联动/转场 |
| `trim_clip` | `update_item(source_in/out)`；ripple 时移动后续片段 |
| `set_speed` | `update_item(speed)`；联动音频同步；可选 ripple |
| `split_clip` | `split_item` |
| `move_clip` | `move_item_to_track` / `update_item(timeline_start)` |
| `set_framing` | `update_item(transform)`（语义 → scale/anchor/keyframes） |
| `add_pip` | V2 视频轨/叠加轨 + transform；**渲染验证前返回 unsupported** |
| `add_effect` / `add_transition` | 现有 effect/transition 事务 |
| `set_audio` | audio_gain / audio_envelope |
| `add_text` | `add_item(kind=text)` |
| `remove_text_items` | 现有实现 |

事务层还需要的原语（按阶段）：

- ripple insert/remove range；
- replace source 的联动/转场重建；
- trim/speed 的 linked group 同步；
- 后续片段整体移位；
- PiP/overlay 的渲染支持。

### 6.5 应用与验收

- 用户确认后，一次 `execute_transaction` / `PlanApplier` 写盘；
- 一个 revision、一个 undo；
- apply 前抓 before 快照，apply 后 after；
- 验收失败自动 undo；
- 回执 `ApplyReport` 增加：
  - `beat_coverage`
  - `duration_delta_ms`
  - `duplicate_segments`
  - `must_keep/avoid` 结果
  - `deviations`
  - `candidate_summary`

### 6.6 失败处理

- LLM 非法 JSON / schema 错误：重试（预算内），不允许只保留合法 operation；
- 工具失败：可重试一次；
- dry-run 失败：最多 1–2 次候选修复；
- revision 冲突：重试一次，重新读取；
- 用户修改/锁定：0 次，直接 conflict；
- 预算耗尽：调用前停止，返回 failed/unsupported；
- fallback：brief 模式下可以降级为“只做字幕/调色”的 proposal，但必须显式报告降级。

---

## 7. 安全硬约束（不得破坏）

1. 一次应用 = 一条原子事务 = 一个 revision = 一次 undo。
2. 任何 operation 非法/不支持，整个 proposal 不执行；不允许静默少做。
3. 所有写入走 `ToolExecutor`，actor=`agent`；不直接改 project.json。
4. 用户修改默认保护；覆盖必须显式授权。
5. 锁定序列/轨道/素材直接 conflict。
6. LLM 只输出语义/结构选择；不输出关键帧/transform 数值；编译器负责映射。
7. 预算在调用前检查；超预算不调用。
8. 验收失败自动 undo，不返回 partial。
9. 审计：记录 brief、工具调用、候选、proposal、dry-run、验收、revision、undo。

---

## 8. 分阶段实施计划

> **不要一次性实现全部。** 每个阶段保持现有测试绿，新增测试，更新交接文档。

### Phase 0：契约与开关（不改变行为） ✅ 已实现

- 新建 `agents/editor/brief/contracts.py`：`StorylineBrief` / `MaterialSegment` / `EditProposal` / `AcceptanceCheckPlan`；
- 新建 `editing_mode` 配置（`legacy_plan | brief`），默认 legacy；
- 单元测试：schema、discriminated union、extra forbid、id 唯一性；
- **不接入任何执行路径**。

验收：现有测试全绿 + 新契约测试（已满足：554 passed, 1 skipped）。

### Phase 1：素材检索工具（只读） ✅ 已实现

- 新建 `tools/retrieval.py`：
  - `search_material` / `search_transcripts` / `list_media_segments` / `read_material_segment` / `list_assets` / `search_library_assets`；
- 复用 `RetrievalService`、`AnalysisChunk`、`AssetCatalog`；
- 注册到 `default_registry`；
- 测试：检索结果字段、时间过滤、media 过滤、分页、空结果、素材库未配置；
- 不实现 `import_library_asset`（放到 Phase 4）。

验收：工具契约测试 + 现有测试全绿。

### Phase 2：Agent 循环（不写盘） ✅ 已实现

- 新建 `brief/agent_loop.py`；
- 实现 JSON 工具协议、预算、状态机、观察回填；
- 用 stub LLM 测试：
  - 读 brief → search → read segment → proposal；
  - 非法工具/参数；
  - 预算耗尽；
  - clarification / unsupported；
- 只输出 proposal，不 apply。

验收：stub 场景测试；不触碰现有 orchestrator。

### Phase 3：结构操作编译器 + 候选 dry-run ✅ 已实现

- 新建 `brief/compiler.py`；
- 扩展事务层：replace-source / trim / speed / ripple / split/move 组合；
- `dry_run_proposal`：候选文档 + candidate_id + read_candidate_*；
- 测试：每种 proposal op 的编译、dry-run 不写盘、候选读取、linked group/transition 维护。

验收：结构 op 单测 + 候选场景测试。

### Phase 4：确认、应用、验收 ✅ 后端已实现（前端卡片待做）

- `EditingAgentService.apply(EditProposal)` / `StorylineBrief` 路由；
- 一次原子 apply、before/after 快照、beat/duration/must-keep/duplicate 验收；
- 失败 undo；
- 前端 `ProposalCard`（diff、预览、确认）；
- `import_library_asset`（独立原子写）与刷新 revision；
- 测试：apply、回滚、用户修改保护、冲突、幂等。

验收：端到端 brief → proposal → apply → verify。

### Phase 5：导演 brief 模式 ✅ 已实现（v1：确定性 brief planner）

- `brief_planner.py`、prompt、validator；
- `DirectorArtifact` 增加 `storyline_brief`；
- 会话修订、持久化、前端 `BriefCard`；
- 项目/会话 `editing_mode` 切换；
- 旧 `StoryboardRevision` 路径保持。

验收：导演生成 brief、编辑 Agent 消费、端到端可用；legacy 测试不回归。

> **实现说明（2026-12-09）**：v1 的 brief planner 是确定性的
> `DirectorPlan → StorylineBrief`（按连续 role 段聚合 beat），尚未让导演模型
> 直接写 brief。`EDITING_MODE=brief` 开启两段式确认：
> `storyline_brief` → `edit_proposal` → 原子 apply。前端四种 artifact 卡片
> 合并在 `DirectorArtifactCard.vue`。
>
> build 模式采用 **bounded planner**：后端按 beat 确定性预选候选素材，
> LLM 每段只做一次“从候选里选段”的受限 `clip_plan`（最多一次修复），
> 代码展开成 `add_clip`/`add_text` 后走编译、dry-run、验收；所有段合并成
> 一个 proposal 再原子 apply。模型在 build 规划里不调用工具，避免工具循环
> 耗尽预算；`revise` 仍走 `BriefAgentLoop`。编辑 Agent 请求显式
> `enable_thinking=false`，并解析 reasoning tokens。已知限制见
> `docs/editing-agent-handoff.md` §1A。

### Phase 6：评估与迁移 ⬜ 待实现

- 评估集：10–20 个项目/场景，覆盖选段、重复、must-keep、时长、PiP、音频；
- 对比 legacy vs brief；
- 迁移开关、文档、清理；
- 根据评估决定是否默认 brief。

---

## 9. 文件地图（预期）

```text
backend/app/agents/editor/
├── brief/
│   ├── __init__.py
│   ├── contracts.py      # StorylineBrief / MaterialSegment / EditProposal
│   ├── agent_loop.py     # 工具循环 + 预算 + 状态
│   ├── budget.py         # BriefBudget
│   ├── prompts.py        # brief / proposal JSON 契约
│   ├── llm.py            # StubBriefAgentLLM
│   ├── compiler.py       # proposal → TransactionOperation / PlanApply
│   ├── planner.py        # build：确定性候选 + 单次受限 clip_plan
│   ├── acceptance.py     # beat/duration/must-keep/duplicate 验收
│   ├── candidate.py      # 内存候选时间线
│   └── application.py    # 一次 apply + 验收 + 失败 undo
├── tools/retrieval.py    # search_material 等读工具
└── orchestration/        # 现有 legacy 路径，保留

backend/app/agents/director/
├── brief_planner.py      # 新
├── brief_prompts.py      # 新
├── brief_validator.py    # 新
└── (现有 contracts/revision 保持)

backend/app/services/
├── retrieval_service.py  # 复用
└── (可新增 brief_service.py)

frontend/src/
├── components/editor/BriefCard.vue
├── components/editor/ProposalCard.vue
├── stores/directorConversation.ts
└── types/directorConversation.ts
```

---

## 10. 复用与不破坏清单

**复用**

- `EditingService` / `PlanApplier` / `transactions` / `undo` / `versions`；
- `ToolExecutor` / `ToolRegistry`；
- `snapshot` / `verify_compiled_apply`；
- `RunBudget`；
- `RetrievalService` / `AnalysisChunk` / `AssetCatalog` / `AssetImporter`；
- 导演 `IndexView` / `planning` / evidence；
- 现有 537 个测试。

**不要破坏**

- 一次事务/一个 undo；
- 用户修改保护；
- 幂等键不含 revision；
- 所有写入 actor=agent；
- 现有首剪/重剪/细节路径（legacy 模式）；
- `apply_detail_instruction` / `edit_items` / `mix_audio` / `edit_text` 契约。

---

## 11. 迁移与兼容

- `editing_mode` 默认 `legacy_plan`，新项目可切 `brief`；
- `StorylineBrief` 作为新 artifact kind，旧 payload 不受影响；
- `DirectorArtifact` 是判别联合，未知 kind 要明确报错，不要静默忽略；
- `proposal_id` / `brief_id` 必须服务端生成，防 `ins_temp` 类主键冲突；
- 旧 artifact 没有新字段时使用默认值；
- 前端按 `kind` 渲染不同卡片，legacy 卡片保持；
- 在 brief 模式评估通过前，不删除 legacy 代码/测试。

---

## 12. 测试计划

现有命令：

```bash
cd E:\Project\claude\Storyforge\main
backend/.venv/Scripts/python.exe -m pytest backend/tests -q
cd frontend && npm run type-check
```

新增测试建议：

- `test_brief_contracts.py`：schema/union/id。
- `test_editor_retrieval_tools.py`：search_material/transcripts/segment/asset library。
- `test_editor_agent_loop.py`：stub 工具循环、预算、clarification、unsupported。
- `test_brief_compiler.py`：每种 op、dry-run、候选读取、linked/transition。
- `test_brief_planner.py`：候选排序/排除、plan 校验、一次修复后展开。
- `test_brief_apply.py`：apply/undo、用户修改、conflict、幂等。
- `test_brief_acceptance.py`：beat coverage、duration、must-keep/avoid、duplicate。
- `test_director_brief.py`：brief 生成/修订/持久化。
- 前端：BriefCard/ProposalCard 的 type-check + 组件测试（如有测试框架）。

高风险场景：

- 选段重复；
- must-avoid 素材；
- 用户改了目标片段；
- 长片（150+ 片段）；
- 预算耗尽；
- LLM 非法 JSON；
- 候选 dry-run 后不写盘；
- PiP 渲染不支持时返回 unsupported；
- mixed（brief + 直接细节）。

---

## 13. 风险与待确认

1. **叙事质量**：剪辑 Agent 选段是否能保持故事连贯？需要评估集和导演/用户审阅。
2. **成本/延迟**：多轮检索 + LLM；需要预算、缓存、候选数上限。
3. **可审计性**：每个选段要有证据和理由；候选日志。
4. **渲染**：PiP/视频叠加/效果关键帧未验证，先返回 unsupported。
5. **音乐**：在线素材库音乐版权/导入原子性。
6. **审批 UX**：结构修改必须让用户看到 diff/预览再确认。
7. **导演权威**：must-keep/avoid、locked media 如何表达和校验。
8. **迁移**：legacy/brief 双路径的维护成本。
9. **协议**：JSON 工具协议 vs provider tool calling；建议先 JSON，兼容性最好。
10. **是否默认 brief**：由 Phase 6 评估决定，不要提前删除 legacy。

---

## 14. 给下一个 Agent 的开工清单

1. 读本文 + `docs/editing-agent-handoff.md` + `docs/editing-agent-orchestration-design.md`。
2. 跑全量测试，确认基线 554 passed, 1 skipped；不要 commit。
3. 从 **Phase 0** 开始：只加契约和开关，不改行为。
4. 然后 **Phase 1**：素材检索工具，只读，测试完整。
5. 每完成一个阶段：
   - 跑全量测试；
   - 更新 `docs/editing-agent-handoff.md`；
   - 写清楚新增文件、契约、测试和已知限制；
   - 不要顺手改无关代码。
6. 在 Phase 2 之前不要接入真实 LLM 写盘；先用 stub 验证循环。
7. 在 Phase 4 之前不要让新路径 apply；先 dry-run/候选。
8. 任何结构操作都必须保留：一次事务、一个 revision、一次 undo、失败全回滚。
9. 遇到无法表达的能力，返回 `unsupported` + missing capabilities，不要猜。
10. 不要删除 legacy 路径或现有测试；它 是回退和对比基线。

---

## 15. 附：当前基线与环境

- 后端：`backend/.venv/Scripts/python.exe -m pytest backend/tests -q` → **554 passed, 1 skipped**（2026-12-09，Phase 0–5 之后）。
- 前端：`cd frontend && npm run type-check` 通过。
- 数据库：PostgreSQL；测试使用 SQLite + 临时 storage。
- 单 uvicorn worker；进程内锁。
- `.env` 当前：`EDITING_AGENT_BACKEND=openai`（复用导演 DashScope key/model），导演/剪辑超时 90s/60s。
- 近期已修：
  - artifact id 占位符/主键冲突（`ins_temp`）；
  - structure intent 误路由到 detail；
  - “按当前故事线开始剪辑”动作意图 → 首剪 artifact；
  - 进度接口 + 逐幕并发；
  - `remove_text_items`；
  - 前端 auto apply 后 reload 时间线/会话。
- **工作区未提交改动很多，不要自动 commit。**