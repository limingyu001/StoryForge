# P2 真机验收清单（本地分析 + 检索 + 前台服务 + 中断对账）

> 范围：P2 的本地抽帧/场景切分、Silero VAD、云端 ASR/视觉/embedding、PC 兼容 detail/index 与 chunk 入库、1024 维本地检索、Foreground Service、进程中断对账。P3 的 Agent/时间线、P4 的预览/导出不在本清单内。
>
> **请使用本次最终修复版 APK**：
> - 路径：`android/dist/StoryForge-Android-Lite-debug.apk`
> - 大小：67,689,383 bytes（64.55 MiB）
> - SHA-256：`527addd7620567c301af7921537477e2dc406d69927810eefa1b799fad333f4a`
> - versionName `0.2.0-p2.1` / versionCode 4，可直接 `adb install -r` 覆盖旧版（保留数据）。
>
> **执行状态说明（2026-12-27 更新）**：已在 Xiaomi 23117RK66C / Android 14（API 34）真机上通过模拟云端完成核心验收（首启、配置与连通、视频全链路、详情/检索 UI、跨项目复用、图片分析、索引失败→重新整理、无 Key 失败提示、前台服务通知、切后台续跑、运行中强停→对账→再试一次、最终包冒烟与日志）；修复「开始分析后应用闪退」后，又在同型号 Android 16（API 36，HyperOS OS3.0）真机上用模拟云端完成图片分析 + `mediaProcessing` 前台服务 + 通知复测（修复版 `0.2.0-p2.1`，见 `phase2-report.md` 6.1/6.3）。**尚未执行**：真实 Key 云端、Android 16 视频全链路、5 分钟长时后台、`am kill`、旋转、一键分析/start-all 的 UI 路径。本清单保留用于复测和补测。
> - 校验：`Get-FileHash android\dist\StoryForge-Android-Lite-debug.apk -Algorithm SHA256` 应得到上面的哈希。

## 0. 准备

```powershell
$adb = 'C:\Users\lmy53\AppData\Local\Android\Sdk\platform-tools\adb.exe'
& $adb devices -l                      # 确认设备 online
& $adb install -r 'E:\Project\claude\Storyforge\Storyforge-android-lite\android\dist\StoryForge-Android-Lite-debug.apk'   # SHA-256 527addd7620567c301af7921537477e2dc406d69927810eefa1b799fad333f4a
& $adb shell pm clear com.storyforge.lite
& $adb logcat -c
& $adb shell am start -W -n com.storyforge.lite/.MainActivity
```

- 首次启动会弹出一次「允许发送通知」：请允许（用于查看分析前台服务进度）；拒绝也不影响分析，只是通知栏不显示。
- 测试素材（本机已有，位于 `android/dist/p2-test/`）：`demo.mp4`（20 秒、640×360、MPEG-4 画面 + 22.05 kHz 单声道 AAC 合成英语语音）、`photo.png`（640×480 图片）。推到手机相册/下载目录并触发扫描：

```powershell
& $adb push 'E:\Project\claude\Storyforge\Storyforge-android-lite\android\dist\p2-test\demo.mp4' /sdcard/Download/
& $adb push 'E:\Project\claude\Storyforge\Storyforge-android-lite\android\dist\p2-test\photo.png' /sdcard/Download/
& $adb shell content call --uri content://media --method scan_file --arg /sdcard/Download/demo.mp4
& $adb shell content call --uri content://media --method scan_file --arg /sdcard/Download/photo.png
```
（若 `content call` 不生效，可发 `adb shell am broadcast -a android.intent.action.MEDIA_SCANNER_SCAN_FILE -d file:///sdcard/Download/demo.mp4`，或重新打开系统相册/文件管理等待媒体库索引。）

## A. 无 Key 时的可读失败（不需要云端）

