# P2 本地分析与检索报告

状态：**P2 已实现，并通过本机自动化校验与真机核心验收（Xiaomi 23117RK66C / Android 14 / 模拟云端全链路、前台服务、切后台、强停中断对账与重试、复用、图片、索引失败重试、无 Key 失败提示）**。真机测试数据已 `pm clear` 清理，最终 APK 已安装为干净状态。真实 Key 云端与少量补测项见第 6.4 节。未提交 commit；`main` 仍未改动。

## 1. 交付范围

| P2 目标 | 实现 |
|---|---|
| MediaCodec 抽帧 / 场景切分 | `MediaProbe`（MediaExtractor + MediaMetadataRetriever 探测时长/音视频轨/旋转）；`AudioDecoder`（MediaExtractor + MediaCodec 解码音频→16 kHz 单声道 PCM16 WAV，流式线性重采样）；`VideoSampler`（每秒低分辨率灰度缩略图扫描 diff/std/Laplacian；自适应帧差峰值切分 + 长镜头均分 + 切点吸附 + 最小/最大段长约束；变化信号；证据帧抽取为 JPEG + 模型上传压缩副本 960px/q77；`MediaMetadataRetriever.getFrameAtTime/getScaledFrameAtTime` 走平台 MediaCodec 解码器） |
| Silero VAD ONNX Runtime Android | `assets/models/silero_vad.onnx`（与 PC 同模型，SHA-256 `f6f4407b…e09b31`，APK 内不压缩）；`SileroVadEngine` 使用 onnxruntime-android 1.31.0（input 576=64 context+512 chunk、state (2,1,128)、标量 sr=16000），`VadAlgorithms` 逐行复刻 PC 阈值 0.5/0.35、min_speech 250ms、min_silence 300ms、gap 合并、区间 padding/合并 |
| 云端 ASR / 视觉 / embedding | `CloudModelClient`：chat/vision → `POST {base_url}/chat/completions`（Bearer 或 api-key；DashScope 附带 `enable_thinking:false`，400 涉及 think 时自动去掉重试一次）；ASR → 同一端点 + `input_audio`（默认 data URI，400/422 含 format/data/url/audio 自动降级 raw_base64，9.5MB 上限）；embedding → DashScope 原生（`/api/v1/services/embeddings/text-embedding/text-embedding`，`parameters.text_type`，400 时去 parameters 重试）或 OpenAI（`/embeddings` + `dimensions:1024`）；统一超时/重试/状态码错误映射，错误信息脱敏 Key |
| PC 兼容产物与入库 | `AnalysisDocuments` 生成 `analysis_detail.json` schema 2.0 与 `search_index.json` schema 1.0（含 `fit_index` 8192 字节预算的确定性裁剪顺序与 `truncated` 标记）；`AnalysisValidation` 复刻 `analysis_ingest.validate_documents`；`ChunkBuilder` 复刻 7 类语义块（overall/scene/utterance/moment/frame/audio_event/change）、JSON Pointer ref、PC 文本格式与 1000/2000/100 文本切分；`analysis_documents`（detail/overall）与 `analysis_chunks` 事务写入；`embedding_cache` 按 text_sha256+model+dim 缓存；1024 维 float32 小端 4096 字节 BLOB；`is_active` 激活/去激活 |
| 1024 维本地点积检索 | `RetrievalService`：云端 embedding（`text_type=query`）→ 读取项目激活 chunks → float32 点积排序 → `(run_id, chunk_key)` 去重 → 模态配额 `ceil(top_k/kind数)` → 1..4 位小数分数 → 返回 PC `RetrievalResponse` 字段并剔除 `file/path` 等元数据；支持 media_id/kinds/start_ms/end_ms/top_k 过滤 |
| Foreground Service | `AnalysisForegroundService`（`foregroundServiceType="mediaProcessing"`，低优先级进度通知，点击回到 MainActivity）；清单新增 `FOREGROUND_SERVICE`、`FOREGROUND_SERVICE_MEDIA_PROCESSING`、`POST_NOTIFICATIONS`，Android 13+ 首次启动请求一次通知权限；分析任务在进程级 `AnalysisManager` 里串行执行，与 WebView 生命周期解耦 |
| 恢复与中断对账 | 启动时 `JobReconciler` 将遗留 `queued/running` 分析任务标记 `engine_status=failed, index_status=failed, stage=failed, error=PROCESS_INTERRUPTED`，并把处于 `analyzing` 的项目状态回退到 analyzed/uploaded/created；UI 显示可读错误和「再试一次」 |
| 前端 | 新增 Android 分析页（`/projects/:projectId/analysis`）：一键分析/单项开始/重试/重新分析/重新整理、2.5 秒轮询（仅活跃任务存在时）、进度条/状态徽标/告警、摘要卡、场景列表、自动加载详情展示关键瞬间/台词/画面片段关键帧描述/声音事件、语义检索输入与结果列表；项目页新增「素材分析」入口；故事墙/项目列表读取 `project.analysis` 摘要 |

## 2. 分析流水线（视频）

