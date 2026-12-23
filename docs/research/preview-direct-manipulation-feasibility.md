# 预览画面直接操控元素可行性报告

> 范围：在现有 Vue 3 + Pinia 编辑器预览画面上，直接拖拽移动、拖角缩放、旋转元素。  
> 方法：只读源码调研（未修改业务代码、未启动前后端、未做真机触摸测试），并行核实预览渲染与坐标、属性写入与撤销、交互基础与库选型。  
> 日期：2026-12-22
>
> **实施状态（文档审查更新）**：本方案的 P0/P1 主要部分已落地：
> - 旋转方向已统一：Pillow 旋转取负（`backend/app/rendering/layers.py`）、FFmpeg `angle` 取正（`backend/app/rendering/engine.py`），并有 `backend/tests/test_render_rotation_direction.py`；
> - 预览直接操控已实现：`PreviewInteractionLayer.vue`（选框/4 角缩放手柄/旋转手柄）、`usePreviewTransformSession.ts`（会话式预演与提交）、`utils/previewInteractionGeometry.ts`；`PreviewStage.vue` 绑定 `data-item-id` 并提供命中入口；
> - `useTimelinePlayer.ts` 已监听 `frameScale` 并在尺寸变化时重算视频槽变换。
>
> 正文中“现状/缺陷/未实施”的描述主要为 2026-12-22 方案编写时的盘点；**仍未验证**：浏览器实际点击与导出像素级对比、手机/平板真机触摸测试、P2/P3（吸附、关键帧拖拽语义完善、非等比缩放、多选、移动端放大编辑态）是否完成。

## 0. 结论摘要

**可以做，推荐做；但不是“在预览上叠几个手柄”这么简单。** 数据层已经具备完整的位置/缩放/旋转字段，预览也是可控的 DOM/CSS，主要工作量在**拖拽期间的本地瞬态预演 + 松手只提交一次事务**，以及**先修复预览与导出的坐标一致性**。

| 能力 | 可行性 | 结论 |
| --- | --- | --- |
| 拖拽移动（文字、贴纸/叠加图片、艺术字、视频轨片段） | 高 | 现有 transform 足够，直接基于中心偏移写入 x/y |
| 拖角等比缩放 | 高 | 现有 scale 是单一标量，只能等比；4 个角手柄即可，侧边非等比手柄需要改 schema/渲染 |
| 旋转 | 中，有条件 | 方案时点导出旋转方向与预览相反；**已修复并补测试**（`rendering/layers.py` 取负、`rendering/engine.py` 取正、`test_render_rotation_direction.py`），真机/像素级对照仍未验证 |
| 中心锚点文字 | 高 | 预览与导出均按中心对齐，是文字中最安全的情况 |
| 左右锚点文字 | 受限 | left/right 锚点在缩放或旋转后与导出不一致；V1 应限制或先改为 center 锚点 |
| 有关键帧的元素 | 中 | 可行但语义必须明确：是改当前关键帧还是整体平移；不能默默写静态基值导致“拖了不动” |
| 手机双指缩放/旋转 | 中 | Pointer Events 可实现，但手机预览区仅 `23dvh / 126px`，需要专门的放大编辑态 |
| 多选整体变换 | 低，非 V1 | 需基于 `/transactions` 一次提交多个 item，建议后置 |
| 非等比缩放 | 不支持 | 数据模型只有单一 `scale`，前后端均无 scale_x/scale_y 字段 |
| 自定义锚点手柄 | 不支持，非 V1 | `ItemTransform.anchor` 前后端均未参与渲染，暴露它会产生“改了没效果” |
| overlay 视频 | 当前不可做 | 预览显式跳过 overlay 视频，先补渲染再谈直接操控 |

**推荐的 V1 形态**

- 桌面端、单选、暂停状态下编辑；点击预览元素选中，选中后显示选框、4 个角手柄和 1 个旋转手柄。
- 拖拽中只更新内存态的临时覆盖 transform，不写 Pinia 文档、不发请求、不产生 revision；松手调用一次现有 PATCH（必要时走 transaction），一次手势 = 一个 revision = 一条 undo。
- 旋转前先修后端导出符号（以 CSS 正向顺时针为准），并覆盖静态 Pillow 与动态 FFmpeg 两条路径；文字 left/right 锚点 V1 只读或先归一为 center。
- 不引入 Moveable/Fabric/Konva，自研轻量 Pointer 控制器；现有 transform 数据、ResizeObserver、时间线吸附与指针捕获经验都可复用。

**上线前必须解决的 5 件事**

1. 修正导出旋转方向（当前预览与导出相反），并补像素级回归测试。
2. 增加拖拽瞬态覆盖层与“松手一次提交”，禁止在 `pointermove` 调 `store.updateTransform`。
3. 统一只读守卫：草稿、冲突、保存中、录制锁定、锁定轨道、禁用元素时不能进入拖拽。
4. 修正/绕开旋转缩放与文字 left/right 锚点不一致；V1 只放行 center 锚点文字。
5. 处理 overlay 图片“整帧 DOM 盒”命中问题，按真实内容尺寸计算界面框，而不是用完整 `<img>` 盒。

---

## 1. 现状：预览如何渲染，变换存在哪

> 实施注记：以下 DOM/CSS 与数据模型分析仍适用于当前代码；但“没有元素可点/没有 data-item-id/无 frameScale watcher”等缺陷已在后续实现中修复（`PreviewInteractionLayer.vue`、`usePreviewTransformSession.ts`、`useTimelinePlayer.ts` 的 `frameScale` watcher）。

### 1.1 分层与 DOM/CSS

预览集中在 `frontend/src/components/editor/PreviewStage.vue`，实际编辑器外壳 `frontend/src/components/editor/shell/CenterStage.vue` 负责摆放。它**不是 Canvas/SVG 场景图**，而是绝对定位的 DOM + CSS transform 叠层，外加一个 SVG filter definitions 节点。

| 层 | 实际节点 | z-index | 变换与原点 | 指针事件 |
| --- | --- | --- | --- | --- |
| 视频轨片段 | `.video-layer > .video-transform > <video class="video-element">`，有 LUT 时叠 `LutVideoCanvas` | `10 + track.index*4`，转场 incoming 为 +1 | 内层 `translate(x*sf,y*sf) rotate(r) scale(s)`，`transform-origin: 50% 50%`；`object-fit: contain` | `.video-layer` `pointer-events:none` |
| 叠加位图 | 整帧 `<img>` 或 `LutImageCanvas`，`objectFit: contain/cover/none` | `500 + trackIndex*10` | `overlayImageTransform()`：`translate(x*sf,y*sf) scale(s) rotate(r)`，中心原点；`fit=original` 末尾追加 `scale(sf)` | style 中显式 `pointer-events:none` |
| 艺术字 | 服务端 resvg 渲染 PNG blob 后作为 `<img>` | 同上 | `translate(-50%,-50%) translate(x*sf,y*sf) scale(s) rotate(r)`，中心原点 | `pointer-events:none` |
| 文字 | `.text-overlay` div | `1000 + track.index*10` | `left/top:50%`，`width:max-content; max-width:safe_area.width_pct%`；`translate(x*sf,(y+动画偏移)*sf) + 锚点平移 + rotate(r) + scale(s*动画缩放)`，默认 origin 为元素中心 | `pointer-events:none` |
| 转场 | 视频槽外层的 `transitionStyle`（opacity/slide/clip/zoom） | 跟随视频槽 | 是渲染时临时叠加，不是可选中对象 | — |
| 滤镜/效果 | frame 内 `<svg class="preview-filter-defs">` + 元素的 `filter:url(#...)` | 无独立层 | 不是可独立变换对象 | — |

