# P16 录音/TTS 报告（真机验收通过）

日期：2026-12-29  
分支：`android-lite`（独立 worktree `E:\Project\claude\Storyforge\Storyforge-android-lite`，基线提交 `35aecf1` P15；P13 转场 v2 按约定跳过；`main` 未改动，未 push）  
状态：**录音（原生 AudioRecord + 前台服务）、TTS 配音（MiMo 云端）、落轨/校验/前端面板实现、单元测试、前端类型检查、PC 契约校验、干净构建与 Android 16 真机验收全部完成**（清单见 `phase16-acceptance.md`）。版本：`0.16.0-p16` / versionCode 17。

## 1. 范围（路线图 P16）

- 麦克风录音：开始/停止、试听、命名、保存为项目音频资产并插入音频轨；48000Hz / 16-bit PCM / 单声道 WAV（与 PC `RecordingService` 校验契约一致）。不含 PC 的跟播录音、暂停/继续、延迟校准、监听静音。
- TTS 配音：9 个内置音色 + 可选风格，复用已有云端 `tts` 用途（MiMo `mimo-v2.5-tts`，与 PC 同一协议/音色列表），生成 WAV 音频资产并落到播放头或所选文字起点；按确认不加入系统 TTS 兜底。
- 落轨：不扩展 `EditingDocument 1.7`，只写标准 `assets` 与 audio clip；`add_audio` 自动选择不重叠音频轨，全部冲突时新建 A2/A3 音频轨（复用 P15 多音频轨混音）；可撤销/重做、受 Agent 锁与导出锁约束。

## 2. 实现内容

### 2.1 纯函数与后端音频/TTS

- 新增 `editing/AudioStudioSupport.kt`（纯 JVM）：严格 RIFF/WAVE PCM 解析（支持任意 chunk 顺序/跳过未知 chunk），录音校验 48kHz / 16-bit / 1–2 声道 / ≤600000ms / ≤100MB；TTS 接受任意合法 PCM WAV；录音文件名清理与默认名 `录音-YYYYMMDD-HHMMSS`；TTS 文本/音色/风格校验（2000/64/500 字符）与 `配音-<片段>.wav` 命名；MiMo TTS 请求体与响应 base64 音频解析。
- 新增 `editing/AudioStudioService.kt`：录音临时文件校验 → 写入 `assets/audio`（重名 `-2/-3`、原子写、sha256）→ `media_files` 入库 → 以 WAV 头时长登记文档资产；TTS 走 `CloudModelClient.synthesizeTts`，错误映射 422/503/502，写文件/入库/登记失败时回滚文件与 DB 行；保存成功删除临时录音。
- `analysis/CloudModelClient.kt`：新增 `synthesizeTts(text, voice?, style?)`，`POST {base_url}/chat/completions` + `api-key`，messages 为可选风格 user + assistant 文本，`audio:{format:"wav", voice}`，解析 `choices[0].message.audio.data`，沿用重试/sanitize，Key 不落日志。
- `settings/ModelProbeClient.kt`：移除「轻量版暂不包含 TTS」占位，新增 TTS 探针（合成「你好」并校验返回 RIFF/WAVE）。
- `data/ProjectRepository.kt`：新增 `addGeneratedMedia`（插入 `media_files`，仅更新项目 `updated_at`，不改项目状态）。
- `server/LocalServer.kt`：新增 `POST /api/projects/{pid}/editing/recordings`（201）、`POST /api/projects/{pid}/editing/tts`（201）、`GET /api/mobile/recordings/{id}/file`（试听，`Cache-Control: no-store`、`audio/wav`）；错误码含 `RECORDING_ID_INVALID`(422)、`RECORDING_NOT_FOUND`(404)、`RECORDING_FORMAT_UNSUPPORTED`(415)、`RECORDING_TOO_LARGE`(413)、`TTS_VALIDATION_FAILED`(422)、`TTS_NOT_CONFIGURED`(503)、`TTS_FAILED`(502)、`EDITING_LOCKED_AGENT_RUNNING`(409)。

### 2.2 编辑内核与工作台

