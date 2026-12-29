# P15 基础编辑长尾真机验收清单（已完成）

设备：Xiaomi 23117RK66C（manet），Android 16 / API 36（serial 11ada726）。验收过程未修改 `model_settings.enc`；结束删除全部测试项目（仅保留用户项目 `project_ac040235aa4d`）；移除 adb forward、强停应用、清空 logcat 与 crash buffer；本地忽略目录 `android/dist/p15-test` 已删除；`main` 未动，未 push。  
执行状态：**2026-12-29 已在设备 11ada726 完成下列全部可执行项**，实测数据见 `phase15-report.md` 第 3–4 节；未覆盖项见第 E 节。

最终验收 APK：`android/dist/StoryForge-Android-Lite-debug.apk`，54,035,933 bytes（51.53 MiB），SHA-256 `12d942a007382a511d479fd90a04ecaa79d120a62374261fb67d01778dc354ee`，versionName `0.15.0-p15` / versionCode 16（`verify_apk.py ok:true`），已安装真机并完成最终 UI 导出 `rnd_2ca444fb42b7`。

## A. 基础编辑长尾 UI

1. 标记：时间线头部「标记」入口；按精确时间 1.5s 添加红标记（名称/颜色/备注）→ 投影含 `mkr_a9797dfa5778`、刻度尺彩旗位置正确；内联编辑改名称/颜色/备注/时间 2.25s → 旗位置与颜色同步；「在播放头添加」生成紫色标记后删除（2→1）；列表「跳转」与点击彩旗均改变播放头并同步原生预览（最终 APK B5 点击 500ms 标记：`READY`、`positionMs=500`、`lastSeekResultPtsMs=500`、`error=null`）。（通过；验收中修复跳转未 seek 问题并复测）
2. 轨道状态：点击轨标签打开「轨道状态」sheet，静音/独奏/隐藏/锁定开关与轨标签徽标 `静/独/隐/锁`、条目暗显、独奏提示；V1 锁定→标签「锁」/按钮「锁定 · 开」，解锁恢复；A1 静音→标签「静」、A1 条目 `is-dim`；A1 独奏→标签「独」、A2 条目 `is-dim`；隐藏 V1→标签「隐」、视频条目暗显、预览/导出显示「视频轨已隐藏，无法预览/导出」；隐藏 S1→预览 `READY/attached`、隐藏与可见导出帧差异 7959 像素 >30；取消隐藏恢复。（通过；验收中修复隐藏轨快速失败导出触发前台服务崩溃）
3. 复制/粘贴/复制到后/复制到末尾：工具栏「复制」→ 本地剪贴板；播放头 6000 点「粘贴到播放头」→ 新 blue 片段 start=6000/dur=3000、序列 9000ms、自动选中；再次粘贴同位置返回重叠错误条且不新增；「条目操作」sheet「复制到末尾」→ 新 red 片段 start=9000、序列 12000ms；工具栏撤销两次/重做一次/再撤销恢复 2 片段 6000ms ↔ 3 片段 9000ms。（通过）
4. 精确时间与裁剪：A1 BGM 起始时间 1.5s→0s 应用成功（`timeline_start_ms=0`、dur 4500）；blue 源入点 0.5s/源出点 2.5s 一次应用成功（`source_in_ms=500`、`source_out_ms=2500`、`duration_ms=2000`、序列 5000ms），撤销恢复 0/3000/dur3000/序列 6000；文字时长 3s→2s 应用成功（dur 2000），撤销恢复 3000。（通过；验收中修复未知素材时长导致裁剪失败）
5. 跨轨移动/新建轨道：选中 A1 BGM 点「新建音频轨并移动」→ 生成 A2、BGM 移至 A2、A1 清空；API 粘贴 BGM 到 A1 形成双音频轨并导出混音；最终 APK 选中 V1 视频片段时条目操作 sheet 不显示「新建视频轨并移动」并显示 P19 多视频轨限制说明；API 视频/图片跨到非首可见视频轨 422。（通过）
6. 波纹范围（简化）：条目操作 sheet 删除模式（波纹/留空）与波纹范围（本轨/全部轨）chips；选「波纹范围 · 全部轨」删除 red → blue start=0、贴纸 3500→500、文字 500 不变、sheet 关闭，撤销恢复 red@0/blue@3000/贴纸 3500；选「留空删除」删除贴纸 → 贴纸 0、文字 500 不变，撤销恢复贴纸 3500。（通过）
7. 撤销/重做与锁定：全部新 op 经草稿/历史持久化，撤销/重做与选区刷新正常；AI/导出锁定沿用既有 `canEditNow` 约束（未在本期重复触发 AI 任务锁定）。（通过/沿用既有）

## B. 接口、契约与校验（最终 APK）

