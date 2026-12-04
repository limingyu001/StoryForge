# StoryForge 基础架构

本文记录第一版工作台的边界与后续扩展方式。目标是先建立一个稳定、可运行、可读的骨架，而不是提前实现 Agent 或视频处理。

## 1. 分层

```text
Vue 3 工作台
    │  Axios /api（开发环境由 Vite 代理）
    ▼
FastAPI 路由层（api/routes）
    │  请求校验、HTTP 状态码、流式响应
    ▼
业务服务层（services）
    │  项目创建、素材入库、状态变更、数据库事务
    ├── ProjectService / MediaService
    ├── AnalysisService         任务排队、状态机、重启恢复
    │   ├── AnalysisEngineRunner  子进程调用 analysis_engine
    │   ├── AnalysisIngestService 校验 JSON、切块、写文档
    │   ├── EmbeddingService      批量 embedding + 缓存
    │   └── pgvector              analysis_chunks / embedding_cache
    ├── RetrievalService         active chunk 向量检索
    ├── EditingService           P1 门面：文档、时间线、故事板、字幕、版本、workspace
    │   ├── EditingCore          加载/迁移/同步、CAS、幂等、change feed、原子写
    │   ├── TimelineMixin        片段/轨道/联动/效果/转场/标记
    │   ├── StoryboardMixin      故事板、镜头、批准、绑定、对账
    │   ├── SubtitleMixin        转录导入、字幕生成、样式、SRT
    │   ├── VersionMixin         命名版本、检查点、恢复、changes
    │   ├── EditingStore         进程内 + 文件锁、原子写、.bak 恢复
    │   ├── SnapshotStore        snapshots/index.json + 不可变完整快照
    │   ├── ChangeLog            changes.jsonl、RFC6902 diff、轮转
    │   ├── IdempotencyLedger    idempotency.json（512 条 / 24h）
    │   ├── EditingValidation    结构 + 引用 + 时间规则
    │   └── EditingProjection    文档 → API DTO（去掉服务器路径）
    ├──▶ SQLAlchemy 模型 / PostgreSQL（models, db）
    └──▶ 本地存储服务（storage/local.py）
              └──▶ storage/projects/{project_id}/...
```

职责约束：

- **路由层**不拼文件路径，也不直接处理文件写入。
- **服务层**组织业务流程和事务；数据库失败时清理已写入的文件。
- **存储层**负责目录布局、文件名校验、大小限制、容器签名、项目内路径解析与越界防护。
- **前端**只认识 `project_id`、`media_id` 和 HTTP API，不接收、不拼接服务器绝对路径。

## 2. 关键流程

### 创建项目

1. 前端 `POST /api/projects`。
2. `ProjectService` 生成 `project_<12 hex>` 格式 ID。
3. `LocalStorageService` 一次性创建项目目录结构。
4. 写入 `projects` 表。若数据库写入失败，删除刚创建的项目目录并抛出错误。
5. 返回项目基础信息，前端跳转到详情页。

### 上传视频

1. 前端以 `multipart/form-data` 调用 `POST /api/projects/{id}/upload`。
2. 服务校验项目存在。
3. 存储服务校验后缀、文件头签名；清洗文件名；确认项目目录。
4. 流式写入 `source/.<random>.part`，过程中累计大小，超限或失败即清理。
5. 原子重命名为 `source/<safe_name>`。
6. 写入 `media_files`，并把项目状态改为 `uploaded`。
7. 如果数据库写入失败，删除已落盘的文件并回滚事务。

### 预览原始素材

1. 前端通过 `GET /api/projects/{id}/media/{media_id}/content` 获取媒体。
2. 后端按 `project_id + media_id` 在数据库找到记录。
3. 存储服务解析 `file_path`，并确认最终路径仍位于该项目目录内。
4. 返回 `FileResponse`，由框架处理 HTTP Range，支持播放器拖动进度。

这是后续成片预览可以复用的方式，而不是静态暴露整个 storage 目录。

### 打开剪辑工作台

