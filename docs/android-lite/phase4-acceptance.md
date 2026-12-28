# P4 真机验收清单（预览 + 720p 导出 + 体积优化）

> 范围：CompositionBuilder 合成、CompositionPlayer 原生预览与合成样例自检、Transformer 720p 导出、导出任务/取消/中断对账、前端预览导出与降级网页预览、R8 体积优化。手动编辑工作台仍不在本阶段范围。
>
> **请使用本次最终 APK**：
> - 路径：`android/dist/StoryForge-Android-Lite-debug.apk`
> - 大小：53,353,061 bytes（50.88 MiB）
> - SHA-256：`d5e5ef7d68b4ed14e1420da71d35d45d76775f20fa3b1bf5453ee9d17834a606`
> - versionName `0.4.0-p4` / versionCode 6，可 `adb install -r` 覆盖 P3（保留数据）。
>
> **执行状态说明（2026-12-27）**：已在 Xiaomi 23117RK66C / Android 16（API 36，HyperOS OS3.0）真机上用模拟云端完成核心验收（合成样例自检、原生预览、720p 导出与 ffprobe/抽帧校验、取消导出、强杀中断对账、导出期间前台服务、降级网页预览、R8 最终包全链路复测）；详细证据见 `phase4-report.md` 第 6 节。**尚未执行**：真实点击「取消导出」按钮（接口路径已验证）、切后台/锁屏长时导出、旋转、Android 14 回归、真实 Key 云端（仅影响时间线生成链路）。本清单保留用于复测和补测。

## 0. 准备

```powershell
$adb = 'C:\Users\lmy53\AppData\Local\Android\Sdk\platform-tools\adb.exe'
$py  = 'E:\Project\claude\Storyforge\main\backend\.venv\Scripts\python.exe'
$wt  = 'E:\Project\claude\Storyforge\Storyforge-android-lite'
& $adb install -r "$wt\android\dist\StoryForge-Android-Lite-debug.apk"
& $adb shell am start -n com.storyforge.lite/.MainActivity
# 模拟云端（新开终端；SF_MOCK_DELAY=1 可放慢每个请求便于观察前台服务）
$env:SF_MOCK_DELAY='1'; & $py "$wt\scripts\android\mock_cloud.py" 8089
& $adb reverse tcp:8089 tcp:8089
```

- 先备份真实配置：`adb shell run-as com.storyforge.lite cp files/storyforge/model_settings.enc files/model_settings.enc.bak`（测试后恢复并删除 `.bak`）。
- 在「设置 → 模型服务」把视觉/语音识别/向量/导演/剪辑临时指向 `http://127.0.0.1:8089/v1`、任意假 Key，模型名 `mock-vision` / `mock-asr` / `mock-embedding` / `mock-director` / `mock-editor`。
- 新建项目（如「P4 测试」，横屏），导入 `android/dist/p2-test/demo.mp4`，完成素材分析，并让 AI 剪出 12.5 秒成片（2 片段 + 4 字幕）后点击「保留到时间线」。
- 可选清理旧版本缓存素材以确认新包随包素材：`adb shell run-as com.storyforge.lite rm -f files/storyforge/p4check/sample.mp4 files/storyforge/p4check/sample.png files/storyforge/bgm/builtin_bgm.wav`。

## 1. 核心用例

