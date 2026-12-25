# StoryForge

StoryForge 是一个 AI 智能自动剪辑桌面软件，把「素材上传 → 视频/图片理解 → 语义检索 → 导演规划 → 剪辑执行 → 人工工作台调整 → 成片导出」串成闭环。桌面端由 Electron 壳启动本地 FastAPI 后端与内置 Python 运行时，浏览器开发模式也可独立运行前后端。

> 当前工程文档 schema 为 **1.7**（`backend/app/editing/schema.py:36`）。旧文档打开时按 `1.0→…→1.7` 链式迁移（`backend/app/editing/migrations.py:131`）。

## 能力概览

| 模块 | 能力 |
| --- | --- |
| 项目 / 素材 | 项目创建/列表/详情/删除、视频/音频/图片上传、受控媒体流、素材替换/重连 |
| 视频/图片分析 | 子进程分析引擎、任务队列、进度、失败恢复、跨项目同素材分析复用、两份 JSON 入库；图片分析默认开启（`ENABLE_IMAGE_ANALYSIS=true`） |
| 检索 | 七类语义块、统一模型网关 Embedding、`embedding_cache`、SQLite 中的 1024 维 float32 向量 BLOB、项目内检索（NumPy 余弦 + 项目向量缓存） |
| 导演 / 剪辑 Agent | 两个角色、storyboard / shotsList / instruction、草稿、5 阶段、checkpoint、结构化回问、取消、SSE/轮询事件 |
| 工作台 | 多轨时间线、预览直接操控、变换与关键帧、混合模式、曲线变速、音频淡入淡出/包络、滤镜/LUT、转场、标记、故事板、字幕/SRT、TTS、录音、波形、复制粘贴、批量编辑 |
| 历史与并发 | revision CAS、事务、幂等账本、change feed、撤销、命名版本/检查点、workspace |
| 渲染导出 | 单一 FFmpeg 导出引擎（滤镜、LUT、转场、文字/叠加、音频混音编译进 FFmpeg 图）、封面、区间/画质、码率与分辨率覆盖、后台任务 |
| 模型配置 | 设置页配置六类用途（导演 / 剪辑 / 视觉 / 向量 / ASR / TTS），统一存于 `<数据目录>/model_settings.json`；无 Key 也能启动与本地剪辑 |
| 在线素材库 | 外部只读素材库的目录代理、BGM/SFX/字体/滤镜/转场/叠加/艺术字导入 |
| 桌面端 | Electron 壳 + 内置 Python 3.12 运行时 + 打包后的前端与二进制资源，NSIS x64 安装包 |

明确未实现：多用户/登录/权限、多序列前端、效果参数关键帧、评论审阅、自动故事板候选检索、Alembic 迁移、多 uvicorn worker、冲突后的自动操作重放、Agent 独立评测集、数据目录备份/恢复 UI、应用内检查更新。

## 技术栈

| 层 | 技术 |
| --- | --- |
| 前端 | Vue 3.5、Vite 6、TypeScript 5.7、Element Plus、Pinia、Axios、Vue Router |
| 后端 | Python 3.12、FastAPI 0.115、Pydantic 2、SQLAlchemy 2.0、uvicorn |
| 数据库 | SQLite（WAL，`<数据目录>/storyforge.db`），无独立数据库服务 |
| 分析引擎 | 后端子进程，与后端共用同一 Python 3.12 环境与一份 `backend/requirements.txt`；本地 Silero VAD / CED，云端视觉 / ASR（经统一模型网关） |
| 模型接入 | 统一 `model_gateway`：OpenAI 兼容 chat（导演/剪辑/视觉）、Embedding、ASR、TTS 六类用途，配置存 `<数据目录>/model_settings.json`（schema v2） |
| 文件存储 | 本地文件系统，数据目录解耦（默认 `%LOCALAPPDATA%\StoryForge`），项目访问经过 `LocalStorageService` |
| 渲染 | 单一 FFmpeg 引擎（`backend/app/rendering/engine.py` + `ffmpeg_filters.py` + `audio_mix.py`）；Python 只准备静态素材（文字块、SVG 叠加、渐变遮罩）与混音采样 |
| 桌面端 | Electron 45 + electron-builder 26（NSIS x64），内置 Python 3.12.4 embeddable 运行时、FFmpeg/FFprobe、resvg、字体 |