1. 前端请求 `GET /api/projects/{id}/editing`。
2. `EditingService` 在 `editing/.project.lock` 的保护下检查 `project.json`：
   - 主文件和 `.bak` 都不存在 → 优先尝试最新快照，没有快照才从 `projects` / `media_files` / active `analysis_runs` 生成初始文档；
   - 主文件损坏 → 尝试 `.bak`，再尝试最新快照；修复后以当前可用值 +1 写回，且不覆盖好的备份；
   - schema `1.0` → 先写 `project.json.pre-1.1.*`，补齐默认文本样式和 P1 字段后迁移到 `1.1`；
   - 已有文档 → 按 `source.media_id` 补齐新上传素材、刷新分析缓存和时长，不删除离线素材。
3. 文档通过 Pydantic + 语义校验后写盘；前端只收到投影后的 DTO（素材、序列、故事板、样式、转录、settings、warnings），拿不到 `relative_path` 或快照路径。
4. 没有素材/名称/分析缓存变化时不写盘；任何成功写都会追加 `changes.jsonl` 并更新幂等账本。

### 编辑片段

1. 前端对 `POST/PATCH/split/DELETE` 携带目标对象的 `revision`（序列/故事板/转录/索引）作为 `expected_revision`，并生成 `idempotency_key`。
2. `EditingService` 在同一个锁窗口内完成「加载 → 幂等账本/`meta.last_write` 检查 → revision 校验 → 修改 → 全文档校验 → 原子写 → change feed」。
3. 同轨重叠、素材窗口越界、非法时间、轨道/序列锁定、转场余量不足由后端拒绝；旧 revision 返回 409，并尽量从 change feed 返回 `changed[]` 字段级变更。
4. 成功后 `projects.status` 从 `created/uploaded/analyzed` 变为 `editing`；`analyzing` 期间不覆盖。
5. 前端用响应里的 `sequence` 整体替换本地序列，避免自己拼时间线；故事板/字幕/版本写入后整体重新拉取投影。

### 故事板、字幕、联动与版本

- **故事板**：`storyboards[]` 保存镜头、候选区间、批准状态；`sequence.storyboard_ref` 绑定已批准 revision。从候选铺片时写 `item.shot_id` 和 `provenance.rationale`；对账只读计算 landed/missing/deviation/orphan，不改时间线。
- **转录/字幕**：`import_transcript` 读取该素材 active 且 `index_status=ready` 的 `analysis_documents(kind=detail)`，取 VAD 句段生成 `transcripts[]`；`generate_subtitles` 按标点和字符数断句、按字符比例分配时间、映射到时间线并吸附帧网格，生成 S1 的 `text` item。`replace` 只删除同一转录生成的字幕。
- **A/V 联动**：视频片段加入时默认创建同素材、同区间、同起点的 A1 音频片段，二者写入 `lnk_*` 联动组。`linked=true` 的移动/修剪/分割同时对整组生效；分割后左半保留原组、右半新建组，避免一组出现四个片段。解除联动后可单独移动音频做 J/L cut。
- **效果/转场/标记**：效果只接受静态参数（keyframes 返回 422）；转场只允许 `cross_dissolve`/`audio_crossfade`，要求同轨首尾相接且素材 handle 足够；标记锚定时间线绝对时间，不随波纹删除移动。
- **版本/检查点**：项目级完整快照写入 `snapshots/`，创建版本不改变 `meta.revision`；恢复会保留当前项目元信息，并把所有 revision 抬到当前值 +1，避免回退。命名版本、检查点、change feed 和 workspace 都存在旁路文件，不进入 `project.json`。
- **workspace**：按 `client_id` 分文件保存播放头、缩放、滚动、选中和布局；不参与 revision、快照和 change feed，写入失败静默降级。

## 3. 项目文件布局

