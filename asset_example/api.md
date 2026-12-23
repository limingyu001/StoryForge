# Online Asset Library — API 文档（v1）

> 适用范围：本文档描述**外部在线素材库服务**（服务前缀 `/api/v1`）。该服务不在本仓库实现；StoryForge 本仓库只实现服务端只读代理（`/api/asset-library/*`）与项目导入。本仓库后端 API 前缀为 `/api`，以本仓库运行后的 `/docs` 为准。上游服务实现不在仓库内，Admin API 等本仓库未消费的接口无法在本仓库验证。

服务前缀：`/api/v1`

- Agent API：只读，使用 `Authorization: Bearer <AGENT_API_KEY>`。
- Admin API：管理会话（HttpOnly Cookie）+ 写请求 CSRF 头。
- 机器可读契约由上游服务生成（本仓库不包含 `shared/api-contracts/openapi.json`）。
- 上游服务运行后的交互式文档：`/docs`（Swagger UI）与 `/openapi.json`（以服务自身为准）。

---

## 1. 通用约定

### 1.1 成功响应

除索引、内容、Manifest 与目录接口外，JSON 接口统一使用：

```json
{
  "code": 200,
  "message": "success",
  "data": {}
}
```

`code` 与 HTTP 状态码一致。删除成功返回 `204 No Content`，无响应体。

以下接口**直接返回原始数据**：

| 接口 | 说明 |
| --- | --- |
| `GET /api/v1/index` | 全局索引 JSON |
| `GET /api/v1/index/{type}` | 分类索引 JSON |
| `GET /api/v1/assets/{id}/content` | 文件流或结构化 JSON |
| `GET /api/v1/assets/{id}/manifest` | 纯 Manifest JSON |
| `GET /api/v1/assets/{id}/bundle` | Manifest + 资源 Zip |
| `GET /api/v1/assets/{id}/resources/{path}` | LUT 资源流 |
| `GET /api/v1/manifests`、`/manifests/{type}` | Manifest 目录 JSON |
| `GET /api/v1/admin/assets/{id}/preview` | 预览文件流或 JSON |
| `GET /api/v1/admin/assets/{id}/download` | 下载流或 JSON |
| `GET /api/v1/admin/assets/{id}/manifest` | 纯 Manifest JSON |
| `GET /api/v1/admin/assets/{id}/bundle` | Manifest + 资源 Zip |
| `GET /api/v1/admin/assets/{id}/resources/{path}` | LUT 资源流 |

### 1.2 错误响应

```json
{
  "code": 422,
  "message": "Asset validation failed",
  "data": {
    "errors": [
      { "field": "extra.duration", "message": "Expected number" }
    ]
  }
}
```

### 1.3 HTTP 状态码

| 状态码 | 含义 |
| --- | --- |
| 200 | 请求成功 |
| 201 | 素材创建成功 |
| 202 | 异步任务已接受 |
| 204 | 删除成功 |
| 400 | 请求参数错误 |
| 401 | 未认证 / API Key 无效 / 会话失效 |
| 403 | 无权限 / CSRF 校验失败 |
| 404 | 素材、类型或任务不存在 |
| 409 | 资源冲突（例如索引重建任务已在运行） |
| 413 | 文件超过大小限制 |
| 415 | 文件格式不支持 |
| 422 | Schema / 字段校验失败 |
| 429 | 登录失败次数过多 |
| 500 | 内部错误（包括索引写入失败） |
| 503 | 服务未配置（例如管理口令未设置） |

### 1.4 素材公共字段

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | string | 全局唯一，由服务端生成（`{type}_{12位hex}`） |
| `type` | string | 已注册素材类型 |
| `kind` | `file` / `structured` | 素材形式 |
| `name` | string | 名称（必填） |
| `description` | string | 可选描述 |
| `tags` | string[] | 标签 |
| `content_url` | string | 内容获取地址（相对路径） |
| `filename` | string | 文件型素材原始文件名 |
| `format` | string | 文件型素材扩展名 |
| `mime_type` | string | 文件型素材 MIME |
| `size` | number | 文件大小（字节） |
| `extra` | object | 文件型素材的类型扩展信息 |
| `manifest_id` | string | 滤镜/转场 Manifest 的效果 ID |
| `manifest_schema` | string | `storyforge.filter/1` 或 `storyforge.transition/1` |
| `manifest_version` | string | Manifest 版本 |
| `manifest_category` | string | Manifest 分类 |
| `manifest_url` | string | 纯 Manifest 下载地址 |
| `bundle_url` | string | Manifest + 资源 Zip 下载地址 |

