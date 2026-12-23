# 阶段三报告：数据目录解耦 + 前端静态托管 + 首次启动流程

> 日期：2026-12-23 · 对应方案：`docs/research/packaging-release-plan.md` 阶段三 · 本报告不含任何真实密钥。
> 后续状态注记（文档审查更新）：① 第 9 节“本阶段未加鉴权/打包布局待阶段四接入”已由阶段四完成：`api_token_guard` 在设置 `STORYFORGE_API_TOKEN` 时保护 `/api/*`，Electron 壳注入 `STORYFORGE_DATA_DIR`、`ANALYSIS_PYTHON`、`FFMPEG_BIN` 等路径；② 备份/恢复 UI 目前仍未实现（`data_dir/backups` 仅创建目录）；③ 文中测试通过数（618 / 346）与实机结果均为阶段三时点数据，未在本轮复跑。

## 1. 结论摘要

| 项目 | 结果 |
| --- | --- |
| 数据目录 | `STORYFORGE_DATA_DIR` > `%APPDATA%\\StoryForge\\app-config.json` 的 `data_dir` > 默认 `%LOCALAPPDATA%\\StoryForge`；程序目录只读，所有可写路径由 `data_dir` 派生 |
| 记住选择 | 设置页数据目录接口校验“绝对路径、可写、不是/不在程序目录、不是文件”，写入 app-config 并返回重启生效；实测重启后切换生效 |
| 旧环境隔离 | 不再读取 `backend/.env`；新数据目录首启写 schema v2 默认模型模板（六用途预置 DashScope/MiMo base_url 与模型、Key 全空），不迁移开发机 Key；旧数据只通过显式导入脚本处理 |
| 静态托管 | 中间件实现同源静态托管与 SPA fallback；`index.html`（含深链回退）`Cache-Control: no-cache, no-store, must-revalidate`，带哈希 `/assets/*` 为 `public, max-age=31536000, immutable`；未知 `/api` 仍 404、错误方法仍 405 |
| 桌面入口 | 新增 `backend/desktop_entry.py`：127.0.0.1 单 worker、轮转日志 `data_dir/logs/backend.log`、faulthandler/异常崩溃文件、启动自检 |
| 无 Key 体验 | 默认模板初始化后应用可启动、本地功能可用；AI 能力返回可读 503/502 引导；前端首页/设置页顶部横幅、能力-用途说明、错误可读化、数据目录设置区块 |
| 跨端路径 | `project.json` 读写边界规范化相对路径为 `/`、拒绝绝对路径/上级目录；`EditingDocument` 结构未改 |
| 测试 | 后端全量 **618 passed**（新增 10 项阶段三测试）；前端 **42 文件 346 tests passed**；`npm run build` 成功 |

## 2. 数据目录与首启初始化

- 新增 `app/core/paths.py`：
  - `default_app_config_path()`：Windows `%APPDATA%\\StoryForge\\app-config.json`（`STORYFORGE_APP_CONFIG` 测试覆盖）；读写采用原子替换并保留其他字段（窗口偏好等）。
  - `default_data_dir()`：Windows `%LOCALAPPDATA%\\StoryForge`（其他平台回退对应配置/数据目录）。
  - `resolve_data_dir()` 优先级：`STORYFORGE_DATA_DIR`（必须绝对路径）→ app-config `data_dir` → 默认值。
  - `validate_data_dir_candidate(raw, app_home=...)`：非空、无 NUL、绝对路径、不能等于或位于 `app_home` 内、不能是现存文件；对已存在目录或最近已存在父目录做临时写探针验证可写（校验本身不创建目标目录）。
- `app/core/config.py`：
  - `SettingsConfigDict` 移除 `env_file`，桌面运行不再读取 `backend/.env`。
  - 新增 `app_home`、`data_dir`、`log_dir`、`crash_dir`、`backups_dir`、`frontend_dist_dir`；`model_validator` 在字段未显式覆盖时由 `data_dir` 派生 `storage_root=projects`、`asset_library`、`asset_library_cache`、`model_settings.json`、SQLite `storyforge.db`、`logs/crash/backups`；显式环境变量（`STORAGE_ROOT`、`DATABASE_URL` 等，测试仍使用）保持优先级。
