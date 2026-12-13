# StoryForge 剪辑工作台 P1 开发清单

> **归档说明**：本文是历史开发清单（schema 1.0→1.1，P1 范围），不代表当前实现。当前文档见 [../architecture.md](../architecture.md)。

> 文档版本：v1.0
> 日期：2026-12-03
> 状态：待确认，确认后进入开发
> 前置：P0 已完成并通过验收（`docs/[02]editing-table-plan-P0.md`）
> 范围：故事板与镜头溯源、转录与字幕、A/V 联动与音频轨、静态效果、转场、标记、轨道状态、命名版本/检查点、change feed、workspace 视图状态、工程文档 schema 1.0 → 1.1 迁移。
> 不在范围：多序列、效果关键帧、独立音频上传、图片/文字卡/蒙版/抠像、评论审阅、渲染导出、Agent 工具、多用户。
> 上游设计：`docs/[doc]editing-project-file-design.md`（工程文件设计）、`docs/[doc]editing-operation-review.md`（操作语义）。

---

## 0. P1 决策

以下是基于设计文档、P0 实现和当前代码的 P1 取舍，开发前请确认；如需调整，先改本节再动代码。

| 编号 | 事项 | 结论 |
|---|---|---|
| Q1 | 前置条件 | P0 已验收；P1 在 P0 的 `project.json`、编辑 API、EditorView 上扩展，不重写 |
| Q2 | schema | 工程文档从 `1.0` 升到 `1.1`；自动迁移 P0 文档；P0 的 clip 数据和 revision 不丢 |
| Q3 | 故事板 | 手写/编辑故事板、镜头、候选区间；从镜头铺片；`shot_id` 溯源；基础对账。**不做自动候选检索**（留给 Agent/P2） |
| Q4 | 字幕/转录 | 从已有分析 run 导入转录；生成字幕；编辑文字/时间/样式；导出 SRT。不做词级时间、烧录 |
| Q5 | 音频 | P1 的音频片段来自视频素材本身的音轨，通过 A/V 联动组管理；**不做独立音频上传/音乐库/混音** |
| Q6 | 效果 | 只做静态参数：`opacity`、`audio_gain`、`color_correct`；不做关键帧、不做预览渲染 |
| Q7 | 转场 | 只做 `cross_dissolve`（视频）和 `audio_crossfade`（音频）；校验 handle；不做预览渲染 |
| Q8 | 版本 | 项目级完整快照、命名版本、checkpoint、恢复；不做序列级快照 |
| Q9 | change feed | `changes.jsonl` + `get_change_feed` + 409 返回字段级变更；不做自动合并 |
| Q10 | workspace | 后端 `workspace/<client_id>.json`；P1 接管 P0 的 localStorage 缩放/播放头 |
| Q11 | 多序列 | P2；P1 仍只有一条默认序列 |
| Q12 | 测试 | 后端 pytest；前端 `npm run type-check` + `npm run build`；手工验收；P0 回归必须通过 |

---

## 1. P0 现状与 P1 目标

### 1.1 P0 已完成（前置基线）

```text
editing/project.json              # schema 1.0
  ├─ meta / settings / assets
  ├─ sequences[0]
  │   ├─ V1 clip items
  │   ├─ A1 / S1 空轨
  │   └─ transitions / linked_groups / markers / effects 空数组
  └─ storyboards / text_styles / transcripts / collections 空数组

API：
  GET    /projects/{id}/editing
  POST   /sequences/{seq}/items
  PATCH  /sequences/{seq}/items/{item_id}
  POST   /sequences/{seq}/items/{item_id}/split
  DELETE /sequences/{seq}/items/{item_id}

前端：
  /projects/{id}/editor
  素材池 + V1 视频片段 + 选中片段预览 + 检查器
```

P0 已经具备：文件锁、原子写、`.bak`、`meta.revision` / `sequence.revision`、`expected_revision` 冲突、素材同步、编辑器 UI。P1 只扩展，不推翻。

### 1.2 P1 目标

把“能剪视频片段”推进到“能按故事板铺片、加字幕、处理声音、加转场、存版本、恢复界面”：

```text
故事板镜头
  → 从候选区间铺到 V1
  → 自动/手动生成 A/V 联动音频
  → 导入转录、生成字幕、改字幕样式
  → 在切点加叠化 / 音频交叉淡化
  → 加标记、调轨道状态
  → 存命名版本
  → 关掉再打开，内容和界面都恢复
```

P1 仍然不做整条时间线连续播放；预览以“选中片段”为单位，音频片段用音频预览，视频片段用视频预览。

### 1.3 P1 功能边界

| 能力 | P1 做 | P2 再做 |
|---|---|---|
| 故事板 | 创建/编辑/批准、镜头候选、从镜头铺片、`shot_id`、基础对账 | 自动候选检索、故事板 diff、导演 Agent 协作 |
| 字幕 | 从分析 run 导入转录、生成字幕、编辑文字/时间/样式、SRT 导出 | 词级时间、双语、动画字幕、烧录 |
| 音频 | 视频音轨的 A1 片段、A/V 联动、联动移动/修剪/分割/删除、音频增益 | 独立音频上传、音乐库、闪避、EQ、压缩、降噪 |
| 效果 | 静态 `opacity` / `audio_gain` / `color_correct` | 关键帧、动画、调色 LUT、蒙版 |
| 转场 | `cross_dissolve`、`audio_crossfade`、handle 校验 | 更多转场类型、预览渲染 |
| 标记/轨道 | 标记增删改、轨道锁定/静音/独奏/隐藏 | 评论、审阅 |
| 版本 | 命名版本、checkpoint、恢复、快照回退 | 版本对比、审批流、序列级快照 |
| 协作 | change feed、字段级冲突、workspace | 自动合并、多用户实时协作 |
| 多序列 | 不做 | 横屏/竖屏多版本、序列复制/嵌套 |
| 渲染 | 不做 | 预览渲染、导出、QC |

---

## 2. 目标架构

```text
Vue EditorView（P0 扩展）
  │  /api/projects/{project_id}/editing/*
  ▼
FastAPI routes/editing*.py
  │
  ▼
EditingService（门面）
  ├─ TimelineService      片段、轨道、联动、波纹删除、文本片段
  ├─ StoryboardService    故事板、镜头、候选、批准、对账
  ├─ SubtitleService      转录导入、字幕生成、SRT 导出
  ├─ EffectService        静态效果实例
  ├─ TransitionService    叠化 / 音频交叉淡化
  ├─ MarkerService        标记
  ├─ VersionService       命名版本、checkpoint、恢复
  ├─ WorkspaceService     视图状态
  ├─ ChangeLog            changes.jsonl、字段级冲突
  ├─ Idempotency          幂等账本
  └─ 核心 Store           文件锁、读、校验、原子写、.bak
        │
        ├─▶ storage/projects/{id}/editing/project.json (schema 1.1)
        ├─▶ editing/snapshots/{index.json, versions/, checkpoints/}
        ├─▶ editing/changes.jsonl
        ├─▶ editing/idempotency.json
        └─▶ editing/workspace/<client_id>.json
```

职责边界：

- **工程文档**：schema 1.1，仍是剪辑结果的唯一可编辑真源。
- **快照/检查点**：项目级完整副本，不进 `project.json`。
- **change feed**：追加式审计，不修改 `project.json`。
- **workspace**：视图状态，不进 revision、快照、change feed。
- **数据库**：不新增表；转录导入读取现有 `analysis_runs` / `analysis_documents`。
- **前端**：只拿投影 DTO；不接触服务器路径。

---

## 3. 工程文档 P1 结构

### 3.1 schema 1.1 骨架

```json
{
  "schema_version": "1.1",
  "document_type": "storyforge.editing_project",
  "project_id": "project_5de29b63b75c",
  "meta": {
    "name": "毕业短片",
    "description": null,
    "status": "active",
    "revision": 60,
    "created_at": "2026-12-01T09:00:00.000Z",
    "updated_at": "2026-12-05T06:30:12.481Z",
    "created_by": "user",
    "app_version": "0.2.0",
    "last_write": null
  },
  "settings": {
    "default_fps": 30,
    "default_resolution": { "width": 1920, "height": 1080 },
    "audio_sample_rate": 48000,
    "color_space": "sdr_rec709",
    "language": "zh-CN",
    "frame_snap": true,
    "default_text_style_id": "sty_1a2b3c4d5e05"
  },
  "assets": {
    "revision": 9,
    "items": []
  },
  "collections": [],
  "text_styles": [
    {
      "id": "sty_1a2b3c4d5e05",
      "name": "默认字幕",
      "font": { "family": "Noto Sans SC", "size_px": 54, "weight": 600, "italic": false },
      "fill": { "color": "#FFFFFF", "opacity": 1.0 },
      "stroke": { "color": "#000000", "width_px": 4, "opacity": 0.9 },
      "background": { "color": "#000000", "opacity": 0.0, "padding_px": 0 },
      "position": { "x_pct": 50, "y_pct": 82, "anchor": "center" },
      "alignment": "center",
      "line_height": 1.25,
      "max_chars_per_line": 18,
      "safe_area": { "width_pct": 90, "height_pct": 90 },
      "animation": null
    }
  ],
  "transcripts": [],
  "storyboards": [],
  "sequences": [],
  "extensions": {}
}
```

P1 的文档仍是“当前状态”；版本、检查点、变更流、workspace 都在旁路文件里。

### 3.2 P1 新增/填充的实体

| 实体 | P1 状态 | 说明 |
|---|---|---|
| `storyboards[]` | 填充 | 故事板、镜头、候选区间、状态、批准信息 |
| `text_styles[]` | 填充 | 至少一条默认字幕样式 |
| `transcripts[]` | 填充 | 素材级转录，来源于现有分析 run 或手动编辑 |
| `sequences[].storyboard_ref` | 填充 | `{id, revision}`，绑定已批准故事板 |
| `items[]` | 扩展 | `clip` + `text` 两种；增加 `shot_id`、`linked_group_id`、`effects` |
| `sequences[].transitions[]` | 填充 | 叠化 / 音频交叉淡化 |
| `sequences[].linked_groups[]` | 填充 | A/V 联动组 |
| `sequences[].markers[]` | 填充 | 时间线标记 |
| `items[].effects[]` | 填充 | 静态效果实例 |
| `assets[]` | 不变 | P1 仍只同步视频素材；音频片段引用视频素材 |

### 3.3 片段判别联合

P1 把 P0 的 `ClipItem` 扩展为：

```text
EditingItem = ClipItem | TextItem
              kind="clip"       kind="text"
```

P1 不支持 `still` / `color`；P2 再加，届时应升 schema minor。

`TextItem`：

```json
{
  "id": "itm_1a2b3c4d5e20",
  "kind": "text",
  "name": null,
  "timeline_start_ms": 500,
  "duration_ms": 2000,
  "speed": 1.0,
  "enabled": true,
  "text": {
    "content": "这些背景。",
    "role": "subtitle",
    "style_id": "sty_1a2b3c4d5e05",
    "language": "zh-CN",
    "speaker": null,
    "source_ref": {
      "transcript_id": "trs_1a2b3c4d5e06",
      "segment_id": "tseg_1a2b3c4d5e07"
    }
  },
  "linked_group_id": null,
  "shot_id": null,
  "effects": [],
  "provenance": {
    "created_by": "user",
    "updated_by": "user",
    "rationale": "根据转录生成",
    "deviation_reason": null
  },
  "created_at": "2026-12-05T06:00:00.000Z",
  "updated_at": "2026-12-05T06:00:00.000Z"
}
```

`ClipItem` 在 P0 字段上增加：

- `linked_group_id`：A/V 联动组 ID，可为 null。
- `shot_id`：故事板镜头 ID，可为 null。
- `effects`：静态效果实例数组。

P1 只允许 `text.role="subtitle"` 由 UI 创建；模型保留 `title` / `lower_third` / `caption` / `note` 供 P2 使用。

### 3.4 故事板 `storyboards[]`

