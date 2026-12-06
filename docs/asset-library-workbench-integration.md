# 工作台接入在线素材库：实现方案

> 状态：设计稿，按阶段实施中
> 目标版本：P0/P1 工程 schema `1.4`；P3 引入 overlay 轨道时升到 `1.5`
> 范围：**只改工作台**（后端、前端、渲染、数据模型）。本文不实现 Agent 侧工具，但会预留 Agent 后续接入所需的边界。
> 相关文档：[asset-library-manifests.md](asset-library-manifests.md)、[agent-api.md](agent-api.md)、[api.md](api.md)、[architecture.md](architecture.md)

## 实施进度

- **P0 已完成（2026-12-06）**：Catalog、在线素材库面板、BGM/SFX 导入、项目素材登记、幂等与测试。
- **P1 已完成（2026-12-06）**：字体导入、项目字体资源、字体内容路由、前端 `@font-face` 预览、导出端项目字体解析与 CJK 回退；schema `1.4` 已落地。
- **P2 已完成（2026-12-06）**：滤镜/转场 manifest 与 bundle 安装、Zip 安全校验、`.installs.json` 安装记录、`/api/asset-library/installs`、前端“安装到素材库”与已安装状态。
- **P3 已完成（2026-12-06）**：schema `1.5`、overlay 轨道、`OverlayItem`、艺术字模板导入、文字槽位推断、`font-family` 自动搜索/导入、WOFF/WOFF2 → TTF/OTF 转换、resvg 预览/导出、前端“叠加”检查器与时间线叠加轨。
- **P3 补充完成（2026-12-06）**：在线 `overlays` 导入。图片/SVG → `image` 素材（叠加轨），视频 → `video` 素材（放第二条视频轨）。视频叠加不需要新的渲染逻辑，现有双视频轨 + transform + blend_mode 已支持。
- **P3 渲染决策**：工作台内置 resvg CLI（`RESVG_BIN`），不依赖素材库渲染接口。字体按项目字体目录加载，`font-family` 会重写为字体文件内部 family，避免“库里的名字”和“字体内部 family”不一致。
- **P4 已开始（2026-12-06）**：
  - `motion_graphics` 文件导入：mp4/mov/webm → 视频素材（放视频轨）；gif → 图片素材（叠加轨，预览可动，导出取首帧）；结构化动态图形暂不支持，返回明确提示。
  - 许可证/署名展示：素材库卡片和项目素材来源徽标。
  - 本地图片上传：PNG/JPG/JPEG/WebP/GIF/SVG → `image` 素材 → 叠加轨；上传入口、MIME、缩略图和图片预览已接入；图片不进入内容分析。
  - alpha 视频已验证：ProRes 4444 等带 alpha 的源经 `ClipFrameDecoder` RGBA 解码和合成后能保留透明；WebM/VP9 alpha 取决于 FFmpeg/libvpx 构建，不保证。
  - 剩余：素材更新/重新导入、结构化动态图形、更多 alpha 编码测试。
- **当前限制**：艺术字槽位按“相同文本分组 + 字号排序”推断，不依赖素材库元数据；SVG 没有自动换行，用户输入过长可能溢出；resvg 需要部署时单独提供二进制；视频叠加不保证保留 alpha 通道。
- **注意**：在线素材库当前 `fonts` 索引为 0；字体分类会在素材库上架字体后自动出现，代码链路已就绪。

---

## 1. 结论先行

在线素材库不要做成“把全量素材索引塞进工作台”，也不要做成“只对 Agent 开放”。工作台采用三层结构：

```text
在线素材库（只读，服务端 Bearer Key）
        │  服务端代理 + 索引缓存
        ▼
全局素材目录 Catalog（服务端缓存，不进入 project.json）
        │  搜索 / 预览
        ├──────────────► 人：左侧“在线素材库”面板
        └──────────────► Agent：后续通过内部 tool / service 调用（本文不实现）
        │  导入：下载、校验、sha256、登记
        ▼
项目素材 Project Asset（本地副本，project.json 中保存来源）
        │
        ▼
时间线 / 文字样式 / 效果库
```

核心原则：

1. **Catalog 是全局的，项目素材是本地的。**
   - 全局目录只缓存索引和元数据，不写入 `project.json`。
   - 用户或 Agent 选中素材后，下载到项目目录，登记为项目素材。
2. **导入后使用。**
   - 渲染、导出、快照、离线编辑都只依赖项目本地文件。
   - 在线库后续修改/下架，不会改变已经导入的工程。
3. **人和 Agent 共用同一套 Catalog 和导入服务。**
   - 当前阶段只实现人的 UI；Agent 后续通过同一 service/API 接入。
   - 不把上游 Key 暴露给浏览器或 Agent prompt。
4. **字体从“字体名字符串”升级为“项目字体资源”。**
   - 预览和导出使用同一个字体文件。
5. **艺术字按“可编辑模板”设计，不按静态贴纸设计。**
   - 当前在线库的 `art_text` 是带占位文案的 SVG 模板，直接当图片用没有意义。
   - 需要素材库补槽位元数据/内嵌字体/预览图；工作台预留模板字段。

---

## 2. 现状核对

### 2.1 字体

| 环节 | 现状 | 位置 |
| --- | --- | --- |
| 数据模型 | 只有 `family` 字符串、字号、字重、斜体，没有字体文件 | `backend/app/editing/schema.py` `TextStyleFont` |
| 预览 | 浏览器 CSS `font-family: style.font.family`，依赖用户系统字体 | `frontend/src/components/editor/PreviewStage.vue` |
| 导出 | 硬编码 `C:/Windows/Fonts` + 9 个 family 映射 | `backend/app/rendering/text_render.py` `resolve_font` |
| UI | 9 个硬编码字体名，`allow-create` 可输入任意名字 | `frontend/src/components/editor/TextInspector.vue` |

问题：

- 预览和导出字体来源不同，不能保证一致。
- Linux 服务器没有 `C:/Windows/Fonts`，中文回退到 `DejaVuSans` 会缺字形。
- 多个 family（Noto Sans SC / Microsoft YaHei / PingFang SC / Source Han Sans SC）在导出端都映射到 `msyh.ttc`。
- 没有字段能保存在线字体，也没有 URL 能加载字体。

### 2.2 项目素材

- `EditingAsset.type` 只有 `video` / `audio`。
- `AssetSource.kind` 只有 `uploaded` / `generated` / `linked`。
- 项目素材池只展示 `project.assets`，来源是 `media_files` 表。
- 没有图片、字体、艺术字、叠加素材。
- `sync_assets()` 会把所有 `media_files` 同步成项目素材（`backend/app/editing/bootstrap.py`）。

### 2.3 效果库

- 滤镜/转场已经是 manifest 体系，支持本地 `ASSET_LIBRARY_DIR` 热加载。
- 内置 manifest 在 `backend/app/effect_library/manifests/`。
- 用户/在线 manifest 在 `storage/asset_library/`。
- 这条链路可以直接复用来安装在线滤镜/转场。

### 2.4 在线素材库实测

截至 2026-12-06，使用 Agent API 实测：

| type | 数量 | 说明 |
| --- | ---: | --- |
| `bgm` | 21 | 可直接走现有音频链路 |
| `art_text` | 24 | 1200×400 SVG 模板，带占位文案 |
| `fonts` | 0 | 索引为空，只有本地示例字体 |
| `sfx` / `filters` / `overlays` / `transitions` / `motion_graphics` | 0 | 接口已支持，待上架 |

