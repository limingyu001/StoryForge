# StoryForge Android Lite

轻量安卓版；从 `main` 的 `f19ef22` 以独立 worktree 切出 `android-lite` 分支，PC 版代码与行为不变。

已确认的约束：

- 自包含 APK：本地数据、本地轻量分析、云端模型 API；无服务器算力依赖。
- 不用 Chaquopy、CED、OpenCV、FFmpegKit；导出使用 Media3 Transformer/MediaCodec。
- 导出 720p 主档，`minSdk 29`，只打 `arm64-v8a`；内置 1 首自制免版权 BGM。
- 分阶段推进：每阶段汇报后再进入下一阶段。
- P1 重点验证本地服务在杀进程、切后台、端口变化后的恢复。
- P4 正式验收前，先在真机用合成样例验证 Media3 `CompositionPlayer` 兼容性。

## 当前状态

- P0 已完成（见 `docs/android-lite/phase0-report.md`）。
- P1 已实现；修复版已在真机完成首启/页面/项目上传/Range/切后台/杀进程端口变化/Keystore 回归（见 `docs/android-lite/phase1-report.md`）；剩余长时切后台、`am kill`、旋转与相册选图确认待按 `docs/android-lite/phase1-acceptance.md` 执行。
- P2 已实现，并通过本机自动化校验与真机核心验收（Android 14 无线调试 + 模拟云端：全链路分析、检索、复用、图片、索引失败重试、前台服务/切后台、强停中断对账与重试；见 `docs/android-lite/phase2-report.md` 第 6 节）。剩余补测项（真实 Key 云端、5 分钟后台、`am kill`、旋转、一键分析/start-all UI、Android 15+ mediaProcessing 路径）见 `docs/android-lite/phase2-acceptance.md`。
- P3 已实现，并通过本机自动化校验与 Android 16 真机核心验收（模拟云端：故事板+字幕粗剪、保留/丢弃草稿、精确镜头表、指令删除片段、PC Pydantic 校验、强杀中断对账；见 `docs/android-lite/phase3-report.md` 第 7 节）。剩余补测项（真实 Key 导演/剪辑云端、取消按钮、长时后台、Android 14 回归）见 `docs/android-lite/phase3-acceptance.md`。
- P4 已实现，并通过本机自动化校验与 Android 16 真机验收（模拟云端：CompositionPlayer 合成样例自检、原生预览、720p 导出与 ffprobe/抽帧校验、取消、强杀中断对账、前台服务、降级网页预览、R8 最终包全链路复测；见 `docs/android-lite/phase4-report.md` 第 6 节）。剩余补测项见 `docs/android-lite/phase4-acceptance.md`。

## P0 命令

契约快照需要带后端依赖的 Python（P0 在构建机上使用 `main/backend/.venv` 的 Python）：

```powershell
cd E:\Project\claude\Storyforge\Storyforge-android-lite
& 'E:\Project\claude\Storyforge\main\backend\.venv\Scripts\python.exe' scripts/android/export_contracts.py --check
cd frontend
npm ci
npm run build:android
cd ..\android
.\gradlew.bat :app:assembleDebug --no-daemon --console=plain
```

一键构建、复制 APK 并校验：

```powershell
powershell -ExecutionPolicy Bypass -File scripts/android/build_android.ps1 -Python 'E:\Project\claude\Storyforge\main\backend\.venv\Scripts\python.exe'
```

产物：`android/dist/StoryForge-Android-Lite-debug.apk`（debug 签名）。

## 契约快照（从 PC 源生成，不是手抄）

- `android/contracts/sqlite-schema.json` / `sqlite-schema.sql`：对 PC `backend/app/db/init_db.py` 在临时 SQLite 上真实建库后导出的表、列、外键、索引与 DDL。
- `android/contracts/editing-document.schema.json`：PC `EditingDocument`（schema 1.7）的 Pydantic JSON Schema。
- `android/contracts/agent-contract.json`：PC 提示词、决策协议、response format、导演/剪辑各阶段工具 schema 的快照（prompt max_steps=10）。
- 构建时由 Gradle `syncContractAssets` 同步进 APK `assets/contracts/`；`export_contracts.py --check` 在 PC 源变化时报错。

