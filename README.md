# StoryForge

StoryForge 是一个 AI 智能自动剪辑系统。它把「素材上传 → 视频理解 → 语义检索 → 导演规划 → 剪辑执行 → 人工工作台调整 → 成片导出」串成一条闭环：

- **素材与项目**：创建项目、上传视频/音频/图片，按项目目录隔离存储。
- **视频理解**：独立分析引擎把视频变成 `analysis_detail.json` + `search_index.json`，后端切块、Embedding、写入 PostgreSQL/pgvector，支持项目内语义检索。
- **导演 Agent**：理解用户意图，产出段落级 storyboard、精确 shotsList 或局部 instruction。
- **剪辑 Agent**：只改服务端草稿，按 S1 粗剪 / S2 精剪 / S3 视觉 / S4 音频 / S5 字幕执行，阶段结束由系统提交 checkpoint。
- **剪辑工作台**：多轨时间线、预览、检查器、故事板、字幕、版本、撤销、导出。
- **导出**：后端逐帧合成多轨、文字、变换、滤镜、转场，FFmpeg 编码 MP4。

> 当前工程文档 schema 为 **1.7**（`backend/app/editing/schema.py:36`）。旧文档打开时按 `1.0→…→1.7` 链式迁移（`backend/app/editing/migrations.py:131`）。

## 已实现

| 模块 | 能力 |
| --- | --- |
| 项目 / 素材 | 项目创建/列表/详情/删除、视频/音频/图片上传、受控媒体流、素材替换/重连 |
| 视频分析 | 子进程分析引擎、任务队列、进度、失败恢复、跨项目同素材分析复用、两份 JSON 入库 |
| 检索 | 七类语义块、DashScope Embedding、`embedding_cache`、pgvector HNSW、项目内检索 |
| 导演 / 剪辑 Agent | 两个角色、storyboard / shotsList / instruction、草稿、5 阶段、checkpoint、结构化回问、取消、SSE/轮询事件 |
| 工作台 | 视频/音频/字幕/叠加多轨、变换与关键帧、混合模式、曲线变速、变速、音频淡入淡出/包络、滤镜/LUT、转场、标记、故事板、转录/字幕、TTS、波形、复制粘贴、批量编辑 |
| 历史与并发 | revision CAS、事务、幂等账本、change feed、撤销、命名版本/检查点、workspace |
| 渲染 | 多轨逐帧合成、封面、区间/草稿画质、码率与分辨率覆盖、后台任务 |
| 在线素材库 | 只读目录代理、BGM/SFX/字体/滤镜/转场/叠加/艺术字导入 |

明确未实现：多用户/登录/权限、项目级合并 overall、多序列前端、效果参数关键帧、评论审阅、自动故事板候选检索、Alembic 迁移、多 uvicorn worker、冲突后的自动操作重放、Agent 独立评测集。

## 技术栈

| 层 | 技术 |
| --- | --- |
| 前端 | Vue 3、Vite、TypeScript、Element Plus、Pinia、Axios、Vue Router |
| 后端 | Python 3.11+、FastAPI、Pydantic、SQLAlchemy 2.x |
| 数据库 | PostgreSQL + pgvector |
| 分析引擎 | 独立 Python venv；本地 Silero VAD / CED，云端 DashScope / MiMo ASR |
| LLM | OpenAI 兼容 chat-completions（默认 DashScope `qwen3.8-flash`），严格 JSON 决策协议 |
| TTS | MiMo `mimo-v2.5-tts` |
| Embedding | DashScope `qwen3.7-text-embedding-flash`，1024 维 |
| 文件存储 | 本地文件系统（`storage/projects/`），所有访问经过 `LocalStorageService` |
| 渲染 | Python + Pillow + NumPy + FFmpeg |

## 仓库结构

