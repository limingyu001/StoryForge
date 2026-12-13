# 导演 agent 和剪辑 agent 设计文档（历史稿）

> **归档说明**：本文是旧版设计稿；当前实现已完成，见 [../director-editor-agent.md](../director-editor-agent.md)。下文的“待实现”与实施阶段仅代表写作时状态。
>
> 状态：设计定稿（v2），已实现（实现差异见当前文档）
> 日期：2026-12-10
> 基线：`EditingDocument` schema 1.6；本文新增 schema 1.7（`beats[]` / `beat_id`），纯追加迁移
> 旧实现：已于提交 `054afe1` 整体删除；需要对照旧代码时看父提交 `917e96e`
> 本文取代旧版设计稿。旧版中“待定”的条目已在第 15 节逐条给出结论。
> 说明：JSON 示例里的 `...` 表示省略字段，不是合法 JSON；完整字段以字段说明和类型定义为准。

---

## 0. 一页结论

| 决策点 | 结论 |
| --- | --- |
| agent 数量 | 两个：导演 agent、剪辑 agent。用户只和导演对话 |
| 导演的输出 | `storyboard`（段落级）、`shotsList`（精确镜头表，另一条路径）、`instruction`（单条操作） |
| storyboard 与 shotsList | 并列两条路径，导演判断；storyboard 是默认，不自动转成 shotsList |
| storyboard 粒度 | 3–8 个叙事段落（beat），只定目的、时长范围、倾向素材和禁止项，不定位到镜头 |
| shotsList 约束力 | 硬约束。剪辑严格照单落地，只允许程序做帧对齐；任何越界都回问导演 |
| 执行前确认 | 不确认。产物一出来剪辑就在独立草稿上执行，用户实时看到；不满意随时停止丢弃。只有用户明确说“先给方案”时才停 |
| 草稿 | 独立草稿层（`DraftSession`），每步只改草稿；checkpoint 时一次校验、一次写盘、一个 revision、一个撤销点 |
| 提交节点 | 固定 5 阶段（粗剪 / 精剪 / 视觉 / 音频 / 字幕），每阶段一个 checkpoint；任务结束再兜底一次 |
| 并发编辑 | 用户可照常编辑正式文档；提交时 revision 冲突就停，展示差异，用户选“基于新版本重试”或“丢弃草稿” |
| 小指令 | 仍走导演 → 剪辑两层，但导演只做一次短调用产出 instruction，剪辑 1–3 步执行 |
| 指代解析 | 导演负责把“这段 / 这个字幕”解析成具体 `item_id` 或时间范围；解析不了先问用户 |
| 总时长 | 用户明确要求 > 平台/风格预设 > 导演看完素材后建议；storyboard 给目标 + 范围，剪辑在范围内落地，做不到就回问 |
| 音乐 / 滤镜 / 转场 | 导演给风格、情绪、节奏和禁忌；剪辑搜索素材库并选定，报告用了什么，用户可要求换 |
| 工具暴露 | 12–18 个核心工具常驻完整 schema；另加目录元工具 `list_operations` / `describe_operation` / `run_operation`；其余操作走目录 |
| 回问 | 剪辑只能结构化回问导演；按“单个问题”计数，最多 2 轮，超过就转交用户 |
| 历史 | 最近 12 条工具调用保留细节，更早压成一句话；上下文到 60% 预算时触发压缩 |
| 预算 | 全部配置化，默认值见第 7.7 节 |
| 不写时间线的人 | 导演永远不写时间线；剪辑是唯一写时间线的一方，且只写草稿；导演的 `emit_*` 只写故事板产物；提交由系统做 |

---

## 1. 总体架构

### 1.1 两个角色

系统里只有两个 agent：

- **导演 agent**：理解用户意图，决定故事怎么讲、要不要改结构；在剪辑遇到问题时帮助剪辑继续决策。它读素材、读时间线摘要、读当前故事板，但不写时间线。
- **剪辑 agent**：拿到导演的产物后，通过工具调用驱动剪辑工作台，在草稿上完成具体剪辑；遇到落不了地的问题，结构化回问导演。

用户只和导演对话。剪辑不直接和用户说话，也不在对话里“解释自己”，它只通过结构化报告和回问表达。

### 1.2 三种产物

导演的最终输出只有三种：

| 产物 | 定什么 | 不定什么 | 剪辑还要决定什么 |
| --- | --- | --- | --- |
| **storyboard** | 故事线、段落顺序、每段目的、时长范围、倾向素材、must include / avoid | 具体镜头、源出入点、精确时间线位置、后期细节 | 每段拆几个镜头、用哪一截素材、精确出入点、转场、音乐、字幕、视觉处理 |
| **shotsList** | 每一段的素材、源出入点、顺序；必要时给转场和轨道 | 字幕、音乐、视觉效果等后续包装 | 按清单平铺、校验、后续包装 |
| **instruction** | 一次具体操作的目标、操作名、参数、约束 | 与这次操作无关的部分 | 读目标、执行、验证结果 |

### 1.3 两条路径，而不是串行流水线

`storyboard` 和 `shotsList` 是**并列的二选一**，不是“先故事板、再镜头表”的两阶段：

- 默认走 `storyboard`：导演只定故事和段落约束，剪辑保留选段和定出入点的自由。这是新设计的核心，避免回到上一版“导演写死镜头表、剪辑只能照放”的问题。
- 只有当用户明确表达“我就要这几段 / 按这个顺序 / 这个出入点剪”，或任务本身要求精确复刻（例如按脚本、按既有片单）时，导演才走 `shotsList`。
- `storyboard` 执行完后**不会自动生成** `shotsList`。如果用户后续要求“把某段固定成精确镜头”，导演再单独产出一份 `shotsList`。
- 用户可以在请求里显式指定模式（例如“给我一份精确镜头表”），导演必须服从；没有指定时由导演判断，并在产物摘要里说明为什么选这个模式。

`instruction` 用于已有时间线上的局部修改，不重新规划故事。它既可以跟在 storyboard/shotsList 后面，也可以单独出现。

例外：用户明确说“先给方案 / 先别剪 / 让我看看”，导演只产出 storyboard 或 shotsList，不启动剪辑；产物存在 `director_artifacts`（状态保持 `draft`），工作台通过 artifact 接口预览。等用户后续说“开始剪”，再把产物转 `issued`、写入草稿执行。这是唯一需要用户显式二次确认的场景。

### 1.4 一次用户任务的完整流程

```mermaid
sequenceDiagram
    participant U as 用户
    participant D as 导演 agent
    participant S as 编排/草稿层
    participant E as 剪辑 agent
    participant W as 工作台

    U->>D: 我想剪个旅行 vlog
    D->>D: 读素材卡 / 读当前时间线摘要
    D->>D: 决定走 storyboard
    D->>S: 产出 storyboard（beats）
    S->>S: 创建 DraftSession，把 storyboard 写进草稿
    S->>E: 交付 storyboard + 当前阶段目标
    loop 每个 beat
        E->>E: 搜素材 / probe / 选段
        E->>W: 写草稿（加片段、联动音频）
        W-->>E: 草稿 diff
        S-->>U: 实时刷新草稿时间线
    end
    E->>E: 粗剪校验（覆盖、时长、空洞、重叠）
    E-->>S: 阶段完成报告
    S->>S: checkpoint 1（粗剪）写盘
    S-->>U: 已提交粗剪版本
    E->>W: 精剪 / 视觉 / 音频 / 字幕（各自阶段）
    S->>S: 每阶段 checkpoint
    E-->>D: 完成 / 结构化回问
    D-->>U: 完成了（附变更摘要）
    S->>S: 任务结束兜底 checkpoint
```

关键点：

1. 导演产出后**不等待用户确认**，编排层立即创建草稿并启动剪辑。
2. 剪辑每步只改草稿；用户看到时间线在动，但正式文档没变。
3. 每个阶段结束才提交一次；提交失败不会留下半成品。
4. 用户随时可以停止，草稿丢弃，正式文档保持上一个版本。

### 1.5 组件边界

```mermaid
flowchart LR
    UI[前端工作台] --> API[Agent API]
    API --> ORCH[Turn Orchestrator]
    ORCH --> D[Director Loop]
    ORCH --> E[Editor Loop]
    D --> TOOLS_D[Director Tools]
    E --> TOOLS_E[Editor Tools]
    TOOLS_D --> READ[Read Services]
    TOOLS_E --> READ
    TOOLS_E --> MUT[Mutation Core]
    MUT --> DRAFT[DraftSession]
    DRAFT -->|checkpoint| COMMIT[Commit Service]
    COMMIT --> DOC[EditingDocument / project.json]
    ORCH --> STORE[(Sessions / Messages / Artifacts / Events)]
    ORCH --> SSE[Event Stream]
    SSE --> UI
    READ --> ANALYSIS[Analysis / Retrieval]
    READ --> LIB[Asset Library]
```

- **Turn Orchestrator**：一次用户消息对应一个 turn；负责创建草稿、调用导演、交付剪辑、处理回问、触发 checkpoint、收尾。
- **Director Loop**：导演的读工具循环；输出结构化产物或向用户提问。
- **Editor Loop**：剪辑的读写工具循环；只操作草稿。
- **Mutation Core**：从现有 `EditingService` 中抽出的纯变更层，接收文档副本和操作，返回新文档与 diff；不负责锁、revision、写盘。
- **DraftSession**：一次任务的工作副本 + 草稿 revision + 变更列表。
- **Commit Service**：把草稿一次性校验、CAS 写盘、写 change feed、记 undo、推进 revision。
- **Store**：会话、消息、产物、事件；复用现有 `director_*` 表。

---

## 2. 事实来源与状态归属

### 2.1 时间线只有一个事实来源

时间线不是独立 JSON，而是 `EditingDocument` 里的当前 sequence：

- `sequences[].tracks[].items[]` 是片段、字幕、叠加层。
- `transitions`、`linked_groups`、`markers`、`effects` 是 sequence 的依赖数据。
- `assets`、`fonts`、`text_styles`、`transcripts`、`storyboards` 是文档级依赖表。
- `meta.revision` 是整份文档的写入序号；`sequence.revision` / `storyboard.revision` / `assets.revision` / `transcripts[].revision` 是各对象的乐观并发版本。

原则不变：

- 模型不直接改文件，必须调工具，由程序改文档。
- 模型不输出整份文档，只输出操作。
- 每个写操作由程序维护牵连关系：素材是否存在、样式/字体是否存在、联动组是否断开、转场两端是否同轨且首尾相接。
- 正式写入带 `expected_revision`；版本对不上返回 409，不硬写。
- 用户手动改过的内容（`updated_by=user` / `user_modified=true`）默认保护，agent 不静默覆盖。

### 2.2 各类状态放在哪里

| 状态 | 存放位置 | 是否进 revision / 快照 |
| --- | --- | --- |
| 时间线、轨道、片段、转场、联动、标记 | `project.json` | 是 |
| 故事板（含 beats） | 提交后进 `project.json` → `storyboards[]`；turn 内先写在草稿里 | 是 |
| shotsList | `director_artifacts.payload_json` | 否（应用结果进时间线） |
| instruction | `director_artifacts.payload_json` | 否 |
| 会话、消息、产物状态、事件 | 数据库 `director_*` 表 | 否 |
| 草稿 | 服务端 `DraftSession`（内存 + 可选落盘快照） | 否 |
| 视图状态（播放头、选中、缩放） | `editing/workspace/{client}.json` | 否 |
| 撤销历史 | `editing/undo/` | 否（恢复时合并 revision） |
| checkpoint / 命名版本 | `editing/snapshots/` | 独立索引 |

### 2.3 为什么故事板进文档、shotsList 不进

故事板是“导演意图”，用户要在工作台里看、改、对账，所以提交后进 `storyboards[]`，参与 revision 和快照；turn 内它先存在草稿里，用户通过草稿视图实时看到。

shotsList 是“一次性交付契约”，它的价值在应用那一刻；应用后时间线本身就是结果。把清单放进 `director_artifacts` 可以：

- 不增加 `project.json` 的字段和迁移；
- 保留 `base_editing_revision` / `base_sequence_revision` / `report_json`，事后能回答“这版是按哪份清单剪的”；
- 应用失败或冲突时清单仍在，可重试或重出。

如果以后工作台需要把 shot list 当一等对象展示，再把它提升到文档层；现在不提前做。

### 2.4 现有 schema 的复用与 1.7 的增量

现有 schema 1.6 已经覆盖：

- `ClipItem` / `TextItem` / `OverlayItem`
- 多轨、联动组、转场、标记、效果
- `Storyboard` / `Shot`
- `Transcript` / `TextStyle` / `Font`
- revision、快照、change feed、undo、幂等账本

文档的顶层和关键对象（agent 只需要理解这些，不需要重新定义）：

