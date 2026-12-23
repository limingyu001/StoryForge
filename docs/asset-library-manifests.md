# StoryForge 素材库 Manifest 规范：自定义滤镜与转场

> 适用版本：工程 schema `1.7`（滤镜/转场字段自 1.3 起未变），素材库 manifest v1
> 状态：**已实现**。内置滤镜/转场和用户素材库使用同一套 JSON 规范。

## 1. 设计目标

在线素材库会提供大量滤镜和转场。为了避免每个素材都要求改代码，StoryForge 把滤镜和转场定义成**声明式 JSON manifest**：

- 滤镜：颜色矩阵 + 通道曲线 + 高斯模糊/锐化 + `.cube` 3D LUT + 安全表达式，由统一的预览/导出渲染器执行；
- 转场：从固定渲染器原语（叠化/滑动/擦除/缩放）中选择，配置参数和时长范围；
- manifest 只能是数据，不能是脚本、DLL 或任意代码；
- 内置项、用户库、后续在线库共用同一套 schema 和校验；
- 前后端目录接口直接合并，编辑器动态生成效果列表、参数控件和转场列表。

这让在线素材库可以直接下载 JSON（以及 LUT 文件）到本地目录，而不需要执行第三方代码。

---

## 2. 目录与加载

### 2.1 素材库目录

由 `ASSET_LIBRARY_DIR` 配置，默认 `<data_dir>/asset_library/`（`data_dir` 默认 `%LOCALAPPDATA%\\StoryForge`；首启从程序目录 `assets/asset_library` 或 `storage/asset_library` 种子复制）。目录结构：

```text
<data_dir>/asset_library/
├── filters/
│   ├── warm_film.json
│   └── ...
├── luts/
│   ├── warm.cube
│   └── ...
└── transitions/
    ├── soft_wipe.json
    └── ...
```

目录不存在时只加载内置项，不会报错。

内置 manifest 打包在：

```text
backend/app/effect_library/manifests/filters/
backend/app/effect_library/manifests/transitions/
```

### 2.2 热加载

后端每次读取效果/转场目录时会检查目录与文件的 mtime：

- 新增、修改、删除 manifest 后，下一次打开编辑器、刷新目录或提交效果时会重新加载；
- 前端在「效果」/「转场」面板点「刷新素材库」即可重新拉取目录；
- 加载失败的文件不会让整个目录挂掉，而是记录到目录响应的 `errors` 数组，前端会显示前两条错误。

### 2.3 ID 与冲突

- 滤镜 ID / 转场 ID：`^[a-z][a-z0-9_]{1,39}$`；
- 内置 ID 不能被用户 manifest 覆盖；重复 ID 会被跳过并记录错误；
- 滤镜 ID 不能与核心效果 `opacity` / `audio_gain` 冲突（`color_correct` 已改为内置滤镜）；
- 想改内置滤镜的外观，请使用新 ID（例如 `warm_film_v2`）。
- **已发布的 ID 应视为稳定契约**：工程只保存 `type` 和参数，不保存 manifest 内容。修改同一个 ID 的矩阵/曲线会改变旧工程和旧导出；视觉语义变化请发布新 ID。删除已被工程引用的 manifest 会让工程校验失败，因此在线库应保留历史版本文件。
- `version` 用于素材库展示/更新判断；当前不参与渲染选择。

### 2.4 目录接口

```http
GET /api/projects/{project_id}/editing/effects/catalog
GET /api/projects/{project_id}/editing/transitions/catalog
```

每条记录都带有：

```json
{
  "type": "warm_film",
  "label": "暖调胶片",
  "description": "...",
  "author": "StoryForge",
  "version": "1.0.0",
  "category": "",
  "tags": [],
  "thumbnail": "",
  "source": "builtin",
  "kind": "filter",
  "params": [],
  "renderer": {}
}
```

`source` 为 `builtin` 或 `library`。响应顶层还有：