证据：`frontend/src/components/editor/PreviewStage.vue:284-338,362,379-445,729-801,929-968,1064-1068`；`frontend/src/composables/useTimelinePlayer.ts:366-376,416-475`；`frontend/src/utils/previewGeometry.ts:8-34`。

**overlay 视频当前不可操控，因为根本没渲染：** `PreviewStage.vue:420` 在 overlay 资源 `asset.type === 'video'` 时直接 `continue`。`OverlayInspector.vue:150` 虽写“图片/视频叠加”，但前端预览不走视频分支；V1 不应把它列入直接操控范围。

**方案时点现状（已实现）**：当时所有内容层都是 `pointer-events:none`、元素没有 `data-item-id`，点击只会切换播放/暂停。当前已新增 `PreviewInteractionLayer.vue` 交互覆盖层（选框、4 角缩放手柄、旋转手柄）、`usePreviewTransformSession.ts` 预演/提交会话与 `previewInteractionGeometry.ts` 几何计算，`PreviewStage.vue` 为元素绑定 `data-item-id` 并接入命中入口；提交经 `updateClip(itemId, { transform, linked: false })` 等接口完成。

### 1.2 数据模型：位置、缩放、旋转怎么存

公共模型在 `frontend/src/types/editing.ts:82-105`：

```ts
interface ItemTransform {
  x: number          // 工程像素，相对画面中心偏移
  y: number
  scale: number      // 单一等比系数
  rotation: number   // 度
  opacity: number
  anchor: AnchorPoint // center / top_left / ... —— 当前渲染未读取
  keyframes: Partial<Record<TransformProperty, TransformKeyframe[]>>
}
```

关键语义：

- `x/y` 是**工程分辨率下的像素值**，`(0,0)` 表示画面中心，不是左上角，也不是归一化比例；预览乘 `frameScale`，导出乘 `scale_x/scale_y`。
- 视频片段、叠加位图、艺术字、center 锚点文字的缩放和旋转都围绕**元素中心**；元素中心屏幕位置为 `frameCenter + (x*sf, y*sf)`。
- `ItemTransform.anchor` 在前后端渲染/导出中都没有被读取；真正生效的是文字 `text.style.position.anchor`（`center/left/right`），它只做文字块的锚点平移。文字遗留的 `position.x_pct/y_pct` 在保存时会被强制回 50（`TextInspector.vue:314-317,1046`）。
- `TransformInspector` 只暴露 `x/y/scale/rotation/opacity`，不暴露 `anchor`；限制：位置 `[-100000,100000]`、缩放 `[0.01,10]`、旋转 `[-3600,3600]`、透明度 `[0,1]`（`frontend/src/utils/keyframes.ts:16-22`）。
- 视频轨片段在 `trackType === 'video'` 时也展示同一个 `TransformInspector`（`ClipInspector.vue:834-838`），clip 没有 crop/fit 字段，始终 `contain` 居中。

**关键帧规则**：只要某个属性存在关键帧，`evaluateTransform` 就**完全忽略该属性的静态基值**，只按关键帧插值（`frontend/src/utils/keyframes.ts:54-101`，后端 `backend/app/rendering/engine.py:142-183` 一致）。文字动画 preset 再在关键帧结果上叠加：slide 加 `offsetY`，pop 乘 scale/opacity（`PreviewStage.vue:289-323`）。因此：

- 动画中直接写静态 `transform.x` 可能完全无效；
- slide 动画下按屏幕位移增量改 = 视觉上会动，但若用“屏幕绝对位置反算基值”必须减去动画偏移；
- 是否写“当前时刻关键帧”必须作为明确产品语义，不能沿用“随便写进去看结果”。

### 1.3 预览尺寸与 frameScale

`PreviewStage.vue:476-545`：

- stage 尺寸由 `ResizeObserver` 维护；frame 采用 fit 整幅画面：
  `scale = min(stageW / format.width, stageH / format.height)`；
  frame CSS 宽高为 `floor(format.width * scale)`、`floor(format.height * scale)`；
- `frameScale = frameWidth / format.width`，初始回退 `0.45`；frame 自身也有 `ResizeObserver`，但只更新 `frameWidth`。
- 编辑器中 `.preview-frame` 的边框被覆盖为 0；但基础样式有 2px 边框，组件复用时需要按内容盒计算。
- 工程格式主要来自 `EditingSettings.default_resolution`（默认 1920×1080）与项目 orientation：横屏 1920×1080、竖屏 1080×1920、方形 1080×1080（`backend/app/editing/bootstrap.py:38-59`）。导出预设还有 1280×720、854×480、640×360 及竖屏/方形对应档位（`RenderDialog.vue:60-88`）。

**方案时点发现的预览缺陷（已修复）**：当时视频槽的 `transformStyle` 只在 `syncVideo` 时按当时 `frameScale` 写入，`useTimelinePlayer` 未监听 `frameScale`，暂停时改变预览尺寸会导致手柄与视频内容错位。当前 `useTimelinePlayer.ts` 已增加 `frameScale` watcher（并在视频槽 transform 计算中使用），尺寸变化会触发重算。

---

## 2. 画面坐标到工程坐标的换算，以及与导出的一致性

### 2.1 屏幕 ⇄ 工程坐标

以 `.preview-frame` 的内容盒为基准（排除 border/padding）：

```text
Wc = frameEl.clientWidth
Hc = frameEl.clientHeight
sf = Wc / format.width
(L, T) = frame 内容盒左上角的 client 坐标
frameCenter = (L + Wc/2, T + Hc/2)

工程 → 屏幕：clientX = L + Wc/2 + x * sf
            clientY = T + Hc/2 + y * sf

屏幕 → 工程：x = (clientX - frameCenter.x) / sf
            y = (clientY - frameCenter.y) / sf
```

要点：

- 用 `clientWidth/clientHeight`（或从 `getBoundingClientRect()` 减去 border）而不是直接拿 rect 宽高，避免 2px 边框带来 1px 偏移；当前编辑器 border=0，但组件独立用时必须兼容。
- 指针事件 `clientX/clientY`、`getBoundingClientRect()`、`ResizeObserver` 全是 **CSS 像素**；预览是 DOM/CSS，不需要乘/除 `devicePixelRatio`。只有从截图或 Canvas 位图取坐标时才需考虑 DPR。
- 预览高度是 `floor(H*scale)`，`Hc/sf` 可能比 `format.height` 小不到 1px；反算时用实际 `Hc/2` 和同一 `sf` 才能与存储的 y 严格对应。
- 拖拽平移增量与元素自身旋转/缩放无关：`Δx = ΔclientX / sf`，`Δy = ΔclientY / sf`。

**缩放与旋转的屏幕公式**（V1 均围绕元素当前视觉中心 `C = frameCenter + (x*sf, y*sf)`）：

