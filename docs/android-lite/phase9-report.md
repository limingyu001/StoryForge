# P9 音频增强报告（真机验收通过）

日期：2026-12-28  
分支：`android-lite`（独立 worktree `E:\Project\claude\Storyforge\Storyforge-android-lite`，基线提交 `20522e0`，P5–P8 已先作为基线提交；`main` 未改动，未 push）  
状态：**代码、单元测试、PC 契约校验、干净构建与 Android 16 真机验收全部完成**（清单见 `phase9-acceptance.md`，结果见第 5 节）。版本：`0.9.0-p9` / versionCode 11。

## 1. 范围（沿用路线图 P9）

- 淡入/淡出：读写 PC 契约 `ClipItem.fade_in_ms/fade_out_ms`（仅音频轨；非负且之和不超过片段时长），线性幅度淡入淡出。
- 2–64 点音量包络：读写 `ClipItem.audio_envelope`（`{at_ms, gain_db, easing}`，相对片段起点，`at_ms` 严格递增且 0..duration，`gain_db` -60..0，easing 为 `linear/ease_in/ease_out/ease_in_out`），先按 dB 插值（三次缓动）再转 `10^(dB/20)` 并夹 0..1，两端点外保持端点值。
- 按对白闪避：工作台从当前曲目字幕轨（启用文本区间，重叠/相邻合并；同时兼容 PC `transcripts` 映射）读取对白区间，按 PC `ClipInspector` 算法生成包络（默认 -12 dB、attack 200 ms、release 400 ms，最多 15 段，补齐 0/duration 端点，ease_in_out）。
- `audio_gain`：读写片段 `effects[]` 中启用的 `audio_gain` 静态 `gain_db`；后端校验兼容 PC -60..12 dB，渲染/导出按 PC 导出行为把正增益截到 0 dB（有效系数 `min(1, 10^(dB/20))`）；UI 提供 -60..0 dB 简化滑杆。
- 合成顺序：音频轨片段最终增益 = `audio_gain` × `fade` × `envelope`（静音硬归零）；无包络时回退 `audio.volume/muted`；P5 旧式 `audio{volume,muted}` 与 2 点常数包络镜像保持兼容、不重复相乘；视频 V1 内嵌音轨仅应用 `audio.volume/muted` × `audio_gain`（PC 只允许音频轨使用淡入淡出/包络）。
- 分割/裁剪/变速导致时长变化时按 PC `audio_controls.py` 规则裁剪/切分包络、拆分淡入淡出。
- 不在本阶段：EQ/压缩/降噪/混响、保调、交叉淡化转场（P12）、录音/TTS（P16）；不修改契约（保持 schema 1.7，未知字段保留）。

## 2. 实现内容

### 2.1 纯函数与校验（`editing/AudioSupport.kt`，新增）

- 数学与解析：`easeProgress`、`fadeFactor`、`envelopeDbAt/envelopeFactor`、`gainDbToFactor`、`audioGainDb/audioGainFactor`（首个启用 `audio_gain`，忽略禁用项），`parseEnvelope`、`audioExtensionState`、`isConstantLegacyEnvelope`。
- 校验：`validateEnvelope`（2–64 点、对象点、`at_ms` 整数/范围/严格递增、`gain_db` 有限且 -60..0、`easing` 枚举、未知字段允许）、`validateAudioControls`（淡入淡出类型/非负/和不超过时长；淡入淡出/包络仅音频轨；非音频轨拒绝）。
- 文档操作：`sliceEnvelope`（切分点值按缓动求值，左右端点补齐，保留点扩展字段，去重后 <2 或 >64 返回 null）、`trimEnvelope`、`fitAudioControls`、`splitFades`、`projectEnvelope`、`applyAudioGain`（单条 `audio_gain` 新增/更新/移除，effect id 用 `fx_` 格式）。

### 2.2 编辑链路、投影与工作台 API

