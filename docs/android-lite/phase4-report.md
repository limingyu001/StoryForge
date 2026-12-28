# P4 预览 + 720p 导出报告

日期：2026-12-27
分支：`android-lite`（独立 worktree `E:\Project\claude\Storyforge\Storyforge-android-lite`，未提交 commit）
状态：**P4 已实现并通过本机自动化校验与 Android 16 真机验收（模拟云端 + R8 最终包全链路复测），等待确认后决定下一步**。

## 1. 交付范围

| 项 | 结果 |
| --- | --- |
| 合成构建 | `CompositionBuilder` 把正式 `EditingDocument`（V1 视频/图片片段 + subtitle/overlay 文字 + 可选内置 BGM）投影为 Media3 `Composition`；预览与导出共用同一合成 |
| 输出规格 | 按项目 orientation：portrait 720×1280 / square 720×720 / landscape 1280×720；H.264 视频 + AAC 音频（由设备 MediaCodec 编码器执行） |
| 原生预览 | 独立 `PreviewActivity`（`CompositionPlayer` + `SurfaceView`），播放/暂停/重播/关闭，支持时间线与合成样例两种模式 |
| 播放兼容性自检 | 随包合成样例（两段裁切拼接 + 1 张图片 + 循环 BGM 混音 + 字幕叠加）用 `CompositionPlayer` 播放，结果写 `files/storyforge/p4check_result.json`，日志 `StoryForgePreview` 打印 `compat_check ok/failed` |
| 720p 导出 | `RenderManager` + Media3 `Transformer` 在独立 `HandlerThread` 串行执行；进度取 `Transformer.getProgress` 回写任务并更新前台服务通知；完成后记录编码器/尺寸/时长/大小 |
| 导出任务存储 | `RenderJobStore`：`projects/<id>/renders/jobs/rnd_<12hex>.json`；输出 `projects/<id>/renders/export_<renderId>.mp4`；不改 SQLite schema |
| 中断/取消 | 取消：`POST /renders/{id}/cancel` 取消 Transformer 并删除部分输出；进程被杀：启动时 `reconcileInterrupted` 把 queued/running 任务标 `failed / PROCESS_INTERRUPTED` 并删除部分输出 |
| 服务端 API | `POST/GET /projects/{pid}/renders`、`GET /renders/{rid}`、`POST /renders/{rid}/cancel`、`GET /renders/{rid}/file`（Range 流）、`GET /mobile/p4check`、`GET /mobile/bgm/file`；`/api/health` 增加 `render_enabled/preview_enabled` |
| 原生桥 | `MainActivity` 注入 `SFNative.openPreview(projectId, bgmEnabled)` 与 `SFNative.openSelfCheck()`（`@JavascriptInterface`） |
| 前端 | 剪辑工作台新增「预览与导出（720p）」「P4 播放兼容性自检」两张卡片：BGM 开关、原生预览、网页降级预览、导出/取消、进度与产物信息、成片 `<video>` 预览、最近自检结果；并提供 WebView 顺序播放降级预览 |
| 体积优化 | 启用 R8（minify + shrinkResources）、移除未用 `media3-ui`、内置 BGM 由 WAV 改 OGG Vorbis、自检样例缩为 3 秒；APK 67.24 MiB → 50.88 MiB（dex 8 → 1） |
| 最终 APK | `0.4.0-p4` / versionCode 6，53,353,061 bytes（50.88 MiB），SHA-256 `d5e5ef7d68b4ed14e1420da71d35d45d76775f20fa3b1bf5453ee9d17834a606` |

## 2. 合成规则（CompositionBuilder）