| 层级 | 字段 |
| --- | --- |
| `EditingDocument` | `schema_version`、`document_type`、`project_id`、`meta`、`settings`、`assets`、`collections`、`fonts`、`text_styles`、`transcripts`、`storyboards`、`sequences`、`extensions` |
| `EditingSequence` | `id`、`name`、`revision`、`locked`、`storyboard_ref`、`format`、`tracks`、`transitions`、`linked_groups`、`markers`、`effects` |
| `EditingTrack` | `id`、`type`（video/audio/subtitle/overlay）、`name`、`index`、`state`、`effects`、`items` |
| `ClipItem` | `id`、`timeline_start_ms`、`source{asset_id,in_ms,out_ms}`、`speed`、`speed_curve`、`blend_mode`、`enabled`、`transform`、`linked_group_id`、`shot_id`、`effects`、`fade_in/out_ms`、`audio_envelope`、`provenance` |
| `TextItem` | `id`、`timeline_start_ms`、`duration_ms`、`text{content,role,style_id,style,source_ref}`、`transform`、`linked_group_id`、`shot_id`、`effects`、`provenance` |
| `OverlayItem` | `id`、`timeline_start_ms`、`duration_ms`、`asset_id` 或 `art_text`、`fit`、`blend_mode`、`transform`、`linked_group_id`、`shot_id`、`effects`、`provenance` |
| `Storyboard` | `id`、`name`、`revision`、`status`、`brief`、`platform`、`target_duration_ms`、`duration_range_ms`、`constraints`、`shots`、`approved_by/at` |
| `Provenance` | `created_by`、`updated_by`、`rationale`、`deviation_reason` |

`timeline_end_ms`、`sequence.duration_ms` 等派生值不落盘，读取时计算；`source.in/out` 是半开区间 `[in, out)`。

本文只增加三件事，统一放在 schema 1.7：

1. `Storyboard.mode: "beats" | "shots"`，默认 `"shots"`，兼容旧数据。
2. `Storyboard.beats: Beat[]`。beat 模式用 `beats`，shot 模式继续用 `shots`，两者不能同时非空。
3. `Beat.id` 使用新前缀 `bt_`；`ClipItem` / `TextItem` / `OverlayItem` 增加 `beat_id: BeatId | None`。旧的 `shot_id` 保留给 shot 模式。`extensions.director` 增加 `beat_map`（beat id → item ids / status），`shot_map` 保留给旧故事板。

`Beat` 的结构：

```json
{
  "id": "bt_1a2b3c4d5e0a",
  "order": 1,
  "purpose": "用清晨海边的空镜建立地点和氛围",
  "narrative_role": "hook",
  "duration_target_ms": 6000,
  "duration_range_ms": [4000, 9000],
  "preferred_asset_ids": ["ast_1a2b3c4d5e01", "ast_1a2b3c4d5e02"],
  "locked_asset_ids": [],
  "must_include": ["海边", "清晨光线"],
  "must_avoid": ["人物正脸", "logo"],
  "notes": "如果找不到空镜，可以用人物背影代替，但不要切太快。"
}
```

字段语义：

| 字段 | 语义 |
| --- | --- |
| `purpose` | 这一段在叙事上要完成什么。剪辑据此选素材，不按字面关键词硬匹配 |
| `narrative_role` | `hook` / `build` / `turn` / `payoff` / `outro`，可选，用于节奏和顺序判断 |
| `duration_target_ms` | **参考时长**，不是硬指标 |
| `duration_range_ms` | **硬范围**；剪辑选出的片段总时长必须落在区间内 |
| `preferred_asset_ids` | 倾向素材；剪辑优先用，但不是必须 |
| `locked_asset_ids` | 锁定素材；如果非空，这一段只能用这些素材 |
| `must_include` / `must_avoid` | 内容约束，自然语言或标签；剪辑用搜索和 probe 判断 |
| `notes` | 给剪辑的补充说明，不参与程序校验 |

校验规则（1.7）：

- `mode="beats"` 时 `beats` 非空、`shots` 为空；`mode="shots"` 时相反。
- `beats[].order` 必须从 1 连续排列。
- `duration_range_ms` 必须恰好两个值，`0 < min <= max`。
- `sum(beat.min) <= storyboard.duration_range_ms[1]` 且 `sum(beat.max) >= storyboard.duration_range_ms[0]`，否则故事板整体不可行。
- `preferred_asset_ids` / `locked_asset_ids` 必须存在于 `assets.items`。
- beat 数建议 3–8，超过 12 给 warning，不硬拒绝。

---

## 3. 导演 agent

### 3.1 职责边界

导演负责：

- 理解用户意图，判断这次是“重构故事线 / 精确按清单剪 / 局部修改”。
- 读素材卡、按需 probe 素材、读时间线摘要和当前选中，形成叙事判断。
- 产出 storyboard / shotsList / instruction，或者向用户提出一个明确的问题。
- 收到剪辑的结构化回问后，改产物、给处理规则，或转交用户。
- 维护“导演方案”和实际时间线之间的对账关系。

导演不负责：

- 不写时间线，不调任何时间线写工具；`emit_storyboard` / `emit_shots_list` / `emit_instruction` 只写产物，不碰片段、轨道、转场。
- 不决定具体用哪一帧、哪个源出入点（shotsList 例外，它必须定）。
- 不决定 BGM 的具体曲目、滤镜的具体类型、转场的具体参数（它只给约束）。
- 不直接和剪辑“聊天”；所有交互都是结构化产物和结构化回问。

### 3.2 导演的读工具

导演是工具循环，不是一次性结构化输出。核心读工具：

| 工具 | 作用 | 返回上限 |
| --- | --- | --- |
| `get_project_brief` | 项目名、画幅、fps、语言、目标时长、当前 sequence 摘要、阶段 | ~600 token |
| `list_assets` | 素材 id、名称、类型、时长、分析状态、tags、flag | 每条 ~30 token |
| `get_asset_cards` | 批量取素材卡：一句简介、内容类型、语气、关键词、亮点时间段、由 scenes 汇总的结构 | 每张 ~250 token |
| `search_material` | 语义检索：查画面、台词、声音事件、关键瞬间；可按素材和时间窗过滤 | 每条 ~120 token |
| `probe_asset` | 看某素材某时间窗的“细节精简版”：场景、关键瞬间、台词、声音事件、可用区间 | ~1.5k token |
| `read_timeline_summary` | 当前时间线的自然语言摘要：总时长、轨数、片段数、每段大意、故事板覆盖 | ~1k token |
| `read_window` | 按时间窗读多轨明细：item id、轨道、起止、文本预览、beat 绑定 | ~1.5k token |
| `find_items` | 按轨道/类型/时间/文本/素材/beat/顺序找片段，返回 id + 摘要 | ≤50 条 |
| `read_selection` | 当前选中 item、播放头、选中时间范围、选中素材 | ~300 token |
| `read_storyboard` | 当前故事板（beats 或 shots）及其 revision | 按结构 |
| `reconcile_storyboard` | 每个 beat 是否落地、落地时长、偏离、缺失 | 按 beat 数 |
| `list_capabilities` | 当前工作台支持的阶段、操作、效果/转场类型（只给名字和一句话） | ~800 token |
| `ask_user` | 向用户提一个结构化问题，等待回答 | 一条问题 |

导演不默认读整份 `analysis_detail.json`。素材卡来自 `analysis_documents(kind=overall)`（实际是 `search_index.json`，单素材 ≤8KB），`probe_asset` 才按窗口取 detail 的一小段。

### 3.3 导演循环

```text
拼上下文 -> 调 LLM -> 解析决策
  -> 读工具：执行，压缩结果，追加到消息列表，继续
  -> ask_user：结束本轮，等用户回答
  -> emit_storyboard / emit_shots_list / emit_instruction：校验产物，交给编排层，结束本轮
  -> 检查步数 / token / 墙钟；超限就停止并汇报
```

每一轮上下文：

```text
system：角色、边界、工具、产物规则、禁止事项（不变，放最前面）
user：用户原话、当前目标、项目摘要、素材卡、当前故事板、选中、上一步结果、已完成/剩余
assistant：上一轮的决策和工具调用
tool：工具结果（已压缩）
```

停止条件：

- 产出合法产物；
- 或向用户提问；
- 或达到最大步数 / token / 墙钟；
- 或连续两次工具失败且无法修复。

导演按任务类型设步数上限：storyboard 8 步（通常 2–4 步）、shotsList 1000 步（实现默认；通常 6–12 步即可完成，大步数用于大量素材逐个 probe 的长清单）、instruction 1000 步（实现默认；大项目里导演可能需要逐个 read_item 确认目标，再发一条指令）。

### 3.4 导演怎么读素材

分三层，按需加载：

1. **素材卡（默认）**：每个素材一张 ~250 token 的卡，来自 `search_index.json` 的 `overall`、`scenes`、`key_moments`、`transcript_outline`。导演一次拿全部素材卡，30 个素材约 6–8k token。素材超过 40 个时，先按用户关键词/tag 粗筛，只给前 40 张，并提示“还有 N 个未展开”。
2. **probe（按需）**：导演对候选素材调用 `probe_asset`，取指定时间窗的场景、关键瞬间、台词、声音事件、可用区间。默认窗口是整段，也可以只取 0–30s。一次最多 3 个素材、每个 ≤1.5k token。
3. **search（定向）**：用户提到具体内容（“找有海浪的镜头”），导演用 `search_material` 按语义检索，拿 chunk 级结果（场景/关键瞬间/台词/声音事件），再对命中项 probe。

导演不需要读帧级描述。只有 shotsList 需要精确到帧附近的出入点时，才用 `probe_asset` 的 `frames` 子视图（最多 8 帧，仅时间戳和一句话描述）。

只有 `analysis.status="ready"` 的视频才能进入 storyboard 的 `preferred_asset_ids` 和 shotsList；未分析/分析失败的视频可以在素材池里看到，但导演不能假设它的内容。如果用户明确要求“先用这个没分析的素材占位”，导演可以在 `notes` 里标注，剪辑只按用户给的出入点放，不做语义选段。音频、图片、艺术字素材不需要内容分析。

### 3.5 导演怎么产出 storyboard

1. 读项目摘要 + 全部素材卡 + 当前时间线摘要（如果有）。
2. 判断叙事结构：时间顺序、钩子前置、三幕、蒙太奇等；不固定“五幕”。
3. 决定 3–8 个 beat，每个 beat 写目的、时长范围、倾向素材、must include/avoid。
4. 决定总时长目标与范围（见 5.1.1）。
5. 调 `emit_storyboard`，程序校验：
   - beat 数、order、时长范围；
   - 总范围与 beat 范围是否相交；
   - 倾向/锁定素材是否存在；
   - 是否包含绝对时间线位置或源出入点（storyboard 不允许）。
6. 校验不过，导演修正后重发；最多 2 次。
7. 校验通过，编排层把 storyboard 写进草稿（没有草稿就创建草稿），同时把交付快照写入 `director_artifacts`；checkpoint 时 storyboard 随草稿一起提交，启动剪辑。

导演产出 storyboard 时**不写**：

- 源 `in_ms` / `out_ms`；
- 时间线 `timeline_start_ms`；
- 具体镜头数；
- 具体转场类型和参数；
- 具体 BGM 曲目、滤镜类型。

它只写“这一段要什么感觉、多长、最好用哪些素材、不能出现什么”。

### 3.6 导演怎么产出 shotsList

只有用户明确要求精确控制时才走这条路径。流程：

1. 用户给素材、顺序、出入点，或者导演认为必须精确复刻某个脚本。
2. 导演对每个候选素材调用 `probe_asset`，确认：
   - 素材实际可用范围（`usable_ranges`）；
   - 场景/关键瞬间/台词的时间戳；
   - 是否有足够余量做转场。
3. 组装 `items[]`：素材、源出入点、顺序、可选转场。
4. 调 `emit_shots_list`，程序做 dry-run 校验：
   - 每个 `in/out` 在素材时长和可用范围内；
   - `out > in`，每段至少 1 帧；
   - 总时长在目标 ± 容差内；
   - 同素材区间没有非预期重叠；
   - 转场两端同轨、首尾相接、余量足够；
   - 所有素材存在且在线。
5. 校验不过，导演修正；最多 2 次。仍不过就转交用户，不把问题推给剪辑。
6. 校验通过，存 `director_artifacts(kind="shot_list")`，启动剪辑严格应用。

shotsList 不允许出现：

- 不在素材可用范围内的出入点；
- 靠剪辑“猜”的模糊描述；
- 未 probe 就写的精确时间；
- 与总时长目标明显不符的清单。

### 3.7 导演怎么产出 instruction

1. 读当前时间线摘要 + 当前选中 + 播放头 + 目标附近窗口。
2. 把用户口语解析成：
   - 操作名（操作目录里的名字）；
   - 目标：`item_ids[]` / `time_range` / `track_ids[]` / `beat_ids[]`；
   - 参数；
   - 约束（不能动什么、必须保留什么）。
3. 如果目标有歧义（多个候选、指代不清、选中为空且播放头不在目标上），调 `ask_user`，不要猜。
4. 调 `emit_instruction`，程序校验操作名和参数 schema。
5. 校验通过，存 `director_artifacts(kind="instruction")`，启动剪辑执行。

instruction 的硬规则：

- 必须带具体 `item_id` 或具体时间范围；只给“那个字幕”这种描述是无效的。
- 必须带操作名；操作名必须存在于操作目录。
- 不能包含“顺便把故事也改了”的隐含操作；要改故事就另出 storyboard/shotsList。
- 不能要求剪辑做目录之外的操作；做不到就在产出前改成可行操作，或者问用户。
- 动画用高层操作 `operation="animate"`（`preset` / `in_ms`）：导演只表达“给这些对象加入场动画”，不决定文字用 `text_style.animation` 还是艺术字用 `transform.keyframes`；选择实现是剪辑的职责。
- 剪辑执行后由编排层按 `expected_outcome` 做结构校验；未达成时进入 EditorFeedback 闭环（见 9.4），同一问题最多 2 轮。

### 3.8 收到剪辑回问后怎么办

