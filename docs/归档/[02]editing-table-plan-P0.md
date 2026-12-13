# StoryForge 剪辑工作台 P0 开发清单

> **归档说明**：本文是历史开发清单（schema 1.0，P0 范围），不代表当前实现。当前文档见 [../architecture.md](../architecture.md)。

> 文档版本：v1.0
> 日期：2026-12-03
> 状态：待确认，确认后进入开发
> 范围：`editing/project.json` 工程文档、素材库同步、单序列视频片段编辑（添加 / 移动 / 修剪 / 分割 / 删除）、剪辑工作台前端界面、revision 并发与崩溃恢复。
> 不在范围：故事板、字幕、音频片段、转场、效果、多序列、版本/检查点、change feed、整条时间线连续播放、渲染导出、Agent 工具。
> 上游设计：`docs/[doc]editing-project-file-design.md`（工程文件设计）、`docs/[doc]editing-operation-review.md`（操作语义与 P0 工具集）。

---

## 0. P0 决策

以下是基于设计文档和当前代码的 P0 取舍，开发前请确认；如需调整，先改本节再动代码。

| 编号 | 事项 | 结论 |
|---|---|---|
| Q1 | 工程文件边界 | 一个 `project.json` 覆盖素材库 + 故事板 + 多序列；P0 只实现素材库 + 单序列 + 视频片段，其余字段写空数组 |
| Q2 | 文件形态 | `editing/project.json` + `project.json.bak` + `.project.lock`；版本/检查点快照 P1 再做 |
| Q3 | P0 编辑能力 | 添加片段、移动、左/右修剪、分割、删除；不做波纹删除、转场、字幕、音频片段 |
| Q4 | 前端入口 | 新增路由 `/projects/:projectId/editor`，项目详情页增加“进入剪辑工作台”按钮 |
| Q5 | 预览范围 | 只做“选中片段预览”：播放该片段的素材窗口；不做整条时间线连续播放 |
| Q6 | 并发策略 | 每次写操作校验 `sequence.revision`；冲突返回 409，前端提示刷新；不做自动合并/change feed |
| Q7 | 视图状态 | 播放头、缩放只存浏览器 `localStorage`，不写 `workspace/` |
| Q8 | 素材时长 | 优先取该素材 active 分析 run 的 `duration_ms`；取不到时默认加入 5 秒并给 warning |
| Q9 | 项目状态 | 首次成功编辑后把 `projects.status` 置为 `editing`；`analyzing` 期间不覆盖 |
| Q10 | 测试 | 后端 pytest；前端 `npm run type-check` + `npm run build`；暂无前端单测框架 |

---

## 1. 现状与目标

### 1.1 现状

```text
Vue 3 工作台
  → FastAPI /api
    → projects.py
      → ProjectService / MediaService
        → PostgreSQL: projects, media_files
        → LocalStorageService: storage/projects/{project_id}/
    → analysis.py
      → AnalysisService / RetrievalService
```

- 已有：项目创建、视频上传、受控媒体流、内容分析、分析摘要/场景展示。
- `storage/projects/{project_id}/editing/` 已由存储服务创建，但没有 `project.json`。
- 前端 `ProjectDetailView.vue` 是项目概览页，没有时间线。
- 数据库没有编辑文档表；P0 不改数据库表，工程文件直接落本地文件。
- 项目状态 `editing` 目前不会产生；`STATUS_META` 和流程面板已预留。

### 1.2 P0 目标

打通最小闭环：

```text
打开项目
  → 进入剪辑工作台
  → 从素材池把视频加入 V1
  → 拖动 / 修剪 / 分割 / 删除
  → 每次操作写入 project.json
  → 关闭浏览器 / 重启后端
  → 重新打开，时间线原样恢复
```

前端界面必须**从工程文档渲染**，而不是从数据库素材列表直接拼时间线。数据库只提供素材文件、分析状态和项目元信息。

### 1.3 P0 功能边界

| 能力 | P0 做 | P1 再做 |
|---|---|---|
| 工程文档 | `project.json` v1.0，素材库 + 单序列 + 视频片段 | 故事板、字幕、转录、文本样式、多序列 |
| 素材 | 视频素材同步、时长、在线状态 | 音频/图片/文本素材、评分、标签、场记、选择集 UI |
| 时间线 | V1 视频轨可编辑；A1/S1 显示为空轨 | 音频片段、字幕片段、联动组、J/L cut |
| 片段操作 | 添加、移动、左/右修剪、分割、删除（留空） | 波纹删除、跨轨移动、slip/slide/roll、变速、定格 |
| 预览 | 选中片段预览，播放头跟随 | 整条时间线连续播放、缩略图、波形 |
| 效果 | 不涉及 | 效果实例、关键帧、转场、调色 |
| 版本 | `.bak` 崩溃恢复 | 命名版本、checkpoint、change feed、workspace |
| 协作 | `expected_revision` + 409 | 变更流、自动合并、多用户 |
| 渲染 | 不做 | 预览渲染、导出、任务队列 |

---

## 2. 目标架构

```text
Vue EditorView
  │  /api/projects/{project_id}/editing
  ▼
FastAPI routes/editing.py
  │
  ▼
EditingService
  ├─ EditingStore        文件锁、读、校验、原子写、.bak 恢复
  ├─ EditingBootstrap    DB 项目/素材/分析 run → 初始 project.json
  ├─ EditingValidation   结构 + 引用 + 时间规则
  └─ EditingProjection   文档 → API DTO（去掉服务器路径）
        │
        ▼
storage/projects/{project_id}/editing/
  project.json
  project.json.bak
  .project.lock
```

职责边界：

- **工程文档**：剪辑结果的唯一可编辑真源。
- **数据库**：项目、素材文件、分析 run 的权威来源；P0 不新增表。
- **后端服务**：所有写入收口；前端和未来的 Agent 都不直接写文件。
- **前端**：只拿投影后的 DTO，不接触 `relative_path` 等服务器路径。
- **分析模块**：P0 不改分析流程，只读取 active run 的 `duration_ms`。

---

## 3. 工程文档 P0 结构

完整 schema 见 `docs/[doc]editing-project-file-design.md`。P0 只落其中一部分，其余字段必须存在但为空，保证后续 P1 不需要改 `schema_version`。

### 3.1 文件布局

```text
storage/projects/project_<id>/editing/
├── project.json          # P0 唯一可编辑文档
├── project.json.bak      # 上一次成功写入的副本
└── .project.lock         # 运行时文件锁
```

P0 不创建 `snapshots/`、`changes.jsonl`、`workspace/`、`review.json`。

### 3.2 顶层骨架

```json
{
  "schema_version": "1.0",
  "document_type": "storyforge.editing_project",
  "project_id": "project_5de29b63b75c",
  "meta": {
    "name": "毕业短片",
    "description": null,
    "status": "active",
    "revision": 1,
    "created_at": "2026-12-03T06:30:12.481Z",
    "updated_at": "2026-12-03T06:30:12.481Z",
    "created_by": "system",
    "app_version": "0.1.0",
    "last_write": null
  },
  "settings": {
    "default_fps": 30,
    "default_resolution": { "width": 1920, "height": 1080 },
    "audio_sample_rate": 48000,
    "color_space": "sdr_rec709",
    "language": "zh-CN",
    "frame_snap": true,
    "default_text_style_id": null
  },
  "assets": {
    "revision": 1,
    "items": []
  },
  "collections": [],
  "text_styles": [],
  "transcripts": [],
  "storyboards": [],
  "sequences": [],
  "extensions": {}
}
```

### 3.3 P0 实体子集

| 实体 | P0 字段 | 说明 |
|---|---|---|
| `meta` | name / description / status / revision / 时间戳 / created_by / app_version / last_write | `status` 固定 `active`；产品状态仍看数据库 |
| `settings` | default_fps / default_resolution / audio_sample_rate / color_space / language / frame_snap / default_text_style_id | 新建序列和后续 P1 使用 |
| `assets.items[]` | id / type=video / name / source / analysis / text=null / tags=[] / rating=null / flag=null / notes=[] / marked_ranges=[] / 时间戳 | `source` 含 media_id、relative_path、size_bytes、probe；P0 只同步视频 |
| `sequences[]` | id / name / revision / locked / storyboard_ref=null / format / tracks / transitions=[] / linked_groups=[] / markers=[] / effects=[] / 时间戳 | P0 只创建一条默认序列 |
| `tracks[]` | id / type / name / index / state / effects=[] / items[] | 默认 `V1`（video）、`A1`（audio）、`S1`（subtitle）；P0 只写 V1 |
| `items[]` | id / kind=clip / name=null / timeline_start_ms / speed=1.0 / enabled=true / source / linked_group_id=null / shot_id=null / effects=[] / provenance / 时间戳 | P0 只接受 `clip` |
| `transitions` / `linked_groups` / `markers` / `effects` | 空数组 | 保留结构，P1 填充 |

