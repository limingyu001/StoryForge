# StoryForge 视频分析模块整合与向量化开发清单

> **归档说明**：本文是历史开发清单，不代表当前实现。当前文档见 [../architecture.md](../architecture.md) 和 [../表说明.md](../表说明.md)。

> 文档版本：v1.0  
> 日期：2026-12-02  
> 状态：已确认，可进入开发  
> 范围：视频分析模块接入主线、任务与进度、两份 JSON 入库、pgvector 向量化、项目内多视频检索、前端分析面板。  
> 不在范围：导演 Agent 核心流程与工具定义、项目级合并 overall、Celery/Redis、Rerank、混合检索。

---

## 0. 已确认事项

| 编号 | 事项 | 结论 |
|---|---|---|
| Q1 | pgvector 安装 | 由开发/运维手动执行文档中的安装命令；由 `postgres` 超级用户创建扩展 |
| Q2 | Embedding | DashScope `qwen3.7-text-embedding-flash`，北京地域，现有 key，**1024 维** |
| Q3 | overall / detail | “overall”指 `search_index.json`；“detail”指 `analysis_detail.json`；不是整份 JSON 做一个向量，而是抽取语义块 |
| Q4 | 切块范围 | 选择 C：`overall + scene + utterance + moment + frame + audio_event + change`（**包含 utterance**） |
| Q5 | 前端范围 | 进度面板 + 完成后 overall 摘要 + 场景列表；完整 detail 浏览、帧缩略图后续再做 |
| Q6 | 任务策略 | 多视频串行排队；已分析视频点“重新分析”并二次确认；不做上传后自动分析 |
| Q7 | 进度 | 接受给分析引擎增加 `--progress-jsonl`，保持分析总体原理不变 |
| Q8 | 中间产物 | 每个视频保留最近 2 次 run，旧 run 删除；JSON 和数据库记录保留 |
| Q9 | 多视频展示 | 按视频展示各自分析状态；项目内多视频统一检索；本阶段不做项目级合并 overall |
| Q10 | 检索与密钥 | 本阶段只做内部/调试检索接口；Embedding key 复用 `backend/analysis_engine/api_keys.json` 的 `dashscope` 段 |
| 补充 | `api_keys.json` | 已加入 `.gitignore`，并从 Git 跟踪移除；本地保留，不提交 |
| 补充 | 运行环境 | 固定 Windows |

---

## 1. 现状与目标

### 1.1 主线现状

```text
Vue 3 工作台
  → FastAPI /api
    → routes/projects.py
      → ProjectService / MediaService
        → SQLAlchemy: projects, media_files
        → LocalStorageService: storage/projects/{project_id}/
```

- 项目状态当前只实际产生 `created → uploaded`。
- 项目目录已预留 `analysis/`、`assets/frames/`、`assets/audio/`、`editing/`、`renders/`、`logs/`。
- 前端“内容分析”和“导演 Agent”仍是占位面板。
- 后端没有分析任务表、后台 Worker、向量存储和检索接口。

### 1.2 分析模块现状

入口：

```bat
python main.py --video <video> --output <dir>
```

管线：

```text
probe_media
  → split_tracks（视频/音频并行）
  → visual：分段 → 帧差/变化检测 → 分层抽帧 → DashScope 逐帧描述 → 镜头摘要
  → audio：CED 声音事件 + Silero VAD → MiMo ASR → 边界精修 → 音频片段
  → DashScope 跨模态汇总
  → indexing / output
  → analysis_detail.json + search_index.json
```

最终产物只有两份 JSON，其他 `frames/`、`frames_model/`、`clips/`、`cache/`、`debug/` 是中间产物。

### 1.3 整合目标

1. 分析引擎保持独立，后端通过子进程调用，不把分析算法直接 import 进 FastAPI。
2. 后端负责任务编排、状态机、实时进度、文件落盘、JSON 入库、切块、Embedding、向量检索。
3. 分析引擎只负责“视频 → 两份 JSON + 中间产物”，不连数据库、不调 Embedding。
4. 每个视频独立分析；项目内多视频统一检索。
5. 后续导演 Agent 通过内部检索服务获取证据，但本阶段不定义 Agent 工具。

---

## 2. 目标架构

