# P10 贴纸/图片叠加与混合模式 v1 报告（真机验收通过）

日期：2026-12-28  
分支：`android-lite`（独立 worktree `E:\Project\claude\Storyforge\Storyforge-android-lite`，基线提交 `628f28a` P9；`main` 未改动，未 push）  
状态：**代码、单元测试、PC 契约校验、干净构建与 Android 16 真机验收全部完成**（清单见 `phase10-acceptance.md`，结果见第 4 节）。版本：`0.10.0-p10` / versionCode 12。

## 1. 范围（沿用路线图 P10 v1）

- 在 overlay 轨（O1）添加**静态图片贴纸**：读写 PC 契约 `OverlayItem.asset_id/fit/transform/duration_ms/blend_mode`（保持 schema 1.7，未知字段保留）。
- `fit`：`contain`（完整放入）/ `cover`（填满裁切）/ `original`（原始大小，按 `format→输出` 比例缩放）。
- 静态变换：位置 x/y（format 坐标，按输出/format 比例换算）、中心缩放、顺时针旋转、透明度；`anchor` 保留与校验（按 PC 当前渲染行为不参与静态变换）；关键帧留 P11。
- 时长/裁剪：工作台面板输入起点/时长与时间线左右把手裁剪（仅改 `timeline_start_ms/duration_ms`，不涟漪）；选择/复制/删除/撤销重做。
- 常用混合 4 种：`normal/multiply/screen/overlay`；契约校验接受 PC 全部 12 个 `blend_mode` 枚举，渲染不支持的 8 种按 `normal` 处理并写 warning。
- 不在本期：GIF 动图、视频叠加/画中画、艺术字 `art_text`、叠加层滤镜/效果渲染、变换关键帧（P11）、蒙版/抠像/画布背景。

## 2. 实现内容

### 2.1 纯函数与校验（`editing/OverlaySupport.kt` 新增）

- 常量与默认：fit 3 值、blend_mode PC 12 值、可渲染 4 值、anchor 5 值、默认时长 3000ms、默认变换。
- 校验：`validateOverlayItem`（仅 overlay 轨、`duration_ms>0`、fit/blend_mode 枚举、`asset_id` 必须指向工程内 image/video 素材、art_text 模板存在且类型正确、缺少素材报错）；`validateTransform`（x/y ±100000、scale 0.01..10、rotation ±3600、opacity 0..1、anchor 枚举、keyframes 仅类型校验保留给 P11；数字字段拒绝字符串/非有限值）。
- 投影/合并：`projectedTransform` 填充 PC 默认值并保留未知键；`mergeTransform` 浅合并更新补丁并保留未知键；`fitOf/blendOf` 容错读取。
- 混合/几何纯函数：`blendChannel`（PC `_blend_mode_expr` 全部 12 种公式）、`compositeChannel`（PC `_blend_geq_stream` 的 alpha-aware 公式）、`blendModeIndex`（normal/multiply/screen/overlay → 0..3，其余回退 0）、`fitPlacement`（contain/cover/original 显示尺寸）、`assetIsGif`。

### 2.2 编辑链路、投影与工作台 API

- `EditingSupport`：`validate` 增加 `kind=overlay` 校验分支；`projection` 增加 overlay 条目视图（`asset_id/asset_name/asset_type/fit/blend_mode/transform`）与 `counts.overlay_items`，`timelineSummary` 也输出 overlay 素材/fit/blend。
- `TimelineEditor`：
  - 新增 `addOverlay(assetId, timelineStartMs, durationMs, trackId, fit, blendMode, transform, name, createdBy, enabled)`：仅接受 image 素材并拒绝 `.gif` 名称/路径；自动创建 O1（`createTrackObject`）；默认 contain/normal/3000ms/完整默认 transform；同轨重叠校验。
  - `updateItem` 新增 overlay 分支：严格读写 `timeline_start_ms/duration_ms/fit/blend_mode/transform`（transform 合并保留未知字段/清空重置默认）；保留未知字段与 provenance（user 更新记录 created_by/updated_by）。
  - `trimClip` 支持 overlay：`timeline_duration_ms`/`in_ms`/`out_ms` 换算为时间线 start/duration（左把手固定右端、右把手固定起点），同轨重叠校验；`duplicateItem` 现有逻辑对 overlay 生效并重写 id/effect id；`moveItemToTrack` 仅允许 overlay→overlay；删除复用。