1. 故事墙 → 我的项目 → 新建项目 → 导入 `demo.mp4`（走系统 Photo Picker 选择并确认；如 Picker 未显示刚推的文件，先在系统相册/文件管理里打开一次）。
2. 进入「素材分析」→ 顶部应提示缺少模型配置（视觉/语音识别/向量）→ 点击该素材「开始分析」。
3. 预期：
   - 状态先短暂显示排队/分析中，随后变为「分析失败」，错误文案可读：`未配置「视觉」模型：请到「设置 → 模型服务」填写 API Key 后重试`（或先因音频要求 ASR 报「语音识别」缺 Key；两者都可接受，只要文字明确且不是崩溃/白屏）。
   - 设置页/model 诊断仍可打开；应用不崩溃。
   - 项目页状态回到 `uploaded`（非一直 analyzing）。
4. 可选负例：只填视觉 Key（不填语音识别）再分析有音轨的视频 → 应失败并提示未配置「语音识别」；只缺向量 Key → 引擎成功、状态显示「索引失败，可重试」，点「重新整理」仍失败并显示未配置「向量」模型。

## B. 模拟云端全链路（不需要真实 Key；推荐先做）

模拟云端只监听 PC 的 `127.0.0.1:8089`，通过 `adb reverse` 映射到手机的 `127.0.0.1:8089`（应用的网络安全配置允许回环明文 HTTP，不涉及局域网明文）。

1. 在 PC 上启动模拟云端（仓库脚本，仅 Python 标准库）：

```powershell
$py = 'E:\Project\claude\Storyforge\main\backend\.venv\Scripts\python.exe'
& $py 'E:\Project\claude\Storyforge\Storyforge-android-lite\scripts\android\mock_cloud.py' 8089
# 另开一个终端：
& $adb reverse tcp:8089 tcp:8089
& $adb reverse --list
```

> 提示：如需复测前台服务/中断对账，可在启动模拟云端前设置 `$env:SF_MOCK_DELAY='2'`（每个请求延迟约 2 秒，让单个 20 秒视频分析持续约 25–35 秒）。

2. 应用内「设置」页，分别编辑以下三个用途并保存（其它用途留空即可；Key 用假值 `sk-test`）：
   - **视觉**：base_url `http://127.0.0.1:8089/v1`，model `mock-vision`，api_key `sk-test`
   - **语音识别**：base_url `http://127.0.0.1:8089/v1`，model `mock-asr`，api_key `sk-test`
   - **向量**：base_url `http://127.0.0.1:8089/v1`，model `mock-embed`，api_key `sk-test`（协议保持默认 DashScope 原生即可，模拟脚本已同时支持原生与 OpenAI 路径）
   
   保存后设置页「已配置」计数应增加；可用各用途的「测试」按钮验证连通（模拟脚本会返回成功响应；视觉 chat 测试只回复 OK）。

3. 进入项目 → 素材分析 → 点该视频的「开始分析」（或「一键分析」）。
4. 预期（20 秒测试视频，模拟云端响应很快，通常 5–20 秒完成）：
   - 状态依次经过 排队中 → 分析中（进度 5→10→画面/声音→62 汇总→85→88→92→98→100）→ 分析完成（或「部分完成」，若模拟返回触发了 partial 条件，不应卡住）。
   - 通知栏出现「素材分析中」进度通知（已允许通知时）；分析期间 `adb shell dumpsys activity services com.storyforge.lite` 应能看到 `AnalysisForegroundService` 且 `isForeground=true`（类型 mediaProcessing）。
   - 结果卡片显示：标题「模拟分析：海边与厨房」、一句话摘要、摘要段落（后台加载详情后出现）、关键词/情绪标签、统计（场景≥1、对白句段≥1、关键瞬间≥1、声音事件 0）。
   - 场景列表显示每个 `scene_XXXX` 的时间/摘要/标签；点「展开详情」/「完整详情」可看到：整体分析（跨模态洞察/叙事结构/剪辑建议）、关键瞬间、对白台词（模拟 ASR 文本，如「大家好，欢迎来到海边看日落。」等）、画面片段与关键帧描述（每帧「画面中的测试图案，时间 … 毫秒 …」）、视觉变化（有变化帧时出现「画面主体发生明显变化」）、声音事件空说明。
   - 「语义检索」输入任意词（如「海边」「测试」）点搜索 → 返回多条结果，包含 kind 标签、`demo.mp4` 文件名、时间范围、相似度与文本；点结果可切换选中该 run。
   - 模拟云端日志 `%TEMP%\sf_mock_cloud.log` 应记录到：`/v1/chat/completions`（帧描述、汇总等多次）、`/v1/chat/completions` ASR、`/text-embedding/text-embedding`（入库）与查询 embedding 调用（检索时）。
   - 页面切到后台/锁屏 30 秒再回来：进度继续或已完成，无断连白屏；`storyforge:resume` 会刷新列表。