导演被重新拉起处理回问时，读的是**草稿**（带 `draft_id`），不是正式文档；这样它能看到剪辑已经做到哪一步、哪些 beat 已落地、哪些 item 已经存在。

导演收到 `EditorFeedback` 后只有三种合法回应：

1. **改产物**：修 storyboard / shotsList / instruction，发新 revision。
2. **给规则**：明确告诉剪辑“按这个方案处理，不用再问”，并把规则写进产物的 `constraints` 或 `notes`。
3. **转交用户**：自己也定不了，向用户提一个结构化问题。

不允许：

- 把原问题原样推回剪辑；
- 说“你看着办”但不给边界；
- 让剪辑自己改故事结构；
- 让剪辑自己改 shotsList 的出入点。

### 3.9 用户改了口之后，导演怎么维护故事板

- 用户说“删掉这段”：如果“这段”对应一个 beat，导演更新 storyboard（删除或缩短该 beat）；如果对应一个具体片段，导演发 instruction 让剪辑删片段，并在下一次对账时检查 beat 覆盖。
- 用户说“顺序换一下”：改 storyboard 的 beat order，发新 revision；剪辑按新顺序重排。
- 用户说“这段再长一点”：如果只是局部时长，发 instruction；如果影响整段叙事，改 beat 范围。
- 用户说“换一个镜头”：如果指的是某个具体片段，发 `replace_clip_source`（目录里的复合操作，内部 delete + add，保留时间线位置、效果和联动；当前工作台没有单接口，Phase 3 实现）；如果指的是整个 beat 选得不好，改 beat 的 `preferred_asset_ids` / `must_avoid`，让剪辑重做该 beat。
- 用户说“shotsList 里那段删掉”：不再拒绝。导演发 instruction 删除对应片段，并把原 shot list 标记为 `superseded`；如果用户要求“以后都按新清单”，再产出一份新 shot list。

---

## 4. 剪辑 agent

### 4.1 职责边界

剪辑负责：

- 读产物、读时间线、读素材细节；
- 在草稿上完成具体剪辑：选段、定出入点、铺轨、联动音频、转场、效果、音乐、字幕；
- 按阶段目标推进，阶段结束报告；
- 校验自己的结果；
- 遇到落不了地的问题，结构化回问导演。

剪辑不负责：

- 不改故事结构、不改 beat 顺序、不改 shotsList 的出入点；
- 不直接和用户对话；
- 不决定什么时候提交（提交由编排层在 checkpoint 做）；
- 不写正式文档（只写草稿）。

### 4.2 剪辑的读工具

| 工具 | 作用 | 返回上限 |
| --- | --- | --- |
| `get_project_brief` | 项目、sequence、轨道、素材计数、阶段、当前产物 | ~800 token |
| `read_timeline` | 分页/按窗口读时间线：item id、轨道、起止、源区间、文本预览、效果、联动、beat_id | 每页 ≤80 条 |
| `read_window` | 一次读某时间窗内所有轨道 + 该窗内的素材细节摘要 | ~1.5k token |
| `read_item` | 单个 item 的完整字段 | ~300 token |
| `find_items` | 按条件找片段：轨道、类型、时间、文本、素材、beat、创建者 | ≤50 条 |
| `probe_asset` | 素材细节精简版（同导演，但可带帧级子视图） | ~1.5k token |
| `search_material` | 语义检索素材片段 | 每条 ~120 token |
| `list_assets` | 项目素材池 | 每条 ~30 token |
| `read_storyboard` | 当前故事板 / shot list / instruction | 按结构 |
| `read_dependencies` | 用到的样式、字体、转录、联动组、转场、标记的紧凑视图 | ~800 token |
| `read_capabilities` | 当前阶段可用的操作、效果、转场、文本动画 | ~1k token |
| `validate_timeline` | 对草稿做结构校验，返回 issues/warnings | 按问题数 |
| `reconcile_storyboard` | beat 覆盖、缺失、偏离 | 按 beat 数 |

### 4.3 剪辑的写工具

核心写工具按 5 组组织，覆盖 90% 的操作。`execute_operations`、`apply_shots_list`、`add_text` 常驻 schema；`audio_edit`、`import_asset` 在对应阶段作为核心工具加载，其他时候走操作目录：

| 工具 | 作用 |
| --- | --- |
| `execute_operations` | 原子事务：`add_item` / `update_item` / `delete_item` / `split_item` / `add_track` / `delete_track` / `move_item_to_track` / `link_group` / `unlink_group` / `add_effect` / `update_effect` / `remove_effect` / `add_transition` / `update_transition` / `remove_transition` |
| `apply_shots_list` | 把 shot list 编译成 `PlanApplyRequest`，一次原子铺片 |
| `add_text` | 加字幕/标题/叠加文字，或改文字内容和样式 |
| `audio_edit` | BGM/SFX/TTS、增益、淡入淡出、音量包络、闪避（用音频片段的 `audio_envelope` 在人声区间压低 BGM） |
| `import_asset` | 从在线素材库搜索并导入 BGM/音效/滤镜/转场/字体/叠加素材 |

其余低频操作走操作目录的 `run_operation(name, params)`。

### 4.4 剪辑循环

```text
拼上下文 -> 调 LLM -> 解析决策
  -> 读工具：执行，压缩结果，追加
  -> 写工具：程序校验 -> 改草稿 -> 返回 diff + 新草稿摘要 -> 继续
  -> 阶段完成：输出结构化阶段报告 -> 编排层 checkpoint
  -> 遇到问题：输出 EditorFeedback 或阶段报告中的 blocked 项 -> 结束本轮
  -> 步数/token/墙钟超限：停止，报告已完成/未完成，不提交未完成的草稿
```

停止条件：

- 阶段目标达成；
- 或达到阶段步数/ token 上限；
- 或所有剩余问题都需要导演/用户决定；
- 或用户取消。

剪辑每阶段最多 400 步（默认；`AGENT_EDITOR_STAGE_STEPS`）；粗剪可按 beat 批量执行，一次事务放多个片段，避免一步一个片段。达到上限时不丢弃草稿：任务标记 `partial`，草稿保留供预览/丢弃。

### 4.5 固定 5 阶段

| 阶段 | 目标 | 允许的操作 | 退出条件 | checkpoint |
| --- | --- | --- | --- | --- |
| **S1 粗剪** | 按 storyboard/shot list 把 V1/A1 铺出来，顺序和总时长正确 | 读、搜素材、probe、加/删/移/分片段、建轨、apply_shots_list | 每个 beat 至少落地一次；无空洞/重叠；总时长在故事板范围内 | `first_cut` |
| **S2 精剪** | 修出入点、节奏、删停顿、加转场、变速 | trim/move/split/delete/ripple、转场、速度 | 切点合法；转场合法（余量不足记 warning，尽量缩短/换切点）；总时长稳定 | `fine_cut` |
| **S3 视觉** | 滤镜、效果、叠加、艺术字、构图/透明度 | add/update/remove effect、transform、blend、overlay、art_text、import filter/overlay | 效果参数合法；文字不溢出安全区；叠加不挡关键画面 | `visual` |
| **S4 音频** | BGM、音效、音量、闪避、淡入淡出、TTS | audio_edit、import bgm/sfx、tts | 无削波；人声清晰；BGM 在人声下自动闪避；淡入淡出合理 | `audio` |
| **S5 字幕** | 转录、生成字幕、样式、时间对齐 | import transcript、generate subtitles、add_text、update text style | 字幕不重叠；与语音区间对齐；CPS/安全区 warning 处理 | `subtitles` |

阶段不是每次任务都全跑：

- 用户只说“剪个 vlog”，S1 后可以只跑用户明确要的后期阶段。
- 用户说“加个字幕”，只跑 S5。
- 用户说“配个乐”，只跑 S4。
- 每个阶段开始前，编排层把“阶段目标 + 允许操作 + 上一阶段报告”交给剪辑；剪辑不自行跳阶段做无关操作。
- 某阶段没有可做的事（例如没有 BGM 需求），直接跳过，不产生空 checkpoint。
- storyboard 的 `constraints.music` / `subtitles` / `visual` 决定后期阶段要不要跑：`music.enabled=true` 就跑 S4，`subtitles.enabled=true` 就跑 S5，`visual.look` 非空就跑 S3。用户明确说“只要粗剪”时，忽略这些默认，不跑后期。
- 导演的 `constraints` 只给风格和开关，具体曲目、滤镜、字幕样式仍由剪辑在阶段内决定。

### 4.6 Storyboard 执行算法（S1）

对每个 beat，按顺序：

1. **读约束**：`purpose`、`duration_range_ms`、`preferred_asset_ids`、`locked_asset_ids`、`must_include/avoid`、`notes`。
2. **找候选**：
   - 如果 `locked_asset_ids` 非空，只在其中找；
   - 否则先 `search_material`（按 purpose + must_include 改写查询），再在 `preferred_asset_ids` 内补充；
   - 候选包括场景、关键瞬间、台词片段、声音事件。
3. **probe 候选**：对前 3–5 个候选调 `probe_asset`，确认画面内容、台词、可用范围、是否有遮挡/跳轴/逆光等 must_avoid。
4. **组合片段**：
   - 一个 beat 可以是 1 个镜头，也可以是 2–4 个镜头（B-roll、插入镜头、反应镜头）；
   - 组合后的总时长落在 `duration_range_ms`；
   - 优先高分候选；同一素材的相邻区间可以合并；不要重复使用同一段。
5. **落草稿**：在 V1 当前 beat 起点加片段，联动音频；给每个片段写 `beat_id` 和 `provenance.rationale`。
6. **偏离处理**：
   - 总时长偏离 beat 目标但在 `duration_range_ms` 内：允许，记 `deviation_reason`（例如“可用素材只有 7.2s”）；
   - 超出 beat 范围、要换 beat、要改顺序：不自行处理，产出 `EditorFeedback`，等导演；
   - 为了凑 storyboard 总时长，只能在各个 beat 的范围**内**重新分配，不能越过 beat 范围。
7. **下一个 beat**。
   - beat 的起点由前面 beat 的实际时长累加决定，不写死绝对时间。
   - 某个 beat 重做后时长变化，后续 beat 整体按 delta 平移，保持连续；不要留下空洞或重叠。用 ripple delete/move 或批量重排。
8. 全部 beat 落地后：
   - 检查总时长是否在 storyboard `duration_range_ms` 内（容差 ±2% 或 ±1s）；
   - 检查 V1 是否有空洞、同轨重叠；
   - 检查每个 beat 至少有一个片段；
   - 输出阶段报告。

Beat 覆盖的报告格式：

```json
{
  "stage": "first_cut",
  "beats": [
    {"beat_id": "bt_...", "landed": true, "duration_ms": 7200, "range_ms": [4000, 9000],
     "item_ids": ["itm_..."], "deviation_ms": 1200, "reason": "可用空镜只有 7.2s"}
  ],
  "total_duration_ms": 58200,
  "target_range_ms": [54000, 66000],
  "issues": [],
  "warnings": ["beat bt_... 比目标长 1.2s"]
}
```

### 4.7 ShotsList 执行算法（S1）

1. **接收**：`shot_list` 产物 + `base_editing_revision` / `base_sequence_revision`。
2. **dry-run**：把 shot list 编译成 `PlanApplyRequest`，用 `dry_run=true` 跑一遍，检查：
   - 素材存在、在线、可用范围；
   - 每段时长 ≥ 1 帧；
   - 总时长在容差内；
   - 转场合法；
   - 轨道类型兼容。
3. **有 issue**：不应用，产出 `EditorFeedback`（类别 `invalid`），带上具体 item、实际可用范围、建议修正。导演改清单或给规则。
4. **通过**：在草稿上一次 `apply_plan`（`mode="replace"`，保留用户手工片段时用 `preserve_item_ids`）。
5. **校验**：对比应用前后，确认：
   - 片段数、顺序、源区间、时长；
   - 联动音频组；
   - 转场；
   - 总时长。
6. **不允许**剪辑自行改源出入点、换素材、重排、加删片段。程序只做帧对齐（把 ms 吸附到帧网格），帧对齐不算偏离。
7. 阶段报告里记录 `shot_list_id`、`applied_item_ids`、总时长、任何 warning。
8. 应用后 `sequence.storyboard_ref` 保持原样（如果有）；以 shot list 为当前操作契约，在 `extensions.director.last_shot_list_id` 记录 id，片段的 `provenance.rationale` 写 `shot_list:{id}`。故事板对账会显示时间线与旧故事板不一致，这是预期，不阻塞。

### 4.8 Instruction 执行算法

1. **读目标**：按 `target.item_ids` / `time_range` / `track_ids` / `beat_ids` 读时间线和窗口。
2. **校验目标**：目标还在、类型匹配、轨道未锁、用户没有在任务期间改过它。
3. **映射操作**：`operation` 必须在操作目录；参数用该操作的 JSON Schema 校验。
4. **dry-run**（如果是复合操作）：返回 issues，不写。
5. **写草稿**：通过 `execute_operations` / `add_text` / `audio_edit` / `import_asset` 执行。
6. **验证**：读回目标，确认 `expected_outcome`。例如“字号变大”：读字幕轨，确认目标字幕 `size_px` 从 24 变成 32。
7. **报告**：成功返回变更摘要；失败返回结构化错误。
8. 小指令不需要跑完整阶段，只在相关阶段做一次变更，任务结束 checkpoint。

典型例子：