- `EditingSupport`：校验 clip 的音频控制（替代旧 P5 简化校验）；投影补充 `audio_envelope` 与 `audio_gain_db`（未知点字段保留）；`audioState` 继续作为 `volume/muted` 投影来源。
- `TimelineEditor`：
  - `setAudio` 扩展为原子音频操作：可选 `volume/muted/fade_in_ms/fade_out_ms/audio_envelope/hasEnvelope/audio_gain_db/hasAudioGain`；校验失败抛 `EDITING_VALIDATION_FAILED/EDITING_OP_INVALID`；自定义包络为绝对增益，修改旧 volume 时整体平移 dB（截断 -60..0）；静音不破坏自定义包络形状（渲染硬归零），旧式 2 点常数镜像随 volume/muted 同步重写。
  - `updateItem` 支持读写/清除 `audio_envelope`、严格校验淡入淡出类型/范围/和；保留未知字段；`normalizeAudio` 只在包络缺失时补常数镜像，保留自定义/常数自定义包络及扩展字段（修复见第 6 节）。
  - `splitItem` 切分包络并拆分淡入淡出，右半部分重新生成 effect id；`duplicateItem` 同样重写 effect id；`trimClip`/时长变化通过 `fitAudioControls` 收敛控制点。
- `EditingWorkbenchService` + `LocalServer`：
  - `audio` op 支持上述全部字段及严格类型校验（数值/整数/布尔/数组或 null），保持单步撤销。
  - 新增 `GET /api/projects/{pid}/workbench/speech-intervals?draft_id=`：从字幕轨启用文本与 `transcripts` 经视频片段/变速曲线映射合并返回 `{sequence_id, intervals[{start_ms,end_ms}], warnings}`。
- `AgentManager` 未改：通用 `update_item` 透传 payload 到 `updateItem`，因此可读写淡入淡出/包络（未新增专用 `duck_audio` 工具，见限制）。

### 2.3 渲染（`render/AudioEnvelopeProcessor.kt` 新增 + `CompositionBuilder.kt`）

- 自定义 Media3 `AudioProcessor`（继承 `BaseAudioProcessor`）：
  - 支持 PCM 16-bit（`C.ENCODING_PCM_16BIT`）与 float（`C.ENCODING_PCM_FLOAT`）；输出格式保持输入格式。
  - 通过 `onFlush(StreamMetadata)` 用 `positionOffsetUs` 初始化采样帧游标，逐帧换算片段本地 `local_ms`，每输出帧递增；`onReset` 归零；`isActive` 仅在需要处理（静态增益≠1/淡入淡出/包络非全 0 dB）时激活。
  - 逐帧系数 = 静态增益（volume 回退或 1 × audio_gain，夹 0..1）× 线性 fade × dB 缓动包络，与 PC `audio_mix.py` 顺序一致。
- `CompositionBuilder`：`audioProcessorsFor` 替换原 `GainProcessor` 路径；A1 音频轨使用包络（存在时绝对增益）或 volume 回退 × audio_gain + fade + 包络；静音或（无包络且 volume≤0.0001）静音跳过；V1 视频内嵌音轨只应用 volume × audio_gain（不应用 fade/envelope），静音/0 音量走 `setRemoveAudio(true)`。预览（`WorkbenchPreviewController`）与导出（`RenderManager`）继续共用同一 `CompositionBuilder`。
- 探针（真机 Android 16，设备 11ada726）：
  - 包络/淡入淡出/audio_gain -6 dB 的 6000 ms BGM + 图片项目：导出成功（1280×720 H.264/AAC，视频 6.000 s），导出音频 RMS 包络与“源音频 × PC 期望增益曲线”形状相关 **0.99753**（offset 0）。
  - 片段起点偏移探针：BGM `timeline_start_ms=1000`、fade_in/out 各 1000 ms、audio_gain -6 dB；导出 0–900 ms 静音 RMS=0，淡入出现在 1000–2000 ms、淡出 5000–6000 ms，证明 `positionOffsetUs` 为片段本地时间。
  - 同一素材无 P9 效果基线导出对 ffmpeg 单声道解码源实测幅度 1.4081（Media3 单声道 BGM 管线既有增益特性）；P9 -6 dB 导出相对源幅度 0.7023，即基线的 **0.4988**（理论 0.5012）。
  - 预览探针：带包络草稿 attach 后 READY（duration 6000），seek 1000/4500 返回帧 PTS 与请求一致，播放位置前进，无错误。

