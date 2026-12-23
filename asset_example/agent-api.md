# Online Asset Library — 剪辑 Agent API 文档

> 适用范围：本文档描述**外部在线素材库服务**的只读 Agent API（服务前缀 `/api/v1`），该服务不在本仓库实现。StoryForge 本仓库只作为客户端/代理：前端与 Agent 走本仓库 `/api/asset-library/*` 与项目导入接口，不直接调用上游 Agent API。上游服务端实现不在仓库内，文中接口与配置只能通过上游服务核验。
>
> 版本：v1（2026-12-05）
> 适用范围：剪辑 Agent、自动选材服务、素材下载器
> 权限：只读
> 基础地址：`http://<asset-library-host>:8001/api/v1`

本文档定义素材库暴露给剪辑 Agent 的只读 HTTP 契约。剪辑 Agent 通过这组接口自行搜索素材、读取详情、下载原始内容、滤镜/转场 Manifest、Bundle 与 LUT 资源。

本文档中的接口为上游服务契约；上游服务端不在本仓库，本仓库无法验证其实现状态（本仓库只实现代理与导入）。

---

## 1. 通用约定

### 1.1 认证

除 `/healthz` 外，所有 Agent 接口都要求：

```http
Authorization: Bearer <AGENT_API_KEY>
Accept: application/json
```

- API Key 由上游服务端配置（上游约定为 `.env` 的 `AGENT_API_KEYS`，多个 Key 用逗号分隔；本仓库无此实现）。StoryForge 侧使用单个 `agent_key`，保存在 `<data_dir>/model_settings.json` 的 `asset_library` 段并由设置页维护。
- 缺失或无效 Key 返回 `401`。
- API Key 不会通过任何接口返回，也不会写入响应或日志。

### 1.2 响应格式

搜索、详情、类型等普通 JSON 接口使用统一信封：

```json
{
  "code": 200,
  "message": "success",
  "data": {}
}
```

以下接口直接返回原始数据，不包信封：

| 接口 | 返回 |
| --- | --- |
| `GET /index` | 全局索引 JSON |
| `GET /index/{type}` | 分类索引 JSON |
| `GET /manifests` | Manifest 目录 JSON |
| `GET /manifests/{type}` | 单类 Manifest 目录 JSON |
| `GET /assets/{id}/content` | 文件流或结构化 JSON |
| `GET /assets/{id}/manifest` | 纯 Manifest JSON |

错误统一返回：

```json
{
  "code": 422,
  "message": "Asset validation failed",
  "data": {
    "errors": [
      { "field": "manifest.renderer.matrix", "message": "..." }
    ]
  }
}
```

### 1.3 状态码

| 状态码 | 含义 |
| --- | --- |
| `200` | 成功 |
| `206` | Range 部分内容 |
| `401` | API Key 缺失或无效 |
| `404` | 素材、类型或 Manifest 不存在 |
| `416` | Range 越界 |
| `422` | 请求参数校验失败 |
| `500` | 服务内部错误 |
| `503` | 服务未配置（例如未设置 Agent Key） |

---

## 2. 接口总表

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| GET | `/asset-types` | 获取素材类型、支持形式、文件格式、预览方式 |
| GET | `/index` | 获取全局索引 |
| GET | `/index/{type}` | 获取某一类型的索引 |
| GET | `/assets` | 搜索、筛选、分页素材 |
| GET | `/assets/{id}` | 获取单个素材详情 |
| GET | `/assets/{id}/content` | 下载原始内容（文件流 / JSON，支持 Range） |
| GET | `/assets/{id}/manifest` | 下载纯滤镜 / 转场 Manifest |
| GET | `/assets/{id}/bundle` | 下载 Manifest + LUT 资源 Zip |
| GET | `/assets/{id}/resources/{path}` | 下载 Manifest 引用的 LUT 资源 |
| GET | `/manifests` | 获取全部 Manifest 目录 |
| GET | `/manifests/filters` | 获取滤镜 Manifest 目录 |
| GET | `/manifests/transitions` | 获取转场 Manifest 目录 |

剪辑 Agent 只需要这组只读接口，不需要也不应访问 Admin API。

---

## 3. 素材类型