索引条目不含本地绝对路径；`filename/format/mime_type/size/extra` 仅在适用时出现，`manifest_*` 仅滤镜/转场出现。

### 1.5 内置素材类型

| type | 名称 | 支持形式 | 文件格式 | 预览 |
| --- | --- | --- | --- | --- |
| `bgm` | 背景音乐 | file | mp3, wav, flac, ogg, m4a | audio |
| `sfx` | 音效 | file | mp3, wav, ogg, m4a, flac | audio |
| `fonts` | 字体 | file | ttf, otf, woff, woff2 | font |
| `art_text` | 艺术字 | file | svg | image |
| `filters` | 滤镜 | structured | — | JSON（StoryForge Manifest） |
| `overlays` | 视觉叠加 | file | png, jpg, jpeg, webp, svg, mp4, webm, mov, gif | image / video |
| `transitions` | 转场 | structured | — | JSON（StoryForge Manifest） |
| `motion_graphics` | 动态图形 | file + structured | mp4, mov, webm, gif | video / JSON |

新类型只能通过后端代码注册（`app/registry/builtin.py`），不能通过后台动态创建。

自动生成的 `extra` 字段：

- `bgm` / `sfx`：`duration` 由服务端读取音频文件生成。
- `fonts`：`family` 由服务端读取字体文件生成。
- `bgm` 的 `genre` 为枚举；`bpm`、`mood` 可选。
- `fonts` 的 `style`、`weight`、`license` 可选；未提供时 `style`/`weight` 尝试从字体读取。
- `art_text` 只接受 `.svg`，字体由 SVG 内部指定，不再有字体字段。

---

## 2. Agent API（只读）

所有接口要求：

```
Authorization: Bearer <AGENT_API_KEY>
```

缺失或无效 Key 返回 `401`。

### 2.1 获取全局索引

```
GET /api/v1/index
```

返回**原始索引 JSON**：

```json
{
  "schema_version": "1.0.0",
  "generated_at": "2026-12-05T10:00:00Z",
  "asset_count": 2,
  "assets": [
    {
      "id": "bgm_xxx",
      "type": "bgm",
      "kind": "file",
      "name": "Cinematic Background",
      "description": "电影感背景音乐",
      "tags": ["cinematic"],
      "content_url": "/api/v1/assets/bgm_xxx/content",
      "filename": "cinematic_01.mp3",
      "format": "mp3",
      "mime_type": "audio/mpeg",
      "size": 5242880,
      "extra": { "duration": 120 }
    },
    {
      "id": "transitions_xxx",
      "type": "transitions",
      "kind": "structured",
      "name": "Glitch Transition",
      "description": "故障风格转场",
      "tags": ["glitch"],
      "content_url": "/api/v1/assets/transitions_xxx/content"
    }
  ]
}
```

示例：

```bash
curl -H "Authorization: Bearer $AGENT_API_KEY" \
  http://127.0.0.1:8001/api/v1/index
```

### 2.2 获取分类索引

```
GET /api/v1/index/{type}
```

只包含该类型素材。类型未注册返回 `404`。

```bash
curl -H "Authorization: Bearer $AGENT_API_KEY" \
  http://127.0.0.1:8001/api/v1/index/bgm
```

### 2.3 获取素材详情

```
GET /api/v1/assets/{id}
```

```json
{
  "code": 200,
  "message": "success",
  "data": {
    "id": "bgm_xxx",
    "type": "bgm",
    "kind": "file",
    "name": "Cinematic Background",
    "description": "电影感背景音乐",
    "tags": ["cinematic"],
    "content_url": "/api/v1/assets/bgm_xxx/content",
    "filename": "cinematic_01.mp3",
    "format": "mp3",
    "mime_type": "audio/mpeg",
    "size": 5242880,
    "extra": { "duration": 120 },
    "created_at": "2026-12-05T09:00:00Z",
    "updated_at": "2026-12-05T09:00:00Z"
  }
}
```

结构化素材详情返回公共字段与时间戳；完整业务 JSON 通过内容接口获取。

### 2.4 获取素材内容

```
GET /api/v1/assets/{id}/content
```

| 素材形式 | 返回 |
| --- | --- |
| file | 文件流，设置 `Content-Type`、`Content-Disposition`、`Content-Length` |
| structured | 完整 JSON 对象（原始 JSON 响应） |