- `EditingWorkbenchService`：
  - `GET /workbench` 增加 `overlay_catalog`（fit 3 项中文标签、blend 4 项中文标签、默认时长）。
  - 新增 `add_overlay` / `update_overlay` op：严格类型校验（整数/字符串/对象/布尔），接入单步撤销、草稿生命周期、Agent 锁定；`trim`/`delete`/`duplicate` 沿用现有 op。

### 2.3 渲染（`render/ImageOverlayEffect.kt` 新增 + `CompositionBuilder.kt`）

- `CompositionBuilder.collectOverlayImageEntries`：按可见 overlay 轨 `index`、条目 `timeline_start_ms` 收集启用条目；跳过并 warning：art_text、缺素材/文件缺失、非图片、GIF（名称/内容头 `GIF87a/GIF89a`）、图片无法解码；不支持的 blend_mode 回退 normal 并 warning。图片叠加始终生效（不受 `subtitlesEnabled` 控制），效果顺序为 `Presentation` → 图片叠加 → 文字 `OverlayEffect`（与 PC 一致）；`BuiltComposition` 增加 `overlayCount`。
- `ImageOverlayBitmapRenderer`：解码时按最长边 2048 下采样并保留原始宽高；按 PC `layers.py` **两阶段**预渲染到输出分辨率全帧 ARGB 位图：
  1. fit 阶段（`contain/cover/original`）渲染到画框位图并按帧裁切；
  2. 静态变换阶段按 zoom（中心缩放）→ rotation（顺时针）→ opacity（Paint alpha）→ x/y 平移（format 比例换算）绘制。
- `ImageOverlayEffect` / `ImageOverlayShaderProgram`（自定义 Media3 `GlEffect` + `BaseGlShaderProgram` + `GlProgram` GLSL ES 2.0）：
  - 每个叠加条目一个 shader pass；输入帧纹理（unit 0）+ 手工上传的直通道 RGBA overlay 纹理（unit 1，按行翻转对齐 GL 坐标，使用无预乘 `Bitmap.getPixels`）。
  - 片段着色器按 PC alpha-aware 公式实现 normal/multiply/screen/overlay：`outA=ta+ba*(1-ta)`，`outRGB=(ta*(1-ba)*top + ta*ba*blend + (1-ta)*ba*base)/outA`；时间窗 `[startMs,endMs)` 外直接输出输入帧；按帧尺寸变化使缓存位图失效；`release()` 删除 GL program/纹理但不回收位图（沿用 P6 Media3 复用教训）。
  - 预览（`CompositionPlayer`）与导出（`Transformer`）共用同一 `CompositionBuilder` 与自定义效果。

### 2.4 前端工作台（`AndroidEditorView.vue`）

- 未选中工具栏新增「贴纸」；「添加贴纸」底部面板（compact `max-height=min(42vh,380px)`，保留原生预览）：列出项目 image 素材并按 `.gif` 名称过滤 GIF，显示缩略图/名称；点击添加（当前播放头附近找空位，默认 3000ms，contain/normal），成功后选中新条目并关闭面板。
- 时间线 O1 轨渲染贴纸条目（缩略图、素材名、「完整放入/填满裁切/原始大小」与混合徽标）；选中显示左右裁剪把手，裁剪走 `update_overlay`（仅时间线起点/时长）。
- 选中贴纸工具栏：「编辑贴纸 / 复制 / 删除 / 取消选择」。编辑面板：fit 3 选项、混合 4 选项、开始/时长（ms 数字输入）、位置 X/Y、缩放、旋转、不透明度滑杆与读数；应用/取消；控件受 `canEditNow` 锁定约束；应用后预览重建与面板关闭。
- 版本升级：`0.10.0-p10` / versionCode 12，阶段标签 P10，项目页文案更新；`vue-tsc` 通过。

## 3. 单元测试与构建校验