- `EditingSupport.kt` / `EditingDocumentStore.kt`：`assetSyncInfo(projectId, durationOverrides)` 支持登记时写入 WAV 时长；已有音频资产在没有分析运行时保留 `source.probe.duration_ms` / `analysis.duration_ms`，不被后续同步清空；新增 `saveCommitted`；无分析运行的生成音频可直接参与 `add_audio`/裁剪/导出。
- `TimelineEditor.kt`：新增 `addAudioToFreeTrack`，按顺序选择未锁定且区间无重叠的音频轨（忽略 `enabled=false` 条目，muted/hidden 仍可作为目标），无可用轨时新建音频轨；时长默认资产时长并截断到资产上限。
- `EditingWorkbenchService.kt`：新增 `ensureEditable`、`registerGeneratedAudioAsset`（写入当前草稿或正式文档，不单独记历史）与 op `add_audio`（`asset_id`、`start_ms/timeline_start_ms`、可选 `duration_ms`；非音频资产/负起点拒绝；一次 op 一条撤销历史）。

### 2.3 原生录音与权限

- `AndroidManifest.xml`：新增 `RECORD_AUDIO`、`FOREGROUND_SERVICE_MICROPHONE`，注册 `.audio.RecordingService`（`exported=false`、`foregroundServiceType="microphone"`）。
- 新增 `audio/RecordingController.kt`：进程级控制器（`AppContainer` 持有）；`AudioRecord(VOICE_RECOGNITION，失败回退 MIC)` 48000Hz 单声道 16-bit PCM；直接写 WAV 44 字节头并在停止时回填大小；临时文件 `<filesDir>/storyforge/tmp/recordings/rec_<12hex>.wav`；20ms 读取、实时 level 与约 50ms 峰值条（最多 160 条）；600000ms / 100MB 自动停止并保留已录内容；`AudioManager.AudioRecordingCallback` 中断（客户端被静音/录音配置变化）时安全停止并保留已录内容（零数据则报错清理）；取消/失败/孤儿临时文件清理。
- 新增 `audio/RecordingService.kt`：前台服务（通知渠道「录音」、通知「正在录音」+ 停止动作、麦克风类型直接调用平台 `startForeground(id, notification, FOREGROUND_SERVICE_TYPE_MICROPHONE)`）；`startForeground` 后才开始采集，停止/错误时退出前台并释放麦克风。
- `MainActivity.kt`：`ActivityResultContracts.RequestPermission(RECORD_AUDIO)`；权限快照用 live 检查 + SharedPreferences `recording_perm_asked` 区分首次申请与永久拒绝；`SFNative` 新增 `startRecording()`、`stopRecording()`、`cancelRecording(recordingId)`、`getRecordingState()`、`openAppSettings()`；`onResume` 刷新权限并派发 `storyforge:resume`；拒绝/永久拒绝落为 `permission_denied` 状态并保留原因。
- `StoryForgePaths.kt`：新增 `recordingsTmpDir`（`filesDir/storyforge/tmp/recordings`）。
- `StoryForgeApp.kt`：`AppContainer` 装配 `AudioStudioService` 与 `RecordingController`。

### 2.4 前端工作台

- 新增 `frontend/android/audioStudio.ts`：录音保存、TTS 合成、试听 URL 与保留 HTTP 状态的 `AudioStudioApiError`。
- `frontend/android/views/AndroidEditorView.vue`：
  - 无选中工具栏新增「录音」「配音」；选中文字工具条新增「配音」并按文字内容与 `timeline_start_ms` 预填；均受 `canEditNow`/锁定保护。
  - 录音面板：权限说明、字段/电平/48 根波形柱与计时、开始/停止/重录/取消/关闭清理、试听 `<audio>`（`/api/mobile/recordings/{id}/file`）、名称校验（默认 `录音-YYYYMMDD-HHMMSS`）、保存后 `add_audio` 落轨并选中新片段；拒绝态显示提示、「去设置」「重新授权」（仅可再询问时）与降级说明「无法录音时仍可使用「配音」或添加已有音频素材」；监听 `storyforge:resume` 在从系统设置/后台返回时刷新录音状态；保存中禁止关闭以避免删掉临时录音。
  - 配音面板：文本（≤2000）、9 音色（默认 `mimo_default`：默认/冰糖/茉莉/苏打/白桦/Mia/Chloe/Milo/Dean）、风格（≤500）；生成后 `add_audio` 落轨；503/未配置显示「去设置」跳转设置页；关闭使迟到请求失效。
