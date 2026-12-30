# P22 验收清单（进入空间 · 第三期 AI 语音）

日期：2026-12-30  
设备说明：  
- **Xiaomi 23117RK66C（serial `11ada726` / Android 16 / 1440×3200）**：已连接并完成静默项验收（权限、拾音引擎启停/AEC/NS、视频播放暂停拾音、语音开关、无 Key 与去设置、杀进程恢复）。按用户要求测试期间不做任何外放/播音。  
- **Rockchip Android 14 平板（`10.16.77.66:5555` / 序列号 `e73f17238f8fdad2`，`wm size 1440x3200`）**：无音频硬件（`/dev/snd` 不存在、HAL 录放音打不开），用于离线 WAV 驱动的 Silero/分段/ASR/TTS 与完整 UI 流程验收（临时测试包，钩子已移除）及头显冒烟。  
标记：`[x]` 已在真机验证；`[~]` 已用离线 WAV/临时测试钩子/模拟云端验证（钩子已移除，最终包不含）；`[ ]` 待补测。

## A. 权限与降级

- [x] 进空间申请麦克风权限：Xiaomi 首次进入手持空间弹出系统录音权限弹窗（允许 / 仅在使用中允许 / 本次使用允许 / 拒绝）。
- [x] 拒绝降级并明说：Xiaomi 点“拒绝”后空间可用，语音牌“语音不可用”，字幕“未授权麦克风，已降级为按钮操作。”，无崩溃。
- [x] 再次点语音牌重新申请并授予成功：Xiaomi 点语音牌后授权，引擎日志 `SpaceVoiceEngine: mic opened source=7 sampleRate=16000 aec=true ns=true`（VOICE_COMMUNICATION + AEC/NS 启用）；永久拒绝走系统应用权限页提示（代码路径，未单独在设备触发永久拒绝）。
- [x] 杀进程后权限/配置状态恢复：Xiaomi `am force-stop` 重启进入空间，新 pid、`space load: media=4 envCache=true`、`mic opened source=7 ... aec=true ns=true`、fps 59.5–61.2，无崩溃。

## B. 语音常听与单句 ASR

- [ ] 真实说话声音实时采集一句并识别（AudioRecord 真实声源）：Xiaomi 已实测 AudioRecord 以 VOICE_COMMUNICATION + AEC/NS 打开/释放；因不做外放/播音，未用真实说话声音触发识别，待补测。
- [~] Silero VAD 设备推理与单句分段（临时测试包离线 16k WAV 走同一 SpaceStreamingVad + Segmenter + handleUtterance，已移除钩子）：`chat1.wav` 141 块 / started=1 / 1 句 71168 采样；`work_analyze.wav` 82 块 / started=1 / 1 句 40960 采样。
- [~] 只上传这一句不传全部音频：mock ASR 请求仅 1 次 `input_audio`，WAV 字节 142380 = 71168×2+44 / 81964 = 40960×2+44。
- [x] 语音开关牌墙态可用（Xiaomi + Android 14 平板）：点按“语音：开/关”切换并有字幕反馈；Xiaomi 日志 off → `mic released`，on → `mic opened source=7 aec=true ns=true`。
- [x] 语音开关牌舞台态可用（Android 14 平板 + 单测）：舞台右侧“语音：开/关”可命中切换，不遮挡分析牌/按钮。
- [x] 视频播放期间暂停拾音（Xiaomi）：打开 `p21_a0.mp4` → `isPlaying=true` → `SpaceVoice: videoPlaying=true` → `SpaceVoiceEngine: mic released`（+112ms）；暂停 → `videoPlaying=false` → `mic opened source=7 aec=true ns=true`（+174ms）；再播放 → `mic released`（+122ms）；返回素材墙停止视频 → `mic opened`。
- [~] AI 说话低灵敏度打断模式：进入 BARGE_IN 模式（阈值 0.75/0.55，最短 320ms），AEC/NS 可用时启用（代码与单测覆盖；真实回声待补测）。
- [~] 用户开口打断 AI 说话：临时测试包注入 onSpeechStart 后立即停止 TTS、恢复视频音量、字幕提示并继续收句（`barge_in.png`）；真实开口打断/回声场景待补测。
- [~] TTS 播放期间视频自动压低音量并在结束后恢复：模拟云端下日志 `SpaceVideoPlayer duck=true` → `duck=false`，视频继续播放（真实出声听感待补测）。

## C. 聊天直接发与语音回复

- [~] 闲聊直接发给现有导演 Agent：mock 导演请求日志确认调用现有 `AgentManager.startTurn`，回复进入字幕。
- [~] 对话上下文携带当前项目/打开素材/分析摘要：mock 日志 `[空间上下文] 当前项目：P21 分析牌与成片（project_p21a）；当前打开的素材：p21_a0.mp4（video，640×360）；素材分析摘要：测试画面呈现动态彩条与节拍，配音为 440Hz 人声提示音。`。
- [~] AI 回复走现有 MiMo TTS：合成 WAV 480,044 B，`SpaceTtsPlayer` 在 Android 14 平板开始播放并按 5s 时长正常结束（平板无扬声器、Xiaomi 未外放，实际出声听感待补测）。
- [~] 字幕同步显示用户话与 AI 话：截图 `fixed2_chat.png`、`chat_speaking.png`。
- [~] 光球待机呼吸/说话随音量起伏/思考变色转圈：Android 14 平板截图光球监听可见，播报阶段明显增大发亮；Xiaomi 无 Key 时语音牌与光球正常显示（`x_nokey_space.png`）。
- [~] 缺少 TTS Key：只显示 AI 字幕并提示“未配置语音合成模型 Key，仅显示字幕；请到设置填写”（`tts_missing.png`）。
- [~] 缺少导演 Key / ASR Key：ASR/TTS 缺失在 Xiaomi 上已验证截图 `x_nokey_space.png`；导演缺失提示由代码路径，未单独设备截图。

