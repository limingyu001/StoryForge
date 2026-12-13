# StoryForge 架构

本文描述当前代码的实际结构，而不是早期规划。工程文档 schema 为 **1.7**（`backend/app/editing/schema.py:36`）。

## 1. 系统边界

StoryForge 是一个「前端工作台 + FastAPI 后端 + 本地文件存储 + PostgreSQL + 独立分析引擎」的单机系统。按当前部署约束：

- 2 核 2G 服务器只放**素材库、API、工程文件、渲染**等本地部分。
- LLM、Embedding、TTS、ASR 走云端 HTTP API。
- 分析引擎中只有 **VAD（Silero）** 和 **CED 声音事件分类** 在本地执行；ASR 调用 MiMo（`backend/analysis_engine/storyforge/audio.py:1`、`backend/analysis_engine/storyforge/asr.py:29`）。
- 在线素材库是**外部只读服务**，本仓库只实现服务端代理与导入（`backend/app/asset_library/client.py:43`）。

```mermaid
flowchart LR
    Browser["浏览器 / Vue 3 工作台"]
    API["FastAPI /api"]
    FS["storage/projects"]
    DB["PostgreSQL + pgvector"]
    Engine["analysis_engine 子进程"]
    LLM["云端 LLM"]
    Embed["云端 Embedding"]
    TTS["云端 TTS"]
    ASR["云端 ASR"]
    Lib["外部在线素材库"]

    Browser -->|HTTP| API
    API --> FS
    API --> DB
    API -->|subprocess| Engine
    Engine -->|VAD / CED 本地| Engine
    Engine -->|ASR| ASR
    Engine -->|视觉/汇总| LLM
    API -->|Embedding| Embed
    API -->|TTS| TTS
    API -->|只读代理| Lib
```

注意：分析引擎不连接数据库，只负责「视频 → 两份 JSON + 中间产物」；数据库与切块由后端负责。

## 2. 分层

```mermaid
flowchart TB
    UI["frontend/src<br/>Vue 3 + Pinia + Axios"]
    ROUTES["backend/app/api/routes<br/>HTTP 校验 / 状态码 / 流式响应"]
    SERVICES["backend/app/services<br/>项目 / 分析 / 检索 / TTS / 波形"]
    EDITING["backend/app/editing<br/>EditingDocument / 事务 / 投影 / 校验 / 存储"]
    AGENT["backend/app/agent<br/>TurnOrchestrator / 导演循环 / 剪辑循环 / 工具"]
    RENDER["backend/app/rendering<br/>逐帧合成 / 滤镜 / 文字 / 音频 / 任务"]
    ASSETS["asset_library + effect_library<br/>在线素材 / manifest / LUT"]
    STORAGE["backend/app/storage/local.py"]
    MODELS["backend/app/models + app/agent/models.py"]
    PG["PostgreSQL"]

    UI --> ROUTES
    ROUTES --> SERVICES
    ROUTES --> EDITING
    ROUTES --> AGENT
    ROUTES --> RENDER
    ROUTES --> ASSETS
    SERVICES --> PG
    SERVICES --> STORAGE
    EDITING --> STORAGE
    EDITING --> MODELS
    AGENT --> EDITING
    AGENT --> SERVICES
    AGENT --> ASSETS
    RENDER --> STORAGE
    RENDER --> EDITING
    MODELS --> PG
```

职责约束：

- 路由层不拼文件路径、不直接写文件；所有路径解析经过 `LocalStorageService`（`backend/app/storage/local.py:43`）。
- 服务层组织业务流程和数据库事务。
- `EditingService` 是剪辑域门面，由多个 Mixin 组合：时间线、故事板、字幕、版本、workspace、事务、plan、草稿、素材、字体、绑定、撤销（`backend/app/editing/service.py:19-35`）。
- `EditingCore` 负责加载、迁移、素材同步、revision CAS、幂等、change feed、原子写（`backend/app/editing/core.py:127`）。
- Agent 只通过工具改**草稿**，提交由 `commit_draft` 做（`backend/app/editing/drafts.py:545`）。
- 前端只认识 `project_id`、`media_id`、`item_id` 和 HTTP DTO，不接收服务器路径。

## 3. 前后端分工

