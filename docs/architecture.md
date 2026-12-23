# StoryForge 架构

本文描述当前代码的实际结构，而不是早期规划。工程文档 schema 为 **1.7**（`backend/app/editing/schema.py:36`）。数据库为 SQLite，后端与分析引擎共用单一 Python 运行时，桌面版由 Electron 打包为 Windows 安装包。

## 1. 系统边界

StoryForge 是单机桌面应用：Electron 壳启动本地 FastAPI 后端和内置 Python 运行时，前端是打包后的 Vue 工作台；开发时可用浏览器 + Vite 独立运行前后端。核心组成：

- **前端（Vue 3）**：项目列表/详情、剪辑工作台、设置页、Agent 面板、导出对话框。
- **FastAPI 后端**：API、剪辑域、Agent 编排、分析任务队列、渲染任务、模型网关接入、静态前端托管与 API token 保护。
- **分析引擎**：`backend/analysis_engine` 由后端以子进程调用，不导入 FastAPI、不连接数据库；产出两份 JSON 与中间产物。
- **SQLite**：`<data_dir>/storyforge.db`，保存项目、素材、分析结果与向量 BLOB、Agent 会话/事件。
- **本地文件存储**：项目、素材库、工程文件、渲染产物都位于数据目录（`data_dir`）。
- **模型网关 `backend/model_gateway`**：统一管理六类用途（导演 / 剪辑 / 视觉 / 向量 / ASR / TTS）的模型配置与适配器；唯一配置源是 `<data_dir>/model_settings.json`。
- **云端能力**：LLM（导演/剪辑/视觉）、Embedding、ASR、TTS 通过模型网关走 HTTP API；VAD（Silero）与 CED 声音事件分类在本地运行。
- **在线素材库**：外部只读服务，本仓库只实现服务端代理与导入（`backend/app/asset_library/`）。

```mermaid
flowchart LR
    Electron["Electron 壳 / 浏览器"] --> Browser["Vue 3 工作台"]
    Browser -->|HTTP /api| API["FastAPI /api"]
    API --> FS["data_dir：项目/工程/渲染文件"]
    API --> DB["SQLite (storyforge.db)"]
    API -->|subprocess + --model-settings| Engine["analysis_engine"]
    Engine -->|VAD / CED 本地| Engine
    Engine -->|两份 JSON| API
    API --> GW["model_gateway"]
    Engine --> GW
    GW --> LLM["云端 LLM"]
    GW --> Embed["云端 Embedding"]
    GW --> TTS["云端 TTS"]
    GW --> ASR["云端 ASR"]
    API -->|只读代理| Lib["外部在线素材库"]
```

注意：分析引擎不连接数据库，只负责「视频/图片 → 两份 JSON + 中间产物」；数据库写入与切块由后端负责。

## 2. 分层

```mermaid
flowchart TB
    UI["frontend/src<br/>Vue 3 + Pinia + Axios"]
    ROUTES["backend/app/api/routes<br/>HTTP 校验 / 状态码 / 流式响应"]
    SERVICES["backend/app/services<br/>项目 / 分析 / 检索 / TTS / 波形"]
    EDITING["backend/app/editing<br/>EditingDocument / 事务 / 投影 / 校验 / 存储"]
    AGENT["backend/app/agent<br/>TurnOrchestrator / 导演循环 / 剪辑循环 / 工具"]
    RENDER["backend/app/rendering<br/>单一 FFmpeg 引擎 / 文字 / 音频混音 / 任务"]
    ASSETS["asset_library + effect_library<br/>在线素材 / manifest / LUT"]
    STORAGE["backend/app/storage/local.py"]
    MODELS["backend/app/models + app/agent/models.py"]
    GW["backend/model_gateway"]
    DB["SQLite"]

    UI --> ROUTES
    ROUTES --> SERVICES
    ROUTES --> EDITING
    ROUTES --> AGENT
    ROUTES --> RENDER
    ROUTES --> ASSETS
    ROUTES --> GW
    SERVICES --> DB
    SERVICES --> STORAGE
    SERVICES --> GW
    EDITING --> STORAGE
    EDITING --> MODELS
    AGENT --> EDITING
    AGENT --> SERVICES
    AGENT --> GW
    AGENT --> ASSETS
    RENDER --> STORAGE
    RENDER --> EDITING
    MODELS --> DB
```

