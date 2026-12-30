# P21 进入空间 · 第二期信息与状态报告（真机验收通过；头显 P21 注视待人工复测）

日期：2026-12-30  
分支：`android-lite`（独立 worktree `E:\Project\claude\Storyforge\Storyforge-android-lite`，基线提交 `b3d6bbd`；`main` 未改动，未 push）  
状态：**已实现并通过全量单元测试、类型检查、干净构建与 Android 16 真机手持模式验收；待补测项见第 7 节。** 版本：`0.21.0-p21` / versionCode 22。  
最终 APK：`android/dist/StoryForge-Android-Lite-debug.apk`，**57,437,631 bytes / 54.78 MiB**，SHA-256 `0551cad374b1eb6757d74a6a8d653fd3300eed45818acc067596c6cf8347fdf1`，`verify_apk.py ok:true`（arm64-v8a、dex 1、契约资产 4 项、debug 签名）。

## 1. 范围

- 打开素材进入舞台后，中央大屏右侧分析牌预留区显示只读分析信息牌：时长、分辨率、场景数、识别到的人声/画面一句话、分析状态；未分析明说「未分析」并显示「开始分析」按钮牌，点击走现有分析流程；分析中显示进度、失败/中断显示状态与重试按钮。
- 中央大屏下方 5 个按钮牌：返回素材墙、播放/暂停、开始自动剪辑、查看成片、打开项目编辑。
  - 开始自动剪辑走现有导演/剪辑 Agent 流程，空间内只发起任务。
  - 查看成片播放该项目最新已导出且文件存在的成片 MP4；无成片时置灰并写明「未导出」；与素材播放互斥共用唯一 `SpaceVideoPlayer`，播放/暂停控制当前活跃视频。
  - 打开项目编辑退出空间并进入现有 `AndroidEditorView` 编辑页。
- 右墙（`+X` 侧墙）状态板：显示空闲或正在处理项目数、项目名、阶段（分析中/剪辑中/导出中）与实时进度；状态来自现有分析任务、导演/剪辑 Agent 任务与导出任务，约每秒轮询刷新；注视/点按项目行跳到该项目首个素材并居中打开。
- 新按钮/分析牌/状态行沿用注视停留约 1.3 秒（手持点按），与播放/暂停、返回素材墙、门退出、回正牌、翻页、环绕切换共存。
- 本期未接 AI 语音对话、光球字幕与空间内剪辑（留第三期）。

## 2. 代码结构与文件

### 2.1 新增文件

- `android/app/src/main/java/com/storyforge/lite/space/SpaceState.kt`：纯状态模型与规则（`SpaceAnalysisPhase/Rules/SummaryParser`、`SpaceTaskStage/Item/Rules`、`SpaceRenderInfo`、`SpaceSnapshot`）。分析摘要只解析现有索引 JSON 的 `overall.one_line_summary` / `overall.summary` / `scenes[0].summary` / `duration_ms` / `stats.scene_count`；任务行最多显示 6 行并统计隐藏数量。
- `android/app/src/main/java/com/storyforge/lite/space/SpaceStateReader.kt`：同进程只读汇总器，遍历 `projects.listProjects()`，读取 `analysisRepository.listLatestRuns` + `getDocumentPayload(run,"overall")`（带 `runId:updatedAt` 摘要缓存）、`agentRepository.findActiveJobForProject`、`renderManager.listRenders`；成片筛选 `status == "succeeded"` 且 `resolveProjectFile(...).isFile`，按现有 createdAt 降序取最新。
- `android/app/src/test/java/com/storyforge/lite/space/SpaceStateTest.kt`：29 项（分析状态映射、摘要解析回退、任务规则、快照去重/截断等）。
- `docs/android-lite/phase21-report.md`、`docs/android-lite/phase21-acceptance.md`。

### 2.2 修改文件