1. 69/69 API 校验通过：31 类非法请求全部 422（marker/track_state/add_track/move/duplicate/paste/delete/trim 各类）且文档摘要不变；38 项有效/流程操作（标记 CRUD/排序/默认值、track_state patch/重置、锁定轨拒绝、duplicate end、视频轨限制与隐藏首轨后跨轨、paste/undo/redo、双入出点 trim、同轨精确移动、音频跨轨移动、波纹 lift/track/all 与撤销）通过。（通过，见报告 4.2）
2. PC Pydantic 校验（`validate_editing_document.py`）：真机草稿均 `ok:true, schema_version:"1.7"`（A 最终 assets 4 / tracks 5 / items 6；B/B5 assets 4 / tracks 6 / items 8）。（通过）
3. 单元测试 **135/135**（既有 116 + 新增 19：`LongTailEditingTest` 7、`TrackStateSupportTest` 12）；`npx vue-tsc --noEmit -p tsconfig.android.json` 与 `npm run type-check` 均 exit 0；干净构建 `build_android.ps1 -Clean` 通过、`verify_apk.py ok:true`。（通过）

## C. 渲染与预览/导出对拍

1. 多音频轨与静音/独奏：双 BGM 轨基线 `rnd_71c796cf80b8` RMS -19.96 dB；UI 静音 A1 `rnd_48004ecde3d7` RMS -26.00 dB；UI 独奏 A1 `rnd_7fafda2befe3` RMS -26.00 dB（单轨为双轨 -6.04 dB）；warning「音频轨已存在，已忽略旧版内置 BGM 开关」保留。（通过）
2. 隐藏字幕导出：字幕可见 `rnd_26ef3c0d7b5b`（579,298 B）vs 隐藏 S1 `rnd_3285139378cb`（566,972 B）；1.5s 帧差异 7959 像素 >30、mean_abs 0.794，背景颜色一致。（通过）
3. 隐藏视频轨失败路径：返回 failed 任务 `rnd_01c3fef8d2ee`（`RENDER_TIMELINE_INVALID`「视频轨已隐藏，无法预览/导出」），应用进程存活且无 crash；取消隐藏后预览恢复 `READY`。（通过；修复前台服务时序崩溃后复测）
4. 最终 APK UI 导出：B5 项目「导出 720p」→「开始导出 720p」，导出中按钮变「导出中…」并出现「取消导出」，生成 `rnd_2ca444fb42b7`（succeeded、669,044 B、duration_ms 9522、`warnings=[]`、`error=null`）；ffprobe 1280×720 H.264 285 帧 / AAC（format 9.545896s）。（通过）
5. 最终 APK 预览 vs 导出：500ms 预览截屏裁剪(35,690–1405,1460)缩放 1280×720 + Display P3→sRGB 后与导出 500ms 帧对比 **mean_abs 1.657、p95 2.25、>30 差异像素 0**（预览均值 [240.1,51.3,30.6] vs 导出 [239.0,49.0,29.0]）；含字幕项目 1500ms 对拍 mean_abs 1.748、p95 2.25。（通过）

## D. 恢复、构建与清理

1. 进程重启恢复：应用进程被系统重启后草稿 `drf_2a6444bc8d50` 保留（轨道状态、标记、片段、音频轨均恢复）；重新打开项目隐藏 V1 预览报错，取消隐藏后恢复 `READY`。（通过）
2. 干净构建 APK 54,035,933 bytes / 51.53 MiB，SHA-256 `12d942a007382a511d479fd90a04ecaa79d120a62374261fb67d01778dc354ee`，versionName 0.15.0-p15 / versionCode 16，`verify_apk.py ok:true`；`dumpsys package` 真机确认版本。（通过）
3. 清理：6 个测试项目全部删除，仅剩用户项目 `project_ac040235aa4d`；移除 adb forward；强停应用；清空 logcat/crash；删除本地 `android/dist/p15-test`；`main` 未动、未 push。（通过）

## E. 未验证/待补测

- 多视频轨叠层合成（P19）：仅验证非首可见视频轨移动/复制/粘贴被 422 拒绝及 UI 限制提示；已有文档中非首视频轨条目的预览/导出忽略行为未真机对拍。
- 独奏仅音频轨生效；视频/字幕/叠加轨 solo 仅持久化不改变画面；联动组与 `ripple_scope=linked` 未实现（linked 按 track）。
- 标记不参与预览/导出渲染；超出序列时长标记的 warning 未实现；marker.item_id 删除条目后引用残留与 PC 校验差异未单独验证。
- 多音频轨使用两条相同内置 BGM 验证混音/静音/独奏；未使用两个不同音频素材（上传接口仍不支持音频素材）；多音频轨与 P12 音频转场/包络/变速曲线组合未真机复测。
- 字幕/贴图移动到新建第二轨后的渲染未真机单独导出对拍（沿用既有全轨收集逻辑）；图片片段源入出点 UI 语义未单独真机验证。
- 未知素材时长下裁剪超出真实媒体时长后的导出行为未真机测试；UI 各锁定/独奏/隐藏组合按钮禁用态、极端输入边界、竖屏/其他机型/Android 版本未逐一验证；P14 分享/保存等回归未在本期重复执行。
