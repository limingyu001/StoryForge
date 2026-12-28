# P3 真机验收清单（AI 导演/剪辑 Agent + 时间线 + 草稿）

> 范围：EditingDocument 1.7 时间线与操作、导演/剪辑精简循环（故事板/精确镜头表/指令）、草稿保留/丢弃、剪辑工作台前端。P4 的预览与导出不在本清单内。
>
> **请使用本次最终修复版 APK**：
> - 路径：`android/dist/StoryForge-Android-Lite-debug.apk`
> - 大小：68,073,241 bytes（64.92 MiB）
> - SHA-256：`57081a1f7d645f3505968d290ccc9a8997b10495e702b600430b78d1ccf1b5f2`
> - versionName `0.3.0-p3` / versionCode 5，可 `adb install -r` 覆盖 P2（保留数据）。
>
> **执行状态说明（2026-12-27）**：已在 Xiaomi 23117RK66C / Android 16（API 36，HyperOS OS3.0）真机上用模拟云端完成核心验收（故事板+字幕粗剪、草稿保留与 PC 校验、指令删除片段、精确镜头表、页面渲染与点击丢弃、运行中强杀中断对账、数据保护与清理）；详细证据见 `phase3-report.md` 第 7 节。**尚未执行**：真实 Key 的导演/剪辑模型、取消按钮、切后台/锁屏长时运行、Android 14 回归。本清单保留用于复测和补测。

## 0. 准备

```powershell
$adb = 'C:\Users\lmy53\AppData\Local\Android\Sdk\platform-tools\adb.exe'
$py  = 'E:\Project\claude\Storyforge\main\backend\.venv\Scripts\python.exe'
& $adb install -r 'E:\Project\claude\Storyforge\Storyforge-android-lite\android\dist\StoryForge-Android-Lite-debug.apk'
& $adb shell am start -n com.storyforge.lite/.MainActivity
# 模拟云端（新开终端；SF_MOCK_DELAY=1 可放慢每个请求便于观察前台服务）
$env:SF_MOCK_DELAY='1'; & $py 'E:\Project\claude\Storyforge\Storyforge-android-lite\scripts\android\mock_cloud.py' 8089
& $adb reverse tcp:8089 tcp:8089
```

- 在「设置 → 模型服务」把视觉/语音识别/向量/导演/剪辑全部临时指向 `http://127.0.0.1:8089/v1`、任意假 Key，模型名分别为 `mock-vision` / `mock-asr` / `mock-embedding` / `mock-director` / `mock-editor`（真实验收请直接用真实 Key，预期真实模型同样按契约决策；若模型不遵循 JSON 协议会看到“输出无法解析”的错误提示）。
- 建议先备份真实配置（或用完恢复），避免真 Key 被误用于模拟云端端口；测试后恢复并在设置页点「测试连通」。
- 素材：新建项目（如「P3 测试」），导入 `android/dist/p2-test/demo.mp4`，在「素材分析」完成分析（模拟云端约 20–30 秒）。

## 1. 核心用例