- 只读取主序列 V1 已启用 `clip` 项，按 `timeline_start_ms` 排序；素材来自文档 `assets.items[].source.relative_path`，经 `StoryForgePaths.resolveProjectFile` 解析到项目私有目录，不存在时跳过并写 warning。
- 视频片段：`MediaItem.ClippingConfiguration(start=in_ms, end=out_ms)` + `EditedMediaItem.setDurationUs(裁切前源时长)`；`source.in_ms/out_ms` 映射为裁切区间。
- 图片片段：`MediaItem.setImageDurationMs(duration_ms)` + `EditedMediaItem.setDurationUs(duration_ms)` + `setRemoveAudio(true)` + `setFrameRate(30)`。
- 空隙：相邻片段间 `timeline_start_ms > cursor` 时 `addGap((start - cursor) * 1000)`；片段重叠时顺延并写 warning。
- 暂不支持的输入：`speed != 1` 按 1× 处理并写 warning；非 video/image 素材跳过并写 warning；时间线无可用片段时抛 `RENDER_TIMELINE_INVALID`（导出）/启动失败（预览）。
- 主序列为单个 `EditedMediaItemSequence`（`TRACK_TYPE_VIDEO + TRACK_TYPE_AUDIO`），非多视频序列，因此使用默认视频图即可，无需 `MultipleInputVideoGraph.Factory`。
- BGM：`EditedMediaItemSequence.withAudioFrom([bgmItem]).setIsLooping(true)`，与主序列混音；`bgmItem` 为 `setRemoveVideo(true)` 且 `setDurationUs(12s)`。BGM 来自 APK `assets/bgm/builtin_bgm.ogg`（自制合成，44.1kHz 单声道 Vorbis，12.000 秒）。
- 字幕/文字：读取 `subtitle` 与 `overlay` 轨中 `kind=text` 且启用的项，按 `text.content`、角色（title 默认 y=15%，subtitle 默认 y=82%，其它 50%）、`style.position.x_pct/y_pct` 与 `style` 生成 `OverlayTextEntry`；`SubtitleBitmapOverlay` 用全画幅 ARGB 位图按时间返回字幕位图，经 `OverlayEffect` 叠加；同时统一用 `Presentation.createForWidthAndHeight(w,h,LAYOUT_SCALE_TO_FIT)` 缩放到目标画布。
- 预览与导出共用该合成；`CompositionPlayer` 默认只支持「单视频/图片序列 + 单音频序列」，当前结构满足该约束。

## 3. 导出任务与接口

- 任务字段：`render_id`、`project_id`、`status`（queued/running/succeeded/failed/cancelled）、`progress`（0–100）、`message`、`options{bgm,subtitles}`、`output_path`、`file_size_bytes`、`duration_ms`、`width`、`height`、`video_mime_type`、`audio_mime_type`、`video_encoder`、`audio_encoder`、`error`、`error_code`、`warnings`、`created_at/started_at/finished_at`。
- 同一时间只允许一个导出任务；并发请求返回 HTTP 409 `RENDER_ACTIVE`。
- `POST /api/projects/{pid}/renders` 返回 202 + 任务 JSON；导出使用 `AnalysisForegroundService` 租约（holder `render`，文案「视频导出中 · 导出 720p · N%」），完成后 `release` 停止服务（若没有其它 holder）。
- 错误映射：`ExportException.errorCodeName` → `RENDER_<CODE>` 并可读中文提示（解码器/编码器/特效/音频/封装/IO）；本地校验失败为 `PROJECT_NOT_FOUND` / `EDITING_DOCUMENT_MISSING` / `RENDER_TIMELINE_INVALID` / `RENDER_OUTPUT_INVALID` / `RENDER_ENGINE_INIT_FAILED` / `RENDER_START_FAILED`；中断为 `PROCESS_INTERRUPTED`；取消为 `CANCELLED`。
- `/renders/{rid}/file` 复用 `respondMediaFile`（支持 Range），任务未成功时返回 409 `RENDER_NOT_READY`。

## 4. 前端与降级预览

- 剪辑工作台（`AndroidEditorView.vue`）新增：
  - 「预览与导出（720p）」：内置 BGM 复选框、「原生预览」（`SFNative.openPreview`）、「网页预览（降级）」、导出/取消按钮、任务状态徽标/进度条/产物元信息（尺寸、时长、大小、视频/音频 MIME 与编码器）、warnings、成片 `<video controls>`。
  - 「P4 播放兼容性自检」：显示最近自检结果（ok / 设备 / SDK / 画布 / 错误 / 时间），「运行自检」调用 `SFNative.openSelfCheck()`。
  - 页面恢复（`storyforge:resume`）时刷新自检结果、渲染任务并继续轮询；`onBeforeUnmount` 清理定时器与降级播放。
