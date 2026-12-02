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
├── editing/         # 预留：故事板 / 剪辑方案 / Timeline 工程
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

当前实际产生 `created`、`uploaded`、`analyzing`、`analyzed`；分析失败时项目回到 `uploaded`，已有 active run 时保持 `analyzed`。`editing`、`rendering`、`completed` 留给后续 Agent 与渲染阶段。

分析任务自身状态：

```text
engine_status: queued → running → succeeded / partial / failed / canceled
index_status:  pending → indexing → ready / failed
```

`partial` 仍会入库并设为 active，同时保留 warnings；`index_status=failed` 表示引擎成功但切块/向量化失败，可只重跑 reindex。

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

### Timeline 工程

`editing/` 已预留。建议使用 JSON 文档保存剪辑方案，并在数据库只保存路径/版本/状态。当前没有时间线编辑器，只有项目详情里的流程与占位区域。

### 渲染任务

`renders/` 已预留。渲染任务应保存到独立任务表；输出成片作为新的 `media_files` 记录或专门产物表，通过受控流接口预览。第一版没有 FFmpeg、Celery、Redis 或对象存储。

### 存储抽象

所有路径与读写都集中在 `LocalStorageService`。如果未来迁移到 MinIO/S3，建议在服务层依赖一个稳定的存储接口，并保持 API 仍然只以项目/素材 ID 为标识。不要先引入抽象层，等第二个实现出现时再抽取。

## 6. 当前不包含

- 导演 Agent 核心流程、Agent 工具定义与编排
- 项目级合并 overall
- Celery/Redis、任务取消、自动重试、分布式 Worker
- Rerank、混合检索、查询改写、对话式检索 UI
- 帧缩略图、音频片段前端预览
- 多用户、登录、权限和项目归属
- 删除、改名校验、批量上传、断点续传
- Alembic 数据库迁移、对象存储、Linux 部署适配

这些都不应影响当前的目录、API 和状态模型继续演进。