```text
等比缩放（角手柄）：
  r0 = |pointer0 - C|, r = |pointer - C|
  scale = clamp(startScale * r / r0, 0.01, 10)

旋转（旋转手柄）：
  a0 = atan2(pointer0.y - C.y, pointer0.x - C.x)
  a  = atan2(pointer.y  - C.y, pointer.x  - C.x)
  rotation = startRotation + (a - a0) * 180 / PI
```

屏幕 y 轴向下，`atan2` 正角与 CSS `rotate` 正角同为顺时针，符号天然一致。若元素中心经过了 x/y 平移，C 是平移后的中心；旋转/缩放过程中心不变，因此 x/y 不参与手柄的缩放旋转计算。

**文字特例**：left/right 锚点文字的 `(x,y)` 指锚边，不是视觉中心；其 CSS 旋转/缩放原点仍是文字盒中心。计算手柄中心必须用实际布局盒中心（`left:50%` + 锚点平移 + x），不能直接拿 `(x,y)` 当中心。V1 若只支持 center 锚点，可完全规避这个差异。

### 2.2 与导出一致性对照

导出由 `backend/app/rendering/engine.py`（FFmpeg 动态层 + 静态层入画布）和 `layers.py`/`text_render.py`（Pillow）完成；输出宽高比必须与工程比例一致，容差 0.5%（`backend/app/rendering/service.py:22,46-63,117-133`）。当前 `engine.py` 已对视频、overlay、文字的 x/y 分别乘 `scale_x=outputW/format.width`、`scale_y=outputH/format.height`（`engine.py:777-805,912-925,966-979`），旧审计中“未乘 k”的问题已不适用于当前实现。

| 项目 | 预览 | 导出 | 是否一致 / 风险 |
| --- | --- | --- | --- |
| 坐标单位与基准 | 工程像素、中心偏移、乘 `sf` | 工程像素、中心偏移、乘 `scale_x/scale_y` | 同比例导出基本一致 |
| 视频 clip 原点 | 画布中心，`contain` 居中 | 先 `contain+pad` 到输出画布，再中心缩放/旋转、平移 x/y | 平移/缩放一致；旋转见下行 |
| overlay fit=contain/cover | `object-fit` 整帧 | 按输出画布 fit | 基本一致 |
| overlay fit=original | 末尾追加 `scale(sf)` | 原图先乘 `scale_x/scale_y` | 同比例时一致；0.5% 容差内各向异性时约亚像素到 1px 偏差 |
| art_text | 按工程宽渲染，CSS 100% 缩放 | 按输出宽 resvg 渲染 | 缩放等价，旋转方向仍是问题 |
| x/y 平移 | `x*sf,y*sf` | 关键帧/静态均乘 `scale_x/scale_y` | 一致，已有 `test_render_resolution_geometry.py:184-282` 覆盖 |
| **旋转方向** | CSS rotate 正角 = **顺时针** | Pillow `rotate(θ)` 正角逆时针；FFmpeg 传 `angle=-(rotation)*PI/180`（FFmpeg 正角顺时针）→ 最终**逆时针** | **相反，必须修** |
| 文字 left/right 锚点 | 锚点平移基于未变换布局宽，缩放/旋转原点是盒中心 | 按变换后的 bbox 宽（或旋转后图片宽）把左/右边对齐 x | `scale≠1` 或 `rotation≠0` 时不一致；附加阴影/描边透明边距也会带来偏差 |
| 文字换行/边界 | 浏览器字体度量，`max-width` 为含 padding 的 border-box | Pillow 字体度量，`max_width` 限文字宽后再加 padding/stroke/shadow/blur 透明边距 | 接近 maxWidth、padding 较大或跨字体时可能断行不同 |
| 关键帧 | 与导出同一逐属性插值，但仅当写对对象（基值 vs 当前帧） | 同规则 | 写静态基值会被关键帧覆盖；写当前关键帧才同步变化 |
| 转场期间 | item transform 外还有转场 transform/clip | 转场叠加在渲染链中 | 转场窗口内拖拽需反算转场，V1 建议禁拖或暂停到非转场帧 |

**旋转方向问题的精确证据**：

- 预览：`PreviewStage.vue:322,408`、`useTimelinePlayer.ts:372` 使用 CSS `rotate(角度deg)`，CSS 正角顺时针。
- 静态导出：`backend/app/rendering/layers.py:106-109` 调 Pillow `rotate(values["rotation"])`；Pillow 正角逆时针。文字静态路径 `engine.py:1313-1317` 同样 `image.rotate(rotation)`。
- 动态导出：`backend/app/rendering/engine.py:581-587` 拼 `angle=-({rotation_expr})*PI/180`；FFmpeg `rotate` 正角为顺时针，因此正 rotation 被转成逆时针。动态文字 `engine.py:1267` 同样是负号。
- 现有测试没有断言旋转方向（`test_render_resolution_geometry.py` 无 rotation 断言），旧审计只说“一致”未验方向。该问题不是直接拖拽造成的，但只要提供旋转手柄就会被用户立刻发现：预览顺时针、导出逆时针。

**结论**：

- 平移 + 等比缩放（center 锚点文字 / 位图 overlay / 艺术字 / 视频 clip）在修好视频 frameScale 后，同比例导出可以做到一致。
- **旋转不能直接上线**，必须先把后端静态与动态导出统一到 CSS 符号，或反过来统一预览（不推荐，用户界面所见即所得被破坏），并增加“0°/30°/-45°/90°”的预览/导出像素对照测试。
- 文字 left/right 锚点在缩放/旋转下不可靠；V1 只放行 center 锚点文字，并对 left/right 给出“请先在文字面板改用居中定位/通过属性面板调整”的提示，或提供一次带位移补偿的归一化操作。

---

## 3. 属性面板写入路径：事务、revision、撤销

### 3.1 完整链路

```text
TransformInspector 输入确认(@change)
  → 截断到 TRANSFORM_LIMITS
  → 有该属性关键帧且播放头在元素内 ? store.addTransformKeyframe : store.updateTransform
  → updateClip(id, { transform: { ...item.transform, ...patch } })  // 整对象回传
  → perform(): if (saving) return false；saving = true
  → PATCH /api/projects/{pid}/editing/sequences/{sid}/items/{iid}
     body: { ...patch, expected_revision: sequence.revision, idempotency_key }
  → 后端加项目锁/文件锁，_begin_write 查幂等并比较 sequence.revision（不等 409）
  → 深拷贝 candidate → 更新 transform → normalize_transform → 重叠校验
  → _finalize: meta.revision += 1; sequence.revision += 1; 原子写 project.json、
     .bak、changes.jsonl、idempotency.json、undo 快照
  → 响应 { revision, sequence, ... } → applyMutation 用整条 sequence 替换本地
```

证据：`frontend/src/components/editor/TransformInspector.vue:46-75,112-143`；`frontend/src/stores/editing.ts:299-355,876-890,947-956`；`frontend/src/api/editing.ts:203-214`；`backend/app/schemas/editing.py:134-166`；`backend/app/editing/core.py:497-520,607-729`；`backend/app/editing/timeline.py:634-670,947-1095`。

### 3.2 关键事实