1. `probe_media`（5%）：`MediaProbe` 取时长、是否有音视频轨、宽高、旋转角；缺失时长/轨道信息时用 MediaMetadataRetriever 回退。
2. `split_tracks`（10%）：有音轨时先校验 ASR 模型已配置（缺 Key 立即失败，与 PC `ensure_models_configured("vision"/"asr")` 对齐）；`AudioDecoder` 解码到 `media/audio.wav`（16k mono PCM16）。
3. 并行分支（15%→35/55%）：
   - 画面（`VisualAnalyzer`）：`VideoSampler.scanStats` → `detectSegments` → `buildSignals`；每段抽帧（change 优先，其次 anchor/representative，最多 16 帧），最多 2 段并发描述，每批 4 帧发送「帧 <id>（<ms> ms）：」标签 + JPEG data URI，要求 JSON 数组 `[{"frame_id","description"}]`；缺失帧逐帧回退；随后按 PC 原文 prompt 生成镜头摘要与变化候选，并按 `visual_changes.py` 规则保守校验（confidence≥0.75、>=2 个不同时间帧、首尾>=1000ms、相邻<=10000ms、描述不全同、变化区间互不重叠）。无效 JSON 时修复重试一次，仍失败使用帧描述兜底摘要并记 `visual_summary_fallback` 告警（不中断整条流水线）。
   - 语音（`SpeechAnalyzer`）：Silero VAD → 按 PC 规则合并 gap 500ms / 切分 30s / 最小 300ms / padding 200ms / 相邻中点截断，生成 `clips/speech/uttr_XXXX.wav`；最多 200 句按最长保留其余 skipped；2 并发调用 ASR，单句失败记 `failed` 告警 `asr_partial`，空文本记 `empty`。
4. `aggregation`（62%→85%）：`Aggregator` 复刻 PC `_prompt_short/_prompt_local/_prompt_global` 与 `schema_text`（≤180s 且输入≤12000 字符单次；否则按 180s/8000 字符分片后全局合并）；`_call_json` 非法 JSON 修复一次；`_validate_overall/_scenes/_moments/_facets` 严格校验；失败降级 `source=fallback` + `aggregation_failed` 告警 + `status=failed`，整体 `meta.status=partial`。
5. `write_results`（88%→90%）：`AnalysisDocuments.build` 写入两份 JSON（详情 indent=2，索引紧凑 + 换行；`search_index.json` 校验 ≤8192 字节），返回 SHA-256。
6. 入库（92%→100%）：`AnalysisValidation.validateDocuments` → `ChunkBuilder.buildChunks`（默认 max_frame_chunks=2000，超出保留 change>highlight>anchor 并记 `frame_chunks_truncated`）→ 逐块校验 ref 可解析 → `EmbeddingService`（去重、缓存命中、DashScope 原生批 10 / OpenAI 批 16、L2 归一化、1024 维校验）→ `analysis_documents`+`analysis_chunks` 事务写入 → `finalizeRun` 单事务激活并刷新项目状态；若 embedding 失败：`engine_status` 保留 succeeded/partial，`index_status=failed`，`error="索引失败：…"`，可「重新整理」重试。
7. 图片：`probeImage` → 缩放/JPEG 编码（≤1920px，q85）→ 单次视觉 `_IMAGE_PROMPT` → overall 解析或兜底（`image_analysis_fallback`，partial/failed）；不产生场景/语音/画面段。

任务状态机与 PC 相同：`engine_status ∈ queued/running/succeeded/partial/failed/canceled`，`index_status ∈ pending/indexing/ready/failed`；出错路径：引擎异常 → failed/failed；入库异常 → 仅 index failed；启动对账 → failed/failed + PROCESS_INTERRUPTED。

### 跨项目复用与重建索引
- 复用条件与 PC 一致：`reuse_allowed`（非强制分析）+ 媒体 `content_sha256` 相同 + `file_type` 相同 + `pipeline_signature` 相同（Android 签名 = SHA-256(版本号 + \0 + 冻结参数 JSON)，视频/图片两套版本）+ 源 run 为 succeeded/partial 且 index ready 且 is_active。命中后复制两份 JSON 到新运行目录（源文件缺失时从数据库 payload 重建），设置 `reused_from_run_id`，只重跑入库，消息「已复用相同视频的分析结果」；复用后入库失败不会重新跑引擎。
- `reindex`：仅允许引擎 succeeded/partial；优先读 DB 文档，缺失时回退读运行目录文件；重新切块+向量化，成功后消息「索引重建完成」。
- 保留策略：新 run 成功后清理同一媒体旧 run 的 `frames/frames_model/clips/cache/debug/media`，保留旧的两份 JSON；仅最新激活 run 可被复用。

## 3. 本地 HTTP API（与 PC 对齐）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/health` | 新增 `analysis_enabled=true`、`image_analysis_enabled=true` |
| GET | `/api/projects`、`/api/projects/{id}` | `analysis` 字段返回 `ProjectAnalysisBrief`（最近激活 run 的 overall 摘要 + 统计 + analyzed_media_count） |
| POST | `/api/projects/{projectId}/media/{mediaId}/analysis?force=` | 202 返回 AnalysisRunRead；冲突 409 `ANALYSIS_CONFLICT`；项目/素材不存在 404 |
| POST | `/api/projects/{projectId}/analysis/start-all` | 202 返回 `{total,started,reindexed,skipped,failed,items[]}`（已激活 ready 跳过、引擎成功但索引失败走 reindex、其余 start） |
| GET | `/api/projects/{projectId}/analysis` | 每个媒体最新一条 run（created_at desc, id desc） |
| GET | `/api/analysis/runs/{runId}` | AnalysisRunRead（含 elapsed_seconds、warnings、detail_available/index_available） |
| GET | `/api/analysis/runs/{runId}/detail` | detail payload 递归剥离 `file,clip_file,file_path,work_dir,detail_path,index_path`；未生成 404「分析详情尚未生成」 |
| GET | `/api/analysis/runs/{runId}/overall` | index payload；未生成 404「分析索引尚未生成」 |
| POST | `/api/analysis/runs/{runId}/reindex` | 202 返回更新后的 run |
| POST | `/api/projects/{projectId}/analysis/search` | 请求校验：query 1–500、top_k 1–50、start_ms/end_ms 非负且 start<end、media_id 属于项目、kinds 字符串数组；响应 `{query,results[]}`；模型未配置/向量失败 502 |