```json
{
  "id": "sbd_1a2b3c4d5e09",
  "name": "主故事板",
  "revision": 4,
  "status": "approved",
  "brief": "12 秒校园采访开场，人物回答后切空镜收尾。",
  "platform": "bilibili",
  "target_duration_ms": 12000,
  "duration_range_ms": [10000, 15000],
  "constraints": {
    "aspect_ratio": "16:9",
    "max_shots": 6,
    "tone": ["克制", "真实"]
  },
  "shots": [
    {
      "id": "sht_1a2b3c4d5e0a",
      "order": 1,
      "intent": "用第一句回答开场，建立人物",
      "duration_target_ms": 6000,
      "duration_range_ms": [4000, 8000],
      "must_include": ["人物正面", "环境声"],
      "must_avoid": ["跳轴", "严重逆光"],
      "candidate_refs": [
        {
          "asset_id": "ast_1a2b3c4d5e01",
          "in_ms": 12000,
          "out_ms": 18000,
          "score": 0.92,
          "reason": "正面、回答完整、结尾有自然停顿"
        }
      ],
      "status": "approved",
      "notes": "时长不够时保留结尾停顿。",
      "created_at": "2026-12-04T04:00:00.000Z",
      "updated_at": "2026-12-04T05:00:00.000Z"
    }
  ],
  "approved_by": "user",
  "approved_at": "2026-12-04T05:00:00.000Z",
  "created_at": "2026-12-04T04:00:00.000Z",
  "updated_at": "2026-12-04T05:00:00.000Z"
}
```

规则：

- P1 只支持一条“当前故事板”；schema 是数组，为 P2 多故事板留位置。
- `shots[].order` 从 1 开始、唯一；删除/插入后重排。
- `candidate_refs` 由人手动添加（从素材已标记区间或当前素材入出点），P1 不做语义检索。
- `sequence.storyboard_ref = {id, revision}` 绑定**某个已批准 revision**；故事板继续改，不会自动改时间线。
- 从镜头铺片时写 `item.shot_id` 和 `provenance.rationale`；偏离目标时长时写 `deviation_reason`。
- `reconcile_timeline` 只读计算：每个镜头已落地/缺失/偏离/多余；不修改文档。

### 3.5 转录与文本样式

#### 转录 `transcripts[]`

```json
{
  "id": "trs_1a2b3c4d5e06",
  "asset_id": "ast_1a2b3c4d5e01",
  "language": "zh-CN",
  "source": "analysis",
  "analysis_run_id": "run_c122b9c7734b",
  "timebase": { "unit": "ms", "granularity": "vad_segment" },
  "revision": 2,
  "segments": [
    {
      "id": "tseg_1a2b3c4d5e07",
      "start_ms": 672,
      "end_ms": 1312,
      "text": "这些背景。",
      "speaker": null,
      "confidence": 0.91,
      "analysis_utterance_id": "uttr_0001"
    }
  ],
  "created_at": "2026-12-04T02:00:00.000Z",
  "updated_at": "2026-12-04T02:10:00.000Z"
}
```

- 导入来源：该素材 active 分析 run 的 `analysis_detail.json` 中 `dimensions.speech.utterances`。
- P1 时间精度是 `vad_segment`，不是词级；字幕工具必须按句段处理。
- `analysis_utterance_id` 用于回查证据；`source_ref.segment_id` 是软引用。
- 转录属于素材，不属于时间线片段；片段被修剪/分割后转录仍有效。

#### 文本样式 `text_styles[]`

```json
{
  "id": "sty_1a2b3c4d5e05",
  "name": "默认字幕",
  "font": { "family": "Noto Sans SC", "size_px": 54, "weight": 600, "italic": false },
  "fill": { "color": "#FFFFFF", "opacity": 1.0 },
  "stroke": { "color": "#000000", "width_px": 4, "opacity": 0.9 },
  "background": { "color": "#000000", "opacity": 0.0, "padding_px": 0 },
  "position": { "x_pct": 50, "y_pct": 82, "anchor": "center" },
  "alignment": "center",
  "line_height": 1.25,
  "max_chars_per_line": 18,
  "safe_area": { "width_pct": 90, "height_pct": 90 },
  "animation": null
}
```

- P1 只做静态样式；`animation` 固定 null，P2 再支持。
- 字幕片段只存 `style_id`；改样式影响所有引用它的字幕。
- 迁移 1.0 → 1.1 时如果没有任何样式，自动创建一条默认样式并写入 `settings.default_text_style_id`。

### 3.6 效果、转场、联动组、标记

#### 效果实例（静态参数）

```json
{
  "id": "fx_1a2b3c4d5e17",
  "type": "opacity",
  "enabled": true,
  "params": {
    "opacity": { "mode": "static", "value": 1.0 }
  }
}
```

- P1 只接受 `mode="static"`；`mode="keyframes"` 返回 `EDITING_KEYFRAMES_NOT_SUPPORTED`，P2 再开放。
- 效果挂在 `item.effects[]`；P1 不做轨道级/序列级效果。
- 数组顺序即应用顺序；效果类型、参数范围由 `GET /editing/effects/catalog` 提供。
- P1 效果只落盘，不承诺在选中片段预览里渲染；渲染在 P2。

P1 效果目录：

| type | 适用 | 参数 | 范围/默认 |
|---|---|---|---|
| `opacity` | video/text | `opacity` | 0–1，默认 1 |
| `audio_gain` | audio/clip | `gain_db` | -60–+12 dB，默认 0 |
| `color_correct` | video | `exposure` / `contrast` / `saturation` / `temperature` | -2–2 / 0–2 / 0–2 / -100–100 |

#### 转场 `transitions[]`

```json
{
  "id": "trn_1a2b3c4d5e18",
  "track_id": "trk_1a2b3c4d5e0d",
  "from_item_id": "itm_1a2b3c4d5e10",
  "to_item_id": "itm_1a2b3c4d5e11",
  "type": "cross_dissolve",
  "duration_ms": 500,
  "alignment": "center",
  "params": {},
  "created_at": "2026-12-04T06:20:00.000Z"
}
```

- P1 只支持 `cross_dissolve`（video 轨）和 `audio_crossfade`（audio 轨）。
- 两端必须同轨、首尾相接；转场使用素材 handle，不改变时间线布局。
- 校验 `duration_ms` 和两侧 handle；不足返回 `EDITING_INSUFFICIENT_HANDLE`。
- 转场不渲染；P2 的渲染器读取它。

#### 联动组 `linked_groups[]`

```json
{
  "id": "lnk_1a2b3c4d5e19",
  "type": "av",
  "item_ids": ["itm_1a2b3c4d5e10", "itm_1a2b3c4d5e12"],
  "created_at": "2026-12-04T06:00:00.000Z"
}
```

- P1 只支持 `type="av"`，且两个片段来自同一视频素材、同一素材区间。
- 视频片段在 V1，音频片段在 A1；两条片段的 `timeline_start_ms` 初始相同。
- P1 不做 `offset_ms`；J/L cut 用“解除联动后单独移动音频”实现。
- 联动组本身不存 times/offset；偏移是派生值。

#### 标记 `markers[]`

```json
{
  "id": "mkr_1a2b3c4d5e1a",
  "time_ms": 6000,
  "name": "第二个镜头",
  "color": "yellow",
  "note": null,
  "item_id": null,
  "created_at": "2026-12-04T06:25:00.000Z"
}
```

- 标记锚定时间线绝对时间；不随片段移动、不随波纹删除移动。
- P1 支持标记增删改；UI 在时间线标尺下显示标记点。

### 3.7 旁路文件布局

```text
storage/projects/project_<id>/editing/
├── project.json                 # schema 1.1 当前状态
├── project.json.bak             # 上一次成功写入
├── .project.lock                # 文件锁
├── changes.jsonl                # 追加式变更流
├── idempotency.json             # 幂等账本
├── workspace/
│   └── <client_id>.json         # 视图状态，可丢弃
└── snapshots/
    ├── index.json               # 版本 + 检查点元数据
    ├── versions/ver_*.json      # 不可变完整快照
    └── checkpoints/ckp_*.json   # 不可变完整快照
```

P1 **不创建** `review.json`；评论审阅是 P2。

### 3.8 schema 1.0 → 1.1 迁移

打开 P0 文档时自动迁移：

1. 读取 `schema_version="1.0"`。
2. 备份 `project.json` 为 `project.json.pre-1.1.<timestamp>`。
3. 内存中补齐 P1 字段（P0 已有空数组/空值，主要补默认文本样式）：
   - `schema_version="1.1"`；
   - `storyboards`、`text_styles`、`transcripts` 保持/补齐空数组；
   - 每条序列补 `storyboard_ref=null`、`transitions=[]`、`linked_groups=[]`、`markers=[]`、`effects=[]`；
   - 每条轨道补 `effects=[]`；
   - 每个片段补 `effects=[]`、`linked_group_id=null`、`shot_id=null`；
   - 如果没有文本样式，创建默认 `sty_*` 并写 `settings.default_text_style_id`；如果 id 指向不存在的样式，用该 id 补一条默认样式（或重置为新建 id）。
4. 校验 1.1 文档。
5. 以 `meta.revision + 1` 写回；`meta.last_write.actor="system"`；追加一条 `migrate_schema` change（如果 change log 可用）。
6. 迁移幂等：重复打开 1.1 不再迁移。
7. 迁移失败：保留备份，返回 `EDITING_SCHEMA_MIGRATION_FAILED`，不覆盖原文件。

### 3.9 P1 派生值

在 P0 基础上：

- 派生函数按 `item.kind` 分支：`clip` 用 `(source.out_ms - source.in_ms) / speed`；`text` 直接用 `duration_ms`；`timeline_end_ms = timeline_start_ms + duration`。
- 故事板镜头“已落地” = 至少一个 item 的 `shot_id` 等于该镜头。
- 镜头时长偏差 = 关联 item 的 `duration_ms` 总和 - `duration_target_ms`。
- 转录句段时长 = `end_ms - start_ms`。
- 字幕阅读速度 CPS = `len(content) / (duration_ms / 1000)`（校验 warning）。
- 联动组偏移 = 音频 item 的 `timeline_start_ms` - 视频 item 的 `timeline_start_ms`（不落盘）。
- 版本快照的 revision = 创建时的 project `meta.revision`。

---

## 4. 后端改造

### 4.1 schema、迁移与存储

- [ ] **B1** `editing/schema.py` 扩展 P1 实体：`Storyboard`、`Shot`、`CandidateRef`、`TextStyle`、`Transcript`、`TranscriptSegment`、`TextItem`、`EffectInstance`、`EffectParam`、`Transition`、`LinkedGroup`、`Marker`。
- [ ] **B2** `EditingItem` 改为 `ClipItem | TextItem` 判别联合；`kind="clip"` / `"text"`。
- [ ] **B3** `schema_version` 常量改为 `1.1`；`EditingDocument` 顶层字段保持 P0 结构，填充 P1 数组。
- [ ] **B4** 新增 `editing/migrations.py`：`migrate_v1_0_to_v1_1(document) -> EditingDocument`，按 3.8 执行。
- [ ] **B5** `EditingStore` 读取时如果 `schema_version="1.0"`，调用迁移；迁移前备份，迁移后原子写回；迁移失败保留原文件。
- [ ] **B6** `LocalStorageService` 增加：
  - `editing_snapshots_dir(project_id)`
  - `editing_snapshot_index_path(project_id)`
  - `editing_changes_path(project_id)`
  - `editing_idempotency_path(project_id)`
  - `editing_workspace_dir(project_id)`
  - `editing_workspace_path(project_id, client_id)`
  - 所有路径必须经过 project_id 校验，`client_id` 只允许 `[A-Za-z0-9_-]{1,64}`。
- [ ] **B7** 新增 `editing/snapshot_store.py`：
  - 读写 `snapshots/index.json`（`revision`、`versions[]`、`checkpoints[]`）；
  - 写不可变快照文件（完整 `project.json` 副本）；
  - 计算/校验 sha256；
  - 路径必须在 `editing/snapshots/` 下；
  - 与 `EditingStore` 共用项目文件锁。
- [ ] **B8** 新增 `editing/change_log.py`：
  - 追加 `changes.jsonl`；
  - 读取 `since_revision` 后的变更；
  - 旋转（单文件 10MB，保留 5 个）；
  - 断档返回 `EDITING_CHANGE_FEED_GAP`。
- [ ] **B9** 新增 `editing/workspace_store.py`：
  - 读写 `workspace/<client_id>.json`；
  - 独立原子写，不参与项目文档 revision；
  - 损坏时丢弃并返回空 workspace，不让工程打不开。
