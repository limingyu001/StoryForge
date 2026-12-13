# StoryForge 剪辑工作台工程文件设计

> **归档说明**：本文是历史设计（schema 1.0），不代表当前实现。当前工程文档说明见 [../architecture.md](../architecture.md)。

> 版本：v1.0 · 2026-12-03
> 范围：工作台内一个剪辑项目的持久化工程文件——当前状态、旁路快照、写入协议、校验规则，以及它与数据库、素材文件、Agent 工具之间的关系。
> 不在范围：HTTP 路由命名、Vue 组件实现、FFmpeg 渲染实现、数据库表结构、Agent 工具 description 全文。
> 配套文档：`docs/architecture.md`（项目目录与分层）、`docs/[doc]editing-operation-review.md`（剪辑操作语义与 P0 工具集）、`docs/表说明.md`（数据库表与 ID/时间约定）。

---

## 0. 结论摘要

先给结论。后文逐条展开。

1. **工程文件是一个 JSON 文档，不是一个数据库。** 当前编辑状态全部落在 `storage/projects/{project_id}/editing/project.json`。数据库继续负责项目、素材、分析任务；工程文件只负责“剪辑成什么样”。
2. **一个工程文件覆盖整个工作台项目。** 里面有素材库、故事板、多条序列（横屏版、竖屏版、不同平台版）、文本样式和转录。序列是时间线，故事板是导演意图，两者通过 `storyboard_ref` 和片段上的 `shot_id` 建立可追溯的绑定。
3. **单个主文件 + 旁路目录。** `project.json` 只保存当前状态；命名版本和 Agent checkpoint 放在 `snapshots/`，变更流放 `changes.jsonl`，视图状态放 `workspace/`，评论放 `review.json`。主文件不会随历史版本无限膨胀。
4. **素材只引用，不复制。** 视频/音频/图片只记录 `media_id`、相对路径、校验和、probe 快照；分析结果只记录 `run_id`。真正的二进制和 `analysis_detail.json` 仍在原来的位置，避免同一份事实存两遍。
5. **时间坐标显式化。** 每个片段同时有“素材内时间”和“时间线时间”；所有时间用整数毫秒、半开区间 `[start, end)`；帧号由序列 `fps` 派生，不落盘。裁剪、移动、变速、转场都基于这套坐标。
6. **派生值不落盘。** 片段结束时间、序列总时长、间隙、帧号都由基础字段计算。文件里只保存“源输入”，避免两个值互相打架。
7. **revision 分两层。** `meta.revision` 是整个文档的写入序号；`sequence.revision` / `storyboard.revision` / `assets.revision` 是被编辑对象的乐观并发版本。Agent 写时间线时校验序列 revision，人类改了另一条序列不会误伤。
8. **写入只有一个入口。** 前端和 Agent 都不直接写文件，全部经过后端 `EditingService`：加锁 → 读 → 校验 → 内存中改 → 全量校验 → 原子替换 → 追加变更流。多步操作要么全成功，要么完全不动磁盘。
9. **视图状态绝不进工程文件。** 播放头、缩放、滚动、选中、轨道高度、面板布局放在 `workspace/<client>.json`，可以随时删除，不参与 revision、快照和 change feed。否则 Agent 的一次回滚会把人类的界面状态一起污染。
10. **文件要能被人读、被 Git diff、被未来版本迁移。** 固定字段顺序、UTF-8、两空格缩进、枚举小写下划线、ID 不透明、`schema_version` 语义化版本。未知字段按“保留或只读”处理，不静默丢弃。

一句话：**`project.json` 是剪辑结果的唯一可编辑真源；素材文件、分析结果、渲染产物、视图状态都在它之外，通过 ID 和相对路径被引用。**

---

## 1. 这份文件要解决什么

### 1.1 用户视角：关掉软件，明天还能接着剪

一个用户在工作台里做的事，最终都要能恢复：

- 我上传了三段采访、一首背景音乐，把它们拖到时间线上，剪掉了口误，加了字幕和转场。
- 我关掉软件，第二天打开项目，看到的应该还是那条时间线、那些片段、那些字幕，播放头可以不在原处，但内容不能丢。
- 我可能想试两种剪法：一版 16:9 发 B 站，一版 9:16 发抖音。两版共享同一批素材和同一个故事板，但时间线不同。
- 我可能让 Agent 先粗剪一版，自己再精修。Agent 改了什么、基于哪一版改的、我能不能退回去，都要能回答。

所以工程文件不是“导出结果”，而是**可继续编辑的工作状态**。它必须包含足够重建界面的信息，但不能包含界面本身。

### 1.2 系统视角：人、导演 Agent、剪辑 Agent 读写同一份事实

工作台有三类写入者：

| 写入者 | 典型动作 | 关注点 |
| --- | --- | --- |
| 人类用户 | 拖拽、裁剪、分割、打字幕、调音量 | 即时反馈、撤销、不丢工作 |
| 导演 Agent | 创建/修改故事板、映射镜头候选、验收时间线 | 意图结构化、可追溯、不直接剪时间线 |
| 剪辑 Agent | 按故事板铺片、修剪、加转场、生成字幕、导出 | 原子计划、并发安全、可回滚 |

三者共享同一份工程文档，但**不能共享同一套隐式状态**。工程文件的设计目标就是让“谁改了什么、基于哪一版、冲突怎么办”都有明确答案。

### 1.3 非目标

本期工程文件**不负责**：

- 存储视频/音频二进制。二进制在 `source/`、`assets/` 下，由存储服务管理。
- 存储分析证据库。`analysis_detail.json`、`search_index.json` 和向量在分析目录与数据库中。
- 存储渲染任务和成片。渲染任务在数据库/任务表，成片在 `renders/`。
- 存储运行时会话。播放、任务轮询、WebSocket 连接都是进程状态。
- 替代数据库。项目列表、素材列表、分析状态仍然以 PostgreSQL 为准。
- 支持多人实时协作（CRDT/OT）。当前设计是“单机单写者 + 乐观并发”，多人远程协作是后续演进。

### 1.4 术语速查

给不熟悉剪辑软件的读者：

| 术语 | 在本文里的含义 | 界面上的样子 |
| --- | --- | --- |
| 工程 / 项目 | 一个工作台项目，包含素材、故事板、多条时间线 | 项目详情页 |
| 素材 | 一段视频、音频、图片或文本材料 | 左侧素材池 |
| 序列 / 时间线 | 一条可播放的成片结构，包含轨道和片段 | 下方时间线区域 |
| 轨道 | 时间线里的一层，分视频、音频、字幕 | V1、A1、S1 |
| 片段 | 时间线上的一段内容，来自素材或文字 | 时间线里的彩色块 |
| 素材窗口 | 用的是素材内部哪一段，`source.in_ms` 到 `source.out_ms` | 片段两端的修剪手柄 |
| 时间线位置 | 片段放在成片第几秒，`timeline_start_ms` | 片段在时间线上的起点 |
| handle（余量） | 片段入出点之外、还没用到的素材，转场需要它 | 修剪时多留的一两秒 |
| 转场 | 两个片段之间的叠化、擦除等过渡 | 两个片段交界处的小图标 |
| 联动 | 视频片段和它的音频片段绑定在一起 | 视频块和音频块一起被选中 |
| 波纹删除 | 删掉片段后，后面的内容自动前移补上空隙 | 删除后时间线自动合拢 |
| 故事板 | 导演给出的镜头顺序、意图、时长和约束 | 故事板/分镜面板 |
| 镜头 | 故事板里的一个叙事单元，不等于一个片段 | 故事板卡片 |
| 转录 | 对素材台词的文字记录，带时间 | 台词/字幕来源面板 |
| 关键帧 | 某个参数在时间上从 A 变到 B 的锚点 | 参数曲线上的小点 |
| 渲染 | 把时间线合成为最终视频文件 | 导出按钮 |

---

## 2. 设计原则

### 2.1 三层状态分离

这是整份设计最重要的一条。

| 层 | 内容 | 存放位置 | 是否进 revision | 是否进快照 | Agent 是否可见 |
| --- | --- | --- | --- | --- | --- |
| 项目数据 | 素材库、故事板、序列、片段、效果、字幕、转录 | `project.json` | 是 | 是 | 通过有界读接口 |
| 会话机制 | session、checkpoint、事务、幂等键、变更流 | `snapshots/`、`changes.jsonl`、`idempotency.json` | 独立 | checkpoint 单独存 | 是（受控） |
| 视图状态 | 播放头、缩放、滚动、选中、轨道高度、面板布局 | `workspace/<client>.json` | 否 | 否 | 否 |

判断标准很简单：**“换一个用户打开，这个状态还应不应该一样？”** 应该一样 → 项目数据；不应该一样 → 视图状态；只在一次 Agent 工作中有效 → 会话机制。

### 2.2 引用而非复制

工程文件里出现的是：

- `media_id`、`run_id`、`transcript_id`、`asset_id`
- 相对项目目录的路径（仅后端内部使用）
- 必要的缓存字段（时长、fps、分辨率）

不会出现：

- 视频文件本身
- 整份 `analysis_detail.json`
- 向量
- 渲染后的帧

这样做的代价是“打开文件时可能发现素材离线”，收益是“同一份事实只有一个来源”。离线状态由后端在打开时检查文件/数据库得出，作为运行时字段 `availability: "online" | "offline"` 返回，不写入工程文档；时间线内容不丢，用户可以重新链接。

### 2.3 派生值不落盘

以下值**不写入**文件，读取时计算：

- 片段 `timeline_end_ms`
- 序列 `duration_ms`
- 轨道上的间隙
- 帧号
- 转场实际占用的 handle
- 字幕阅读速度（CPS）

原因：一旦落盘，就必须保证“改了一个字段，所有派生字段同步更新”。漏一处就会出现“界面显示 12 秒、文件里写 13 秒”的问题。派生值只在 API 响应和前端视图模型里出现。

### 2.4 时间基准显式化

剪辑里最容易出错的是“这个 5000 是素材里的 5 秒，还是时间线上的第 5 秒”。

工程文件用字段名强制区分：

| 前缀 | 含义 | 示例 |
| --- | --- | --- |
| `source_*` 或 `source.in_ms/out_ms` | 素材内时间 | 从原视频第 12 秒开始用 |
| `timeline_*` | 序列时间线时间 | 放在成片第 42 秒 |
| `at_ms` + `basis` | 操作切点，必须说明基准 | `at_ms=8200, basis="timeline"` |
| `duration_ms` | 时长，不是时间点 | 字幕显示 2 秒 |

所有时间都是整数毫秒，半开区间 `[start, end)`。不写 `"00:00:12.5"` 这种字符串，时码只是 UI 显示格式。

### 2.5 人机同源、写入收口

人类在界面上的拖拽，和 Agent 的工具调用，最终必须落到同一组文档变更上。否则会出现两套语义：

- 人类拖动片段 → 前端直接改 JSON
- Agent `place_item` → 后端另一套逻辑改数据库/内存

本设计规定：**前端不直接写 `project.json`，Agent 也不直接读 `project.json`。** 所有写入经过 `EditingService`，所有读取经过有界视图接口。文件是存储格式，不是 API 契约。

### 2.6 可读、可 diff、可迁移

工程文件首先是给人排查问题用的，其次才是给程序解析的。

- UTF-8、无 BOM、`\n` 换行、两空格缩进、`ensure_ascii=false`。
- 固定顶层字段顺序，实体内部按 schema 顺序输出。
- 数组按稳定规则排序：轨道按 `index`，片段按 `timeline_start_ms`，素材按 `created_at` 再按 `id`。
- 不使用 `NaN`、`Infinity`；浮点数保留最多 6 位小数。
- 枚举值小写下划线：`cross_dissolve`、`ripple`、`editor_agent`。
- 每个实体都有稳定 ID，禁止“第 3 个片段”这种位置引用。
- `schema_version` 用 `major.minor`，迁移可追踪。

### 2.7 失败不产生半成品

一次保存要么完整成功，要么磁盘上的 `project.json` 保持原样。多步 Agent 计划在内存副本上执行，全部步骤成功并通过校验后才写盘。写入使用“临时文件 + 原子替换”，并保留上一份 `.bak`。崩溃后优先从 `.bak` 或最近快照恢复，绝不静默丢弃。

---

## 3. 文件布局与生命周期

### 3.1 目录

沿用 `architecture.md` 已预留的 `editing/`：

```text
storage/projects/project_<id>/
├── source/                          # 上传的原始视频/音频
├── analysis/                        # 分析引擎产物（已有）
├── assets/
│   ├── frames/                      # 关键帧/缩略图（预留）
│   └── audio/                       # 配乐、TTS、音效
├── editing/
│   ├── project.json                 # ★ 工程文档：当前唯一可编辑真源
│   ├── project.json.bak             # 上一次成功写入的副本
│   ├── .project.lock                # 单写者文件锁（运行时）
│   ├── changes.jsonl                # 追加式变更流（change feed）
│   ├── idempotency.json             # Agent 写操作幂等账本（有界）
│   ├── review.json                  # 评论/批注（旁路，独立 revision）
│   ├── workspace/
│   │   ├── <client_id>.json         # 视图状态，可丢弃
│   │   └── ...
│   └── snapshots/
│       ├── index.json               # 命名版本 + checkpoint 元数据
│       ├── versions/
│       │   └── ver_<12hex>.json     # 不可变完整快照
│       └── checkpoints/
│           └── ckp_<12hex>.json     # 不可变完整快照
├── renders/                         # 渲染产物（预留）
└── logs/
```

### 3.2 各文件职责

| 文件 | 是否可编辑 | 是否进快照 | 说明 |
| --- | --- | --- | --- |
| `project.json` | 是，唯一真源 | 是 | 素材库、故事板、序列、文本样式、转录 |
| `project.json.bak` | 否，自动生成 | 否 | 上一次成功写入的完整副本，崩溃恢复用 |
| `changes.jsonl` | 追加，不修改 | 否 | 每次成功写入一条 RFC 6902 风格变更记录 |
| `idempotency.json` | 是，有界清理 | 否 | `idempotency_key → 首次结果`，防重复插入 |
| `review.json` | 是 | 否 | 评论、批注、审批备注，独立 revision |
| `workspace/<client>.json` | 是 | 否 | 视图状态，可随时删除 |
| `snapshots/index.json` | 是，单写者 | 否 | 版本/检查点索引；条目只增不覆盖 |
| `snapshots/versions/*.json` | 否，不可变 | — | 命名版本的完整文档副本 |
| `snapshots/checkpoints/*.json` | 否，不可变 | — | Agent 检查点的完整文档副本 |