- 网页降级预览：按 V1 已启用视频片段顺序，用 `<video>` 从 `source_in_ms` 播到 `source_out_ms` 后切下一段，`/api/mobile/bgm/file` 作为 `<audio loop>` 叠加 BGM，字幕按 `timeline_start_ms` 与 `style.position` 叠加显示；仅用于原生预览失败或快速检查（忽略空隙、重叠、图片片段与源视频原声——video 处于 muted，仅播 BGM）。

## 5. 体积优化（P4 统一处理）

- 构建配置：debug 构建启用 R8（`isMinifyEnabled = true`、`isShrinkResources = true`、`proguard-android-optimize.txt` + `proguard-rules.pro`）；移除未使用的 `androidx.media3:media3-ui`。
- `proguard-rules.pro`：保留 `@JavascriptInterface` 方法及 `MainActivity$NativeBridge`；保留 `ai.onnxruntime.**` 与 native 方法名（ONNX Runtime JNI 按类名查找）；对 Ktor 可选传输（slf4j/conscrypt/openjsse/jetty/oracle）`-dontwarn`。
- 随包素材：`builtin_bgm.wav`（1,058,444 bytes）→ `builtin_bgm.ogg`（37,520 bytes，12.000 秒）；`p4check/sample.mp4`（1,200,640 bytes，20 秒）→ 3.000 秒 640×360 15fps H.264/AAC 样例（180,656 bytes）；`sample.png`（33,510 bytes）保留。`CHECK_SOURCE_DURATION_MS = 3000`。
- 结果：APK 从 70,501,413 bytes（67.24 MiB，R8 前）降至 53,353,061 bytes（50.88 MiB），减少约 16.36 MiB（-24.3%）；dex 由 8 个合为 1 个；`verify_apk.py` 结构/签名校验 `ok: true`。剩余大头为 ONNX Runtime arm64（约 32.7 MiB，未压缩存放）与 Web 资源（约 6.6 MiB）及媒体3/Ktor 裁剪后的 dex。
- R8 与素材替换后用最终 APK 重新跑完整真机链路（原生桥、自检、分析/ONNX VAD、Agent、预览、导出、降级预览），全部通过（见第 6 节）。

## 6. 真机验证记录

设备：Xiaomi 23117RK66C（manet），Android 16 / API 36，HyperOS OS3.0（V816），serial `11ada726`；模拟云端 `mock_cloud.py`（`SF_MOCK_DELAY=1`）+ `adb reverse tcp:8089`，模型配置均指向 `http://127.0.0.1:8089/v1` 假 Key；测试前备份 `files/storyforge/model_settings.enc`。

### 6.1 首轮（R8 前，67.24 MiB，sha `99c89b53…`）

1. **自检修复过程**：
   - 首次自检失败：`CompositionPlayer.setComposition` 序列化时 `EditedMediaItem.getClippedDuration` 抛 `IllegalArgumentException`。根因：`EditedMediaItem.setDurationUs` 要求传**裁切前源素材时长**，原实现传片段时长，带偏移裁切（end > 片段时长）触发 `endPositionUs <= durationUs` 校验失败；改为传源素材时长（项目片段取 probe/analysis 时长并与 out_ms 取大；样例按 20 秒）。
   - 第二次自检失败：`EditedMediaItem.getPresentationDurationUs` 的 `checkState(durationUs != TIME_UNSET)` 在 `CompositionPlayer.createSecondarySequenceMediaSource` 抛 `IllegalStateException`。根因：循环 BGM 音频条目的 `EditedMediaItem` 未设时长；改为 `setDurationUs(12_000_000)`（内置 BGM 12 秒）。
   - 修复后自检通过：日志 `Preview started mode=check ... size=1280x720 clips=3 subtitles=1 bgm=true`、`compat_check ok device="Xiaomi 23117RK66C" sdk=36 size=1280x720`；截图可见两段裁切拼接与字幕叠加；`GET /api/mobile/p4check` 返回 `{available:true,result:{ok:true,device,sdk:36,width:1280,height:720,error:null,at}}`。