- `frontend/android/views/AndroidSettingsView.vue`：TTS 说明更新为工作台配音（MiMo mimo-v2.5-tts、9 音色、可选风格、需 MiMo API Key），解除 TTS 测试按钮禁用。
- `App.vue` 阶段徽标 P16；`AndroidProjectView.vue` 简介更新；`build.gradle.kts` 版本 `0.16.0-p16` / 17。

### 2.5 验收辅助

- `scripts/android/mock_cloud.py`：检测 `audio` 对象/TTS 模型后返回 MiMo 形状响应，内置确定性 48kHz/16-bit 单声道 440Hz 1.0s WAV（`SF_MOCK_TTS_SECONDS` 可调），缓存并 base64 返回；原有 chat/asr/embedding 行为不变。

### 2.6 集成修复与语义说明

- 集成时修复 `EditingSupport` 音频 probe 合并处 Kotlin 可空类型编译错误；修正 `WorkbenchEditingTest` 中按首条音频轨统计条目数的错误断言（改为跨全部音频轨统计）。
- 空 PCM WAV 在 Android 侧返回 415 `RECORDING_FORMAT_UNSUPPORTED`（「WAV 音频数据为空」）；PC `RecordingService` 对空帧返回 422，差异仅错误码语义，不影响合法录音/资产/契约。
- 真机验收未发现新的产品缺陷；`去设置`按钮显示与权限返回刷新逻辑已实现并（返回后状态刷新）在 UI 中观察到权限恢复后回到 idle 状态；按钮实际跳转系统设置页未单独点击验证（见第 5 节）。

## 3. 单元测试、类型检查、契约与构建

- `:app:testDebugUnitTest`：**156/156 通过**（既有 135 + 新增 21：`AudioStudioSupportTest` 15、`WorkbenchEditingTest` 6），无失败/错误/跳过。
  - `AudioStudioSupportTest`：录音 WAV 48k/16bit 单双声道接受、错误采样率/位深/声道拒绝、非 RIFF/非 PCM/截断/空拒绝、>10 分钟拒绝、大小上限；未知 chunk 与乱序 chunk；TTS 接受任意 PCM 采样率；录音命名清理/默认名/长度上限；TTS 校验/片段命名；MiMo payload 形状；响应 base64 解码与异常载荷；RIFF 头判断。
  - `WorkbenchEditingTest` 追加：`addAudio` 免费轨与溢出 A2、跳过锁定轨/截断时长/非法输入、未知资产时长、撤销重做恢复轨道与片段、`syncDocument` 在分析缺失时保留音频时长、生成音频资产带时长可 `add_audio`。
- `npx vue-tsc --noEmit -p tsconfig.android.json`：exit 0；`npm run type-check`（主站）：exit 0。
- PC Pydantic 校验（`scripts/android/validate_editing_document.py`）：真机最终草稿 `draft_final.json` 返回 `ok:true, schema_version:"1.7", assets:4, sequences:1, tracks:4, items:5, clip_items:4, text_items:1`。
- 干净构建（`scripts/android/build_android.ps1 -Clean -Python main/backend/.venv/Scripts/python.exe`）通过：
  - `android/dist/StoryForge-Android-Lite-debug.apk`：**54,140,617 bytes / 51.63 MiB**，SHA-256 `b102ba8e296aa0f6279ca0747788833620b8712625fa7a6e5e2d5262773f7214`，versionName `0.16.0-p16` / versionCode 17，`verify_apk.py ok:true`（arm64-v8a、dex 1、契约资产 4 项、debug 签名、无禁用库/密钥）。
  - 已安装真机（Android 16 / API 36，设备 11ada726，Xiaomi 23117RK66C）。