- 新增 `app/core/data_layout.py`：启动创建数据目录布局；首次从只读模板（`app_home/assets/asset_library` 或 `app_home/storage/asset_library`）复制素材库种子，已有用户数据不覆盖。
- 新增 `app/core/startup_check.py`：检查 data_dir、model_settings、frontend_dist、analysis_engine/config、ffmpeg/ffprobe/resvg、CED、VAD 并记录 `[OK]/[WARN]`，缺失不阻塞本地功能。
- 数据目录 API（`app/api/routes/system.py`，挂在 `/api/system/data-dir`，阶段四 token 中间件按 `/api` 统一覆盖）：
  - `GET`：当前目录、默认目录、已记住配置、pending、source（env/config/default）、env_override、restart_required、app_home、app_config_file、message。
  - `PUT`：校验失败返回 422 与明确原因；成功后仅原子写入 app-config，返回“已保存，重启后生效；不会自动迁移现有数据”；不改变当前进程使用的目录。
- 新增 `backend/desktop_entry.py`：固定监听 `127.0.0.1`、`STORYFORGE_PORT`（默认 17860）、单 worker；配置 `RotatingFileHandler`（10 MB×5）+ stderr 日志、`faulthandler` 与 `sys.excepthook` 崩溃文件。

## 3. 旧 `.env` 与开发数据处理

- `ensure_model_gateway` 不再自动调用 legacy 迁移：缺少 `model_settings.json` 时写入 `build_default_settings()`（schema v2，六用途 provider/model/base_url 默认值，API Key 全空，`legacy_migrated_at=null`、`legacy_sources=[]`，`asset_library` 空）；旧 `migrate_legacy_model_settings` 函数保留给显式导入与既有测试使用。
- 新增 `backend/scripts/import_legacy_data.py`：仅在用户显式运行时复制旧 `storage/projects`、`storage/asset_library`、`storage/model_settings.json`，支持 `--dry-run`、`--replace`、可选 `--pg-url` 调用阶段二 PG→SQLite 迁移；默认拒绝覆盖非空目录、拒绝目标位于程序目录；启动时绝不自动导入或读取旧 Key。
- 现有开发 `storage/` 与旧 PostgreSQL 未被修改。

## 4. 静态托管与 SPA fallback

- `app/main.py` 使用 HTTP 中间件（非 catch-all 路由）在路由前处理非 `/api`、`/docs`、`/redoc`、`/openapi.json` 的 GET/HEAD：
  - 命中 `frontend_dist_dir` 内真实文件则返回；路径越界（`..` 等）返回 JSON 404；
  - 其余路径回退 `index.html`（200），并带 `Cache-Control: no-cache, no-store, must-revalidate`、`Pragma: no-cache`、`Expires: 0`；
  - `/assets/*` 或带内容哈希文件名返回 `Cache-Control: public, max-age=31536000, immutable`；其他非哈希静态文件 `no-cache`；
  - 未知 `/api` 路径保持 FastAPI 原生 404（POST 等也 404，不再因 catch-all 变 405），已存在 API 的错误方法保持 405；`/docs` 正常。
- 前端保持相对 `/api`，同源访问无跨源污染；未加宽 CORS。

## 5. 无 Key 首启体验（前端）

- 新增 `ModelKeyNotice.vue`：首页与设置页顶部在六个用途全部未配置 Key 时显示不阻塞横幅「尚未配置模型 API Key，AI 功能不可用；本地剪辑与导出可正常使用 → 去设置」；设置页页首另有能力-用途说明（导演/剪辑 Agent → 导演、剪辑；视频/图片分析 → 视觉 + ASR；语义检索 → 向量；配音 → TTS）。
- 新增 `utils/modelErrors.ts` 并接入 `api/client.ts` 的 `extractErrorMessage`：`MODEL_NOT_CONFIGURED`/503 模型错误转为“模型服务尚未配置…请前往「设置 → 模型服务」填写 API Key 后重试；本地剪辑与导出仍可正常使用”；`向量化服务不可用`/502 向量错误转为 embedding 配置引导；已包含“设置 → 模型服务”的原文保持；其他错误文案不变。
- 新增 `api/system.ts` 数据目录接口与 `DataDirectorySection.vue` 设置区块：展示当前目录、来源、默认目录、app-config 路径、env 覆盖提示；输入新绝对路径保存，显示后端 422 校验错误与重启生效提示。
- 模型默认模板已预置 `base_url`/模型，设置页无需再手填地址，通常只需填 Key；测试连接入口保留。

## 6. 跨端项目路径规范

- 新增 `app/editing/paths.py`：`normalize_relative_path` 将反斜杠统一为 `/`、去除 `./` 与重复斜杠，拒绝盘符/UNC/以 `/` 开头绝对路径与 `..`；`normalize_document_paths` 仅规范化 `AssetSource.relative_path` 与 `EditingFont.relative_path`。
- `EditingStore._read_one` 与 `write` 接入规范化；`EditingDocument` 字段/结构未变；写出的 `project.json` 断言无反斜杠、无 `C:` 绝对路径。