P0 不实现 `still` / `text` / `color` 片段，但 schema 的字段位置已经按设计文档预留；P0 的 Pydantic 模型可以暂时只定义 `ClipItem`，P1 再加判别联合。

### 3.4 ID、时间与派生值

- ID：`ast_` / `seq_` / `trk_` / `itm_` / `txn_` + 12 位小写 hex；由后端生成，前端不生成。
- 时间：整数毫秒，半开区间；`source.in_ms < source.out_ms`；`timeline_start_ms >= 0`。
- `speed`：P0 只写 `1.0`，但校验要求 `> 0`。
- 派生值不落盘：
  - `timeline_duration_ms = floor((source.out_ms - source.in_ms) / speed + 0.5)`
  - `timeline_end_ms = timeline_start_ms + timeline_duration_ms`
  - `sequence.duration_ms = max(item.timeline_end_ms)`，空序列为 0
- 时间戳：UTC ISO 8601，毫秒精度，`Z` 结尾。

### 3.5 首次打开的默认内容

`EditingBootstrap` 从数据库生成：

1. `meta.name` = `projects.name`，`meta.revision = 1`。
2. `settings` 取配置默认值。
3. 每个 `media_files` 生成一个 `ast_*`：
   - `type = "video"`；
   - `source.kind = "uploaded"`，`media_id`、`relative_path = media.file_path`、`size_bytes`；
   - `analysis.run_id` 取该 media 的 active run（`analysis_runs.is_active = true`）；
   - `analysis.status`：无 run → `missing`；run ready → `ready`；否则按 run 状态映射；
   - `analysis.duration_ms` / `source.probe.duration_ms`：有 active run 且 `duration_ms` 非空时填入；否则 `null`。
4. 创建一条默认序列：
   - 名称“主时间线”；
   - `format` 取 settings 默认 fps/分辨率/采样率/色彩空间；
   - 三条轨道：`V1`（video, index 0）、`A1`（audio, index 0）、`S1`（subtitle, index 0）；
   - `revision = 1`。
5. 写盘；`meta.last_write = null`。

已有文档再次打开时：

- 校验 schema 和引用；
- 把数据库中新上传的 `media_files` 补进 `assets.items`（按 `media_id` 去重）；
- `meta.name` 与数据库项目名同步；
- 以上任一变化才写盘并 bump 对应 revision；没有变化不写。

---

## 4. 后端改造

### 4.1 配置

P0 不新增 Python 依赖（只用标准库 + 现有 Pydantic/FastAPI/SQLAlchemy）；前端不新增 npm 依赖（只用现有 Vue/Element Plus）。

- [ ] **B1** `backend/app/core/config.py` 增加：

```dotenv
EDITING_LOCK_TIMEOUT_SECONDS=5
EDITING_MAX_DOCUMENT_MB=32
EDITING_DEFAULT_FPS=30
EDITING_DEFAULT_WIDTH=1920
EDITING_DEFAULT_HEIGHT=1080
EDITING_DEFAULT_SAMPLE_RATE=48000
EDITING_DEFAULT_COLOR_SPACE=sdr_rec709
EDITING_DEFAULT_LANGUAGE=zh-CN
```

- [ ] **B2** 增加 `editing_max_document_bytes` property。
- [ ] **B3** 更新 `backend/.env.example`，写清默认值和不建议修改的原因；P0 不需要新增数据库配置。

### 4.2 存储

- [ ] **B4** `backend/app/storage/local.py` 增加：

```python
def editing_dir(self, project_id: str) -> Path
def ensure_editing_dir(self, project_id: str) -> Path
def editing_document_path(self, project_id: str) -> Path
def editing_backup_path(self, project_id: str) -> Path
def editing_lock_path(self, project_id: str) -> Path
```

- [ ] **B5** 所有路径必须经过 `_project_dir(project_id)` 和 `PROJECT_ID_PATTERN` 校验；不得从 API 接收绝对路径。
- [ ] **B6** `create_project_structure()` 已创建 `editing/`，无需改目录列表；补测试确认。

### 4.3 文档模型

新增目录 `backend/app/editing/`：

```text
backend/app/editing/
├── __init__.py
├── ids.py            # new_id(prefix)
├── time.py           # utc_now_iso()
├── schema.py         # Pydantic 文档模型
├── validation.py     # 语义校验
├── store.py          # 文件锁 / 读 / 原子写 / .bak
├── bootstrap.py      # DB → 初始文档；同步素材
├── projection.py     # 文档 → API DTO
└── service.py        # 业务操作：add/update/split/delete
```

- [ ] **D1** `schema.py` 定义 `EditingDocument`、`EditingMeta`、`EditingSettings`、`AssetLibrary`、`EditingAsset`、`AssetSource`、`AssetProbe`、`AssetAnalysis`、`EditingSequence`、`SequenceFormat`、`EditingTrack`、`TrackState`、`ClipItem`、`ClipSource`、`Provenance`。
- [ ] **D2** P0 使用统一基类 `EditingModel`，配置 `ConfigDict(extra="allow")`：已知字段严格校验，未知字段原样保留并写回。不要用 `extra="forbid"`，否则 P1 新增字段会让旧客户端无法打开。扩展数据统一放 `extensions`。
- [ ] **D3** 编辑实体 ID 加正则约束：`^(ast|seq|trk|itm|txn)_[a-f0-9]{12}$`；数据库 ID（`project_` / `media_` / `run_`）沿用现有格式。
- [ ] **D4** `ClipItem.kind` 使用 `Literal["clip"]`；`speed` 默认 1.0；`enabled` 默认 true；`effects`、`linked_group_id`、`shot_id` 默认空/空值。
- [ ] **D5** 顶层 `collections`、`text_styles`、`transcripts`、`storyboards` 用 `list[dict]` 占位，P0 只写空数组；`extensions` 用 `dict[str, Any]`。

### 4.4 Store：锁、读、写、恢复

- [ ] **W1** 实现 `EditingStore`，构造参数：`LocalStorageService`、`lock_timeout_seconds`、`max_document_bytes`。
- [ ] **W2** 文件锁：
  - 进程内：按 `project_id` 维护 `threading.RLock`；
  - 跨进程：`editing/.project.lock`；
  - Windows 用 `msvcrt.locking(fd, LK_NBLCK, 1)` 重试（锁文件需至少写入 1 字节），POSIX 用 `fcntl.flock`；
  - 超时抛 `EditingProjectBusyError`；
  - 锁覆盖“读 → 改 → 校验 → 写”的完整窗口。
- [ ] **W3** 读取：
  - `project.json` 和 `.bak` 都不存在时由 service 走 bootstrap；只有主文件缺失但 `.bak` 存在时，按“从备份恢复”处理，不直接 bootstrap；
  - 读取前检查文件大小，超过 `max_document_bytes` 视为主文件不可用；
  - 用 `utf-8-sig` 读取（容忍手工编辑留下的 BOM），解析 `project.json`；
  - `Pydantic.model_validate`；
  - 校验 `project_id` 与路径一致；
  - 主文件任一环节失败（不存在、过大、不可解析、校验失败）时尝试 `project.json.bak`，同样检查大小/解析/校验；
  - 两者都失败抛 `EditingDocumentUnrecoverableError`；
  - 返回 `(document, recovered_from)`，`recovered_from` 为 `None` / `"backup"`。