5. 产物与数据库核对（可选但建议做一次）：

```powershell
& $adb shell run-as com.storyforge.lite ls -l files/storyforge/projects
# 把项目目录名、媒体 id、run id 替换成实际值后查看产物：
& $adb shell run-as com.storyforge.lite ls -l files/storyforge/projects/<project_id>/analysis/<media_id>/<run_id>/
```

预期目录包含 `analysis_detail.json`、`search_index.json`、`frames/`、`frames_model/`、`clips/speech/`、`media/audio.wav`；`search_index.json` 字节数 ≤ 8192。  
把数据库（含 WAL）拉到 PC 用 Python 检查（应用运行中也可拉，WAL 一起拉）：

```powershell
$tmp = Join-Path $env:TEMP 'sf_p2_db'; New-Item -ItemType Directory -Force $tmp | Out-Null
foreach ($f in 'storyforge.db','storyforge.db-wal','storyforge.db-shm') {
  $out = Join-Path $tmp $f
  & $adb exec-out run-as com.storyforge.lite cat "files/storyforge/$f" > $out 2>$null
}
& 'E:\Project\claude\Storyforge\main\backend\.venv\Scripts\python.exe' -c @"
import sqlite3
db = sqlite3.connect(r'$tmp\storyforge.db')
for row in db.execute("SELECT id, engine_status, index_status, stage, progress, is_active, reused_from_run_id, error FROM analysis_runs"):
    print('run', row)
for row in db.execute("SELECT kind, schema_version, length(payload) FROM analysis_documents"):
    print('doc', row)
for row in db.execute("SELECT kind, COUNT(*), MIN(length(embedding)), MAX(length(embedding)) FROM analysis_chunks WHERE is_active=1 GROUP BY kind"):
    print('chunk', row)
for row in db.execute("SELECT COUNT(*) FROM embedding_cache"):
    print('embedding_cache', row)
for row in db.execute("SELECT id, status FROM projects"):
    print('project', row)
print('integrity', db.execute('PRAGMA integrity_check').fetchone())
"@
```

预期：1 条 `analysis_runs`（engine_status=succeeded/partial，index_status=ready，is_active=1，progress=100，error 为空）；2 条 `analysis_documents`（overall/detail，schema_version 1.0/2.0）；`analysis_chunks` 覆盖 overall/scene/utterance/moment/frame（及可能的 change），每块 embedding 长度 **4096**；`embedding_cache` > 0；`projects.status='analyzed'`；`integrity_check='ok'`。

## C. 跨项目复用

1. 新建第二个项目，导入同一个 `demo.mp4`（相同字节），进入素材分析 → 开始分析。
2. 预期：任务很快完成，结果卡片/素材行显示「复用已有结果：run_xxxxxxxxxxxx」，数据库该 run 的 `reused_from_run_id` 非空；模拟云端日志不应再出现该视频的帧描述/ASR 调用（只新增 embedding 查询或命中 SQLite 缓存，若文本完全命中 embedding_cache 甚至无 embedding 调用）。
3. 点该素材「重新分析」(force=true，二次确认) → 应真正重新调用云端模型，生成新 run（旧 run 变为非激活，旧 run 的中转帧/clips/media 目录被清理，两份 JSON 保留）。

## D. 运行中强停进程 → 中断对账与重试

1. 选一个较长耗时任务（例如连续「一键分析」多个视频，或在模拟云端脚本里临时加入延时；确保在 `engine_status=running` 时操作）。
2. 立即执行：

```powershell
& $adb shell am force-stop com.storyforge.lite
& $adb shell am start -W -n com.storyforge.lite/.MainActivity
```