职责约束：

- 路由层不拼文件路径、不直接写文件；所有路径解析经过 `LocalStorageService`（`backend/app/storage/local.py`），并只暴露 `project_id`、`media_id`、`item_id` 等逻辑 ID。
- 服务层组织业务流程和数据库事务。
- `EditingService` 是剪辑域门面，由多个 Mixin 组合：时间线、故事板、字幕、版本、workspace、事务、plan、草稿、素材、字体、绑定、撤销（`backend/app/editing/service.py`）。
- `EditingCore` 负责加载、迁移、素材同步、revision CAS、幂等、change feed、原子写（`backend/app/editing/core.py`）。
- Agent 只通过工具改**草稿**，提交由 `commit_draft` 完成（`backend/app/editing/drafts.py:523`）。
- 前端只认识 `project_id`、`media_id`、`item_id` 和 HTTP DTO，不接收服务器路径。

## 3. 前后端分工

| 层 | 负责 | 入口 |
| --- | --- | --- |
| 前端 | 路由、项目列表/详情、编辑器、时间线播放器、预览直接操控、检查器、Agent 面板、设置页、轮询/SSE、导出对话框 | `frontend/src/views/`、`frontend/src/components/editor/`、`frontend/src/stores/` |
| 后端 API | 参数校验、单机访问边界（打包态 token，开发态无鉴权）、DTO 投影、错误码、媒体流、静态前端托管 | `backend/app/api/routes/`、`backend/app/main.py` |
| 剪辑域 | 文档校验、事务、revision、undo、change feed、快照、草稿提交 | `backend/app/editing/` |
| Agent | 会话、turn、事件、导演/剪辑循环、工具执行、checkpoint | `backend/app/agent/` |
| 分析 | 任务队列、子进程、入库、切块、Embedding、active run 切换 | `backend/app/services/analysis_service.py`、`analysis_engine.py`、`analysis_ingest.py`、`chunk_builder.py`、`embedding_service.py`、`retrieval_service.py`、`vector_cache.py` |
| 模型接入 | 六用途配置解析、脱敏读取、连接测试、chat/embedding/ASR/TTS 适配器 | `backend/model_gateway/` |
| 渲染 | 单一 FFmpeg 导出图、文字/叠加层准备、音频混音、封面、任务状态 | `backend/app/rendering/` |
| 存储 | 目录布局、路径防穿越、上传落盘、原子文件写 | `backend/app/storage/local.py`、`backend/app/editing/store.py` |
| 系统 | 数据目录解析/校验/切换、启动自检、健康检查、优雅退出 | `backend/app/core/paths.py`、`data_layout.py`、`startup_check.py`、`api/routes/system.py`、`api/routes/health.py` |

前端编辑器以 `editing/project.json` 的投影为唯一渲染源：素材池、故事板、转录、多轨时间线、检查器都从 `EditingProjectRead` 派生（`backend/app/editing/projection.py`）。AI 运行期间，前端通过 Agent API 读取草稿投影（`GET /agent/drafts/{id}/project`）并在主时间线/主预览中渲染草稿。

## 4. 数据流

### 4.1 素材入库

