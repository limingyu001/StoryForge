# P15 基础编辑长尾报告（真机验收通过）

日期：2026-12-29  
分支：`android-lite`（独立 worktree `E:\Project\claude\Storyforge\Storyforge-android-lite`，基线提交 `3a3284c` P14；P13 转场 v2 按约定跳过；`main` 未改动，未 push）  
状态：**编辑内核/工作台 op/投影/渲染过滤/前端交互实现、单元测试、前端类型检查、PC 契约校验、干净构建与 Android 16 真机验收全部完成**（清单见 `phase15-acceptance.md`）。版本：`0.15.0-p15` / versionCode 16。

## 1. 范围（路线图 P15）

- 复制 / 粘贴到播放头 / 复制到后 / 复制到末尾（保留未知字段、重新生成条目与 effect id、重叠/类型/锁定校验）。
- 标记：新增/编辑/删除、精确时间、颜色/备注/关联条目、时间线刻度尺彩旗与列表跳转（跳转同步原生预览 seek）。
- 轨道状态：静音 / 独奏 / 隐藏 / 锁定（保留未知 state 字段、锁定轨可解锁）、新建轨道；投影补 `markers` 与规范化 `track.state`；`CompositionBuilder` 应用轨道状态并支持多音频轨混音。
- 跨轨移动：音频轨间移动、文字/贴图到兼容轨、新建音频/字幕/贴图轨并移动；视频/图片片段限制在首个可见视频轨（多视频轨叠层合成留 P19，越界返回明确 422）。
- 精确时间输入：条目起始时间（move）、视频源入点/出点（trim，支持一次提交双入出点）、文字/贴图时长；未知素材时长不再阻断精确裁剪（与 PC 校验“有时长才校验上限”语义一致）。
- 波纹范围（简化）：`delete` 支持 `mode=lift|ripple` 与 `ripple_scope=track|all`（`linked` 按 `track` 处理）。
- 撤销/重做兼容（`EditHistory` 文档快照无需改结构，全部新操作自然进入 40 步历史）；即时手感修补（标记跳转同步预览、错误提示、锁定/渲染禁用、失败后选区清理）。
- 不涉及新的 Media3 API；P13 `wipe/slide/zoom_dissolve` 不在本期。

## 2. 实现内容

### 2.1 编辑内核与工作台 op

- `editing/EditingSupport.kt`：
  - `EditingIds.marker()`（`mkr_`）、`MARKER_COLORS`（yellow/green/blue/red/purple）、`MARKER_ID_PATTERN`。
  - `validate` 补 `sequence.markers` 校验（数组/对象、`mkr_` id 与重复、`time_ms≥0`、name 1–80、color 枚举、note 可空字符串、item_id 可空合法 id、created_at 非空；未知字段保留）与 `track.state` 校验（四键必须布尔，未知键允许）；投影 `sequence.markers` 按时间排序并补默认字段，轨道 state 规范化补默认 false 且保留未知键；`timelineSummary` 轨道补规范化 state。
- `editing/TrackStateSupport.kt`（新增，纯 JVM 可单测）：`normalize` / `validateState` / `isLocked|isMuted|isSolo|isHidden` / `visibleTracks` / `firstVisibleVideoTrack` / `audibleAudioTracks`（可见音频轨→有 solo 时仅 solo→剔除 muted，按 index 稳定排序）。
- `editing/TimelineEditor.kt`：
  - `setTrackState(trackId, patch)`：严格布尔校验、保留未知 state 键、允许锁定轨解锁。
  - `addMarker/updateMarker/removeMarker`：精确时间/名称/颜色/备注/关联条目校验，保留未知标记字段，按时间与 id 排序。
  - `duplicateItem(itemId, updatedBy, placement, targetTrackId, timelineStartMs)` 支持 `after/end/at`，`pasteItem` 默认 `at`；复制保留条目/源/效果未知字段，重写 effect id，音频包络规范化；跨轨兼容校验与目标锁定校验；`after` 保持顺延后续片段与系统字幕同步；`after` 仅允许原轨道。
  - `moveItemToTrack` 修复同轨移动自重叠问题（目标校验排除自身），支持精确起点与跨轨、provenance 更新；视频/图片片段跨到非首个可见视频轨返回 `EDITING_OPERATION_UNSUPPORTED`（P19 限制）。
  - `deleteItem(itemId, mode, rippleScope)`：`track` 保持原行为（本轨后移 + 视频轨删除时系统字幕裁剪/平移），`all` 同步平移其他轨 `start≥removedEnd` 的条目并删除区间内系统字幕；返回补 `ripple_scope`；返回结构与既有字段兼容。
  - `trimClip` 未知素材时长时不再直接失败，已知时长时仍严格校验源出点上限。