| 事实 | 影响 |
| --- | --- |
| 面板不是 `v-model` 逐键提交，而是 `el-input-number @change`（失焦/回车/步进）；transform 路径无防抖 | 手工改数值频率低，但拖拽不是“改数值”，不能照搬 |
| `store.perform()` 开头 `if (saving.value) return false`，不排队 | 若在 `pointermove` 调 `updateTransform`，第一个请求在途时后续调用全部被丢弃，表现为拖一下卡住/只动一次 |
| store **不乐观更新**，成功后用响应中的整条 sequence 替换本地 | 拖拽中间态无法靠现有 store 更新；每次成功提交还触发播放器的 sequence watcher 强制 `syncMedia` |
| 一次成功写 = 1 个文档 revision + 1 个 sequence revision + 1 条 undo 快照 | 60Hz 实时写会快速耗尽 50 条 undo、刷爆 revision，产生大量整份 JSON 写盘 |
| 后端按 `expected_revision` 做 CAS；409 后前端进入全局 conflict 只读 | 手势结束提交可能撞上 AI/其他窗口修改；必须回滚临时层，不能自动重提或合并 |
| transform 字段一旦发送就整对象替换（Pydantic 默认值会重置缺省字段） | 自定义提交必须回传完整 `{...item.transform}`，否则会丢 anchor/keyframes/opacity |
| 现有 `POST /editing/transactions` 最多 200 个 op，一次校验/一次写盘/一个 revision/一个 undo；dry_run 不返回可渲染 sequence | 单项手势用 PATCH 足够；多选/多个字段跨 item 时可用事务，但不应按帧提交 |
| undo 由后端快照维护，无前端历史栈；undo 后 revision 继续 +1，不是恢复旧 revision，也没有 redo | 拖动松手一次提交对应一步可撤销；拖拽中按 Ctrl+Z 必须禁掉，否则临时层与文档会撕裂 |
| `UpdateItemRequest.linked` 默认 true，transform-only 也会走联动分支 | 纯变换提交建议显式 `linked: false`，避免音频轨锁定/联动 twin 更新干扰 |

### 3.3 只读 / 播放 / 草稿守卫的现状缺口

- `disabled = saving || conflict || draftMode`（`EditorView.vue:89-90`），传给时间线、CenterStage、ClipInspector。
- 但 `InspectorHost.vue:110-124` 只把 `disabled` 传给了 `ClipInspector`；`TextInspector.vue:1039` 和 `OverlayInspector.vue:276` 的 `TransformInspector` 只绑定 `editing.saving`。因此**草稿/冲突/轨道锁对文字/叠加的变换输入并不生效**，这是既有漏洞。
- store 的 `perform` 自身只检查 `saving`；后端正式 PATCH 只强制 sequence/track 锁与 revision，没有“AI 草稿只读”标志。
- `recordingLocked` 只锁快捷键、时间线指针和预览播放，不禁用 Inspector。
- AI 草稿：步骤只递增 draft revision，checkpoint 提交检查基线 revision，冲突返回 `EDITING_DRAFT_CONFLICT`，不自动合并（`backend/app/editing/drafts.py:491,566-583,634-637`）。

**对新功能的直接要求**：不要依赖现有 Inspector 的 `disabled` 透传；在 store 或独立 `usePreviewEditGuard` 中集中判断 `draftMode / conflict / saving / recordingLocked / track.locked / item.enabled`，拖拽入口与提交前各检查一次。草稿态、冲突态、录制锁定态一律隐藏手柄且不进入手势；保存中不允许开始新手势。AI 草稿与人工直接编辑不做自动合并；提交遇到 409 按冲突只读处理并丢弃临时覆盖。

---

## 4. 拖拽写入策略：必须“本地预演、松手一次提交”

### 4.1 方案比较

| 方案 | 结果 | 评价 |
| --- | --- | --- |
| A. 每个 `pointermove` 调 `updateTransform` | 请求被 saving 丢弃；即便改成排队也是 60–120 次写盘、revision 和 undo | 不可行 |
| B. 拖拽中 100–200ms 防抖 PATCH | 仍产生多次 revision/undo；网络延迟下画面跳变；409 中途污染状态 | 不推荐 |
| C. 拖拽中只改本地临时覆盖，松手一次 PATCH | 1 次写盘、1 个 revision、1 条 undo；手感 60fps | **推荐** |
| D. 拖拽中本地覆盖，松手走 `/transactions` | 同上，且可一次提交多个 item；单项无必要但无坏处 | 多选阶段再用 |

### 4.2 推荐实现：瞬态变换会话

引入一个仅内存、不进入 workspace/序列化的临时状态，例如 `previewTransformSession`：

```ts
interface PreviewTransformSession {
  itemId: string
  baseTransform: ItemTransform   // 手势开始时的完整副本
  preview: EvaluatedTransform    // 当前屏幕展示值 x/y/scale/rotation/opacity
  mode: 'move' | 'scale' | 'rotate'
}
```

- `pointerdown` 命中元素后创建会话，记录元素基准 transform、当前求值结果、指针起点、frame rect 与 `sf`。
- `pointermove` 只更新 `session.preview`（Vue reactive/ref，必要时用 rAF 合并），不调入 store 写接口。预览渲染读取 override：`overrideFor(itemId) ?? item.transform`。视频路径 `useTimelinePlayer.itemTransformStyle` 与 PreviewStage 的文字/overlay computed 都要接入同一个 override getter。
- 松手（`pointerup`）先判断是否超过拖拽阈值，再提交一次；`Escape`、`pointercancel`、窗口 `blur`、开始新的选中操作都取消会话并恢复原状。
- 提交期间保留临时层（避免“松手闪回旧位置”）；成功响应的 sequence 应用后再清空覆盖；失败/409 清空覆盖并提示，409 进入现有 conflict 状态。
- 保存中禁止发起新手势；简单做法是 `store.saving` 时直接忽略 pointerdown，复杂做法是“最后手势排队”，V1 不需要。
- 提交成功后调用一次现有写接口：静态 transform 直接复用 `store.updateTransform(itemId, patch)`（内部合并完整 transform）或新增专用 action；确保发送 `linked:false`，必要时改成 `updateClip(itemId, { transform, linked:false })`。单 item 一次 PATCH 即可，无需事务/后端接口变更。
- 撤销接入：松手成功即产生一步 undo；下一次 Ctrl+Z 回到拖动前。拖拽中禁用 Ctrl+Z，避免覆盖层仍存在时文档被整体替换。任何外部 `sequence` 替换（undo、reload、Agent 完成、版本切换）清空会话。

**关键帧语义（必须明确）**

- 沿用 `TransformInspector` 语义：某属性有 keyframes 且元素/时间有效时，拖拽/缩放手势修改的是**当前播放头处的关键帧**（`upsertKeyframe(at_ms=localMs)`），没有该属性 keyframes 时修改静态基值。UI 在旋转/缩放/移动手柄旁显示“关键帧编辑”状态，用户可从属性面板移除动画后整体移动。
- 预演层显示的是计算后的 evaluated 值，直接覆盖渲染；提交时构造新的完整 transform（基值/关键帧按上述规则），一次 PATCH 写回。不要对手势中的每个属性分别调 `addTransformKeyframe`，那是多次写盘。
- 文字 slide 动画是 `animation.offsetY` 叠加，不写进 transform；用**增量**（把本次手势的 Δ 加到起始基值/当前关键帧）可自然抵消固定动画偏移。pop 动画缩放下，缩放比例乘以起始 scale 也能保持视觉一致。不要用屏幕绝对位置反算基值。
- 若产品希望“拖一下整体平移所有关键帧”，那应作为额外修饰键/菜单项，并在报告中作为产品决策记录；不要默认静默移动全部关键帧。