1. `POST /api/projects` 创建项目目录与 `projects` 行，支持 `orientation` 与可选 `agent_mode`（`backend/app/services/project_service.py`、`schemas/project.py`）。
2. `POST /api/projects/{id}/upload` 接收 multipart 文件；`LocalStorageService` 校验后缀、文件头签名、文件名和大小，流式写 `.part` 后原子重命名（`backend/app/storage/local.py`）。
3. 写入 `media_files`，项目状态改为 `uploaded`。
4. 首次打开剪辑工作台时，`EditingCore._load_or_bootstrap_locked` 从项目/素材/active analysis run 生成初始 `EditingDocument`，含 V1/A1/S1（`backend/app/editing/core.py:260`、`bootstrap.py`）。

### 4.2 视频 / 图片理解（overall / detail）

1. `POST /api/projects/{id}/media/{media_id}/analysis` 创建 `analysis_runs(queued)`；`POST /api/projects/{id}/analysis/start-all` 批量入队（`backend/app/api/routes/analysis.py`）。
2. `AnalysisService` 用 `ThreadPoolExecutor` 执行，默认 `ANALYSIS_MAX_CONCURRENCY=1`（串行），可配置到 4；启动前先尝试跨项目复用同一 `content_sha256` + 相同 `pipeline_signature` 的成功分析（`backend/app/services/analysis_service.py`）。
3. 未命中复用则 `AnalysisEngineRunner` 以子进程调用 `analysis_engine/main.py --video ... --output ... --progress-jsonl ...`（图片素材用 `--image`），并传入 `--model-settings <data_dir>/model_settings.json` 与 `--gateway-root <backend>`（`backend/app/services/analysis_engine.py`）。图片分析由 `ENABLE_IMAGE_ANALYSIS` 控制，默认开启。
4. 引擎产出：
   - `analysis_detail.json`：完整证据库（meta、overall、scenes、dimensions、key_moments、timeline）
   - `search_index.json`：紧凑检索索引（单素材 ≤8KB）
5. 后端校验两份 JSON，写入 `analysis_documents`（`kind=detail` / `kind=overall`），再由 `chunk_builder` 抽取七类语义块：overall / scene / utterance / moment / frame / audio_event / change（`backend/app/services/analysis_ingest.py`、`chunk_builder.py`）。
6. `EmbeddingService` 通过模型网关解析 `embedding` 用途，批量生成 1024 维向量写入 `analysis_chunks`（BLOB）；相同文本命中 `embedding_cache`。
7. 新 run 成功后切换 `is_active`，旧 run/chunks 置 inactive；`uq_active_run_per_media` 保证每素材最多一个 active run（`backend/app/db/init_db.py`）。

### 4.3 检索

`RetrievalService.search` 先按 `project_id + is_active` 等条件从 SQL 取出候选 chunk 的向量 BLOB，再用 NumPy 计算查询向量与 chunk 向量的余弦相似度并排序，支持 `media_id`、`kinds`、时间范围过滤（`backend/app/services/retrieval_service.py`）。为控制内存与延迟，使用每项目归一化 float32 矩阵的 LRU 缓存（默认保留 1 个项目），活跃 chunk 数超过阈值（默认 30000）时改为按批（默认 5000）流式计算（`vector_cache.py`、`core/config.py`）。检索结果带 JSON Pointer `ref`，可回查 `analysis_documents(kind=detail)`。

### 4.4 导演 Agent

```mermaid
sequenceDiagram
    participant U as 用户
    participant API as Agent API
    participant O as TurnOrchestrator
    participant D as 导演循环
    participant DR as DraftSession
    participant E as 剪辑循环
    participant DOC as project.json

    U->>API: POST /agent/sessions/{sid}/messages
    API->>O: start_turn
    O->>DR: create_or_get_draft
    O->>O: turn_planner / mode_hint / agent_mode
    O->>D: 读素材卡、时间线、故事板
    D-->>O: emit_storyboard / emit_shots_list / emit_instruction / ask_user
    O->>DR: 写入 storyboard 或读取 artifact
    O->>E: 运行 S1（及后续阶段）
    E->>DR: 通过工具修改草稿
    O->>O: 阶段校验
    O->>DOC: checkpoint 提交（一次写盘）
    O-->>U: turn 完成 / 回问 / 部分完成
```

