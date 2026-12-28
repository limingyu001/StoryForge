# P8 变速曲线报告（真机验收通过）

日期：2026-12-28  
分支：`android-lite`（独立 worktree `E:\Project\claude\Storyforge\Storyforge-android-lite`，未 commit，`main` 未改动）  
状态：**代码、单元测试、PC 契约校验、干净构建与 Android 16 真机验收全部完成**（清单见 `phase8-acceptance.md`，结果见第 5 节）。版本：`0.8.0-p8` / versionCode 10。

## 1. 范围（沿用路线图 P8）

- 变速曲线：读写 PC 契约 `ClipItem.speed_curve`（`points[{at,speed,easing}]`，2–32 点，首末 0/1，严格递增，speed 0.1–10，easing `linear/ease_in/ease_out/ease_in_out`），与 P5 匀速 `speed`（0.25–4.0×）共存。
- 4 个内置预设：匀速（平面 2 点曲线）、慢入快出、快入慢出、慢-快-慢；与 PC `SPEED_PRESETS` 完全一致。
- 2–8 点自定义曲线面板：曲线图、点位置/速度/缓动编辑、添加/删除控制点、双击加点/拖动圆点；整体倍速滑杆与快捷倍速；面板内片段时长即时更新。
- 时长按 PC 积分公式：曲线文档 `floor(source / (speed × curveArea) + 0.5)`；写入/清除曲线、基础倍速变化、分割/裁剪/复制/字幕映射均使用曲线时长与积分映射。
- 预览与导出共用自定义 Media3 `SpeedProvider`：按源时间分段常数逼近 PC 曲线，同时驱动视频与音频；保留 P5 匀速 `ConstantSpeedProvider`。
- 不在本阶段：变速保调（默认 `shouldMaintainPitch=false`，与 P5 一致）、速度曲线关键帧（曲线本身即点集）、音频 EQ/淡入淡出/包络（P9）。

## 2. 实现内容

### 2.1 曲线数学与校验（`editing/SpeedCurveSupport.kt`，新增）

- 数据模型与 PC `schema.py/speed.py` 对齐：`CurvePoint(at, speed, easing)`、`Curve`；三次缓动 `applyEasing`（linear/ease_in/ease_out/ease_in_out）；`speedAt` 分段求值；`curveArea` 每段 Simpson 16 步积分；`curveProgress` 由时间线进度求源进度；`timelineProgressForSource` 40 次二分反解；`sourcePositionMs` / `timelineLocalMs` 与 PC 同名函数一致。
- 时长：曲线使用 PC `floor(source/(speed×area)+0.5)`；无曲线保留 Android P5 的 `ceil(source/speed)`，保证匀速旧行为不回归。
- 校验 `validateCurve`：非对象/缺 points/点数非 2–32/点非对象/at 非数字或越界/speed 非数字或不在 0.1–10/easing 非法或 null/首末不满足 0、1/排序后不严格递增均报 issue；未排序输入按 PC 规则排序后校验（PC Pydantic 会排序）；未知曲线/点字段保留；`normalizeCurve` 仅排序并补默认 `easing=linear`。
- 切分 `sliceCurve`：镜像 PC `speed.slice_speed_curve`——在归一化时间线进度处插值边界速度/缓动，切出左右两段并各自重归一化到 0–1，保留未知字段。
- Media3 分段 `playbackSegments`：把时间线进度曲线转成源时间分段常数；每步速度取该时间线区间曲线平均速度 `ΔsourceProgress×area/ΔtimeProgress`，因此无论步数多少总时长都精确复现 PC 的 `source/(speed×area)`；步数 `clamp(sourceMs/100,16,64)` 平滑曲线并控制音频变速调用次数。
- 预设目录 `presetCatalogJson()` 由工作台 API 下发。

### 2.2 编辑校验、投影与操作

- `EditingSupport.itemDurationMs` 委托 `SpeedCurveSupport.durationMs`，所有序列/条目时长、重叠校验自动曲线感知。
- `EditingSupport.validate` 校验 `clip.speed_curve`（对象或 null）；不影响未知字段与 PC 扩展字段。
- `EditingSupport.projection` 为 clip 返回归一化 `speed_curve`（无则 `null`），前端面板读取当前曲线。
- `TimelineEditor`：
  - `updateItem` 支持 `speed_curve`（含 null 清除、排序/补默认 easing、非法值拒绝），非对象抛 `EDITING_OP_INVALID`；与 `speed` 同时更新时原子写入。
  - 新增 `setPlayback(itemId, speed?, speedCurve?, hasSpeedCurve, updatedBy)`（ripple=true）；原 `setSpeed` 保留；`addClip` 增加可选 `speedCurve`（Agent add_item 也转发 `speed_curve`）。
  - `splitItem` 按曲线源位置切分（`sourcePositionMs`）、切分曲线、左右时长由各自曲线计算、保持后续 ripple 与系统字幕同步。
  - `trimClip` 保留曲线；图片/裁剪时间换算改用 `effectiveSpeed = speed×area`；左右时长由曲线重算。
  - `generateSubtitles` 使用 `timelineLocalMs` 把源台词区间映射到曲线后的时间线。
  - `duplicateItem/reorderMainTrack/applyShotsList` 通过统一时长函数自动曲线感知。