**播放状态**

- 播放中元素位置随时间/关键帧变化，拖拽语义不稳定；推荐 `pointerdown` 命中可编辑元素时立即 `pause()`，不自动恢复播放。播放中可隐藏手柄和命中层（透明、不拦截），让点击仍走播放控制，或点击元素先暂停再选中。
- 松手提交期间不自动播放。sequence 替换触发的 `syncMedia` 可能造成轻微重同步/闪帧，V1 接受；若实测明显，后续可让播放器在“仅 transform 变化”时局部更新而不全量 sync。

**点击行为变更**：预览点击目前是播放/暂停。直接操控上线后，建议改为：单击元素=选中并暂停；单击空白=取消选中（不切换播放）；播放由播放按钮/空格触发。这是一个用户可感知的交互变更，需要产品确认；不能保留“所有点击都切换播放”又与拖拽并存。

---

## 5. 哪些元素能直接操控、选中判定与层级

### 5.1 范围矩阵

| 类型 | 直接操控 | 前置条件/限制 |
| --- | --- | --- |
| 视频轨 clip | 可 | 需补 frameScale watcher；转场窗口内建议禁拖；始终 contain，无 crop/fit |
| overlay 位图（contain/cover/original） | 可 | 命中框必须按内容而不是整帧 img；contain 注意 letterbox |
| overlay 艺术字 | 可 | 图片 blob 异步加载完成前不显示手柄；命中框按渲染图实际宽高 |
| 文字（center 锚点） | 可 | 使用布局盒 `offsetWidth/Height`，不是 getBoundingClientRect（旋转后是 AABB）；动画偏移用增量处理 |
| 文字（left/right 锚点） | V1 不建议 | 导出锚定数学与预览不同，需先归一为 center 或后端修复 |
| overlay 视频 | 否 | 预览显式 `continue` 未渲染 |
| 音频/转场/滤镜/效果 | 否 | 没有独立可变换预览 DOM |
| 轨道 hidden/disabled | 否 | z 不可见；不参与命中；轨道 locked 不可编辑 |
| 多选元素 | 非 V1 | 可后续基于事务实现整体变换 |

### 5.2 选中模型与命中

- store 已有 `selectedItemId / selectedItemIds / selectedTransitionId`。**画面点选应调用 `selectItemOnly`（`stores/editing.ts:669-681`），不要调用 `selectItem`**，后者会把播放头跳到片段起点（`:653-665`），画面编辑中会引起画面内容跳变。
- 时间线 `setPlayhead` 会按数组顺序自动命中并改选中（`editing.ts:728-749`），直接从预览选中后应当阻止此次点击冒泡/播放头更新，否则刚选中的对象会被时间线选中逻辑覆盖。
- 命中从最上层往下测试：**文字（z 1000+）→ overlay（z 500+）→ 视频轨（z 10+）**；同类型按 DOM/轨道顺序从上到下。选中框和手柄渲染在更高层的交互覆盖层（建议 z-index 2000+，并放在 `.preview-frame` 外部/同级，避免被 `overflow:hidden` 裁掉）。
- 被遮挡对象的选法：Alt/Option+单击循环候选（指针下所有可命中对象按 z 从高到低轮换），或右键菜单列出候选；同时保留时间线选中作为保底——时间线选中后控制框必须在预览出现，即便对象被上层覆盖。
- 隐藏/锁定轨道、disabled 元素、素材离线的元素排除在命中集合外；时间线与预览选中状态双向一致。
- 交互覆盖层除手柄/边框外 `pointer-events:none`，命中测试由统一的几何计算完成；也可以给实际元素加透明命中副层，但几何计算仍需一致，推荐前者。

### 5.3 各类元素的真实命中框

- **overlay 位图**：DOM `<img>` 是 `inset:0;width/height:100%;object-fit`，DOM 盒永远等于整帧，直接拿盒做选框会框住全画面。应根据素材原始宽高和 `fit` 计算有效内容矩形（contain 的居中内容区、original 的原始像素尺寸、cover 直接视为整帧），再用元素中心、`scale/rotation` 做变换得到 4 个屏幕角点。旋转后的命中用点在旋转矩形内判断，而非 AABB。
- **艺术字**：`width:100%;height:auto` 的渲染 PNG，等内容盒宽=frame 宽、高=frameW / 图宽高比；中心原点与 x/y 同上。
- **文字**：布局盒宽度由 `max-width` 和文字换行决定；用 `el.offsetWidth / offsetHeight`（不受 transform 影响）做局部矩形，再按 transform 变换。left/right 锚点时元素中心不等于 `(x,y)` 映射点，需从实际 DOM 中心反算；V1 只放行 center 后中心即 `frameCenter + (x,y)*sf`。
- **视频轨片段**：`<video>` 是整帧 `contain`，实际画面内容按视频源宽高比在 frame 内居中 letterbox；应基于素材/视频元数据计算内容矩形，再乘 clip 的中心变换。不要把 letterbox 空白区域当作视频可点区域（否则会挡住下层）。
- **手柄优先**：`pointerdown` 先命中当前选框的手柄（含旋转手柄，触摸时扩大热区），其次命中元素；这样即使手柄伸出元素边界也可稳定操作。

---

## 6. 交互细节设计

### 6.1 选框与手柄

- 选中态：2px 屏幕像素描边 + 4 个角手柄 + 顶部旋转手柄（距上边约 24–28 CSS px），必要时显示中心十字；尺寸用**屏幕 px 固定**，不随元素缩放变小。
- 只有 4 个角手柄，不做边中点拉伸：数据模型只有一个标量 `scale`，边手柄无法产生非等比缩放；如果强行把边手柄做成等比，会误导用户。
- 手柄视觉 8–10px；可点击热区桌面 ≥ 16px，触摸 ≥ 44px（透明 padding/hit slop）。
- 不提供自定义锚点手柄：`ItemTransform.anchor` 未参与渲染/导出，暴露只会造成“改了没效果”；中心点固定为元素中心。
- 光标：移动 `move`，角手柄按方向 `nwse/nesw-resize`（或旋转后动态），旋转手柄 `grab/grabbing`；悬停未选中元素可给淡淡轮廓，不显示手柄。

### 6.2 吸附与参考线

- 吸附目标：画面水平/垂直中心线、画面四边（可含内缩安全边距）、其他可见元素的外框中心与边缘。吸附比较在**工程坐标**做。
- 阈值用屏幕像素（推荐 6–8px），换算成工程阈值 `thresholdPx / sf`。移动时同时检查元素自身的左/中/右和上/中/下，命中后显示贯穿画面的参考线并短路到目标值。
- 修饰键：拖拽时按住 Ctrl（macOS 为 Cmd）临时关闭吸附；V1 不引入吸附开关按钮。参考线渲染在交互覆盖层，不进入导出。
- 吸附只在 V1 的移动中做；缩放/旋转先不做元素间吸附（旋转只在 Shift 时吸附 15° 整数倍）。