### 2.4 前端工作台（`AndroidEditorView.vue`、`audioEnvelope.ts`、`WaveformCanvas.vue`）

- 新增 `frontend/android/audioEnvelope.ts`：镜像 PC 缓动/淡入淡出/包络/时间增益公式，`validateEnvelopePoints`、`normalizeEnvelopePoints`、`isConstantEnvelope`（识别 P5 旧式 2 点镜像）、`buildDuckingEnvelope`（默认 -12/200/400、最多 15 段、补端点、排序，返回 warning）。
- 原「音量/静音」底部面板升级为「音频增强」（仍为紧凑底部面板，`max-height=min(42vh,380px)`，保留上方原生预览且不遮挡）：
  - 所有 clip：基础音量/静音、`audio_gain` 滑杆（-60..0 dB）；视频片段隐藏淡入淡出/包络/闪避并显示说明。
  - 音频片段：淡入/淡出滑杆；自定义包络开关/拉平；SVG 包络图（0/-20/-40/-60 dB 参考线、折线、点）；2–64 点点表（`at_ms` 数字输入、增益滑杆 -60..0 dB、4 种缓动下拉、删除，至少保留 2 点；播放头位置加点/64 上限）；按对白闪避参数（压低/提前/恢复）与「按字幕生成包络」按钮；生成只更新草稿，「应用音频」一次提交全部字段，取消/关闭不改文档；全部受 `canEditNow` 锁定约束。
  - 时间线音频片段波形叠加包络折线（`WaveformCanvas` 新增 `envelope/envelopeDurationMs` 可选 props，`#ffd166` 折线+圆点）；音频片段/工具栏徽标显示「包络」「增益 XdB」/「音频（包络）」。
- 版本：`0.9.0-p9` / versionCode 11，阶段标签 P9，项目页文案更新。

## 3. 单元测试与构建校验

- `cd frontend; npx vue-tsc --noEmit -p tsconfig.android.json`：通过（exit 0）。
- `:app:testDebugUnitTest`：**74/74 通过**（既有 64 + 新增 10：`AudioSupportTest` 7 + `AudioEnvelopeProcessorTest` 3）：
  - `fadeEnvelopeAndGainMatchPcFormulas`：线性淡入淡出、四类缓动、包络 dB 插值/端点保持、0.25/0.5/1 增益换算、`audioGainFactorAt`。
  - `audioGainEffectFactorUsesFirstEnabledAndClampsPositive`：忽略禁用项、取首个启用项、+8 dB 截为 1.0、-6 dB≈0.5012、缺失=1。
  - `validationEnforcesPcEnvelopeAndTrackRules`：缺 easing 默认 linear/未知字段保留；1/65 点、重复/递减 at、越界、增益越界、非法 easing、字符串 at、非对象点、非数组包络、淡入淡出和越界、视频片段使用音频控制均报错。
  - `timelineUpdateAudioControlsAtomicAndPreservesUnknownFields`：`setAudio` 原子写入淡入淡出/包络/audio_gain 并保留点扩展字段；非法包络拒绝且文档不变；清除 audio_gain；投影 `audio_envelope/audio_gain_db`；`updateItem` 路径转发与视频拒绝。
  - `splitAndTrimSliceAudioControlsLikePc`：2000ms 切分得到淡入左/淡出右、包络边界 -3 dB、坐标重映射与 effect id 不重复；裁剪 2000ms 边界 -3 dB、300ms 边界 -10.704 dB（0→1000 段 ease_in_out）；均通过校验。
  - `setAudioLegacyMirrorAndCustomEnvelopeOffset`：P5 常数镜像同步 volume/mute、解除静音恢复；自定义包络随 volume 平移 dB（-12→-18.02、-6→-12.02）；静音保留点形；清除包络回常数镜像。
  - `constantCustomEnvelopePreservesExtras`：2 点常数自定义包络（含 `custom_point`）归一化后文档与投影均保留扩展字段。
  - `AudioEnvelopeProcessorTest` 3 例：逐帧增益公式（fade×static×envelope）、`StreamMetadata(5ms)` seek 偏移逐帧样本输出、16-bit 非 unity/unity 处理判断与 float PCM 输出/结束流。