错误响应沿用 P1 的 `{"detail":{"code","message"}}` 结构；前端 `extractErrorMessage` 可正常展示。

## 4. Android 前端

- 新路由 `/projects/:projectId/analysis`（name `project-analysis`），复用 PC 的 `@/api/analysis`、`@/types/analysis`、`@/components/detail/format`。
- 项目页头部/下一步卡片新增「素材分析」「去分析素材」入口；页面顶部阶段标识更新为 P2。
- 分析页行为：进入加载设置提示（缺少视觉/语音/向量时提示缺失项）；加载 run 列表并在有活跃任务时以 2.5 秒串行轮询单条 run（失败保留旧值下次重试）；全部结束后停止轮询并刷新项目/run；监听 `storyforge:resume` 全量刷新（WebView 后台节流不影响前台服务任务）。
- 结果区：选中 run 后加载 overall，并自动加载 detail 以显示摘要段落；展示 overall 标题/一句话/摘要/类型/情绪/关键词/统计；场景列表（时间、摘要、叙事角色、tags、highlight）；「展开详情」按需展示整体分析（跨模态洞察/叙事结构/剪辑建议）、关键瞬间、对白台词、各画面片段的关键帧描述与视觉变化（详情中原始文件路径已由 API 剥离）、声音事件（空时说明本机无 CED）。
- 检索区：输入查询 → `POST /projects/{id}/analysis/search` → 展示 kind 标签、媒体文件名、时间范围（图片显示「整张图片」）、相似度与证据文本；点击结果切换到对应 run 结果。
- 所有按钮状态与 PC 语义对齐：无 run「开始分析」；活跃时禁用「分析中…」；引擎失败/结果未入库「再试一次」(force)；index 失败「重新整理」；已就绪「重新分析」(force, 二次确认)；另有「查看结果」「完整详情」。

## 5. 构建与自动化校验

### 最终 APK
- 路径：`android/dist/StoryForge-Android-Lite-debug.apk`
- 大小：**67,689,383 bytes / 64.55 MiB**
- SHA-256：`527addd7620567c301af7921537477e2dc406d69927810eefa1b799fad333f4a`
- versionCode 4 / versionName `0.2.0-p2.1`；`minSdk 29`、`compileSdk/targetSdk 36`；仅 `arm64-v8a`；debug 签名（v2 通过）
- 原生库：`lib/arm64-v8a/libonnxruntime.so`、`lib/arm64-v8a/libonnxruntime4j_jni.so`
- 资产：`assets/models/silero_vad.onnx`（2,204,103 bytes，STORED 不压缩，SHA-256 与 PC 模型一致 `f6f4407b41e05e277e7f5cfd9b9ae957b1dfe763c6076a934734c0b448e09b31`）；`assets/contracts/` 4 个契约快照；Web 资产包含 `AndroidAnalysisView` chunk
- 清单：`INTERNET`、`FOREGROUND_SERVICE`、`FOREGROUND_SERVICE_DATA_SYNC`、`FOREGROUND_SERVICE_MEDIA_PROCESSING`、`POST_NOTIFICATIONS`；`AnalysisForegroundService` 声明 `foregroundServiceType="dataSync|mediaProcessing"`（运行时 Android 15+ 用 mediaProcessing，Android 14 及以下用 dataSync；由服务直接调用平台 `Service.startForeground(id, notification, type)`，不经 `ServiceCompat` 类型掩码，见 6.1）
- 校验明细：`android/dist/apk-verify.json`（ok=true，errors=[]）

### 已执行的命令与结果
- `scripts/android/build_android.ps1 -Clean -Python <main/backend/.venv python>`：通过（含 `export_contracts.py --check`、前端 `build:android`、Gradle clean assembleDebug、APK 结构/签名校验）
- `vue-tsc --noEmit -p tsconfig.android.json`：通过
- `gradlew :app:testDebugUnitTest`：通过（11 个 JVM 用例）
  - 原有 `CoreContractTest` 5 个
  - 新增 `AnalysisCoreTest` 6 个：`vadAlgorithmMatchesPcStateMachine`（阈值/最短语音/短停顿不切分/过短丢弃/padding）、`jsonLooseParsingAndPointers`（代码围栏/前后文字/JSON Pointer/路径剥离）、`embeddingBlobIsLittleEndian1024Float32`（4096 字节小端/维度校验/签名稳定）、`chunkBuilderAndDocumentsFollowPcContract`（schema、meta、7 类前 6 类块、ref 可解析、key 唯一、文本 sha、round-trip 后仍合法）、`indexFitsBudgetWithDeterministicTrimming`（70 场景/90 句压力样例裁剪到 ≤8191 字节、truncated 标记、落盘含换行 ≤8192、SHA 正确）
  - 闪退回归：`foregroundServiceTypeUsesPlatformKnownTypesPerSdk`（API 29/34 → dataSync=1，API 35/36 → mediaProcessing=0x2000）