文件流支持 HTTP Range，便于音频/视频拖动：

```
Range: bytes=0-1023
→ 206 Partial Content
Content-Range: bytes 0-1023/5242880
```

不可满足的范围返回 `416`，响应头包含 `Content-Range: bytes */<size>`。

```bash
curl -H "Authorization: Bearer $AGENT_API_KEY" \
  http://127.0.0.1:8001/api/v1/assets/bgm_xxx/content -o bgm.mp3
```

### 2.5 搜索素材

```
GET /api/v1/assets
```

查询参数：

| 参数 | 默认 | 说明 |
| --- | --- | --- |
| `page` | 1 | 页码 |
| `page_size` | 20 | 每页 1–100 |
| `type` | — | 素材类型 |
| `kind` | — | `file` / `structured` |
| `q` | — | 关键词；匹配名称、描述、标签、Manifest ID |
| `tag` | — | 标签精确匹配（不区分大小写） |
| `format` | — | 文件格式 |
| `category` | — | Manifest 分类 |
| `sort` | `name` | `name` / `type` |

返回 `{ items, total, page, page_size }` 信封。

```bash
curl -H "Authorization: Bearer $AGENT_API_KEY" \
  "http://127.0.0.1:8001/api/v1/assets?type=filters&tag=warm&q=film"
```

### 2.6 获取纯 Manifest

```
GET /api/v1/assets/{id}/manifest
```

仅滤镜/转场可用。返回原始 Manifest JSON，并带：

| Header | 说明 |
| --- | --- |
| `X-Manifest-Schema` | `storyforge.filter/1` / `storyforge.transition/1` |
| `X-Manifest-Version` | Manifest 版本 |
| `X-Manifest-SHA256` | 内容 SHA-256 |

```bash
curl -H "Authorization: Bearer $AGENT_API_KEY" \
  -o warm_film.json \
  "http://127.0.0.1:8001/api/v1/assets/filters_xxx/manifest"
```

### 2.7 Manifest 目录、Bundle 与资源

```
GET /api/v1/manifests
GET /api/v1/manifests/filters
GET /api/v1/manifests/transitions
```

目录返回原始 JSON：

```json
{
  "version": "1.1",
  "kind": "filter",
  "types": [
    {
      "type": "warm_film",
      "asset_id": "filters_xxx",
      "label": "暖调胶片",
      "version": "1.0.0",
      "source": "library",
      "kind": "filter",
      "download_url": "/api/v1/assets/filters_xxx/manifest",
      "bundle_url": "/api/v1/assets/filters_xxx/bundle",
      "sha256": "…",
      "resources": [
        {
          "path": "../luts/warm.cube",
          "url": "/api/v1/assets/filters_xxx/resources/luts/warm.cube",
          "size": 12345,
          "sha256": "…"
        }
      ]
    }
  ],
  "errors": []
}
```

Bundle 与资源：

```
GET /api/v1/assets/{id}/bundle
GET /api/v1/assets/{id}/resources/{resource_path}
```

- Bundle 为 Zip，布局与 StoryForge 素材库目录一致：`filters/<id>.json`、`luts/<name>.cube`，或 `transitions/<type>.json`。
- 资源接口返回 `.cube` 文件流，支持 Range。

### 2.8 获取素材类型

```
GET /api/v1/asset-types
```

```json
{
  "code": 200,
  "message": "success",
  "data": {
    "types": [
      {
        "type": "filters",
        "display_name": "滤镜",
        "supported_kinds": ["structured"],
        "allowed_formats": [],
        "preview_type": "json",
        "manifest_kind": "filter",
        "manifest_schema_id": "storyforge.filter/1"
      }
    ]
  }
}
```

---

## 3. Admin API

### 3.1 认证

#### 登录

```
POST /api/v1/admin/auth/login
Content-Type: application/json

{ "password": "..." }
```

成功返回并设置 HttpOnly Cookie：

```json
{
  "code": 200,
  "message": "success",
  "data": {
    "authenticated": true,
    "csrf_token": "…",
    "expires_at": "2026-12-05T22:00:00Z"
  }
}
```

- 口令由环境变量 `ADMIN_PASSWORD` / `ADMIN_PASSWORD_HASH` 配置；未配置返回 `503`。
- 连续失败超过限制（默认 5 次 / 15 分钟）返回 `429`，`data.retry_after` 为建议等待秒数。
- Cookie：`HttpOnly`、`SameSite=Lax`，`Secure` 由 `SECURE_COOKIES` 控制。

