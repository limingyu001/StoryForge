# 阶段二报告：SQLite 迁移 + 向量矩阵缓存

> 日期：2026-12-23 · 对应方案：`docs/research/packaging-release-plan.md` 阶段二 · 本报告不含任何真实凭据。
> 后续状态注记（文档审查更新）：本报告 SQLite/向量缓存实现仍与当前代码一致。① 第 9 节的 `.env`/默认库路径遗留已由阶段三完成：`Settings` 不再读取 `backend/.env`，`database_url` 默认由 `data_dir` 推导为 `sqlite+pysqlite:///<data_dir>/storyforge.db`；② 文中“608 passed”为阶段二时点数据，未在本轮复跑；文中代码行号为当时位置。

## 1. 结论摘要

| 项目 | 结果 |
| --- | --- |
| 数据库 | 默认改为 SQLite（WAL）、单 worker 进程内单写串行；已移除运行时 `psycopg2-binary`、`pgvector` 依赖；`requirements-lock.txt` 39 行重新生成 |
| 向量存储 | 新增 `EmbeddingBlob`（float32 小端 BLOB，1024 维 = 4096 B）；ORM 读取返回 `list[float]`；缓存/检索层用原始 BLOB 直接构建 NumPy 矩阵 |
| 检索 | NumPy 余弦（float32 逐行点积），过滤掩码逐条对齐旧 SQL（含时间过滤 NULL 排除）；候选 `max(top_k*5, top_k)` → `(run_id, chunk_key)` 去重 → 模态配额 → 按分数降序，顺序与语义不变 |
| 矩阵缓存 | 按 `project_id` 缓存归一化 float32 矩阵；默认 LRU 1 个项目；显式失效钩子 + generation 防并发回写旧矩阵；超过 30,000 chunk 改分批（每批 ≤5,000）计算并归并 top-k |
| 写入并发 | WAL + `busy_timeout=5000` + `isolation_level="IMMEDIATE"` + 整事务重试（先 rollback 再重放整个 operation）；多线程混合写入压测与真实锁冲突测试通过 |
| 测试 | 干净运行环境（无 `psycopg2`/`pgvector`）后端全量 **608 passed，0 skipped**；引擎测试未改，仍为 191 OK / 14 skipped |
| 迁移 | 新增一次性 PG→SQLite 迁移脚本；真实迁移本机 PG 11 张表，行数 + 内容摘要全部一致；top-k 对照 9 项目 210 组全部通过 |

## 2. EmbeddingBlob 与全仓读取用法审计（约束 1）

动手前审计了全部 `.embedding` 读写点：
- `app/services/embedding_service.py:227`：`[float(value) for value in row.embedding]`（迭代为 float）；
- `tests/test_analysis_service.py:198`：`len(chunk.embedding) == 1024`；
- `tests/test_image_analysis.py:370`：`chunk.embedding is not None`（真值判断只用 `is not None`）；
- `app/services/analysis_ingest.py:233` / `embedding_service.py:290`：写入 `list[float]`；
- 未发现 `.embedding` 被直接 JSON 序列化、做真假值条件或列表原地修改。

因此 `EmbeddingBlob`（`app/models/analysis.py`）读取统一返回 `list[float]`（与历史行为一致，JSON 可序列化、`len`/迭代/真值判断均安全）；`embedding_to_bytes` 校验一维、长度 1024、有限数并打包为小端 float32 字节；`embedding_from_bytes` 解包为列表。检索/缓存层不经过 ORM 解码，直接 `SELECT embedding` 取原始 BLOB，用 `np.frombuffer(..., dtype="<f4")` 构矩阵，避免 3 万行 Python float 列表开销。

`AnalysisChunk.embedding`、`EmbeddingCache.embedding` 均改为 `EmbeddingBlob`；`JSONValue` 改为普通 `JSON()`；移除 `pgvector` 与 `JSONB` 导入。

## 3. SQLite 配置、建库与写入重试（约束 2）