2. **测试项目**：创建 `project_826a51db4087`「P4真机测试」（landscape），上传 `demo.mp4`（`media_1b1590ea9968`），假配置后分析 `run_fd053ea89109` 成功（21 chunks）；发送「按分析结果剪一个 12 秒左右的成片，并加上字幕」→ turn `turn_ea51224ad312` completed（stage first_cut），草稿 `drf_904f356ca8af`（2 片段 / 4 字幕 / 12.5 秒），保留 `revision=2`、`is_draft=false`。
3. **页面渲染**：打开 `#/projects/project_826a51db4087/editor`，DOM 断言全部为 true（预览与导出（720p）、P4 播放兼容性自检、原生预览、导出 720p、网页预览、自检通过、总时长 12.5 秒、视频片段 2、字幕 4）。
4. **原生预览**：点击「原生预览」→ `Preview started mode=preview project=project_826a51db4087 size=1280x720 clips=2 subtitles=4 bgm=true`；两次截图分别显示第 1 段 `00:00:05.000` 与第 2 段（源偏移 1 秒）播放，字幕「这是一段用于验证分析链路的测试语音。」叠加正确。
5. **导出 720p**：点击「导出 720p」→ 任务 `rnd_71b64476d6c3` 约 1.6 秒成功：1280×720、duration_ms=12521、2,862,315 bytes、video `video/avc` / `c2.qti.avc.encoder`、audio `audio/mp4a-latm` / `c2.android.aac.encoder`、warnings=[]。页面显示「导出完成：1280×720 · 2.7 MB」、编码器、成片 `<video>`（readyState=4、videoWidth=1280、videoHeight=720、duration≈12.57）。下载到 PC 后 `ffprobe`：h264 1280×720 15fps + aac 22050Hz mono，duration=12.568299s，size=2,862,315；`volumedetect` mean=-23.7dB/max=-6.8dB（音轨有信号）；2.2s 与 8.6s 抽帧可见烧录字幕「现在我们一起在厨房做晚饭。」及第二段画面（源时钟 `00:00:03.600` 对应 timeline 8.6s）。
6. **取消**：POST 创建 `rnd_f8daa6476c77`（bgm=false），200ms 后 cancel → cancel 返回 status=running，最终 `cancelled / CANCELLED`，日志 `Render cancelled job=rnd_f8daa6476c77`，`renders/` 下无该任务输出文件。
7. **中断对账**：用 run-as cp 注入 running 任务 `rnd_0123456789ab` 及 11 字节部分输出，`am force-stop` 后重启打开编辑器 → 该任务 `failed / PROCESS_INTERRUPTED`（message「应用进程曾被终止，导出任务已标记为中断」），部分输出被删除，日志 `Render jobs reconciled interrupted=1`。
8. **降级预览**：点击「网页预览（降级）」→ 面板出现、`<video>` 播放 `/api/projects/.../media/.../content`（currentTime=2.39s、readyState=4、未暂停）、`<audio>` 播放 `/api/mobile/bgm/file`、字幕文本「现在我们一起在厨房做晚饭。」按 `left: 50%; top: 82%` 叠加、控件显示「片段 1/2 · 00:02 / 00:12」。
9. **导出期间前台服务**：提交 `rnd_1d91f737d948` 后立即 `dumpsys activity services`：`AnalysisForegroundService isForeground=true foregroundId=4201 types=0x00002000`；任务随后成功。
10. 清理：删除测试项目（204，剩余仅 `project_ac040235aa4d`「gqq口播」）、恢复 `model_settings.enc`（sha256 恢复为备份值 `e587a50f…`）、删除备份、清空 forward/reverse、停止模拟云端、force-stop、crash buffer 为空。

### 6.2 最终轮（R8 + 压缩素材，50.88 MiB，sha `d5e5ef7d…`）