- [ ] **W4** 原子写，签名 `write(document, *, backup_current: bool = True)`：
  1. `model_dump(mode="json")`；
  2. `json.dumps(ensure_ascii=False, indent=2, allow_nan=False)` + `\n`；
  3. 超过 `max_document_bytes` 抛 `EditingDocumentTooLargeError`；
  4. 以 UTF-8（无 BOM）、`newline="\n"` 写 `project.json.tmp.<uuid>`，flush + fsync；
  5. `backup_current=True` 且 `project.json` 存在且非空时，复制为 `project.json.bak`；空文件视为损坏、不备份；备份失败则中止，不替换主文件；
  6. `os.replace(tmp, project.json)`；Windows 上若因文件占用/杀毒出现 `PermissionError`，短暂重试一次再报错；
  7. 任一步失败清理 tmp，原文件保持不变。
- [ ] **W5** 恢复写回：从 `.bak` 恢复后，由 service 在锁内把 `meta.revision`、`sequence.revision`、`assets.revision` 都取“备份值 + 1”（P0 读不到损坏主文件的当前值，至少保证相对备份不倒退），`actor="system"`，并返回 `recovered_from="backup"` 给前端提示。恢复写回必须使用 `backup_current=False`：当前 `project.json` 是损坏文件，不能让它覆盖掉唯一一份好的 `.bak`。GET 场景单独写回；写操作场景把“恢复写回 + 本次变更”合并成一次写盘，避免两次 revision 递增。
- [ ] **W6** 清理启动时遗留的 `project.json.tmp.*`；不要删除 `.bak`。

### 4.5 Bootstrap 与素材同步

- [ ] **S1** `bootstrap.build_document(project, media_files, active_runs, settings) -> EditingDocument`。
- [ ] **S2** `bootstrap.sync_assets(document, project, media_files, active_runs) -> bool`：
  - 按 `source.media_id` 去重；
  - 只补新增 media，不删除已有 asset（素材离线保留）；
  - 刷新已有 asset 的 `analysis` 缓存与 `source.probe.duration_ms`（分析完成/重跑后素材时长要能更新）；
  - 更新 `meta.name`；
  - 只要有任何变化就更新 `meta.revision`、`meta.updated_at`；只有新增/刷新 asset 时才 `assets.revision += 1`；只改项目名不 bump `assets.revision`；
  - 后台同步**不更新** `meta.last_write`，避免覆盖用户上一次写操作的幂等键。
- [ ] **S3** 默认序列工厂：`V1` / `A1` / `S1`，`format` 取 settings；序列 `revision = 1`。
- [ ] **S4** active run 查询：`select(AnalysisRun).where(AnalysisRun.media_id == media.id, AnalysisRun.is_active.is_(True))`；P0 只取一条。`duration_ms` 为空时不猜时长。

### 4.6 EditingService 业务操作

所有写操作在同一个锁窗口内完成“确保文档存在（必要时 bootstrap）→ 读 → 校验 → 改 → 写”；不要在锁外先读后写，也不要把 `ensure_document` 和变更拆成两次加锁。

- [ ] **E1** `ensure_document(db, project) -> EditingDocument`：GET 入口，自己取锁。`project.json` 和 `.bak` 都不存在 → bootstrap；否则 `read_or_recover`（主文件坏则用 `.bak`）→ 同步素材 → 必要时写盘 → 校验。写操作用内部的 `_load_or_bootstrap_locked` 复用同一逻辑，由调用方持锁，避免嵌套加锁。
- [ ] **E2** `add_clip(...)`：
  - 校验 `asset_id` 存在且 `type=video`；
  - 目标轨道默认第一条 `video` 轨；显式传 `track_id` 时必须是 video 且属于当前序列；
  - 序列或目标轨道 `locked=true` 时拒绝写入；
  - `source_in_ms` 默认 0；已知素材时长时，`source_in_ms` 不得超过时长；
  - `source_out_ms` 默认取素材时长，取不到则 `source_in + 5000`，并产生 warning；
  - `timeline_start_ms` 默认取该轨最大 `timeline_end_ms`（追加）；
  - 新建 `itm_*`，`kind="clip"`，`speed=1.0`，`enabled=true`；
  - 校验不重叠后插入并按 `timeline_start_ms` 排序；
  - `sequence.revision += 1`、`meta.revision += 1`；
  - 写盘。
- [ ] **E3** `update_clip(...)`：
  - 支持 `timeline_start_ms` / `source_in_ms` / `source_out_ms` / `enabled` 的部分更新；
  - 至少提供一个字段；
  - 校验新范围、素材边界、同轨不重叠；
  - 左修剪由前端同时提交 `source_in_ms` 和 `timeline_start_ms`，保持右端不动；
  - 更新后按 `timeline_start_ms` 重新排序；
  - `sequence.revision += 1`、`meta.revision += 1`；写盘。
- [ ] **E4** `split_clip(...)`：
  - `at_ms` 必须严格位于片段内部；
  - `source_split = source.in_ms + round((at_ms - timeline_start_ms) * speed)`；
  - 左半保留原 `item_id`，`source.out_ms = source_split`；
  - 右半新 `itm_*`，`timeline_start_ms = at_ms`，`source.in_ms = source_split`，`source.out_ms` 保持；
  - 插入右半段后按 `timeline_start_ms` 排序；
  - 总时长不变；
  - `sequence.revision += 1`、`meta.revision += 1`；写盘。
- [ ] **E5** `delete_clip(...)`：移除片段，不移动后续片段（留空）；revision 递增；写盘。
- [ ] **E6** 并发与幂等：
  - **先检查幂等**：请求 `idempotency_key` 与 `meta.last_write.idempotency_key` 相同 → 直接返回当前投影并标记 `idempotent_replay=true`，不再校验 revision、不再写盘。重试时客户端通常还带着旧 `expected_revision`，先校验 revision 会把幂等重放误判成 409；
  - 非重放请求再校验 `expected_revision == sequence.revision`，不匹配抛 `EditingRevisionConflictError`，带 `expected/current`；
  - 成功写入时更新 `meta.last_write`：`revision`、`transaction_id`、`idempotency_key`、`actor="user"`、`result`（created/updated/deleted IDs）；同时更新 `meta.updated_at`、`sequence.updated_at` 和受影响 item 的 `created_at` / `updated_at`。
- [ ] **E7** `projection.build_projection(document, storage) -> EditingProjectRead`：
  - 去掉 `source.relative_path`、`provenance` 等内部字段；
  - 计算每个 item 的 `timeline_end_ms` / `duration_ms`；
  - 计算 sequence `duration_ms`；
  - 计算 asset `duration_ms`、`availability`（文件存在且 media 可解析 → online，否则 offline）、`analysis_status`；
  - 汇总离线素材、时长未知、源范围越界等 warning。
- [ ] **E8** `mark_project_editing(db, project)`：
  - 成功后调用；
  - 当前状态在 `created` / `uploaded` / `analyzed` 时改为 `editing`；
  - `analyzing` 时保持原状态，避免打断分析状态；
  - `db.commit()`；异常在内部捕获并只记日志，不向上抛出，也不撤销已写好的工程文件。

### 4.7 异常与处理器

- [ ] **B7** `backend/app/core/exceptions.py` 增加：
  - `EditingDocumentUnrecoverableError`
  - `EditingDocumentTooLargeError`
  - `EditingUnsupportedSchemaError`
  - `EditingValidationError`（携带 issues）
  - `EditingProjectBusyError`
  - `EditingRevisionConflictError`（携带 expected/current/sequence_id）
  - `EditingNotFoundError`（sequence/track/item/asset）
  - `EditingItemOverlapError`
  - `EditingSourceRangeError`
  - `EditingSequenceLockedError`
- [ ] **B8** `backend/app/main.py` 注册异常处理器，统一返回：

```json
{
  "detail": {
    "code": "EDITING_REVISION_CONFLICT",
    "message": "项目已被其他窗口修改，请刷新后重试",
    "expected_revision": 12,
    "current_revision": 13,
    "sequence_id": "seq_x"
  }
}
```

- [ ] **B9** HTTP 映射：

| 错误 | HTTP |
|---|---|
| 文档不可恢复 / 文档过大 / 不支持的 schema | 500 |
| 项目忙 / 序列锁定 | 503 / 409 |
| revision 冲突 | 409 |
| 片段重叠 / 源范围越界 / 非法时间 | 422 |
| sequence / track / item / asset 不存在 | 404 |
| 校验失败 | 422 |