3. 预期：
   - 重启后本地服务端口变化（设置 → 诊断可见）；素材分析页显示被中断任务为「分析失败」，错误文案含“应用进程曾被终止，分析任务已标记为中断”且数据库 `error='PROCESS_INTERRUPTED'`，`stage='failed'`，`index_status='failed'`；不存在仍为 `queued/running` 的僵尸任务。
   - 设置 → 诊断「中断任务对账」计数 ≥ 1；项目状态不再是 analyzing（无激活结果时为 uploaded，有旧激活结果时为 analyzed）。
   - 点「再试一次」可正常开始新任务并成功完成（新 run 激活，旧 run 仍保留失败记录）。
4. 额外：分析运行中从后台被 `adb shell am kill com.storyforge.lite`（需先 Home 退到后台再执行；部分机型可能需要 `am kill-all`）→ 重新打开同样进入中断对账，结果一致。

## E. 切后台 / 锁屏继续运行（Foreground Service）

1. 启动分析后立刻按 Home 或锁屏，等待 30–60 秒（或 5 分钟）再切回。
2. 预期：
   - 通知栏在前台服务期间显示进度通知（若已允许通知）；`dumpsys activity services` 可见前台服务。
   - 回到应用后页面自动刷新（轮询/恢复事件），任务已完成或进度前进；不出现断连白屏、不需要重新登录/重新加载。
   - 若在后台被系统回收，回到前台应走 D 的中断对账路径而不是黑屏。

## F. 图片分析

1. 导入 `photo.png`，点开始分析。
2. 预期：进度走「图片内容识别中」→ 完成；结果卡片显示图片分析标题/摘要、统计中场景 0，页面提示图片不包含场景切分与台词；模拟云端应收到 `/v1/chat/completions` 的图片请求；详情中 dimensions 为空数组、`meta.media_type='image'`、`duration_ms=null`。`analysis_chunks` 应只有 overall 块（如有）以及可能的 frame 无。
3. 检索时图片结果的时间列显示「整张图片」。

## G. 索引失败重试（可选）

1. 设置 → 把「向量」的 api_key 清空或把 base_url 改成不可用地址（如 `http://127.0.0.1:8089/bad`）。
2. 对已完成的视频点「重新分析」，或对新视频分析：引擎成功但入库失败时，状态应为「索引失败，可重试」，错误以“索引失败：未配置「向量」模型…”或网络失败开头；素材行出现「重新整理」。
3. 恢复正确向量配置后点「重新整理」：无需重新调用视觉/ASR，进度直接走入库/向量化并完成，消息「索引重建完成」，`reused/engine_status` 保持 succeeded/partial。

## H. 真实 Key 云端验证（可选，用你自己的 Key）

- 视觉/语音识别/向量分别填入真实 Key（DashScope 兼容地址 + 支持视觉的模型；MiMo ASR；1024 维 embedding）。先点各用途「测试」确认连通，再用一段真实带人声的视频跑完整流程，核对：场景摘要/关键瞬间/对白文本语义合理、检索能命中相关片段。
- **不要把真实 Key 写进日志、截图或反馈文本**；只反馈成功/失败与脱敏后的错误文案。

## I. 异常反馈需要提供的信息

- 设备型号 / Android 版本 / APK SHA-256 前 8 位；
- 失败步骤编号与界面截图；
- `adb logcat -d -s StoryForgeAnalysis StoryForgeServer AndroidRuntime chromium` 的相关日志（如有 Key 出现在日志请先打码）；
- 若为分析失败：界面上的完整 error 文案、`analysis_runs` 行（脱敏）；
- 模拟云端脚本输出的 `%TEMP%\sf_mock_cloud.log` 最后 20 行（仅路径与请求大小，不含 Key）。

## 已知非阻塞限制（P2 文档记录）

- 无 CED 环境声分类：声音事件为空；场景切分为轻量帧差算法；无近重复帧过滤；不持久化帧/摘要/ASR 缓存；分析任务串行；Android 15+ 前台服务 6 小时上限；详情不返回原始帧文件，只展示文字描述。详见 `docs/android-lite/phase2-report.md` 第 7 节。
- P1 遗留真机项（相册选图确认上传完整路径、5 分钟切后台、`am kill`、旋转、真实 Key 云端测试）仍记录在 `phase1-acceptance.md`，可在本阶段一起补测。
