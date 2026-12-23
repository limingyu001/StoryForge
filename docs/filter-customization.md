# StoryForge 滤镜与自定义表达式说明

> 适用版本：工程 schema `1.7`（滤镜字段自 1.3 起未变）
> 状态：素材库滤镜 manifest 已实现，见 [asset-library-manifests.md](asset-library-manifests.md)。
> 本文说明当前渲染方式和表达式能力。`color_correct` 已迁移为内置滤镜，和旧工程兼容。

## 1. 结论

**现在可以通过素材库 manifest 自定义滤镜**，但不是在编辑器里直接输入任意表达式：

- 滤镜作者在 `ASSET_LIBRARY_DIR/filters/*.json` 写 manifest；
- manifest 可以声明颜色矩阵、通道曲线和参数表达式；
- StoryForge 加载后，预览和导出使用同一套矩阵/LUT 语义；
- 编辑器目前只自动生成参数控件，不提供表达式代码编辑器；
- `color_correct` 已迁移为内置滤镜 manifest，旧工程中的同名效果会直接进入渲染。

完整 manifest 字段、表达式语法和示例见 [asset-library-manifests.md](asset-library-manifests.md)。

---

## 2. 当前滤镜/效果渲染方式

### 2.1 数据模型

滤镜仍然作为 **effect** 挂在片段的 `effects` 数组里：

```json
{
  "id": "fx_0123456789ab",
  "type": "warm_film",
  "enabled": true,
  "params": {
    "strength": {
      "mode": "static",
      "value": 1.0
    }
  }
}
```

定义位置：

- `backend/app/editing/schema.py`
  - `EffectParam`：静态值或关键帧结构（目前只允许静态）
  - `EffectInstance`：`id` / `type` / `enabled` / `params`
  - `ClipItem.effects`、`TextItem.effects`
- 轨道级、序列级效果仍会被文档校验拒绝。
- 滤镜参数关键帧仍不支持。

### 2.2 目录

效果目录由三部分组成：

1. 核心效果：`opacity`、`audio_gain`
2. 内置滤镜 manifest：`backend/app/effect_library/manifests/filters/`
3. 用户/在线素材库 manifest：`ASSET_LIBRARY_DIR/filters/`

对应代码：

- `backend/app/editing/effect_catalog.py`
- `backend/app/effect_library/registry.py`
- `backend/app/effect_library/schemas.py`

前端通过 `GET /editing/effects/catalog` 获取合并后的类型、参数定义、renderer 和素材库错误。

### 2.3 实际生效情况

| 效果/滤镜 | 参数 | 预览 | 导出 |
| --- | --- | --- | --- |
| `opacity` | 0–1 | 视频片段生效 | 视频片段生效 |
| `audio_gain` | -60–12 dB | 音频片段生效 | 音频片段生效 |
| `color_correct` | 曝光/对比/饱和度/色温 | 生效（滤镜） | 生效（滤镜） |
| `warm_film` / `mono` / `cool_tone` / `vivid` | 强度 | 生效 | 生效 |
| `soft_blur` / `sharpen` | 半径 / 强度 | 生效 | 生效 |
| `warm_lut` / 素材库 LUT | 强度 | 生效（WebGL） | 生效（FFmpeg `lut3d`） |
| 其他素材库滤镜 | manifest 定义 | 生效 | 生效 |

文字上的 `opacity` 效果目录允许添加，但预览/导出都没有读取文字效果；文字透明度请用 `transform.opacity`。

### 2.4 预览链路

1. `PreviewStage.vue` 从 `editing.effectCatalog` 取滤镜 renderer；
2. `filterPipeline.ts` 把每个片段的滤镜编译成颜色操作 + 空间操作；
3. 无 LUT 时，`PreviewStage` 生成 SVG：
   - `<feColorMatrix type="matrix">`
   - `<feComponentTransfer><feFuncR/G/B type="table">`
   - `<feGaussianBlur>` / `<feConvolveMatrix>`
   并通过 `filter: url(#sf-filter-<itemId>)` 应用到视频层；
4. 有 3D LUT 时，`LutVideoCanvas.vue` 用 WebGL2 执行 matrix → curves → LUT 颜色阶段，SVG 只负责其后的模糊/锐化；
5. 最后再执行原有的 transform、opacity、`mix-blend-mode` 和转场。

所有滤镜的颜色阶段先执行，空间阶段后执行；多个滤镜按 `effects` 数组顺序串联。

### 2.5 导出链路

```text
ffmpeg 解码素材（单一 FFmpeg 导出引擎，backend/app/rendering/engine.py）
  → 颜色阶段编译为 FFmpeg 滤镜（矩阵/曲线表达式、3D LUT 用 lut3d）
  → 空间阶段编译为 FFmpeg 滤镜（gblur / convolve）
  → 元素变换 / 透明度
  → 转场
  → 轨道混合
  → 文字/叠加
  → H.264/AAC 编码
```

对应代码：

- `backend/app/rendering/filters.py`（manifest 滤镜表达式/滤镜链编译）
- `backend/app/rendering/ffmpeg_filters.py`（将滤镜、变换、转场等编译为 FFmpeg 滤镜图）
- `backend/app/rendering/engine.py`（单一 FFmpeg 导出引擎）

滤镜参数按片段滤镜链顺序编译进 FFmpeg 滤镜图，缩放、旋转、混合模式不会改变滤镜的取色方式。封面（frame 模式）通过同一 FFmpeg 导出路径生成（`backend/app/rendering/service.py`），会自动带滤镜。

### 2.6 表达式能力

manifest 中可以使用表达式：