| 层 | 负责 | 入口 |
| --- | --- | --- |
| 前端 | 路由、项目列表/详情、编辑器、时间线播放器、检查器、Agent 面板、轮询/SSE、导出对话框 | `frontend/src/views/`、`frontend/src/components/editor/`、`frontend/src/stores/` |
| 后端 API | 参数校验、权限边界（当前无登录）、DTO 投影、错误码、媒体流 | `backend/app/api/routes/` |
| 剪辑域 | 文档校验、事务、revision、undo、change feed、快照、草稿提交 | `backend/app/editing/` |
| Agent | 会话、turn、事件、导演/剪辑循环、工具执行、checkpoint | `backend/app/agent/` |
| 分析 | 任务队列、子进程、入库、切块、Embedding、active run 切换 | `backend/app/services/analysis_*.py`、`chunk_builder.py`、`embedding_service.py`、`retrieval_service.py` |
| 渲染 | 逐帧合成、封面、任务状态、FFmpeg 编码 | `backend/app/rendering/` |
| 存储 | 目录布局、路径防穿越、上传落盘、原子文件写 | `backend/app/storage/local.py`、`backend/app/editing/store.py` |

前端编辑器以 `editing/project.json` 的投影为唯一渲染源：素材池、故事板、转录、多轨时间线、检查器都从 `EditingProjectRead` 派生（`backend/app/editing/projection.py:307`）。AI 运行期间，前端通过 Agent API 读取草稿投影（`GET /agent/drafts/{id}/project`）并在主时间线/主预览中渲染草稿。

## 4. 数据流

### 4.1 素材入库

1. `POST /api/projects` 创建项目目录与 `projects` 行，支持 `orientation` 与可选 `agent_mode`（`backend/app/services/project_service.py:30`、`backend/app/schemas/project.py:13`）。
2. `POST /api/projects/{id}/upload` 接收 multipart 文件；`LocalStorageService.save_video_upload` 校验后缀、文件头签名、文件名和大小，流式写 `.part` 后原子重命名（`backend/app/storage/local.py:175`）。
3. 写入 `media_files`，项目状态改为 `uploaded`。
4. 首次打开剪辑工作台时，`EditingCore._load_or_bootstrap_locked` 从项目/素材/active analysis run 生成初始 `EditingDocument`，含 V1/A1/S1（`backend/app/editing/core.py:259`、`backend/app/editing/bootstrap.py:291`）。

### 4.2 视频理解（overall / detail）

1. `POST /projects/{id}/media/{media_id}/analysis` 创建 `analysis_runs(queued)`；`POST /projects/{id}/analysis/start-all` 批量入队（`backend/app/api/routes/analysis.py:79`、`:105`）。
2. `AnalysisService` 用 `ThreadPoolExecutor` 执行，默认 `ANALYSIS_MAX_CONCURRENCY=1`（串行），可配置到 4；启动前先尝试跨项目复用同一 `content_sha256` + 相同 `pipeline_signature` 的成功分析（`backend/app/services/analysis_service.py:211`、`:617`）。
3. 未命中复用则 `AnalysisEngineRunner` 子进程调用 `analysis_engine/main.py --video ... --output ... --progress-jsonl ...`（`backend/app/services/analysis_engine.py:46`）。
4. 引擎产出：
   - `analysis_detail.json`：完整证据库（meta、overall、scenes、dimensions、key_moments、timeline）
   - `search_index.json`：紧凑检索索引（单素材 ≤8KB）
5. 后端校验两份 JSON，写入 `analysis_documents`（`kind=detail` / `kind=overall`），再由 `chunk_builder` 抽取七类语义块：overall / scene / utterance / moment / frame / audio_event / change（`backend/app/services/analysis_ingest.py:119`、`backend/app/services/chunk_builder.py`）。
6. `EmbeddingService` 批量生成 1024 维向量并写 `analysis_chunks`；相同文本命中 `embedding_cache`。
7. 新 run 成功后切换 `is_active`，旧 run/chunks 置 inactive；`uq_active_run_per_media` 保证每素材最多一个 active run（`backend/app/db/init_db.py:22`）。

### 4.3 检索

`RetrievalService.search` 用查询向量在 `analysis_chunks` 上按 `project_id + is_active` 过滤，按余弦距离排序，支持 `media_id`、`kinds`、时间范围过滤（`backend/app/services/retrieval_service.py:24`）。检索结果带 JSON Pointer `ref`，可回查 `analysis_documents(kind=detail)`。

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