#### 检查会话

```
GET /api/v1/admin/auth/me
```

返回格式与登录成功一致（含 `csrf_token`），用于页面刷新后恢复 CSRF Token。

#### 登出

```
POST /api/v1/admin/auth/logout
X-CSRF-Token: <csrf_token>
```

清除会话与服务端 Cookie。

#### CSRF

所有 **非 GET/HEAD/OPTIONS** 的 Admin 请求必须携带：

```
X-CSRF-Token: <login 或 me 返回的 csrf_token>
```

缺失或不匹配返回 `403`。

### 3.2 素材列表

```
GET /api/v1/admin/assets
```

查询参数：

| 参数 | 默认 | 说明 |
| --- | --- | --- |
| `page` | 1 | 页码 |
| `page_size` | 20 | 每页 1–100 |
| `type` | — | 按类型筛选；未注册类型返回 404 |
| `kind` | — | `file` / `structured` |
| `name` | — | 名称包含匹配（不区分大小写） |
| `tag` | — | 标签精确匹配（不区分大小写） |

响应：

```json
{
  "code": 200,
  "message": "success",
  "data": {
    "items": [ { "id": "bgm_xxx", "type": "bgm", "kind": "file", "name": "…", "tags": [], "content_url": "…" } ],
    "total": 12,
    "page": 1,
    "page_size": 20
  }
}
```

### 3.3 素材详情

```
GET /api/v1/admin/assets/{id}
```

返回完整详情（含 `created_at` / `updated_at`），不暴露服务器路径。

### 3.4 单文件上传

```
POST /api/v1/admin/assets
Content-Type: multipart/form-data
```

文件型素材字段：

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `file` | 是 | 素材文件 |
| `type` | 是 | 素材类型 |
| `name` | 否 | 默认使用文件名（去扩展名） |
| `description` | 否 | 描述 |
| `tags` | 否 | JSON 数组字符串或逗号分隔 |
| `extra` | 否 | JSON 对象字符串；自动字段会被服务端覆盖 |

自动字段：

- `bgm` / `sfx`：`duration` 由服务端读取音频生成。
- `fonts`：`family` 由服务端读取字体生成；`style`/`weight` 未提供时也会尝试读取。
- `art_text`：只接受 `.svg`，无字体字段。

结构化素材字段（`type` 必须支持 structured）：

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `type` | 是 | 素材类型 |
| `content` | 是 | StoryForge Manifest JSON 字符串，或带 `manifest` 字段的包装对象 |
| `name` | 否 | 默认取 Manifest 的 `label` |
| `description` | 否 | 默认取 Manifest 的 `description` |
| `tags` | 否 | 会与 Manifest 的 `tags` 合并 |
| `lut` | 否 | 仅 `filters`：`.cube` 3D LUT 文件 |

也可以直接以 JSON 创建：

```
POST /api/v1/admin/assets
Content-Type: application/json

{
  "type": "filters",
  "content": {
    "schema": "storyforge.filter/1",
    "id": "warm_film",
    "label": "暖调胶片",
    "description": "轻微提亮红通道、压低蓝通道。",
    "targets": ["video"],
    "params": {
      "strength": {"label": "强度", "type": "number", "min": 0, "max": 1, "default": 1}
    },
    "renderer": {
      "kind": "color_pipeline",
      "matrix": [1.06, 0.02, 0, 0, 0.01, 0.01, 1.01, 0, 0, 0, 0, 0.01, 0.92, 0, 0, 0, 0, 0, 1, 0],
      "mix_param": "strength"
    }
  }
}
```

转场示例：

```json
{
  "type": "transitions",
  "content": {
    "schema": "storyforge.transition/1",
    "type": "soft_wipe",
    "label": "柔和擦除",
    "renderer": {"kind": "wipe"},
    "default_duration_ms": 700,
    "min_duration_ms": 200,
    "max_duration_ms": 2500,
    "params": {
      "direction": {"label": "方向", "type": "enum", "options": ["left", "right"], "default": "left"}
    }
  }
}
```

Manifest 会执行严格 Schema、表达式 AST 白名单、渲染器白名单、参数范围、时长/对齐/轨道类型校验；未知字段会被拒绝。`filters` 的 `renderer.lut` 必须存在对应 `.cube` 资源：

