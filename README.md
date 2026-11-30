# StoryForge

StoryForge 是一个 AI 智能自动剪辑系统。本仓库是第一阶段的 **Web 工作台基础骨架**：项目可以创建、视频可以上传并落盘、状态可以在网页中查看，同时为后续的导演 Agent、剪辑 Agent、时间线和渲染执行器预留了清晰的接入位置。

当前版本的目标不是实现自动剪辑，而是把「前端工作台 → FastAPI → 业务服务 → PostgreSQL / 本地文件存储」这条基础闭环打通。

## 已实现

- 深色风格的 Vue 3 项目工作台（首页项目列表、创建项目、项目详情）
- 上传视频并创建项目；也可以在详情页补充素材
- 项目详情中的原始素材预览、项目元信息、处理流程、分析结果占位区、成片预览占位区
- 导演 Agent 需求输入框和启动入口（仅预留，未接入 Agent）
- FastAPI 项目 CRUD 基础接口、视频上传、受控媒体流、健康检查
- SQLAlchemy + PostgreSQL 的 `projects` / `media_files` 两张表
- 每个项目独立的文件目录，统一由后端存储服务管理
- 上传文件类型、文件签名、文件名、大小校验；前端不接触服务器文件系统路径

以下内容 **明确未实现**：导演 Agent、剪辑 Agent、LangGraph、视频分析算法、FFmpeg 剪辑/渲染、复杂时间线、Redis/Celery/MinIO、多用户与权限系统。

## 技术栈

| 层 | 技术 |
| --- | --- |
| 前端 | Vue 3, Vite, TypeScript, Element Plus, Pinia, Axios, Vue Router |
| 后端 | Python 3.11+, FastAPI, Pydantic, SQLAlchemy 2.x |
| 数据库 | PostgreSQL |
| 文件存储 | 本地文件系统（`storage/projects/`） |

## 目录结构

```text
StoryForge/
├── frontend/
│   ├── public/favicon.svg
│   ├── src/
│   │   ├── api/              # Axios 客户端、项目与健康检查接口
│   │   ├── assets/           # 全局样式与设计变量
│   │   ├── components/       # 项目卡片、状态徽标、创建项目弹窗
│   │   ├── layouts/          # 工作台外壳与导航
│   │   ├── router/
│   │   ├── stores/           # Pinia 项目状态
│   │   ├── types/
│   │   ├── utils/
│   │   ├── views/            # 首页、项目详情、404
│   │   ├── App.vue
│   │   └── main.ts
│   ├── .env.example
│   ├── package.json
│   └── vite.config.ts
├── backend/
│   ├── app/
│   │   ├── api/
│   │   │   ├── deps.py       # 服务依赖装配
│   │   │   └── routes/
│   │   │       ├── health.py
│   │   │       └── projects.py
│   │   ├── core/             # 配置与领域异常
│   │   ├── db/               # Engine / Session / 建表
│   │   ├── models/           # SQLAlchemy 模型
│   │   ├── schemas/          # Pydantic 请求/响应
│   │   ├── services/         # 项目、素材业务逻辑
│   │   ├── storage/          # 本地文件存储服务
│   │   └── main.py
│   ├── .env.example
│   └── requirements.txt
├── storage/
│   └── projects/             # 运行时项目数据，已被 .gitignore 忽略
├── docs/
│   ├── architecture.md
│   └── postgresql.md
├── .gitignore
└── README.md
```

## 快速启动

### 0. 前置条件

- Python 3.11+（已在 Python 3.12 验证）
- Node.js 18+（已在 Node 24 验证）
- PostgreSQL 14+
- 系统可执行 `psql`，或使用 pgAdmin 等工具

### 1. 创建 PostgreSQL 数据库

```sql
-- 在 psql 或 pgAdmin 中执行
CREATE ROLE storyforge WITH LOGIN PASSWORD 'replace_with_your_password';
CREATE DATABASE storyforge OWNER storyforge;
```

更完整的数据库初始化说明（包括手动建表 SQL）见 [docs/postgresql.md](docs/postgresql.md)。

### 2. 配置并启动后端

```bash
cd backend

# Windows
python -m venv .venv
.venv\Scripts\activate
# macOS / Linux: python3 -m venv .venv && source .venv/bin/activate

pip install -r requirements.txt
```

复制环境变量模板：