Snapshots 只保存 `project.json` 的完整副本，**不包含** `review.json`、`workspace/`、`changes.jsonl`、`idempotency.json`。这对应操作评审里的原则：checkpoint 只快照可编辑项目数据，不含评论、导出、视图状态。

### 3.3 数据库与工程文件的边界

| 事实 | 权威来源 | 工程文件里的角色 |
| --- | --- | --- |
| 项目名称、状态、创建时间 | `projects` 表 | `meta.name` 是展示缓存，打开时以数据库为准同步 |
| 素材文件列表、大小、上传时间 | `media_files` 表 | 通过 `media_id` 引用，`name/size/probe` 是缓存 |
| 分析任务状态、证据库、向量 | `analysis_runs` / `analysis_documents` / `analysis_chunks` | 只存 `run_id` 和 `analysis.status` 缓存 |
| 时间线、故事板、素材标记、字幕 | `project.json` | 唯一权威 |
| 评论、审批 | `review.json` + `snapshots/index.json` | 独立于时间线 |
| 渲染任务、成片 | 任务表 / `renders/` | 只存引用（后续） |
| 视图状态 | 浏览器 / `workspace/` | 不进工程文档 |

一条硬规则：**工程文件不复制分析证据，也不复制数据库状态。** 需要证据时，用 `run_id` + JSON Pointer 回查；需要项目状态时，查数据库。缓存字段只用于“数据库暂时不可用时仍能渲染时间线”，不作为判断依据。

### 3.4 创建、打开、保存、关闭

**创建项目（数据库层）**

1. `POST /api/projects` 创建 `projects` 行。
2. `LocalStorageService.create_project_structure()` 创建 `editing/`、`snapshots/` 等目录。
3. **不立即写 `project.json`**。空文档没有编辑价值，等第一次打开工作台或第一次写入时再引导生成。

**首次打开工作台**

1. `EditingService.ensure_document(project_id)`。
2. 如果 `project.json` 不存在：从数据库读取项目与 `media_files`，生成初始文档：
   - `schema_version: "1.0"`，`meta.revision: 1`。
   - 每个 `media_files` 记录生成一个 `ast_*` 素材；`probe` 尽力从已有分析元信息补齐，补不齐就留 `null`。
   - 生成一条默认序列 `seq_*`，带 `V1`（视频）、`A1`（音频）、`S1`（字幕）三条空轨道，`fps` 默认 30，分辨率默认 1920×1080。
   - 不自动生成故事板。
3. 如果 `project.json` 存在：校验 schema，检查引用，标记离线素材，读取该客户端的 `workspace`。
4. 把文档、派生视图、素材可用状态一起返回给前端。

**保存**

- 前端不保存整份 JSON。每次操作调用一个编辑 API，带上 `expected_revision`。
- 后端完成一次“读—改—校验—原子写”，返回新 revision 和受影响对象。
- 前端用返回值更新本地视图，不重新拉全量文档。
- 自动保存是后端行为：每次成功写入即已落盘。前端只需显示“已保存/保存中/冲突”。

**关闭**

- 关闭前不需要额外“保存”动作；最后一次写操作已经落盘。
- 保存 `workspace/<client>.json` 的视图状态（失败不影响工程）。
- 释放文件锁，清理临时文件。
- 未完成的 Agent 会话不自动回滚；由 checkpoint 显式恢复。

### 3.5 崩溃恢复

打开时按顺序尝试：

1. `project.json` 能解析、schema 受支持、通过结构校验 → 正常打开。
2. 否则尝试 `project.json.bak` → 恢复后立即以新 revision 写回 `project.json`，并在响应里报告 `recovered_from: "backup"`。
3. 否则尝试 `snapshots/index.json` 中最新且 sha256 匹配的快照 → 恢复并报告 `recovered_from: "snapshot"`。
4. 都没有 → 返回 `EDITING_DOC_UNRECOVERABLE`，不自动清空。由用户选择“从数据库重建”或“手动处理”。

临时文件 `*.tmp.*` 在启动或下次打开时清理。`.bak` 只保留一份，避免磁盘膨胀。

---

## 4. 顶层结构

### 4.1 骨架

```json
{
  "schema_version": "1.0",
  "document_type": "storyforge.editing_project",
  "project_id": "project_5de29b63b75c",
  "meta": {},
  "settings": {},
  "assets": { "revision": 1, "items": [] },
  "collections": [],
  "text_styles": [],
  "transcripts": [],
  "storyboards": [],
  "sequences": [],
  "extensions": {}
}
```

实体关系：

```text
project (project.json)
├── assets[] ──────────────< collections[].asset_ids
│     └── transcripts[] ──< transcript.segments[]
├── storyboards[] ────────< shots[]
└── sequences[] ──────────< tracks[] ──< items[] ──< effects[]
      ├── storyboard_ref ──> storyboards[].revision
      ├── transitions[]  ──> items[].id (同轨相邻)
      ├── linked_groups[] ──> items[].id
      └── markers[]
```

`items[].source.asset_id` 指向 `assets[]`；`items[].shot_id` 指向 `shots[]`；`text.style_id` 指向 `text_styles[]`；`text.source_ref` 指向 `transcripts[].segments[]`。

### 4.2 顶层字段

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `schema_version` | string | 是 | `major.minor`，当前 `1.0` |
| `document_type` | string | 是 | 固定 `storyforge.editing_project`，防止把别的 JSON 当工程打开 |
| `project_id` | string | 是 | 必须匹配 `^project_[a-f0-9]{12}$`，并与目录、数据库一致 |
| `meta` | object | 是 | 文档级元信息、revision、最后写入 |
| `settings` | object | 是 | 项目级创作默认值，不含 UI 偏好 |
| `assets` | object | 是 | 素材库：`revision` + `items[]` |
| `collections` | array | 是 | 选择集/素材夹，可为空 |
| `text_styles` | array | 是 | 可复用的字幕/标题样式 |
| `transcripts` | array | 是 | 素材级转录，可为空 |
| `storyboards` | array | 是 | 导演故事板，可为空 |
| `sequences` | array | 是 | 时间线，至少一条；首次打开自动创建 |
| `extensions` | object | 否 | 插件/实验字段的命名空间，见 15.3；不参与核心逻辑 |

### 4.3 `meta`

```json
{
  "name": "毕业短片",
  "description": null,
  "status": "active",
  "revision": 42,
  "created_at": "2026-12-01T09:00:00.000Z",
  "updated_at": "2026-12-03T06:30:12.481Z",
  "created_by": "user",
  "app_version": "0.1.0",
  "last_write": {
    "revision": 42,
    "transaction_id": "txn_1a2b3c4d5e1d",
    "idempotency_key": "agent-shot-02-place",
    "actor": "editor_agent",
    "result": { "created_item_ids": ["itm_1a2b3c4d5e11"] }
  }
}
```

| 字段 | 说明 |
| --- | --- |
| `name` | 展示名，1–120 字符；与数据库项目名同步，数据库为准 |
| `description` | 可选描述 |
| `status` | `active` / `archived`，只表示工程文档自身是否归档；产品状态仍看 `projects.status` |
| `revision` | 文档写入序号，从 1 开始，每次成功写入 +1 |
| `created_at` / `updated_at` | UTC ISO 8601，带毫秒和 `Z` |
| `created_by` | `user` / `director_agent` / `editor_agent` / `system` |
| `app_version` | 写入该版本的客户端/后端版本，用于排查 |
| `last_write` | 最近一次成功写入的摘要，用于幂等重试和审计；只保留一条 |

### 4.4 `settings`

```json
{
  "default_fps": 30,
  "default_resolution": { "width": 1920, "height": 1080 },
  "audio_sample_rate": 48000,
  "color_space": "sdr_rec709",
  "language": "zh-CN",
  "frame_snap": true,
  "default_text_style_id": "sty_1a2b3c4d5e05"
}
```

这些是**创作默认值**，不是 UI 偏好：

- 新建序列时继承 `default_fps` / `default_resolution`。
- 新建音频轨/音频素材时参考 `audio_sample_rate`。
- `frame_snap` 决定写操作是否默认吸附到帧网格；它是项目行为，不是个人界面开关。
- `default_text_style_id` 是新建字幕的默认样式。

缩放、滚动、播放头、面板布局**不在这里**，在 `workspace/`。

---

## 5. 通用约定

### 5.1 ID

所有实体 ID 都是不透明字符串，格式 `<prefix>_<12 位小写 hex>`。沿用现有 `project_<12hex>`、`media_<12hex>`、`run_<12hex>` 的风格。

| 实体 | 前缀 | 示例 |
| --- | --- | --- |
| 项目（数据库） | `project_` | `project_5de29b63b75c` |
| 素材文件（数据库） | `media_` | `media_997c4ac46904` |
| 分析 run（数据库） | `run_` | `run_c122b9c7734b` |
| 工程素材 | `ast_` | `ast_1a2b3c4d5e01` |
| 选择集 | `col_` | `col_1a2b3c4d5e22` |
| 故事板 | `sbd_` | `sbd_1a2b3c4d5e09` |
| 镜头 | `sht_` | `sht_1a2b3c4d5e0a` |
| 序列 | `seq_` | `seq_1a2b3c4d5e0c` |
| 轨道 | `trk_` | `trk_1a2b3c4d5e0d` |
| 片段 | `itm_` | `itm_1a2b3c4d5e10` |
| 效果实例 | `fx_` | `fx_1a2b3c4d5e16` |
| 转场 | `trn_` | `trn_1a2b3c4d5e18` |
| 联动组 | `lnk_` | `lnk_1a2b3c4d5e19` |
| 标记 | `mkr_` | `mkr_1a2b3c4d5e1a` |
| 文本样式 | `sty_` | `sty_1a2b3c4d5e05` |
| 转录 | `trs_` | `trs_1a2b3c4d5e06` |
| 转录句段 | `tseg_` | `tseg_1a2b3c4d5e07` |
| 版本 | `ver_` | `ver_1a2b3c4d5e1f` |
| 检查点 | `ckp_` | `ckp_1a2b3c4d5e20` |
| 评论 | `cmt_` | `cmt_1a2b3c4d5e21` |
| 会话 | `ses_` | `ses_1a2b3c4d5e1e` |
| 事务 | `txn_` | `txn_1a2b3c4d5e1d` |

规则：

- ID 在整个工程文档内唯一，跨实体也不复用。
- 生成后永不变；删除后不回收。
- 禁止位置引用（“第 3 个片段”“最后一条字幕”）。
- 引用必须使用完整 ID，不存数组下标作为持久引用。

### 5.2 时间

- 单位一律整数毫秒，字段名以 `_ms` 结尾。
- 区间一律半开 `[start, end)`；`start == end` 表示零长度，通常非法。
- 时间线从 0 开始，不允许负的 `timeline_start_ms`。
- 素材内时间从 0 开始，`source.in_ms < source.out_ms`。
- 时间戳（创建/更新时间）用 UTC ISO 8601，例如 `2026-12-03T06:30:12.481Z`。
- 不把时码字符串存进时间字段；时码只在 UI 显示层生成。

### 5.3 帧与吸附

序列有 `format.fps`。帧号是派生值：

```text
frame(t_ms) = floor(t_ms * fps / 1000 + 0.5)
```

反向换算：

```text
ms(frame) = floor(frame * 1000 / fps + 0.5)
```

重要：**不要累加每帧的毫秒数**。30fps 每帧约 33.333ms，累加会漂移。始终从绝对毫秒换算帧号。

`settings.frame_snap = true` 时，写操作默认把时间吸附到最近的帧网格；存储仍以毫秒为准。读取旧数据时如果发现不在网格上，产生 warning，不拒绝打开。

### 5.4 数值、布尔、枚举、null

| 规则 | 说明 |
| --- | --- |
| 整数 | 时间、像素、数量用整数；不要用 `12.0` 表示 12 |
| 浮点 | 只用于 `speed`、`opacity`、`score`、音量等；最多 6 位小数 |
| 禁止值 | `NaN`、`Infinity`、`-Infinity` |
| 布尔 | 用 `true/false`，不用 `0/1` |
| 枚举 | 小写下划线，如 `cross_dissolve`、`ripple_delete_range` |
| 缺省 | 可选字段“没有值”用 `null`，不要用空字符串代替 |
| 空数组 | 表示“没有”，不要用 `null` 表示空集合 |

### 5.5 路径

- 工程文件里的 `relative_path` 一律相对于 `storage/projects/{project_id}/`。
- 禁止绝对路径、盘符、`..`、符号链接越界。
- 路径只供后端内部使用，不通过公开 API 返回给前端或 Agent。
- `snapshot_path` 相对于 `editing/`，且必须位于 `snapshots/` 下。

### 5.6 排序与序列化

固定顺序让 diff 稳定、代码审查容易：

- 顶层：`schema_version`, `document_type`, `project_id`, `meta`, `settings`, `assets`, `collections`, `text_styles`, `transcripts`, `storyboards`, `sequences`, `extensions`。
- `assets.items`：按 `created_at` 升序，再按 `id`。
- `collections`：按 `created_at`，再按 `id`。
- `storyboards`：按 `created_at`，再按 `id`；`shots` 按 `order`。
- `sequences`：按 `created_at`，再按 `id`。
- `tracks`：按 `index` 升序，再按 `id`。
- `items`：按 `timeline_start_ms` 升序，再按 `id`。
- `effects`、`markers`、`transitions`：按创建顺序或 ID 排序，写入时保持稳定。
- 键顺序按 schema 定义输出；不依赖运行时字典顺序。

### 5.7 时间戳与 actor

- `created_at` / `updated_at` 使用 UTC，毫秒精度，`Z` 结尾。
- `actor` 取值：`user`、`director_agent`、`editor_agent`、`system`。未来多用户时可扩展为 `user:<id>`。
- 每次写入同时更新 `meta.updated_at` 和目标实体的 `updated_at`。
- `provenance.created_by` 记录创建者；`provenance.updated_by` 记录最后修改者（可选）。

---

## 6. 素材库 `assets`

### 6.1 它解决什么

用户在界面上看到的是“素材池”：每条视频有缩略图、时长、评分、标签、场记；“可用镜头”是一个选择集。工程文件要把这些决定持久化，否则第二天打开，昨天标过的“这条最好”就没了。

素材库不是时间线。它回答“我有什么、哪条好、哪段能用”；时间线回答“成片里用了哪一段、放在哪”。

### 6.2 结构