| # | 操作 | 预期 |
| --- | --- | --- |
| 1 | 进入剪辑工作台（`#/projects/<pid>/editor`） | 出现「预览与导出（720p）」（BGM 复选框、原生预览、网页预览（降级）、导出 720p）与「P4 播放兼容性自检」卡片；时间线元信息为总时长 12.5 秒 / 视频片段 2 / 字幕 4 |
| 2 | 点击「运行自检」 | 打开「P4 播放兼容性自检」Activity，自动播放合成样例并显示「自检通过」；logcat `StoryForgePreview` 出现 `compat_check ok device="…" sdk=36 size=1280x720`；页面自检卡片显示「自检通过」、机型、SDK 与 1280×720；`GET /api/mobile/p4check` 返回 `available=true, ok=true` |
| 3 | 点击「原生预览」 | 打开「时间线预览 · <pid>」：画布 1280×720（横屏项目）、含内置 BGM、2 个片段 · 4 条字幕，自动播放；字幕叠加正确、第二段从源 1 秒处开始；可暂停/重播/关闭，关闭后返回工作台 |
| 4 | 点击「导出 720p」 | 状态依次「排队中」→（进度条）→「导出完成」；约 1–3 秒（12.5 秒 720p 成片）；显示 1280×720、时长、大小（约 2.7–2.9 MB）与编码器（如 `c2.qti.avc.encoder` / `c2.android.aac.encoder`）；下方出现成片 `<video>` 并可播放 |
| 5 | 通过接口下载成片并 ffprobe/抽帧（见第 2 节） | h264 1280×720 + aac 音频，duration ≈ 12.5s，有音轨信号；2.2s/8.6s 等时间点可见烧录字幕，第二段画面源时钟偏移正确（如 8.6s 显示 3.6s） |
| 6 | 导出期间查看 `dumpsys activity services` | `AnalysisForegroundService isForeground=true foregroundId=4201 types=0x00002000`；完成后服务自动停止（应用在前台/已解锁） |
| 7 | 导出中点「取消导出」（或 `POST /api/projects/<pid>/renders/<rid>/cancel`） | 任务 `cancelled` / `CANCELLED`，日志 `Render cancelled`，不遗留该任务的 `export_<rid>.mp4`（接口路径已真机验证；页面按钮待补测） |
| 8 | 导出运行中强杀应用并重启 | 启动后旧任务被标记 `failed / PROCESS_INTERRUPTED`（「应用进程曾被终止，导出任务已标记为中断」），部分输出被删除，日志 `Render jobs reconciled interrupted=1`（本次用注入的 running 任务验证） |
| 9 | 点击「网页预览（降级）」 | 出现降级面板：`<video>` 顺序播放各视频片段（字幕按 `left/top` 百分比叠加），`<audio>` 循环播放内置 BGM，控件显示「片段 i/n · mm:ss / mm:ss」，可暂停/从头播放/关闭 |
| 10 | 打勾/取消「内置 BGM」再导出 | 取消后导出任务 `options.bgm=false`（`POST /renders {bgm:false}` 已验证启动与取消；成片不含 BGM） |
| 11 | 无时间线（空项目）点击预览/导出按钮 | 按钮禁用并提示「时间线为空，先让 AI 剪出草稿并『保留到时间线』」；API 启动导出返回失败不崩溃 |
| 12 | 删除测试项目 / 恢复真实配置 | 项目列表回到用户原项目（如 `gqq口播`）；模型设置 6 个用途掩码恢复；移除 `adb reverse tcp:8089`、`adb forward tcp:9222/18080`；force-stop，crash buffer 为空 |

## 2. 命令行辅助

```powershell
# 查看渲染日志与自检结果
& $adb logcat -d -v time -s StoryForgeRender StoryForgePreview | Select-Object -Last 20
# 查看任务文件（渲染目录）
& $adb shell run-as com.storyforge.lite ls -l files/storyforge/projects/<pid>/renders files/storyforge/projects/<pid>/renders/jobs
# 下载成片：先用 CDP Network.getAllCookies 导出 cookie jar（不打印 token），再做端口 forward 后 curl
& $adb forward tcp:18080 tcp:<本地端口>
& curl.exe -sS -b "$env:TEMP\sf_cookies.txt" -o "$env:TEMP\export.mp4" "http://127.0.0.1:18080/api/projects/<pid>/renders/<rid>/file"
& ffprobe -v error -show_entries format=duration,size:stream=codec_name,codec_type,width,height,r_frame_rate,sample_rate,channels -of json "$env:TEMP\export.mp4"
& ffmpeg -hide_banner -loglevel error -y -ss 2.2 -i "$env:TEMP\export.mp4" -frames:v 1 "$env:TEMP\frame_2.2.png"
& ffmpeg -hide_banner -nostats -i "$env:TEMP\export.mp4" -af volumedetect -vn -f null - 2>&1 | Select-String 'mean_volume|max_volume'
```

## 3. 补测项（不阻塞）

1. 真实点击页面「取消导出」按钮（与接口 cancel 相同路径）；切后台/锁屏时提交导出并观察 FGS 与完成状态（锁屏安全锁会阻止 FGS 启动但不崩溃）；旋转 `PreviewActivity` 与工作台。
2. Android 14（API 34）回归；其它厂商机型编码器回退表现（如硬件编码器失败后是否回退软件编码，当前未配置 `setEncoderFactory` 强制回退）。
3. 竖屏/方形项目导出（720×1280 / 720×720）与图片片段、空隙、缺失素材 warning、倍速 warning 场景。
4. 真实 Key 全链路（P2/P3 遗留）与长时后台、`am kill`。