## 仓库结构

```text
StoryForge/
├── backend/
│   ├── app/
│   │   ├── api/routes/          # projects / analysis / editing* / agent / settings / system / health
│   │   ├── agent/               # 导演与剪辑 agent：编排、循环、工具、协议、草稿协作
│   │   ├── editing/             # EditingDocument、事务、投影、校验、存储、快照、版本
│   │   ├── services/            # 项目、分析、切块、Embedding、检索、TTS、波形
│   │   ├── rendering/           # 单一 FFmpeg 导出引擎、文字/叠加层、音频混音、任务
│   │   ├── asset_library/       # 在线素材库客户端、目录缓存、导入
│   │   ├── effect_library/      # 内置滤镜/转场 manifest 与表达式、LUT
│   │   ├── storage/             # 项目目录布局、路径校验、上传落盘
│   │   ├── models/              # projects / media_files / analysis_* ORM
│   │   ├── schemas/             # Pydantic 请求/响应
│   │   ├── db/                  # SQLite engine/session/init_db
│   │   ├── core/                # 配置、数据目录、启动自检
│   │   └── main.py              # FastAPI 装配、API token、静态前端托管
│   ├── analysis_engine/         # 分析引擎（子进程调用，不连数据库，无独立依赖）
│   ├── model_gateway/           # 统一模型网关（配置存储、适配器、解析、迁移工具）
│   ├── desktop_entry.py         # 桌面后端入口：127.0.0.1 单 worker + 文件日志
│   ├── scripts/                 # 数据迁移/导入脚本
│   ├── tests/
│   ├── requirements.txt         # 后端 + 分析引擎统一依赖
│   └── requirements-lock.txt
├── frontend/
│   └── src/
│       ├── api/                 # projects / analysis / editing / agent / rendering / assetLibrary / modelSettings
│       ├── components/editor/   # 时间线、预览、各类检查器、AI 面板
│       ├── stores/              # editing / agent / storyboard / versions / projects / modelSettings
│       ├── views/               # Home / Projects / ProjectDetail / Editor / Settings / NotFound
│       └── utils/               # 滤镜、速度曲线、动画、波形、缩略图等前端镜像实现
├── electron/                    # Electron 主进程、preload、electron-builder 配置
├── scripts/                     # package-windows.mjs、verify_package.py
├── docs/
├── storage/                     # 素材库种子模板与开发覆盖目录（运行时数据默认不在仓库内）
├── start-dev.bat                # Windows 一键启动开发环境
├── package-windows.bat          # Windows 一键打包安装包
└── README.md
```

## 快速开始（开发）

### 前置条件

- Windows 10/11 x64（打包目标）；开发脚本 `start-dev.bat` 面向 Windows
- Python 3.12（打包脚本固定下载 3.12.4 embeddable 运行时；后端与分析引擎共用 3.12 环境）
- Node.js 24+（打包脚本提示；当前开发环境为 v24）
- FFmpeg / FFprobe 在 PATH（分析、波形、导出需要）
- 艺术字导出需要 `resvg`（打包版已内置，开发环境需自行放入 PATH）

不需要安装 PostgreSQL 或任何数据库服务，数据默认写入本机 SQLite 文件。

### 1. 安装统一 Python 依赖

```bat
cd backend
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

后端与分析引擎共用这一份依赖：`backend/analysis_engine/requirements.txt` 只写 `-r ../requirements.txt`，`backend/requirements-lock.txt` 是精确锁定版本；测试工具在 `backend/requirements-dev.txt`。

### 2. 启动后端

```bat
cd backend
.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload --reload-dir app
```

- 健康检查：`GET http://127.0.0.1:8000/api/health`
- API 文档：<http://127.0.0.1:8000/docs>
- 后端**不读取** `backend/.env`；配置只来自进程环境变量与 `backend/app/core/config.py` 默认值。
- 分析引擎作为子进程运行，解释器由 `ANALYSIS_PYTHON` 指定（默认 `./analysis_engine/.venv/Scripts/python.exe`；若希望复用 `backend/.venv`，启动前设置 `ANALYSIS_PYTHON=./.venv/Scripts/python.exe`）。