- 清理旧缓存素材后安装最终 APK 启动：本地服务 `Local server ready port=37057`；`SFNative.openSelfCheck` 与 `openPreview` 可用（R8 下 JS 桥保留成功）。
- 自检：`compat_check ok device="Xiaomi 23117RK66C" sdk=36 size=1280x720`（使用新 3 秒样例与 OGG BGM）。
- 测试项目 `project_c3658a2e5984`「P4-R8验证」：上传 `demo.mp4`（`media_2a87b6a17ca2`）→ 分析 `run_7c5542cf034a` 成功（ONNX VAD / 云端调用在 R8 下正常）→ 发送故事板请求 turn `turn_ba391ae3fd26` completed，草稿 `drf_7ffdae6be228`（2 片段 / 4 字幕 / 12.5 秒），保留 `revision=2`。
- 页面与原生预览：`Preview started mode=preview ... clips=2 subtitles=4 bgm=true`，截图播放正常；`p4check` 卡片显示通过。
- 导出：点击「导出 720p」→ `rnd_7da7244d31fb` 成功：1280×720、duration_ms=12530、2,875,898 bytes、`c2.qti.avc.encoder` / `c2.android.aac.encoder`、warnings=[]；页面 video readyState=4、1280×720、duration≈12.58；下载后 `ffprobe`：h264 1280×720 15fps + aac 22050Hz mono，duration=12.576599s，size=2,875,898；`volumedetect` mean=-23.7dB/max=-6.8dB。
- 降级预览：`<video>` 播放中、`<audio>`（audio/ogg）readyState=4、未暂停、无错误；字幕与片段计数正常。
- 清理：删除测试项目（204，仅剩用户项目）、恢复配置（sha256 `e587a50f…`）、删除备份、清空 forward/reverse、停止模拟云端、force-stop、crash buffer 为空。

### 6.3 本机自动化

- `vue-tsc --noEmit -p frontend/tsconfig.android.json`：通过（无输出）。
- `gradlew :app:testDebugUnitTest`：17 个用例全部通过（CoreContract 5 + AnalysisCore 6 + AgentCore 6；`tests=17 failures=0`）。
- `build_android.ps1 -Clean -Python <main/backend/.venv python>`：契约校验、Web 构建、R8 打包（约 2m53s）与 `verify_apk.py` 全部通过；最终 `android/dist/apk-verify.json` 的 `ok=true`、`sha256=d5e5ef7d…`。

## 7. 问题与修复

1. **裁切片段 `durationUs` 语义**：`EditedMediaItem.setDurationUs` 必须传裁切前源时长；已按项目素材 probe/analysis 时长设置，并在自检样例中使用源总时长。导出同样依赖该文档语义，已通过真机预览/导出验证。
2. **循环 BGM 条目缺少时长**：`CompositionPlayer` 为次要（音频）序列建源时要求 `presentationDurationUs`，BGM 必须显式 `setDurationUs(12s)`；WAV 换 OGG 后仍保持 12.000 秒。
3. **WebView 后台暂停导致 CDP 超时**：测试中设备被其他应用切到前台，WebView 定时器/JS 暂停使 CDP `Runtime.evaluate` 超时；将应用重新带到前台后恢复。属测试环境现象，非应用缺陷。
4. **run-as `sh -c` 重定向权限**：Android 16 上 `run-as ... sh -c "... > files/..."` 被拒；改用 `adb push` 到 `/data/local/tmp` 再 `run-as cp` 完成注入测试。
5. **R8 首次开启**：无构建期缺失类错误；`proguard-rules.pro` 增加 JS 桥、ONNX Runtime 与 native 方法保留规则，其余依赖自带 consumer 规则；最终包已完成全链路真机复测。

## 8. 已知限制 / 与 PC 的差异