## P2 本地分析与检索（已实现）

- 本地：MediaExtractor/MediaMetadataRetriever/MediaCodec 探测、音频解码为 16k mono WAV、1fps 灰度帧差场景切分与变化信号、抽帧（JPEG 证据帧 + 960px/q77 模型副本）、Silero VAD ONNX Runtime Android（与 PC 同模型，`assets/models/silero_vad.onnx`）。
- 云端：chat/vision、MiMo ASR（`input_audio`，data URI/raw_base64）、DashScope 原生或 OpenAI 协议 1024 维 embedding；请求/重试/错误形状对齐 PC `model_gateway`。
- 产物与入库：PC 兼容 `analysis_detail.json` schema 2.0（indent=2）、`search_index.json` schema 1.0（≤8192 字节预算裁剪）、`analysis_documents`/`analysis_chunks`（7 类块、JSON Pointer ref、1024 维 float32 小端 BLOB）、`embedding_cache`；检索为项目内激活块 float32 点积 + 去重 + 模态配额。
- 调度：`AnalysisManager` 进程级串行队列 + `AnalysisForegroundService`（mediaProcessing 通知）+ 跨项目复用 + 重建索引；进程重启由 `JobReconciler` 标记中断（`PROCESS_INTERRUPTED`）。
- 前端：`/projects/:projectId/analysis`（状态轮询、进度、摘要/场景/详情、语义检索）；项目页入口；项目列表/故事墙显示 `project.analysis` 摘要。
- 验收辅助：`scripts/android/mock_cloud.py`（仅 Python 标准库，监听 8089；配合 `adb reverse tcp:8089 tcp:8089` 可在不配置真实 Key 时完成真机全链路；环境变量 `SF_MOCK_DELAY=<秒>` 可给每个请求加延迟，用于前台服务/中断测试）；本机测试素材在 `android/dist/p2-test/`（忽略目录）。
- P2 最终 APK：`android/dist/StoryForge-Android-Lite-debug.apk`，67,689,383 bytes / 64.55 MiB，SHA-256 `527addd7620567c301af7921537477e2dc406d69927810eefa1b799fad333f4a`，versionName `0.2.0-p2.1` / versionCode 4（修复「开始分析后闪退」：前台服务直接调用平台 `startForeground(id, notification, type)`，绕开 androidx.core 1.15 掩码把 `mediaProcessing` 清成 `none` 的问题，并在首选类型被拒时回退 `dataSync`；Android 14 与 Android 16 真机均已验证）。
- 限制（无 CED/SED、轻量场景切分、串行任务、不持久化 ASR/摘要缓存等）见 `phase2-report.md` 第 7 节。

## P3 AI 导演/剪辑 Agent + 时间线（已实现）