- [ ] **B10** 新增 `editing/idempotency.py`：
  - `idempotency.json` 用原子写保存 `key -> {revision, result, created_at, expires_at}`；
  - 最多 512 条 / 24 小时；
  - 先查幂等，再查 revision；
  - `meta.last_write` 仍保留，作为最后兜底。

### 4.2 时间线扩展

P1 可以把 P0 的 `editing/service.py` 拆成 `timeline_service.py` + 门面，也可以保留 `service.py` 继续加方法；对外 API 和 P0 行为不变。

- [ ] **E1** `TimelineService` 支持 `TextItem` 的新增/更新/删除/分割；文本片段只能放在 `subtitle` 轨（P1 UI 只创建 `role=subtitle`）。text 的 split 按时间线切点把 `duration_ms` 分成 `[start, at)` 和 `[at, end)` 两段，不涉及 `source`。
- [ ] **E2** `POST items` 支持 `kind="clip"` / `"text"` 判别请求；文本请求含 `content`、`role`、`style_id`、`duration_ms`、`timeline_start_ms`。
- [ ] **E3** `POST items` 的 clip 请求增加 `link_audio: bool = true`：
  - 视频素材有音轨（`has_audio !== false`）时，在 A1 创建同素材、同 source 区间、同 timeline start 的音频片段；
  - 创建 `lnk_*` 联动组；
  - 两个片段 `linked_group_id` 指向该组；音频片段 `shot_id=null`，避免对账重复计时；
  - 返回两个 created items。
- [ ] **E4** `PATCH items` 支持 `linked: bool = false`：
  - `linked=true` 时，把 `timeline_start_ms` / `source_in_ms` / `source_out_ms` 的 delta 应用到联动组内其他片段；
  - 只对同素材 A/V 组生效；不同素材组拒绝。
- [ ] **E5** `split` 增加 `linked: bool = true`：同组片段在同一时间线切点分割；左半段保留原 `item_id` 和原联动组，右半段创建新 `item_id` 和一个**新的** `lnk_*` 联动组（仍是一个 video + 一个 audio），不要把四个片段塞进同一组；右半 video 复制 `shot_id`，右半 audio 保持 `shot_id=null`；两半复制 `effects` / `provenance`，text 额外复制 `content` / `style_id` / `source_ref`。
- [ ] **E6** `DELETE item` 增加：
  - `mode=lift|ripple`；
  - `ripple_scope=linked|track|all_tracks`；
  - `lift` 留空；`ripple` 把后续片段前移；
  - 删除联动组时默认一起删；`unlink` 后可单独删；响应同时返回 `deleted_item_id`（主片段）和 `deleted_item_ids`（全部）。
- [ ] **E7** `PATCH items` 支持 `shot_id` 与 `provenance.rationale` / `deviation_reason`，用于故事板溯源。
- [ ] **E8** `PATCH tracks/{track_id}` 支持 `state.locked/muted/solo/hidden`；锁定后拒绝该轨写操作。
- [ ] **E9** `GET sequences/{seq}/validate` 返回时间线校验：重叠、空轨、源范围、转场 handle、字幕质量。
- [ ] **E10** 所有时间线写操作继续使用 `sequence.revision` 作为 CAS，并 bump `meta.revision`；文本/联动/效果/转场/标记变化都 bump 序列 revision。

### 4.3 故事板服务

- [ ] **S1** 新增 `editing/storyboard_service.py`；所有故事板写操作 bump `meta.revision`，故事板结构/批准变化 bump `storyboard.revision`：
  - `create_storyboard`、`update_storyboard`；
  - `add_shot`、`update_shot`、`delete_shot`；
  - `approve_storyboard`；
  - `validate_storyboard`；
  - `bind_sequence`；
  - `reconcile_timeline`。
- [ ] **S2** 镜头 `order` 在增删后重排为 1..N；`duration_range_ms[0] <= [1]`。
- [ ] **S3** `validate_storyboard` 返回 issues：order 重复、时长非法、候选 asset 不存在、候选区间越界、目标时长超出约束、总时长超出故事板范围。
- [ ] **S4** `approve_storyboard` 把 `status` 改为 `approved`，记录 `approved_by/at`，bump `storyboard.revision`；已批准故事板仍可被复制/修改，但时间线绑定的 revision 不变。
- [ ] **S5** `bind_sequence` 写 `sequence.storyboard_ref={id, revision}`；要求故事板 status=`approved`；bump `sequence.revision` 和 `meta.revision`。
- [ ] **S6** `reconcile_timeline` 只读：
  - 优先使用 `sequence.storyboard_ref.revision` 对应的故事板 revision；未绑定时用当前 revision；
  - 每个镜头：关联 item 数量、总时长、目标时长、偏差、是否缺失；只统计 video 轨 item，避免联动音频重复计时；
  - 时间线上有 `shot_id` 但故事板不存在的 item 标为“多余/未知镜头”；
  - 不修改文档。
- [ ] **S7** `POST items` 支持 `shot_id`；从镜头铺片时写 `provenance.rationale`；如果 item 时长超出镜头 `duration_range_ms`，写 `deviation_reason` 或在 UI 提示。
- [ ] **S8** P1 不做自动 `map_shot_to_candidates`；候选由 UI 从素材标记区间/当前入出点添加。

### 4.4 转录与字幕服务

- [ ] **T1** 新增 `editing/subtitle_service.py`；转录写操作 bump `meta.revision`，转录内容变化 bump `transcripts[].revision`。
- [ ] **T2** `import_transcript(asset_id, force)`：
  - 查该素材 active 分析 run；
  - 读取 `analysis_documents.kind="detail"` 的 payload；
  - 取 `dimensions.speech.utterances`，生成 `TranscriptSegment`：
    - `start_ms/end_ms = utterance.span.start_ms/end_ms`（VAD 句段，不是 `asr_span`）；
    - `text = utterance.text`；`analysis_utterance_id = utterance.utterance_id`；
    - 只导入 `status="ok"` 的句段；`speaker`/`confidence` 缺失时写 null；
  - 写入 `transcripts[]`，`source="analysis"`，`timebase.granularity="vad_segment"`；
  - 无 active run 或 index 未 ready → `EDITING_ANALYSIS_NOT_READY`；
  - 已有 transcript 且 `force=false` → 409；`force=true` 覆盖并 bump transcript revision；重建 segment ID 时已有字幕的 `source_ref` 变成软引用，返回 warning。
- [ ] **T3** `update_transcript_segment`：改 text / start_ms / end_ms / speaker；校验区间有序、不重叠；bump transcript revision。
- [ ] **T4** `generate_subtitles`：
  - 输入 transcript_id、track_id（默认 S1）、`max_chars`、`max_cps`、`min_duration_ms`、`max_duration_ms`、`gap_ms`、`replace`；
  - 按句段文本和标点断句，按字符比例分配时间；
  - 保证最小时长/最大时长/间隔；
  - 创建 `TextItem`，`role="subtitle"`，`source_ref` 指向 transcript segment；
  - `replace=true` 时先删除该字幕轨上由本次 transcript 生成的文本片段（要求用户确认）；
  - 返回 created items 和 warnings（CPS/行长/时长）。
- [ ] **T5** `update_text_item`：改 `content`、`style_id`、`role`（P1 只允许 subtitle）、`duration_ms`、`timeline_start_ms`；bump sequence revision。
- [ ] **T6** `update_text_style`：改字体/字号/颜色/描边/位置/安全区；bump `meta.revision`，不 bump sequence revision；重新渲染使用新样式。
- [ ] **T7** `export_srt(sequence_id, track_id)`：按 `timeline_start_ms` 排序，输出 SRT 时间码和文本；不改变文档。
- [ ] **T8** 字幕质量校验（warning）：
  - 单行超过 `max_chars_per_line`；
  - CPS 超过 `max_cps`；
  - 时长低于 `min_duration_ms`；
  - 两条字幕重叠；
  - 超出安全区。
- [ ] **T9** P1 不调用新的 ASR；转录只来自现有分析结果或手工编辑；词级时间、双语、动画字幕 P2。

### 4.5 效果、转场、标记

- [ ] **F1** 新增 `editing/effect_service.py`：
  - `catalog()` 返回 3.6 的效果目录；
  - `add_effect(item_id, type, params)`；
  - `update_effect(effect_id, enabled/params)`；
  - `remove_effect(effect_id)`；
  - 只接受 `mode="static"`；keyframes 返回 `EDITING_KEYFRAMES_NOT_SUPPORTED`。
- [ ] **F2** 效果参数按 catalog 校验类型和范围；未知 type → `EDITING_EFFECT_UNSUPPORTED`。
- [ ] **F3** 新增 `editing/transition_service.py`：
  - `add_transition(track_id, from_item_id, to_item_id, type, duration_ms, alignment)`；
  - `update_transition`、`remove_transition`；
  - 只允许 `cross_dissolve`（video）/`audio_crossfade`（audio）；
  - 校验同轨、首尾相接、handle 足够。
- [ ] **F4** 新增 `editing/marker_service.py`：
  - add/update/remove marker；
  - 校验 time_ms >= 0、name 长度、color 枚举；
  - 标记不随 ripple 移动。
- [ ] **F5** 效果/转场/标记的写入都 bump sequence revision 和 meta revision；projection 返回完整列表。

### 4.6 版本、检查点与恢复

- [ ] **V1** 新增 `editing/version_service.py`：
  - `create_version(name, description)`；
  - `list_versions()`；
  - `restore_version(version_id)`；
  - `delete_version(version_id)`；
  - `create_checkpoint(name?, session_id?)`；
  - `list_checkpoints()`；
  - `restore_checkpoint(checkpoint_id)`；
  - `delete_checkpoint(checkpoint_id)`。
- [ ] **V2** 命名版本：
  - 锁内读取当前 `project.json`，按 canonical JSON 写 `snapshots/versions/ver_*.json`；
  - 计算 sha256，追加 `snapshots/index.json`；
  - `revision` 记录创建时 `meta.revision`；
  - **不改变** `meta.revision`、`sequence.revision`。
- [ ] **V3** checkpoint：
  - 同样完整快照，写 `snapshots/checkpoints/ckp_*.json`；
  - 记录 `session_id`、`expires_at`；
  - 默认保留每 session 最近 20 个 / 7 天；
  - 不出现在普通版本列表。
- [ ] **V4** 恢复：
  - 校验快照 schema、`project_id`、sha256；
  - 1.0 快照先迁移到 1.1；
  - `meta.name` / `description` / `status` / `created_at` / `app_version` 保留当前值（数据库项目元信息为准）；恢复 settings、assets、storyboards、text_styles、transcripts、sequences；
  - `meta.revision = 当前 revision + 1`；`sequence.revision` / `storyboard.revision` / `transcripts[].revision` / `assets.revision` 取当前值 + 1；主文件损坏、读不到当前值时取快照对应值 + 1，保证不倒退；
  - 正常恢复使用 `backup_current=True`（当前文档是好的）；主文件损坏时使用 `backup_current=False`；
  - 更新 `meta.last_write`：`actor="system"`、`transaction_id`、`result` 记录 restored_from；
  - 追加 change log `restore` 记录；
  - `review.json`、`workspace/` 不受影响。
- [ ] **V5** 删除版本/检查点只删快照文件和索引条目，不影响 `project.json`；索引 `revision += 1`。
- [ ] **V6** 启动/打开恢复顺序扩展：
  1. `project.json`；
  2. `project.json.bak`；
  3. `snapshots/index.json` 最新版本/检查点（sha 匹配）；
  4. 都失败 → `EDITING_DOC_UNRECOVERABLE`。
  响应 `recovered_from` 支持 `"backup"` / `"snapshot"`；恢复写回追加一条 `recover` change（如果 change log 可用）。
- [ ] **V7** `snapshots/index.json` 使用独立 `revision`；所有版本/检查点/索引写入都在项目文件锁内。
- [ ] **V8** 版本/检查点路径必须在 `editing/snapshots/` 下；快照文件不可变，不覆盖。

### 4.7 change feed 与冲突