- `app/core/config.py`：`database_url` 默认 `sqlite+pysqlite:///<backend/storage/storyforge.db>`（阶段三迁至数据目录）；`vector_backend` 默认 `numpy`；新增 `vector_cache_max_projects=1`、`vector_cache_chunk_threshold=30000`、`vector_cache_batch_size=5000`。
- `app/db/session.py`：`build_sqlite_engine()` 统一构造引擎：`check_same_thread=False`、`timeout=15`；连接事件执行 `journal_mode=WAL`、`synchronous=NORMAL`、`foreign_keys=ON`、`busy_timeout=5000`；DBAPI `isolation_level="IMMEDIATE"` 使纯 SELECT 不开事务、首条 DML 才 `BEGIN IMMEDIATE`，写事务排队等待而非 deferred 升级冲突；非 sqlite URL 直接报错。
- `app/db/session.py:run_write_with_retry`：operation 接收全新 Session 且不得自行 commit；wrapper 统一 commit。遇到 `database is locked` 时**先 `session.rollback()`、关闭会话、指数退避，再重新调用整个 operation（重放整个事务）**；绝不只重试 `commit()`；非锁错误原样抛出并回滚；重试耗尽保留最后一次异常。
- `app/db/init_db.py`：仅 SQLite 分支。`create_all` + 补列（projects/media_files/analysis_runs/director_*）+ 索引：部分唯一索引 `uq_active_run_per_media ON analysis_runs(media_id) WHERE is_active`、`ix_chunks_project_active`、`ix_chunks_media_kind`、`ix_media_files_content_sha256`、`ix_analysis_runs_pipeline_signature`；不建扩展/HNSW；`PRAGMA user_version=1` 记录 schema 版本。`init_db(engine)` 支持传入目标引擎供迁移/测试使用。
- 依赖：`backend/requirements.txt` 移除 `psycopg2-binary`、`pgvector`；`psycopg2-binary` 仅保留在 `backend/requirements-dev.txt`（供一次性迁移脚本）；`backend/requirements-lock.txt` 由干净运行时 venv 重新生成。

## 4. 检索矩阵缓存、失效与分批（约束 3）

新增 `app/services/vector_cache.py` 与重写 `app/services/retrieval_service.py`：

- **缓存内容**：`ProjectMatrix` = `matrix (N,1024) float32` + `ids/media_ids/kinds/starts/ends/run_ids/chunk_keys` 轻量列数组，按 chunk id 升序构建（并列分数按 id 升序稳定决定）；`starts/ends` 以 NaN 表示 SQL NULL。
- **过滤掩码逐条对齐旧 SQL**：
  - `media_id` 真值才过滤；
  - `kinds` 仅保留字符串且非空时 `kind IN (...)`；
  - `start_ms is not None` → `end_ms IS NOT NULL AND end_ms > start_ms`（NaN 被排除）；
  - `end_ms is not None` → `start_ms IS NOT NULL AND start_ms < end_ms`（NaN 被排除）。
- **排序/截断/去重/配额顺序不变**：召回 `limit=max(top_k*5, top_k)` 候选 → 按 `(run_id, chunk_key)` 去重 → 按 `kind` 配额 `ceil(top_k/模态数)` → 不足回填 → 按 `round(clamp(score,-1,1),4)` 降序。返回字段、`_public_metadata` 过滤与 score 语义不变。
- **打分**：`_dot_scores` 对每行做一维 float32 `np.dot`，结果与批大小无关（缓存全量与分批路径逐项一致），并与旧 pgvector float4 内积舍入尽量一致。
- **失效条件**（提交后显式失效，均调用 `invalidate_project(project_id)`）：
  1. `analysis_ingest.ingest_run` 入库事务提交后；
  2. `analysis_service` 收尾（首次分析/复用/重建索引）激活 active run 并提交后；
  3. 素材新增：`media_service.upload_video`、`tts_service`、`recording_service`、`asset_library/importer`（3 处）提交后；
  4. 素材删除：`media_service.delete_media` 提交后；
  5. 素材替换/停用分析：`asset_content_service._deactivate_analysis` 提交后；
  6. 项目删除：`project_service.delete_project` 提交后；
  7. 项目切换：LRU 容量默认 1，访问新项目会淘汰旧项目；应用重启缓存自然清空。
- **并发安全**：`RLock` 保护条目与 generation token `(epoch, per-project gen)`；构建在锁外执行，回写前校验 token，构建期间被失效则丢弃并重算，避免旧矩阵回写；`clear()` 递增全局 epoch。
- **大项目**：活跃已嵌入 chunk 数 > 阈值时不建全量矩阵，按 `id ASC` 分批 SQL（过滤条件下推、`LIMIT batch_size`），每批 float32 点积后与全局 top-limit 归并（分数降序、id 升序），结果与全量缓存路径一致。

## 5. 测试结果

干净测试环境 `build/phase2/runtime-venv`（先仅装 `backend/requirements.txt`，确认 `has_psycopg2=False`、`has_pgvector=False`；再装 `requirements-dev.txt` 运行测试）：