```json
"assets": {
  "revision": 8,
  "items": [
    {
      "id": "ast_1a2b3c4d5e01",
      "type": "video",
      "name": "采访_01.mp4",
      "source": {
        "kind": "uploaded",
        "media_id": "media_997c4ac46904",
        "relative_path": "source/采访_01.mp4",
        "sha256": null,
        "size_bytes": 183920112,
        "probe": {
          "duration_ms": 63420,
          "fps": 30,
          "width": 1920,
          "height": 1080,
          "rotation": 0,
          "has_audio": true,
          "audio_sample_rate": 48000,
          "audio_channels": 2,
          "vfr": false,
          "color_space": "sdr_rec709"
        }
      },
      "analysis": {
        "run_id": "run_c122b9c7734b",
        "status": "ready",
        "duration_ms": 63420
      },
      "text": null,
      "tags": ["采访", "正面"],
      "rating": 5,
      "flag": "pick",
      "notes": [
        {
          "id": "nte_1a2b3c4d5e1b",
          "at_ms": 12500,
          "text": "这条回答最自然",
          "created_at": "2026-12-02T03:15:00.000Z"
        }
      ],
      "marked_ranges": [
        {
          "id": "rng_1a2b3c4d5e1c",
          "in_ms": 12000,
          "out_ms": 18500,
          "label": "可用回答"
        }
      ],
      "created_at": "2026-12-01T09:10:00.000Z",
      "updated_at": "2026-12-02T03:15:00.000Z"
    }
  ]
}
```

### 6.3 字段说明

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `assets.revision` | int | 素材库版本；评分、标签、场记、标记区间、增删素材都会 +1 |
| `items[]` | array | 素材列表 |
| `id` | string | `ast_<12hex>` |
| `type` | enum | `video` / `audio` / `image` / `text` |
| `name` | string | 展示名，默认文件名，可改 |
| `source.kind` | enum | `uploaded`（用户上传）/ `generated`（TTS、渲染、分析产物）/ `linked`（外部引用） |
| `source.media_id` | string/null | 对应 `media_files.id`；上传素材必有 |
| `source.relative_path` | string/null | 相对项目目录的路径；`text` 素材可为 null |
| `source.sha256` | string/null | 内容校验和，重链接时校验 |
| `source.size_bytes` | int/null | 字节数 |
| `source.probe` | object/null | 技术参数快照；不是权威，渲染前应重新 probe |
| `analysis.run_id` | string/null | 该素材当前 active 分析 run |
| `analysis.status` | enum | `missing` / `queued` / `running` / `ready` / `failed`，缓存，以数据库为准 |
| `analysis.duration_ms` | int/null | 分析得到的时长，缓存 |
| `text` | object/null | 仅 `type=text`：`{content, language}` |
| `tags` | string[] | 自由标签 |
| `rating` | int/null | 0–5，null 表示未评分 |
| `flag` | enum/null | `pick` / `reject` / null |
| `notes` | array | 场记：时间点 + 文字 |
| `marked_ranges` | array | 过片时打的入出点，供铺片复用 |
| `created_at` / `updated_at` | string | UTC 时间戳 |

### 6.4 视频与音频素材

视频素材同时可能带音轨。时间线上可以：

- 作为 `clip` 放在视频轨：用画面。
- 作为 `clip` 放在音频轨：用声音。
- 同一素材在两条轨上各放一个片段，并用 `lnk_*` 组成联动组（A/V link）。

音频素材（配乐、音效、旁白）只允许放在音频轨。`source.probe` 对音频记录 `duration_ms`、`sample_rate`、`channels`、`loudness_lufs`（可选）。

`source.relative_path` 对上传视频通常是 `source/<file>`；对生成音频是 `assets/audio/<file>`。路径必须经过存储服务校验。

在线状态不落盘：打开时检查 `relative_path` 是否存在、`media_id` 是否仍能查到，返回 `availability`。离线素材不修改工程文件，只在前端标灰并提示重新链接；重新链接成功后更新 `source.relative_path` / `sha256`，`asset_id` 和所有片段引用保持不变。

### 6.5 图片素材

`type=image`，用于 Logo、水印、贴图、静帧。图片没有“素材内时间”，时间线上用 `still` 片段，靠 `duration_ms` 决定显示多久。`source.probe` 记录 `width`、`height`、`has_alpha`。

### 6.6 文本素材

`type=text` 表示可复用的文本材料：口播稿、开场白、文案、台词参考。它不是时间线片段：

```json
{
  "id": "ast_1a2b3c4d5e21",
  "type": "text",
  "name": "开场白文案",
  "source": null,
  "analysis": null,
  "text": {
    "content": "这些背景。我们从头再来。",
    "language": "zh-CN"
  },
  "tags": [],
  "rating": null,
  "flag": null,
  "notes": [],
  "marked_ranges": [],
  "created_at": "2026-12-02T03:20:00.000Z",
  "updated_at": "2026-12-02T03:20:00.000Z"
}
```

放到时间线上的标题/字幕是 `text` 片段，可以直接内联文字，也可以用 `source_ref` 指回文本素材或转录句段。这样既支持“每条字幕独立”，也支持“从文案批量生成”。

### 6.7 分析结果只引用

工程文件里**不保存** `analysis_detail.json` 的内容。素材记录只保存：

- `analysis.run_id`：当前 active run。
- `analysis.status`：前端显示“已分析/分析中/未分析”。
- `analysis.duration_ms`：避免打开时还要查一次数据库。

Agent 需要场景、台词、声音事件、帧描述时，调用 `get_asset` / `get_asset_segments` / `search_assets`，由后端回查数据库与证据 JSON。这样工程文件不会因为一份 10MB 的分析 JSON 变成 10MB。

### 6.8 素材整理：评分、标旗、场记、选择集

这些字段对应剪辑师“过片”的动作：

| 界面动作 | 文件变化 |
| --- | --- |
| 给素材打 5 星 | `assets.items[i].rating = 5`，`assets.revision += 1` |
| 标 Pick / Reject | `flag = "pick"` / `"reject"` |
| 在 12.5 秒写场记 | 追加 `notes[]` |
| 按 I/O 打一个可用区间 | 追加 `marked_ranges[]` |
| 把几条素材放进“可用镜头” | `collections[]` 增加/更新 `asset_ids` |
| 改素材显示名 | `name` 改变；`source.relative_path` 不变 |

评分、标旗、场记是**素材级**的，不属于某条时间线。同一个素材在横屏版和竖屏版里共享这些判断。

选择集：

```json
{
  "id": "col_1a2b3c4d5e22",
  "name": "可用镜头",
  "asset_ids": ["ast_1a2b3c4d5e01", "ast_1a2b3c4d5e02"],
  "range_refs": [
    { "asset_id": "ast_1a2b3c4d5e01", "range_id": "rng_1a2b3c4d5e1c" }
  ],
  "created_at": "2026-12-02T03:30:00.000Z",
  "updated_at": "2026-12-02T03:30:00.000Z"
}
```

---

## 7. 故事板 `storyboards`

### 7.1 为什么故事板要进工程文件

导演 Agent 的产出不能只是一段聊天记录。它必须变成结构化的镜头列表，剪辑 Agent 才能消费，人类才能验收，系统才能回答“剪完了有没有执行导演意图”。

故事板不是时间线：

- 故事板说“第 3 个镜头要 4 秒、必须出现人物正面、不要跳轴”。
- 时间线说“第 3 个镜头实际用了 `media_7` 的 12.0–18.0 秒，放在时间线 42.0 秒处”。

两者通过 `shot_id` 和 `storyboard_ref` 绑定。

### 7.2 结构

```json
{
  "id": "sbd_1a2b3c4d5e09",
  "name": "主故事板",
  "revision": 3,
  "status": "approved",
  "brief": "一条 60 秒的校园采访短片，开头用环境声建立氛围，中段用三段回答推进，结尾回到空镜。",
  "platform": "bilibili",
  "target_duration_ms": 60000,
  "duration_range_ms": [45000, 75000],
  "constraints": {
    "aspect_ratio": "16:9",
    "max_shots": 20,
    "tone": ["克制", "真实"]
  },
  "shots": [
    {
      "id": "sht_1a2b3c4d5e0a",
      "order": 1,
      "intent": "用采访对象的第一句回答开场，建立人物",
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
      "notes": "如果时长不够，可保留结尾停顿。"
    }
  ],
  "approved_by": "user",
  "approved_at": "2026-12-02T05:00:00.000Z",
  "created_at": "2026-12-02T04:00:00.000Z",
  "updated_at": "2026-12-02T05:00:00.000Z"
}
```

### 7.3 字段说明

| 字段 | 说明 |
| --- | --- |
| `revision` | 故事板版本；每次 `update_storyboard` / `update_shot` / `approve_storyboard` 成功 +1 |
| `status` | `draft` / `approved` / `rejected` / `archived` |
| `brief` | 导演对整体意图的自然语言描述 |
| `platform` | 目标平台，影响画幅、时长、字幕安全区 |
| `target_duration_ms` | 目标总时长 |
| `duration_range_ms` | 可接受时长区间 `[min, max]` |
| `constraints` | 结构化约束：画幅、镜头数、语气、必须包含/避免的元素 |
| `shots[].order` | 镜头顺序，从 1 开始，唯一 |
| `shots[].intent` | 这个镜头在叙事上要完成什么 |
| `shots[].duration_target_ms` | 目标时长 |
| `shots[].duration_range_ms` | 可接受时长区间 |
| `shots[].must_include` / `must_avoid` | 内容约束，供剪辑 Agent 判断 |
| `shots[].candidate_refs` | 导演/映射工具给出的候选素材区间与理由 |
| `shots[].status` | `draft` / `approved` / `rejected` |
| `approved_by` / `approved_at` | 人类批准后锁定为剪辑基线 |

### 7.4 与序列的绑定

序列通过 `storyboard_ref` 指向某个故事板的某个 revision：

```json
"storyboard_ref": {
  "id": "sbd_1a2b3c4d5e09",
  "revision": 3
}
```

为什么存 revision 而不是只存 ID：

- 故事板可以继续改，但已经剪好的时间线仍对应批准的那一版。
- `reconcile_timeline` 可以回答“时间线是基于故事板第 3 版剪的，故事板已经到第 5 版，哪些镜头需要重剪”。
- 不会出现“故事板一改，时间线自动被认为是过期的”这种模糊状态。

时间线片段通过 `shot_id` 记录它服务哪个镜头：

```json
{
  "id": "itm_1a2b3c4d5e10",
  "shot_id": "sht_1a2b3c4d5e0a",
  "provenance": {
    "created_by": "editor_agent",
    "rationale": "按 shot_01 的候选区间铺设",
    "deviation_reason": null
  }
}
```

允许一个镜头对应多个片段（B-roll、插入镜头），也允许片段没有 `shot_id`（人类自由剪辑）。对账时“缺失/多余/偏离”由工具计算，不在文件里预先写结论。

### 7.5 导演 → 剪辑的交接

导演 Agent 写故事板，剪辑 Agent 只读故事板。交接契约是：

1. 故事板有稳定 `id` + `revision`。
2. 每个镜头有 `intent`、时长目标/范围、内容约束、候选区间。
3. 剪辑 Agent 铺片时写 `shot_id` 和 `rationale`；偏离时写 `deviation_reason`。
4. 人类批准后 `status=approved`，对应 revision 成为时间线的基线。
5. 故事板改版不自动改时间线；由 `reconcile_timeline` 报告差异，人或 Agent 决定是否重剪。

---

## 8. 序列 `sequences`

### 8.1 序列是什么

序列就是用户看到的那条时间线。一个项目可以有多条：

- “主时间线 16:9”
- “抖音竖屏 9:16”
- “30 秒预告”
- “客户审阅版”

它们共享素材库和故事板，但轨道、片段、字幕各自独立。

```json
{
  "id": "seq_1a2b3c4d5e0c",
  "name": "主时间线 16:9",
  "revision": 12,
  "locked": false,
  "storyboard_ref": {
    "id": "sbd_1a2b3c4d5e09",
    "revision": 3
  },
  "format": {
    "fps": 30,
    "width": 1920,
    "height": 1080,
    "sample_rate": 48000,
    "color_space": "sdr_rec709"
  },
  "tracks": [],
  "transitions": [],
  "linked_groups": [],
  "markers": [],
  "effects": [],
  "created_at": "2026-12-01T09:20:00.000Z",
  "updated_at": "2026-12-03T06:30:12.481Z"
}
```

| 字段 | 说明 |
| --- | --- |
| `revision` | 序列版本；时间线内任何结构变化 +1 |
| `locked` | 锁定后拒绝写入（导出/审阅期间） |
| `storyboard_ref` | 绑定的故事板与 revision；可为 null |
| `format` | 时间基准与输出格式；`fps` 决定帧网格 |
| `tracks` | 轨道数组，见 8.2 |
| `transitions` | 转场数组，见 8.4 |
| `linked_groups` | A/V 联动组，见 8.3.4 |
| `markers` | 时间线标记，见 8.6 |
| `effects` | 序列级主效果链（可选，P2） |

`duration_ms` 不落盘，由所有片段的 `timeline_end_ms` 最大值派生。

### 8.2 轨道 `tracks`

```json
{
  "id": "trk_1a2b3c4d5e0d",
  "type": "video",
  "name": "V1",
  "index": 0,
  "state": {
    "locked": false,
    "muted": false,
    "solo": false,
    "hidden": false
  },
  "effects": [],
  "items": []
}
```

| 字段 | 说明 |
| --- | --- |
| `type` | `video` / `audio` / `subtitle` |
| `index` | 同类型轨道内的层叠顺序；视频轨 `index` 越大越在上层 |
| `state.locked` | 锁定后不能增删改该轨片段 |
| `state.muted` | 音频静音；影响预览与导出 |
| `state.hidden` | 视频隐藏；影响预览与导出 |
| `state.solo` | 仅监听/监看，**不影响导出**，避免“导出后和预览不一样” |
| `effects` | 轨道级效果链（如整轨调色、整轨降噪） |
| `items` | 片段数组，按 `timeline_start_ms` 升序 |

轨道顺序规则：

- `tracks[]` 按 `index` 升序排列，再按 `id`。
- `index` 在**同类型**轨道内唯一；视频 V1/V2 的 index 可以是 0/1，音频 A1/A2 也可以是 0/1。
- `subtitle` 轨不参与画面层叠，`index` 只决定 UI 顺序。

存储上片段嵌套在 `tracks[].items[]`，不重复写 `track_id`，避免“片段说在 A 轨、数组却在 B 轨”的不一致。服务读取后构建 `item_id → track_id` 索引；工具层的 `place_item(track_id=...)` 在写入时做数组迁移。

### 8.3 片段 `items`

片段是时间线上最小的可编辑对象。按内容分四种 `kind`：

