# 在线素材库接入现状

> 状态：**已实现**。本文描述当前代码，不包含阶段计划。
> 外部服务 API 见 [asset-library-server-api.md](asset-library-server-api.md)；该服务不在本仓库实现。
> manifest 规范见 [asset-library-manifests.md](asset-library-manifests.md)。

## 1. 三层模型

```mermaid
flowchart LR
    EXT[外部在线素材库<br/>只读 Agent API]
    CAT[AssetCatalog<br/>服务端索引缓存]
    PROJ[项目素材 / 项目字体]
    EFF[本地效果库<br/>ASSET_LIBRARY_DIR]
    EDIT[时间线 / 文字样式 / 效果]
    AGENT[导演/剪辑 Agent]

    EXT -->|Bearer Key 代理| CAT
    CAT -->|人：素材库面板| PROJ
    CAT -->|人/Agent：导入| PROJ
    CAT -->|滤镜/转场安装| EFF
    PROJ --> EDIT
    EFF --> EDIT
    AGENT -->|search_library| CAT
    AGENT -->|import_asset| PROJ
    AGENT -->|import_asset| EFF
```

原则：

1. 上游 Key 只在服务端；浏览器不接触。
2. 导入后以**项目本地副本**为准；上游修改/下架不影响已导入工程。
3. 人和 Agent 共用同一套 Catalog 与 `AssetImporter`。

## 2. 配置

| 变量 | 说明 |
| --- | --- |
| `ASSET_LIBRARY_BASE_URL` | 上游 API 根地址，如 `https://host/storyforge/api/v1` |
| `ASSET_LIBRARY_AGENT_KEY` | 只读 Bearer Key |
| `ASSET_LIBRARY_VERIFY_TLS` | TLS 校验 |
| `ASSET_LIBRARY_HOST_HEADER` | 本地联调时的 Host 覆盖 |
| `ASSET_LIBRARY_TIMEOUT_SECONDS` | 单请求超时 |
| `ASSET_LIBRARY_CACHE_TTL_SECONDS` | 索引缓存 TTL |
| `ASSET_LIBRARY_MAX_BYTES` | 单素材下载上限 |
| `ASSET_LIBRARY_CACHE_DIR` | 索引/类型缓存目录 |

为空时在线素材库禁用，项目本地素材不受影响（`backend/app/core/config.py:34-49`、`backend/app/asset_library/client.py:54`）。

## 3. 后端模块

| 模块 | 职责 | 位置 |
| --- | --- | --- |
| `AssetLibraryClient` | 固定路径的 Bearer 代理；只代理内容，不允许任意 URL | `backend/app/asset_library/client.py:43` |
| `AssetCatalog` | 拉取 `/index`、`/asset-types`，内存 + 磁盘缓存、搜索、卡片 | `backend/app/asset_library/catalog.py:45` |
| `AssetImporter` | 按类型下载、校验、落盘、登记项目素材/字体/效果 | `backend/app/asset_library/importer.py:246` |
| `InstallRegistry` | 记录哪些在线滤镜/转场已安装到本地库，文件 `.installs.json` | `backend/app/asset_library/installs.py:10` |
| `AssetContentService` | 素材替换/重连、引用检查 | `backend/app/services/asset_content_service.py` |
| 代理路由 | `/api/asset-library/*` | `backend/app/asset_library/routes.py:18` |
| 导入路由 | `/api/projects/{id}/asset-library/import` | `backend/app/api/routes/editing_library.py:58` |

## 4. 代理与导入 API

### 4.1 浏览器可用的只读代理

```text
GET  /api/asset-library/types?refresh=
GET  /api/asset-library/assets?type=&kind=&q=&tag=&format=&category=&page=&page_size=&refresh=
GET  /api/asset-library/assets/{asset_id}
GET  /api/asset-library/assets/{asset_id}/content        # 支持 Range
POST /api/asset-library/refresh
GET  /api/asset-library/installs
```

返回 DTO 在 `backend/app/asset_library/schemas.py`：`LibraryAssetCard`、`LibrarySearchResult`、`LibraryTypeInfo`、`LibraryTypesResult`、`LibraryRefreshResult`。

