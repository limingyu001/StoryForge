# P22 进入空间 · 第三期 AI 语音报告（实现完成；单测/构建通过；Android 14 平板离线链路验收 + Xiaomi Android 16 静默项验收；真实语音内容/出声/回声/真实云端待补测）

日期：2026-12-30  
分支：`android-lite`（独立 worktree `E:\Project\claude\Storyforge\Storyforge-android-lite`，基线提交 `03a6a76`；`main` 未改动，未 push）  
状态：**已实现并通过全量单元测试、两套 `vue-tsc`、干净构建；Android 14 平板完成离线 WAV 驱动的完整链路与 UI 验收，Xiaomi 23117RK66C（serial `11ada726`，Android 16）完成权限拒绝/授权、常听引擎启停（VOICE_COMMUNICATION + AEC/NS）、视频播放暂停拾音、语音开关、无 Key 提示与去设置、杀进程恢复等静默项验收。按用户要求未做外放/播音，真实麦克风语音内容识别、真实出声听感、真实回声打断与真实云端 Key 链路仍标注待补测。** 版本：`0.22.0-p22` / versionCode 23。  
最终 APK：`android/dist/StoryForge-Android-Lite-debug.apk`，**57,568,703 bytes / 54.90 MiB**，SHA-256 `a4a3cc92ac744648244b2c81c02b1ae77b627276438faf1170bc8294b91d3cfe`，`verify_apk.py ok:true`（arm64-v8a、dex 1、契约资产 4 项、debug 签名）。

## 1. 范围

- AI 形象只有声音和字幕 + 空间光球（无人物）：光球待机缓慢呼吸、说话随 TTS 音量起伏、思考旋转变色；视野下方字幕同时显示 AI 说的话、识别到的用户话与状态提示。
- 语音常听：复用本地 Silero VAD ONNX（16 kHz 单声道 PCM16、512 采样/32 ms、state/context 流式维护）检测说话，停顿后只把这一句编码成 WAV 送现有 MiMo ASR；不落盘/不上传全部音频。进空间申请麦克风权限，拒绝降级为按钮操作并明说；墙面与舞台各一块语音开关牌可随时开关。
- 聊天直接发：闲聊类发言直接走现有导演 Agent（`AgentManager.startTurn`），上下文拼接当前项目、当前打开素材（文件名/类型/分辨率）与分析摘要；回答走现有 MiMo TTS 语音播报并同步字幕。
- 干活先确认：开始分析、开始自动剪辑、导出、切换素材（上/下一个或按名称）、打开项目编辑先弹确认卡，写清识别到的话与 AI 理解要做的事；头显注视确认约 1.3 秒、手持点按确认；注视取消/移开/返回键/手持点空白取消；确认卡期间暂停拾音，并模态屏蔽其他世界目标。
- 防误触与打断：视频播放时暂停拾音；AI 说话时切低灵敏度打断模式（AEC/NS 可用时启用），用户开口即停止 TTS；AI 说话时视频自动压低音量（0.16×）并在结束后恢复，用户播放/暂停不受影响；同一时刻仍只有一个 `SpaceVideoPlayer` 视频在播。
- 缺 Key 明确提示去设置，不崩溃不假装；语音操作与既有按钮、注视停留、门退出、回正牌、翻页、状态行共存。
- 本期未做空间内剪辑时间线，未改导演/剪辑 Agent 行为、数据库 schema 与 `EditingDocument 1.7` 契约。

## 2. 代码结构与文件

### 2.1 新增文件

