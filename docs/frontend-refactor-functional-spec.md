# StoryForge 新前端功能适配文档

> 状态：重构前功能基线（只描述功能与接口契约，不涉及视觉风格、布局尺寸和组件实现）
>
> 依据：当前仓库 `main` 分支的后端路由、Pydantic DTO、`EditingDocument` schema 1.7，以及现有前端已实现行为
>
> 更新日期：2026-12-17
>
> 阅读对象：前端设计、前端开发、联调与测试

## 0. 文档目的

本文用于回答三个问题：

1. 新前端必须对接哪些后端接口、每个接口接收什么、返回什么、有哪些边界条件；
2. 新前端自身需要实现哪些功能、状态和交互；
3. 哪些规则必须与后端保持一致，才能保证“预览和导出结果一致、冲突不会互相覆盖、AI 草稿不污染正式工程”。

本文不规定：

- 页面视觉风格、排版、配色、动效、组件库；
- 具体代码结构、文件拆分、状态库选型；
- 后端尚未实现的新能力。

当视觉设计确定后，可直接以本文第 3 节（接口清单）和第 4 节（前端功能要求）为功能验收清单拆分页面与组件。

---

## 1. 总则

### 1.1 系统角色与前后端边界

StoryForge 是单机运行的桌面/本地 Web 应用，没有登录、权限、多租户和多用户协作。开发态后端不启用鉴权；打包后的 Electron 桌面端由壳注入 `STORYFORGE_API_TOKEN`，后端中间件保护所有 `/api/*`（请求头 `X-StoryForge-Token`，或页面首载 `/?token=` 换取的 `storyforge_token` HttpOnly 同站 Cookie）。

| 层 | 负责 |
| --- | --- |
| 浏览器前端 | 页面路由、项目与素材管理界面、剪辑工作台、时间线编辑、预览播放、检查器、AI 面板、导出对话框、轮询/SSE、本地视图状态、错误与冲突提示 |
| FastAPI 后端 `/api` | 项目/素材持久化、视频分析与检索、剪辑文档读写与校验、revision 乐观并发、事务/撤销/快照、故事板/字幕/版本、Agent 编排、渲染任务、在线素材库代理与导入 |
| 本地文件与 SQLite | 后端私有，前端不可直接访问；前端只使用后端返回的 ID、DTO 和资源 URL。SQLite 文件为 `<data_dir>/storyforge.db` |

前端必须遵守：

- 只认识 `project_id`、`media_id`、`asset_id`、`item_id`、`track_id`、`sequence_id` 等不透明 ID，不拼接服务器文件路径；
- 剪辑实体的唯一数据源是后端返回的 `EditingProject` 投影，不能把本地缓存当作真源；
- 所有写操作以服务端校验为准，前端校验只用于提前提示；
- 时间统一使用整数毫秒（`*_ms`），文件大小使用字节，布尔值使用 `true/false`。

### 1.2 服务地址与端口约定

| 项 | 默认值 | 说明 |
| --- | --- | --- |
| 后端 HTTP 端口（开发） | `127.0.0.1:8000` | `uvicorn app.main:app --host 127.0.0.1 --port 8000` |
| 桌面后端端口 | 优先 `17860`，被占用时选临时空闲端口 | Electron 壳启动内置运行时，固定绑定 `127.0.0.1`、单 worker（`desktop_entry.py`） |
| 数据目录 | `%LOCALAPPDATA%\\StoryForge` | 解析优先级：`STORYFORGE_DATA_DIR` > `%APPDATA%\\StoryForge\\app-config.json` 的 `data_dir` > 平台默认 |
| API 保护 | 开发态无鉴权 | 打包态注入 `STORYFORGE_API_TOKEN` 时保护所有 `/api/*`（Header 或 HttpOnly 同站 Cookie） |
| API 前缀 | `/api` | 所有业务接口均挂在 `/api` 下 |
| 健康检查 | `GET /api/health` | 返回 `status/service/version/database/storage/image_analysis_enabled` |
| OpenAPI 文档 | `http://127.0.0.1:8000/docs` | 以 FastAPI 实际生成结果为准 |
| 前端开发端口 | `5173` | Vite 默认端口；开发环境将 `/api` 代理到 `http://127.0.0.1:8000` |
| 前端 API 基址 | `/api` | 可用 `VITE_API_BASE_URL` 覆盖（前后端分域部署时使用） |
| 代理覆盖 | `VITE_PROXY_TARGET` | 开发代理目标，默认 `http://127.0.0.1:8000` |
| CORS | `CORS_ORIGINS` | 前后端分域部署时后端需允许前端来源 |

说明：

- 开发环境前端不要硬编码 `localhost:8000`，统一走 `/api` 或 `VITE_API_BASE_URL`；
- 所有路径拼接前对 ID 做 URL 编码（`encodeURIComponent`）；
- 静态资源接口（媒体流、波形、字体、LUT、封面、渲染文件）也走 `/api`，浏览器可直接用于 `<video>`、`<audio>`、`<img>`、`fetch`。

### 1.3 通用数据约定

- JSON 字段为 `snake_case`；
- 时间为 ISO 8601 字符串（如 `2026-12-17T12:00:00+00:00`）或毫秒整数；
- 时间线位置/时长均为整数毫秒；
- `revision` 为整数，每次成功写盘递增，**前端不得自行递增**；
- 写接口返回成功后，前端以响应体中的 `sequence` / `storyboard` / `transcript` / `text_style` 等实体替换本地数据，并采用响应中的 `revision`；
- 所有实体列表都可能为空；前端必须为每个工作区提供空状态；
- 服务端文档采用 `extra="allow"` 保留未知字段，前端不得构造并回写整份 `project.json`，只能通过 DTO 字段做局部修改。

### 1.4 revision 语义与写操作契约

前端最容易出错的部分是“传错 revision 作用域”。各写接口的 `expected_revision` 对应对象如下：

| 写操作范围 | `expected_revision` 取值 | 涉及接口 |
| --- | --- | --- |
| 时间线序列级写入 | 当前序列的 `sequence.revision` | 片段新增/修改/删除/分割/批量移动/批量删除、轨道增删改、移动到其他轨、联动组、效果、转场、标记、整段 plan、事务、序列绑定故事板、生成字幕 |
| 文档级写入 | `GET /editing` 返回的文档 `revision` | 创建故事板、导入转录（可选）、修改文本样式（可选）、写入导演绑定（可选）、删除素材（可选）、替换素材内容（可选） |
| 故事板对象写入 | `storyboard.revision` | 修改故事板、增/改/删镜头、批准故事板 |
| 转录对象写入 | `transcript.revision` | 修改转录句段 |
| 快照索引写入 | `index_revision`（可选） | 创建命名版本、创建检查点 |
| 工作区写入 | 无 revision | `PUT /editing/workspace`，按 `client_id` 最后写入覆盖 |
| 渲染/封面 | 不传 revision | 服务端以当前正式文档 revision 生成快照 |
| Agent 会话 | 不传 editing revision | 通过消息、turn、草稿接口协作 |

写入规则：

1. **幂等键**：写接口普遍支持 `idempotency_key`（字符串，≤200）。前端应为每个用户动作生成唯一键；网络超时或未知结果重试时复用同一个键，动作内容变化或成功后必须换新键。响应 `idempotent_replay=true` 表示该请求之前已成功执行，前端按成功处理但不要重复应用副作用。
2. **成功后状态替换**：
   - `EditingMutationRead`：包含新的文档 `revision` 和完整 `sequence`，以及 `created_item` / `created_items` / `updated_items` / `deleted_item_id` / `deleted_item_ids` / `warnings` / `recovered_from` / `idempotent_replay`。前端用返回的 `sequence` 替换当前序列，用返回的 `revision` 更新文档版本。
   - `CompactMutationRead`（`POST /plan` 始终返回；`POST /transactions?compact=true` 返回）：只包含新 `revision`、`sequence_revision`、创建/更新/删除的 ID、`warnings`、`issues`、`dry_run`、`valid`。前端需要重新读取工程或时间线后再刷新界面。
   - `TransactionRead`（`POST /transactions` 默认返回）：包含新 `revision`、可选 `sequence`、创建/更新/删除 items、`warnings`、`dry_run`、`valid`、`issues`、`idempotent_replay`。
   - 故事板写接口返回 `{revision, storyboard_revision, storyboard, warnings, recovered_from, idempotent_replay}`；转录写接口返回 `{revision, transcript, warnings, idempotent_replay}`；文本样式写接口返回 `{revision, text_style, warnings, idempotent_replay}`。
3. **冲突**：`409 EDITING_REVISION_CONFLICT` 的 `detail` 包含 `expected_revision`、`current_revision`、`changed[]`（`path`/`old`/`new`/`actor`/`at`），可能包含 `sequence_id`/`target_id`。前端必须：
   - 立即停止继续写；
   - 保留用户当前输入或提示“项目已被其他窗口修改”；
   - 展示冲突的大致变更位置；
   - 由用户触发刷新/重新加载，不得自动用新 revision 重放写操作，也不得静默覆盖。
4. **忙碌**：`503 EDITING_PROJECT_BUSY` 表示文件锁被占用，可提示稍后重试。
5. **校验失败**：`422 EDITING_VALIDATION_FAILED` 的 `detail.issues` 是字符串列表；其他 422 可能带 `path`、`asset_id`、`duration` 等字段。前端应展示服务端消息与 issues，并把本地控件回滚到最后一次服务端状态。
6. **撤销**：撤销是服务端历史，不是前端本地栈。一次成功写盘（含事务/plan/一次 Agent checkpoint）对应一个撤销点。`POST /editing/undo` 返回完整 `EditingProjectRead`。无撤销内容时返回 `409 EDITING_UNDO_UNAVAILABLE`。
7. **草稿**：Agent 在草稿上编辑，草稿不写 `project.json`、不产生正式 revision/undo/change feed。阶段 checkpoint 才提交到正式文档，一次提交是一次写盘和一个撤销点。草稿只保存在后端进程内，闲置超时（默认 1800 秒）或服务重启会丢失；一个项目同时只有一个活跃草稿；提交冲突时返回 `EDITING_DRAFT_CONFLICT`，不自动合并。

### 1.5 异步任务与实时状态

| 任务 | 启动 | 状态获取 | 终态 | 前端行为 |
| --- | --- | --- | --- | --- |
| 视频分析 | `POST /projects/{id}/media/{media_id}/analysis` 或 `start-all` | 轮询 `GET /analysis/runs/{run_id}` 或 `GET /projects/{id}/analysis` | `engine_status` 为 `succeeded` / `partial` / `failed` / `canceled`，且索引态为 `ready` / `failed` | 活跃期间轮询（约 1–2 秒）；完成后刷新列表并加载 `overall`；展示 `stage/message/progress/elapsed_seconds/warnings/error` |
| 渲染导出 | `POST /projects/{id}/editing/renders`（202） | 轮询 `GET /projects/{id}/editing/renders/{job_id}` 或列表 | `completed` / `failed` | 显示 `progress`（0–1）、`message`、`size_bytes`；完成后提供下载/封面/预览；失败展示 `error` |
| Agent Turn | `POST /projects/{id}/agent/sessions/{sid}/messages`（202） | 轮询 `GET /turns/{turn_id}` + `GET /turns/{turn_id}/events?since_seq=`；或 SSE `/turns/{turn_id}/events/stream` | `completed` / `partial` / `blocked` / `failed` / `cancelled`；`awaiting_user` 需回答 | 活跃期间增量读取事件、按需同步草稿投影；终态停止轮询；卸载/切换项目时清理定时器与连接 |
| 服务健康 | 应用启动时 | 轮询 `GET /health`（约 30 秒） | 持续 | 显示在线/部分异常/离线；不阻塞主要功能 |

SSE 协议（`GET /projects/{id}/agent/turns/{turn_id}/events/stream?since_seq=`）：

- `Content-Type: text/event-stream`；
- 每条事件带 `id: <seq>`、`event: <事件名>`、`data: <JSON 事件对象>`；
- 事件对象字段：`seq`、`turn_id`、`event`、`from_state`、`to_state`、`payload`、`at`；
- 终态时会发送 `event: turn.end` 与 `data: {"status": "..."}` 后关闭；
- 长时间无事件会发送 `event: ping`；重连时携带最后收到的 `seq` 作为 `since_seq`；
- 如浏览器/代理不支持 SSE，可退回轮询接口，轮询和 SSE 返回同一事件结构。

### 1.6 错误响应格式

前端需要兼容三种 `detail`：

1. `detail` 为字符串：项目/素材 404、409（素材分析中/仍在时间线中使用）、413、415、渲染 404 等；
2. `detail` 为 Pydantic 校验数组：元素含 `loc`、`msg`、`type`，应拼接可读消息；
3. `detail` 为对象：剪辑域与 Agent/在线素材库错误，格式为 `{ "code", "message", ...附加字段 }`。

常见错误码与前端含义：

| code | HTTP | 含义 / 前端动作 |
| --- | --- | --- |
| `EDITING_REVISION_CONFLICT` | 409 | 版本冲突，显示冲突状态并刷新，不自动重放 |
| `EDITING_PROJECT_BUSY` | 503 | 工程写入锁被占用，提示稍后重试 |
| `EDITING_VALIDATION_FAILED` | 422 | 文档校验失败，显示 `issues`，回滚本地控件 |
| `EDITING_ITEM_OVERLAP` | 422 | 同轨片段重叠，可能带冲突片段 ID、轨道 ID、起止时间 |
| `EDITING_SOURCE_RANGE_EXCEEDED` | 422 | 片段源入出点超出素材时长 |
| `EDITING_INVALID_TIME_RANGE` | 422 | 时间范围不合法（如变速后时长 ≤ 0） |
| `EDITING_TRACK_LOCKED` / `EDITING_SEQUENCE_LOCKED` | 409 | 轨道/序列已锁定，禁用写入并提示 |
| `EDITING_TRACK_NOT_FOUND` / `EDITING_ITEM_NOT_FOUND` / `EDITING_ASSET_NOT_FOUND` / `EDITING_STORYBOARD_NOT_FOUND` 等 | 404 | 目标对象不存在；刷新工程 |
| `EDITING_STORYBOARD_NOT_APPROVED` | 409 | 未批准故事板不能绑定序列 |
| `EDITING_TRANSITION_INVALID_CUT` | 422 | 转场两端必须同轨且首尾相接（素材余量不足通常以 warning 提示冻结画面） |
| `EDITING_TIMELINE_NOT_EMPTY` | 409 | 覆盖式首次粗剪会覆盖已有剪辑，带 `state/item_count/user_item_count` |
| `EDITING_DRAFT_CONFLICT` / `EDITING_DRAFT_BUSY` / `EDITING_DRAFT_NOT_FOUND` | 409/409/404 | 草稿冲突/已有草稿/草稿过期；展示冲突、停止或丢弃 |
| `EDITING_TRANSCRIPT_EXISTS` | 409 | 已移除的转录导入接口遗留错误类；当前无路由抛出 |
| `EDITING_ANALYSIS_NOT_READY` | 409 | 素材还没有可用的分析结果 |
| `EDITING_UNDO_UNAVAILABLE` | 409 | 没有可撤销操作 |
| `EDITING_EFFECT_UNSUPPORTED` / `EDITING_KEYFRAMES_NOT_SUPPORTED` | 422 | 效果类型不支持或参数关键帧暂不支持 |
| `EDITING_DOC_UNRECOVERABLE` / `EDITING_SCHEMA_MIGRATION_FAILED` | 500 | 工程文件不可恢复或迁移失败；显示明确错误页 |
| `EDITING_CHANGE_FEED_GAP` | 409 | 变更流断档，重新加载工程 |
| `ASSET_LIBRARY_BASE_URL_NOT_CONFIGURED` / `ASSET_LIBRARY_AGENT_KEY_NOT_CONFIGURED` | 503 | 在线素材库地址或 Agent Key 未配置；前端禁用/提示（更细的替代码） |
| `ASSET_LIBRARY_AUTH_FAILED` / `ASSET_LIBRARY_UNAVAILABLE` / `ASSET_LIBRARY_TIMEOUT` | 502 | 在线素材库鉴权/不可用/导入超时 |
| `ASSET_LIBRARY_ASSET_NOT_FOUND` / `ASSET_LIBRARY_UNSUPPORTED` / `ASSET_LIBRARY_INVALID_CONTENT` / `ASSET_LIBRARY_TOO_LARGE` | 404/422/415/413 | 在线素材不存在/类型不支持/内容非法/过大 |
| `AGENT_NOT_CONFIGURED` | 503 | Agent 服务未配置模型密钥 |
| `AGENT_LLM_ERROR` / `AGENT_PROTOCOL_ERROR` | 502 | 模型调用失败/协议解析失败，可重试或改提示 |
| `AGENT_TURN_BUSY` | 409 | 项目已有活跃 Turn，等待或停止后再发 |
| `AGENT_TURN_NOT_FOUND` / `AGENT_SESSION_NOT_FOUND` / `AGENT_ARTIFACT_NOT_FOUND` | 404 | Agent 对象不存在 |
| `AGENT_TOOL_ERROR` | 400 | 工具执行失败，带 `issues`/`hint`/`details` |