## 4. 真机验收结果

### 4.1 环境与测试工程

- 本机 `adb reverse tcp:8089 tcp:8089` + `scripts/android/mock_cloud.py` 提供模拟 MiMo TTS（返回 96,044 B / 1.0s / 48kHz / 16-bit / 单声道 / 440Hz 正弦，幅度约 0.3）；WebView 通过 `adb forward tcp:9222` + CDP 驱动真实 DOM 与同源 API；TTS 配置临时设为 `http://127.0.0.1:8089/v1`、`mimo-v2.5-tts`、mock Key（验收后恢复原加密配置，SHA-256 前缀 `e587a50f3f81`）。
- 测试工程 A（`project_bd874c38af4c`，已删除）：上传 6s 640×360 15fps test.mp4（并覆盖为带 bt709/tv 标签版本），直接写入 `editing/project.json` 建立 V1 视频片段（源 0–6000ms，asset probe/analysis duration 6000）与 A1 空音频轨；之后所有录音/TTS/落轨/导出均走真实本地服务 API、原生桥与 UI。
- 测试工程 B（`project_b6ea7a919a11`，已删除）：接口校验矩阵、临时 WAV 试听/保存/错误码、TTS 校验/错误码、`add_audio` 落轨/撤销重做与时长持久化。

### 4.2 设置、接口与契约（最终 APK）

- 设置页 TTS 连接测试 API 返回 `ok:true, supported:true, message:"连接成功 · mimo-v2.5-tts", latency_ms:90`；设置页 TTS 行可编辑且「测试连接」按钮不再禁用。
- 29 项接口校验中 27 项按预期通过、2 项为验收脚本预期差异/工具限制：
  - 试听临时录音：`GET /api/mobile/recordings/{id}/file` 200、`audio/wav`、`no-store`、192,044 B、RIFF 头；保存后 404。
  - 录音保存：201，`duration_ms=2000, sample_rate=48000, channels=1`；非法文件名字符清理为 `______.wav`；同名第二次生成 `______-2.wav`；临时文件保存后删除。
  - 非法输入：缺/非法录音编号 422、临时文件不存在 404、44.1kHz 415、8-bit 415、空 PCM 415（脚本原期望 422，实际为严格格式错误 415）；超 100MB 413 因设备缺少 `truncate`/稀疏文件工具未在真机构造（单测 `ensureRecordingSize` 与解析层上限已覆盖，端点 413 待补测）。
  - TTS：空文本/2001 字/音色 65 字/风格 501 字均 422 `TTS_VALIDATION_FAILED`；清空 Key 后 503 `TTS_NOT_CONFIGURED`；指向不可用端口 502 `TTS_FAILED`；有效请求 201（`voice=冰糖, style=温柔, duration_ms=1000, model=mimo-v2.5-tts, 配音-P16 配音测试：你好世界.wav`）。
  - `add_audio`：首次落 A1 200；同区间重叠新建 A2 200；紧邻区间复用 A1 200；非音频（视频）资产 422 `EDITING_OP_INVALID`；负起点 422；撤销移除末片段；重做恢复。
  - 正式文档音频资产 probe/analysis 时长持久化（2000/1000/1000ms），重新加载工作台草稿正常。
- 最终真机草稿经 PC Pydantic 校验 `ok:true`（见第 3 节）。

### 4.3 配音 UI（最终 APK）

- 无选中点「配音」打开面板：9 个音色 chips + 风格输入；填文本「P16真机配音测试」、选「冰糖」、风格「温柔」→ 生成后关闭面板、提示「配音已插入音频轨（1.0 秒）」，资产 `配音-P16真机配音测试.wav`（1000ms）落到 A1（0–1000ms），创建草稿。
- 通过 UI 新增文字「真机文字配音」（2500–4000ms）后选中文字点「配音」：文本预填「真机文字配音」，提示插入位置为文字起点 00:02；生成后资产 `配音-真机文字配音.wav` 落到 A1 2500–3500ms（紧邻空闲区间）。
- TTS 未配置 UI：清空 Key 后点「生成配音并插入」显示「未配置『语音合成』模型：请到「设置 → 模型服务」填写 API Key 后重试」与「去设置」按钮；点击跳转 `#/settings`（标题「设置 · StoryForge 轻剪」）；验收后恢复 mock 配置。