- `editing/EditingWorkbenchService.kt`：
  - 新 op：`track_state`、`add_track`、`add_marker`、`update_marker`、`remove_marker`、`move`（别名 `move_item_to_track`）、`paste`；`duplicate` 扩展 `placement/track_id/timeline_start_ms`；`delete` 扩展 `ripple_scope`（非法值 422 `EDITING_OP_INVALID`）；`trim` 同时传 `in_ms+out_ms` 时依次左右裁剪并在一次 op/撤销快照内提交。
  - `GET /workbench` 增加 `marker_colors` 目录；继承既有 AI/渲染锁定、草稿/撤销重做保存与失败不落盘逻辑。

### 2.2 渲染（预览/导出共用 `CompositionBuilder`，无新 Media3 API）

- 首个可见视频轨：使用 `TrackStateSupport.visibleTracks(seq,"video")` 选择；存在视频轨但全被隐藏时抛 `视频轨已隐藏，无法预览/导出`。
- 字幕/文字：`collectTextEntries` 跳过 hidden 字幕/叠加轨；叠加图片沿用 hidden 过滤。
- 音频：`audibleAudioTracks` 过滤隐藏/静音/非独奏轨；每条可听音频轨独立构建音频序列（保留 P9 包络/淡入淡出/音量/audio_gain、P12 音频转场、变速曲线、缺失素材 warning 与尾部补齐），多音频轨由 Media3 Composition 混合；存在音频轨时即使全部静音也不回退旧版 BGM，并保留“音频轨已存在，已忽略旧版内置 BGM 开关” warning。
- 语义说明：`solo` 仅对音频轨生效；视频/字幕/叠加轨的 solo 仅持久化状态不改变画面（PC 导出同样未应用 solo）。

### 2.3 前端工作台（`frontend/android/views/AndroidEditorView.vue` 等）

- 轨道标签可点击打开「轨道状态」sheet（静音/独奏/隐藏/锁定），轨标签显示 `静/独/隐/锁` 徽标，条目按轨道状态/独奏暗显；时间线头部独奏提示。
- 时间线刻度尺按 `sequence.markers` 渲染 5 色小旗，点击跳转；「标记」sheet 支持在播放头/精确秒数添加（名称/颜色/备注）、列表跳转/内联编辑/删除；`jumpToMarker` 补 `scheduleScrub+endScrubSoon` 使跳转同步原生预览。
- 工具栏与「条目操作」sheet：复制（本地剪贴板存 item id）、粘贴到播放头、复制到后、复制到末尾；粘贴/复制成功后按 id 集合选中新条目；失败经主消息条/面板错误展示。
- 「条目操作」sheet：精确起始时间（move）、视频源入点/出点（trim 单边或双边）、文字/贴图时长（update_text/update_overlay）、兼容目标轨移动与新建音频/字幕/贴图轨并移动；视频/图片片段不提供目标轨/新建按钮并显示 P19 限制说明；删除模式（波纹/留空）与波纹范围（本轨/全部轨）chips。
- `App.vue` 阶段徽标 P15；`AndroidProjectView.vue` 摘要更新；`app/build.gradle.kts` 版本 `0.15.0-p15` / versionCode 16。

### 2.4 验收中发现并修复的问题