```text
storage/projects/project_<id>/
├── source/                       # 原始上传视频
├── analysis/
│   └── {media_id}/{run_id}/
│       ├── analysis_detail.json  # 完整证据库
│       ├── search_index.json     # ≤8KB 检索索引
│       ├── frames/ frames_model/ clips/ cache/ debug/
│       └── debug/progress.jsonl  # 引擎阶段进度
├── assets/
│   ├── frames/      # 预留：关键帧 / 缩略图
│   └── audio/       # 预留：音频、配乐、TTS
├── editing/         # 工程文档 + .bak + .lock + changes + idempotency
│   ├── project.json             # schema 1.1 当前状态
│   ├── project.json.bak         # 上一次成功写入
│   ├── project.json.pre-1.1.*   # 迁移前备份
│   ├── changes.jsonl            # 追加式变更流
│   ├── idempotency.json         # 幂等账本
│   ├── workspace/{client}.json  # 视图状态
│   └── snapshots/               # index + versions + checkpoints
├── renders/         # 预留：最终渲染成片
└── logs/            # analysis-{run_id}.log（引擎 stdout/stderr）
```

旧的 run 目录只保留最近 `ANALYSIS_KEEP_RUNS`（默认 2）次的中间产物；更早的 run 删除 `frames/`、`clips/`、`cache/` 等重资产，但两份产品 JSON 和数据库文档记录保留。

## 4. 数据模型

`projects` 是项目聚合根，`media_files` 属于项目。项目状态预留：

```text
created → uploaded → analyzing → analyzed → editing → rendering → completed
                                        ↘ failed（项目级失败）
```

当前实际产生 `created`、`uploaded`、`analyzing`、`analyzed`、`editing`；分析失败时项目回到 `uploaded`，已有 active run 时保持 `analyzed`。首次成功写入剪辑工程文件后进入 `editing`，`analyzing` 期间不覆盖；`rendering`、`completed` 留给渲染阶段。

分析任务自身状态：

```text
engine_status: queued → running → succeeded / partial / failed / canceled
index_status:  pending → indexing → ready / failed
```

`partial` 仍会入库并设为 active，同时保留 warnings；`index_status=failed` 表示引擎成功但切块/向量化失败，可只重跑 reindex。

### 工程文档

剪辑工程**不新增数据库表**，以 `storage/projects/{project_id}/editing/project.json` 为唯一可编辑真源。数据库只负责项目、素材文件和分析 run；文档引用 `media_id` 和项目内相对路径，不复制分析结果。

- `schema_version = "1.1"`，`document_type = "storyforge.editing_project"`；P0 的 `1.0` 文档打开时自动迁移。
- 顶层包含 `meta`、`settings`、`assets`、`collections`、`text_styles`、`transcripts`、`storyboards`、`sequences`、`extensions`。
- `sequences[].tracks[]` 默认 `V1` / `A1` / `S1`；`items[]` 是 `clip` / `text` 判别联合；音频片段引用视频素材音轨，字幕片段只放 `subtitle` 轨。
- 片段保存 `timeline_start_ms` 和素材窗口 `source.in_ms/out_ms`（text 用 `duration_ms`）；`timeline_end_ms`、序列 `duration_ms` 等派生值读取时计算，不落盘。
- 故事板、镜头候选、转录句段、效果实例、转场、联动组、标记都写入顶层或序列数组；序列通过 `storyboard_ref={id,revision}` 绑定已批准故事板。
- `meta.revision` 每次成功写盘 +1；`sequence.revision` 时间线/文本/联动/效果/转场/标记/轨道状态变化 +1；`storyboard.revision` 故事板/镜头/批准变化 +1；`transcripts[].revision` 转录/句段变化 +1；`assets.revision` 素材同步 +1；`text_styles` 变化只 bump meta。
- 写操作使用目标对象 revision 做乐观并发；409 返回 `changed[]` 字段级变更（来自 change feed，最多 200 条，长值截断）。`idempotency_key` 先查 `idempotency.json`，再回退 `meta.last_write`，先于 revision 检查。
- 每次成功写追加一条 `changes.jsonl`（revision / actor / transaction / op / summary / RFC6902 ops / changed）。

#### 崩溃恢复与版本

