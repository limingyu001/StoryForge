# StoryForge 基础架构

本文记录第一版工作台的边界与后续扩展方式。目标是先建立一个稳定、可运行、可读的骨架，而不是提前实现 Agent 或视频处理。

> 下一阶段工作台能力补充见 [workbench-capability-roadmap.md](workbench-capability-roadmap.md)。
> 代码审查、冗余清理与性能优化记录见 [performance-and-cleanup-review.md](performance-and-cleanup-review.md)。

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

1. 前端 `POST /api/projects`，请求体必须带 `name` 与 `orientation`（`landscape` / `portrait` / `square`），可选带 `agent_mode`（`storyboard` / `shot_list` / 不传）。
2. `ProjectService` 生成 `project_<12 hex>` 格式 ID。
3. `LocalStorageService` 一次性创建项目目录结构。
4. 写入 `projects` 表（含 `orientation`、`agent_mode`）。`agent_mode` 是可选的项目级锁定：不传时导演每轮自行选择 storyboard / shotsList；设置后，新建和重剪只能产出该模式，局部 instruction 修改仍可用。若数据库写入失败，删除刚创建的项目目录并抛出错误。
5. 创建对话框里“AI 剪辑模式”开关默认关闭；打开后必须二选一（Storyboard / ShotsList），未选择不能提交。
6. 首次读取剪辑工程时，`build_settings` 按方向把默认画幅映射为横屏 `1920×1080`、竖屏 `1080×1920` 或方形 `1080×1080`；此后序列、预览、AI 导演画幅和导出都以该画幅为准。
7. 返回项目基础信息，前端跳转到详情页。