- `space/SpaceVoiceUi.kt`：光球状态 `SpaceOrbMode`、字幕行、语音 UI 快照与确认卡请求数据类。
- `space/SpaceIntentRouter.kt`：纯 Kotlin 闲聊/干活意图路由与确认卡动作描述（分析/自动剪辑/导出/切换上/下一个/按名称/打开项目编辑；否定词回退闲聊）。
- `space/SpaceVoiceSegmentation.kt`：纯 Kotlin 分段器（预卷、候选最小时长、句尾静音、最长句切分、NORMAL/BARGE_IN 灵敏度配置）、`SpaceVoiceWav.encodePcm16` 与 RMS。
- `space/SpaceStreamingVad.kt`：流式 Silero VAD（懒加载 ONNX Runtime 会话，state/prevContext 跨 chunk，模型准备与现有 `SileroVadEngine` 同契约同路径）。
- `space/SpaceVoiceEngine.kt`：AudioRecord 常听引擎（16 kHz 单声道 PCM16，优先 VOICE_COMMUNICATION 并启用 AcousticEchoCanceler/NoiseSuppressor，暂停时释放 AudioRecord 真正不占麦克风；接流式 VAD 与分段器，输出句子 FloatArray；错误一次上报不崩溃）。
- `space/SpaceTtsPlayer.kt`：解析 PCM WAV（单/双声道 16-bit 任意采样率）并用 AudioTrack 播放，播放期间回调 RMS 音量给光球，支持立即停止/打断、音频焦点请求/释放与一次性回调。
- `space/SpaceOrbLayer.kt`：程序化加色柔光光球（待机呼吸、聆听、说话音量起伏、思考环绕光点+青暖变色、确认/关闭/错误态），无外部美术。
- `space/SpaceSubtitleLayer.kt`：视野下方头锁定字幕条（Canvas 纹理+overlayProgram；按视场自适应宽度贴近下缘，单/双条显示，长文本折行省略）。
- `space/SpaceVoiceController.kt`：语音控制器（权限/Key 检查、开关、防误触与打断策略、ASR 单句请求、确认卡、导演对话上下文与轮询、干活动作执行、TTS 合成/播报/打断、字幕与光球状态输出）。
- 测试：`SpaceIntentRouterTest`（13）、`SpaceVoiceSegmentationTest`（19，含 WAV/RMS）、`SpaceVoiceP22Test`（6：语音牌命中、确认卡注视/点按/移开取消/返回、布局几何）。

### 2.2 修改文件

- `space/GazeController.kt`：新增 `VoiceToggle`/`ConfirmAction`/`CancelAction` 目标与 `TOGGLE_VOICE`/`CONFIRM_ACTION`/`CANCEL_ACTION` 动作、`ConfirmPanel` 模态卡片（确认卡期间只命中确认/取消，宽限 0.8s 后移开 0.45s 自动取消，手持点空白取消）。
- `space/FocusLayout.kt`、`space/RoomSpec.kt`：墙态语音牌（u=0.45, v=0.70，避让翻页与回正牌）、舞台语音牌（u=0.99, v=-0.62，分析预留列下方、按钮行上方）、确认卡面板/按钮几何常量。
- `space/OverlayLayer.kt`：语音牌动态状态纹理（语音：开/关/语音不可用/未配置 Key）、确认卡纹理（识别到的话、AI 理解要做的事、右上操作提示）与确认/取消按钮纹理、悬停与注视进度条。
- `space/SpaceRenderer.kt`：接入光球/字幕/确认卡绘制与语音 UI 快照；确认卡请求/取消/结果回调、语音切换素材（按当前相机基重新放置舞台）、跨线程确认标志、`currentHeroIndex` 与 `onHeroChanged`、开启 `onToggleVoice` 回调。
- `space/SpaceActivity.kt`：进入空间申请 RECORD_AUDIO 权限并处理允许/拒绝/再次申请/跳系统设置；创建并托管语音控制器；SpaceRenderer 新回调接线；舞台视频压低/恢复与播放状态回调；生命周期 onResume/onPause/onDestroy 启停；`EXTRA_OPEN_SETTINGS` 返回结果。
- `space/SpaceVideoPlayer.kt`：`setDucked` 压低/恢复音量（新播放器继承当前压低态）与 `onPlayingChanged` 回调。
- `MainActivity.kt`：空间返回 `EXTRA_OPEN_SETTINGS` 时导航现有 hash 路由 `#/settings`。
- `frontend/android/App.vue`：阶段徽标 P21→P22。
- `android/app/build.gradle.kts`：`0.22.0-p22` / versionCode 23。
- 文档：本报告、`docs/android-lite/phase22-acceptance.md`、`docs/android-lite/README.md`。