```json
{
  "version": "1.1",
  "types": [],
  "errors": ["broken.json: renderer.matrix 必须是 4x5 共 20 个数"]
}
```

---

## 3. 滤镜 manifest

### 3.1 完整示例

```json
{
  "schema": "storyforge.filter/1",
  "id": "warm_film",
  "label": "暖调胶片",
  "description": "轻微提亮红通道、压低蓝通道，适合日常与人物素材。",
  "author": "StoryForge",
  "version": "1.0.0",
  "category": "film",
  "tags": ["warm", "portrait"],
  "thumbnail": "",
  "targets": ["video"],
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
    "matrix": [
      1.06, 0.02, 0, 0, 0.01,
      0.01, 1.01, 0, 0, 0,
      0, 0.01, 0.92, 0, 0,
      0, 0, 0, 1, 0
    ],
    "mix_param": "strength"
  }
}
```

### 3.2 字段

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `schema` | 是 | 固定 `storyforge.filter/1` |
| `id` | 是 | 效果类型 ID，同时作为 `EffectInstance.type` |
| `label` | 是 | 显示名称 |
| `description` | 否 | 面板说明 |
| `author` / `version` | 否 | 素材库元数据 |
| `category` / `tags` | 否 | 在线素材库分类与搜索 |
| `thumbnail` | 否 | 缩略图 URL 或素材库相对路径；当前 UI 暂不渲染 |
| `targets` | 否 | 目前只允许 `["video"]` |
| `params` | 否 | 数字参数定义；v1 只支持 `number` |
| `renderer` | 是 | 见下 |

### 3.3 Renderer：`color_pipeline`

```json
{
  "kind": "color_pipeline",
  "matrix": ["0.9 + 0.1 * p_strength", 0, 0, 0, 0, "..."],
  "curves": {
    "r": "clamp(pow(r, 0.95), 0, 1)",
    "g": "clamp(pow(g, 0.98), 0, 1)",
    "b": "clamp(pow(b, 1.04), 0, 1)"
  },
  "mix": 1,
  "mix_param": "strength"
}
```

- `matrix`：4×5 颜色矩阵，20 个数。可以写数字，也可以写表达式字符串；矩阵表达式只能使用 `p_*` 参数和 `PI/E`，不能引用 `r/g/b`（通道变量只在 `curves` 中可用）。
  - R 行：`R' = m0*R + m1*G + m2*B + m4`
  - G 行：`m5..m9`；B 行：`m10..m14`
  - 第 4 列 alpha 系数会被忽略；第 4 行 alpha 会被强制为 `[0,0,0,1,0]`，滤镜不改变透明通道。
- `curves`：每个通道一条 0..1 映射表达式；渲染时采样为 256 级 LUT，再做混合。
  - `r` 表达式只能使用 `r` 和参数变量（`p_*`），不能引用 `g/b`；
  - `g` 只能使用 `g`，`b` 只能使用 `b`；
  - 未提供的通道保持原值。
- `mix`：0..1 固定混合强度，默认 1。
- `mix_param`：指定一个 0..1 数字参数作为运行时强度；与 `mix` 二选一，`mix_param` 优先。
- `lut`：可选，`.cube` 文件相对 manifest 的路径，例如 `"../luts/warm.cube"`。LUT 文件必须位于素材库根目录内。
- `spatial`：可选，空间滤镜列表，在颜色/LUT 之后执行：
  ```json
  "spatial": [
    {"kind": "gaussian_blur", "param": "radius"},
    {"kind": "sharpen", "param": "amount"}
  ]
  ```
  - `gaussian_blur`：使用 `param` 引用的数字参数，或 `radius` 固定值（0–128）；
  - `sharpen`：使用 `param` 引用的数字参数，或 `amount` 固定值（0–4）；采用 3×3 反锐化卷积核。