- PC Pydantic（`validate_editing_document.py`）：探针草稿（6s 多段包络+淡入淡出+audio_gain）、偏移探针草稿、设备分割草稿（tracks 3/items 5）、设备裁剪草稿（tracks 3/items 4）与最终验收草稿（tracks 3/items 4，clip 2/text 2，schema 1.7）均返回 `ok:true`。
- **最终干净构建 APK**（`scripts/android/build_android.ps1 -Clean -Python <main/backend/.venv python>`，含契约快照 check、`npm run build:android`、Gradle clean + assembleDebug、R8、`verify_apk.py`）：成功；`verify_apk.py ok:true`；APK **53,747,405 bytes / 51.26 MiB**，SHA-256 `864232836500f405ac74b5e78bfe0bbe8165bc0de13f7243abc5b9f3a41eaef7`，versionName `0.9.0-p9` / versionCode 11（真机 `dumpsys package` 确认），dex 1、arm64-v8a。
  - 最终包之前的两次修复重建 SHA：`dca1e6b7…b824f8bc`（首版）、`d7310cfe…095396b3`（修复包络扩展字段保留后）；最终包为上述 `8642…eaef7`。

## 4. 改动文件

- Android 新增：`editing/AudioSupport.kt`、`render/AudioEnvelopeProcessor.kt`、测试 `AudioSupportTest.kt`、`AudioEnvelopeProcessorTest.kt`。
- Android 修改：`editing/EditingSupport.kt`、`editing/TimelineEditor.kt`、`editing/EditingWorkbenchService.kt`、`render/CompositionBuilder.kt`、`server/LocalServer.kt`、`app/build.gradle.kts`。
- 前端新增：`frontend/android/audioEnvelope.ts`；修改：`frontend/android/views/AndroidEditorView.vue`、`frontend/android/components/WaveformCanvas.vue`、`frontend/android/App.vue`、`frontend/android/views/AndroidProjectView.vue`。
- 文档：本文件、`phase9-acceptance.md`、`README.md`。
- 未修改 PC 后端、契约快照或 `main` 分支。

## 5. 真机验收结果（2026-12-28，设备 11ada726）

环境：Xiaomi 23117RK66C（manet）/ Android 16 / API 36；最终 APK SHA-256 `864232836500f405ac74b5e78bfe0bbe8165bc0de13f7243abc5b9f3a41eaef7`（`0.9.0-p9` / versionCode 11）。未启用模拟云端（P9 验收只使用本地服务、本地导出与 PC 侧校验）。测试项目 `project_ef67e275bde7`（P9音频增强验收：内置 BGM 6000 ms + 图片 5000 ms + 字幕「第一段对白」1500–2500 ms /「第二段对白」4000–4500 ms，草稿 `drf_e940a68ccf54`）。

### 5.1 面板与编辑交互（全部通过）