## 3. 关键实现说明

- **常听单句**：`SpaceVoiceEngine` 在专用音频线程读取 512 采样块 -> `SpaceStreamingVad` 流式概率 -> `SpaceVoiceSegmenter`（NORMAL：阈值 0.5/0.35、最短语音 160ms、句尾静音 640ms、预卷 320ms、最长 12s；BARGE_IN：阈值 0.75/0.55、最短语音 320ms、句尾静音 700ms、预卷 256ms、最长 8s）-> 出句后再调现有 `CloudModelClient.transcribe`（读取现有 ASR 参数 language/model/base_url，不新增用途配置）。控制器在收到句子后立刻暂停引擎（释放 AudioRecord），处理/确认/聊天/播报期间不会继续拾音。
- **权限与开关**：`SpaceActivity.onCreate` 无权限时立即 `requestPermissions(RECORD_AUDIO)`；拒绝后字幕明说“未授权麦克风，已降级为按钮操作”，语音牌显示“语音不可用”；再次点语音牌会重新申请，永久拒绝时引导到系统应用权限页。墙面/舞台语音牌点按切换开/关，关时停播 TTS、取消确认卡并释放拾音；状态只保存于本次空间会话，杀进程后按权限/Key 重新初始化。
- **防误触/打断**：`SpaceVoiceController.applyAudioPolicy` 统一决策：处理中/确认卡/工作动作暂停拾音；TTS 播报中切 BARGE_IN 并保持拾音（AEC/NS 可用时启用）检测用户开口；仅视频播放时暂停拾音；空闲时 NORMAL 拾音。`onSpeechStart` 在播报中触发 `interruptSpeakingByUser`：立即 `SpaceTtsPlayer.stop()`、恢复视频音量、字幕“已打断 AI 说话，请继续说”、保持 BARGE_IN 收完该句。TTS 开始/结束时通过 `SpaceVideoPlayer.setDucked(true/false)` 自动压低/恢复视频音量（0.16×），不改播放/暂停意图。
- **确认卡**：本地意图路由识别干活关键词后生成 `SpaceConfirmRequest`（用户原话 + 动作描述）；Renderer 在下一帧按当前相机基在眼前 1.35m 处模态打开确认卡；确认卡期间 GazeController 只命中确认/取消按钮，头显 1.3s 停留触发，手持点按；点空白/取消/返回键/移开（宽限 0.8s 后离开 0.45s）取消并通知控制器；取消后恢复拾音，确认后执行现有入口并暂停拾音直到动作发起结果返回。
- **导演对话**：`buildChatPrompt` 拼接 `[空间上下文] 当前项目...；当前打开的素材：文件名（类型，宽×高）；素材分析摘要：...` 与 `[用户说]` 原文，调用现有 `AgentManager.startTurn(project, null, prompt, clientId, null, null)`；后台轮询 `getTurn`（350ms，150s 超时）从 completed 的 `resultJson.message` 或最近 assistant 消息取回复；现有任务冲突/缺 Key/失败均转成可读字幕，不修改 Agent 本身。
- **TTS**：`speakAnswer` 走现有 TTS 参数（voice/style/max_chars）调用现有 `CloudModelClient.synthesizeTts`，`SpaceTtsPlayer` 解析 WAV 播放并每块回调 RMS 到光球；缺 TTS Key 时只显示 AI 字幕并明确提示去设置；合成/播放失败显示错误且字幕保留。
- **缺 Key**：`asr/tts` 未配置时语音停用、语音牌显示“未配置 Key”、进空间字幕提示具体缺的用途，点语音牌结束空间回到现有设置页（`#/settings`）；仅缺 TTS 时仍可对话但只显示字幕并提示；仅缺导演时聊天明确提示未配置导演模型。
- **UI 位置**：墙态语音牌在正面墙上部翻页与回正牌之间；舞台语音牌位于右侧分析预留列下方、按钮行上方，不遮分析牌/环绕/按钮；光球位于视线前 1.62m 偏左上（高于页眉/英雄区，避开分析牌）；字幕按当前纵向视场贴近视野下缘（约 87% 屏幕高度，自适应宽度至 1.8m）。

