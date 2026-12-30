# P21 进入空间 · 第二期信息与状态验收清单

日期：2026-12-30  
设备：Xiaomi 23117RK66C / Android 16 / API 36（serial `11ada726`）  
版本：`0.21.0-p21` / versionCode 22；最终 APK `android/dist/StoryForge-Android-Lite-debug.apk`，57,437,631 bytes / 54.78 MiB，SHA-256 `0551cad374b1eb6757d74a6a8d653fd3300eed45818acc067596c6cf8347fdf1`，`verify_apk.py ok:true`。  
说明：验收使用验收前备份的原始数据库与模型配置派生最小测试库；模型配置临时切到本地模拟延迟失败服务（已恢复），导出中行/进度刷新使用现有 `RenderJobStore` 格式种子 JSON（已清理）；证据截图/脚本在忽略目录 `android/dist/p21-test/`。详细结果见 `docs/android-lite/phase21-report.md` 第 5 节。

## A. 分析信息牌与开始分析

- [x] A1 打开已分析素材，中央大屏右侧信息牌显示时长、分辨率、场景数、识别到的人声/画面一句话、分析状态（已完成）；不显示开始按钮（`stage_analyzed.png`、`crop_card.png`）。
- [x] A2 打开未分析素材，信息牌明说「未分析」，显示「开始分析」按钮牌；分析牌与按钮都在右侧预留区，环绕轨道不遮挡（`stage_unanalyzed_center.png`）。
- [x] A3 点按「开始分析」走现有分析流程：创建分析 run、信息牌显示「分析中 15%」+进度条并隐藏按钮、状态板同步显示「分析中 15%」；模拟失败后信息牌显示「分析失败」+错误摘要+「重新分析」（`stage_analysis_started.png`、`stage_analysis_card_progress.png`、`board_analysis_progress.png`、`stage_failed_card.png`）。
- [x] A4 摘要只读现有分析索引摘要字段（`overall.one_line_summary`/`overall.summary`/`scenes[0].summary`、`duration_ms`、`stats.scene_count`），分辨率复用现有 `SpaceMedia` 探测宽高；不编造文本/字段（`SpaceStateTest` 29 项 + 真机信息牌）。
- [x] A5 分析中/失败/中断状态分别显示；PROCESS_INTERRUPTED 在真机显示「已中断」+「重新分析」（`after_kill_interrupted_card.png`；最终包的新正文文案未重新截图）。

## B. 中央大屏按钮牌

- [x] B1 大屏下方一行 5 个按钮牌：返回素材墙 / 播放暂停 / 开始自动剪辑 / 查看成片 / 打开项目编辑；不超出视场、不遮挡环绕素材与分析牌（`stage_analyzed.png`、`jump_cross_final.png`、`FocusLayoutTest` 16 项）。
- [x] B2 点按「开始自动剪辑」走现有 `AgentManager.startTurn` 发起，Toast「已开始自动剪辑」，状态板显示「剪辑中 30%」；未在空间内接管后续流程（`stage_autocut_started.png`、`board_tasks_two.png`、日志 `action=START_AUTO_CUT`）。
- [x] B3 查看成片播放项目最新已导出且文件存在的成片 MP4：日志新会话播放 `renders/export_rnd_aaaaaaaaaaaa.mp4`，旧素材播放器先释放；同一时刻仅一个播放器/一个视频（`stage_render_playing.png`）。
- [x] B4 播放/暂停控制当前活跃视频（成片暂停/恢复、素材视频暂停均通过）；再点查看成片或点环绕素材切回素材并停止成片（`render_paused.png`、`stage_unanalyzed.png`、日志 `pause/resume/stop path=...export...`）。
- [x] B5 无导出成片的项目「查看成片」置灰并写明「未导出」（`jump_project_b_fixed.png`、`jump_cross_final.png`）。
- [x] B8 试用反馈分析信息牌放大：卡片 0.35×0.46m→0.41×0.56m、纹理 760×1040、各层级字号约 +40–65%，预留区扩到 `0.99±0.21, 0.05±0.37` 且仍避开环绕/位于视场；真机复测摘要完整可读、无裁切重叠（`bigcard_stage.png`），全量单测 355/355 与干净构建通过（最终 APK SHA-256 `0551cad3…`）。
- [x] B7 试用反馈按钮可读性：5 个舞台按钮与「开始分析」按钮放大、主文案字号增大、移除小副标题（禁用成片保留大号「未导出」/播放态保留状态副标题）；真机复测文字清晰可读、无重叠裁切（`bigbtn_stage.png`），全量单测 355/355 与干净构建通过（最终 APK SHA-256 `028ee802…`）。
- [x] B6 点按「打开项目编辑」退出空间，MainActivity 通过现有 hash 路由进入 `#/projects/<id>/editor` 现有剪辑工作台（`opened_editor.png`、日志 `action=OPEN_PROJECT_EDIT`）。