| type | 名称 | 形式 | 说明 |
| --- | --- | --- | --- |
| `bgm` | 背景音乐 | file | 背景音乐、配乐 |
| `sfx` | 音效 | file | 环境音、动作音效 |
| `fonts` | 字体 | file | 字体文件 |
| `art_text` | 艺术字 | file | SVG 艺术字，字体在 SVG 内部指定 |
| `filters` | 滤镜 | structured | StoryForge 滤镜 Manifest |
| `overlays` | 视觉叠加 | file | 光效、纹理、粒子、视频叠加 |
| `transitions` | 转场 | structured | StoryForge 转场 Manifest |
| `motion_graphics` | 动态图形 | file + structured | 动态图形文件或 JSON |

Agent 不应硬编码类型列表。启动时先调用 `GET /asset-types`，根据返回的 `supported_kinds`、`allowed_formats`、`preview_type`、`manifest_kind` 决定处理方式。

### 3.1 获取类型

```http
GET /api/v1/asset-types
```

响应：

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
        "manifest_kind": "filter"
      },
      {
        "type": "bgm",
        "display_name": "背景音乐",
        "supported_kinds": ["file"],
        "allowed_formats": ["mp3", "wav", "flac", "ogg", "m4a"],
        "preview_type": "audio",
        "manifest_kind": null
      }
    ]
  }
}
```

`manifest_kind` 为 `filter` 或 `transition` 时，该类型应通过 `/manifests/*` 和 `/assets/{id}/manifest` 获取数据。

---

## 4. 搜索素材

```http
GET /api/v1/assets
```

### 4.1 查询参数

| 参数 | 类型 | 默认 | 说明 |
| --- | --- | --- | --- |
| `q` | string | — | 关键词；匹配名称、描述、标签、Manifest ID / label |
| `type` | string | — | 素材类型，如 `bgm`、`filters`、`transitions` |
| `kind` | `file` / `structured` | — | 素材形式 |
| `tag` | string | — | 标签精确匹配，不区分大小写 |
| `format` | string | — | 文件格式，如 `mp3`、`png`、`json` |
| `category` | string | — | Manifest 分类（滤镜 / 转场） |
| `page` | int | `1` | 页码 |
| `page_size` | int | `20` | 每页数量，最大 `100` |
| `sort` | string | `name` | `name` / `type` |

### 4.2 响应

```json
{
  "code": 200,
  "message": "success",
  "data": {
    "items": [
      {
        "id": "filters_ab12cd34ef56",
        "type": "filters",
        "kind": "structured",
        "name": "暖调胶片",
        "description": "轻微提亮红通道、压低蓝通道",
        "tags": ["warm", "portrait"],
        "content_url": "/api/v1/assets/filters_ab12cd34ef56/content",
        "manifest_id": "warm_film",
        "manifest_schema": "storyforge.filter/1",
        "manifest_version": "1.0.0",
        "manifest_url": "/api/v1/assets/filters_ab12cd34ef56/manifest"
      }
    ],
    "total": 1,
    "page": 1,
    "page_size": 20
  }
}
```

文件型素材还会包含 `filename`、`format`、`mime_type`、`size`、`extra`。

### 4.3 示例

```bash
# 搜索所有暖色滤镜
curl -H "Authorization: Bearer $AGENT_API_KEY" \
  "http://127.0.0.1:8001/api/v1/assets?type=filters&tag=warm&page=1&page_size=20"

# 搜索名称包含 cinematic 的背景音乐
curl -H "Authorization: Bearer $AGENT_API_KEY" \
  "http://127.0.0.1:8001/api/v1/assets?type=bgm&q=cinematic"

# 按分类搜索转场
curl -H "Authorization: Bearer $AGENT_API_KEY" \
  "http://127.0.0.1:8001/api/v1/assets?type=transitions&category=wipe"
```

---

## 5. 素材详情

```http
GET /api/v1/assets/{id}
```

响应：

```json
{
  "code": 200,
  "message": "success",
  "data": {
    "id": "filters_ab12cd34ef56",
    "type": "filters",
    "kind": "structured",
    "name": "暖调胶片",
    "description": "轻微提亮红通道、压低蓝通道",
    "tags": ["warm", "portrait"],
    "content_url": "/api/v1/assets/filters_ab12cd34ef56/content",
    "manifest_id": "warm_film",
    "manifest_schema": "storyforge.filter/1",
    "manifest_version": "1.0.0",
    "manifest_url": "/api/v1/assets/filters_ab12cd34ef56/manifest",
    "created_at": "2026-12-05T09:00:00Z",
    "updated_at": "2026-12-05T09:00:00Z"
  }
}
```

文件型素材的 `filename`、`format`、`mime_type`、`size`、`extra` 只在适用时出现。

---

## 6. 下载素材内容

```http
GET /api/v1/assets/{id}/content
```

| 素材形式 | 返回 |
| --- | --- |
| 文件型 | 文件流，设置 `Content-Type`、`Content-Disposition`、`Content-Length` |
| 结构化 | 完整结构化 JSON 文档 |

### 6.1 Range 请求

文件流支持 HTTP Range，适合音频、视频预览和分段下载：

```http
Range: bytes=0-1048575
```

响应：

```http
206 Partial Content
Content-Range: bytes 0-1048575/5242880
```

范围不可满足时返回 `416`，并带 `Content-Range: bytes */<size>`。

### 6.2 示例

```bash
# 下载完整背景音乐
curl -H "Authorization: Bearer $AGENT_API_KEY" \
  "http://127.0.0.1:8001/api/v1/assets/bgm_xxx/content" -o bgm.mp3

