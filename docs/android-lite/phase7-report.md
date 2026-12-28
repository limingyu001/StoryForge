# P7 文字/字幕样式 v1 报告（真机验收通过）

日期：2026-12-28  
分支：`android-lite`（独立 worktree `E:\Project\claude\Storyforge\Storyforge-android-lite`，未 commit，`main` 未改动）  
状态：**代码、单元测试、干净构建与 Android 16 真机验收全部完成**（清单见 `phase7-acceptance.md`，结果见第 5 节）。版本：`0.7.0-p7` / versionCode 9。

## 1. 范围（沿用路线图 P7）

- 静态文字/字幕样式 v1：字号、字体粗细、填充色/不透明度、描边（颜色/宽度/不透明度）、阴影（颜色/透明度/模糊/水平/垂直偏移）、背景（颜色/透明度/内边距）、对齐（左/中/右）、锚点（左/中/右）、行高、安全区宽度；长文本按安全区宽度自动换行。
- 3 个内置样式模板：`classic_subtitle` 经典字幕、`boxed_caption` 黑底字幕、`gold_title` 金色标题；面板内选择模板调整草稿，点「应用」写入 `text.style`，点「取消」/关闭不改文档。
- 读写 PC 契约 `TextVisualStyle` 子集；解析有效样式顺序 `item.text.style → style_id → settings.default_text_style_id → text_styles[0] → 角色默认`；保留未知字段与 PC 扩展字段（如 `animation`）。
- 不在本阶段：字体文件/项目字体选择与艺术字（P18）、文字动画渲染（P7 后单独一期）、文字/叠加层 item.transform 编辑与关键帧（P11）、`max_chars_per_line` 作为渲染换行上限（PC 当前 `text_render.py` 只按 `safe_area.width_pct` 换行，P7 对齐 PC 行为；字段保留与校验）。

## 2. 实现内容

### 2.1 文字样式支持（`editing/TextStyleSupport.kt`，新增）

- 默认样式与 PC `schema.py` 对齐：`font{family:Noto Sans SC, italic:false, size_px:54, weight:600}`、`fill{#FFFFFF,1.0}`、`stroke{#000000,0.9,width_px:4}`、`shadow{#000000,0.35,blur_px:6,offset(0,2)}`、`background{#000000,0,padding_px:0}`、`position{anchor:center,x_pct:50,y_pct:角色默认(字幕 82/标题 15/其他 50)}`、`alignment:center`、`line_height:1.25`、`max_chars_per_line:18`、`safe_area{90,90}`。
- `mergeStyle`：深合并已知样式节（font/fill/stroke/shadow/background/position/safe_area/animation）并保留未知顶层/嵌套字段；`normalizeStyle` 用 PC 默认值补全；`resolveEffectiveStyle` 按 PC 顺序解析共享/内联样式。
- `validateStyle`：校验颜色 `#RRGGBB`、透明度 0–1、字号 ≥1、字重 100–900、描边宽 ≥0、阴影 blur 0–64/偏移 ±64、背景 padding ≥0、位置 0–100/锚点 center/left/right、对齐 left/center/right、line_height >0、max_chars ≥1、safe_area (0–100]、animation preset/in_ms/out_ms/distance_px/easing（如存在）；忽略未知字段不误拒 PC 文档。
- 3 个内置模板（`presets()/catalogJson()/applyPreset()`）：
  - `classic_subtitle` 经典字幕：54/600，白字黑描边 4/0.9，阴影 0.35/6/(0,2)，背景透明，安全区 90/90。
  - `boxed_caption` 黑底字幕：48/600，白字无描边无阴影，黑底 0.65/内边距 18（圆角半径 padding/2），安全区 88/90。
  - `gold_title` 金色标题：72/800，金色 `#FFD166`、深棕描边 `#2B1B00` 5/1.0、阴影 0.45/10/(0,4)，安全区 86/90。
  - 应用模板保留当前 `position`（含 anchor/x_pct/y_pct）与未知字段。
- 纯函数渲染数学（JVM 单测）：`parseStyle`（带安全钳制）、`scaleMetrics`（按 `output/format` 缩放字号/描边/内边距/阴影，PC `layers.scaled_text_resources` 规则）、`wrapText`（PC `_wrap_text`：按测量宽度逐字符折行、保留显式换行/空行）、`layoutBlock`（PC `render_text_block` 的 extra/block 边界）、`blockOrigin`（PC transform+anchor 或 Android 旧文档 style.position x/y_pct 回退，按 anchor left/center/right 定位）。