`art_text` 的实际结构：

- 固定 `viewBox="0 0 1200 400"`。
- 内部是 `<text>` 元素，文案为示例文案（`OPEN LATE`、`BREAKING · 现场` 等）。
- 使用 `Anton`、`Inter`、`Poppins`、`Playfair Display`、`Caveat`、`Monoton`、`Noto Sans SC` 等字体。
- 没有槽位元数据，没有内嵌字体。

因此艺术字不能直接当静态贴纸，必须先解决“文案替换 + 字体 + 光栅化”。

### 2.5 网络与环境注意

- 在线内容接口需要 `Authorization: Bearer <AGENT_API_KEY>`。
- 浏览器 `<img>` / `<audio>` 不能带自定义 Header，所以必须由工作台后端代理内容。
- 在 Windows 开发机上实测：`https://storyforge.starring.asia:8443` 的 TLS 握手会失败；`https://8.156.41.171:8443` 加 `Host: storyforge.starring.asia` 可以正常访问。
- 因此 Base URL、Host Header、TLS 校验必须可配置，不能硬编码域名或 IP。

---

## 3. 目标架构

### 3.1 三层模型

| 层 | 存放位置 | 是否进入 `project.json` | 生命周期 | 使用方 |
| --- | --- | --- | --- | --- |
| 全局目录 Catalog | 服务端内存 + `storage/asset_library_cache/` | 否 | 随在线库刷新，可离线降级 | 人 / Agent（后续） |
| 项目素材 Project Asset | 项目目录 + `project.json` | 是 | 导入时创建，随项目保存 | 人 / Agent（后续） |
| 时间线引用 Timeline Ref | `sequence.tracks[].items[]` | 是 | 用户/Agent 编辑 | 人 / Agent（后续） |

### 3.2 为什么人也要看到在线素材库

- Agent 选了什么素材必须可见、可替换、可撤销。
- 用户需要主动发现素材，而不是只能等 Agent 推荐。
- 出问题时能判断是素材库的问题还是 Agent 的问题。
- 后续 Agent 接入时，人和 Agent 操作的是同一套素材 ID 和同一套来源信息。

当前阶段只实现人的入口；Agent 入口在后续阶段通过内部 service/API 接入，不改变 Catalog 和导入逻辑。

### 3.3 素材类型与工作台能力的对应关系

| 在线类型 | 导入后形态 | 工作台能力 | 阶段 |
| --- | --- | --- | --- |
| `bgm` | `media_files(file_type=audio)` + 项目音频素材 | 现有音频轨、试听、导出 | P0 |
| `fonts` | 项目字体资源 `EditingFont` | 文字样式选择、预览、导出 | P1 |
| `filters` / `transitions` | 全局效果库 manifest | 现有滤镜/转场目录 | P2 |
| `art_text` / `overlays`（图片） | 项目图片素材 + overlay 轨道 | 贴纸/叠加、艺术字 | P3 |
| `overlays`（视频）/ `motion_graphics` | 项目视频素材 + overlay 轨道 | 视频叠加/动态图形 | P4 |
| `sfx` | 项目音频素材 | 现有音频轨 | P0（复用 bgm） |

---

## 4. 数据模型与 Schema 1.4

### 4.1 新增 `LibrarySource`

```python
class LibrarySource(EditingModel):
    asset_id: str                 # 在线库素材 ID，如 bgm_xxx / art_text_xxx
    type: str                     # 在线库 type
    version: str | None = None
    sha256: str | None = None
    license: str | None = None
    attribution: str | None = None
    original_url: str | None = None
```

修改 `AssetSource`：

```python
class AssetSource(EditingModel):
    kind: SourceKind = "uploaded"   # SourceKind 增加 "library"
    media_id: MediaId | None = None
    relative_path: str | None = None
    sha256: str | None = None
    size_bytes: int | None = Field(default=None, ge=0)
    probe: AssetProbe | None = None
    library: LibrarySource | None = None
```

修改枚举：

```python
AssetType = Literal["video", "audio", "image"]
SourceKind = Literal["uploaded", "generated", "linked", "library"]
```

### 4.2 新增项目字体资源

```python
class EditingFont(EditingModel):
    id: FontId
    name: str                     # 显示名
    family: str                   # 字体内部 family，如 "Long Cang"
    relative_path: str            # 项目内相对路径，如 assets/fonts/fnt_xxx-龙藏体.woff2
    format: str                   # ttf / otf / woff / woff2
    size_bytes: int
    sha256: str
    license: str | None = None
    attribution: str | None = None
    library: LibrarySource | None = None
    created_at: str
    updated_at: str
```

`EditingDocument` 增加：

```python
fonts: list[EditingFont] = Field(default_factory=list)
```

ID 规则：

- `FONT_ID_PATTERN = r"^fnt_[a-f0-9]{12}$"`
- 用 `new_id("fnt")` 生成。

### 4.3 修改 `TextStyleFont`

```python
class TextStyleFont(EditingModel):
    family: str = "Noto Sans SC"
    asset_id: FontId | None = None   # 指向 document.fonts[].id
    size_px: int = Field(default=54, ge=1)
    weight: int = Field(default=600, ge=100, le=900)
    italic: bool = False
```

规则：

- `asset_id` 存在时，预览和导出都优先使用该字体文件。
- `asset_id` 为空时，保持旧行为：浏览器系统字体 + 后端旧映射。
- `family` 仍保留，作为显示名和最终回退。

### 4.4 新增 overlay 轨道与 OverlayItem（P3，届时 schema 1.5）

```python
TrackType = Literal["video", "audio", "subtitle", "overlay"]

class OverlayItem(EditingModel):
    id: ItemId
    kind: Literal["overlay"] = "overlay"
    name: str | None = None
    timeline_start_ms: int = Field(ge=0)
    duration_ms: int = Field(gt=0)
    enabled: bool = True
    asset_id: AssetId
    transform: ItemTransform = Field(default_factory=ItemTransform)
    blend_mode: BlendMode = "normal"
    fit: Literal["contain", "cover", "original"] = "contain"
    # 预留：可编辑艺术字模板
    template: dict[str, Any] | None = None
    provenance: Provenance = Field(default_factory=Provenance)
    created_at: str
    updated_at: str

EditingItem = Annotated[
    Union[ClipItem, TextItem, OverlayItem],
    Field(discriminator="kind"),
]
```

说明：

- `OverlayItem` 只允许放在 `overlay` 轨道。
- `template` 预留给后续可编辑艺术字：
  ```json
  {
    "template_asset_id": "ast_xxx",
    "slots": {"headline": "夜市的最后一小时", "subline": "22:30 · 收摊"}
  }
  ```
- P0/P1 不改轨道，P3 再引入。

### 4.5 投影与 API DTO

`EditingAssetRead`：

- `type` 增加 `"image"`。
- 新增 `library: LibrarySourceRead | None`。

`EditingProjectRead`：

- 新增 `fonts: list[EditingFontRead]`。

`EditingFontRead`：

```python
class EditingFontRead(BaseModel):
    id: str
    name: str
    family: str
    format: str
    size_bytes: int
    license: str | None = None
    attribution: str | None = None
    library: LibrarySourceRead | None = None
    content_url: str            # /api/projects/{project_id}/fonts/{font_id}/content
```

`EditingItemRead`：

- 增加 `kind == "overlay"` 的读取分支（P3）。

### 4.6 Schema 迁移

