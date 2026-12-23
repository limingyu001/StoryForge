

# 注意！下一个大标题后面的内容都是AI写的。没有必要在现阶段优化这个模块的实现功能了

这个模块最早由吴雯静和韩雅婧开发。然后我加了功能改了一些。

main.py会要求传入视频路径开始分析，（具体原理让AI读文档或者读代码吧，我不知道我的AI有没有在文档里写出来）分析结果在outputs文件夹下，里面会有和视频同名的文件夹，里面只有`analysis_detail.json`和`search_index.json`是最终的分析产物，其他的都是中间产物，让AI研究一下这个实现把它揉进main里面接上后面的就行了。

已有的outputs我没删，可以参考一下输出的结果

——黎明雨261130

# StoryForge 视频结构化总结模块

把一个视频拆成画面、声音、语言三个维度的结构化证据，并在三者完成后做跨模态综合，最终输出两份 JSON：

```
analysis_detail.json   完整证据库：整体分析、场景、帧、变化、SED 事件、VAD/ASR 句段、时间线
search_index.json      ≤8KB 检索索引：整体摘要、场景摘要/标签、关键瞬间、分面、转写提纲、detail_ref
```

`search_index.json` 只做检索入口；下游模型可以通过 `detail_ref`（JSON Pointer）或 `storyforge.lookup` CLI 读取详细内容。

---

## 快速开始

### 1. 环境

要求 Windows + Python 3.12，`ffmpeg`/`ffprobe` 在 PATH 中。分析引擎与后端共用一套 Python 运行时和同一份 site-packages（统一依赖见 `backend/requirements.txt`、精确版本见 `backend/requirements-lock.txt`；`numpy` 已统一为 2.x，`opencv-python` 经审计保留），不再单独维护两套 venv。开发环境重建：

```powershell
cd backend
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-dev.txt -i https://mirrors.aliyun.com/pypi/simple/
```

`onnxruntime` 用于 Silero VAD，不安装 torch。`opencv-python` 保留原因：`scenedetect 0.7.3` 在包入口强制 import cv2，且当前场景检测依赖 `cv2.resize`/`cv2.cvtColor`，移除会改变确定性场景边界与帧统计。

依赖文件说明：

- 本目录 `requirements.txt`：通过 `-r ../requirements.txt` 引用统一运行依赖。
- 本目录 `requirements-lock.txt`：已并入 `backend/requirements-lock.txt`，仅保留指向说明。
- `doctor.py` 不再要求 venv（兼容可移植的统一嵌入式运行时），依赖通过 `importlib.metadata` 检查。

### 2. 模型配置（不再使用 api_keys.json）

分析引擎运行时不再读取 `api_keys.json`，也不读取 `.env`；模型 Key / base_url / 模型名统一来自 `model_settings.json`（schema v2，六类用途），由后端与引擎共用：

- 默认路径：`<data_dir>/model_settings.json`（开发时 `data_dir` 默认 `%LOCALAPPDATA%\\StoryForge`，可用 `STORYFORGE_DATA_DIR` 覆盖）；后端调用引擎时会显式传入 `--model-settings <该文件>` 与 `--gateway-root <backend>`。
- 手动运行引擎时可传 `--model-settings <路径>`；未配置对应用途的 Key 时，涉及模型的步骤会报 `MODEL_NOT_CONFIGURED` / 模型配置错误。
- 推荐在 Web 界面「设置 → 模型服务」配置导演 / 剪辑 / 视觉 / 向量 / ASR / TTS 六类用途（接口 `/api/settings/models`）。
- `--demo`、`--frames-only`、`--check-env` 不调用付费 API。`api_keys.json` / `api_keys.example.json` 仅作历史兼容，不再被运行时读取，也不参与启动时自动迁移。不要把任何真实 Key 提交到仓库。

### 3. 运行

以下命令在 `backend/analysis_engine` 目录执行，使用统一环境 `..\.venv\Scripts\python.exe`（也可从 `backend` 目录运行 `.venv\Scripts\python.exe analysis_engine\main.py ...`）：