- 执行顺序：matrix → curves → LUT → spatial；多个滤镜按片段 `effects` 数组顺序叠加。为保证预览/导出一致，**所有滤镜的颜色阶段先执行，空间阶段后执行**。
- 表达式矩阵/曲线在 manifest 加载时用默认参数做语法与求值校验；效果参数写入时再校验范围，运行期仍会做兜底。

### 3.4 表达式语法

变量：

| 变量 | 含义 |
| --- | --- |
| `r` / `g` / `b` | 当前通道值 0..1（曲线中只有对应通道可用） |
| `p_<参数名>` | manifest `params` 中的数字参数；如 `p_strength` |
| `PI` / `E` | 常量 |

运算符：

```text
+ - * / %  < <= > >= == !=  && || !  ?:  ( )
```

函数：

```text
clamp(x, low, high)   min(...)   max(...)   abs(x)
floor(x)  ceil(x)  round(x)  sqrt(x)  pow(base, exp)
exp(x)  log(x)  sin(x)  cos(x)  tan(x)
mix(a, b, t)  step(edge, x)  smoothstep(edge0, edge1, x)
```

约束：

- 表达式长度 ≤ 512 字符，AST 节点 ≤ 128；
- 不允许属性访问、下标、赋值、lambda、导入、循环、关键字参数；
- 除零、负数开方、非法 log、溢出等在运行期按 0 处理；
- 最终结果夹到 `0..1`；
- 校验失败会返回 `422 EDITING_VALIDATION_FAILED`，并指出 manifest 文件名与参数。

### 3.5 使用参数控制矩阵

矩阵/曲线可以用 `p_<参数名>` 写公式，例如：

```json
"params": {
  "strength": {"label": "强度", "type": "number", "min": 0, "max": 1, "default": 0.8}
},
"renderer": {
  "kind": "color_pipeline",
  "matrix": [
    "0.9 + 0.1 * p_strength", 0, 0, 0, 0,
    0, "0.82 + 0.18 * p_strength", 0, 0, 0,
    0, 0, "0.62 + 0.38 * p_strength", 0, 0,
    0, 0, 0, 1, 0
  ]
}
```

### 3.6 3D LUT 文件

- 只支持 `.cube` 3D LUT（`LUT_3D_SIZE` 2–129），不支持 1D LUT；`DOMAIN_MIN/DOMAIN_MAX` 必须是 0..1；
- 文件相对 manifest 解析，且必须位于素材库根目录或内置 `manifests/` 内；
- 后端加载时解析并校验，导出时用三线性插值应用；
- 前端通过以下接口获取 RGBA8 二进制纹理（长度 = `size³ × 4`）：
  ```http
  GET /api/projects/{project_id}/editing/effects/luts/{filter_type}
  ```
  响应头 `X-Lut-Size` 给出尺寸；浏览器用 WebGL2 `sampler3D` 直接采样；
- `mix_param` 会按强度把 LUT 结果与原图混合；
- 在线素材库发布 LUT 滤镜时，需要同时同步 manifest 和 `.cube` 文件，保持相对路径不变。

### 3.7 渲染路径

- 导出：**单一 FFmpeg 导出引擎**（`backend/app/rendering/engine.py`）。颜色阶段（矩阵 / 曲线 / 3D LUT）与空间阶段（高斯模糊 / 3×3 锐化）编译为 FFmpeg 滤镜（`lut3d`、`gblur`、`convolve` 等，见 `backend/app/rendering/ffmpeg_filters.py`），与变换、透明度、转场、混合、文字/叠加一起进入一条 FFmpeg filter graph 完成解码与 H.264/AAC 编码。
- 预览（无 LUT）：编译为 SVG `<feColorMatrix>` + `<feComponentTransfer>` + `<feGaussianBlur>` / `<feConvolveMatrix>`，通过 `filter: url(#sf-filter-<itemId>)` 应用到视频层。
- 预览（含 LUT）：用 WebGL2 画布完成 matrix / curves / LUT 颜色阶段，再把 SVG 空间滤镜应用到画布；原有 transform / opacity / blend 继续作用在外层。
- 封面（frame 模式）通过同一 FFmpeg 导出路径生成（`backend/app/rendering/service.py`），因此带滤镜。

