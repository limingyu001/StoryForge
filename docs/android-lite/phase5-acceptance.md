# P5 真机验收清单（可编辑剪辑工作台）

> 范围：统一 EditingDocument 1.7 手动编辑内核与撤销/重做、嵌入预览（TextureView + CompositionPlayer）、导出当前草稿快照、缩略图/波形本地缓存、工作台 UI（居中播放头时间线、裁剪/排序/分割/删除/复制/变速/音量、字幕编辑、BGM、添加素材/文字/音乐、AI 对话与草稿保留/丢弃、Agent 锁定）。
>
> **请使用本次最终 APK**：
> - 路径：`android/dist/StoryForge-Android-Lite-debug.apk`
> - 大小：53,542,737 bytes（51.06 MiB）
> - SHA-256：`b7b176bd0f1aab0e7c469dfdcf0bae7f45c4dafccd4249280e714cf6408b17b2`
> - versionName `0.5.0-p5` / versionCode 7，可 `adb install -r` 覆盖 P4（保留数据）。
>
> **执行状态说明（2026-12-28）**：已在 Xiaomi 23117RK66C / Android 16（API 36，HyperOS OS3.0）真机上用模拟云端完成核心验收（探针门槛、工作台渲染、scrub、播放跟随、分割/裁剪/长按排序/删除/复制、字幕编辑、内置 BGM 添加/波形/音量/裁剪、倍速预览、撤销重做、双指缩放、杀进程草稿恢复、导出草稿快照与抽帧/ffprobe 对拍、保留到正式时间线与 PC Pydantic 校验、Agent 运行锁定）；详细证据见 `phase5-report.md` 第 6 节。**尚未执行**：物理手指触控手势人工复测、横屏旋转 UI 适配、长工程压力/内存测试、真机响度基线对比、Android 14 回归、真实 Key 云端。本清单保留用于复测和补测。

## 0. 准备

```powershell
$adb = 'C:\Users\lmy53\AppData\Local\Android\Sdk\platform-tools\adb.exe'
$py  = 'E:\Project\claude\Storyforge\main\backend\.venv\Scripts\python.exe'
$wt  = 'E:\Project\claude\Storyforge\Storyforge-android-lite'
& $adb install -r "$wt\android\dist\StoryForge-Android-Lite-debug.apk"
& $adb shell am start -n com.storyforge.lite/.MainActivity
# 模拟云端（新开终端）
$env:SF_MOCK_DELAY='1'; & $py "$wt\scripts\android\mock_cloud.py" 8089
& $adb reverse tcp:8089 tcp:8089
```

- 先备份真实配置：`adb shell run-as com.storyforge.lite cp files/storyforge/model_settings.enc files/model_settings.enc.bak`（测试后恢复并删除 `.bak`）。
- 设置页把 5 个模型用途临时指向 `http://127.0.0.1:8089/v1` + 假 Key（`mock-vision/mock-asr/mock-embedding/mock-director/mock-editor`）。
- 新建项目（如「P5 测试」，横屏），导入 `android/dist/p2-test/demo.mp4`，完成素材分析，在 AI 剪辑生成 12.5 秒成片（2 片段 + 4 字幕）并「保留到时间线」。

## 1. 核心用例