## 7. 测试与实机验证

- 后端全量（干净运行环境 `build/phase2/runtime-venv`，无 pgvector）：`pytest backend/tests` → **618 passed**；新增 `tests/test_stage3_backend.py` 10 项覆盖：数据目录解析优先级、路径校验规则、Settings 派生、布局与种子只复制一次、默认模型模板与不迁移旧 Key、数据目录 API GET/PUT（相对路径/程序目录/程序目录内/文件被拒，合法路径写入 app-config、restart_required）、静态托管与缓存头/SPA 深链/API 404/越界、`project.json` 路径规范化、旧数据导入脚本、启动自检与端口解析；`tests/conftest.py` 增加 `STORYFORGE_DATA_DIR`/`STORYFORGE_APP_CONFIG` 临时隔离。
- 前端：`npm test -- --run` → **42 files / 346 tests passed**（新增 `utils/__tests__/modelErrors.test.ts`）；`npm run build`（vue-tsc + vite build）成功。
- 实机冒烟（`desktop_entry.py` + 全新临时数据目录 + 无 `.env` 读取 + 无 PostgreSQL）：
  - `GET /api/health` 200 `status=ok, database=ok, storage=ok`；
  - `GET /` 与深链 `GET /projects/abc/settings` 200、`Cache-Control: no-store, must-revalidate, no-cache`；
  - 哈希资源 `/assets/index-*.js` 200、`Cache-Control: public, max-age=31536000, immutable`；
  - 未知 API GET/POST 均 404，`/docs` 200；
  - 首启自动生成默认 `model_settings.json`：六用途 `api_key_set=false`，base_url 依次为 DashScope 兼容地址 / MiMo 地址 / DashScope 原生 embedding 地址；`legacy_migrated_at=null`；数据目录自动包含 `projects/asset_library/asset_library_cache/logs/crash/backups`、`storyforge.db`、日志 3.1 KB、素材库种子 8 个文件；
  - 创建项目成功（status=created）；无 Key 调用测试连接返回 `MODEL_NOT_CONFIGURED` 可读文案；
  - 数据目录“记住并重启生效”实测：首启读取 app-config 的 data-a，PUT 保存 data-b 返回 restart_required=true，重启后当前目录变为 data-b。

## 8. 改动文件（阶段三）

- 后端：`backend/app/core/paths.py`（新）、`data_layout.py`（新）、`startup_check.py`（新）、`config.py`、`model_gateway_runtime.py`、`backend/app/api/routes/system.py`（新）、`backend/app/main.py`、`backend/desktop_entry.py`（新）、`backend/model_gateway/legacy_migrate.py`、`backend/model_gateway/__init__.py`、`backend/app/editing/paths.py`（新）、`backend/app/editing/store.py`、`backend/scripts/import_legacy_data.py`（新）。
- 测试：`backend/tests/test_stage3_backend.py`（新）、`backend/tests/conftest.py`。
- 前端：`frontend/src/components/settings/ModelKeyNotice.vue`（新）、`DataDirectorySection.vue`（新）、`frontend/src/utils/modelErrors.ts`（新）、`frontend/src/api/client.ts`、`frontend/src/api/system.ts`、`frontend/src/views/SettingsView.vue`、`frontend/src/views/HomeView.vue`、`frontend/src/utils/__tests__/modelErrors.test.ts`（新）。
- 本报告。

## 9. 遗留与阶段四接口

- Electron 首次启动的原生目录选择页、`%APPDATA%\\StoryForge\\app-config.json` 由 Electron 主进程在启动后端前读写（与后端同一字段 `data_dir`）并将选定目录注入 `STORYFORGE_DATA_DIR`；阶段三后端已支持读取该文件与设置接口写入。
- ~~阶段四 token 中间件统一覆盖 `/api/*`……本阶段未加鉴权。~~ **阶段四已完成**：设置 `STORYFORGE_API_TOKEN` 时 `api_token_guard` 保护 `/api/*`（`X-StoryForge-Token` 头或 `storyforge_token` HttpOnly Cookie）。
- ~~打包布局将在阶段四接入。~~ **阶段四已完成**：打包后 `resources/app` 为程序目录（含 `backend`、`model_gateway`、`analysis_engine`、`frontend/dist`、`assets`），`resources/runtime` 为 Python 运行时，`resources/bin` 为外部二进制；Electron 注入 `STORYFORGE_APP_HOME` 等环境变量。
- 备份/恢复 UI 未在本阶段实现（按计划可本阶段或阶段四完成，目前 `data_dir/backups` 仅创建目录）。