- 入口：`backend/app/api/routes/agent.py:50`，编排器 `backend/app/agent/orchestrator.py:66`。
- 每个 turn 一个 `director_jobs` 行；事件写 `director_events`，支持轮询 `GET /turns/{id}/events` 与 SSE `/events/stream`（`backend/app/api/routes/agent.py:191`、`:211`）。
- 导演工具：`emit_storyboard`、`emit_shots_list`、`emit_instruction`、`ask_user` + 只读工具（`backend/app/agent/director_tools.py:1252`）。
- 剪辑工具按阶段裁剪：`execute_operations`、`add_text`、`add_track`、`run_operation`、`report_stage`，S1 额外 `apply_shots_list`，S2–S5 按阶段加载音频/字幕/素材导入等工具（`backend/app/agent/editor_tools.py:2330`）。
- 详细实现见 [director-editor-agent.md](director-editor-agent.md)。

### 4.5 剪辑 Agent 与草稿

- 剪辑只写 `DraftSession.document`；工具内部经 `MutationCore` 执行 transaction op 或 plan（`backend/app/editing/mutation_core.py:36`、`backend/app/editing/drafts.py:280`）。
- 阶段：S1 粗剪、S2 精剪、S3 视觉、S4 音频、S5 字幕；局部指令走 IX（`backend/app/agent/stages.py:46`）。
- 阶段 checkpoint：`first_cut` / `fine_cut` / `visual` / `audio` / `subtitles` / `turn_end`（`backend/app/agent/stages.py`、`backend/app/editing/drafts.py:545`）。
- 提交时比较草稿基线 revision 与正式文档；不一致返回冲突，不自动合并。
- 取消或失败：草稿保留供排查或丢弃，已提交的早期 checkpoint 保留；正式文档不会出现半成品。

### 4.6 工作台

前端路由 `/projects/:projectId/editor`（`frontend/src/router/index.ts:26`）挂载 `EditorView.vue`：

- 时间线：`TimelineCanvas.vue`、`useTimelinePlayer.ts`
- 预览：`PreviewStage.vue`、`LutVideoCanvas.vue`
- 检查器：`ClipInspector`、`TransformInspector`、`FilterInspector`、`TextInspector`、`SubtitleInspector`、`Audio` 相关、`TransitionInspector`、`TrackInspector`、`OverlayInspector`
- Agent：`AgentPanel.vue`，轮询 turn + events，读取草稿 brief/timeline/project。

所有编辑写操作带目标对象 revision 与 `idempotency_key`；成功后用响应中的 sequence 替换本地状态。

### 4.7 导出

1. `POST /api/projects/{id}/editing/renders` 创建后台任务，可覆盖 `width/height/fps/video_bitrate_kbps/quality/start_ms/end_ms/cover`（`backend/app/api/routes/editing_renders.py:36`）。
2. `RenderService.start` 把导出规格、序列快照写入 `renders/<job_id>/`（`backend/app/rendering/service.py:41`）。
3. 后台线程中 `TimelineRenderer` 逐帧合成：
   - 视频轨按 index 叠加，应用 transform/关键帧/混合模式/滤镜/转场
   - 叠加轨、文字轨按时间窗口渲染
   - 音频轨解码、变速映射、淡入淡出/包络/转场增益、混音
4. FFmpeg 以目标分辨率/帧率/码率编码 H.264/AAC MP4；封面作为 `attached_pic` 写入（`backend/app/rendering/compositor.py:166`、`backend/app/rendering/media.py`）。
5. `renders/<job_id>/status.json` 记录进度；服务重启会把中断任务标记 failed（`backend/app/rendering/jobs.py`）。

## 5. 工程文档与存储

### 5.1 `project.json`