- `space/FocusLayout.kt`：舞台按钮改为一行 5 个（`STAGE_BUTTON_ROW_V=-1.02`，统一 0.42×0.115m，`u=-0.88/-0.44/0/0.44/0.88`）；新增分析信息牌（`0.96, 0.06`，半尺寸 `0.175×0.225`）与「开始分析」按钮（`0.96, -0.245`，`0.32×0.09`）常量，均在原预留区 `[u=0.96±0.18, v=±0.30]` 内。
- `space/RoomSpec.kt`：新增右墙状态板（中心 `u=0,v=-0.26`，半尺寸 `0.95×0.52m`，避开 `v=0.70` 回正牌）、固定最大行高 0.15m 的状态行布局/命中矩形，渲染与命中共用。
- `space/GazeController.kt`：新增目标 `StartAnalysis/AutoCutButton/ViewRenderButton/OpenEditButton/StatusRow(projectId)` 与动作 `START_ANALYSIS/START_AUTO_CUT/VIEW_RENDER/OPEN_PROJECT_EDIT/JUMP_PROJECT`；按可用性启用分析/成片目标；状态行在墙面态与舞台态均按最近距离参与命中；新增 `openHero(..., reposition)`；非舞台按钮触发后抑制持续注视重复触发；保留 1.3s/点按与既有目标逻辑。
- `space/OverlayLayer.kt`：分析信息牌/开始分析按钮/5 个舞台按钮/状态板全部 Canvas 动态纹理（按状态键缓存，状态变化重绘）；新增剪裁、胶片、编辑、分析图标；置灰的查看成片显示「未导出」；状态板空闲/任务行绘制；释放全部新增纹理。
- `space/MediaLayer.kt`：`drawStage` 支持 `viewingRender/renderAspect`，成片帧可用时在中央大屏以 16:9 适配覆盖英雄素材区域并跳过原英雄绘制。
- `space/SpaceRenderer.kt`：消费状态快照、同步可用状态与状态行；执行新动作；成片与素材播放互斥切换（同一 `SpaceVideoPlayer`/`VideoTextureBridge`）；跳项目时切页、手持回正、按正面基重新放置舞台，跨项目时 `beginOpen` 避免旧项目环绕素材残留；状态板在墙面/舞台态均绘制。
- `space/SpaceActivity.kt`：后台单线程约每 1 秒读取状态快照（仅空间可见时轮询，暂停/销毁停止）；`requestStartAnalysis` 调用现有 `AnalysisManager.startAnalysis`（失败/中断用 force）或 `reindex`；`requestStartAutoCut` 调用现有 `AgentManager.startTurn`（复用现有预设提示词「按分析结果剪一个 15 秒左右的成片，并加上字幕」）；Toast 反馈；「打开项目编辑」`setResult` 回传项目 id 后结束。
- `agent/AgentRepository.kt`：新增只读 `findActiveJobForProject(projectId)`（查询 `director_jobs` 的 queued/running，不改 schema）。
- `MainActivity.kt`：空间以 `StartActivityForResult` 启动，收到项目 id 后通过现有 hash 路由 `#/projects/<id>/editor` 跳转现有编辑页（校验项目 id，页面未就绪时延后到 `showContent` 执行）。
- `frontend/android/App.vue`：阶段徽标 P20→P21。
- `android/app/build.gradle.kts`：`0.21.0-p21` / versionCode 22。
- 测试：`space/FocusLayoutTest.kt`（16 项，新增 5 按钮/分析牌/状态板几何检查）、`space/GazeControllerTest.kt`（15 项，新增分析/剪辑/成片/编辑按钮、禁用成片跳过、状态行墙面/舞台命中、openHero/reposition）。

## 3. 关键实现说明