# 下载视频前 1MB
curl -H "Authorization: Bearer $AGENT_API_KEY" \
  -H "Range: bytes=0-1048575" \
  "http://127.0.0.1:8001/api/v1/assets/overlays_xxx/content" -o part.bin
```

---

## 7. Manifest 目录与下载

滤镜和转场是声明式 JSON Manifest。剪辑 Agent 应优先获取目录，再按 `download_url` 下载，而不是遍历全部索引。

### 7.1 获取目录

```http
GET /api/v1/manifests/filters
GET /api/v1/manifests/transitions
GET /api/v1/manifests
```

响应为原始 JSON：

```json
{
  "version": "1.1",
  "kind": "filter",
  "types": [
    {
      "type": "warm_film",
      "asset_id": "filters_ab12cd34ef56",
      "label": "暖调胶片",
      "description": "轻微提亮红通道、压低蓝通道",
      "author": "StoryForge",
      "version": "1.0.0",
      "category": "film",
      "tags": ["warm", "portrait"],
      "thumbnail": "",
      "source": "library",
      "kind": "filter",
      "params": {
        "strength": {
          "label": "强度",
          "type": "number",
          "min": 0,
          "max": 1,
          "default": 1
        }
      },
      "renderer": {
        "kind": "color_pipeline",
        "matrix": [1.06, 0.02, 0, 0, 0.01, "..."],
        "mix_param": "strength"
      },
      "download_url": "/api/v1/assets/filters_ab12cd34ef56/manifest",
      "bundle_url": "/api/v1/assets/filters_ab12cd34ef56/bundle",
      "sha256": "9f2c...",
      "resources": [
        {
          "path": "../luts/warm.cube",
          "url": "/api/v1/assets/filters_ab12cd34ef56/resources/luts/warm.cube",
          "size": 123456,
          "sha256": "4a7e..."
        }
      ]
    }
  ],
  "errors": []
}
```

字段说明：

| 字段 | 说明 |
| --- | --- |
| `type` | Manifest 的效果 ID（滤镜 `id` / 转场 `type`），即 StoryForge 的 `EffectInstance.type` / `Transition.type` |
| `asset_id` | 素材库内部 ID，用于详情、替换、删除等 |
| `label` | 面板显示名称 |
| `description` | 可选说明 |
| `author` / `version` | 素材库元数据 |
| `category` / `tags` | 分类与搜索 |
| `thumbnail` | 缩略图 URL 或相对路径，可能为空 |
| `source` | 在线素材库固定为 `library` |
| `kind` | `filter` 或 `transition` |
| `params` | 参数定义，供 Agent 生成参数控件 |
| `renderer` | 渲染器配置（滤镜为 `color_pipeline`，转场为白名单原语） |
| `download_url` | 纯 Manifest 下载地址 |
| `bundle_url` | Manifest + 全部资源 Zip 下载地址 |
| `sha256` | Manifest 内容的 SHA-256 |
| `resources` | Manifest 引用的资源；`path` 是相对 Manifest 的路径，`url` 可直接下载 |

`errors` 会列出当前无法加载的 Manifest。Agent 应跳过对应记录并记录错误，不应静默忽略。

### 7.2 下载纯 Manifest

```http
GET /api/v1/assets/{id}/manifest
```

返回可直接写入 StoryForge 素材库目录的 JSON：

```text
ASSET_LIBRARY_DIR/filters/<id>.json
ASSET_LIBRARY_DIR/transitions/<type>.json
```

响应头：

| Header | 说明 |
| --- | --- |
| `Content-Type` | `application/json; charset=utf-8` |
| `Content-Disposition` | `attachment; filename="<manifest-id>.json"` |
| `X-Manifest-Schema` | `storyforge.filter/1` 或 `storyforge.transition/1` |
| `X-Manifest-Version` | Manifest 的 `version` |
| `X-Manifest-SHA256` | 文件内容 SHA-256 |

示例：

```bash
curl -H "Authorization: Bearer $AGENT_API_KEY" \
  -D warm_film.headers \
  -o warm_film.json \
  "http://127.0.0.1:8001/api/v1/assets/filters_ab12cd34ef56/manifest"