## 4. 单元测试、类型检查与构建

- `:app:testDebugUnitTest`：**393/393 通过**（46 个测试类，0 失败/0 错误/0 跳过）；P21 基线 355/43，新增 `SpaceIntentRouterTest` 13、`SpaceVoiceSegmentationTest` 19、`SpaceVoiceP22Test` 6（共 +38）。
- `npx vue-tsc --noEmit` 与 `npx vue-tsc --noEmit -p tsconfig.android.json` 均 exit 0；`npm run build:android` 成功。
- 干净构建（`scripts/android/build_android.ps1 -Clean -Python ../main/backend/.venv/Scripts/python.exe`，含契约快照检查）通过；`verify_apk.py` 返回 `ok:true`；APK 57,568,703 B / 54.90 MiB，SHA-256 `a4a3cc92ac744648244b2c81c02b1ae77b627276438faf1170bc8294b91d3cfe`，`versionName=0.22.0-p22` / `versionCode=23`。

## 5. 真机验收结果

### 5.1 设备与证据说明

- **P20/P21 使用的 Xiaomi 23117RK66C（serial `11ada726`，Android 16）本次未连接**：`adb devices` 只有 `10.16.77.66:5555`（mdns 发现的 Rockchip rk30board Android 14 平板，序列号 `e73f17238f8fdad2`，`ro.build.fingerprint=unknown/unknown/unknown:14/.../userdebug`，物理 3840×2160，测试时 `wm size 1440x3200` 模拟竖屏手机，测试后已 reset）。
- **该平板无音频硬件**：`/dev/snd` 不存在，`tinyplay` 报 `cannot open device '/dev/snd/pcmC0D0p'`，`tinypcminfo` 报 card 0 device 0 不存在，音频 HAL 日志 `start_input_stream open card = -1, device = 0 fail`；因此**无法在该平板用真实麦克风/扬声器验证听感与真实拾音**。应用侧 AudioRecord 仍能创建并进入录音线程（`dumpsys audio` 记录到 `VOICE_COMMUNICATION` 录音启停事件），TTS AudioTrack 能正常开始/按时结束（无声音输出硬件）。
- 证据与脚本保留在忽略目录 `android/dist/p22-test/`（截图 `shots/`、`mock_cloud.log`、模拟云端脚本、验收脚本）。

### 5.2 最终 APK 实测（无任何测试注入钩子）

1. **安装与启动**：`install -r` 成功，`versionName=0.22.0-p22/versionCode=23`；主页显示阶段徽标 P22；Android 14 平板进入手持空间 `surface=1440x3200 stage=off`，约 59–60fps，无崩溃/FATAL。
2. **麦克风权限与拒绝降级**：首次进入空间弹出系统录音权限弹窗；点“不允许”后空间正常显示，语音牌显示“语音不可用”，底部字幕显示“未授权麦克风，已降级为按钮操作。”（`deny_space.png`）；点语音牌立即再次弹出系统权限申请，点“仅在使用该应用时允许”后授权成功（`granted_nokey.png` 为无 Key 时授权后的画面）。
3. **无 Key 提示与去设置**：清除全部模型 Key 后再次进入空间：语音牌“未配置 Key”，字幕明确“未配置语音识别（ASR）、语音合成（TTS）模型 Key，语音已停用；请到「设置 → 模型服务」填写。”（`final_nokey.png`，修复了授权后误显示“语音常听已开启”的问题）；点语音牌后空间结束并回到现有设置页（`#/settings`，显示“0/6 已配置”，`final_settings.png`，日志 `action=TOGGLE_VOICE`）。
4. **语音开关牌**：配置模拟 Key 后进入空间语音牌“语音：开”；墙态/舞台态点按分别切换为“语音：关”并字幕“语音已关闭，点语音牌可重新开启。”，再点恢复“语音：开”（`space_fixed.png`、`stage_voice_off.png`、`stage_voice_on.png`；日志 `action=TOGGLE_VOICE`；`dumpsys audio` 录音事件随开关/暂停/播报启停变化）。
5. **杀进程恢复**：空间运行中 `am force-stop`，重启应用再进入手持空间：新 pid、`space load: media=4 envCache=true envMs=1`、约 57–60fps，无崩溃，语音按权限/Key 重新初始化（`after_kill.png`）。
6. **共存回归**：手持注视/点按正面回正牌 `action=RECENTER`；转身点按门 `action=EXIT_DOOR` 淡出回到 MainActivity；墙面返回键退出空间正常；确认卡打开时按返回键只取消确认卡（日志 `confirm cancel request` → `confirm cancelled by user`），Top Activity 仍为 SpaceActivity（`after_back_cancel.png`）。
7. **头显模式冒烟**：进入头显模式横屏双眼渲染（该设备 `surface=1440x648 eyeFBO=975x878`），fps 56.7–60.2，无崩溃；截图中双眼均可见语音牌与光球（`headset.png`）。头显物理转头注视确认/取消/移开待人工佩戴补测。