```powershell
..\.venv\Scripts\python.exe main.py --check-env
..\.venv\Scripts\python.exe main.py --video "vedio\重邮自由搏击.mp4"
..\.venv\Scripts\python.exe main.py --video "vedio\体育考试.mp4" --output outputs\sport
..\.venv\Scripts\python.exe main.py --image "vedio\示例.jpg"
..\.venv\Scripts\python.exe main.py --frames-only "vedio\体育考试.mp4"
..\.venv\Scripts\python.exe main.py --demo --output outputs\demo
```

可用模式：`--video`、`--image`、`--timeline-audio`、`--frames-only`、`--demo`、`--check-env`；另有 `--cut-points`、`--progress-jsonl`、`--model-settings`、`--gateway-root`、`--config`（`main.py`）。默认输出到 `outputs/<视频文件名>/`。成功时打印两份产品 JSON 的绝对路径；`debug/` 中是日志、运行指标和审计文件。

`--frames-only` 是独立抽帧模式：只做画面分段、变化检测和抽帧，不抽音频、不调用任何模型，输出 `outputs/<视频名>_frames/frames/` + `frames_manifest.json`。

`--timeline-audio <wav>` 用于精剪后的字幕生成，输入是 16 kHz 单声道 PCM16 WAV。可通过 `--cut-points <json>` 指定成片毫秒剪辑点。输出 `timeline_subtitles.json` 记录原声语音段在成片时间线上的文本和时间范围。默认最短静音 96 ms、最短语音 160 ms、句段合并间隔 64 ms、最长句段 6000 ms、ASR 留边 60 ms。可在 `config.json` 添加可选的 `timeline_subtitles` 配置覆盖这些参数。原素材分析仍使用 `vad` 和 `speech` 配置。该模式使用 VAD 区间级时间戳，连续语音或识别失败的句段仍需要校对。

### 4. 校验与检索

```powershell
.venv\Scripts\python.exe scripts\validate_outputs.py outputs\重邮自由搏击
.venv\Scripts\python.exe -m storyforge.lookup --index outputs\重邮自由搏击\search_index.json --verify
.venv\Scripts\python.exe -m storyforge.lookup --index outputs\重邮自由搏击\search_index.json --scene scene_0001
.venv\Scripts\python.exe -m storyforge.lookup --detail outputs\重邮自由搏击\analysis_detail.json --utterance uttr_0001
.venv\Scripts\python.exe -m storyforge.lookup --detail outputs\重邮自由搏击\analysis_detail.json --ref /key_moments/0
```

`--scene` 返回组合视图：场景摘要 + 对应视觉段（含帧）+ 变化 + 声音事件 + 转写句段。`--verify` 校验所有 ID/ref 可解析、索引 ≤8KB。

### 5. 可视化配置面板

直接用 Chrome/Edge 打开 `backend/analysis_engine/config_panel.html`：

- 点“打开 config.json”选择 `backend/analysis_engine/config.json`，面板按 media/visual/audio/vad/speech/aggregation/output 分组展示配置项，并标注关键项的作用与影响。
- “保存 config.json”会写回原文件；浏览器不支持 File System Access API 时降级为下载 `config.json`，需要你手动覆盖。
- 面板中的模型字段（`visual.dashscope_model`、`speech.model`、`aggregation.model` 等）已标记为 deprecated：运行时模型配置由模型网关的 `<data_dir>/model_settings.json` 决定，请在 Web「设置 → 模型服务」修改。
- 面板仍保留旧 `api_keys.json` 的打开/保存 UI，但该文件运行时不再生效，仅作历史兼容。
- 保存前会校验类型/范围/JSON 字段；非法值会阻止保存并标红。
- 面板会保留未知 key 和原有 key 顺序，使用 2 空格缩进。

---

## 架构

```
main.py
 └─ pipeline.analyze_video
     ├─ probe_media / split_tracks（视频轨与音频轨并行抽取）
     ├─ 同时启动两个分支：
     │   ├─ visual：AdaptiveDetector 分段 → 帧差扫描 → ChangeSignal → 分层抽帧
     │   │           → DashScope 逐帧描述 → 镜头摘要/变化校验
     │   └─ audio：CED SED 与 Silero VAD 同时启动
     │              VAD 完成 → MiMo ASR（与 SED 并行）
     │              → 声音边界精修 → 音频片段
     ├─ DashScope 跨模态汇总（短输入单次；长输入局部+全局）
     ├─ indexing：场景/变化/时间线/索引
     └─ output：analysis_detail.json + search_index.json（原子写入）
```