- `render/RenderManager.kt`：隐藏视频轨等快速构建失败时，`AnalysisForegroundService.acquire` 后立即 `release` 导致 Android 16 `ForegroundServiceDidNotStartInTimeException` 进程崩溃；修复为合成与编码器就绪、真正 `transformer.start` 前再申请前台服务。修复后同场景导出返回失败任务（`RENDER_TIMELINE_INVALID` / `视频轨已隐藏，无法预览/导出`）且进程存活。
- `frontend/android/views/AndroidEditorView.vue`：标记跳转只改播放头未同步原生预览；补 `scheduleScrub/endScrubSoon` 后 `previewGetState` 显示 `lastSeekResultPtsMs` 与标记时间一致。
- `editing/TimelineEditor.kt`：上传未分析素材 probe 时长为空时精确裁剪报 `EDITING_ASSET_DURATION_UNKNOWN`；改为已知时长才校验源出点上限，未知时长允许在既有源区间内精确裁剪（PC 校验同样在时长未知时跳过上限检查）。
- `editing/TimelineEditor.kt` + 前端：视频/图片跨到非首可见视频轨会导致预览/导出不可见；后端加明确 422 与前端目标过滤/限制提示，避免静默不可见。

## 3. 单元测试、类型检查与构建校验

- `:app:testDebugUnitTest`：**135/135 通过**（既有 116 + 新增 19：`LongTailEditingTest` 7、`TrackStateSupportTest` 12），无失败/跳过。
  - `LongTailEditingTest`：标记 CRUD/投影/未知字段/校验/撤销重做；轨道状态补丁与未知字段/锁定阻止编辑/非法格式；复制 after/end/at、跨轨、粘贴、未知字段与 effect id、视频轨限制；同轨精确移动自重叠回归/跨轨音频/锁定/类型；波纹 lift/track/all 与系统字幕；精确裁剪序列、未知素材时长裁剪、投影默认 state。
  - `TrackStateSupportTest`：normalize 默认值/未知字段保留/非法值处理、validateState 接受与拒绝、visibleTracks/audibleAudioTracks 的 hidden/muted/solo 组合。
- `npx vue-tsc --noEmit -p tsconfig.android.json`：exit 0；`npm run type-check`（主站）：exit 0。
- PC Pydantic 校验（`scripts/android/validate_editing_document.py`）：真机验收草稿均 `ok:true, schema_version:"1.7"`（项目 A 最终含标记/轨道状态/字幕/贴图/双音频轨：assets 4、tracks 5、items 6；接口项目 B/B5：assets 4、tracks 6、items 8）。
- 干净构建（`scripts/android/build_android.ps1 -Clean -Python main/backend/.venv/Scripts/python.exe`）通过：
  - `android/dist/StoryForge-Android-Lite-debug.apk`：**54,035,933 bytes / 51.53 MiB**，SHA-256 `12d942a007382a511d479fd90a04ecaa79d120a62374261fb67d01778dc354ee`，versionName `0.15.0-p15` / versionCode 16，`verify_apk.py ok:true`（arm64-v8a、dex 1、契约资产 4 项、debug 签名）。
  - 最终 APK 已安装真机（`dumpsys package` 确认 versionCode 16 / versionName 0.15.0-p15）。

## 4. 真机验收结果（Android 16 / API 36，设备 11ada726，Xiaomi 23117RK66C）

### 4.1 环境与测试工程

- 设备 adb 直连；本机通过 `adb forward` 访问本地服务与 WebView DevTools，CDP 驱动 WebView DOM/状态；导出为真机原生 Media3 渲染，成片/封面由 `run-as` 拉回主机用 ffprobe/ffmpeg/PIL 对拍。
- 测试工程 A（`project_852ecd6e659a`，已删除）：V1 红 `#E02020` 0–3000ms + 蓝 `#2040E0` 3000–6000ms（各 3s 1280×720 30fps 源 0–3000），A1/A2 内置 BGM 0–4500ms，S1 字幕「P15测试字幕」500–3500ms，O1 绿色图片贴图 3500–4000ms，标记「临时标记」1500ms；项目素材含 red.mp4/blue.mp4/green.png。上传接口仍只接受视频/图片，无第二个独立音频素材，双音频轨由内置 BGM 跨轨复制/粘贴构造。
- 测试工程 B/B5（接口验收用，已删除）：同结构两段视频 + 上传 red/blue/green，用于 69 项 API 校验与 PC 草稿校验。测试直接写入已校验的 `editing/project.json` 建初始片段（上传接口不写 probe 时长）；之后所有操作/导出/校验走真实本地服务 API 与 UI。