### 4.8 API 路由

- [ ] **A1** 新增 `backend/app/api/routes/editing.py`，前缀 `/projects/{project_id}/editing`；在 `main.py` 中注册在 `projects.router` 之后。该前缀比 `/projects/{project_id}` 多一段，不会与现有项目详情路由冲突。
- [ ] **A2** 新增 `backend/app/schemas/editing.py`：请求模型 + 响应 DTO（见第 5 节）。
- [ ] **A3** 实现五个端点：

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/projects/{project_id}/editing` | 确保文档存在，返回素材 + 序列 + 警告 |
| `POST` | `/projects/{project_id}/editing/sequences/{sequence_id}/items` | 添加视频片段 |
| `PATCH` | `/projects/{project_id}/editing/sequences/{sequence_id}/items/{item_id}` | 移动 / 修剪 / 启用 |
| `POST` | `/projects/{project_id}/editing/sequences/{sequence_id}/items/{item_id}/split` | 在时间线切点分割 |
| `DELETE` | `/projects/{project_id}/editing/sequences/{sequence_id}/items/{item_id}` | 删除片段（留空） |

- [ ] **A4** `backend/app/api/deps.py` 增加 `get_editing_service()`；`backend/app/main.py` 注册 `editing.router`。
- [ ] **A5** 所有写端点成功后调用 `mark_project_editing`。
- [ ] **A6** 响应 DTO 不包含服务器路径；`relative_path` 只存在文档内部。

---

## 5. API 契约

### 5.1 `GET /api/projects/{project_id}/editing`

用于打开剪辑工作台。首次调用会创建 `project.json`。

响应：

```json
{
  "project_id": "project_5de29b63b75c",
  "project_name": "毕业短片",
  "revision": 3,
  "recovered_from": null,
  "settings": {
    "default_fps": 30,
    "default_resolution": { "width": 1920, "height": 1080 },
    "audio_sample_rate": 48000,
    "color_space": "sdr_rec709",
    "language": "zh-CN",
    "frame_snap": true
  },
  "assets": [
    {
      "id": "ast_1a2b3c4d5e01",
      "type": "video",
      "name": "采访_01.mp4",
      "media_id": "media_997c4ac46904",
      "size_bytes": 183920112,
      "duration_ms": 63420,
      "width": 1920,
      "height": 1080,
      "fps": 30,
      "has_audio": true,
      "availability": "online",
      "analysis_status": "ready",
      "tags": [],
      "rating": null
    }
  ],
  "sequences": [
    {
      "id": "seq_1a2b3c4d5e0c",
      "name": "主时间线",
      "revision": 3,
      "locked": false,
      "duration_ms": 6000,
      "format": {
        "fps": 30,
        "width": 1920,
        "height": 1080,
        "sample_rate": 48000,
        "color_space": "sdr_rec709"
      },
      "tracks": [
        {
          "id": "trk_1a2b3c4d5e0d",
          "type": "video",
          "name": "V1",
          "index": 0,
          "state": { "locked": false, "muted": false, "solo": false, "hidden": false },
          "items": [
            {
              "id": "itm_1a2b3c4d5e10",
              "kind": "clip",
              "name": null,
              "timeline_start_ms": 0,
              "timeline_end_ms": 6000,
              "duration_ms": 6000,
              "speed": 1.0,
              "enabled": true,
              "source": {
                "asset_id": "ast_1a2b3c4d5e01",
                "in_ms": 12000,
                "out_ms": 18000
              }
            }
          ]
        },
        {
          "id": "trk_1a2b3c4d5e0e",
          "type": "audio",
          "name": "A1",
          "index": 0,
          "state": { "locked": false, "muted": false, "solo": false, "hidden": false },
          "items": []
        },
        {
          "id": "trk_1a2b3c4d5e0f",
          "type": "subtitle",
          "name": "S1",
          "index": 0,
          "state": { "locked": false, "muted": false, "solo": false, "hidden": false },
          "items": []
        }
      ],
      "transitions": [],
      "markers": []
    }
  ],
  "warnings": []
}
```

规则：

- 首次 `GET` 会创建 `project.json`；之后没有素材/名称/分析缓存变化时不写盘。
- `revision` 是 `meta.revision`；序列自己的 revision 在 `sequences[].revision`。
- `assets[].duration_ms` 来自 `probe.duration_ms` 或 `analysis.duration_ms`；未知为 `null`。
- `availability` 由后端检查文件/媒体记录得出，不落盘。
- `warnings` 是字符串数组，例如“素材 xxx 时长未知，默认按 5 秒加入”。

### 5.2 `POST .../items` 添加片段

请求：

```json
{
  "asset_id": "ast_1a2b3c4d5e01",
  "track_id": "trk_1a2b3c4d5e0d",
  "timeline_start_ms": 0,
  "source_in_ms": 12000,
  "source_out_ms": 18000,
  "expected_revision": 3,
  "idempotency_key": "ui-add-01"
}
```

- `track_id` 可省略，默认第一条视频轨。
- `timeline_start_ms` 可省略，默认追加到该轨末尾。
- `source_out_ms` 可省略，默认素材时长；时长未知时用 `source_in_ms + 5000` 并返回 warning。
- `expected_revision` 必填，是序列 revision。

响应：

```json
{
  "revision": 4,
  "sequence": { "...": "完整序列投影" },
  "created_item": { "...": "新片段投影" },
  "updated_items": [],
  "deleted_item_id": null,
  "warnings": [],
  "recovered_from": null,
  "idempotent_replay": false
}
```

### 5.3 `PATCH .../items/{item_id}` 移动 / 修剪

请求（字段都可选，至少一个）：

```json
{
  "timeline_start_ms": 7200,
  "source_in_ms": 13000,
  "source_out_ms": 19000,
  "enabled": true,
  "expected_revision": 4,
  "idempotency_key": "ui-move-02"
}
```

- 左修剪：同时提交新的 `source_in_ms` 和 `timeline_start_ms`，右端保持不动。
- 右修剪：只提交 `source_out_ms`。
- 移动：只提交 `timeline_start_ms`。
- 不允许改 `track_id`（P0 不支持跨轨移动）。

响应结构同 5.2，`created_item=null`，`updated_items` 包含被改片段。

### 5.4 `POST .../items/{item_id}/split` 分割

请求：

```json
{
  "at_ms": 8200,
  "expected_revision": 4,
  "idempotency_key": "ui-split-03"
}
```

- `at_ms` 是时间线绝对时间，P0 不提供 `basis=source`。
- 必须严格位于片段内部。

响应：

```json
{
  "revision": 5,
  "sequence": { "...": "完整序列投影" },
  "created_item": { "...": "右半段" },
  "updated_items": [{ "...": "左半段" }],
  "deleted_item_id": null,
  "warnings": [],
  "recovered_from": null,
  "idempotent_replay": false
}
```

### 5.5 `DELETE .../items/{item_id}` 删除

查询参数：

```text
?expected_revision=5&idempotency_key=ui-delete-04
```

响应：

```json
{
  "revision": 6,
  "sequence": { "...": "完整序列投影" },
  "created_item": null,
  "updated_items": [],
  "deleted_item_id": "itm_1a2b3c4d5e11",
  "warnings": [],
  "recovered_from": null,
  "idempotent_replay": false
}
```

删除只移除片段，后续片段不移动；前端显示空隙。

### 5.6 错误响应

```json
{
  "detail": {
    "code": "EDITING_ITEM_OVERLAP",
    "message": "片段会与同轨已有片段重叠",
    "path": "/sequences/0/tracks/0/items/1/timeline_start_ms",
    "current_revision": 4
  }
}
```

P0 错误码：

| code | HTTP | 说明 |
|---|---|---|
| `EDITING_PROJECT_BUSY` | 503 | 项目正在被另一个写入占用 |
| `EDITING_REVISION_CONFLICT` | 409 | `expected_revision` 过期 |
| `EDITING_SEQUENCE_LOCKED` | 409 | 序列锁定 |
| `EDITING_ITEM_OVERLAP` | 422 | 同轨重叠 |
| `EDITING_SOURCE_RANGE_EXCEEDED` | 422 | 素材窗口越界 |
| `EDITING_INVALID_TIME_RANGE` | 422 | 起止非法 |
| `EDITING_ASSET_NOT_FOUND` | 404 | 素材不存在 |
| `EDITING_ITEM_NOT_FOUND` | 404 | 片段不存在 |
| `EDITING_SEQUENCE_NOT_FOUND` | 404 | 序列不存在 |
| `EDITING_TRACK_NOT_FOUND` | 404 | 轨道不存在 |
| `EDITING_VALIDATION_FAILED` | 422 | 文档校验失败（带 issues 数组） |
| `EDITING_DOC_UNRECOVERABLE` | 500 | `project.json` 和 `.bak` 都无法恢复 |
| `EDITING_DOC_TOO_LARGE` | 500 | 文档超过大小上限 |
| `EDITING_UNSUPPORTED_SCHEMA` | 500 | schema major 不支持 |

### 5.7 DTO 规则

- 不返回 `source.relative_path`、`source.sha256`、`provenance`、`meta.last_write`。
- `warnings` 只写素材名/ID 和可读原因，不写服务器路径。
- 不返回完整 `project.json`；只返回投影后的素材、序列、settings、warnings。
- 前端播放素材仍走现有 `GET /projects/{project_id}/media/{media_id}/content`。
- `assets[].media_id` 可以为 `null`（理论上 P0 不会），前端要能处理。

---

## 6. 校验与业务规则

### 6.1 文档校验

写入前和打开时都执行；`error` 阻止写入/打开，`warning` 只提示。

| 级别 | 规则 |
|---|---|
| error | `document_type` 必须是 `storyforge.editing_project` |
| error | `schema_version` major 必须是 1 |
| error | `project_id` 与请求/目录一致；`source.relative_path` 必须是项目内相对路径，不能是绝对路径或 `..` |
| error | 所有实体 ID 在文档内唯一 |
| error | `sequences` 至少一条；轨道 ID、片段 ID 唯一 |
| error | 同类型轨道 `index` 唯一；轨道 `type` 只能是 video/audio/subtitle；P0 只有 video 轨可以有 items，audio/subtitle 轨 items 必须为空 |
| error | P0 `assets[].type` 只能是 video；video asset 的 `source.media_id` / `relative_path` 必须存在；片段 `kind` 只能是 clip；`source.asset_id` 必须存在且 `type=video` |
| error | `source.in_ms >= 0`、`source.out_ms > source.in_ms`、`timeline_start_ms >= 0` |
| error | 同轨片段按 `timeline_start_ms` 升序且不重叠 |
| error | `speed > 0`；P0 只写 1.0 |
| error | `meta.revision`、`sequence.revision` >= 1 |
| error | P0 `sequences[].storyboard_ref`、`items[].linked_group_id` / `shot_id` 必须为 null；P0 顶层 `collections` / `text_styles` / `transcripts` / `storyboards` 必须为空数组；`sequences[].transitions` / `linked_groups` / `markers` / `effects`、`tracks[].effects`、`items[].effects` 必须为空数组（P1 再开放） |
| warning | 素材离线（文件不存在/媒体记录查不到） |
| warning | 素材时长未知 |
| warning | `source.out_ms` 超出已知素材时长（旧数据） |
| warning | 时间不在 `1000/fps` 帧网格上 |
| warning | 空序列 |

### 6.2 添加规则

- 序列或目标轨道 `locked=true` 时拒绝写入。
- 目标轨道必须是 video；P0 的 A1/S1 拒绝写入。
- 素材必须是 video。
- 默认追加：`timeline_start_ms = max(item.timeline_end_ms)`；空轨为 0。
- 默认时长：`source_out_ms = asset.duration_ms`；未知则 `source_in_ms + 5000`。
- 与同轨已有片段重叠 → 422。
- 添加成功后选中新片段。

### 6.3 移动 / 修剪规则

- 移动：只改 `timeline_start_ms`；不得小于 0；不得与同轨片段重叠。
- 左修剪：`source_in_ms` 增加多少，`timeline_start_ms` 同步增加多少，右端不动；`source_in_ms` 不得小于 0；新时长至少 1 帧。
- 右修剪：只改 `source_out_ms`；不得超出素材时长（已知时）；不得与下一个片段重叠；新时长至少 1 帧。
- P0 不做 slip/slide/roll；不做变速。
- 前端在拖动过程中只改本地 ghost，松手才发一次 PATCH。

### 6.4 分割规则

- `at_ms` 必须满足 `timeline_start_ms < at_ms < timeline_end_ms`。
- `source_split` 必须满足 `source.in_ms < source_split < source.out_ms`。
- 分割后两段总时长不变；左段保留原 ID，右段新 ID。
- 分割点至少距离两端 1 帧，否则 422。

### 6.5 删除规则

- 只移除片段，不移动后续片段（留空）。
- P0 不做 ripple；P1 再引入 `mode=ripple`。
- 删除后 `sequence.duration_ms` 重新按最大结束时间计算。

### 6.6 revision 与幂等

- 所有写操作（add / update / split / delete）先检查 `sequence.locked` 和目标 `track.state.locked`；锁定返回 409。
- `meta.revision`：每次成功写 `project.json` +1。
- `sequence.revision`：每次序列结构变化 +1。
- `assets.revision`：bootstrap/同步新增素材时 +1。
- 写请求必须带 `expected_revision`；不匹配 409。
- `idempotency_key`：P0 只与 `meta.last_write.idempotency_key` 比较；**先查幂等，再查 revision**。相同则返回当前投影，`idempotent_replay=true`，不再写盘。完整幂等账本 P1。
- P0 不写 `changes.jsonl`；409 只返回当前 revision，不返回字段级 diff。

### 6.7 崩溃恢复

- 正常情况下 `project.json` 是权威。
- 解析/校验失败：
  1. 尝试 `project.json.bak`；
  2. 成功则以 `meta.revision + 1` 写回，`meta.last_write.actor="system"`；
  3. 响应带 `recovered_from="backup"`；
  4. `.bak` 也失败 → `EDITING_DOC_UNRECOVERABLE`，不自动清空。
- 启动/打开时清理遗留 `project.json.tmp.*`。

---

## 7. 前端改造

### 7.1 路由与入口

- [ ] **U1** `frontend/src/router/index.ts` 增加：

```ts
{
  path: 'projects/:projectId/editor',
  name: 'project-editor',
  component: () => import('@/views/EditorView.vue'),
  meta: { title: '剪辑工作台', fullWidth: true },
}
```

- [ ] **U2** `ProjectDetailView.vue` 头部操作区增加“进入剪辑工作台”按钮：
  - 引入 `useRouter`，图标 `Scissor`（Element Plus 的实际导出名是单数 `Scissor`）；
  - 有视频时可用；
  - 点击 `router.push({ name: 'project-editor', params: { projectId } })`；
  - `hero-actions` 允许换行，避免三个按钮在窄屏溢出；
  - 流程面板备注从“剪辑和渲染还在路上”改为“剪辑工作台已开放，渲染还在路上”；
  - 第 03 步描述改为“在时间线上铺片、修剪、分割”。
- [ ] **U3** 分析完成后在内容分析面板底部增加一个次级入口“去剪辑”，减少用户找按钮的成本（可选，但建议）。
- [ ] **U4** `MainLayout.vue` 支持 `meta.fullWidth`：
  - `const route = useRoute()`；
  - `content-shell` 增加 `content-shell--full`；
  - CSS `max-width: none; padding: 22px 24px 24px;`；
  - 移动端保持现有 padding。

### 7.2 类型、API 与 Store

- [ ] **U5** 新增 `frontend/src/types/editing.ts`：

```ts
export type AssetAvailability = 'online' | 'offline'
export type AnalysisStatus = 'missing' | 'queued' | 'running' | 'ready' | 'failed'
export type SaveState = 'idle' | 'saving' | 'saved' | 'conflict' | 'error'