### 5.3 临时测试包验证（离线 WAV 驱动真实 Silero/分段/ASR/TTS 与 UI 流程）

> 为在无音频硬件的平板上验证链路，验收期间使用过临时调试构建（通过 adb 广播注入已识别文本 / 直接喂 WAV 给同一 `SpaceStreamingVad`+`SpaceVoiceSegmenter`+`handleUtterance`，或触发 `onSpeechStart` 状态）。**这些注入钩子已在最终构建前全部移除并重新干净构建最终 APK**；最终 APK 仅复测 5.2 的基本项。

1. **离线 WAV -> 流式 Silero VAD -> 分段 -> ASR 单句**：
   - `chat1.wav`（Windows 中文 TTS 16 kHz 单声道 16-bit，145,326 B / 约 4.54s）：设备端 ONNX 推理 141 个 32ms 块，`started=1 segments=1 lens=[71168]`（4,448ms）；随后 ASR 请求体 `audio_bytes=142380` = 71168×2 + 44 字节 WAV 头，且仅一次 `input_audio` 请求（证明只上传该句而非全部音频）；mock ASR 返回文本后正确进入闲聊路由。
   - `work_analyze.wav`（84,366 B / 约 2.64s）：`probs=82 started=1 segments=1 lens=[40960]`（2,560ms）；ASR 请求 `audio_bytes=81964` = 40960×2 + 44；mock ASR 返回“开始分析这个视频”后日志 `asr ok chars=8`、`confirm open id=confirm_1 kind=START_ANALYSIS`，确认卡显示（`vad_confirm2.png`）。
2. **闲聊直接发导演 Agent + 上下文 + TTS 语音回复 + 字幕/光球**：
   - 注入“你好，请介绍一下我正在看的素材”后日志 `chat send` → `chat reply chars=21` → `tts ok bytes=480044` → `tts play started` → 5.0s 后 `tts finished interrupted=false`；字幕同时显示“你 你好，请介绍一下我正在看的素材”与“AI 模拟回答：我注意到你正在看当前打开的素材。”（`fixed2_chat.png`、聊天阶段截图）；播放中光球明显增大发亮（`chat_speaking.png`）。
   - 打开 `p21_a0.mp4` 舞台后再发聊天：模拟云端记录的导演请求 user 内容头部为 `[空间上下文] 当前项目：P21 分析牌与成片（project_p21a）；当前打开的素材：p21_a0.mp4（video，640×360）；素材分析摘要：测试画面呈现动态彩条与节拍，配音为 440Hz 人声提示音。\n[用户说] 请介绍一下这个视频`（mock 日志 `space_user_head` 原文），证明上下文携带项目、当前素材与分析摘要；随后助手回复走 TTS。