- 入口：`backend/app/api/routes/agent.py`，编排器 `backend/app/agent/orchestrator.py`。
- 每个 turn 一个 `director_jobs` 行；事件写 `director_events`，支持轮询 `GET /turns/{id}/events` 与 SSE `/events/stream`。
- 导演工具：`emit_storyboard`、`emit_shots_list`、`emit_instruction`、`ask_user` + 只读工具（`backend/app/agent/director_tools.py`）。
- 剪辑工具按阶段裁剪：`execute_operations`、`add_text`、`add_track`、`run_operation`、`report_stage`，S1 额外 `apply_shots_list`，S2–S5 按阶段加载音频/字幕/素材导入等工具（`backend/app/agent/editor_tools.py`）。
- 模型调用统一经 `model_gateway` 解析 `director` / `editor` 用途；缺 Key 时映射为 `AgentConfigError`（503）并提示到「设置 → 模型服务」配置。详细实现见 [director-editor-agent.md](director-editor-agent.md)。

### 4.5 剪辑 Agent 与草稿

- 剪辑只写 `DraftSession.document`；工具内部经 `MutationCore` 执行 transaction op 或 plan（`backend/app/editing/mutation_core.py`、`drafts.py`）。
- 阶段：S1 粗剪、S2 精剪、S3 视觉、S4 音频、S5 字幕；局部指令走 IX（`backend/app/agent/stages.py`）。
- 阶段 checkpoint：`first_cut` / `fine_cut` / `visual` / `audio` / `subtitles` / `turn_end`。
- 提交时比较草稿基线 revision 与正式文档；不一致返回冲突，不自动合并。
- 取消或失败：草稿保留供排查或丢弃，已提交的早期 checkpoint 保留；正式文档不会出现半成品。

### 4.6 工作台

前端路由 `/projects/:projectId/editor`（`frontend/src/router/index.ts`）挂载 `EditorView.vue`：

- 时间线：`TimelineCanvas.vue`、`useTimelinePlayer.ts`
- 预览：`PreviewStage.vue`、`PreviewInteractionLayer.vue`、`usePreviewTransformSession.ts`、`LutVideoCanvas.vue`
- 检查器：`ClipInspector`、`TransformInspector`、`FilterInspector`、`TextInspector`、`SubtitleInspector`、音频相关、`TransitionInspector`、`TrackInspector`、`OverlayInspector`
- Agent：`AgentPanel.vue`，轮询 turn + events，读取草稿 brief/timeline/project。

所有编辑写操作带目标对象 revision 与 `idempotency_key`；成功后用响应中的 sequence 替换本地状态。

### 4.7 导出

1. `POST /api/projects/{id}/editing/renders` 创建后台任务，可覆盖 `width/height/fps/video_bitrate_kbps/quality/start_ms/end_ms/cover`（`backend/app/api/routes/editing_renders.py`）。
2. `RenderService` 把导出规格、序列快照写入 `renders/<job_id>/`，在 API 进程后台线程中运行（`backend/app/rendering/service.py`）。
3. 渲染调用 `render_video`（`backend/app/rendering/engine.py:2501`），为**单一 FFmpeg 引擎**：
   - Python 只准备静态资源（文字块、SVG 叠加、渐变遮罩）、规划 FFmpeg filter graph、混音音频采样
   - 视频解码、变换/关键帧、混合模式、滤镜/LUT（`lut3d`）、空间效果（`gblur`/卷积）、转场与叠加都在 FFmpeg filter graph 中完成（`engine.py`、`ffmpeg_filters.py`）
   - 音频轨解码、变速映射、淡入淡出/包络/转场增益与混音在 `audio_mix.py` 生成采样后送入 FFmpeg
