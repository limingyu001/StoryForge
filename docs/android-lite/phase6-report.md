# P6 滤镜与调色 v1 报告（真机验收通过）

日期：2026-12-28  
分支：`android-lite`（独立 worktree `E:\Project\claude\Storyforge\Storyforge-android-lite`，未 commit，`main` 未改动）  
状态：**代码、单元测试、干净构建与 Android 16 真机验收全部完成**（验收清单见 `phase6-acceptance.md`，结果见本文件第 5 节）。版本：`0.6.0-p6` / versionCode 8。

## 1. 范围（沿用路线图 P6）

- 6 个颜色滤镜：`color_correct` 基础调色（曝光/对比度/饱和度/色温）、`mono` 黑白、`cool_tone` 冷色调、`warm_film` 暖调胶片、`vivid` 鲜明、`warm_lut` 暖调 LUT。
- 启用/关闭、强度/参数调整、移除、多滤镜按列表顺序叠加；写回 `items[].effects[]`（EffectInstance / EffectParam static）并使用既有草稿、校验、撤销重做与预览/导出共用 `CompositionBuilder`。
- 不在本阶段：`soft_blur` / `sharpen`（需自定义 GLSL，后续补丁）；`opacity` / `audio_gain` 的 P6 UI 不做；不新增契约字段。

## 2. 实现内容

### 2.1 滤镜目录与校验（Android 侧，对齐 PC manifests）

- 新增 `editing/FilterCatalog.kt`：6 个滤镜的 label/description/参数名/范围/默认值与 PC `effect_library/manifests/filters/*.json` 一致；`colorFilters` 供 UI，另外收录 `soft_blur/sharpen/opacity/audio_gain` 供校验与保留，未知 PC 效果库类型按不透明数据保留（仅检查基本 static 参数形状，不误拒 PC 工程）。
- 目标（target）规则对齐 PC：6 个滤镜仅 `video`（视频轨 clip）；`opacity` 允许 video/text；`audio_gain` 允许 audio/video；`targetKind` 与 PC `target_kind_for` 一致（subtitle/text→text，audio→audio，其余→video）。
- `EditingDocuments.validate` 新增：`effects` 必须为数组、entry 必须为对象、id 必须符合 `fx_[a-f0-9]{12}` 且全局唯一、`type` 1–40、`enabled` 布尔、`params` 对象、参数仅 `static`、参数名必须在 spec 内、数值有限且在 min–max 内；不放松既有校验。
- `EditingDocuments.projection` 新增 item `effects`（`id/type/enabled/params`，params 展平为数值）；工作台 `GET /workbench` 及 ops 返回附带 `filter_catalog` 供前端动态渲染。
- `EditingIds.effect()` 生成 `fx_` + 12 hex。

### 2.2 编辑操作与撤销/锁定

- `WorkingTimeline` 新增 `addFilter(itemId, type)`、`updateFilter(itemId, effectId, enabled?, params?)`、`removeFilter(itemId, effectId)`：
  - 加滤镜写入默认 static 参数（mode=static + value）；同一条目重复同类型拒绝（`EDITING_FILTER_EXISTS`）；非视频轨/文字拒绝（`EDITING_FILTER_TARGET_INVALID`）；不支持的滤镜拒绝（`EDITING_FILTER_UNSUPPORTED`）。
  - 更新仅允许 P6 滤镜、参数必须在 spec 内且范围合法（越界 `EDITING_VALIDATION_FAILED`）；保留既有其他参数对象与其他 effects。
  - 移除按 effect id；保留未知条目字段、未知 PC 滤镜效果；更新 `provenance.updated_by` 与 `updated_at`。
- `EditingWorkbenchService.applyOp` 新增 `filter_add` / `filter_update` / `filter_remove`，沿用项目锁、草稿自动创建、`validate()`、原子保存与 40 步撤销重做；Agent 回合锁定与 P5 一致。

### 2.3 Media3 渲染（预览与导出共用）