- 每次写主文件前把旧的、非空的主文件复制为 `project.json.bak`。
- 读取顺序：`project.json` → `.bak` → `snapshots/index.json` 中最新有效快照；全部失败返回 `EDITING_DOC_UNRECOVERABLE`，保留现场。
- 从 `.bak`/快照恢复后，`meta.revision`、`sequence.revision`、`assets.revision`、`storyboard.revision`、`transcripts[].revision` 都相对恢复源 +1；写回使用 `backup_current=false`，避免损坏主文件覆盖唯一好备份。
- 命名版本/检查点是 `snapshots/` 下的完整不可变快照，带 sha256；创建不改变 `meta.revision`，只推进 `snapshots/index.json` 的 revision。恢复会保留当前项目元信息，把所有 revision 抬到当前值 +1，并追加 `restore` change。
- P1 单 uvicorn worker；进程内 `RLock` + `editing/.project.lock` 文件锁覆盖「读 → 改 → 校验 → 写」窗口；快照索引和 change feed 同样在项目锁内写入。

## 5. 后续扩展建议

### 分析任务（已实现）

1. `POST /api/projects/{project_id}/media/{media_id}/analysis` 创建 `analysis_runs` 行，状态 `queued`，项目改为 `analyzing`。
2. `AnalysisService` 通过单线程 `ThreadPoolExecutor` 串行执行。同一视频有 queued/running 任务时返回 409；已有 active run 时普通启动返回 409，前端二次确认后带 `force=true` 重新分析。
3. `AnalysisEngineRunner` 用子进程调用 `analysis_engine/main.py`，参数包含 `--video`、`--output`、`--config`、`--progress-jsonl`；stdout/stderr 写入 `logs/analysis-{run_id}.log`，超时默认 1800 秒。
4. 引擎阶段事件写入 `debug/progress.jsonl`；后端轮询并映射为 0–90% 的 `stage/progress/message`，入库与向量化继续推进到 100%。
5. 引擎成功后校验两份 JSON，写入 `analysis_documents`（`overall` + `detail`），再抽取 7 类语义块并调用 Embedding。
6. chunks 与文档在同一事务写入；成功后新 run 设为 `is_active=true`，旧 run 及其 chunks 设为 inactive；失败时保留旧 active run。
7. 新 run 失败但引擎成功时，`engine_status` 保留 succeeded/partial，`index_status=failed`，可调用 `POST /api/analysis/runs/{run_id}/reindex` 只重跑切块与向量化。
8. 后端重启时，running 任务标记 failed，queued 任务重新入队。

### 检索

`RetrievalService` 使用查询文本的 `text_type=query` 向量，在 `analysis_chunks` 上按 `project_id + is_active` 过滤并做余弦检索；支持 `media_id`、`kinds`、时间范围过滤，按 kind 配额去重。该接口目前仅用于调试和验收，不是导演 Agent 的正式工具定义。

### 证据引用

所有 chunk 的 `ref` 都是指向 `analysis_detail.json` 的 JSON Pointer（如 `/scenes/0`、`/dimensions/visual/segments/1/frames/3`）。API 和 Agent 后续通过 `analysis_documents.payload` 回查证据，不读取服务器文件路径。

### Agent 工作流

推荐新增 `agent_service` 和独立任务表，让 Agent：

- 通过后端服务接收 `project_id` 与用户需求；
- 通过数据库获取素材元数据；
- 通过存储服务获取受控文件路径（仅后端内部使用）；
- 将中间结果写回 `analysis/`、`editing/`；
- 通过状态接口回报进度。

对外 API 的入口已经以 `project_id` 为标识，因此 Agent 不应依赖浏览器或本地绝对路径。

### Timeline 工程（P1 已实现，P2 预览已接入）

`editing/project.json` 是剪辑结果的唯一可编辑真源，前端 `/projects/:projectId/editor` 完全从工程文档渲染素材池、故事板、转录、V1/A1/S1 时间线和检查器。