4. FFmpeg 以目标分辨率/帧率/码率编码 H.264/AAC MP4；封面作为 `attached_pic` 写入。
5. `renders/<job_id>/status.json` 记录进度；服务重启会把中断任务标记 failed（`backend/app/rendering/jobs.py`）。

仓库中不存在旧版 `compositor.py` / `ffmpeg_graph.py` / `blending.py`，也没有 Python 逐帧合成器或第二套渲染引擎。

## 5. 工程文档与存储

### 5.1 `project.json`

- 路径：`<data_dir>/projects/<project_id>/editing/project.json`（`backend/app/storage/local.py`）。
- 模型：`EditingDocument`（`backend/app/editing/schema.py:841`）。
- 写入：`EditingStore.write`（`backend/app/editing/store.py:160`）使用临时文件 + `fsync` + `os.replace`，写前把旧主文件复制为 `project.json.bak`。
- 读取：主文件 → `.bak` → 最新快照；全部失败抛 `EDITING_DOC_UNRECOVERABLE`（`backend/app/editing/core.py`）。
- 迁移：`1.0→1.1→…→1.7`；迁移前按源版本写备份（`backend/app/editing/migrations.py`）。
- 旁路文件：`changes.jsonl`、`idempotency.json`、`undo/`、`snapshots/`、`workspace/<client_id>.json`。它们都不进入 `project.json`。

### 5.2 `project.json` 与 `director_plan.json`

当前代码**不读取、不写入** `editing/director_plan.json`；仓库内也没有对该文件名的引用。它只是旧导演实现可能在历史项目目录留下的运行产物，不属于 schema，也不参与当前 revision/快照/导出。

当前导演状态的位置：

| 状态 | 位置 |
| --- | --- |
| storyboard（含 beats） | 草稿内先写；checkpoint 后进入 `project.json` → `storyboards[]` |
| shotsList / instruction | 数据库 `director_artifacts.payload_json` |
| 会话 / 消息 / 事件 / turn | `director_sessions` / `director_messages` / `director_events` / `director_jobs` |
| 时间线 | `project.json` → `sequences[].tracks[].items[]` |

### 5.3 项目目录

```text
<data_dir>/projects/<project_id>/
├── source/
├── analysis/<media_id>/<run_id>/{analysis_detail.json,search_index.json,frames/,debug/,...}
├── assets/{audio,frames,fonts,library/{bgm,sfx,image,video,art_text},waveforms}
├── editing/{project.json,project.json.bak,.project.lock,changes.jsonl,idempotency.json,undo/,workspace/,snapshots/}
├── covers/
├── renders/<rnd_id>/{snapshot.json,status.json,cover.jpg,output.mp4}
└── logs/analysis-<run_id>.log
```

### 5.4 数据库（SQLite，11 张表）

| 表组 | 表 | 模型 |
| --- | --- | --- |
| 项目/素材 | `projects`、`media_files` | `backend/app/models/project.py`、`media_file.py` |
| 分析 | `analysis_runs`、`analysis_documents`、`analysis_chunks`、`embedding_cache` | `backend/app/models/analysis.py` |
| Agent | `director_sessions`、`director_messages`、`director_artifacts`、`director_events`、`director_jobs` | `backend/app/agent/models.py` |

- 数据库 URL 由数据目录推导：`sqlite+pysqlite:///<data_dir>/storyforge.db`（`backend/app/core/config.py`）；`backend/app/db/session.py` 拒绝非 SQLite URL。
- 连接启用 `check_same_thread=False`、`timeout=15`、`isolation_level="IMMEDIATE"`、WAL、`synchronous=NORMAL`、`foreign_keys=ON`、`busy_timeout=5000`，并提供 `database is locked` 的整事务重试。
- 建表：`Base.metadata.create_all()` + 补列 + 索引 + `PRAGMA user_version = 1`（`backend/app/db/init_db.py`，`SCHEMA_VERSION = 1`）；没有 pgvector 扩展或 HNSW 索引。
- 向量：`analysis_chunks.embedding` 与 `embedding_cache.embedding` 为 1024 维 little-endian float32 的 BLOB（4096 字节，`EmbeddingBlob`）；检索由 NumPy 余弦点积完成（详见 [表说明.md](表说明.md)）。