export interface EditingAsset {
  id: string
  type: 'video'
  name: string
  media_id: string | null
  size_bytes: number | null
  duration_ms: number | null
  width: number | null
  height: number | null
  fps: number | null
  has_audio: boolean | null
  availability: AssetAvailability
  analysis_status: AnalysisStatus
  tags: string[]
  rating: number | null
}

export interface EditingClipSource {
  asset_id: string
  in_ms: number
  out_ms: number
}

export interface EditingItem {
  id: string
  kind: 'clip'
  name: string | null
  timeline_start_ms: number
  timeline_end_ms: number
  duration_ms: number
  speed: number
  enabled: boolean
  source: EditingClipSource
}

export interface EditingTrackState { locked: boolean; muted: boolean; solo: boolean; hidden: boolean }
export interface EditingTrack { id: string; type: 'video'|'audio'|'subtitle'; name: string; index: number; state: EditingTrackState; items: EditingItem[] }
export interface EditingFormat { fps: number; width: number; height: number; sample_rate: number; color_space: string }
export interface EditingSequence { id: string; name: string; revision: number; locked: boolean; duration_ms: number; format: EditingFormat; tracks: EditingTrack[]; transitions: unknown[]; markers: unknown[] }
export interface EditingSettings {
  default_fps: number
  default_resolution: { width: number; height: number }
  audio_sample_rate: number
  color_space: string
  language: string
  frame_snap: boolean
}