```

### 7.3 下载 Bundle（含 LUT）

```http
GET /api/v1/assets/{id}/bundle
```

返回 Zip，目录结构与 StoryForge 素材库一致：

```text
filters/<manifest-id>.json
luts/<name>.cube
```

或：

```text
transitions/<type>.json
```

Bundle 内的 Manifest 已是纯 Manifest，`renderer.lut` 保持 `../luts/<name>.cube` 的相对路径，可直接解压到 `ASSET_LIBRARY_DIR`。

### 7.4 单独下载 LUT 资源

```http
GET /api/v1/assets/{id}/resources/luts/warm.cube
```

返回 `.cube` 文件流，支持 Range。路径来自目录记录中的 `resources[].url`，不要自行拼接未知路径。

### 7.5 下载后校验

下载完成后，Agent 应使用目录中的 `sha256` 或响应头 `X-Manifest-SHA256` 校验：

```bash
sha256sum warm_film.json
```

LUT 资源使用目录中 `resources[].sha256` 校验。校验一致后再写入 StoryForge 的 `ASSET_LIBRARY_DIR`。Manifest 只能是数据，不包含可执行代码。

---

## 8. 索引接口

索引适合一次性拉取全量元数据并在 Agent 侧缓存、离线筛选。

### 8.1 全局索引

```http
GET /api/v1/index
```

返回原始 JSON：

```json
{
  "schema_version": "1.0.0",
  "generated_at": "2026-12-05T10:00:00Z",
  "asset_count": 2,
  "assets": [
    {
      "id": "filters_ab12cd34ef56",
      "type": "filters",
      "kind": "structured",
      "name": "暖调胶片",
      "description": "轻微提亮红通道、压低蓝通道",
      "tags": ["warm"],
      "content_url": "/api/v1/assets/filters_ab12cd34ef56/content",
      "manifest_id": "warm_film",
      "manifest_schema": "storyforge.filter/1",
      "manifest_version": "1.0.0",
      "manifest_url": "/api/v1/assets/filters_ab12cd34ef56/manifest"
    }
  ]
}
```

### 8.2 分类索引

```http
GET /api/v1/index/{type}
```

只包含该类型素材。类型未注册返回 `404`。

```bash
curl -H "Authorization: Bearer $AGENT_API_KEY" \
  "http://127.0.0.1:8001/api/v1/index/filters"
```

### 8.3 使用建议

- 素材量较小：启动时拉取 `/index`，本地缓存并按 `type`、`tags`、`name` 筛选。
- 素材量较大或需要实时结果：使用 `/assets` 搜索接口。
- 索引是派生数据，不包含服务器本地路径，可以安全缓存。

---

## 9. 错误处理

错误响应示例：

```json
{
  "code": 404,
  "message": "Asset not found: filters_xxx",
  "data": {}
}
```

校验错误示例：

```json
{
  "code": 422,
  "message": "Manifest validation failed",
  "data": {
    "errors": [
      {
        "field": "manifest.renderer.matrix.0",
        "message": "Expression syntax error: invalid syntax"
      }
    ]
  }
}
```

Agent 处理建议：

| 情况 | 建议 |
| --- | --- |
| `401` | 停止请求，检查 Key 配置，不要重试到死循环 |
| `404` | 素材已被删除或 ID 错误，刷新索引后重试 |
| `416` | 重新读取文件大小，调整 Range |
| `422` | 请求参数错误，修正后重试 |
| `500` | 指数退避后重试；连续失败应告警 |
| `503` | 服务未配置 Agent Key 或未就绪，等待运维处理 |

---

## 10. 推荐调用流程

```text
1. GET /asset-types
      确认类型、格式与 manifest_kind