- 模拟云端（`scripts/android/mock_cloud.py`，Python 标准库）：本机自测 chat 帧描述、镜头摘要（含合法变化候选）、ASR、聚合 JSON、OpenAI 与 DashScope 原生 embedding 均返回预期结构；真机通过 `adb reverse` 完成全链路调用（见第 6 节）。
- 真机验证：见第 6 节。

## 6. 真机验证结果（已执行）

设备：Xiaomi 23117RK66C，Android 14（API 34），arm64-v8a；本次通过局域网无线调试（`adb connect 10.16.64.39:5555`）连接。测试方式：安装最终 APK 后用 WebView 调试通道（`adb forward tcp:9222`）在页面同源上下文发起真实接口请求并检查 DOM，同时结合 `adb`、`run-as` 拉取数据库与运行目录、`dumpsys` 检查前台服务/通知、模拟云端日志（`%TEMP%\sf_mock_cloud.log`）核对云端调用。

Android 16 复测（修复版 `0.2.0-p2.1`，2026-12-27）：Xiaomi 23117RK66C，HyperOS OS3.0（V816），Android 16（API 36），arm64-v8a，USB 调试（serial `11ada726`）；复测方式与结果见 6.3。

### 6.1 真机发现的启动崩溃与修复（重要）

- 现象：在真机上点击「开始分析」/调用 `POST /api/projects/{pid}/media/{mid}/analysis` 时应用进程立即崩溃（PID 丢失），`adb logcat -b crash` 报：
  `java.lang.RuntimeException: Unable to start service com.storyforge.lite.analysis.AnalysisForegroundService ... android.app.InvalidForegroundServiceTypeException: Starting FGS with type none callerApp=... targetSDK=36 has been prohibited`，栈为 `AnalysisForegroundService.onStartCommand → ServiceCompat$Api34Impl.startForeground → Service.startForeground → IActivityManager.setServiceForeground`。
- 出现设备：先在 Android 14（API 34）真机出现，随后在 Android 16（API 36，HyperOS OS3.0）真机再次出现（`0.2.0-p2` 已有按版本选择类型的分支：API 35+ 传 `FOREGROUND_SERVICE_TYPE_MEDIA_PROCESSING = 0x2000`；对设备内已安装 APK 的 `dexdump` 证实字节码为 `if SDK_INT < 35 → 1 else 8192`）。
- 根因（反汇编设备上已安装 APK 的 `classes.dex` 定位）：`androidx.core:core-ktx:1.15.0` 的 `ServiceCompat.startForeground(Service, int, Notification, int)` 在 API 34+ 调用 `ServiceCompat$Api34Impl.startForeground`，该方法的字节码对既不是 `0` 也不是 `-1 (MANIFEST)` 的类型执行：
  `foregroundServiceType &= FOREGROUND_SERVICE_TYPE_ALLOWED_SINCE_U`，掩码常量 `0x40000FFF`（Android 14 及以前的全部类型 + `SPECIAL_USE`）。
  `MEDIA_PROCESSING = 0x2000`（Android 15 新增）不在掩码内，`0x2000 & 0x40000FFF = 0`，因此平台实际收到 `FOREGROUND_SERVICE_TYPE_NONE`；targetSdk ≥ 34 时系统对 `none` 直接抛 `InvalidForegroundServiceTypeException("Starting FGS with type none ... has been prohibited")`，异常自 `onStartCommand` 抛出并杀掉整个应用进程。
  这也解释了此前 Android 14 的现象：走 `dataSync(1)` 时 `1 & 0x40000FFF = 1` 正常；而 Android 14 早期版本传 `mediaProcessing` 与 Android 16 传 `mediaProcessing` 同样崩溃——并非「系统不认识该类型」，而是被 androidx 掩码清成了 `none`（`AOSP ActiveServices.validateForegroundServiceType` 中 `type == NONE` 分支对 targetSdk 34+ 抛该异常，消息标签为 `none`）。
- 修复（`AnalysisForegroundService.kt`）：
  1. 不再经 `ServiceCompat.startForeground`，改为直接调用平台 API `startForeground(NOTIFICATION_ID, notification, type)`（API 29+ 提供，minSdk 29），保留清单声明 `foregroundServiceType="dataSync|mediaProcessing"` 与两项 `FOREGROUND_SERVICE_DATA_SYNC` / `FOREGROUND_SERVICE_MEDIA_PROCESSING` 权限。
  2. 类型选择抽为纯函数 `foregroundServiceTypeForSdk(sdkInt)`：API 35+ → `FOREGROUND_SERVICE_TYPE_MEDIA_PROCESSING`，API 29–34 → `FOREGROUND_SERVICE_TYPE_DATA_SYNC`。
  3. 启动保护：首选类型抛 `RuntimeException` 时记录 `StoryForgeAnalysis` 警告并回退 `dataSync`；两者都失败仅记日志、不再让异常杀死进程（任务继续由服务承载）。
  4. 新增 JVM 单测 `foregroundServiceTypeUsesPlatformKnownTypesPerSdk` 锁定映射，防止回归。
- 修复后复测：Android 14 真机 `dumpsys activity services` 为 `isForeground=true foregroundId=4201 types=00000001`（dataSync），通知通道 `sf_analysis`/ID 4201/标题「素材分析中」正常；Android 16 真机为 `types=0x00002000`（mediaProcessing），见 6.3。
- 附带发现：崩溃后重启时 `JobReconciler` 正确把遗留 running run 标记为 `PROCESS_INTERRUPTED`（`reconciled_interrupted_runs=1`），说明中断对账链路在真实进程死亡下有效。
- 日志打磨：WebView 取消视频/媒体 Range 请求会产生 `Broken pipe / Connection reset / JobCancellationException`，原先被 `StatusPages` 记为 `E StoryForgeServer` 堆栈；最终版将其识别为客户端断开（`D` 级 `Client disconnected`，返回 499），浏览器继续滚动时不再刷错误堆栈。