| # | 操作 | 预期 |
| --- | --- | --- |
| 1 | 项目页点击「进入 AI 剪辑」 | 进入剪辑工作台：时间线卡片（空态「还没有时间线」+ 去素材分析入口）、AI 面板、模型已配置横幅 |
| 2 | 输入「按分析结果剪一个 12 秒左右的成片，并加上字幕」并发送 | 消息气泡依次出现；状态条显示「导演思考中…」→「剪辑执行中…」并可展开执行过程；完成后出现草稿横幅（「保留到时间线」「丢弃」）、故事板 beats、V1 比例条与片段列表（2 段）、S1 字幕（4 条，来自分析台词） |
| 3 | 分析/AI 任务运行中查看通知栏与 `dumpsys activity services com.storyforge.lite` | 前台服务 `AnalysisForegroundService isForeground=true foregroundId=4201 types=0x00002000`；通知标题「AI 剪辑中」；完成后服务自动停止（需应用在前台/已解锁） |
| 4 | 点击「保留到时间线」 | 提示已保留；草稿徽标消失；统计显示正式版本（总时长 12.5 秒/视频 2/字幕 4/第 2 版）；`editing/revisions/rev_1.json` 出现 |
| 5 | 拉取并校验 project.json（`run-as ... base64` + `validate_editing_document.py`） | 返回 `ok:true`，schema 1.7，tracks 3（V1/A1/S1），items 6（2 clip + 4 text），storyboards 1 |
| 6 | 输入「删掉第一个片段」并发送 | 草稿：1 个片段（时间线 0–6500ms，源 1000–7500）、2 条字幕（152/3736ms）、总时长 6.5 秒；点击「丢弃」后正式时间线不变（仍 2 片段/4 字幕） |
| 7 | 输入「按精确镜头表剪 6 秒，加字幕」并发送 | 事件显示 `apply_shots_list` 确定性铺片（无剪辑模型调用）；草稿 1 片段 0–6000ms + 2 字幕（1152/4736ms）；丢弃后正式不变 |
| 8 | AI 任务运行中 `adb shell am force-stop com.storyforge.lite`，重开应用 | 启动日志 `reconciled_interrupted_runs=1`；该 turn 状态 `failed / PROCESS_INTERRUPTED`、`stage=editor`；`editing/drafts/` 为空（孤儿草稿已清理）；可继续发送新消息 |
| 9 | 未配置导演/剪辑 Key 时发送消息 | 不崩溃，回合 `failed`，提示「未配置『导演/剪辑』模型」 |
| 10 | 运行中点击「取消」 | 回合 `cancelled`，草稿被丢弃，界面恢复可发送（待真机补测） |
| 11 | 切后台/锁屏数分钟后回来 | 页面经 `storyforge:resume` 刷新，回合继续或已完成；锁屏时 FGS 启动可能被系统拒绝但不应崩溃（待真机补测） |
| 12 | 删除测试项目 / 恢复真实配置 | 项目列表回到用户原项目；设置 6 个用途掩码恢复原值；移除 `adb reverse tcp:8089` 与 `adb forward tcp:9222` |

## 2. 命令行辅助

```powershell
# 查看前台服务
& $adb shell dumpsys activity services com.storyforge.lite | Select-String 'AnalysisForegroundService|isForeground'
# 拉取正式时间线并校验（base64 避免编码问题）
$b64 = (& $adb shell run-as com.storyforge.lite base64 files/storyforge/projects/<project_id>/editing/project.json) -join ''
[IO.File]::WriteAllBytes("$env:TEMP\project.json", [Convert]::FromBase64String($b64))
& $py 'E:\Project\claude\Storyforge\Storyforge-android-lite\scripts\android\validate_editing_document.py' "$env:TEMP\project.json"
# 查看草稿/版本文件
& $adb shell run-as com.storyforge.lite ls -la files/storyforge/projects/<project_id>/editing/drafts
& $adb shell run-as com.storyforge.lite ls -la files/storyforge/projects/<project_id>/editing/revisions
```

## 3. 真实 Key 云端补测（H 节）

1. 用真实 Key 配置导演与剪辑（默认 DashScope qwen3.8-flash 即可），视觉/ASR/向量也配置真实 Key（可复用 P2 分析结果）。
2. 依次重跑用例 2（故事板+字幕）、6（指令修改）、7（精确镜头表），确认：模型输出能被 `AgentProtocol` 解析（必要时自动修复 1–2 次）、导演不调用不存在的工具、剪辑用 `execute_operations` 写片段并在 `report_stage` 结束。
3. 记录真实耗时/费用与失败案例；若真实模型不遵循精简工具集，记录其表现并在后续迭代调整提示词或工具集（Android 侧提示词来自契约快照，不手写第二份）。