```text
Vue 工作台
  │  /api
  ▼
FastAPI
  ├─ AnalysisService          任务编排、状态机、排队、重试
  │    ├─ AnalysisEngineRunner  子进程调用 storyforge CLI
  │    ├─ AnalysisIngestService 校验 JSON、切块、写文档
  │    ├─ EmbeddingService      批量 embedding + 缓存
  │    └─ VectorStore           pgvector 读写
  ├─ RetrievalService          向量检索 + 结构化过滤 + JSON Pointer 回查
  └─ 原有 Project/Media 服务
        │
        ▼
PostgreSQL
  projects / media_files
  analysis_runs / analysis_documents / analysis_chunks / embedding_cache
        │
        ▼
storage/projects/{project_id}/analysis/{media_id}/{run_id}/
  analysis_detail.json
  search_index.json
  frames/ clips/ cache/ debug/
```

职责边界：

- **分析引擎**：只产出文件，不感知项目、数据库、前端。
- **后端**：编排、状态、落盘、入库、向量化、检索。
- **前端**：只通过 API 获取进度、摘要和场景，不接触文件系统路径。
- **Agent**：后续通过 `RetrievalService` 取证据，不直接读 JSON 文件。

---

## 3. 环境准备（人工执行）

### 3.1 安装 pgvector

当前探明结果：

- PostgreSQL 19.0，安装目录 `D:\Program Files\PostgreSQL\19`。
- `pg_available_extensions` 中没有 `vector`；`share/extension` 下没有 `vector.control`；`lib` 下没有 `vector.dll`。
- `storyforge` 角色不是 superuser，但拥有数据库且有 `CREATE` 权限；可创建 trusted 扩展。
- pgvector 默认不是 trusted 扩展，预计需要 `postgres` 超级用户执行一次 `CREATE EXTENSION`。
- 本机有 Visual Studio 18 Community（含 C++/vcvars64）、CMake、Git；未安装 Docker。

> **注意**：`call` 是 `cmd.exe` 的内置命令，PowerShell 和 Git Bash 不识别。请使用下面的方式 A 或方式 B，不要直接在 PowerShell/Git Bash 里粘贴带 `call` 的命令。

优先使用 `v0.8.7`；如果 tag 不存在或编译报错，改用 `master`。

#### 方式 A（推荐）：VS 开发者命令提示符

在开始菜单搜索 **“x64 Native Tools Command Prompt for VS 18”**，右键选择 **“以管理员身份运行”**。该终端已经配置好 `nmake`/`cl` 环境，**不需要 `call`**：

```bat
set "PGROOT=D:\Program Files\PostgreSQL\19"
cd /d D:\
git clone --branch v0.8.7 https://github.com/pgvector/pgvector.git pgvector
cd pgvector
nmake /F Makefile.win
nmake /F Makefile.win install
```

#### 方式 B：管理员 cmd.exe

开始菜单搜索 **“命令提示符”**，右键 **“以管理员身份运行”**，然后执行：

```bat
call "D:\Program Files\Microsoft Visual Studio\18\Community\VC\Auxiliary\Build\vcvars64.bat"
set "PGROOT=D:\Program Files\PostgreSQL\19"
cd /d D:\
git clone --branch v0.8.7 https://github.com/pgvector/pgvector.git pgvector
cd pgvector
nmake /F Makefile.win
nmake /F Makefile.win install
```

#### 方式 C：PowerShell（管理员）

PowerShell 不能让 `vcvars64.bat` 设置的环境变量留在当前会话，建议把命令写进临时 `.bat` 再执行：

```powershell
$bat = "$env:TEMP\build_pgvector.bat"
@'
call "D:\Program Files\Microsoft Visual Studio\18\Community\VC\Auxiliary\Build\vcvars64.bat"
set "PGROOT=D:\Program Files\PostgreSQL\19"
cd /d D:\
git clone --branch v0.8.7 https://github.com/pgvector/pgvector.git pgvector
cd pgvector
nmake /F Makefile.win
nmake /F Makefile.win install
pause
'@ | Set-Content -Encoding ascii $bat
& cmd.exe /d /c $bat
```

如果 PowerShell 不是管理员，先执行：

```powershell
Start-Process cmd.exe -Verb RunAs -ArgumentList '/c', "$env:TEMP\build_pgvector.bat"
```

> `nmake install` 需要写入 `D:\Program Files\PostgreSQL\19`，终端必须是管理员权限。若 `nmake` 仍提示找不到，说明没有进入 VS 开发者环境，请回到方式 A。

### 3.2 创建扩展（由 `postgres` 超级用户执行）

```bat
"D:\Program Files\PostgreSQL\19\bin\psql.exe" -U postgres -d storyforge -c "CREATE EXTENSION vector;"
"D:\Program Files\PostgreSQL\19\bin\psql.exe" -U postgres -d storyforge -c "SELECT extversion FROM pg_extension WHERE extname='vector';"
```