- **输出规格**：固定 720p 主档（按 orientation 选择横/竖/方形），fps 跟随源（demo.mp4 为 15fps，导出实测 15fps），不使用 30fps 强制补帧；音频混音输出由设备编码器决定（实测 AAC 22050Hz 单声道）；未提供 1080p/码率/编码器选项。
- **时间线子集**：只导出 V1 已启用的视频与图片片段；音频轨片段、overlay 视频/PIP、转场、滤镜、特效、动画关键帧、`speed != 1`（按 1× 并 warning）、重叠片段（顺延并 warning）不支持或简化；素材缺失跳过并 warning。
- **文字叠加**：来自 subtitle/overlay 轨的文字项；使用 `SubtitleBitmapOverlay` 自绘位图（按 `style` 的位置/行高/最大行字符等渲染），与 PC 全字体/描边/阴影系统不保证逐像素一致；不支持富文本与逐字动画。
- **预览**：原生预览为单视频/图片序列 + 循环 BGM 音频序列，忽略 audio 轨，使用 `Presentation` 缩放到项目方向画布；`PreviewActivity` 为独立 Activity（返回即停止），不支持后台画中画/全屏手势/进度拖动（仅播放、暂停、重播、关闭）。
- **导出文件未提供系统分享/相册保存**：成片保存在项目私有目录 `renders/`，可在剪辑页 `<video>` 回看并可通过本地 API 带 Range 读取；复制到相册/第三方分享待后续阶段。
- **任务历史**：`renders/jobs/*.json` 与输出文件不自动清理（删除项目时随项目目录一起删除）；页面只展示最近一次任务，不提供历史列表/重试按钮（可重新点击导出）。
- **网页降级预览**：仅顺序播放 V1 非图片视频片段，忽略空隙、重叠、图片与源视频原声（video 静音），只叠加 BGM 与字幕；不等价于成片。
- **自检结果**：只保留最近一次 `p4check_result.json`，不含音轨/帧率信息；依赖用户实际点击「运行自检」或原生预览/导出成功来确认设备编码器可用。
- **体积**：已从 67.24 MiB 降至 50.88 MiB；剩余 ONNX Runtime 32.7 MiB 与 Web 资源 6.6 MiB，进一步压缩需改 VAD 引擎或裁剪 PC 故事墙资源，不在 P4 范围。
- **真机验证范围**：仅在 Android 16（Xiaomi 23117RK66C）+ 模拟云端验证；Android 14 回归、其它厂商编码器差异、真实 Key 云端（仅影响生成时间线的 P2/P3 链路，不直接影响预览/导出）未在本阶段复测。

## 9. 改动文件

- Kotlin 新增（`android/app/src/main/java/com/storyforge/lite/render/`）：`RenderAssets.kt`、`RenderJobStore.kt`、`SubtitleOverlay.kt`、`CompositionBuilder.kt`、`RenderManager.kt`、`PreviewActivity.kt`
- Kotlin 修改：`analysis/AnalysisForegroundService.kt`（holder 租约：`acquire/updateHolder/release`，有 holder 时 `stop` 不停止服务）、`StoryForgeApp.kt`（容器新增 `renderAssets/renderJobStore/renderManager`）、`MainActivity.kt`（注入 `SFNative` 桥与 `@JavascriptInterface` 方法）、`server/LocalServer.kt`（renders/p4check/bgm 路由、health、`renderJobJson`）、`app/build.gradle.kts`（`0.4.0-p4` / versionCode 6、R8 + shrinkResources、移除 media3-ui）
- 构建配置：新增 `android/app/proguard-rules.pro`；`android/app/src/main/AndroidManifest.xml` 注册 `.render.PreviewActivity`
- 资源：`android/app/src/main/assets/bgm/builtin_bgm.ogg`（37,520 B，替换原 wav）、`android/app/src/main/assets/p4check/sample.mp4`（180,656 B，3 秒，替换原 20 秒样例）、`assets/p4check/sample.png`（33,510 B）
- 前端：`frontend/android/views/AndroidEditorView.vue`（P4 预览/导出/自检卡片、任务轮询、降级预览与样式）、`frontend/android/App.vue`（阶段 P4）、`frontend/android/views/AndroidProjectView.vue`（项目页文案）
- 文档：`docs/android-lite/phase4-report.md`、`docs/android-lite/phase4-acceptance.md`（新增）；`docs/android-lite/README.md`（P4 状态、章节与最终 APK 信息）

## 10. 下一步

1. P4 已通过本机自动化与 Android 16 真机验证；最终 APK 为 `d5e5ef7d68b4ed14e1420da71d35d45d76775f20fa3b1bf5453ee9d17834a606`（`0.4.0-p4` / versionCode 6）。
2. 建议补测（不阻塞）：`phase4-acceptance.md` 中的真实点击取消按钮、切后台/锁屏运行导出、旋转、Android 14 回归；以及 P1–P3 遗留项（真实 Key 全链路、5 分钟后台、`am kill`、Photo Picker、一键分析 UI）。
3. 待确认后续方向（例如内置音频轨支持、成片保存到相册/分享、导出任务历史/重试、1080p 或码率选项、进一步体积裁剪等）。