- 新增 `render/ColorFilterPipeline.kt`：
  - **矩阵类**（`color_correct/mono/cool_tone/warm_film`）：按 PC `filters.py` 公式计算 4x5 矩阵（含 color_correct 的曝光/对比度/饱和度/色温组合矩阵与 offset；其余矩阵 + strength 与单位矩阵混合、alpha 行归位），转换为 Media3 `RgbMatrix` 的 4x4 列主序 [R,G,B,1]→[R,G,B,A] 布局（与 `androidx.media3.effect.Contrast` 布局一致），用 `StaticRgbMatrix` 提供。
  - **vivid**：按 PC 公式（对角 1.04 矩阵 × strength + r^0.94/g^0.96/b^1.04 曲线 × strength）烘焙为 17³ LUT（`Array<Array<IntArray>>` ARGB），用 `SingleColorLut.createFromCube`。
  - **warm_lut**：内置 `assets/filters/warm.cube`（复制自 PC `effect_library/manifests/luts/warm.cube`，17³，137,655 B）；按 PC `parse_cube/apply_lut3d` 相同顺序（red-fastest）解析并做三线性采样，按 strength 与输入混合后烘焙为 17³ LUT。
  - `buildEffects(clip, warmLutProvider, warnings)` 按 `effects[]` 顺序生成 Media3 video effects；跳过 disabled；遇到非 P6 效果（如 `soft_blur/sharpen`）跳过并写 warning（`opacity/audio_gain` 静默跳过，避免音频扩展音量逻辑被误报）；warm LUT 资源缺失时 warning 并跳过。
- `RenderAssets.filterLutText(name)` 读取 APK `assets/filters/` 文本并进程内缓存；`CompositionBuilder` 在一次构建内惰性解析一次 warm LUT，按片段给视频/图片 `EditedMediaItem` 设置 `Effects(audioProcessors, filterEffects)`（与现有音量 `GainProcessor` 合并；静音片段仍 `setRemoveAudio(true)`）。预览 `WorkbenchPreviewController` 与导出 `RenderManager` 均调用同一 `buildProjectComposition`。
- **色彩空间结论（真机核实）**：Media3 `DefaultVideoFrameProcessor` 对 SDR 默认使用 `WORKING_COLOR_SPACE_DEFAULT`（保持输入 sRGB/SMPTE 170M 传递函数，不转换到 linear）；虽然 `RgbMatrix` 接口文档写的是 linear RGB，但默认 SDR 路径实际按输入（sRGB）空间应用矩阵与 LUT。真机三组对拍导出帧与 PC 参考平均绝对差 1.11–1.63/255、逐通道偏差 ≤1.3/255，不存在系统性 linear/sRGB 偏亮/偏暗/对比度偏移，因此无需额外空间转换补偿。HDR（useHdr=true）路径不在 P6 验收范围。
- **字幕叠加生命周期修复（真机验收发现并修复）**：
  - 现象：含滤镜时间线在跨越片段边界（逐片段 effects 改变）后，预览 scrub 到字幕空档（约 6.0s/9.5s）或导出到约 49% 时失败：预览 `ERROR_CODE_VIDEO_FRAME_PROCESSING_FAILED`、导出 `RENDER_ERROR_CODE_VIDEO_FRAME_PROCESSING_FAILED`（日志 `IllegalArgumentException: bitmap is recycled` 于 `GlUtil.setTexture ← OverlayShaderProgram.drawFrame`）。
  - 根因：Media3 `OverlayShaderProgram.release()` 会调用每个 `TextureOverlay.release()`；当 Media3 在逐片段滤镜切换时释放并重建 composition 效果管线，会复用同一个 `OverlayEffect` 内的 `SubtitleBitmapOverlay` 实例。原 `SubtitleBitmapOverlay.release()` 把 `cache` 与 `blank` 位图全部 `recycle()`，重建后的下一帧处于字幕空档时仍返回已回收的 `blank`，上传纹理即抛 `bitmap is recycled`。
  - 修复（`render/SubtitleOverlay.kt`）：`release()` 不再回收位图（仅调用 `super.release()`）；`blank` 惰性创建，`getBitmap` 对回收位图自愈重建，缓存命中前检查 `!isRecycled`；位图随 overlay/composition 由 GC 回收。未通过关闭字幕或去掉滤镜绕过。
  - 复测：同配置（A 无滤镜 / B mono 0.5）预览 9.5s READY 无错；导出 `rnd_e1e304a86305` 成功（2,594,731 B，warnings=[]）；后续全部滤镜组/PC 兼容文档/冷启动均通过。

### 2.4 工作台 UI