2. 选择素材：
   a) 全量缓存：GET /index 或 GET /index/{type}
   b) 按条件搜索：GET /assets?type=...&q=...&tag=...

3. 获取详情：GET /assets/{id}

4. 下载：
   - 滤镜 / 转场：GET /manifests/{type} → GET /assets/{id}/bundle（推荐）
     或 GET /assets/{id}/manifest + 按需下载 resources[].url
   - 其它文件型：GET /assets/{id}/content
   - 结构化 JSON：GET /assets/{id}/content

5. 校验：
   - Manifest：比对 sha256
   - LUT：比对 resources[].sha256
   - 媒体文件：按 Content-Length / Range 校验完整性
```

最小示例：搜索并下载一个滤镜 Manifest。

```bash
# 1. 搜索
curl -H "Authorization: Bearer $AGENT_API_KEY" \
  "http://127.0.0.1:8001/api/v1/assets?type=filters&q=warm"

# 2. 从结果中取 id 与 manifest_url，下载
curl -H "Authorization: Bearer $AGENT_API_KEY" \
  -o warm_film.json \
  "http://127.0.0.1:8001/api/v1/assets/filters_ab12cd34ef56/manifest"
```

---

## 11. 暴露边界与安全

只向剪辑 Agent 暴露以下只读接口：

```text
GET /api/v1/asset-types
GET /api/v1/index
GET /api/v1/index/{type}
GET /api/v1/assets
GET /api/v1/assets/{id}
GET /api/v1/assets/{id}/content
GET /api/v1/assets/{id}/manifest
GET /api/v1/assets/{id}/bundle
GET /api/v1/assets/{id}/resources/{path}
GET /api/v1/manifests
GET /api/v1/manifests/{type}
```

不要暴露：

- 所有 `/api/v1/admin/*` 接口。
- 上传、编辑、替换、删除、重建索引等写操作。
- `AGENT_API_KEYS`、`ADMIN_PASSWORD`、`ADMIN_PASSWORD_HASH` 等配置值。

建议在反向代理层额外配置：

- 仅允许内网或可信网段访问。
- 对 Agent Key 做访问日志审计（不要记录完整 Key）。
- 按 Agent 实例配置独立 Key，便于轮换和吊销。
- 根据实际并发配置请求限流。

---

## 12. 字段附录

### 12.1 搜索 / 索引条目

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | string | 素材库内部 ID |
| `type` | string | 素材类型 |
| `kind` | `file` / `structured` | 素材形式 |
| `name` | string | 名称 |
| `description` | string | 可选描述 |
| `tags` | string[] | 标签 |
| `content_url` | string | 原始内容地址 |
| `filename` | string | 文件型素材原始文件名 |
| `format` | string | 文件型素材扩展名 |
| `mime_type` | string | 文件型素材 MIME |
| `size` | number | 文件大小（字节） |
| `extra` | object | 文件型素材的类型扩展信息 |
| `manifest_id` | string | Manifest 效果 ID（仅滤镜/转场） |
| `manifest_schema` | string | Manifest Schema（仅滤镜/转场） |
| `manifest_version` | string | Manifest 版本（仅滤镜/转场） |
| `manifest_category` | string | Manifest 分类（仅滤镜/转场） |
| `manifest_url` | string | 纯 Manifest 下载地址（仅滤镜/转场） |
| `bundle_url` | string | Manifest + 资源 Zip 下载地址（仅滤镜/转场） |

### 12.2 Manifest 记录

见第 7.1 节字段说明。

### 12.3 素材类型

| 字段 | 说明 |
| --- | --- |
| `type` | 类型 ID |
| `display_name` | 显示名称 |
| `supported_kinds` | 支持 `file` / `structured` |
| `allowed_formats` | 文件型素材允许的扩展名 |
| `preview_type` | 前端预览方式 |
| `manifest_kind` | `filter` / `transition` / `null` |