其他 HTTP 约定：

- 上传 413：超过 `MAX_UPLOAD_SIZE_MB`（默认 2048 MB）；
- 上传 415：后缀或文件头签名不在允许范围；
- 分析 409：音频/图片不支持分析、已有分析进行中、已有结果且未选择重新分析；
- 素材删除：分析进行中返回 409；素材仍被时间线片段引用返回 422 `EDITING_VALIDATION_FAILED`（`issues` 中含引用片段 ID）；工程写入冲突按编辑域错误处理；
- 渲染 404：任务不存在/文件尚未生成/封面尚未生成；
- 400/422 的字段级错误直接显示服务端消息，避免前端自行翻译 code。

### 1.7 当前后端能力边界

新前端设计和拆分功能时需要知道的限制：

- 单机、单用户；开发态无登录鉴权，打包态由 `STORYFORGE_API_TOKEN` 保护 `/api/*`；
- 单 uvicorn worker，工程文件锁、草稿、渲染后台线程都在进程内；不要假设可多标签同时写入同一工程而不冲突；
- 工程当前只有一条主序列（`sequences[]` 有数组结构，但现有前端取 `sequences[0]`，多序列前端未实现）；
- 不支持效果参数关键帧（`EffectParam.mode=keyframes` 会被拒绝）、轨道级效果、文字效果、序列级效果；
- 结构化 `motion_graphics` 暂不支持导入；
- 文字仅支持字幕轨 `TextItem`，颜色输入为空时后端会回退默认颜色；
- 渲染与 Agent/分析可能争抢 CPU，导出期间 UI 应提示进度并避免并发触发多个重任务；
- 音频素材和图片不支持内容分析；在线素材库未配置时会返回 503；
- 服务重启会中断 Agent Turn 与草稿，启动时后端会收尾遗留 Turn；
- 没有 Alembic 迁移、没有评论审阅、没有自动冲突合并。

---

## 2. 页面与功能域划分

新前端至少包含以下功能域。样式未定，这里只定义各页面/区域的职责与边界。

| 路由/区域 | 名称 | 核心职责 |
| --- | --- | --- |
| 全局壳层 | App Shell | 品牌与主导航、项目入口、服务健康状态、全局通知/确认框、主题等本地偏好（若有） |
| `/` | 项目工作台（首页） | 项目列表、搜索/筛选、统计概览、创建项目、删除项目、进入详情/编辑器 |
| `/projects/:projectId` | 项目详情 | 项目信息、素材上传与列表、素材预览、分析任务控制与进度、分析结果（overall/scenes）、语义检索入口、跳转工作台 |
| `/projects/:projectId/editor` | 剪辑工作台 | 工程加载与保存状态、素材池/在线素材库、故事板、字幕、预览播放器、多轨时间线、检查器、版本/历史、AI 导演与剪辑面板、导出 |
| 404 | 未找到 | 无效路由回首页或展示错误 |
| 全局弹窗 | 创建项目、确认删除、快捷键说明、导出成片、AI 面板抽屉 | 跨页面复用 |

功能域与数据依赖：

```text
项目工作台
  └─ 项目详情 ── 素材上传 / 分析 / 检索
       └─ 剪辑工作台
            ├─ 工程投影（assets / sequences / storyboards / transcripts / text_styles / fonts / settings）
            ├─ 素材池 + 在线素材库 + 字体 + 艺术字
            ├─ 故事板 / 字幕
            ├─ 预览播放器 + 时间线编辑 + 各类检查器
            ├─ 版本 / 撤销 / 变更流 / 工作区视图
            ├─ AI 导演 / 剪辑（草稿、事件、提问）
            └─ 渲染导出 / 封面 / 渲染历史
```

---

## 3. 后端接口适配清单

以下所有路径默认以 `/api` 为前缀。路径参数均需 URL 编码。

### 3.1 系统与健康检查

| 方法 | 路径 | 请求要点 | 响应要点 | 适配说明 |
| --- | --- | --- | --- | --- |
| GET | `/health` | 无 | `{status: "ok"\|"degraded", service, version, database: "ok"\|"error", storage: "ok"\|"error"}` | 壳层启动与定时轮询；`degraded` 时显示数据库或存储异常 |

### 3.2 项目与媒体素材

| 方法 | 路径 | 请求要点 | 响应要点 | 适配说明 |
| --- | --- | --- | --- | --- |
| GET | `/projects` | 无 | `ProjectRead[]`：`id/name/status/orientation/agent_mode/created_at/updated_at/media_files[]` | 首页列表；`media_files[]` 每项为 `MediaFileRead{id,file_name,file_type,file_size,created_at}` |
| POST | `/projects` | JSON `{name(1–120), orientation: landscape\|portrait\|square, agent_mode?: storyboard\|shot_list\|null}` | 201 `ProjectRead` | 创建项目；`agent_mode` 为空表示由导演每轮决定；创建后可按返回 ID 上传素材 |
| GET | `/projects/{project_id}` | 无 | `ProjectRead` | 项目详情；404 表示不存在 |
| DELETE | `/projects/{project_id}` | 无 | 204 无内容 | 首页/详情删除项目，需二次确认；成功后返回列表 |
| POST | `/projects/{project_id}/upload` | `multipart/form-data`，字段名 `file` | 201 `MediaFileRead` | 支持视频/音频/图片（扩展名+文件头校验）；单文件上限 2048MB（可配置）；上传用长超时并显示进度；413/415 给出明确提示 |
| DELETE | `/projects/{project_id}/media/{media_id}` | Query：`expected_revision?`, `idempotency_key?` | 204 无内容 | 先尝试从剪辑工程移除对应 asset（仍被片段引用会返回 422 `EDITING_VALIDATION_FAILED` 并阻止）；分析进行中会 409；成功后刷新项目与工程素材池 |
| GET | `/projects/{project_id}/media/{media_id}/content` | 无（支持 HTTP Range） | 二进制媒体流，`Content-Type` 按扩展名 | 直接作为 `<video>`/`<audio>`/`<img>` URL；视频拖拽定位依赖 Range；Cache-Control 1h |
| GET | `/projects/{project_id}/media/{media_id}/waveform` | Query：`points`（默认 2000，范围 64–4000） | `{media_id, points, duration_ms, peaks: number[], cached, warnings[]}` | 时间线音频波形与音量包络参考；`peaks` 归一化 0..1；结果可缓存 |

`ProjectRead.status` 可能值：`created`、`uploaded`、`analyzing`、`analyzed`、`editing`、`rendering`、`completed`、`failed`。`MediaFileRead.file_type` 为 `video` / `audio` / `image`。

### 3.3 视频分析与检索

| 方法 | 路径 | 请求要点 | 响应要点 | 适配说明 |
| --- | --- | --- | --- | --- |
| POST | `/projects/{project_id}/media/{media_id}/analysis` | Query：`force=false\|true` | 202 `AnalysisRunRead` | 启动单个视频分析；`force=true` 表示重新分析（不复用旧结果）；音频/图片 409；已有进行中任务 409；已有结果且未 `force` 409 |
| POST | `/projects/{project_id}/analysis/start-all` | 无 | 202 `AnalysisBatchResponse{total,started,reindexed,skipped,failed,items[]}`；`items[]` 含 `media_id/media_file_name/action(started\|reindexed\|skipped\|failed)/message` | 一键分析：仅处理视频，跳过已完成/进行中，失败重试，索引损坏则 reindex；前端展示逐项结果 |
| GET | `/projects/{project_id}/analysis` | 无 | `AnalysisRunRead[]`（每个素材返回最新一次 run） | 详情页分析列表轮询；按 `media_id` 对应素材 |
| GET | `/analysis/runs/{run_id}` | 无 | `AnalysisRunRead` | 单 run 轮询；字段：`run_id, media_id, media_file_name, engine_status, index_status, stage, progress(0–100), message, elapsed_seconds, warnings[], error, is_active, reused_from_run_id, detail_available, index_available, created_at, started_at, finished_at` |
| POST | `/analysis/runs/{run_id}/reindex` | 无 | 202 `AnalysisRunRead` | 引擎成功但索引失败的 run 可重建索引；其他状态返回 409 |
| GET | `/analysis/runs/{run_id}/detail` | 无 | 完整 `analysis_detail.json`（已移除服务器文件路径字段） | 素材完整证据库；按需加载，不默认拉取；404 表示尚未生成 |
| GET | `/analysis/runs/{run_id}/overall` | 无 | `AnalysisIndex`（`overall/scenes/stats/...`） | 详情页摘要与场景列表；404 表示尚未生成 |
| POST | `/projects/{project_id}/analysis/search` | JSON `{query(1–500), media_id?, kinds?: string[], start_ms?, end_ms?, top_k(1–50,默认8)}` | `{query, results: RetrievalItem[]}`；每项 `run_id, media_id, media_file_name, kind, ref, scene_id, span{start_ms,end_ms}, score, text, metadata` | 语义检索；当前前端 API 封装已存在但未做界面，新前端可接入搜索结果列表；`ref` 为 detail 文档的 JSON Pointer |
| GET | `/projects/{project_id}/assets/cards` | Query：`ids?`（逗号分隔 asset id）, `max_chars?`（0–2000，默认 200） | `{cards: AssetCardRead[], omitted, truncated}`；最多返回 50 张卡；卡片含 `asset_id,name,duration_ms,analysis_status,title,one_line,content_type,tone[],keywords[],structure[],highlights[],stats{}` | 素材卡摘要；未传 `ids` 返回全部素材前 50 个；适合素材池悬停/详情/批量概览 |
| GET | `/projects/{project_id}/assets/{asset_id}/analysis-window` | Query：`start_ms?`, `end_ms?`, `kinds?`（逗号分隔）, `max_frames?`（0–8，默认 8） | `AnalysisWindowRead`：`asset_id, run_id, window, scenes[], moments[], utterances[], audio_events[], frames[], changes[], usable_ranges[], truncated` | 指定素材/时间窗的细粒度分析切片；仅 video；无分析返回 409；`start_ms < end_ms` 否则 422 |

`AnalysisRunRead.engine_status`：`queued` / `running` / `succeeded` / `partial` / `failed` / `canceled`；`index_status`：`pending` / `indexing` / `ready` / `failed`；`AnalysisRunRead.engine_status` 与 `index_status` 都完成后，`detail_available` / `index_available` 才为 true。

### 3.4 剪辑工程与时间线

| 方法 | 路径 | 请求要点 | 响应要点 | 适配说明 |
| --- | --- | --- | --- | --- |
| GET | `/projects/{project_id}/editing` | 无 | `EditingProjectRead`：`schema_version, project_id, project_name, revision, recovered_from, settings, assets[], fonts[], sequences[], storyboards[], text_styles[], transcripts[], director_binding, warnings[]` | 工作台首次加载；首次打开会由后端自动 bootstrap 初始工程（V1/A1/S1 等）；`recovered_from` 为 `backup`/`snapshot` 时展示恢复警告；会自动同步项目媒体到素材池 |
| GET | `/projects/{project_id}/editing/brief` | Query：`draft_id?` | `EditingBriefRead`：`project_id, project_name, revision, schema_version, sequence{id,name,revision,duration_ms,locked,format}, tracks[{id,type,name,index,state,item_count}], assets{total,video,audio,image,art_text,offline,unanalyzed_video}, director_binding{ready,plan_job_id,plan_revision,first_cut_at,bound_shots,missing_shots,bound_beats,missing_beats}, warnings[], draft_revision?` | 轻量概览（AI 面板/顶栏状态）；带 `draft_id` 时读取草稿摘要 |
| GET | `/projects/{project_id}/editing/sequences/{sequence_id}/timeline` | Query：`draft_id?`, `start_ms?`, `end_ms?`, `track_types?`, `kinds?`, `page?`（默认1）, `page_size?`（1–200，默认100） | `TimelinePageRead`：`sequence_id, sequence_revision, total_duration_ms, page, page_size, total, has_more, tracks[{id,type,name,index,state,items[]}], warnings[], draft_revision?` | 时间线紧凑分页接口；当前前端主要使用完整 `EditingProject`，大工程可改用此接口做分页/懒加载；`items[]` 为 `TimelineItemCompactRead`（含 `start_ms/end_ms/asset_id/shot_id/beat_id/effect_types/transition_in_id/transition_out_id/text_preview/text_role/created_by/updated_by/user_modified` 等） |
| PUT | `/projects/{project_id}/editing/director-binding` | JSON `{session_id?, plan_job_id?, plan_revision?, first_cut_at?, shot_map?, beat_map?, applied_detail_instruction_ids?, expected_revision?, idempotency_key?}` | `EditingDirectorBindingRead` | 导演/分镜绑定关系写入；当前主要由 Agent/后端使用，前端如需展示绑定状态可写此接口 |
| POST | `/projects/{project_id}/editing/undo` | 无 | `EditingProjectRead` | 服务端撤销最近一次写操作；返回完整投影用于替换本地状态；无历史 409 |
| POST | `/projects/{project_id}/editing/transactions` | Query：`compact?`；JSON `TransactionRequest{operations[], dry_run=false, sequence_id?, expected_revision, idempotency_key?}`；每次 1–200 个 op | 默认 `EditingTransactionResponse`（`{revision, sequence, created_items[], updated_items[], deleted_item_ids[], warnings[], dry_run, valid, issues[], idempotent_replay}`）；`compact=true` 返回 `CompactMutationRead` | 原子批量编辑（复制粘贴、批量修改等）；任一 op 失败全不写盘；`dry_run=true` 只校验返回 issues；`op` 支持 17 种：`add_item/replace_clip_source/update_item/delete_item/add_effect/update_effect/remove_effect/add_transition/update_transition/remove_transition/update_track/add_track/delete_track/move_item_to_track/link_group/unlink_group/split_item` |
| POST | `/projects/{project_id}/editing/plan` | JSON `PlanApplyRequest`：`sequence_id?, mode(replace\|append\|merge,默认replace), preserve_item_ids[], tracks[], clips[], texts[], overlays[], transitions[], linked_groups[], director_binding?, expected_revision, idempotency_key?, dry_run?` | `CompactMutationRead` | 整段铺片：按 local_id 构建多片段/文字/叠加/转场/联动组与导演绑定，一次校验一次写盘；`tracks[].key` 与 `clips/texts/overlays[].local_id` 不可重复 |
| POST | `/projects/{project_id}/editing/sequences/{sequence_id}/items` | JSON `AddItemRequest`（见 3.14） | 201 `EditingMutationRead` | 新增 clip/text/overlay；`timeline_start_ms` 缺省时后端按可用位置放置；`link_audio` 控制视频是否自动建联动音频；`expected_revision=sequence.revision` |
| PATCH | `/projects/{project_id}/editing/sequences/{sequence_id}/items/{item_id}` | JSON `UpdateItemRequest`（局部更新） | `EditingMutationRead` | 修改片段；至少一个字段；可空字段（如 `text_style/style_id/speed_curve/audio_envelope/art_text`）显式传 `null` 表示清除；`expected_revision=sequence.revision` |
| POST | `/projects/{project_id}/editing/sequences/{sequence_id}/items/{item_id}/split` | JSON `{at_ms(>=0), linked=true, expected_revision, idempotency_key?}` | `EditingMutationRead` | 在时间线 `at_ms` 处分割；`linked` 决定联动音视频是否一起分割 |
| DELETE | `/projects/{project_id}/editing/sequences/{sequence_id}/items/{item_id}` | Query：`expected_revision`（必填）, `idempotency_key?`, `mode=lift\|ripple`, `ripple_scope=linked\|track\|all_tracks` | `EditingMutationRead` | 删除片段；`lift` 留空，`ripple` 波纹前移；`ripple_scope` 控制联动/单轨/全轨 |
| POST | `/projects/{project_id}/editing/sequences/{sequence_id}/items/batch-move` | JSON `{moves:[{item_id, timeline_start_ms}], expected_revision, idempotency_key?}`，1–200 条 | `EditingMutationRead` | 多片段同时移动；整批原子提交 |
| POST | `/projects/{project_id}/editing/sequences/{sequence_id}/items/batch-delete` | JSON `{item_ids[], mode, ripple_scope, expected_revision, idempotency_key?}`，1–200 个 | `EditingMutationRead` | 多片段同时删除；整批原子提交 |
| PATCH | `/projects/{project_id}/editing/sequences/{sequence_id}/tracks/{track_id}` | JSON `{state: {locked,muted,solo,hidden}, expected_revision, idempotency_key?}` | `EditingMutationRead` | 修改轨道状态；状态是整体替换，前端需提交完整 4 个布尔值 |
| POST | `/projects/{project_id}/editing/sequences/{sequence_id}/tracks` | JSON `{type: video\|audio\|subtitle\|overlay, name?, index?, expected_revision, idempotency_key?}` | 201 `EditingMutationRead` | 新建轨道；同类型内 `index` 唯一 |
| DELETE | `/projects/{project_id}/editing/sequences/{sequence_id}/tracks/{track_id}` | Query：`expected_revision`, `idempotency_key?` | `EditingMutationRead` | 删除空轨道；非空/锁定等由后端 409/422 拒绝 |
| POST | `/projects/{project_id}/editing/sequences/{sequence_id}/items/{item_id}/move-to-track` | JSON `{track_id, timeline_start_ms?, expected_revision, idempotency_key?}` | `EditingMutationRead` | 把片段移动到同类型兼容轨道；不传时间保持原起点或由后端处理 |
| POST | `/projects/{project_id}/editing/sequences/{sequence_id}/linked-groups` | JSON `{item_ids:[id1,id2]（恰好2个）, expected_revision, idempotency_key?}` | 201 `EditingMutationRead` | 手动联动两个同源同区间片段 |
| DELETE | `/projects/{project_id}/editing/sequences/{sequence_id}/linked-groups/{group_id}` | Query：`expected_revision`, `idempotency_key?` | `EditingMutationRead` | 解除联动组 |
| GET | `/projects/{project_id}/editing/sequences/{sequence_id}/validate` | 无 | `{valid, issues[], warnings[]}` | 校验当前序列；新前端可提供手动“检查”入口和不合法状态提示 |
| GET | `/projects/{project_id}/editing/sequences/{sequence_id}/speech-intervals` | Query：`source=subtitle`（固定） | `{source: "subtitle", intervals:[{start_ms,end_ms}], warnings[]}` | 从启用且未隐藏字幕轨生成对白区间；用于时间线“对白”标记与一键音量闪避；无字幕返回空数组+warning |