- **只读复用，不新增任务系统**：分析状态来自 `analysis_runs`（`queued/running/succeeded/partial/failed` + `index_status pending/indexing/ready/failed` + `PROCESS_INTERRUPTED`）；剪辑任务来自 `director_jobs`（现有字段只有 status/stage，没有数字进度，状态板将 `queued=5%、running+director=30%、running+editor=70%` 映射为阶段进度，并保留阶段说明，不伪造任务字段）；导出任务读 `renders/jobs/*.json` 的真实 `progress`。
- **分析牌字段**：时长取索引 `duration_ms`（缺失时回退 `analysis_runs.duration_ms`）；分辨率复用 `SpaceDataSource` 对源文件探测的 `SpaceMedia.width/height`（分析 JSON 不含宽高）；场景数取 `stats.scene_count`；摘要取 `overall.one_line_summary`，空时依次回退 `overall.summary`、首个 `scenes[].summary`，再空显示「暂无摘要」；不调用模型生成或补全文本。
- **分析触发**：未分析/失败/中断 → `startAnalysis(project, media, force=失败或中断)`；引擎成功但索引失败 → `reindex(runId)`；与现有分析页入口逻辑一致。模型未配置时与现有流程一样先入队后由任务失败并反映到信息牌。
- **自动剪辑触发**：后台线程直接调用现有 `AgentManager.startTurn(project, null, 现有预设提示词, clientId, null, null)`，不等待、不接管后续；已有活跃任务时捕获 `AgentConflictException` 并 Toast 提示。
- **成片互斥**：`showingRender` 与 `currentHeroIsVideo` 互斥；进入成片前 `beginNewVideo()` 新 Surface 会话并释放旧播放器；再点「查看成片」或点环绕素材切回素材并释放成片播放器；返回/退出停止。成片不存在或文件缺失时目标不可命中且按钮置灰显示「未导出」。
- **状态板**：右墙中部偏下，三阶段配色区分；任务行命中与纹理行位置共用 `RoomSpec.statusRowsLayout/statusRowRect`；行数 >6 时只显示前 6 行并标注「另有 N 项任务未显示」。项目行跳转在手持模式回正到正面墙并重新放置舞台，墙面与舞台态均可触发。
- **模式与生命周期**：状态轮询只在 `SpaceActivity` 可见时运行，`onPause` 停止、`onResume` 重启；WebView 仅作为编辑页原有页面，不新增路由。

## 4. 单元测试、类型检查与构建

- `:app:testDebugUnitTest`：**355/355 通过**（43 个测试类，0 失败/错误/跳过）；新增/更新空间测试：`SpaceStateTest` 29、`FocusLayoutTest` 16、`GazeControllerTest` 15；既有测试全部通过。
- `npx vue-tsc --noEmit` 与 `npx vue-tsc --noEmit -p tsconfig.android.json` 均 exit 0；`npm run build:android` 成功。
- 干净构建（`scripts/android/build_android.ps1 -Clean -Python ../main/backend/.venv/Scripts/python.exe`，含契约快照 `export_contracts.py --check`）通过；`verify_apk.py` 返回 `ok:true`；APK 57,437,631 bytes / 54.78 MiB，SHA-256 `0551cad374b1eb6757d74a6a8d653fd3300eed45818acc067596c6cf8347fdf1`，`versionName=0.21.0-p21`、`versionCode=22`；已安装真机并在恢复后的原始数据上冒烟通过（首页 P21、进入手持空间 `space load: media=5`、约 60fps）。

## 5. 真机验收结果

设备：Xiaomi 23117RK66C / Android 16 / API 36（serial `11ada726`），1440×3200 屏。  
验收前备份原始数据库与 `model_settings.enc`；为获得确定性素材与舞台布局，测试期间使用由备份派生的最小测试库（2 个项目 ×2 素材：项目 A「P21 分析牌与成片」含 1 个已分析视频 + 1 张未分析图片，并种入 1 条 succeeded 导出任务与可播放成片 MP4；项目 B「P21 状态板跳转」含 2 张图片，无导出成片）。项目 A 已分析视频种入现有索引摘要字段（时长 5000ms、场景数 3、一句话摘要），项目 B 用于验证「未导出」置灰与状态板跳转。模型配置通过现有设置接口临时切到 PC 本地模拟延迟失败服务（`adb reverse tcp:18089`），避免调用真实云端 Key；状态板的导出中行/进度刷新通过向项目 B 的现有 `renders/jobs/` 写入运行中任务 JSON（40%）并在运行中更新为 76% 验证（不是真实 RenderManager 导出执行）。证据截图与脚本保存在忽略目录 `android/dist/p21-test/`。