- `EditingWorkbenchService`：
  - `speed` 操作扩展为可只带 `speed`、只带 `speed_curve`（null 清除）或两者；新增 `speed_curve` 别名操作；缺少两者返回 `EDITING_OP_INVALID`；`speed` 非数字/越界拒绝。
  - `GET /workbench` 增加 `speed_curve_presets`（4 个预设 id/label/description/curve）。
- `AgentManager` add_item 转发 `speed_curve`；通用 update_item 原本即透传 params，因此 Agent 也能读写曲线。

### 2.3 渲染（`render/CompositionBuilder.kt`）

- 新增 `CurveSpeedProvider`（`SpeedProvider`）：由 `playbackSegments` 构造源时间起点/速度数组，`getSpeed` 二分查找所在段，`getNextSpeedChangeTimeUs` 返回下一个严格大于 timeUs 的段边界或 `TIME_UNSET`。
- `speedProviderFor`：曲线存在时构造分段 provider；若所有段速度一致则退化为 `ConstantSpeedProvider`（平曲线/等效 1× 不额外变速）；无曲线沿用 P5 匀速。V1 视频（含内嵌音频）与 A1 音频序列共用同一逻辑。
- 曲线片段时长使用 PC 公式计算 gap/ripple；曲线视频片段设置 `setFrameRate(30)` 上限，避免高倍速点产生过高帧率。
- 预览（`WorkbenchPreviewController`）与导出（`RenderManager`）继续共用 `CompositionBuilder`，无两套逻辑。

### 2.4 工作台 UI（`frontend/android/views/AndroidEditorView.vue` + `frontend/android/speedCurve.ts` 新增）

- 新增 `speedCurve.ts`：曲线求值/Simpson 积分/进度换源、时长、预设（4 个）、缓动标签、点增删与 0.1–10× 速度钳制。
- 选中视频/音频片段工具栏「变速」打开底部「变速」面板（紧凑高度 `min(42vh,380px)`，与滤镜/样式一致，**保留上方原生预览且不遮挡**）：
  - 模式切换：匀速 / 曲线；整体倍速滑杆 0.25–4× + 快捷 0.5/0.75/1/1.5/2×；实时显示片段时长（应用后时间线/后续片段立即 ripple 更新）。
  - 曲线模式：4 预设 + 重置；SVG 曲线图（对数速度轴 0.1–10×、网格/刻度、曲线路径、圆点）；双击图表加点、拖动圆点调整；控制点位置 1–99%、速度 0.1–10×、缓动 4 选 1；「添加控制点」（最多 8 个，到 8 禁用）与「删除控制点」（首末点禁用）；曲线平均倍速/整体倍速/播放范围摘要。
  - 草稿与已应用文档分离：选择预设/编辑点只更新草稿，不写文档；「应用变速」调用 `speed` 操作写入并关闭面板（保持 P5 应用后关闭交互）；「取消」/关闭/遮罩关闭丢弃草稿；全部控件绑定 `canEditNow`，导出/Agent 锁定期间禁用。
- 时间线片段徽标：有曲线显示「曲线」（基础倍速非 1 时附倍速），无曲线仍显示倍速。
- 裁剪手柄换算使用曲线平均速度；`WorkbenchItem/WorkbenchState` 增加 `speed_curve/speed_curve_presets` 类型。
- `App.vue` 阶段标签改 **P8**；`AndroidProjectView.vue` 文案更新；`build.gradle.kts` 版本改 `0.8.0-p8` / versionCode 10。

## 3. 单元测试与校验