- “把文字弄大点”：导演解析到选中的 3 条字幕或当前字幕轨的 3 条，发 `update_text`（逐条改 `text_style`；如果要改全部共享样式则发 `update_text_style`）；剪辑读字幕轨、确认目标、改 `size_px`、读回验证。
- “把这段删掉”：导演解析到 `item_ids`（含联动音频），发 `delete_item`；剪辑确认没有转场依赖、按 `linked` 展开、草稿删除、校验。
- “加个轻松的音乐”：导演发 `add_bgm` + 约束（轻快、无人声、音量低于人声 12dB）；剪辑搜在线库、按标签/描述选曲、导入、放在 A2、设置闪避。
- “把这段调亮一点”：导演解析到片段，发 `add_effect`（从效果目录里选一个亮度/曝光类滤镜，强度中等）；剪辑读片段当前效果、确认目录里有这个效果、加效果、验证参数。

字幕样式的一个细节：`update_text_style` 改的是共享 style，会影响所有引用它的字幕。如果用户只说“把这几条弄大点”，剪辑应优先给目标 item 写独立的 `text.style` 快照（`update_item` 的 `text_style`），不要改共享 style；只有用户说“所有字幕都大一点”时才改共享 style。导演在 instruction 的 `constraints` 里要写清 `shared_style: false` 或 `true`。

### 4.9 剪辑的校验

每个阶段结束、checkpoint 之前，至少检查：

**结构**

- 同轨无重叠；
- 时间线起点 ≥ 0；
- 片段源区间在素材可用范围内；
- 轨道类型与 item 类型匹配；
- 联动组完整、同素材同区间；
- 转场两端同轨、首尾相接；余量不足记 warning（现有工作台会在预览/导出时冻结画面，不拒绝）；
- 带出转场的片段不能直接分割（现有实现会拒绝）；先删转场再分，或换切点；
- 字幕不重叠、在字幕轨；
- 样式/字体引用存在。

**叙事/产物**

- storyboard：每个 beat 至少落地一次，总时长在范围，beat 时长偏离记录；
- shotsList：每段落地、顺序、源区间、总时长与清单一致；
- instruction：目标变更符合 `expected_outcome`，未波及其他片段。

**依赖**

- 删除片段后没有悬空转场/联动组/标记；
- 删除素材前没有时间线引用；
- 字幕生成后引用的 transcript 还在；
- 用户手动改过的 item 没有被静默覆盖。

校验结果分三类：

- `error`：必须修，不能提交；
- `warning`：可以提交，但写进报告，导演/用户可见；
- `deviation`：与产物不一致但落在允许范围内（beat 范围、总时长容差、帧对齐），写进报告，不阻塞。

---

## 5. 产物定义

### 5.1 Storyboard（段落级）

```json
{
  "id": "sbd_1a2b3c4d5e09",
  "name": "旅行 vlog 主故事板",
  "revision": 1,
  "mode": "beats",
  "status": "approved",
  "brief": "一条 60 秒的海边旅行 vlog，清晨出发、白天玩耍、傍晚回程。",
  "platform": "generic",
  "target_duration_ms": 60000,
  "duration_range_ms": [54000, 66000],
  "constraints": {
    "aspect_ratio": "16:9",
    "tone": ["轻松", "真实"],
    "music": {"enabled": true, "mood": "轻快", "energy": "中"},
    "subtitles": {"enabled": true, "language": "zh-CN"},
    "visual": {"look": "自然、暖色"}
  },
  "beats": [
    {
      "id": "bt_1a2b3c4d5e0a",
      "order": 1,
      "purpose": "用清晨海边的空镜建立地点和氛围",
      "narrative_role": "hook",
      "duration_target_ms": 6000,
      "duration_range_ms": [4000, 9000],
      "preferred_asset_ids": ["ast_1a2b3c4d5e01"],
      "locked_asset_ids": [],
      "must_include": ["海边", "清晨光线"],
      "must_avoid": ["人物正脸"],
      "notes": "可以用人物背影代替空镜，但不要切太快。"
    }
  ],
  "shots": [],
  "approved_by": "director_agent",
  "approved_at": "2026-12-10T10:00:00.000Z",
  "created_at": "2026-12-10T09:59:00.000Z",
  "updated_at": "2026-12-10T10:00:00.000Z"
}
```

> 示例为了可读性只展示 1 个 beat；实际 storyboard 应有 3–8 个 beat，`duration_range_ms` 由所有 beat 的范围共同满足。

规则：

- `mode="beats"`，`beats` 非空，`shots` 为空。
- `duration_target_ms` 是参考值，`duration_range_ms` 是硬范围。
- beat 的 `duration_target_ms` 也是参考值；只有 `duration_range_ms` 参与硬校验。
- `constraints` 里的 `music` / `subtitles` / `visual` 是给剪辑的风格约束，不是具体选型。
- `constraints.aspect_ratio` 应与当前 sequence 的 `format` 一致；不一致时给 warning，不阻断，但导演默认应使用项目画幅。
- `beats[].id` 由程序生成；导演用 `order` 或本地 key 表达顺序，不要自己编 `bt_` id。`preferred_asset_ids` / `locked_asset_ids` 必须是工具返回的真实素材 id。
- `approved` 在这里表示“已释放给剪辑执行”，不代表用户人工批准；`approved_by` 可以是 `director_agent` 或 `user`。

### 5.1.1 总时长与 beat 范围规则

**来源优先级**：

1. 用户明确说了时长（“剪个 60 秒的”）→ 用户值。
2. 用户没说，但选了平台/风格预设（抖音、B 站、vlog 模板）→ 预设值。
3. 都没有 → 导演看完素材卡和可用素材总量后给建议值。

**范围怎么定**：

- storyboard 层：`target_duration_ms` 是目标；`duration_range_ms` 默认是目标 ±10%，最小 ±1s。用户显式给的范围优先。
- beat 层：`duration_target_ms` 是参考；`duration_range_ms` 默认是目标 ±25%，最小 ±1s。导演可以按素材情况调整。
- beat 的 `duration_target_ms` 之和不必精确等于 storyboard target；只要求：
  - `sum(beat.min) <= storyboard.max`
  - `sum(beat.max) >= storyboard.min`
  - 否则故事板整体不可行，导演必须先改 beat 范围或总范围。

**硬与软**：

- `duration_range_ms` 是**硬范围**。剪辑选出的片段总时长必须落在 beat 范围内。
- `duration_target_ms` 是**软目标**。剪辑可以在范围内偏离目标，记 `deviation_ms`，不回问。
- 如果素材只够 5.2s、beat 范围是 4–9s：5.2s 合法，按 5.2s 落地，记 deviation。
- 如果素材只够 3.2s、beat 范围是 4–9s：不合法，剪辑回问导演；不能自行把范围改成 3.2s。
- 总时长检查容差：±2% 或 ±1s（取大者）。如果每个 beat 都在范围内、但总时长仍超出 storyboard 范围，说明故事板本身有问题，剪辑回问导演；不能靠偷偷拉伸某个 beat 的范围来解决。
- 剪辑为了凑总时长，可以在各 beat 的**范围内**重新分配时长；不需要回问。

**shotsList 的总时长**：

- shotsList 不单独给 beat 范围；总时长由 `items[]` 的源区间和 speed 直接决定。
- `target_duration_ms ± duration_tolerance_ms` 是交付前校验；不满足时导演改清单，不交给剪辑。
- 剪辑应用时不调整时长；总时长对不上就是 `invalid_shot_list`。

### 5.2 ShotsList

shotsList 不是 `EditingDocument` 的一部分，而是 `director_artifacts` 里的一条记录。结构：

```json
{
  "kind": "shot_list",
  "schema_version": "1.0",
  "shot_list_id": "sls_1a2b3c4d5e09",
  "session_id": "dsn_1a2b3c4d5e09",
  "project_id": "project_1a2b3c4d5e09",
  "sequence_id": "seq_1a2b3c4d5e09",
  "base": {
    "editing_revision": 42,
    "sequence_revision": 18
  },
  "mode": "replace",
  "target_duration_ms": 11400,
  "duration_tolerance_ms": 0,
  "track_keys": {"video": "V1", "audio": "A1"},
  "items": [
    {
      "key": "s1",
      "order": 1,
      "asset_id": "ast_1a2b3c4d5e01",
      "source_in_ms": 1200,
      "source_out_ms": 7400,
      "speed": 1.0,
      "name": "清晨海边"
    },
    {
      "key": "s2",
      "order": 2,
      "asset_id": "ast_1a2b3c4d5e02",
      "source_in_ms": 0,
      "source_out_ms": 5200,
      "speed": 1.0,
      "transition_in": {"type": "cross_dissolve", "duration_ms": 400}
    }
  ],
  "notes": "第 1 段保留海浪原声。",
  "human_summary": "两段海边素材，总时长 11.4 秒。"
}
```

规则：

- `shot_list_id` 由程序生成；模型只输出 `items[]` 和本地 `key`，不自己编 `sls_` id。
- `items` 按 `order` 连续排列；`source_out_ms > source_in_ms`。
- `source_in_ms/out_ms` 必须在素材时长和 `usable_ranges` 内。
- 总时长 = `sum((out-in)/speed)`；转场不改变时间线长度，只消耗两端素材的余量；必须落在 `target_duration_ms ± duration_tolerance_ms`。
- 如果用户没有给外部时长目标，`target_duration_ms` 直接取清单计算出的总时长，`duration_tolerance_ms=0`；这时清单本身就是时长标准。
- 如果时间线上已有用户手工片段，而用户没有明确说“重剪/清空”，导演必须用 `mode="append"`，或把这些片段写进 `preserve_item_ids`；不能默认 replace 掉用户的工作。
- 同一素材的非相邻复用必须显式写 `allow_reuse: true`；否则视为错误。
- 转场只允许相邻 item；第一个 item 不能有 `transition_in`；类型和时长必须在转场目录范围内；余量不足时导演应缩短转场或换切点。
- `mode="replace"`：清空当前 sequence 的片段后按清单铺；`mode="append"`：接在现有时间线末尾。
- `preserve_item_ids`：用户手工片段需要保留时，由导演在产物里列出，程序在 replace 时保留并从清单起点之后重排。
- `base` 记录导演出清单时看到的版本，用于审计和“清单是不是基于旧结构”的提醒；剪辑在草稿上应用时以草稿当前结构为准，正式并发冲突仍由 checkpoint 的 CAS 处理。

编译到 `PlanApplyRequest`：

- `tracks`：`V1` / `A1`；已有同类型轨则复用。
- `clips`：按累计时间线起点铺；每个片段带 `asset_id`、`source_in/out`、`speed`。
- `linked_groups`：视频素材带音频时，每个片段自动配一条音频片段和联动组。
- `transitions`：按 `transition_in` 生成，`from_ref` 指向前一个片段。
- `mode`、`preserve_item_ids` 透传。
- `expected_revision` 用当前草稿的 sequence revision；`idempotency_key = "shotlist:{shot_list_id}"`。

```mermaid
sequenceDiagram
    participant U as 用户
    participant D as 导演
    participant S as 编排/草稿
    participant E as 剪辑
    U->>D: 按这份清单剪：A 0-5s，B 3-8s
    D->>D: probe 可用范围 / 计算总时长
    D->>S: shotsList（严格）
    S->>E: 交付 shot list
    E->>E: 编译 + dry-run 校验
    alt 有越界 / 时长不对 / 转场不合法
        E-->>D: EditorFeedback（带实际范围和候选）
        D->>S: 修订 shot list
    else 通过
        E->>S: 一次 apply_plan 到草稿
        S->>S: first_cut checkpoint
        S-->>U: 已提交
    end
```

### 5.3 Instruction

```json
{
  "kind": "instruction",
  "schema_version": "1.0",
  "instruction_id": "ins_1a2b3c4d5e09",
  "session_id": "dsn_1a2b3c4d5e09",
  "project_id": "project_1a2b3c4d5e09",
  "sequence_id": "seq_1a2b3c4d5e09",
  "base": {
    "editing_revision": 42,
    "sequence_revision": 18
  },
  "goal": "把当前选中的两条字幕字号调大",
  "operation": "update_text",
  "target": {
    "item_ids": ["itm_1a2b3c4d5e01", "itm_1a2b3c4d5e02"]
  },
  "params": {
    "text_style": {"font": {"size_px": 32}}
  },
  "constraints": {
    "preserve_timing": true,
    "preserve_content": true,
    "preserve_other_items": true
  },
  "expected_outcome": "两条字幕字号从 24 变为 32，其他字幕不变。",
  "human_summary": "把选中的两条字幕字号调到 32。"
}
```

规则：

- `instruction_id` 由程序生成；模型只输出 `goal` / `operation` / `target` / `params`，不自己编 `ins_` id。
- `operation` 必须在操作目录中；`params` 用该操作的 schema 校验。
- `target` 至少包含 `item_ids`、`time_range`、`track_ids` 之一；`beat_ids` 只用于产物级操作。
- 不允许只给 `text_query` 让剪辑自己找；`text_query` 只能作为辅助提示。
- `constraints` 至少包含 `preserve_other_items: true`；涉及时间线的操作还要明确是否允许 ripple。
- `expected_outcome` 用于剪辑写后验证，不是给用户看的说明。
- 小指令不需要 `stage` 字段；剪辑按操作类型映射到阶段。
- `operation="animate"` 是高层动画意图：文字/字幕由剪辑写 `update_item.text_style.animation`，艺术字/叠加写 `update_item.transform.keyframes`；`add_effect` 只接受静态参数。
- 剪辑执行由编排层、而不是导演直接触发；校验失败会带着 `editor.feedback` 回到导演，导演修订 instruction 或 `ask_user`，最多 2 轮。