### 6.2 已通过的真机用例（模拟云端）

| # | 用例 | 结果与证据 |
|---|---|---|
| 1 | 首启、项目/项目页/项目列表、P2 入口 | 通过。首启 `Storage ready; reconciled_interrupted_runs=0`、`Local server ready ... port=<随机> generation=<变化>`；项目列表显示「已完成 2」与每个项目的分析摘要（brief）；项目页显示「素材分析」「去分析素材」入口；故事墙/项目/设置/分析页均正常渲染（截图核对）。 |
| 2 | 模型配置与连通测试 | 通过。页面同源 PUT `/api/mobile/settings/models` 配置视觉/语音识别/向量均为 `http://127.0.0.1:8089/v1` + 假 Key `sk-test`，`configured_count=3`；三个用途 `/test` 均 ok（视觉 76ms、ASR 30ms、向量 192ms「1024 维向量」），证明 `adb reverse` 下回环明文与 DashScope 原生 embedding 路径可用。 |
| 3 | 视频全链路分析（本地抽帧/VAD + 模拟云端 ASR/视觉/embedding + 入库） | 通过。`demo.mp4`（20s，640×360，MPEG-4 + 22.05kHz AAC 合成英语语音）首次分析 10s 完成：`running/pending/split_tracks/10 → visual/15 → visual/30 → visual/35 → succeeded/indexing/ingest/95 → succeeded/ready/done/100`。日志 `Analysis ready run=run_35fd55355d90 chunks=24`。数据库：`analysis_runs` 1 条 succeeded/ready/done/100 active，duration_ms=20062、has_audio=1；`analysis_documents` 2 条（overall schema 1.0、detail schema 2.0）；`analysis_chunks` 24 块：overall 1、scene 3、utterance 2、moment 1、frame 14、change 3，所有 `length(embedding)=4096`、text_sha256 长度 64；`embedding_cache=24`；`integrity_check=ok`；`projects.status=analyzed`。运行目录：`analysis_detail.json` 20,672B、`search_index.json` 2,421B（≤8192）、`frames/` 14 张 JPEG、`frames_model/`、`clips/speech/uttr_0001.wav` 与 `uttr_0002.wav`、`media/audio.wav`。detail：`meta.models={visual:mock-vision,vad:silero-vad-onnx,asr:mock-asr,aggregation:mock-vision}`，VAD 检出 2 个语音段（1152–3904ms、4736–9536ms）并成功 ASR；3 场景、3 变化、1 关键瞬间、timeline 4 类 9 条；index stats 正确、truncated 全 false。模拟云端日志：帧描述批量 vision 4 次、镜头摘要 3 次、聚合 1 次、ASR 2 次、embedding 3 批（2941/2267/1496B，共 24 块），与数量吻合。 |
| 4 | 分析页 UI、详情、检索 | 通过。页面渲染状态徽标「分析完成/100%/9 秒」、摘要（后台自动加载 detail 得到完整摘要段落）、类型/情绪/关键词标签、统计（场景 3/对白 2/关键瞬间 1/声音事件 0）、3 个场景卡片；点击「展开详情」后出现「整体分析/关键瞬间（1）/对白与台词（2）/画面片段与关键帧描述（3）」并包含台词、变化与帧描述文本；DOM 模拟输入「海边」点击搜索得到 8 条结果（首条画面 00:09，含相似度与证据文本）。API 层：`POST /analysis/search` query=海边 top_k=5 返回 5 条、5 种 kind（frame/moment/scene/utterance/change，分数 0.0539…-0.0062、4 位小数），query=厨房 top_k=3 kinds=[utterance,scene] 仅返回 2 类 3 条，空 query 返回 422 VALIDATION_ERROR；`GET /analysis/runs/{id}/detail` 200 且递归剥离 `file`/`work_dir` 等路径字段；`/overall` 200 字段与 PC 一致；`GET /api/projects/{id}` 返回含 brief 的 `analysis`。 |
| 5 | 跨项目复用 | 通过。第二项目上传同一 `demo.mp4` 后开始分析：0.4s 完成（`succeeded/ready/done/100`），`reused_from_run_id=run_602109cad648`，消息「已复用相同视频的分析结果」；模拟云端日志无新增视觉/ASR 调用（仅 1 次 embedding 小批次用于缓存未命中的文本）。项目状态 analyzed、brief 正常。 |
| 6 | 图片分析 | 通过。`photo.png` 上传（file_type=image）分析 0.7s 完成：detail schema 2.0，`meta.media_type=image, processing_mode=image_analysis, duration_ms=null, has_audio=false, models={vision}`，overall 解析成功（标题「模拟图片：彩色测试图」、摘要、类型、情绪、关键词、主体/地点），scenes/key_moments/台账为空；index `media_type=image`、stats 全 0；最终包冒烟图片分析 0.46s、日志 `Analysis ready ... chunks=1`（仅 overall 块）。 |
| 7 | 索引失败与重新整理 | 通过。临时把向量 base_url 改为不可达 `http://127.0.0.1:8099/v1` 并使用全新模型名强制缓存未命中后重新分析图片：`engine_status=succeeded, index_status=failed, stage=ingest_failed, message=索引失败，可重试, error=索引失败：模型服务网络请求失败：Failed to connect to /127.0.0.1:8099`，`detail_available=false`；恢复配置后 `POST /analysis/runs/{id}/reindex` 返回 202，轮询至 `index_status=ready, engine_status=succeeded, stage=done, progress=100, message=索引重建完成`，无重新调用视觉/ASR。 |
| 8 | 无 Key 失败提示 | 通过。清空视觉 Key 后分析图片：0s 快速失败，`error=未配置「视觉」模型：请到「设置 → 模型服务」填写 API Key 后重试`；恢复后再清空语音识别 Key 分析视频：`error=未配置「语音识别」模型：请到「设置 → 模型服务」填写 API Key 后重试`；两次均为 engine failed/index failed/stage failed，不崩溃。 |
| 9 | 前台服务与通知（Android 14） | 通过。运行中 `dumpsys activity services`：`ServiceRecord{... com.storyforge.lite/.analysis.AnalysisForegroundService}`、`isForeground=true foregroundId=4201 types=00000001`（dataSync）；`dumpsys notification` 存在 pkg=com.storyforge.lite id=4201 通知，通道 `sf_analysis`（素材分析），title「素材分析中」，点击回到 MainActivity。分析结束服务自动停止。 |
| 10 | 切后台继续运行 | 通过。使用 `SF_MOCK_DELAY=3` 启慢速模拟云端后启动分析，t+3s 状态 `running/split_tracks/10` 且服务前台；按 HOME 退后台 8 秒：进程仍存活（同一 PID），`AnalysisForegroundService isForeground=true`；回到前台后轮询状态为 `running/visual/45`（后台期间从 10% 推进到 45%），页面经 `storyforge:resume` 刷新。另一次 `SF_MOCK_DELAY=1.5` 测试中任务在后台期间完成，回前台查询为 `succeeded/ready/done/100`。 |
| 11 | 运行中强停 → 中断对账 → 重试 | 通过。慢速分析运行到 visual 45% 时 `adb shell am force-stop com.storyforge.lite`；重新打开：日志 `Storage ready; reconciled_interrupted_runs=1`、本地服务端口变更（41779/new generation）；API 查询旧 run：`engine_status=failed, index_status=failed, stage=failed, progress=45, message=应用进程曾被终止，分析任务已标记为中断, error=PROCESS_INTERRUPTED, is_active=false`；项目状态回到 `analyzed`（保留此前已就绪的 active 结果）；诊断页 `interrupted_runs_reconciled=1`；分析页显示「分析失败」、进度 45%、可读中断提示与「再试一次」。在 UI 点击「再试一次」（确认框）后新 run 11s 完成 `succeeded/ready/done/100`，证明重试恢复。 |
| 12 | 最终 APK 冒烟与日志 | 通过。重新安装最终 APK 后完整视频分析 8s 完成（`Analysis ready run=run_40f7d2f5a6b7 chunks=22`）、图片分析 0.46s（`chunks=1`）；浏览项目列表/项目页产生客户端主动断开的媒体请求时，日志仅为 `D StoryForgeServer: Client disconnected path=.../content`，`E StoryForgeServer` 为 0 条，`AndroidRuntime` 无 FATAL。 |