| `kind` | 用途 | 时间来源 | 必填字段 |
| --- | --- | --- | --- |
| `clip` | 视频/音频素材的一段 | 素材内入出点 + 速度 | `source` |
| `still` | 图片 | 显示时长 | `asset_id`, `duration_ms` |
| `text` | 标题/字幕/文字卡 | 显示时长 | `text`, `duration_ms` |
| `color` | 纯色底/黑场 | 显示时长 | `color`, `duration_ms` |

#### 8.3.1 公共字段

```json
{
  "id": "itm_1a2b3c4d5e10",
  "kind": "clip",
  "name": null,
  "timeline_start_ms": 0,
  "speed": 1.0,
  "enabled": true,
  "linked_group_id": "lnk_1a2b3c4d5e19",
  "shot_id": "sht_1a2b3c4d5e0a",
  "effects": [],
  "provenance": {
    "created_by": "editor_agent",
    "updated_by": "user",
    "rationale": "按 shot_01 的候选区间铺设",
    "deviation_reason": null
  },
  "created_at": "2026-12-02T06:00:00.000Z",
  "updated_at": "2026-12-02T06:10:00.000Z"
}
```

| 字段 | 说明 |
| --- | --- |
| `timeline_start_ms` | 片段在时间线上的起点 |
| `speed` | 播放速度；`clip` 有效，其他 kind 必须为 1.0 |
| `enabled` | false 时预览/导出跳过该片段，但不删除 |
| `linked_group_id` | 所属 A/V 联动组；可为 null |
| `shot_id` | 对应故事板镜头；可为 null |
| `effects` | 片段级效果链 |
| `provenance` | 谁创建、为什么、是否偏离故事板 |

#### 8.3.2 `clip`：素材片段

```json
{
  "id": "itm_1a2b3c4d5e11",
  "kind": "clip",
  "timeline_start_ms": 6000,
  "speed": 1.0,
  "source": {
    "asset_id": "ast_1a2b3c4d5e02",
    "in_ms": 30000,
    "out_ms": 36420
  }
}
```

时间计算：

```text
source_duration_ms = source.out_ms - source.in_ms
timeline_duration_ms = floor(source_duration_ms / speed + 0.5)
timeline_end_ms = timeline_start_ms + timeline_duration_ms
```

三个时间在界面上的关系：

```text
素材时间轴:  0s ─────────── 12s(in) ─── 18s(out) ─────────── 63.42s
                              └── 实际用了这 6 秒 ──┘

时间线:      0s ─────────── 42s(start) ─── 48s(end) ──────────
                              └── 放在成片的这里 ──┘
```

`timeline_end_ms` 不落盘。`source.in_ms` / `source.out_ms` 必须在素材时长范围内；素材离线时仍保留，校验给 warning。

这里的 `source` 是“素材窗口”，对应界面上的“这段素材从第 30 秒用到第 36.42 秒”。`timeline_start_ms` 是“放在成片第 6 秒”。这两个数字独立变化：

- 只移动 → 改 `timeline_start_ms`
- 只修剪头 → 改 `source.in_ms`
- 只修剪尾 → 改 `source.out_ms`
- 变速 → 改 `speed`，起点不变，终点变

#### 8.3.3 `still` / `text` / `color`

```json
{
  "id": "itm_1a2b3c4d5e14",
  "kind": "text",
  "timeline_start_ms": 500,
  "duration_ms": 2000,
  "speed": 1.0,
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
  }
}
```

| 字段 | 说明 |
| --- | --- |
| `duration_ms` | 显示时长，必填，>0 |
| `text.role` | `subtitle` / `title` / `lower_third` / `caption` / `note` |
| `text.style_id` | 引用 `text_styles[].id`；null 表示用项目默认样式 |
| `text.source_ref` | 可选，指回转录句段或文本素材，便于重定时/校对 |
| `still.asset_id` | 图片素材 ID |
| `color.value` | `#RRGGBB` 或 `#RRGGBBAA` |

字幕用 `text` + `role=subtitle` 放在 `subtitle` 轨；标题/文字卡同样用 `text`，可以放在视频轨或字幕轨，由 `role` 区分语义。

#### 8.3.4 联动组 `linked_groups`

```json
{
  "id": "lnk_1a2b3c4d5e19",
  "type": "av",
  "item_ids": ["itm_1a2b3c4d5e10", "itm_1a2b3c4d5e12"],
  "created_at": "2026-12-02T06:00:00.000Z"
}
```

- `type=av`：一个视频片段 + 一个音频片段，来自同一素材的同一区间。
- 联动组不是时间容器；每个片段仍各自保存 `timeline_start_ms` 和 `source`。
- 做 J-cut / L-cut 时，音频片段的 `timeline_start_ms` 可以比视频早/晚，联动组仍保留逻辑关系。
- 删除/移动时是否带动联动组，由操作的 `ripple_scope` 决定，不由文件隐式决定。

禁止在文件里存“联动偏移量”这种派生值；偏移 = 音频 `timeline_start_ms` - 视频 `timeline_start_ms`，读取时算。

#### 8.3.5 重叠与顺序

同一条轨道内：

- 片段按 `timeline_start_ms` 升序。
- 默认不允许重叠；需要叠化/转场时用 `transitions[]` 表达，而不是让两个片段在文件里重叠。
- 间隙（gap）不建对象；没有片段的时间段就是空隙。
- `enabled=false` 的片段仍占时间线位置，但不参与渲染。

