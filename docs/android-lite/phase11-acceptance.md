# P11 变换关键帧真机验收清单（已完成）

设备：Xiaomi 23117RK66C（manet），Android 16 / API 36（serial 11ada726 / transport 5）。验收前备份 `files/storyforge/model_settings.enc` 为 `.bak`，结束恢复并校验 SHA-256，删除 `.bak`；删除全部测试项目，仅保留用户项目 `project_ac040235aa4d`；恢复 `screen_off_timeout=600000` 与 `svc power stayon false`，移除 adb forward、强停应用、清空 logcat；`main` 未动，未 push。

执行状态：**2026-12-28 已在设备 11ada726 按本清单完成全部可执行项**，实测数据与对拍统计见 `phase11-report.md` 第 3–5 节；未执行/待补测项见第 E 节。

最终验收 APK（已安装真机复测）：`android/dist/StoryForge-Android-Lite-debug.apk`，53,839,385 bytes（51.35 MiB），SHA-256 `eea29e10cb4d39b19f7bf454ef42b081d46a1c2c9b7f6eebceef2930a6008378`，versionName `0.11.0-p11` / versionCode 13（`verify_apk.py ok:true`）。

## A. 面板、编辑与手势

1. 选中视频/图片 clip、文字、贴纸的工具栏均出现「变换」按钮（受 `canEditNow` 约束）；音频 clip 不显示（代码路径，未建音频项目单独点测）；`App.vue` 阶段徽标 P11、项目页副标题 P11、版本 `0.11.0-p11`/13。（通过）
2. 「变换」面板：标题正确、`maxHeight=368px`、sheet top=507 CSS > 预览 host bottom=392.8，原生预览保持 `READY/attached`；5 属性行（当前播放头求值回显）、4 缓动芯片、菱形状态（有帧 ◆ / 当前无帧 ◇）、关键帧时间条与时间/数值/删除编辑。（通过）
3. 编辑与关键帧：点 1500ms 菱形跳转播放头并回显数值；改值 95 + 选缓入后应用 → `x=[(0,0,linear),(1500,95,ease_in),(3000,0,linear)]`、undo+1、预览重建 READY；重置恢复 0/0/1/0/1 并清空关键帧；取消不改文档；Y 属性播放头处加帧（◆、1200ms、值 -3）再删帧（◇、无菱形）。（通过）
4. 关键帧拖动：最终包拖 opacity 1500ms 菱形到时间条 1200ms 位置 → 时间/数值输入 1200 / 0.5，应用后 `opacity=[(0,1),(1200,0.5)]`、顶层未知字段 `custom_top=keep-me` 保留。验收中曾发现拖动未扣 12px inset 落为 1220ms，已修复前端并重新干净构建复测为 1200ms。（通过）
5. 时间线 clip/text/overlay 有任意关键帧时显示「关键帧」徽标，三轨同时显示且不破坏裁剪把手/徽标布局。（通过）
6. 预览手势：① JS 派发 `sf-preview-transform`（dx .05/dy -.025/scale1.1/rotation10）在 1220ms 更新 x 关键帧 95→191、y 静态 -27、scale/rotation 在 1220ms upsert 且原帧保留、opacity 不新增、面板保持打开、预览 READY；② 原生单指 `adb input swipe 500 1000 700 1000 500`（预览区）触发 x 关键帧 191→472.4129（+281.4≈200/1370×1920）、undo+1、预览 READY。③ 原生双指捏合/旋转未做多点触控真机验证（见 E）。（部分通过）
7. 导出锁定：UI 开始导出后 120ms 内出现「正在导出，编辑已暂时锁定」，工具栏 7/8 禁用（「取消选择」设计保持可用），导出按钮变「导出中…」+「取消导出」；完成后锁消失、0 禁用。（通过）
8. 杀进程恢复：`am force-stop` 重启进入工作台 → stage P11、草稿 `drf_79ecc67ff3ed` 保留、undo 13、clip 静态变换/关键帧/顶层未知字段保留、三轨徽标与预览 READY 恢复。（通过）

## B. 校验、兼容与 PC 契约