### 6.3 Android 16 真机复测（修复版 `0.2.0-p2.1`）

- 设备：Xiaomi 23117RK66C，HyperOS OS3.0（V816），Android 16（API 36），arm64-v8a，USB 调试（serial `11ada726`）。`adb install -r` 覆盖安装（保留设备已有项目与真实模型配置）；安装后 `adb pull` 设备内 base.apk 核对 SHA-256 与交付 APK 一致（`527addd7620567c301af7921537477e2dc406d69927810eefa1b799fad333f4a`）。
- 复现（修复前 `0.2.0-p2`）：`POST /api/projects/project_998d67a6c428/media/media_4fcc2d47a6c4/analysis` 返回 202 后进程（PID 20396）立即崩溃；`adb logcat -b crash` 为 `InvalidForegroundServiceTypeException: Starting FGS with type none ... targetSDK=36 has been prohibited`；系统日志先记录 `Background started FGS: Allowed ... uidState: TOP ... startForegroundCount:0`，随后进程 `has died`。
- 修复后复测：临时用页面同源 `PUT /api/mobile/settings/models` 将视觉/ASR/embedding 指向模拟云端（`http://127.0.0.1:8089/v1`，假 Key `sk-test`；`SF_MOCK_DELAY=2` 与 `adb reverse tcp:8089 tcp:8089`），对测试项目 `project_998d67a6c428`（`photo.png`）执行：
  - `POST .../analysis` → 202，进程 PID 保持 `24842` 不变（未崩溃）。
  - 运行中 `dumpsys activity services com.storyforge.lite`：`AnalysisForegroundService ... isForeground=true foregroundId=4201 types=0x00002000 foregroundNoti=Notification(channel=sf_analysis ... flags=ONGOING_EVENT|ONLY_ALERT_ONCE|FOREGROUND_SERVICE ...)`——`mediaProcessing` 类型被 Android 16 系统正确接受。
  - 轮询 `GET /api/analysis/runs/run_ccbb3acc9550`：`engine_status=succeeded, index_status=ready, stage=done, progress=100, elapsed_seconds=4, detail_available=true, index_available=true`；应用日志 `I StoryForgeAnalysis: Analysis ready run=run_ccbb3acc9550 chunks=1 reused=false`；完成后 `dumpsys activity services` 无残留前台服务。
  - `adb logcat -b crash` 为空，`AndroidRuntime` 无 FATAL / `InvalidForegroundServiceTypeException`。