- P0/P1：`CURRENT_SCHEMA_VERSION` 从 `1.3` 改为 `1.4`。
- P3：引入 overlay 轨道时再升 `1.5`，并补 `1.4 → 1.5` 迁移。
- 新增 `migrate_v1_3_to_v1_4()`：
  - 只设置 `schema_version = "1.4"`。
  - 补齐 `fonts = []`（Pydantic 默认值即可）。
  - 不修改现有资产、时间线、样式。
- `migrate_document()` 链路增加 `1.3 → 1.4`。
- `core._load_or_bootstrap_locked()` 的迁移版本集合增加 `"1.3"`。

### 4.7 校验与警告

`validate_document()` 增加：

- `source.kind == "library"` 时，`source.library.asset_id` 必须非空。
- `source.library.type` 必须在已知类型中（或至少非空）。
- `TextStyleFont.asset_id` 非空时，必须存在于 `document.fonts`。
- `OverlayItem.asset_id` 必须指向 `type == "image"` 或视频素材（P3）。
- `OverlayItem` 不能放在非 `overlay` 轨道（P3）。

`collect_warnings()` 增加：

- 字体引用了不存在的项目字体：`字体「X」不存在，将回退到系统字体`。
- 项目字体文件缺失：`字体「X」文件离线，预览/导出可能不一致`。
- 素材库素材文件缺失：沿用现有“素材离线”警告。

---

## 5. 存储布局

### 5.1 项目目录

```text
storage/projects/project_<id>/
├── assets/
│   ├── audio/                      # 现有 TTS
│   ├── library/
│   │   ├── bgm/                    # 导入的背景音乐
│   │   ├── sfx/                    # 导入的音效
│   │   ├── image/                  # 导入的图片/贴纸
│   │   └── art_text/               # 导入的艺术字 SVG/渲染图
│   └── fonts/                      # 导入的字体
│       └── fnt_<12hex>-<name>.woff2
├── editing/project.json
└── ...
```

规则：

- 文件名经过 `_sanitize_filename()` 清洗。
- 同名字体/素材使用 `_unique_destination()` 加短哈希后缀。
- 导入文件必须落在项目目录内，禁止越界。

### 5.2 全局缓存与效果安装

```text
storage/asset_library_cache/
├── index.json          # 上游 /index 原始 JSON
├── types.json          # 上游 /asset-types 原始 JSON
└── meta.json           # fetched_at / base_url / stale 信息

storage/asset_library/
├── filters/
├── transitions/
├── luts/
└── .installs.json      # 在线效果安装记录
```

`.installs.json` 示例：

```json
{
  "filters": {
    "warm_film": {
      "library_asset_id": "filters_xxx",
      "version": "1.0.0",
      "sha256": "…",
      "installed_at": "2026-12-06T..."
    }
  },
  "transitions": {}
}
```

---

## 6. 后端实现

### 6.1 配置

`backend/app/core/config.py` 新增：

```python
# --- Online asset library ---
asset_library_base_url: str = ""
asset_library_agent_key: str = ""
asset_library_verify_tls: bool = True
asset_library_host_header: str = ""          # 本地开发用，如 storyforge.starring.asia
asset_library_timeout_seconds: float = 20.0
asset_library_cache_ttl_seconds: int = 300
asset_library_max_bytes: int = 200 * 1024 * 1024
asset_library_cache_dir: Path = PROJECT_ROOT / "storage" / "asset_library_cache"
```

`backend/.env.example` 增加对应占位：

```text
ASSET_LIBRARY_BASE_URL=
ASSET_LIBRARY_AGENT_KEY=
ASSET_LIBRARY_VERIFY_TLS=true
ASSET_LIBRARY_HOST_HEADER=
ASSET_LIBRARY_CACHE_TTL_SECONDS=300
ASSET_LIBRARY_MAX_BYTES=209715200

# 可选：导出端 CJK 回退字体（相对路径从 backend/ 解析）
EDITING_DEFAULT_FONT_PATH=

# 艺术字导出/预览渲染器。可执行文件放在 backend/bin/resvg.exe 时写成
# ./bin/resvg.exe；也可以直接使用 PATH 中的 resvg。
RESVG_BIN=resvg
RESVG_TIMEOUT_SECONDS=20
```

开发/部署时可以运行 `python backend/scripts/fetch_resvg.py`，它会按平台把 resvg 下载到 `backend/bin/`（该目录被 Git 忽略）。

注意：

- Key 只放在服务端 `.env` / secret manager。
- 不写入 `project.json`、快照、change feed、日志、前端 bundle。
- 如果 Key 曾经出现在聊天/文档中，建议轮换。

### 6.2 模块结构

新增：

```text
backend/app/asset_library/
├── __init__.py
├── schemas.py       # LibraryAsset / LibrarySearchResult / ImportResult
├── client.py        # AssetLibraryClient
├── catalog.py       # 索引缓存、搜索、TTL、离线降级
├── importer.py      # 下载、校验、落盘、登记项目素材/字体/效果
└── routes.py        # /api/asset-library/*
```

新增项目级路由：

```text
backend/app/api/routes/editing_library.py
    /projects/{project_id}/asset-library/import
    /projects/{project_id}/fonts/{font_id}/content
```

在 `backend/app/main.py` 注册两个 router。

### 6.3 `AssetLibraryClient`

职责：

- 只访问配置的 `asset_library_base_url`，不代理任意 URL。
- 统一加 `Authorization: Bearer <key>`。
- 支持 `asset_library_host_header`（开发环境解决 TLS/域名问题）。
- 支持 `asset_library_verify_tls`（仅开发环境可关闭）。
- 统一超时、重试、错误映射。

接口：

```python
class AssetLibraryClient:
    def fetch_types(self) -> dict
    def fetch_index(self, asset_type: str | None = None) -> dict
    def stream_content(self, asset_id: str, range_header: str | None) -> Iterator[bytes]
    def download_content(self, asset_id: str, max_bytes: int) -> tuple[bytes, dict]
    def download_manifest(self, asset_id: str) -> bytes
    def download_bundle(self, asset_id: str) -> bytes
```

错误：

```python
class AssetLibraryError(Exception): ...
class AssetLibraryNotConfiguredError(AssetLibraryError): ...
class AssetLibraryAuthError(AssetLibraryError): ...
class AssetLibraryNotFoundError(AssetLibraryError): ...
class AssetLibraryUnavailableError(AssetLibraryError): ...
```

路由映射：

- 未配置 → `503`
- 401 → `502`（工作台侧配置错误，不告诉用户 Key 细节）
- 404 → `404`
- 超时/5xx → `502`
- 内容过大 → `413`

### 6.4 `Catalog`

职责：

- 启动时尝试从磁盘缓存加载。
- 首次请求或缓存过期时拉取上游 `/index` 和 `/asset-types`。
- 本地搜索/筛选，不按每次键入调用上游。
- 上游不可用时返回旧缓存，并标记 `stale=true`。
- 无缓存且上游不可用 → `503`。

核心方法：

```python
class AssetCatalog:
    def get_types(self, *, refresh: bool = False) -> list[dict]
    def get_index(self, *, refresh: bool = False) -> dict
    def search(
        self,
        *,
        asset_type: str | None = None,
        kind: str | None = None,
        q: str | None = None,
        tag: str | None = None,
        format: str | None = None,
        category: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> dict
    def get_asset(self, asset_id: str) -> dict
    def refresh(self) -> dict
```

缓存刷新策略：

- TTL 默认 300 秒。
- `refresh=true` 强制刷新。
- 磁盘写入使用临时文件 + `replace`，避免半写。
- 缓存内容只包含公开元数据，不含本地路径。