### 2.2 编辑校验、投影与操作

- `EditingSupport.validate`：
  - 校验 `text.style` 与 `text_styles[]`（id `sty_[a-f0-9]{12}`、唯一、name 非空、样式字段）；`settings.default_text_style_id` 必须指向存在的样式或 null；`text.style_id` 必须指向存在的样式；不放松既有校验。
  - 未知字段/PC 扩展字段保留并通过。
- `EditingSupport.projection`：文本条目的 `style` 投影为按 PC 顺序解析并补全后的有效样式（共享 `style_id` 的条目也能在面板显示与编辑），同时投影 `style_id`。
- `TimelineEditor`：
  - `defaultTextStyle/defaultPosition` 委托 `TextStyleSupport`（新增 `font.italic`、`safe_area` 等字段）。
  - `addText/updateItem` 对 `text_style/style/position` 做深合并；非对象 `text_style` 抛 `EDITING_OP_INVALID`；非法字段由 `validate()` 拒绝（`EDITING_VALIDATION_FAILED`）。
  - `addText` 在指定 `style_id` 且无显式内联样式补丁/位置时省略内联 `style`，让 PC 共享样式通过 `style_id` 生效。
- `EditingWorkbenchService`：
  - `update_text` 转发原始 `text_style/style/position/style_id/role` 到 `WorkingTimeline.updateItem`（修复了真机验收中发现的「op 未转发 style 导致应用无效/非法样式不校验」问题）。
  - `GET /workbench` 增加 `text_style_presets`（3 个模板的 id/name/description/style）驱动前端面板。

### 2.3 渲染（`render/SubtitleOverlay.kt` 重写 + `CompositionBuilder`）

- `SubtitleBitmapOverlay` 按 PC `text_render.py` 重写：
  - 字体：Android system sans/serif/mono 回退 + API 28+ `Typeface.create(base, weight, italic)` 支持字体粗细与斜体。
  - 缩放：新增 `formatWidth/formatHeight` 参数（来自 `sequence.format`），按 `output/format` 缩放字号/描边/内边距/阴影模糊与偏移（与 PC `scaled_text_resources` 一致，1920×1080 文档导出 1280×720 为 0.667×）。
  - 换行：按 `safe_area.width_pct` 计算 maxWidth（≥32px），逐字符测量折行（保留 `\n` 与空行），与 PC 一致。
  - 绘制顺序：圆角背景（仅 `background.opacity>0 && padding>0`，半径 padding/2）→ 阴影（含描边膨胀 + Gaussian 近似 BlurMaskFilter，偏移按缩放）→ 描边（`Paint.Style.STROKE` 2×width 模拟 Pillow 向外描边）→ 填充；文本按 `alignment` 在块内左/中/右排列；基线按字体 ascent 对齐 PC 默认 anchor `la`。
  - 定位：`sequence` 文本条目若带 `transform`（PC 文档）则 `anchor = (W/2 + transform.x*sx, H/2 + transform.y*sy)`，否则回退旧 Android `style.position.x_pct/y_pct`；`position.anchor` 决定块左/中/右贴锚点，垂直居中。
  - 全帧透明位图缓存；保留 P6 修复（`release()` 不回收位图、blank 惰性自愈），处理滤镜片段切换时的 Overlay 生命周期。
- `CompositionBuilder.collectTextEntries` 解析有效样式（`text_styles`/`default_text_style_id`）、`transform.x/y` 与 `sequence.format` 尺寸并传给 overlay；预览与导出共用同一构建与渲染。

### 2.4 工作台 UI（`frontend/android/views/AndroidEditorView.vue`）