- `AndroidEditorView.vue`：
  - 选中视频片段工具栏新增「滤镜（N）」按钮；底部面板新增 `filter` bottom sheet（标题「滤镜与调色」）。
  - 面板内容：已选片段名、已有滤镜卡片（启用开关、移除、按目录渲染的参数滑杆；color_correct 四项、其余单项 strength，步进 0.05/色温 1，滑杆显示当前值）；可添加的 6 个预设卡片（label + description），全部添加后提示；未知 PC 效果条目保留显示「PC 滤镜，暂不支持在手机上调整」且无可调控件/开关。
  - 面板打开时**保留原生预览**（仅 filter 面板例外于 P5「打开面板 detach 预览」规则；filter sheet 最大高度限制为视口 42% / 380px，位于预览区域下方，避免原生 TextureView 盖住面板）；每次增删改/参数变化触发 `applyWorkbench → schedulePreviewRebuild` 实时重建预览。
  - 片段条显示「滤镜」徽标；面板受 `canEditNow`（Agent/导出锁定）约束；关闭后恢复常规预览。
  - 前端不复制目录表，直接消费后端 `filter_catalog`。
- `App.vue` 阶段标签改 P6；`AndroidProjectView.vue` 文案更新为 P6 滤镜；`build.gradle.kts` 版本改 `0.6.0-p6` / 8。

## 3. 单元测试与校验

- `vue-tsc --noEmit -p frontend/tsconfig.android.json`：通过。
- `:app:testDebugUnitTest`：**48/48 通过**（修复 `SubtitleOverlay.kt` 后重新运行仍全部通过）：
  - 新增 `FilterEditingTest` **5**：目录与 PC manifest 对齐、加/改/删滤镜与投影、错误轨道/重复/未知/越界/缺参数拒绝、未知条目字段与未知 PC 效果保留、校验拒绝非法 effects（非法 id/重复 id/keyframes/不支持参数/越界/非视频 target/effects 非数组）同时接受未知库效果。
  - 新增 `ColorFilterPipelineTest` **5**：4 个矩阵滤镜与 PC Python 参考的 16 元 Media3 矩阵 + 样例像素（0.25/0.5/0.75、0.6/0.2/0.9 等）对拍；vivid 采样/立方体 ARGB 节点；真实 `warm.cube` 解析（size/节点/采样/强度混合/烘焙节点）；小型 cube 解析与异常格式拒绝；`paramsFromEffect` 默认值+覆盖。
  - 既有 38 例保持通过。
- PC Pydantic：含 6 个滤镜的测试草稿与 C 项 PC 兼容文档（6 滤镜 + `soft_blur` + `sharpen`）均经 `scripts/android/validate_editing_document.py` 校验：`ok:true, schema_version:1.7`。
- **最终干净构建 APK（含 `SubtitleOverlay` 修复，已真机验收）**：`scripts/android/build_android.ps1 -Clean -Python <main/backend/.venv python>` 成功；`verify_apk.py ok:true`；APK 含 `assets/filters/warm.cube`（137,655 B）；APK **53,634,693 bytes / 51.15 MiB**，SHA-256 `fe76012ccff735c1009dac5bb7a99d2705138d75c79e92c60bdc13490dacccd1`，versionName `0.6.0-p6` / versionCode 8，dex 1、arm64-v8a。
  - 初始构建（修复前，已被上一个包替换）SHA-256 `3a0d0d64f27371416b87ca9e9e0a512afda609d6972f804bbd4d8368b98c6c6d`。

## 4. 改动文件

- Android 新增：`editing/FilterCatalog.kt`、`render/ColorFilterPipeline.kt`、`app/src/main/assets/filters/warm.cube`、测试 `FilterEditingTest.kt` / `ColorFilterPipelineTest.kt`。
- Android 修改：`editing/EditingSupport.kt`、`editing/TimelineEditor.kt`、`editing/EditingWorkbenchService.kt`、`render/CompositionBuilder.kt`、`render/RenderAssets.kt`、`render/SubtitleOverlay.kt`（Overlay 位图生命周期修复）、`app/build.gradle.kts`。
- 前端修改：`frontend/android/views/AndroidEditorView.vue`、`frontend/android/App.vue`、`frontend/android/views/AndroidProjectView.vue`。
- 文档：本文件、`phase6-acceptance.md`、`README.md`。