```bash
# Windows PowerShell
Copy-Item .env.example .env
# macOS / Linux / Git Bash
cp .env.example .env
```

编辑 `backend/.env`，至少修改：

```dotenv
DATABASE_URL=postgresql+psycopg2://storyforge:你的密码@127.0.0.1:5432/storyforge
```

如果密码包含 `@`、`:`、`/` 等字符，需要先做 URL 编码。

启动：

```bash
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

- API 文档：<http://127.0.0.1:8000/docs>
- 健康检查：<http://127.0.0.1:8000/api/health>

首次启动且 `AUTO_CREATE_TABLES=true` 时，会自动创建 `projects` 和 `media_files` 表。数据库连接失败时后端会在启动阶段直接报错，请先确认 PostgreSQL 已启动、账号密码与库名正确。

### 3. 配置并启动前端

另开一个终端：

```bash
cd frontend
npm install
npm run dev
```

打开 <http://localhost:5173>。开发服务器会把 `/api` 代理到 `http://127.0.0.1:8000`，因此前端不需要单独配置后端地址。

可选的前端环境变量见 `frontend/.env.example`：

- `VITE_API_BASE_URL`：默认 `/api`。如果前后端分别部署、不使用 Vite 代理，改成完整地址，例如 `http://localhost:8000/api`。

### 4. 验证闭环

1. 首页点击「新建项目」，输入名称并可选择一个本地视频。
2. 创建成功后进入项目详情页，视频通过受控 API 播放。
3. 检查文件系统中出现：

   ```text
   storage/projects/project_<id>/
   ├── source/<你的视频文件>
   ├── analysis/
   ├── assets/frames/
   ├── assets/audio/
   ├── editing/
   ├── renders/
   └── logs/
   ```

4. 刷新首页，可以看到项目、素材数量、体积和上传状态。

## 环境变量

后端所有配置通过 `backend/.env` 或进程环境变量提供，`backend/.env` 不会提交到 Git。

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `DATABASE_URL` | **必填** | SQLAlchemy 连接串，PostgreSQL 示例：`postgresql+psycopg2://user:pass@host:5432/db` |
| `AUTO_CREATE_TABLES` | `true` | 启动时调用 `CREATE TABLE IF NOT EXISTS` 等价逻辑 |
| `STORAGE_ROOT` | `../storage/projects` | 项目根目录。相对路径相对 `backend/` 解析 |
| `MAX_UPLOAD_SIZE_MB` | `2048` | 单个上传文件上限 |
| `ALLOWED_VIDEO_EXTENSIONS` | `.mp4,.mov,.avi,.mkv,.webm,.m4v` | 允许的上传后缀 |
| `CORS_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173` | 逗号分隔的允许来源 |
| `DEBUG` | `false` | 控制日志级别 |

> 真实数据库密码只存在于本地 `.env`，仓库中的 `.env.example` 使用占位符。

## API

基础前缀：`/api`

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/health` | 返回 API、数据库、存储健康状态 |
| `GET` | `/projects` | 项目列表（含素材摘要） |
| `POST` | `/projects` | 创建项目，请求体 `{ "name": "项目名称" }` |
| `GET` | `/projects/{project_id}` | 项目详情（含 `media_files`） |
| `POST` | `/projects/{project_id}/upload` | `multipart/form-data` 上传视频，字段名 `file` |
| `GET` | `/projects/{project_id}/media/{media_id}/content` | 受控读取素材内容，支持 HTTP Range，用于播放器预览 |

示例：

```bash
curl -X POST http://127.0.0.1:8000/api/projects \
  -H "Content-Type: application/json" \
  -d '{"name":"城市夜行的三分半"}'

curl -X POST http://127.0.0.1:8000/api/projects/project_xxxxxxxxxxxx/upload \
  -F "file=@/path/to/video.mp4"