- **状态板空闲**：进入手持空间后转向右墙，状态板位于右墙中部偏下、回正牌下方，显示「任务状态 / 空闲 / 当前没有正在处理的项目」（`board_idle.png`）。
- **分析信息牌（已完成）**：打开项目 A 已分析视频后，中央大屏播放视频；右侧竖版信息牌显示「分析信息 / 已完成 / p21_a0.mp4 / 时长 00:05 / 分辨率 640×360 / 场景数 3 / 识别到的人声 / 画面：测试画面呈现动态彩条与节拍，配音为 440Hz 人声提示音。」（`stage_analyzed.png`、放大图 `crop_card.png`）；已完成时不显示「开始分析」牌；环绕素材在左侧，不遮挡分析牌与按钮。
- **分析信息牌（未分析）与开始分析**：打开项目 A 未分析图片，信息牌显示「未分析」、时长/场景数「—」、分辨率 640×480、「尚未分析，点下方按钮开始分析。」及「开始分析」按钮牌（`stage_unanalyzed_center.png`）。点按「开始分析」→ 日志 `action=START_ANALYSIS`、`start analysis key=project_p21a:media_p21a1`；信息牌变为「分析中 15%」+进度条、隐藏开始按钮（`stage_analysis_card_progress.png`）；状态板显示「正在处理 1 个项目 / P21 分析牌与成片 / 分析中 15%」（`board_analysis_progress.png`）。模拟服务 25 秒后返回失败，信息牌变为「分析失败」+错误摘要+「重新分析」按钮（`stage_failed_card.png`）。
- **开始自动剪辑**：在舞台点按「开始自动剪辑」→ 日志 `action=START_AUTO_CUT`、`start auto cut project=project_p21a`、Toast「已开始自动剪辑」；状态板同时显示项目 A 的「分析中 15%」与「剪辑中 30%」两行、项目数仍为 1（`stage_autocut_started.png`、`board_tasks_two.png`）；项目 A 状态变为 analyzing 导致后续排序变化也在验收中核对（`/api/projects`）。
- **查看成片与互斥播放**：在已分析视频舞台点按「查看成片」→ 日志 `action=VIEW_RENDER`、`render video start path=.../project_p21a/renders/export_rnd_aaaaaaaaaaaa.mp4`；同一唯一播放器日志 `releasePlayer session=1 path=p21_a0.mp4` → `createPlayer session=2` → `firstFrame/READY/isPlaying=true`（成片 smptebars 在中央大屏播放，`stage_render_playing.png`）。点按播放/暂停控制当前成片：`pause path=...export...` → `resume path=...export...`（`render_paused.png`）。再点环绕素材切回素材图片，日志 `action=SWITCH_HERO`、`hero image key=project_p21a:media_p21a1`、`releasePlayer session=2 path=...export...`、`stop path=...export...`，成片停止（`stage_unanalyzed.png`）。项目 B 舞台「查看成片」置灰并写「未导出」（`jump_project_b_fixed.png`、`jump_cross_final.png`）。
- **打开项目编辑**：在项目 B 舞台点按「打开项目编辑」→ 日志 `action=OPEN_PROJECT_EDIT`、`open project edit project=project_p21b`；空间结束，`MainActivity` WebView `location.hash=#/projects/project_p21b/editor`、页面标题「剪辑工作台 · StoryForge 轻剪」（`opened_editor.png`）。
- **状态板进度刷新**：向项目 B `renders/jobs` 写入现有格式 running 任务 progress=40，下一轮询显示「正在处理 1 个项目 / P21 状态板跳转 / 导出中 40%」（`board_export_40b.png`）；无 BOM 更新同一文件 progress=76，约 2 秒后状态板自动变为「导出中 76%」且进度条增长（`board_export_76.png`），未重启空间/未手动刷新。
- **状态板跳转**：在手持模式墙面与舞台态分别转向右墙、点按项目 B 状态行 → 日志 `action=JUMP_PROJECT target=StatusRow(projectId=project_p21b)`、`jump project=project_p21b media=project_p21b:media_p21b0 page=1`；切到项目 B 首个素材（A01 青图）并居中大屏，环绕仅显示项目 B 的 B1（A02 黄图），不再残留原项目 A 的素材；信息牌为未分析+开始分析，查看成片置灰（`jump_project_b_fixed.png`、`jump_cross_final.png`）。
- **共存回归**：新 5 按钮布局下点按「返回素材墙」→ `BACK_TO_WALL`、停止视频并回到墙面（`after_back_wall.png`）；重新打开视频点按播放/暂停 → `TOGGLE_PLAY`、`isPlaying=false / pause`（`reopen_a0_stage.png`）；点按正面墙回正牌 → `action=RECENTER target=Recenter(wall=0)`、Toast 回正（`recentered.png`）；转身点按门 → `action=EXIT_DOOR`、淡出结束回 MainActivity（`after_door_exit.png`/`after_door_home.png`，`topResumedActivity=MainActivity`）。
- **杀进程恢复**：在项目 A 图片上点「重新分析」启动新 run（模拟延迟中），约 1 秒后 `am force-stop com.storyforge.lite`；重新打开应用进入空间：状态板恢复为「空闲」（遗留运行中模拟导出任务被现有对账标记失败；进行中分析被 `JobReconciler` 标记中断），打开该项目图片信息牌显示「已中断」与「重新分析」按钮（`after_kill_board.png`、`after_kill_interrupted_card.png`）；空间重新加载 `media=4`、环境缓存 `envMs=0`，无崩溃。恢复原始数据后最终 APK 冒烟：`space load: media=5`（原 4 项目 7 条 media 过滤后 5 项图片/视频）、fps 59.5–61.3。
- **头显模式冒烟**：从模式选择进入头显模式，切换横屏 3200×1440，`surface=3200x1440 eyeFBO=2048x1843`，fps 59.6–60.7，无崩溃（`headset_p21.png`）；P21 新分析牌/状态板在头显中的实际注视与物理转头未测（设备固定桌面）。

