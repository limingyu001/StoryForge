# P10 贴纸/图片叠加真机验收清单（已完成）

设备：Xiaomi 23117RK66C（manet），Android 16 / API 36（serial 11ada726）。验收前备份 `files/storyforge/model_settings.enc` 为 `.bak`，结束恢复并校验 SHA-256，删除 `.bak`；删除全部测试项目，仅保留用户项目 `project_ac040235aa4d`；移除 adb forward、强停应用、清理 logcat/WebView Crashpad；`main` 未动，未 push。

执行状态：**2026-12-28 已在设备 11ada726 按本清单完成全部项**，探针数据、对拍统计与清理记录见 `phase10-report.md` 第 4–5 节。

最终验收 APK（已安装真机复测）：`android/dist/StoryForge-Android-Lite-debug.apk`，53,799,089 bytes（51.31 MiB），SHA-256 `fe2a158e85a4e1a300bdbb59023d099f3ed5c186995c19b8606c1f1b17ac0ae4`，versionName `0.10.0-p10` / versionCode 12（`verify_apk.py ok:true`）。

## A. 面板与编辑交互

1. 未选中工具栏出现「贴纸」；阶段标签 P10；点击打开「添加贴纸」面板（标题正确，max-height=368px，sheet top=696 > 预览 bottom=393，原生预览保持可见且 READY）。（通过）
2. 贴纸列表仅列出图片素材（acc_base.png/acc_sticker.png），GIF（acc_anim.gif）被过滤；无图片素材时显示空提示（代码路径，设备未单独建空图片项目）。点击贴纸卡以当前播放头附近空位添加（默认 3000ms），生成 O1 轨条目并选中，预览重建 READY，工具栏显示编辑贴纸/复制/删除/取消选择。（通过）
3. 「编辑贴纸」面板：标题正确、top=507（预览 bottom=393）、预览 READY；3 fit 选项、4 混合选项、2 个时间数字输入、5 个变换滑杆；修改后「取消」不改文档（undo 不变）。（通过）
4. 参数应用：fit=填满裁切(cover)、blend=叠加(overlay)、start=400ms、duration=2600ms、x=120、y=-40、scale=0.85、rotation=18°、opacity=0.8；草稿读回一致，O1 徽标更新「填满裁切」「叠加」，预览 READY。（通过）
5. 时间线裁剪：选中贴纸显示左右把手；右把手左拖 52px → start 400/dur 1600；左把手右拖 26px → start 900/dur 1100；撤销/重做恢复正常。（通过）
6. 复制/删除：复制新增条目（新 id，start 3000/dur 2600，总数 2），删除副本恢复 1 条；撤销删除恢复 2 条、重做恢复 1 条；预览 READY。（通过）
7. 撤销/重做：应用、裁剪、复制/删除多步后撤销/重做状态与草稿一致。（通过）
8. 导出锁定：开始导出时显示「正在导出，编辑已暂时锁定」，工具栏 6/6 禁用；导出完成后草稿贴纸字段未变。（通过）
9. 杀进程恢复：`am force-stop` 重启进入工作台，草稿 `drf_c4d5ffe90172` 保留贴纸字段（含未知 transform 字段），O1 条目/徽标恢复，预览 READY。（通过）

## B. 校验、兼容与 PC 契约

1. 16 类非法输入经工作台 API 全部 422 且文档/undo 不变：GIF 添加、非法 fit/blend/transform 添加、负/字符串时长、同轨重叠、缺 asset_id、未知 asset、非法 fit/blend 更新、字符串时长/transform/fit、opacity 越界、负起点。（通过，见报告 4.3）
2. 未知字段保留：`update_overlay` 传入 `transform.custom_from_api` 后与既有 transform/fit/blend/时间字段并存；投影与草稿读回保留。（通过）
3. 不支持混合模式：写入 `blend_mode="difference"` 成功，导出 warnings 为「暂不支持混合模式 difference（acc_sticker.png），已按 normal 处理」，对拍结果等同 normal。（通过；其余 7 种未逐一真机导出）
4. 最终草稿经 PC `validate_editing_document.py` 返回 `ok:true, schema_version:"1.7", tracks:3, items:2, clip_items:1, text_items:0, assets:3`。（通过）
5. 阶段限制（GIF/视频/art_text、叠加 effects、变换关键帧、UI 滑杆范围简化、跨多 overlay 轨、超出主轨时长）见报告第 6 节，均为范围外/待补测，未写成已通过。

