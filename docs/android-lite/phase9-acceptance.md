# P9 音频增强真机验收清单（已完成）

设备：Xiaomi 23117RK66C（manet），Android 16 / API 36（serial 11ada726）。测试前备份 `files/storyforge/model_settings.enc` 为 `.bak`，验收结束恢复并校验 SHA-256，删除 `.bak`；删除全部测试项目，仅保留用户项目 `project_ac040235aa4d`；移除 adb forward/reverse、强停应用、清理 logcat/crash；`main` 未动，未 push。

执行状态：**2026-12-28 已在设备 11ada726 按本清单完成全部项**。完整结果、对拍数据与清理记录见 `phase9-report.md` 第 5 节。

最终验收 APK（已安装并真机复测）：`android/dist/StoryForge-Android-Lite-debug.apk`，53,747,405 bytes（51.26 MiB），SHA-256 `864232836500f405ac74b5e78bfe0bbe8165bc0de13f7243abc5b9f3a41eaef7`，versionName `0.9.0-p9` / versionCode 11（`verify_apk.py ok:true`）。

## A. 面板与编辑交互

1. 选中音频片段工具栏出现「音频（包络）」；打开「音频增强」底部面板，标题正确，`max-height` = 视口 42% / ≤380px（实测 368px），**上方原生预览保持可见且不遮挡**（预览区 top=135/bottom=441，sheet top=507/bottom=875），面板打开/操作/取消期间预览均 READY；关闭后恢复。
2. 面板包含：基础音量/静音/增益（-60..0 dB）、淡入/淡出滑杆、自定义包络开关/拉平、SVG 包络图、2–64 点点表（时间/增益/缓动/删除、播放头加点、上限 64、至少 2 点）、按对白闪避（压低/提前/恢复 + 一键生成）、「应用音频」「取消」。所有控件受 `canEditNow` 锁定。
3. 开关/点表：开启包络默认 2 点 `[0,duration]`；播放头 0 ms 加点自动落到 next-free 1 ms；删除末行、拉平恢复 2 点；取消/关闭不改文档。
4. 对白闪避：字幕区间 1500–2500/4000–4500 ms 一键生成 10 点包络（0/1300/1500/2500/2900/3800/4000/4500/4900/6000；含 -12 dB 压低、200 ms attack、400 ms release、ease_in_out），点表可编辑时间/增益/缓动（实测 1300→1250 ms、ease_out、1500 点 -18 dB），应用后草稿字段与投影一致，保留未知点字段。
5. `audio_gain`：应用 -6 dB 写入单个 `audio_gain` 静态效果并同步投影/徽标；清除增益移除效果；UI 仅 -60..0 dB。
6. 视频片段：音频面板仅显示基础音量/静音/增益与说明，不显示淡入淡出/包络/对白闪避；不合法字段由后端拒绝。
7. 旧式 `audio{volume,muted}` 兼容：常数镜像随音量/静音同步；自定义包络随音量平移 dB、静音不改点形并在渲染硬归零（单测覆盖）。
8. 撤销/重做：应用/编辑音频后撤销回到前态、重做恢复最终状态；杀进程重启后草稿（淡入淡出 500/500、增益 -6 dB、10 点包络、编辑点、undo_count）持久化，预览 READY。
9. 导出/Agent 锁定期间工具栏与面板控件禁用（实测导出中出现锁定提示，工具栏 5 个编辑按钮全部禁用）。

## B. 校验、分割/裁剪与兼容

1. 非法输入 20 类全部 422 拒绝且文档/undo 不变：包络点数 1/65、重复/递减 at、at 超时长、gain_db 越界（1/-61）、非法 easing、字符串 at、非对象点、非数组包络、淡入淡出和超时长、负淡入、视频片段 fade/envelope、audio_gain 13/-61、volume 1.5、muted 字符串、fade 字符串。
2. 未知字段保留：包络点 `custom_point` 在投影/常数包络/编辑后保留；撤销/重做恢复正确。
3. 分割（at 3000 ms）：左右时长/淡入淡出/包络切片正确、左右 audio_gain effect id 不重复；分割草稿 PC Pydantic 校验 `ok:true`；撤销恢复。
4. 裁剪（out 4000 ms）：淡入淡出收敛 500/500、包络裁到 7 点（末点 4000 ms linear 边界）；裁剪草稿 PC 校验 `ok:true`；撤销恢复。
5. 视频片段 `audio_gain=-3` 可写入并撤销，音频项不受影响。
6. 最终验收草稿经 PC `validate_editing_document.py` 返回 `ok:true, schema_version:1.7`（tracks 3、items 4、clip 2、text 2）。

## C. 渲染/导出对拍与探针

1. 探针（先于完整 UI 验收）：自定义 `AudioProcessor` 在真机导出生效；偏移 1 s 的 BGM 片段 0–900 ms 静音、淡入/淡出位置正确；-6 dB 相对无效果基线实测 0.4988（理论 0.5012）；包络形状相关 0.99753；预览 seek/播放无错。
2. 预览：seek 1000/3000/4500 ms 帧 PTS 与请求一致、READY；播放位置前进、暂停后 READY；无错误日志。
3. UI 导出：`rnd_bee58f18d13a` 成功，654,448 B，SHA-256 `c930f5f587275ab286e49e80f748d6dc6afb2ab8f0bf94a47d2dbca7eb602751`；ffprobe 1280×720 H.264 30 fps 180 帧 6.000 s + AAC 44100 Hz 立体声 6.0459 s；warnings=[]。
4. 预览截图（Display P3→sRGB，视频区裁剪 1370×770）vs 导出同时间帧：1000/3000 ms mean_abs **1.588**、p95 3.00。
5. 导出音频 vs PC 期望包络（最终草稿淡入淡出 500/500 + 10 点包络 + audio_gain -6 dB）：形状相关 **0.99586**、最佳延迟 **10 ms**、平均比值误差 0.0272；各区域（淡入/-6 dB/闪避/稳态/淡出）实测增益 0.2695/0.4948/0.0925/0.4990/0.3848 对上 0.2780/0.5012/0.0925/0.5012/0.3867；首 20 ms 近静音。
6. 单测全绿（**74/74**）、`vue-tsc` 通过、干净构建 APK `verify_apk.py ok:true`、最终安装包版本 `0.9.0-p9` / versionCode 11。

## D. 清理与报告

- 删除测试项目（`project_ef67e275bde7` / `70700163e1c4` / `8d1a087da3e1` / `4c5597dbc8fe` / `4434c690e20d`），仅剩用户项目 `project_ac040235aa4d`；恢复 `model_settings.enc` 并校验 SHA-256 `e587a50f…`，删除 `.bak`；停 mock 云端（未启动）、移除 adb forward/reverse、强停应用、清 logcat/crash；删除本地忽略目录 `android/dist/p9-test/`。
- 真机结果写入 `phase9-report.md` 并更新 `README.md`；按约定提交 `feat(android-lite): P9 音频增强`，未 push，`main` 未动。

## E. 未验证/待补测

- V1 内嵌视频原声的 `audio_gain` 实际听感/导出包络（本次测试素材为图片 + 内置 BGM）。
- 预览端实际出声的录音/RMS 对拍（已验证预览构建/seek/播放无错与导出音频对拍）。
- 含 `transcripts` 的 PC 文档经 `speech-intervals` 映射到包络的真机验证（已用字幕区间验证）。
- Agent 通过通用 `update_item` 写入淡入淡出/包络的真机路径（无专用 `duck_audio` 工具）。
- 其他 Android 机型/版本兼容性。