- `npx vue-tsc --noEmit -p tsconfig.android.json`：通过（exit 0）。
- `:app:testDebugUnitTest`：**78/78 通过**（既有 74 + 新增 4：`OverlaySupportTest`）：
  - `blendAndCompositeMatchPcFormulas`：4 种混合公式、alpha-aware 合成、mode index 与不支持回退、GIF 名称判断、fitPlacement contain/cover/original 尺寸。
  - `validationEnforcesOverlayContract`：fit/blend/duration/asset/art_text/transform（字符串、scale、rotation、opacity、anchor、keyframes）及非 overlay 轨校验。
  - `timelineAddOverlayCreatesO1AndRoundTripsProjection`：默认 O1 轨、字段、默认 transform 填充、未知 transform 字段保留、投影与 `counts.overlay_items`。
  - `updateTrimDuplicateAndMoveOverlay`：部分更新保留未知 item/transform 字段、非法更新拒绝、左右裁剪、复制新 id、重叠拒绝、移轨限制、视频/GIF/非法 fit/blend/transform 添加拒绝、删除。
- PC Pydantic 校验：真机最终草稿拉出后运行 `scripts/android/validate_editing_document.py` 返回 `ok:true, schema_version:"1.7", tracks:3, items:2, clip_items:1, text_items:0, assets:3`（含 overlay 与未知 transform 扩展字段 `custom_from_api`）。
- 干净构建：`build_android.ps1 -Clean`（契约快照检查 + `npm run build:android` + `gradlew :app:clean :app:assembleDebug` + `verify_apk.py`）通过：
  - `android/dist/StoryForge-Android-Lite-debug.apk`，**53,799,089 bytes / 51.31 MiB**，SHA-256 `fe2a158e85a4e1a300bdbb59023d099f3ed5c186995c19b8606c1f1b17ac0ae4`，versionName `0.10.0-p10` / versionCode 12，`verify_apk.py ok:true`（arm64-v8a、dex 1、契约资产 4 项、debug 签名）。
- 真机安装最终 APK 复核：`versionCode=12`、`versionName=0.10.0-p10`；进入工作台阶段标签 `P10`，草稿贴纸恢复且预览 READY；最终包再导出 `rnd_74e0d29a3341` 成功（507,058 B，1280×720，warnings=[]，对拍 overlay 区 mean_abs 1.396）。

## 4. 真机探针与验收结果（Android 16 / API 36，设备 11ada726，Xiaomi 23117RK66C）

### 4.1 先行探针（前端改造前）

- 合成底图（1280×720 四象限 + 白色方向标记）与 480×320 半透明贴纸（四色象限 + 半透明圆 + 左上黑条），通过 WebView CDP 调用工作台 API 创建测试项目：底图裁剪 3000ms + 贴纸 `start=500/dur=2000/fit=contain/blend=multiply/transform{x:120,y:-40,scale:0.85,rotation:18,opacity:0.8}`。
- 预览：`WorkbenchPreviewController` attach 后 READY（build 6–7ms、setComposition 16–17ms、首帧 ~108ms、warnings=0、无 shader/帧错误），seek 1000ms 返回 PTS=1000，截屏可见旋转/半透明/multiply 贴纸。
- 导出：`rnd_b035cf0d5aaa` 成功（502,862 B；1280×720 H.264 30fps 90 帧 3.000s + AAC 3.033s；warnings=[]）。
- 帧对拍（按 PC `layers.py` fit+zoom+rotate+opacity+translate 与 multiply alpha-aware 公式计算期望）：
  - 1000/2000ms（贴纸生效）：overlay 区 mean_abs **1.329**、p95 **3.0**、bias -0.948；关键采样点误差 1–3/255；
  - 300/2700ms（贴纸外）：与底图 mean_abs 1.345/1.349，无贴纸残留；
  - 证明预览/导出均生效、方向不翻转（垂直翻转对照 mean_abs 64+）。

### 4.2 面板与交互（`project_d7501fe98084`）