3. **确认卡交互与执行**：
   - 布局：确认卡竖屏居中显示标题“确认执行？”、识别到的话、AI 理解要做的事、取消/确认按钮与右上提示“注视确认 1.3 秒 / 移开放弃 · 手持点按”，不遮光球与底部字幕（`fixed2_confirm.png`）。
   - 取消：手持点按“取消” → `action=CANCEL_ACTION id=confirm_1` → `confirm cancelled by user`，恢复拾音；返回键取消 → `confirm cancel request`/`confirm cancelled by user` 且仍在空间（`after_back_cancel.png`）；移开自动取消由 `SpaceVoiceP22Test` 覆盖。
   - 确认并执行：确认“开始分析” → `action=CONFIRM_ACTION` → `voice work result kind=START_ANALYSIS msg=无法开始分析：该素材已有分析结果，如需更新请选择重新分析`（复用现有 AnalysisManager，错误可读不崩溃）；确认“导出” → `msg=无法开始导出：时间线为空，无法导出`（复用现有 RenderManager，错误可读）；确认“开始自动剪辑” → `msg=已开始自动剪辑`（复用现有 AgentManager.startTurn，后台模拟导演/剪辑流程实际产出草稿）；确认“切换到下一个素材” → `已切换到素材：p21_a0.mp4`，日志 `voice open media` → `hero video start` → `SpaceVideoPlayer READY/firstFrame/isPlaying=true`（`after_switch_stage.png`）；确认“打开项目编辑” → 空间结束、MainActivity 进入现有 `#/projects/project_p21a/editor` 剪辑工作台（`after_open_edit.png`）。
4. **打断 AI 说话**：TTS 播报中注入“用户开口”事件 → 日志 `barge-in: user speech interrupts TTS`，播报立即停止、视频音量恢复、字幕提示“已打断 AI 说话，请继续说。”、回到聆听（`barge_in.png`）；真实回声场景待补测。
5. **视频避让与防误触**：视频播放（`SpaceVideoPlayer isPlaying=true` → `SpaceVoice videoPlaying=true`）期间控制器暂停引擎；TTS 开始/结束日志 `SpaceVideoPlayer duck=true` / `duck=false`（如 16:35:30.050 → 16:35:35.139），视频继续播放且用户播放/暂停意图不被改写。
6. **缺少 TTS Key**：仅清空 TTS Key 后聊天：AI 回复字幕正常显示，并出现“提示 未配置「语音合成」模型 Key，仅显示字幕；请到 设置 → 模型服务 填写。”，未发起 TTS 请求，语音牌变为“未配置 Key”（`tts_missing.png`）。

### 5.4 验收中发现并修复的问题

1. 字幕原固定在世界眼平以下 0.405m，手持竖屏纵向视场很大时位于画面中部遮挡卡片 → 改为按当前 `fitAspect/fitHalfY` 自适应宽度（≤1.8m）并贴近屏幕下缘约 87%，同时缩短面板、单行垂直居中、单行文本不显示多余长竖线。
2. 光球初版位置投影落在顶部页码牌上 → 移至视线上方偏左上（视线前 1.62m、左 0.45m、上 0.68m），墙态位于页眉空白处、舞台态位于英雄上方，避开分析牌与按钮。
3. 确认卡操作提示绘在卡片底部被按钮遮挡/裁切，按钮贴底 → 提示移至标题行右侧，按钮上移到 v=-0.17，确认/取消不再遮字。
4. 授权麦克风时在无 Key 情况下仍提示“麦克风已授权，语音常听已开启”与“未配置 Key”并列矛盾 → 仅在 ASR/TTS 均配置时提示已开启，否则只显示缺 Key 提示。
5. 编译期引擎属性 setter 与 `setMode` JVM 签名冲突 → 改为只读 `currentMode` + `setMode`；控制器 `ensureEngine` 返回引擎实例。

### 5.5 Xiaomi 23117RK66C / Android 16 真机静默项复测（设备 `11ada726`，1440×3200）