### 6.5 搜索返回的标准化字段

把上游字段归一成工作台友好的结构：

```python
class LibraryAssetCard(BaseModel):
    id: str
    type: str
    kind: str
    name: str
    description: str | None
    tags: list[str]
    format: str | None
    mime_type: str | None
    size: int | None
    duration_ms: int | None       # 来自 extra.duration
    family: str | None            # 来自 extra.family
    manifest_id: str | None
    preview_url: str              # /api/asset-library/assets/{id}/content
    content_url: str              # 同上；导入时由后端使用上游 URL
```

注意：

- `content_url` 返回给前端时是**工作台代理地址**，不是上游地址。
- 上游真实 `content_url` 只保存在服务端 Catalog 中。

### 6.6 导入服务

```python
class AssetImporter:
    def import_asset(
        self,
        db: Session,
        project: Project,
        library_asset_id: str,
    ) -> ImportResult
```

按类型分派：

| 在线 type | 处理 |
| --- | --- |
| `bgm` / `sfx` | 下载音频 → 保存 → `MediaFile(file_type="audio")` → `EditingAsset(type="audio")` |
| `overlays`（图片格式） / `art_text` | 下载图片/SVG → 保存 → `MediaFile(file_type="image")` → `EditingAsset(type="image")`（P3） |
| `overlays`（视频格式） / `motion_graphics` | 下载视频 → `MediaFile(file_type="video")` → `EditingAsset(type="video")`（P4） |
| `fonts` | 下载字体 → 保存 → `EditingFont`（P1） |
| `filters` / `transitions` | 下载 manifest/bundle → 安装到 `ASSET_LIBRARY_DIR`（P2） |

通用流程：

1. 从 Catalog 取素材详情；不存在 → 404。
2. 检查项目中是否已导入：
   - 素材：遍历 `document.assets.items`，查 `source.library.asset_id`。
   - 字体：遍历 `document.fonts`，查 `library.asset_id`。
   - 效果：查 `.installs.json`。
   - 已存在则直接返回 `already_imported=true`。
3. 下载内容，限制大小，校验扩展名/MIME/文件头。
4. 计算 `sha256`。
5. 保存到项目目录（素材）或全局效果库（效果）。
6. 登记到编辑文档：
   - 素材：创建 `MediaFile`，提交后调用 `editing_service.ensure_document()` 触发 `sync_assets()`。
   - 字体：调用新增的 `editing_service.add_font(...)`。
   - 效果：写 `.installs.json`，刷新 `EffectLibrary`。
7. 返回项目侧的 DTO。

**幂等**：

- 同一项目重复导入同一 `library_asset_id` 直接返回已有对象。
- 如果内容有更新，后续版本再加 `force=true` / 更新流程；P0 不做覆盖。

### 6.7 素材保存

在 `LocalStorageService` 增加：

```python
def save_library_file(
    self,
    project_id: str,
    data: bytes,
    *,
    file_name: str,
    subdir: str,           # "assets/library/bgm" / "assets/fonts" ...
    media_type: str = "application/octet-stream",
) -> StoredFile
```

要求：

- `subdir` 必须来自枚举白名单，不能由前端任意传入。
- 文件名清洗。
- 写入 `.part` 后原子 `replace`。
- 失败清理临时文件。

### 6.8 字体导入

流程：

1. 下载字体文件。
2. 校验扩展名：`ttf/otf/woff/woff2`。
3. 用 PIL 尝试 `ImageFont.truetype(path, 40)`；失败则返回 `415`。
4. 读取内部 family/weight/style（能读到就存，读不到用在线库 `extra.family`）。
5. 保存到 `assets/fonts/`。
6. 新增 `EditingFont` 到 `document.fonts`。
7. 返回 `EditingFontRead`。

**字体文件必须落到项目内**，因为：

- 导出渲染需要本地路径；
- 项目快照/迁移需要可复现；
- 不能依赖在线库长期可用。

字体文件内容接口：

```http
GET /api/projects/{project_id}/fonts/{font_id}/content
```

要求：

- 从 `document.fonts` 解析 `relative_path`，经 `storage.resolve_project_relative_path()` 防越界。
- 返回 `FileResponse`，`Content-Type` 按格式映射，`Cache-Control: private, max-age=31536000, immutable`。
- 支持 Range（FileResponse 默认支持）。
- 文件缺失返回 `404`。

### 6.9 效果安装

滤镜/转场不进入项目素材，安装到全局 `ASSET_LIBRARY_DIR`。

流程：

1. 根据类型调用 `download_manifest()` 或 `download_bundle()`。
2. 滤镜带 LUT 时必须用 bundle。
3. 安全解压：
   - 只允许 `filters/`、`transitions/`、`luts/` 下的文件；
   - 禁止绝对路径、`..`、符号链接；
   - 限制总大小和文件数。
4. 写入临时目录，校验 manifest：
   - schema 正确；
   - renderer kind 在本地白名单；
   - LUT 文件存在且可解析。
5. 校验通过后原子移动到 `ASSET_LIBRARY_DIR`。
6. 写入 `.installs.json`。
7. 刷新 `get_effect_library()`。

失败时回滚，不污染现有效果库。

### 6.10 路由与 API 契约

#### `GET /api/asset-library/types`

```json
{
  "items": [
    {
      "type": "bgm",
      "display_name": "背景音乐",
      "supported_kinds": ["file"],
      "allowed_formats": ["mp3", "wav"],
      "preview_type": "audio",
      "manifest_kind": null,
      "manifest_schema_id": null,
      "asset_count": 21
    }
  ],
  "cached_at": "2026-12-06T...",
  "stale": false
}
```

#### `GET /api/asset-library/assets`

查询参数：

| 参数 | 默认 | 说明 |
| --- | --- | --- |
| `type` | — | 素材类型 |
| `kind` | — | `file` / `structured` |
| `q` | — | 名称/描述/标签关键词 |
| `tag` | — | 标签精确匹配 |
| `format` | — | 文件格式 |
| `category` | — | manifest 分类 |
| `page` | 1 | 页码 |
| `page_size` | 20 | 1–100 |
| `refresh` | false | 强制刷新索引 |

响应：

```json
{
  "items": [
    {
      "id": "bgm_xxx",
      "type": "bgm",
      "kind": "file",
      "name": "Enter the Party",
      "description": null,
      "tags": [],
      "format": "mp3",
      "mime_type": "audio/mpeg",
      "size": 7650107,
      "duration_ms": 214000,
      "family": null,
      "manifest_id": null,
      "preview_url": "/api/asset-library/assets/bgm_xxx/content",
      "content_url": "/api/asset-library/assets/bgm_xxx/content"
    }
  ],
  "total": 21,
  "page": 1,
  "page_size": 20,
  "cached_at": "2026-12-06T...",
  "stale": false
}
```

#### `GET /api/asset-library/assets/{asset_id}`

返回单条标准化详情。

#### `GET /api/asset-library/assets/{asset_id}/content`

- 服务端代理上游内容。
- 透传 `Range` 和 `206` / `Content-Range`。
- 只允许 Catalog 中存在的 `asset_id`。
- 用于导入前的试听/预览。
- 不缓存大文件；可设置短缓存。

#### `POST /api/asset-library/refresh`

强制刷新 Catalog，返回 `cached_at` / `asset_count`。

#### `GET /api/asset-library/installs`

返回本地已安装的在线效果记录：