### 3.3 验证普通角色可用

```bat
"D:\Program Files\PostgreSQL\19\bin\psql.exe" -U storyforge -d storyforge -c "CREATE TEMP TABLE _vtest(e vector(3)); DROP TABLE _vtest;"
```

### 3.4 重建分析引擎虚拟环境

```bat
cd /d E:\Project\claude\Storyforge\main\backend\analysis_engine
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt -i https://mirrors.aliyun.com/pypi/simple/
.venv\Scripts\python.exe main.py --check-env
.venv\Scripts\python.exe main.py --demo --output outputs\demo_check
```

**验收**：

- `SELECT extversion FROM pg_extension WHERE extname='vector';` 有结果。
- `storyforge` 能创建含 `vector(3)` 的临时表。
- 引擎 `--check-env` 和 `--demo` 通过。

---

## 4. 仓库与引擎改造

### 4.1 目录迁移

- [ ] **R1** 将 `视频分析部分-等待整合/storyforge-scaffold` 整体迁移到 `backend/analysis_engine/`。
  - 保留内部包名 `storyforge`。
  - `main.py`、`storyforge/`、`config.json`、`models/`、`ced.cpp/` 一起迁移。
  - `api_keys.json` 保留本地文件，但加入 `.gitignore` 并执行 `git rm --cached`，不再提交。
- [ ] **R2** 在 `backend/analysis_engine/` 重建 `.venv`，不提交。
- [ ] **R3** 更新 `.gitignore`：
  - `backend/analysis_engine/.venv/`
  - `backend/analysis_engine/outputs/`
  - `backend/analysis_engine/**/frames/`
  - `backend/analysis_engine/**/clips/`
  - `backend/analysis_engine/**/cache/`
- [ ] **R4** 将现有 `outputs/` 中的二进制帧、音频、缓存从 Git 跟踪中移除（本地文件保留）；只保留 2～3 份 `analysis_detail.json` + `search_index.json` 作为测试 fixture。
- [ ] **R5** 将 `api_keys.json` 加入 `.gitignore`，并执行 `git rm --cached`；本地文件保留，仓库只提交 `api_keys.example.json` 模板。

### 4.2 引擎进度改造（保持总体原理不变）

- [ ] **E1** `main.py` 增加 `--progress-jsonl <path>` 参数。
- [ ] **E2** `storyforge/telemetry.py` 增加可选的 JSONL 进度写入：
  - `stage_start`
  - `stage_end`
  - 字段：`stage`、`status`、`elapsed_seconds`、时间戳
- [ ] **E3** `storyforge/pipeline.py` 在 `aggregate(...)` 外包一层 `stage("aggregation")`，让跨模态汇总也有进度事件。
- [ ] **E4** 不修改 visual/audio/aggregation 的算法、模型调用和输出 schema。

**验收**：

- 运行 `--video` 时 `debug/progress.jsonl` 能看到阶段开始/结束。
- 不传 `--progress-jsonl` 时行为与现在一致。

---

## 5. 后端改造

### 5.1 配置

- [ ] **B1** `backend/app/core/config.py` 增加：

```dotenv
ANALYSIS_ENGINE_ROOT=./analysis_engine
ANALYSIS_PYTHON=./analysis_engine/.venv/Scripts/python.exe
ANALYSIS_CONFIG=./analysis_engine/config.json
ANALYSIS_API_KEYS_FILE=./analysis_engine/api_keys.json
ANALYSIS_TIMEOUT_SECONDS=1800
ANALYSIS_MAX_CONCURRENCY=1
ANALYSIS_KEEP_RUNS=2
ANALYSIS_AUTO_START=false

VECTOR_BACKEND=pgvector
EMBEDDING_PROVIDER=dashscope
EMBEDDING_MODEL=qwen3.7-text-embedding-flash
EMBEDDING_DIM=1024
EMBEDDING_BATCH_SIZE=16
EMBEDDING_REGION=beijing
EMBEDDING_BASE_URL=
EMBEDDING_API_KEY=
EMBED_MAX_FRAME_CHUNKS_PER_RUN=2000
```

- [ ] **B2** 更新 `backend/.env.example`，说明 `EMBEDDING_API_KEY` 为空时从 `backend/analysis_engine/api_keys.json` 的 `dashscope.api_key` 读取。
- [ ] **B3** `backend/requirements.txt` 增加：`pgvector`、`httpx`、`pytest`（测试用）。

### 5.2 数据库模型

#### `analysis_runs`