### 4.4 权限与降级（最终 APK）

- 重置权限（`pm revoke RECORD_AUDIO` + 清除 user-set/user-fixed + 清理偏好）后点「开始录音」：系统弹出 `GrantPermissionsActivity`「允许“StoryForge 轻剪”使用麦克风进行录音？」含「仅在使用中允许 / 本次使用允许 / 拒绝」，桥接状态为 `requesting_permission`，面板显示「等待麦克风授权」。
- 首次点「拒绝」：状态 `permission_denied`、`permission=denied, can_ask_again=true`，面板显示「未授予麦克风权限，无法录音」+「去设置」「重新授权」+ 降级说明「无法录音时仍可使用「配音」或添加已有音频素材」；偏好写入 `recording_perm_asked=true`。
- 点「重新授权」再次弹窗（按钮变为「拒绝且不再询问」），再点拒绝：`permission=permanently_denied, can_ask_again=false`，面板仅显示「去设置」+ 永久拒绝说明 + 降级说明；系统权限标记 `USER_SET|USER_FIXED`。
- 权限恢复后返回工作台/录音面板：控制器 `updatePermission` 将 `permission_denied` 复位为 `idle`，面板恢复「开始录音」（观察到 `permission=granted`、面板显示准备录音）；`去设置`按钮的跳转目标未直接点击验证（待补测）。

### 4.5 真实麦克风录音与后台（最终 APK）

- 授权后点「开始录音」：状态 `recording`，`recording_id=rec_8baa21873a64`，40ms 时已写入 3,884 B；2.2s 后 `elapsed_ms=2280`、`level=0.00058`、峰值数组非空、`size_bytes=218,924`；`dumpsys activity services` 显示 `RecordingService` 且 `isForeground=true`。
- 录音中按 Home 切后台 2s：状态仍为 `recording`，`elapsed_ms` 由 2280 增至 4660、`size_bytes` 增至 447,404；回到前台后 5860ms。
- 点「停止录音」：状态 `stopped`，`duration_ms=elapsed_ms=5920`，`size_bytes=568,364`；面板显示录音完成、`<audio src="/api/mobile/recordings/rec_8baa21873a64/file">`，默认名称 `录音-20261229-150728`；试听接口 200 / RIFF / 48,000Hz / 1ch / 16-bit / 568,364 B。
- 改名「真机录音测试」保存：提示「录音已插入音频轨（5.9 秒）」；因 A1 已有 TTS（0–1000ms），自动落到新建 A2（0–5920ms），资产 `真机录音测试.wav`；工作台计数 video 1 / audio 2 / items 3（后续文字+TTS 后为 video 1 / audio 3 / text 1 / items 5）。草稿最终 `drf_b6bf66b7fdb8`，PC 校验 ok。
- 提取设备录音文件：`assets/audio/真机录音测试.wav` 568,364 B / 48kHz / 单声道 / 16-bit / 284,160 帧（5920ms），RMS 0.0022、peak 0.0819（安静环境实测，非静音）。

### 4.6 导出、音频与预览对拍（最终 APK）

- 导出（草稿 `draft_final.json` 快照）：`POST /api/projects/project_bd874c38af4c/renders {draft_id, bgm:false, subtitles:true, quality:"standard"}` → `rnd_e5dda8bee2c8`，状态 `succeeded`、progress 100、耗时约 1s，warnings `[]`，输出 `renders/export_rnd_e5dda8bee2c8.mp4` 1,481,641 B；编码器 `c2.qti.avc.encoder` / `c2.android.aac.encoder`。
- ffprobe：H.264 1280×720 15/1 6.000s；AAC 44100Hz 单声道 6.033s；总码率约 1.96 Mbps。
- 导出音频（解码为 48k 单声道后分析）：
  - TTS1 窗口 0.15–0.85s：440Hz 分量幅度 0.2996（mock 源幅度约 0.3），主频 440.0Hz，RMS 0.2295（同时含视频源 660Hz 原声）。
  - TTS2 窗口 2.65–3.35s：440Hz 分量幅度 0.2995，主频 440.0Hz，RMS 0.2295（文字起点配音位于 2500–3500ms）。
  - 间隔/录音段窗口 1.4–2.1s 与 4.2–4.9s：440Hz 幅度 0.0，主频 660.0Hz（视频源原声），RMS 约 0.088；录音轨为低电平环境声，混音后未做逐样本隔离对拍。