```text
StoryForge/
├── backend/
│   ├── app/
│   │   ├── api/routes/          # projects / analysis / editing* / agent / health
│   │   ├── agent/               # 导演与剪辑 agent：编排、循环、工具、协议、草稿协作
│   │   ├── editing/             # EditingDocument、事务、投影、校验、存储、快照、版本
│   │   ├── services/            # 项目、分析、切块、Embedding、检索、TTS、波形
│   │   ├── rendering/           # 逐帧合成、滤镜、文字、音频包络、编码任务
│   │   ├── asset_library/       # 在线素材库客户端、目录缓存、导入
│   │   ├── effect_library/      # 内置滤镜/转场 manifest 与表达式、LUT
│   │   ├── storage/             # 项目目录布局、路径校验、上传落盘
│   │   ├── models/              # projects / media_files / analysis_* ORM
│   │   ├── schemas/             # Pydantic 请求/响应（editing/plan/agent/...）
│   │   ├── db/                  # engine/session/init_db
│   │   └── main.py              # FastAPI 装配
│   ├── analysis_engine/         # 独立分析引擎（子进程调用，不连数据库）
│   ├── tests/
│   └── requirements.txt
├── frontend/
│   └── src/
│       ├── api/                 # projects / analysis / editing / agent / rendering / assetLibrary
│       ├── components/editor/   # 时间线、预览、各类检查器、AI 面板
│       ├── stores/              # editing / agent / storyboard / subtitles / versions / projects
│       ├── views/               # Home / ProjectDetail / Editor / NotFound
│       └── utils/               # 滤镜、速度曲线、动画、波形、缩略图等前端镜像实现
├── docs/
├── storage/                     # 运行时数据（Git 忽略）
├── start-dev.bat                # Windows 一键启动
└── README.md
```

## 快速启动

### 前置条件

- Python 3.11+（已在 3.12 验证）
- Node.js 18+（已在 Node 24 验证）
- PostgreSQL 14+ 与 pgvector
- FFmpeg / FFprobe 在 PATH（分析、波形、导出需要）
- 分析引擎使用独立 Python venv

### 1. 数据库

```sql
CREATE ROLE storyforge WITH LOGIN PASSWORD 'replace_with_your_password';
CREATE DATABASE storyforge OWNER storyforge;
```

pgvector 安装与扩展创建见 [docs/postgresql.md](docs/postgresql.md)。`init_db()` 会执行 `CREATE EXTENSION IF NOT EXISTS vector` 并创建 HNSW 索引（`backend/app/db/init_db.py:273`）。

### 2. 后端

```bash
cd backend
python -m venv .venv
.venv\Scripts\activate          # Windows
# source .venv/bin/activate     # macOS / Linux
pip install -r requirements.txt
cp .env.example .env             # 至少填写 DATABASE_URL
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

- 配置加载：`backend/app/core/config.py:13` `Settings`，读取 `backend/.env`。
- API 文档：<http://127.0.0.1:8000/docs>
- 健康检查：`GET /api/health`

### 3. 分析引擎

```bash
cd backend/analysis_engine
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe main.py --check-env
```

`api_keys.json` 需要 DashScope / MiMo key，已被 Git 忽略；也可在 `backend/.env` 中显式配置 `EMBEDDING_API_KEY`、`MIMO_API_KEY`、`AGENT_API_KEY`。

### 4. 前端

```bash
cd frontend
npm install
npm run dev
```

打开 <http://localhost:5173>。开发环境由 Vite 把 `/api` 代理到 `http://127.0.0.1:8000`（`frontend/vite.config.ts:11`）。

### 5. 一键启动（Windows）

`start-dev.bat` 会检查 `backend/.env`、`backend/.venv`、`frontend/node_modules`，启动后端和前端，等待健康检查后打开浏览器。5173 被占用时前端改用 5180。

### 验证闭环