- [ ] **C1** 每次成功写 `project.json` 后追加一条 `changes.jsonl`：
  - `revision`、`at`、`actor`、`transaction_id`、`op`、`summary`、`ops[]`；
  - `ops` 使用 RFC 6902 JSON Patch，路径用 JSON Pointer；
  - `ops` 由 `ChangeLog.diff(before, after)` 生成：递归比较 dict/list，输出 `add/replace/remove`；数组变化按索引输出，P1 足够，不引入新依赖；
  - 同一条记录保存 `changed[]`（`path` / `old` / `new`），供 409 使用；`ops` 供消费方应用补丁；
  - 写入顺序：文档原子写成功 → 追加 change log → 更新幂等账本。
- [ ] **C2** `GET /editing/changes?since_revision=&limit=` 返回变更列表；缺省 limit 100，最大 500。
- [ ] **C3** 409 响应扩展 `changed[]`：
  - 从 change log 读取 `expected_revision` 之后的 ops；
  - 返回 `path`、`old`、`new`、`actor`、`at`；字符串值超过 500 字符截断，最多返回 200 条；
  - 如果 revision 断档 → `EDITING_CHANGE_FEED_GAP`，前端提示重新加载。
- [ ] **C4** `changes.jsonl` 轮转：单文件 10MB，保留 5 个；新文件继续写；`meta.revision` 不因轮转变化。
- [ ] **C5** 幂等账本：
  - 请求先查 `idempotency.json`，再查 `meta.last_write`；
  - 命中返回当前投影、`idempotent_replay=true`；
  - 失败写入不记账；
  - 账本损坏时降级为 `meta.last_write`，记 warning。
- [ ] **C6** `meta.revision` 与 change log 最后 revision 不一致时，打开时记 warning；不阻断打开。

### 4.8 workspace 视图状态

- [ ] **W1** 新增 `editing/workspace_service.py`：
  - `get_workspace(project_id, client_id)`；
  - `save_workspace(project_id, client_id, state)`。
- [ ] **W2** workspace 结构：

```json
{
  "schema_version": "1.0",
  "client_id": "desktop_8f3a2c",
  "project_id": "project_5de29b63b75c",
  "updated_at": "2026-12-05T06:31:00.000Z",
  "active_sequence_id": "seq_1a2b3c4d5e0c",
  "active_storyboard_id": "sbd_1a2b3c4d5e09",
  "playhead": { "sequence_id": "seq_1a2b3c4d5e0c", "time_ms": 12000 },
  "timeline_view": {
    "zoom_px_per_second": 80,
    "scroll_ms": 0,
    "track_heights": { "trk_1a2b3c4d5e0d": 72 },
    "snap_enabled": true,
    "ripple_mode": "off"
  },
  "selection": { "item_ids": [], "track_ids": [], "asset_ids": [] },
  "panel_layout": { "left_width_px": 320, "right_width_px": 360, "bottom_height_px": 280 }
}
```

- [ ] **W3** `client_id` 由前端生成并持久化在 localStorage；没有时用 `default`。
- [ ] **W4** workspace 写入使用独立原子写，不需要项目文件锁；同一 client 最后写入者胜出。
- [ ] **W5** workspace 不参与 `meta.revision`、change feed、快照、版本恢复；损坏/缺失返回空对象。
- [ ] **W6** P1 前端优先读 workspace；为空时回退 P0 localStorage 的缩放值，并写回 workspace。

### 4.9 API 组织、错误与依赖

- [ ] **A1** 路由拆分：
  - `api/routes/editing.py`：GET 文档、items、tracks、validate；
  - `api/routes/editing_storyboard.py`：故事板/镜头/对账；
  - `api/routes/editing_subtitles.py`：转录/字幕/样式/SRT；
  - `api/routes/editing_versions.py`：版本/检查点/change feed；
  - `api/routes/editing_workspace.py`：workspace。
- [ ] **A2** `api/deps.py` 增加各 service 依赖；`main.py` 注册所有 editing 路由，顺序无冲突。
- [ ] **A3** 所有写端点继续校验 `expected_revision`（目标对象 revision），并返回新的 `meta.revision` / 目标对象 revision。
- [ ] **A4** 统一错误格式：

```json
{
  "detail": {
    "code": "EDITING_INSUFFICIENT_HANDLE",
    "message": "转场需要的素材余量不足",
    "path": "/sequences/0/transitions/0/duration_ms",
    "current_revision": 60
  }
}
```

- [ ] **A5** P1 新增错误码：

| code | HTTP | 说明 |
|---|---|---|
| `EDITING_SCHEMA_MIGRATION_FAILED` | 500 | 1.0→1.1 迁移失败 |
| `EDITING_STORYBOARD_NOT_FOUND` | 404 | 故事板不存在 |
| `EDITING_SHOT_NOT_FOUND` | 404 | 镜头不存在 |
| `EDITING_TRANSCRIPT_NOT_FOUND` | 404 | 转录不存在 |
| `EDITING_ANALYSIS_NOT_READY` | 409 | 素材还没有可用的分析结果 |
| `EDITING_TEXT_STYLE_NOT_FOUND` | 404 | 样式不存在 |
| `EDITING_EFFECT_NOT_FOUND` | 404 | 效果实例不存在 |
| `EDITING_EFFECT_UNSUPPORTED` | 422 | 效果类型不在目录 |
| `EDITING_KEYFRAMES_NOT_SUPPORTED` | 422 | P1 不支持关键帧 |
| `EDITING_TRANSITION_NOT_FOUND` | 404 | 转场不存在 |
| `EDITING_TRANSITION_INVALID_CUT` | 422 | 转场两端不相邻/不同轨 |
| `EDITING_INSUFFICIENT_HANDLE` | 422 | 素材余量不足 |
| `EDITING_LINKED_GROUP_NOT_FOUND` | 404 | 联动组不存在 |
| `EDITING_LINKED_GROUP_INVALID` | 422 | 联动组内容不合法 |
| `EDITING_MARKER_NOT_FOUND` | 404 | 标记不存在 |
| `EDITING_TRACK_LOCKED` | 409 | 轨道锁定 |
| `EDITING_VERSION_NOT_FOUND` | 404 | 版本不存在 |
| `EDITING_CHECKPOINT_NOT_FOUND` | 404 | 检查点不存在 |
| `EDITING_SNAPSHOT_CORRUPT` | 500 | 快照/索引损坏 |
| `EDITING_WORKSPACE_INVALID` | 422 | workspace 结构非法 |
| `EDITING_CHANGE_FEED_GAP` | 409 | 变更流断档 |
| `EDITING_SUBTITLE_EXPORT_FAILED` | 500 | SRT 导出失败 |

- [ ] **A6** 所有 DTO 继续不返回服务器路径、`relative_path`、`meta.last_write`、`provenance` 等内部字段。

---

## 5. API 契约

所有路径前缀为 `/api/projects/{project_id}/editing`。P0 端点保留；P1 只扩展请求/响应和新增端点。

### 5.1 `GET /editing`（扩展）

在 P0 响应基础上增加：

```json
{
  "schema_version": "1.1",
  "project_id": "project_5de29b63b75c",
  "project_name": "毕业短片",
  "revision": 60,
  "recovered_from": null,
  "settings": { "...": "同 P0，含 default_text_style_id" },
  "assets": [ "..." ],
  "sequences": [
    {
      "id": "seq_...",
      "revision": 18,
      "storyboard_ref": { "id": "sbd_...", "revision": 4 },
      "tracks": [
        { "id": "trk_v", "type": "video", "items": [ "..." ] },
        { "id": "trk_a", "type": "audio", "items": [ "A/V 联动音频片段" ] },
        { "id": "trk_s", "type": "subtitle", "items": [ "text 字幕片段" ] }
      ],
      "transitions": [ "..." ],
      "linked_groups": [ "..." ],
      "markers": [ "..." ]
    }
  ],
  "storyboards": [ "..." ],
  "text_styles": [ "..." ],
  "transcripts": [ "..." ],
  "warnings": []
}
```

- 首次打开 P0 文档会迁移到 1.1；响应 `schema_version="1.1"`。
- `transcripts` / `text_styles` / `storyboards` 可能为空。
- 字幕质量、素材离线、时长未知、故事板缺失等 warning 继续返回。
- 不返回 `workspace`；它走单独端点。

### 5.2 故事板与镜头

| 方法 | 路径 | 说明 |
|---|---|---|
| `POST` | `/storyboards` | 创建故事板 |
| `PATCH` | `/storyboards/{storyboard_id}` | 改名称/简介/平台/约束/revision |
| `POST` | `/storyboards/{storyboard_id}/shots` | 添加镜头 |
| `PATCH` | `/storyboards/{storyboard_id}/shots/{shot_id}` | 改镜头意图/时长/约束/候选/状态 |
| `DELETE` | `/storyboards/{storyboard_id}/shots/{shot_id}` | 删除镜头并重排 order |
| `POST` | `/storyboards/{storyboard_id}/validate` | 结构/时长/候选校验 |
| `POST` | `/storyboards/{storyboard_id}/approve` | 批准为剪辑基线 |
| `POST` | `/sequences/{sequence_id}/storyboard` | 绑定 `{id, revision}` |
| `GET` | `/sequences/{sequence_id}/storyboard-reconcile` | 镜头对账（只读） |

创建镜头请求：

```json
{
  "order": 1,
  "intent": "用第一句回答开场",
  "duration_target_ms": 6000,
  "duration_range_ms": [4000, 8000],
  "must_include": ["人物正面"],
  "must_avoid": ["跳轴"],
  "candidate_refs": [
    {
      "asset_id": "ast_1a2b3c4d5e01",
      "in_ms": 12000,
      "out_ms": 18000,
      "score": 0.9,
      "reason": "正面、回答完整"
    }
  ],
  "status": "draft",
  "notes": null,
  "expected_revision": 4
}
```

对账响应：

```json
{
  "storyboard_id": "sbd_1a2b3c4d5e09",
  "storyboard_revision": 4,
  "sequence_id": "seq_1a2b3c4d5e0c",
  "shots": [
    {
      "shot_id": "sht_1a2b3c4d5e0a",
      "order": 1,
      "status": "landed",
      "item_ids": ["itm_1a2b3c4d5e10"],
      "actual_duration_ms": 6000,
      "target_duration_ms": 6000,
      "deviation_ms": 0,
      "missing": false
    },
    {
      "shot_id": "sht_1a2b3c4d5e0b",
      "order": 2,
      "status": "missing",
      "item_ids": [],
      "actual_duration_ms": 0,
      "target_duration_ms": 6420,
      "deviation_ms": -6420,
      "missing": true
    }
  ],
  "orphan_item_ids": []
}
```

从镜头铺片沿用 `POST /sequences/{seq}/items`：

```json
{
  "kind": "clip",
  "asset_id": "ast_1a2b3c4d5e01",
  "track_id": "trk_v",
  "source_in_ms": 12000,
  "source_out_ms": 18000,
  "timeline_start_ms": 0,
  "link_audio": true,
  "shot_id": "sht_1a2b3c4d5e0a",
  "expected_revision": 18
}
```

### 5.3 转录与字幕

| 方法 | 路径 | 说明 |
|---|---|---|
| `POST` | `/assets/{asset_id}/transcript/import` | 从 active 分析 run 导入转录 |
| `PATCH` | `/transcripts/{transcript_id}/segments/{segment_id}` | 改句段文字/时间/说话人 |
| `POST` | `/sequences/{sequence_id}/subtitles/generate` | 从转录生成字幕片段 |
| `GET` | `/sequences/{sequence_id}/subtitles/export?format=srt` | 导出 SRT |
| `PATCH` | `/text-styles/{style_id}` | 改字幕样式 |

导入请求：

```json
{ "force": false }
```

导入响应：

```json
{
  "revision": 61,
  "transcript": {
    "id": "trs_1a2b3c4d5e06",
    "asset_id": "ast_1a2b3c4d5e01",
    "language": "zh-CN",
    "source": "analysis",
    "analysis_run_id": "run_c122b9c7734b",
    "timebase": { "unit": "ms", "granularity": "vad_segment" },
    "revision": 1,
    "segments": [ "..." ]
  }
}
```

生成字幕请求：