- 选中文本/字幕条目工具栏新增「样式」按钮；新增 `text-style` bottom sheet（标题「文字样式」）。
- 面板内容：3 个模板卡片（当前选中高亮）+ 字号滑杆（8–200）/粗细 5 档（细/常规/半粗/粗/特粗）/填充色+透明度/描边色+宽度 0–40+透明度/阴影色+透明度+模糊 0–64+水平/垂直偏移 ±64/背景色+透明度+内边距 0–80/对齐 3 档/锚点 3 档/行高 0.8–2.2/安全区宽度 50–100；底部「应用」「取消」。
- 模板选择只更新面板草稿；「应用」调用 `update_text`（深合并写 `text.style`）并触发预览重建，面板保持打开且草稿刷新为已应用值；「取消」/关闭直接丢弃草稿、不产生操作。
- 面板保留原生预览（`sheetBlocksPreview()` 排除 `text-style`），最大高度限制为 `min(视口 42%, 380px)`，位于预览下方不遮挡；所有控件受 `canEditNow` 锁定约束；关闭后恢复常规预览。
- `App.vue` 阶段标签改 **P7**；`AndroidProjectView.vue` 文案更新为 P7 文字/字幕样式；`build.gradle.kts` 版本改 `0.7.0-p7` / versionCode 9。

## 3. 单元测试与校验

- `vue-tsc --noEmit -p frontend/tsconfig.android.json`：通过。
- `:app:testDebugUnitTest`：**55/55 通过**（既有 48 + 新增 `TextStyleSupportTest` 7）：
  - `defaultsAndPresetsMatchPcContract`：默认值/3 模板字段与 PC 契约、模板应用保留位置/anchor/未知字段。
  - `validationRejectsInvalidValuesButAcceptsPcExtras`：16 类非法值拒绝、PC extras/未知字段接受。
  - `timelineUpdateMergesStyleDeeplyAndValidates`：`addText/updateItem` 深度合并保留兄弟字段/位置/animation/未知键；非法值产生校验 issues；非对象 `text_style` 抛 `EDITING_OP_INVALID`。
  - `effectiveStyleResolutionAndProjectionFollowPcOrder`：解析顺序、`style_id` 共享样式投影与 `style` 缺失行为。
  - `wrapTextMirrorsPcWidthWrapping`：宽度折行、换行/空行/空串/单字符超宽。
  - `scaleLayoutAndAnchorPlacementMatchPcFormula`：1920×1080→1280×720 缩放、块边距/尺寸、legacy 位置/三种 anchor、PC transform 与偏移。
  - `colorsAndParsingFallBackSafely`：颜色解析/非法回退/钳制。
- PC Pydantic：`validate_editing_document.py` 对含三模板样式 + 共享样式的文档 `sf_p7_style_doc.json` 与真机编辑后拉取的草稿 `sf_p7_draft_after.json` 均返回 `ok:true, schema_version:1.7`。
- **最终干净构建 APK（已真机验收）**：`scripts/android/build_android.ps1 -Clean -Python <main/backend/.venv python>` 成功；`verify_apk.py ok:true`；APK **53,671,017 bytes / 51.18 MiB**，SHA-256 `b0ab4041bd7d9db68a28e57b1972721cd2baf2fc29e6274f7d0d0a53064ab87f`，versionName `0.7.0-p7` / versionCode 9，dex 1、arm64-v8a。
  - 首次构建（未含 `update_text` 转发修复）SHA-256 `764f774015b0771dc50630f53b81766159bbad3db47c74ba13830c623a9a22d1` 已被替换。

## 4. 改动文件

- Android 新增：`editing/TextStyleSupport.kt`、测试 `TextStyleSupportTest.kt`。
- Android 修改：`editing/EditingSupport.kt`、`editing/TimelineEditor.kt`、`editing/EditingWorkbenchService.kt`、`render/SubtitleOverlay.kt`、`render/CompositionBuilder.kt`、`app/build.gradle.kts`。
- 前端修改：`frontend/android/views/AndroidEditorView.vue`、`frontend/android/App.vue`、`frontend/android/views/AndroidProjectView.vue`。
- 文档：本文件、`phase7-acceptance.md`、`README.md`。

## 5. 真机验收结果（2026-12-28，设备 11ada726）

环境：Xiaomi 23117RK66C（manet）/ Android 16 / API 36；模拟云端 `scripts/android/mock_cloud.py`（`SF_MOCK_DELAY=1`，8089，adb reverse + 假 Key）；测试项目 `project_eaec1bd5edc3`（P7文字样式测试，demo.mp4 分析就绪）导入 6s 主轨 + 4 个文字条目：T1 经典字幕（100–1500ms，white stroke/shadow）、T2 黑底长字幕（1600–3400ms，42 字长文本）、T3 金色标题（3500–4800ms，title，anchor left x=10% y=22%）、T4 共享样式字幕（4900–5900ms，无内联 style、`style_id=sty_000000000001` 指向 boxed 样式）。测试 APK 为最终包 `b0ab4041…ab87f`。