关键点：

- 画面、SED、VAD 从同一时刻开始；ASR 在 VAD 完成后立即启动，与 SED 并行。
- 画面失败/媒体分离失败 = 硬失败；VAD/ASR/汇总失败 = 软降级并写 `warnings`；CED SED 默认硬失败（`audio.sed_failure_policy` 可改 `soft`）。
- 汇总必须等待画面、声音、语言全部完成。

---

## 抽帧修复

旧版本的核心 bug：变化点与锚点使用同一 2 秒网格，时间戳相同后被去重逻辑丢弃；连续运动又把变化窗口合并成整段。新版本：

- `ChangeSignal` 显式记录 `before/after`、峰值、强度、来源（`diff_peak` / `scene_cut`）。
- 帧差峰值做贪心非极大值抑制；镜头切点在 `refine_segments` 之前捕获，并按相邻段拆成单帧信号。
- 变化点优先于锚点；变化点不会被锚点挤掉；每个保留信号至少一帧，预算允许时补第二帧。
- 排除区间内的端点会 relocate 或丢弃，不产生黑屏/纯色/失焦/冻结帧。
- 保留 `frames=[]` 的 `no_usable_frames` 段，避免场景/时间线出现空洞。
- `change_min_span_ms` 默认 1000ms，允许 1 秒级变化前后帧通过校验。
- `Frame` 记录 `requested_ms`、`extracted_ms`、`approximate`；低帧率回退不会伪装成精确时间。`near_duplicate_of` 标记该帧与哪个代表帧近重复（描述复用代表帧）。
- 帧预算：`max_frames_per_segment=16`、`max_change_signals_per_segment=8`、`max_change_frames_per_segment=8`；超过 8 个 change 帧时按信号强度保留最强 8 个，剩余预算给锚点。
- 模型输入压缩：`frames/` 保留原始质量证据；`frames_model/` 另存最大宽度 960、JPEG q4 的副本，只有模型读取副本。可用 `enable_model_frame_compression`、`model_frame_max_width`、`model_frame_jpeg_quality` 调整。
- 批量帧描述：同一 segment 内按 `describe_batch_size`（默认 4）张一组请求，模型返回严格 JSON 数组；缺失/非法时只对缺失帧逐帧回退。
- 近重复帧过滤：请求/拼图前用 32×32 灰度缩略图的平均绝对差（`near_duplicate_max_diff`，默认 0.02）比较；近重复帧不重复上传，复用代表帧描述，并在 `Frame.near_duplicate_of` 记录代表帧。
- 可选拼图模式：`describe_layout="grid"` 时固定 2×2、总图 1920×1080、每格 960×540，格子左上角绘制 `frame_id` 和时间；每请求最多 4 帧，单帧仍独立发送。`separate` 为默认，保持每批独立图片。

`analysis_detail.json` 的 `dimensions.visual.change_signals` 和 `dimensions.visual.sampling` 可以直接看到每个信号选中了哪些帧、是否配对完整。

---

## 声音与语言

- **SED**：CED 按 10 秒窗口分类；同标签相邻窗合并；同类近似同时段标签归并；不同声音允许重叠。
- **VAD**：Silero VAD ONNX（`models/silero_vad.onnx`），16k 单声道，32ms 块；滞回阈值、最小语音/静音、静音起点收尾；输出原始 VAD 区间。
- **ASR**：MiMo-V2.5-ASR。VAD 区间先合并间隔 <500ms 的相邻段，超过 30s 在 VAD 边界/均分处切分；每个句段两端各扩 200ms（夹到相邻中点），写 `clips/speech/*.wav`，再以 Base64 data URI 上传。
- **时间戳**：MiMo 只返回纯文本，没有词级/句级时间戳；`time_basis.speech = "vad_utterance"`，时间范围是 VAD 句段（含 200ms 留边），不是词级时间。不要把它当成精确字幕时间轴。
- **限制**：不做说话人分离；重叠说话、音乐/噪声、方言可能识别不准；ASR 失败按句软降级，整体 `speech.status=partial/unavailable`。