- [ ] **B4** 字段：
  - `id VARCHAR(40) PK`
  - `project_id VARCHAR(40) FK -> projects.id ON DELETE CASCADE`
  - `media_id VARCHAR(40) FK -> media_files.id ON DELETE CASCADE`
  - `engine_status VARCHAR(20)`：`queued/running/succeeded/partial/failed/canceled`
  - `index_status VARCHAR(20)`：`pending/indexing/ready/failed`
  - `stage VARCHAR(40)`
  - `progress SMALLINT`
  - `message TEXT`
  - `work_dir VARCHAR(500)`
  - `detail_path VARCHAR(500)`
  - `index_path VARCHAR(500)`
  - `detail_sha256 CHAR(64)`
  - `index_sha256 CHAR(64)`
  - `duration_ms INTEGER`
  - `has_audio BOOLEAN`
  - `warnings JSONB NOT NULL DEFAULT '[]'`
  - `error TEXT`
  - `is_active BOOLEAN NOT NULL DEFAULT FALSE`
  - `started_at TIMESTAMPTZ`
  - `finished_at TIMESTAMPTZ`
  - `created_at TIMESTAMPTZ NOT NULL DEFAULT now()`
  - `updated_at TIMESTAMPTZ NOT NULL DEFAULT now()`
- [ ] **B5** 部分唯一索引：

```sql
CREATE UNIQUE INDEX uq_active_run_per_media
ON analysis_runs(media_id) WHERE is_active;
```

#### `analysis_documents`

- [ ] **B6** 字段：
  - `id BIGSERIAL PK`
  - `run_id VARCHAR(40) FK -> analysis_runs.id ON DELETE CASCADE`
  - `kind VARCHAR(16)`：`overall`（`search_index.json`）/ `detail`（`analysis_detail.json`）
  - `schema_version VARCHAR(16)`
  - `file_path VARCHAR(500)`
  - `sha256 CHAR(64)`
  - `payload JSONB NOT NULL`
  - `created_at TIMESTAMPTZ NOT NULL DEFAULT now()`
  - 唯一约束 `UNIQUE(run_id, kind)`

#### `analysis_chunks`

- [ ] **B7** 字段：
  - `id BIGSERIAL PK`
  - `run_id VARCHAR(40) FK -> analysis_runs.id ON DELETE CASCADE`
  - `project_id VARCHAR(40)`
  - `media_id VARCHAR(40)`
  - `chunk_key VARCHAR(120)`
  - `kind VARCHAR(20)`：`overall/scene/utterance/moment/frame/audio_event/change`
  - `ref VARCHAR(200)`：JSON Pointer
  - `entity_id VARCHAR(40)`
  - `scene_id VARCHAR(40)`
  - `start_ms INTEGER`
  - `end_ms INTEGER`
  - `text TEXT NOT NULL`
  - `text_sha256 CHAR(64) NOT NULL`
  - `metadata JSONB NOT NULL DEFAULT '{}'`
  - `embedding vector(1024)`
  - `embedding_model VARCHAR(80)`
  - `embedding_dim INTEGER`
  - `is_active BOOLEAN NOT NULL DEFAULT TRUE`
  - `created_at TIMESTAMPTZ NOT NULL DEFAULT now()`
  - 唯一约束 `UNIQUE(run_id, chunk_key)`
- [ ] **B8** 索引：

```sql
CREATE INDEX ix_chunks_project_active ON analysis_chunks(project_id, is_active);
CREATE INDEX ix_chunks_media_kind ON analysis_chunks(media_id, kind);
CREATE INDEX ix_chunks_embedding ON analysis_chunks
USING hnsw (embedding vector_cosine_ops) WHERE is_active;
```

#### `embedding_cache`

- [ ] **B9** 字段：
  - `text_sha256 CHAR(64) NOT NULL`
  - `model VARCHAR(80) NOT NULL`
  - `dim INTEGER NOT NULL`
  - `embedding vector(1024) NOT NULL`
  - `created_at TIMESTAMPTZ NOT NULL DEFAULT now()`
  - 主键 `(text_sha256, model, dim)`

#### 初始化

- [ ] **B10** `backend/app/db/init_db.py`：
  - `create_all` 前执行 `CREATE EXTENSION IF NOT EXISTS vector`
  - 创建 HNSW 索引
  - 扩展不可用时给出明确启动错误
- [ ] **B11** 更新 `docs/postgresql.md`，补上 pgvector 安装、扩展创建和四张表 DDL。

### 5.3 存储

- [ ] **B12** 存储布局：