删除项目走 `DELETE /api/projects/{id}`：先显式删除分析 chunk/document/run、导演事件/作业、媒体行和项目行（不依赖数据库级联，兼容未开启外键约束的 SQLite），提交后再递归删除 `storage/projects/{id}`。目录删除失败只记日志，数据库删除仍然生效。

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
   - schema `1.0`～`1.6` → 先按源版本写备份，再沿 `1.0→1.1→1.2→1.3→1.4→1.5→1.6→1.7` 链式迁移（补齐默认字段，不改用户数据）；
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
- **转录/字幕**：`import_transcript` 读取该素材 active 且 `index_status=ready` 的 `analysis_documents(kind=detail)`，取 VAD 句段生成 `transcripts[]`；`generate_subtitles` 按标点和字符数断句、按字符比例分配时间、映射到时间线并吸附帧网格，生成字幕轨上的 `text` item。`replace` 只删除同一转录生成的字幕。生成字幕使用共享 `style_id`；自定义文字可带独立 `text.style` 快照。
- **A/V 联动**：视频片段加入时默认创建同素材、同区间、同起点的音频片段（自动选择空闲音轨，必要时补轨），二者写入 `lnk_*` 联动组。`linked=true` 的移动/修剪/分割同时对整组生效；分割后左半保留原组、右半新建组，避免一组出现四个片段。解除联动后可单独移动音频做 J/L cut。
- **效果/滤镜/转场/标记**：效果参数仍只接受静态参数（`keyframes` 返回 422）；元素变换/透明度关键帧已支持。滤镜与转场使用素材库 manifest：滤镜支持颜色矩阵、通道曲线、安全表达式、高斯模糊、3×3 锐化和 `.cube` 3D LUT，转场从固定渲染器原语中选择；内置项和 `ASSET_LIBRARY_DIR` 下的用户/在线 manifest 共用同一套校验。规范见 [asset-library-manifests.md](asset-library-manifests.md)。转场按 `transition_catalog.py` 的清单校验类型、轨道、时长、对齐和参数，允许不同素材同轨首尾相接；素材余量不足产生 warning 并在渲染时冻结画面。叠加层 `effects` 复用同一套滤镜清单，在叠加图像栅格化后、transform/blend 之前应用，因此只影响叠加层本身；预览侧对叠加图片使用同一套 SVG/WebGL 滤镜链。标记锚定时间线绝对时间，不随波纹删除移动。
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
│   ├── project.json             # schema 1.7 当前状态
│   ├── project.json.bak         # 上一次成功写入
│   ├── project.json.pre-1.1.*   # 迁移前备份
│   ├── changes.jsonl            # 追加式变更流
│   ├── idempotency.json         # 幂等账本
│   ├── workspace/{client}.json  # 视图状态
│   └── snapshots/               # index + versions + checkpoints
├── covers/          # 导入的封面图片
├── renders/         # 导出任务：snapshot/status/cover.jpg/output.mp4
└── logs/            # analysis-{run_id}.log（引擎 stdout/stderr）
```

旧的 run 目录只保留最近 `ANALYSIS_KEEP_RUNS`（默认 2）次的中间产物；更早的 run 删除 `frames/`、`clips/`、`cache/` 等重资产，但两份产品 JSON 和数据库文档记录保留。

素材库 manifest 不在单个项目目录内，而是位于 `ASSET_LIBRARY_DIR`（默认 `storage/asset_library/`）：

```text
asset_library/
├── filters/         # *.json，storyforge.filter/1
└── transitions/     # *.json，storyforge.transition/1
```

内置 manifest 打包在 `backend/app/effect_library/manifests/`，与用户/在线素材库使用同一套 Pydantic 校验和目录合并逻辑。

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

- `schema_version = "1.7"`，`document_type = "storyforge.editing_project"`；旧文档打开时按 `1.0→1.1→1.2→1.3→1.4→1.5→1.6→1.7` 链式迁移（只补版本/默认字段，不改用户数据）。另有一次文字定位数据迁移：旧文档把 `TextVisualStyle.position.x_pct/y_pct` 烘焙进每条文字的 `transform.x/y`，样式位置归零为 50/50（保留 `anchor`），并在 `extensions.text_layout.position="item"` 写标记；迁移幂等，快照/撤销恢复旧文档时也会执行。
- 顶层包含 `meta`、`settings`、`assets`、`collections`、`text_styles`、`transcripts`、`storyboards`、`sequences`、`extensions`。
- `sequences[].tracks[]` 初始为 `V1` / `A1` / `S1`，可继续添加同类型轨道；`items[]` 是 `clip` / `text` 判别联合；音频片段可引用视频素材音轨或独立音频素材，文字只放 `subtitle` 轨。
- 片段保存 `timeline_start_ms`、素材窗口 `source.in_ms/out_ms`（text 用 `duration_ms`）和 `transform`（x/y/scale/rotation/opacity/anchor/keyframes）；`timeline_end_ms`、序列 `duration_ms` 等派生值读取时计算，不落盘。
- `Transition.params` 按标准清单校验并补默认；素材余量不落盘，由渲染器按 `duration_ms`、`alignment` 和素材时长计算。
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
3. 启动时先做跨项目复用：按 `media_files.content_sha256` 查找同一视频、`pipeline_signature` 一致、`engine_status in (succeeded, partial)` 且 `index_status=ready`、`is_active=true` 的 run。命中则把它的两份 JSON 复制到本项目 run 目录并直接重新入库，不启动分析引擎；`force=true`（重新分析）或 `reuse_allowed=false` 时跳过复用。未命中或复用失败才进入引擎。
4. `AnalysisEngineRunner` 用子进程调用 `analysis_engine/main.py`，参数包含 `--video`、`--output`、`--config`、`--progress-jsonl`；stdout/stderr 写入 `logs/analysis-{run_id}.log`，超时默认 1800 秒。
5. 引擎阶段事件写入 `debug/progress.jsonl`；后端轮询并映射为 0–90% 的 `stage/progress/message`，入库与向量化继续推进到 100%。
6. 引擎成功后校验两份 JSON，写入 `analysis_documents`（`overall` + `detail`），再抽取 7 类语义块并调用 Embedding。
7. chunks 与文档在同一事务写入；成功后新 run 设为 `is_active=true`，旧 run 及其 chunks 设为 inactive；失败时保留旧 active run。
8. 新 run 失败但引擎成功时，`engine_status` 保留 succeeded/partial，`index_status=failed`，可调用 `POST /api/analysis/runs/{run_id}/reindex` 只重跑切块与向量化。
9. 后端重启时，running 任务标记 failed，queued 任务重新入队。

### 检索

`RetrievalService` 使用查询文本的 `text_type=query` 向量，在 `analysis_chunks` 上按 `project_id + is_active` 过滤并做余弦检索；支持 `media_id`、`kinds`、时间范围过滤，按 kind 配额去重。该接口目前仅用于调试和验收。

### 证据引用

所有 chunk 的 `ref` 都是指向 `analysis_detail.json` 的 JSON Pointer（如 `/scenes/0`、`/dimensions/visual/segments/1/frames/3`）。API 和 Agent 后续通过 `analysis_documents.payload` 回查证据，不读取服务器文件路径。

### Agent 工作流（Phase 3：storyboard / shotsList / instruction + S1–S5）

新导演/剪辑 Agent 位于 `backend/app/agent/`，按 `docs/new-director-editor-agent-design.md` 实现。用户只和导演对话；导演产出 storyboard、shotsList 或 instruction，剪辑只写草稿，正式提交由编排层在阶段 checkpoint 完成。

模块边界：

- `orchestrator.py`：一个 turn 的执行器。创建/复用草稿，运行导演循环，再按导演产物分支：storyboard 走 S1–S5；shotsList 走严格应用 + `first_cut` checkpoint；instruction 走确定性执行 + 可选短编辑器循环 + `turn_end` checkpoint。逐阶段校验、提交 checkpoint。同一项目同时只跑一个 turn；任务在线程池后台执行。
- `turn_planner.py`：每轮在导演/剪辑之前做一次轻量 LLM 路由。输入用户原话、时间线摘要和 storyboard 约束，输出 `{"mode":"rebuild|post|answer|shot_list|instruction","stages":[...],"target_duration_ms":...}`；`mode=post` 直接跑指定后期阶段，`rebuild` 走导演 + S1，`shot_list`/`instruction` 交给导演产出对应产物，`answer` 交给导演回答。显式 `mode_hint=shot_list|instruction` 会绕过路由。只有 LLM 不可用或输出非法时才退回 `_is_post_only_request` / `plan_post_stages` 的关键词兜底；事件为 `agent.turn.plan`。项目创建时如果锁定了 `agent_mode`，编排层会覆盖 planner 对 storyboard / shot_list 的选择；导演误用另一种 `emit_*` 会收到 `AGENT_PROJECT_MODE_MISMATCH` 并重试，instruction 局部修改不受影响。
- `shot_list.py` + `instruction.py`：Phase 3 的两个纯逻辑模块。`shot_list.py` 负责 shotsList 的规范化、可用范围/转场/时长校验、编译成 `PlanApplyRequest`、以及应用后逐段对账；`instruction.py` 负责把导演已解析的 target 展开成具体 item（支持 item_ids / time_range / track_ids / beat_ids），确定性地执行 transaction op 或目录操作，并读回验证 `expected_outcome`，同时检查是否误改非目标片段。一次用户请求需要多处关联修改时，导演可以发 `operations` 数组（每条有自己的 operation/target/params）；剪辑按顺序执行并汇总验证，整批只提交一个 `turn_end` checkpoint。
- `stages.py`：固定阶段定义与后期阶段规划。S1 必跑；S2–S5 由 LLM 路由结果和 storyboard `constraints`（`fine_cut.enabled`、`visual.look`、`music.enabled`、`subtitles.enabled`）共同决定；`只粗剪 / 不要后期 / skip_post_stages=true` 直接跳过后期。重建模式下即使路由只点名 fine_cut/audio，也会把 storyboard 约束里的 visual/music/subtitles 重新应用，除非用户明确否定。
- `llm.py` + `protocol.py`：OpenAI 兼容 chat-completions 客户端（默认 DashScope `qwen3.8-flash`），使用严格 JSON 决策协议 `tool / emit / ask / report / done`，不用 provider native tool calling。请求默认先带 `response_format={"type":"json_schema",...}` 约束决策信封，provider 返回 400/422 时依次降级到 `json_object`、再到纯提示词（`AGENT_JSON_MODE`）；`finish_reason=length` 会明确报告为输出截断。HTTP 客户端进程内复用，使用 certifi CA 且 `trust_env=False`，避免 Windows 上每次调用重建 httpx Client 时卡在系统证书库/代理探测。每次模型调用写 `agent.llm.started` / `agent.llm.completed` / `agent.llm.failed` 事件，前端显示“等待模型返回”而不是看起来卡死。结构化输出只保证信封形状，不保证工具参数合法，所以循环仍做解析、修复和二次校验，最多 2 次修复；修复耗尽且本阶段有成功写入时会请求一次强制收尾报告。
- `director_tools.py`：`emit_storyboard`、`emit_shots_list`、`emit_instruction`、`ask_user`。`emit_storyboard` 拒绝 beat 中出现 `source_in_ms/source_out_ms/timeline_start_ms` 等精确时间，校验后写入草稿并立即释放给剪辑；传 `storyboard_id` 时修订已有故事板，并按 id → purpose → order 保留未改 beat 的 id，避免已落地片段失联。`emit_shots_list` 由 `shot_list.py` 规范化：校验素材、源区间（含 `usable_ranges`）、order、非相邻复用、转场、总时长和用户手工片段保护，编译成 `PlanApplyRequest` 后在文档副本上 dry-run，通过后存 `director_artifacts(kind="shot_list")`；有分析详情但未 `probe_asset` 的 ready 素材会被拒绝（`AGENT_SHOT_LIST_UNPROBED`），避免凭素材卡猜精确时间。`emit_instruction` 只接受操作目录里的可写操作；target 缺失时回退到当前选中，仍无法解析就返回可重试的 `AGENT_INSTRUCTION_TARGET_REQUIRED` 并提示 `ask_user`，不猜 id/时间。三者都支持 `preview_only=true`：只存 artifact，不启动剪辑；用户之后说“开始剪”时，shotsList 预览会被直接复用，不再要求导演重想。
- `editor_tools.py`：核心写工具 `execute_operations`、`add_text`、`add_track`、`run_operation`、`report_stage`，S1 额外加载 `apply_shots_list`，按阶段加载 `audio_edit` / `duck_audio` / `tts` / `import_asset` / `import_transcript` / `generate_subtitles` / `update_text_style`。`apply_shots_list` 把清单编译成一次原子 `apply_plan`，应用后按 `provenance.rationale=shot_list:{id}` 逐段比对素材、源区间、时间线起点、转场和总时长；不一致返回 `AGENT_SHOT_LIST_APPLY_MISMATCH`，同一 turn 重复应用返回 `AGENT_SHOT_LIST_ALREADY_APPLIED`。`replace_clip_source` 是 Phase 3 复合操作：内部 delete + add，保留时间线位置、transform、效果、beat/shot 绑定和联动音频。所有写操作经 `DraftMixin` → `MutationCore` 或草稿字幕/样式方法，每步只推进 `draft_revision`，并写 `draft.updated` / `draft.diff` 事件。`import_asset` 用 `AGENT_ASSET_IMPORT_TIMEOUT_SECONDS`（默认 1800s）给一次导入设总时限：艺术字模板会连带下载多个字体，httpx 的单次读超时约束不了总耗时。在线素材库带宽很小，所以这个值刻意设得很大，只作为最后保险；正常等待期间前端会显示 `agent.tool.started` 的“正在执行 …”。只有真的超过半小时才返回可重试的 `AGENT_ASSET_IMPORT_TIMEOUT` 并提示换素材。`duck_audio` 以片段现有包络的最高增益为基准计算闪避（例如已有 -8dB 时闪避到 -20dB），不会把用户先设好的增益抹回 0dB；`audio_edit` 若淡入淡出值与当前值完全相同会返回 `AGENT_NO_CHANGE`，避免模型反复提交同一个空操作。多轨是一等能力：`add_text` 省略 `track_id` 时自动选择有空位的字幕轨、全部占用则新建；显式 `track_id` 已满时自动降级到空闲轨；`add_track` 可显式建视频/音频/字幕/叠加轨；BGM/SFX 不叠在 A1 原声轨。
- `read_tools.py`：项目简报、素材列表/素材卡、语义检索、`analysis-window`、时间线摘要/窗口、片段/依赖/能力、故事板对账、草稿校验；`read_capabilities(stage=...)` 返回当前阶段的操作、效果、转场和文本样式目录，`read_speech_intervals` 返回字幕/转录映射后的人声区间，`analyze_timeline_gaps` 用区间合并/连通块方式求每条轨道的 lead/internal/tail 空洞、覆盖终点和是否达到故事板目标，`search_library` 搜索在线素材库。粗剪/精剪在 report 前应调用空洞分析；第一阶段的 checkpoint 也会用 V1 实际覆盖终点阻止“BGM 撑到目标时长但视频只有一半”的提交。
- `operation_registry.py`：16 个 transaction op + `add_text` / `audio_edit` / `duck_audio` / `tts` / `import_asset` / `import_transcript` / `generate_subtitles` / `update_text_style` 复合操作目录，支持 `list_operations` / `describe_operation` / `run_operation`。
- `store.py` + `models.py`：复用 `director_sessions/messages/artifacts/events/jobs` 五张表；启动时自动补 agent 列（`active_draft_id`、`current_turn_id`、`base_sequence_revision`、`cancel_requested` 等）。启动时会移除旧导演的一次性去重索引 `uq_director_completed_hash`（新 agent 每轮 `input_hash` 为空，幂等靠 `client_message_id`），并把遗留的 `running/queued` turn 收尾为 `partial`/`failed`，避免前端永久轮询。Agent turn 的线程和草稿都在进程内，因此测试时不要用 `uvicorn --reload`，否则改文件会中断正在执行的任务。

阶段执行与提交：

1. 导演读项目简报、素材卡、时间线摘要，产出 2–8 个 beat 的 storyboard 和后期开关。
2. 编排层把 storyboard 写入草稿并 `approved_by="director_agent"`，同时把序列绑定到该故事板。
3. S1 剪辑对每个 beat 选 1–4 个片段，写 `beat_id` 和 rationale，把 V1/A1 铺出来。编排层做硬校验：整份文档结构、每个 beat 落地且时长在 `duration_range_ms`、总时长在故事板范围 ±2%/±1s。失败最多再修 2 轮；仍失败则 `partial`，不提交。
4. 通过后把 `beat_map` 写进草稿，调用 `commit_draft(stage="first_cut")`：一次全文档校验、一次 CAS 写盘、一个 revision、一个 undo 点、一条 change feed。
5. 编排层按 `stages.plan_post_stages()` 依次运行 S2 精剪、S3 视觉、S4 音频、S5 字幕。每个阶段有独立目标、规则、工具集和步数预算；阶段结束先做该阶段校验，再提交对应 checkpoint（`fine_cut` / `visual` / `audio` / `subtitles`）。没有产生文档变更的阶段记 `checkpoint.skipped`，不产生空 revision。
6. 每轮先由 `turn_planner` 判断是 `post`（整类后期修改）、`instruction`（单个明确对象）、`shot_list`（精确清单）、`rebuild`（改故事线/补画面/改总时长）还是 `answer`。`post` 跳过导演和 S1，只跑计划里的后期阶段；`instruction` 只运行导演一次短调用 + 确定性执行；`shot_list` 运行导演产清单 + 严格应用；`rebuild` 走完整 storyboard + 粗剪，再按计划 + storyboard 约束跑后期。显式 `mode_hint` 可绕过路由。LLM 路由失败时才使用关键词兜底。storyboard 的 beat 总时长必须覆盖 `target_duration_ms`，且 `target_duration_ms` 要与 planner 给出的目标时长或用户明确要求一致（例如“一分钟”），否则导演会收到可重试的时长不一致错误。
7. shotsList 应用后，编排层用 `compare_applied` 再核对一次：段数、素材、源区间、时间线起点、转场和总时长必须与清单一致；帧对齐容差为一帧。instruction 执行后读回目标，验证 `expected_outcome`，并警告意外改动非目标片段。两类产物分别提交 `first_cut` / `turn_end` checkpoint。
8. 任一阶段校验失败/冲突/步数上限：任务标记 `partial`，该阶段草稿保留供预览和丢弃；已提交的早期 checkpoint 保留。全部完成时 artifact 标记 `applied`，草稿销毁。

S2–S5 的本地能力：

- S2 精剪：`update_item` 修剪出入点/变速、`split_item`、ripple `delete_item`、`add/update/remove_transition`、`replace_clip_source`（换素材/源区间，保留位置、效果、联动）。
- S3 视觉：`add/update/remove_effect`（效果目录含内置滤镜和 LUT）、`update_item` 的 transform/blend、`add_item` overlay/art_text、`import_asset` 导入滤镜/叠加。艺术字流程：`search_library(type="art_text")` → `import_asset`（同时导入模板字体）→ 从 `asset.art_text.slots` 取槽位 → `add_item kind="overlay"` 传 `art_text={template_asset_id, slots}`；改字用 `update_item` 的 `art_text`，保留 `template_asset_id`。草稿 rebase/checkpoint 会同步正式文档的字体池，避免模板字体在提交时丢失。
- S4 音频：`audio_edit`（淡入淡出/包络）、`duck_audio`（按字幕或转录映射的人声区间写包络）、`tts`（MiMo 合成并落到音频轨）、`import_asset` 导入 BGM/SFX。
- S5 字幕：`import_transcript`（复用分析语音句段）、`generate_subtitles`（拆句/帧对齐/防重叠）、`add_text`、`update_text_style`（共享样式）和 `update_item` 的独立 `text_style`。`add_text` 的 `items` 支持带 `item_id` 批量修改现有文字，也接受 `start_ms`/`end_ms` 与 `text` 别名；`text_style`/`update_text_style` 会把 `font_size_px`、`outline_width_px`、`color` 等扁平字段合并进当前样式，而不是用默认样式整体覆盖；`changes`/`updates` 包装也支持。

API（`/api/projects/{id}/agent`）：

```text
POST /sessions
GET  /sessions/{sid}
POST /sessions/{sid}/messages          # client_message_id 幂等
GET  /turns/{turn_id}
GET  /turns/{turn_id}/events?since_seq=
GET  /turns/{turn_id}/events/stream    # SSE
POST /turns/{turn_id}/cancel
POST /turns/{turn_id}/answers
GET  /artifacts/{artifact_id}
GET  /drafts/{draft_id}/brief|timeline|project
POST /drafts/{draft_id}/discard
```

事件包括 `turn.started`、`director.tool`、`director.artifact`、`editor.stage.plan`、`editor.stage.started`、`editor.stage.report`、`editor.feedback`、`director.feedback.revised`、`agent.tool.started`、`editor.tool`、`agent.loop_guard`、`draft.updated`、`draft.diff`、`checkpoint.started/committed/skipped/failed`、`user.question`、`turn.completed/failed/blocked/cancelled`。所有工具在真正执行前先写 `agent.tool.started`，在线素材下载等慢调用期间前端显示“正在执行 …”，而不是停在上一条事件上看起来卡死。前端编辑器右侧的「AI 剪辑」抽屉轮询 turn + events，按 `draft_id` 读取草稿 brief/timeline/project；主预览和主时间线直接渲染草稿（视频可播放、可拖动播放头、可缩放），编辑操作在草稿视图下锁定，可用横幅一键切回正式文档继续手动编辑。任一 checkpoint 提交后刷新正式文档。

剪辑每阶段步数上限默认 400（`AGENT_EDITOR_STAGE_STEPS`），每个阶段独立计数。达到上限时不丢弃草稿：任务标记 `partial`，当前阶段 `blocked`，草稿保留供预览和丢弃，已提交的早期 checkpoint 保留。

循环还会检测空转，但不会把“逐个读不同片段”当成循环：同一工具+参数重复 3 次提醒，6 次结束；同一工具连续 4 次返回相同错误也直接结束（`reason=fail_repeat`），避免参数形状错误在 1000 步预算下空转；只有连续 60 次没有有效变更且最近 30 次调用几乎是同一批参数时，才以 `AGENT_TOOL_LOOP` 结束本阶段。产物工具有独立保护：同一份 `emit_storyboard` / `emit_shots_list` 参数连续失败 3 次，或连续 8 次 emit 失败，导演会停止重试并转为 `ask_user`（事件 `agent.loop_guard`，`reason=emit_repeat`），避免在 shotsList 的 1000 步预算下反复提交同一份无效清单。字幕阶段不会把 `probe_asset` 当作可用读工具，而是提示改用 `read_dependencies` / `import_transcript` / `generate_subtitles`；`read_speech_intervals` 同时返回 `speech_sources`（asset_id + 源时间 + 台词文本），避免模型逐素材探测。结束时不提交当前阶段，草稿保留，并写 `agent.loop_guard` 事件。剪辑历史窗口默认 32 条（`AGENT_HISTORY_MESSAGES`），减少因上下文过短而反复读取同一片段。

写操作按真实文档差异判断是否算进展：只刷新 `updated_at` / `provenance.updated_by` 的调用会返回 `data.no_change=true`，不再重置空转计数，并在重复时给出专门提醒。`update_item.transform` 在 agent 边界做严格校验，只接受 `x/y/scale/rotation/opacity/anchor/keyframes`（`pos_x/pos_y` 作为别名），拒绝 `scale_x` 等未知字段和 `"?"` 占位值；`execute_operations` 与 `run_operation` 两条路径都会校验。这样模型把 schema 字段名当成值提交时不会再出现“每次都成功但什么都没改”的死循环。

`transform.x/y` 是画幅设计像素，不是 0–1 比例。`read_timeline_summary`、`read_window`、`read_item`、`read_capabilities` 都返回 `frame`（`width_px` / `height_px`）和移动示例，`read_item` 还返回当前 `transform_pct`（偏移百分比）；文字额外返回 `text_position_pct`（绝对位置，0–100）。agent 同时接受显式的 `x_pct/y_pct`（百分比偏移）和 `x_ratio/y_ratio`（比例偏移），在写草稿前按当前序列画幅换算成像素；`x` 与 `x_pct` 同时出现会报错。若模型仍把 `y=-0.32` 这类小于 1 的像素值当成比例，工具结果会附带 warning，给出像素和百分比的等价写法，但保留这次写入（子像素微调本身是合法的）。`update_item` 的 transform 补丁会与片段当前 transform 合并，只改 `y` 不会重置 `scale`、`opacity` 或已有的关键帧动画。

文字位置有独立入口：`add_text` / `add_item` / `update_item` 的 `position={x_pct,y_pct}` 是绝对画面百分比（50 居中、82 约为下三分之一），工具会换算成该文字的 `transform.x/y`；它与 `transform.x/y/x_pct/...` 互斥。`TextRole` 只表示语义，切换角色不移动文字；创建时 `subtitle` 默认 82%，其他角色默认居中。`text_style.position` 的 x/y 已废弃（只有 `anchor` 仍用于左/中/右对齐），agent 写非 50 的值会收到可重试错误。

如果剪辑本阶段已经有成功写入，但连续多次输出非 JSON（例如只写了自然语言总结或输出被截断），协议修复耗尽后会额外请求一次“只输出收尾 report”的最小 JSON；成功则照常校验并提交本阶段，失败才标记 `partial` 并保留草稿。该事件为 `agent.final_report`。

instruction 是导演交给剪辑的契约，不由编排层直接执行。剪辑 agent 收到 `INSTRUCTION`（goal / target / params / expected_outcome）后自行选择实现方式：`operation="animate"` 时，文字/字幕写 `update_item.text_style.animation`，艺术字/叠加写 `update_item.transform.keyframes`；`add_effect` 只支持静态参数。剪辑写后读回，编排层用写前/写后快照做结构化校验（动画指令会检查 `animation.preset` 或 `transform.keyframes` 是否真的写入）。

如果校验未通过或剪辑在 `report_stage.issues` 里报告目标未达成，编排层写入 `editor.feedback` 事件并把问题带回导演；导演可以修订 instruction 后重新 `emit_instruction`（旧产物标记 `superseded`），也可以 `ask_user`。同一个问题最多 2 轮，超过后本阶段 `blocked`、保留草稿。提交时若正式文档已被用户并发修改，`checkpoint.failed` 事件和 turn result 会带 `conflict` 与两个 `options`（基于最新文档重试 / 丢弃草稿），不自动合并。

已实现：EditorFeedback 2 轮闭环、冲突选项、历史窗口压缩、token 与可选成本统计（`AGENT_COST_*_PER_1M_TOKENS`）。未实现：冲突后的自动操作重放、故事板预览在“开始剪”后的复用（shotsList 预览已支持）、独立评测集。

Phase 0 保留的接入原语仍有效：`EditingService.write_as(actor)`、`PUT /editing/director-binding`（含 `beat_map`）、`apply_plan`、紧凑读写、`analysis-window` 和素材卡接口。

### Timeline 工程（多轨 / 预览 / 导出已接入）

`editing/project.json` 是剪辑结果的唯一可编辑真源，前端 `/projects/:projectId/editor` 完全从工程文档渲染素材池、故事板、转录、多轨时间线和检查器。当前 schema 为 `1.7`，旧文档自动按 `1.0→1.1→1.2→1.3→1.4→1.5→1.6→1.7` 链式迁移。`1.3` 为视频片段增加 `blend_mode` 与 `speed_curve`，并为导出增加可选封面（封面不写入工程文档）；`1.4`/`1.5` 增加素材库来源、项目字体、叠加轨与艺术字；`1.6` 为音频片段增加 `fade_in_ms`、`fade_out_ms` 与 `audio_envelope`，并为文本样式增加 `animation`（入场/出场预设）；`1.7` 为故事板增加 beat 模式（`mode`/`beats[]`/`beat_id`）与 `extensions.director.beat_map`，旧 shot 故事板保持默认 `mode="shots"`；预览与导出共用 `rendering/audio_envelope.py` 与 `rendering/text_render.py` 的同一套求值公式。片段时长统一由 `item_timeline_duration_ms` 计算：匀速为 `源区间 / speed`，曲线再除以曲线积分平均速度，因此两种变速都会改变时间线长度；曲线只保存归一化控制点，分割时分别重采样两半并保持各自时长与切点连续。

- 轨道：`video` / `audio` / `subtitle` 均可多轨；组内 `index` 唯一，视频 `index` 越大越在上层。前端显示视频轨按 index 降序、音频/字幕按升序。放置片段时优先选空闲同类轨，全部占用则自动补轨；也可手动添加/删除空轨、把片段移动到其他兼容轨道。
- 素材：视频与独立音频均可上传；音频素材经 ffprobe 写入时长，不进入内容分析。音频片段只落 audio 轨，视频素材的联动音频也落 audio 轨。
- 素材删除：`DELETE /projects/{id}/media/{media_id}` 先检查时间线引用，仍在使用的素材返回 422；未被使用的素材从工程文档 `assets[]` 移除，同时清理转录、故事板候选引用、分析 run/document/chunk、源文件和 `analysis/{media_id}` 目录。分析中的素材返回 409。
- 素材替换/重连：`PUT /projects/{id}/assets/{asset_id}/content` 保留 asset ID 与 media ID，更新 MediaFile 行、`source.relative_path/sha256/probe` 并重置失效的分析状态。新素材更短时默认 422 并列出受影响片段；`clamp=true` 裁剪出点并写 warning。文件先写新副本，文档写失败时恢复数据库行并删除新文件；成功后删除旧文件。在线素材 `POST /asset-library/import` 的 `replace=true` 复用同一路径，保留 asset ID。
- 元素变换：`ClipItem` / `TextItem` 都有 `transform{x,y,scale,rotation,opacity,anchor,keyframes}`；x/y 为相对画幅中心的设计像素，关键帧时间相对元素起点。关键帧覆盖位置/缩放/旋转/透明度，支持线性、缓入、缓出、缓入缓出；分割/修剪自动 normalize/slice。
- 文字：`TextItemText` 可带 `style` 独立样式快照，覆盖共享 `style_id`；支持字体、字号、字重、斜体、填充、描边、阴影、背景、对齐、行高、安全区和入场/出场动画（`fade` / `slide_up` / `slide_down` / `pop`）。文字位置只由每条 item 的 `transform.x/y`（相对画面中心）决定，样式 `position.x_pct/y_pct` 已废弃并归零，`position.anchor` 仍决定文字块的左/中/右对齐基准；共享样式不再移动文字。工具栏「文字」在播放头新建 3 秒标题；生成字幕在创建时写入 82% 的默认 transform，之后每条字幕可独立移动。动画只影响缩放、位移和透明度，不重新排版；共享样式动画会同步影响所有引用字幕。
- 转场：标准清单 `transition-catalog.py` / `docs/transition-catalog.md`；支持 `cross_dissolve`、`slide`、`wipe`、`zoom_dissolve`、`audio_crossfade`，允许不同素材同轨首尾相接。`params` 由服务端按清单补默认并严格校验。素材余量不足不再拒绝，而是在预览/导出中冻结画面并产生 warning。
- 对白区间：`GET /editing/sequences/{sequence_id}/speech-intervals` 从可见字幕轨生成合并后的只读区间（左闭右开、时间线绝对毫秒），供时间线显示和后续闪避组合使用；不读写工程文件。
- 音频波形：`GET /projects/{id}/media/{media_id}/waveform?points=64..4000` 用 ffmpeg 解码为 4kHz 单声道并归一化峰值，缓存到 `assets/waveforms/{media_id}-{points}.json`；缓存按源文件 mtime/size 失效，素材替换后自动重算。前端时间线在音频片段上绘制波形。
- 多轨预览：时间线主时钟驱动所有可见视频轨（每轨在当前转场窗口内可同时出两层）、所有音频轨（独立 `<audio>` 混音）和所有字幕轨（可同时多条文字）。视频槽池按 item 复用、动态扩容、有上限；漂移超过阈值才 seek。`opacity` / `audio_gain` 生效；素材库滤镜无 LUT 时通过动态 SVG `feColorMatrix` / `feComponentTransfer` / `feGaussianBlur` / `feConvolveMatrix` 生效，有 3D LUT 时由 WebGL2 画布完成颜色阶段、SVG 完成空间阶段；`color_correct` 已迁移为滤镜。
- 画面按序列 `format` 绘制：预览框比例来自 `width/height`，视频素材以 `object-fit: contain` 适配；竖屏素材按画幅高度缩放并水平居中。
- 导出性能：逐帧渲染是 CPU 密集的 Python 路径。颜色滤镜（矩阵/曲线）会先编译成 33³ LUT 交给 PIL 的 C 实现，避免每帧把 1080×1920 RGBA 转成 float32 再转回；纯空间滤镜（sharpen/blur）直接走 PIL。叠加层的静态 x/y/scale/rotation 几何会缓存，只有 opacity 关键帧逐帧计算，避免整片艺术字每帧重做全画幅缩放。实测带 12 段 warm_film+sharpen 和 55s 艺术字叠加的 1080×1920 时间线，单帧合成从约 211ms 降到约 82ms；颜色路径与 numpy 直接计算的平均像素差约 0.05/255。导出仍与 API/agent 同进程，渲染期间会争用 CPU 和 GIL，建议不要在 agent 任务同时导出。
- 时间线导航与多选：轨道区普通滚轮横向滚动，Ctrl+滚轮以指针位置为锚缩放；Ctrl+点击切换片段选中，轨道空白处拖动框选（Ctrl 追加）；选中集合存于 `selectedItemIds`。
- 批量编辑：`batch-move` / `batch-delete` 一次写入，联动组自动展开，只递增一次 revision、只产生一个撤销点。`POST /editing/transactions` 支持 add_item / update_item / delete_item 的原子事务：在文档副本上顺序应用、统一校验、一次写盘；支持 `dry_run`（只返回 issues/warnings，不写盘）、`expected_revision` 和 `idempotency_key`，任一操作失败整次回滚。事务允许“先延长 A、再移动 B”这类中间态临时重叠：只要 B 在同一事务的后续操作里被移动/删除/拆分，前面操作对 B 的重叠检查会延后，最终仍由 `validate_document` 校验。重叠错误会返回 `candidate_item_id`、`conflict_item_id` 和双方时间区间，Agent 可据此调整操作顺序或时间。
- 复制/粘贴：前端剪贴板保存选中片段的深拷贝与相对时间、源轨道，`Ctrl+C` 复制、`Ctrl+V` 粘贴到播放头、`Ctrl+D` 复制到片段之后；粘贴通过事务一次写入，新片段获得新 ID 和新的效果 ID，第一版不重建 A/V 联动组。
- 撤销：每个用户编辑写入前把上一版 `project.json` 复制到 `editing/undo/`（最多 50 份）；`POST /editing/undo` 恢复并合并 revision，资产库保留当前值。
- 前端按目标对象 revision 做 CAS；冲突横幅展开 `changed[]`；workspace 静默保存，不参与保存状态。
- UI 动画：当前版本删除全局 reduced-motion 覆盖，并强制 Element Plus 滚动条淡入淡出，忽略系统“减少动态效果”偏好。

尚未实现：多序列、效果参数关键帧、图片/文字卡、评论审阅、自动故事板候选。

### 渲染任务

`renders/{job_id}/` 保存导出快照（`snapshot.json`）、状态（`status.json`）、可选封面（`cover.jpg`）和成片（`output.mp4`）。`POST /editing/renders` 可在请求体覆盖 `width` / `height` / `fps` / `video_bitrate_kbps`；未提供时沿用序列 `format`，码率按分辨率与帧率估算。服务端把输出规格写入 `status.json`（含音频固定 192 kbps 的预估大小），完成后记录实际 `size_bytes`。渲染在后台线程中逐帧合成：视频轨按 index 叠加并按 `blend_mode` 使用 W3C 可分离混合公式，转场按标准清单分派，文字用 Pillow 排版/描边/阴影/背景，元素变换与关键帧使用同一套求值公式，速度曲线按积分平均速度决定片段时长，并把源素材按累计积分映射到该时长；音频轨解码为 48kHz PCM 后按同一映射重采样，再按 `audio_gain` 与转场增益混音；最终通过 FFmpeg 以目标分辨率、帧率和码率编码 H.264/AAC MP4。封面可以截取时间线某一帧（预览按当前导出规格渲染），也可以导入图片，按画幅裁切后作为 `attached_pic` 流写入 MP4。渲染请求可带 `start_ms/end_ms` 只导出选区，也可带 `quality=draft|standard|high`：草稿默认使用半分辨率和约 35% 码率，标准保持原默认，高质量在自动码率基础上提高 25%；封面帧会被夹到导出区间内。接口提供任务列表、进度轮询、封面预览和文件下载。当前没有 Celery/Redis，任务状态落盘，服务重启会把中断任务标为 failed。

### 存储抽象

所有路径与读写都集中在 `LocalStorageService`。如果未来迁移到 MinIO/S3，建议在服务层依赖一个稳定的存储接口，并保持 API 仍然只以项目/素材 ID 为标识。不要先引入抽象层，等第二个实现出现时再抽取。

## 6. 当前不包含

- 导演 Agent、剪辑 Agent（旧实现已移除，等待重新设计）
- 项目级合并 overall
- Celery/Redis、任务取消、自动重试、分布式 Worker
- Rerank、混合检索、查询改写、对话式检索 UI
- 帧缩略图
- 多序列、效果参数关键帧、曲线编辑器、在线音乐库
- 图片/文字卡/纯色片段、蒙版/抠像/画中画
- 多轨混音表
- slip/slide/roll、曲线级关键帧编辑、转场拖拽调时长
- 评论/审阅/审批流、版本 diff 可视化
- 自动故事板候选检索
- 多用户、登录、权限和项目归属
- 改名校验、批量上传、断点续传
- Alembic 数据库迁移、对象存储、Linux 部署适配

这些都不应影响当前的目录、API 和状态模型继续演进。