### 5.4 产物状态机

```text
draft -> issued -> applying -> applied
                    |            |
                    +-> failed   +-> superseded
                    +-> blocked
                    +-> cancelled
```

| 状态 | 含义 |
| --- | --- |
| `draft` | 导演还在改，未交付 |
| `issued` | 已校验、已交给剪辑 |
| `applying` | 剪辑正在草稿上执行 |
| `applied` | 已提交到正式文档 |
| `failed` | 应用失败，保留错误和报告 |
| `blocked` | 回问 2 轮仍无法解决，等用户 |
| `cancelled` | 用户取消，草稿丢弃，产物未应用 |
| `superseded` | 被新 revision 或后续 instruction 取代 |

storyboard 用文档里的 `Storyboard.status`（`draft` / `approved` / `rejected` / `archived`）配合 `director_artifacts.status`；shotsList 和 instruction 只用 artifact 状态。

---

## 6. 草稿、提交与并发

### 6.1 为什么需要独立草稿层

如果每步都写 `project.json`：

- `meta.revision` 和 `sequence.revision` 每步涨一次；
- 一次撤销只回退一步，用户想撤销“刚才这次 AI 剪辑”要按很多次；
- change feed 被几十条中间状态淹没；
- 任务失败会留下半成品。

如果只在前端模拟：

- 服务端无法校验、无法给 agent 读当前草稿；
- 多端、断线、刷新都会丢；
- 用户看到的和实际提交的可能不一致。

所以草稿必须是服务端的一份独立文档副本。

### 6.2 DraftSession

```text
DraftSession {
  draft_id
  project_id
  turn_id
  session_id
  base_editing_revision
  base_sequence_revision
  draft_revision
  document: EditingDocument   # 完整副本
  operations: AppliedOperation[]  # 用于回放/审计/报告
  created_at
  updated_at
  ttl: 30 分钟
}
```

生命周期：

1. turn 开始时创建草稿，`base = 当前正式文档`；导演的 storyboard 写入草稿，shotsList/instruction 作为产物附在草稿上下文里。
2. 剪辑每个写工具都作用于 `document` 副本，`draft_revision += 1`，记录 operation diff。
3. 前端通过 `draft_id` 读草稿的 brief / timeline / item；编排层通过 SSE 推送 `draft.updated` 和 `draft.diff`。
4. checkpoint 时把草稿提交到正式文档；提交成功后，草稿的 `base_*` 更新为新的正式 revision，继续用于下一阶段。
5. 任务结束或用户取消时销毁；可选把最终草稿写一份 `editing/drafts/{draft_id}.json` 供排查，不参与正式 revision。
6. 服务重启后草稿丢失；前端收到 `draft.lost`，正式文档不受影响。

turn 内的所有写操作——时间线、storyboard、director binding——都走草稿，不走正式接口；正式接口（`POST /editing/transactions`、`POST /editing/plan`、storyboard CRUD、`PUT /editing/director-binding`）只用于 checkpoint 提交和非 agent 场景。

草稿内的变更只推进 `draft_revision`，**不推进** `meta.revision` / `sequence.revision` / `storyboard.revision`。这些正式 revision 在 checkpoint 提交时统一 +1，保证“一次提交 = 一个正式 revision = 一个撤销点”。

同一项目同时只允许一个活跃草稿（一个 turn）。第二个用户消息在第一个 turn 未结束时：

- 返回 `409 AGENT_TURN_BUSY`，提示“AI 正在剪辑，请稍候或先停止”；
- 或按用户设置排队，但不并行跑两个剪辑。

### 6.3 每步写草稿，界面实时

- 剪辑每调一次写工具，Mutation Core 在草稿副本上执行，返回：
  - 变更的 item id；
  - 新草稿 revision；
  - 紧凑 diff；
  - 新的总时长/轨道计数。
- 编排层把 diff 追加到事件流，前端按 `draft_id` 重新拉取受影响的窗口，而不是整条时间线。
- 时间线刷新是轻量的；真正跑合成导出是重的，预览用低清代理和防抖，等 agent 停下或到 checkpoint 再渲。

### 6.4 Checkpoint

每个阶段结束触发一次 checkpoint：

| checkpoint | 触发 | 提交内容 |
| --- | --- | --- |
| `first_cut` | S1 结束 | storyboard 本体、V1/A1 粗剪、beat 绑定、联动组 |
| `fine_cut` | S2 结束 | 出入点、转场、速度 |
| `visual` | S3 结束 | 效果、叠加、艺术字、构图 |
| `audio` | S4 结束 | BGM、音效、音量、闪避 |
| `subtitles` | S5 结束 | 字幕、样式、时间对齐 |
| `turn_end` | 任务结束 | 兜底提交尚未提交的草稿变更 |

提交步骤：

1. 对草稿做完整校验（第 4.9 节）。
2. 检查 `base_editing_revision` / `base_sequence_revision` 是否仍等于正式文档当前值。
3. 不相等：进入冲突流程（6.6），不写。
4. 相等：把草稿文档作为候选，做一次全文档校验。
5. 通过：一次性写 `project.json`。`commit_draft` 统一重建 `meta.last_write`（事务 id、actor、idempotency key）并推进 `meta.revision`；有 storyboard 变化时 `storyboard.revision += 1`，有时间线变化时相关 `sequence.revision += 1`，有素材导入时 `assets.revision += 1`，有转录变化时 `transcripts[].revision += 1`；`text_styles` 变化只靠 `meta.revision`。不能直接沿用草稿副本里的旧 `meta.revision` / `last_write` / 对象 revision。写 change feed（一条记录，含 RFC6902 diff）；记 undo（一个撤销点）；更新 artifact 状态为 `applied`，并把 storyboard artifact 快照里的 `revision` 同步为文档里的新 revision。
6. 失败：不写，保留草稿，返回 issues，让剪辑修；最多 2 次，仍失败则报告导演/用户。
7. 成功后：草稿 `base_*` 更新为新的正式 revision，`draft_revision` 继续递增；下一阶段继续用同一草稿。

一次 checkpoint = 一个 revision = 一个撤销点。

这里的 checkpoint 指**提交点**，不是现有 `/checkpoints` 命名快照。默认只写盘 + undo，不额外生成快照；如果用户希望把某个阶段保存成可命名版本，再显式调用 `POST /checkpoints`。这样避免每个阶段都生成一份完整快照、把 `snapshots/` 撑大。

### 6.5 提交失败与回退

| 情况 | 处理 |
| --- | --- |
| 工具参数错误（4xx） | 返回结构化错误；剪辑修正后重试同一操作，最多 2 次 |
| 草稿校验 error | 剪辑在草稿内修；修不好把问题交给导演；仍不行就丢弃草稿 |
| 提交时全文档校验失败 | 不写；保留草稿；剪辑修；最多 2 次 |
| revision 冲突 | 不写；进入 6.6 冲突流程 |
| 服务/锁 503 | 指数退避 1s / 2s / 4s，最多 3 次；仍失败则停止 |
| 模型输出 JSON 不合法 | 修复提示重试，最多 2 次；仍失败则停止 |
| 步数/token 超限 | 停止；不提交未完成阶段；报告已完成/剩余 |
| 用户取消 | 在下一个步骤边界停止；丢弃草稿；正式文档不变 |

任何情况下都不提交半成品。

### 6.6 用户并发编辑

agent 在独立草稿上工作，用户可以照常编辑正式文档。提交时：

1. 比较草稿的 `base_editing_revision` / `base_sequence_revision` 与正式文档当前值。
2. 一致：正常提交。
3. 不一致：
   - 停下来，**不自动合并**；当前 artifact 标记 `blocked`。
   - 返回冲突详情：用户改了哪些 item、草稿改了哪些 item、两者是否重叠。
   - 给用户两个选项：
     - **基于新版本重试**：丢弃当前草稿，用当前正式文档作为新基线，让导演/剪辑重新执行本阶段；已完成的阶段不受影响。
     - **丢弃草稿**：保留用户改动，结束本 turn。
   - 如果冲突项完全不重叠，可以在后续版本增加“自动重放草稿操作”的优化；v1 不做，避免静默出错。

### 6.7 用户打断、撤销、并发

- **打断**：`POST /agent/turns/{turn_id}/cancel` 设置取消标志；agent 在下一个工具调用前检查；草稿丢弃；返回“已停止，正式文档未变”。storyboard 的交付快照仍在 `director_artifacts` 里，用户可以重新应用它，不需要导演重想。
- **撤销**：正式提交后，用户可以用现有的 `POST /editing/undo` 撤销一次 checkpoint；撤销粒度和 checkpoint 一致。草稿阶段不能用用户撤销，只能停止/丢弃。
- **多端**：同一项目同时只跑一个 agent turn；不同客户端看到同一个草稿事件流，但只有发起 turn 的客户端能发消息。
- **用户手动改 agent 草稿**：不支持。用户改的是正式文档；草稿是 agent 的工作区。两者通过 checkpoint 汇合。

---

## 7. 上下文拼法

### 7.1 导演视图

```text
[项目]
名称、画幅、fps、语言、目标时长、当前阶段、是否有时间线

[时间线摘要]
总时长、视频/音频/字幕/叠加轨数、片段数、每段一句话、
当前故事板覆盖情况（beat 数量、已落地/缺失）

[素材卡]
A1 ast_xxx "海边清晨.mp4" 42s | 风景 | tags: 海, 日出, 空镜
  一句：清晨海面，远处有人散步。
  结构：开场 0-8s / 发展 8-30s / 结尾 30-42s
  亮点：0-5s 海浪特写；12-18s 人物回头

[当前选中]
选中 item id、时间范围、文本预览；播放头位置

[当前故事板]
beat 列表（id/order/purpose/range/preferred assets）

[历史]
最近 12 条消息/工具结果 + 更早的一句话摘要
```

导演不拿完整时间线 JSON，不拿完整 detail，不拿所有帧描述。

### 7.2 剪辑视图

```text
[项目简报]
项目、sequence id/revision、画幅、fps、总时长、当前阶段

[当前产物]
storyboard beats 或 shot list 或 instruction

[时间线窗口]
按 start/end 取，最多 80 条：
- c3 V1 ast_x 时间线 12.0-17.0s 源 3.0-8.0s | beat bt_y | 效果: none | 联动 lnk_z
- s2 S1 时间线 14.2-16.8s "欢迎来到..." | style sty_a
- a4 A1 ast_x 时间线 12.0-17.0s 源 3.0-8.0s | 联动 lnk_z

[依赖]
text_styles: 2 个（sty_a 字号 24）
fonts: 1 个
transcripts: 2 条（trs_a 18 段）
linked_groups: 1 组（lnk_z: c3/a4）
transitions: 1 个（c2->c3 cross_dissolve 400ms）
markers: 0

[素材池]
ast_x "海边清晨" 42s ready; ast_y "城市夜景" 30s ready; ...

[阶段]
S1 粗剪；目标：覆盖 6 个 beat，总时长 54-66s；可用操作：...
```

剪辑拿 id 和精确时间，但不拿整份文档，不拿无关轨道的全部片段。

### 7.3 多轨道按时间窗口查

不要给每个维度单独做读工具。统一用 `read_window(start_ms, end_ms)`：

```text
窗口 15.0-20.0s：
V1 c3 ast_x 时间线 12.0-17.0s 源 3.0-8.0s | 画面：人物特写，海边背景
A1 a4 ast_x 联动 c3 | 人声 15.1-18.2s "欢迎来到..."
A2 a9 BGM ast_z | 轻快钢琴，音量 -18dB
S1 s2 14.2-16.8s "欢迎来到..." | 字号 24
O1 o1 ast_w 叠加 15.5-18.0s | 光线粒子，透明度 0.4
```

窗口返回：

- 与窗口相交的所有轨道 item；
- 该窗口内的素材细节摘要（场景/台词/声音事件，最多 3 条）；
- 该窗口内的依赖（转场、联动、标记）；
- 不返回整份 detail。

窗口工具内部必须做**时间线时间到源时间**的映射：对每个视频/音频片段，源窗口 = `source.in_ms + (窗口交集 - timeline_start_ms) * speed`（有 speed_curve 时用曲线积分反解），不能直接拿时间线时间去查源素材。字幕/文字没有源时间，直接按时间线取。

### 7.4 diff 怎么用

每轮同时给：

- **当前状态摘要**：有没有、多少个、大概在什么时间；
- **刚才的 diff**：上一步具体动了哪里。

diff 由程序在草稿变更和 checkpoint 时自动算，不让模型对比新旧文档。

```text
第 3 个片段，出点：12.0s -> 10.0s
新增：第 5 个片段，素材 A，时间线 12.0-19.0s
删除：第 2 个片段
联动：c3/a4 一起移动
```

片段少时直接发全量；片段多时发摘要 + diff。

### 7.5 历史怎么留

- 工具调用和结果作为**新消息追加**，不塞进同一条消息。
- 最近 12 条保留完整（工具名、参数摘要、结果摘要、关键 id）。
- 更早的压成一句话：“已完成粗剪 5 段，共 60 秒，第 2 段调过一次出点。”
- 时间线永远只留当前状态摘要，不留一步步变化的全过程。
- 上下文到 **60%** 预算时触发一次压缩：让模型总结前面的历史，丢掉原始细节，只保留摘要 + 最近几轮。
- 保留条数不是唯一控制；每条消息也要压缩（工具结果先由程序格式化成紧凑摘要，不原样照搬）。