```text
storage/projects/{project_id}/analysis/{media_id}/{run_id}/
  analysis_detail.json
  search_index.json
  frames/
  frames_model/
  clips/
  cache/
  debug/
```

- [ ] **B13** `LocalStorageService` 增加：
  - `ensure_analysis_run_dir(project_id, media_id, run_id)`
  - `resolve_analysis_path(project_id, relative_path)`：严格校验路径必须位于项目目录内
- [ ] **B14** 引擎日志写到 `storage/projects/{project_id}/logs/analysis-{run_id}.log`。

### 5.4 任务与状态机

- [ ] **B15** 新增 `backend/app/services/analysis_engine.py`：
  - 构造命令：

```bat
{ANALYSIS_PYTHON} main.py --video <source> --output <run_dir> --config <config> --progress-jsonl <run_dir>/debug/progress.jsonl
```

  - `cwd=analysis_engine`
  - 环境变量 `PYTHONIOENCODING=utf-8`、`PYTHONUTF8=1`
  - 超时、退出码、stdout/stderr 落日志
- [ ] **B16** 新增 `backend/app/services/analysis_service.py`：
  - 创建 run、排队、串行执行（`ThreadPoolExecutor(max_workers=1)`）
  - `project.status`：`uploaded → analyzing → analyzed`
  - 失败：run `failed`，项目回到 `uploaded`，保留 error
  - `partial`：仍入库，项目 `analyzed` + warnings
  - 重新分析：新 run 成功且 ingestion ready 后，旧 run `is_active=false`；新 run 失败则保留旧 active run
  - 后端重启：`running` run 标记 `failed`；`queued` run 重新入队
- [ ] **B17** `ProjectStatus` 增加 `ANALYZED = "analyzed"`。
- [ ] **B18** 同一 media 已有 active run 时，再次启动返回 `409`；提供“重新分析”接口/参数。

### 5.5 进度

- [ ] **B19** 后端读取 `debug/progress.jsonl`，更新 `analysis_runs.stage/progress/message`。
- [ ] **B20** 阶段与默认进度映射：

| 阶段 | 默认进度 | 说明 |
|---|---|---|
| `probe_media` | 5% | 媒体探测 |
| `split_tracks` | 10% | 视频/音频分离 |
| `visual` / `audio` | 15%～60% | 两分支并行，取综合进度 |
| `aggregation` | 60%～85% | 跨模态汇总 |
| `write_results` | 90% | 写两份 JSON |
| `ingest` | 92%～96% | 文档入库、切块 |
| `embedding` | 96%～99% | 向量化 |
| `done` | 100% | 完成 |

- [ ] **B21** 状态接口返回：

```json
{
  "run_id": "run_x",
  "media_id": "media_x",
  "media_file_name": "video.mp4",
  "engine_status": "running",
  "index_status": "pending",
  "stage": "visual",
  "progress": 42,
  "message": "画面分析中",
  "elapsed_seconds": 63,
  "warnings": [],
  "error": null
}
```

### 5.6 API

- [ ] **B22** 新增 `backend/app/api/routes/analysis.py`：

| 方法 | 路径 | 说明 |
|---|---|---|
| `POST` | `/api/projects/{project_id}/media/{media_id}/analysis` | 启动分析，202 + run |
| `GET` | `/api/analysis/runs/{run_id}` | 状态/进度 |
| `GET` | `/api/projects/{project_id}/analysis` | 多视频最新 run 列表 |
| `GET` | `/api/analysis/runs/{run_id}/detail` | 返回 `analysis_detail.json` |
| `GET` | `/api/analysis/runs/{run_id}/overall` | 返回 `search_index.json` |
| `POST` | `/api/analysis/runs/{run_id}/reindex` | 只重跑切块/embedding |
| `POST` | `/api/projects/{project_id}/analysis/search` | 调试用向量检索 |

- [ ] **B23** 在 `backend/app/main.py` 注册路由；`backend/app/api/deps.py` 增加服务依赖。
- [ ] **B24** 所有 API 只返回 ID、状态、摘要和 `detail_ref`，不返回服务器文件路径。

---

## 6. 入库与向量化

### 6.1 文档入库

- [ ] **I1** 校验 `analysis_detail.json` / `search_index.json` 存在且可解析。
- [ ] **I2** 校验 `schema_version`、ID 唯一性、`detail_ref` 可解析。
- [ ] **I3** 写入 `analysis_documents`：
  - `kind='overall'`：`search_index.json`
  - `kind='detail'`：`analysis_detail.json`
  - 保存 sha256、schema_version、payload JSONB、相对路径