## 5. 真机验收结果（2026-12-28，设备 11ada726）

环境：Xiaomi 23117RK66C（manet）/ Android 16 / API 36；模拟云端 `scripts/android/mock_cloud.py`（`SF_MOCK_DELAY=1`，8089，adb reverse + 假 Key）；测试前备份 `files/model_settings.enc`，结束后恢复并校验 sha256 `e587a50f3f81a7caccf796b0935110fa3c74ca25c02bdbf928b1e5f6afe1959d`；测试 APK 为最终包 `fe76012c…dacccd1`（R8 debug 包）。

### 5.1 A 基础链路（全部通过）

- A1 面板：选中视频片段工具栏出现「滤镜」；打开面板标题「滤镜与调色」，面板 top=529 / bottom=875 / height=346，max-height=368px（视口 875×42%），上方预览 host top=104–354 未遮挡；预览 `attached=true READY durationMs=12500 error=null`；6 个预设与空态提示正常；关闭面板后预览正常。
- A2 添加 6 个滤镜：通过 UI 逐个添加，`effects` 顺序 `[color_correct, mono, cool_tone, warm_film, vivid, warm_lut]`，id 均为 `fx_`+12hex，默认参数与目录一致；已添加预设从候选消失，全部添加后显示「全部内置滤镜都已添加到该片段。」；重复 `filter_add mono` 返回 422 `EDITING_FILTER_EXISTS`；片段徽标「滤镜6」；预览 READY，重建 `buildMs=144/setCompositionMs=75/firstFrameMs=289`。
- A3 滑杆/开关/移除/错误：UI 调整 `color_correct` 曝光 0.5 / 对比度 1.2 / 饱和度 1.3 / 色温 20 成功保存（undo+）；黑白开关关闭后 `enabled=false` 且滑杆 disabled，再开启恢复；移除中间「冷色调」后顺序保持剩余相对顺序且候选恢复「冷色调」；直接 API 越界曝光 3 → 422 `EDITING_VALIDATION_FAILED`「参数「曝光」需在 -2–2 之间」，未知参数 → 422 `EDITING_OP_INVALID`，未知滤镜 → 422 `EDITING_FILTER_UNSUPPORTED`，字幕条目加滤镜 → 422 `EDITING_FILTER_TARGET_INVALID`；预览 READY。
- A4 多滤镜叠加/顺序/禁用：顺序按列表生效（基础调色+暖调 LUT 等组合对拍见 5.2）；移除中间滤镜后剩余顺序不变；禁用滤镜不参与渲染但保留在文档。
- A5 草稿/持久化/撤销/锁定：首次滤镜操作自动创建草稿；撤销/重做恢复增删改与中间顺序；`am force-stop` 重启后草稿 `drf_1363a6f4fd19`、undo=13/redo=1、6 个滤镜及参数保留、徽标「滤镜6」、预览 READY 无错。
  - 导出锁定（真机 UI 测试）：点击开始导出后 43ms 出现横幅「正在导出，编辑已暂时锁定」，7 个工具按钮禁用 6 个（仅剩可用项），滤镜按钮 disabled；约 2.1s 导出完成后锁定解除、按钮恢复。
  - Agent 锁定（UI 发送 AI 剪辑）：出现「AI 导演/剪辑正在执行，手动编辑已锁定」，发送按钮禁用（执行中…），工具栏 5/5 均禁用（滤镜入口不可用）；AI 结束后约 0.7s 锁定解除，面板按钮重新可用。锁定期间无手动修改生效。

### 5.2 B 预览/导出对拍（全部通过）

参考方法：以无滤镜基线导出（`rnd_90c665b1f99b`，2,862,314 B）同一时间点 0.5s / 9.5s 抽帧作为输入（均避开字幕区间），用 PC 后端 `app.rendering.filters.compile_filter_chain + _apply_color_ops` 对同一帧应用同参数滤镜生成 PC 参考；真机导出帧与 PC 参考、预览截图（Display P3→sRGB 转换后按 16:9 内容区裁剪）逐像素比较（0–255）。三组导出均：`status=succeeded`，1280×720，容器 12.568s（job duration 12.521s）、h264 188 帧 15fps + aac 272 帧，warnings=[]。