```

错误处理约定：

- `404`：项目或素材不存在；素材文件缺失时访问流接口也会返回 404
- `415`：后缀不被允许，或文件内容与视频容器签名不匹配
- `413`：超过 `MAX_UPLOAD_SIZE_MB`
- `422`：请求参数校验失败（FastAPI / Pydantic）
- `500`：未预期的存储或服务异常（不会向客户端泄漏服务器路径）

## 数据模型

### `projects`

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | `VARCHAR(40)` PK | 形如 `project_ab12cd34ef56` |
| `name` | `VARCHAR(120)` | 项目名称 |
| `status` | `VARCHAR(32)` | `created` / `uploaded` / `analyzing` / `editing` / `rendering` / `completed` / `failed` |
| `created_at` | `TIMESTAMPTZ` | 创建时间 |
| `updated_at` | `TIMESTAMPTZ` | 更新时间，由 ORM 自动刷新 |

### `media_files`

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | `VARCHAR(40)` PK | 形如 `media_ab12cd34ef56` |
| `project_id` | `VARCHAR(40)` FK | 级联删除到 `projects.id` |
| `file_name` | `VARCHAR(255)` | 展示用文件名（已清洗路径与控制字符） |
| `file_path` | `VARCHAR(500)` | 相对项目目录的路径，如 `source/video.mp4`，**不通过 API 暴露** |
| `file_type` | `VARCHAR(32)` | 当前为 `video` |
| `file_size` | `BIGINT` | 字节数 |
| `created_at` | `TIMESTAMPTZ` | 入库时间 |

## 文件存储与安全

- 所有项目文件都位于 `STORAGE_ROOT/{project_id}/` 下，项目创建时即建立 7 个子目录。
- 项目 ID 由后端生成，存储层使用严格正则校验，避免路径穿越。
- 上传文件名只保留 basename，清洗路径分隔符、控制字符和非法字符；重名文件自动追加短随机后缀。
- 除后缀外，会读取文件头做容器签名检查（MP4/MOV/M4V 的 `ftyp`、AVI 的 `RIFF...AVI `、MKV/WebM 的 EBML）。这只是基础校验，不是完整的媒体探测。
- 上传使用 `.part` 临时文件并在成功后原子重命名；超限或失败会清理临时文件。
- 数据库中只保存项目内相对路径；对外 API 只返回 `project_id` / `media_id`，播放时由后端解析并校验真实路径。
- `storage/projects/*`、`.env`、`node_modules/`、`.venv/` 等均已加入 `.gitignore`。

## 为后续 Agent / 执行器预留的位置

- **按 `project_id` 获取上下文**：Agent 调用后端服务读取项目与素材元数据，而不是依赖本地绝对路径。
- **`analysis/`**：分析 JSON 的落盘位置；详情页已有分析结果占位区。
- **`editing/`**：故事板、剪辑方案和未来 Timeline 工程的落盘位置。
- **`renders/`**：渲染成片的落盘位置；前端有「成片预览」占位页。
- **`assets/frames/`、`assets/audio/`**：关键帧、音频等中间资产。
- **`logs/`**：项目级处理日志。
- **服务层扩展**：后续可以新增 `analysis_service`、`agent_service`、`render_service`，复用现有存储服务与项目模型；数据库可以增加任务表，不需要改动现有 API 约定。
- **状态枚举**：已预留分析、剪辑、渲染、完成、失败等状态，但当前 UI 只触发 `created` → `uploaded`。
- **渲染预览**：`GET /projects/{id}/media/{media_id}/content` 的受控流式读取方式可复用于成片预览。

更详细的架构边界见 [docs/architecture.md](docs/architecture.md)。

## 常用命令

```bash
# 后端
cd backend
.venv\Scripts\activate          # Windows
uvicorn app.main:app --reload   # 开发启动

# 前端
cd frontend
npm run dev                     # 开发启动
npm run build                   # 类型检查 + 生产构建
npm run preview                 # 预览生产构建
```

## 常见问题

- **启动后端时报数据库连接错误**：确认 PostgreSQL 服务已启动，库和用户已创建，`DATABASE_URL` 中的密码已做 URL 编码。需要临时不建表可设置 `AUTO_CREATE_TABLES=false`，但业务接口仍需要可用数据库。
- **前端提示无法连接后端**：确认 FastAPI 监听 8000 端口，并在浏览器直接打开 <http://127.0.0.1:8000/api/health>。
- **上传返回 415**：检查后缀和文件内容。文件头签名不匹配时也会返回 415。
- **视频无法播放**：优先使用 MP4（H.264/AAC）或 WebM。浏览器不支持某些 AVI/MKV 编码，但文件仍会正确保存。
- **找不到上传文件**：默认存储位置是仓库根目录的 `storage/projects/{project_id}/source/`；若修改了 `STORAGE_ROOT`，以实际配置为准。