`AddItemRequest` 关键字段：

- 通用：`kind`（`clip`/`text`/`overlay`，默认 `clip`）、`asset_id?`、`track_id?`、`timeline_start_ms?`、`expected_revision`（必填）、`idempotency_key?`、`name?`、`enabled=true`、`transform?`、`shot_id?`、`beat_id?`、`duration_ms?`；
- `clip`：必须 `asset_id`；`source_in_ms?`、`source_out_ms?`、`speed?`（0.25–4.0）、`speed_curve?`、`blend_mode?`、`link_audio=true`、`fade_in_ms?`、`fade_out_ms?`、`audio_envelope?`、`effects?`；
- `text`：必须 `content`；`role`（默认 `subtitle`，可选 `title/lower_third/caption/note`）、`style_id?`、`text_style?`（独立样式）、`language?`、`speaker?`；
- `overlay`：必须 `asset_id` 或 `art_text`（二选一）；`fit`（`contain/cover/original`）、`blend_mode?`、`art_text?`。

`UpdateItemRequest` 关键字段：`timeline_start_ms?`、`source_in_ms?`、`source_out_ms?`、`speed?`（0.25–4.0）、`speed_curve?`、`blend_mode?`、`enabled?`、`content?`、`role?`、`style_id?`、`text_style?`、`art_text?`、`fit?`、`transform?`、`duration_ms?`、`speaker?`、`shot_id?`、`beat_id?`、`rationale?`、`deviation_reason?`、`fade_in_ms?`、`fade_out_ms?`、`audio_envelope?`、`linked=true`、`expected_revision`、`idempotency_key?`。

`TransactionOperation` 字段：`op`、`local_id?`、`item_id?`、`effect_id?`、`transition_id?`、`track_id?`、`group_id?`、`payload{}`；后续 op 可用前面 `local_id` 作为 ID 引用。实际 `TransactionOp` 枚举为：`add_item`、`replace_clip_source`、`update_item`、`delete_item`、`add_effect`、`update_effect`、`remove_effect`、`add_transition`、`update_transition`、`remove_transition`、`update_track`、`add_track`、`delete_track`、`move_item_to_track`、`link_group`、`unlink_group`、`split_item`。

### 3.5 效果、转场、标记

| 方法 | 路径 | 请求要点 | 响应要点 | 适配说明 |
| --- | --- | --- | --- | --- |
| GET | `/projects/{project_id}/editing/effects/catalog` | 无 | `EffectCatalogRead{version, types: EffectCatalogEntry[], errors[]}` | 效果/滤镜目录（核心效果 + 内置 manifest + 在线素材库安装的滤镜）；条目包含 `type/name/kind/targets/params/renderer/...`；前端按 `kind=filter` 与 `targets` 筛选展示 |
| GET | `/projects/{project_id}/editing/effects/luts/{filter_type}` | 无 | 二进制 `.cube`，响应头 `X-Lut-Size` | LUT 滤镜预览需要下载原始 LUT 数据（WebGL2 预览）；404 表示无 LUT 或非滤镜 |
| GET | `/projects/{project_id}/editing/transitions/catalog` | 无 | `TransitionCatalogRead{version, types[], errors[]}` | 转场目录；条目包含 `type/renderer.kind/default_duration_ms/min/max/default_alignment/alignments/params/source...` |
| POST | `/projects/{project_id}/editing/sequences/{sequence_id}/items/{item_id}/effects` | JSON `{type, params{name:{mode:"static",value}}, expected_revision, idempotency_key?}` | 201 `EditingMutationRead` | 给片段/叠加层添加效果；`params` 未传由后端补默认；只支持静态参数 |
| PATCH | `/projects/{project_id}/editing/sequences/{sequence_id}/items/{item_id}/effects/{effect_id}` | JSON `{enabled?, params?, expected_revision, idempotency_key?}` | `EditingMutationRead` | 修改效果启用状态或参数；至少提供一个字段 |
| DELETE | `/projects/{project_id}/editing/sequences/{sequence_id}/items/{item_id}/effects/{effect_id}` | Query：`expected_revision`, `idempotency_key?` | `EditingMutationRead` | 删除效果 |
| POST | `/projects/{project_id}/editing/sequences/{sequence_id}/transitions` | JSON `{track_id, from_item_id, to_item_id, type?, duration_ms?, alignment?, params{}, expected_revision, idempotency_key?}` | 201 `EditingMutationRead` | 在两个首尾相接片段间加转场；校验类型适配轨道、时长范围与切点合法性；素材余量不足时后端会 clamp 画面并产生 warning |
| PATCH | `/projects/{project_id}/editing/sequences/{sequence_id}/transitions/{transition_id}` | JSON `{type?, duration_ms?, alignment?, params?, expected_revision, idempotency_key?}` | `EditingMutationRead` | 修改转场；至少一个字段 |
| DELETE | `/projects/{project_id}/editing/sequences/{sequence_id}/transitions/{transition_id}` | Query：`expected_revision`, `idempotency_key?` | `EditingMutationRead` | 删除转场 |
| POST | `/projects/{project_id}/editing/sequences/{sequence_id}/markers` | JSON `{time_ms(>=0), name(1–80), color(yellow\|green\|blue\|red\|purple,默认yellow), note?, item_id?, expected_revision, idempotency_key?}` | 201 `EditingMutationRead` | 添加标记 |
| PATCH | `/projects/{project_id}/editing/sequences/{sequence_id}/markers/{marker_id}` | JSON `{time_ms?, name?, color?, note?, item_id?, expected_revision, idempotency_key?}` | `EditingMutationRead` | 修改标记 |
| DELETE | `/projects/{project_id}/editing/sequences/{sequence_id}/markers/{marker_id}` | Query：`expected_revision`, `idempotency_key?` | `EditingMutationRead` | 删除标记 |

转场内置类型（来自 `transitions/catalog`，以服务端返回为准）：`cross_dissolve`（video，100–5000ms，默认500ms）、`slide`（video，100–5000ms，默认500ms）、`wipe`（video，100–5000ms，默认600ms）、`zoom_dissolve`（video，100–5000ms，默认700ms）、`audio_crossfade`（audio，50–10000ms，默认250ms）。对齐方式：`center`/`start`/`end`。**未在 catalog 中声明的参数或越界值会被后端拒绝**。

### 3.6 故事板

| 方法 | 路径 | 请求要点 | 响应要点 | 适配说明 |
| --- | --- | --- | --- | --- |
| POST | `/projects/{project_id}/editing/storyboards` | JSON `CreateStoryboardRequest`：`name(1–120), brief="", platform="", mode="beats"\|"shots"(默认shots), target_duration_ms=0, duration_range_ms=[0,0], constraints{}, beats[], expected_revision(文档revision), idempotency_key?` | 201 `StoryboardMutationRead` | 创建故事板；`expected_revision` 为文档 revision；`beats` 仅在 `mode=beats` 时允许且必须至少一个，`beats` 模式总范围必须与 beat 范围相交；`shots` 模式不能带 beats |
| PATCH | `/projects/{project_id}/editing/storyboards/{storyboard_id}` | JSON `{name?, brief?, platform?, mode?, target_duration_ms?, duration_range_ms?, constraints?, beats?, expected_revision(故事板revision), idempotency_key?}` | `StoryboardMutationRead` | 修改故事板/整表替换 beats；`expected_revision` 为 `storyboard.revision` |
| POST | `/projects/{project_id}/editing/storyboards/{storyboard_id}/shots` | JSON `AddShotRequest`：`intent="", duration_target_ms(>0), duration_range_ms=[0,0], must_include[], must_avoid[], candidate_refs[{asset_id,in_ms,out_ms,score?,reason?}], status(draft\|approved\|rejected), notes?, expected_revision(故事板revision), idempotency_key?` | 201 `StoryboardMutationRead` | 在 shots 模式故事板中新增镜头 |
| PATCH | `/projects/{project_id}/editing/storyboards/{storyboard_id}/shots/{shot_id}` | JSON `{intent?, duration_target_ms?, duration_range_ms?, must_include?, must_avoid?, candidate_refs?, status?, notes?, expected_revision(故事板revision), idempotency_key?}` | `StoryboardMutationRead` | 修改镜头，可修改状态 |
| DELETE | `/projects/{project_id}/editing/storyboards/{storyboard_id}/shots/{shot_id}` | Query：`expected_revision(故事板revision)`, `idempotency_key?` | `StoryboardMutationRead` | 删除镜头 |
| POST | `/projects/{project_id}/editing/storyboards/{storyboard_id}/validate` | 无 | `{valid, issues[], warnings[]}` | 校验故事板（beats 或 shots 模式不同规则） |
| POST | `/projects/{project_id}/editing/storyboards/{storyboard_id}/approve` | JSON `{expected_revision(故事板revision), idempotency_key?}` | `StoryboardMutationRead` | 批准故事板；批准后才能绑定到序列 |
| POST | `/projects/{project_id}/editing/sequences/{sequence_id}/storyboard` | JSON `{storyboard_id, storyboard_revision?, expected_revision(序列revision), idempotency_key?}` | `EditingMutationRead` | 将已批准故事板绑定到序列（设置 `sequence.storyboard_ref`）；`expected_revision` 为序列 revision |
| GET | `/projects/{project_id}/editing/sequences/{sequence_id}/storyboard-reconcile` | 无 | `{storyboard_id, storyboard_revision, sequence_id, mode, shots[{shot_id,order,status(landed\|missing\|deviation),item_ids[],actual_duration_ms,target_duration_ms,deviation_ms,missing}], beats[{beat_id,order,status,item_ids[],actual_duration_ms,target_duration_ms,range_ms[],deviation_ms,missing}], orphan_item_ids[]}` | 对账：故事板 beat/shot 在时间线的落地情况；用于面板显示“已落地/缺失/偏差” |

### 3.7 字幕、文本样式与 TTS

> 文档审查注记：旧转录导入（`POST .../assets/{asset_id}/transcript/import`）与转录句段修改（`PATCH .../transcripts/{id}/segments/{id}`）接口已从当前路由移除（`transcripts` 数据模型仍保留，但不再有对应公开接口与独立转录面板）。字幕改为基于时间线原声自动转录并生成。

| 方法 | 路径 | 请求要点 | 响应要点 | 适配说明 |
| --- | --- | --- | --- | --- |
| POST | `/projects/{project_id}/editing/sequences/{sequence_id}/subtitles/generate` | JSON `{expected_revision(序列revision), idempotency_key?}` | `SubtitleGenerateRead{revision, created_items[], updated_items[], deleted_item_ids[], warnings[], idempotent_replay}` | 使用实际时间线原声重新切分、转录并生成字幕片段到字幕轨；识别失败的句段写入 warnings；返回创建/更新/删除的 item |
| GET | `/projects/{project_id}/editing/sequences/{sequence_id}/subtitles/export` | Query：`format=srt`, `track_id?` | `text/plain; charset=utf-8`，`Content-Disposition` 带文件名，必要时 `X-StoryForge-Warnings` | 前端以文本/Blob 下载 `.srt`；可附加 warnings 提示 |
| PATCH | `/projects/{project_id}/editing/text-styles/{style_id}` | JSON `UpdateTextStyleRequest`（`name?`, `font?`, `fill?`, `stroke?`, `shadow?`, `background?`, `position?`, `alignment?`, `line_height?`, `max_chars_per_line?`, `safe_area?`, `animation?`, `expected_revision(文档revision)?`, `idempotency_key?`） | `TextStyleMutationRead{revision, text_style, warnings[], idempotent_replay}` | 修改共享文本样式；会同时影响所有引用该样式且没有独立 `text_style` 的文字片段；`animation: null` 可清除动画 |
| POST | `/projects/{project_id}/editing/tts` | JSON `{text(1–5000), voice?, style?}` | 201 `{media_id, file_name, duration_ms, size_bytes, voice, model}` | 云端 TTS 合成音频并登记为项目媒体；未配置/失败返回 503/其他错误；合成后需重新 `GET /editing` 同步素材池拿到对应 `EditingAsset`，再用于音轨或试听 |

文本样式结构 `TextVisualStyle` 字段：

- `font`: `family`、`asset_id?`（项目字体 ID）、`size_px`（≥1）、`weight`（100–900）、`italic`；
- `fill`: `color`（HEX）、`opacity`（0–1）；
- `stroke`: `color`、`width_px`（≥0）、`opacity`；
- `shadow`: `color`、`opacity`、`blur_px`（0–64）、`offset_x_px`、`offset_y_px`（-64–64）；
- `background`: `color`、`opacity`、`padding_px`；
- `position`: `x_pct`、`y_pct`（历史字段，文本实际由 `transform.x/y` 定位；`anchor` 仍决定文字块左/中/右对齐基准）；
- `alignment`（left/center/right）、`line_height`、`max_chars_per_line`、`safe_area{width_pct,height_pct}`；
- `animation?`: `preset`（none/fade/slide_up/slide_down/pop）、`in_ms`（0–10000）、`out_ms`（0–10000）、`distance_px`（0–400）、`easing`（linear/ease_in/ease_out/ease_in_out）。

文本样式生效优先级（前端预览与检查器均需一致）：
`item.text.style`（该文字独立样式） → `style_id` 指向的共享样式 → `settings.default_text_style_id` → `text_styles[0]`。

### 3.8 素材替换、在线素材库、字体与艺术字