```bash
curl -X POST http://127.0.0.1:8001/api/v1/admin/assets \
  -H "Cookie: aol_admin_session=…" \
  -H "X-CSRF-Token: …" \
  -F "type=filters" \
  -F 'content=@warm_film.json;type=application/json' \
  -F "lut=@warm.cube"
```

上传 LUT 后，服务端会把 `renderer.lut` 规范为 `../luts/<文件名>`，并将文件保存在素材的资源目录中。仅 Manifest、无 LUT 时可直接使用 JSON 创建。

成功返回 `201` 与素材详情（含 `manifest_id`、`manifest_schema`、`manifest_url`、`bundle_url`）。

### 3.5 批量上传（异步）

```
POST /api/v1/admin/assets/batch
Content-Type: multipart/form-data
```

- `manifest`：JSON 字符串。
- 每个文件以 `file_key` 作为 multipart 字段名。
- 结构化条目使用 `content` 提交 Manifest；批量上传不支持附带 LUT 文件，带 LUT 的滤镜请使用单条上传。
- 单个条目失败不影响其他条目；整体允许部分成功。
- 每次最多 200 个条目。

Manifest：

```json
{
  "items": [
    {
      "file_key": "file_0",
      "type": "bgm",
      "name": "Cinematic Music",
      "description": "可选",
      "tags": ["cinematic"],
      "extra": { "duration": 120 }
    },
    {
      "file_key": "file_1",
      "type": "transitions",
      "content": {
        "schema": "storyforge.transition/1",
        "type": "zoom",
        "label": "Zoom",
        "renderer": { "kind": "zoom_dissolve" },
        "default_duration_ms": 900
      }
    }
  ]
}
```

带 `content` 的条目按结构化素材处理，无需上传文件；其余条目必须有对应文件。

响应 `202 Accepted`：

```json
{
  "code": 202,
  "message": "Batch upload accepted",
  "data": { "task_id": "task_…", "status": "pending", "total": 2 }
}
```

轮询 `GET /api/v1/admin/tasks/{task_id}`：

```json
{
  "id": "task_…",
  "task_type": "batch_upload",
  "status": "completed",
  "total": 2,
  "processed": 2,
  "succeeded": 1,
  "failed": 1,
  "items": [
    { "key": "file_0", "status": "succeeded", "name": "Cinematic Music", "asset_id": "bgm_…" },
    { "key": "file_1", "status": "failed", "name": "Bad", "message": "File format 'exe' is not allowed…" }
  ],
  "created_at": "…",
  "started_at": "…",
  "finished_at": "…"
}
```

任务状态：`pending` → `running` → `completed` / `failed`。

### 3.6 修改素材描述信息

```
PATCH /api/v1/admin/assets/{id}
Content-Type: application/json
```

可修改字段：`name`、`description`、`tags`、`extra`（仅文件型）。采用局部修改语义；`description: null` 清除描述。提交 `extra` 时视为**完整替换可编辑扩展属性**，自动生成字段会保留服务端值。

`bgm`/`sfx` 的 `duration`、`fonts` 的 `family` 为自动生成字段，PATCH 中提交会返回 `422`。

```json
{
  "name": "Updated Name",
  "description": "New description",
  "tags": ["cinematic", "warm"],
  "extra": { "bpm": 90, "mood": "calm" }
}
```

结构化素材会合并修改后重新执行完整 Schema 校验。

### 3.7 替换素材内容

文件型：

```
PUT /api/v1/admin/assets/{id}/content
Content-Type: multipart/form-data
X-CSRF-Token: …

file=@new.mp3
```

- 保留素材 ID 与描述信息（除非另行 PATCH）。
- 重新校验扩展名与类型规则。
- 更新文件信息与索引。
- 写入失败时自动恢复旧文件。

结构化：

```
PUT /api/v1/admin/assets/{id}/content
Content-Type: application/json

{ "content": { "schema": "storyforge.transition/1", "type": "soft_wipe", "label": "柔和擦除", "renderer": { "kind": "wipe" } } }
```

滤镜替换 LUT：

```
PUT /api/v1/admin/assets/{id}/content
Content-Type: multipart/form-data
X-CSRF-Token: …

content=@manifest.json;type=application/json
lut=@new.cube
```

未提供的公共字段（`name`、`description`、`tags`）保留原值；`id`、`type`、`created_at` 由服务端维护。Manifest 会重新执行严格校验；替换失败会回滚 Manifest 与资源文件。

### 3.8 删除素材