```json
{
  "transcript_id": "trs_1a2b3c4d5e06",
  "track_id": "trk_s",
  "max_chars": 18,
  "max_cps": 9,
  "min_duration_ms": 800,
  "max_duration_ms": 6000,
  "gap_ms": 80,
  "replace": true,
  "expected_revision": 61
}
```

生成字幕响应：

```json
{
  "revision": 62,
  "created_items": [ "..." ],
  "updated_items": [],
  "warnings": ["有 2 条字幕阅读速度超过 9 CPS"]
}
```

SRT 导出返回 `text/plain; charset=utf-8` 附件；不修改文档。

### 5.4 时间线、音频与联动

| 方法 | 路径 | 说明 |
|---|---|---|
| `POST` | `/sequences/{seq}/items` | 扩展 `kind=clip / text`；clip 支持 `link_audio`、`shot_id` |
| `PATCH` | `/sequences/{seq}/items/{item_id}` | 扩展 `linked`、`text`、`shot_id` |
| `POST` | `/sequences/{seq}/items/{item_id}/split` | 扩展 `linked` |
| `DELETE` | `/sequences/{seq}/items/{item_id}` | 扩展 `mode`、`ripple_scope` |
| `POST` | `/sequences/{seq}/linked-groups` | 手动建立 A/V 联动 |
| `DELETE` | `/sequences/{seq}/linked-groups/{group_id}` | 解除联动 |
| `PATCH` | `/sequences/{seq}/tracks/{track_id}` | 轨道锁定/静音/独奏/隐藏 |
| `GET` | `/sequences/{seq}/validate` | 时间线校验 |

添加联动视频片段：

```json
{
  "kind": "clip",
  "asset_id": "ast_1a2b3c4d5e01",
  "track_id": "trk_v",
  "source_in_ms": 12000,
  "source_out_ms": 18000,
  "timeline_start_ms": 0,
  "link_audio": true,
  "shot_id": "sht_1a2b3c4d5e0a",
  "expected_revision": 18
}
```

响应 `created_items` 包含视频和音频两个 item，`linked_groups` 增加一条 `lnk_*`。

删除：

```text
DELETE /sequences/{seq}/items/{item_id}
  ?mode=ripple
  &ripple_scope=linked
  &expected_revision=62
```

轨道状态：

```json
{ "state": { "locked": false, "muted": true, "solo": false, "hidden": false }, "expected_revision": 62 }
```

### 5.5 效果、转场、标记

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/effects/catalog` | 效果类型、参数、范围 |
| `POST` | `/sequences/{seq}/items/{item_id}/effects` | 加效果 |
| `PATCH` | `/sequences/{seq}/items/{item_id}/effects/{effect_id}` | 改启用/静态参数 |
| `DELETE` | `/sequences/{seq}/items/{item_id}/effects/{effect_id}` | 删效果 |
| `POST` | `/sequences/{seq}/transitions` | 加转场 |
| `PATCH` | `/sequences/{seq}/transitions/{transition_id}` | 改时长/对齐 |
| `DELETE` | `/sequences/{seq}/transitions/{transition_id}` | 删转场 |
| `POST` | `/sequences/{seq}/markers` | 加标记 |
| `PATCH` | `/sequences/{seq}/markers/{marker_id}` | 改标记 |
| `DELETE` | `/sequences/{seq}/markers/{marker_id}` | 删标记 |

效果目录响应：

```json
{
  "types": [
    {
      "type": "opacity",
      "label": "不透明度",
      "targets": ["video", "text"],
      "params": [
        { "name": "opacity", "type": "number", "min": 0, "max": 1, "default": 1 }
      ],
      "supports_keyframes": false
    },
    {
      "type": "audio_gain",
      "label": "音量",
      "targets": ["audio", "clip"],
      "params": [
        { "name": "gain_db", "type": "number", "min": -60, "max": 12, "default": 0 }
      ],
      "supports_keyframes": false
    }
  ]
}
```

加效果请求：

```json
{
  "type": "audio_gain",
  "params": { "gain_db": { "mode": "static", "value": -18.0 } },
  "expected_revision": 62
}
```

P1 收到 `{"mode":"keyframes"}` 返回 `EDITING_KEYFRAMES_NOT_SUPPORTED`。

加转场请求：

```json
{
  "track_id": "trk_v",
  "from_item_id": "itm_1a2b3c4d5e10",
  "to_item_id": "itm_1a2b3c4d5e11",
  "type": "cross_dissolve",
  "duration_ms": 500,
  "alignment": "center",
  "expected_revision": 62
}
```

转场失败示例：

```json
{
  "detail": {
    "code": "EDITING_INSUFFICIENT_HANDLE",
    "message": "转场需要 250ms 右侧余量，素材不足",
    "current_revision": 62
  }
}
```

加标记请求：

```json
{ "time_ms": 6000, "name": "第二个镜头", "color": "yellow", "note": null, "item_id": null, "expected_revision": 62 }
```

### 5.6 版本、检查点与 change feed

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/versions` | 版本列表 |
| `POST` | `/versions` | 创建命名版本 |
| `POST` | `/versions/{version_id}/restore` | 恢复版本 |
| `DELETE` | `/versions/{version_id}` | 删除版本 |
| `GET` | `/checkpoints` | 检查点列表 |
| `POST` | `/checkpoints` | 创建检查点 |
| `POST` | `/checkpoints/{checkpoint_id}/restore` | 恢复检查点 |
| `DELETE` | `/checkpoints/{checkpoint_id}` | 删除检查点 |
| `GET` | `/changes?since_revision=&limit=` | 变更流 |

创建版本请求：

```json
{ "name": "粗剪 v1", "description": "按故事板铺完两个镜头，字幕待补", "expected_index_revision": 3 }
```

`expected_index_revision` 可选；不传则由服务端在锁内使用当前索引 revision。检查点创建同理。

创建版本响应：

```json
{
  "revision": 62,
  "index_revision": 3,
  "version": {
    "id": "ver_1a2b3c4d5e1f",
    "name": "粗剪 v1",
    "revision": 62,
    "snapshot_path": "snapshots/versions/ver_1a2b3c4d5e1f.json",
    "sha256": "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
    "created_at": "2026-12-05T07:00:00.000Z"
  }
}
```

恢复响应：

```json
{
  "revision": 63,
  "restored_from": { "type": "version", "id": "ver_1a2b3c4d5e1f", "revision": 62 },
  "warnings": []
}
```

变更流响应：

```json
{
  "since_revision": 60,
  "current_revision": 62,
  "changes": [
    {
      "revision": 61,
      "at": "2026-12-05T06:30:00.000Z",
      "actor": "user",
      "op": "add_effect",
      "summary": "给 A1 音频加 -18dB",
      "ops": [ "..." ],
      "changed": [ "..." ]
    }
  ]
}
```