- 时间线：PC 兼容 `EditingDocument` schema 1.7 子集存于 `projects/<id>/editing/project.json`（草稿在 `editing/drafts/`，保留时旧版快照到 `editing/revisions/rev_<n>.json`）；`WorkingTimeline` 支持 add_track / add_item(clip,text) / update_item / delete_item(lift,ripple) / move_item_to_track / add_text / apply_shots_list / generateSubtitles（按分析台词映射）并带范围/重叠/类型校验；删除/修剪视频片段时同步系统字幕。
- Agent 精简循环：直接读取 APK 内 `assets/contracts/agent-contract.json` 的 PC 提示词/决策协议/工具 Schema；导演循环（读工具 + emit_storyboard / emit_shots_list / emit_instruction / ask_user）→ 剪辑 `first_cut` / `instruction` 循环（execute_operations / add_text / add_track / report_stage）；`shot_list` 走确定性铺片；会话/回合/事件/产物复用 `director_*` 五表；单 worker 串行 + 前台服务复用 + 取消 + 中断对账与孤儿草稿清理。
- 本地 API：`/api/projects/{pid}/editing/project?draft_id=`、`/agent/sessions`、`/agent/sessions/{sid}[/messages]`、`/agent/turns/{tid}[/events|/cancel]`、`/agent/artifacts/{aid}`、`/agent/drafts/{did}/keep|discard`；`/api/health` 增加 `editing_enabled/agent_enabled`。
- 前端：`/projects/:projectId/editor` 剪辑工作台（时间线草稿/正式视图、故事板 beats 落地、比例条+字幕刻度、轨道条目列表、草稿保留/丢弃、AI 对话 + 快捷提示 + 执行过程 + 取消）。
- 验收辅助：`scripts/android/mock_cloud.py` 支持 `mock-director` / `mock-editor` 脚本化决策；`scripts/android/validate_editing_document.py` 用 PC Pydantic 模型校验 `project.json`。
- P3 最终 APK：`android/dist/StoryForge-Android-Lite-debug.apk`，68,073,241 bytes / 64.92 MiB，SHA-256 `57081a1f7d645f3505968d290ccc9a8997b10495e702b600430b78d1ccf1b5f2`，versionName `0.3.0-p3` / versionCode 5（修复分析详情 `dimensions.speech/visual` 嵌套读取导致字幕为空；真机 Android 16 + 模拟云端已验证）。
- 限制（不跑 turn_planner、剪辑仅 first_cut/instruction、字幕来自分析台词映射、ask 作为普通回复、单活跃草稿、无撤销入口等）见 `phase3-report.md` 第 8 节。
## P4 预览 + 720p 导出（已实现）

- 合成与预览：`CompositionBuilder` 把正式 `EditingDocument` 的 V1 视频/图片片段（裁切/图片时长/空隙/缺失跳过与 warning）、subtitle/overlay 文字（`SubtitleBitmapOverlay` + `OverlayEffect`）与循环 BGM 音频序列投影为 Media3 `Composition`，经 `Presentation` 统一缩放；`PreviewActivity` 用 `CompositionPlayer` + `SurfaceView` 原生预览，并支持随包合成样例自检（结果写 `files/storyforge/p4check_result.json`，日志 `StoryForgePreview: compat_check ok/failed`）。
- 720p 导出：`RenderManager` 用 `Transformer`（H.264 + AAC，按 orientation 选 720×1280 / 720×720 / 1280×720）在独立 `HandlerThread` 串行执行，复用 `AnalysisForegroundService` 租约（holder `render`）；任务落盘 `projects/<id>/renders/jobs/rnd_<12hex>.json`，输出 `renders/export_<rid>.mp4`；支持取消（删除部分输出）与启动时中断对账（`failed / PROCESS_INTERRUPTED`）。
- 本地 API：`POST/GET /api/projects/{pid}/renders`、`GET /renders/{rid}`、`POST /renders/{rid}/cancel`、`GET /renders/{rid}/file`（Range）、`GET /api/mobile/p4check`、`GET /api/mobile/bgm/file`；`/api/health` 增加 `render_enabled/preview_enabled`；`MainActivity` 注入 `SFNative.openPreview/openSelfCheck` 原生桥。
- 前端：剪辑工作台的「预览与导出（720p）」与「P4 播放兼容性自检」卡片（BGM 开关、原生预览、网页降级预览、导出/取消、进度/产物/编码器信息、成片 `<video>`、最近自检结果）；降级网页预览按 V1 顺序播放视频片段并叠加 BGM 与字幕。
- 随包素材：`assets/bgm/builtin_bgm.ogg`（自制免版权，44.1kHz 单声道 Vorbis，12.000 秒，37,520 B）；`assets/p4check/sample.mp4`（3.000 秒 640×360 H.264/AAC，180,656 B）与 `sample.png`（33,510 B）。
- 体积优化：debug 构建启用 R8（minify + shrinkResources）+ `proguard-rules.pro`（JS 桥、ONNX Runtime/native 方法保留，Ktor 可选依赖 dontwarn），移除未使用的 `media3-ui`，BGM 由 WAV 改 OGG、样例视频由 20 秒缩为 3 秒；APK 由 67.24 MiB 降至 50.88 MiB（dex 8 → 1）。
- P4 最终 APK：`android/dist/StoryForge-Android-Lite-debug.apk`，53,353,061 bytes / 50.88 MiB，SHA-256 `d5e5ef7d68b4ed14e1420da71d35d45d76775f20fa3b1bf5453ee9d17834a606`，versionName `0.4.0-p4` / versionCode 6（真机 Android 16 + 模拟云端全链路验证；R8 最终包复测原生桥/自检/分析/Agent/预览/导出/降级预览）。
- 限制（输出规格/字样子集/无相册分享/任务历史不清理/降级预览静音/仅 Android 16 模拟云端验证等）见 `phase4-report.md` 第 8 节。