### 3. 启动前端

```bat
cd frontend
npm install
npm run dev
```

打开 <http://localhost:5173>。Vite 固定端口 5173（`strictPort: true`），把 `/api` 代理到 `http://127.0.0.1:8000`（可用 `VITE_PROXY_TARGET` 覆盖，`frontend/vite.config.ts`）。

### 4. 一键启动（Windows）

`start-dev.bat` 检查 `backend\.venv` 与 `frontend\node_modules`，分别启动后端（8000）与前端（5173；5173 被占用时改用 5180），等待 `/api/health` 与前端就绪后打开浏览器；配置来自进程环境变量与默认值。

### 5. 分析引擎自检（可选）

```bat
cd backend
.venv\Scripts\python.exe analysis_engine\main.py --check-env
```

引擎 CLI 模式：`--video`、`--image`、`--timeline-audio`、`--frames-only`、`--demo`、`--check-env`。后端调用时会自动传入 `--model-settings <数据目录>/model_settings.json` 与 `--gateway-root <backend>`；手动运行时可加 `--model-settings` 指向同一个文件。

## 首启与模型配置（无 Key 可用）

- 首次启动会在数据目录创建目录布局、复制素材库种子（从程序目录 `assets/asset_library` 或 `storage/asset_library`）、初始化 SQLite，并写入 `model_settings.json` 默认模板（schema v2）。
- 模板预置六类用途的默认 `base_url` / 模型，但 **API Key 全部为空**。后端可正常启动，本地项目管理、剪辑、导出都可用。
- 缺少 Key 时调用模型会返回 `MODEL_NOT_CONFIGURED`（HTTP 503），前端提示“尚未配置模型 API Key，AI 功能不可用；本地剪辑与导出可正常使用”。
- 在页面「设置 → 模型服务」配置各用途的厂商 / 模型 / Key，保存到 `<数据目录>/model_settings.json`（接口 `/api/settings/models`）。Key 在读取接口中脱敏。
- 旧的 `.env`、`analysis_engine/api_keys.json`、`analysis_engine/config.json` 不再被运行时读取；启动时**不会**自动迁移旧 Key（迁移函数只供显式导入/测试调用）。
- 在线素材库的 base URL、Agent Key、Host 头覆盖与 TLS 证书校验（`verify_tls` / `host_header`）也在同一 `model_settings.json` 的 `asset_library` 段中配置，可在「设置 → 在线素材库 → 连接选项」编辑；未配置时仅使用项目本地素材。域名未备案时可用 IP 作为地址并填写服务器域名作为 Host 头，同时关闭证书校验。

## 数据目录

所有可写数据都在 **数据目录**（`data_dir`），与程序目录解耦。解析优先级（`backend/app/core/paths.py`）：

1. 环境变量 `STORYFORGE_DATA_DIR`（必须是绝对路径）
2. `%APPDATA%\StoryForge\app-config.json` 中的 `data_dir`（桌面端首启向导与「设置 → 数据目录」写入）
3. 平台默认：Windows 为 `%LOCALAPPDATA%\StoryForge`

```text
<data_dir>/
├── projects/<project_id>/        # 每个项目的素材、分析产物、工程、渲染
├── asset_library/                # 本地素材库（首启从只读种子复制）
├── asset_library_cache/          # 在线素材库目录缓存
├── model_settings.json           # 六类模型用途 + 在线素材库配置（唯一的运行时模型配置）
├── storyforge.db                 # SQLite 数据库
├── logs/                         # 后端/启动器日志
├── crash/                        # 崩溃日志
└── backups/                      # 预留（备份/恢复 UI 尚未实现）
```

数据库 URL 默认由数据目录推导为 `sqlite+pysqlite:///<data_dir>/storyforge.db`；`DATABASE_URL` 若显式设置则必须指向 SQLite（代码会拒绝非 SQLite URL）。

## 打包 Windows 安装包

入口：`package-windows.bat` 或根目录执行 `npm run package`（即 `node scripts/package-windows.mjs`），需要 Node.js 24+ 与 Python 3.12 在 PATH。

脚本流程（`scripts/package-windows.mjs`）：