```json
{
  "filters": {
    "warm_film_v2": {
      "library_asset_id": "filters_xxx",
      "version": "1.0.0",
      "sha256": "…",
      "installed_at": "2026-12-06T...",
      "files": ["filters/warm_film_v2.json", "luts/warm.cube"]
    }
  },
  "transitions": {}
}
```

#### `POST /api/projects/{project_id}/asset-library/import`

请求：

```json
{
  "library_asset_id": "bgm_xxx"
}
```

响应（素材）：

```json
{
  "kind": "asset",
  "library_asset_id": "bgm_xxx",
  "already_imported": false,
  "asset": {
    "id": "ast_xxx",
    "type": "audio",
    "name": "Enter the Party",
    "media_id": "media_xxx",
    "duration_ms": 214000,
    "availability": "online",
    "library": {
      "asset_id": "bgm_xxx",
      "type": "bgm",
      "sha256": "…",
      "license": null,
      "attribution": null
    }
  }
}
```

响应（字体）：

```json
{
  "kind": "font",
  "library_asset_id": "fonts_xxx",
  "already_imported": false,
  "font": {
    "id": "fnt_xxx",
    "name": "龙藏体",
    "family": "Long Cang",
    "format": "woff2",
    "content_url": "/api/projects/project_xxx/fonts/fnt_xxx/content"
  }
}
```

响应（效果）：

```json
{
  "kind": "effect",
  "library_asset_id": "filters_xxx",
  "already_imported": false,
  "effect": {
    "type": "warm_film",
    "label": "暖调胶片",
    "installed": true
  }
}
```

### 6.11 MIME 映射

`backend/app/api/routes/projects.py` 的 `_FALLBACK_MEDIA_TYPES` 增加：

```python
".svg": "image/svg+xml",
".png": "image/png",
".jpg": "image/jpeg",
".jpeg": "image/jpeg",
".webp": "image/webp",
".gif": "image/gif",
".ttf": "font/ttf",
".otf": "font/otf",
".woff": "font/woff",
".woff2": "font/woff2",
```

字体内容接口也使用同一张表。

---

## 7. 前端实现

### 7.1 类型定义

`frontend/src/types/editing.ts`：

- `EditingAsset.type` 增加 `'image'`。
- `EditingAsset` 增加 `library?: LibrarySource | null`。
- 新增：
  ```ts
  export interface LibrarySource {
    asset_id: string
    type: string
    version?: string | null
    sha256?: string | null
    license?: string | null
    attribution?: string | null
  }

  export interface EditingFont {
    id: string
    name: string
    family: string
    format: string
    size_bytes: number
    license?: string | null
    attribution?: string | null
    library?: LibrarySource | null
    content_url: string
  }
  ```
- `EditingProject` 增加 `fonts: EditingFont[]`。
- `TextStyleFont` 增加 `asset_id?: string | null`。

新增 `frontend/src/types/assetLibrary.ts`：

```ts
export interface LibraryAssetCard {
  id: string
  type: string
  kind: string
  name: string
  description?: string | null
  tags: string[]
  format?: string | null
  mime_type?: string | null
  size?: number | null
  duration_ms?: number | null
  family?: string | null
  manifest_id?: string | null
  preview_url: string
  content_url: string
}

export interface LibrarySearchResult {
  items: LibraryAssetCard[]
  total: number
  page: number
  page_size: number
  cached_at: string
  stale: boolean
}
```

### 7.2 API 模块

新增 `frontend/src/api/assetLibrary.ts`：

```ts
export function listAssetTypes(): Promise<...>
export function searchLibraryAssets(params: {...}): Promise<LibrarySearchResult>
export function getLibraryAsset(id: string): Promise<LibraryAssetCard>
export function getLibraryAssetContentUrl(id: string): string
export function refreshAssetLibrary(): Promise<...>
export function importLibraryAsset(projectId: string, libraryAssetId: string): Promise<ImportResult>
export function getProjectFontUrl(projectId: string, fontId: string): string
```

`getLibraryAssetContentUrl` 返回 `/api/asset-library/assets/{id}/content`，浏览器直接用于 `<audio>` / `<img>` 预览（同源，无需 Header）。

### 7.3 Store

`frontend/src/stores/editing.ts` 增加：

```ts
async function importLibraryAsset(libraryAssetId: string): Promise<boolean>
```

流程：

1. 调 `importLibraryAsset(projectId, libraryAssetId)`。
2. 如果返回 `kind === 'asset'`：
   - 调用 `syncAssets()` 或重新拉取工程；
   - 选中新素材（可选）。
3. 如果返回 `kind === 'font'`：
   - 刷新工程（获取 `fonts`）；
   - 不自动应用，由用户在文字面板选择。
4. 如果返回 `kind === 'effect'`：
   - 调用 `refreshEffectCatalog()` / `refreshTransitionCatalog()`。
5. 失败时设置 `error`，由组件显示。

辅助：

```ts
const fontsById = computed(() => new Map(project.value?.fonts.map(f => [f.id, f])))
```

### 7.4 素材池入口

不新增第五个顶级 Tab，避免左侧栏拥挤。在现有 `AssetPool.vue` 顶部加分段：

```text
项目素材 | 在线素材库
```

行为：

- “项目素材”保持现有内容。
- “在线素材库”渲染新组件 `AssetLibraryPanel.vue`。
- 顶部“上传视频”按钮只在“项目素材”模式显示。
- “刷新素材”在项目素材模式刷新工程；在素材库模式刷新 Catalog。

`AssetPool` 增加：

```vue
<div class="pool-mode">
  <button :class="{ active: mode === 'project' }" @click="mode = 'project'">项目素材</button>
  <button :class="{ active: mode === 'library' }" @click="mode = 'library'">在线素材库</button>
</div>
```

### 7.5 `AssetLibraryPanel.vue`

职责：

- 类型筛选：`全部 / 背景音乐 / 音效 / 字体 / 艺术字 / 叠加 / 滤镜 / 转场 / 动态图形`。
- 搜索框（300ms 防抖）。
- 列表/网格卡片。
- 预览：
  - 音频：`<audio controls preload="none" :src="preview_url">`。
  - 图片/SVG：`<img :src="preview_url">`。
  - 字体：用 `@font-face` 加载代理字体，显示样张；加载失败显示 fallback。
  - 滤镜/转场：显示 JSON 摘要/标签。
- 导入按钮文案按类型：
  - `bgm` / `sfx`：`导入到项目`
  - `fonts`：`导入字体`
  - `art_text` / `overlays`：`导入素材`
  - `filters` / `transitions`：`安装到素材库`
- 已导入状态：根据 `project.assets[].library.asset_id`、`project.fonts[].library.asset_id`、以及效果目录判断。
- 状态：
  - loading：骨架/加载中；
  - stale：显示“显示的是缓存目录，在线库暂不可用”；
  - error：显示错误和重试；
  - empty：显示“没有匹配的素材”。

导入成功后：

- 素材：emit `imported`，父组件刷新工程；提示“已导入，可在项目素材中找到”。
- 字体：emit `imported`；提示“已导入，可在文字面板选择”。
- 效果：emit `imported`；父组件刷新效果目录。

### 7.6 字体加载

新增 `frontend/src/utils/fonts.ts`：