### 8.4 转场 `transitions`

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
  "created_at": "2026-12-02T06:20:00.000Z"
}
```

规则：

- `from_item_id` 和 `to_item_id` 必须在同一轨道、首尾相接（`from.timeline_end_ms == to.timeline_start_ms`）。
- 转场使用两个片段在素材里的**余量（handle）**，不改变时间线布局。
- `alignment`：`center` / `start` / `end`，决定转场占用两侧 handle 的比例。
- 校验必须确认 handle 足够：`from.source.in_ms >= left_need`，`to.source.out_ms + right_need <= 素材时长`。
- 音频交叉淡化也是 `transitions`，`type=audio_crossfade`，作用在音频轨。
- 图片/文字/纯色片段没有素材 handle，MVP 不支持直接转场；用效果里的透明度/淡入淡出实现。

转场不落盘“实际占用多少毫秒的 handle”，由渲染器按 `duration_ms` 和 `alignment` 计算。

### 8.5 效果与关键帧

效果是**实例**，不是类型。类型目录由 `list_effect_catalog` 提供，工程文件只存实例和参数。

```json
{
  "id": "fx_1a2b3c4d5e17",
  "type": "color_correct",
  "enabled": true,
  "params": {
    "exposure": {
      "mode": "static",
      "value": 0.1
    },
    "saturation": {
      "mode": "keyframes",
      "extrapolation": "hold",
      "keyframes": [
        { "at_ms": 0, "value": 1.0, "ease": "linear" },
        { "at_ms": 6420, "value": 1.15, "ease": "ease_out" }
      ]
    }
  }
}
```

参数只有两种形态：

| `mode` | 含义 | 字段 |
| --- | --- | --- |
| `static` | 常量 | `value` |
| `keyframes` | 随时间变化 | `keyframes[]` + `extrapolation` |

关键帧：

- `effects[]` 的数组顺序就是效果链的应用顺序，渲染器按顺序执行；调色、LUT、模糊的先后会影响结果。
- `at_ms` 对**片段级效果**是片段内相对时间，0 = 片段 `timeline_start_ms`。
- 对**轨道级/序列级效果**是时间线绝对时间。
- 片段级关键帧不会在修剪片段头时自动平移；需要绑定具体画面时，由 `trim_item` / `split_item` 在操作层重算关键帧。
- 按 `at_ms` 升序，同一 `at_ms` 不允许重复。
- `ease`：`linear` / `step` / `ease_in` / `ease_out` / `ease_in_out`。
- `extrapolation`：`hold` / `linear`，默认 `hold`。

效果可挂在：

- 片段：`item.effects[]`
- 轨道：`track.effects[]`
- 序列：`sequence.effects[]`（P2）

效果实例的 `id` 全局唯一，后续 `set_effect_param` 用它定位。参数 schema、取值范围、是否支持关键帧由效果目录决定，不写进工程文件。

### 8.6 标记 `markers`

```json
{
  "id": "mkr_1a2b3c4d5e1a",
  "time_ms": 6000,
  "name": "第二个镜头",
  "color": "yellow",
  "note": null,
  "item_id": null,
  "created_at": "2026-12-02T06:25:00.000Z"
}
```

- `time_ms` 是时间线绝对时间。
- 标记锚定绝对时间，不随片段移动/波纹删除而移动。这是刻意的：剪辑师用标记标“段落 2 从这里开始”，它不应该因为前面删了一个镜头就跑掉。
- 需要跟随片段的注释用 `item_id` 或评论，不用标记。

### 8.7 派生值

以下值读取时计算，不落盘：

| 派生值 | 公式 |
| --- | --- |
| 片段时长 | `floor((source.out_ms - source.in_ms) / speed + 0.5)`（`clip`） |
| 片段结束 | `timeline_start_ms + timeline_duration_ms` |
| 序列时长 | `max(item.timeline_end_ms)`，空序列为 0 |
| 间隙 | 同轨相邻片段的 `next.start - prev.end` |
| 帧号 | `floor(ms * fps / 1000 + 0.5)` |
| 转场 handle 需求 | 由 `duration_ms` + `alignment` 计算 |
| 轨道有效片段 | 过滤 `enabled=true` 且轨道未隐藏/静音 |

### 8.8 多序列

一个项目多条序列时：

- 序列之间不共享片段对象；复制序列是深拷贝 + 新 ID。
- 素材库、故事板、转录共享。
- `sequence.storyboard_ref` 各自绑定，可以一条绑批准版、一条绑草稿版。
- 删除序列前必须确认没有导出任务引用它；删除是移除 `sequences[]` 中的对象，不删除素材。

---

## 9. 文本、字幕与转录

### 9.1 三层对象

| 层 | 对象 | 生命周期 | 例子 |
| --- | --- | --- | --- |
| 素材层 | `assets` 中 `type=text` | 长期，可复用 | 口播稿、文案 |
| 转录层 | `transcripts[]` | 素材级，可校对 | “采访_01 的 ASR 句段” |
| 时间线层 | `text` 片段 | 序列级，可随时改 | 第 2 秒出现的字幕 |

三层分开的原因：

- 转写属于素材，不属于某个片段。片段被修剪、分割后，转录不应该失效。
- 字幕属于时间线，可以独立于转录微调时间。
- 文本素材可以复用到多个序列。

### 9.2 转录 `transcripts`

```json
{
  "id": "trs_1a2b3c4d5e06",
  "asset_id": "ast_1a2b3c4d5e01",
  "language": "zh-CN",
  "source": "analysis",
  "analysis_run_id": "run_c122b9c7734b",
  "timebase": {
    "unit": "ms",
    "granularity": "vad_segment"
  },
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
  "created_at": "2026-12-02T02:00:00.000Z",
  "updated_at": "2026-12-02T02:10:00.000Z"
}
```

| 字段 | 说明 |
| --- | --- |
| `asset_id` | 转录属于哪个素材 |
| `source` | `analysis`（复用分析引擎 ASR）/ `asr`（独立转写） |
| `analysis_run_id` | 来源 run；重新分析后可用于判断是否过期 |
| `timebase.granularity` | 当前是 `vad_segment`，不是词级；字幕工具必须知道 |
| `revision` | 转录版本；改错别字、断句 +1 |
| `segments[].start_ms/end_ms` | 素材内时间，半开区间 |
| `segments[].analysis_utterance_id` | 回查 `analysis_detail.json` 的证据指针（实体 ID） |
| `confidence` | 可选，0–1 |

**时间精度警告**：当前分析引擎的 ASR 只到 VAD 句段，带约 200ms 留边，不是词级时间。工程文件显式写 `granularity: "vad_segment"`，禁止 Agent 假设可以按词切。未来引入词级时间时，用 `granularity: "word"` 并增加 `words[]`，属于 minor 版本扩展。

### 9.3 文本样式 `text_styles`

```json
{
  "id": "sty_1a2b3c4d5e05",
  "name": "默认字幕",
  "font": {
    "family": "Noto Sans SC",
    "size_px": 54,
    "weight": 600,
    "italic": false
  },
  "fill": { "color": "#FFFFFF", "opacity": 1.0 },
  "stroke": { "color": "#000000", "width_px": 4, "opacity": 0.9 },
  "background": { "color": "#000000", "opacity": 0.0, "padding_px": 0 },
  "position": { "x_pct": 50, "y_pct": 82, "anchor": "center" },
  "alignment": "center",
  "line_height": 1.25,
  "max_chars_per_line": 18,
  "safe_area": { "width_pct": 90, "height_pct": 90 },
  "animation": { "in": "fade", "out": "fade", "duration_ms": 150 }
}
```

样式是项目级资源，字幕片段只存 `style_id`。改样式会同时影响所有引用它的字幕，这是剪辑师期望的行为（“把全片字幕字号调大”）。需要单条覆盖时，在 `text` 片段里加 `style_overrides`（P2）。

样式编辑只 bump `meta.revision`，不 bump `sequence.revision`：它改变渲染观感，但不改变时间线结构。写入仍然经过文件锁，不会丢更新；只是 Agent 基于序列 revision 的 CAS 不会因“别人改了字幕字号”而冲突，这是合理的。

### 9.4 字幕片段

字幕是 `subtitle` 轨上的 `text` 片段：

- `role=subtitle`
- `content` 是显示文本
- `source_ref` 指回转录句段，便于“改字不回改时间”
- `duration_ms` 是显示时长，允许与转录句段略有出入
- 说话人、语言放在 `text` 对象里

字幕校验只产生 warning，不阻断保存：

- 单行超过 `max_chars_per_line`
- 阅读速度超过阈值（如 20 CPS）
- 显示时长低于最小值（如 800ms）
- 超出安全区
- 两条字幕重叠

这些是“质量问题”，不是“文件坏了”。

### 9.5 转录与字幕的同步

- 改转录文本 → 不自动改已生成的字幕；由 `retime_subtitles` / `generate_subtitles` 显式重跑。
- 改字幕时间 → 不回写转录；字幕是时间线对象。
- 重新分析素材 → 生成新 run；旧 transcript 保留，标记 `analysis_run_id` 过期，由工具决定是否重建。
- 字幕引用转录句段时，`source_ref` 是软引用；句段不存在时给 warning，不拒绝打开。

---

## 10. 版本、快照与检查点

### 10.1 为什么放旁路

版本历史如果把每一版都塞进 `project.json`，主文件会迅速膨胀，而且每次保存都要重写全部历史。更糟的是，快照会递归包含版本列表，恢复时容易把“版本元数据”也回滚。

所以：

- 主文件只保存**当前状态**。
- 版本/检查点是**独立完整快照**，不可变。
- 索引单独存元数据。

### 10.2 命名版本

命名版本是给人用的：“粗剪 v1”“客户确认版”“抖音版”。创建流程：

1. 获取文件锁。
2. 读取当前 `project.json`，记下 `meta.revision = R`。
3. 按规范序列化，写入 `snapshots/versions/ver_<12hex>.json`。
4. 计算 sha256。
5. 更新 `snapshots/index.json`，追加条目。
6. 释放锁。

创建版本**不改变** `meta.revision`，因为它没有修改工程内容。快照的 `revision` 记录它捕获的是哪一版。

索引条目：

```json
{
  "id": "ver_1a2b3c4d5e1f",
  "name": "粗剪 v1",
  "description": "按故事板铺完两个镜头，字幕待补",
  "scope": { "type": "project" },
  "revision": 42,
  "snapshot_path": "snapshots/versions/ver_1a2b3c4d5e1f.json",
  "sha256": "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
  "created_by": "user",
  "created_at": "2026-12-03T07:00:00.000Z",
  "approved": false,
  "approved_by": null,
  "approved_at": null
}
```

### 10.3 Agent 检查点

检查点是 Agent 的内部安全点，不是给人看的版本：

- 名字自动生成，如 `before-remove-silence-<timestamp>`。
- 关联 `session_id`，方便一次 Agent 工作的所有检查点归组。
- 有保留策略：每个 session 最多 N 个，或 7 天后清理。
- 不出现在普通用户的版本列表里，只在“Agent 操作历史/调试”中可见。

结构与命名版本相同，存在 `snapshots/checkpoints/`。

### 10.4 快照格式与范围

快照就是 `project.json` 在 revision R 的完整副本：

- **包含**：`schema_version`、`document_type`、`project_id`、`meta`、`settings`、`assets`、`collections`、`text_styles`、`transcripts`、`storyboards`、`sequences`。
- **不包含**：`review.json`、`workspace/`、`changes.jsonl`、`idempotency.json`、渲染任务。
- 快照文件本身不额外包一层 `snapshot` 字段，保持可以直接当工程文档读取和校验；元数据在 `index.json`。
- 快照写入后不可变；不覆盖、不修补。需要新版本就新建。

为什么用完整副本而不是 diff：

- 恢复路径最简单，不依赖中间版本链。
- 校验直接复用工程文档校验。
- 在 MVP 的文件规模下（通常 < 2MB），完整副本成本可接受。
- 未来文件变大时可引入“基础快照 + 增量 patch”，但那是 `schema_version` 2.0 的事。

v1.0 的命名版本是**项目级**的：快照包含素材库、故事板、文本样式、转录和所有序列。`scope` 字段预留 `sequence` 值，后续如果要做“只回滚某条时间线”，再增加序列级快照格式；当前不要用项目级快照假装序列级。

### 10.5 恢复

恢复版本/检查点：

1. 读快照，按当前应用支持的 schema 校验。
2. 校验 `project_id` 与当前项目一致。
3. 校验 `sha256` 与索引一致。
4. **不直接把 revision 改回旧值**。恢复后的文档：
   - `meta.revision = 当前 revision + 1`
   - 被恢复的 `sequence.revision = 当前该序列 revision + 1`
   - `storyboard.revision`、`assets.revision`、`transcript.revision` 同理，均取“当前值 + 1”，不采用快照里的旧 revision
   - `meta.updated_at` 更新
   - `meta.last_write` 写 `restore` 操作
5. 原子写回 `project.json`。
6. 追加变更流，记录 `restored_from: {type: "version", id: "...", revision: R}`。
7. `review.json`、`workspace/`、渲染任务不受影响。

revision 单调递增是硬不变量。恢复是“把旧内容作为新版本写回来”，不是“时间倒流”。否则 Agent 持有的 revision 会突然失效，冲突检测失去意义。

### 10.6 保留策略

| 类型 | 默认保留 | 清理时机 |
| --- | --- | --- |
| 命名版本 | 全部保留 | 用户手动删除；删除只删快照和索引条目 |
| checkpoint | 每 session 最近 20 个 | 创建新 checkpoint 时清理；或 7 天后 |
| `.bak` | 1 份 | 每次成功写入替换 |
| `changes.jsonl` | 最近 10MB 或 30 天 | 启动/写入时轮转，旧文件归档 |
| `workspace/` | 每客户端 1 份 | 可随时删除，不影响工程 |

磁盘配额建议：单项目快照目录超过 500MB 时提示用户清理；不在代码里静默删除命名版本。

### 10.7 撤销 / 重做

- 人类的 Ctrl+Z / Ctrl+Y 是**会话内**能力，不写入 `project.json`。
- 实现方式：前端/后端维护命令栈，每条命令带逆操作；或每次写前在内存里保留上一版文档，撤销时写回。
- 撤销本身也是一次写操作，会 bump revision。
- Agent 不使用通用 undo（可能撤销人类工作），使用 `checkpoint` + `restore_checkpoint`。
- 关闭应用后撤销栈不恢复；需要跨会话回退时用命名版本。

---

## 11. 并发、写入与一致性

### 11.1 revision 模型

| 版本字段 | 作用 | 何时 +1 |
| --- | --- | --- |
| `meta.revision` | 整份文档的写入序号 | 任何成功写入 `project.json` 的操作 |
| `assets.revision` | 素材库版本 | 增删素材、评分、标签、场记、标记区间、选择集变化 |
| `storyboards[].revision` | 单个故事板版本 | 该故事板的元信息或镜头变化 |
| `sequences[].revision` | 单条时间线版本 | 该序列的轨道/片段/效果/转场/标记变化 |
| `transcripts[].revision` | 单个转录版本 | 该转录的句段文本/时间/说话人变化 |
| `snapshots/index.json` 的 `revision` | 版本索引版本 | 创建/删除版本或检查点、审批状态变化 |
| `review.json` 的 `revision` | 评论版本 | 增删评论、回复、解决 |

写操作携带 `expected_revision`，语义是“我基于这个版本改”。校验目标是**被编辑对象**的 revision：

- 时间线操作 → `sequence.revision`
- 故事板操作 → `storyboard.revision`
- 素材库操作 → `assets.revision`
- 转录编辑 → `transcript.revision`

`meta.revision` 不作为时间线操作的 CAS 条件，否则两条不同序列的编辑会互相冲突。它在每次写入时自动 +1，用于变更流排序和快照定位。

### 11.2 单写者

所有写入经过 `EditingService`，每个项目一把锁：

- 进程内：`threading.RLock`，按 `project_id` 分桶。
- 跨进程：`editing/.project.lock` 文件锁（Windows `msvcrt.locking`，POSIX `fcntl.flock`）。
- 获取超时默认 5 秒；超时返回 `EDITING_PROJECT_BUSY`。
- 锁覆盖“读 → 改 → 校验 → 写 → 追加变更流”的完整窗口。
- 多 uvicorn worker 部署时，所有 worker 必须走同一把文件锁；未来分布式部署改用数据库 advisory lock 或独立编辑服务。

读操作可以不加写锁，但为了读到一致的文档，建议读 `project.json` 时检查 `meta.revision` 与 `changes.jsonl` 末尾是否一致；不一致则重试一次。

### 11.3 原子写

```text
1. 在 editing/ 下写 project.json.tmp.<uuid>
2. flush + fsync
3. 把当前 project.json 复制/重命名为 project.json.bak
4. os.replace(tmp, project.json)   # 同分区原子替换
5. fsync 目录（POSIX；Windows 尽力）
6. 追加 changes.jsonl
7. 更新 idempotency.json
```

失败处理：

- 步骤 1–4 失败：删除 tmp，`project.json` 保持原样，返回错误。
- 步骤 5 之后失败：文档已落盘；变更流/幂等账本可能缺失。记录 warning，启动时对账。
- 绝不先删旧文件再写新文件。

### 11.4 冲突

`expected_revision` 不匹配时返回 409，并给出可读 diff：

```json
{
  "code": "EDITING_REVISION_CONFLICT",
  "target": {
    "type": "sequence",
    "id": "seq_1a2b3c4d5e0c",
    "expected_revision": 42,
    "current_revision": 43
  },
  "changed": [
    {
      "path": "/sequences/0/tracks/0/items/1/timeline_start_ms",
      "old": 6000,
      "new": 7200,
      "actor": "user",
      "at": "2026-12-03T06:29:00.000Z"
    }
  ],
  "recovery": "调用 get_change_feed(since_revision=42) 读取变更，重新规划后用 expected_revision=43 重试"
}
```

原则：

- 不 last-write-wins。
- 不自动合并时间线结构变化。
- 冲突时告诉调用方“谁改了哪个字段、旧值/新值是什么、下一步怎么做”。
- 人类 UI 可以选择“覆盖/放弃/查看差异”；Agent 必须重新读、重新规划。

### 11.5 事务与 `apply_edit_plan`

多步编辑（例如“切分 → 删除中间段 → 合拢 → 加交叉淡化”）必须在一次事务里完成：

1. 取锁，读文档。
2. 校验目标 revision。
3. 深拷贝文档到内存。
4. 按顺序应用 steps；每步错误带 `step_index` 和 `op`。
5. 对结果做完整校验。
6. `dry_run=true`：返回结构化 diff（会创建/修改/删除什么、总时长变化），不写盘。
7. `dry_run=false`：bump revision、更新时间戳、写 `meta.last_write`。
8. 原子写 `project.json`。
9. 追加一条 changes 记录，`ops` 是合并后的 JSON Patch。
10. 更新幂等账本，释放锁。

任何一步失败 → 不写盘，revision 不变。这样不会留下“切开了但没删”的半成品。

如果一个计划同时修改多个有独立 revision 的对象（例如“新增一条音效素材 + 把它放到音频轨”），调用方应传 `expected_revisions` 映射（`assets`、`sequence`），事务开始时逐项校验。只传单个 `expected_revision` 时，默认它是主对象（通常是序列）的版本，其余变更必须是追加型或不改变既有对象语义的变更。

### 11.6 幂等

Agent 可能因为网络超时重试同一个写操作。防重复：

- 写操作接受 `idempotency_key`。
- 成功写入时，把 key 和结果摘要写进 `meta.last_write`，同时追加到 `idempotency.json`。
- 重试时：
  - key 等于 `meta.last_write.idempotency_key` → 直接返回 `meta.last_write.result`，标记 `idempotent_replay=true`。
  - key 在账本中 → 返回账本结果。
  - 都没有 → 正常执行。
- 账本有界：最多 512 条或 24 小时，超出清理最旧。
- 网络超时导致“文档写了但响应丢了”是最常见场景，`meta.last_write` 覆盖它。

### 11.7 变更流 `changes.jsonl`

每次成功写入追加一行：

```json
{
  "revision": 43,
  "at": "2026-12-03T06:30:12.481Z",
  "actor": "editor_agent",
  "session_id": "ses_1a2b3c4d5e1e",
  "transaction_id": "txn_1a2b3c4d5e1d",
  "op": "apply_edit_plan",
  "summary": "place shot_02, trim tail, add cross dissolve",
  "ops": [
    {
      "op": "replace",
      "path": "/sequences/0/tracks/0/items/1/timeline_start_ms",
      "value": 7200
    }
  ]
}
```

- 路径用 RFC 6901 JSON Pointer，与后端现有 `core/json_pointer.py` 一致。
- `ops` 用 RFC 6902 JSON Patch 语义，便于 `get_timeline_diff` 和前端应用补丁。
- 一行一条，追加写，不修改历史。
- 轮转：单文件超过 10MB 时重命名为 `changes.<timestamp>.jsonl`，新文件继续写；保留最近 5 个。
- `get_change_feed(since_revision)` 读对应范围；如果发现 revision 断档（文件被删/轮转丢失），返回 `EDITING_CHANGE_FEED_GAP`，让调用方重新读全量摘要。

### 11.8 校验时机

- **写入前**：结构 + 引用 + 语义校验；失败不写盘。
- **写入后**：可选地重新解析刚写的文件，确认可读；失败则从 `.bak` 恢复并报错。
- **打开时**：完整校验；warning 不阻止打开，error 阻止并进入恢复流程。
- **快照恢复时**：完整校验 + `project_id` + sha256。

---

## 12. 视图状态 `workspace`

### 12.1 内容

每个客户端一份，文件名 `<client_id>.json`：

```json
{
  "schema_version": "1.0",
  "client_id": "desktop_8f3a2c",
  "project_id": "project_5de29b63b75c",
  "updated_at": "2026-12-03T06:31:00.000Z",
  "active_sequence_id": "seq_1a2b3c4d5e0c",
  "active_storyboard_id": "sbd_1a2b3c4d5e09",
  "playhead": {
    "sequence_id": "seq_1a2b3c4d5e0c",
    "time_ms": 12000
  },
  "timeline_view": {
    "zoom_px_per_second": 80,
    "scroll_ms": 0,
    "track_heights": {
      "trk_1a2b3c4d5e0d": 72,
      "trk_1a2b3c4d5e0e": 56
    },
    "snap_enabled": true,
    "ripple_mode": "off"
  },
  "selection": {
    "item_ids": ["itm_1a2b3c4d5e10"],
    "track_ids": [],
    "asset_ids": []
  },
  "panel_layout": {
    "left_width_px": 320,
    "right_width_px": 360,
    "bottom_height_px": 280
  }
}
```

### 12.2 为什么分离

- 换一个用户/设备打开，播放头和缩放不应该互相干扰。
- Agent 的 revision、change feed、快照不应该因为“用户滚了一下时间线”而变化。
- 回滚版本时不应该把界面状态一起回滚。
- 视图状态可以随时丢弃，损坏不影响工程。

### 12.3 多客户端

- `client_id` 由前端生成并存在 `localStorage`，首次访问时创建。
- 同一用户多窗口 = 多个 client_id，各自保存视图。
- 没有 `client_id` 时用 `default`，仅用于兼容。
- `workspace/` 不参与文件锁的写事务；允许最后写入者覆盖自己的那份。
- 服务端不把 `workspace` 内容返回给 Agent。

### 12.4 评论旁路 `review.json`

评论和批注是审阅行为，不是时间线结构。放在独立文件，避免“加一条评论”导致序列 revision 变化：

```json
{
  "schema_version": "1.0",
  "project_id": "project_5de29b63b75c",
  "revision": 5,
  "comments": [
    {
      "id": "cmt_1a2b3c4d5e21",
      "sequence_id": "seq_1a2b3c4d5e0c",
      "item_id": "itm_1a2b3c4d5e11",
      "time_range": { "start_ms": 6200, "end_ms": 6700 },
      "text": "这里的转场有点突然，试试 800ms。",
      "author": "user",
      "status": "open",
      "replies": [],
      "created_at": "2026-12-03T07:10:00.000Z",
      "updated_at": "2026-12-03T07:10:00.000Z"
    }
  ]
}
```

规则：

- `revision` 独立递增，评论写操作只校验它，不校验 `sequence.revision`。
- `time_range` 是时间线绝对时间；`item_id` / `shot_id` 是上下文锚点，不改变时间的解释。片段移动后评论不自动跟随，避免“评论跟着错片段跑”。
- 评论可锚定时间码（`time_range`）、片段（`item_id`）或镜头（`shot_id`）。锚定片段被删除时，评论保留但标记 `orphaned=true`，不静默删除。
- 评论**不进入**版本快照和 checkpoint；恢复时间线不会回滚评论，但可能让评论锚点失效，UI 提示“原片段已不存在”。
- 审批结论（`approved` / `rejected`）记录在 `snapshots/index.json` 的版本条目上，不写在评论里。

---

## 13. 校验与不变量

### 13.1 三级校验

| 级别 | 内容 | 失败后果 |
| --- | --- | --- |
| 结构校验 | 必填字段、类型、枚举、ID 格式、唯一性 | error，拒绝写入/打开 |
| 引用校验 | `asset_id`、`style_id`、`storyboard_id`、`shot_id`、`item_id` 等是否存在 | error（软引用可降为 warning） |
| 语义校验 | 时间范围、重叠、handle、时长预算、字幕质量 | error 或 warning，按规则 |

实现建议：后端用 Pydantic v2 的 discriminated union（按 `item.kind`、`asset.type` 分派）建模，并导出 JSON Schema；前端从同一份 JSON Schema 生成 TypeScript 类型。不要后端一套 Pydantic、前端一套手写 interface，否则字段改名时一定漂移。

### 13.2 规则表

**error（阻断保存）**

| 规则 | 说明 |
| --- | --- |
| ID 唯一 | 所有实体 ID 在文档内唯一 |
| 引用存在 | `sequence.storyboard_ref.id` 存在；`item.source.asset_id` 存在；`text.style_id` 存在 |
| 素材类型匹配 | 视频轨不能放纯音频素材；音频轨不能放图片 |
| 片段顺序 | 同轨 `items` 按 `timeline_start_ms` 升序且不重叠 |
| 时间合法 | `source.in_ms >= 0`、`source.in_ms < source.out_ms`、`timeline_start_ms >= 0`、`duration_ms > 0` |
| 速度合法 | `speed > 0`，且不超过效果/渲染器支持范围 |
| 故事板镜头 | `order` 唯一；`duration_range_ms[0] <= [1]` |
| 转场相邻 | 转场两端同轨、首尾相接 |
| 联合组 | 组内片段都存在，且属于同一序列 |
| revision | 非负整数；写操作后严格递增 |
| schema | `schema_version` 受支持，`document_type` 正确 |
| 路径 | `relative_path` / `snapshot_path` 不越界 |

引用分硬/软两类：

- **硬引用**：缺了就剪不下去，必须 error。`item.source.asset_id`、`text.style_id`、`sequence.storyboard_ref.id`、`transition.from_item_id/to_item_id`、`linked_groups[].item_ids`。
- **软引用**：缺了只影响溯源/回查，给 warning。`item.shot_id`（镜头被删）、`text.source_ref.segment_id`（转录重建）、`notes[]` 的素材标记、`candidate_refs[].asset_id` 的离线素材。

**warning（允许保存，界面提示）**

| 规则 | 说明 |
| --- | --- |
| 素材离线 | `source.relative_path` 不存在或 `media_id` 查不到 |
| 超出素材范围 | `source.out_ms > 素材时长`（素材 probe 可能过期，仍允许保存但提示） |
| 未吸附帧 | 时间不在 `1000/fps` 网格上 |
| 字幕质量 | 行长、CPS、最短时长、安全区、重叠 |
| 故事板偏离 | 片段时长超出镜头 `duration_range_ms` |
| 缺失镜头 | 故事板某镜头没有对应 `shot_id` 的片段 |
| 分析过期 | 转录 `analysis_run_id` 不是当前 active run |
| 空序列 | 没有任何片段 |
| 轨道命名重复 | 仅提示，不影响渲染 |

### 13.3 错误报告

统一格式：

```json
{
  "code": "EDITING_SOURCE_RANGE_EXCEEDED",
  "level": "error",
  "path": "/sequences/0/tracks/0/items/1/source/out_ms",
  "message": "source.out_ms 超出素材时长 48120ms",
  "hint": "用 get_asset_segments 确认可用区间，或缩短片段"
}
```

`path` 用 JSON Pointer，前端可以定位到具体字段。`hint` 写给人和 Agent 的下一步建议，不写“操作失败”四个字。

### 13.4 关键不变量

1. `meta.revision` 只在成功写入后 +1；失败不变。
2. `sequence.revision`、`storyboard.revision`、`assets.revision`、`transcript.revision` 单调递增；恢复快照时也不回退。
3. `timeline_end_ms` 永远由 `timeline_start_ms + duration_ms` 派生，不落盘。
4. 所有时间区间半开 `[start, end)`。
5. 同一轨道默认不重叠；转场不改变时间线布局。
6. `assets` 只引用素材，不复制二进制。
7. 视图状态不进 `project.json`。
8. 快照创建不改变 `meta.revision`；恢复快照增加 revision。
9. 任何写操作都不能让文档处于“结构校验失败”的状态。
10. 工程文件的 `project_id` 必须与目录和数据库一致。

---

## 14. 加载、渲染与操作映射

### 14.1 打开流程

```text
前端打开项目
  → GET /api/projects/{id}/editing
  → EditingService.ensure_document()
      → 文件存在？校验 → 标记离线素材 → 读 workspace
      → 不存在？从数据库/bootstrap 生成
  → 返回：
      {
        document: 当前工程文档（或按视图裁剪的版本）,
        derived: { sequence_durations, item_ends, gaps, ... },
        assets_status: [{asset_id, online, analysis_ready}],
        workspace: 该客户端的视图状态,
        revision: meta.revision
      }
  → 前端渲染素材池、故事板、时间线、检查器
