# StoryForge 滤镜 / 转场示例素材包

用于手动上传到在线素材库的示例数据，共 **6 个滤镜 + 5 个转场**。

所有 manifest 已用 StoryForge 当前的 `EffectLibrary` 和在线素材库安装器校验通过：

- 滤镜：`storyforge.filter/1`
- 转场：`storyforge.transition/1`
- 不含脚本、DLL 或任何可执行文件，只有声明式 JSON 和一个 `.cube` LUT

---

## 1. 目录说明

```text
filter_transition_samples/
├── README.md                 # 本说明
├── index.json                # 全部素材的元数据，可直接对照录入素材库
├── catalog.csv               # 同样的元数据表格版（Excel 可直接打开）
├── filters/                  # 单个滤镜 manifest
├── luts/                     # LUT 文件（目前只有 golden_hour.cube）
├── transitions/              # 单个转场 manifest
├── bundles/
│   ├── filters/              # 每个滤镜一个 ZIP，上传优先用这个
│   └── transitions/          # 每个转场一个 ZIP
└── tools/build_samples.py    # 重新生成以上文件的脚本（不需要上传）
```

`index.json` / `catalog.csv` 中每条记录包含：

- `asset_type`：在线素材库卡片的**类型**，必须是 `filters` 或 `transitions`
- `id`：滤镜 `id` 或转场 `type`，上传后不要修改
- `label` / `description` / `category` / `tags` / `version`
- `bundle`：推荐上传的 ZIP 路径
- `manifest`：如果素材库只支持单 JSON，则上传这个文件
- `has_lut`：是否依赖 `.cube`

---

## 2. 推荐上传方式：ZIP Bundle

对每个素材，在在线素材库中创建一张卡片，然后上传对应的 ZIP：

```text
bundles/filters/<id>.zip
bundles/transitions/<id>.zip
```

ZIP 内部结构（StoryForge 安装器要求的固定布局）：

```text
# 滤镜
filters/<id>.json

# 带 LUT 的滤镜
filters/golden_hour_lut.json
luts/golden_hour.cube

# 转场
transitions/<type>.json
```

ZIP 根目录必须直接是 `filters/`、`transitions/`、`luts/`，不要额外套一层文件夹。

StoryForge 导入时会优先请求：

```http
GET /assets/{library_asset_id}/bundle
```

拿到 ZIP 后解压、校验并安装到 `ASSET_LIBRARY_DIR`。

---

## 3. 备选上传方式：单 Manifest

如果在线素材库只支持单文件，把 `filters/*.json` 或 `transitions/*.json` 作为卡片内容上传，StoryForge 会回退请求：

```http
GET /assets/{library_asset_id}/manifest
```

### 带 LUT 的滤镜

`golden_hour_lut` 不能只上传 JSON，必须同时提供：

```text
filters/golden_hour_lut.json
luts/golden_hour.cube
```

manifest 中固定写的是：

```json
"lut": "../luts/golden_hour.cube"
```

请保持这两个文件的相对位置不变。如果素材库不支持 bundle，请把 `.cube` 放到素材库的 LUT 目录，并确保下载到项目时仍能按上面的相对路径解析。

---

## 4. 在线素材库卡片字段

上传时建议按下面的映射填写：

| 素材库字段 | 值 |
| --- | --- |
| 类型 / type | `filters` 或 `transitions`（必须精确匹配） |
| 名称 / name | `index.json` 里的 `label` |
| 描述 / description | `index.json` 里的 `description` |
| 版本 / version | `1.0.0` |
| 分类 / category | `index.json` 里的 `category` |
| 标签 / tags | `index.json` 里的 `tags` |
| 内容 / bundle | `bundles/.../<id>.zip` |
| 单文件 manifest | `filters/<id>.json` 或 `transitions/<type>.json` |