- 后端全量：`pytest backend/tests` → **608 passed**（0 skipped，原 PG 检索跳过用例已改为 SQLite 实测）。
- 新增/改写测试：
  - `tests/test_retrieval_service.py`（8）：SQLite 过滤/排序/元数据、时间过滤 NULL 排除、配额与回填、阈值两侧、分批与全量一致、缓存命中/失效/LRU、构建中失效防陈旧、EmbeddingBlob 往返/校验/JSON、服务路径失效（分析收尾、素材停用、素材删除、项目删除）。
  - `tests/test_sqlite_write_concurrency.py`（3）：
    - 混合写入压测：4 个分析入库线程（各 15 次 × 每批 10 条 BLOB chunk，共 600 chunk）+ 2 个 Agent 线程（各 40 条 message + 40 条 event）+ 2 个状态/缓存写入线程（各 40 条 embedding_cache + project 状态更新），2 个读线程并发查询；结果零异常、零 `database is locked`、行数精确匹配、`PRAGMA integrity_check=ok`、`journal_mode=wal`、`foreign_key_check` 为空、`busy_timeout=5000`。
    - 真实锁冲突：独立 `sqlite3` 连接 `BEGIN IMMEDIATE` 持锁 250ms，目标引擎 `timeout=0.05`/`busy_timeout=50ms`；operation 首次 flush 即触发 `database is locked`，wrapper rollback 后重放，最终成功且仅 1 行；断言 operation 被调用 ≥2 次。
    - 重试耗尽：持锁期间 2 次尝试全部失败并抛出 `OperationalError`，锁释放后确认无任何部分行。
  - `tests/test_sqlite_schema.py`（3）：索引/版本/幂等、部分唯一索引仅允许每素材一个 active run（允许多个 inactive）、非 SQLite URL 拒绝。
  - `tests/test_migrate_pg_to_sqlite.py`（2）：向量文本→float32 BLOB、规范化摘要（字节/列表、JSON 键序、时区归一）稳定。
  - `tests/test_analysis_service.py` 新增 1 项：分析入库+激活收尾后默认矩阵缓存失效。
- 无 PG 启动冒烟：纯运行环境（无 psycopg2/pgvector）设置 SQLite `DATABASE_URL` 后导入 `app.main`、`init_db()` 建库成功（`user_version=1`、`journal_mode=wal`）；TestClient 启动应用，`GET /api/health` 返回 200：`{"status":"ok","database":"ok","storage":"ok",...}`。

## 6. 旧 PostgreSQL 数据迁移与校验

脚本：`backend/scripts/migrate_pg_to_sqlite.py`（开发/迁移工具，仅依赖 dev 中的 `psycopg2-binary`，不进运行时/安装包）。

- 只读事务读取 PG（`SET TRANSACTION READ ONLY`）；按 `Base.metadata.sorted_tables` 外键顺序逐表复制；源表缺失列时按目标元数据交集复制；`vector` 列 `::text` 读出并解析为 float32 BLOB；JSONB→普通 JSON；带时区时间统一转 UTC 无时区后写 SQLite。
- 目标默认必须不存在/为空，`--replace` 才覆盖；单 SQLite 事务写入，失败整体回滚；支持 `--dry-run`（只统计源库行数与摘要）；支持 `--source-url` / `STORYFORGE_PG_URL` / `backend/.env`（SQLAlchemy 的 `postgresql+psycopg2://` 会规范化为 psycopg2 URL，错误信息不回显连接串）。
- 校验：逐表源/目标行数相等 + 按主键排序的规范化行内容 sha256 一致（向量按 float32 字节、JSON 键排序、时间统一 UTC）。
- **实跑结果**（目标 `build/phase2/storyforge-migrated.db`，31.54 MiB，用无 pgvector 的干净环境执行，报告 `build/phase2/migration-report.json`）：

| 表 | 源 | 目标 | 行数/摘要 |
| --- | --- | --- | --- |
| projects | 9 | 9 | match |
| media_files | 113 | 113 | match |
| analysis_runs | 84 | 84 | match |
| analysis_documents | 168 | 168 | match |
| analysis_chunks | 2187 | 2187 | match |
| embedding_cache | 2834 | 2834 | match |
| director_sessions | 8 | 8 | match |
| director_messages | 75 | 75 | match |
| director_artifacts | 20 | 20 | match |
| director_events | 7560 | 7560 | match |
| director_jobs | 47 | 47 | match |