| 方法 | 路径 | 请求要点 | 响应要点 | 适配说明 |
| --- | --- | --- | --- | --- |
| POST | `/projects/{project_id}/asset-library/import` | JSON `{library_asset_id(1–80), replace=false}` | `ImportLibraryAssetResult{kind: "asset"\|"font"\|"effect", library_asset_id, already_imported, replaced, asset?, font?, effect?, warnings[], affected_item_ids[]}` | 导入在线素材到项目：bgm/sfx→音频素材，overlays/motion_graphics(video)→图片/视频素材，art_text→艺术字模板，fonts→项目字体，filters/transitions→本地效果 manifest/LUT；`replace=true` 更新已导入素材/字体/效果并保留 asset ID；导入后刷新工程/字体/效果/转场目录；结构化 motion_graphics 会返回明确错误 |
| PUT | `/projects/{project_id}/assets/{asset_id}/content` | `multipart/form-data` `file`；Query：`clamp=false`, `expected_revision?`（文档revision） | `AssetReplaceRead{asset, affected_item_ids[], warnings[], clamped}` | 替换/重连素材内容，保留 `asset_id` 与时间线引用；新素材时长变短时默认 422 并列出受影响片段，`clamp=true` 自动夹取并写 warning；失败不破坏旧素材；替换成功后刷新工程与预览 |
| POST | `/projects/{project_id}/art-text/render` | JSON `{template_asset_id(1–40), slots: {slot_id: text}, width(320–3840,默认1920)}` | `image/png` 二进制，`Cache-Control: private, max-age=60` | 用艺术字模板与槽位实时渲染 PNG 预览/叠加缩略图；模板必须是 `type=art_text` 素材；失败返回 404/422/500 |
| GET | `/projects/{project_id}/fonts/{font_id}/content` | 无 | 字体文件流（ttf/otf/woff/woff2），长缓存 | `EditingFont.content_url` 已给出该地址；前端用 `@font-face` 加载项目字体；离线/不可用时回退系统字体并提示 |
| GET | `/asset-library/types` | Query：`refresh=false` | `LibraryTypesResult{items[{type,display_name,supported_kinds[],allowed_formats[],preview_type,manifest_kind,manifest_schema_id,asset_count}], cached_at, stale}` | 在线素材库分类列表；未配置返回 503 `ASSET_LIBRARY_BASE_URL_NOT_CONFIGURED` / `ASSET_LIBRARY_AGENT_KEY_NOT_CONFIGURED` |
| GET | `/asset-library/assets` | Query：`type?`, `kind?`, `q?`, `tag?`, `format?`, `category?`, `page=1`, `page_size=20(1–100)`, `refresh=false` | `LibrarySearchResult{items: LibraryAssetCard[], total, page, page_size, cached_at, stale}`；卡片含 `id,type,kind,name,description,tags,format,mime_type,size,duration_ms,family,manifest_id,license,attribution,preview_url,content_url` | 在线素材库搜索/分页/筛选；`stale` 可提示刷新 |
| GET | `/asset-library/assets/{asset_id}` | 无 | `LibraryAssetCard` | 单个在线素材详情 |
| GET | `/asset-library/assets/{asset_id}/content` | 支持 `Range` 请求头 | 代理上游内容流（状态码/头/流） | 仅用于预览，不落盘；上游 Key 只在后端，前端不接触 |
| POST | `/asset-library/refresh` | 无 | `{asset_count, cached_at, stale}` | 强制刷新素材库索引缓存 |
| GET | `/asset-library/installs` | 无 | `InstallRegistry.summary()`（已安装效果/滤镜/转场的摘要） | 用于面板显示滤镜/转场“已安装”状态；已接入 `AssetLibraryPanel.vue` |

### 3.9 版本、检查点、变更流、工作区

| 方法 | 路径 | 请求要点 | 响应要点 | 适配说明 |
| --- | --- | --- | --- | --- |
| GET | `/projects/{project_id}/editing/versions` | 无 | `VersionEntryRead[]`：`id,name,description,revision,sha256,created_by,created_at,session_id,expires_at` | 命名版本列表；按创建时间展示 |
| POST | `/projects/{project_id}/editing/versions` | JSON `{name(1–120), description?, expected_index_revision?}` | 201 `{revision, index_revision, version}` | 创建命名版本快照；`revision` 为当前文档 revision；可选传索引 revision 防并发 |
| POST | `/projects/{project_id}/editing/versions/{version_id}/restore` | 无 | `{revision, restored_from:{type,id,revision}, warnings[]}` | 恢复到命名版本；会生成新的 revision 并记 undo；返回后需重新加载工程 |
| DELETE | `/projects/{project_id}/editing/versions/{version_id}` | 无 | `{index_revision, deleted: true}` | 删除命名版本 |
| GET | `/projects/{project_id}/editing/checkpoints` | 无 | `VersionEntryRead[]` | 检查点列表（Agent checkpoint 与手动 checkpoint 共享结构） |
| POST | `/projects/{project_id}/editing/checkpoints` | JSON `{name?, session_id?, expected_index_revision?}` | 201 `{revision, index_revision, checkpoint}` | 手动创建检查点 |
| POST | `/projects/{project_id}/editing/checkpoints/{checkpoint_id}/restore` | 无 | `{revision, restored_from:{type,id,revision}, warnings[]}` | 恢复检查点 |
| DELETE | `/projects/{project_id}/editing/checkpoints/{checkpoint_id}` | 无 | `{index_revision, deleted: true}` | 删除检查点 |
| GET | `/projects/{project_id}/editing/changes` | Query：`since_revision=0`, `limit=100(1–500)` | `{since_revision, current_revision, changes: ChangeRecord[]}`；变更记录含 `revision/operation/summary/actor/at/transaction_id/...` 等字段 | 变更流；版本面板显示最近修改；断档会返回 409 `EDITING_CHANGE_FEED_GAP`，应重新加载 |
| GET | `/projects/{project_id}/editing/workspace` | Query：`client_id`（1–64） | `{client_id, state: {}, updated_at}` | 读取该浏览器客户端的视图状态（播放头、缩放、滚动、选择、ripple 模式等） |
| PUT | `/projects/{project_id}/editing/workspace` | JSON `{client_id(1–64), state: {}}` | `WorkspaceRead` | 保存视图状态；无 revision，后写覆盖；非关键数据，可失败静默忽略或下次重试 |

前端建议的 `client_id` 来源：浏览器首次访问生成并写入 `localStorage` 的稳定 UUID。`state` 至少可包含：

- `active_sequence_id`、`active_storyboard_id`；
- `playhead: {sequence_id, time_ms}`；
- `timeline_view: {zoom_px_per_second, scroll_ms, ripple_mode}`；
- `selection: {item_ids[], asset_ids[]}`。

### 3.10 导出渲染与封面

`RenderCreateRequest` 字段：

- `cover?`：`{mode:"frame", time_ms}` 或 `{mode:"image", cover_id}`；
- `width?`/`height?`（16–8192，必须同时提供且为偶数）、`fps?`（1–120）、`video_bitrate_kbps?`（100–100000）、`quality`（`draft`/`standard`/`high`，默认 `standard`）、`start_ms?`、`end_ms?`（区间导出时 `end_ms > start_ms`）。

| 方法 | 路径 | 请求要点 | 响应要点 | 适配说明 |
| --- | --- | --- | --- | --- |
| POST | `/projects/{project_id}/editing/renders` | JSON `RenderCreateRequest`（可省略全部字段） | 202 `RenderJobRead` | 创建后台渲染任务；服务端以当前正式文档 revision 生成快照；参数不合法 422 |
| GET | `/projects/{project_id}/editing/renders` | 无 | `{jobs: RenderJobRead[]}` | 渲染历史列表 |
| GET | `/projects/{project_id}/editing/renders/{job_id}` | 无 | `RenderJobRead` | 轮询进度/状态；字段：`job_id,status(queued\|running\|completed\|failed),progress(0–1),message,error,output,cover,cover_mode,revision,width,height,fps,video_bitrate_kbps,audio_bitrate_kbps,estimated_size_bytes,size_bytes,duration_ms,timeline_duration_ms,start_ms,end_ms,quality,created_at,updated_at` |
| GET | `/projects/{project_id}/editing/renders/{job_id}/file` | 无 | `video/mp4` 文件流（仅 `completed`） | 下载/播放成片；未完成 404 |
| GET | `/projects/{project_id}/editing/renders/{job_id}/cover` | 无 | `image/jpeg` 文件流 | 下载/展示渲染任务封面；尚未生成 404 |
| POST | `/projects/{project_id}/editing/renders/covers` | `multipart/form-data` `file`（上限 32MB） | 201 `{cover_id}` | 上传自定义封面（JPG/PNG/WebP，后端自动裁成画幅比例）；返回 `cover_id` 用于 `cover.mode=image` |
| GET | `/projects/{project_id}/editing/renders/covers/{cover_id}/file` | 无 | `image/jpeg` | 展示已上传封面预览 |
| POST | `/projects/{project_id}/editing/renders/cover-preview` | JSON `{time_ms(>=0), width?, height?}` | `image/png` 二进制 | 按当前正式工程在指定时间截取封面预览；失败 422；导出对话框中使用 |

### 3.11 Agent 会话、Turn、事件、产物与草稿

前缀：`/projects/{project_id}/agent`。

| 方法 | 路径 | 请求要点 | 响应要点 | 适配说明 |
| --- | --- | --- | --- | --- |
| POST | `/sessions` | 无 | `AgentSessionRead{session_id, project_id, status, active_draft_id, current_turn_id, state, created_at, updated_at}` | 获取/创建项目唯一会话；重复调用返回已有会话 |
| GET | `/sessions/{session_id}` | 无 | `AgentSessionRead` | 恢复会话时检查当前 turn/活跃草稿 |
| POST | `/sessions/{session_id}/messages` | JSON `AgentMessageRequest`：`text(1–20000), client_message_id?(≤64), selection?{item_ids[], asset_ids[], time_range?{start_ms,end_ms}}, playhead_ms?(>=0), mode_hint?("storyboard"\|"shots_list"\|"instruction")` | 202 `AgentTurnAccepted{turn_id, session_id, status, duplicate}` | 发送用户消息启动 turn；`client_message_id` 幂等；`selection/playhead_ms` 传递当前上下文；`duplicate=true` 表示重复消息 |
| GET | `/turns/{turn_id}` | 无 | `AgentTurnRead`：`turn_id, project_id, session_id, status, stage, draft_id, input, result, error_code, error_message, tokens_in, tokens_out, cost_usd, model, prompt_version, started_at, finished_at, updated_at` | 轮询状态；`result` 可能包含 `human_summary`、`question`、`stage` 等 |
| POST | `/turns/{turn_id}/cancel` | 无 | `AgentTurnRead` | 请求取消当前 turn；最终状态为 `cancelled`，未提交草稿丢弃、正式文档不变 |
| POST | `/turns/{turn_id}/answers` | JSON `{answer(1–4000), question_id?(≤64)}` | `AgentTurnAccepted` | 回答导演提问（`status=awaiting_user` 时）；会创建续跑的新 turn，草稿在 TTL 内复用 |
| GET | `/turns/{turn_id}/events` | Query：`since_seq=0`, `limit=1000(1–2000)` | `AgentEventsRead{turn_id, status, events: AgentEventRead[]}` | 轮询事件；按 `seq` 递增增量读取；事件含 `seq,turn_id,event,from_state,to_state,payload,at` |
| GET | `/turns/{turn_id}/events/stream` | Query：`since_seq=0` | SSE 流（见 1.5） | 实时事件；终态发送 `turn.end`；空闲发送 `ping` |
| GET | `/artifacts/{artifact_id}` | 无 | `AgentArtifactRead{artifact_id, session_id, project_id, kind, status, base_editing_revision, base_sequence_revision, payload, report, human_summary, created_at, updated_at, applied_at}` | 读取导演产物快照（`kind` 为 `storyboard_beats`/`shot_list`/`instruction`）；用于展示 AI 方案详情 |
| GET | `/operations` | Query：`category?`, `stage?`, `read_only?` | `{operations:[{name,summary,category,stage[],read_only}], total}` | 操作目录（供调试/展示能力）；当前前端未接入 |
| GET | `/operations/{name}` | 无 | 操作描述：`{name, summary, category, stage[], read_only, parameters_schema, examples[], errors[], recovery}` | 单个操作详情；未知操作 404 |
| GET | `/drafts/{draft_id}` | 无 | `draft.summary()`（含 `draft_id, project_id, draft_revision, base_*_revision` 等摘要字段） | 草稿摘要；过期/不存在 404 `EDITING_DRAFT_NOT_FOUND` |
| GET | `/drafts/{draft_id}/project` | 无 | `EditingProjectRead`（同一投影结构，附加“这是 AI 草稿”warning） | 草稿完整投影；工作台预览 AI 草稿时使用；包含 assets/fonts/sequences 等，供主时间线和主预览渲染 |
| GET | `/drafts/{draft_id}/brief` | 无 | `EditingBriefRead`（带 `draft_revision`） | 草稿轻量摘要 |
| GET | `/drafts/{draft_id}/timeline` | Query：`sequence_id?`, `start_ms?`, `end_ms?`, `track_types?`, `kinds?`, `page?`, `page_size?`（默认 100，最大 200） | `TimelinePageRead`（带 `draft_revision`） | 草稿时间线紧凑分页；Agent 面板可展示草稿时间线缩略预览 |
| POST | `/drafts/{draft_id}/discard` | 无 | `{draft_id, project_id, discarded: true}` | 丢弃未提交草稿；正式工程不变 |

Agent 状态机与事件：

- Turn 状态：`queued → running → completed / partial / blocked / failed / cancelled`，以及 `running → awaiting_user`（等待回答，回答后开启新 turn）；`cancelling` 可能作为取消过渡状态。
- 前端需在 UI 中区分：`awaiting_user`（显示问题、输入框变为“回答”）、`blocked`/`partial`（阶段未通过、草稿保留可预览/丢弃）、`completed`（已提交或有预览摘要）、`failed`/`cancelled`。
- 常见事件名（以服务端实际为准）：`turn.started`、`turn.completed`、`turn.failed`、`turn.blocked`、`turn.cancelled`、`turn.awaiting_user`、`turn.cancel_requested`、`turn.interrupted`、`agent.turn.plan`、`agent.llm.started/completed/failed`、`agent.protocol_error`、`agent.loop_guard`、`agent.final_report`、`agent.tool.started`、`director.tool`、`director.artifact`、`director.feedback.revised`、`user.question`、`editor.stage.plan`、`editor.stage.started`、`editor.stage.report`、`editor.feedback`、`editor.tool`、`draft.updated`、`draft.diff`、`checkpoint.started/committed/skipped/failed`。
- 草稿生命周期：Turn 运行期间 `turn.draft_id` 或 `session.active_draft_id` 指向草稿；`completed`/`cancelled`/`failed` 后旧草稿不可用；`partial`/`blocked`/`awaiting_user` 期间草稿仍可用，前端可继续预览或丢弃；阶段提交后的正式工程会更新，前端需刷新正式投影。

### 3.12 二进制与流式资源 URL 汇总

| 用途 | URL | 说明 |
| --- | --- | --- |
| 项目素材内容 | `/api/projects/{project_id}/media/{media_id}/content` | 支持 Range，供视频/音频/图片预览 |
| 音频波形 | `/api/projects/{project_id}/media/{media_id}/waveform?points=` | JSON，非二进制 |
| 项目字体 | `/api/projects/{project_id}/fonts/{font_id}/content` 或 `EditingFont.content_url` | 字体文件，可注入 `@font-face` |
| 艺术字渲染 | `POST /api/projects/{project_id}/art-text/render` | 返回 PNG Blob |
| 滤镜 LUT | `/api/projects/{project_id}/editing/effects/luts/{filter_type}` | 二进制 `.cube` + `X-Lut-Size` |
| 已上传封面 | `/api/projects/{project_id}/editing/renders/covers/{cover_id}/file` | JPEG |
| 渲染封面 | `/api/projects/{project_id}/editing/renders/{job_id}/cover` | JPEG，完成后可用 |
| 成片文件 | `/api/projects/{project_id}/editing/renders/{job_id}/file` | MP4，完成后可用 |
| 在线素材预览 | `/api/asset-library/assets/{asset_id}/content` | 代理流，支持 Range；仅预览，导入后才落项目 |
| Agent SSE | `/api/projects/{project_id}/agent/turns/{turn_id}/events/stream` | `text/event-stream` |

### 3.13 关键请求体字段速查

#### 3.13.1 时间线条目类型

- `clip`：`source{asset_id, in_ms, out_ms}`，`timeline_start_ms`，`speed`，`speed_curve?`，`blend_mode`，`enabled`，`transform`，`linked_group_id?`，`shot_id?`，`beat_id?`，`effects[]`，`fade_in_ms`，`fade_out_ms`，`audio_envelope?`，`provenance`；
- `text`：`text{content, role, style_id?, style?, language, speaker?, source_ref?}`，`timeline_start_ms`，`duration_ms`，`enabled`，`transform`，`effects[]`，`shot_id?`，`beat_id?`；
- `overlay`：`asset_id?` 或 `art_text{template_asset_id, slots}`，`fit`，`blend_mode`，`timeline_start_ms`，`duration_ms`，`enabled`，`transform`，`effects[]`，`shot_id?`，`beat_id?`；
- 轨道：`type`（video/audio/subtitle/overlay）、`name`、`index`、`state{locked,muted,solo,hidden}`、`items[]`、`effects[]`（当前不支持轨道级效果）。