- `vue-tsc --noEmit -p frontend/tsconfig.android.json`：通过。
- `:app:testDebugUnitTest`：**64/64 通过**（既有 55 + 新增 `SpeedCurveSupportTest` 9）：
  - `presetsMatchPcAreasSpeedsAndDurations`：4 预设面积/速度/源进度/6000ms 时长与 PC 一致（1/1.125/1.125/1.38 → 6000/5333/5333/4348）。
  - `linearRampMatchesPcMathAndSourceMapping`：线性斜坡面积 1.25、speedAt/curveProgress/反解/源时间映射/倍速叠加。
  - `durationUsesCeilForUniformAndPcRoundForCurve`：无曲线 ceil 与曲线 PC round 的 1ms 差异及平曲线 1.5× 示例。
  - `validationNormalizesAndRejectsInvalidCurves`：未排序/缺省 easing/未知字段归一化；15 类非法输入（缺失/点数 1 与 33/非对象点/越界/非法 easing/null/首末/重复/字符串数字）拒绝。
  - `sliceCurveMatchesPcAndPreservesExtras`：0.4 切分面积/控制点/缓动与 PC 一致，0.5 切分、未知字段保留、null 返回。
  - `playbackSegmentsReproducePcDurationAndShape`：段起点严格递增、首末速度形状、积分回算时长误差 <3ms、空曲线。
  - `timelineUpdateRipplesProjectsAndClearsCurve`：应用曲线 ripple/投影/未知字段保留、改基础倍速保留曲线、清除回匀速、非法拒绝且文档不变、损坏文档校验报错。
  - `splitClipSlicesCurveAndRipplesFollowingItems`：曲线片段分割源点 3000ms、左右曲线有效、总时长守恒（±2ms）、后续 ripple 与校验。
  - `trimAndSubtitleMappingUseCurveDuration`：曲线裁剪保留曲线并重算 2174ms、后续 ripple；generateSubtitles 按 `timelineLocalMs` 映射。
- PC Pydantic：`validate_editing_document.py` 对含 4 点曲线文档 `sf_p8_test_doc.json` 与真机编辑后拉取草稿 `sf_p8_draft_final.json` 均返回 `ok:true, schema_version:1.7`。
- **最终干净构建 APK**：`scripts/android/build_android.ps1 -Clean -Python <main/backend/.venv python>` 成功；`verify_apk.py ok:true`；APK **53,708,993 bytes / 51.22 MiB**，SHA-256 `37e1eea153da74ea0b1374a6550c4fa7acda5aa18fa1f523ee204f198dfc5c97`，versionName `0.8.0-p8` / versionCode 10（真机 `dumpsys package` 确认），dex 1、arm64-v8a。

## 4. 改动文件

- Android 新增：`editing/SpeedCurveSupport.kt`、测试 `SpeedCurveSupportTest.kt`。
- Android 修改：`editing/EditingSupport.kt`、`editing/TimelineEditor.kt`、`editing/EditingWorkbenchService.kt`、`render/CompositionBuilder.kt`、`agent/AgentManager.kt`、`app/build.gradle.kts`。
- 前端新增：`frontend/android/speedCurve.ts`；修改：`frontend/android/views/AndroidEditorView.vue`、`frontend/android/App.vue`、`frontend/android/views/AndroidProjectView.vue`。
- 文档：本文件、`phase8-acceptance.md`、`README.md`。

## 5. 真机验收结果（2026-12-28，设备 11ada726）

环境：Xiaomi 23117RK66C（manet）/ Android 16 / API 36；模拟云端 `scripts/android/mock_cloud.py`（`SF_MOCK_DELAY=1`，8089，adb reverse + 假 Key）；测试项目 `project_d34ead23de4d`（P8变速曲线测试，demo.mp4 20s 源导入 0–6000ms 单片段，草稿 `drf_2795e9710686`）。测试 APK 为最终包 `37e1eea1…c5c97`。demo.mp4 源画面为彩条+时间码+移动图形（15fps，含音频）。

### 5.1 面板与编辑交互（全部通过）

