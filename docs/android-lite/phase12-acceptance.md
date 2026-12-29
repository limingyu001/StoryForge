# P12 转场 v1 真机验收清单（已完成，A 方案）

设备：Xiaomi 23117RK66C（manet），Android 16 / API 36（serial 11ada726）。验收过程未修改 `model_settings.enc`；结束删除全部测试项目（仅保留用户项目 `project_ac040235aa4d`）；恢复 `screen_off_timeout=600000`、`svc power stayon false`，移除 adb forward，强停应用，清空 logcat；删除本地忽略目录 `android/dist/p12-test`；`main` 未动，未 push。

执行状态：**2026-12-29 已在设备 11ada726 完成下列全部可执行项**，实测数据见 `phase12-report.md` 第 3–4 节；未覆盖项见第 E 节。

最终验收 APK：`android/dist/StoryForge-Android-Lite-debug.apk`，53,906,745 bytes（51.41 MiB），SHA-256 `36db4ccabefa1449eb3ea5000d938ae333af0c3dad60deba868e5b2d3097ed0b`，versionName `0.12.0-p12` / versionCode 14（`verify_apk.py ok:true`），已安装真机并完成导出 `rnd_c36266b6648b`。

## A. 面板、添加/改时长/删除

1. 选中视频/音频 clip 工具栏出现「转场」按钮，音频/视频片段均可打开「转场」面板；面板标题正确、视频默认「交叉叠化」500ms/linear、音频默认「音频交叉淡化」250ms/equal_power；面板保持预览可见（预览 attached，sheet top=612 CSS > preview host bottom=392.8）。（通过）
2. UI 添加视频转场：`trn_a7687dfcf22e` cross_dissolve 500ms center linear，undo 8，时间线「转场 500ms」徽标。（通过）
3. UI 修改视频转场：时长 1000、曲线 ease_in_out → 同一 id 更新，undo 9，徽标「转场 1000ms」，面板回显「已有转场 1000 ms」。（通过）
4. UI 添加音频转场并改时长：默认 audio_crossfade 250ms equal_power → UI 改 1000ms，undo 10→11，音频「转场 1000ms」徽标。（通过）
5. UI 删除视频转场：`删除转场` 后视频转场移除、音频保留、undo 12、面板回到「尚未添加」；随后 UI 重新添加视频转场 1000ms/ease_in_out，undo 13，两转场共存。（通过）
6. 最终干净包使用 WAV 音频资产重建草稿 `drf_8cf602cf64a0`，UI 重新添加视频 `trn_54c0449f1349`（cross_dissolve 1000ms ease_in_out）与音频 `trn_5c5f94a26a69`（audio_crossfade 1000ms equal_power），两处徽标正确，undo 12。（通过）

## B. 校验、兼容与 PC 契约

1. 16 类非法 `transition` 输入经工作台 API 全部 422 且文档/undo 不变：重复切点、不支持类型 `wipe`、音频转场用于视频轨、跨轨配对、时长低于 min/高于 max/超过相邻片段、视频曲线 equal_power、未知参数、params 非对象、非法 alignment、缺 transition_id/from/to、删除不存在 id、duration 字符串、update 无字段。（通过，见报告 4.1）
2. 未知转场顶层字段保留、投影含 transitions、单位变更夹紧/移除、分割右移 from、删除清理：由 `TransitionSupportTest` 单测覆盖（真实机 API 写入未知字段未单独构造）。（单测通过）
3. PC Pydantic 校验（`validate_editing_document.py`）：最终真机草稿 `drf_8cf602cf64a0` 返回 `ok:true, schema_version:"1.7", assets:4, tracks:2, items:4, clip_items:4`。（通过）
4. `add_media` 手动添加素材默认完整时长修复后，UI/API 添加视频正常；阶段限制见报告第 6 节。（通过）

## C. 预览与导出对拍

1. 预览保持硬切：转场面板打开/关闭期间及 `previewSeek(2900/3100)` 均 `status=3(READY), attached=true, error=null`，`lastSeekResultPtsMs=2900/3100`，无冻结；预览不生成副视频序列、不挂叠化。（通过）
2. 导出：UI 导出 `rnd_c36266b6648b` 成功，579,613 B，1280×720 H.264 30fps 180 帧 6.000s + AAC 44100Hz 立体声 6.0439s，`warnings=[]`。（通过）
3. 视频叠化对拍（cut 3000ms / dur 1000ms center / ease_in_out）：7 个时间点 16×9 平均 RGB 对拍 mean_abs 0.00–2.89（2400/2500/3500/3600 为 0.00，2750=2.78，3000=1.17，3250=2.89）；修复了首轮多序列黑帧/层级与 GL 预乘 alpha 二次相乘问题。（通过）
4. 音频交叉淡化对拍（cut 3000ms / dur 1000ms center / equal_power，440Hz/880Hz WAV）：窗口外 A/B 增益 0.989–1.002；窗口内 2500–3500ms A/B 幅值投影跟随 `sqrt(1-p)/sqrt(p)`（如 2700ms A .873/.866、B .453/.500；3000ms A .695/.671、B .708/.742；3400ms A .291/.224、B .955/.975；3500ms A .014/0、B .999/1）；50ms 采样窗最大偏差 0.119（边界），核心 2600–3400ms ≤0.067。（通过）
5. 单测 **91/91**、`vue-tsc` 通过、干净构建 `build_android.ps1 -Clean` 通过、`verify_apk.py ok:true`、最终 APK versionName `0.12.0-p12` / versionCode 14 安装真机并完成导出复测。（通过）

## D. 清理与报告

- 删除测试项目 `project_f3bee3a7fce2`，仅剩用户项目 `project_ac040235aa4d`；未改动模型设置；恢复屏幕超时 600000、stayon false；移除 adb forward；强停应用；清 logcat；删除本地忽略测试目录。
- 真机结果写入 `phase12-report.md` 并更新 `docs/android-lite/README.md`；按约定提交 `feat(android-lite): P12 转场 v1`，未 push，`main` 未动。

## E. 未验证/待补测

- 预览叠化渲染（按 A 方案暂不渲染，只接数据/校验/导出）。
- `slide/wipe/zoom_dissolve` 类型；`start/end` 对齐与 `linear` 曲线的真机导出对拍。
- 压缩音频（ogg/m4a）音频转场裁剪起点精度/相位一致性；内置 BGM 同源 split 交叉淡化在 Vorbis 下存在约 38ms 偏移导致相位抵消，WAV 独立源验证通过。
- 转场与滤镜/变换关键帧/变速曲线/文字/贴纸/字幕的真机组合导出；图片片段视频叠化真机对拍；极短中间片段两侧转场窗口重叠；portrait/square、其他 Android/GPU、长工程性能与导出取消清理。