1. 校验根目录 `VERSION` 与 `electron/package.json` 的 version 一致
2. 构建前端（`npm run build`）
3. 准备并缓存固定版本组件：Python 3.12.4 embeddable、FFmpeg/FFprobe（BtbN LGPL 9.1）、Noto Sans SC 字体、Electron 依赖；源文件与 SHA-256 校验值写在脚本常量中
4. 把后端、`model_gateway`、`analysis_engine`、`frontend/dist`、Python 运行时（单一 `site-packages`）、FFmpeg/resvg/字体/CED/VAD 模型装配到 `build/phase4/stage`
5. 运行 `scripts/verify_package.py` 扫描 stage（必需文件、固定文件哈希、禁入内容/密钥/路径、`python312._pth`、运行时导入、FFmpeg 可执行性等 32 项），输出 `build/phase4/scan-report.json`
6. 调用 `electron-builder --win nsis --x64 --config electron-builder.yml` 生成 NSIS x64 安装包
7. 复制到 `build/phase4/release/StoryForge-Setup-<version>.exe`，写入 `build/phase4/package-report.json`（含安装包 SHA-256）

可选参数：`--skip-frontend`、`--skip-scan`、`--skip-installer`、`--rebuild-runtime`。

桌面运行形态（`electron/main.js`、`backend/desktop_entry.py`）：

- Electron 启动内置 `runtime/python.exe app/backend/desktop_entry.py`，后端固定绑定 `127.0.0.1`、单 worker；优先端口 `17860`，被占用时选临时空闲端口
- 注入 `STORYFORGE_DATA_DIR`、`STORYFORGE_API_TOKEN`（32 字节随机 hex）、`ANALYSIS_PYTHON`、`FFMPEG_BIN`、`FFPROBE_BIN`、`RESVG_BIN` 等环境变量；`STORYFORGE_RENDER_ENCODER` 默认 `h264_mf`
- 设置 token 时中间件保护所有 `/api/*`：页面首载用 `/?token=` 换取 HttpOnly 同站 Cookie，或请求头带 `X-StoryForge-Token`
- 日志写入 `<data_dir>/logs/backend.log`（10MB×5 轮转）与 `launcher.log`，崩溃日志写入 `<data_dir>/crash/`
- 退出时先调用 `POST /api/system/shutdown` 优雅关闭后端，超时再结束进程树；单实例锁；卸载默认保留用户数据目录（`deleteAppDataOnUninstall: false`）

> 验证状态：打包脚本、扫描项与已生成的 `StoryForge-Setup-0.1.0.exe` 在仓库 `build/phase4/` 中有产物与报告，但**干净虚拟机安装/首启/导出、Defender 与 SmartScreen 尚未实测验证**，验收清单见 [docs/release/vm-acceptance-checklist.md](docs/release/vm-acceptance-checklist.md)。

## 核心概念

### EditingDocument 与 `project.json`

剪辑结果的唯一可编辑真源是文件，不是数据库：

```text
<data_dir>/projects/<project_id>/editing/project.json
```

- 模型：`backend/app/editing/schema.py:841` `EditingDocument`（schema 1.7）
- 顶层：`schema_version`、`document_type`、`project_id`、`meta`、`settings`、`assets`、`collections`、`fonts`、`text_styles`、`transcripts`、`storyboards`、`sequences`、`extensions`
- 写入：`backend/app/editing/store.py:160` `EditingStore.write`，临时文件 + `fsync` + 原子替换，旧主文件复制为 `project.json.bak`
- 读取恢复：主文件 → `.bak` → 最新快照（`backend/app/editing/core.py:260`）
- 校验：Pydantic 结构校验 + `validate_document` 语义/引用/时间校验（`backend/app/editing/validation.py`）

数据库只保存项目、素材、分析结果、Agent 会话与事件，不保存时间线。

### sequence / track / item