### 3.8 滤镜限制

- 只支持视频片段，不支持音频/文字/轨道级/序列级滤镜；
- 空间效果只有高斯模糊和 3×3 锐化，没有暗角、噪点、蒙版、位移等；
- 表达式不能访问相邻像素、坐标或时间；
- 参数只支持 `number`，不支持枚举/字符串/布尔；
- LUT 只有 3D `.cube`，不支持 1D LUT；LUT 尺寸上限 129；
- 预览的模糊使用 SVG 高斯模糊，导出使用 FFmpeg `gblur` 滤镜（锐化为 FFmpeg 卷积），视觉接近但不保证逐像素一致。

---

## 4. 转场 manifest

### 4.1 完整示例

```json
{
  "schema": "storyforge.transition/1",
  "type": "soft_wipe",
  "label": "柔和擦除",
  "description": "带柔边的横向擦除。",
  "author": "StoryForge",
  "version": "1.0.0",
  "category": "wipe",
  "tags": ["soft"],
  "thumbnail": "",
  "track_types": ["video"],
  "renderer": {"kind": "wipe"},
  "default_duration_ms": 700,
  "min_duration_ms": 200,
  "max_duration_ms": 2500,
  "default_alignment": "center",
  "alignments": ["center", "start", "end"],
  "params": {
    "direction": {
      "label": "方向",
      "type": "enum",
      "options": ["left", "right", "up", "down"],
      "default": "left"
    },
    "softness_px": {
      "label": "边缘柔化",
      "type": "number",
      "min": 0,
      "max": 64,
      "default": 24
    }
  }
}
```

### 4.2 字段

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `schema` | 是 | `storyforge.transition/1` |
| `type` | 是 | 转场 ID，作为 `Transition.type` |
| `label` / `description` | 是 / 否 | 面板展示 |
| `author` / `version` / `category` / `tags` / `thumbnail` | 否 | 素材库元数据 |
| `track_types` | 否 | `["video"]` 或 `["audio"]`，默认 video |
| `renderer.kind` | 是 | 渲染器原语，见下表 |
| `default_duration_ms` | 否 | 默认时长，默认 500 |
| `min_duration_ms` / `max_duration_ms` | 否 | 允许的时长范围 |
| `default_alignment` / `alignments` | 否 | 切点对齐方式 |
| `params` | 否 | `number` / `boolean` / `enum` / `string` 参数定义 |

### 4.3 支持的渲染器原语

| `renderer.kind` | 轨道 | 参数 | 预览/导出 |
| --- | --- | --- | --- |
| `dissolve` | video | `curve`（linear / ease_in_out） | CSS/FFmpeg 帧混合 |
| `slide` | video | `direction`、`fade` | CSS 位移 / FFmpeg 滤镜图 |
| `wipe` | video | `direction`、`softness_px` | CSS mask / FFmpeg 滤镜图 |
| `zoom_dissolve` | video | `zoom_from`、`curve` | CSS scale / FFmpeg 滤镜图 |
| `audio_crossfade` | audio | `curve`（linear / equal_power） | 音频增益包络 |

manifest 只能选择这些原语并配置参数，**不能注入新的渲染代码**。如果在线素材库需要全新的视觉算法，必须先在前后端实现新的 `renderer.kind`，再把 kind 加入 `SUPPORTED_RENDERER_KINDS` 和前端 `transitionVisual`。

### 4.4 参数定义

```json
{
  "direction": {
    "label": "方向",
    "type": "enum",
    "options": ["left", "right"],
    "default": "left"
  },
  "softness_px": {
    "label": "柔化",
    "type": "number",
    "min": 0,
    "max": 64,
    "default": 24
  }
}
```