```

不建议把整份 `project.json` 原样返回给 Agent。人类前端可以拿完整文档（它需要渲染全部轨道）；Agent 走 `get_project_context` / `read_timeline` 等有界接口。

### 14.2 界面由文档渲染

| 界面区域 | 读取字段 | 派生/补充 |
| --- | --- | --- |
| 素材池 | `assets.items[]` | 缩略图 URL、分析状态、在线状态 |
| 素材详情 | `source.probe`、`analysis`、`notes`、`marked_ranges` | 场景列表、台词、帧图由分析接口提供 |
| 故事板面板 | `storyboards[]`、`shots[]` | 候选匹配、覆盖率由工具计算 |
| 时间线轨道 | `sequence.tracks[]` | 轨道高度来自 workspace |
| 时间线片段 | `items[]` + 派生时长 | 缩略图/波形按需加载 |
| 检查器 | 选中片段的 `source`、`effects`、`text` | 效果参数 schema 来自效果目录 |
| 播放器 | 所有 `enabled` 片段 + 转场 + 效果 | 渲染器合成 |
| 标记/评论 | `markers[]` / `review.json` | 评论独立加载 |
| 版本面板 | `snapshots/index.json` | 快照预览、diff |
| 保存状态 | `meta.revision`、前端 pending 状态 | — |

### 14.3 UI 操作 → 文档变更

| 用户在界面上的动作 | 文档变化 | 版本变化 |
| --- | --- | --- |
| 把素材拖到时间线 | 新建 `clip` 片段，写入 `source` 和 `timeline_start_ms` | `sequence.revision++`，`meta.revision++` |
| 拖动片段 | 改 `timeline_start_ms` | 同上 |
| 拖片段头/尾 | 改 `source.in_ms` / `source.out_ms` | 同上 |
| 按剃刀分割 | 原片段保留左半，新建右半片段 | 同上 |
| 删除片段（留空） | 移除片段，其他片段不动 | 同上 |
| 波纹删除 | 移除片段，后续同轨/联动片段前移 | 同上 |
| 调音量 | 在片段上新增/修改 `audio_gain` 效果 | 同上 |
| 加淡入淡出 | 效果参数加关键帧，或加音频转场 | 同上 |
| 加字幕 | 在字幕轨新建 `text` 片段 | 同上 |
| 改字幕文字 | 改 `text.content` | 同上 |
| 加转场 | `transitions[]` 新增条目 | 同上 |
| 锁定轨道 | `track.state.locked = true` | 同上 |
| 加标记 | `markers[]` 新增 | 同上 |
| 给素材评分 | `asset.rating` | `assets.revision++`，`meta.revision++` |
| 创建故事板/镜头 | `storyboards[]` / `shots[]` | `storyboard.revision++`，`meta.revision++` |
| 拖动播放头/缩放 | 只写 `workspace` | 不增加工程 revision |
| 创建命名版本 | 写快照 + 索引 | 不增加文档 revision |
| 导出 | 写渲染任务/产物 | 不增加文档 revision |

### 14.4 Agent 操作 → 文档变更

| Agent 工具 | 文档效果 | CAS 目标 |
| --- | --- | --- |
| `read_timeline` | 只读，返回有界视图 | — |
| `add_item` | 新建 `clip` / `still` / `text` | `sequence.revision` |
| `place_item` | 改 `timeline_start_ms` | `sequence.revision` |
| `trim_item` | 改 `source.in_ms/out_ms` | `sequence.revision` |
| `split_item` | 原片段 + 新片段 | `sequence.revision` |
| `delete_item` | 移除片段，必要时平移后续 | `sequence.revision` |
| `ripple_delete_range` | 批量移除/平移 | `sequence.revision` |
| `add_track` / `set_track_state` | 改 `tracks[]` | `sequence.revision` |
| `link_items` / `unlink_items` | 改 `linked_groups[]` / `linked_group_id` | `sequence.revision` |
| `add_transition` | 新增 `transitions[]` | `sequence.revision` |
| `add_effect` / `set_effect_param` | 新增/修改效果实例 | `sequence.revision` |
| `add_marker` | 新增 `markers[]` | `sequence.revision` |
| `update_shot` / `update_storyboard` | 改故事板 | `storyboard.revision` |
| `link_item_to_shot` | 改片段 `shot_id` / `provenance` | `sequence.revision` |
| `rate_asset` / `tag_asset` / `add_asset_note` | 改素材库 | `assets.revision` |
| `transcribe_asset` | 新建/更新 `transcripts[]` | `transcript.revision` |
| `generate_subtitles` | 新建多个 `text` 片段 | `sequence.revision` |
| `apply_edit_plan` | 一次事务内多步 | `sequence.revision` |
| `checkpoint` | 写快照 + 索引 | 不增加文档 revision |
| `create_version` | 写快照 + 索引 | 不增加文档 revision |
| `get_change_feed` | 读 `changes.jsonl` | — |
| `submit_export` | 不写工程文档；写导出记录 | — |

### 14.5 保存流程

```text
前端操作
  → 调用编辑 API（带 expected_revision、idempotency_key）
  → EditingService.acquire_lock(project)
  → 读 project.json
  → 校验 expected_revision
  → 克隆文档，应用变更
  → 全量校验
  → 计算新 revision、时间戳
  → 原子写 project.json
  → 追加 changes.jsonl
  → 更新 idempotency.json
  → 释放锁
  → 返回 {revision, affected, warnings}
