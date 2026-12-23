> **归档状态：已失效（归档日期 2026-12-23）**
> 失效原因：StoryForge 数据库已从 PostgreSQL + pgvector 迁移为 SQLite（WAL）+ 应用层 NumPy 余弦检索；`backend/app/db/session.py` 只接受 SQLite URL，向量以 1024×float32 BLOB 存储，`init_db.py` 不再创建扩展或 HNSW 索引。本文的 PostgreSQL 安装、pgvector 扩展、角色/库创建与 DDL 均不再适用，仅作历史部署记录保留。
> 当前文档：`docs/表说明.md`、`docs/architecture.md`；旧数据迁移脚本：`backend/scripts/migrate_pg_to_sqlite.py`、`backend/scripts/import_legacy_data.py`。

# PostgreSQL 初始化

StoryForge 第一版使用 PostgreSQL 和 SQLAlchemy。`backend/app/db/init_db.py` 会在启动时执行 `Base.metadata.create_all()`，因此通常只需要准备好数据库和账号。

## 1. 创建角色和数据库

使用有建库权限的账号（例如 `postgres`）登录：

```bash
psql -U postgres -h 127.0.0.1
```

在 psql 中执行：

```sql
CREATE ROLE storyforge
  WITH LOGIN
  PASSWORD 'replace_with_your_password';

CREATE DATABASE storyforge
  OWNER storyforge
  ENCODING 'UTF8';
```

退出：

```text
\q
```

> 密码请使用本地随机值，并只写入 `backend/.env`。不要提交到仓库。
> 如果环境中已经有可用的用户和数据库，可以跳过此步。

## 2. 配置连接串

复制模板：

```bash
cd backend
cp .env.example .env          # Git Bash / macOS / Linux
Copy-Item .env.example .env   # Windows PowerShell
```

编辑 `backend/.env`：

```dotenv
DATABASE_URL=postgresql+psycopg2://storyforge:replace_with_your_password@127.0.0.1:5432/storyforge
AUTO_CREATE_TABLES=true
```

密码中如果包含 `@`、`:`、`/`、`#` 等 URL 保留字符，需要 percent-encode。例如密码 `p@ss` 写成 `p%40ss`。

## 2.5 安装 pgvector 扩展（必须）

分析块检索依赖 PostgreSQL 的 `vector` 扩展。PostgreSQL 19 默认不带 pgvector，需要单独编译安装：

- Windows 下建议打开 **“x64 Native Tools Command Prompt for VS”**（管理员），不要在 PowerShell 里直接执行 `call`。
- 编译 pgvector `v0.8.7`（若 tag 不存在或编译失败，改用 `master`）：

```bat
set "PGROOT=D:\Program Files\PostgreSQL\19"
cd /d D:\
git clone --branch v0.8.7 https://github.com/pgvector/pgvector.git pgvector
cd pgvector
nmake /F Makefile.win
nmake /F Makefile.win install
```

- 由 `postgres` 超级用户一次性创建扩展：

```bat
"D:\Program Files\PostgreSQL\19\bin\psql.exe" -U postgres -d storyforge -c "CREATE EXTENSION vector;"
"D:\Program Files\PostgreSQL\19\bin\psql.exe" -U postgres -d storyforge -c "SELECT extversion FROM pg_extension WHERE extname='vector';"
```

- 验证普通角色能使用 `vector` 类型：

```bat
"D:\Program Files\PostgreSQL\19\bin\psql.exe" -U storyforge -d storyforge -c "CREATE TEMP TABLE _vtest(e vector(3)); DROP TABLE _vtest;"
```

后端启动时会检查扩展；扩展不可用时 `init_db` 会给出明确错误。

## 3. 自动建表（推荐）

```bash
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

首次启动时会创建：

- `projects`（含 `orientation`、`agent_mode`）
- `media_files`（视频/音频/图片，含 `content_sha256`）
- `analysis_runs`
- `analysis_documents`
- `analysis_chunks`
- `embedding_cache`
- `director_sessions`
- `director_messages`
- `director_artifacts`
- `director_events`
- `director_jobs`
- 对应索引、外键、pgvector 扩展与 HNSW 索引

验证：

```bash
psql -U storyforge -d storyforge -h 127.0.0.1 -c "\dt"
psql -U storyforge -d storyforge -h 127.0.0.1 -c "\d media_files"
```

如果启动日志没有数据库错误、`GET /api/health` 返回 `"database": "ok"`，说明连接与建表成功。

## 4. 手动建表（可选）

如果希望由 DBA 预建表，或把 `AUTO_CREATE_TABLES=false`，可执行以下 DDL：

```sql
BEGIN;