```ts
const loadedFonts = new Set<string>()

export function ensureProjectFont(font: EditingFont): void {
  if (loadedFonts.has(font.id)) return
  const style = document.createElement('style')
  style.dataset.fontId = font.id
  style.textContent = `
    @font-face {
      font-family: "sf-font-${font.id}";
      src: url("${font.content_url}") format("${cssFormat(font.format)}");
      font-display: swap;
    }
  `
  document.head.appendChild(style)
  loadedFonts.add(font.id)
  void document.fonts.load(`16px "sf-font-${font.id}"`)
}

export function cssFontFamily(font: EditingFont | null, fallback: string): string {
  if (!font) return fallback
  ensureProjectFont(font)
  return `"sf-font-${font.id}", ${font.family}, sans-serif`
}
```

`cssFormat` 映射：

- `woff2` → `woff2`
- `woff` → `woff`
- `ttf` → `truetype`
- `otf` → `opentype`

### 7.7 `PreviewStage.vue`

当前：

```ts
fontFamily: style.font.family
```

改为：

```ts
const font = style.font.asset_id ? fontsById.get(style.font.asset_id) : null
fontFamily: cssFontFamily(font ?? null, style.font.family)
```

`PreviewStage` 需要接收 `fonts`（或从 store 读取）。建议显式传入：

```vue
<PreviewStage :fonts="project.fonts" ... />
```

同时保留 `font-weight` / `font-style`，但提示：如果项目字体只有一个字重，浏览器可能合成粗体。

### 7.8 `TextInspector.vue` / `SubtitleInspector.vue`

字体下拉改为分组：

```text
系统字体
  Noto Sans SC
  Microsoft YaHei
  ...
项目字体
  龙藏体（Long Cang）
  ...
```

选择逻辑：

- 系统字体：`draft.font.family = value; draft.font.asset_id = null`。
- 项目字体：`draft.font.asset_id = font.id; draft.font.family = font.family`。
- 下拉项显示字体名 + 来源。
- 增加提示：“更多字体请到左侧「在线素材库 → 字体」导入”。

如果项目字体文件缺失，显示警告并回退。

### 7.9 项目素材池展示

- 音频/视频：保持现有卡片。
- 图片/艺术字（P3）：显示缩略图，拖拽到 overlay 轨道。
- 字体：不进入项目素材池，只出现在文字面板的字体下拉。
- 素材卡片增加来源徽标：
  - `素材库`：`asset.library` 非空；
  - `上传`：默认。

### 7.10 overlay 轨道（P3）

- `TimelineCanvas.vue` 增加 `overlay` 轨道渲染。
- `TrackInspector` / 新 `OverlayInspector.vue`：
  - 位置、缩放、旋转、透明度；
  - 持续时间；
  - 适配方式 `contain/cover/original`；
  - 混合模式（沿用现有）。
- 拖拽 `image` 素材到 overlay 轨道时，创建 `OverlayItem`。
- 艺术字模板额外显示槽位编辑区。

### 7.11 交互流程

**导入背景音乐：**

1. 左侧切到“在线素材库”。
2. 类型选“背景音乐”。
3. 点击卡片试听。
4. 点“导入到项目”。
5. 切回“项目素材”，看到新音频；拖到音频轨或点“加入时间线”。

**导入字体并应用：**

1. 在线素材库 → 字体 → 导入。
2. 选中文字/字幕 → 文字面板 → 字体下拉 → 项目字体。
3. 预览立即变化；导出使用同一字体文件。

**导入滤镜：**

1. 在线素材库 → 滤镜 → 安装到素材库。
2. 右侧滤镜面板刷新，出现新滤镜。
3. 应用到片段。

**导入艺术字（P3）：**

1. 在线素材库 → 艺术字 → 导入。
2. 拖到 overlay 轨道。
3. 在 OverlayInspector 填主标题/副标题。
4. 预览/导出使用同一模板渲染结果。

---

## 8. 渲染实现

### 8.1 字体解析

修改 `backend/app/rendering/text_render.py`：

```python
def resolve_font(
    family: str,
    size_px: int,
    weight: int,
    italic: bool,
    *,
    font_path: Path | None = None,
) -> ImageFont.FreeTypeFont:
    if font_path is not None and font_path.is_file():
        try:
            return ImageFont.truetype(str(font_path), size=max(8, int(size_px)))
        except OSError:
            pass
    # 旧逻辑回退
    ...
```

`render_text_block()` 增加参数：

```python
def render_text_block(
    item: TextItem,
    style: TextVisualStyle | TextStyle,
    frame_width: int,
    frame_height: int,
    *,
    font_path: Path | None = None,
) -> TextBlock:
```

`TimelineRenderer` 增加：

```python
self.fonts: dict[str, EditingFont] = {font.id: font for font in document.fonts}

def font_path_for_style(self, style) -> Path | None:
    font_id = getattr(style.font, "asset_id", None)
    if not font_id:
        return None
    font = self.fonts.get(font_id)
    if font is None:
        return None
    try:
        path = self.storage.resolve_project_relative_path(
            self.project_id, font.relative_path
        )
    except Exception:
        return None
    return path if path.is_file() else None
```

`text_frame()` 和封面渲染都传入 `font_path`。

### 8.2 默认字体

为了避免 Linux/无字体环境回退到无中文字形：

- 后端打包一份开源中文字体（如 Noto Sans SC / 思源黑体）：
  ```text
  backend/app/assets/fonts/NotoSansSC-Regular.otf
  backend/app/assets/fonts/LICENSE.txt
  ```
- `resolve_font()` 的最终回退顺序：
  1. 项目字体文件；
  2. 旧 family 映射（Windows 字体名，同时搜索常见 Linux/macOS 字体目录）；
  3. `EDITING_DEFAULT_FONT_PATH` 配置的字体；
  4. 常见 CJK 字体路径（Noto CJK / 文泉驿 / 苹方）；
  5. `DejaVuSans` / `ImageFont.load_default()`。
- 前端打包同一字体的 woff2，注册为 `sf-default`，作为 CSS 最终回退。
- 确保预览和导出使用同一字体族。

### 8.3 图片/艺术字 overlay（P3）

渲染顺序：

```text
视频轨（含转场/滤镜/变换）
  → overlay 轨（图片/艺术字，按轨道 index 从下到上）
  → 字幕/文字轨
```

`TimelineRenderer` 增加：

```python
def overlay_frame(self, time_ms: float) -> Image.Image | None:
    # 遍历 overlay 轨，加载图片，fit 到画布，应用 transform/opacity/blend
```

图片缓存：

- 按 `asset_id` 缓存 `PIL.Image`，避免每帧重新解码。
- 视频 overlay 走现有 `ClipFrameDecoder`（P4）。

图片适配：

- `contain`：保持比例，完整放入画布。
- `cover`：保持比例，填满画布，超出裁切。
- `original`：按原始像素尺寸，居中。

变换：

- 复用 `evaluate_transform()`。
- `transform.opacity` 控制透明度。
- `blend_mode` 复用现有混合逻辑。

### 8.4 艺术字（P3）

两条路线，按素材库能力选择：

**路线 A：素材库渲染 PNG（推荐先做）**

- 导入时请求素材库的渲染接口或下载预渲染 PNG。
- 工作台只保存 PNG + 槽位文案元数据。
- 预览和导出都使用 PNG。
- 优点：不引入 SVG 渲染依赖，不受字体影响。
- 缺点：文案替换需要素材库支持。

**路线 B：工作台内渲染 SVG（当前实现）**