前端用 affected 更新局部状态，不重拉全量
```

自动保存不需要单独的“保存”按钮；每次操作成功即落盘。界面显示“已保存/保存中/有冲突”，而不是“未保存”。

### 14.6 交互手势与写入节奏

拖拽和输入会产生大量中间状态。如果每一次鼠标移动都写文件，revision 会暴涨，change feed 也会被噪声淹没。

约定：

- **拖拽片段 / 拖动修剪手柄**：拖动过程中只改前端临时视图，不发写请求；松开鼠标时发一次 `place_item` / `trim_item`。中间位置不落盘，也不进 change feed。
- **拖动播放头 / 缩放 / 滚动**：只写 `workspace`，不写工程文档。
- **字幕文字输入**：前端 debounce 300–500ms，停止输入后写一次；一次输入会话只产生一个 revision。
- **连续调参（音量、透明度）**：拖动时本地预览，松手时写一次效果参数。
- **Agent 批量操作**：用 `apply_edit_plan` 一次提交，不逐步调用原语。
- **一次成功写入 = 一个 revision = 一条 change feed 记录**。中间态不是工程状态。

这样既保证“松手即保存”，又避免文件写入被高频手势打爆。

---

## 15. 兼容与迁移

### 15.1 版本策略

- `schema_version`：`major.minor`。
- `major` 变化：不兼容的字段删除/重命名/语义变化。旧应用拒绝打开，提示升级。
- `minor` 变化：只增字段、只加枚举值、只加可选结构。旧应用可以打开，但可能忽略新字段。
- `app_version` 单独记录，用于排查是哪个版本写的。

### 15.2 迁移

- 迁移函数注册表：`editing/migrations/v1_0_to_v1_1.py` 等。
- 打开时如果 `schema_version` 低于当前支持：
  1. 备份原文件到 `project.json.pre-migrate.<timestamp>`。
  2. 依次执行迁移函数，只改内存。
  3. 全量校验。
  4. 以新版本原子写回。
- 迁移必须幂等、可重放；失败时保留备份，不覆盖原文件。
- 迁移不触碰 `snapshots/` 里的旧快照；旧快照在恢复时按它自己的版本迁移到内存。

### 15.3 未知字段

- 读取时保留未知字段（Pydantic `extra="allow"` / TypeScript index signature），写回时原样保留。
- 但未知字段不参与业务逻辑，也不通过 API 暴露给 Agent。
- 如果未知字段位于关键对象且可能影响语义，产生 warning，提示“由更高版本写入”。
- 扩展数据统一放 `extensions` 对象，避免和未来官方字段冲突：

```json
"extensions": {
  "com.example.plugin": {
    "key": "value"
  }
}
```

### 15.4 降级

- 文件 `minor` 高于应用支持：**只读打开**，禁止保存，提示升级应用。
- 文件 `major` 高于应用支持：拒绝打开，提示升级。
- 不允许“打开后保存，顺手丢掉不认识的字段”。

---

## 16. 安全与限制

### 16.1 路径

- 所有 `relative_path` 通过存储服务解析，必须位于 `storage/projects/{project_id}/` 内。
- 拒绝绝对路径、盘符、`..`、URL、符号链接越界。
- `snapshot_path` 必须位于 `editing/snapshots/` 内。
- 工程文件不暴露服务器绝对路径给前端或 Agent。

### 16.2 大小与深度

| 限制 | 建议值 | 处理 |
| --- | --- | --- |
| `project.json` 最大 | 32MB | 超过拒绝写入，提示拆分 |
| JSON 最大深度 | 64 | 超过拒绝解析 |
| 单条文本内容 | 200,000 字符 | 超过拒绝 |
| 素材数量 | 5,000 | 超过警告，建议选择集 |
| 单序列片段数 | 10,000 | 超过警告，建议拆序列/嵌套 |
| 快照数量 | 500 | 超过提示清理 |

这些是保护值，不是产品限制；触发时给可操作的提示，而不是直接崩溃。

### 16.3 内容

- 文本内容按纯文本处理，前端渲染时转义，不执行 HTML/脚本。
- 不把用户文本拼进日志的敏感位置；日志只记 ID 和长度。
- 工程文件不存密钥、token、绝对路径、用户隐私信息。
- 快照继承同样的内容规则。

---

## 17. 示例工程文件

### 17.1 完整示例

下面是一个可读的完整示例（省略了部分重复字段，实际写入时字段齐全）。它包含：2 条视频素材、1 条音频素材、1 条文本素材、1 个选择集、1 个字幕样式、1 份转录、1 个故事板（2 个镜头）、1 条序列（V1/A1/S1 三条轨）。

```json
{
  "schema_version": "1.0",
  "document_type": "storyforge.editing_project",
  "project_id": "project_5de29b63b75c",
  "meta": {
    "name": "毕业短片",
    "description": null,
    "status": "active",
    "revision": 42,
    "created_at": "2026-12-01T09:00:00.000Z",
    "updated_at": "2026-12-03T06:30:12.481Z",
    "created_by": "user",
    "app_version": "0.1.0",
    "last_write": {
      "revision": 42,
      "transaction_id": "txn_1a2b3c4d5e1d",
      "idempotency_key": "agent-shot-02-place",
      "actor": "editor_agent",
      "result": {
        "created_item_ids": ["itm_1a2b3c4d5e11"]
      }
    }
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
    "revision": 8,
    "items": [
      {
        "id": "ast_1a2b3c4d5e01",
        "type": "video",
        "name": "采访_01.mp4",
        "source": {
          "kind": "uploaded",
          "media_id": "media_997c4ac46904",
          "relative_path": "source/采访_01.mp4",
          "sha256": null,
          "size_bytes": 183920112,
          "probe": {
            "duration_ms": 63420,
            "fps": 30,
            "width": 1920,
            "height": 1080,
            "rotation": 0,
            "has_audio": true,
            "audio_sample_rate": 48000,
            "audio_channels": 2,
            "vfr": false,
            "color_space": "sdr_rec709"
          }
        },
        "analysis": {
          "run_id": "run_c122b9c7734b",
          "status": "ready",
          "duration_ms": 63420
        },
        "text": null,
        "tags": ["采访", "正面"],
        "rating": 5,
        "flag": "pick",
        "notes": [
          {
            "id": "nte_1a2b3c4d5e1b",
            "at_ms": 12500,
            "text": "这条回答最自然",
            "created_at": "2026-12-02T03:15:00.000Z"
          }
        ],
        "marked_ranges": [
          {
            "id": "rng_1a2b3c4d5e1c",
            "in_ms": 12000,
            "out_ms": 18000,
            "label": "可用回答"
          }
        ],
        "created_at": "2026-12-01T09:10:00.000Z",
        "updated_at": "2026-12-02T03:15:00.000Z"
      },
      {
        "id": "ast_1a2b3c4d5e02",
        "type": "video",
        "name": "空镜_02.mp4",
        "source": {
          "kind": "uploaded",
          "media_id": "media_997c4ac46905",
          "relative_path": "source/空镜_02.mp4",
          "sha256": null,
          "size_bytes": 98123456,
          "probe": {
            "duration_ms": 48120,
            "fps": 30,
            "width": 1920,
            "height": 1080,
            "rotation": 0,
            "has_audio": true,
            "audio_sample_rate": 48000,
            "audio_channels": 2,
            "vfr": false,
            "color_space": "sdr_rec709"
          }
        },
        "analysis": {
          "run_id": "run_c122b9c7734c",
          "status": "ready",
          "duration_ms": 48120
        },
        "text": null,
        "tags": ["空镜"],
        "rating": 4,
        "flag": "pick",
        "notes": [],
        "marked_ranges": [],
        "created_at": "2026-12-01T09:12:00.000Z",
        "updated_at": "2026-12-02T03:00:00.000Z"
      },
      {
        "id": "ast_1a2b3c4d5e03",
        "type": "audio",
        "name": "bgm.mp3",
        "source": {
          "kind": "generated",
          "media_id": null,
          "relative_path": "assets/audio/bgm.mp3",
          "sha256": "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
          "size_bytes": 2938400,
          "probe": {
            "duration_ms": 90000,
            "sample_rate": 48000,
            "channels": 2,
            "loudness_lufs": -18.2
          }
        },
        "analysis": null,
        "text": null,
        "tags": ["配乐"],
        "rating": null,
        "flag": null,
        "notes": [],
        "marked_ranges": [],
        "created_at": "2026-12-02T03:00:00.000Z",
        "updated_at": "2026-12-02T03:00:00.000Z"
      },
      {
        "id": "ast_1a2b3c4d5e21",
        "type": "text",
        "name": "开场白文案",
        "source": null,
        "analysis": null,
        "text": {
          "content": "这些背景。我们从头再来。",
          "language": "zh-CN"
        },
        "tags": [],
        "rating": null,
        "flag": null,
        "notes": [],
        "marked_ranges": [],
        "created_at": "2026-12-02T03:20:00.000Z",
        "updated_at": "2026-12-02T03:20:00.000Z"
      }
    ]
  },
  "collections": [
    {
      "id": "col_1a2b3c4d5e22",
      "name": "可用镜头",
      "asset_ids": ["ast_1a2b3c4d5e01", "ast_1a2b3c4d5e02"],
      "range_refs": [
        { "asset_id": "ast_1a2b3c4d5e01", "range_id": "rng_1a2b3c4d5e1c" }
      ],
      "created_at": "2026-12-02T03:30:00.000Z",
      "updated_at": "2026-12-02T03:30:00.000Z"
    }
  ],
  "text_styles": [
    {
      "id": "sty_1a2b3c4d5e05",
      "name": "默认字幕",
      "font": {
        "family": "Noto Sans SC",
        "size_px": 54,
        "weight": 600,
        "italic": false
      },
      "fill": { "color": "#FFFFFF", "opacity": 1.0 },
      "stroke": { "color": "#000000", "width_px": 4, "opacity": 0.9 },
      "background": { "color": "#000000", "opacity": 0.0, "padding_px": 0 },
      "position": { "x_pct": 50, "y_pct": 82, "anchor": "center" },
      "alignment": "center",
      "line_height": 1.25,
      "max_chars_per_line": 18,
      "safe_area": { "width_pct": 90, "height_pct": 90 },
      "animation": { "in": "fade", "out": "fade", "duration_ms": 150 }
    }
  ],
  "transcripts": [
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
        },
        {
          "id": "tseg_1a2b3c4d5e08",
          "start_ms": 12000,
          "end_ms": 15800,
          "text": "我们从头再来。",
          "speaker": null,
          "confidence": 0.88,
          "analysis_utterance_id": "uttr_0002"
        }
      ],
      "created_at": "2026-12-02T02:00:00.000Z",
      "updated_at": "2026-12-02T02:10:00.000Z"
    }
  ],
  "storyboards": [
    {
      "id": "sbd_1a2b3c4d5e09",
      "name": "主故事板",
      "revision": 3,
      "status": "approved",
      "brief": "一条 12 秒的校园采访开场，先人物回答，再切空镜收尾。",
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
          "intent": "用采访对象的第一句回答开场，建立人物",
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
          "notes": "如果时长不够，可保留结尾停顿。"
        },
        {
          "id": "sht_1a2b3c4d5e0b",
          "order": 2,
          "intent": "切到空镜，给观众一点呼吸",
          "duration_target_ms": 6420,
          "duration_range_ms": [4000, 8000],
          "must_include": ["环境声"],
          "must_avoid": ["画面抖动"],
          "candidate_refs": [
            {
              "asset_id": "ast_1a2b3c4d5e02",
              "in_ms": 30000,
              "out_ms": 36420,
              "score": 0.86,
              "reason": "运动平稳，光线与采访接近"
            }
          ],
          "status": "approved",
          "notes": null
        }
      ],
      "approved_by": "user",
      "approved_at": "2026-12-02T05:00:00.000Z",
      "created_at": "2026-12-02T04:00:00.000Z",
      "updated_at": "2026-12-02T05:00:00.000Z"
    }
  ],
  "sequences": [
    {
      "id": "seq_1a2b3c4d5e0c",
      "name": "主时间线 16:9",
      "revision": 12,
      "locked": false,
      "storyboard_ref": {
        "id": "sbd_1a2b3c4d5e09",
        "revision": 3
      },
      "format": {
        "fps": 30,
        "width": 1920,
        "height": 1080,
        "sample_rate": 48000,
        "color_space": "sdr_rec709"
      },
      "tracks": [
        {
          "id": "trk_1a2b3c4d5e0d",
          "type": "video",
          "name": "V1",
          "index": 0,
          "state": {
            "locked": false,
            "muted": false,
            "solo": false,
            "hidden": false
          },
          "effects": [],
          "items": [
            {
              "id": "itm_1a2b3c4d5e10",
              "kind": "clip",
              "name": null,
              "timeline_start_ms": 0,
              "speed": 1.0,
              "enabled": true,
              "source": {
                "asset_id": "ast_1a2b3c4d5e01",
                "in_ms": 12000,
                "out_ms": 18000
              },
              "linked_group_id": "lnk_1a2b3c4d5e19",
              "shot_id": "sht_1a2b3c4d5e0a",
              "effects": [],
              "provenance": {
                "created_by": "editor_agent",
                "updated_by": "user",
                "rationale": "按 shot_01 的候选区间铺设",
                "deviation_reason": null
              },
              "created_at": "2026-12-02T06:00:00.000Z",
              "updated_at": "2026-12-02T06:10:00.000Z"
            },
            {
              "id": "itm_1a2b3c4d5e11",
              "kind": "clip",
              "name": null,
              "timeline_start_ms": 6000,
              "speed": 1.0,
              "enabled": true,
              "source": {
                "asset_id": "ast_1a2b3c4d5e02",
                "in_ms": 30000,
                "out_ms": 36420
              },
              "linked_group_id": null,
              "shot_id": "sht_1a2b3c4d5e0b",
              "effects": [
                {
                  "id": "fx_1a2b3c4d5e17",
                  "type": "color_correct",
                  "enabled": true,
                  "params": {
                    "exposure": {
                      "mode": "static",
                      "value": 0.1
                    },
                    "saturation": {
                      "mode": "keyframes",
                      "extrapolation": "hold",
                      "keyframes": [
                        { "at_ms": 0, "value": 1.0, "ease": "linear" },
                        { "at_ms": 6420, "value": 1.15, "ease": "ease_out" }
                      ]
                    }
                  }
                }
              ],
              "provenance": {
                "created_by": "editor_agent",
                "updated_by": "editor_agent",
                "rationale": "按 shot_02 的候选区间铺设",
                "deviation_reason": null
              },
              "created_at": "2026-12-03T06:30:00.000Z",
              "updated_at": "2026-12-03T06:30:12.481Z"
            }
          ]
        },
        {
          "id": "trk_1a2b3c4d5e0e",
          "type": "audio",
          "name": "A1",
          "index": 0,
          "state": {
            "locked": false,
            "muted": false,
            "solo": false,
            "hidden": false
          },
          "effects": [],
          "items": [
            {
              "id": "itm_1a2b3c4d5e12",
              "kind": "clip",
              "name": null,
              "timeline_start_ms": 0,
              "speed": 1.0,
              "enabled": true,
              "source": {
                "asset_id": "ast_1a2b3c4d5e01",
                "in_ms": 12000,
                "out_ms": 18000
              },
              "linked_group_id": "lnk_1a2b3c4d5e19",
              "shot_id": "sht_1a2b3c4d5e0a",
              "effects": [],
              "provenance": {
                "created_by": "editor_agent",
                "updated_by": "editor_agent",
                "rationale": "与视频片段联动",
                "deviation_reason": null
              },
              "created_at": "2026-12-02T06:00:00.000Z",
              "updated_at": "2026-12-02T06:00:00.000Z"
            },
            {
              "id": "itm_1a2b3c4d5e13",
              "kind": "clip",
              "name": null,
              "timeline_start_ms": 0,
              "speed": 1.0,
              "enabled": true,
              "source": {
                "asset_id": "ast_1a2b3c4d5e03",
                "in_ms": 0,
                "out_ms": 12420
              },
              "linked_group_id": null,
              "shot_id": null,
              "effects": [
                {
                  "id": "fx_1a2b3c4d5e16",
                  "type": "audio_gain",
                  "enabled": true,
                  "params": {
                    "gain_db": { "mode": "static", "value": -18.0 }
                  }
                }
              ],
              "provenance": {
                "created_by": "user",
                "updated_by": "user",
                "rationale": "背景音乐铺底",
                "deviation_reason": null
              },
              "created_at": "2026-12-02T06:05:00.000Z",
              "updated_at": "2026-12-02T06:05:00.000Z"
            }
          ]
        },
        {
          "id": "trk_1a2b3c4d5e0f",
          "type": "subtitle",
          "name": "S1",
          "index": 0,
          "state": {
            "locked": false,
            "muted": false,
            "solo": false,
            "hidden": false
          },
          "effects": [],
          "items": [
            {
              "id": "itm_1a2b3c4d5e14",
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
                "created_by": "editor_agent",
                "updated_by": "user",
                "rationale": "根据转录生成",
                "deviation_reason": null
              },
              "created_at": "2026-12-02T06:15:00.000Z",
              "updated_at": "2026-12-02T06:16:00.000Z"
            },
            {
              "id": "itm_1a2b3c4d5e15",
              "kind": "text",
              "name": null,
              "timeline_start_ms": 6500,
              "duration_ms": 2500,
              "speed": 1.0,
              "enabled": true,
              "text": {
                "content": "我们从头再来。",
                "role": "subtitle",
                "style_id": "sty_1a2b3c4d5e05",
                "language": "zh-CN",
                "speaker": null,
                "source_ref": {
                  "transcript_id": "trs_1a2b3c4d5e06",
                  "segment_id": "tseg_1a2b3c4d5e08"
                }
              },
              "linked_group_id": null,
              "shot_id": null,
              "effects": [],
              "provenance": {
                "created_by": "editor_agent",
                "updated_by": "user",
                "rationale": "根据转录生成",
                "deviation_reason": null
              },
              "created_at": "2026-12-02T06:15:00.000Z",
              "updated_at": "2026-12-02T06:16:00.000Z"
            }
          ]
        }
      ],
      "transitions": [
        {
          "id": "trn_1a2b3c4d5e18",
          "track_id": "trk_1a2b3c4d5e0d",
          "from_item_id": "itm_1a2b3c4d5e10",
          "to_item_id": "itm_1a2b3c4d5e11",
          "type": "cross_dissolve",
          "duration_ms": 500,
          "alignment": "center",
          "params": {},
          "created_at": "2026-12-02T06:20:00.000Z"
        }
      ],
      "linked_groups": [
        {
          "id": "lnk_1a2b3c4d5e19",
          "type": "av",
          "item_ids": ["itm_1a2b3c4d5e10", "itm_1a2b3c4d5e12"],
          "created_at": "2026-12-02T06:00:00.000Z"
        }
      ],
      "markers": [
        {
          "id": "mkr_1a2b3c4d5e1a",
          "time_ms": 6000,
          "name": "第二个镜头",
          "color": "yellow",
          "note": null,
          "item_id": null,
          "created_at": "2026-12-02T06:25:00.000Z"
        }
      ],
      "effects": [],
      "created_at": "2026-12-01T09:20:00.000Z",
      "updated_at": "2026-12-03T06:30:12.481Z"
    }
  ]
}
```

### 17.2 从这个例子能读出什么

- 视频片段 1 用素材第 12–18 秒，放在时间线第 0 秒；音频片段用同一素材同一区间，通过 `lnk_*` 联动。
- 视频片段 2 用素材第 30–36.42 秒，放在时间线第 6 秒；和片段 1 首尾相接，中间有 500ms 叠化。
- 背景音乐从 0 秒铺到 12.42 秒，音量 -18dB。
- 字幕在 0.5 秒和 6.5 秒出现，分别引用转录句段。
- 故事板两个镜头都已批准，序列绑定故事板第 3 版，片段通过 `shot_id` 溯源。
- 总时长不写在文件里：读的时候算 `max(片段结束)` = 12420ms。
- 播放头、缩放、选中都不在这里；它们在 `workspace/`。

### 17.3 版本索引示例

`editing/snapshots/index.json`：

```json
{
  "schema_version": "1.0",
  "revision": 4,
  "versions": [
    {
      "id": "ver_1a2b3c4d5e1f",
      "name": "粗剪 v1",
      "description": "按故事板铺完两个镜头，字幕待补",
      "scope": { "type": "project" },
      "revision": 42,
      "snapshot_path": "snapshots/versions/ver_1a2b3c4d5e1f.json",
      "sha256": "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
      "created_by": "user",
      "created_at": "2026-12-03T07:00:00.000Z",
      "approved": false,
      "approved_by": null,
      "approved_at": null
    }
  ],
  "checkpoints": [
    {
      "id": "ckp_1a2b3c4d5e20",
      "name": "before-remove-silence-20261203T080000Z",
      "session_id": "ses_1a2b3c4d5e1e",
      "revision": 42,
      "snapshot_path": "snapshots/checkpoints/ckp_1a2b3c4d5e20.json",
      "sha256": "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
      "created_by": "editor_agent",
      "created_at": "2026-12-03T08:00:00.000Z",
      "expires_at": "2026-12-10T08:00:00.000Z"
    }
  ]
}
```

---

## 18. 分阶段落地

### 18.1 P0：能打开、能保存、能恢复

- `project.json` v1.0 结构：`meta/settings/assets/sequences/tracks/clip items`。P1 才用到的 `storyboards`、`transcripts`、`text_styles` 等字段先写空数组/空对象，保持 schema 完整，避免 P1 再改版本号。
- 首次打开从数据库 bootstrap 素材与默认序列。
- 原子写、`.bak`、文件锁、`meta.revision`。
- 结构 + 引用 + 时间校验。
- 前端渲染素材池与时间线；拖拽、修剪、分割、删除、移动落盘。
- 打开时恢复内容；视图状态可丢失。
- 验收：传两段视频 → 拖两个片段 → 关闭 → 重开，时间线一致。

### 18.2 P1：故事板、字幕、效果、版本

- `storyboards` + `shots` + `sequence.storyboard_ref` + `item.shot_id`。
- `text_styles`、`text` 片段、`transcripts`。
- `effects`（静态参数）、`transitions`、`linked_groups`、`markers`。
- `snapshots/index.json`、命名版本、checkpoint、恢复。
- `changes.jsonl`、`get_change_feed`、`expected_revision` 冲突。
- `workspace/` 视图状态。
- 验收：故事板铺片、加字幕和转场；创建版本、恢复；人类与 Agent 并发冲突返回 409。

### 18.3 P2：精剪与规模化

- 效果关键帧（已定义，前端/渲染逐步支持）。
- 多序列、序列复制、嵌套序列。
- `collections`、素材场记/评分/选择集的完整 UI。
- `review.json` 评论、审批。
- 文件拆分（manifest + 每序列文件），`schema_version` 2.0。
- 渲染任务与导出快照引用。
- 验收：横屏/竖屏两版共享素材和故事板；长项目文件超过阈值时可拆分。

### 18.4 验收清单

1. 工程文件能独立解析，`document_type`、`project_id`、`schema_version` 正确。
2. 任何写操作失败时，`project.json` 字节级不变。
3. 关闭再打开，时间线、故事板、字幕、素材标记一致；视图状态可有差异。
4. 两条序列并发编辑，一条序列的 revision 冲突不影响另一条。
5. Agent `apply_edit_plan` 中途失败，磁盘无半成品。
6. 创建版本 → 继续编辑 → 恢复版本，内容回到快照，revision 继续递增。
7. 人为破坏 `project.json`，能从 `.bak` 恢复并报告。
8. 素材文件被移动，工程能打开并标记离线，不丢时间线。
9. 校验能定位到 JSON Pointer，错误信息包含恢复建议。
10. 旧 minor 版本文件能打开；新 minor 文件只读提示。

---

## 19. 决策记录与待定问题

### 19.1 已定

| 决策 | 理由 |
| --- | --- |
| 一个工程文件覆盖故事板 + 多序列 | 导演→剪辑交接、跨平台版本共享素材，符合项目聚合根 |
| 单主文件 + 旁路快照 | 主文件简单，历史不膨胀，恢复路径清晰 |
| revision 分文档级和对象级 | 不同序列/故事板并行编辑不互相冲突 |
| 素材只引用 `media_id`/`run_id` | 避免复制二进制和分析证据，保持单一事实源 |
| 派生值不落盘 | 避免同步 bug，读取时计算 |
| 视图状态独立 `workspace/` | 不污染 revision、快照、change feed |
| 转场基于 handle，不重叠片段 | 时间线布局稳定，渲染器按 handle 合成 |
| 快照完整副本，不用 diff | MVP 文件小，恢复简单；拆分留给 2.0 |
| 写入单写者 + 原子替换 | 本地文件系统下最可靠；多进程用文件锁 |
| 恢复快照不回收 revision | 保持乐观并发单调，避免 Agent 持有的版本突然失效 |

### 19.2 待定

| 问题 | 现状 | 建议 |
| --- | --- | --- |
| 多用户/远程协作 | 当前单机单写者 | 需要时引入数据库权威 + 操作日志，或 CRDT；工程文件变为缓存/导出格式 |
| 变速斜坡、倒放 | `speed > 0`，只支持恒定速度 | P2 增加 `speed_curve` / 负速度，需渲染器支持 |
| 转场是否允许重叠布局 | 当前 handle-based，不重叠 | 若渲染器更适合 overlap，可在 2.0 改为 `overlap_ms`，需迁移 |
| 评论是否进工程文件 | 现在独立 `review.json` | 若审阅需要随版本走，可把评论纳入快照的可选区 |
| 文本样式单条覆盖 | 现在只有 `style_id` | P2 加 `style_overrides` |
| 图片/文字片段转场 | 当前不支持，用透明度效果 | P2 增加合成层转场 |
| 素材删除语义 | 打开时标记离线，不删除工程记录 | 项目删除时统一清理；单素材删除需评估引用 |
| 文件拆分阈值 | 单文件 32MB 上限 | 实测 2MB/8MB 为警告/拆分阈值，2.0 设计 manifest |

### 19.3 与操作评审的对应

本文只定义“存什么、怎么存、怎么保证一致”。操作评审定义的 `add_item`、`place_item`、`trim_item`、`apply_edit_plan`、`checkpoint` 等工具，最终都映射到本文的文档变更：

- `add_item` → 在 `tracks[].items[]` 新建 `clip/still/text`
- `place_item` → 改 `timeline_start_ms`
- `trim_item` → 改 `source.in_ms/out_ms`
- `split_item` → 原片段 + 新片段
- `delete_item` → 移除片段，按 scope 平移后续
- `apply_edit_plan` → 一次事务写回
- `checkpoint` → 写 `snapshots/checkpoints/`
- `get_change_feed` → 读 `changes.jsonl`
- `update_shot` → 改 `storyboards[].shots[]`
- `generate_subtitles` → 新建 `text` 片段
- `transcribe_asset` → 新建/更新 `transcripts[]`

工具不直接操作 JSON 文件；本文是存储契约，操作评审是工具契约，两者通过 `EditingService` 连接。

---

> 本文是 v1.0 设计基线。实施时先落 P0 的 `project.json` 结构与写入协议，再用真实素材跑通“打开 → 拖两段 → 关闭 → 重开 → 恢复”的闭环；故事板、字幕、效果、版本按 P1 逐步补齐。任何字段语义变化都必须通过 `schema_version` 和迁移记录，不在原地静默改含义。

---

## 20. P1 实施补充（2026-12）

P0 已落地并通过验收，P1 在 `editing/project.json` 上原位扩展为 `schema_version="1.1"`，没有新增数据库表，也没有拆分 manifest。本节记录实际实现与本文原始设计的差异/落地细节。

### 20.1 schema 1.1 实际范围

- `items[]` 是 `kind="clip"` / `kind="text"` 的判别联合；P1 不支持 `still` / `color`。
- `text` item 必填 `duration_ms` 和 `text.content`，`text.role` P1 只允许 `subtitle`，只放在 `subtitle` 轨。
- `storyboards[]`、`text_styles[]`、`transcripts[]` 已启用；`collections` 仍保持空数组。
- `sequences[].storyboard_ref`、`transitions[]`、`linked_groups[]`、`markers[]`、`effects[]` 已启用；轨道/序列级效果仍为空。
- `ClipItem` 的 `shot_id` / `linked_group_id` / `effects[]` 已启用；文本片段不进入联动组。
- `settings.default_text_style_id` 指向默认字幕样式；`text_styles` 至少一条。

### 20.2 1.0 → 1.1 迁移

- 打开 `schema_version="1.0"` 文档时，先将主文件复制为 `project.json.pre-1.1.<timestamp>`，再补齐默认文本样式/P1 字段并 `meta.revision += 1`。
- 文档中 `settings.default_text_style_id` 指向不存在的样式时，用该 id 补一条默认样式；没有默认 id 时新建 `sty_*` 并写回 settings。
- 迁移后走完整 1.1 校验；失败保留原文件并返回 `EDITING_SCHEMA_MIGRATION_FAILED`，不覆盖主文件。
- 迁移幂等：已是 1.1 的文档不再迁移。旧 P0 客户端不保证读取 1.1 文档。

### 20.3 旁路文件（实际布局）

```text
storage/projects/project_<id>/editing/
├── project.json
├── project.json.bak
├── project.json.pre-1.1.<timestamp>
├── .project.lock
├── changes.jsonl                # RFC6902 ops + changed[]，10MB × 5 轮转
├── idempotency.json             # key -> revision/result/expires_at，512 条 / 24h
├── workspace/<client_id>.json   # 播放头/缩放/滚动/选中，不进 revision
└── snapshots/
    ├── index.json               # 独立 revision
    ├── versions/ver_*.json
    └── checkpoints/ckp_*.json