### 6.3 缩放与旋转

- 角缩放始终等比；`Shift` 对旋转 = 15° 吸附，对移动 = 锁定水平/垂直轴（可与现有快捷键不冲突：现有全局 handler 仅在 keydown 且非输入框生效，拖拽修饰键在 pointer 会话内读取）。
- 缩放夹在 `[0.01, 10]`，旋转夹在 `[-3600, 3600]` 或规范到 `(-180,180]` 显示（存储允许大角度）；拖动超过阈值才进入“已修改”状态，避免点击误触提交。
- 旋转时在旋转手柄旁显示角度 HUD（如 `32°`）；移动/缩放时显示工程 px 位移或缩放百分比。
- 拖动期间只改变 `session.preview`；松手提交一次。旋转角速度按屏幕角度计算，与预览缩放比例无关。

### 6.4 键盘微调与取消

- 现有全局快捷键没有方向键微调（`EditorView.vue:1039-1115`），可新增：选中且非输入框聚焦时，方向键移动 1 工程 px，Shift+方向键 10 px；每次按键走一次提交会高频写盘，需按 300–500ms 合并成一个手势事务/防抖提交，或至少在 keyup 后提交。V1 可以把方向键微调放到 P2，并明确“连续方向键只产生一次撤销”。
- Escape：拖拽中取消并恢复；非拖拽时仍执行现有清空选中。
- 继续沿用 `isTypingTarget` 排除 input/textarea/select/contentEditable，避免在属性面板输入数值时被方向键拦截。

### 6.5 触摸与手机竖屏

- 统一用 Pointer Events（`pointerdown/move/up/cancel` + `setPointerCapture`），不写 touchstart/touchmove 独立分支；用 `Map<pointerId, Point>` 跟踪多指。
- 交互层/选中元素应设置 `touch-action: none`，拖动时阻止页面滚动和浏览器双指缩放；仅在预览交互层禁用，不要全局禁掉页面缩放（可访问性）。手势结束移除或保持可控。
- 单指：点选；选中后拖动移动。双指：两指距离比→缩放，两指连线夹角增量→旋转，两指中点位移→平移（中点不在元素中心时，同时补偿元素中心，使手指下的内容尽量跟随）。
- `pointercancel`（来电、系统手势、滚动）按取消处理，不提交。iOS Safari 的 `gesturestart`/页面缩放与 Pointer Events 行为需真机验证；当前 `index.html:6` 允许页面缩放，不能靠改 viewport 硬禁。
- 手机布局：1023px 以下预览区只有 `23dvh / min-height:126px`（`CenterStage.vue:281-307`），手柄和双指空间严重不足。建议增加“放大编辑”态（例如进入选中后把预览区临时扩展到约 40–45dvh，或全屏覆盖层编辑），至少在 P3 前做产品验证；手柄触摸热区 ≥ 44px，注意底部安全区。
- 手机端用户常常在时间线选中后切到底部 Inspector；画面直接操控反而减少切 Tab 次数，价值高，但不适合直接复用桌面 8px 手柄。

---

## 7. 分阶段实施计划与验收标准

> 工期为熟悉本项目的前端工程师单人估算，不含产品评审与真机适配等待，仅用于量级判断。

### 阶段 P0：一致性与基础设施（约 2–3 人日，后端为主）

**内容**

1. 修正导出旋转方向：统一以预览 CSS 为准（正角顺时针）。Pillow 静态路径传入 `-rotation`；FFmpeg 动态路径传入 `+rotation`（去掉负号，覆盖视频/overlay/文字动态路径，以及 `width_rot` 等依赖角度的表达式检查）。
2. 增加黄金帧测试：对视频 clip、位图 overlay、艺术字/文字（center 锚点）分别验证 `rotation = 0/30/-45/90` 与预览同向；同时保留现有分辨率/宽高比测试。
3. `useTimelinePlayer` 监听 `frameScale`（或 PreviewStage 在 ResizeObserver 后触发 sync），确保暂停改变容器尺寸时视频层合成位置立即重算。
4. 抽出纯函数 `screenToProject / projectToScreen / computeVisualBox / angleFromCenter` 及单元测试（含 border/padding、横/竖/方格式、floor 高度差）。
5. 补统一编辑守卫（`canDirectEdit`），修复 Text/Overlay Inspector 不接收 `disabled` 的缺口或至少让新交互不依赖它。

**验收**

- 旋转左右对照：预览与导出（静态 Pillow 与动态 FFmpeg 两条路径）在 30°/-45°/90° 下方向一致、像素中心与包围盒误差在 ±2px 内（同输出比例）；现有渲染测试全绿。
- 暂停时从 100% 到 60% 预览宽度，不改播放头，视频与文字/overlay 的 x/y 位移同步重算，无旧 sf 残留。
- 坐标纯函数测试覆盖 1920×1080、1080×1920、1080×1080 与 2px border 场景；已知输入输出可复现。
- 草稿态、冲突态、保存中、录制锁定、轨道锁定五种情况下，新入口的 `canDirectEdit` 均为 false。

### 阶段 P1：桌面端基础直接操控 MVP（约 4–6 人日）

**范围**：单选；视频轨 clip、位图 overlay、艺术字、center 锚点文字；移动、4 角等比缩放、旋转；本地预演 + 松手一次提交；Escape 取消；auto-pause；基础防误触。

**改动**：新增 `PreviewInteractionLayer.vue`（覆盖层 + 选框/手柄/事件入口）、`usePreviewTransformSession.ts`（会话状态与几何计算）、扩展 `utils/previewGeometry.ts`；`PreviewStage.vue` 接管命中元数据与临时 override 读取；`useTimelinePlayer.ts` 读取 override + frameScale watcher；`CenterStage.vue / EditorView.vue` 传守卫；`stores/editing.ts` 增加临时会话或提交 action；新增组件测试/几何测试。

**验收**

- 在 16:9、9:16、1:1 三种工程下，对支持类型移动 120 工程 px、角缩放 1.5×、旋转 30°：预览变化与鼠标一致；导出 50%/100% 同比例输出后，元素中心/尺寸/角度与预览一致（中心≤2px、尺寸≤1%、旋转方向一致）。
- 一次手势期间 network 面板只有 1 个 PATCH；成功后文档 revision 只 +1、undo 栈只多 1 条；松手后 Ctrl+Z 一步恢复到手势前。
- 拖拽中按 Ctrl+Z 无效；Escape/pointercancel/窗口失焦取消后 revision 不变、画面恢复原值。
- 草稿/冲突/保存中/录制锁定/锁定轨道/隐藏轨道无法开始拖拽；播放中点击可编辑元素会先暂停再选中；保存中不产生第二次请求。
- 提交失败或 409：临时覆盖层消失，显示冲突/错误；不自动重提。
- overlay 位图 contain 模式下点击 letterbox 空白不会误选中；文字/艺术字控件不会超出被裁剪的预览框。
- 预览空白单击不再意外触发播放（若产品确认采用新点击语义）；播放按钮/空格仍可播放。

### 阶段 P2：精度与高级交互（约 3–5 人日）

**内容**：吸附参考线与修饰键；Alt+点击循环遮挡候选/右键候选；键盘方向键微调（合并提交）；关键帧感知拖拽（当前关键帧语义 + UI 标识）；文字 slide/pop 动画偏移处理；left/right 锚点文字的明确禁用提示或“归一为 center 并补偿位移”；转场窗口禁拖；手柄 HUD；性能优化（rAF、pointer capture）。