## 6. revision、事务与提交

| 概念 | 行为 | 代码 |
| --- | --- | --- |
| 文档 revision | 每次成功写盘 +1 | `backend/app/editing/core.py` |
| 对象 revision | sequence/storyboard/transcript/assets 各自递增 | `core.py`、各 Mixin |
| 乐观并发 | 写请求带 `expected_revision`，不匹配 409 | `core.py` |
| 事务 | 文档副本上顺序执行多个 op，统一校验，一次写盘 | `transactions.py` |
| plan | 一次性构建多片段/文字/叠加/转场/联动 | `plan_apply.py` |
| 幂等 | `idempotency.json` + `meta.last_write` | `core.py` |
| 撤销 | 写前复制旧文档到 `editing/undo/`，最多 50 份 | `store.py`、`undo.py` |
| change feed | 每次写追加 RFC6902 diff | `change_log.py` |
| 草稿提交 | CAS + 全文档校验 + 一次写 + 一个 undo 点 | `drafts.py:523` |

## 7. Agent 与渲染的边界

- Agent 与 API 同进程；turn 在线程池后台执行，单项目同时只允许一个活跃 turn（`backend/app/agent/orchestrator.py`）。
- 草稿是进程内对象，服务重启会丢失；启动时 `AgentStore.recover_interrupted` 把遗留 running/queued turn 收尾（`backend/app/main.py`）。
- 渲染也在 API 进程内的后台线程执行（`backend/app/rendering/service.py`），会与分析/Agent 争用 CPU；单机建议串行使用。
- 当前没有 Celery/Redis、没有多 worker 协调、没有 Alembic。

## 8. 统一运行时与模型网关

- **单一 Python 运行时**：后端与分析引擎共享一个 Python 3.12 环境和一份依赖 `backend/requirements.txt`；`backend/analysis_engine/requirements.txt` 只转发 `-r ../requirements.txt`，`analysis_engine/requirements-lock.txt` 指向统一 lock。分析引擎仍是子进程（`AnalysisEngineRunner` 用 `ANALYSIS_PYTHON` 启动 `analysis_engine/main.py`），不直接导入 FastAPI。
- **模型配置唯一源**：`<data_dir>/model_settings.json`（schema v2，`backend/model_gateway/settings_store.py`），由 FastAPI 独占写入、原子替换；后端与分析引擎都通过 `model_gateway` 读取。
- **六类用途**：`director` / `editor` / `vision`（chat 适配器）、`embedding`、`asr`、`tts`（`backend/model_gateway/purposes.py`）。各用途可配置 `base_url`、`api_key`、模型名与参数；DashScope 预设使用 OpenAI 兼容 `/chat/completions`（`model_gateway/catalog.py`、`adapters/`）。
- **首启无 Key**：数据目录缺少 `model_settings.json` 时，`ensure_model_gateway` 写入 `build_default_settings()` 默认模板（预置默认 base_url/模型，API Key 为空，`legacy_migrated_at=None`）；后端正常启动，模型调用未配置时抛 `ModelNotConfiguredError` → HTTP 503 `MODEL_NOT_CONFIGURED`（`backend/app/core/model_gateway_runtime.py`、`model_gateway/resolve.py`、`errors.py`）。
- **旧配置不自动迁移**：`.env` / `analysis_engine/api_keys.json` / `analysis_engine/config.json` 不再被运行时读取；`migrate_legacy_model_settings` 只供显式导入流程/测试调用。`Settings` 中保留的 `AGENT_*` / `EMBEDDING_*` / `MIMO_*` 等模型字段只是兼容声明，不参与运行时解析。
- **设置 API 与前端**：`GET/PUT /api/settings/models`、`GET /api/settings/models/catalog`、`POST /api/settings/models/test`（`backend/app/api/routes/model_settings.py`）；前端 `/settings` 页面（`SettingsView.vue`）展示六类用途并脱敏 Key。在线素材库配置也在同一 JSON 的 `asset_library` 段中，由 `/api/settings/asset-library` 维护。