#### 3.13.2 变换、关键帧、变速曲线、包络

- `ItemTransform`：`x`（px，-100000–100000）、`y`（px）、`scale`（0.01–10）、`rotation`（度，-3600–3600）、`opacity`（0–1）、`anchor`（center/top_left/top_right/bottom_left/bottom_right）、`keyframes{property: [{at_ms, value, easing}]}`；属性仅 `x/y/scale/rotation/opacity`，每属性最多 200 帧，`at_ms` 严格递增；`easing` 为 `linear/ease_in/ease_out/ease_in_out`。
- `SpeedCurve`：`points[{at(0–1), speed(0.1–10), easing}]`，2–32 个点，必须从 `at=0` 到 `at=1` 严格递增；实际倍率 = `ClipItem.speed × 曲线瞬时值`；曲线平均速度参与时间线时长。
- `AudioEnvelopePoint`：`at_ms`（相对片段起点）、`gain_db`（-60–0）、`easing`；仅在音频轨片段合法；与 `fade_in_ms/fade_out_ms` 叠加。

#### 3.13.3 渲染与封面

见 3.10；前端需在提交前校验：

- 宽高同时存在、为偶数且在 16–8192；
- fps 1–120；码率 100–100000 kbps；
- 区间 `end_ms > start_ms` 且位于时间线范围内；
- `cover.mode=image` 时 `cover_id` 来自上传封面接口；
- 时间线为空（`duration_ms=0`）时禁止开始导出。

---

### 3.14 设置、系统与录音接口（文档审查补充）

| 方法 | 路径 | 请求要点 | 响应要点 | 适配说明 |
| --- | --- | --- | --- | --- |
| GET | `/settings/models` | 无 | 六类用途当前配置（Key 脱敏）、`legacy_migrated_at`、`updated_at` 等 | 「设置 → 模型服务」加载；模型配置存 `<data_dir>/model_settings.json`（schema v2） |
| GET | `/settings/models/catalog` | 无 | 厂商预设与已知模型目录、能力/默认参数 | 设置页选择厂商/模型与提示限制 |
| PUT | `/settings/models` | 六类用途 `provider/base_url/api_key/model/params` 等 | 保存后的脱敏配置 | 保存后热生效；不返回明文 Key；请求失败展示字段错误 |
| POST | `/settings/models/test` | 指定用途/候选配置 | 连接测试结果 | 测试连接不落盘；缺 Key/网络错误返回可读信息 |
| GET | `/settings/asset-library` | 无 | `base_url{configured,value,source}`、`agent_key{configured,masked,source}`、`legacy_migrated_at`、`updated_at`、`apply_mode="hot"`、`restart_required=false` | 在线素材库设置加载；不含明文 Key |
| PUT | `/settings/asset-library` | `base_url?` / `agent_key?` / `clear_agent_key?` | 更新后的脱敏配置 | 保存后清除 client/catalog/importer 缓存并立即生效 |
| POST | `/settings/asset-library/test` | 候选配置（可省略已保存值） | 测试结果 | 设置页“测试连接” |
| GET | `/system/data-dir` | 无 | 当前数据目录、记住的选择、重启生效提示等 | 「设置 → 数据目录」展示 |
| PUT | `/system/data-dir` | `{data_dir}` | 校验后的状态；非法路径 422 | 校验绝对路径、可写、不得为程序目录或位于其中；写入 `%APPDATA%\\StoryForge\\app-config.json`，重启生效 |
| POST | `/system/shutdown` | 无 | 接受优雅退出 | 仅桌面入口注册回调；Electron 退出时先调用，超时再结束进程树 |
| POST | `/projects/{project_id}/editing/recordings` | `multipart/form-data`：`file`（48 kHz 16-bit PCM WAV）、`name?`、`duration_ms?` | `RecordingRead{media_id, file_name, name, duration_ms, size_bytes, sample_rate, channels}` | 浏览器录音保存为项目音频素材；上限默认 600s / 100 MB；保存后重新同步工程素材池 |
| PATCH | `/projects/{project_id}/editing/assets/{asset_id}` | `{name, expected_revision(文档revision)}` | 重命名后的 `EditingAsset` + `revision` | 素材改名（录音等）；携带文档 revision 做乐观并发 |

---

## 4. 前端自身功能要求

以下按功能域列出新前端需要实现的能力、状态与交互。视觉样式可以重做，但这些功能点不能缺失；可以在此基础上增强。

### 4.1 全局壳层与应用级能力

1. **导航**：进入项目工作台；从项目详情/编辑器返回路径清晰；路由参数变化时正确重置/重载项目上下文；404 路由处理。
2. **服务状态**：启动时与定时（约 30 秒）请求 `GET /health`；显示在线/部分异常/离线，数据库或存储异常时给出可读提示；网络断开时不崩溃，允许用户手动重试。
3. **全局请求与错误反馈**：统一错误解析，支持字符串/Pydantic 数组/对象 `detail`；提供 toast/通知；对冲突错误使用常驻横幅而非一闪而过的提示。
4. **本地偏好**：若保留主题/布局密度/面板开关等偏好，保存在浏览器本地（如 `localStorage`），不依赖后端；不得与工程文档数据混淆。
5. **全局弹窗**：创建项目、删除确认、快捷键说明、导出成片等需要统一挂载与关闭逻辑（Esc/遮罩/焦点管理）。
6. **加载与骨架状态**：首页、详情、编辑器首次加载各有明确加载态；任何异步操作有 loading/disabled 防重复提交。

### 4.2 项目工作台（首页）

1. **项目列表**：调用 `GET /projects`；展示名称、状态、画幅方向、AI 模式、创建/更新时间、素材数量/文件信息；支持刷新。
2. **搜索与筛选**：按项目名称或素材文件名搜索；按项目状态筛选（至少：全部、待上传/待处理、处理中、已完成等，具体分组可产品化）；无匹配结果有空状态与清空筛选入口。
3. **统计概览**：项目总数、各状态数量或素材数量等，从列表本地计算即可。
4. **创建项目**：
   - 项目名称必填，1–120 字符，提交前后端会规范化空白；
   - 画幅方向必选：横屏 16:9（landscape）、竖屏 9:16（portrait）、方形 1:1（square）；
   - AI 剪辑模式可选：不指定/Storyboard/ShotsList，对应 `agent_mode=null/"storyboard"/"shot_list"`；
   - 可同时预选多个素材文件，创建成功后按顺序上传并展示进度；上传失败的单文件给出文件名与错误，不影响已创建项目；
   - 创建成功后进入项目详情或保持列表并提示。
5. **删除项目**：二次确认，明确不可恢复；成功后从列表移除或刷新。
6. **进入项目**：卡片/列表操作可进入项目详情和（若已有素材）剪辑工作台。
7. **空状态/错误状态**：无项目时引导创建；后端离线时提示重试。

### 4.3 项目详情与素材分析

1. **项目概览**：名称、ID（可复制）、画幅方向、AI 模式、状态、创建/更新时间、素材总数/总大小。
2. **素材上传**：
   - 支持多选，按队列串行或受控并发上传到 `POST /projects/{id}/upload`；
   - 提交前做扩展名/大小预校验（视频：mp4/mov/avi/mkv/webm/m4v；音频：mp3/wav/m4a/aac/flac/ogg；图片：png/jpg/jpeg/webp/gif/svg；大小上限 2GB 默认）；
   - 展示当前文件名、单文件进度、队列进度、失败原因（413/415/网络）；
   - 上传完成后刷新项目媒体列表与素材选择；支持图片、音频、视频（当前详情页以视频/图片预览为主，新前端应至少能播放音频）。
3. **素材列表与预览**：
   - 区分视频/音频/图片；
   - 选中素材预览：视频用 `<video>`（调用 `/media/{id}/content`，支持播放/暂停/拖动进度、错误提示），图片用 `<img>`，音频用 `<audio>`；
   - 删除素材：二次确认；若分析进行中或时间线已引用，展示后端 409/422 原因（例如“素材仍被 N 个时间线片段使用”），不强制删除；
   - 展示每个素材的分析状态、最新 run 的进度/阶段/消息/耗时/警告/错误、`reused_from_run_id`（若复用）。
4. **分析任务控制**：
   - 单视频“开始分析”（`force=false`）；
   - 失败/已分析视频“重新分析”（`force=true`）；
   - 引擎成功但索引失败的 run 提供“重建索引”（`POST /analysis/runs/{run_id}/reindex`）；
   - “一键分析”（`start-all`）：调用后展示 `started/reindexed/skipped/failed` 汇总及逐项消息；
   - 活跃任务自动轮询（列表或单 run），离开页面/完成后停止轮询；支持手动刷新；
   - 音频/图片不提供分析按钮并说明原因；
   - 处理 409（已有任务进行中/已有结果需重新分析）。
5. **分析结果展示**：
   - `GET /analysis/runs/{run_id}/overall`：整体摘要 `title`、`one_line_summary`、`content_type`、`tone[]`、`keywords[]`、`main_subjects[]`、`locations[]`；
   - 场景列表：`scene_id`、`span`、`summary`、`tags[]`、`narrative_role`、`highlight`；点击场景将预览播放器跳到 `span.start_ms`；
   - 展示 `stats`（scene/utterance/audio_event/key_moment 数量）；
   - 可查看 `warnings`；
   - 如产品需要，增加“语义检索”面板调用 `POST /projects/{id}/analysis/search`，支持 query、可选 `media_id/kinds/start_ms/end_ms/top_k`，展示结果片段文本、素材名、时间段、分数；点击结果跳转素材与时间；
   - 可增加“完整分析详情”入口，按需调用 `GET /analysis/runs/{run_id}/detail`（数据量大，不要默认加载）；
   - 可增加素材卡（`GET /projects/{id}/assets/cards`）或分析窗口（`GET /projects/{id}/assets/{asset_id}/analysis-window`）用于更细的查看；
   - 结果不存在（404）或分析未就绪时显示明确占位，不报错。
6. **流程引导**：展示“上传素材 → 内容分析 → 进入剪辑工作台”的当前进度与入口；时间线未创建时进入工作台会自动由后端 bootstrap 工程。
7. **项目信息/风险操作**：复制项目 ID、删除项目（二次确认）、返回首页、进入剪辑工作台。

### 4.4 剪辑工作台：数据加载、保存状态与工程投影

1. **首次加载**：
   - 调用 `GET /projects/{id}/editing` 获取完整投影；
   - 取第一条序列作为当前序列（若未来支持多序列，保留 `sequence_id` 路径参数能力）；
   - 加载效果目录（`GET /effects/catalog`）、转场目录（`GET /transitions/catalog`）、渲染任务列表（`GET /renders`）与工作区状态（`GET /workspace?client_id=`）；
   - 加载失败显示错误页与重试/返回入口；空工程由后端自动 bootstrap，不要求前端自己创建默认轨道。
2. **投影作为唯一真源**：
   - 素材池来自 `assets[]`，含 `availability`（online/offline）、`analysis_status`、`duration_ms/width/height/fps/has_audio`、`library` 来源；
   - 时间线来自 `sequences[].tracks[].items[]`，每条 item 已带派生的 `timeline_end_ms` 与 `duration_ms`；
   - 文本内容/样式、故事板、转录、文本样式、字体、`director_binding` 均从投影读取；
   - 刷新/重新加载时保持选中与播放头在有效范围内。
3. **保存状态机**：
   - 状态至少包括 `idle`、`saving`、`saved`、`conflict`、`error`；
   - 同一时刻只允许一个工程写请求排队（可用队列或禁用编辑直至返回）；避免并发 PATCH 互相覆盖 revision；
   - 写成功后用响应替换本地序列/对象并更新 revision，提示“已保存”；
   - 写失败：校验类错误回滚控件到服务端值并提示 `issues`；冲突进入只读冲突态，显示“项目已被其他窗口修改”与变更列表，提供刷新按钮；
   - `503` 忙碌提示重试；网络错误保留用户操作意图，重试时复用同一 `idempotency_key`，内容修改后更换 key；
   - 提供“刷新工程”入口，重新拉取完整投影并清空冲突状态。
4. **Banners/提示**：
   - 恢复提示：`recovered_from=backup|snapshot` 时提示工程从备份/快照恢复；
   - 工程 warnings：展示但不阻塞；
   - 草稿提示：AI 草稿存在时显示横幅，可切换查看草稿/正式文档，运行中可停止，未提交可丢弃；
   - 错误提示：非冲突错误使用可关闭提示/横幅，保留具体错误信息。
5. **工作区持久化**：
   - 浏览器生成并保存 `client_id`；
   - 加载时恢复播放头、时间线缩放/滚动、ripple 模式、选择（过滤掉已不存在的 ID）；
   - 播放头/缩放/滚动/选择等变化后做防抖保存（如 500ms）；页面隐藏/卸载时可用 `keepalive` 保存或忽略失败；
   - 工作区是可选增强，接口失败不能阻塞编辑。
6. **跨窗口/多标签**：不假设实时同步；另一个窗口写入后，本窗口写操作会收到 revision 冲突，按冲突流程处理。

### 4.5 剪辑工作台：素材池、在线素材库、素材替换

1. **项目素材池**：
   - 展示工程全部素材（视频/音频/图片/艺术字模板），按类型筛选/搜索（可选但推荐）；
   - 卡片/行显示名称、类型、时长/分辨率/大小、`availability`（离线标识）、分析状态、来源（在线素材库/本地上传/生成）；
   - 缩略图：视频取首帧/采样帧（可用隐藏 `<video>` + canvas 生成并缓存），图片直接用内容 URL，音频用波形/图标；注意并发限制与卸载清理；
   - 支持拖拽到时间线兼容轨道，或使用“添加到时间线”按钮；视频/音频根据轨道类型兼容性放置；放置位置通常为播放头或末尾，同类型轨道冲突时可由后端自动补轨或由前端选择目标轨；
   - 添加视频时可切换“链接音频”（`link_audio`）：开启时后端在音频轨创建联动音频片段，关闭则只保留画面；
   - 素材右键/操作菜单：添加到时间线、选择、上传新素材、删除（仍被引用时提示错误）、替换素材内容、在线素材更新到最新版本（`replace=true`）；
   - 替换素材文件：弹出文件选择器，调用 `PUT /assets/{asset_id}/content`；默认不带 `clamp`；若返回 422（新素材更短导致片段越界），展示受影响片段并询问是否“自动裁剪到新素材长度”（带 `clamp=true` 重试）；成功后刷新工程与素材池；
   - 离线素材：禁止添加/预览，可用于“重新关联/替换”以恢复；
   - 上传新素材：复用工作台上传入口，调用项目上传接口，完成后重新同步素材池（`GET /editing`）并保留当前选择/播放状态。
2. **在线素材库面板**：
   - 加载 `GET /asset-library/types`（支持 `refresh`），展示分类、资源数量、缓存时间、`stale` 提示；
   - 搜索/分页：`GET /asset-library/assets`，支持关键词、类型、标签、格式、分类、kind、页码与页大小；空结果/错误/未配置（503）分别处理；
   - 卡片展示名称、类型、时长/大小/格式、标签、许可证/署名（若有）、预览（图片/音视频，视频可播放预览）、是否已导入/已安装；
   - 预览使用 `GET /asset-library/assets/{id}/content`（不落盘）；导入调用 `POST /projects/{id}/asset-library/import`；
   - 导入中显示 loading 与结果：`kind=asset` 刷新素材池，`kind=font` 刷新字体列表，`kind=effect` 刷新效果/转场目录并更新已安装列表；
   - `replace=true` 场景：对已导入素材提供“更新到最新版本”，成功后保留 asset ID/时间线引用并刷新工程；
   - 已导入/已安装状态：由 `AssetLibraryPanel.vue` 接入 `GET /asset-library/installs`，导入/刷新后更新本地已安装状态；
   - 未配置/鉴权失败/超时/类型不支持的错误提示要区分，不要显示为纯文本“请求失败”。
3. **素材替换/断链重连**：
   - 允许替换视频/音频/图片素材内容；提示“时间线引用会保留，裁剪范围可能失效”；
   - 处理后端 `affected_item_ids`、`warnings`、`clamped` 并展示给用户；必要时刷新时间线。

### 4.6 剪辑工作台：多轨时间线编辑