### 5.1 面板与交互（全部通过）

- 选中文本条目工具栏显示「编辑文字 样式 删除 取消选择」；打开面板标题「文字样式」，sheet top=507 / bottom=875 / height=368，`max-height=368px`（视口 875×42%），预览 host top=143–393 未遮挡；面板打开时预览保持 `attached=true READY`（position 500、duration 6000），关闭后恢复。
- 3 个模板卡片显示名称+说明；15 组样式行（12 个滑杆、4 个颜色选择器、粗细/对齐/锚点 chips、行高/安全区宽）与底部「应用」「取消」均存在；初始草稿读取当前有效样式（字号 54、字重半粗、填充 100%、描边宽 4/透明 90%、阴影 35%/模糊 6/偏移 0,2、背景 0%/内边距 0、对齐居中、锚点中、行高 1.25、安全区 90%）。
- 模板选择 + 取消：选「金色标题」后草稿变为 72px/特粗/#ffd166 且卡片高亮，但文档样式与 undo 仍为 54/600/#FFFFFF/0；点「取消」面板关闭，文档仍为经典字幕、undo=0、预览 READY。未点应用不产生任何 op。
- 应用模板：对 T1 选「金色标题」点「应用」→ `text.style` 写入 size=72、weight=800、fill=#FFD166、stroke=#2B1B00 width=5 opacity=1、shadow opacity=0.45 blur=10 offset_y=4、alignment=center、anchor=center、x=50/y=82、safe_area.width=86、line_height=1.15，undo=1；面板保持打开且草稿刷新为 72px；预览 READY。
- 手调样式后应用：通过面板控件改字重 700、对齐左、锚点右、字号 80、填充色 #112233、背景透明度 40%、内边距 10、行高 1.5、安全区宽 75 后点「应用」→ 全部写入（size=80/weight=700/fill=#112233/bg opacity=0.4/padding=10/alignment=left/anchor=right/line_height=1.5/safe_width=75，描边/位置 y=82 保留），undo=2；预览 READY。
- 校验拒绝（API 直调 `update_text`）：非法填充色 red、锚点 middle、对齐 justify、字号 0、描边宽 -1、阴影模糊 65 均返回 **422 `EDITING_VALIDATION_FAILED`**；`text_style` 非对象返回 **422 `EDITING_OP_INVALID`**；7 次拒绝后文档样式未被修改（仍为 #112233/right/undo 2）。
- 恢复：点击锚点「中」后应用「经典字幕」模板，T1 恢复 size=54/weight=600/fill=#FFFFFF/stroke=#000000 width=4 opacity=0.9/shadow 0.35/6/(0,2)/bg 0/alignment=center/line_height=1.25/safe 90，undo=3；再通过面板把 anchor 设回 center 并应用（undo=4）。最终 T1 为经典字幕居中、T2 黑底、T3 金色左锚点、T4 共享黑底。
- 导出锁定（真机 UI）：点击开始导出后 81ms 出现横幅「正在导出，编辑已暂时锁定」，工具栏 4 个按钮中 3 个禁用（含「样式」按钮 disabled），导出完成后约 1.1s 解除锁定恢复可用；样式面板控件均绑定 `canEditNow`（Agent 锁定沿用 P6 已验证的 `editLocked`/`wb.agent_busy`/`turnActive` 链路）。
- 持久化：`am force-stop` 重启后草稿 `drf_6ad4e5529bd0` 保持：T1 经典（anchor center）、T2 boxed、T3 gold（anchor left x10 y22）、T4 仍无内联 style 且 `style_id=sty_000000000001` 解析为 boxed（size 48/bg .65/pad 18）；undo=4；预览 READY。

### 5.2 预览/导出与 PC 参考对拍

- PC Pydantic 对真机编辑后的草稿校验：`ok:true, schema_version:1.7`（items 5、clip_items 1、text_items 4）。
- 导出：带字幕 `rnd_e60e80ffd67f`（1,508,105 B，warnings=[]，draft_id=`drf_6ad4e5529bd0`）与无字幕基线 `rnd_ea26c68b4738`（1,549,187 B，warnings=[]）；ffprobe 均为 1280×720、h264 90 帧 15fps、aac 130 帧、容器 6.000s。
- 预览截图（Display P3→sRGB）vs 导出同帧 mean_abs：0.5s **2.34**、2.2s **2.50**、3.8s **2.38**、5.0s **2.21**，视觉一致（经典白字黑描边+阴影；黑底圆角两行；金色左锚点标题；共享 boxed 字幕）。
- PC 参考：用 PC `app.rendering.text_render.render_text_block` 按 1920×1080→1280×720 缩放与旧版 style.position/anchor 定位把同一文本样式合成到无字幕基线帧（PC 字体 Windows YaHei；Android 系统 Noto/Sans，字体字形不同，故对比结构/颜色/位置特征）：