- 阶段标签 P9；选中音频片段工具栏为「分割 删除 复制 变速 音频（包络） 取消选择」；选中视频片段为「分割 删除 复制 变速 音频 取消选择」。
- 音频面板标题「音频增强」，`wb-sheet wb-sheet-volume`，`max-height=368px`（875px 视口 42%），sheet top=507 / bottom=875 / height=368；上方预览区 top=135 / bottom=441，**不重叠**；面板打开、生成包络、取消期间原生预览均 `attached=true state=READY(durationMs=6000) lastError=null`。关闭面板后预览恢复。
- 分区：基础音量与增益 / 淡入淡出 / 音量包络（2–64 点）/ 按对白闪避；基础音量滑杆、静音按钮、增益滑杆（0.0 dB 初始）；淡入淡出；自定义包络开关/拉平；包络 SVG（0/-20/-40/-60 dB 参考线）；按对白闪避（压低 -12 dB、提前 200 ms、恢复 400 ms、按字幕生成包络）；底部「应用音频」「取消」。取消后面板关闭、文档无变化（undo_count 保持 5）。
- 滑杆/开关/点表：设置淡入 500 ms、淡出 500 ms、增益 -6 dB；开启包络得到 2 点 `[0,6000]` 0 dB linear，SVG 2 点；在播放头 0 ms 加点得到 next-free **1 ms**（3 点 `[0,1,6000]`）；删除末行后「拉平」恢复 2 点 `[0,6000]`。
- 按对白闪避：字幕区间 `[1500,2500]`、`[4000,4500]` 生成 **10 点**（0,0 linear；1300,0 ease_in_out；1500,-12；2500,-12；2900,0；3800,0；4000,-12；4500,-12；4900,0；6000,0 linear），与 PC `applyDucking` 算法一致；点编辑：1300→1250 ms、其缓动 ease_out、1500 点增益 -12→-18 dB 均即时更新点表/SVG；摘要显示「已选增益 -6.0 dB · 音量 100% · 包络 10 点」。
- 应用音频：面板关闭，草稿保存 `fade_in_ms=500`、`fade_out_ms=500`、`audio_gain_db=-6`、`audio_envelope` 10 点（1250/ease_out、1500/-18 等编辑生效）、`effects[0]={id:"fx_1bec8ab0850c",type:"audio_gain",enabled:true,params:{gain_db:-6}}`、`volume=1,muted=false`、`undo_count=5`；时间线徽标「包络」「增益 -6dB」，工具栏「音频（包络）」；预览 READY。
- 视频片段音频面板：仅「基础音量与增益」与说明「视频片段仅支持基础音量与 audio_gain；淡入淡出、包络和对白闪避请对音频轨片段使用。」，无包络开关/淡入淡出/闪避按钮；取消后关闭且预览 READY。
- 最终包复测：重新打开面板载入已保存值（包络启用、10 点含编辑、淡入淡出 500/500、增益 -6 dB、徽标一致）；把淡入改为 600 ms 应用成功（`fade_in_ms=600`、undo_count=6），调用撤销后恢复 `fade_in_ms=500`、undo_count=5、redo_count=1，预览 READY。

### 5.2 校验、分割/裁剪与持久化（最终包复测）

- 接口非法输入 **20/20 均 422 且文档不变**（音频项、视频项、undo_count 全部保持；最终包上重跑）：包络 1 点、65 点、重复 at、递减 at、at 超时长、gain_db=1、gain_db=-61、非法 easing、字符串 at、非对象点、非数组包络（`EDITING_OP_INVALID`）、淡入淡出和超时长、负淡入、视频片段 fade/envelope、audio_gain=13、audio_gain=-61、volume=1.5、muted 字符串、fade 字符串；示例错误 `{"detail":{"code":"EDITING_VALIDATION_FAILED","message":"audio_envelope 点数需为 2–64"}}`、`{"detail":{"code":"EDITING_OP_INVALID","message":"audio_envelope 必须为数组或 null"}}`。
- 未知字段：带 `custom_point:"keep"` 的 2 点常数包络/3 点包络应用后投影保留该字段；撤销回到 3 点、重做回到 2 点；撤销最终音频操作后字段回退为 fade 0/0、audio_gain_db 0、audio_envelope null，重做后恢复 10 点/500/500/-6 且与操作前一致（`final restored True`）。
- 分割：`split at_ms=3000` 成功，左右时长 3000/3000，左 fade 500/0、右 0/500；左包络 6 点（0,0；1250,0；1500,-18；2500,-12；2900,0；3000,0.0），右包络 6 点（0,0.0；800,0；1000,-12；1500,-12；1900,0；3000,0）；effect id 左右不同；分割草稿经 PC 校验 `ok:true`（tracks 3、items 5、clip 3、text 2）；撤销后文档恢复原状。
- 裁剪：`trim out_ms=4000` 成功，时长 4000、fade 500/500、包络 7 点（末点 at 4000、-12 dB、linear 边界）；裁剪草稿 PC 校验 `ok:true`（tracks 3、items 4）；撤销后恢复。
- 视频片段 `audio_gain_db=-3` 应用成功（`effects=[{type:"audio_gain",params:{gain_db:-3}}]`），撤销后 effects 清空且音频项未受影响。
- 杀进程持久化：`am force-stop` 重启后阶段 P9、草稿 `drf_e940a68ccf54` 保持淡入淡出 500/500、增益 -6 dB、10 点包络（1250/ease_out、1500/-18 等）、undo_count=5、徽标「包络」「增益 -6dB」、预览 READY（durationMs=6000、lastError=null）。

