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
├── source/          # 原始上传视频
├── analysis/        # 预留：分析 JSON
├── assets/
│   ├── frames/      # 预留：关键帧 / 缩略图
│   └── audio/       # 预留：音频、配乐、TTS
├── editing/         # 预留：故事板 / 剪辑方案 / Timeline 工程
├── renders/         # 预留：最终渲染成片
└── logs/            # 预留：项目级处理日志
```

## 4. 数据模型

`projects` 是项目聚合根，`media_files` 属于项目。项目状态预留：

```text
created → uploaded → analyzing → editing → rendering → completed
                                                   ↘ failed
```

第一版只实际产生 `created` 和 `uploaded`。状态枚举和前端展示已经覆盖全部取值，未来接入 Agent 时不需要改动前端状态映射。

## 5. 后续扩展建议

### 分析任务

新增 `analysis_jobs` 表时，建议保存 `project_id`、`status`、`result_path`、`error` 和时间戳；分析结果写入 `analysis/`。路由只返回任务 ID 和结构化摘要，不让前端读任意路径。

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

- 多用户、登录、权限和项目归属
- 删除、改名校验、批量上传、断点续传
- 视频转码、时长/分辨率/编码探测、缩略图生成
- 任务队列、后台 Worker、WebSocket/SSE 进度
- Alembic 数据库迁移
- 对象存储
- Agent 与任何 AI 模型调用

这些都不应影响当前的目录、API 和状态模型继续演进。