- `EditingSequence`：一条时间线，含 `format`、`tracks`、`transitions`、`linked_groups`、`markers`。
- `EditingTrack`：`type` 为 `video` / `audio` / `subtitle` / `overlay`，同类型内 `index` 唯一。
- item 是判别联合：
  - `ClipItem`：素材窗口 `source.in_ms/out_ms`、`speed`、`speed_curve`、`blend_mode`、`transform`、`effects`、音频淡入淡出/包络
  - `TextItem`：`content`、`role`、共享样式 `style_id` 或独立 `style`、`transform`
  - `OverlayItem`：`asset_id` 或艺术字 `art_text`、`fit`、`blend_mode`
- 派生值不落盘：`item_timeline_duration_ms`、`sequence_duration_ms`。
- 视频片段变速后时间线时长 = 源区间 /（`speed` × 曲线积分平均速度）。

### revision、事务与幂等

- `meta.revision`：整份文档写入序号；`sequence.revision`、`storyboard.revision`、`assets.revision`、`transcripts[].revision` 是各对象的乐观并发版本。每次成功写盘 `meta.revision` +1（`backend/app/editing/core.py`）。
- 写请求携带 `expected_revision`；不匹配返回 `409 EDITING_REVISION_CONFLICT`。
- 事务：`POST /editing/transactions` 在文档副本上顺序执行多个操作，统一校验后一次写盘（`backend/app/editing/transactions.py`）。支持 `dry_run`、`idempotency_key`。
- 整段铺片：`POST /editing/plan` 一次构建多片段/文字/叠加/转场/联动组，只产生一个 revision（`backend/app/editing/plan_apply.py`）。
- 幂等：`idempotency.json` + `meta.last_write`，重复 key 返回 `idempotent_replay=true`。

### 草稿、checkpoint 与正式提交

Agent 不直接改正式文档：

1. 每个 turn 创建 `DraftSession`，它是 `EditingDocument` 的完整内存副本（`backend/app/editing/drafts.py:34`）。
2. 剪辑工具通过 `MutationCore` 只改草稿，每次只推进 `draft_revision`。
3. 阶段结束调用 `commit_draft`（`backend/app/editing/drafts.py:523`）：检查草稿基线 revision 是否仍等于正式文档，校验整份候选文档，原子写一次、记一个 undo 点、追加 change feed。
4. 冲突时返回 `EditingDraftConflictError`，不自动合并。
5. 草稿只存在进程内，按 TTL 回收；不参与 revision、快照和 change feed。

### 导演产物

- **storyboard**：段落级 `beats[]`，只写目的、时长范围、倾向/锁定素材、must include/avoid；提交后进入 `project.json` 的 `storyboards[]`。
- **shotsList**：精确镜头表，存在 `director_artifacts.payload_json`，应用后结果进入时间线。
- **instruction**：局部操作契约，存在 `director_artifacts.payload_json`，由剪辑执行并读回验证。
- `editing/director_plan.json` 不是当前代码的产物；当前导演状态以数据库 `director_*` 表和 `project.json` 为准。

### SQLite 与向量检索

- 数据库文件：`<data_dir>/storyforge.db`；启动时 `Base.metadata.create_all()` + 补列 + 索引 + `PRAGMA user_version = 1`（`backend/app/db/init_db.py`）。
- 连接设置：WAL、`synchronous=NORMAL`、`foreign_keys=ON`、`busy_timeout=5000`、`isolation_level=IMMEDIATE`，`database is locked` 时整事务重试（`backend/app/db/session.py`）。
- 11 张表见下表；`analysis_chunks.embedding` / `embedding_cache.embedding` 以 1024 个 little-endian float32 的 BLOB（4096 字节）保存（`backend/app/models/analysis.py`）。
- 检索由 `RetrievalService` 在 SQL 过滤（`project_id + is_active` 等）后用 NumPy 计算点积并排序，配合每项目归一化矩阵 LRU 缓存与大批量流式分批（`backend/app/services/retrieval_service.py`、`vector_cache.py`）。没有 pgvector/HNSW。

### 导出渲染

导出为**单一 FFmpeg 引擎**：Python 只做静态素材准备（文字块、SVG 叠加、渐变遮罩）、滤镜图规划与音频采样混音，视频解码、变换、转场、合成与编码全部在一条 FFmpeg filter graph 中完成（`backend/app/rendering/engine.py`、`ffmpeg_filters.py`、`audio_mix.py`）。没有 Python 逐帧合成器，也没有第二套视频引擎或回退分支。