`dimensions.audio.speech_ranges` 是原始 VAD 区间；`dimensions.speech.utterances` 是 ASR 句段（`span` 为 VAD 证据，`asr_span` 为实际上传的留边音频）。

---

## 跨模态汇总

- 模型调用统一经 `model_gateway` 的 `vision` 用途（OpenAI 兼容 `/chat/completions`，默认预设 DashScope `qwen3.8-flash`；视觉描述与跨模态汇总共用该用途）。`storyforge/llm.py` 是网关门面，不再直接使用 DashScope SDK 或 `MultiModalConversation`。
- 短输入（≤180s 且 ≤12000 字符）单次调用；长输入按时间/字符切块，局部并发汇总，再全局合并。
- 输出 `overall`（标题、一句话摘要、跨模态 summary、类型/情绪/关键词/人物/地点/叙事结构/证据/剪辑建议）、`scenes`、`key_moments`、`facets`。
- 校验所有引用 ID/时间；未知 ID 丢弃；`cross_modal` 只有在场景存在声音/语音证据时才保留；关键瞬间 span 由引用证据规范化。
- 模型非法 JSON 会先做一次修复请求；仍失败则确定性降级，`overall.source="fallback"`，两份 JSON 仍然输出。
- 首次真实运行前先 `--check-env` 并在 Web「设置 → 模型服务」确认视觉/ASR 用途配置；如需更换模型或端点，在设置页（或 `model_settings.json`）修改，不再改 `config.json`。`config.json` 中的 `visual.dashscope_model`、`speech.model`、`aggregation.model/temperature/max_tokens` 已标记 deprecated。

---

## 两份 JSON

详细结构见 `analysis_detail.json` 本身和 `HANDOFF.md`。核心分区：

- `meta`：视频、时长、状态、模型、时间基准、参数、warnings。
- `overall`：整体跨模态分析。
- `scenes`：每个 refined visual segment 一个场景，含摘要/标签/叙事角色/跨模态结论/引用 ID/可用区间。
- `dimensions.visual`：segments（帧+摘要）、changes、change_signals、sampling、excluded_ranges。
- `dimensions.audio`：SED events、VAD speech_ranges、clips、status/warnings。
- `dimensions.speech`：utterances、transcript、status/warnings。
- `key_moments`、`timeline`。

`search_index.json` 为紧凑 JSON（UTF-8 字节数 ≤8192），包含 `detail_file`、`detail_ref_format=json_pointer`、`lookup_hint`、整体摘要、场景列表、关键瞬间、分面、转写提纲、统计和 `truncated` 标记。超预算时按确定性顺序裁剪；完整内容永远在详细 JSON 中。

---

## 输出目录

```
outputs/<视频名>/
  analysis_detail.json          # 产品 1
  search_index.json             # 产品 2（≤8KB）
  frames/                       # 采样帧原图（证据）
  frames_model/                 # 送模型的 960px/q4 压缩副本
  frames_grid/                  # grid 模式生成的 1920x1080 拼图（仅模型输入）
  clips/                        # SED 事件片段
  clips/speech/                 # ASR 句段 WAV
  cache/                        # 帧描述/摘要/ASR/汇总缓存
  debug/
    analysis.log
    run_metrics.json
    visual_change_audit.json
    audio_boundaries.json

outputs/<视频名>_frames/        # --frames-only
  frames/                       # 采样帧原图
  frames_manifest.json          # 抽帧清单（segments/frames/signals/sampling）
  media/video.mp4               # 只抽视频轨
  debug/
```

根目录只有两份产品 JSON；`cache/`、`debug/`、`frames_model/`、`frames_grid/` 是内部诊断/缓存，不是下游契约。

---

## 配置

`config.json` 只保留引擎非模型配置；模型 Key/模型名/端点/生成参数由 `<data_dir>/model_settings.json` 经模型网关提供（在 Web 设置页维护）。`config.json` 的关键项：