- 选中片段工具栏「分割 删除 复制 滤镜 变速 音量 取消选择」；打开「变速」底部面板：标题「变速」，sheet class `wb-sheet-speed`，曲线模式 top=507 / bottom=875 / height=368，`max-height=368px`（视口 875×42%），预览 host top=143–393 未被遮挡，面板打开及切换曲线模式时原生预览保持 `attached=true READY`（durationMs=4347/6000），关闭后恢复。
- 匀速模式：模式按钮「匀速/曲线」、整体倍速滑杆 min=0.25/max=4/step=0.05、快捷 0.5/0.75/1/1.5/2×、片段时长 6.00s、底部「应用变速」「取消」；曲线模式：5 个预设按钮（匀速/慢入快出/快入慢出/慢-快-慢/重置）、SVG 曲线图（2 个初始圆点、网格/刻度/路径）、控制点 1/2、位置/速度/缓动行（线性/缓入/缓出/缓入缓出）、添加/删除控制点、摘要与时长。
- 预设选择 + 取消：选「慢-快-慢」后草稿变为 4 点、片段时长 4.35s、平均 1.38×、播放范围 0.60×–1.80×、预设高亮；文档仍 duration=6000/curve=null/undo=0；点「取消」面板关闭、文档不变、预览 READY。
- 应用预设：选「慢-快-慢」点「应用变速」→ 文档写入 4 点曲线、speed=1、duration=4348、undo=1、徽标「曲线」、面板关闭、预览 READY（durationMs=4347，重建 buildMs≈20ms、首帧≈201ms）。
- 自定义曲线：打开已曲线片段自动进入曲线模式（4 点）；选控制点 2/4 后把位置改为 40%、速度改为 2.40×、缓动改为「缓入」；「添加控制点」2→5、删除→4；连续添加至 8 个后「添加控制点」禁用；最终设置点 2(at=0.4,speed=2.4,ease_in) 应用后文档曲线为 `[0:0.6 ease_in_out, 0.4:2.4 ease_in, 0.65:1.8 ease_in_out, 1:0.6 linear]`、duration=3791、undo=2、预览 READY（durationMs=3791）。
- 校验拒绝（API 直调 `speed` / `speed_curve`）：点数 1、首/末非 0/1、重复 at、点速度 0.05、点速度 10.5、非法 easing、33 点、非对象 speed_curve（`speed` 与 `speed_curve` 两个 op 各测）均返回 **422**（数值/结构 `EDITING_VALIDATION_FAILED`，非对象 `EDITING_OP_INVALID`）；基础 speed=8 返回 422；缺少 speed 与 speed_curve 返回 `EDITING_OP_INVALID`；全部拒绝后文档未变。
- 别名/扩展/撤销重做：`speed_curve` op 写入带 `extra_curve` 与点级 `extra_point` 的慢入快出曲线 + speed=1.25 → duration=4267、投影保留扩展字段；`undo` 回到前态（duration=6000、redo=1），`redo` 恢复（extra_curve=keep、duration=4267）；UI 切「匀速」应用清除曲线（curve=null），再切「曲线」应用「慢-快-慢」并设整体倍速 1.0 恢复（duration=4348、speed=1、undo=6、预览 READY）。
- 匀速共存：UI 匀速模式设 1.5× → 草稿 4.00s，应用后 speed=1.5、curve=null、duration=4000、预览 READY（durationMs=4000）；随后恢复最终「慢-快-慢」1.0×（duration=4348、undo=8、预览 READY）。
- 预览播放：点击播放 1.2s 后 `isPlaying=true`、位置 0→842ms、lastFramePts 882ms、durationMs=4347、error=null；暂停后 READY。
- 导出锁定：通过 UI 点击「导出」→「开始导出 720p」；120ms 快照出现「正在导出，编辑已暂时锁定」，工具栏 6 个按钮全部禁用（分割/删除/复制/滤镜/变速/音量）；1.27s 完成恢复。
- 杀进程持久化：`am force-stop` 重启后草稿 `drf_2795e9710686` 保持 `slow_fast_slow` 曲线、duration=4348、undo=6、预览 READY（durationMs=4347）；重启入口阶段标签 P8。

### 5.2 预览/导出与 PC 参考对拍

- 预览定位（4 点慢-快-慢，速度 1.0）：`previewSeek` 400/1000/2000/3000/3900ms 均 READY、无 error，返回 `lastFramePtsMs` 425/1013/2025/3026/3922，seek 延迟 66–114ms。
- 导出：通过 UI 导出 `rnd_65ac2f1cf58e`（1,390,092 B，1.27s，warnings=[]，draft_id `drf_2795e9710686`，file sha256 `fe7514db5049a80a2bbdd02b044ed3e7882dd03e6ac9c9c73e40725e8458f19b`）；ffprobe：1280×720、H.264 90 帧、视频流 4.347456s、avg≈20.7fps、AAC 22050Hz mono 96 帧、音频流 4.414603s、容器 4.414603s（任务 `duration_ms=4368`）。
- 预览截图 vs 导出同帧（Display P3→sRGB，裁剪视频区 1370×770 后缩放对比）：425ms mean_abs **1.85**、1013ms **1.83**、2025ms **2.14**、3026ms **2.06**、3922ms **1.91**（max 52–86，p95 6–8），预览与导出一致。
- 视频帧与 PC 曲线源时间映射对拍（PC `source_position_ms` 计算期望源时间，抽取源视频同时间帧比较；每题 ±150/250/400ms 错误偏移平均绝对差 9–17/255）：