### 5.3 预览/导出与 PC 参考对拍

- 预览：seek 1000/3000/4500 ms 均 READY、`lastFramePtsMs` 分别为 1000/3000/4500、无错误；播放 1.2 s 位置前进到 5454 ms、`isPlaying=true`、暂停后 READY；`previewSeek/Play` 期间无异常日志。
- UI 导出：点击顶部「导出」→「开始导出 720p」，120 ms 快照出现「正在导出，编辑已暂时锁定」，工具栏 5 个编辑按钮（分割/删除/复制/变速/音频（包络））全部禁用；任务 `rnd_bee58f18d13a` 成功（开始 09:21:47.979 → 结束 09:21:49.240，约 1.26 s；duration_ms=6022；warnings=[]）。
- 导出文件：654,448 B，SHA-256 `c930f5f587275ab286e49e80f748d6dc6afb2ab8f0bf94a47d2dbca7eb602751`；ffprobe：1280×720、H.264、30 fps、180 帧、视频流 6.000000 s；AAC 44100 Hz 立体声、6.045896 s、261 帧；容器 6.045900 s（AAC 尾部比视频长约 46 ms，与 P8 既有特性一致）；编码器 `c2.qti.avc.encoder` / `c2.android.aac.encoder`。
- 预览截图 vs 导出同时间帧（截图 Display P3 ICC 转 sRGB；视频区裁剪 `x=35,y=690,1370×770`，预览 1000/3000 ms 与导出 1.0/3.0 s 帧同尺寸对比）：**mean_abs 1.588、p95 3.00**（两次时间点一致，均为纯画面无字幕时刻）。
- 导出音频 vs PC 期望包络（最终草稿 10 点包络 + fade 500/500 + audio_gain -6 dB；按源 BGM 解码、50 ms 窗/25 ms 步长 RMS，源幅度基线 1.4081）：
  - 形状相关 **0.99586**，最佳整体延迟 **10 ms**，平均比值绝对误差 **0.0272**，平均比值 **0.9924**（233 个有效窗口）。
  - 分区实测增益 vs 期望均值：100–450 ms 淡入 0.2695 vs 0.2780；600–1100 ms 0.4948 vs 0.5012（-6 dB）；1550–2450 ms 0.0925 vs 0.0925（-12/-18 dB 闪避段）；3100–3700 ms 0.4990 vs 0.5012；5200–5900 ms 淡出 0.3848 vs 0.3867。
  - 首 20 ms RMS 1.64e-7（淡入从静音开始）；末 20 ms RMS 0.00176（淡出末端 + AAC 尾部）。
- 最终草稿经 PC `validate_editing_document.py` 校验：`ok:true, schema_version:1.7`（tracks 3、items 4、clip 2、text 2、assets 2）。

### 5.4 验收发现并修复的问题

