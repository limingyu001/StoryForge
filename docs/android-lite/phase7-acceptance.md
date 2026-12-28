# P7 文字/字幕样式 v1 真机验收清单（已完成）

设备：Xiaomi 23117RK66C（manet），Android 16 / API 36（serial 11ada726）；模拟云端 + 假 Key；测试前备份 `files/storyforge/model_settings.enc` 到 `files/model_settings.enc.bak`，测试结束恢复并清理测试项目/端口转发/强停/清 crash buffer。不要动用户项目 `project_ac040235aa4d`。

执行状态：**2026-12-28 已在设备 11ada726 按本清单完成全部项**。真机验收中发现并修复了 `update_text` 未转发 `text_style` 字段的问题（`EditingWorkbenchService.kt`），修复后重新运行全量单测（55/55）并干净重建最终验收 APK。完整结果、对拍数据与清理记录见 `phase7-report.md` 第 5 节。

最终验收 APK（已安装并真机复测）：`android/dist/StoryForge-Android-Lite-debug.apk`，53,671,017 bytes（51.18 MiB），SHA-256 `b0ab4041bd7d9db68a28e57b1972721cd2baf2fc29e6274f7d0d0a53064ab87f`，versionName `0.7.0-p7` / versionCode 9（`verify_apk.py ok:true`）。首次构建 SHA-256 `764f774015b0771dc50630f53b81766159bbad3db47c74ba13830c623a9a22d1`（含上述修复前）已被替换。

## A. 面板与编辑交互

1. 选中文字/字幕条目，工具栏出现「样式」；打开「文字样式」底部面板，最大高度 ≤ 视口 42% / 380px，**上方原生预览保持可见且不遮挡**；关闭面板后预览恢复。
2. 面板包含 3 个内置模板（经典字幕 / 黑底字幕 / 金色标题）、字号、字体粗细、填充颜色与透明度、描边颜色/宽度/透明度、阴影颜色/透明度/模糊/水平/垂直偏移、背景颜色/透明度/内边距、对齐与锚点（左/中/右）、行高、安全区宽度；底部为「应用」「取消」。
3. 选择模板只更新面板草稿并高亮，不改文档；「取消」/关闭丢弃草稿且不产生操作；「应用」调用 `update_text` 写入 `text.style`（undo+1）并触发预览重建，面板保持打开且草稿刷新为已应用值。
4. 手调各控件后应用，`font/fill/stroke/shadow/background/position/alignment/line_height/max_chars_per_line/safe_area` 字段正确写入且保留未改字段、位置与未知字段；越界/非法颜色/非法锚点/非法对齐/字号 0/描边负值/阴影模糊 >64 被拒（`EDITING_VALIDATION_FAILED`），非对象 `text_style` 被拒（`EDITING_OP_INVALID`）；拒绝后文档不变。
5. 应用到字幕与标题文字条目；共享 `style_id` 条目解析正确；杀进程重开后草稿样式与共享引用保留；导出/Agent 锁定期间工具栏「样式」入口禁用，面板控件绑定 `canEditNow`。

## B. 渲染/导出对拍

1. 预览各模板：字号/字重、填充色、描边、阴影偏移、半透明圆角背景、长文本按安全区宽度自动换行、文字对齐与块锚点（左锚点标题）、多行间距均符合预期且预览 READY。
2. 导出带字幕成片与无字幕基线：ffprobe 校验时长/编码/帧数；抽 0.5s / 2.2s / 3.8s / 5.0s 帧，与 PC `text_render.render_text_block` 同参数合成参考对比（文字 mask bbox/质心、背景框 bbox、换行行数与行带、填充/描边/背景颜色）。
3. 预览截图（Display P3→sRGB）与导出同帧对比 mean_abs 记录；确认无系统性样式差异。
4. 导出完成后草稿经 PC Pydantic `validate_editing_document.py` 校验通过。

## C. 兼容、性能与构建

1. PC 文档（含 3 个模板样式、共享 `text_styles` 与动画等扩展字段）导入/读取无校验错误；未知/扩展样式字段保留。
2. 长文本换行与安全区、空行/显式换行行为与 PC 一致（单测 + 真机导出）。
3. 干净构建 APK，`verify_apk.py ok:true`；R8 包真机启动、工作台、样式面板、预览、导出全链路通过。
4. 单测全绿（55/55）、`vue-tsc` 通过、PC 文档校验通过。

## D. 清理与报告

- 删除测试项目、恢复 `model_settings.enc`（校验 sha256 `e587a50f3f81a7caccf796b0935110fa3c74ca25c02bdbf928b1e5f6afe1959d`）、删 `.bak`、停 mock 云端、移除 adb forward/reverse、强停应用、清 crash buffer；确认仅剩用户项目 `project_ac040235aa4d`。
- 真机结果、对拍数据、验收中修复写入 `phase7-report.md` 并更新 `README.md`；未 commit，`main` 不动。