## C. 渲染探针、预览/导出对拍与构建

1. 先行 GL 探针（前端改造前）：multiply+contain+旋转/缩放/透明度贴纸在 CompositionPlayer 预览 READY（warnings=0、seek 1000ms PTS 正确）且导出 `rnd_b035cf0d5aaa` 成功；1000/2000ms overlay 区 vs PC 期望 mean_abs 1.329、p95 3.0；300/2700ms 无贴纸残留。（通过）
2. 验收导出（4 种混合 × 3 种 fit）全部成功、warnings=[]：normal+contain `rnd_c89a90b9f28e`（全图 1.857 / overlay 1.560）、multiply+cover `rnd_c7151bc0ec0d`（1.990 / 1.381）、screen+original `rnd_d42250a8ecd6`（1.374 / 2.136）、overlay+contain `rnd_133f70dcf1e8`（1.400 / 1.396）；p95 overlay ≤5.262、bias -0.945..-1.147；垂直翻转对照 52.6–64.4 确认方向。（通过；cover 首次对拍失败后修复两阶段 fit 裁切并复测通过，见报告 4.6）
3. ffprobe（overlay+contain）：H.264 1280×720 30fps 90 帧 3.000s + AAC 132 帧 3.033s。（通过）
4. 预览 vs 导出（最终 overlay+contain，1000ms）：截图 Display P3→sRGB 裁剪 1370×770 缩放 1280×720 对比导出帧：mean_abs 1.154、p95 3.0。（通过）
5. 单测全绿 **78/78**、`vue-tsc` 通过、干净构建 APK `verify_apk.py ok:true`、最终安装包 versionName `0.10.0-p10` / versionCode 12；最终包复测导出 `rnd_74e0d29a3341` 成功（507,058 B，warnings=[]，overlay 1.396）。（通过）

## D. 清理与报告

- 删除测试项目 `project_cb804668c8de`、`project_d7501fe98084`，仅剩用户项目 `project_ac040235aa4d`；恢复 `model_settings.enc` 并校验 SHA-256 `e587a50f…`，删除 `.bak`；移除 adb forward、强停应用、清理 logcat/Crashpad；忽略目录 `android/dist/p10-probe`、`android/dist/p10-ref` 移到回收站。
- 真机结果写入 `phase10-report.md` 并更新 `README.md`；按约定提交 `feat(android-lite): P10 贴纸/图片叠加`，未 push，`main` 未动。

## E. 未验证/待补测

- GIF/视频/art_text 叠加（本期不支持；仅验证了名称含 .gif 的添加拒绝与 difference/不支持混合的渲染回退 warning；内容头 GIF 伪装扩展名、PC 文档含 art_text/视频叠加的渲染跳过 warning 未真机逐项测）。
- darken/lighten/color-dodge/color-burn/hard-light/soft-light/exclusion 其余 7 种 PC 混合模式的回退 warning（代码统一处理，未逐一真机导出）。
- UI 面板未逐一真机点击验证 4 种混合/3 种 fit 组合的导出（面板应用验证了 cover+overlay；其余组合经 API 更新同一字段并导出对拍）；变换滑杆范围外数值、anchor 非 center UI 编辑。
- 多 overlay 轨/多贴纸条目叠加链、贴纸超出主轨时长、portrait/square 画幅、其他 Android 版本/GPU 与 HDR。
- 预览连续播放帧率/性能与拖动 scrub 手感受（仅验证 READY/seek 1000ms/截图）。
- Agent 专用 overlay 工具与 `add_item kind=overlay`（未新增；工作台 API 已支持）。