```
DELETE /api/v1/admin/assets/{id}
```

返回 `204`。流程：移入隔离目录 → 更新索引 → 清理隔离文件；索引更新失败时恢复原素材。

### 3.9 预览与下载

```
GET /api/v1/admin/assets/{id}/preview
GET /api/v1/admin/assets/{id}/download
GET /api/v1/admin/assets/{id}/manifest
GET /api/v1/admin/assets/{id}/bundle
GET /api/v1/admin/assets/{id}/resources/{resource_path}
```

- `preview`：文件型返回 inline 流（支持 Range）；结构化返回完整存储 JSON。
- `download`：文件型返回 attachment 流；结构化返回 JSON 附件。
- `manifest`：滤镜/转场返回纯 Manifest JSON，带 `X-Manifest-*` 响应头。
- `bundle`：返回 Zip，包含 `filters|transitions/<id>.json` 与 `luts/<name>.cube`。
- `resources`：返回 Manifest 引用的 `.cube` 文件流。
- 以上均要求有效管理会话。

### 3.10 素材类型（管理员）

```
GET /api/v1/admin/types
```

在公共类型信息基础上返回 `extra_schema`、`structured_schema`、`manifest_schema`，以及 `asset_count`，用于后台表单提示与 Schema 展示。滤镜/转场还会返回 `manifest_kind` 与 `manifest_schema_id`。

---

## 4. 系统与任务

以下接口均要求管理会话。

### 4.1 系统状态

```
GET /api/v1/admin/system/status
```

```json
{
  "code": 200,
  "message": "success",
  "data": {
    "asset_count": 12,
    "index": {
      "exists": true,
      "status": "healthy",
      "generated_at": "2026-12-05T10:00:00Z",
      "asset_count": 12,
      "counts_by_type": { "bgm": 5, "sfx": 1 },
      "schema_version": "1.0.0",
      "scanner_error_count": 0,
      "last_scan_at": "2026-12-05T10:00:00Z"
    },
    "types": [
      { "type": "bgm", "display_name": "背景音乐", "supported_kinds": ["file"], "allowed_formats": ["mp3"], "preview_type": "audio", "asset_count": 5 }
    ],
    "tasks": { "running": 0, "total": 3 }
  }
}
```

`index.status`：`healthy` / `degraded` / `missing`。

### 4.2 索引状态

```
GET /api/v1/admin/system/index-status
```

返回 `status` 对象本身。

### 4.3 扫描错误

```
GET /api/v1/admin/system/scanner-errors
```

```json
{
  "code": 200,
  "message": "success",
  "data": {
    "scanned_at": "2026-12-05T10:00:00Z",
    "count": 1,
    "errors": [
      {
        "type": "bgm",
        "path": "assets/bgm/bgm_broken",
        "code": "invalid_asset",
        "message": "Invalid JSON in …",
        "at": "2026-12-05T10:00:00Z"
      }
    ]
  }
}
```

错误路径均为相对路径，不含服务器绝对路径。无效素材不会进入索引。

### 4.4 触发全量重建

```
POST /api/v1/admin/system/reindex
```

返回 `202` 与 `task_id`。已有重建任务运行时返回 `409`。

### 4.5 任务查询

```
GET /api/v1/admin/tasks?limit=20
GET /api/v1/admin/tasks/{task_id}
```

返回任务列表或单个任务；不存在返回 `404`。

---

## 5. 索引结构

全局索引文件：`data/indexes/index.json`。分类索引：`data/indexes/{type}.json`。

```json
{
  "schema_version": "1.0.0",
  "generated_at": "2026-12-05T10:00:00Z",
  "asset_count": 2,
  "assets": []
}
```

全局索引与分类索引由同一构建逻辑生成；索引属于派生数据，损坏后可通过扫描重建。

---

## 6. 认证边界摘要

| 能力 | Agent API | Admin API |
| --- | --- | --- |
| 读取索引 / 详情 / 内容 | ✅ | ✅ |
| 搜索素材 | ✅ | ✅ |
| 读取 Manifest 目录 / Manifest / Bundle / LUT | ✅ | ✅ |
| 创建 / 修改 / 删除素材 | ❌ | ✅ |
| 触发扫描 / 重建索引 | ❌ | ✅ |
| 上传 / 批量上传 | ❌ | ✅ |
| 管理任务与系统状态 | ❌ | ✅ |

Agent API Key 只在服务端环境变量中配置，不通过任何接口返回，也不写入日志。