## 数据流

```mermaid
flowchart LR
    U[用户] --> FE[Vue 工作台 / Electron 桌面壳]
    FE -->|/api| API[FastAPI 路由]
    API --> PS[项目/素材服务]
    API --> AS[AnalysisService]
    API --> ES[EditingService]
    API --> AG[Agent API]
    API --> RS[RenderService]
    API --> GW[model_gateway]

    PS --> ST["本地项目目录"]
    AS -->|子进程| AE["analysis_engine"]
    AE -->|两份 JSON| AS
    AE -->|--model-settings| GW
    AS -->|chunks + embedding| DB["SQLite (storyforge.db)"]
    AS -->|detail / index| ST

    AG --> ORCH["TurnOrchestrator"]
    ORCH --> D["导演循环"]
    ORCH --> E["剪辑循环"]
    E --> DRAFT["DraftSession"]
    DRAFT -->|checkpoint| ES
    ES -->|原子写| PJ["editing/project.json"]

    RS -->|单一 FFmpeg 引擎| FF["FFmpeg"]
    FF --> OUT["renders/<job>/output.mp4"]
```

更完整的模块边界见 [docs/architecture.md](docs/architecture.md)。

## API 总览

基础前缀 `/api`。完整路由以 FastAPI `/docs` 为准。

| 前缀 | 用途 |
| --- | --- |
| `/health` | 数据库 / 存储健康检查（`database`、`storage`、`image_analysis_enabled`） |
| `/projects` | 项目创建/列表/详情/删除、上传、媒体流、素材删除、波形、素材替换、卡片、分析窗口 |
| `/analysis/runs/...` | 分析 run 状态、detail、overall、reindex |
| `/projects/{id}/analysis` | 项目分析列表、启动、一键分析、检索 |
| `/projects/{id}/editing` | 工程读取、brief、timeline、undo、transactions、plan、片段/轨道/联动/标记/转场/效果、素材内容替换、艺术字渲染、字体内容 |
| `/projects/{id}/editing/storyboards...` | 故事板、镜头/beat、批准、绑定、对账 |
| `/projects/{id}/editing/.../subtitles` | 字幕生成、SRT 导出、句段修改 |
| `/projects/{id}/editing/tts` | 文本转语音 |
| `/projects/{id}/editing/recordings` | 录音上传与改名 |
| `/projects/{id}/editing/versions` / `checkpoints` / `changes` / `workspace` | 历史、变更流、视图状态 |
| `/projects/{id}/editing/renders` | 导出任务、封面、进度、下载 |
| `/projects/{id}/agent` | 会话、turn、事件/SSE、回答、取消、产物、草稿、操作目录 |
| `/settings/models` | 六类模型用途读取/保存、厂商与模型目录、连接测试 |
| `/settings/asset-library` | 在线素材库地址/Key/Host 头/TLS 校验读取、保存、测试 |
| `/system/data-dir` / `/system/shutdown` | 数据目录读取与保存（重启生效）、桌面后端优雅退出 |
| `/asset-library` | 在线素材库类型、搜索、内容代理、刷新、安装记录 |

写剪辑接口统一返回 `{ "detail": { "code", "message", ... } }` 错误结构；常见 code 包括 `EDITING_REVISION_CONFLICT`、`EDITING_PROJECT_BUSY`、`EDITING_ITEM_OVERLAP`、`EDITING_SOURCE_RANGE_EXCEEDED`、`EDITING_DRAFT_CONFLICT`、`MODEL_NOT_CONFIGURED`（`backend/app/core/exceptions.py`、`backend/model_gateway/errors.py`）。

## 存储与数据库

### 项目目录