- 路径：`storage/projects/<project_id>/editing/project.json`（`backend/app/storage/local.py:411`）。
- 模型：`EditingDocument`（`backend/app/editing/schema.py:841`）。
- 写入：`EditingStore.write` 使用临时文件 + `fsync` + `os.replace`，写前把旧主文件复制为 `.bak`（`backend/app/editing/store.py:157`）。
- 读取：主文件 → `.bak` → 最新快照；全部失败抛 `EDITING_DOC_UNRECOVERABLE`（`backend/app/editing/core.py:292`）。
- 迁移：`1.0→1.1→…→1.7`；迁移前按源版本写备份（`backend/app/editing/migrations.py:131`）。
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
storage/projects/<project_id>/
├── source/
├── analysis/<media_id>/<run_id>/{analysis_detail.json,search_index.json,frames/,debug/,...}
├── assets/{audio,frames,fonts,library/{bgm,sfx,image,video,art_text},waveforms}
├── editing/{project.json,project.json.bak,.project.lock,changes.jsonl,idempotency.json,undo/,workspace/,snapshots/}
├── covers/
├── renders/<rnd_id>/{snapshot.json,status.json,cover.jpg,output.mp4}
└── logs/analysis-<run_id>.log
```

### 5.4 数据库

| 表组 | 表 | 模型 |
| --- | --- | --- |
| 项目/素材 | `projects`、`media_files` | `backend/app/models/project.py`、`media_file.py` |
| 分析 | `analysis_runs`、`analysis_documents`、`analysis_chunks`、`embedding_cache` | `backend/app/models/analysis.py` |
| Agent | `director_sessions`、`director_messages`、`director_artifacts`、`director_events`、`director_jobs` | `backend/app/agent/models.py` |

建表、补列、pgvector 扩展与索引集中在 `backend/app/db/init_db.py:273`。

## 6. revision、事务与提交

| 概念 | 行为 | 代码 |
| --- | --- | --- |
| 文档 revision | 每次成功写盘 +1 | `backend/app/editing/core.py:644` |
| 对象 revision | sequence/storyboard/transcript/assets 各自递增 | `core.py:644-647`、各 Mixin |
| 乐观并发 | 写请求带 `expected_revision`，不匹配 409 | `core.py:573` |
| 事务 | 文档副本上顺序执行多个 op，统一校验，一次写盘 | `transactions.py:71` |
| plan | 一次性构建多片段/文字/叠加/转场/联动 | `plan_apply.py:65` |
| 幂等 | `idempotency.json` + `meta.last_write` | `core.py:466` |
| 撤销 | 写前复制旧文档到 `editing/undo/`，最多 50 份 | `store.py:157`、`undo.py` |
| change feed | 每次写追加 RFC6902 diff | `change_log.py` |
| 草稿提交 | CAS + 全文档校验 + 一次写 + 一个 undo 点 | `drafts.py:545` |

## 7. Agent 与渲染的边界

- Agent 与 API 同进程；turn 在线程池后台执行，单项目同时只允许一个活跃 turn（`backend/app/agent/orchestrator.py:103`）。
- 草稿是进程内对象，服务重启会丢失；启动时 `AgentStore.recover_interrupted` 把遗留 running/queued turn 收尾（`backend/app/main.py:62`）。
- 渲染也在 API 进程内的后台线程执行（`backend/app/rendering/service.py:41`），会与分析/Agent 争用 CPU。2 核部署下建议串行使用。
- 当前没有 Celery/Redis、没有多 worker 协调、没有 Alembic。

## 8. 配置与部署约束

| 约束 | 说明 |
| --- | --- |
| 单 uvicorn worker | 工程文件锁是进程内 `RLock` + `.project.lock` 文件锁；草稿和 turn 活跃表是进程内的（`backend/app/editing/store.py:59`、`backend/app/agent/orchestrator.py`） |
| 本地磁盘 | 素材、分析产物、工程、渲染都在 `STORAGE_ROOT`；没有对象存储 |
| 云端依赖 | LLM、Embedding、TTS、ASR 需要外网；密钥只放 `backend/.env` 或 `analysis_engine/api_keys.json` |
| 本地推理 | VAD 与 CED 在分析引擎 venv 内执行；需要模型文件和 `ced-cli` |
| 在线素材库 | `ASSET_LIBRARY_BASE_URL` + `ASSET_LIBRARY_AGENT_KEY` 为空时禁用；密钥不下发浏览器 |

## 9. 来源索引

- 工程文档：`backend/app/editing/schema.py:36`、`:841`
- 服务门面：`backend/app/editing/service.py:19`
- 加载/写盘/恢复：`backend/app/editing/core.py:127`、`backend/app/editing/store.py:32`
- 事务/plan：`backend/app/editing/transactions.py:71`、`backend/app/editing/plan_apply.py:65`
- 投影：`backend/app/editing/projection.py:307`、`:392`、`:510`
- 草稿：`backend/app/editing/drafts.py:34`、`:545`
- Agent 编排：`backend/app/agent/orchestrator.py:66`
- 导演/剪辑工具：`backend/app/agent/director_tools.py:1252`、`backend/app/agent/editor_tools.py:2330`
- 阶段：`backend/app/agent/stages.py:46`
- 分析：`backend/app/services/analysis_service.py:211`、`analysis_engine.py:46`、`analysis_ingest.py:119`
- 存储路径：`backend/app/storage/local.py:403`
- 渲染：`backend/app/rendering/service.py:41`、`backend/app/rendering/compositor.py:166`
- API 装配：`backend/app/main.py:221`