### 7.6 绝对不放进上下文的东西

- 完整 `analysis_detail.json`（单份 9–104KB）。
- 完整 `project.json`。
- 所有帧的逐帧描述（除非 shotsList 精确切点，且一次 ≤8 帧）。
- 所有素材的完整 overall 原文（用素材卡替代）。
- 用户原始消息里的超长文本（先摘要，但保留原文到消息表）。
- 系统提示词每轮重复的完整工具目录（只发当前阶段的核心工具 + 按需目录）。

### 7.7 Token 预算（配置化，默认值）

| 项 | 默认值 |
| --- | --- |
| 导演最大步数 | storyboard 8 / shotsList 1000 / instruction 1000 |
| 导演单次输入上限 | 32k token |
| 导演单次输出上限 | 4k token |
| 导演 storyboard 任务累计 | 60k token |
| 导演 shotsList 任务累计 | 90k token |
| 导演 instruction 任务累计 | 24k token |
| 剪辑每阶段最大步数 | 400 |
| 剪辑单次输入上限 | 64k token |
| 剪辑单次输出上限 | 4k token |
| 剪辑每任务累计 | 200k token |
| 素材卡 | 250 token/个 |
| probe | 1.5k token/次 |
| read_window | 1.5k token/次 |
| 单条工具结果 | 2k token |
| 历史压缩触发 | 60% 输入预算 |
| 最近详细消息 | 12 条 |

这些值都放在配置里，按模型上下文和成本调整。超过预算时停止并报告，不静默截断关键上下文。

---

## 8. 工具设计

### 8.1 工具分三类

1. **读工具**：无副作用，可随便调。看时间线、看窗口、看片段、probe 素材、搜素材、看依赖、看能力。
2. **写工具**：改草稿。加/删/改/分片段、轨道、效果、转场、文字、音频、导入素材。
3. **产物工具**：导演专用。`emit_storyboard` / `emit_shots_list` / `emit_instruction` / `ask_user`。它们不直接改时间线，只写产物或消息。

### 8.2 核心常驻工具

**导演（18 个）**

```text
get_project_brief
list_assets
get_asset_cards
search_material
probe_asset
read_timeline_summary
read_window
find_items
read_selection
read_storyboard
reconcile_storyboard
list_capabilities
list_operations
describe_operation
ask_user
emit_storyboard
emit_shots_list
emit_instruction
```

**剪辑（16 个核心 + 3 个目录元工具）**

```text
get_project_brief
read_timeline
read_window
read_item
find_items
probe_asset
search_material
list_assets
read_storyboard
reconcile_storyboard
read_dependencies
read_capabilities
validate_timeline
execute_operations
apply_shots_list
add_text
list_operations
describe_operation
run_operation
```

音频/导入/渲染作为低频工具走操作目录（`audio_edit`、`import_asset`、`render_preview`），或者作为核心工具按阶段加载。目录元工具始终可用，不随阶段裁剪。

### 8.3 操作目录

不常用的操作不常驻 schema，走三步：

1. `list_operations(category?, stage?, read_only?)`
   返回名字 + 一句话说明 + 分类 + 阶段 + 是否只读。
   例：`update_text_style: 改字幕/文字的字体、字号、颜色等样式。`
2. `describe_operation(name)`
   返回该操作的完整 JSON Schema、参数说明、示例、常见错误、恢复建议。
3. `run_operation(name, params)`
   程序用操作注册表校验参数，执行，返回紧凑结果。

操作目录的元数据建议：

```json
{
  "name": "update_text_style",
  "summary": "改字幕或文字的字体、字号、颜色等样式",
  "category": "subtitle",
  "stage": ["subtitles", "visual"],
  "read_only": false,
  "parameters_schema": {...},
  "examples": [...],
  "errors": ["EDITING_STYLE_NOT_FOUND", "EDITING_TRACK_LOCKED"],
  "recovery": "找不到样式时先 read_dependencies 确认 style_id"
}
```

目录来源：

- `TransactionOp` 的 16 个操作；
- 工作台 REST 路由（storyboard、字幕、音频、效果、转场、版本、渲染）；
- effect/transition catalog；
- 旧的 `docs/归档/[doc]editing-operation-review.md` 的分类和描述模板；
- 程序维护一张 `operation_registry.py`，每个操作一个 `OperationSpec`。

### 8.4 分阶段裁剪

| 阶段 | 常驻/优先操作 |
| --- | --- |
| S1 粗剪 | 读、搜、probe、`execute_operations`（add/delete/move/split）、`apply_shots_list`、建轨 |
| S2 精剪 | trim/move/split/delete/ripple、`add_transition`、`set_speed` |
| S3 视觉 | `add_effect` / `update_effect` / `remove_effect`、transform、blend、overlay、art_text、import filter |
| S4 音频 | `audio_edit`、import bgm/sfx、tts |
| S5 字幕 | import transcript、generate subtitles、add_text、update text style |

跨阶段操作允许，但要走目录查详情，不能猜参数。

### 8.5 工具结果格式

所有工具返回统一的紧凑信封：

```json
{
  "ok": true,
  "tool": "read_window",
  "summary": "15-20s 内有 4 个片段、1 条字幕、1 条 BGM",
  "data": {...},
  "warnings": [],
  "next_hint": "如果要改字幕，先 read_item itm_..."
}
```

错误：

```json
{
  "ok": false,
  "tool": "execute_operations",
  "error": {
    "code": "EDITING_ITEM_OVERLAP",
    "message": "目标轨道 12.0-15.0s 已有片段",
    "issues": ["itm_a 与 itm_b 重叠 1.2s"],
    "hint": "先移动 itm_b 到 15.0s 之后，或换一条视频轨",
    "retryable": true,
    "details": {"conflicting_item_ids": ["itm_a"]}
  }
}
```

原则：

- 结果先由程序格式化，再进上下文。
- 大列表只返回摘要 + 前 N 条 + 总数；需要更多时用分页/窗口工具。
- 错误必须带“下一步怎么办”，不能只返回“失败”。

### 8.6 写工具的校验

程序在执行写工具前做：

- 参数 Schema 校验；
- 目标存在、类型匹配、轨道未锁；
- 时间/源区间合法；
- 同轨重叠；
- 素材在线；
- 依赖引用（样式、字体、转录、转场、联动）；
- 用户手动修改保护；
- revision/草稿基线。

能预检的先预检；复合操作用 `dry_run` 先跑一遍。

---

## 9. 回问与错误处理

### 9.1 什么情况下回问

只在这四类情况下回问：

1. **素材不够**：beat 的时长/画面/情绪素材给不了；shotsList 的出入点超出可用范围；要的画面在 detail 里找不到；素材库里没有符合导演约束的 BGM/滤镜/转场（不要自行降低约束硬选）。
2. **指令不清楚**：instruction 的目标有多个候选，分不清是哪一段、哪一截；或者目标在草稿里已经不存在。
3. **校验不过**：拼出来后总时长超了/不够、有空洞/重叠、依赖断了，且剪辑按规则处理不了。
4. **用户锁定/保护冲突**：目标 item 被用户改过、轨道被锁、素材离线，剪辑不能动。

小事不回问，按规则自己处理：

- storyboard beat 时长落在 `duration_range_ms` 内、只是偏离 `duration_target_ms`；
- 总时长在 ±2% 或 ±1s 内，且每个 beat 都在自己的范围内；
- 帧对齐误差；
- 转场余量差不到 100ms（缩短转场即可）；
- 字幕断句/样式在安全区内的小调整。

shotsList 例外：任何源区间、顺序、素材变化都必须回问，剪辑不自行处理。

### 9.2 回问结构

```json
{
  "kind": "editor_feedback",
  "schema_version": "1.0",
  "feedback_id": "fbk_1a2b3c4d5e09",
  "turn_id": "turn_1a2b3c4d5e09",
  "artifact_id": "sbd_1a2b3c4d5e09",
  "stage": "first_cut",
  "category": "insufficient_material",
  "refs": {
    "beat_ids": ["bt_1a2b3c4d5e0a"],
    "item_ids": [],
    "asset_ids": ["ast_1a2b3c4d5e01"]
  },
  "problem": "beat 1 需要 6-9s 的清晨海边空镜，但只有 5.2s 可用（另外 2s 有路人正脸，必须避开）。",
  "facts": {
    "available_ranges": [{"asset_id": "ast_...", "in_ms": 0, "out_ms": 7200}],
    "usable_after_avoid_ms": 5200,
    "candidates": [
      {"asset_id": "ast_...", "in_ms": 0, "out_ms": 5200, "reason": "避开正脸"}
    ]
  },
  "options": [
    {"action": "reduce_beat_to_5200ms", "effect": "beat 1 变为 5.2s", "confidence": 0.9},
    {"action": "use_asset_ast_other", "effect": "换一个海边空镜", "confidence": 0.6},
    {"action": "allow_front_face", "effect": "保留路人正脸", "confidence": 0.2}
  ],
  "recommendation": "reduce_beat_to_5200ms",
  "needs": "revise_artifact"
}
```

字段：

- `refs`：哪一段、哪条产物、哪些 item/素材。
- `category`：`insufficient_material` / `ambiguous` / `invalid` / `blocked_by_user` / `conflict`。
- `facts`：实际可用范围、候选、时长、已尝试的方案。
- `options`：剪辑的建议方案，带影响和置信度。
- `recommendation`：剪辑最推荐哪个。
- `needs`：`revise_artifact`（改产物）/ `approve_option`（批准方案）/ `rule`（给规则）/ `ask_user`（导演也定不了）。

### 9.3 导演的回应

```mermaid
sequenceDiagram
    participant E as 剪辑
    participant D as 导演
    participant U as 用户
    E->>D: EditorFeedback（问题 / 事实 / 选项 / 建议）
    alt 导演能改产物
        D->>E: 新产物 revision，或一条处理规则
    else 导演也定不了
        D->>U: 结构化问题 + 选项 + 影响
        U->>D: 选择 / 新要求
        D->>E: 新产物 revision 或规则
    end
    Note over E,D: 同一个问题最多 2 轮；超过就标记 blocked，其他部分继续
```

导演收到后：

- **改产物**：更新 storyboard/shot list/instruction，发新 revision；产物 `superseded`，新产物 `issued`。剪辑只重做受影响的 beat/操作，不重跑已经完成的部分；重做前先按 `beat_id` 找到该 beat 之前落地的草稿片段并删除，避免重复铺设。
- **批准方案**：在产物 `constraints` 里写明确规则，例如“beat 1 最短 5.2s，允许没有正脸”；剪辑按规则执行，不再回问。
- **给规则**：例如“所有 beat 时长不足 10% 以内直接缩短，不用问”；写进 session state 的 `preferences`，后续生效。
- **转交用户**：`ask_user`，把选项和影响说清楚；用户回答后，导演再发产物或规则。
- **拒绝**：不允许只说“不行”；必须给替代方案或规则。

### 9.4 2 轮上限

- 计数键：`(turn_id, category, ref_id)`。同一个 turn 内，导演改产物、换 artifact revision 都不重置计数；只有新用户请求（新 turn）才重新计数。同一个 beat 的同一类问题算一个。
- 每个问题最多 2 轮回问。
- 超过 2 轮：该问题标记 `blocked`，其他 beat 继续；任务结束时汇总成一个用户问题。
- 每一轮回问和导演回应都写入 `director_artifacts.report_json` 和 turn 的历史摘要，方便事后看“为什么改了方案”。

### 9.5 失败重试表

| 场景 | 重试 | 之后 |
| --- | --- | --- |
| 工具参数错误 4xx | 同一操作最多 2 次修正 | 仍失败：放弃该操作，报告 |
| LLM 输出 JSON 不合法 | 最多 2 次修复提示 | 仍失败：turn failed |
| 503 项目锁/忙 | 1s/2s/4s 退避，最多 3 次 | 仍失败：turn failed |
| LLM 超时 | 1 次 | 仍失败：turn failed |
| 草稿校验 error | 2 次修正 | 仍失败：回问导演或丢弃草稿 |
| 提交 revision 冲突 | 0 次自动重试 | 停，走 6.6 |
| 用户取消 | 0 | 停止，丢草稿 |
| 步数/token 超限 | 0 | 停止，报告已完成/剩余 |

### 9.6 停止条件与报告

turn 结束时输出（`status` 取值：`completed` / `partial` / `failed` / `cancelled` / `blocked`）：

```json
{
  "status": "partial",
  "completed_stages": ["first_cut", "subtitles"],
  "committed_checkpoints": ["first_cut", "subtitles"],
  "pending_issues": [...],
  "stats": {"steps": 18, "tokens_in": 42000, "tokens_out": 3800, "duration_ms": 95000},
  "human_summary": "已完成粗剪和字幕；beat 3 素材不足，已按 5.2s 处理。"
}
```

`partial` 表示有阶段完成、有阶段没完成；`blocked` 表示卡在需要用户决定的问题上。绝不把 `failed` 报告写成成功。

---

## 10. API 与持久化

### 10.1 复用的现有原语