```text
<data_dir>/projects/<project_id>/
├── source/                       # 原始上传
├── analysis/<media_id>/<run_id>/
│   ├── analysis_detail.json
│   ├── search_index.json
│   └── frames/ frames_model/ clips/ cache/ debug/
├── assets/
│   ├── audio/                    # TTS、录音等生成音频
│   ├── frames/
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

路径定义集中在 `backend/app/storage/local.py`（`project_dir` 起）。

### 数据库表（11 张）

| 表 | 作用 |
| --- | --- |
| `projects` | 项目、状态、方向、可选 `agent_mode` |
| `media_files` | 项目下的视频/音频/图片文件 |
| `analysis_runs` | 一次素材分析任务 |
| `analysis_documents` | 每次 run 的 `overall` / `detail` 两份 JSON |
| `analysis_chunks` | 七类语义块与向量 BLOB |
| `embedding_cache` | 文本向量缓存（向量 BLOB） |
| `director_sessions` | Agent 会话 |
| `director_messages` | 用户/导演消息 |
| `director_artifacts` | storyboard 快照、shotsList、instruction |
| `director_events` | turn 事件流 |
| `director_jobs` | 一次用户 turn 的运行记录 |

模型位置：`backend/app/models/` 与 `backend/app/agent/models.py`；建表/补列/索引见 `backend/app/db/init_db.py`。字段与检索细节见 [docs/表说明.md](docs/表说明.md)。

## 环境变量

运行时不读取 `.env` 文件；以下变量来自启动进程环境（桌面端由 Electron 注入，开发时由命令行/系统环境设置），默认值见 `backend/app/core/config.py`。

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `STORYFORGE_DATA_DIR` | 未设置时按数据目录规则解析 | 可写数据目录（绝对路径） |
| `STORYFORGE_PORT` | `17860` | 桌面后端监听端口（仅 `desktop_entry.py`） |
| `STORYFORGE_API_TOKEN` | 空 | 打包态 `/api/*` 访问令牌；开发默认不设，不启用鉴权 |
| `DATABASE_URL` | 由 `data_dir` 推导 SQLite | 显式覆盖时必须为 SQLite URL |
| `AUTO_CREATE_TABLES` | `true` | 启动时建表/补列/建索引 |
| `STORAGE_ROOT` | `<data_dir>/projects` | 项目根目录 |
| `ASSET_LIBRARY_DIR` | `<data_dir>/asset_library` | 本地滤镜/转场 manifest 目录 |
| `ENABLE_IMAGE_ANALYSIS` | `true` | 是否允许图片进入分析队列 |
| `MAX_UPLOAD_SIZE_MB` | `2048` | 单文件上限 |
| `CORS_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173` | 允许来源 |
| `ANALYSIS_PYTHON` | `./analysis_engine/.venv/Scripts/python.exe` | 分析引擎解释器（打包版为 `resources/runtime/python.exe`） |
| `ANALYSIS_ENGINE_ROOT` | `./analysis_engine` | 分析引擎目录 |
| `ANALYSIS_CONFIG` | `./analysis_engine/config.json` | 引擎非模型配置 |
| `ANALYSIS_MAX_CONCURRENCY` | `1` | 分析 Worker 数（1–4） |
| `ANALYSIS_KEEP_RUNS` | `2` | 每素材保留的中间产物 run 数 |
| `FFMPEG_BIN` / `FFPROBE_BIN` | `ffmpeg` / `ffprobe` | 媒体工具 |
| `RESVG_BIN` | `resvg` | 艺术字 SVG 光栅化 |
| `RENDER_VIDEO_ENCODER` | `libx264`（打包默认注入 `h264_mf`） | 导出视频编码器 |
| `EDITING_LOCK_TIMEOUT_SECONDS` | `5` | 工程文件锁等待上限 |
| `EDITING_MAX_DOCUMENT_MB` | `32` | `project.json` 大小上限 |
| `EDITING_DRAFT_TTL_SECONDS` | `1800` | 服务端草稿闲置回收时间 |
| `AGENT_ENABLED` | `true` | 是否启用导演/剪辑 Agent |
| `AGENT_TURN_PLANNER_ENABLED` | `true` | 是否用 LLM 做 turn 路由 |
| `AGENT_DIRECTOR_STORYBOARD_STEPS` | `12` | storyboard 导演步数 |
| `AGENT_DIRECTOR_SHOTS_STEPS` | `1000` | shotsList 导演步数 |
| `AGENT_EDITOR_STAGE_STEPS` | `400` | 单个剪辑阶段步数 |

模型相关配置（各用途的 `base_url`、`api_key`、模型名与参数）不在环境变量中生效，统一在「设置 → 模型服务」或 `<data_dir>/model_settings.json` 中维护。

## 常用命令

```bat
:: 后端测试（需先安装 backend/requirements-dev.txt）
cd backend
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.venv\Scripts\python.exe -m pytest tests -q

:: 分析引擎自检 / 示例输出
.venv\Scripts\python.exe analysis_engine\main.py --check-env
.venv\Scripts\python.exe analysis_engine\main.py --demo --output outputs\demo_check

:: 前端
cd frontend
npm run dev
npm run test
npm run type-check
npm run build
```

## 文档

| 文档 | 内容 |
| --- | --- |
| [docs/architecture.md](docs/architecture.md) | 分层、数据流、存储、Agent/渲染边界、数据目录与打包形态 |
| [docs/director-editor-agent.md](docs/director-editor-agent.md) | 导演/剪辑 Agent 当前实现 |
| [docs/model-gateway-design.md](docs/model-gateway-design.md) | 统一模型网关设计与实现记录 |
| [docs/media-preview-proxy.md](docs/media-preview-proxy.md) | 预览代理（HEVC/10-bit/ProRes 等浏览器不支持格式）参数、缓存、接口与 HDR 已知限制 |
| [docs/asset-library-workbench-integration.md](docs/asset-library-workbench-integration.md) | 在线素材库接入现状 |
| [docs/asset-library-manifests.md](docs/asset-library-manifests.md) | 滤镜/转场 manifest 规范 |
| [docs/filter-customization.md](docs/filter-customization.md) | 滤镜与表达式 |
| [docs/transition-catalog.md](docs/transition-catalog.md) / [.json](docs/transition-catalog.json) | 内置转场契约 |
| [docs/workbench-capability-roadmap.md](docs/workbench-capability-roadmap.md) | 工作台能力与契约 |
| [docs/表说明.md](docs/表说明.md) | SQLite 表、切块、向量与检索细节 |
| [docs/release/windows-packaging.md](docs/release/windows-packaging.md) | Windows 打包发布说明 |
| [docs/release/vm-acceptance-checklist.md](docs/release/vm-acceptance-checklist.md) | 干净 VM 验收清单（待执行，未验证） |
| [docs/asset-library-server-api.md](docs/asset-library-server-api.md) | **外部**在线素材库服务 API（不在本仓库实现） |
| [docs/research/](docs/research/) | 运行时统一 / SQLite / 数据目录 / 发布阶段报告与历史方案 |
| [docs/归档/](docs/归档/) | 历史设计、审计与已失效文档，不代表当前实现 |

## 常见问题

- **启动报数据目录不可写/数据库错误**：检查 `STORYFORGE_DATA_DIR` 或 `app-config.json` 中的 `data_dir` 是否为可写绝对路径；数据库文件为 `<data_dir>/storyforge.db`。
- **AI 功能返回 503 `MODEL_NOT_CONFIGURED`**：到「设置 → 模型服务」为对应用途填写 API Key 并保存；本地剪辑与导出不受影响。
- **上传 415**：后缀不在白名单，或文件头签名不匹配。
- **剪辑返回 503 `EDITING_PROJECT_BUSY`**：另一个写入仍持有 `editing/.project.lock`；当前设计假设单 uvicorn worker。
- **剪辑返回 409 `EDITING_REVISION_CONFLICT`**：页面持有的 revision 过期，刷新后重试。
- **Agent 一直停在“等待模型返回”**：检查「设置 → 模型服务」中导演/剪辑用途的 Key、模型名与网络连通性，可用设置页“测试连接”。
- **Agent 提交冲突**：用户或另一个页面改了正式文档；按冲突提示选择重试或丢弃草稿，系统不会自动合并。
- **AI 校验失败的草稿**：界面提供“保留草稿”和“丢弃草稿”；保留会绕过校验把草稿写入正式时间线并记一次撤销点，若正式文档已被并发修改仍会拒绝保留。
- **分析一直停在某阶段**：查看 `<data_dir>/projects/<project_id>/logs/analysis-<run_id>.log` 和 `analysis/<media_id>/<run_id>/debug/progress.jsonl`。
- **导出很慢或 CPU 占满**：导出在 API 进程的后台线程里调用 FFmpeg；不要与分析或 Agent 同时跑。