**迁移后 top-k 对照**（`build/phase2/compare_pg_sqlite_retrieval.py` → `topk-comparison-report.json`）：9 个有活跃向量的项目 × 3 个固定查询向量（1 个确定性随机 + 2 个已有 chunk 向量）× 过滤组合（无过滤、kinds、时间窗、media）× top_k(5, 8) = 210 组。

- 205 组完全一致；
- 4 组仅在**分数相同（相同 embedding）**的条目间顺序不同（旧 PG 对并列无确定顺序；新实现按 chunk id 升序稳定打破并列）；
- 1 组为第四位小数舍入边界：旧 PG 0.7902 vs 新 0.7901（实际差值 ≤ 1e-4，行身份与顺序一致，来自 float4 余弦累计舍入）；
- 所有组的过滤候选集合、分数序列（容差内）、去重与配额结果一致；最大绝对分数差 `9.9999999999989e-05`；`failed=0`。

## 7. 哈希清单（`build/phase2/MANIFEST.sha256`）

| 文件 | sha256 |
| --- | --- |
| `build/phase2/storyforge-migrated.db` | `7205b1fa6738cd63322e5cddf63c138d5c16e4af434030c36f9113e84aa6e6f5` |
| `build/phase2/migration-report.json` | `8a601fd21d3b0fa035a1ebbde30e8055b3a9aaecddf8f6ab3314493bc328c7ae` |
| `build/phase2/topk-comparison-report.json` | `6fbcc512a7936b0a1acb82b2bac0bbc7d520db82cc6a5864d80fac9925e61c0b` |
| `build/phase2/compare_pg_sqlite_retrieval.py` | `9d1ffa6b251e72222ec9a676fa99a9a382164e4901be2435889da92b82bd1aa3` |
| `backend/requirements-lock.txt` | `8da4e4ce6c881df436f66eb32005755f2dd48eddff3d3b9baa78eccd5a4e23c3` |

（`build/` 已被 `.gitignore` 忽略；同目录另含 `sha256_manifest.json`。）

## 8. 改动文件

- `backend/app/models/analysis.py`：`EmbeddingBlob`、向量转换函数、去 pgvector/JSONB。
- `backend/app/core/config.py`：SQLite 默认 `database_url`、`vector_backend="numpy"`、缓存/阈值/批大小配置。
- `backend/app/db/session.py`：`build_sqlite_engine`（WAL/PRAGMA/IMMEDIATE）、`run_write_with_retry`（回滚+整事务重放）。
- `backend/app/db/init_db.py`：SQLite 建库/补列/索引/部分唯一索引/`user_version`，支持目标引擎。
- `backend/app/services/vector_cache.py`（新增）：按项目矩阵缓存、LRU、generation 防陈旧、失效入口。
- `backend/app/services/retrieval_service.py`：NumPy 余弦检索、掩码过滤、分批计算、保持去重/配额/返回结构。
- `backend/app/services/analysis_ingest.py`、`analysis_service.py`、`asset_content_service.py`、`media_service.py`、`project_service.py`、`tts_service.py`、`recording_service.py`、`asset_library/importer.py`：提交后缓存失效钩子。
- `backend/scripts/migrate_pg_to_sqlite.py`（新增）：一次性 PG→SQLite 迁移与校验。
- `backend/requirements.txt`、`backend/requirements-dev.txt`、`backend/requirements-lock.txt`。
- `backend/tests/test_retrieval_service.py`（重写为 SQLite 实测并扩展）、`test_sqlite_write_concurrency.py`（新增）、`test_sqlite_schema.py`（新增）、`test_migrate_pg_to_sqlite.py`（新增）、`test_analysis_service.py`（新增失效用例）。
- 本报告。

## 9. 遗留与下一阶段接口

- ~~`backend/.env` 仍保留旧 PostgreSQL `DATABASE_URL`……~~ **已由阶段三解决**：`Settings` 不再读取 `backend/.env`；`database_url` 默认由数据目录推导为 `sqlite+pysqlite:///<data_dir>/storyforge.db`（Windows 默认 `%LOCALAPPDATA%\\StoryForge\\storyforge.db`）。
- `psycopg2-binary` 仅 dev/迁移使用；若不再需要旧 PG 数据，可从 `requirements-dev.txt` 删除。
- 旧 PG 开发库未被修改（只读事务）；是否用迁移后的 SQLite 替换开发数据由阶段三数据导入流程处理。