### 4.2 接口、校验与契约（最终 APK 上 69/69 通过）

- 31 类非法请求全部 422 且文档摘要（revision/duration/标记/轨道计数）不变：marker 负时间/超长名称/非法颜色/非法 item_id/缺字段/未知 id/备注类型错误；track_state 缺 track_id/非布尔/空字段/未知轨；add_track 非法类型；move 缺条目/缺参数/未知轨/负起点/音频到视频轨类型不符/重叠/视频到非首可见视频轨；duplicate 非法 placement/at 缺起点/at 重叠/目标类型不符；paste 缺来源/未知来源/at 缺起点；delete 非法 ripple_scope；trim 双入出点 out<=in（`EDITING_SOURCE_RANGE`）。
- 38 项有效/流程校验通过：锁定 V2 后 duplicate/move 返回 422 `EDITING_TRACK_LOCKED`；标记新增（默认 yellow/「标记」与自定义 red/名称/备注）、更新（改名/绿/清空 note/改时间 2000/关联条目）、排序投影、删除；track_state patch（muted/solo/hidden 同开）与重置；duplicate end 追加到 6000；视频跨轨到 V2 在 V1 可见时 422 `EDITING_OPERATION_UNSUPPORTED`（中文提示 P19），隐藏 V1 后 V2 成为首个可见视频轨可复制/粘贴；undo/redo 恢复；trim 双入出点 in=500/out=2500→dur=2000；同轨精确移动 9000 与撤销；音频 A1→A2 跨轨移动、粘贴 BGM 到 A1、A2 移动到 3500；delete lift / ripple track（V1 后移、A2/S1/O1 不变）/ ripple all（V1 后移、S1/O1/A2 3500→500）及各自撤销。
- 真机草稿 PC Pydantic 校验均通过（见第 3 节）。

### 4.3 UI 与渲染对拍