| 组 | 配置（A 0–6s / B 6–12.5s） | 导出 render_id / 大小 | 导出帧 vs PC 参考（mean_abs / max / p99 / biasRGB） | 预览 vs PC 参考（mean_abs） |
|---|---|---|---|---|
| G1 | `color_correct{exposure:0.5,contrast:1.2,saturation:1.3,temperature:20}` / `mono{strength:0.5}` | `rnd_178bcc4aaedc` / 2,668,516 B | 0.5s: **1.383** / 149 / 19 / [-0.77,-0.70,-0.73]；9.5s: **1.154** / 45 / 9 / [-0.21,-0.64,-0.37] | 0.5s: 1.087；9.5s: 1.367 |
| G2 | `cool_tone{strength:0.4}` / `warm_film{strength:1.0}` | `rnd_a06d50692a2b` / 2,796,001 B | 0.5s: **1.109** / 60 / 9 / [0.35,-0.41,-0.54]；9.5s: **1.631** / 68 / 10 / [-1.20,-1.26,-0.22] | 0.5s: 2.135；9.5s: 2.348 |
| G3 | `vivid{strength:0.6}` / `warm_lut{strength:0.5}` | `rnd_fa4335bca1fb` / 2,845,629 B | 0.5s: **1.341** / 63 / 11 / [-0.87,-0.91,-0.72]；9.5s: **1.310** / 66 / 10 / [-1.22,-0.57,-0.16] | 0.5s: 1.608；9.5s: 2.041 |

- 另校验滤镜确实生效：G1 9.5s 与基线差 mean_abs 52.9（黑白明显）；G3 9.5s 暖 LUT 与基线差 mean_abs 3.04、蓝通道偏差 -6.2；预览与导出帧对比 mean_abs 1.85–3.22。
- max 值较高（45–149）集中在彩条/时间码/斜线硬边缘与镜头轻微运动处，属于导出压缩与预览缩放重采样误差；mean_abs 与 bias 表明无系统性 linear/sRGB 偏差（若线性空间误用会导致整体偏亮/偏暗，bias 通常远大于此）。
- B4 导出后重新编辑再导出：将 B 的 `warm_lut` 强度 0.5→1.0 后再次导出 `rnd_073e1b09637f`（2,807,829 B，warnings=[], draft_id=`drf_1363a6f4fd19`）；9.5s 帧与 PC 参考（strength=1.0）mean_abs **1.483** / max 63 / p99 11 / bias [-1.44,-0.64,-0.11]；与旧导出（strength=0.5）mean_abs 3.64、蓝通道偏差 -6.48，确认草稿快照包含滤镜修改。
- B5 警告：正常滤镜导出 warnings=[]（warm.cube 读取正常，无「资源缺失」）；含 `soft_blur` + `sharpen` 的 PC 兼容文档导出 `rnd_2a5d9d263520` 成功（2,861,413 B），warnings 仅 `["暂不支持的滤镜已跳过：soft_blur","暂不支持的滤镜已跳过：sharpen"]`，无资源缺失 warning、无崩溃。

### 5.3 C 兼容与异常（全部通过）

- C1 PC 导入兼容：从真机草稿生成 PC 文档（A 片段：6 个滤镜全启用含 `warm_lut{strength:1.0}`；B 片段：`soft_blur{radius:8}` + `sharpen{amount:0.6}`），经 PC Pydantic 校验 `ok:true, schema_version:1.7` 后替换真机草稿（清历史后 undo=0），重开工作台无校验错误、预览 READY（durationMs=12500）：
  - A 按钮「滤镜（6）」，面板 6 张卡片均可调（基础调色 4 滑杆值 0.5/1.2/1.3/20，黑白/冷色调/暖调胶片/鲜明/暖调 LUT 各 1 滑杆值 0.5/0.4/0.8/0.6/1），提示全部已添加；
  - B 按钮「滤镜（2）」，两张卡片标题 `soft_blur`、`sharpen`，均显示「PC 滤镜，暂不支持在手机上调整」，无开关/滑杆，保留在文档中；
  - 通过 API 将 A 的 color_correct 曝光 0.5→0.6 成功（undo=1），A 保留 6 个滤镜、B 的 soft_blur/sharpen 原样保留；
  - 对 `soft_blur` 执行 `filter_update` / `filter_add` 均被拒：422 `EDITING_FILTER_UNSUPPORTED`（「暂不支持在手机上调整该滤镜：soft_blur」）；
  - 预览 0.5s / 9.5s 均 READY，导出成功（warnings 见 B5）。