- 预览状态：工作台原生预览在草稿上 `READY`；seek 1000/3000ms 后 `positionMs=lastSeekResultPtsMs=lastFramePtsMs` 对应 1000/3000，`frameCount` 13/14，`error=null`。
- 预览/导出帧对拍：截屏受设备屏幕自身显示色彩变换影响（DOM 纯色块 (250,10,0) 截图为 (229,52,35)，8 色校准点证明 RGB 通道变换；白/黑端点不变、红 (234,51,35)、绿 (117,251,76)、蓝 (0,0,245)、黄 (255,255,84)、品红 (234,51,247)、青 (117,251,253)）。以 8 色三线性 LUT 补偿屏幕变换后，预览裁剪区域（35,690–1405,1460，对应 16:9 画面）与导出帧对比：1000ms mean_abs **6.199**、p95 **20.165**；3000ms（含字幕）mean_abs **7.137**、p95 **20.247**；未补偿直接对比为 35.225 / 36.045。残余误差包含截屏缩放/显示非线性因素，非预览与导出内容错位。

### 4.7 清理

- 删除测试工程 `project_bd874c38af4c`、`project_b6ea7a919a11`（以及脚本重跑前的旧 B），`GET /api/projects` 仅剩用户项目 `project_ac040235aa4d`（gqq口播）。
- 恢复 `model_settings.enc` 原始备份（SHA-256 前缀 `e587a50f3f81`，3,817 B，与备份一致）；恢复 `sf_prefs.xml` 为仅 `notif_asked=true`；撤销 `RECORD_AUDIO` 并清除 user-set/user-fixed（`granted=false`）；移除 adb reverse/forward，停止 mock 云端，删除 `/sdcard/window.xml`，强停应用并清空 logcat。
- `main` 未改动，未 push；本地测试产物位于忽略目录 `android/dist/p16-test`。

## 5. 限制与待补测

- 真实 MiMo 云端 TTS（真实 Key）未验证：本期 TTS 合成/探针均针对本机 mock 云端（返回确定性 440Hz WAV），真实云端音色/超时/配额行为待补测。
- 来电/其他应用抢占麦克风的 `AudioRecordingCallback` 中断路径未在真机触发（代码已实现并静态审查，单元测试未覆盖系统回调）。
- 录音 10 分钟 / 100MB 自动停止、重录/取消/关闭丢弃临时录音、进程被杀后孤儿临时文件清理未在真机逐一实测（控制器代码已实现；超 100MB 413 端点未在真机构造）。
- `去设置`按钮实际打开系统应用设置页未直接点击验证（按钮显示与桥接方法存在已验证）；AI 运行锁/导出锁下录音/TTS 接口 409 未在真机触发（沿用 P15 锁定机制与单元测试）。
- 真机录音内容为安静环境低电平（RMS 0.0022 / peak 0.0819），未做已知声源逐样本对拍；导出混音中 660Hz 视频原声主导，录音轨贡献未单独隔离验证。
- 仅 Xiaomi 23117RK66C / Android 16 设备与横屏工作台验证，其他机型/竖屏/蓝牙耳机/外接麦克风未测；系统 TTS 兜底按确认未加入。

## 6. 结论

P16 录音/TTS 已按路线图范围完成并通过本机自动化校验与 Android 16 真机核心验收；未验证项已在上节明确标注，验收清单见 `docs/android-lite/phase16-acceptance.md`。