1. 首页新建项目（可选横屏/竖屏/方形、可选 AI 剪辑模式）。
2. 上传视频/音频/图片，项目详情查看素材。
3. 点「开始分析」或「一键分析」，观察 `queued → running → succeeded/partial`。
4. 进入剪辑工作台，首次打开生成 `editing/project.json`（V1/A1/S1）。
5. 打开右侧「AI 剪辑」，输入需求，观察草稿时间线实时变化。
6. 阶段 checkpoint 提交后，正式时间线更新；可撤销一次回到上一版。
   自动口播字幕在剪辑完成后使用实际时间线原声重新切分、转录和生成。识别失败的句段会提示校对；已成功识别的字幕可以提交。
7. 点「导出成片」，选择分辨率/帧率/码率/封面，后台生成 MP4。

## 环境变量

完整默认值见 `backend/app/core/config.py` 和 `backend/.env.example`。常用的有：

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `DATABASE_URL` | 必填 | PostgreSQL 连接串 |
| `AUTO_CREATE_TABLES` | `true` | 启动时建表/补列/建索引 |
| `STORAGE_ROOT` | `../storage/projects` | 项目根目录，相对 `backend/` 解析 |
| `ASSET_LIBRARY_DIR` | `../storage/asset_library` | 本地滤镜/转场 manifest 目录 |
| `MAX_UPLOAD_SIZE_MB` | `2048` | 单文件上限 |
| `CORS_ORIGINS` | `http://localhost:5173,...` | 允许来源 |
| `ANALYSIS_PYTHON` | `./analysis_engine/.venv/Scripts/python.exe` | 分析引擎解释器 |
| `ANALYSIS_MAX_CONCURRENCY` | `1` | 分析 Worker 数 |
| `ANALYSIS_KEEP_RUNS` | `2` | 每素材保留的中间产物 run 数 |
| `FFMPEG_BIN` / `FFPROBE_BIN` | `ffmpeg` / `ffprobe` | 媒体工具 |
| `RESVG_BIN` | `resvg` | 艺术字 SVG 光栅化 |
| `EDITING_LOCK_TIMEOUT_SECONDS` | `5` | 工程文件锁等待上限 |
| `EDITING_MAX_DOCUMENT_MB` | `32` | `project.json` 大小上限 |
| `EDITING_DRAFT_TTL_SECONDS` | `1800` | 服务端草稿闲置回收时间 |
| `AGENT_ENABLED` | `true` | 是否启用导演/剪辑 Agent |
| `AGENT_BASE_URL` | DashScope 兼容模式 | OpenAI 兼容 chat 端点 |
| `AGENT_DIRECTOR_MODEL` / `AGENT_EDITOR_MODEL` | `qwen3.8-flash` | 两个角色的模型 |
| `AGENT_DIRECTOR_STORYBOARD_STEPS` | `12` | storyboard 导演步数 |
| `AGENT_DIRECTOR_SHOTS_STEPS` | `1000` | shotsList 导演步数 |
| `AGENT_EDITOR_STAGE_STEPS` | `400` | 单个剪辑阶段步数 |
| `AGENT_TURN_PLANNER_ENABLED` | `true` | 是否用 LLM 做 turn 路由 |
| `TTS_MODEL` / `TTS_VOICE` | `mimo-v2.5-tts` / `mimo_default` | 文本转语音 |
| `EMBEDDING_MODEL` / `EMBEDDING_DIM` | `qwen3.7-text-embedding-flash` / `1024` | 向量模型与维度（维度与数据库列绑定） |
| `ASSET_LIBRARY_BASE_URL` / `ASSET_LIBRARY_AGENT_KEY` | 空 | 在线素材库；为空时只使用项目本地素材 |

## 核心概念

### EditingDocument 与 `project.json`

剪辑结果的唯一可编辑真源是文件，不是数据库：

```text
storage/projects/<project_id>/editing/project.json
```

