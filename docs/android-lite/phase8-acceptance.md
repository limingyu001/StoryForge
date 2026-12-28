# P8 变速曲线真机验收清单（已完成）

设备：Xiaomi 23117RK66C（manet），Android 16 / API 36（serial 11ada726）；模拟云端 + 假 Key；测试前备份 `files/storyforge/model_settings.enc` 到 `files/model_settings.enc.bak`，测试结束恢复并清理测试项目/端口转发/强停/清 crash buffer。不要动用户项目 `project_ac040235aa4d`。

执行状态：**2026-12-28 已在设备 11ada726 按本清单完成全部项**。首次干净构建 APK 即通过全部验收项，未发现需修改代码的问题。完整结果、对拍数据与清理记录见 `phase8-report.md` 第 5 节。

最终验收 APK（已安装并真机复测）：`android/dist/StoryForge-Android-Lite-debug.apk`，53,708,993 bytes（51.22 MiB），SHA-256 `37e1eea153da74ea0b1374a6550c4fa7acda5aa18fa1f523ee204f198dfc5c97`，versionName `0.8.0-p8` / versionCode 10（`verify_apk.py ok:true`）。

## A. 面板与编辑交互

1. 选中视频/音频片段工具栏出现「变速」；打开「变速」底部面板，标题正确，最大高度 ≤ 视口 42% / 380px，**上方原生预览保持可见且不遮挡**，面板打开/切模式/关闭时预览均 READY；关闭后恢复。
2. 匀速模式包含整体倍速滑杆 0.25–4×、快捷 0.5/0.75/1/1.5/2×、片段时长实时显示、「应用变速」「取消」。
3. 曲线模式包含 4 个内置预设（匀速/慢入快出/快入慢出/慢-快-慢）+ 重置、SVG 曲线图、控制点位置/速度（0.1–10×）/缓动（线性/缓入/缓出/缓入缓出）、添加/删除控制点（最多 8 个，首末点不可删、8 个后添加禁用）、平均/整体倍速与播放范围摘要；支持双击加点与拖动圆点。
4. 选择预设/编辑点只更新草稿并即时更新面板片段时长，不改文档；「取消」/关闭丢弃草稿、不产生操作；「应用变速」调用 `speed` 写入 `speed_curve`（ripple）并更新预览/时间线。
5. 自定义曲线：修改控制点位置/速度/缓动并增删控制点后应用，文档曲线字段正确且保留未知字段；整体倍速与曲线叠加生效；切回匀速模式应用可清除曲线（`speed_curve=null`）。
6. 校验拒绝：点数 1/33、首末非 0/1、重复或非递增 at、点速度 0.05/10.5、非法 easing/null、非对象 `speed_curve`、基础 speed=8/非法/缺失均 422 拒绝且文档不变；非对象返回 `EDITING_OP_INVALID`。
7. 与 P5 匀速共存：匀速模式设 1.5× 应用后 `speed_curve=null`、duration 按匀速计算、预览 READY；再恢复曲线正常；`speed_curve` 别名 op、扩展字段保留、撤销/重做可用。
8. 导出/Agent 锁定期间工具栏与面板控件禁用（绑定 `canEditNow`）；杀进程重启后曲线草稿持久化。
9. 分割/裁剪/复制/字幕映射在曲线片段上使用曲线时长与积分映射（后端单测覆盖；真机可在已曲线片段执行裁剪/分割后校验无重叠且校验收敛）。

## B. 渲染/导出对拍

1. 预览在曲线片段多个时间点 seek 均 READY、无错误，帧 PTS 与请求一致；播放曲线片段位置前进、无错误。
2. 导出曲线成片：ffprobe 校验 1280×720、H.264/AAC、时长符合曲线公式、无 warning；导出任务草稿快照校验通过。
3. 导出视频帧在 0.0s / 0.4s / 1.0s / 2.0s / 3.0s / 3.9s / 末帧与 PC `source_position_ms` 期望源时间帧对拍（正确帧 vs 邻近错误偏移帧），确认慢入/快段/慢出映射正确、首末帧无错位。
4. 导出音频与 PC 曲线重采样参考对比 RMS 包络：整体相关 ≥0.99、分段无累积漂移，记录管线固定延迟与尾部长度。
5. 预览截图（Display P3→sRGB，裁剪视频区）与导出同帧对比 mean_abs 记录，确认一致。

## C. 兼容、性能与构建

1. PC 文档含 `speed_curve`（4 点预设、扩展字段）导入/读取无校验错误；未知/扩展字段保留；真机编辑后草稿经 PC `validate_editing_document.py` 返回 `ok:true, schema_version:1.7`。
2. 4 预设面积/时长与 PC 完全一致（1/1.125/1.125/1.38 → 6000/5333/5333/4348ms）；曲线切分/时长/校验由 9 个新单测覆盖。
3. 干净构建 APK，`verify_apk.py ok:true`；R8 包真机启动、工作台、变速面板、预览、导出全链路通过。
4. 单测全绿（64/64）、`vue-tsc` 通过、PC 文档校验通过。

## D. 清理与报告

- 删除测试项目 `project_d34ead23de4d`、恢复 `model_settings.enc`（校验 sha256 `e587a50f3f81a7caccf796b0935110fa3c74ca25c02bdbf928b1e5f6afe1959d`）、删 `.bak`、停 mock 云端、移除 adb forward/reverse、删设备临时测试文档、强停应用、清 logcat/crash；确认仅剩用户项目 `project_ac040235aa4d`。
- 真机结果、对拍数据写入 `phase8-report.md` 并更新 `README.md`；未 commit，`main` 不动。