| 段 | 关键项 |
| --- | --- |
| `visual` | `frame_interval_ms`、`max_frames_per_segment`、`max_change_signals_per_segment`、`max_change_frames_per_segment`、`change_min_span_ms`、`change_peak_min_gap_ms`、`scene_cut_guard_ms`、`change_relocate_search_ms`、`frame_fallback_tolerance_ms`、`describe_batch_size`、`describe_layout`、`enable_near_duplicate_filter`、`near_duplicate_max_diff`、`enable_model_frame_compression`、`model_frame_max_width`、`model_frame_jpeg_quality`；`dashscope_model` 已 deprecated |
| `audio` | CED 路径、SED 窗口、`primary_label_groups`、边界精修、`sed_failure_policy` |
| `vad` | `model_path`、`threshold`、`neg_threshold`、`min_speech_ms`、`min_silence_ms`、`speech_pad_ms`、`threads` |
| `speech` | `language`、`merge_gap_ms`、`max_utterance_ms`、`padding_ms`、`concurrency`、`max_requests`、`payload_style`、`timeout_s`；`endpoint` 字段已移除，`model` 等模型字段 deprecated |
| `aggregation` | `single_max_ms/chars`、`chunk_max_ms/chars`、`concurrency`、`repair_attempts`；`model/temperature/max_tokens` 已 deprecated（模型与生成参数由模型网关视觉用途决定） |
| `output` | `search_index_max_bytes`、`index_max_scenes`、`index_max_utterances` 等 |

`config.local.json` 已清理；如需本地覆盖可自行创建（`.gitignore` 已忽略）。VS Code 默认使用 `config.json`。不要再向 `config.json` 的 `speech` 段写 `endpoint`（`SpeechConfig` 已无该字段，会导致配置构造失败）。

---

## 测试

```powershell
# 在 backend 目录执行，或使用 analysis_engine 下的相对路径
..\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

- 离线和模拟 API 测试默认运行；真实 ffmpeg/VAD 测试需要 ffmpeg 和 `models/silero_vad.onnx`。
- 旧测试要求的 `STORYFORGE_TEST_CONFIG` 环境变量只用于可选的能量边界测试，不是 API key。
- 不做逐字节历史 JSON 对比；改为结构/引用/索引预算校验。

---

## 已知限制

- ASR 时间戳只到 VAD 句段，不是词级；ASR 不做说话人分离。
- SED 仍是 10 秒窗口 + 边界精修，声音类别定位精度受 CED 限制。
- 索引 ≤8KB 是硬预算；长视频会裁剪场景/转写/分面，完整内容看详细 JSON。
- 画面理解/汇总（视觉用途）与 ASR（ASR 用途）依赖模型网关配置，云模型调用会产生费用；首次运行前先 `--check-env`，并在 Web「设置 → 模型服务」确认对应用途。
- 画面与音频并行会竞争 CPU；如果机器核数少，可降低 `describe_concurrency`、`segment_concurrency`、`speech.concurrency`、`ced_threads`。
- 960px/q4 模型副本会损失小文字/人脸细节；如果发现描述变差，调大 `model_frame_max_width` 或调低 `model_frame_jpeg_quality`（两者都在面板可改）。
- 批量帧描述默认 4 张一组；批次越大请求越少，但模型漏项/描述质量风险越高。缺项会自动逐帧回退。
- `grid` 模式每格只有 960×540，拼图还会再压缩一次 JPEG；小文字、远处物体和人脸细节会下降。实测 4 帧拼图约 15–30 秒，通常不比 4 张独立图并发更快，主要用于减少请求数/上传量；默认仍建议 `separate`。
- 近重复阈值过高会把轻微运动帧误判为重复；描述质量异常时先调低 `near_duplicate_max_diff` 或关闭 `enable_near_duplicate_filter`。
- 配置面板的“直接保存”依赖 Chrome/Edge 的 File System Access API；不支持时降级为下载 `config.json`，需手动覆盖。面板中的 `api_keys.json` UI 为历史遗留，运行时不再读取。
- `frames_model/` 是模型输入缓存，可随时删除；下次运行会按需重建。
- 标准 venv 不能直接搬目录；换路径后重建。

---

## 历史文档

旧 schema 阶段文档（`STAGE1_ENVIRONMENT.md` … `STAGE6_CHANGE_AUDIO.md`）已从跟踪文件清理；未被 Git 跟踪的 `outputs/` 目录可能仍保留旧 schema 产物，不作为当前契约。当前实现以本 README、`HANDOFF.md` 和代码为准。