- 数据保护与清理：测试前用 `run-as` 备份 `files/storyforge/model_settings.enc`，测试后恢复并删除备份；恢复后设置快照 `configured_count=6`，6 个用途的掩码与原快照一致（导演/剪辑/视觉 `sk-w••••ciyQ`、向量 `sk-w••••Uhqu`、ASR/TTS `sk-c••••s1q9`）；用户项目 `project_ac040235aa4d`（「gqq口播」，1 个视频素材）完好；临时项目已 `DELETE /api/projects/project_998d67a6c428`（204），项目列表只剩用户项目。模拟 embedding 在 `embedding_cache` 留下的缓存行按模型名/签名区分，不会命中真实模型。已移除 `adb forward tcp:9222` 与 `adb reverse tcp:8089`，停止模拟云端并 `am force-stop`（未对用户数据执行 `pm clear`）。

### 6.4 真机测试环境清理

- 已执行 `adb shell pm clear com.storyforge.lite`（清除测试项目/设置/假 Key/分析产物），设备保留最终 APK 为干净首启状态；已移除 `adb reverse tcp:8089`、`adb forward tcp:9222` 并断开本次无线调试连接（`adb disconnect 10.16.64.39:5555`）。模拟云端后台任务已停止；`%TEMP%\sf_mock_cloud.log` 与拉取的测试 DB 留在 PC 临时目录，未写入仓库。

### 6.5 尚未执行 / 需补测项

- **真实 Key 云端验证**：本次真机全部使用模拟云端（无真实付费 Key 可用），未验证真实视觉/ASR/embedding 服务返回质量与真实网络/TLS 情况；建议按 `phase2-acceptance.md` H 节用真实 Key 跑一次。
- **长时后台**：已测 8 秒后台 + 后台期间完成，未测 5 分钟长时后台/锁屏。
- **Android 16 视频全链路**：Android 16 真机本次只复测了图片分析 + `mediaProcessing` 前台服务与通知，未重跑视频全链路（VAD ONNX、MediaCodec 抽帧/场景切分、ASR 等视频路径已在 Android 14 验证，本次修复未改动这些模块）。
- **`am kill` 后台回收**：已用 `am force-stop` 验证真实进程死亡与对账；未单独执行 `am kill`（行为路径相同，但系统回收时机不同）。
- **配置变更（旋转）**：P2 未回归，仍保留在 P1 待测项。
- **一键分析 / start-all 的 UI 路径**：本次真机通过 API/单项按钮验证了 start 与 retry，未在真机点击「一键分析」批量入口（逻辑与 PC 对齐并已在本机代码审查/Lint 编译覆盖）。
- **Photo Picker 选图确认→上传完整 UI 路径**：仍为 P1 遗留项（本次媒体通过页面同源 multipart 上传验证，上传接口本身正常）。
- 端口/代数变化、Keystore 加密、模拟云端网络等均与 P1 已验证机制一致，本次未重复逐项截图。

## 7. 已知限制 / 与 PC 的差异（有意轻量化）

- **无 CED/SED**：未引入 165MB 无许可证的 CED；`dimensions.audio.events` 始终为空、`audio.status="ok"`（有音轨且解码成功时），不输出 `sed_failed/audio_refine_failed/audio_clip_failed` 告警；chunk 构建器仍支持 `audio_event` 类型但本阶段不会产生该块。
- **场景切分简化**：用 1 秒采样的灰度帧差自适应峰值（阈值 ≥ max(12, 窗口均值+3σ)）+ 最小 4s/最大 30s/目标 20s 均分与 ±3s 吸附替代 PySceneDetect AdaptiveDetector；未实现黑屏/纯色/失焦/冻结排除（`excluded_ranges=[]`，除完全抽帧失败外段状态为 ok）。变化信号仅来自 `diff_peak`（无 scene_cut 信号）。真机重复分析同一视频时，切点可能因平台 `getScaledFrameAtTime(OPTION_CLOSEST)` 取帧的微小差异在 ±1 秒内浮动（例如 6000ms vs 7000ms），进而使语义块数量/文本略有变化并造成部分 embedding 缓存未命中；结果仍为确定性的合法契约，不影响检索与复用（复用按内容 SHA-256 + 签名，且仅在已激活 run 间生效）。
- **前台服务类型**：Android 15+ 使用 `mediaProcessing`，Android 14 及以下使用 `dataSync`；服务直接调用平台 `Service.startForeground(id, notification, type)` 以避开 `androidx.core:core-ktx:1.15.0` 的 `ServiceCompat` 在 API 34+ 对类型的掩码（`0x40000FFF`，会把 `mediaProcessing` 清成 `none` 而崩溃，见 6.1），首选类型被 ROM 拒绝时回退 `dataSync` 且不再崩溃进程；清单声明 `dataSync|mediaProcessing` 与两项权限。已在 Android 14（dataSync，types=00000001）与 Android 16（mediaProcessing，types=0x00002000）真机验证。
- **抽帧实现**：`MediaMetadataRetriever`（平台 MediaCodec 解码）；证据帧质量 88 JPEG，模型帧 960px/q77；未做近重复帧过滤（`near_duplicate_of=null`）；长视频 1fps 扫描可能较慢（串行扫描，段级抽帧互斥，段摘要/帧描述 2 并发网络请求）。
- **镜头摘要兜底**：模型返回非法 JSON 或校验失败时修复一次，仍失败则用帧描述拼接摘要 + `visual_summary_fallback` 告警（PC 会直接判 run 失败）；聚合失败仍按 PC 走 fallback + partial。
- **缓存**：只持久化 `embedding_cache`；帧描述/镜头摘要/聚合/ASR 缓存不落盘（每次运行目录独立，重跑会重新调用云端；与 PC 的 run 级缓存收益相同但少了跨 run 复用；embedding 仍命中 SQLite 缓存）。
- **并发**：分析任务串行（一次 1 个 run，其余排队），不适合同时分析多个长视频；PC 可配多并发。
- **云端参数**：请求体按 PC 适配器形状实现；未读取每个用途的 `params.timeout_seconds`（固定连接 15s/读 180s）、`temperature` 等默认值写死为 PC 目录默认（视觉 0.0、聚合 0.2、max_tokens 4096 等）；`max_retries` 读取设置 params（默认 2，范围 1–4）；DashScope 发送 `enable_thinking:false`。
- **Embedding 批大小**：DashScope 原生 10 / OpenAI 16（PC 网关上限约 10/128）；未实现超长文本按 token 截断（PC 按 8192×4 字符截断），正常语义块≤2000 字符不受影响。
- **图片**：上传前统一重编码为 JPEG（≤1920px，q85）；HEIC 依赖设备 BitmapFactory 支持；SVG 明确拒绝。
- **检索**：项目全部激活 chunks 一次载入内存做 float32 点积（未做 PC 的大项目流式分批阈值）；分数四舍五入到 4 位用 half-up（Python `round` 为银行家舍入，极端 .xxxx5 可能有 1e-4 差异）。
- **前台服务**：Android 15+ 的 mediaProcessing（以及 Android 14 的 dataSync）FGS 有约 6 小时上限；若用户拒绝通知权限，任务仍运行但通知不显示在通知栏（任务管理器可见）；不提供取消运行中任务的入口（可等完成或强停应用后对账为中断并用新一次运行重试）。
- **帧图片**：P2 未提供按 frame 文件读取的 HTTP 端点（前端展示帧文字描述）；如 P3/P4 需要关键帧缩略图再补。
- **P1 延期项仍在**：相册 Picker 选图确认路径、长时切后台、`am kill`、旋转、真实 Key 云端测试（见 phase1-acceptance.md）。
- 体积仍按约定推迟到 P4 统一处理（当前 64.55 MiB，含 ONNX Runtime + Element Plus + 故事墙资源）。