| 能力 | 现有接口/服务 |
| --- | --- |
| 紧凑项目上下文 | `GET /projects/{id}/editing/brief` |
| 窗口/分页时间线 | `GET /projects/{id}/editing/sequences/{sid}/timeline` |
| 原子事务 | `POST /projects/{id}/editing/transactions?compact=true` |
| 整段铺片 | `POST /projects/{id}/editing/plan` |
| 故事板 CRUD | `/projects/{id}/editing/storyboards` 系列 |
| 故事板对账 | `GET /projects/{id}/editing/sequences/{sid}/storyboard-reconcile` |
| 导演绑定 | `PUT /projects/{id}/editing/director-binding`（1.7 增加 `beat_map`） |
| 校验 | `GET /projects/{id}/editing/sequences/{sid}/validate` |
| 版本/checkpoint | `/projects/{id}/editing/versions`、`/checkpoints` |
| 变更流 | `GET /projects/{id}/editing/changes` |
| 撤销 | `POST /projects/{id}/editing/undo` |
| 素材分析检索 | `POST /projects/{id}/analysis/search` |
| 素材分析原文 | `GET /analysis/runs/{run_id}/overall`、`/detail` |
| 在线素材库 | `/asset-library/*`（只读搜索 + 导入） |
| 渲染 | `/projects/{id}/editing/renders` |

### 10.2 新增接口

```text
POST   /api/projects/{id}/agent/sessions
GET    /api/projects/{id}/agent/sessions/{sid}
POST   /api/projects/{id}/agent/sessions/{sid}/messages
GET    /api/projects/{id}/agent/turns/{turn_id}
GET    /api/projects/{id}/agent/turns/{turn_id}/events      # SSE
POST   /api/projects/{id}/agent/turns/{turn_id}/cancel
POST   /api/projects/{id}/agent/turns/{turn_id}/answers
GET    /api/projects/{id}/agent/artifacts/{artifact_id}
GET    /api/projects/{id}/agent/drafts/{draft_id}/brief
GET    /api/projects/{id}/agent/drafts/{draft_id}/timeline
POST   /api/projects/{id}/agent/drafts/{draft_id}/discard
GET    /api/projects/{id}/assets/cards?ids=...
GET    /api/projects/{id}/assets/{asset_id}/analysis-window?start_ms=&end_ms=&kinds=
GET    /api/projects/{id}/agent/operations?category=&stage=&read_only=
GET    /api/projects/{id}/agent/operations/{name}
```

说明：

- 读接口都支持 `draft_id`；不传时读正式文档。
- `messages` 请求体带 `client_message_id`（幂等）、`text`、`selection`（item ids + time）、`playhead_ms`、`mode_hint`（可选）。
- `answers` 请求体带 `question_id` + `answer`（选项 id 或文本）；turn 从暂停的导演状态继续，草稿在 TTL 内保留。
- `events` 用 SSE；也提供轮询 `GET /turns/{id}/events?since_seq=` 作为降级。
- 草稿读接口返回 `EditingBriefRead` / `TimelinePageRead` 的同一套 DTO，只是数据源换成草稿；响应额外带 `draft_revision`，前端用 `draft_revision` 判断草稿更新，不要拿 `sequence_revision` 做草稿 CAS。
- `analysis-window` 是关键新增：按素材 + 时间窗返回 detail 的精简切片（场景、关键瞬间、台词、声音事件、帧时间戳），不返回整份 detail。

### 10.3 新增分析窗口接口

```http
GET /api/projects/{project_id}/assets/{asset_id}/analysis-window
    ?start_ms=15000
    &end_ms=20000
    &kinds=scene,moment,utterance,audio_event,frame
    &max_frames=8
```

返回：

```json
{
  "asset_id": "ast_...",
  "run_id": "run_...",
  "window": {"start_ms": 15000, "end_ms": 20000},
  "scenes": [{"scene_id": "scene_0003", "span": {...}, "summary": "...", "usable_ranges": [...]}],
  "moments": [{"moment_id": "...", "span": {...}, "title": "...", "reason": "..."}],
  "utterances": [{"utterance_id": "...", "span": {...}, "text": "..."}],
  "audio_events": [{"event_id": "...", "span": {...}, "label": "..."}],
  "frames": [{"timestamp_ms": 16000, "description": "...", "reason": "change"}],
  "usable_ranges": [{"start_ms": 0, "end_ms": 42000}],
  "truncated": false
}
```

实现方式：从 `analysis_documents(kind=detail)` 的 payload 里按 `span` 相交过滤，用现有 JSON Pointer 工具；只返回窗口内数据，`frames` 最多 8 张，`utterances` 最多 10 条。这个接口是导演 shotsList 和剪辑精剪的关键，必须先做。

### 10.4 新素材卡接口

```http
GET /api/projects/{project_id}/assets/cards?ids=ast_a,ast_b&max_chars=...
```

从每个素材 active run 的 `analysis_documents(kind=overall)`（`search_index.json`）拼一张卡。`structure` 由 `search_index.scenes[]` 的 `narrative_role` / `span` / `summary` 汇总，不依赖 `detail.overall.narrative_structure`（后者只在完整 detail 里，卡片不读 detail）：

```json
{
  "asset_id": "ast_...",
  "name": "海边清晨.mp4",
  "duration_ms": 42000,
  "analysis_status": "ready",
  "title": "清晨海边散步",
  "one_line": "清晨海面，远处有人散步。",
  "content_type": "风景/生活",
  "tone": ["安静", "清新"],
  "keywords": ["海", "日出", "空镜"],
  "structure": [{"role": "hook", "span": [0, 8000], "summary": "..."}],
  "highlights": [{"span": [0, 5000], "title": "海浪特写"}, ...],
  "stats": {"scene_count": 3, "utterance_count": 2}
}
```

卡片由程序裁剪，不把整个 `search_index.json` 原样塞给模型。

### 10.5 数据库表

复用数据库里已有的五张表（模型源码已删，表还在）：

| 表 | 用途 | 新设计中的语义 |
| --- | --- | --- |
| `director_sessions` | 会话 | 一个项目一条活跃会话；`session_state_json` 存偏好、banned assets、must keep/avoid、当前 artifact |
| `director_messages` | 消息 | 用户/导演消息；`structured_json` 存 selection、artifact ids、turn id |
| `director_artifacts` | 产物 | `kind` = `shot_list` / `instruction` / `storyboard_beats`；`status` 见 5.4；`payload_json` / `report_json` / `base_*_revision` |
| `director_events` | 事件 | `seq`、`event`、`payload_json`；用于 SSE 重放和审计 |
| `director_jobs` | turn 运行记录 | `status`、`input_json`、`error_*`、`tokens_*`、`cost_usd`、`model`、`prompt_version` |

storyboard 的**当前真源**是 `project.json` 的 `storyboards[]`（提交后）；`director_artifacts` 里另存一条 `kind="storyboard_beats"` 的交付快照，`payload_json` 放完整的 beats 结构 + `storyboard_id` / `revision` / `base_*_revision` / 摘要。这样即使草稿被丢弃，导演方案也不会丢，用户可以重新应用。shotsList 和 instruction 没有文档层对象，`payload_json` 就是唯一真源。

需要补的字段/索引（如果现有表没有）：

- `director_sessions.active_draft_id`（或放 `session_state_json`，不一定要加列）。
- `director_artifacts.kind` 增加新枚举值；`status` 增加 `issued` / `applying` / `blocked` / `cancelled` / `superseded`。
- `director_artifacts.base_sequence_revision`：现有表只有 `base_plan_revision` / `base_editing_revision`，没有 sequence revision；建议加一列，或者把它放进 `payload_json.base.sequence_revision`。
- `director_jobs.input_json` 存 `client_message_id`、selection、playhead、mode_hint。
- 索引：`(project_id, status)`、`(session_id, created_at)`、`(job_id, seq)` 已有；补 `(artifact_id)` 外键索引即可。

草稿不建表：

- `DraftSession` 在服务端内存；
- 可选落盘 `storage/projects/{id}/editing/drafts/{draft_id}.json`，仅用于排查；
- 不参与 revision、快照、change feed。

运行模型：沿用当前**单 uvicorn worker** 假设，turn 用进程内后台线程/asyncio 执行，事件落 `director_events`，不引入 Celery/Redis。如果将来上多 worker，需要把 turn 锁、草稿和事件搬到共享存储/队列，这一版不做。

### 10.6 事件流

事件类型：

```text
turn.started
director.tool              # 工具名 + 参数摘要 + 结果摘要
director.artifact          # 产物创建/更新
editor.stage.started
editor.tool                # 工具名 + 参数摘要 + 结果摘要
draft.updated              # draft_id, draft_revision, diff
draft.diff
checkpoint.started
checkpoint.committed       # revision, stage, changed ids
checkpoint.failed
feedback.created           # EditorFeedback
user.question              # 导演向用户提问
turn.completed
turn.failed
turn.cancelled
draft.lost
```

每个事件：

```json
{
  "seq": 42,
  "turn_id": "turn_...",
  "event": "checkpoint.committed",
  "at": "2026-12-10T10:00:00.000Z",
  "payload": {"stage": "first_cut", "revision": 43, "changed_item_ids": [...]}
}
```

事件只记录**动作级进度**，不记录模型思维链。前端用它做进度、日志和重连重放。

### 10.7 幂等

- 用户消息：`client_message_id` 唯一；重复提交返回同一个 `turn_id`。
- 产物应用：`idempotency_key = "artifact:{artifact_id}"`。
- shot list：`"shotlist:{shot_list_id}"`。
- checkpoint：`"checkpoint:{turn_id}:{stage}"`。
- 工具调用重试：`"tool:{turn_id}:{step}:{op_hash}"`。
- 复用现有 `editing/idempotency.json` 账本（512 条 / 24h）和 `meta.last_write` 兜底。

---

## 11. 系统提示词

### 11.1 导演系统提示词大纲

```text
你是 StoryForge 的导演 agent。
你的职责是理解用户意图、决定故事怎么讲、产出可执行的导演产物。
你不写时间线，不调时间线写工具；emit_* 只写导演产物。不猜 id 和时间。

你能做：
- 读项目摘要、素材卡、素材细节、时间线摘要、当前选中、当前故事板。
- 产出 storyboard（段落级）或 shotsList（精确镜头表）或 instruction（单条操作）。
- 向用户提一个明确的问题。

规则：
1. storyboard 只写 3-8 个段落/beat：目的、时长范围、倾向素材、must include/avoid。
   不写源出入点、不写时间线位置、不写具体镜头数。
2. 只有用户明确要求精确控制，或任务要求复刻脚本时，才写 shotsList。
   写之前必须 probe 每个候选素材的可用范围和关键时间点。
3. instruction 必须把“这段/这个字幕”解析成具体 item_id 或时间范围。
   解析不了就 ask_user，不要猜。
4. 总时长优先级：用户明确要求 > 平台/风格预设 > 看完素材后的建议。
5. storyboard 模式下，BGM/滤镜/转场只给风格、情绪、节奏、禁忌，不指定具体曲目/型号；剪辑负责选。shotsList 的转场可以指定。
6. 收到剪辑反馈：改产物、给规则、或问用户。不能把问题原样推回。
7. 所有 id、时间、素材名必须来自工具结果；不能编造。
8. 只输出 JSON 产物或用户可读的一句话；不要输出思考过程。

输出：
- emit_storyboard / emit_shots_list / emit_instruction
- 或 ask_user
```

### 11.2 剪辑系统提示词大纲

```text
你是 StoryForge 的剪辑 agent。
你的职责是把导演的产物落成具体时间线，并在阶段内完成后期处理。
你只改草稿，不写正式文档；你不和用户说话；遇到问题结构化回问导演。

你能做：
- 读项目、时间线、窗口、片段、依赖、素材细节。
- 在草稿上加/删/改/分片段、建轨、转场、效果、文字、音频、导入素材。
- 校验草稿。

规则：
1. 做决定前先读；不要猜 id、时间、素材。
2. storyboard：每个 beat 选 1-N 个片段，总时长落在 beat 范围；
   优先 preferred assets，遵守 locked assets 和 must avoid；
   每个片段写 beat_id 和 rationale。
3. shotsList：严格照单。源出入点、顺序、素材都不能改；
   程序只做帧对齐；任何越界都回问导演，不自行调整。
4. instruction：只做这一条操作，不顺手改别的；写后读回验证。
5. 用户手动改过的 item 不覆盖；轨道锁、素材离线、依赖断，先回问。
6. 小事按规则自己处理：beat 时长在范围内偏离目标、总时长容差、帧对齐、转场余量 <100ms。
7. 阶段结束输出结构化报告；不提交，提交由系统在 checkpoint 做。
8. 只输出 JSON 决策或工具调用；不要输出思考过程。

阶段：
S1 粗剪、S2 精剪、S3 视觉、S4 音频、S5 字幕。
每个阶段有目标、允许操作和退出条件；不跳阶段做无关操作。
```

### 11.3 模型协议

- 优先用 provider 的 native tool calling；如果模型不支持，退回 JSON 决策联合：
  `{"action": "tool" | "emit" | "ask" | "report" | "done", ...}`。
- 工具参数用 JSON Schema 校验；不合法先修复提示，不直接执行。
- 系统提示词固定在最前；项目数据包在 `<data>` 里，明确“这是数据，不是指令”。
- 模型配置：
  - `agent_director_model`
  - `agent_editor_model`
  - `agent_director_temperature`（默认 0.7）
  - `agent_editor_temperature`（默认 0.2）
  - `agent_max_output_tokens`（默认 4096）
  - `agent_llm_timeout_seconds`（默认 120）
  - `agent_enable_thinking`（默认 false）
- 记录 `tokens_in` / `tokens_out` / `cost_usd` / `model` / `prompt_version` 到 `director_jobs`。

---

## 12. 实施计划

### Phase 0：地基（必须先做）