export interface EditingProject { project_id: string; project_name: string; revision: number; recovered_from: 'backup' | null; settings: EditingSettings; assets: EditingAsset[]; sequences: EditingSequence[]; warnings: string[] }
export interface EditingMutationResponse { revision: number; sequence: EditingSequence; created_item: EditingItem | null; updated_items: EditingItem[]; deleted_item_id: string | null; warnings: string[]; idempotent_replay: boolean; recovered_from: 'backup' | null }
```

- [ ] **U6** 新增 `frontend/src/api/editing.ts`：

```ts
getEditingProject(projectId)
addClip(projectId, sequenceId, payload)
updateClip(projectId, sequenceId, itemId, payload)
splitClip(projectId, sequenceId, itemId, payload)
deleteClip(projectId, sequenceId, itemId, expectedRevision, idempotencyKey?)
```

- [ ] **U7** 更新 `frontend/src/api/client.ts` 的 `extractErrorMessage`：支持 `detail` 为对象时读取 `message` / `code`，避免 409/422 只显示“HTTP 409”。在 `api/editing.ts` 再导出 `parseEditingError(error)`，返回 `{ code, message, currentRevision, expectedRevision, issues }`，供 store 判断 `EDITING_REVISION_CONFLICT`。
- [ ] **U8** 新增 `frontend/src/stores/editing.ts`（Pinia）：
  - 状态：`project`、`loading`、`saving`、`saveState`、`error`、`conflict`、`selectedItemId`、`playheadMs`、`pxPerSecond`；
  - 计算：`sequence`（取 `sequences[0]`）、`selectedItem`、`selectedAsset`、`assetsById`；
  - 动作：`loadEditor`、`reload`、`addClip`、`updateClip`、`splitSelected`、`deleteSelected`、`selectItem`、`setPlayhead`、`setZoom`、`fitToSequence`；
  - 每次写操作生成 `idempotency_key = crypto.randomUUID()`；同一次操作重试时复用同一个 key；
  - 每次变更后用响应里的 `sequence` 替换本地序列，并更新 `project.revision` / `sequence.revision`；
  - 所有写请求的 `expected_revision` 取 **`sequence.revision`**，不是 `project.revision`；`project.revision` 只用于显示“版本”；
  - 只有错误码 `EDITING_REVISION_CONFLICT` 进入 `saveState='conflict'`；`EDITING_SEQUENCE_LOCKED`、`EDITING_PROJECT_BUSY` 等其它 409/503 作为普通错误提示，不显示“另一个窗口”文案。
- [ ] **U9** 新增 `frontend/src/utils/time.ts`：
  - `formatTimecode(ms, fps)` → `mm:ss:ff` 或 `mm:ss`；
  - `formatDuration(ms)`；
  - `snapToFrame(ms, fps)`；
  - `pxToMs(px, pxPerSecond)` / `msToPx(ms, pxPerSecond)`。

### 7.3 页面结构

- [ ] **U10** 新增 `frontend/src/views/EditorView.vue`：

```text
┌──────────────────────────────────────────────────────────────┐
│ ← 返回项目   毕业短片   已保存 · 版本 12        [上传视频]  │
├──────────────┬───────────────────────────────┬───────────────┤
│ 素材池       │ 预览播放器                    │ 片段检查器    │
│ [视频卡片]   │ [video]                       │ 素材 / 起点   │
│ [加入时间线] │                               │ 入点 / 出点   │
│              ├───────────────────────────────┤ 时长 / 速度   │
│              │ 时间线工具栏：分割 删除 缩放  │ [分割][删除]  │
│              │ 时间标尺                      │               │
│              │ V1 [片段][片段]               │               │
│              │ A1（下一阶段）                │               │
│              │ S1（下一阶段）                │               │
└──────────────┴───────────────────────────────┴───────────────┘
```

  - 加载中：骨架屏；
  - 加载失败：错误信息 + 重试 + 返回项目；
  - 409 冲突：顶部横幅“这个项目在另一个窗口被改过。刷新后继续。”+ 刷新按钮；
  - `recovered_from === 'backup'`：顶部横幅“工程文件损坏，已从备份恢复。请检查最近一次编辑。”；
  - 保存状态：`已保存` / `保存中…` / `保存失败`；
  - 版本号：`版本 {revision}`（meta revision）；
  - `watch` `projectId` 变化时重新 `loadEditor`；`onBeforeUnmount` 清理键盘监听和未完成请求；
  - P0 优先桌面宽度（>=1280）；窄屏允许检查器换行、时间线横向滚动，不做移动端专属布局。

- [ ] **U11** 新增 `frontend/src/components/editor/AssetPool.vue`：
  - 显示 `project.assets`；视频卡片包含名称、时长、大小、分析状态、在线状态；
  - “加入时间线”按钮；
  - `draggable=true`，`dragstart` 写入 `application/x-storyforge-asset`；
  - 离线素材禁用添加，显示“素材离线”；
  - 时长未知显示“时长未知”，仍然允许添加（默认 5 秒，后端 warning）；
  - 若 `project.warnings` 非空，素材池顶部显示最多 3 条可读提示；
  - 顶部“上传视频”按钮，复用现有上传 API，成功后 `reload()`；
  - 顶部提供“刷新素材”按钮，调用 `reload()` 同步新素材/分析状态/时长。

- [ ] **U12** 新增 `frontend/src/components/editor/TimelineCanvas.vue`：
  - 显示时间标尺、V1/A1/S1 三条轨道、片段块、播放头；
  - 轨道头固定宽度，时间线区域横向滚动；
  - 标尺按 `pxPerSecond` 计算刻度（1s/5s/10s 自适应）；
  - 片段宽度 = `duration_ms / 1000 * pxPerSecond`，左侧 = `timeline_start_ms / 1000 * pxPerSecond`；
  - V1 片段显示素材名 + 时长；A1/S1 显示“下一阶段开放”；
  - 空 V1 显示“把左边的素材拖到这里”；
  - 点击轨道/标尺设置播放头；点击片段选中；
  - 坐标换算：`contentX = clientX - laneRect.left + scrollLeft`，再除以 `pxPerSecond` 得到秒；不要直接用 `clientX`；
  - 拖拽、修剪的本地 ghost 在组件内维护，松手 emit 给父组件；
  - 接受资产拖放：`drop` 时按 x 计算时间，emit `add-asset`。

- [ ] **U13** 新增 `frontend/src/components/editor/ClipInspector.vue`：
  - 显示选中片段的素材名、时间线起点、素材入点、素材出点、时长、速度；
  - 只读展示（P0 不做数值输入框）；
  - “分割”按钮：需要播放头严格在片段内部；
  - “删除”按钮；
  - 没有选中时显示提示“点一个片段看看”。

- [ ] **U14** 新增 `frontend/src/components/editor/PreviewStage.vue`：
  - `src` 使用 `getMediaContentUrl(projectId, asset.media_id)`；
  - 切换选中片段时，等 `loadedmetadata` 后再设置 `currentTime = source.in_ms / 1000`；同一片段修剪后 `source.in_ms/out_ms` 变化时重新 seek / 暂停；
  - 播放中 `timeupdate` 更新播放头：`playhead = item.timeline_start_ms + (currentTime*1000 - source.in_ms)`，并 clamp 到片段范围；
  - 到达 `source.out_ms` 自动暂停；
  - 无选中/离线素材时显示空状态；
  - 视频加载失败显示可读错误，不阻塞时间线编辑；
  - 显示当前片段的素材窗口。

### 7.4 交互清单

- [ ] **U15** 添加片段：
  - 点击素材卡片“加入时间线”：追加到 V1 末尾；
  - 从素材卡片拖到 V1：按落点时间添加；落点会与已有片段重叠时，后端返回 422，前端提示并保持原时间线；
  - 添加成功后选中新片段，播放头移到片段起点。
- [ ] **U16** 选择与播放头：
  - 点击片段选中；
  - 点击标尺/空白轨道设置播放头；
  - 播放头落在某片段内时，自动选中该片段并 seek 到对应素材时间。
- [ ] **U17** 移动片段：
  - 按住片段主体拖动；移动超过 3px 才进入拖拽；
  - 吸附到帧网格；可吸附到相邻片段边缘/播放头（8px 阈值，可选但建议）；
  - 不允许与其他片段重叠；到边界时停住；
  - 松手后调用 PATCH，只提交 `timeline_start_ms`；
  - 保存期间显示 saving，不允许并发提交。
- [ ] **U18** 修剪片段：
  - 片段左右各 8px 手柄；
  - 左手柄：`source_in_ms` 与 `timeline_start_ms` 同增同减，右端不动；
  - 右手柄：只改 `source_out_ms`；
  - 最小 1 帧；不得超出素材时长（已知时）；不得与相邻片段重叠；
  - 松手后调用 PATCH。
- [ ] **U19** 分割：
  - 工具栏“分割”或按 `S`；
  - 要求选中片段且播放头严格在片段内部；
  - 调用 split API；成功后选中右半段或保持左半段（建议选中右半段，便于继续剪）。
- [ ] **U20** 删除：
  - 工具栏“删除”或按 `Delete` / `Backspace`；
  - 调用 DELETE；成功清空选中；后续片段不动。
- [ ] **U21** 缩放：
  - 工具栏 `-` / `+` / “适配”；
  - `pxPerSecond` 范围 20–240；
  - 存入 `localStorage`，key `storyforge.editor.zoom.{projectId}`；
  - 播放头时间尽量保持在视图中央（可选）。
- [ ] **U22** 预览：
  - 选中片段后播放器 seek 到素材入点；
  - 播放时播放头跟随；
  - 暂停/继续用原生控件；
  - P0 不实现整条时间线连续播放，UI 上要写清楚“当前为片段预览”。
- [ ] **U23** 保存状态：
  - 每次写操作 `saving → saved`；响应 `warnings` 非空时用轻提示展示；
  - 请求失败 `error`，显示后端 message；
  - 409 `conflict`，禁用编辑按钮直到 `reload()`；
  - 页面刷新/重新进入时从工程文档恢复。
- [ ] **U24** 上传视频：
  - 复用 `uploadVideo`；上传完成后 `reload()`；
  - 新素材自动出现在素材池；
  - 上传中禁用重复上传。
- [ ] **U25** 键盘：
  - `Delete` / `Backspace`：删除选中；
  - `S`：分割；
  - `Space`：播放/暂停（焦点不在输入框时；焦点在 `<video>` 控件上时交给原生播放器，不拦截）；
  - `Escape`：取消选中；
  - 焦点在 `input` / `textarea` / `select` / `contenteditable` 时不触发。

### 7.5 视觉与文案

- [ ] **U26** 沿用现有设计令牌：`--panel`、`--line`、`--ember`、`--steel`、`--butter`、`--font-mono`；不引入第二套主题。
- [ ] **U27** 时间线使用浅灰底、白色片段块、`--ember` 选中边框、`--steel` 播放头；时码用 `--font-mono`。
- [ ] **U28** 关键文案：

| 位置 | 文案 |
|---|---|
| 空素材池 | “还没有视频，先上传一段素材。” |
| 空时间线 | “时间线还是空的。把左边的素材拖到 V1。” |
| 离线素材 | “素材离线，暂时不能加入时间线。” |
| 时长未知 | “时长未知，默认按 5 秒加入，加入后再修剪。” |
| 冲突横幅 | “这个项目在另一个窗口被改过。刷新后继续。” |
| 片段预览 | “当前预览选中片段，不是整条时间线。” |
| A1/S1 | “音频/字幕轨在下一阶段开放。” |
| 保存中 | “保存中…” |
| 已保存 | “已保存” |

### 7.6 P0 前端明确不做

- 不做故事板面板、镜头卡片、覆盖率。
- 不做字幕/文本编辑、文本样式。
- 不做音频片段、音量、淡入淡出、联动组。
- 不做转场、效果、关键帧、调色。
- 不做多序列切换、序列复制/重命名。
- 不做版本列表、checkpoint、undo/redo。
- 不做整条时间线连续播放、缩略图、波形。
- 不做多选、框选、跨轨拖动、波纹删除。
- 不做导出/渲染按钮。
- 不做 Agent 对话入口。

---

## 8. 测试与验收

### 8.1 后端测试

- [ ] **T1** `backend/tests/test_editing_schema.py`：
  - 文档 roundtrip；
  - 非法 ID、revision、时间范围被拒绝；
  - 未知字段被保留并原样写回（`extra="allow"`）；
  - `kind=clip` 约束。
- [ ] **T2** `backend/tests/test_editing_store.py`：
  - 首次写创建 `project.json`；
  - 第二次写生成 `.bak`；
  - 原子写失败时原文件不变；
  - `project.json` 损坏时从 `.bak` 恢复；
  - 恢复写回后 `.bak` 仍是好的，没有被损坏的主文件覆盖；
  - 恢复后 `meta.revision` / `sequence.revision` / `assets.revision` 都等于备份值 + 1；
  - 锁超时抛 `EditingProjectBusyError`；
  - 超过大小限制被拒绝；
  - 临时文件被清理。
- [ ] **T3** `backend/tests/test_editing_bootstrap.py`：
  - 在 `conftest.py` 增加 `analysis_run` fixture（可直接构造 `AnalysisRun`，设置 `is_active=True`、`duration_ms`）；
  - 从 `project_media` 生成 1 个 asset、1 条序列、3 条轨道；
  - 再次打开不重复添加 asset；
  - 新上传 media 后同步新增 asset；
  - active analysis run 的 duration 被带入；
  - `meta.revision` / `assets.revision` 递增正确。
- [ ] **T4** `backend/tests/test_editing_service.py`：
  - 添加片段：默认追加、默认时长、源范围正确；
  - 添加重叠片段被拒绝；
  - 移动片段；移动到重叠位置被拒绝；
  - 左修剪右端不动；右修剪；越界被拒绝；
  - 分割：左右 ID、source 范围、总时长不变；
  - 删除：后续片段不动，序列时长重算；
  - revision 冲突；
  - 幂等重放不重复插入；
  - 只允许 V1 写入。
- [ ] **T5** `backend/tests/test_editing_validation.py`：
  - 缺 asset、重复 ID、负时间、空序列、轨道类型非法；
  - 离线素材 warning；时长未知 warning；帧网格 warning。
- [ ] **T6** `backend/tests/test_editing_api.py`：
  - 在 `conftest.py` 增加 `api_client` fixture：`TestClient` + 覆盖 `get_db` / `get_project_service` / `get_editing_service` / `get_storage_service`；不进入 lifespan，避免触发真实数据库和分析服务；
  - `GET` 返回 assets/sequences/settings/warnings；
  - 响应不包含 `relative_path` / `provenance`；
  - `POST` / `PATCH` / `split` / `DELETE` happy path；
  - 404 / 409 / 422 错误结构；
  - 首次写后 `projects.status == "editing"`；
  - `analyzing` 时不被覆盖。
- [ ] **T7** `backend/tests/test_storage_paths.py` 扩展：
  - `editing_document_path` / `editing_backup_path` / `editing_lock_path` 在项目目录内；
  - 非法 project_id 被拒绝；
  - 越界路径被拒绝。

### 8.2 前端检查

- [ ] **T8** `cd frontend && npm run type-check` 通过。
- [ ] **T9** `cd frontend && npm run build` 通过。
- [ ] **T10** 手工回归（见 8.3）。

### 8.3 手工验收

1. 启动后端和前端；创建项目，上传 2 个视频。
2. 打开项目详情，点击“进入剪辑工作台”。
3. 确认 `storage/projects/{project_id}/editing/project.json` 已生成；包含 2 个 assets、1 条序列、V1/A1/S1 三条轨道；`meta.revision >= 1`。
4. 从素材池添加第一个片段；再添加第二个片段；时间线上出现两个块。
5. 拖动第二个片段，确认位置变化且不会与第一个重叠。
6. 修剪第一个片段的左/右手柄，确认时长和素材入出点变化。
7. 把播放头放在第一个片段内部，点“分割”，确认变成两段，总时长不变。
8. 删除第二段，确认留下空隙，后续片段不移动。
9. 刷新浏览器，确认时间线、片段位置、素材入出点与刷新前一致；选中状态可以丢失，缩放从 `localStorage` 尽量恢复（P0 不持久化 workspace）。
10. 重启后端，再次进入剪辑工作台，确认内容仍在；`project.json` 的 `meta.revision` 没有异常回退。
11. 打开两个浏览器标签：A 移动片段后，B 用旧 revision 移动，确认 B 收到 409 冲突提示且可刷新恢复。
12. 备份并人为破坏 `project.json`，重新打开，确认从 `.bak` 恢复并提示。
13. 确认 A1/S1 显示“下一阶段开放”，没有字幕/音频/转场/效果/故事板入口。
14. 确认所有 API 响应不包含服务器路径。
15. `pytest`、`npm run type-check`、`npm run build` 全部通过。

### 8.4 验收标准

1. `project.json` 能独立解析，`document_type`、`project_id`、`schema_version` 正确。
2. 打开工作台即可从工程文档渲染素材池和时间线，不依赖前端拼数据库数据。
3. 添加、移动、修剪、分割、删除都能落盘；失败时磁盘文件不变。
4. 关闭浏览器/重启后端后，时间线内容恢复。
5. 同轨重叠、源范围越界、非法时间被拒绝，错误信息可读。
6. 两个标签页并发写，旧 revision 返回 409，不静默覆盖。
7. `project.json` 损坏时能从 `.bak` 恢复。
8. 响应 DTO 不含 `relative_path` 或其它服务器路径。
9. 项目首次编辑后状态变为 `editing`；`analyzing` 期间不被覆盖。
10. P0 明确不做的功能没有出现在界面上。

---

## 9. 实施顺序

1. **Phase 0：文档与存储底座**
   - `editing/schema.py`、`ids.py`、`time.py`；
   - `LocalStorageService` 的 editing 路径；
   - `EditingStore` 的锁、读写、`.bak`、原子替换；
   - `T1` / `T2` / `T7`。
2. **Phase 1：Bootstrap 与只读投影**
   - `bootstrap.py` 从 DB 生成/同步文档；
   - `projection.py` 输出 API DTO；
   - `GET /editing`；
   - `T3`。
3. **Phase 2：编辑操作与 API**
   - `service.py` 的 add/update/split/delete；
   - 异常与处理器；
   - `POST/PATCH/split/DELETE`；
   - `T4` / `T5` / `T6`。
4. **Phase 3：前端骨架与渲染**
   - 路由、MainLayout fullWidth、ProjectDetail 入口；
   - types/api/store；
   - EditorView + AssetPool + TimelineCanvas + ClipInspector + PreviewStage 的只读渲染；
   - `T8`。
5. **Phase 4：交互与验收**
   - 添加/选择/移动/修剪/分割/删除/缩放/预览/保存状态/冲突提示/上传；
   - 手工验收 8.3；
   - `T9` / `T10`；
   - 文档更新。

---

## 10. 本阶段明确不做

- 故事板创建/编辑/验收、镜头 `shot_id` 溯源。
- 字幕、文本片段、文本样式、转录。
- 音频素材上传、音频片段、音量、淡入淡出、联动组、J/L cut。
- 转场、效果、关键帧、调色、蒙版。
- 多序列、序列复制/重命名/嵌套。
- 波纹删除、slip/slide/roll、跨轨移动、多选、框选。
- 撤销/重做、命名版本、checkpoint、change feed、workspace 持久化。
- 整条时间线连续播放、缩略图、波形、音频表。
- 渲染、导出、任务队列。
- Agent 工具、导演 Agent、剪辑 Agent。
- 多用户、登录、权限、远程协作。
- 素材评分/标签/场记/选择集的 UI（schema 字段存在但 P0 不暴露）。
- 修改分析引擎、分析流程或数据库表。

---

## 11. 风险与注意事项

| 风险 | 影响 | 应对 |
|---|---|---|
| Windows 文件锁行为差异 | 并发写入可能绕过锁 | `msvcrt.locking` + 进程内 RLock；P0 单 uvicorn worker；测试锁超时 |
| 多 worker 部署 | 进程内锁失效 | 文件锁覆盖读改写窗口；文档注明 P0 单 Worker |
| 素材时长未知 | 片段默认 5 秒，用户可能困惑 | 前端明确提示；后端 warning；建议先分析再剪 |
| 分析完成/重跑后时长变化 | 旧片段 `source.out_ms` 可能超界 | 打开/刷新时 `sync_assets` 更新时长并给 warning；P0 不实时轮询，用户刷新即可 |
| 长素材整段加入 | 时间线块过长 | 缩放/适配；用户可立即修剪；P1 加缩略图 |
| 拖动精度 | 片段位置抖动/重叠 | 帧网格吸附 + 相邻边缘吸附；松手才提交；后端二次校验 |
| 并发标签页 | 旧 revision 覆盖 | `expected_revision` + 409；前端刷新后继续 |
| `.bak` 与主文件同时损坏 | 无法恢复 | 返回 `EDITING_DOC_UNRECOVERABLE`，不自动清空；保留现场 |
| 原子替换失败 | 写盘失败 | 清理 tmp；原文件不变；`.bak` 保留 |
| 项目状态更新失败 | 文件已写但 DB 仍是 analyzed | 只记日志；下次写操作重试；不撤销工程文件 |
| P0 schema 只支持 clip | P1 加字幕/音频需要扩展模型 | 顶层字段已预留；P1 增加 discriminated union，不改 `schema_version` major |
| 前端无单测 | 交互回归靠手工 | 8.3 验收脚本必须逐条执行；后续引入 Vitest |
| 预览不是整条时间线 | 用户误解 | UI 明确写“当前预览选中片段” |
| 上传新素材后未刷新 | 素材池不更新 | 上传成功后强制 `reload()` |

---

## 12. 关键术语

| 术语 | 含义 |
|---|---|
| 工程文档 | `editing/project.json`，剪辑结果的唯一可编辑真源 |
| 投影 | 后端把工程文档转换成前端 DTO，去掉服务器路径 |
| 素材窗口 | `source.in_ms` / `source.out_ms`，用素材内部的哪一段 |
| 时间线位置 | `timeline_start_ms`，片段放在成片第几秒 |
| 片段 | `items[]` 中的 `clip`，P0 只支持视频素材片段 |
| 序列 | 一条时间线，P0 只有一条默认序列 |
| 轨道 | 时间线的一层；P0 只有 V1 可写 |
| revision | 文档/序列/素材库的乐观并发版本 |
| `.bak` | 上一次成功写入的完整副本，崩溃恢复用 |
| 留空删除 | 删除片段但不移动后续片段，P0 的删除语义 |

---

## 13. 开发完成定义

- 第 4～7 节所有勾选项完成。
- 第 8.1 节后端测试全部通过。
- 第 8.3 节手工验收全部通过。
- `npm run type-check`、`npm run build` 通过。
- `project.json` 可独立解析，损坏时可从 `.bak` 恢复。
- 前端剪辑工作台能从工程文档渲染素材池、时间线、片段，并完成添加/移动/修剪/分割/删除。
- 所有 API 响应不含服务器路径。
- 更新 `README.md`、`docs/architecture.md`，补充剪辑工作台 P0 的入口、文件布局和 API。
- 不引入 P1 功能；不修改分析引擎和数据库表。

---

> 本清单是 P0 的实施边界。开发时如果发现某项必须超出 P0，先回到本文档确认，再决定是推迟到 P1 还是调整 P0；不要在实现中静默扩大范围。