- P0 能力：添加、移动、左右修剪、分割、留空删除、选中片段预览。
- P1 能力：故事板/镜头/候选/批准/绑定/对账；转录导入、字幕生成/编辑/样式/SRT；A/V 联动与波纹删除；静态效果；叠化/音频交叉淡化；标记；轨道状态；命名版本/检查点/恢复；change feed；按 client 的 workspace。
- P2 预览：以时间线为主时钟连续播放。V1 轨道只出画面（`<video>` 永远静音），A1 轨道用独立 `<audio>` 出声，因此静音/独奏、解除联动后的位移都会真实反映到预览；相邻片段使用双缓冲 `<video>` 预载，分割产生的同素材连续片段会复用播放器，不重新加载。
- 画面按序列 `format` 绘制：预览框比例来自 `width/height`，素材以 `object-fit: contain` 适配；竖屏素材按画幅高度缩放并水平居中，左右留黑，不做裁切。
- 字幕按播放头时码叠加在画幅内；`opacity` / `audio_gain` 在预览中生效，`color_correct` 与转场仍不渲染。
- 编辑体验：素材池与时间线片段显示首帧缩略图；片段、轨道头、标尺/空白轨道、标记、转场、素材和预览画面都有对应右键菜单；蓝色播放头可直接拖动；`?` 或标题栏「快捷键」打开完整快捷键说明。
- 时间线导航与多选：轨道区普通滚轮横向滚动，Ctrl+滚轮以指针位置为锚缩放；Ctrl+点击切换片段选中，轨道空白处拖动框选（Ctrl 追加）。选中集合存于 `selectedItemIds`，主选中片段仍驱动检查器。
- 批量编辑：`batch-move` 一次写入移动所有选中片段并自动展开联动组，校验最终轨道重叠；`batch-delete` 一次写入删除选中片段（联动组去重展开，支持 `lift`/`ripple` 按轨补齐空隙）。两者都只递增一次 revision、只产生一个撤销点。
- 撤销：`EditingStore.write(record_undo=True)` 在每个用户编辑写入前把上一版 `project.json` 复制到 `editing/undo/`（最多 50 份）。`POST /editing/undo` 在项目锁内取出最新一份，合并当前 meta/revision 后写回并追加 `op=undo` 的 change feed；删除、分割、A/V 联动等因此都能按原 id 精确恢复。资产库从当前文档保留，避免撤销丢掉新上传素材；撤销恢复本身不再产生撤销点。
- 前端按目标对象 revision 做 CAS；冲突横幅展开 `changed[]`；workspace 静默保存，不参与保存状态。

P2 再做：多序列、关键帧/动画、独立音频、图片/文字卡、评论审阅、自动故事板候选、渲染导出。

### 渲染任务

`renders/` 已预留。渲染任务应保存到独立任务表；输出成片作为新的 `media_files` 记录或专门产物表，通过受控流接口预览。第一版没有 FFmpeg、Celery、Redis 或对象存储。

### 存储抽象

所有路径与读写都集中在 `LocalStorageService`。如果未来迁移到 MinIO/S3，建议在服务层依赖一个稳定的存储接口，并保持 API 仍然只以项目/素材 ID 为标识。不要先引入抽象层，等第二个实现出现时再抽取。

## 6. 当前不包含

- 导演 Agent 核心流程、Agent 工具定义与编排
- 项目级合并 overall
- Celery/Redis、任务取消、自动重试、分布式 Worker
- Rerank、混合检索、查询改写、对话式检索 UI
- 帧缩略图、音频波形
- 多序列、效果关键帧、动画/曲线编辑器、独立音频上传/音乐库
- 图片/文字卡/纯色片段、蒙版/抠像/画中画
- 多轨混音与音量表、音频波形、渲染预览/导出
- slip/slide/roll、跨轨移动、多选、undo/redo
- 评论/审阅/审批流、版本 diff 可视化
- 自动故事板候选检索、导演/剪辑 Agent
- 多用户、登录、权限和项目归属
- 删除项目、改名校验、批量上传、断点续传
- Alembic 数据库迁移、对象存储、Linux 部署适配

这些都不应影响当前的目录、API 和状态模型继续演进。