1. **轨道与绘制**：
   - 支持 `video`、`audio`、`subtitle`、`overlay` 四类轨道，按 `index` 排序展示；显示轨道名、类型、锁定/静音/独奏/隐藏状态；
   - 时间标尺、播放头、时间码（`HH:MM:SS:FF` 或 `HH:MM:SS.mmm` 可选，需与 fps 对齐）；
   - 视频片段显示缩略帧/素材名/裁剪手柄，音频显示波形（`GET waveform`，按需加载并缓存）、字幕/文字显示文本预览，叠加显示类型/名称；
   - 转场角标显示在相邻片段切点；标记显示在标尺/轨道；对白区间（`GET speech-intervals`）可作为音频/字幕轨上的视觉标记；
   - 时间线缩放（px/s）、水平滚动、适配窗口；Ctrl+滚轮缩放；滚轮横向滚动；缩放/滚动状态可写入 workspace。
2. **选择与定位**：
   - 点击选中单个片段；Ctrl/Cmd+点击切换多选；Shift 范围选择（可选）；空白处拖拽框选；空白处点击清除选择；
   - 选中轨道/转场/标记有独立状态；选中片段后右侧检查器切换对应类型；
   - 点击时间线/标尺/标记设置播放头；播放头拖动实时预览；支持按帧吸附（`frame_snap` 或 fps 粒度）。
3. **片段编辑**：
   - 拖动片段改变 `timeline_start_ms`（多选时整组相同偏移；可吸附帧/邻近边缘，最终由后端校验）；
   - 拖动片段左右边缘裁剪（调整 `source_in_ms`/`source_out_ms`，保持源区间合法且不超素材时长；文本/叠加调整时长/起点）；
   - 在播放头处分割（`split`，支持联动分割）；
   - 删除（支持留空 `lift` / 波纹 `ripple`，波纹范围 `linked/track/all_tracks`）；
   - 批量移动/批量删除（可通过事务或专门接口，保证一次写盘）；
   - 复制/粘贴/复制一份（Ctrl+C/V/D）：复制保持相对时间、轨道与属性；粘贴到播放头；使用 `transactions` 原子提交；新片段由服务端生成 ID；复制后选中新片段；
   - 移动片段到另一条兼容轨道（菜单/拖拽到轨道头/其他轨）；跨轨道需检查类型兼容（视频轨只放视频/图片，音频轨放音频或视频原声，字幕轨放文字，叠加轨放图片/视频/艺术字）；
   - 联动音视频：显示联动关系；解除联动（`L` 或菜单）；手动联动两个片段（可选入口）；移动/裁剪/分割/删除按 `linked` 规则处理；
   - 轨道禁止操作：锁定轨道不能编辑；隐藏轨道不参与预览/导出/对白区间；静音影响音频播放；独奏只播放该音轨；
   - 错误反馈：重叠、源越界、锁定、序列锁定、非法转场切点等以服务端错误为准，回滚界面并显示原因；素材余量不足导致的冻结画面以 warnings 提示。
4. **素材拖放**：
   - 从素材池拖到时间线轨道/空白时间线；在合法位置显示放置预览；
   - 音频素材只能进音频轨；视频/图片进视频轨；文字通过“文字”按钮或胶片右键新建；艺术字/图片/视频可进叠加轨、视频素材也可进视频轨；
   - 视频添加时遵循 `link_audio` 开关；放到已有同类型轨道范围冲突时后端报错或按产品策略自动新建轨道。
5. **轨道管理**：
   - 新建视频/音频/字幕/叠加轨；删除空轨道；重命名（若后端轨道名可修改需确认接口，当前无单独重命名接口，可通过事务 payload 或暂不提供）；
   - 切换锁定/静音/独奏/隐藏，提交完整 `state`；
   - 显示每条轨道当前 item 数/轨道警告。
6. **标记与转场**：
   - 在播放头添加标记（默认名/颜色，支持编辑名称、颜色、备注、时间、关联 item）；
   - 标记列表/轨道检查器可重命名、删除、点击定位；支持在标尺/轨道上拖拽改时间（若实现需 PATCH）；
   - 转场：在相邻同轨片段间添加/修改/删除；选择 catalog 中合法类型/时长/对齐/参数；显示转场区域；错误（非法切点/余量不足/类型不适配）时提示。
7. **右键上下文菜单**：
   - 片段：定位、分割、复制、复制一份、删除、解除联动、移动到其他轨、查看素材信息等；
   - 轨道头：添加各类轨道、删除空轨、锁定/静音/独奏/隐藏、定位播放头；
   - 标尺/空白：定位、添加标记、粘贴、添加轨道；
   - 标记/转场：定位、删除。
8. **只读与草稿模式**：
   - 草稿模式（当前正在预览 AI 草稿）下允许拖播放头预览，但禁用会写正式工程的编辑操作；可切换查看正式文档；
   - 冲突/序列锁定/无权限写时进入只读。

### 4.7 剪辑工作台：预览播放与一致性

1. **预览结构**：
   - 画面按 `sequence.format`（宽高/fps）显示，支持横/竖/方形自适应；
   - 多视频轨按 index 从下到上叠加（高 index 在上，以服务端渲染语义为准），叠加轨在视频之上，字幕轨文字在最上层；
   - 每个元素根据播放头时间计算是否激活，应用启用状态、轨道隐藏/静音/独奏。
2. **视频片段**：
   - 使用 `/media/{id}/content` 加载素材；按 `source.in_ms/out_ms`、`speed` 与 `speed_curve` 计算源位置与播放速率；
   - 应用 `transform`（x/y/scale/rotation/opacity/anchor 及关键帧）、`blend_mode`、`effects`（滤镜链）、转场；
   - 多视频轨/多片段需要多层 `<video>` 缓存池，正确处理预加载、切换、暂停、seek、播放结束、加载错误；播放时尽量同步到时间线时钟。
   - 源位置映射、变速预览公式需与后端渲染一致（见第 5 节）。
3. **文字与字幕**：
   - 使用生效样式（独立 > 共享 > 默认 > 第一份），渲染内容、字体（项目字体需 `@font-face` 加载）、字号、字重、斜体、颜色/透明度、描边、阴影、背景、内边距、对齐、行高、换行/最大宽度、安全区；
   - 文字块锚点由 `style.position.anchor` 决定（left/center/right），定位由 `item.transform` 决定；
   - 应用 `transform`（含关键帧）和 `style.animation` 入场/出场动画；
   - 文本换行尽量镜像后端排版（按 `max_chars_per_line`、`safe_area`、`line_height`）；视觉一致即可，但行为/时间必须一致。
4. **叠加层**：
   - 图片来源：图片素材内容 URL，或艺术字模板通过 `POST /art-text/render` 按槽位渲染为 PNG（需缓存渲染结果 key: template+slots+width/尺寸变化时失效）；
   - 视频叠加：使用视频元素，按 `fit`（contain/cover/original）、`blend_mode`、`transform`、`effects` 滤镜链渲染；
   - 叠加层支持滤镜链与 `opacity` 等效果；
   - 正确裁剪到时间线窗口。
5. **滤镜与 LUT**：
   - 从 `effects/catalog` 读取参数、renderer 定义；
   - 将启用的滤镜按 `effects` 顺序编译为颜色阶段（矩阵/曲线/LUT）和空间阶段（模糊/锐化）；
   - 无 LUT 时可用 SVG filter 渲染颜色矩阵/曲线/模糊/锐化；有 3D LUT 时用 WebGL2 加载 `.cube`（`GET effects/luts/{type}`，头部 `X-Lut-Size`）并把结果绘制到 canvas/层；SVG 负责空间阶段；
   - 滤镜应用在元素变换之前；预览需在 `transform`、`opacity`、`mix-blend-mode`、转场之前应用；
   - 支持同一片段多个滤镜串联；支持叠加层滤镜。
6. **转场**：
   - 使用 `transitions/catalog` 的 `renderer.kind` 与参数语义；按 `alignment` 计算转场窗口（center/start/end），两端片段按窗口重叠过渡；
   - 覆盖 `dissolve`/滑动/擦除/缩放叠化/音频交叉淡化等内置效果；参数默认值/范围来自 catalog，不自行发明；
   - 素材余量不足时遵守后端行为（源时间 clamp/冻结 + warning），不阻断预览；
   - 预览公式需与 `transitionPreview` 现有实现/后端 `compositor` 对齐。
7. **音频播放**：
   - 每个激活的音频片段（含视频联动音频）映射到一个音频播放实例；按轨道静音/独奏/片段启用过滤；
   - 应用片段 `speed/speed_curve` 的源位置与播放速率、效果 `audio_gain`、`fade_in_ms/fade_out_ms`、`audio_envelope` 音量包络，以及 `audio_crossfade` 转场增益；
   - 预览用 `<audio>`/`<video>` 音量实时随播放头更新时，注意 HTMLMediaElement `volume` 范围 0..1，正增益预览会被夹到 0dB（这是现有已知限制，可在 UI 说明）；
   - 播放/暂停/跳转时同步所有媒体元素；处理自动播放策略（首次用户交互后再播放）；`play()` 被拒绝时给出提示而非崩溃；
   - 可选提供静音/音量主控（主控用于预览，不影响导出）。
8. **播放器控制**：
   - 播放/暂停（空格）、逐帧步进（方向键可选）、拖动进度条/点击时间码定位；
   - 当前时间码与总时长显示；循环播放可选；音量/静音按钮；全屏预览可选；
   - 时间线空时显示空状态与引导；素材离线/加载失败时显示错误占位并保留时间线；
   - 播放帧率流畅性：播放期间合理节流 UI 重渲染，使用 requestAnimationFrame 驱动时钟；离开/切换项目时停止所有媒体与请求。
9. **预览与导出边界**：
   - 预览是浏览器近似渲染（受 CSS/SVG/WebGL 与后端 Pillow/NumPy 差异影响），但时间、动画、转场窗口、滤镜参数语义、音频增益与包络必须同源；
   - 任何新能力都应保证“预览可见 + 导出可见”；若视觉有差异需在验收中记录。

### 4.8 剪辑工作台：右侧检查器

右侧检查器根据选中对象类型切换；没有选中时显示空状态与快捷键提示。每个字段修改都要走对应 PATCH/写接口并处理加载/失败回滚；频繁输入（文本内容、滑块、颜色）做防抖或失焦提交，避免每键一次请求。

1. **片段检查器（Clip）**：
   - 显示素材名称/类型、轨道类型、片段 ID（可选）、时间码；
   - 通用：时间线起点、源入点、源出点、时长（秒/时间码，帧步进可用）；文本/叠加显示起点和时长；
   - `speed`（视频/音频 0.25–4.0；文本/叠加不适用）；`speed_curve` 编辑入口（见 SpeedCurveEditor：预设曲线、控制点增删/拖动、speed/easing、曲线预览、恢复 1x）；
   - `blend_mode`（视频/叠加：normal/multiply/screen/overlay/darken/lighten/color_dodge/color_burn/hard_light/soft_light/difference/exclusion/hue/saturation/color/luminosity 等以后端 schema 为准）；
   - `enabled` 开关；
   - 文本片段显示文字内容/角色/共享或独立样式入口；
   - 叠加片段显示素材、艺术字槽位、fit、混合模式、启用状态、时长；
   - **音频片段专属**：淡入/淡出（ms，且和 ≤ 片段时长）、音量包络点列表（时间 ms、增益 dB、easing）、添加点、按当前播放头添加、删除点、清除包络、包络折线图预览；“按对白闪避”按钮：读取 `GET speech-intervals`，按用户输入的 duck 深度/attack/release 生成包络点（写入 `audio_envelope`，复用 PATCH；无对白时提示）；
   - 操作按钮：分割（播放头位于片段内部时可用）、删除、解除联动（若有）；显示移动/裁剪时的约束错误。
2. **变换检查器（Transform）**：
   - 基础属性 x（px）、y（px）、scale、rotation（度）、opacity（0–1）；anchor（可选）；
   - 每个属性支持关键帧：在当前播放头相对片段本地时间添加/删除关键帧，输入值、选择 easing（linear/ease_in/ease_out/ease_in_out）；
   - 显示关键帧列表/时间标记；切换属性时展示对应动画曲线；
   - 重置变换按钮；
   - 必须与应用到 `clip/text/overlay` 的 transform 联动，并遵守值范围和关键帧数量/递增约束。
3. **滤镜检查器（Filter）**：
   - 仅视频片段/叠加层可添加滤镜（按 catalog `kind=filter` 且 `targets` 包含 video）；
   - 滤镜列表：已应用滤镜顺序、启用/禁用、参数控件（数字/百分比/枚举/颜色若 catalog 定义；具体类型由 `EffectCatalogEntry.params` 决定）、删除、清空所有滤镜；
   - 从目录添加滤镜（内置：color_correct/warm_film/mono/cool_tone/vivid/soft_blur/sharpen/warm_lut 等，以服务端 catalog 为准）；
   - 参数变化防抖提交；LUT 滤镜预览需加载 LUT 数据；展示目录加载 `errors`（manifest 错误）；
   - 不提供代码表达式编辑器（manifest 决定公式）；不提供参数关键帧。
4. **效果检查器（Effect）**：
   - 展示非滤镜核心效果：`opacity`、`audio_gain`（-60–12 dB；预览正增益会夹到 0dB）以及 `effects/catalog` 中 target 适用的其他效果；
   - 支持添加/启用/禁用/删除、参数调整；
   - 文本效果虽可被目录允许但当前预览/导出不读取，界面应避免误导或提示使用 `transform.opacity`；
   - 不允许轨道级/序列级效果；参数关键帧返回 422 时提示不支持。
5. **文字检查器（Text）**：
   - 内容编辑（自动保存防抖；空内容校验）；角色选择（subtitle/title/lower_third/caption/note）；语言/说话人（可选）；
   - 样式来源：共享样式下拉（`style_id`）或切换为“独立样式”（`text_style` 覆盖）；界面明确提示“修改共享样式会影响所有引用它的文字”；提供“编辑共享样式”与“仅当前片段独立样式”的切换；
   - 字体：系统字体列表（可维护常用字体族）+ 项目字体列表（`fonts[]`，带 `asset_id`）；选择项目字体时加载 `content_url`；若字体文件缺失给出警告并回退；
   - 字号、字重（100–900 或预设细/常规/半粗/粗/特粗）、斜体、对齐、行高、每行最大字符数、安全区宽高百分比；
   - 填充颜色/透明度、描边颜色/宽度/透明度、阴影颜色/透明度/模糊/偏移 X/Y、背景颜色/透明度/内边距；
   - 文字位置：通过父级变换（transform）或专用入口编辑 x/y；`style.position.anchor` 左/中/右；
   - 动画：预设（none/fade/slide_up/slide_down/pop）、入场时长、出场时长、位移距离、easing；关闭时恢复上次配置；共享样式动画影响引用它的所有文字；
   - 变换关键帧入口（与 TransformInspector 复用）；
   - TTS：输入文字 → `POST /editing/tts`（voice 可选，style 可选），显示生成结果（文件名/时长/音频试听）；生成后调用 `GET /editing` 同步素材池，提供“添加到时间线音频轨”入口；失败/未配置展示错误；
   - 删除文字按钮；文字片段定位到当前播放头。
6. **叠加检查器（Overlay）**：
   - 显示叠加来源：普通素材（图片/视频）或艺术字模板；
   - 艺术字槽位编辑：根据模板 `asset.art_text.slots`（`id/original/...`）渲染槽位输入，输入变化防抖；调用/预览 `POST /art-text/render` 获取 PNG（或使用本地预览），保存槽位写回 `art_text.slots`；显示模板字体/警告（缺字体、未匹配槽位等）；
   - 时长（ms）、fit（contain/cover/original）、混合模式、启用状态；
   - 滤镜/效果入口（叠加层复用滤镜链）；
   - 删除叠加片段。
7. **转场检查器（Transition）**：
   - 选中转场时显示类型、时长、对齐、参数（由 catalog 定义：枚举/数字/布尔等）并可修改/删除；
   - 未选中转场时，若当前选中片段能与同轨相邻片段形成合法切点，可创建转场：选择类型、时长（遵守 min/max）、对齐（遵守 alignments）、参数默认值；
   - 只列出适用于当前轨道类型（video/audio）的转场类型；不合法切点/余量不足时展示后端错误；
   - 同一对切点仅允许一个转场。
8. **轨道检查器（Track）**：
   - 显示当前轨道信息：名称、类型、index、状态（锁定/静音/独奏/隐藏）并可切换；
   - 列表展示序列中的标记（名称、时间、颜色、备注、关联 item）：支持编辑名称/时间/颜色/备注、删除、点击定位播放头；
   - 可显示轨道 item 数、轨道类型说明；新建/删除轨道入口（空轨道才可删）。