- 模型：`backend/app/editing/schema.py:841` `EditingDocument`
- 顶层：`schema_version`、`document_type`、`project_id`、`meta`、`settings`、`assets`、`collections`、`fonts`、`text_styles`、`transcripts`、`storyboards`、`sequences`、`extensions`
- 写入：`backend/app/editing/store.py:157` `EditingStore.write`，临时文件 + `fsync` + 原子替换，旧主文件复制为 `project.json.bak`
- 读取恢复：主文件 → `.bak` → 最新快照（`backend/app/editing/core.py:259`）
- 校验：Pydantic 结构校验 + `validate_document` 语义/引用/时间校验（`backend/app/editing/validation.py`）

数据库只保存项目、素材、分析结果与 Agent 会话，不保存时间线。

### sequence / track / item

- `EditingSequence`：一条时间线，含 `format`、`tracks`、`transitions`、`linked_groups`、`markers`（`schema.py:672`）。
- `EditingTrack`：`type` 为 `video` / `audio` / `subtitle` / `overlay`，同类型内 `index` 唯一（`schema.py:620`）。
- item 是判别联合：
  - `ClipItem`：素材窗口 `source.in_ms/out_ms`、`speed`、`speed_curve`、`blend_mode`、`transform`、`effects`、音频淡入淡出/包络（`schema.py:538`）
  - `TextItem`：`content`、`role`、共享样式 `style_id` 或独立 `style`、`transform`（`schema.py:563`）
  - `OverlayItem`：`asset_id` 或艺术字 `art_text`、`fit`、`blend_mode`（`schema.py:587`）
- 派生值不落盘：`item_timeline_duration_ms`、`sequence_duration_ms`（`schema.py:878`、`:893`）。
- 视频片段变速后时间线时长 = 源区间 /（`speed` × 曲线积分平均速度）。

### revision、事务与幂等

- `meta.revision`：整份文档写入序号；`sequence.revision`、`storyboard.revision`、`assets.revision`、`transcripts[].revision` 是各对象的乐观并发版本（`schema.py:138`、`:672`）。每次成功写盘 `meta.revision` +1（`backend/app/editing/core.py:644`）。
- 写请求携带 `expected_revision`；不匹配返回 `409 EDITING_REVISION_CONFLICT`（`backend/app/editing/core.py:573`）。
- 事务：`POST /editing/transactions` 在文档副本上顺序执行多个操作，统一校验后一次写盘（`backend/app/editing/transactions.py:71`）。支持 `dry_run`、`idempotency_key`。
- 整段铺片：`POST /editing/plan` 一次构建多片段/文字/叠加/转场/联动组，只产生一个 revision（`backend/app/editing/plan_apply.py:65`）。
- 幂等：`idempotency.json` + `meta.last_write`，重复 key 返回 `idempotent_replay=true`（`backend/app/editing/core.py:466`）。

### 草稿、checkpoint 与正式提交

Agent 不直接改正式文档：

1. 每个 turn 创建 `DraftSession`，它是 `EditingDocument` 的完整内存副本（`backend/app/editing/drafts.py:34`）。
2. 剪辑工具通过 `MutationCore` 只改草稿，每次只推进 `draft_revision`（`drafts.py:499`）。
3. 阶段结束调用 `commit_draft`：检查草稿基线 revision 是否仍等于正式文档，校验整份候选文档，原子写一次、记一个 undo 点、追加 change feed（`drafts.py:545`）。
4. 冲突时返回 `EditingDraftConflictError`，不自动合并（`drafts.py:591`）。
5. 草稿只存在进程内，按 TTL 回收；不参与 revision、快照和 change feed。

### 导演产物

- **storyboard**：段落级 `beats[]`，只写目的、时长范围、倾向/锁定素材、must include/avoid；提交后进入 `project.json` 的 `storyboards[]`（`schema.py:725`、`:758`）。
- **shotsList**：精确镜头表，存在 `director_artifacts.payload_json`，应用后结果进入时间线。
- **instruction**：局部操作契约，存在 `director_artifacts.payload_json`，由剪辑执行并读回验证。
- `editing/director_plan.json` **不是当前代码的产物**。旧版本可能在历史项目目录留下该文件，当前代码不读取也不写入；当前导演状态以数据库 `director_*` 表和 `project.json` 为准。