| 时间/条目 | 导出帧特征（真机） | PC 参考特征 | styled vs ref（全帧 mean_abs / max） |
|---|---|---|---|
| 0.5s T1 经典字幕 | 白色填充 mask bbox [462,576,818,608]，centroid x=642.8，count 3778 | bbox [461,577,819,613]，centroid x=642.4，count 5319 | 1.937 / 255（区域 mean 56.4，主要来自字体/描边粗细差异） |
| 2.2s T2 黑底长字幕 | 深色背景 bbox [68,536,1212,644] count 101991；白色文本 2 行 bands [[554,583],[596,625]] | 背景 bbox [68,536,1213,645] count 102114；2 行 bands [[556,588],[598,629]] | 4.204 / 255（区域 mean 24.6） |
| 3.8s T3 金色标题 | 金色 mask bbox [151,140,337,185] centroid x=245.3 count 3577；左锚点 block left=128 | bbox [149,142,339,189] centroid x=246.7 count 4604 | 1.442 / 255（区域 mean 35.5） |
| 5.0s T4 共享样式 | 深色背景 bbox [532,558,748,624] count 10665；白色文本 1 行 band [575,604] | 背景 bbox [532,557,749,624] count 11099；1 行 band [577,607] | 0.714 / 255（区域 mean 28.9） |

- 结论：圆角黑底背景框/位置/透明度、安全区两行折行、左锚点位置、共享样式解析与 PC 参考结构一致；白色/金色/深色像素 mask 的 bbox/质心偏差在数像素内（字体与平台描边实现差异），无布局/颜色/换行错误。

### 5.3 验收发现并修复的问题

- 首次真机应用模板后样式未变化、非法值未被拒：`EditingWorkbenchService.update_text` 未把 `text_style/style/position/style_id/role` 转发给 `WorkingTimeline.updateItem`（op 构造 payload 时丢弃）。修复为原样转发（并让非对象 `text_style` 触发 `EDITING_OP_INVALID`），重跑 55/55 单测、重新干净构建最终 APK `b0ab4041…` 后在真机完整复测通过。

### 5.4 清理

- 删除测试项目 `project_eaec1bd5edc3`（DELETE 204）；项目列表与设备 `files/storyforge/projects/` 仅剩用户项目 `project_ac040235aa4d`（gqq口播）。
- 恢复 `files/storyforge/model_settings.enc` 自测试前备份并校验 sha256 = `e587a50f3f81a7caccf796b0935110fa3c74ca25c02bdbf928b1e5f6afe1959d`，删除 `.bak`。
- 停止模拟云端（8089），移除 adb forward 9222 与 reverse 8089，强停 `com.storyforge.lite`，清空 logcat/crash buffer；应用进程不存在、无残留前台服务。

## 6. 遗留限制与后续

- 字体 family 目前映射到 Android 系统字体回退（P7 不做项目字体导入/选择，P18 处理字体文件与艺术字）；PC 参考使用 Windows YaHei 与 Android Noto/Sans 字形不同，跨平台像素级文字轮廓不会完全一致，但样式参数/布局/颜色一致。
- 文字动画（`text.style.animation`）在 schema 中校验/保留但不参与 P7 渲染；文字/叠加层 `transform` 目前仅用于 PC 文档的 x/y 定位，缩放/旋转/opacity/关键帧不在 P7 范围（P11）。
- `max_chars_per_line` 保留、校验与 UI 草稿中透传，但按 PC `text_render.py` 当前行为只按 `safe_area.width_pct` 折行。
- 本次未 commit，`main` 未改动；最终 APK 为 `android/dist/StoryForge-Android-Lite-debug.apk`（53,671,017 B，SHA-256 `b0ab4041bd7d9db68a28e57b1972721cd2baf2fc29e6274f7d0d0a53064ab87f`，`0.7.0-p7` / versionCode 9）。