支持 `number`（`min/max`）、`boolean`、`enum`（`options`）、`string`。前端会根据这些定义生成控件。

---

## 5. 在线素材库接入流程

在线素材库效果已通过 `AssetImporter` 接入，不需要改动 StoryForge 的渲染代码，流程如下：

1. 素材库服务按 `filter manifest` / `transition manifest` 校验并生成 JSON（LUT 滤镜同时提供 `.cube` 并保持 manifest 中的相对路径）；
2. 用户在素材库面板导入，或由剪辑 Agent 的 `import_asset` 工具导入：`AssetImporter.import_asset` 优先下载 `/assets/{id}/bundle`（404 时回退 `/manifest`），校验后把 manifest/LUT 落到 `<data_dir>/asset_library/{filters,transitions,luts}/`，并在 `.installs.json` 登记安装；`replace=true` 复用/清理旧记录与受影响引用；
3. `EffectLibrary` 按下一次读取目录/文件 mtime 热加载；编辑器的「刷新素材库」会重新拉取上游目录；
4. 添加效果/转场时，实例只保存 `type` 和参数，工程文档保持可移植；
5. 导出使用工程模板与 manifest 快照，manifest 后续升级不会改变已经导出的成片。

建议在线库额外提供：

- `version` 和 `id`，用于冲突检测和更新；
- `thumbnail`，用于素材库卡片；
- `category` / `tags`，用于筛选搜索；
- `sha256`（可在下载器侧校验，manifest 本身不存文件内容）；
- 失败 manifest 的可见错误，而不是静默跳过。

由于滤镜只引用内嵌的矩阵/曲线，转场只引用原语，**在线库不需要下载可执行插件**。这避免了第三方代码执行风险。

---

## 6. 开发者扩展新原语

如果确实需要全新的视觉效果：

1. 后端增加 `renderer.kind` 实现（滤镜链编译在 `backend/app/rendering/filters.py`，FFmpeg 滤镜图/转场在 `backend/app/rendering/ffmpeg_filters.py` 与 `backend/app/rendering/engine.py`）；
2. 前端增加预览实现（滤镜 `frontend/src/utils/filterExpression.ts` / `filterPipeline.ts`，转场 `frontend/src/utils/transitionPreview.ts`）；
3. 把 kind 加入 `backend/app/effect_library/schemas.py` 的 `SUPPORTED_RENDERER_KINDS`；
4. 补 manifest、预览/导出 golden image 对比和 API 测试；
5. 更新本文与 `docs/transition-catalog.md`。

---

## 7. 校验与安全

- manifest 使用 Pydantic 严格校验，未知字段拒绝；
- 滤镜表达式用 AST 白名单，不使用 `eval/exec`；
- 转场只能选择白名单渲染器；
- manifest 文件大小上限 512 KB；
- 目录报错在 API 的 `errors` 中返回，前端显示前两条；
- 效果参数范围、时长范围、对齐方式、轨道类型全部在写入时校验；
- 渲染器在运行期对 NaN/Inf、除零和非法表达式做兜底。

---

## 8. 与旧效果的关系

- `opacity`、`audio_gain` 仍是核心效果，行为不变；
- `color_correct` 已从核心效果迁移为内置滤镜 manifest，旧工程的 `color_correct` 效果会直接按新滤镜渲染；
- 内置滤镜包括 `warm_film`、`mono`、`cool_tone`、`vivid`、`soft_blur`、`sharpen`、`warm_lut`、`color_correct`，全部通过 manifest 加载并进入预览/导出；
- 旧工程没有滤镜效果时完全不受影响；
- 滤镜仍使用现有 `EffectInstance` / `EffectParam`，自 schema `1.3` 起没有新增持久化字段；当前工程 schema 为 `1.7`（后续版本增加的是字体、叠加、音频包络、beat 等，不涉及滤镜结构）。