## D. 干活确认卡

- [~] 涉及干活先弹确认卡：临时测试包验证开始分析/开始自动剪辑/导出/切换素材/打开项目编辑均弹卡，卡面显示识别到的话与 AI 理解要做的事（`fixed2_confirm.png`、`vad_confirm2.png`）。
- [~] 手持点按确认执行：确认后复用现有入口（分析/自动剪辑/导出/切换素材/打开项目编辑）并有成功或可读失败反馈（见报告 5.3）。
- [~] 手持点按取消/返回键取消/点空白取消：`action=CANCEL_ACTION` → `confirm cancelled`；返回键只取消确认卡不退出空间（`after_back_cancel.png`）。
- [ ] 头显注视确认约 1.3s / 注视取消 / 移开取消的物理注视：`SpaceVoiceP22Test` 覆盖 1.3s 确认、取消、宽限后移开自动取消、模态屏蔽其他目标；待人工佩戴补测。
- [~] 确认卡显示期间暂停拾音：进入确认卡时控制器暂停引擎，取消/执行完毕恢复（临时测试包日志/音频事件）。
- [~] 打开项目编辑：确认后空间结束并进入现有剪辑工作台（`after_open_edit.png`）。

## E. 无 Key 提示与去设置

- [x] 无 ASR/TTS Key 进空间（Xiaomi + Android 14 平板）：语音牌“未配置 Key”，字幕明确缺 ASR/TTS 模型 Key 并提示去设置，不崩溃不假装，且不启动拾音引擎（Xiaomi `x_nokey_space.png`）。
- [x] 点语音牌直接返回现有设置页（Xiaomi `x_settings_route.png`、`#/settings` 显示配置页）。
- [~] 仅缺 TTS Key：字幕显示 AI 回复 + 缺 TTS Key 提示，不发起 TTS 请求，语音牌“未配置 Key”（`tts_missing.png`）。

## F. 共存回归

- [x] 语音牌 / 语音开关与回正牌共存（Android 14 平板）：点按正面回正牌 `action=RECENTER` 成功、视角归零。
- [x] 与门退出共存（Android 14 平板）：转身点按门 `action=EXIT_DOOR` 淡出回 MainActivity。
- [x] 与舞台按钮/切换素材共存：Xiaomi 舞台“暂停/播放/返回素材墙”正常（`TOGGLE_PLAY`/`BACK_TO_WALL` 日志与拾音启停）；Android 14 平板切换素材/打开项目编辑正常。
- [x] 与确认卡/返回键共存：确认卡模态优先于其他世界目标；返回键取消确认卡后再按才退出空间；Xiaomi 墙面返回键退出空间正常。
- [x] 同一时刻只有一个视频在播（Xiaomi + Android 14 平板）：Xiaomi 打开 `p21_a0.mp4` 日志 `createPlayer session=1 / isPlaying=true`，切回墙面 `stop` 并恢复拾音。
- [x] 头显模式冒烟（Android 14 平板）：进入头显横屏双眼渲染 fps 56.7–60.2，语音牌/光球双眼可见，无崩溃（`headset.png`）。

## G. 构建与文档

- [x] 全量单测 393/393（46 类，新增 38 项），0 失败/错误/跳过。
- [x] `vue-tsc --noEmit` 与 `vue-tsc --noEmit -p tsconfig.android.json` 均通过；`npm run build:android` 成功。
- [x] 干净构建 APK `0.22.0-p22` / versionCode 23，`verify_apk.py ok:true`，SHA-256 `a4a3cc92ac744648244b2c81c02b1ae77b627276438faf1170bc8294b91d3cfe`。
- [x] 临时测试注入已移除，最终 APK 在 Android 14 平板与 Xiaomi 上安装复测；Xiaomi 原始数据已恢复并校验哈希，测试辅助包已卸载。
- [x] 报告与 README 已更新；未 push、`main` 未动。

## H. 明确待补测（不可视为通过）

- [ ] 真实说话声音驱动完整链路（实时 AudioRecord → Silero VAD → 单句 ASR → 聊天/确认卡/打断）：因不做外放/播音，未在真机用真实语音触发。
- [ ] 真实扬声器出声、TTS/字幕同步听感、视频压低音量听感。
- [ ] 真实环境回声下的开口打断与误触率（AEC 效果、BARGE_IN 阈值调校）。
- [ ] 真实云端 Key（MiMo ASR/TTS、DashScope 导演）链路与真实回答。
- [ ] 头显佩戴物理注视：1.3s 确认/取消、移开取消、注视语音牌/开关牌。
- [ ] 真实时间线项目的导出成功流程。
- [ ] 长时间常听/多句连续/蓝牙耳机/切后台或来电中断/其他机型。