## 数据流

```mermaid
flowchart LR
    U[用户] --> FE[Vue 工作台]
    FE -->|/api| API[FastAPI 路由]
    API --> PS[项目/素材服务]
    API --> AS[AnalysisService]
    API --> ES[EditingService]
    API --> AG[Agent API]
    API --> RS[RenderService]

    PS --> ST["本地项目目录"]
    AS -->|子进程| AE["analysis_engine"]
    AE -->|两份 JSON| AS
    AS -->|chunks + embedding| PG["PostgreSQL + pgvector"]
    AS -->|detail / index| ST

    AG --> ORCH["TurnOrchestrator"]
    ORCH --> D["导演循环"]
    ORCH --> E["剪辑循环"]
    E --> DRAFT["DraftSession"]
    DRAFT -->|checkpoint| ES
    ES -->|原子写| PJ["editing/project.json"]

    RS -->|逐帧合成| FF["FFmpeg"]
    FF --> OUT["renders/&lt;job&gt;/output.mp4"]
```

更完整的模块边界见 [docs/architecture.md](docs/architecture.md)。

## API 总览

基础前缀 `/api`。完整路由以 FastAPI `/docs` 为准。

| 前缀 | 用途 |
| --- | --- |
| `/health` | API / 数据库 / 存储健康检查 |
| `/projects` | 项目创建/列表/详情/删除、上传、媒体流、素材删除、波形、素材替换、卡片、分析窗口 |
| `/analysis/runs/...` | 分析 run 状态、detail、overall、reindex |
| `/projects/{id}/analysis` | 项目分析列表、启动、一键分析、检索 |
| `/projects/{id}/editing` | 工程读取、brief、timeline、undo、transactions、plan、片段/轨道/联动/标记/转场/效果 |
| `/projects/{id}/editing/storyboards...` | 故事板、镜头/beat、批准、绑定、对账 |
| `/projects/{id}/editing/.../subtitles` | 转录导入、句段修改、字幕生成、SRT |
| `/projects/{id}/editing/versions` / `checkpoints` / `changes` / `workspace` | 历史、变更流、视图状态 |
| `/projects/{id}/editing/renders` | 导出任务、封面、进度、下载 |
| `/projects/{id}/agent` | 会话、turn、事件/SSE、回答、取消、产物、草稿、操作目录 |
| `/asset-library` | 在线素材库类型、搜索、内容代理、刷新、安装记录 |

写剪辑接口统一返回 `{ "detail": { "code", "message", ... } }` 错误结构；常见 code 包括 `EDITING_REVISION_CONFLICT`、`EDITING_PROJECT_BUSY`、`EDITING_ITEM_OVERLAP`、`EDITING_SOURCE_RANGE_EXCEEDED`、`EDITING_DRAFT_CONFLICT`（`backend/app/core/exceptions.py`）。

## 存储与数据库

### 项目目录

```text
storage/projects/<project_id>/
├── source/                       # 原始上传
├── analysis/<media_id>/<run_id>/
│   ├── analysis_detail.json
│   ├── search_index.json
│   └── frames/ frames_model/ clips/ cache/ debug/
├── assets/
│   ├── audio/                    # TTS 等生成音频
│   ├── frames/                   # 预留
│   ├── fonts/                    # 项目字体
│   ├── library/{bgm,sfx,image,video,art_text}/
│   └── waveforms/                # 波形缓存
├── editing/
│   ├── project.json              # 唯一可编辑真源
│   ├── project.json.bak
│   ├── .project.lock
│   ├── changes.jsonl
│   ├── idempotency.json
│   ├── undo/
│   ├── workspace/<client_id>.json
│   └── snapshots/{index.json,versions/,checkpoints/}
├── covers/
├── renders/<rnd_id>/{snapshot.json,status.json,cover.jpg,output.mp4}
└── logs/analysis-<run_id>.log
```