## 9. 数据目录、配置与 API 保护

### 9.1 数据目录

- 解析优先级：`STORYFORGE_DATA_DIR`（必须绝对路径）> `%APPDATA%\StoryForge\app-config.json` 的 `data_dir` > 平台默认（Windows `%LOCALAPPDATA%\StoryForge`）（`backend/app/core/paths.py`）。
- `Settings.apply_data_layout` 在未显式覆盖时派生：`storage_root=<data_dir>/projects`、`asset_library_dir=<data_dir>/asset_library`、`asset_library_cache_dir=<data_dir>/asset_library_cache`、`model_settings_file=<data_dir>/model_settings.json`、`database_url=sqlite+pysqlite:///<data_dir>/storyforge.db`、`log_dir`/`crash_dir`/`backups_dir` 在 `<data_dir>` 下（`backend/app/core/config.py`）。
- 首启 `ensure_data_layout` 创建目录并从只读种子（`<app_home>/assets/asset_library` 或 `<app_home>/storage/asset_library`）复制素材库（`backend/app/core/data_layout.py`）。
- 注意：`backend/.env` 不被 `Settings` 读取；配置来自进程环境变量和默认值。

### 9.2 API token 与静态前端

- 当环境变量 `STORYFORGE_API_TOKEN` 非空（打包态由 Electron 注入）时，`api_token_guard` 中间件保护所有 `/api/*`：支持 `X-StoryForge-Token` 请求头或 `storyforge_token` HttpOnly 同站 Cookie；`GET /?token=<token>` 校验成功后 302 设置 Cookie（`backend/app/main.py`）。开发态未设置 token 时不启用鉴权。
- `spa_fallback` 中间件为 GET/HEAD 提供 `frontend_dist_dir`（默认 `<app_home>/frontend/dist`）静态文件与 SPA 回退，保留 `/api`、`/docs`、`/redoc`、`/openapi.json`；带 hash 的静态资源长缓存，`index.html` 禁缓存（`backend/app/main.py`）。
- 健康检查 `GET /api/health` 只检查数据库与存储并返回 `image_analysis_enabled`，不要求模型 Key（`backend/app/api/routes/health.py`）。

### 9.3 桌面后端入口

- `backend/desktop_entry.py`：`uvicorn` 单 worker、`host=127.0.0.1`、端口取 `STORYFORGE_PORT` 默认 `17860`、`reload=False`、关闭 access log；文件日志 `<data_dir>/logs/backend.log`（10MB×5 轮转）与崩溃日志 `<data_dir>/crash/`；通过 `app.core.runtime_control` 注册 `POST /api/system/shutdown` 的优雅退出回调。
- 数据目录 API：`GET/PUT /api/system/data-dir` 读写 `app-config.json` 并在下次启动生效（`backend/app/api/routes/system.py`）。

## 10. Electron 桌面壳与打包形态