- 工具栏未选中按钮：添加素材/添加文字/**贴纸**/添加音乐/撤销(2)/重做；阶段标签 P10。
- 「添加贴纸」面板：标题正确，max-height 368px，sheet top=696 而预览区 bottom=393（原生预览保持可见）；素材卡仅 `acc_base.png`、`acc_sticker.png`，GIF `acc_anim.gif` 被过滤；面板打开期间预览 READY。
- 点击贴纸卡：新增 O1 轨与条目（`acc_sticker.png`，start 0、dur 3000、fit contain、blend normal、默认 transform），时间线 O1 条目出现（徽标「完整放入」），预览重建 READY，工具栏变为编辑贴纸/复制/删除/取消选择，counts.overlay_items=1。
- 「编辑贴纸」面板：标题正确，top=507（预览 bottom=393），含 3 个 fit chip、4 个 blend chip、2 个时间数字输入、5 个变换滑杆；打开期间预览 READY。修改后点「取消」文档不变（仍 contain/normal/0/3000，undo=3）。
- 重新打开并应用：填满裁切(cover)、叠加(overlay)、start 400、duration 2600、x 120、y -40、scale 0.85、rotation 18、opacity 0.8；读回草稿一致（undo=4），条目徽标「填满裁切」「叠加」，预览 READY。
- 裁剪把手：右把手左拖 52px（约 1000ms，52px/s）→ start 400 / dur 1600；左把手右拖 26px（约 500ms）→ start 900 / dur 1100；撤销两次恢复 400/2600，重做一次回到 400/1600，再撤销恢复 400/2600。
- 复制：新增条目 `itm_e11593096156`（start 3000、dur 2600），总数 2；删除选中副本后剩余原条目；撤销删除恢复 2 条、重做删除恢复 1 条；草稿时长 3000，预览 READY。

### 4.3 校验、兼容与锁定

- 16 类非法输入经工作台 API 全部返回 422 且文档/undo 计数不变：GIF 添加、非法 fit/blend/transform 添加、负时长、字符串时长、同轨重叠、缺 asset_id、未知 asset、非法 fit/blend 更新、字符串时长/字符串 transform/字符串 fit、opacity 越界、负起点、字符串 transform（错误码均为 `EDITING_VALIDATION_FAILED/EDITING_OP_INVALID/EDITING_ITEM_OVERLAP/EDITING_ASSET_NOT_FOUND`）。
- 未知字段保留：`update_overlay` 仅传入 `transform.custom_from_api="keep-me"` 时，与既有 x/y/scale/rotation/opacity/anchor、fit/blend/起止时长全部保留。
- 不支持的混合模式：`blend_mode="difference"` 写入成功；导出 `rnd_5891874ce5df` 成功且 warnings 为 `["暂不支持混合模式 difference（acc_sticker.png），已按 normal 处理"]`，对拍结果与 normal 一致（overlay mean_abs 1.560）。
- 导出锁定：开始导出后出现「正在导出，编辑已暂时锁定」，工具栏 6/6 按钮禁用，导出完成「1280×720 00:03 495 KB c2.qti.avc.encoder」，草稿贴纸字段未变。
- 杀进程恢复：`am force-stop` 后重新启动并进入工作台，草稿 `drf_c4d5ffe90172` 保留贴纸（start 400/dur 2600/fit contain/blend overlay/transform 含未知字段），O1 条目与徽标恢复，预览 READY。

### 4.4 导出对拍（4 种混合 × 3 种 fit，修复 cover 后最终数据）

使用同一底图（3000ms）与贴纸（start 400/dur 2600、x 120/y -40/scale 0.85/rotation 18/opacity 0.8），通过工作台 API 切换配置后导出，抽 1000ms 帧与 PC `layers.py` 期望逐像素对比（256 级 sRGB）：

| 配置 | render_id | 大小 | mean_abs 全图 | mean_abs overlay 区 | p95 overlay | bias overlay | warnings |
| --- | --- | --- | --- | --- | --- | --- | --- |
| normal + contain | rnd_c89a90b9f28e | 516,050 B | 1.857 | 1.560 | 3.000 | -0.967 | [] |
| multiply + cover | rnd_c7151bc0ec0d | 505,293 B | 1.990 | 1.381 | 3.000 | -1.040 | [] |
| screen + original | rnd_d42250a8ecd6 | 480,998 B | 1.374 | 2.136 | 5.262 | -1.147 | [] |
| overlay + contain | rnd_133f70dcf1e8 | 507,058 B | 1.400 | 1.396 | 2.817 | -0.945 | [] |
| difference → normal 回退 | rnd_d52f73710e03 | 516,050 B | 1.857 | 1.560 | 3.000 | -0.967 | 见 4.3 |

