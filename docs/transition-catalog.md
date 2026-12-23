# StoryForge 标准转场参数清单（v1.1）

> 文档审查注记：转场出口已改为单一 FFmpeg 引擎（`rendering/engine.py` + `rendering/ffmpeg_filters.py` + `rendering/audio_mix.py`），旧 `compositor.py` 已删除；本清单的转场类型/参数/渲染约束与内置 manifest 及接口 payload 一致。

本清单是工作台预览与后端导出的唯一转场契约。机器可读版本见
[`transition-catalog.json`](./transition-catalog.json)，接口为
`GET /api/projects/{project_id}/editing/transitions/catalog`。

内置转场来自 `backend/app/effect_library/manifests/transitions/*.json`，
用户/在线素材库转场放在 `ASSET_LIBRARY_DIR/transitions/*.json`，两者使用同一套
`storyforge.transition/1` schema，详见
[`asset-library-manifests.md`](./asset-library-manifests.md)。

新增转场分两种情况：

1. **只组合已有渲染原语**：新增一个 manifest 即可，不需要改代码；`renderer.kind`
   只能取 `dissolve` / `slide` / `wipe` / `zoom_dissolve` / `audio_crossfade`。
2. **增加新的视觉效果算法**：需要同时更新前端 `transitionPreview.ts`、后端
   `rendering/ffmpeg_filters.py` 与 `rendering/engine.py`，并把新 kind 加入 manifest schema 的白名单。

`docs/transition-catalog.json` 应与当前接口 payload 一致；添加/删除内置转场后需要重新生成。
未在清单中声明的参数、越界值、非法枚举值一律拒绝（HTTP 422）。

## 公共字段

| 字段 | 说明 |
|---|---|
| `type` | 转场类型 ID，实例保存的字符串 |
| `track_types` | 可用轨道：`video` / `audio` |
| `renderer.kind` | 渲染器标识，预览与导出按它分派 |
| `default_duration_ms` | 新增时的默认时长 |
| `min_duration_ms` / `max_duration_ms` | 允许的时长范围 |
| `default_alignment` / `alignments` | 对齐方式：`center` / `start` / `end` |
| `params` | 参数定义数组，字段为 `name/type/default/min/max/options` |
| `source` | `builtin` 或 `library` |
| `version` / `author` / `description` | 素材库元数据 |
| `category` / `tags` / `thumbnail` | 在线素材库分类与展示预留字段 |

实例字段：`type`、`duration_ms`、`alignment`、`params`。`params` 未提供时由
服务端补默认值；渲染器不得自行发明参数。

## 对齐语义

切点为 `to_item.timeline_start_ms`（等于 `from_item.timeline_end_ms`），转场时长为 `d`：

| alignment | 时间窗口 | 需要的素材余量 |
|---|---|---|
| `center` | `[cut - d/2, cut + d/2]` | 前片段右侧 `d/2`，后片段左侧 `d/2` |
| `start` | `[cut, cut + d]` | 前片段右侧 `d` |
| `end` | `[cut - d, cut]` | 后片段左侧 `d` |

素材余量不足时不再拒绝：源时间 clamp 到素材边界并冻结画面，同时在工程
warnings 中提示“素材余量不足，预览/导出将冻结画面”。

## 转场列表

### 1. `cross_dissolve` 交叉叠化

- 轨道：video；`renderer.kind = dissolve`
- 默认 500ms，范围 100–5000ms
- 参数：

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `curve` | enum `linear` / `ease_in_out` | `linear` | 透明度曲线 |

### 2. `slide` 滑动

- 轨道：video；`renderer.kind = slide`
- 默认 500ms，范围 100–5000ms
- 参数：

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `direction` | enum `left/right/up/down` | `left` | 新画面进入方向 |
| `fade` | boolean | `false` | 滑动同时是否淡化 |

### 3. `wipe` 擦除

- 轨道：video；`renderer.kind = wipe`
- 默认 600ms，范围 100–5000ms
- 参数：

| 参数 | 类型 | 默认 | 范围 | 说明 |
|---|---|---|---|---|
| `direction` | enum `left/right/up/down` | `right` | — | 新画面揭示方向 |
| `softness_px` | number | 16 | 0–128 | 擦除边缘柔化像素 |

### 4. `zoom_dissolve` 缩放叠化

- 轨道：video；`renderer.kind = zoom_dissolve`
- 默认 700ms，范围 100–5000ms
- 参数：

| 参数 | 类型 | 默认 | 范围 | 说明 |
|---|---|---|---|---|
| `zoom_from` | number | 1.15 | 0.5–2.0 | 新画面起始缩放 |
| `curve` | enum `linear` / `ease_in_out` | `ease_in_out` | — | 缩放与透明度曲线 |

### 5. `audio_crossfade` 音频交叉淡化

- 轨道：audio；`renderer.kind = audio_crossfade`
- 默认 250ms，范围 50–10000ms
- 参数：

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `curve` | enum `linear` / `equal_power` | `equal_power` | 增益曲线 |

## 渲染约束

- 转场两端必须同一轨道、首尾相接；同一对切点只能有一个转场。
- 字幕轨不支持转场；提交前会校验转场类型与轨道类型。
- `duration_ms` 不能超过任一端片段的时长。
- 预览（`transitionPreview.ts`）与导出（`rendering/engine.py` + `rendering/audio_mix.py`）必须使用同一
  `renderer.kind`、同一参数语义和同一对齐窗口。