- 主进程 `electron/main.js`：首次启动弹出数据目录选择（使用默认目录 / 选择其他目录 / 退出），选择写入 `app-config.json`；随后用 `resources/runtime/python.exe` 启动 `resources/app/backend/desktop_entry.py`。
- 端口：优先 `17860`，被占用时选择临时空闲端口；每次启动生成 32 字节随机 hex 作为 `STORYFORGE_API_TOKEN`；等待健康检查最长 90 秒。
- 注入环境变量：`STORYFORGE_DATA_DIR`、`STORYFORGE_APP_HOME`、`STORYFORGE_APP_CONFIG`、`STORYFORGE_PORT`、`STORYFORGE_API_TOKEN`、`FFMPEG_BIN`、`FFPROBE_BIN`、`RESVG_BIN`、`ANALYSIS_PYTHON`、`ANALYSIS_ENGINE_ROOT`、`ANALYSIS_CONFIG`、`RENDER_VIDEO_ENCODER`（默认 `h264_mf`）、`PYTHONUTF8`、`PYTHONIOENCODING`（`electron/main.js`）。
- 打包脚本 `scripts/package-windows.mjs`：前端构建 → 缓存准备（Python 3.12.4 embeddable、FFmpeg BtbN LGPL 9.1、Noto 字体、Electron 依赖）→ `stageResources` 装配 `resources/app`（`backend`、`model_gateway`、`analysis_engine`、`frontend/dist`、`assets`）与 `resources/runtime`（单一 `site-packages`，`python312._pth` 含 `..\app\backend` 与 `..\app\analysis_engine`）→ `scripts/verify_package.py` 32 项扫描 → `electron-builder --win nsis --x64 --config electron-builder.yml` → 复制到 `build/phase4/release/StoryForge-Setup-<version>.exe` 并写 `package-report.json`。
- 产物与验收状态：构建产物和扫描报告存在，但干净 VM 安装、首启、导出、Defender/SmartScreen 均**未实测验证**（见 `docs/release/vm-acceptance-checklist.md`）。

## 11. 部署与运行约束

| 约束 | 说明 |
| --- | --- |
| 单 uvicorn worker | 工程文件锁是进程内 `RLock` + `.project.lock` 文件锁；草稿和 turn 活跃表是进程内的（`backend/app/editing/store.py`、`backend/app/agent/orchestrator.py`） |
| 单机本地磁盘 | 素材、分析产物、工程、渲染、数据库都在 `data_dir`；没有对象存储 |
| 云端依赖 | 模型用途需要外网；Key 只存 `<data_dir>/model_settings.json`（接口脱敏返回，不写日志） |
| 本地推理 | 分析引擎内置 Silero VAD / CED 模型（`backend/analysis_engine/models/` 与 CED 资源），打包版随 `resources` 分发 |
| 在线素材库 | 未配置 `base_url` / Agent Key 时禁用；配置由服务端代理，密钥不下发浏览器 |

## 12. 来源索引

- 工程文档：`backend/app/editing/schema.py:36`、`:841`
- 服务门面：`backend/app/editing/service.py`
- 加载/写盘/恢复：`backend/app/editing/core.py:260`、`backend/app/editing/store.py:160`
- 事务/plan：`backend/app/editing/transactions.py`、`backend/app/editing/plan_apply.py`
- 投影：`backend/app/editing/projection.py`
- 草稿：`backend/app/editing/drafts.py:34`、`:523`
- Agent 编排：`backend/app/agent/orchestrator.py`
- 导演/剪辑工具：`backend/app/agent/director_tools.py`、`backend/app/agent/editor_tools.py`
- 阶段：`backend/app/agent/stages.py`
- 分析：`backend/app/services/analysis_service.py`、`analysis_engine.py`、`analysis_ingest.py`、`chunk_builder.py`
- 检索：`backend/app/services/retrieval_service.py`、`vector_cache.py`
- 模型网关：`backend/model_gateway/`、`backend/app/core/model_gateway_runtime.py`
- 存储路径：`backend/app/storage/local.py:314`
- 数据目录：`backend/app/core/paths.py`、`backend/app/core/config.py`、`backend/app/core/data_layout.py`
- 渲染：`backend/app/rendering/service.py`、`engine.py:2501`、`ffmpeg_filters.py`、`audio_mix.py`
- API 装配/中间件：`backend/app/main.py`
- 桌面入口/壳：`backend/desktop_entry.py`、`electron/main.js`
- 打包/扫描：`scripts/package-windows.mjs`、`scripts/verify_package.py`