| # | 操作 | 预期 |
| --- | --- | --- |
| 1 | 项目页进入剪辑工作台（`#/projects/<project_id>/editor`） | 顶部标题/草稿徽标/AI 剪辑/导出；上半原生预览（黑底视频、无黑块/错位）与播放/时间码；下半居中播放头时间线：V1 缩略图条、S1/overlay 文字条、A1 空轨/波形条、刻度尺；底部工具栏「添加素材 添加文字 添加音乐 撤销 重做」 |
| 2 | 滚动/拖动时间线到 2.5s | 时间显示 00:02/00:12；预览帧与时间码/字幕对应播放头（实测 seek 延迟约 100ms，误差 ≤1 帧）；松手后有一次最终 seek |
| 3 | 点「播放」约 2–3 秒后「暂停」 | 播放中时间线自动滚动保持播放头居中；暂停后停止并同步位置；无报错 |
| 4 | 选中片段点「分割」（播放头在片段内） | 自动创建草稿（顶栏/草稿条出现）；片段一分为二、总时长不变、后续片段与系统字幕正确顺延；预览按草稿重建到当前播放头；草稿有撤销计数 |
| 5 | 拖动片段左/右黄色裁剪把手 | 入/出点变化，后续片段与系统字幕 ripple 调整；松手后自动保存草稿；边缘吸附播放头/相邻片段（10px 阈值）显示蓝色参考线；非法裁剪被拒绝并提示 |
| 6 | 长按片段约 0.5s 后拖动 | 片段进入拖动态，松手后主轨顺序变化并从头顺序重排；系统字幕重映射且无重叠；总时长不变 |
| 7 | 选中片段点「删除」「复制」「取消选择」 | 删除 ripple 后续片段/字幕并清除选择；复制在片段后就地放置并顺延；取消选择回默认工具栏 |
| 8 | 点「撤销」「重做」多次 | 草稿逐步回退/重做（含分割、裁剪、排序、删除、字幕、BGM、倍速等手动操作）；新操作后重做栈清空；预览随状态重建且时长正确 |
| 9 | 选字幕点「编辑文字」，改内容与起止时间 | 面板可改内容/开始/结束秒；起止重叠时保存被拒绝（提示具体冲突区间，面板保持）；合法保存后文字条目更新、`created_by` 变 user，面板关闭预览恢复 |
| 10 | 取消选择后「添加音乐」→「内置 BGM（免版权）」 | 音频轨出现 BGM 片段（默认贴合时间线剩余长度）、资产列表出现「内置 BGM」；A1 显示波形 canvas（首次解码后缓存，二次请求 `cached:true`）；预览含 BGM 无错误 |
| 11 | 选中 BGM 点「音量」，设 40% 应用；再拖右把手裁剪 | 音量写入 `audio:{volume:0.4,muted:false}` 且音频轨同步 `audio_envelope` 两点（gain≈-7.96dB）；裁剪后 out 变化、包络结束点随新时长重算；总时长按 max(各轨结束) 更新 |
| 12 | 选中视频片段「变速」设 1.5× 应用；scrub 到倍速片段内某时刻 | 片段时长按 ceil((out-in)/speed) 变化、后续片段 ripple、字幕同步；预览重建无错误；scrub 到 2.0s（源 1000–7500、1.5×）画面为源 4.000s；预览/导出时长一致（含尾部黑帧补齐） |
| 13 | 双指捏合时间线 / 点缩放 ± 按钮 | px/s 与片段宽度/刻度随缩放变化，播放头保持在中央；预览无错误 |
| 14 | 杀进程（`am force-stop`）后重开并进入工作台 | 同一草稿自动恢复（草稿徽标/草稿条、全部手改内容、撤销/重做计数可恢复），预览按草稿附着无错误 |
| 15 | 打开导出面板点「开始导出 720p」 | 导出当前草稿快照（`job.draft_id` 为草稿 id）；状态/进度变化、完成后显示 1280×720/时长/大小/编码器与成片 `<video>`；导出期间编辑锁定 |
| 16 | 下载成片 ffprobe + 抽帧对比工作台 | H.264 1280×720 + AAC 音频；视频/音频总长约等于时间线时长（含尾部黑帧+音频，容器因 AAC 对齐略长）；抽帧的片段顺序/倍速映射/字幕/BGM 混音与工作台预览一致；音频有信号（volumedetect） |
| 17 | 草稿条点「保留到时间线」/「丢弃」 | 保留后 `is_draft=false`、`draft_id=null`、revision 递增、草稿条消失、预览改读正式文档；`project.json` 通过 `scripts/android/validate_editing_document.py`（PC Pydantic）校验；丢弃后回到正式时间线 |
| 18 | 模拟云端启动 AI 回合（queued/running）时操作工作台 | 页面显示锁定横幅「AI 导演/剪辑正在执行，手动编辑已锁定」、顶栏「AI 执行中…」、工具栏按钮禁用；`POST /editing/ops` 返回 409 `EDITING_LOCKED_AGENT_RUNNING`；回合结束自动解锁并加载新草稿 |
| 19 | 删除测试项目 / 恢复真实配置 | 项目列表回到用户原项目；模型设置 6 个用途掩码恢复；移除 forward/reverse；停止模拟云端；force-stop；crash buffer 为空、无残留前台服务 |

## 2. 命令行辅助

```powershell
# 工作台状态与操作
curl.exe -sS -b cookies.txt "http://127.0.0.1:18080/api/projects/<pid>/workbench"
# 波形缓存检查
curl.exe -sS -b cookies.txt "http://127.0.0.1:18080/api/projects/<pid>/assets/<ast_id>/waveform?points=200"
# 导出成片（带草稿快照 id）
curl.exe -sS -b cookies.txt -H "Content-Type: application/json" -d '{"bgm":false,"subtitles":true,"draft_id":"<drf_id>"}' "http://127.0.0.1:18080/api/projects/<pid>/renders"
# 保留草稿并校验 project.json
$b64 = (& $adb shell run-as com.storyforge.lite base64 files/storyforge/projects/<pid>/editing/project.json) -join ''
[IO.File]::WriteAllBytes("$env:TEMP\project.json", [Convert]::FromBase64String($b64))
& $py "$wt\scripts\android\validate_editing_document.py" "$env:TEMP\project.json"
# 嵌入预览探针日志
& $adb logcat -d -v time -s StoryForgePreviewProbe | Select-Object -Last 40
```

## 3. 补测项（不阻塞）

1. 物理手指操作复测：双指缩放、长按拖动排序、裁剪把手（本次用 WebView CDP 合成 Pointer/Touch 事件验证）；横屏旋转后的预览叠加位置/时间线布局。
2. 长工程压力：10 分钟以上/几十个片段，连续滚动、缩放、波形绘制、多次撤销/导出时的帧率与内存（关注缩略图 tile 数与峰值缓存上限、WebView 图片缓存）。
3. 真机响度基线：同一片段在音量 100%/40%/静音下导出并对比 volumedetect/听觉；验证 `GainProcessor` 在预览与导出链路的实际听感一致性；视频片段音量扩展键（PC 忽略）与 audio 轨 envelope 的 PC 回放对照。
4. 其他补测：Android 14 回归；真实 Key 云端与 P3 对话流程（含 AI 运行锁定期间 UI 提示与取消）；上传新音频作为音乐；淡入淡出渲染与速度曲线（如后续加入）。