### 5.1 验收中发现并修复的问题

1. **状态板跳转后舞台未居中**：手持点按项目行后回正到正面墙，但旧实现 `openHero` 保留原舞台朝向，舞台偏在侧面；修复为 `openHero(..., reposition=true)` 按传入相机基重新放置舞台，渲染器比较完整 `StagePanel` 变化触发切换（复测 `jump_project_b_fixed.png`）。
2. **跨项目跳转残留旧项目环绕素材**：从项目 A 舞台跳到项目 B 时，`MediaLayer.beginSwitch` 把原项目环绕素材送回墙面姿态但仍保留在舞台绘制列表，导致旧素材出现在新舞台边缘；修复为渲染器跨项目时改走 `layer.beginOpen(activePanel)`，复测仅显示项目 B 主素材与 B 项目环绕素材（`jump_cross_final.png`）。
3. **中断文案**：将 PROCESS_INTERRUPTED 信息牌正文从「分析失败：PROCESS_INTERRUPTED」润色为「任务已中断，可重新分析。」（随最终干净构建打包；该新文案未在最终包中重新截图，状态字段「已中断」已在真机验证）。

### 5.2 试用反馈：预览按钮文字可读性调整（2026-12-30 第三轮）

试用反馈视频预览/舞台下方按钮文字看不清。调整：舞台按钮高度 0.115→0.145m（宽 0.42m 不变，仍 5 个一行、在视场内且避开环绕轨道），纹理 840×230→900×310，按钮主文案字号 50–58→104–118px 并移除「注视 / 点按」等小副标题；「查看成片」禁用态保留大号主文案 +「未导出」副标题（94/54px），播放态保留「播放中 · 点按返回」（86/34px）；右侧「开始分析」按钮由 0.32×0.09→0.34×0.105m、纹理 700×216、字号 86px 并移除小副标题，仍在分析牌预留区内。`FocusLayoutTest` 16 项与全量 355 项单测通过；真机手持打开视频素材复测 5 个按钮文字清晰可辨、无重叠/裁切（`bigbtn_stage.png`），`fps=60.1`。最终干净构建 APK 更新为 SHA-256 `0551cad374b1eb6757d74a6a8d653fd3300eed45818acc067596c6cf8347fdf1`。