1. 22 类非法 `transform` 输入经工作台 API 全部返回 422 且文档/undo 不变：非对象/缺字段/opacity/scale/rotation/x/anchor 越界或类型、keyframes 非对象/未知属性/非数组、帧非对象、at_ms 字符串/负数/超时长/重复/乱序、value 字符串/越界、easing 非法、201 帧超过上限、text/overlay 越界。（通过，见报告 4.4）
2. 未知字段保留（API/后端）：`custom_top="keep-me"` 与帧内 `custom_frame="keep-frame"` 写入、投影读回、后续部分更新 `{x:22}` 均保留；null 重置清空关键帧回默认 transform；裁剪到 1000ms 丢弃 2500ms 帧（剩 0/800ms）。（通过）
3. PC Pydantic 校验（`validate_editing_document.py`）：真机 A/B/C/D 四个草稿均返回 `ok:true, schema_version:"1.7"`（D 含 clip+overlay+text 与未知字段）。（通过）
4. 阶段限制（视频片段未单独真机对拍、UI 丢失帧内未知扩展、文字结构指标非像素对拍、原生双指手势未测等）见报告第 6 节，均未写成已通过。

## C. 预览/导出对拍与构建

1. 片段关键帧 A（V1 图片 3000ms，5 属性关键帧 + 4 缓动）：导出 `rnd_5dd05629eded` 成功、warnings=[]；9 个时间点与 PC 参考 mean_abs 0.058–3.426（p95 0–13，bias -0.795..1.331）；1500ms 对未变换源 mean_abs 92.936；修复宽高比旋转与 opacity 预乘后通过。（通过）
2. 叠加关键帧 B（x/y/scale/rotation/opacity 关键帧，fit=contain、blend=normal）：导出 `rnd_a244e805a90c`（963,832 B，warnings=[]）；7 个时间点 mean_abs 1.995–4.100（p95 11–15，bias -0.382..0.186）；P10 静态回归 `rnd_e95f608303f7` 1000ms mean_abs 3.218（p95 13、bias 0.019）。（通过）
3. 文字关键帧 C（洋红背景块“P11”）：导出 `rnd_9698ee36da50`（655,879 B，warnings=[]）；7 个时间点质心误差 1.0–1.5px、面积随 scale²（低透明度阈值少计 5.6%，其余 ≤2.5%）、PCA 角度随旋转（实测略低 0–3.2°）、平均 G 通道随 opacity 1→0.6→1 由 5→55→9。（通过，结构指标）
4. 综合 D 预览 vs 导出：导出 `rnd_2885dc8aef71`（1,863,958 B，warnings=[]）；工作台 seek 1000ms PTS=1000/READY，截屏 P3→sRGB 裁剪 x=35,y=690,1370×770 缩放 1280×720 vs 导出 1000ms 帧 mean_abs 6.292、p95 18、bias 0.323；最终包 UI 导出 `rnd_8d9ce2e7d91a` 1,303,165 B warnings=[]。（通过）
5. 单测 **84/84**、`vue-tsc` 通过、干净构建 `build_android.ps1 -Clean` 通过、`verify_apk.py ok:true`、最终 APK versionName `0.11.0-p11` / versionCode 13，安装真机复核并完成导出与杀进程恢复。（通过）

## D. 清理与报告

- 删除测试项目 `project_d3d5f57d3ae3` / `project_3b7a57a9e3c6` / `project_683b31c9eda7` / `project_f67843b601c4`，仅剩用户项目 `project_ac040235aa4d`；恢复 `model_settings.enc` 并校验 SHA-256 `e587a50f…`，删除 `.bak`；恢复屏幕超时 600000、stayon false；移除 adb forward；强停应用；清 logcat；删除本地忽略测试目录 `android/dist/p11-test`。
- 真机结果写入 `phase11-report.md` 并更新 `README.md`；按约定提交 `feat(android-lite): P11 变换关键帧`，未 push，`main` 未动。

## E. 未验证/待补测

- 视频片段（非图片）变换关键帧单独真机导出对拍；视频片段叠加变速/变速曲线时 effect 时间戳基准。
- 原生双指捏合/旋转多点触控实测（仅前端事件路径与原生单指 swipe 已验证）。
- 文字与 PC `text_render.py` 像素级对拍；动画文字长时性能/内存；`text.style.animation` 未渲染。
- 叠加 multiply/screen/overlay 与关键帧组合的逐一导出；多 overlay 轨/多贴纸动画；GIF/视频/art_text；叠加层 effects。
- UI 变换面板应用后帧内未知扩展字段保留（当前仅 transform 顶层未知字段保留）；关键帧时间输入框直接编辑；200 帧上限 UI 提示；Agent 锁定期间面板禁用；portrait/square、其他 Android/GPU 与 HDR；连续播放帧率与内存；预览对拍 6.292 的差异归因。