- [ ] **I4** `detail_ref` 解析统一走 `backend/app/core/json_pointer.py`，对 `analysis_documents.payload` 做回查。

### 6.2 切块（包含 utterance）

| kind | 来源 | 文本内容 | ref 示例 |
|---|---|---|---|
| `overall` | `detail.overall` 为主，`search_index.overall` 补充 | 标题、一句话摘要、类型、情绪、关键词、完整摘要、跨模态洞察、剪辑建议 | `/overall` |
| `scene` | `detail.scenes[i]` + 关联 segment/utterances/events/changes | 场景摘要 + 标签 + 叙事角色 + 跨模态 + 场景内对白 + 声音标签 + 变化描述 | `/scenes/{i}` |
| `utterance` | `detail.dimensions.speech.utterances[i]` | `[mm:ss - mm:ss] 台词` + 所在场景摘要 | `/dimensions/speech/utterances/{i}` |
| `moment` | `detail.key_moments[i]` | 标题 + 描述 + 原因 + 模态 | `/key_moments/{i}` |
| `frame` | `detail.dimensions.visual.segments[s].frames[f]` | `[mm:ss] 帧描述` + 场景摘要/标签 | `/dimensions/visual/segments/{s}/frames/{f}` |
| `audio_event` | `detail.dimensions.audio.events[i]` | `[mm:ss - mm:ss] 声音事件：label` | `/dimensions/audio/events/{i}` |
| `change` | `detail.dimensions.visual.changes[i]` | 变化描述 + 时间范围 + 关联帧 | `/dimensions/visual/changes/{i}` |

文本模板示例（scene）：

```text
场景 scene_0001，时间 00:00 - 00:20.767，叙事角色：开场，标签：教室交流、质问语音、声画反差。
画面：教室投影幕前多名男子交流，前景出现保温杯和蓝色书并多次遮挡……
跨模态：画面多人交流，语音出现质问，形成冲突感；10 秒后出现 slam/thump，声音比画面更激烈。
对白：
  [00:00.672 - 00:01.312] 这些背景。
  [00:04.128 - 00:05.184] 这种东西不知道吗？
声音事件：Narration, monologue；Inside, large room or hall。
视觉变化：门从关闭变为打开（00:05 - 00:06）。
```

- [ ] **I5** `chunk_key` 规则：
  - `overall`
  - `scene_scene_0001`
  - `uttr_0001`
  - `moment_0001`
  - `frame_scene_0001_f00005000`
  - `event_0001`
  - `change_0001`
  - 长块追加 `#p1`、`#p2`
- [ ] **I6** 文本长度：单块 800～1200 中文字符；超长按句子切分，重叠 100 字；硬上限 2000 字。
- [ ] **I7** 空文本跳过；同一文本去重时仍保留 chunk 行，embedding 复用缓存。
- [ ] **I8** `frame` 保护上限：`EMBED_MAX_FRAME_CHUNKS_PER_RUN=2000`（可配）。超出时优先保留 `reason=change/anchor` 和 highlight 场景，记 warning。
- [ ] **I9** `metadata` 至少包含：`source_video`、`scene_id`、`tags`、`narrative_role`、`highlight`、`frame_id`、`reason`、`label`、`modalities`。
- [ ] **I10** `start_ms` / `end_ms` 写入，供时间过滤和前端跳转。

### 6.3 Embedding

- [ ] **I11** 新增 `backend/app/services/embedding_service.py`：
  - Provider 抽象：`DashScopeEmbeddingProvider` + `FakeEmbeddingProvider`（测试）
  - 模型：`qwen3.7-text-embedding-flash`
  - 维度：`1024`
  - 北京地域；base URL 可配置
  - 入库使用 `text_type=document`，查询使用 `text_type=query`；若接口不支持该参数则自动省略
  - 第一版不启用 `instruct`；保留配置项
- [ ] **I12** 批量 16 条/批，重试 3 次，指数退避。
- [ ] **I13** 先查 `embedding_cache`，只对未命中文本调用 API。
- [ ] **I14** 向量做 L2 归一化；pgvector 使用 `vector_cosine_ops`。
- [ ] **I15** Key 读取优先级：`EMBEDDING_API_KEY` → `backend/analysis_engine/api_keys.json` 的 `dashscope.api_key`。
- [ ] **I16** 日志中不打印 key、完整请求体或完整响应。

### 6.4 入库事务与版本

- [ ] **I17** 构建 chunks → 批量 embedding → 单事务写入 `analysis_chunks`。
- [ ] **I18** 新 run 成功且 `index_status=ready` 后：
  - 旧 run `is_active=false`
  - 新 run `is_active=true`
  - 同步 `analysis_chunks.is_active`