## 8. 改动文件

- Kotlin（新增，`android/app/src/main/java/com/storyforge/lite/`）：
  - `analysis/AnalysisModels.kt`、`AnalysisConfig.kt`、`AnalysisJson.kt`、`CloudModelClient.kt`
  - `analysis/MediaProbe.kt`、`AudioDecoder.kt`、`VadEngine.kt`、`VideoSampler.kt`
  - `analysis/VisualAnalyzer.kt`、`SpeechAnalyzer.kt`、`Aggregator.kt`
  - `analysis/AnalysisDocuments.kt`、`AnalysisValidation.kt`、`ChunkBuilder.kt`、`EmbeddingService.kt`、`RetrievalService.kt`
  - `analysis/AnalysisManager.kt`、`AnalysisForegroundService.kt`
  - `data/AnalysisRepository.kt`
- Kotlin（修改）：`StoryForgeApp.kt`（容器装配）、`MainActivity.kt`（通知权限一次性申请）、`data/JobReconciler.kt`（index_status/stage 与项目状态回退）、`core/Support.kt`（`Ids.run()`）、`settings/ModelSettingsStore.kt`（`getParams`）、`server/LocalServer.kt`（分析路由、项目 brief、health）、`AndroidManifest.xml`（权限与服务）、`app/build.gradle.kts`（versionCode 4 / 0.2.0-p2.1，前台服务改为直接调用平台 startForeground 并支持 dataSync 回退）
- 资产：`android/app/src/main/assets/models/silero_vad.onnx`
- 测试：`android/app/src/test/java/com/storyforge/lite/AnalysisCoreTest.kt`
- 前端（新增/修改）：`frontend/android/views/AndroidAnalysisView.vue`（新增）；`frontend/android/router/index.ts`、`frontend/android/App.vue`、`frontend/android/views/AndroidProjectView.vue`（修改）
- 脚本：`scripts/android/mock_cloud.py`（新增，设备验收用模拟云端，仅标准库）
- 文档：`docs/android-lite/phase2-report.md`、`phase2-acceptance.md`（新增）；`docs/android-lite/README.md`（状态更新）
- 测试素材（本地忽略目录，非交付物）：`android/dist/p2-test/{demo.mp4,photo.png,speech.wav}`

## 9. 下一步

1. **P2 核心真机验收已通过（模拟云端 + Android 14 真机 + Android 16 修复复测）**，最终 APK 为 `527addd7620567c301af7921537477e2dc406d69927810eefa1b799fad333f4a`；设备已清理为干净首启状态。
2. 建议补测（不阻塞进入 P3，可按 `phase2-acceptance.md`）：
   - 真实 Key 的视觉/ASR/embedding 云端验证（H 节）；
   - Android 16 视频全链路、5 分钟长时后台/锁屏、`am kill` 后台回收、旋转、一键分析/start-all 的 UI 路径；
   - P1 遗留：Photo Picker 选图确认→上传完整 UI 路径、真实 Key 云端测试。
3. 补测如发现兼容性问题先在 P2 修复；否则进入 P3（导演/剪辑 Agent 精简循环 + 时间线），完成后汇报再进 P4。