| 导出时间 | PC 期望源时间 | 正确源帧 mean_abs | 最近错误偏移 mean_abs |
|---|---|---|---|
| 0.0s（首帧） | 0.00ms | 1.15 | — |
| 0.4s | 248.71ms | 1.25 | ±150ms: 9.8 |
| 1.0s | 912.14ms | 1.26 | ±150ms: 9.3–10.1 |
| 2.0s | 2686.81ms | 1.56 | ±150ms: 14.3–14.5 |
| 3.0s | 4486.43ms | 1.53 | ±150ms: 16.0–16.1 |
| 3.9s | 5717.59ms | 1.35 | ±150ms: 15.0–15.6 |
| 4.2371s（末帧） | 5933.20ms | 1.46 | — |

  结论：源视频映射与 PC 曲线积分时间一致；慢入/中段快/慢出段均正确，首末帧无黑帧/错位。
- 音频同步（源音频解码 22050Hz，按 PC `source_position_ms`/曲线进度重采样生成期望参考，对比导出音频 RMS 包络）：
  - 全片包络相关系数 **0.9986**，最佳整体延迟 **20ms**（AAC/Sonic 管线延迟）。
  - 分段：0.6–1.4s corr 0.9994 lag 20ms；1.4–2.2s 0.9987/20ms；2.2–3.0s 0.9975/20ms；3.0–3.8s 0.9967/20ms；3.5–4.3s 0.9972/25ms → 无随时间累积漂移。
  - 有效音频尾部期望 4.31s vs 导出 4.35s；导出音频含 AAC 尾部/填充，音频流比视频流长约 67ms（见限制）。
- 真机编辑后的最终草稿 `sf_p8_draft_final.json` 经 PC `validate_editing_document.py` 校验：`ok:true, schema_version:1.7`（tracks 3、items 1、clip 1）。

### 5.3 验收发现

- 首次构建 APK 即通过全部 P8 验收项，未发现需要修改代码的问题；验收脚本准备阶段的一次「单点曲线」用例实际发送了合法 2 点曲线（已按合法平曲线处理），随后 12 类非法用例全部按预期 422 拒绝。

### 5.4 清理

- 删除测试项目 `project_d34ead23de4d`（DELETE 204）；项目列表与设备 `files/storyforge/projects/` 仅剩用户项目 `project_ac040235aa4d`（gqq口播）。
- 恢复 `files/storyforge/model_settings.enc` 自测试前备份并校验 sha256 = `e587a50f3f81a7caccf796b0935110fa3c74ca25c02bdbf928b1e5f6afe1959d`，删除 `.bak`。
- 停止模拟云端（8089），移除 adb forward 9222 与 reverse 8089，删除 `/data/local/tmp/sf_p8_test_doc.json`，强停 `com.storyforge.lite`，清空 logcat/crash buffer；应用进程不存在、无残留前台服务。

## 6. 遗留限制与后续

- 输出帧率为 Media3 原生 VFR（本次 90 帧/4.347s，avg≈20.7fps；曲线高倍速片段可能产生高于源 15fps 的帧率，已加 `setFrameRate(30)` 上限），与 P5 匀速的 VFR 行为一致；PC 侧固定 30fps 的导出帧数会不同，但时间线/帧内容映射一致。
- 音频由 Media3 `SpeedChangingAudioProcessor`（Sonic，`shouldMaintainPitch=false`，与 P5 匀速一致）处理；实测整体约 20–25ms 延迟且无累积漂移，导出音频流略长于视频流（AAC 尾部/填充）。本阶段不做音频保调/淡入淡出/包络（P9）。
- UI 曲线点上限 8（路线图 2–8），后端校验接受 PC 2–32 点；UI 点速度范围 0.1–10×，预设均在 2× 内。
- 曲线应用于图片片段只影响时间线时长（图片静态），不影响画面；文本/叠加条目无变速曲线。
- 无曲线匀速时长沿用 Android P5 的 ceil，曲线使用 PC round；切换曲线/匀速时可能因 1ms 取整差导致同源时长差 1ms。
- 本次未 commit，`main` 未改动；最终 APK 为 `android/dist/StoryForge-Android-Lite-debug.apk`（53,708,993 B，SHA-256 `37e1eea153da74ea0b1374a6550c4fa7acda5aa18fa1f523ee204f198dfc5c97`，`0.8.0-p8` / versionCode 10）。