- **标记**：UI 按时间添加 1.5s 红色「红标记」/备注「第一处高光」→ 投影 `mkr_a9797dfa5778`、刻度尺旗 `left=283.5px`（sidePad 205.5 + 1500×0.052）；内联编辑为绿色「绿标记」/「改后备注」/2.25s → 旗 `left=322.5px`；在播放头添加紫色「临时标记」再删除（2→1）；列表跳转与刻度尺旗点击均重置播放头（最终 APK 上 B5 点击 500ms 标记：clock 00:00、预览 `READY`、`positionMs=500`、`lastSeekResultPtsMs=500`、`error=null`）。首轮发现跳转未 seek，修复并复测通过。
- **轨道状态**：V1 轨标签打开「轨道状态」，锁定→标签 `V1\n锁`、开关文案变「锁定 · 开」，解锁恢复；A1 静音→标签 `静`、A1 音频条目 `is-dim`、状态 `muted=true`；取消静音并独奏→标签 `独`、A2 条目 `is-dim`、状态 `solo=true`；隐藏 V1→标签 `隐`、视频条目暗显、预览/导出报告「视频轨已隐藏，无法预览/导出」；隐藏 S1→预览保持 `READY/attached`、条目暗显，取消隐藏恢复。
- **多音频轨与静音/独奏导出**：基线双轨 BGM 导出 `rnd_71c796cf80b8` RMS **-19.96 dB**（峰值 -10.54 dB）；UI 静音 A1 后导出 `rnd_48004ecde3d7` RMS **-26.00 dB**（-6.04 dB，恰为单轨）；UI 独奏 A1 导出 `rnd_7fafda2befe3` RMS **-26.00 dB**；音频轨存在时导出保留 warning「音频轨已存在，已忽略旧版内置 BGM 开关」。
- **字幕隐藏导出对拍**：同一项目字幕可见导出 `rnd_26ef3c0d7b5b`（579,298 B）对比隐藏 S1 导出 `rnd_3285139378cb`（566,972 B）；1.5s 帧差异 **7959 像素 >30**、mean_abs 0.794（背景均值 [238.1,49.4,29.6] vs [239.0,49.0,29.0]），说明隐藏轨不入渲染、取消隐藏恢复字幕。
- **快捷隐藏 V1 崩溃修复**：修复前导出隐藏视频轨触发前台服务崩溃（crash buffer: `ForegroundServiceDidNotStartInTimeException ... AnalysisForegroundService`）；修复后同场景返回 failed 任务 `rnd_01c3fef8d2ee`（`error_code=RENDER_TIMELINE_INVALID`、message「视频轨已隐藏，无法预览/导出」），进程 pid 存活、无 crash、预览重新显示明确错误；取消隐藏后预览恢复 `READY`（error null）。
- **复制/粘贴/复制到后/复制到末尾**：选中 blue 点「复制」→ 播放头 6000ms 点「粘贴到播放头」→ V1 新增 blue 片段 start 6000/dur 3000、序列时长 9000、自动选中新条目；再次粘贴同位置返回错误条「时间线重叠：… 占用 6000–9000 ms，与 6000–9000 ms 冲突」且条目不增；条目 sheet「复制到末尾」→ 新 red 片段 start 9000、时长 12000；工具栏撤销两次恢复 2 片段/6000ms、重做一次 3 片段/9000ms、再撤销回 2 片段/6000ms。
- **精确时间/裁剪/时长**：选中 A1 BGM 条目 sheet 起始 1.5s 改 0s 应用 → `timeline_start_ms=0` 时长 4500；选中 blue 源入点 0.5s/源出点 2.5s 一次应用 → `source_in_ms=500`、`source_out_ms=2500`、`duration_ms=2000`、序列 5000ms、无错误；撤销恢复 0/3000/dur3000/序列6000；文字条目时长 3s 改 2s → `duration_ms=2000`，撤销恢复 3000。
- **跨轨移动/新建轨道**：UI 选中 A1 BGM 点「新建音频轨并移动」→ 新轨 A2（`trk_c9dd11915334`）生成，BGM 移到 A2，A1 清空；API 再粘贴 BGM 到 A1 形成双音频轨并可导出混音；最终 APK 选中 V1 red 视频片段时「条目操作」无「新建视频轨并移动」按钮并显示「暂不支持多视频轨叠层合成（P19），视频/图片片段只能位于首个可见视频轨」。
- **波纹删除范围**：A 项目添加 3.5s 绿色贴纸；UI 选中 red、条目 sheet 选「波纹范围 · 全部轨」+「删除条目」→ V1 仅剩 blue 且 start=0、贴纸 3500→500、文字 500 不变、sheet 关闭；撤销恢复 red@0/blue@3000/贴纸 3500。选中贴纸、条目 sheet 选「留空删除」删贴纸 → 贴纸 0、文字 500 不变；撤销恢复贴纸 3500。
- **最终 APK 预览/导出与 UI 导出**：最终 APK 在 B5 上打开编辑器（阶段徽标 P15，轨道 V1/V2/S1/O1/A1/A2，标记 2 枚），标记跳转预览 `READY/positionMs=500/lastSeekResultPtsMs=500`；关闭导出面板后预览 `READY/attached`、rect `35,500,1370,874`；UI 点「导出」→「开始导出 720p」，导出中按钮变「导出中…」并出现「取消导出」，约 5s 内完成，生成 `rnd_2ca444fb42b7`（succeeded，669,044 B，1280×720 H.264 285 帧/9.546s + AAC，`warnings=[]`、`error=null`），历史刷新。导出成片 500ms 帧与设备截屏预览裁剪(35,690–1405,1460)缩放 1280×720、Display P3→sRGB 对比：**mean_abs 1.657、p95 2.25、>30 差异像素 0**（预览均值 [240.1,51.3,30.6] vs 导出 [239.0,49.0,29.0]）。此前一轮干净构建在含字幕项目 1500ms 对拍 mean_abs 1.748、p95 2.25，并提供字幕可见/隐藏导出差异（7959 像素）。
- **进程重启恢复**：验收中应用进程被系统重启（由上述前台服务崩溃触发）后草稿 `drf_2a6444bc8d50` 保留：V1 hidden=true、A1 solo=true、标记 1500ms 与全部片段/双音频轨均在；重新打开项目预览先显示隐藏轨错误，取消隐藏后恢复 `READY`；导出失败修复后进程不再崩溃。