## C. 侧墙状态板

- [x] C1 右墙中部偏下可见，避开右墙回正牌；墙面态与舞台态均可看到（`board_idle.png`、`board_analysis_progress.png`）。
- [x] C2 无任务显示「空闲 / 当前没有正在处理的项目」（`board_idle.png`、`after_kill_board.png`）。
- [x] C3 有任务显示「正在处理 N 个项目」、项目名、阶段、百分比与进度条；三阶段分别通过：分析中 15%（`board_analysis_progress.png`）、剪辑中 30%（`board_tasks_two.png`）、导出中 40%→76%（`board_export_40b.png`、`board_export_76.png`）。
- [x] C4 进度定时刷新：运行中模拟导出任务 JSON 40%→76%，约 2 秒状态板自动刷新（`board_export_76.png`）。
- [x] C5 注视/点按状态板项目行跳到该项目素材：墙面态与舞台态均通过；跳到项目 B 首素材并居中，环绕只显示项目 B 素材（`jump_project_b_fixed.png`、`jump_cross_final.png`、日志 `action=JUMP_PROJECT`/`jump project=project_p21b`）。

## D. 注视与现有交互共存

- [x] D1 新按钮/开始分析牌沿用注视停留 1.3s（头显）与手持点按；同目标持续注视不重复触发（`GazeControllerTest` 15 项）。
- [x] D2 与播放/暂停、返回素材墙、门退出、回正牌共存：真机分别验证 `TOGGLE_PLAY`、`BACK_TO_WALL`、`RECENTER`、`EXIT_DOOR`（`reopen_a0_stage.png`、`after_back_wall.png`、`recentered.png`、`after_door_exit.png`、`after_door_home.png`）。
- [x] D3 状态板项目行命中按最近距离优先，不覆盖门/回正牌/环绕/舞台按钮（单测覆盖）。

## E. 杀进程恢复

- [x] E1 分析运行中 `am force-stop` 后重启：应用进入空间正常（`media=4`、环境缓存命中）、状态板恢复空闲、被中断素材信息牌显示「已中断」+「重新分析」（`after_kill_board.png`、`after_kill_interrupted_card.png`）。
- [x] E2 恢复原始数据后最终 APK 冒烟：首页 P21、进入手持空间 `media=5`、fps 59.5–61.3、无崩溃（`final_home.png`、`final_space.png`）。

## F. 构建、测试与清理

- [x] `:app:testDebugUnitTest`：355/355 通过（43 个测试类；`SpaceStateTest` 29、`FocusLayoutTest` 16、`GazeControllerTest` 15）。
- [x] `npx vue-tsc --noEmit` 与 `npx vue-tsc --noEmit -p tsconfig.android.json` 通过；`npm run build:android` 成功。
- [x] 干净构建含契约校验通过，`verify_apk.py ok:true`；APK 57,437,631 bytes / SHA-256 `d2f12d91…`，已安装最终包冒烟。
- [x] 恢复原始数据库（SHA-256 `5b203db7…`）与 `model_settings.enc`（SHA-256 `f4af9bfa…`）；删除 `project_p21a`/`project_p21b`；停止模拟云端、移除 adb reverse/forward、强停应用、清 logcat；未 push、`main` 未动。

## G. 未验证 / 待补测

- [ ] G1 头显模式 P21 分析牌/状态板/新按钮注视与物理转头交互（仅完成头显 3200×1440 60fps 冒烟；设备固定桌面无法转头）。
- [ ] G2 真实云端成功完成分析、自动剪辑并保留草稿/导出成片的完整端到端（本次用本地模拟延迟失败验证发起/进度/失败回退）。
- [ ] G3 真实 RenderManager 导出在空间状态板全过程进度（本次用现有 RenderJobStore JSON 种子任务 40→76 验证轮询刷新）。
- [ ] G4 状态板 >6 行溢出视觉与多项目并发大量任务；其他机型/Android 14/横屏手持/折叠屏。
- [ ] G5 中断文案润色「任务已中断，可重新分析。」在最终干净包中的单独截图复测。