### 5.7 workspace

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/workspace?client_id={client_id}` | 读视图状态 |
| `PUT` | `/workspace` | 写视图状态 |

PUT 请求：

```json
{
  "client_id": "desktop_8f3a2c",
  "state": {
    "active_sequence_id": "seq_1a2b3c4d5e0c",
    "active_storyboard_id": "sbd_1a2b3c4d5e09",
    "playhead": { "sequence_id": "seq_1a2b3c4d5e0c", "time_ms": 12000 },
    "timeline_view": { "zoom_px_per_second": 80, "scroll_ms": 0, "track_heights": {}, "snap_enabled": true, "ripple_mode": "off" },
    "selection": { "item_ids": [], "track_ids": [], "asset_ids": [] },
    "panel_layout": { "left_width_px": 320, "right_width_px": 360, "bottom_height_px": 280 }
  }
}
```

- workspace 不返回 revision；最后写入者胜出。
- 不存在的 client 返回空 state（200），不创建文件。

### 5.8 DTO 与错误规则

- `GET /editing` 返回 `storyboards` / `text_styles` / `transcripts`，减少前端额外请求。
- P1 mutation 响应保留 P0 的 `created_item` / `deleted_item_id`（主对象），新增 `created_items[]` / `deleted_item_ids[]` 表示联动/批量结果；P0 前端可继续读主对象，P1 前端优先读数组。
- 所有 item DTO 包含 `kind`、`timeline_start_ms`、`timeline_end_ms`、`duration_ms`、`speed`、`enabled`、`shot_id`、`linked_group_id`、`effects`。
- text item DTO 额外包含 `text`（content/role/style_id/language/speaker/source_ref）。
- 不返回 `relative_path`、`sha256`、`provenance`、`meta.last_write`、快照路径。
- 409 冲突返回 `changed[]`；如果 change log 断档返回 `EDITING_CHANGE_FEED_GAP`。
- 422 校验返回 `issues[]`，每项含 `path` / `message`。

---

## 6. 校验与业务规则

### 6.1 schema 与迁移

- `schema_version` major 必须是 1；P1 接受 `1.0`（迁移）和 `1.1`。
- 1.0 迁移必须幂等、先备份、失败不覆盖原文件。
- 1.1 顶层字段必须完整；P1 允许 `storyboards` / `text_styles` / `transcripts` 为空数组，但 `text_styles` 在迁移后至少一条。
- `items[]` 只允许 `kind=clip` / `kind=text`；`still` / `color` 返回 error（P2）。
- 未知字段继续 `extra="allow"` 保留。
- P1 不删除/重命名 P0 字段。

### 6.2 故事板

| 级别 | 规则 |
|---|---|
| error | `shots[].order` 从 1 开始、唯一、连续；增删后重排 |
| error | `duration_target_ms > 0`；`duration_range_ms[0] <= [1]` |
| error | `candidate_refs[].asset_id` 必须存在；`in < out`；区间在素材时长内（已知时） |
| error | `status=approved` 时 `approved_by/at` 必须有值 |
| warning | 故事板总目标时长超出 `duration_range_ms` |
| warning | 镜头没有候选区间 |
| warning | 候选区间与镜头目标时长偏差 > 20% |
| warning | 已批准故事板仍有 draft 镜头 |
| warning | 序列绑定的故事板 revision 落后于当前故事板 revision |

- `bind_sequence` 只允许绑定 `approved` 故事板。
- 从镜头铺片时，`shot_id` 必须存在于当前故事板（不要求是绑定 revision）。
- `reconcile_timeline` 不写文档，只返回对账结果。
- P1 不做自动候选检索/覆盖率评估。

### 6.3 转录与字幕

| 级别 | 规则 |
|---|---|
| error | transcript `asset_id` 必须存在 |
| error | segment `start_ms < end_ms`；按 start 排序且不重叠 |
| error | text item `content` 非空；`style_id` 必须存在 |
| error | text item 只能放在 `subtitle` 轨（P1）；`text.role` 只能是 `subtitle` |
| error | `duration_ms > 0`；`timeline_start_ms >= 0` |
| warning | 字幕重叠、超出安全区、行长超过 `max_chars_per_line` |
| warning | CPS 超过 `max_cps` |
| warning | 字幕时长低于 `min_duration_ms` 或高于 `max_duration_ms` |
| warning | 转录 `analysis_run_id` 不是当前 active run |

- 导入转录只读取 active run 且 `index_status=ready` 的分析结果；否则 409。
- `granularity` 必须是 `vad_segment`；P1 不假设词级时间。
- `generate_subtitles` 按字符比例分配时间；文本过长按标点/字符断句。
- `replace=true` 只删除同一 transcript 生成的字幕，不误删手工字幕（用 `source_ref.transcript_id` 判断）。
- SRT 导出按时间线顺序；空字幕轨导出空文件并给 warning。

### 6.4 A/V 联动与音频

| 级别 | 规则 |
|---|---|
| error | 联动组 `type="av"`，恰好包含一个 video item 和一个 audio item |
| error | 两个 item 必须属于同一序列、同一 asset |
| error | `source.in_ms/out_ms` 必须一致（P1 只支持同区间联动） |
| error | 删除/分割/修剪联动组时必须整组处理，不能留下单边；分割后左半保留原组、右半新建组，禁止一组出现 4 个 item |
| error | 轨道锁定或序列锁定时拒绝写；联动操作涉及锁定轨、或 `ripple_scope` 覆盖锁定轨时整体拒绝，不允许部分写入 |
| warning | 视频素材 `has_audio=false` 时 `link_audio=true` 不创建音频，返回 warning |
| warning | `has_audio=null` 时按“可能有音频”处理，允许手动解除 |

- 视频轨 clip 只负责画面；音频由 A1 联动片段负责。选中 V1 片段时 `<video>` 播放内嵌音频只是交互便利，不是最终混音模型；`link_audio=false` 时该视频的声音不进入成片模型。
- `link_audio=true` 创建 A1 片段，`linked_group_id` 指向新组。
- `linked=true` 的移动/修剪/分割：对组内所有 item 应用相同 delta；不同素材组拒绝。
- `ripple_scope=linked`：只移动联动组；`track`：整条轨；`all_tracks`：所有同步轨。
- `lift` 删除留空；`ripple` 删除后同轨后续前移；标记不移动。
- P1 不支持独立音频素材/音乐上传；A1 只放视频素材的音轨。
- P1 不做音频混合预览；选中 A1 片段时用 `<audio>` 播放素材音轨。

### 6.5 静态效果

| 级别 | 规则 |
|---|---|
| error | `type` 必须在 catalog |
| error | 参数名/类型/范围必须符合 catalog |
| error | P1 只接受 `mode="static"`；keyframes 返回 422 |
| error | 效果只能挂在 item 上（P1） |
| warning | 同一 item 同 type 重复添加时提示（允许） |

- 效果数组顺序即应用顺序。
- `opacity` 只用于 video/text；`audio_gain` 只用于 audio/clip；`color_correct` 只用于 video。
- P1 不渲染效果；只保证数据正确、可回读。

### 6.6 转场

| 级别 | 规则 |
|---|---|
| error | `from_item_id` / `to_item_id` 同轨、首尾相接 |
| error | `type` 与轨道类型匹配：video→`cross_dissolve`，audio→`audio_crossfade` |
| error | `duration_ms > 0`，且不超过两端可用 handle 的 2 倍 |
| error | 同一对切点只能有一个转场 |
| warning | 转场时长超过较短片段时长的 50% |
| warning | 音频交叉淡化超过 2s |
| error | 移动/切分/修剪不得破坏转场；会导致两端不再相邻或切点落入转场时拒绝，需先删转场；删除片段时关联转场一并删除并给 warning |

- 转场使用素材 handle，不改变 item 的 timeline 布局。
- `alignment`：`center` / `start` / `end`；P1 UI 默认 center。
- 删除片段时，关联转场一并删除并写 warning。
- P1 不渲染转场；只校验和持久化。

### 6.7 标记与轨道状态

| 级别 | 规则 |
|---|---|
| error | marker `time_ms >= 0`；name 1–80 字符 |
| error | color 只能是 `yellow` / `green` / `blue` / `red` / `purple` |
| error | 轨道 `state` 布尔值合法 |
| error | 轨道 locked 时拒绝该轨 item 写操作 |
| warning | marker 时间超出序列时长 |

- 标记锚定绝对时间，不随 ripple 移动。
- `solo` 是预览监听语义，P1 不做完整混音；先只持久化状态。
- `muted` / `hidden` 在 P1 选中片段预览里生效：静音音频片段/隐藏视频片段时给提示。
- 轨道锁定只阻止编辑，不阻止读取。

### 6.8 版本与检查点

| 级别 | 规则 |
|---|---|
| error | 快照 `project_id` 必须一致 |
| error | 快照 `schema_version` 必须可迁移/受支持 |
| error | sha256 必须与索引一致 |
| error | 快照路径必须在 `editing/snapshots/` 下 |
| error | 恢复后的 revision 必须单调递增，不能回退 |
| warning | 版本创建时 `review.json` / `workspace` 不进入快照 |
| warning | 快照 index 损坏时，版本列表为空并提示 |

- 版本/检查点创建不改 `meta.revision`；索引 `revision += 1`。
- 恢复是“把旧内容作为新版本写回”；不能把 revision 改回快照值。
- 恢复版本/检查点不恢复 workspace、评论、导出记录；也不删除素材文件，DB 中的 `media_files` 会在下次 GET 时重新同步为 assets。
- 保留策略：versions 全部；checkpoints 每 session 20 个/7 天；`.bak` 1 份；changes 10MB×5。

### 6.9 change feed 与幂等

| 级别 | 规则 |
|---|---|
| error | 每次成功写必须追加一条 change；`meta.revision` 与最后一条一致 |
| error | 幂等 key 命中时返回首次结果，不重复写 |
| error | change log 断档时返回 `EDITING_CHANGE_FEED_GAP` |
| warning | change log 损坏/缺失时，冲突响应只给 current revision |

- 409 `changed[]` 只来自 change log；没有日志时返回空数组并提示刷新。
- 幂等账本最多 512 条/24h；`meta.last_write` 为最后兜底。
- 变更流不包含 workspace 写；workspace 不进 revision。
- 变更流不包含版本创建/恢复本身（恢复会写一条 `restore`）。

### 6.10 workspace

| 级别 | 规则 |
|---|---|
| error | `client_id` 只允许 `[A-Za-z0-9_-]{1,64}` |
| error | state 必须是对象；序列/片段 ID 可以不存在（视图状态允许过期） |
| warning | state 超过 256KB 时截断/拒绝 |
| warning | workspace 文件损坏时丢弃并返回空对象 |

- workspace 不校验 revision，不参与冲突。
- 多客户端各自文件；最后写入者胜出。
- 不返回给 Agent；不进入快照。

### 6.11 revision 与时间戳

- `meta.revision`：任何 `project.json` 成功写 +1。
- `sequence.revision`：时间线/文本/联动/效果/转场/标记/轨道状态变化 +1。
- `storyboard.revision`：故事板/镜头/批准变化 +1。
- `transcripts[].revision`：转录/句段变化 +1。
- `text_styles` 没有独立 revision：样式变化只 bump `meta.revision`，不 bump sequence revision。
- `assets.revision`：素材同步/新增 +1。
- `snapshots/index.json` 的 `revision`：版本/检查点/索引变化 +1。
- `review.json` P2；P1 无。
- 所有成功写更新 `meta.updated_at`、目标实体 `updated_at`；新建 item 写 `created_at`。

---

## 7. 前端改造

### 7.1 工作台布局

P1 的 EditorView 从 P0 的“素材池 + 时间线 + 检查器”扩展为：

```text
┌────────────────────────────────────────────────────────────────────┐
│ ← 返回项目  毕业短片   已保存 · 版本 60        [版本] [上传]        │
├──────────────┬─────────────────────────────────────┬───────────────┤
│ 左栏 tabs    │ 预览播放器                          │ 右栏 tabs     │
│ 素材         │ [video / audio preview]             │ 片段          │
│ 故事板       ├─────────────────────────────────────┤ 效果          │
│ 转录         │ 时间线工具栏：分割 删除 联动 标记   │ 字幕          │
│              │ 时间标尺 + marker lane              │ 转场          │
│              │ V1 [clip][clip]                     │ 轨道          │
│              │ A1 [audio][audio]                   │ 版本          │
│              │ S1 [subtitle][subtitle]             │               │
└──────────────┴─────────────────────────────────────┴───────────────┘
```

- 左栏 tabs：素材 / 故事板 / 转录。
- 右栏 inspector tabs：片段 / 效果 / 字幕 / 转场 / 轨道 / 版本。
- 顶部：返回、项目名、保存状态、版本号、版本面板入口、上传。
- 时间线：V1 / A1 / S1 + marker lane；轨道头有锁定/静音/独奏/隐藏。
- P1 仍只有一条序列，不做序列选择器。
- 保留 P0 的冲突/恢复/空状态。

### 7.2 类型、API 与 Store

- [ ] **U1** 扩展 `frontend/src/types/editing.ts`：

```ts
export interface EditingStoryboard { id: string; name: string; revision: number; status: 'draft'|'approved'|'rejected'|'archived'; brief: string; platform: string; target_duration_ms: number; duration_range_ms: [number, number]; constraints: Record<string, unknown>; shots: EditingShot[]; approved_by: string|null; approved_at: string|null }
export interface EditingShot { id: string; order: number; intent: string; duration_target_ms: number; duration_range_ms: [number, number]; must_include: string[]; must_avoid: string[]; candidate_refs: EditingCandidateRef[]; status: 'draft'|'approved'|'rejected'; notes: string|null }
export interface EditingCandidateRef { asset_id: string; in_ms: number; out_ms: number; score: number|null; reason: string|null }
export interface EditingTextStyle { id: string; name: string; font: { family: string; size_px: number; weight: number; italic: boolean }; fill: { color: string; opacity: number }; stroke: { color: string; width_px: number; opacity: number }; background: { color: string; opacity: number; padding_px: number }; position: { x_pct: number; y_pct: number; anchor: 'center'|'left'|'right' }; alignment: string; line_height: number; max_chars_per_line: number; safe_area: { width_pct: number; height_pct: number }; animation: null }
export interface EditingTranscript { id: string; asset_id: string; language: string; source: 'analysis'|'asr'; analysis_run_id: string|null; timebase: { unit: 'ms'; granularity: 'vad_segment' }; revision: number; segments: EditingTranscriptSegment[] }
export interface EditingTranscriptSegment { id: string; start_ms: number; end_ms: number; text: string; speaker: string|null; confidence: number|null; analysis_utterance_id: string|null }
export interface EditingTextItem extends EditingItemBase { kind: 'text'; text: { content: string; role: 'subtitle'; style_id: string; language: string; speaker: string|null; source_ref: { transcript_id: string; segment_id: string }|null } }
export interface EditingEffect { id: string; type: string; enabled: boolean; params: Record<string, { mode: 'static'; value: number|string|boolean }> }
export interface EditingTransition { id: string; track_id: string; from_item_id: string; to_item_id: string; type: 'cross_dissolve'|'audio_crossfade'; duration_ms: number; alignment: 'center'|'start'|'end' }
export interface EditingLinkedGroup { id: string; type: 'av'; item_ids: string[] }
export interface EditingMarker { id: string; time_ms: number; name: string; color: 'yellow'|'green'|'blue'|'red'|'purple'; note: string|null; item_id: string|null }
export interface EditingVersion { id: string; name: string; description: string|null; revision: number; snapshot_path: string; sha256: string; created_by: string; created_at: string }
export interface EditingWorkspace { active_sequence_id: string; active_storyboard_id: string|null; playhead: { sequence_id: string; time_ms: number }; timeline_view: { zoom_px_per_second: number; scroll_ms: number; track_heights: Record<string, number>; snap_enabled: boolean; ripple_mode: 'off'|'lift'|'ripple' }; selection: { item_ids: string[]; track_ids: string[]; asset_ids: string[] }; panel_layout: Record<string, number> }
```

- [ ] **U2** 扩展 `EditingItem` 为 `EditingClipItem | EditingTextItem`；`EditingSequence` 增加 `storyboard_ref`、`transitions`、`linked_groups`、`markers`；`EditingProject` 增加 `storyboards`、`text_styles`、`transcripts`、`schema_version`，`recovered_from` 支持 `'snapshot'`；`EditingMutationResponse` 增加 `created_items` / `deleted_item_ids`，保留 P0 的 `created_item` / `deleted_item_id`；project/mutation 的 `recovered_from` 都支持 `'snapshot'`。
- [ ] **U3** 扩展 `frontend/src/api/editing.ts`：
  - storyboard：create/update/addShot/updateShot/deleteShot/validate/approve/bind/reconcile；
  - subtitles：importTranscript/updateSegment/generateSubtitles/exportSrt/updateTextStyle；
  - timeline：addItem/updateItem/split/delete/link/unlink/updateTrack/validate；
  - effects/transitions/markers；
  - versions/checkpoints/changes/workspace。
- [ ] **U4** 扩展 `frontend/src/stores/editing.ts`；如果过大，拆为：
  - `stores/editing.ts`（文档、时间线、保存、冲突）；
  - `stores/storyboard.ts`；
  - `stores/subtitles.ts`；
  - `stores/versions.ts`。
- [ ] **U5** 所有写操作继续生成 `idempotency_key`，`expected_revision` 取目标对象 revision（序列/故事板/转录/版本索引）。没有独立 revision 的对象：text_style 用 `meta.revision`，新转录导入用 `meta.revision`，workspace 不做 CAS。
- [ ] **U6** `utils/time.ts` 增加 `formatSrtTime(ms)` 和 `parseTimecode`；SRT 导出预览用。

### 7.3 故事板面板

- [ ] **U7** 新增 `frontend/src/components/editor/StoryboardPanel.vue`：
  - 显示当前故事板；没有则创建；P1 不做多故事板切换；
  - 镜头卡片列表：序号、意图、目标时长、状态、候选数、对账状态；
  - 新建/编辑/删除镜头；
  - 候选区间：从当前素材的标记区间/当前入出点添加；
  - “批准故事板”按钮（二次确认）；
  - “从候选铺到 V1”按钮。
- [ ] **U8** 镜头编辑表单字段：`intent`、`duration_target_ms`、`duration_range_ms`、`must_include`、`must_avoid`、`candidate_refs`、`status`、`notes`。
- [ ] **U9** 从镜头铺片：
  - 选候选 → 调用 `POST items`，带 `shot_id`、`source_in/out`、`timeline_start`（默认 V1 末尾）；
  - 若 `link_audio=true`，同时创建 A1 音频；
  - 成功后刷新对账状态，选中新片段。
- [ ] **U10** 对账面板：
  - 每镜头显示 landed/missing/deviation；
  - 缺失镜头高亮；
  - 点击镜头定位到关联 item 或候选素材；
  - P1 只读，不自动修复。
- [ ] **U11** 故事板与时间线绑定：
  - 显示 `sequence.storyboard_ref`；
  - 故事板 revision 落后时提示“故事板已更新，时间线仍基于第 N 版”；
  - P1 不自动重剪。

### 7.4 转录与字幕

- [ ] **U12** 新增 `frontend/src/components/editor/TranscriptPanel.vue`：
  - 选择素材 → “从分析结果导入转录”；
  - 句段列表：时间、文本、说话人；
  - 点击句段 seek 到素材时间；
  - 编辑文字/时间；
  - “生成字幕”按钮；
  - “导出 SRT”按钮。
- [ ] **U13** 生成字幕对话框：`max_chars`、`max_cps`、`min_duration`、`max_duration`、`gap`、是否替换旧字幕；确认后调用 API。
- [ ] **U14** 新增 `frontend/src/components/editor/SubtitleInspector.vue`：
  - 选中 text item 时，`PreviewStage` 用 HTML 叠加层按样式显示字幕（有视频时叠在当前画面，没有视频时用色块背景）；这是 UI 预览，不是最终渲染；
  - 显示选中字幕 item 的 content、时间、style；
  - 编辑 content（debounce 300–500ms）；
  - 选择样式；
  - 显示行长/CPS/重叠/安全区 warning；
  - “删除字幕”。
- [ ] **U15** 新增 `frontend/src/components/editor/SubtitleStyleEditor.vue`：
  - 字号、字重、填充色、描边、位置、对齐、最大行长；
  - 修改后调用 `PATCH /text-styles/{id}`；
  - 全片引用该样式的字幕同步更新。
- [ ] **U16** 时间线 S1：
  - 字幕块可选中、移动、修剪、分割、删除；
  - 拖动移动只改 `timeline_start_ms`；
  - 修剪改 `duration_ms`；
  - `TimelineCanvas` 按 `item.kind` 分支：clip 用 `source` + 派生时长，text 用 `duration_ms`；text 的 split 直接在时间线切点把 `duration_ms` 分成两段，不访问 `item.source`；
  - 与 V1 clip 的几何操作分开。
- [ ] **U17** 字幕 warning 在字幕检查器和时间线块上显示（黄色小点/边框），不阻断保存。
- [ ] **U18** P1 不做词级字幕、双语轨、动画字幕、烧录。

### 7.5 音频轨与 A/V 联动

- [ ] **U19** `TimelineCanvas` 支持 A1 音频片段：
  - 片段块显示素材名 + 时长 + 音量图标；
  - 选中、移动、修剪、分割、删除与 V1 一致；
  - 音频片段只能放 audio 轨。
- [ ] **U20** 选中联动组任一片段时：
  - 高亮同组另一个片段；
  - 移动/修剪/分割默认 `linked=true`；
  - 删除默认 `ripple_scope=linked`；
  - 时间线工具栏提供删除模式（留空 `lift` / 波纹 `ripple`）和作用域（`linked` / `track` / `all_tracks`），默认留空 + linked；
  - 检查器显示“已联动”与“解除联动”按钮。
- [ ] **U21** “解除联动”调用 unlink；解除后两个片段可独立移动，用于 J/L cut；P1 不做显式 offset 字段。
- [ ] **U22** 添加视频片段时提供“同时创建音频”开关，默认开启；`has_audio=false` 时禁用并提示。
- [ ] **U23** 音频检查器：
  - 显示 gain（dB）；
  - 添加 `audio_gain` 效果；
  - 删除效果；
  - 不做淡入淡出关键帧（P2）；音频交叉淡化用转场。
- [ ] **U24** 选中 A1 片段时，预览用 `<audio>` 播放素材音轨；选中 V1 片段时用 `<video>` 播放，不叠加 A1；A1 muted 时音频预览静音，V1 hidden 时显示“轨道已隐藏”提示。
- [ ] **U25** P1 不做独立音频上传、音乐库、TTS、降噪、EQ、压缩、闪避。

### 7.6 静态效果

- [ ] **U26** 新增 `frontend/src/components/editor/EffectInspector.vue`：
  - 列出当前 item 的效果；
  - “添加效果”下拉来自 catalog；
  - 参数用 number input/slider；
  - 启用/禁用、删除；
  - 显示“P1 只保存参数，预览不渲染效果”。
- [ ] **U27** 效果类型：
  - `opacity`：0–1；
  - `audio_gain`：-60–+12 dB；
  - `color_correct`：曝光/对比/饱和度/色温。
- [ ] **U28** 所有效果只支持静态值；UI 不显示关键帧按钮；后端拒绝 keyframes 时显示错误。

### 7.7 转场

- [ ] **U29** 时间线在相邻片段切点显示转场按钮/占位：
  - 点击切点 → 转场检查器；
  - 选择 `cross_dissolve` / `audio_crossfade`；
  - 设置时长（默认 500ms）；
  - 添加/删除。
- [ ] **U30** 转场检查器显示两端片段、可用 handle、错误（余量不足/不相邻）。
- [ ] **U31** 时间线块之间显示小转场图标；点击选中。
- [ ] **U32** P1 不渲染转场；预览仍是单片段。

### 7.8 标记与轨道状态

- [ ] **U33** 时间线标尺下增加 marker lane：
  - 点击 lane/按 `M` 在播放头加标记；
  - 标记点显示颜色和名称；
  - 点击标记 seek；
  - 右键/检查器编辑/删除。
- [ ] **U34** 轨道头增加按钮：
  - 锁定（阻止编辑）；
  - 静音（音频）；
  - 独奏（P1 只持久化，不做完整混音）；
  - 隐藏（视频/字幕）。
- [ ] **U35** 锁定轨道后，时间线拖拽/删除/分割禁用并提示；解锁恢复。
- [ ] **U36** 标记不随波纹删除移动；UI 文案说明“标记锚定绝对时间”。

### 7.9 版本、检查点与变更

- [ ] **U37** 新增 `frontend/src/components/editor/VersionPanel.vue`：
  - 版本列表：名称、revision、创建时间、创建者；
  - “创建版本”输入名称/描述；
  - “恢复”二次确认；
  - 删除版本（二次确认）；
  - 恢复成功后 `reload()`，保留 workspace。
- [ ] **U38** checkpoint 入口放在版本面板的“高级/调试”区：
  - 创建检查点；
  - 列出/恢复/删除；
  - 普通用户默认不展开。
- [ ] **U39** 冲突横幅升级：
  - 显示“另一个窗口改了 N 个字段”；
  - 展开显示 `changed[]` 的 path/actor/old/new（最多 10 条）；
  - 提供“刷新”按钮；
  - `CHANGE_FEED_GAP` 时只提示刷新。
- [ ] **U40** 可选“最近变更”小面板：读取 `GET /changes`，显示最近 20 条；P1 不做 diff 编辑器。
- [ ] **U41** 版本/检查点操作不改变当前编辑内容，除非用户点恢复；版本创建不打断编辑。

### 7.10 workspace 视图状态

- [ ] **U42** 前端生成 `client_id` 并存 localStorage；键 `storyforge.editor.client_id`。
- [ ] **U43** 打开编辑器：
  - 先 `GET /workspace?client_id=...`；
  - 恢复 active_sequence_id / active_storyboard_id / playhead / zoom / scroll / selection / track heights / panel layout；
  - 恢复后过滤不存在的 item/asset/track ID，并把 playhead clamp 到序列时长；空 workspace 回退 P0 localStorage 的 zoom，然后写回。
- [ ] **U44** 保存 workspace：
  - playhead/zoom/scroll/selection/track heights/panel layout 变化后 debounce 500ms；
  - 组件卸载/页面隐藏时 flush 一次（用 `fetch(..., {method: "PUT", keepalive: true})`，不要用只支持 POST 的 `sendBeacon`）；
  - 失败静默（不打断编辑），下次重试；
  - workspace 不参与保存状态/冲突提示。
- [ ] **U45** P1 仍不做多序列；workspace 的 active_sequence_id 只用于未来兼容。
- [ ] **U46** 不把 workspace 发送给 Agent/API 读取接口。

### 7.11 键盘、文案与视觉

- [ ] **U47** 键盘：
  - `Delete` / `Backspace`：删除选中（联动组按 scope）；
  - `S`：分割；
  - `Space`：播放/暂停；
  - `M`：在播放头加标记；
  - `L`：联动/解除联动（选中片段）；
  - `Escape`：取消选中；
  - 输入框/视频控件聚焦时不拦截。
- [ ] **U48** 关键文案：

| 位置 | 文案 |
|---|---|
| 故事板空状态 | “还没有故事板。先写几个镜头，或者直接从素材铺片。” |
| 故事板未批准 | “故事板还没批准，批准后才能绑定时间线。” |
| 故事板过期 | “故事板已更新，当前时间线仍基于第 N 版。” |
| 转录导入失败 | “这个素材还没有可用的分析结果，先完成内容分析。” |
| 字幕生成 | “会覆盖当前字幕轨上由这份转录生成的字幕，手工字幕不会删除。” |
| 字幕 warning | “这条字幕可能读得太快/太长。” |
| 效果 | “P1 只保存效果参数，预览暂不渲染。” |
| 转场 | “转场需要素材余量；余量不足时请缩短转场或换切点。” |
| 联动 | “这两个片段已联动，移动/删除会一起处理。” |
| 版本恢复 | “恢复会用这个版本覆盖当前时间线，当前未保存的修改会丢失。” |
| workspace | 不提示，静默保存。 |

- [ ] **U49** 视觉沿用 P0 设计令牌；新增故事板/字幕/效果面板使用同一套 panel/line/ember/steel/butter；不引入第二套主题。
- [ ] **U50** 时间线 A1 用 steel 系、S1 用 butter 系、V1 用 ember 系；转场/标记用小型几何标记。

### 7.12 P1 前端明确不做

- 不做多序列选择/复制/嵌套。
- 不做效果关键帧/曲线编辑器。
- 不做独立音频上传/音乐库/波形。
- 不做图片/文字卡/蒙版/抠像/画中画。
- 不做完整时间线连续播放/混音预览/渲染预览。
- 不做评论/审阅/审批流。
- 不做版本 diff 可视化。
- 不做自动故事板候选检索/覆盖率评估。
- 不做导出视频/字幕烧录。
- 不做 Agent 对话入口。

---

## 8. 测试与验收

### 8.1 后端测试

- [ ] **T1** `backend/tests/test_editing_migration.py`：
  - 1.0 文档迁移到 1.1；clip 数据、revision、时间不变；
  - 自动创建默认文本样式并写 `settings.default_text_style_id`；
  - 迁移备份存在；迁移幂等；
  - 迁移失败保留原文件。
- [ ] **T2** `backend/tests/test_editing_storyboard.py`：
  - 创建/更新/删除故事板与镜头；order 重排；
  - 校验/批准/绑定序列；
  - 从镜头铺片写 `shot_id`；
  - 对账：landed/missing/deviation/orphan；
  - 候选 asset/区间校验。
- [ ] **T3** `backend/tests/test_editing_subtitles.py`：
  - 从 active analysis run 导入转录；无分析 409；
  - 句段编辑；
  - 生成字幕：断句、时间分配、最小/最大时长、replace 只删本转录字幕；
  - 字幕样式更新；
  - SRT 导出内容与顺序；
  - 字幕 warning。
- [ ] **T4** `backend/tests/test_editing_linked.py`：
  - `link_audio=true` 创建 V1+A1+联动组；
  - `linked=true` 移动/修剪/分割作用于整组；
  - 删除 lift/ripple + linked/track/all_tracks；
  - unlink 后可单独移动；
  - 不同素材组拒绝。
- [ ] **T5** `backend/tests/test_editing_effects_transitions.py`：
  - 效果目录、静态参数、范围校验、keyframes 拒绝；
  - 转场同轨/相邻/handle 校验；
  - 添加/更新/删除转场；
  - 删除片段时转场清理。
- [ ] **T6** `backend/tests/test_editing_markers_tracks.py`：
  - 标记增删改；不随 ripple 移动；
  - 轨道状态持久化；locked 拒绝写；muted/hidden 状态。
- [ ] **T7** `backend/tests/test_editing_versions.py`：
  - 创建版本不改 `meta.revision`；索引 revision +1；
  - 版本列表/删除；
  - 恢复版本：内容、revision 单调、review/workspace 不受影响；
  - checkpoint 创建/恢复/保留；
  - 快照 sha 校验；损坏快照拒绝。
- [ ] **T8** `backend/tests/test_editing_changes.py`：
  - 每次成功写追加 change；
  - `since_revision` 过滤；
  - 409 `changed[]` 字段；
  - change log 断档；
  - 幂等账本命中不重复写。
- [ ] **T9** `backend/tests/test_editing_workspace.py`：
  - get/save workspace；
  - 多 client 隔离；
  - 损坏文件返回空；
  - workspace 不改变 `meta.revision`；
  - client_id 校验。
- [ ] **T10** `backend/tests/test_editing_api.py` 扩展：
  - 所有 P1 端点 happy path / 404 / 409 / 422；
  - 响应不含 `relative_path` / `provenance` / 快照路径；
  - `GET /editing` 返回 storyboards/text_styles/transcripts；
  - 409 `changed[]`。
- [ ] **T11** `backend/tests/test_storage_paths.py` 扩展：
  - snapshots/changes/workspace 路径在项目目录内；
  - `client_id` 非法拒绝；
  - 越界路径拒绝。

### 8.2 前端检查

- [ ] **T12** `cd frontend && npm run type-check` 通过。
- [ ] **T13** `cd frontend && npm run build` 通过。
- [ ] **T14** 手工验收（见 8.3）。
- [ ] **T15** P0 回归：添加/移动/修剪/分割/删除、冲突、`.bak` 恢复不回归。

### 8.3 手工验收

1. 打开一个 P0 项目（schema 1.0）：进入编辑器自动迁移到 1.1；clip 位置/入出点/revision 不变；`project.json.pre-1.1.*` 备份存在。
2. 故事板：创建 2 个镜头，添加候选区间，批准；从镜头 1 铺到 V1，clip 有 `shot_id`；对账显示 landed；删除该 clip 后对账显示 missing。
3. 转录：选择一个已分析素材，导入转录；句段列表出现；编辑一句文字；生成字幕到 S1；刷新后仍在。
4. 字幕：选一条字幕，改文字和样式；全片同样式字幕同步变化；导出 SRT，时间码和文本正确。
5. 音频/联动：添加视频 clip 且 `link_audio=true`；A1 出现音频片段；移动/修剪/分割/删除任一片段，另一片段跟随；解除联动后可单独移动音频。
6. 效果：给视频加 `opacity`，给音频加 `audio_gain`；改参数；刷新后仍在；keyframes 被拒绝。
7. 转场：在两个首尾相接的 clip 间加 `cross_dissolve`；handle 不足时提示；删除转场；音频切点加 `audio_crossfade`。
8. 标记/轨道：在 6 秒加标记；移动片段后标记不动；锁定 V1 后不能拖动；静音 A1 状态持久化。
9. 版本：创建“粗剪 v1”；继续编辑；恢复版本；时间线回到创建时，revision 比恢复前大；workspace 和版本列表不受影响。
10. change feed：两个标签页，A 修改后 B 用旧 revision 写入；B 收到 409，显示 changed 字段；刷新后可继续。
11. workspace：调整播放头/缩放/选中/轨道高度，刷新页面恢复；另一个浏览器 `client_id` 不共享。
12. P0 回归：上传、添加、移动、修剪、分割、删除、`.bak` 恢复仍正常。
13. P1 明确不做的功能没有出现在界面上。
14. `pytest`、`npm run type-check`、`npm run build` 全部通过。

### 8.4 验收标准

1. P0 文档自动迁移到 1.1，数据不丢，迁移可重复执行。
2. 故事板能创建/编辑/批准；从镜头铺片有 `shot_id`；对账能识别 landed/missing/deviation。
3. 转录能从分析 run 导入；字幕能生成/编辑/改样式/导出 SRT。
4. A/V 联动能创建；移动/修剪/分割/删除整组一致；解除后可独立移动。
5. 静态效果能增删改并持久化；keyframes 被明确拒绝。
6. 转场能添加/删除；handle 不足被拒绝。
7. 标记和轨道状态持久化；锁定轨道能阻止编辑。
8. 命名版本能创建/恢复；revision 单调递增；快照不包含 workspace/评论。
9. change feed 能返回变更；409 返回字段级冲突；断档有明确错误。
10. workspace 能按 client 恢复；不影响工程 revision。
11. P0 功能全部回归通过。
12. 所有 API 响应不含服务器路径。
13. P1 不做范围没有出现在界面上。

---

## 9. 实施顺序

1. **Phase 0：schema 1.1 与旁路底座**
   - 扩展 schema、迁移 1.0→1.1；
   - snapshot_store / change_log / workspace_store / idempotency；
   - `T1` / `T11`。
2. **Phase 1：故事板**
   - StoryboardService + API；
   - `shot_id` / `storyboard_ref` / 对账；
   - `T2`。
3. **Phase 2：转录与字幕**
   - 分析 run 导入转录；
   - 字幕生成、文本 item、样式、SRT；
   - `T3`。
4. **Phase 3：音频联动、效果、转场、标记、轨道**
   - link_audio / linked 操作 / ripple；
   - 静态效果、转场、标记、track state；
   - `T4` / `T5` / `T6`。
5. **Phase 4：版本、change feed、workspace**
   - 版本/检查点/恢复；
   - change feed + 409 diff + 幂等账本；
   - workspace；
   - `T7` / `T8` / `T9` / `T10`。
6. **Phase 5：前端与验收**
   - 左栏 tabs、右栏 inspector tabs、故事板/转录/字幕/效果/转场/标记/版本/workspace；
   - `T12` / `T13` / `T14` / `T15`；
   - 文档更新。

---

## 10. 本阶段明确不做

- 多序列、序列复制/重命名/嵌套/切换。
- 效果关键帧、动画、曲线编辑器、调色 LUT、蒙版、抠像。
- 独立音频上传、音乐库、TTS、降噪、EQ、压缩、闪避、响度归一化。
- 图片/文字卡/纯色片段、画中画、变换/裁切/旋转。
- 标题/下三分之一/片尾字幕（P1 只做 `role="subtitle"`）。
- 多文本样式管理（P1 只编辑默认样式）。
- 完整时间线连续播放、混音预览、波形、缩略图。
- 评论/审阅/审批流、`review.json`。
- 版本 diff 可视化、序列级快照、版本审批。
- 自动候选检索、覆盖率评估、故事板 diff、导演/剪辑 Agent。
- 导出视频、字幕烧录、渲染队列、QC。
- 多用户/登录/权限/远程协作。
- 文件拆分（manifest + 每序列文件）、schema 2.0。
- ripple delete range、slip/slide/roll、变速、定格、倒放。
- `merge/`、`relink_asset`、素材删除。

---

## 11. 风险与注意事项

| 风险 | 影响 | 应对 |
|---|---|---|
| P1 范围大 | 交付周期长 | 按 Phase 0→5 推进；每阶段独立验收；不跨阶段扩范围 |
| 1.0→1.1 迁移失败 | 打不开 P0 项目 | 先备份；迁移失败保留原文件；测试覆盖 |
| 旧 P0 客户端读 1.1 | 可能不识别 text item | P1 取代 P0；文档注明 P0 客户端不保证读 1.1 |
| 转录只有 VAD 句段 | 字幕不能按词级对齐 | UI/文档明确 `vad_segment`；P2 再引入词级 |
| 字幕生成断句差 | 阅读体验差 | 按标点/字符断句；CPS/行长 warning；允许手工改 |
| A/V 联动一致性 | 半删/错位 | 所有操作整组事务；校验同素材/同区间；测试覆盖 |
| 波纹删除影响面 | 意外移动内容 | 显式 mode/scope；dry-run 不做 P1；UI 显示影响数量 |
| 效果/转场不渲染 | 用户以为没生效 | UI 明确“只保存参数，P2 渲染”；数据可回读 |
| 转场 handle 不足 | 加不上 | 校验并给出可执行提示；UI 显示可用余量 |
| 版本快照占用磁盘 | 项目变大 | 完整快照 + sha；版本手动创建；保留策略 |
| 恢复版本覆盖当前 | 用户丢工作 | 二次确认；恢复前可先建版本/检查点 |
| change log 断档 | 冲突无字段 diff | 返回 `EDITING_CHANGE_FEED_GAP`，前端刷新 |
| workspace 多客户端 | 状态互相覆盖 | 按 client_id 分文件；最后写入者胜出 |
| workspace 写失败 | 视图不恢复 | 静默失败，不阻塞编辑；下次重试 |
| 前端复杂度 | 组件膨胀 | 拆面板/store；统一类型与 API |
| P0 回归 | 新功能破坏旧编辑 | T15 必须通过；P1 不改 P0 字段语义 |
| 多 worker 部署 | 文件锁/索引竞争 | P1 单 worker；快照/索引共用项目锁；未来 DB 锁 |

---

## 12. 关键术语

| 术语 | 含义 |
|---|---|
| 故事板 / 镜头 | 导演意图的结构化表达；镜头不等于时间线片段 |
| 候选区间 | 镜头可用的素材 source 区间，P1 手动添加 |
| 对账 | 比较故事板镜头和时间线实际 item |
| 转录 | 素材级句段文本，来自分析 run 或手工编辑 |
| 字幕片段 | S1 轨上的 `text` item，引用 style 和转录句段 |
| A/V 联动组 | 同一素材、同一区间的 V1 视频 + A1 音频 |
| 波纹删除 | 删除后同轨/同组后续片段前移 |
| 静态效果 | P1 只有常量参数，无关键帧 |
| 转场 | 切点上的叠化/音频交叉淡化，使用素材 handle |
| 标记 | 时间线绝对时间上的路标，不随片段移动 |
| 命名版本 | 项目级完整快照，给人回退 |
| 检查点 | Agent/调试用快照，自动/半自动保留 |
| change feed | `changes.jsonl`，字段级变更审计 |
| workspace | 播放头/缩放/选中/布局等视图状态 |
| schema 1.1 | P1 工程文档版本，兼容 1.0 迁移 |

---

## 13. 开发完成定义

- 第 4～7 节所有勾选项完成。
- 第 8.1 节后端测试全部通过。
- 第 8.3 节手工验收全部通过。
- P0 回归（T15）通过：添加/移动/修剪/分割/删除、冲突、`.bak` 恢复。
- `npm run type-check`、`npm run build` 通过。
- P0 文档自动迁移到 1.1，备份存在，数据不丢。
- 故事板、字幕、A/V 联动、静态效果、转场、标记、版本、change feed、workspace 均可端到端使用。
- 所有 API 响应不含服务器路径。
- 更新 `README.md`、`docs/architecture.md`、`docs/[doc]editing-project-file-design.md` 中与 P1 相关的文件布局/API/schema 说明。
- 不引入 P2 功能；不修改分析引擎和数据库表。

---

> 本清单是 P1 的实施边界。开发时如果发现某项必须超出 P1，先回到本文档确认，再决定是推迟到 P2 还是调整 P1；不要在实现中静默扩大范围。