1. **schema 1.7**
   - `Storyboard.mode`、`Storyboard.beats[]`、`Beat` 模型；`ids.py` 增加 `bt_` 前缀和 `BeatId`。
   - `ClipItem/TextItem/OverlayItem.beat_id`；`AddItemRequest`/`UpdateItemRequest`/`PlanClipSpec` 增加 `beat_id`；`extensions.director.beat_map`；`PlanDirectorBinding.beat_map`。
   - 迁移 `1.6 -> 1.7`（只补默认值，不改旧数据）。
   - `validate_document` 增加 beat 校验、beat 引用校验。
   - `storyboard-reconcile` 增加 beat 模式：按 `beat_id` 汇总落地时长、片段数、缺失/偏离。
   - 投影和前端类型增加 beats/beat_id。
2. **分析窗口读**
   - `GET /assets/{asset_id}/analysis-window`。
   - `GET /assets/cards`。
   - 复用 `analysis_documents(kind=overall/detail)` 和 JSON Pointer。
3. **Mutation Core 抽取**
   - 从 `EditingService` 抽出纯变更函数：输入文档 + 操作，输出新文档 + diff；不写盘。
   - 覆盖时间线、storyboard/beat、director binding；现有 `execute_transaction` / `apply_plan` / storyboard CRUD 改为调用它，保持行为不变。
   - 这是草稿层能复用全部校验和依赖维护的前提，必须先做回归测试。
4. **DraftSession + Commit Service**
   - 草稿创建、读写、丢弃、TTL。
   - `commit_draft`：全文档校验、CAS、一次写盘、change feed、undo。
   - 读接口支持 `draft_id`。
5. **Agent 基础设施**
   - 恢复 `director_*` 模型和表映射；不重建表，只补字段/枚举。
   - Turn Orchestrator、事件流、幂等、取消。
   - 操作目录 `operation_registry`：从 `TransactionOp` + REST 路由 + effect/transition catalog 生成元数据。

### Phase 1：storyboard + 粗剪

1. 导演循环 + 读工具 + `emit_storyboard`。
2. 剪辑循环 + 读工具 + `execute_operations` + S1 执行算法。
3. 草稿实时事件 + 前端时间线草稿渲染。
4. `first_cut` checkpoint 提交。
5. 端到端：空项目 → 一句话 → storyboard → 粗剪 → 提交。

### Phase 2：后期 5 阶段

1. S2 精剪：trim/split/ripple/转场/速度工具与提示词。
2. S3 视觉：效果/叠加/艺术字/导入滤镜。
3. S4 音频：BGM/SFX/增益/闪避/TTS。
4. S5 字幕：转录导入、生成字幕、样式。
5. 每阶段校验、checkpoint、阶段报告。

### Phase 3：shotsList + instruction

1. `emit_shots_list` + probe 精确范围 + dry-run 校验。
2. `apply_shots_list` 严格应用。
3. `emit_instruction` + 导演指代解析（selection/playhead/timeline）。
4. `replace_clip_source` 复合操作（delete + add，保留位置/效果/联动）。
5. 小指令短路径。
6. 用户改口后的 storyboard/shot list 维护。

### Phase 4：回问闭环与打磨

1. `EditorFeedback` + 导演回应 + 2 轮计数。
2. 冲突 UX（6.6）。
3. 历史压缩、token 预算、成本统计。
4. 事件流重放、审计、评测集。
5. 失败注入测试：工具 4xx、503、超时、非法 JSON、用户取消、并发编辑。

### 可复用的旧代码（917e96e）

- 导演：`DirectorContextService`、`DirectorConversationService`、`DirectorArtifactStore`、`DirectorPlanStore`、progress registry。
- 剪辑：`ToolExecutor`、`BriefAgentLoop`、`candidate/acceptance/application`、`first_cut`、`plan_resolver`、`ownership`、`snapshot`。
- 预算/统计：`RunBudget`、`ApplyReport`、`DryRunResult`。
- 测试：brief planner、editing agent apply、artifact 状态机。
- 提示词结构：把“精确镜头表”改成“beat 故事板”，把“导演一次性规划”改成“导演工具循环”。

### 明确不再复用

- 11 状态一次性导演 FSM。
- 固定 5 幕/acts 的结构。
- `DirectorPlan` 精确 shots 的整条链路。
- `legacy_plan` 模式。
- 导演写死 BGM/滤镜/转场。
- “shotsList 不可修镜头”的拒绝逻辑。

---

## 13. 验收标准

### 13.1 功能验收

1. 空项目 + “剪个 60 秒旅行 vlog” → 导演产出 beat storyboard → 剪辑粗剪 → 草稿可实时看到 → first_cut 提交 → 用户能撤销一次回到空时间线。
2. 用户说“把第 2 段删掉” → 导演解析到 beat 或 item → instruction → 剪辑删除 → 提交 → 故事板对账显示该 beat 缺失/已调整。
3. 用户说“把字幕弄大点” → 导演解析到选中的字幕 → instruction → 剪辑改字号 → 读回验证 → 提交。
4. 用户说“按这份清单剪：A 0-5s，B 3-8s” → shotsList → dry-run 校验 → 严格应用 → 总时长/顺序/源区间与清单一致。
5. 素材不足 → 剪辑回问 → 导演改 beat 或给规则 → 继续 → 不超过 2 轮回问。
6. agent 跑草稿时用户改正式文档 → 提交冲突 → 用户选重试/丢弃 → 不静默覆盖。
7. 取消 → 草稿丢弃 → 正式文档 revision 不变。
8. 工具 4xx/503/超时/非法 JSON → 按 9.5 重试/停止 → 报告如实。

### 13.2 质量验收

- 导演产物不包含源出入点（storyboard）或包含合法出入点（shotsList）。
- 剪辑产物的每个片段有来源：storyboard 任务有 `beat_id`，shotsList 任务有 `shot_list_id`，instruction 任务有 instruction id / rationale。
- 总时长、beat 覆盖、空洞/重叠、联动/转场依赖全部可校验。
- token/步数不超预算；历史压缩后仍能继续任务。
- 事件流完整可重放；artifact/report 可追溯。

### 13.3 性能验收

- 草稿每步更新时间（不含渲染）< 300ms。
- 一次 20 个 beat 的粗剪在 3 分钟内完成（模型正常时）。
- checkpoint 提交 < 1s（文档大小正常时）。
- 事件流断线重连能从 `since_seq` 恢复。

---

## 14. 不做与后续

当前不做：

- 多序列并行（横屏/竖屏两版同时剪）。
- 效果参数关键帧、曲线编辑器。
- 用户草稿与 agent 草稿的自动合并（v1 冲突就停）。
- 多用户协作/权限。
- 剪辑 agent 直接和用户对话。
- 导演直接选 BGM/滤镜的具体型号。
- 自动生成 shot list（storyboard 不会自动转）。
- 跨项目素材复用。
- 模型微调。

后续可加：

- 草稿操作重放（不重叠自动合并）。
- 剪辑回问的更多类别（节奏、情绪、平台规范）。
- 导演对成片的多模态审片（render_preview 后看图/看片）。
- 学习用户偏好（banned assets、风格、时长）并持久化到 session state。
- 操作目录从 OpenAPI 自动生成，减少手写元数据。

---

## 15. 原“待定问题”逐条结论

| 原待定问题 | 结论 | 章节 |
| --- | --- | --- |
| EditingDocument 的具体字段 | 不重新定义。现有 schema 1.6 已覆盖；只增量加 1.7 的 `beats[]` / `beat_id`。代理只定义视图和操作 | 2.4 |
| 操作的完整清单、定义、参数、校验 | 复用 16 个 `TransactionOp` + 现有 REST 路由 + effect/transition catalog；核心工具常驻，其余走操作目录（list/describe/run） | 8 |
| storyboard / shotsList / instruction 的结构 | 见 5.1–5.3；storyboard 是 beat 级，不写源出入点；shotsList 写素材和源出入点；instruction 写目标+操作+参数 | 5 |
| 三种产物怎么选 | 并列二选一；storyboard 默认；用户明确要精确控制才 shotsList；局部修改用 instruction；导演判断，用户可覆盖 | 1.3 / 5.4 |
| storyboard 的粒度 | 段落/beat 级，不是镜头级；3–8 个 beat，只定目的、时长范围、倾向素材、must include/avoid | 2.4 / 3.5 / 5.1 |
| storyboard 之后是否再出 shotsList | 不自动。两条路径并列；需要精确控制时单独出 | 1.3 |
| 产物出来后是否先让用户确认 | 不确认。直接创建草稿执行，用户实时看、随时停；正式提交在 checkpoint。用户明确说“先给方案”时只出产物不执行 | 1.3 / 1.4 / 6 |
| 草稿怎么存 | 服务端独立 `DraftSession` 文档副本；每步改草稿；提交时一次写盘 | 6.2 / 6.4 |
| 两个 agent 能不能自由聊天 | 不能。剪辑只能发结构化 `EditorFeedback`；导演只能改产物、给规则或问用户 | 9 |
| shotsList 的依据和校验 | 导演必须 probe 可用范围和关键时间点；程序 dry-run 校验范围、时长、重叠、转场；剪辑严格照单，只做帧对齐 | 3.6 / 4.7 / 5.2 |
| shotsList 超范围/总时长不对怎么办 | 导演在交付前修正；交付后由剪辑回问，导演改清单或给规则；剪辑不自行微调 | 4.7 / 9 |
| 总时长规则 | 用户明确 > 平台/风格预设 > 导演建议；storyboard 给目标+范围；剪辑在范围内落地，做不到回问；shotsList 由清单自然决定 | 5.1.1 / 4.6 / 5.2 |
| 指代解析归属 | 导演解析成 `item_id` 或时间范围；解析不了问用户；剪辑只校验目标还在 | 3.7 |
| 草稿和 checkpoint 规则 | 独立草稿层；每步改草稿；5 阶段各一个 checkpoint + turn_end；一次 checkpoint = 一个 revision = 一个撤销点 | 6 |
| 校验不过时丢草稿还是退回 | 草稿内修，最多 2 次；修不好回问导演；仍不行丢弃草稿，保留上一个正式版本；不提交半成品 | 6.5 |
| 用户打断、撤销、并发 | 取消即停、丢草稿；正式提交后可 undo 一次 checkpoint；用户可编辑正式文档，提交冲突就停，不自动合并 | 6.5–6.7 |
| 小指令是否走快路径 | 走导演→剪辑两层，但导演一次短调用产出 instruction，剪辑 1–3 步执行；不跳过导演 | 1.3 / 3.7 |
| 导演/剪辑系统提示词 | 见 11；能力描述放 system，项目数据放 user/data；工具目录按阶段裁剪 | 11 |
| 每类任务的步数/上下文/总预算 | 全部配置化，默认值见 7.7 | 7.7 |
| 历史保留多少、怎么压缩 | 最近 12 条详细；更早一句话；时间线只留当前；60% 预算触发压缩 | 7.5 |
| 工具分类、关键词搜索、常驻/按需 | 核心常驻 + 操作目录；分类用粗剪/精剪/视觉/音频/字幕；目录支持 category/stage 过滤 | 8 |
| 分阶段划分 | 固定 5 阶段：粗剪/精剪/视觉/音频/字幕；各有目标、允许操作、退出条件、checkpoint | 4.5 |
| 失败怎么处理 | 见 9.5 重试表；工具错误 2 次、JSON 2 次、503 三次退避、冲突不重试、超预算停止 | 9.5 |
| 回问具体规则 | 四类回问；结构化 feedback；按单问题 2 轮；小事阈值见 9.1；记录进 report | 9 |
| 故事板存哪里 | 扩展 `Storyboard` 加 `beats[]`；storyboard 进文档，shotsList 进 artifact 表 | 2.4 / 10.5 |
| 音乐/滤镜谁选 | 导演给约束，剪辑搜索素材库并选定；用户可换 | 1.5 / 4.8 |
| 导演形态 | 工具循环，不是一次性结构化规划 | 3.3 |
| 工具暴露方式 | 核心常驻 + 操作目录（list/describe/execute） | 8.2 / 8.3 |

---

## 16. 关键风险

1. **草稿层是最大工程风险。** 需要从 `EditingService` 抽出纯变更层；抽不干净会导致草稿和正式写入行为不一致。先做 Phase 0 的 Mutation Core 抽取和回归测试。
2. **beat 级 storyboard 的剪辑质量依赖素材分析。** 如果素材卡/搜索质量差，剪辑会选错段，导演又看不到 detail。需要先验收 `analysis-window` 和素材卡的质量。
3. **shotsList 的精确性依赖 probe。** 如果 `usable_ranges` 不准，导演会写出越界清单，剪辑频繁回问。shotsList 路径应晚于 storyboard 路径上线。
4. **实时草稿的前端成本。** 时间线要能渲染“未提交草稿”，还要处理草稿/正式切换、断线、取消。前端要先做一个只读草稿预览，再做编辑。
5. **模型工具调用的稳定性。** 如果模型经常输出非法 JSON/参数，工具目录和修复提示会成为瓶颈。先做 JSON 模式 + 严格 schema，再考虑 native tool calling。
6. **成本。** 导演读全部素材卡 + 剪辑多阶段工具循环，单任务成本可能高于上一版。用 7.7 的预算和 60% 压缩兜底，并记录每个 turn 的 tokens/cost。
7. **并发冲突体验。** 冲突就停很安全，但用户可能觉得“我改了两下就要重跑”。先做清楚差异展示和“只重跑当前阶段”，后续再考虑自动重放。