# P6 滤镜与调色 v1 真机验收清单（已完成）

设备：Xiaomi 23117RK66C（manet），Android 16 / API 36；模拟云端 + 假 Key；测试前备份 `files/storyforge/model_settings.enc` 到 `.bak`，测试结束恢复并清理测试项目/端口转发/强停/清 crash buffer。不要动用户项目 `project_ac040235aa4d`。

执行状态：**2026-12-28 已在设备 11ada726 按本清单完成 A/B/C/D 全部项**（A 面板/添加/滑杆/开关/移除/多滤镜/撤销/杀进程恢复/导出与 Agent 锁定；B 三组滤镜导出与 PC 参考对拍、导出后重编辑再导出、warning；C PC 文档导入/未知效果保留/图片片段/性能内存/R8 全链路；D 测试项目与配置清理）。真机发现并修复了含滤镜片段切换时字幕 Overlay 位图被回收导致的 `VIDEO_FRAME_PROCESSING_FAILED`（`render/SubtitleOverlay.kt`），并重新干净构建、复测通过。完整结果与对拍差值见 `phase6-report.md` 第 5 节。

最终验收 APK（含 Overlay 位图生命周期修复，已安装并真机复测）：`android/dist/StoryForge-Android-Lite-debug.apk`，53,634,693 bytes（51.15 MiB），SHA-256 `fe76012ccff735c1009dac5bb7a99d2705138d75c79e92c60bdc13490dacccd1`，versionName `0.6.0-p6` / versionCode 8（`verify_apk.py ok:true`，APK 内含 `assets/filters/warm.cube`）。修复前初始构建 SHA-256 `3a0d0d64f27371416b87ca9e9e0a512afda609d6972f804bbd4d8368b98c6c6d` 已被替换。

## A. 基础链路

1. 安装 APK 后打开工作台，选中视频片段：工具栏出现「滤镜」按钮（无滤镜时不显示计数）；底部面板打开「滤镜与调色」，最大高度 ≤ 视口 42%/380px，**上方原生预览仍可见且不遮挡面板**；关闭面板后预览正常。
2. 逐个添加 6 个滤镜（基础调色/黑白/冷色调/暖调胶片/鲜明/暖调 LUT）：`effects[]` 出现对应 `fx_` 条目，默认参数与目录一致；添加后该预设从候选列表消失；全部添加后显示提示。重复添加被后端拒绝（`EDITING_FILTER_EXISTS`）。
3. 调整滑杆：基础调色 4 项（曝光 -2..2、对比度/饱和度 0..2、色温 -100..100，步进 0.05/1）与其余 strength 0..1；每次释放触发一次 `filter_update`，预览重建且画面变化；越界/未知参数被拒；开关切换立即生效并写入 `enabled`；移除后 effects 更新；片段条「滤镜」徽标显示数量。
4. 多滤镜叠加：按添加顺序生效（如 基础调色 + 暖调 LUT），移除中间一个后剩余顺序不变；禁用某滤镜后不参与渲染但保留在文档。
5. 草稿/持久化：首次滤镜操作自动创建草稿；撤销/重做恢复滤镜增删改；杀进程重进草稿与滤镜参数保持；导出/Agent 锁定期间面板按钮禁用。

## B. 预览/导出对拍（重点）

1. 准备 1–2 段视频（可复用 mock 流程生成时间线），分别应用：`color_correct`（曝光 0.5/对比度 1.2/饱和度 1.3/色温 20 或更明显参数）、`mono`（strength 0.5/1）、`cool_tone`、`warm_film`、`vivid`（0.6/1）、`warm_lut`（strength 0.5/1）；必要时对图片片段也加滤镜验证。
2. 暂停态选中同一帧：记录预览截图与当前 PTS；导出 720p 后用 ffprobe 确认时长/音轨，抽同一时间点帧，与预览截图和 **PC 参考**（用 PC `render_frame`/ffmpeg 对同一源帧应用同参数滤镜的输出，或 Python 参考计算）对比；记录每类滤镜的平均/最大通道差（0–255），特别检查是否存在系统性 linear/sRGB 差异（如整体偏亮/偏暗、对比度偏移）。
3. 若发现与 PC 参考存在明显色差：记录差值→判断是否 Media3 线性空间导致→在真机轮修复（例如矩阵空间转换/烘焙 sRGB LUT）后重新对拍，不带着问题留到下一阶段。
4. 导出过程中切换滤镜/调整参数应被锁定；导出完成后重新编辑再导出，确认草稿快照包含滤镜。
5. 检查导出 warning：无滤镜/暖 LUT 资产正常时 warnings 不含「资源缺失」；对含 `soft_blur` 的 PC 文档应出现「暂不支持的滤镜已跳过」而非崩溃。

## C. 兼容与异常

1. 用 PC 生成含 6 个滤镜的有效 `project.json` 导入/替换草稿后打开工作台：不报校验错、滤镜显示并可继续编辑；含未知 PC 效果库类型时显示为不可调条目且保留。
2. 图片片段（image 素材）添加滤镜：预览/导出正常（若 Media3 图片输入不支持 per-item effects，记录现象并改为阶段限制）。
3. 性能：连续拖动色温/饱和度滑杆，预览重建无持续卡顿；多片段/多滤镜（如 3 个 vivid/warm_lut）首帧延迟记录；检查内存/GPU 无异常。
4. R8 包自检：应用启动、工作台、滤镜面板、预览、导出全链路通过；确认 `assets/filters/warm.cube` 可读取（日志无资源缺失 warning）。

## D. 清理与报告

- 删除测试项目、恢复 `model_settings.enc`（校验 sha256 与备份一致）、删 `.bak`、停 mock 云端、移除 adb forward/reverse、强停应用、清 crash buffer。
- 将真机结果（截图/对拍差值/任何修复）写入 `phase6-report.md` 并更新 README；未 commit，`main` 不动。