```

- `changes.jsonl` 与 `idempotency.json` 都在项目文件锁内写入；change feed 断档返回 `EDITING_CHANGE_FEED_GAP`。
- `workspace` 按 `client_id` 独立、原子写，不进快照/revision/change feed；损坏时返回空 state。
- 快照是完整 `project.json` 副本 + sha256；版本/检查点创建不改变 `meta.revision`，恢复把所有 revision 抬到当前值 +1。

### 20.4 API 与实现差异

- 实际路由拆分为 `editing.py`（文档/items/tracks/validate/linked-groups）、`editing_effects.py`、`editing_storyboard.py`、`editing_subtitles.py`、`editing_versions.py`、`editing_workspace.py`。
- `POST items` 用统一请求体 `kind=clip|text`；clip 支持 `link_audio`（默认 true）和 `shot_id`，text 支持 content/style/duration。
- `PATCH items` 的 `linked` 默认 true；text item 忽略 linked。`DELETE` 支持 `mode=lift|ripple` 与 `ripple_scope=linked|track|all_tracks`。
- 409 的 `changed[]` 优先按目标对象 revision（sequence/storyboard/transcript）从 change feed 提取；没有可用日志时返回空数组并提示刷新，不阻断编辑。
- `transcripts[]` 的 `analysis_run_id` 指向导入时的 active run；字幕生成时按句段文本映射到时间线上的 V1 片段，并把时间吸附到帧网格。
- `reconcile_timeline` 使用当前故事板内容（`storyboard_ref.revision` 仅作为绑定标记并在落后时给 warning），不保存历史故事板 revision 快照。
- 快照 DTO 不返回 `snapshot_path`；版本列表只返回 id/name/revision/时间/作者/sha 等元数据。

### 20.5 明确留给 P2

多序列、效果关键帧、独立音频上传、图片/文字卡/颜色片段、整条时间线播放、评论审阅、自动故事板候选、版本 diff、渲染与导出、Agent 工具。