**验收**

- 中心、画面边缘、邻近元素边缘/中心吸附在 6–8 屏幕 px 内生效，参考线显示正确，Ctrl/Cmd 可临时关闭；吸附结果不引入额外 revision。
- 三个重叠元素中心区域 Alt+点击可循环选中各自；从时间线选中被遮挡对象时预览控制框可见且可操作。
- 有关键帧的元素：拖拽后仅当前时间点关键帧变化，其他时间预览/导出不变；动画文字 slide 情况下拖拽落点无固定偏移量跳变；撤销一步恢复。
- 属性面板输入框聚焦时方向键不触发元素微调；一次连续微调只产生一个 undo 步。
- 关键帧/动画元素在 UI 上有明确状态提示，不出现“拖了但静态值不变”的困惑。

### 阶段 P3：触屏与手机竖屏（约 3–4 人日 + 真机验证）

**内容**：Pointer Events 多指；单指拖动、双指捏合缩放/旋转/平移；44px 热区；移动端放大编辑态/近全屏编辑；`touch-action:none` 作用域控制；safe-area；性能降级（拖拽中关闭非必要滤镜重绘/低分辨率视频层可选）。

**验收**

- iPhone Safari（或同内核设备）与 Android Chrome 实机：单指拖动不触发页面滚动；双指缩放/旋转只作用于选中元素，不缩放页面；pointercancel 正确取消不提交。
- 竖屏 1080×1920 工程：放大编辑态下四角手柄和旋转手柄均可命中（热区≥44px），文字/overlay/视频 clip 移动缩放旋转与桌面一致。
- 快速操作/来电中断后无残留覆盖层和未清理的 window 监听；一次手势仍只产生一个 revision。
- 若真机发现 iOS 手势冲突无法稳定拦截，降级为“移动 + 角手柄缩放 + 旋转手柄（不用双指旋转）”，双指仅保留缩放或不做；把结论记回报告。

### 非目标 / 后续可选

- 多选整体移动/缩放/旋转：复用 `/transactions`，一次提交多个 update_item；需定义以选框中心还是主元素为枢轴。
- 非等比缩放：需要改 `ItemTransform` schema（增加 scale_x/scale_y 或 width/height）、前后端渲染、导出、关键帧字段与迁移，成本另计，不在本次评估的 V1。
- 自定义锚点手柄：需先定义 `anchor` 在前后端渲染/导出的统一语义并迁移旧文档，V1 不做。
- 画布直接编辑文字内容、吸附到人物/字幕安全区、智能对齐建议：后续迭代。

---

## 8. 改动量评估与依赖选型

### 8.1 文件改动清单

**新增（前端）**

| 文件 | 作用 | 预估规模 |
| --- | --- | --- |
| `frontend/src/components/editor/PreviewInteractionLayer.vue` | 覆盖在预览 frame 之上的选框、手柄、参考线、HUD、指针事件入口 | 400–700 行 |
| `frontend/src/components/editor/PreviewTransformHandles.vue`（可选拆分） | 4 角手柄/旋转手柄/边框的可视层 | 150–250 行 |
| `frontend/src/composables/usePreviewTransformSession.ts` | 会话状态机（idle/dragging/committing）、pointer capture、rAF、取消/提交 | 300–500 行 |
| `frontend/src/utils/previewInteractionGeometry.ts` | 屏幕↔工程、OBB 命中、内容盒计算、吸附、角度/缩放数学纯函数 | 200–350 行 |
| 对应 `__tests__` | 几何、命中、吸附、会话状态机测试 | 150–300 行 |

**修改（前端）**

| 文件 | 改动 |
| --- | --- |
| `PreviewStage.vue` | 暴露 frame 尺寸/位置；内容层加 item id 元数据；读取临时 override；移除/改造 `@click` 播放切换；挂载交互层 |
| `useTimelinePlayer.ts` | `itemTransformStyle` 读取 override；监听 `frameScale` 重算视频槽变换 |
| `CenterStage.vue` | 向 PreviewStage 传只读/锁定/草稿/冲突上下文；移动端放大编辑态容器（P3） |
| `EditorView.vue` | 接入 `canDirectEdit`；点击/选中回调；方向键微调与拖拽中快捷键抑制（P2） |
| `stores/editing.ts` | 瞬态 `previewTransformSession` 或提交 action；保证提交 `linked:false`、完整 transform；外部 sequence 替换时清覆盖；统一只读守卫 |
| `TextInspector.vue / OverlayInspector.vue / InspectorHost.vue` | 修复 disabled 透传，与预览选中/草稿只读保持一致 |
| `api/editing.ts`（可能） | 若复用现有 `updateItem` 且 payload 支持 `linked`，无需改动；仅补类型 `linked?: boolean` 时小改 |
| `assets/editor-theme.css` / PreviewStage 样式 | 交互层、手柄、参考线、移动端放大态样式 |

**修改（后端，P0 必需）**

| 文件 | 改动 |
| --- | --- |
| `backend/app/rendering/layers.py` | 静态 Pillow 旋转符号改为与 CSS 一致（`-rotation`），检查文字静态路径 |
| `backend/app/rendering/engine.py` | `_geometry_filters` 与动态文字旋转符号统一；检查 `width_rot`/anchor 表达式在符号变化后仍正确 |
| `backend/tests/test_render_resolution_geometry.py` 等 | 新增旋转方向/黄金帧与文字锚点回归测试 |

**后端不需改动**：不新增 API、不改数据库、不改 EditingDocument schema、不改序列化；现有 PATCH/transactions/revision/undo 语义可直接复用。若后续决定做非等比缩放/自定义锚点/多选组变换，再评估 schema 与事务扩展。

### 8.2 工作量估算

| 阶段 | 范围 | 估算 |
| --- | --- | --- |
| P0 | 旋转导出修正 + 测试 + frameScale 同步 + 几何纯函数 + 守卫 | 2–3 人日 |
| P1 | 桌面 MVP：选中/移动/等比缩放/旋转 + 本地覆盖 + 单次提交 | 4–6 人日 |
| P2 | 吸附、遮挡候选、键盘微调、关键帧/动画语义、left/right 处理 | 3–5 人日 |
| P3 | 触摸双指 + 手机放大编辑态 + 真机验证 | 3–4 人日 |
| 合计 | P0–P3（不含多选/非等比/自定义锚点） | **约 12–18 人日** |

风险缓冲：若文字 left/right 锚点需要后端完整重构，或真机 iOS 手势冲突严重，需要额外 2–4 人日；若只做桌面中心锚点 + 静帧，最快 P0+P1 约 6–9 人日可交付。

### 8.3 现成库评估（npm 元数据查询，2026-12-22；未安装）

当前 `frontend/package.json:13-20` 仅有 Vue 3.5、Element Plus、Pinia、axios、vue-router，没有拖拽/手势库。