- 使用 resvg CLI（`RESVG_BIN`），预览和导出共用同一个渲染器。
- 字体从在线 `fonts` 搜索并导入项目；WOFF/WOFF2 在导入时转换为 TTF/OTF，因为 resvg/fontdb 只接受原始 sfnt 字体。
- 渲染前会把 SVG 的 `font-family` 重写为字体文件内部 family，避免“素材库显示名”和“字体内部 family”不一致。
- 槽位按“相同文本分组 + 字号排序”推断主标题/副标题/其他文本；不依赖素材库元数据。
- 预览通过 `POST /api/projects/{id}/art-text/render` 返回 PNG，前端用 `<img>` 叠加；导出由 `TimelineRenderer` 调用同一渲染器。
- SVG 会先移除 `script`、`foreignObject`、事件属性和外部 `href`。
- 限制：SVG 没有自动换行，槽位文字过长可能溢出；`tspan` 内部样式会被简化；同一 family 的多个字重目前只导入匹配到的第一个。

**模板契约（建议素材库在 `extra` 中提供）：**

```json
{
  "canvas": [1200, 400],
  "slots": [
    {
      "id": "headline",
      "kind": "headline",
      "default": "OPEN LATE",
      "max_chars": 16,
      "x": 600,
      "y": 240,
      "anchor": "middle",
      "font_size": 104
    },
    {
      "id": "subline",
      "kind": "subline",
      "default": "NIGHT MARKET · 21:00",
      "max_chars": 24
    }
  ],
  "fonts": [
    {"family": "Anton", "asset_id": "fonts_xxx", "weight": 400}
  ]
}
```

如果素材库短期无法提供，工作台可以做启发式推断，但标记为实验能力，不阻塞 P0/P1。

### 8.5 合成顺序

`backend/app/rendering/compositor.py` 的 `compose_frame()`：

```python
canvas = 视频轨合成
overlay = overlay_frame(time_ms)
if overlay:
    canvas = Image.alpha_composite(canvas, overlay)
text = text_frame(time_ms)
if text:
    canvas = Image.alpha_composite(canvas, text)
```

封面截帧复用同一路径，保证带 overlay/字体。

---

## 9. 安全与合规

1. **Key 只在服务端**
   - 前端、Agent prompt、`project.json`、快照、日志都不出现。
   - 建议轮换已经在聊天中出现过的 Key。

2. **只代理配置的上游**
   - `asset_library_base_url` 固定。
   - `asset_id` 必须存在于 Catalog。
   - 不允许前端传任意 URL。

3. **内容校验**
   - 限制下载大小（`asset_library_max_bytes`）。
   - 校验扩展名、MIME、文件头。
   - 字体用 PIL 尝试加载。
   - 图片/SVG 校验格式。

4. **SVG 安全**
   - 如果只通过 `<img>` 预览，脚本不会执行。
   - 如果内联渲染，必须移除 `<script>`、`foreignObject`、外部 `href`、事件属性。
   - 更稳的方式是后端渲染成 PNG。

5. **Zip 安全**
   - 只允许白名单目录和扩展名。
   - 禁止 `..`、绝对路径、符号链接。
   - 限制解压总大小和文件数。

6. **许可证与署名**
   - 保存 `license` / `attribution`。
   - UI 展示来源和许可证。
   - 字体、BGM 尤其重要。

7. **项目可移植性**
   - 项目素材、字体都保存本地副本。
   - `project.json` 只保存相对路径/ID，不保存服务器绝对路径。

---

## 10. 测试计划

### 10.1 后端测试

新增：

- `backend/tests/test_asset_library_catalog.py`
  - 缓存写入/读取；
  - TTL 过期；
  - 上游不可用时返回 stale；
  - 搜索/筛选/分页；
  - 未配置 Key 返回 503。
- `backend/tests/test_asset_library_client.py`
  - 认证 Header；
  - Host Header 配置；
  - 超时/5xx 映射；
  - 内容大小限制。
- `backend/tests/test_asset_library_import.py`
  - 导入音频：创建 `MediaFile` + `EditingAsset`；
  - 重复导入幂等；
  - 导入字体：创建 `EditingFont`；
  - 导入效果：写入 manifest + `.installs.json`；
  - 非法类型/超大文件被拒绝。
- `backend/tests/test_editing_fonts.py`
  - schema 1.3 → 1.4 迁移；
  - `TextStyleFont.asset_id` 校验；
  - `resolve_font(font_path=...)` 使用项目字体；
  - 字体文件缺失回退。
- `backend/tests/test_editing_overlay.py`（P3）
  - overlay 轨道校验；
  - overlay 渲染合成顺序。
- `backend/tests/test_editing_effect_install.py`
  - bundle 解压安全；
  - 不支持 renderer kind 被拒绝；
  - 安装失败回滚。

回归：

- 现有 `test_editing_*`、`test_editing_effects_transitions.py` 全部通过。
- 旧工程 1.3 打开后自动迁移，不改变已有数据。

### 10.2 前端检查

- `npm run type-check` 通过。
- 手动验收：
  - 素材库搜索/筛选/分页；
  - 音频试听；
  - 导入音频后出现在项目素材池；
  - 字体导入后出现在文字面板，预览生效；
  - 刷新页面后字体仍生效；
  - 断网/上游不可用时显示缓存/错误；
  - 导入失败有明确提示；
  - 浏览器 Network 面板看不到上游 Key。

### 10.3 渲染 golden 测试

- 同一文字样式，使用项目字体渲染，前后端视觉接近。
- 中文字体在无 Windows 字体的环境下正常出字。
- 导入 BGM 后导出音频与预览一致。
- P3：overlay/艺术字在预览和导出中的位置/大小一致。

---

## 11. 分阶段落地

### P0：Catalog + 在线素材库面板 + BGM 导入

目标：打通“搜索 → 预览 → 导入 → 项目素材 → 时间线 → 导出”的完整链路。

后端：

- [ ] `config.py` / `.env.example` 增加在线库配置。
- [ ] 新增 `app/asset_library/schemas.py`、`client.py`、`catalog.py`、`importer.py`、`routes.py`。
- [ ] `main.py` 注册 router。
- [ ] `storage/local.py` 增加 `save_library_file()`。
- [ ] `importer.py` 支持 `bgm` / `sfx` 导入。
- [ ] `schemas/editing.py` 增加 `image` 类型、`LibrarySource`、`library` 字段、`fonts` 占位。
- [ ] `projection.py` 输出 `library` 来源。
- [ ] `bootstrap.py` 的 `_asset_from_media()` 支持 `image`（为 P3 预留）。
- [ ] `bootstrap.py` 的 `sync_assets()` 能同步新导入的音频。
- [ ] 新增 `api/routes/editing_library.py` 的导入接口。
- [ ] 测试：Catalog、导入、幂等、旧工程回归。

前端：

- [ ] `types/editing.ts` / `types/assetLibrary.ts`。
- [ ] `api/assetLibrary.ts`。
- [ ] `AssetLibraryPanel.vue`。
- [ ] `AssetPool.vue` 增加“项目素材 / 在线素材库”分段。
- [ ] `stores/editing.ts` 增加 `importLibraryAsset()`。
- [ ] 导入成功后刷新工程并提示。
- [ ] 错误/空状态/缓存状态。

验收：

- 能搜索并试听 21 首 BGM。
- 导入后出现在项目素材池。
- 能加入音频轨、预览、导出。
- 重复导入不产生重复素材。
- 浏览器看不到上游 Key。
- 上游不可用时，已导入素材仍可正常使用。

### P1：字体资源链路

目标：预览和导出使用同一个字体文件；支持在线字体导入。

后端：