9. **版本面板**：
   - 命名版本：列表（名称、描述、revision、创建者、创建时间、过期时间）；创建版本（名称必填/描述可选）、恢复（二次确认）、删除（二次确认）；恢复后重新加载工程；
   - 检查点：列表（名称、创建时间、revision、会话来源）；创建检查点（可选名称）、恢复、删除；
   - 变更流：按 `since_revision` 加载最近变更（`GET /changes`），展示 revision、摘要、actor、时间；支持“加载更多”或刷新；断档（409）提示重新加载工程；
   - 版本操作成功后同步刷新编辑文档（恢复会改变当前工程 revision 与序列内容）。

### 4.9 故事板工作流

1. **展示模式**：故事板有 `mode=beats`（段落/节拍）与 `mode=shots`（精确镜头）两种：
   - `beats`：展示每个 beat 的序号、purpose、narrative_role、时长目标/范围、倾向素材/锁定素材、must_include/must_avoid、notes；可在故事板面板/左侧面板展示；支持整表编辑 beats（`PATCH /storyboards/{id}` 提交 `beats[]`，保留已有 beat ID，新增由服务端生成 `bt_` ID）；
   - `shots`：展示镜头序号、intent、时长目标/范围、status（draft/approved/rejected）、candidate_refs（素材+源区间+score/reason）、must_include/must_avoid、notes；支持新增/编辑/删除镜头、改状态；可把候选区间“放置到时间线”生成片段（调用 `add_item`）；
   - 当前 `StoryboardPanel.vue` 已支持 beats 的展示与整表保存（`saveBeats()`，提交 `PATCH /storyboards/{id}` 的 `beats[]`），也支持 shots 编辑；新前端应保持两者。
2. **创建/修改**：创建故事板时选择模式；给出名称（默认“主故事板”）、brief，shots 模式可加镜头，beats 模式需至少一个 beat；字段校验遵循服务端（beat 时长范围正数且 low≤high、总和范围与故事板范围相交等）。
3. **校验**：调用 `POST /storyboards/{id}/validate`，显示 `valid/issues/warnings`。
4. **批准与绑定**：未批准时显示“批准”按钮；批准后显示“绑定到时间线”（调用 `bind_storyboard`，`expected_revision=sequence.revision`）；已批准且已绑定时显示绑定信息；若故事板 revision 晚于 `sequence.storyboard_ref.revision`，展示“故事板已更新，时间线仍绑定旧版本”（stale）提醒。
5. **对账**：调用 `GET /sequences/{id}/storyboard-reconcile`，展示每个 shot/beat 的状态（landed/missing/deviation）、实际/目标时长、偏差、关联 item ID、缺失提示，并提供点击定位到相关片段/时间线；展示 orphan_item_ids（不在故事板绑定中的片段）；支持手动刷新。
6. **与 AI 协作**：AI 导演生成的故事板以 artifact 展示（`AgentArtifactRead.payload` / 事件中的 `director.artifact`），并在对话面板中展示 beats 摘要；Agent checkpoint 提交后正式 `storyboards[]` 更新，故事板面板刷新。

### 4.10 字幕工作流

> 文档审查注记：独立转录面板与转录导入/句段编辑接口已移除；以下为当前字幕工作流（数据模型中的 `transcripts` 仍保留，但无公开编辑接口）。

1. **字幕生成**：
   - 在字幕相关入口提供“生成字幕”操作（可选字幕轨）；提交 `POST /sequences/{sequence_id}/subtitles/generate`（请求体 `{expected_revision(序列revision), idempotency_key?}`）；
   - 后端使用实际时间线原声重新切分、转录并生成字幕片段；成功后用返回的 `created_items` / `updated_items` / `deleted_item_ids` 更新/刷新时间线与序列，并展示 `warnings`（识别失败的句段需用户校对）；
   - 生成过程中前端展示进度/忙碌状态并阻止重复提交。
2. **字幕编辑与定位**：
   - 选中字幕片段后在检查器修改文本/时间/样式（通过事务/片段编辑接口，携带序列或对象 revision）；
   - 点击字幕或时间线定位播放头；保存失败回滚并提示。
3. **字幕/文字样式编辑**：
   - 选中字幕/文字后通过 TextInspector 修改内容/独立样式/共享样式；共享样式修改调用 `PATCH /text-styles/{style_id}` 并更新所有引用片段预览；
   - 提供任务级便捷操作：设置默认字幕样式（`settings.default_text_style_id` 当前无独立写接口，可通过文本样式与文字独立样式处理，或按后端能力扩展）、修改样式预设（字体/描边/阴影/背景/安全区/动画）。
4. **SRT 导出**：调用 `GET /sequences/{sequence_id}/subtitles/export?format=srt[&track_id=]`，下载 UTF-8 文本文件；若响应带 `X-StoryForge-Warnings` 展示提示；失败给出错误。
5. **文本样式共享语义**：检查器必须提示“共享样式修改会影响所有引用该样式的文字”；切换独立/共享样式时正确处理 `style_id` 与 `text_style` 的置空（显式 `null`）。

### 4.11 版本、撤销、变更流、工作区

见 4.8 第 9 项，以及：

1. 顶栏/工具栏提供撤销按钮与快捷键（Ctrl/Cmd+Z），一次撤销对应一次服务端写操作；撤销成功用返回的完整工程替换本地状态并清理失效选中；无历史时提示。
2. 编辑器顶栏显示当前文档版本号（`project.revision`）与保存状态；版本库入口可跳转版本面板。
3. 所有恢复/删除/重命名操作有确认或撤销提示；恢复后需要重新加载效果/转场目录（通常不变但保持一致）。
4. 变更流/版本/检查点数据仅在打开对应面板时按需加载，避免每次写操作都拉全量列表；写操作成功后可使版本/变更缓存失效，下次打开面板时刷新。

### 4.12 AI 导演 / 剪辑面板与草稿模式

1. **面板入口**：工作台提供 AI 面板打开入口（抽屉/侧栏/全屏均可），不因样式重做而丢失以下状态：
   - 会话状态：首次进入项目调用 `POST /agent/sessions`；已有会话/当前 turn 时恢复（`GET /sessions/{id}` 或复用创建接口返回）；
   - 对话记录：用户消息、AI 回复、系统/导演提问、错误提示；`send` 后展示当前 turn 状态；
   - 上下文：发送消息时附带当前选中片段 ID（`selection.item_ids`）、当前播放头（`playhead_ms`）；可选附带选中素材/时间范围；支持 `mode_hint`（storyboard / shots_list / instruction）如果提供高级模式选择；
   - 幂等：每条消息生成 `client_message_id`，网络重试复用；重复响应 `duplicate=true` 不重复追加消息。
2. **Turn 交互**：
   - 运行中显示状态（排队/思考/阶段/工具执行/提交中）、停止按钮（`cancel`）、可折叠事件进度（按事件名/阶段翻译为可读动作，至少覆盖第 3.11 节事件）；不要展示模型思维链（后端也不提供）；
   - `awaiting_user`：展示导演问题（从 turn.result.question 或 `user.question` 事件提取），输入框切换为“回答”，提交到 `answers` 接口并开启新 turn；同时保留停止/丢弃草稿操作；
   - `completed`：显示 `human_summary`/结果摘要，刷新正式工程（因为阶段 checkpoint 已提交）；若为 `storyboard_preview`（只产出方案未开始剪辑）提示用户可继续说“开始剪”；
   - `partial`/`blocked`：展示未通过原因/阶段与 `human_summary`，说明哪些阶段已提交、草稿仍保留可预览或丢弃；
   - `failed`：展示 `error_message`/error_code，可重试或调整输入；
   - `cancelled`：草稿丢弃，正式文档不变；
   - 刷新/重进页面时，如果后端有活跃/未结束 turn，恢复轮询；服务重启导致 turn 中断时后端会标记终态/事件，前端应显示相应提示而非一直转圈。
3. **事件展示**：
   - 轮询 `GET /turns/{id}/events?since_seq=`（或 SSE 流）并维护 `last_seq`；去重合并增量事件；
   - 显示可折叠的“进度”列表，至少能读懂：开始处理、方案产出（storyboard/shotsList/instruction）、阶段计划、阶段开始/报告、检查点提交/跳过/失败、草稿更新（draft_revision/新增片段数）、Agent 工具调用、模型调用失败/协议重试/循环保护、回问；
   - 事件 payload 中如含 `artifact_id`，可调用 `GET /artifacts/{id}` 获取导演产物详情并展示（storyboard beats 摘要、shotsList、instruction 目标/结果等）。
4. **草稿预览模式**：
   - 当 turn 的 `draft_id` 存在或 session 有 `active_draft_id` 时：
     - 调用 `GET /drafts/{draft_id}/project`（或 timeline/brief）读取草稿投影；
     - 工作台主时间线与主预览可切换到“草稿”数据渲染，顶部展示明显草稿横幅（draft_revision、正式文档未变、可切换查看正式文档）；
     - 草稿模式下时间线/检查器为只读，不能提交正式写入；可拖动播放头预览；
     - 可显示 AI 面板内的草稿时间线缩略预览（`GET /drafts/{id}/timeline`），按轨道与时间比例绘制片段，显示片段数、总时长、beat/用户修改标识（如后端 compact 字段提供）；
     - 草稿更新事件（`draft.updated`/`draft.diff`）到达时刷新草稿投影；
     - 未运行且草稿未提交时提供“丢弃草稿”（`POST discard`，二次确认）；丢弃后切回正式文档；
     - 若正式文档被用户/其他窗口修改，Agent checkpoint 可能冲突：展示冲突提示，允许丢弃草稿或用户重新发起；系统不会自动合并；
     - 服务重启/草稿过期（404 `EDITING_DRAFT_NOT_FOUND`）时清理草稿状态，提示用户重新发起。
5. **停止/取消**：调用 `cancel` 后继续轮询到终态（或按返回更新）；确保 UI 不会在取消后卡在运行中；网络失败保留重试。
6. **会话恢复**：刷新页面后可通过 session 的 `active_draft_id`/`current_turn_id` 恢复未完成对话（聊天历史不在本仓库 API 中完整返回，前端需至少恢复当前 turn/问题/草稿状态；若产品要求持久聊天记录，需后端补充接口，当前范围不假设有历史消息接口）。

### 4.13 导出与封面

1. **导出入口**：编辑器顶栏“导出成片”；时间线为空或 `duration_ms=0` 时禁用并提示先添加素材。
2. **导出设置对话框**：
   - 画质模式：草稿（draft）/标准（standard）/高质量（high）；说明草稿模式更快更小（分辨率/码率降低）；
   - 分辨率：依据项目画幅方向给预设（16:9：1920×1080、1280×720、854×480、640×360；9:16：1080×1920、720×1280、480×854、360×640；1:1：1080×1080、720×720、480×480），并允许自定义宽高（16–8192，偶数，宽高同时提供）；
   - 帧率：可选 24/25/30/50/60 或自定义 1–120；
   - 视频码率：预设 Mbps 或自定义（100–100000 kbps），显示预估文件大小（可用 `(video_kbps + 192) * duration_s / 8` 近似，并考虑容器开销）；
   - 导出区间：可选“仅导出选区”，设置开始/结束时间（秒或时间码，可一键用播放头作为起点/终点）；校验结束 > 开始且在时间线范围内；输出时长 = 结束 - 开始；
   - 封面：三种模式：
     - 无封面（`cover=null`）；
     - 截取帧（`mode=frame, time_ms`）：可输入时间/一键用播放头，调用 `POST /renders/cover-preview` 获取 PNG 预览并展示；
     - 上传图片（`mode=image, cover_id`）：文件选择 JPG/PNG/WebP（≤32MB），调用 `POST /renders/covers` 获取 `cover_id` 并展示 `/covers/{cover_id}/file` 预览；提示会自动裁成画幅比例；
   - 提交前校验所有约束，展示输出规格摘要与预估大小。
3. **提交与轮询**：
   - `POST /renders` 返回 202 job；关闭对话框也可在后台继续，重新打开/刷新可加载 `GET /renders` 历史并恢复状态；
   - 轮询运行中任务（queued/running）进度、message；完成后展示下载成片按钮（`/renders/{job_id}/file`）、下载/查看封面（`/renders/{job_id}/cover`）、大小与分辨率；
   - 失败展示 `error` 与重试入口；页面离开/切换项目时停止轮询。
4. **渲染历史**：列表中展示最近任务：job_id、状态、进度、分辨率、创建时间；点击可查看任务详情/下载已完成文件/封面。
5. **封面导出注意**：封面来自正式文档当前 revision；若打开对话框后工程又发生修改，提交时服务端会以当时 revision 重新快照（页面应提示“导出使用提交时的工程版本”）。

### 4.14 快捷键与可访问性（功能层）

至少保留并实现以下键盘操作（输入框、文本域、可编辑区域聚焦时不触发）：

| 快捷键 | 功能 |
| --- | --- |
| 空格 | 播放 / 暂停时间线预览 |
| `S` | 在播放头处分割主选中片段（若可分割） |
| `Delete` / `Backspace` | 删除选中片段（按当前 lift/ripple 模式与范围） |
| `Ctrl/Cmd + C` | 复制选中片段（保持相对时间与轨道） |
| `Ctrl/Cmd + V` | 粘贴到播放头（一次事务提交） |
| `Ctrl/Cmd + D` | 复制选中片段到其后（多选按整块时长偏移） |
| `Ctrl/Cmd + Z` | 撤销上一步 |
| `L` | 解除主选中片段的音视频联动 |
| `M` | 在播放头添加标记 |
| `Ctrl/Cmd + 滚轮` | 时间线缩放 |
| 滚轮 | 时间线水平滚动（鼠标位于时间线区域） |
| `Esc` | 关闭菜单/弹窗/取消选择 |
| `?` | 打开快捷键说明 |

同时：

- 快捷键说明对话框内容与新前端实际快捷键一致；
- 提供必要的按钮 `aria-label`、键盘可达的菜单项、非纯颜色状态提示；
- 播放器/时间线操作需考虑焦点管理，避免快捷键误伤输入控件。

### 4.15 页面状态、错误与边界

每个页面/面板应覆盖：

1. **加载态**：首次加载骨架/加载指示；按钮操作 loading 且防重复；
2. **空态**：无项目、无素材、无分析结果、无转录/字幕、无故事板、无版本/检查点、无渲染历史、时间线为空、AI 无对话；
3. **错误态**：后端不可达、404、409 冲突/占位、422 校验、429 不涉及、500、上传 413/415、分析失败、渲染失败、素材库未配置、Agent 未配置/模型失败、SSE 断线（回退轮询）；
4. **离线/半可用**：`/health` degraded 时提醒数据库/存储问题；在线素材库不可用不影响本地素材与剪辑；工作区保存失败不影响编辑；
5. **大文件/长任务**：上传不设 30 秒短超时（应使用长超时/0，保留取消可选）；分析/渲染/Agent 使用轮询而非长连接超时；
6. **并发操作防抖**：保存中禁止重复提交/并发 PATCH；输入类控件防抖或失焦提交；同一时间只允许一个编辑写请求；
7. **离开清理**：清除定时器、轮询、SSE、Object URL、媒体元素和缩略图缓存占用；切换项目重置 store。

### 4.16 性能与资源管理

不是强制指标，但需避免明显卡顿与资源泄漏：

- 时间线缩放/滚动绘制应有合理虚拟化或裁剪（只渲染视口内元素、波形/缩略图按需加载并缓存）；
- 缩略图与波形缓存按素材 URL 维度，限制缓存条目数；卸载/切换项目时释放 blob URL 与解码资源；
- 时间线播放器维护有限数量的 `<video>`/`<audio>` 槽位，及时暂停/清理不再使用的槽位；
- 预览滤镜的 SVG/WebGL 资源在片段/效果变化时重建，避免每帧重建大量 DOM；
- 文本样式输入、颜色/滑块、包络点编辑做防抖，避免请求风暴；
- 大量素材/项目列表分页或虚拟滚动（后端项目列表暂无分页；前端可按需渲染）。

---

## 5. 前后端一致性契约

以下公式/规则决定预览是否与导出结果一致，新前端必须按同一语义实现（可复用现有前端工具函数中的逻辑，但不要凭直觉改写）。

### 5.1 时间线派生时长

- `text` / `overlay`：`duration_ms` 即时间线时长；`timeline_end_ms = timeline_start_ms + duration_ms`。
- `clip`：

```text
source_duration_ms = source.out_ms - source.in_ms
curve_area = 速度曲线积分平均速度（无曲线为 1）
timeline_duration_ms = int(source_duration_ms / (speed × curve_area) + 0.5)
timeline_end_ms = timeline_start_ms + timeline_duration_ms
```