CREATE TABLE IF NOT EXISTS projects (
    id          VARCHAR(40)  PRIMARY KEY,
    name        VARCHAR(120) NOT NULL,
    status      VARCHAR(32)  NOT NULL DEFAULT 'created',
    orientation VARCHAR(16)  NOT NULL DEFAULT 'landscape',
    agent_mode  VARCHAR(16),
    created_at  TIMESTAMPTZ  NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ  NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS ix_projects_status
    ON projects (status);

CREATE TABLE IF NOT EXISTS media_files (
    id          VARCHAR(40)  PRIMARY KEY,
    project_id  VARCHAR(40)  NOT NULL
        REFERENCES projects (id) ON DELETE CASCADE,
    file_name   VARCHAR(255) NOT NULL,
    file_path   VARCHAR(500) NOT NULL,
    file_type   VARCHAR(32)  NOT NULL DEFAULT 'video',
    file_size   BIGINT       NOT NULL,
    content_sha256 CHAR(64),
    created_at  TIMESTAMPTZ  NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS ix_media_files_project_id
    ON media_files (project_id);
CREATE INDEX IF NOT EXISTS ix_media_files_content_sha256
    ON media_files (content_sha256);

-- pgvector 扩展（由 postgres 超级用户预先执行；普通角色可跳过）
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS analysis_runs (
    id              VARCHAR(40)  PRIMARY KEY,
    project_id      VARCHAR(40)  NOT NULL REFERENCES projects (id) ON DELETE CASCADE,
    media_id        VARCHAR(40)  NOT NULL REFERENCES media_files (id) ON DELETE CASCADE,
    engine_status   VARCHAR(20)  NOT NULL DEFAULT 'queued',
    index_status    VARCHAR(20)  NOT NULL DEFAULT 'pending',
    stage           VARCHAR(40),
    progress        SMALLINT     NOT NULL DEFAULT 0,
    message         TEXT,
    work_dir        VARCHAR(500),
    detail_path     VARCHAR(500),
    index_path      VARCHAR(500),
    detail_sha256   CHAR(64),
    index_sha256    CHAR(64),
    duration_ms     INTEGER,
    has_audio       BOOLEAN,
    warnings        JSONB        NOT NULL DEFAULT '[]',
    error           TEXT,
    is_active       BOOLEAN      NOT NULL DEFAULT FALSE,
    pipeline_signature VARCHAR(64),
    reused_from_run_id VARCHAR(40),
    reuse_allowed   BOOLEAN      NOT NULL DEFAULT TRUE,
    started_at      TIMESTAMPTZ,
    finished_at     TIMESTAMPTZ,
    created_at      TIMESTAMPTZ  NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ  NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS ix_analysis_runs_project_id ON analysis_runs (project_id);
CREATE INDEX IF NOT EXISTS ix_analysis_runs_media_id ON analysis_runs (media_id);
CREATE INDEX IF NOT EXISTS ix_analysis_runs_engine_status ON analysis_runs (engine_status);
CREATE INDEX IF NOT EXISTS ix_analysis_runs_is_active ON analysis_runs (is_active);
CREATE INDEX IF NOT EXISTS ix_analysis_runs_pipeline_signature
    ON analysis_runs (pipeline_signature);

-- 每个视频只允许一个 active run
CREATE UNIQUE INDEX IF NOT EXISTS uq_active_run_per_media
    ON analysis_runs (media_id) WHERE is_active;

CREATE TABLE IF NOT EXISTS analysis_documents (
    id              BIGSERIAL    PRIMARY KEY,
    run_id          VARCHAR(40)  NOT NULL REFERENCES analysis_runs (id) ON DELETE CASCADE,
    kind            VARCHAR(16)  NOT NULL,
    schema_version  VARCHAR(16),
    file_path       VARCHAR(500),
    sha256          CHAR(64),
    payload         JSONB        NOT NULL,
    created_at      TIMESTAMPTZ  NOT NULL DEFAULT now(),
    CONSTRAINT uq_document_run_kind UNIQUE (run_id, kind)
);

CREATE TABLE IF NOT EXISTS analysis_chunks (
    id              BIGSERIAL    PRIMARY KEY,
    run_id          VARCHAR(40)  NOT NULL REFERENCES analysis_runs (id) ON DELETE CASCADE,
    project_id      VARCHAR(40)  NOT NULL,
    media_id        VARCHAR(40)  NOT NULL,
    chunk_key       VARCHAR(120) NOT NULL,
    kind            VARCHAR(20)  NOT NULL,
    ref             VARCHAR(200) NOT NULL,
    entity_id       VARCHAR(40),
    scene_id        VARCHAR(40),
    start_ms        INTEGER,
    end_ms          INTEGER,
    text            TEXT         NOT NULL,
    text_sha256     CHAR(64)     NOT NULL,
    metadata        JSONB        NOT NULL DEFAULT '{}',
    embedding       vector(1024),
    embedding_model VARCHAR(80),
    embedding_dim   INTEGER,
    is_active       BOOLEAN      NOT NULL DEFAULT TRUE,
    created_at      TIMESTAMPTZ  NOT NULL DEFAULT now(),
    CONSTRAINT uq_chunk_run_key UNIQUE (run_id, chunk_key)
);

CREATE INDEX IF NOT EXISTS ix_chunks_project_active
    ON analysis_chunks (project_id, is_active);
CREATE INDEX IF NOT EXISTS ix_chunks_media_kind
    ON analysis_chunks (media_id, kind);
CREATE INDEX IF NOT EXISTS ix_chunks_embedding
    ON analysis_chunks USING hnsw (embedding vector_cosine_ops) WHERE is_active;

CREATE TABLE IF NOT EXISTS embedding_cache (
    text_sha256     CHAR(64)     NOT NULL,
    model           VARCHAR(80)  NOT NULL,
    dim             INTEGER      NOT NULL,
    embedding       vector(1024) NOT NULL,
    created_at      TIMESTAMPTZ  NOT NULL DEFAULT now(),
    PRIMARY KEY (text_sha256, model, dim)
);

-- Agent 会话 / 消息 / 产物 / 事件 / turn
CREATE TABLE IF NOT EXISTS director_sessions (
    id                    VARCHAR(40) PRIMARY KEY,
    project_id            VARCHAR(40) NOT NULL,
    plan_job_id           VARCHAR(64),
    status                VARCHAR(32) NOT NULL DEFAULT 'active',
    active_plan_revision  INTEGER     NOT NULL DEFAULT 0,
    session_state_json    TEXT        NOT NULL DEFAULT '{}',
    active_draft_id       VARCHAR(64),
    current_turn_id       VARCHAR(64),
    created_at            TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at            TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_director_sessions_project_id ON director_sessions (project_id);
CREATE INDEX IF NOT EXISTS ix_director_sessions_status ON director_sessions (status);

CREATE TABLE IF NOT EXISTS director_messages (
    id                  VARCHAR(40) PRIMARY KEY,
    session_id          VARCHAR(40) NOT NULL,
    role                VARCHAR(16) NOT NULL,
    text                TEXT        NOT NULL DEFAULT '',
    structured_json     TEXT        NOT NULL DEFAULT '{}',
    artifact_ids_json   TEXT        NOT NULL DEFAULT '[]',
    client_message_id   VARCHAR(64),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_director_messages_session_id ON director_messages (session_id);
CREATE INDEX IF NOT EXISTS ix_director_messages_client ON director_messages (session_id, client_message_id);

CREATE TABLE IF NOT EXISTS director_artifacts (
    id                      VARCHAR(40) PRIMARY KEY,
    session_id              VARCHAR(40) NOT NULL,
    project_id              VARCHAR(40) NOT NULL,
    kind                    VARCHAR(32) NOT NULL,
    status                  VARCHAR(24) NOT NULL DEFAULT 'draft',
    base_plan_revision      INTEGER     NOT NULL DEFAULT 0,
    base_editing_revision   INTEGER     NOT NULL DEFAULT 0,
    base_sequence_revision  INTEGER,
    payload_json            TEXT        NOT NULL DEFAULT '{}',
    report_json             TEXT,
    human_summary           VARCHAR(512) NOT NULL DEFAULT '',
    created_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
    applied_at              TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS ix_director_artifacts_session_id ON director_artifacts (session_id);
CREATE INDEX IF NOT EXISTS ix_director_artifacts_project_id ON director_artifacts (project_id);
CREATE INDEX IF NOT EXISTS ix_director_artifacts_kind ON director_artifacts (kind);
CREATE INDEX IF NOT EXISTS ix_director_artifacts_status ON director_artifacts (status);

CREATE TABLE IF NOT EXISTS director_events (
    id              BIGSERIAL   PRIMARY KEY,
    job_id          VARCHAR(64) NOT NULL,
    seq             INTEGER     NOT NULL,
    from_state      VARCHAR(32) NOT NULL DEFAULT '',
    to_state        VARCHAR(32) NOT NULL DEFAULT '',
    event           VARCHAR(64) NOT NULL,
    payload_json    TEXT        NOT NULL DEFAULT '{}',
    at              TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_director_events_job_id ON director_events (job_id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_director_events_job_seq ON director_events (job_id, seq);

CREATE TABLE IF NOT EXISTS director_jobs (
    id               VARCHAR(40) PRIMARY KEY,
    project_id       VARCHAR(40) NOT NULL,
    session_id       VARCHAR(40),
    status           VARCHAR(24) NOT NULL DEFAULT 'queued',
    stage            VARCHAR(32),
    draft_id         VARCHAR(64),
    input_hash       VARCHAR(64) NOT NULL DEFAULT '',
    input_json       TEXT        NOT NULL DEFAULT '{}',
    brief_json       TEXT        NOT NULL DEFAULT '{}',
    plan_json        TEXT,
    result_json      TEXT,
    degraded         BOOLEAN     NOT NULL DEFAULT false,
    error_code       VARCHAR(64),
    error_message    TEXT,
    attempts         INTEGER     NOT NULL DEFAULT 0,
    repair_count     INTEGER     NOT NULL DEFAULT 0,
    revision_count   INTEGER     NOT NULL DEFAULT 0,
    cancel_requested BOOLEAN     NOT NULL DEFAULT false,
    cost_usd         DOUBLE PRECISION NOT NULL DEFAULT 0,
    tokens_in        INTEGER     NOT NULL DEFAULT 0,
    tokens_out       INTEGER     NOT NULL DEFAULT 0,
    model            VARCHAR(80) NOT NULL DEFAULT '',
    prompt_version   VARCHAR(32) NOT NULL DEFAULT '',
    started_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at      TIMESTAMPTZ,
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_director_jobs_project_id ON director_jobs (project_id);
CREATE INDEX IF NOT EXISTS ix_director_jobs_session_id ON director_jobs (session_id);
CREATE INDEX IF NOT EXISTS ix_director_jobs_status ON director_jobs (status);

COMMIT;
```

> `director_*` 表由 `backend/app/agent/models.py` 定义，没有数据库外键；`init_db` 的 `_ensure_director_columns()` 会为旧库补列（`backend/app/db/init_db.py:175`）。

说明：

- `updated_at` 由 SQLAlchemy 的 `onupdate` 在通过 ORM 更新时刷新，而不是数据库触发器。直接写 SQL 更新时不会自动改动它。
- `media_files.project_id` 使用级联删除；项目删除接口会显式删除分析文档/块/run、媒体行和项目行，再清理项目目录（`backend/app/services/project_service.py:49`、`backend/app/api/routes/projects.py:78`）。
- 当前不包含 Alembic 迁移。后续开始演进表结构时建议引入迁移工具，而不是继续依赖 `create_all`。

## 5. 重置开发数据库（仅在本地数据可丢弃时）

```sql
DROP DATABASE storyforge;
DROP ROLE storyforge;

CREATE ROLE storyforge WITH LOGIN PASSWORD 'replace_with_your_password';
CREATE DATABASE storyforge OWNER storyforge;
```

项目文件不会因数据库删除而自动删除。如需清理，也请手动删除 `storage/projects/project_*` 中不再需要的目录。

## 常见问题

### `psql: command not found` / `psql 不是内部或外部命令`

Windows 安装 PostgreSQL 时通常没有自动加入 PATH。可以：

- 使用完整路径，例如 `"C:\Program Files\PostgreSQL\16\bin\psql.exe"`；
- 或把 `C:\Program Files\PostgreSQL\<版本>\bin` 加入 PATH；
- 也可以使用 pgAdmin 的 Query Tool 执行上述 SQL。

### `password authentication failed`

核对 `.env` 中的用户名、密码和数据库名；修改后重启 uvicorn。角色 `storyforge` 需要 `LOGIN` 权限。

### 中文乱码 / 编码问题

确保数据库使用 UTF8（建库时 `ENCODING 'UTF8'`），项目名称和中文素材文件名均使用 Unicode 存储。