路径定义集中在 `backend/app/storage/local.py:403-441`。

### 数据库表（11 张）

| 表 | 作用 |
| --- | --- |
| `projects` | 项目、状态、方向、可选 `agent_mode` |
| `media_files` | 项目下的视频/音频/图片文件 |
| `analysis_runs` | 一次素材分析任务 |
| `analysis_documents` | 每次 run 的 `overall` / `detail` 两份 JSON |
| `analysis_chunks` | 七类语义块与向量 |
| `embedding_cache` | 文本向量缓存 |
| `director_sessions` | Agent 会话 |
| `director_messages` | 用户/导演消息 |
| `director_artifacts` | storyboard 快照、shotsList、instruction |
| `director_events` | turn 事件流 |
| `director_jobs` | 一次用户 turn 的运行记录 |

模型位置：`backend/app/models/` 与 `backend/app/agent/models.py`；建表/补列/索引见 `backend/app/db/init_db.py:273`。

## 常用命令

```bash
# 后端
cd backend
.venv\Scripts\python.exe -m pytest tests -q
uvicorn app.main:app --reload

# 分析引擎
cd backend/analysis_engine
.venv\Scripts\python.exe main.py --check-env
.venv\Scripts\python.exe main.py --demo --output outputs\demo_check

# 前端
cd frontend
npm run dev
npm run type-check
npm run build
```

## 文档

| 文档 | 内容 |
| --- | --- |
| [docs/architecture.md](docs/architecture.md) | 分层、数据流、存储、Agent/渲染边界 |
| [docs/director-editor-agent.md](docs/director-editor-agent.md) | 导演/剪辑 Agent 当前实现 |
| [docs/asset-library-workbench-integration.md](docs/asset-library-workbench-integration.md) | 在线素材库接入现状 |
| [docs/asset-library-manifests.md](docs/asset-library-manifests.md) | 滤镜/转场 manifest 规范 |
| [docs/filter-customization.md](docs/filter-customization.md) | 滤镜与表达式 |
| [docs/transition-catalog.md](docs/transition-catalog.md) / [.json](docs/transition-catalog.json) | 内置转场契约 |
| [docs/workbench-capability-roadmap.md](docs/workbench-capability-roadmap.md) | 工作台能力与契约 |
| [docs/postgresql.md](docs/postgresql.md) | 数据库与 pgvector 初始化 |
| [docs/表说明.md](docs/表说明.md) | 数据库表、切块、检索细节 |
| [docs/asset-library-server-api.md](docs/asset-library-server-api.md) | **外部**在线素材库服务 API（不在本仓库实现） |
| [docs/归档/](docs/归档/) | 历史设计与性能记录，不代表当前实现 |

## 常见问题

- **后端启动报数据库连接错误**：检查 PostgreSQL、库/用户、`DATABASE_URL` 密码 URL 编码。
- **pgvector 报错**：由 `postgres` 执行 `CREATE EXTENSION vector;`，见 `docs/postgresql.md`。
- **上传 415**：后缀不在白名单，或文件头签名不匹配。
- **剪辑返回 503 `EDITING_PROJECT_BUSY`**：另一个写入仍持有 `editing/.project.lock`；当前设计假设单 uvicorn worker。
- **剪辑返回 409 `EDITING_REVISION_CONFLICT`**：页面持有的 revision 过期，刷新后重试。
- **Agent 一直停在“等待模型返回”**：检查 `AGENT_BASE_URL`、`AGENT_API_KEY`/`api_keys.json -> dashscope.api_key`、模型名和网络。
- **Agent 提交冲突**：用户或另一个页面改了正式文档；按冲突提示选择重试或丢弃草稿，系统不会自动合并。
- **分析一直停在某阶段**：查看 `logs/analysis-<run_id>.log` 和 `analysis/<media_id>/<run_id>/debug/progress.jsonl`。
- **导出很慢**：逐帧合成是 CPU 密集路径；2 核机器上不要与 Agent/分析同时跑。