- [ ] **I19** 一个 media 只允许一个 active run（部分唯一索引 + 事务）。
- [ ] **I20** `index_status=failed` 时保留 `engine_status=succeeded`，允许只重跑 `reindex`。
- [ ] **I21** 写 `backend/scripts/import_analysis.py`：将现有 `outputs/` 样例回填到演示项目，不重跑分析。

---

## 7. 检索（本阶段仅调试/内部）

- [ ] **F1** 新增 `backend/app/services/retrieval_service.py`：
  - 输入：`project_id`、`query`、`media_id?`、`kinds?`、`start_ms?`、`end_ms?`、`top_k`
  - 查询 embedding → pgvector 余弦检索
  - 过滤 `project_id`、`is_active`
  - 按 kind 配额去重
  - 返回 `run_id/media_id/kind/ref/span/score/text/metadata`
- [ ] **F2** 提供 `POST /api/projects/{project_id}/analysis/search` 作为调试接口，**不定义为正式 Agent 工具**。
- [ ] **F3** 可选 CLI：`python -m app.scripts.search --project ... --query ...`。
- [ ] **F4** 不做 Rerank、混合检索、查询改写；后续再议。

检索请求示例：

```json
{
  "query": "有撞击声的冲突片段",
  "media_id": null,
  "kinds": ["scene", "moment", "utterance", "frame", "audio_event"],
  "start_ms": null,
  "end_ms": null,
  "top_k": 8
}
```

响应示例：

```json
{
  "query": "有撞击声的冲突片段",
  "results": [
    {
      "run_id": "run_ab12cd34ef56",
      "media_id": "media_ab12cd34ef56",
      "media_file_name": "重邮自由搏击.mp4",
      "kind": "scene",
      "ref": "/scenes/0",
      "scene_id": "scene_0001",
      "span": { "start_ms": 0, "end_ms": 20767 },
      "score": 0.83,
      "text": "教室投影幕前多名男子交流……",
      "metadata": { "tags": ["教室交流", "质问语音"], "highlight": true }
    }
  ]
}
```

---

## 8. 前端改造

- [ ] **U1** `frontend/src/types/project.ts` 增加 `analyzed`，更新 `STATUS_META`、`STATUS_ORDER`。
- [ ] **U2** 新增 `frontend/src/types/analysis.ts`、`frontend/src/api/analysis.ts`。
- [ ] **U3** `ProjectDetailView.vue`：
  - 每个视频显示分析状态和“开始分析/重新分析”按钮。
  - `analyzing` 时显示：当前视频名、阶段、进度条、已用时间。
  - 多视频时串行排队，显示“排队中”。
  - 完成后显示 overall 摘要（标题、一句话摘要、类型、情绪、关键词）和场景列表。
  - 点击场景，视频 `currentTime = start_ms / 1000`。
  - `partial` 显示 warnings；`failed` 显示错误和重试按钮。
- [ ] **U4** 轮询 `GET /api/analysis/runs/{run_id}`，2～3 秒一次；完成/失败后停止；组件卸载清理。
- [ ] **U5** 流程面板第 02 步：`analyzing` 为 current，`analyzed/editing/rendering/completed` 为 done。
- [ ] **U6** 导演 Agent 按钮在未分析完成时禁用；本阶段不接 Agent 流程。
- [ ] **U7** 本阶段不做前端检索框、帧缩略图、音频片段预览。

---

## 9. 测试与验收

### 9.1 测试

- [ ] **T1** `backend/tests/test_analysis_engine.py`：命令构造、超时、退出码、日志路径。
- [ ] **T2** `backend/tests/test_analysis_service.py`：状态机、排队、失败回退、重新分析、active run 唯一性。
- [ ] **T3** `backend/tests/test_chunk_builder.py`：用样例 JSON 验证 7 类 chunk 数量、`chunk_key`、`ref` 可解析。
- [ ] **T4** `backend/tests/test_embedding_service.py`：Fake provider、批处理、缓存命中、维度 1024。
- [ ] **T5** `backend/tests/test_retrieval_service.py`：真实 pgvector 集成测试（扩展可用时运行；否则 skip）。
- [ ] **T6** 前端 `npm run type-check` / `npm run build`。

### 9.2 验收标准