- 时间线总时长：所有轨道所有 item `timeline_end_ms` 的最大值（空时间线为 0）。
- 前端显示/拖拽/裁剪时不要自行用四舍五入以外的公式计算时长；服务端返回的 `duration_ms`/`timeline_end_ms` 是权威值。

### 5.2 变速与速度曲线

- `SpeedCurve.points` 按 `at` 升序保存，`at` 归一化到片段内部进度 0..1，首点 0、末点 1；`speed` 是叠加在 `ClipItem.speed` 之上的倍率。
- 曲线面积使用 Simpson 积分（每段 16 个等分采样）与三次缓动（`linear/ease_in/ease_out/ease_in_out`）实现；平均速度 = 面积；实际播放倍率随时间 = `speed × 曲线瞬时倍率`。
- 源时间到时间线时间映射、时间线时间到源时间定位必须与后端一致（现有 `speedCurve.ts` 是镜像实现）；裁剪/分割后曲线保持归一化进度不变。

### 5.3 变换与关键帧

- `ItemTransform` 的 `x/y` 是画面像素偏移，原点/锚点语义见 `anchor`；`scale` 以锚点缩放；`rotation` 角度；`opacity` 与动画/效果透明度叠加；
- 属性关键帧按 `at_ms` 相对片段起点（本地时间）计算，在相邻关键帧之间按 `easing` 插值；首帧前使用首帧值、末帧后使用末帧值；
- 缓动函数 `linear`、`ease_in`、`ease_out`、`ease_in_out` 与速度曲线使用同一套三次缓动；
- 每个属性最多 200 个关键帧、严格递增、值范围与 schema 一致；预览与导出都必须使用关键帧值而不是只读静态值。

### 5.4 文字样式与动画

- 样式优先级：独立 `item.text.style` > `style_id` 对应共享样式 > `settings.default_text_style_id` > `text_styles[0]`；
- 文字内容换行/最大宽度/安全区/对齐/行高/内边距需尽量与后端文字渲染一致；字体 `asset_id` 存在时使用项目字体文件；
- 动画时间以片段本地时间计算：

```text
in_ms = min(animation.in_ms, duration)
out_ms = min(animation.out_ms, max(0, duration - in_ms))
入场进度 t_in = clamp(local_ms / in_ms, 0, 1)，按 easing 映射
出场进度 t_out = clamp((duration - local_ms) / out_ms, 0, 1)，按 easing 映射
progress = min(t_in, t_out)
```

- 预设效果：
  - `none`：opacity=1、offset_y=0、scale=1；
  - `fade`：opacity=progress；
  - `slide_up`：opacity=progress，offset_y=`distance × (1-progress)`；
  - `slide_down`：opacity=progress，offset_y=`-distance × (1-progress)`；
  - `pop`：opacity=progress，scale=`0.85 + 0.15 × progress`；
- 最终透明度 = `transform.opacity × 动画 opacity`；最终位移 = `transform 位移 + 动画 offset_y`；缩放按文字块中心叠加。

### 5.5 音频增益

- 基础音量：`audio_gain` 效果（dB 转线性），预览正增益被浏览器夹到 0 dB 的限制前端应知悉；
- 淡入/淡出（仅音频轨片段）：
  - `local_ms < fade_in_ms` 时线性 `local_ms / fade_in_ms`；
  - `local_ms > duration - fade_out_ms` 时线性 `(duration - local_ms) / fade_out_ms`；
  - 两者相乘并夹到 0..1；
- 包络（`audio_envelope`）：
  - 第一点之前使用第一点增益；最后一点之后使用最后一点增益；
  - 两点之间在 dB 域按 `easing` 插值后转线性；
  - 与淡入淡出相乘；
- 最终增益 = 基础增益 × 转场增益 × 淡入淡出 × 包络（顺序相乘；转场包络来自 `audio_crossfade`）；
- 约束：淡入+淡出 ≤ 片段时长；包络点 2–64 个（若存在）、`at_ms` 升序不重复且 ≤ 片段时长、`gain_db` -60..0；仅音频轨片段允许这些字段。

### 5.6 滤镜与 LUT

- 效果顺序按 `item.effects` 数组顺序；先颜色阶段（矩阵 → 曲线 → LUT）后空间阶段（高斯模糊/3×3 锐化）；多个同类滤镜叠加而非取第一个；
- 滤镜参数只支持静态值；表达式求值语义（变量 `r/g/b`、`p_<param>`、函数白名单、输出夹到 0..1）由服务端 manifest 定义，前端按同一语法解析（现有 `filterExpression.ts` 为镜像）；不支持坐标/时间/相邻像素/随机数；
- LUT 仅 `.cube` 3D，尺寸 2–129；前端通过 `effects/luts/{type}` 下载二进制与 `X-Lut-Size`，用 WebGL2 预览；无 LUT 时使用 SVG 滤镜（颜色矩阵/曲线/模糊/锐化）；
- 滤镜在元素 transform 之前应用；文字效果当前不生效，文字透明度用 `transform.opacity`。

### 5.7 转场

- 切点 = `to_item.timeline_start_ms`（= `from_item.timeline_end_ms`）；转场窗口按 `alignment`：
  - `center`：`[cut - d/2, cut + d/2]`；
  - `start`：`[cut, cut + d]`；
  - `end`：`[cut - d, cut]`；
- 两端必须同轨且首尾相接；同一对切点只能有一个转场；字幕轨不支持；`duration_ms` 在 catalog 类型 min/max 内；两端片段长度限制同样生效；
- 预览使用 catalog 的 `renderer.kind` 与参数语义；`dissolve/slide/wipe/zoom_dissolve/audio_crossfade` 参数默认值与范围来自服务端，前端不硬编码私有参数；
- 素材余量不足时按后端行为（源时间 clamp、冻结画面并产生 warning），不要因预览差异阻止编辑。

### 5.8 数据刷新与草稿

- 正式文档写入后以响应替换本地对应实体；需要完整投影时重新 `GET /editing`；
- 草稿只通过 `/agent/drafts/{draft_id}/*` 读取；草稿不改变正式文档的 revision、undo、change feed 和历史；
- `GET /editing` 在每次加载时会同步项目媒体/字体/转录等外部变化（如上传、TTS、素材库导入），新前端在素材库导入、TTS、上传、素材替换、删除素材后应重新同步素材池/工程；
- 版本恢复/撤销/Agent checkpoint 提交后可能大范围改变工程，必须重新拉取完整投影，不要仅靠局部 patch；
- 分析结果变更（重新分析、重建索引）后，素材卡/检索数据会更新；工作台素材池的 `analysis_status` 通过重新 `GET /editing` 或局部同步刷新。

---

## 6. 当前前端已接入与待接入能力对照

供新前端排期时参考：后端已提供但当前前端没有界面入口或只接了 API 封装的能力。

| 能力 | 后端接口 | 当前前端状态 | 新前端建议 |
| --- | --- | --- | --- |
| 项目语义检索 | `POST /projects/{id}/analysis/search` | 仅 API 封装，无 UI | 详情页增加检索面板，结果可定位时间 |
| 完整分析详情 | `GET /analysis/runs/{run_id}/detail` | 未调用 | 按需查看证据库/调试信息 |
| 素材卡 | `GET /projects/{id}/assets/cards` | 未调用 | 素材概览、AI 面板上下文、素材悬停卡 |
| 分析窗口切片 | `GET /projects/{id}/assets/{asset_id}/analysis-window` | 未调用 | 素材详情时间窗、场景/台词/声音/帧查看 |
| 序列校验 | `GET /sequences/{sequence_id}/validate` | 仅 API 封装 | 编辑器提供“检查工程”与问题列表 |
| 时间线分页 | `GET /sequences/{sequence_id}/timeline` | 未使用（使用完整工程投影） | 大工程按需分页/压缩加载 |
| Agent 操作目录 | `GET /agent/operations`、`/operations/{name}` | 未调用 | 调试/能力展示（可选） |
| 在线素材库安装记录 | `GET /asset-library/installs` | 已接入（`AssetLibraryPanel.vue`） | 面板显示滤镜/转场“已安装”状态 |
| 故事板 beats 模式编辑 | 故事板接口 + `beats[]` | 已支持（`StoryboardPanel.vue` `saveBeats()`）；AI 面板可展示 beats 摘要 | 保持 beats 列表的展示与整表编辑 |
| 导演绑定直写 | `PUT /editing/director-binding` | 未调用（Agent 内部写） | 通常只需展示 `director_binding`，无需人工写 |
| 视频/音频替换与重连 | `PUT /assets/{asset_id}/content` | 已接入（素材池菜单） | 保留，并处理 `clamp` 确认与 `affected_item_ids` |
| 艺术字渲染预览 | `POST /art-text/render` | 已接入（OverlayInspector 槽位/预览相关） | 保留并处理缓存/尺寸变化 |
| 渲染历史与封面 | `/editing/renders*` | RenderDialog 内已接入 | 保留并可在“渲染中心”页面独立展示（当前壳层导航占位未实现） |
| 分析队列独立页面 | 分析接口 | 壳层“分析队列”为占位禁用 | 可选：详情页已覆盖分析任务；若独立页面需展示跨项目队列（当前无全局接口，需后端补充或按项目聚合） |
| 多序列 UI | 文档 schema 支持 `sequences[]`，路由带 `sequence_id` | 前端固定取第一条 | 当前后端默认单序列；保持字段抽象即可，无需先做多序列 |
| 效果参数关键帧 UI | `EffectParam.mode=keyframes` | 不支持，后端拒绝 | 不实现；只做静态参数 |

---

## 7. 新前端验收清单

### A. 核心闭环（必须）

- [ ] 首页加载项目列表、搜索/筛选、创建项目（名称/画幅方向/AI 模式）、删除项目；
- [ ] 项目详情上传视频/音频/图片并显示进度与错误；列表展示素材；预览视频/图片/音频；
- [ ] 视频可开始分析、重新分析、一键分析、重建索引；轮询进度/阶段/警告/错误；展示 overall 摘要与 scenes，点击 scene 定位视频；
- [ ] 首次进入剪辑工作台成功加载/ bootstrap 工程，显示默认轨道与素材池；
- [ ] 素材池可拖拽/添加到时间线；视频可设置是否联动音频；
- [ ] 时间线可选择、移动、裁剪、分割、删除（lift/ripple）、多选、缩放/滚动、播放头定位；
- [ ] 预览可播放/暂停/跳转，视频、文字、叠加、音频联动按时间线渲染；时间线与预览一致；
- [ ] 片段检查器可修改位置/入出点/时长/速度/变速曲线/混合模式/启用状态；
- [ ] 变换检查器可修改 x/y/scale/rotation/opacity 并支持关键帧添加/删除/编辑；
- [ ] 文字检查器可编辑内容、共享/独立样式、字体/字号/颜色/描边/阴影/背景/对齐/动画，并生成 TTS 音频；
- [ ] 滤镜检查器可添加/启停/调参/删除滤镜；效果检查器支持 opacity/audio_gain；
- [ ] 叠加检查器支持图片/视频/艺术字槽位、fit、混合模式、时长；
- [ ] 转场检查器可基于 catalog 添加/修改/删除转场；
- [ ] 轨道检查器可切换锁定/静音/独奏/隐藏、管理标记；
- [ ] 导出对话框可设置画质/分辨率/帧率/码率/区间/封面并提交渲染，轮询进度后下载 MP4/封面；
- [ ] 保存状态正确：成功更新 revision，冲突进入冲突态并可刷新恢复，校验错误回滚并提示；
- [ ] 撤销按钮/快捷键可用，返回完整工程状态；
- [ ] 快捷键说明与实际快捷键一致。

### B. 高级与 AI（必须）

- [ ] 故事板面板支持 shots 模式的创建/编辑/删除/校验/批准/绑定/对账/候选放置；
- [x] 故事板面板支持 beats 模式的展示与整表编辑（`StoryboardPanel.vue` 的 `saveBeats()`；并支持对账展示）；
- [x] 字幕工作流：已移除独立转录面板与转录导入接口；当前支持基于时间线原声生成字幕、字幕片段编辑与定位播放、导出 SRT；
- [ ] 文本样式修改能同步影响所有引用该共享样式的文字，独立样式正确覆盖；
- [ ] 音频片段检查器支持淡入淡出、音量包络点增删改/清除、按对白闪避；
- [ ] 版本面板支持命名版本/检查点列表、创建、恢复、删除，支持变更流查看与断档处理；
- [ ] 工作区状态按 `client_id` 保存与恢复（播放头、缩放、滚动、选择、ripple 模式）；
- [ ] AI 面板支持发送消息（带选择/播放头上下文）、轮询事件、显示阶段/进度、回答提问、取消、丢弃草稿；
- [ ] AI 运行期间可切换到草稿投影预览（只读、横幅、draft_revision、切换正式文档），草稿更新可刷新，冲突/过期有明确处理；
- [ ] AI 产物（storyboard/shotsList/instruction）与故事板 beats 摘要可查看；
- [ ] 在线素材库可加载分类/搜索/分页/刷新/预览/导入，区分资产/字体/效果并刷新对应 UI，已导入/已安装状态正确；
- [ ] 素材替换支持文件选择、越界 422 提示与 `clamp` 重试、离线素材重连、在线素材更新。

### C. 一致性与健壮性（必须）

- [ ] 前端所有 revision 作用域正确（序列写传 `sequence.revision`，故事板写传 `storyboard.revision`，转录写传 `transcript.revision`，文档写传文档 `revision`）；
- [ ] 每个写动作有幂等键，重试复用，成功后更换；
- [ ] 冲突（409）、忙碌（503）、校验（422）、404、网络错误均有可读提示且不会破坏本地状态；
- [ ] 分析/渲染/Agent 轮询在完成、失败、取消、切换项目、卸载时正确停止；
- [ ] 预览公式与后端一致：时间线时长、速度曲线、关键帧 easing、文字动画、音频淡入淡出/包络、滤镜顺序/LUT、转场窗口；
- [ ] 播放器/缩略图/波形/媒体元素资源释放，切换项目无残留轮询/媒体播放；
- [ ] 所有空状态、加载态、错误态均有界面；
- [ ] 输入框聚焦时全局快捷键不误触发；
- [ ] 新前端在 Chrome/Edge 等现代浏览器上可用，支持 16:9/9:16/1:1 三种项目画幅。

---

## 8. 明确不在本次前端范围的事项

以下能力当前后端未实现或明确不纳入本次前端重构范围（如产品后续要求，需另行设计接口）：

- 用户登录、权限、多用户/团队协作、云端同步；
- 评论、审阅、批注、多人光标；
- 移动端/平板专属交互；
- 多序列完整编辑界面（当前工程默认单序列）；
- 效果参数关键帧 UI（后端会拒绝 `mode=keyframes`）；
- 轨道级效果、序列级效果、文字效果渲染（文字透明度请用 `transform.opacity`）；
- 结构化 `motion_graphics` 素材导入；
- 多机位、蒙版、跟踪、专业调色面板、AI 自动多模态审片、独立评测集；
- 自动冲突合并/自动重放冲突写操作；
- 独立“分析队列”“渲染中心”跨项目全局页面（当前只有项目内接口；如需要跨项目视图需后端新增聚合接口）；
- 服务多 worker、Alembic 数据库迁移、对象存储切换。

---

## 9. 后端接口覆盖索引（查漏用）

| 模块 | 对应章节 |
| --- | --- |
| 系统健康 / 设置 / 系统数据目录 | 3.1、3.14 |
| 项目与媒体 | 3.2 |
| 分析与检索 | 3.3 |
| 剪辑工程与时间线（含录音、素材改名） | 3.4、3.14 |
| 效果/转场/标记 | 3.5 |
| 故事板 | 3.6 |
| 字幕/文本样式/TTS | 3.7 |
| 素材替换/在线素材库/字体/艺术字 | 3.8 |
| 版本/检查点/变更流/工作区 | 3.9 |
| 渲染与封面 | 3.10 |
| Agent | 3.11 |

> 注：旧版按 2026-12-17 时点统计为 112 个接口；此后新增 `/api/settings/models`（4）、`/api/settings/asset-library`（3）、`/api/system/data-dir`（2）、`/api/system/shutdown`（1）、`/editing/recordings`（1）与 `PATCH /editing/assets/{asset_id}`（1），并移除了转录导入/句段修改（2）。当前准确数量以 FastAPI `/docs` 或 `backend/app/api/routes/*.py` 为准，不再硬编码总数。