```json
"renderer": {
  "kind": "color_pipeline",
  "matrix": [
    "0.9 + 0.1 * p_strength", 0, 0, 0, 0,
    0, "0.82 + 0.18 * p_strength", 0, 0, 0,
    0, 0, "0.62 + 0.38 * p_strength", 0, 0,
    0, 0, 0, 1, 0
  ],
  "curves": {
    "r": "clamp(pow(r, 0.95), 0, 1)",
    "g": "clamp(pow(g, 0.98), 0, 1)",
    "b": "clamp(pow(b, 1.04), 0, 1)
  },
  "mix_param": "strength"
}
```

变量：

- `r` / `g` / `b`：曲线中当前通道的 0..1 输入；`r` 曲线只能引用 `r`，以此类推；
- `p_<参数名>`：manifest `params` 中的数字参数；
- `PI` / `E`。

函数：`clamp`、`min`、`max`、`abs`、`floor`、`ceil`、`round`、`sqrt`、`pow`、`exp`、`log`、`sin`、`cos`、`tan`、`mix`、`step`、`smoothstep`。

安全措施：

- 后端 AST 白名单，不使用 `eval/exec`；
- 长度 ≤ 512 字符、节点 ≤ 128；
- 禁止属性、下标、赋值、lambda、导入、循环；
- 除零、非法开方、NaN/Inf 运行期兜底；
- 最终输出夹到 0..1。

### 2.7 应用顺序与 alpha

- 滤镜按 `effects` 数组顺序执行：矩阵 → 曲线 → 下一个滤镜；
- 多个同类滤镜会叠加，不再只取第一个；
- 颜色滤镜不改变 alpha，透明边缘和黑边保持原样。

---

## 3. 当前限制

- 滤镜只支持视频片段，不支持音频、文字、轨道级、序列级；
- 空间效果只支持高斯模糊和 3×3 锐化，没有暗角、颗粒、蒙版、位移；
- 3D LUT 只支持 `.cube` 3D 文件，尺寸 2–129；不支持 1D LUT；
- 表达式不能访问相邻像素、坐标、时间或随机数；
- 滤镜参数目前只支持数字；
- 编辑器不提供表达式代码编辑器，公式写在 manifest 中；
- 预览模糊使用 SVG 高斯模糊、导出使用 FFmpeg `gblur`（锐化用 FFmpeg 卷积），视觉接近但不保证逐像素一致；
- `audio_gain` 的正增益会被夹到 1.0（0 dB），负增益正常生效。

---

## 4. 常见问题

**Q：我能直接在编辑器里写滤镜公式吗？**

目前不能。公式写在素材库 manifest 里；编辑器读取 manifest 后只显示参数。若需要面向普通用户的公式编辑器，可以后续在 `EffectInspector` 增加表达式输入，但 manifest 校验和渲染管线已经具备。

**Q：我改 `project.json` 塞一个自定义滤镜类型行吗？**

不行。未知类型、未知参数、非数字参数都会在文档校验阶段被拒绝。请走 manifest。

**Q：为什么 `color_correct` 调了没反应？**

它现在已经是滤镜 manifest。如果仍然没反应，请确认选中的是视频片段、效果是启用状态，并检查滤镜面板中的参数。旧工程中的 `color_correct` 效果会直接按新滤镜渲染。

**Q：预览和导出会不一致吗？**

颜色阶段使用同一套矩阵/曲线/LUT：无 LUT 时预览通过 SVG，有 LUT 时预览通过 WebGL2；导出由单一 FFmpeg 引擎把滤镜编译为 FFmpeg 滤镜（3D LUT 用 `lut3d`，模糊用 `gblur`，锐化用卷积）。视觉接近但不保证逐像素一致。

**Q：我能做模糊/锐化/3D LUT 吗？**

可以。`soft_blur`、`sharpen` 和 `warm_lut` 已内置；素材库 manifest 可以配置 `spatial` 与 `lut` 字段，`.cube` 文件放在素材库目录内。

**Q：为什么我在前端找不到滤镜？**

右侧检查器现在有独立的「滤镜」标签页，选中视频片段后可直接添加/调整滤镜。

---

## 5. 相关文件

| 文件 | 作用 |
| --- | --- |
| `docs/asset-library-manifests.md` | manifest 标准、字段、表达式、示例 |
| `backend/app/effect_library/registry.py` | 内置 + 用户素材库加载 |
| `backend/app/effect_library/schemas.py` | manifest Pydantic 校验 |
| `backend/app/effect_library/expressions.py` | Python 安全表达式求值 |
| `backend/app/rendering/filters.py` | 滤镜 manifest 表达式/滤镜链编译 |
| `backend/app/rendering/ffmpeg_filters.py` | 滤镜/LUT/空间效果到 FFmpeg 滤镜图的编译 |
| `backend/app/rendering/engine.py` | 单一 FFmpeg 导出引擎（含滤镜图组装） |
| `backend/app/rendering/audio_mix.py` | 音频解码/混音采样 |
| `backend/app/effect_library/lut.py` | `.cube` 解析、二进制纹理与三线性插值 |
| `frontend/src/utils/filterExpression.ts` | 预览表达式求值与矩阵/曲线/LUT 参数 |
| `frontend/src/utils/filterPipeline.ts` | 片段滤镜链编译、SVG/WebGL 分工 |
| `frontend/src/components/editor/LutVideoCanvas.vue` | WebGL2 3D LUT 预览 |
| `frontend/src/components/editor/FilterInspector.vue` | 独立滤镜标签页 |
| `frontend/src/components/editor/PreviewStage.vue` | SVG/WebGL 滤镜预览 |