- C2 图片片段：新建图片测试项目 `project_629c79a7b29d`，上传 640×480 PNG `photo.png`，通过 `add_media` 添加 5000ms 图片片段并加 `mono{strength:1.0}`；预览 0ms / 500ms 均 READY（positionMs=500 lastFramePtsMs=500，frameCount=26），导出 `rnd_488017a9c47e` 成功（563,728 B，duration_ms=5010，1280×720，warnings=[]）；导出 0.5s 帧为 960×720 居中加黑边，非黑区色度（R/G/B max-min）均值 0.0、最大值 0（纯灰度）；与 PC 参考（photo 缩放居中 + PC mono 1.0）整体 mean_abs **0.693** / max 57 / p99 9，内容区 mean_abs **0.923** / max 57 / p99 11。图片 per-item 滤镜在 Media3 下正常，无需降级为阶段限制。
- C3 性能与内存：
  - 多 LUT 配置：A 片段 6 滤镜（含 vivid + warm_lut 两个 LUT），B 片段 4 滤镜（soft_blur/sharpen 跳过 + vivid + warm_lut 两个 LUT），时间线共 4 个 LUT 类滤镜跨两片段。温启动重开工作台：`buildMs=73, setCompositionMs=27, firstFrameMs=203, readyMs=224`；`am force-stop` 冷启动后进入工作台：`buildMs=130, setCompositionMs=45, firstFrameMs=278, readyMs=289`，预览 READY 无错。
  - 连续滑杆：通过 UI 对 `color_correct` 色温滑杆连续 dispatch 9 次值 -80/-60/-40/-20/0/20/40/60/80，每次均成功写入（undo 6→14，temp 逐次生效），原生重建 `ready=224–347ms`（`build=79–99ms, setComposition=21–54ms, first_frame=189–291ms`），全程 READY、error=null，无持续卡顿/掉帧报错。
  - 内存（冷启动后测量）：TOTAL PSS 310,576 KB、TOTAL RSS 524,136 KB、Graphics 107,220 KB；logcat 无 FATAL/AndroidRuntime、无 `VIDEO_FRAME_PROCESSING_FAILED`、无 `bitmap is recycled`、无 CompositionPlayer/RenderManager 失败日志。
- C4 R8 包全链路：上述全部真机项均在最终 R8 debug 包（`fe76012c…`）完成：应用启动、工作台、滤镜面板/滑杆/开关/移除、预览 scrub、导出、PC 文档导入、图片片段、冷启动均通过；APK 内 `assets/filters/warm.cube` 137,655 B 可读取，warm_lut 导出无「资源缺失」warning。

### 5.4 清理

- 删除测试项目 `project_9fd41f85cacc`（P5体验修复测试）与 `project_629c79a7b29d`（P6图片滤镜测试）（`DELETE` 均 204）；项目列表与设备 `files/storyforge/projects/` 仅剩用户项目 `project_ac040235aa4d`（gqq口播），未被修改。
- 恢复 `files/storyforge/model_settings.enc` 自测试前备份并校验 sha256 = `e587a50f3f81a7caccf796b0935110fa3c74ca25c02bdbf928b1e5f6afe1959d`，删除 `.bak`。
- 停止模拟云端（8089），移除 adb forward 9222/45831 与 reverse 8089，强停 `com.storyforge.lite`，清空 logcat/crash buffer；确认应用进程不存在、无残留前台服务。

## 6. 遗留限制与后续

- `soft_blur` / `sharpen` 在 Android P6 不渲染，导出/预览跳过并写 warning（文档完整保留，UI 显示为不可调条目）；后续以自定义 GLSL 实现。
- `opacity` / `audio_gain` 不在 P6 UI 范围（保留文档与校验）。
- P6 只覆盖 SDR 720p；HDR（`useHdr=true`）色彩空间未验证，后续涉及 HDR 时再评估。
- 本次未 commit，`main` 未改动；最终 APK 为 `android/dist/StoryForge-Android-Lite-debug.apk`（53,634,693 B，SHA-256 `fe76012ccff735c1009dac5bb7a99d2705138d75c79e92c60bdc13490dacccd1`，`0.6.0-p6` / 8）。
