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

## 3. 自动建表（推荐）

```bash
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

首次启动时会创建：

- `projects`
- `media_files`
- 对应索引与外键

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
    created_at  TIMESTAMPTZ  NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS ix_media_files_project_id
    ON media_files (project_id);

COMMIT;
```

说明：

- `updated_at` 由 SQLAlchemy 的 `onupdate` 在通过 ORM 更新时刷新，而不是数据库触发器。直接写 SQL 更新时不会自动改动它。
- `media_files.project_id` 使用级联删除；第一版没有删除项目接口。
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