> 测试前备份原始 `storyforge.db`（1,781,760 B，SHA-256 `387789e340c15cec3a635cf7ed8fe940d176061ed38bcb2b9a24f3bfb0f191ba`）、`storyforge.db-wal`（`65b547bfbd97ba7371b4a96402adf1e7ab766e8e63956bfec7142f31702889e0`）、`storyforge.db-shm`（`893f98891d634f2776f18b8c7be61ae82497e82c9e6ff12ca2a67b981ff938bb`）与 `model_settings.enc`（4005 B，`f4af9bfa14bd32b01e1f1fa286ad8a2405a48f81f36618bcf3fc9a83428ee76b`），写入 P22 测试库（2 项目/4 素材：p21_a0.mp4、p21_a1.png、p21_b0.png、p21_b1.png）后安装最终 APK `0.22.0-p22`（versionCode 23）。按用户要求全程不做外放/播音。

- **麦克风权限与拒绝降级**：首次进入手持空间弹出系统录音权限弹窗；点“拒绝”后空间正常渲染、语音牌显示“语音不可用”、底部字幕“未授权麦克风，已降级为按钮操作。”（`x_mic_denied.png`），无崩溃；点语音牌重新申请并点“仅在使用中允许”授权成功后，引擎日志 `SpaceVoiceEngine: mic opened source=7 sampleRate=16000 aec=true ns=true`（source=7 即 VOICE_COMMUNICATION，同时启用 AEC 与 NoiseSuppressor）。
- **视频播放暂停拾音 / 暂停恢复**：点开 A00 播放 `p21_a0.mp4`：`SpaceVideoPlayer isPlaying=true` → `SpaceVoice videoPlaying=true` → `SpaceVoiceEngine: mic released`（+112ms）；点按舞台“暂停”：`isPlaying=false` → `videoPlaying=false` → `mic opened source=7 sampleRate=16000 aec=true ns=true`（+174ms）；再次播放：`videoPlaying=true` → `mic released`（+122ms）；点“返回素材墙”停止视频后 `mic opened`（`x_video_playing.png`）。
- **语音开关牌**：墙态点按关闭 → 日志 `SpaceVoiceEngine: mic released`（+93ms），语音牌“语音：关”+字幕提示（`x_voice_off_wall.png`）；再点开启 → `mic opened source=7 ... aec=true ns=true`（+181ms）（`x_voice_on_wall.png`）。舞台态语音牌开关已在前述 Android 14 平板截图验证（`stage_voice_off.png`/`stage_voice_on.png`）。
- **无 Key 提示与去设置**：清除 6 个用途 Key 后重新进入空间：语音牌“未配置 Key”，字幕“未配置语音识别（ASR）、语音合成（TTS）模型 Key，语音已停用；请到「设置 → 模型服务」填写。”，且不启动拾音引擎（`x_nokey_space.png`）；点语音牌 → 日志 `action=TOGGLE_VOICE`，空间结束回到 MainActivity 并跳转现有设置页 `#/settings`（`x_settings_route.png`）。
- **杀进程恢复**：空间运行中 `am force-stop com.storyforge.lite`，重新启动并进入手持空间：新 pid 20103，`SpaceActivity: space load: media=4 envCache=true envMs=0`、`SpaceVoiceEngine: mic opened source=7 sampleRate=16000 aec=true ns=true`、fps 59.5–61.2，无崩溃（`x_after_kill2.png`）。（该轮测试期间手机曾被其他前台应用短暂抢占，已暂停并在确认设备空闲后重跑，以上为最终成功日志与截图。）
- **未在 Xiaomi 上做实的内容**：因不做外放/播音，未在 Xiaomi 上用真实说话声音触发常听识别一句、聊天语音回复、确认卡语音触发与开口打断，未验证真实 TTS 出声/视频压低听感与真实云端 Key；这些项保持待补测（见第 7 节）。

## 6. 清理