1. pgvector 安装成功，`storyforge` 可创建 `vector(1024)` 表。
2. 上传视频 → 点击“开始分析” → 状态 `queued → running → succeeded/partial`，项目 `analyzing → analyzed`。
3. 进度接口能返回当前视频名、阶段、进度、已用时间。
4. `analysis/{media_id}/{run_id}/` 下存在两份 JSON 和中间产物。
5. `analysis_documents` 恰好 2 条：`overall` + `detail`。
6. `analysis_chunks` 含 7 类 chunk；所有 `ref` 能在 detail 中解析；embedding 为 1024 维非空。
7. 检索“撞击声”能召回 `scene_0001` 相关场景/声音；检索“食物展示”能召回 gqq 的 `scene_0002`；检索“最后的合影”能召回 `scene_0003`。
8. 重新分析成功后旧 run `is_active=false`，检索只命中新 run；新 run 失败时旧 run 仍 active。
9. 多视频项目检索结果跨视频返回，带 `media_id` 和 `media_file_name`。
10. 前端点击场景能跳转视频对应时间；partial 显示 warnings；failed 可重试。
11. API 不返回服务器文件路径；路径越界请求被拒绝。

---

## 10. 实施顺序

1. **Phase 0**：环境准备（pgvector、扩展、venv）+ 引擎迁移 + 进度参数。
2. **Phase 1**：`analysis_runs` / `analysis_documents`、任务服务、状态机、进度、API、前端进度与 overall/场景展示。
3. **Phase 2**：`analysis_chunks` / `embedding_cache`、7 类切块、Embedding、入库事务、回填脚本。
4. **Phase 3**：调试检索服务/API、真实 pgvector 集成测试、样例验收。
5. **Phase 4**：文档更新、错误处理收尾、演示数据准备。

---

## 11. 本阶段明确不做

- 导演 Agent 核心流程、Agent 工具定义、Agent 编排。
- 项目级合并 overall。
- Celery/Redis、任务取消、自动重试、分布式 Worker。
- Rerank、混合检索、查询改写、对话式检索 UI。
- 帧缩略图、音频片段前端预览。
- Linux 部署适配。
- 修改分析算法原理或输出 schema。

---

## 12. 风险与注意事项

| 风险 | 影响 | 应对 |
|---|---|---|
| pgvector 未安装 / 编译失败 | Phase 2 无法开始 | 按 3.1 构建；失败则改用 `master` 或最新 release；必要时再讨论降级 |
| `postgres` 超级用户权限 | 无法创建扩展 | 由你本地执行 `CREATE EXTENSION vector;` |
| `qwen3.7-text-embedding-flash` API 参数差异 | Embedding 调用失败 | Provider 层封装；`text_type`/`instruct`/base URL 均可配置 |
| 分析耗时长 | 前端等待 | 子进程 + 串行 Worker + 实时进度轮询 |
| 分析结果 partial | 误判为失败 | `engine_status=partial` 仍入库，保留 warnings |
| 多次分析覆盖 | 检索命中旧结果 | run 目录版本化 + `is_active` 唯一索引 |
| 帧块数量多 | Embedding 成本/耗时高 | `EMBED_MAX_FRAME_CHUNKS_PER_RUN=2000`，可配 |
| `api_keys.json` 曾被提交 | 真实 key 可能已进入 Git 历史 | 已加入 `.gitignore` 并停止跟踪；**立即轮换 key**；必要时清理 Git 历史并强推 |
| 多 uvicorn worker 并发 | 同一 media 重复分析 | 唯一索引 + 409；本阶段单 Worker |
| 后端重启 | running 任务卡住 | 启动时标记 running 为 failed，queued 重新入队 |

---

## 13. 关键术语

| 术语 | 含义 |
|---|---|
| overall | 指 `search_index.json`，紧凑检索索引 |
| detail | 指 `analysis_detail.json`，完整证据库 |
| run | 一次针对单个视频的分析任务 |
| active run | 某个 media 当前用于检索的最新成功 run |
| chunk | 从 detail/overall 抽取的语义块，用于 embedding |
| detail_ref | 指向 `analysis_detail.json` 的 JSON Pointer |
| engine_status | 分析引擎执行状态 |
| index_status | 切块/embedding/入库状态 |

---

## 14. 开发完成定义

- 所有 Phase 0～Phase 3 清单项完成。
- 第 9.2 节验收标准全部通过。
- 至少用 2 个真实视频和 1 个 `--demo` 产物完成回归。
- 前端 `npm run type-check`、`npm run build` 通过。
- 后端测试通过；pgvector 集成测试在本地 PostgreSQL 19 上通过。
- 更新 `README.md`、`docs/architecture.md`、`docs/postgresql.md`，说明新流程、新表、pgvector 安装和 API。