- [ ] schema 1.4：`EditingFont`、`TextStyleFont.asset_id`、`document.fonts`。
- [ ] `migrate_v1_3_to_v1_4()`。
- [ ] `importer.py` 支持字体导入。
- [ ] `editing/service.py` 新增 `add_font()`。
- [ ] 新增字体内容路由。
- [ ] `projection.py` / `schemas/editing.py` 输出 `fonts`。
- [ ] `validation.py` 校验字体引用。
- [ ] `text_render.py` 的 `resolve_font(font_path=...)`。
- [ ] `TimelineRenderer` 解析项目字体。
- [ ] 打包默认中文字体 + 回退逻辑。
- [ ] 测试：迁移、字体导入、渲染、缺失回退。

前端：

- [ ] `EditingFont` 类型。
- [ ] `utils/fonts.ts`：`ensureProjectFont()` / `cssFontFamily()`。
- [ ] `PreviewStage.vue` 使用项目字体。
- [ ] `TextInspector.vue` / `SubtitleInspector.vue` 字体分组。
- [ ] 字体缺失/加载失败提示。

验收：

- 导入 woff2/ttf/otf 字体后可在文字面板选择。
- 预览立即生效，刷新后仍生效。
- 导出使用同一字体文件。
- 无 Windows 字体的环境下中文正常渲染。
- 旧工程未设置 `asset_id` 时行为不变。

### P2：滤镜/转场安装

目标：复用现有 manifest 体系，支持在线效果安装。

后端：

- [ ] `importer.py` 支持 `filters` / `transitions`。
- [ ] bundle 安全解压。
- [ ] 本地 schema/renderer 校验。
- [ ] `.installs.json`。
- [ ] `EffectLibrary` 刷新。
- [ ] 测试：安装、回滚、非法 kind。

前端：

- [ ] 素材库面板支持效果卡片。
- [ ] “安装到素材库”按钮。
- [ ] 安装后刷新滤镜/转场目录。
- [ ] 已安装标记。

验收：

- 安装带 LUT 的滤镜后，滤镜面板出现并可用。
- 不支持的 renderer kind 被拒绝且有提示。
- 安装失败不污染现有效果库。

### P3：图片 overlay + 艺术字

目标：支持贴纸/艺术字模板。

后端：

- [ ] `TrackType` 增加 `overlay`。
- [ ] `OverlayItem` + `EditingItem` 联合类型。
- [ ] 校验/投影/API。
- [ ] `TimelineRenderer.overlay_frame()`。
- [ ] 图片素材导入（`image` 类型）。
- [ ] SVG 安全校验/光栅化（按素材库能力）。
- [ ] 艺术字模板槽位契约。
- [ ] 测试：overlay 校验、合成顺序、封面。

前端：

- [ ] overlay 轨道渲染。
- [ ] `OverlayInspector.vue`。
- [ ] 图片素材拖拽到 overlay 轨。
- [ ] 艺术字槽位编辑。
- [ ] 项目素材池显示图片缩略图。

验收：

- 导入图片/艺术字后能放到 overlay 轨道。
- 预览和导出位置/大小/透明度一致。
- 艺术字可替换主/副标题（在素材库支持槽位的前提下）。
- 无槽位元数据的 SVG 标记为“不可编辑”，不阻塞其他素材。

### P4：视频叠加 / 动态图形 / 打磨

- 视频 overlay 走 `ClipFrameDecoder`。
- `motion_graphics` 支持。
- 素材来源徽标、替换流程、许可证展示。
- 素材库更新/重新导入。
- 大文件缓存与磁盘优化。
- 更多错误态和可观测性。

---

## 12. 需要素材库配合的事项

按优先级：

1. **`art_text` 槽位元数据**
   - 在 `extra.slots` 中提供可编辑文字槽位（id/kind/default/max_chars/x/y/anchor/font_size）。
   - 或者在 SVG 中使用 `data-sf-slot` 标记。

2. **`art_text` 字体依赖**
   - 在 `extra.fonts` 中提供字体 family + 对应 `fonts` 素材 ID。
   - 最好在 SVG 内嵌 `@font-face`（base64），保证浏览器和渲染器一致。

3. **预览图/渲染图**
   - 为 `art_text` 提供缩略图。
   - 最好提供带文案参数的渲染接口，返回 PNG/WebP。

4. **字体上架**
   - 当前 `fonts` 索引为 0。
   - 字体 `extra` 至少包含 `family`，建议包含 `license`、`weight`、`style`。

5. **许可证/署名**
   - 每个素材提供 `license` / `attribution`。

6. **版本与不可变性**
   - 同一 `id` 的内容更新应升 `version`，并保留历史下载。
   - 工作台会在导入时记录 `sha256`。

7. **Agent 预览接口（后续）**
   - 如果希望 Agent 在导入前预览，需要 Agent API 提供 `preview`（当前只有 Admin API 有）。

---

## 13. 风险与开放问题

| 风险 | 说明 | 应对 |
| --- | --- | --- |
| 域名 TLS 握手失败 | 本地 Windows 访问域名失败，IP + Host 正常 | Base URL / Host Header / verify 可配置；部署环境实测 |
| 字体许可证 | 在线字体可能不允许嵌入/商用 | 保存并展示 license；默认字体用开源字体 |
| 艺术字字体缺失 | SVG 引用 Google Fonts，未内嵌 | 素材库补字体依赖/内嵌；否则走素材库渲染 PNG |
| SVG 滤镜支持 | `feGaussianBlur`/`feMerge` 在部分渲染器不支持 | 优先素材库渲染 PNG；工作台不自己实现复杂 SVG |
| 大文件下载 | BGM 单曲 7MB+，视频更大 | 流式下载、大小上限、超时、失败清理 |
| 项目体积 | 每项目复制字体/BGM | 先保证可复现；后续可做内容寻址缓存/硬链接 |
| 旧工程兼容 | schema 1.3 → 1.4 | 迁移只补版本/默认字段；回归测试 |
| 字体字重 | 在线字体可能只有一个字重 | UI 提示；后续按字体实际字重展示 |
| 素材库不可用 | 在线库宕机 | 已导入素材不受影响；Catalog 展示 stale 缓存 |

开放问题：

1. 艺术字是走“素材库渲染 PNG”还是“工作台 resvg”？建议先推动前者。
2. 字体是否允许跨项目复用（全局缓存）？P1 先按项目复制，后续优化。
3. 在线素材库的 `version` 语义是否稳定？导入时记录 version + sha256，更新流程后续再做。
4. 是否需要“素材库管理页”（查看已导入、更新、删除）？P4 再做。
5. Agent 后续接入时，是否需要给导演 Agent 注入 BGM 目录摘要？这是 Agent 阶段的设计，不影响工作台。

---

## 14. 实施顺序建议

按代码依赖排序：

```text
1. config + storage.save_library_file
2. asset_library.schemas + client + catalog
3. asset_library.routes（types/search/content/refresh）
4. 前端 types + api + AssetLibraryPanel + AssetPool 分段
5. 导入链路（BGM）→ P0 验收
6. schema 1.4 + EditingFont + 字体导入 → P1 验收
7. text_render 字体解析 + 默认字体 → P1 验收
8. 效果安装 → P2 验收
9. overlay 轨道 + 图片导入 + 艺术字契约 → P3 验收
10. 视频叠加/动态图形/打磨 → P4
```

每一步都应保持：

- `npm run type-check` 通过；
- 后端测试通过；
- 旧工程可正常打开；
- 不把在线 Key 泄漏到前端/工程文件；
- 导入失败可回滚/可重试。