### 5.3 试用反馈：分析信息牌放大（2026-12-30 第四轮）

试用反馈分析结果卡片偏小。调整：分析牌预留区由 `u=0.96±0.18, v=±0.30` 调整为 `u=0.99±0.21, v=0.05±0.37`（左缘保持 0.78m，仍完全避让环绕轨道并在 38° 横向/37.5° 纵向视场内）；信息牌尺寸由 0.35×0.46m 放大到 0.41×0.56m（面积约 +43%），纹理 700×920→760×1040，标题 32→48px、状态 32→46px、字段标签 26→34px、字段值 30→42px、正文 28→46px（行高 52、最多 8 行，仍带省略号截断），进度条与错误/中断状态同步重排；「开始分析」按钮位置随预留区微调到 `v=-0.255`，尺寸保持 0.34×0.105m。`FocusLayoutTest` 16 项与全量 355 项单测通过；真机手持打开已分析视频复测：卡片四行/三行信息与摘要完整显示、无裁切，文字明显变大，不遮挡环绕素材/下方按钮（`bigcard_stage.png`），`fps=59.5–60.1`。最终干净构建 APK 更新为 SHA-256 `0551cad374b1eb6757d74a6a8d653fd3300eed45818acc067596c6cf8347fdf1`。

## 6. 清理

- 真机恢复验收前原始数据库（`storyforge.db`，1032192 B，SHA-256 `5b203db75b7172bd782610c79eec191e443d3de91ebae756be43274bdda53332`，4 个项目 / 7 条 media 原样）与原始 `model_settings.enc`（4005 B，SHA-256 `f4af9bfa14bd32b01e1f1fa286ad8a2405a48f81f36618bcf3fc9a83428ee76b`）；删除临时项目目录 `project_p21a`/`project_p21b`；停止本地模拟云端，移除 `adb reverse/forward`，应用已强停、logcat 已清；`main` 未动、未 push。证据脚本与截图保留在忽略目录 `android/dist/p21-test/`。

## 7. 限制与待补测

- **头显模式 P21 交互**：头显仅完成进入/横屏双眼/畸变/60fps 冒烟；分析牌/状态板注视停留、物理转头看状态板、跳转、新按钮的注视交互需佩戴人工补测（1.3s 停留、可用性禁用与状态行命中逻辑由 `GazeControllerTest` 15 项及共用代码覆盖）。
- **真实云端完整流程**：本次用本地模拟云端延迟失败验证「开始分析」「开始自动剪辑」的发起、状态进度显示与失败回退；未验证真实模型成功完成分析/导演剪辑并进一步保留草稿、导出成片的完整链。自动剪辑只负责发起，空间内不展示草稿确认/保留。
- **真实导出中进度**：状态板的「导出中」行与 40%→76% 刷新使用现有 `RenderJobStore` JSON 种子任务验证轮询与渲染，不是运行中的真实 `RenderManager` 导出；真实导出在空间内的全程进度表现待补测。
- **状态板大量任务**：仅验证 1–2 行；>6 行溢出与多项目同时分析/剪辑/导出的真实并发布局待补测（纯规则测试覆盖隐藏计数）。
- 分析失败/中断新正文文案未在最终 APK 中重新截图；其余真机验证使用修复前一轮构建 + 最终构建冒烟（最终构建仅包含上述两处修复与文案润色，单测/类型检查/干净构建已重跑）。
- 仅 Xiaomi 23117RK66C / Android 16 手持竖屏与头显横屏冒烟；其他机型/Android 14/横屏手持/折叠屏未测。