### 4.2 导入到项目

```text
POST /api/projects/{project_id}/asset-library/import
{ "library_asset_id": "bgm_xxx", "replace": false }
```

返回 `ImportLibraryAssetResult`：`kind=asset|font|effect`、`already_imported`、`replaced`、`asset`/`font`/`effect`、`warnings`、`affected_item_ids`（`backend/app/asset_library/schemas.py:70`）。

导入类型与落点：

| 上游 type | 导入结果 | 落点 |
| --- | --- | --- |
| `bgm` / `sfx` | 音频项目素材 | `assets/library/{bgm,sfx}/`，登记 `EditingAsset(type=audio)` |
| `fonts` | 项目字体 | `assets/fonts/`，登记 `EditingFont`，生成 `content_url` |
| `filters` / `transitions` | 本地效果 manifest + LUT | `ASSET_LIBRARY_DIR/{filters,transitions,luts}/`，记 `.installs.json` |
| `art_text` | 艺术字模板素材 | `assets/library/art_text/`，可带槽位与字体导入 |
| `overlays`（图片/SVG） | 图片项目素材 | `assets/library/image/`，用于叠加轨 |
| `overlays` / `motion_graphics`（视频） | 视频项目素材 | `assets/library/video/`，用于视频轨/叠加 |
| `motion_graphics`（结构化） | 暂不支持 | 返回明确错误 |

导入实现入口 `AssetImporter.import_asset`；`replace=true` 会复用已有 `EditingAsset`/字体/效果记录，并清理受影响片段引用（`importer.py:267` 起）。

## 5. 存储

```text
storage/asset_library_cache/     # 上游索引/类型缓存
storage/asset_library/
├── filters/                     # 已安装滤镜 manifest
├── transitions/                 # 已安装转场 manifest
├── luts/                        # .cube 资源
└── .installs.json               # 安装记录

storage/projects/<project_id>/assets/
├── library/{bgm,sfx,image,video,art_text}/
└── fonts/
```

路径定义：`backend/app/storage/local.py:51-79`、`:403-441`；安装记录：`backend/app/asset_library/installs.py:10-25`。

## 6. 前端

- 在线素材库面板：`frontend/src/components/editor/AssetLibraryPanel.vue`
- API 封装：`frontend/src/api/assetLibrary.ts`
- 项目素材池：`frontend/src/components/editor/AssetPool.vue`
- 导入后：音频/视频/图片进入素材池；字体出现在文字样式字体选择；滤镜/转场进入效果目录。

前端只请求 `/api/asset-library/*` 与项目导入接口，从不接触上游 Key。

## 7. Agent 接入

- 导演/剪辑共享 `search_library`：搜索在线素材库（`backend/app/agent/read_tools.py:1186`）。
- 剪辑 S3/S4 可用 `import_asset`：按 `library_asset_id` 导入；带 `AGENT_ASSET_IMPORT_TIMEOUT_SECONDS` 总时限（`backend/app/agent/editor_tools.py:1726`）。
- 艺术字流程：`search_library(type="art_text")` → `import_asset`（可连带导入字体）→ `add_item`/overlay 使用 `art_text={template_asset_id, slots}`。

## 8. 当前限制

- 外部素材库服务不在本仓库；本仓库只能验证代理与导入链路。
- 结构化 `motion_graphics` 未支持。
- 艺术字槽位按“相同文本分组 + 字号排序”推断；SVG 不自动换行。
- 需要部署时提供 `resvg` 二进制用于 SVG 艺术字光栅化。
- 视频叠加是否保留 alpha 取决于源编码与 FFmpeg 构建。
- 上游字体库为空时，字体分类不会出现。

## 9. 来源

- `backend/app/asset_library/client.py:43`
- `backend/app/asset_library/catalog.py:45`
- `backend/app/asset_library/importer.py:246`
- `backend/app/asset_library/installs.py:10`
- `backend/app/asset_library/routes.py:18`
- `backend/app/api/routes/editing_library.py:58`
- `frontend/src/api/assetLibrary.ts`
- `frontend/src/components/editor/AssetLibraryPanel.vue`