- 临时调试注入代码已全部移除（`grep P22_DEBUG|debugInject|debugProcessWavFile|debugReceiver` 无残留），最终 APK 为移除后干净构建。
- 设备：已 `am force-stop` 并 `pm clear com.storyforge.lite` 清除测试项目/模拟 Key/权限状态；删除 `/data/local/tmp/*.wav` 与 `/sdcard` 临时截图/UI XML；`wm size reset` / `wm density reset` 恢复；移除 adb reverse/forward；清空 logcat。最终 APK 保留安装在可用平板上（原 0.2.0-p2 被替换，原应用无数据）。
- Xiaomi：`am force-stop` 后恢复原始 `storyforge.db`/`-wal`/`-shm`（逐文件 SHA-256 与备份一致）与 `model_settings.enc`（`f4af9bf…`），删除测试目录 `project_p21a`/`project_p21b`（原 4 个项目目录保留），删除 `/data/local/tmp/*.wav` 与 `/sdcard` 临时文件；卸载临时测试辅助播放器 `com.storyforge.p22helper`（非交付物，已卸载）；移除 adb forward/reverse；清空 logcat；最终 APK 保留安装并恢复原数据。
- PC：停止本地模拟云端（p22_mock.py）与临时 HTTP 文件服务（speech_server.py）；测试脚本/日志/截图保留在忽略目录 `android/dist/p22-test/`；`main` 未动、未 push。

## 7. 限制与待补测

- **真实说话声音驱动常听待补测**：Xiaomi 已实测 AudioRecord 以 VOICE_COMMUNICATION 打开（AEC/NS 启用）、视频播放/语音开关时释放与恢复；但由于可用平板无音频硬件（/dev/snd 不存在、HAL 录放音打开失败）且按用户要求不做外放/播音，未用真实说话声音验证实时采集 → 流式 VAD → 单句 ASR → 聊天/确认卡/打断全链路（含扬声器回声/AEC 防误触）。同一 `SpaceStreamingVad`+`SpaceVoiceSegmenter`+`handleUtterance` 链路已用离线 16 kHz WAV 验证模型推理、单句分段与 ASR 单句上传字节。
- **Xiaomi 23117RK66C / Android 16 剩余待补测**：静默项已完成（见 5.5）；仍待补测真实语音内容（常听识别一句/闲聊语音回复/确认卡语音触发/开口打断）与真实回声抑制、真实 TTS 出声与视频压低听感、真实云端 Key、头显佩戴物理注视确认/取消 1.3s 与移开取消、真实时间线项目导出成功流程。
- **真实云端链路待补测**：ASR/TTS/导演均使用本地模拟云端（`http://127.0.0.1:18089/v1`）验证请求/响应与播放时序；未使用真实 MiMo/DashScope Key 验证真实识别准确率、真实 TTS 音色/时长、真实模型回答。
- **真实出声听感与音画同步**：平板无扬声器硬件，Xiaomi 未做外放播音；TTS AudioTrack 播放开始/结束与 5s 时长正确、duck 日志正确，但实际声音输出、与字幕同步、视频压低听感未录音/人耳验证。
- **真实打断（回声抑制）**：仅验证播报中 `onSpeechStart` 注入后的状态机与停止 TTS；真实麦克风拾到自身 TTS 时是否误打断/是否需进一步调 BARGE_IN 阈值或 AEC 依赖设备能力，待真机实测。
- **导出成功流程**：测试项目无正式时间线，确认卡“导出”触发现有 RenderManager 并返回“时间线为空，无法导出”可读错误；真实项目导出成功与空间内状态板刷新未在本期重测（P21 已有部分覆盖）。
- **头显物理注视**：1.3s 停留、宽限后移开 0.45s 取消、点按/取消/确认模态命中由 `SpaceVoiceP22Test` 6 项与 `GazeControllerTest` 覆盖；头显仅完成进入/横屏双眼/60fps 冒烟，佩戴转头实际注视需人工补测。
- **长时/多句/边界**：仅验证两句 2.6–4.5s 单句离线 WAV 与 5s 模拟 TTS；长时间常听、多句连续、无语音静音、Bluetooth/耳机、切后台/来电中断、其他机型/Android 15+ 未测。