- 所有配置与垂直翻转对照的 mean_abs 为 52.6–64.4/255，确认方向正确；fit 三种与 blend 四种均有独立导出证据。
- ffprobe（overlay + contain 示例）：视频 H.264 1280×720、30 fps、90 帧、3.000s；音频 AAC 132 帧、3.033s（与既有 P4–P9 输出规格一致）。

### 4.5 预览 vs 导出对拍（最终配置 overlay + contain）

- 工作台预览 seek 1000ms 返回 PTS=1000、READY，设备截屏（Display P3 ICC → sRGB 色彩转换）裁剪视频区 1370×770（x=35,y=690）缩放到 1280×720，与导出 `rnd_133f70dcf1e8` 1000ms 帧逐像素对比：mean_abs **1.154**、p95 **3.0**（内缩 8px 后 1.151/3.0）。

### 4.6 验收中发现并修复的问题

- 首次导出对拍发现 `fit=cover` 贴纸面积大于 PC 期望（全图 mean_abs 4.042、遮罩外 9.523）：`ImageOverlayBitmapRenderer` 原先把 fit 与 zoom/rotate/translate 合成到同一个 Canvas matrix，cover 溢出画框的部分未先裁切就参与缩放。修复为两阶段（先 fit 到画框位图并裁切，再做静态变换矩阵），重新构建后复测 cover 配置：全图 mean_abs **1.990**、overlay 区 **1.381**、遮罩外 got-base 3.23（编码/边缘滤波差异）；其余配置复测数据见 4.4。

## 5. 清理与文档

- 删除测试项目 `project_cb804668c8de`（探针）与 `project_d7501fe98084`（验收），仅保留用户项目 `project_ac040235aa4d`（gqq口播）；`model_settings.enc` 已从备份恢复并校验 SHA-256 `e587a50f3f81a7caccf796b0935110fa3c74ca25c02bdbf928b1e5f6afe1959d`，删除 `.bak`。
- 已移除 adb forward、强停应用、清空 logcat 与 WebView Crashpad 待处理目录；忽略目录 `android/dist/p10-probe`、`android/dist/p10-ref` 已移动到回收站；`main` 未改动，未 push。
- 更新 `docs/android-lite/README.md`，新增本报告与 `phase10-acceptance.md`；按约定提交 `feat(android-lite): P10 贴纸/图片叠加`。

## 6. 阶段限制与未验证项（待补测）

- **未做/限制**：GIF 动图、视频叠加、艺术字 `art_text` 不渲染（添加接口拒绝 GIF/非图片/名称含 `.gif`；PC 文档含 art_text/视频/GIF 时渲染跳过并 warning）。仅在添加时按名称/路径 `.gif` 拒绝；内容头为 GIF 但命名为 .png 的素材可在添加后渲染时被跳过并 warning（该边界未真机单独测）。
- **混合模式**：UI 仅 4 种；契约 12 种校验通过，但 darken/lighten/color-dodge/color-burn/hard-light/soft-light/difference/exclusion 暂按 normal 回退并 warning（difference 已真机验证 warning 与画面回退；其余 7 种未逐一真机导出）。
- **变换 UI**：面板滑杆范围 x ±1920 / y ±1080 / rotation ±360 / scale 0.01–10 / opacity 0–100%（后端与契约接受 PC 全范围）；无预览手势拖动/双指缩放旋转；anchor 保留校验但按 PC 静态渲染不使用；关键帧留 P11。
- **叠加层 effects**：`OverlayItem.effects` 仅保留/校验（投影转发），未接入 UI 与渲染（与 P10 范围一致）。
- **时长边界**：贴纸超出主轨 V1/音频结尾后的帧不生成（预览/导出时长仍由现有主轨/音频决定），未在真机单独测试；跨多个 overlay 轨或同轨外重叠/多贴纸叠加未做真机验收（单 O1 轨单贴纸已验证；多 overlay 效果链代码按 index/start 排序）。
- **预览**：仅验证 READY/seek 1000ms 截图与导出对拍，未做连续播放帧率/耗时与音频同步听感验收。
- **其他**：仅 landscape 1280×720、Android 16 设备 11ada726；portrait/square、其他 Android 版本/GPU 驱动与 HDR 未验证；Agent 专用 add_overlay/read overlay 未新增（工作台 API 已具备，Agent 通用 add_item 仍只支持 clip/text）。