### 4.4 清理

- 删除真机测试项目 `project_852ecd6e659a`、`project_d02ca42dd421`、`project_16e0504919f8`、`project_3e6160e12ee1`、`project_4fc6a3f700f7`、`project_78b4dfd32dc2`，设备仅剩用户项目 `project_ac040235aa4d`（gqq口播）；未修改 `model_settings.enc`。
- 移除 adb forward（9222/本地服务端口）、强停应用、清空 logcat 与 crash buffer；本地忽略测试目录 `android/dist/p15-test` 已删除；`main` 未改动、未 push。

## 5. 阶段限制与未验证项

- **多视频轨叠层合成**：未实现（P19）；视频/图片片段跨轨到非首个可见视频轨被后端 422 与前端过滤拒绝；已有文档中非首个视频轨上的条目不会进入预览/导出（未在真机验证其导出行为，仅单测/API 验证拒绝与隐藏首轨后目标为首个可见轨可移动）。
- **独奏语义**：仅对音频轨发声生效；视频/字幕/叠加轨的 solo 仅持久化，不改画面（与 PC 导出未应用 solo 一致）。
- **联动组/波纹 linked 范围**：未实现联动组；API `ripple_scope=linked` 按 `track` 处理，UI 仅提供本轨/全部轨。
- **标记**：仅时间线/编辑数据与跳转，不参与预览/导出渲染；PC 对超出序列时长的标记只产生 warning，Android 校验只检查 `time_ms≥0`（未新增 warning 输出）；添加/更新 marker 的 `item_id` 要求条目存在（PC 校验只查 id 形状，未验证删除条目后 marker 引用是否残留）。
- **跨轨/多轨渲染**：音频多轨（A1+A2 相同 BGM）混音、静音、独奏已真机验证；未用两个不同音频素材验证；多音频轨与 P12 音频转场/包络/变速组合未在真机逐一复测；字幕/贴图跨到新建第二轨的渲染沿用原有多轨收集逻辑，未在真机单独导出对拍。
- **未知素材时长裁剪**：上传未分析素材 probe 时长为空时允许在既有源范围内裁剪且在未知时不再校验上限；若用户把源出点改得超过真实媒体时长，可能在解码/导出阶段冻结或失败（PC 校验同样跳过）；未在真机对超界未知时长裁剪后的导出做失败/冻结行为测试。
- **精确时间/裁剪**：UI 仅覆盖视频源入出点、文字/贴图时长与起始时间；图片片段源入出点语义按既有图片时长裁剪实现，未单独在 UI 真机验证图片源入出点输入；裁剪一次提交同时改入出点已通过 API 与 UI（blue 0.5–2.5s）验证。
- **UI 细节**：未逐一验证所有锁定/独奏/隐藏组合下的按钮禁用态（已测轨道锁定开关、API 锁定拒绝、渲染/AI 锁定逻辑沿用既有）；标记表单备注清空/极长输入边界仅由单测/接口覆盖部分；未在多设备/竖屏/低版本 Android 验证（仅 Xiaomi 23117RK66C / Android 16 / API 36）。
- **其他**：未验证多选、框选、长按拖动跨轨（移动端采用条目操作 sheet）、分享/相册等 P14 功能回归（沿用既有代码，未在本期重复执行）；未 push，等待明确要求。