## P1 本地服务恢复（实现与验收重点）

设计约束：

1. 本地 Ktor 服务只绑 `127.0.0.1`，使用端口 `0` 让系统分配临时端口；**任何地方都不持久化端口**。每次进程启动重新生成端口与 HttpOnly Cookie；WebView 在服务就绪后才加载当次地址。
2. 业务状态（项目、任务、进度、结果）只存在 SQLite 与项目目录，不存在 WebView 内存或 JS 存储里；WebView 只是视图。前后台切换时页面轮询被节流不影响任务，回到前台后重新拉取状态即可恢复。
3. 分析/导出任务进入 Foreground Service（`mediaProcessing`），与 WebView 生命周期解耦；Android 回收 Activity 或 WebView 时任务继续，通知展示进度。
4. 进程被系统/用户杀死后：启动时执行一次对账（`JobReconciler`），把数据库中仍为 `queued/running` 的分析/导出任务标记为 `interrupted/failed`（写可读错误，不留下僵尸 running）；项目数据、WAL 中的已完成结果保留。MVP 不做断点续跑，但必须给用户明确状态和可重试入口。
5. Activity 因进程死亡重建时不能恢复旧端口的 WebView 状态；配置变更（旋转等）才保留 WebView 状态。重定向/导航只允许当前本地 origin。
6. 服务绑定失败（端口分配异常）时重新尝试端口 0；WebView 加载前做就绪探测，失败显示原生可读错误而非白屏。

P1 必测场景（真机用 `adb`/开发面板）：

- A. 切后台 5 分钟再回来：页面重新拉取任务状态，进度继续/已完成，不出现断连白屏。
- B. 分析或导出运行中杀进程（`adb shell am force-stop com.storyforge.lite` 或 `am kill`）：重新打开后端口变化、Cookie 重建、项目与已完成数据在；中断任务显示「已中断」而非永久 running，可重试。
- C. 旋转/配置变更：不重启服务，不丢 WebView 页面状态。
- D. 连续两次冷启动：端口不同，API 与媒体地址仍可用（证明无端口硬编码）。
- E. WebView 渲染进程被杀（`onRenderProcessGone`）：原生重建 WebView 并重新加载当前本地地址，不崩溃。

## P4 真机前置门槛（CompositionPlayer 合成样例）

在接入真实导出 UI 前，APK 内提供独立的「P4 兼容性自检」入口：用随包合成素材构造一个包含「两段裁切拼接 + 1 张图片 + BGM 混音 + 字幕叠加」的 `Composition`，用 `CompositionPlayer` 播放，并展示设备型号、Android 版本、解码器/结果。真机确认可播放后，才开始 P4 导出验收；失败则记录机型与错误并走 WebView 顺序预览降级路径。

> 2026-12-27 已在 Xiaomi 23117RK66C / Android 16 通过：`compat_check ok device="Xiaomi 23117RK66C" sdk=36 size=1280x720`（修复了裁切片段 `durationUs` 需传裁切前源时长、以及循环 BGM 条目需显式时长两处问题，详见 `phase4-report.md` 第 6.1 节）。