1. **常数自定义包络扩展字段丢失**：`normalizeAudio` 将 2 点常数包络统一当作 P5 镜像重写，导致带 `custom_point` 的常数包络/部分操作丢失扩展字段与 easing。修复：`setAudio` 仅在旧式镜像需要同步 volume/muted 或包络缺失时重写，`normalizeAudio` 只补缺失包络、保留已有包络；新增 `constantCustomEnvelopePreservesExtras` 单测；最终包复测 `custom_point=keep` 保留。
2. **分割/复制片段 effect id 重复**：带 `audio_gain`（及滤镜）的片段分割/复制后副本沿用原 `effects[].id`，真机 `split` 返回 422「效果 id 重复：fx_…」。修复：`TimelineEditor` 新增 `rewriteEffectIds`，`splitItem` 右半与 `duplicateItem` 副本重新生成 effect id；在 `splitAndTrimSliceAudioControlsLikePc` 补充左右 audio_gain id 不同的断言；最终包复测分割成功且 PC 校验通过。
3. 实现期间单测发现 `AudioProcessor.isActive` 在首次 `configure` 时不应要求 `inputAudioFormat` 已设置（否则返回 NOT_SET），已改为仅基于待定输出格式与 `shouldProcess`，单测覆盖 configure/flush/seek 偏移。

### 5.5 清理

- 删除测试项目 `project_ef67e275bde7`、`project_70700163e1c4`、`project_8d1a087da3e1`、`project_4c5597dbc8fe`、`project_4434c690e20d`（DELETE 204），项目列表与设备 `files/storyforge/projects/` 仅剩用户项目 `project_ac040235aa4d`（gqq口播）。
- 恢复 `files/storyforge/model_settings.enc` 自测试前备份并校验 SHA-256 = `e587a50f3f81a7caccf796b0935110fa3c74ca25c02bdbf928b1e5f6afe1959d`，删除 `.bak`。
- 移除 adb forward 9222/18080，`adb reverse --list` 为空；强停 `com.storyforge.lite`（`pidof` 无输出）；清空 logcat 与 crash buffer；未启动模拟云端、无残留前台服务；本地临时测试脚本/产物位于忽略目录 `android/dist/p9-test/`（验收后删除）。
- 未提交到远程，未 push；`main` 未改动。

## 6. 遗留限制与待补测

- UI 包络点上限 64（后端与 PC 一致 2–64），包络图仅展示折线/圆点，不支持在图上拖动点位（通过点表位置/增益/缓动编辑 + 播放头加点），无 PC 的右键菜单等桌面交互。
- `audio_gain` UI 仅提供 -60..0 dB（按路线图简化）；后端校验接受 PC -60..12 dB，渲染/导出对正增益按 PC 导出行为截到 0 dB；UI 未暴露正增益。
- 视频 V1 内嵌音轨的 `audio_gain` 已接入 `CompositionBuilder`（仅 volume×audio_gain，不应用淡入淡出/包络）并有公式/校验单测；本次真机验收素材为图片片段 + 内置 BGM，**V1 内嵌视频原声的增益听感/导出包络对拍未单独实测（待补测）**。
- 预览与导出共用 `CompositionBuilder`/自定义 `AudioProcessor`；本次真机验证了预览构建/seek/播放 READY 无错与导出音频包络对拍，**预览端实际出声的录音/RMS 对拍未做（待补测）**。
- 对白闪避设备验收使用字幕区间（`workbench/speech-intervals` 返回 2 段并生成 10 点）；PC `transcripts` 映射代码路径已实现但**未用含 transcripts 的 PC 文档真机验证（待补测）**。
- Agent 工具未新增专用 `duck_audio`；通用 `update_item` 可透传 `fade_in_ms/fade_out_ms/audio_envelope`（走 `TimelineEditor.updateItem`），**Agent 调用该路径未真机验收（待补测）**；音频摆位/音频交叉淡化转场不在 P9 范围（P12）。
- 内置 BGM（44.1 kHz 单声道 OGG）在 Media3 导出管线相对 ffmpeg 单声道解码存在约 1.4081 倍既有基线幅度增益，本次以同条件无效果基线归一化验证 P9 相对增益；AAC 尾部使音频流比视频流长约 46 ms（既有）。
- 仅在 Xiaomi 23117RK66C / Android 16（API 36）验证；其他机型/Android 版本未验证。