StoryForge 导入器只对受支持的类型集合（音频、字体、art_text、overlays、motion_graphics、filters、transitions）执行对应导入；`asset.type` 不在支持集合时抛出 `AssetLibraryUnsupportedError`（例如提示“该类型的导入将在后续阶段开放”），不会当成普通文件导入。`motion_graphics` 的结构化规格当前未支持。

---

## 5. 素材清单

### 滤镜（type = `filters`）

| ID | 名称 | 分类 | 参数 | 说明 |
| --- | --- | --- | --- | --- |
| `cinema_teal_orange` | 青橙电影 | film | `strength` 0–1 | 暗部偏青、高光偏橙 |
| `faded_memory` | 褪色回忆 | vintage | `strength` 0–1 | 抬黑位、降饱和 |
| `night_neon` | 夜雨霓虹 | night | `strength` 0–1 | 夜景蓝青、压红 |
| `dream_halo` | 梦境柔光 | blur | `radius` 0–24 | 提亮 + 高斯柔光 |
| `detail_crisp` | 细节增强 | sharpen | `amount` 0–2 | 对比 + 3×3 锐化 |
| `golden_hour_lut` | 黄金时刻 LUT | lut | `strength` 0–1 | 17³ `.cube` LUT |

### 转场（type = `transitions`）

| ID | 名称 | 轨道 | 渲染原语 | 默认 | 参数 |
| --- | --- | --- | --- | --- | --- |
| `soft_wipe_left` | 柔和擦除（左） | video | wipe | 700 ms | `direction`, `softness_px` |
| `slide_push_up` | 向上推入 | video | slide | 600 ms | `direction`, `fade` |
| `drift_zoom` | 漂移缩放 | video | zoom_dissolve | 900 ms | `zoom_from`, `curve` |
| `quick_soft_cut` | 快速柔切 | video | dissolve | 250 ms | `curve` |
| `music_crossfade` | 音乐交叉淡化 | audio | audio_crossfade | 400 ms | `curve` |

---

## 6. 上传后在 StoryForge 中使用

1. 打开项目 → 剪辑工作台。
2. 左侧「在线素材库」→ 选择「滤镜」或「转场」。
3. 点击导入；如果刚上传，先刷新素材库目录。
4. 导入成功后：
   - 滤镜出现在右侧「滤镜」面板和视频片段的效果列表；
   - 转场出现在右侧「转场」面板；
   - LUT 滤镜的 3D LUT 会通过 `/editing/effects/luts/{filter_type}` 提供给预览。

---

## 7. 本地校验（可选）

把 `filters/` 和 `transitions/` 复制到**当前数据目录**下的 `asset_library/`，并保持 `luts/` 的相对位置：

```text
<data_dir>/asset_library/
├── filters/*.json
├── luts/golden_hour.cube
└── transitions/*.json
```

`<data_dir>` 默认 `%LOCALAPPDATA%\\StoryForge`（开发时可用 `STORYFORGE_DATA_DIR` 指向包含 `asset_library/` 的目录）。仓库内的 `storage/asset_library/` 现在只是首启种子模板来源：数据目录已初始化后，再往仓库该目录复制不会被运行时读取。

然后刷新编辑器里的素材库，或调用：

```http
GET /api/projects/{project_id}/editing/effects/catalog
GET /api/projects/{project_id}/editing/transitions/catalog
```

响应中的 `errors` 应为空。

---

## 8. 维护约定

- 已发布的 ID 视为稳定契约：工程只保存 `type` 和参数，不保存 manifest 内容。改变同一个 ID 的矩阵/曲线会影响旧工程和旧导出；视觉语义变化请发布新 ID（例如 `cinema_teal_orange_v2`）。
- ID 必须匹配 `^[a-z][a-z0-9_]{1,39}$`，且不能与内置 ID 冲突。
- 修改 manifest 后重新运行：

```bash
python asset_example/filter_transition_samples/tools/build_samples.py
```

会重新生成 manifest、LUT、`index.json`、`catalog.csv` 和全部 ZIP。