| 库 | 最新版本 / License / 解包体积 | 适配判断 |
| --- | --- | --- |
| `interactjs` | 1.10.29 / MIT / 1.41MB | 支持 drag/resize/rotate/gesture、snap、aspectRatio，可挂现有 DOM；但需自己把屏幕增量写回 `ItemTransform`、处理 frameScale/关键帧/本地覆盖，完整引擎偏重 |
| `moveable` + `vue3-moveable` | 0.53.0 / 0.28.0 / MIT / 2.43MB / 31KB | 功能最全（控制框、旋转、吸附、分组）；但 Vue 包装 2023 年后未更新、与 Vue 3.5 兼容未验证；控制框 absolute 渲染受 `overflow:hidden` 限制，仍需写回适配层 |
| `fabric` | 7.4.0 / MIT / 22.2MB | Canvas 场景图，要求重写整个预览渲染，视频/滤镜/转场/文字 DOM 全部作废，**不适合** |
| `konva` | 10.14.0 / MIT / 1.96MB | 同上，Canvas 图层模型，**不适合** |
| `vue-draggable-resizable` | 3.0.0 / MIT / 58.9KB | 基于 `left/top/width/height` 盒模型，旋转/吸附/已有 CSS transform 适配差，**不适合** |
| `@use-gesture/vanilla` | 10.3.1 / MIT / 39KB | 低层 pointer drag/pinch/wheel，无选框/吸附 UI；仅当自研双指手势成本过高时可选 |
| `@vueuse/gesture` | 2.0.0 / MIT / 188KB | Vue 包装 @use-gesture；增加依赖面，核心选中/手柄/回写仍要自己写，非必要 |
| `sortablejs` | 1.15.7 / MIT / 640KB | 列表排序，不适用 |

**推荐自研轻量 Pointer 控制器**。理由：

1. 候选对象只有 3–4 类 DOM 层，交互范围集中在画面内，不需要场景图/分组/多画布；
2. 必须精确控制“命中框按内容计算”“本地覆盖”“单次提交”“关键帧/动画语义”“只读守卫”，任何库都替代不了这些适配；
3. 项目已有 window pointermove + 3px 阈值 + 吸附 + `setPointerCapture`（`SpeedCurveEditor.vue:145-157`）的成熟模式可借鉴；
4. 不引入依赖可避免 Vue 3.5 兼容、裁剪层、包体和 CSP 的不确定性；唯一可能需要外部库的是多指手势，但 Pointer Events Map 实现约 100 行，V1 可自研并在真机验证后再决定是否引入 `@use-gesture/vanilla`。

体积为 npm `dist.unpackedSize`，不是 gzip 后大小；Moveable/interactjs 的 Vue 3.5 兼容性未实测。

---

## 9. 明确结论、难点排序与待确认产品决策

### 9.1 结论

**能做，建议按“P0 对齐 → P1 桌面 MVP → P2 精度/关键帧 → P3 触屏”推进。** 这是一个中等偏上复杂度的前端交互功能，难点不在手势代码本身，而在：

1. **一致性**：旋转方向、frameScale 同步、文字锚点/动画，决定“拖完导出是否对得上”；
2. **写入策略**：现有 store 不乐观、saving 直接丢请求、一次写=一次 revision+undo，必须本地预演、松手单次提交；
3. **状态协同**：草稿、冲突、保存、录制、播放、锁定轨道、关键帧语义，需要统一守卫和明确行为；
4. **命中准确**：overlay 整帧 DOM 盒、视频 letterbox、文字真实布局盒、旋转 OBB、层级循环选中；
5. **触摸体验**：手机预览高度过小，需要放大编辑态，真机验证不能省。

### 9.2 需要产品或技术负责人拍板的决策

| 决策 | 建议 |
| --- | --- |
| 旋转正方向以谁为准 | **以预览 CSS 顺时针为正**，修后端导出；加迁移/变更说明（旧工程导出方向会变正确） |
| 预览空白单击行为 | 改为取消选中；播放由按钮/空格负责；若要保留单击播放，需明确与拖拽/取消选中的冲突解决方式 |
| 关键帧元素拖拽语义 | 沿用 Inspector：改当前播放头关键帧；整体移动动画路径仅作为修饰键/后续菜单 |
| 文字 left/right 锚点 | V1 禁拖并提示切 center；或投入后端统一锚点数学后再开放 |
| 手机触摸范围 | P3 先做单指移动 + 双指缩放/旋转 + 放大编辑态；不行则降级为手柄缩放/旋转，保留移动 |
| 多选整体变换/非等比缩放/锚点手柄 | 不纳入 V1，分别对应事务、schema 扩展、后端语义扩展 |

### 9.3 未验证事项（文档审查更新）

- 方案时点未运行前后端/未做真机测试；后续代码已实现直接操控与旋转方向修复（见文首实施状态），但**浏览器实际点击 → 导出像素级对比仍未验证**，旋转方向有 `test_render_rotation_direction.py` 单元测试但非端到端像素对照。
- **iPhone/Android 真机触摸测试仍未验证**；手机预览区高度与放大编辑态未实测。
- P2/P3 范围（吸附、关键帧拖拽语义完善、非等比缩放、多选整体变换、文字 left/right 锚点统一）未逐一确认完成，当前数据模型仍只有单一 `scale`，`anchor` 仍不参与渲染。
- 播放中 sequence 整体替换是否造成肉眼可见闪帧未实测；库选型（未引入 Moveable/Fabric/Konva，自研 Pointer 方案）与 Vue 3.5 兼容性以现有组件测试为准，未做跨浏览器实测。

---

## 10. 证据索引（主要文件）

**前端预览/坐标**
- `frontend/src/components/editor/PreviewStage.vue`：分层渲染、transform、frameStyle/frameScale、点击事件、pointer-events
- `frontend/src/composables/useTimelinePlayer.ts`：视频槽 transform、转场、sequence/frameScale watcher
- `frontend/src/utils/previewGeometry.ts`：overlay/视频中心原点与 fit=original
- `frontend/src/utils/keyframes.ts`：变换字段限制、关键帧求值
- `frontend/src/components/editor/shell/CenterStage.vue`：编辑器外壳与移动端预览高度

**前端写入/交互**
- `frontend/src/components/editor/TransformInspector.vue`：属性面板提交与关键帧入口
- `frontend/src/stores/editing.ts`：applyMutation、perform、updateClip/updateTransform、undo、selectItemOnly、performTransaction
- `frontend/src/api/editing.ts`：updateItem/transactions/undo
- `frontend/src/views/EditorView.vue`：disabled 守卫、快捷键、选中回调
- `frontend/src/components/editor/InspectorHost.vue`、`TextInspector.vue`、`OverlayInspector.vue`、`ClipInspector.vue`
- `frontend/src/components/editor/TimelineCanvas.vue`、`SpeedCurveEditor.vue`：现有指针拖拽/捕获/吸附模式

**后端写入/导出**
- `backend/app/editing/core.py`、`timeline.py`、`transactions.py`、`undo.py`、`undo_history.py`、`drafts.py`
- `backend/app/schemas/editing.py`：UpdateItemRequest、ItemTransform、事务 schema
- `backend/app/rendering/engine.py`、`layers.py`、`text_render.py`、`service.py`
- `backend/tests/test_render_resolution_geometry.py`、`test_single_engine_render.py`、`test_editing_undo.py`、`test_editing_transactions.py`
- `frontend/src/utils/__tests__/previewGeometry.test.ts`（现有几何测试覆盖有限）
