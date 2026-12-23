# StoryForge 交接说明（当前版本）

> 文档审查注记：模型配置已统一迁到 `<data_dir>/model_settings.json`（经 `model_gateway` 读取，在 Web「设置 → 模型服务」维护），`api_keys.json` 与 `.env` 运行时不再读取；`config_panel.html` 位于 `backend/analysis_engine/`；`storyforge/llm.py` 已是网关门面，不再直接使用 DashScope SDK / `MultiModalConversation`。下文已按当前实现修正相关条目。

> 本版本已用 `analysis_detail.json` + `search_index.json` 取代旧的 `visual.json` / `audio.json` / `combined.json`（schema 3/4/5）。
> 旧阶段文档与旧 schema 产物已从工作区清理（Git 历史仍可追溯）；当前实现以本文件、`README.md` 和代码为准。

## 1. 当前完成情况

- 抽帧修复：`ChangeSignal` + 峰值 NMS + 镜头切点 + relocate + 预算配对 + nearest-neighbor 去重；真实 27s 视频产生 23 个 `reason=change` 帧（旧版本为 0）。
- 帧预算与提速：`max_frames_per_segment=16`、`max_change_signals_per_segment=8`、`max_change_frames_per_segment=8`；超过 8 个 change 帧时按信号强度保留最强 8 个，剩余预算给锚点。
- 批量帧描述：同一 segment 内按 `describe_batch_size=4` 张一组，严格 JSON 数组、精确覆盖；缺失/非法时只对缺失帧逐帧回退。
- 近重复帧过滤：请求/拼图前对 pending 帧做 32×32 灰度缩略图比较（`near_duplicate_max_diff=0.02`）；重复帧复用代表帧描述并记录 `near_duplicate_of`。
- 可选拼图布局：`describe_layout="grid"` 固定 2×2、总图 1920×1080、每格 960×540，格内绘制 `frame_id`/时间；每请求最多 4 帧。默认 `separate`，保留独立图片批处理。
- 模型输入压缩：`frames/` 保留原图；`frames_model/` 另存 960px/q4 副本供模型读取，原图不再上传；grid 拼图写到 `frames_grid/`。
- Silero VAD ONNX：`models/silero_vad.onnx`，无 torch；滞回、静音起点、合并、留边。
- MiMo-V2.5-ASR：按 VAD 句段裁剪 + 200ms 留边，Base64 data URI，并发/重试/缓存/成本上限/软失败。
- 并行管线：画面、SED、VAD 同时启动；ASR 在 VAD 完成后立即启动；汇总等待全部完成。
- 跨模态汇总与视觉描述经 `model_gateway` 的 `vision` 用途（OpenAI 兼容 `/chat/completions`，默认预设 `qwen3.8-flash`）；短输入单次、长输入局部+全局；严格 JSON/ID 校验和确定性 fallback。
- 两份 JSON + `lookup` CLI + `scripts/validate_outputs.py`；`--frames-only` 独立抽帧模式 + `frames_manifest.json`；`--image` 单图片视觉分析；`--timeline-audio` 剪后原声字幕模式。
- `backend/analysis_engine/config_panel.html` 可视化配置面板：File System Access + 下载回退，config.json 为主；面板中 `api_keys.json` UI 与模型字段为历史遗留（模型配置请在 Web 设置页维护）。
- 模型配置统一在 `<data_dir>/model_settings.json`（schema v2，六类用途），后端与分析引擎共用，经 `model_gateway` 解析；`api_keys.json`、`.env`、`config.json` 模型字段运行时不读取，首启也不自动迁移旧 Key。
- 测试：`python -m unittest discover -s tests`（数量以实际运行为准；14 项本地能量测试按环境跳过）。

## 2. 代码地图

| 文件 | 职责 |
| --- | --- |
| `main.py` | CLI：`--demo` / `--video` / `--image` / `--timeline-audio` / `--check-env` / `--frames-only`；参数 `--output` / `--config` / `--model-settings` / `--gateway-root` / `--cut-points` / `--progress-jsonl` |
| `config_panel.html` | 单文件配置面板：config.json、校验、保存/下载回退（`api_keys.json` UI 为历史遗留） |
| `storyforge/pipeline.py` | 媒体分离后并行跑 visual/audio，再汇总；`extract_frames_only` 提供纯抽帧模式 |
| `storyforge/media.py` | FFprobe/FFmpeg；`split_tracks` 并行抽取视频/音频，`include_audio=False` 时只抽视频 |
| `storyforge/visual.py` | 分段、帧差扫描、ChangeSignal、分层抽帧；`prepare_visual` 纯本地准备；`frames_model` 压缩副本 + 近重复过滤 + 批量/2×2 拼图帧描述；DashScope 帧描述/镜头摘要、变化审计 |
| `storyforge/visual_changes.py` | 变化置信度/证据/去重策略；`change_min_span_ms=1000`；POLICY_VERSION v2 |
| `storyforge/audio.py` | CED SED、标签归并、音频分支编排（SED/VAD 并行 → ASR → 边界精修/clips） |
| `storyforge/audio_boundaries.py` | 能量/VAD 边界精修；最终 event ID 1-based |
| `storyforge/vad.py` | Silero VAD ONNX 最小封装 + 概率状态机 |
| `storyforge/asr.py` | VAD 句段构建/切分/留边、MiMo 请求、缓存、软失败 |
| `storyforge/aggregation.py` | 跨模态分层汇总、校验、修复、fallback |
| `storyforge/llm.py` | 模型网关门面（兼容保留 `DashScopeClient` 名称）：经 `model_gateway` 的 `vision` 用途做文本/视觉调用、JSON 解析、重试 |
| `storyforge/cache.py` | JSON 缓存/原子写入/指纹 |
| `storyforge/indexing.py` | 场景 bundles、详细 JSON、≤8KB 索引、裁剪 |
| `storyforge/image_analysis.py` | `--image` 单图片视觉分析 |
| `storyforge/timeline_subtitles.py` | `--timeline-audio` 剪后原声字幕（VAD 区间 + ASR） |
| `storyforge/telemetry.py` | 运行会话/阶段遥测、进度 JSONL 与 debug 产物 |
| `storyforge/output.py` | 原子写两份产品 JSON |
| `storyforge/lookup.py` | JSON Pointer/ID 检索、`--verify` |
| `storyforge/keys.py` | 已弃用的 `api_keys.json` 凭证加载器（仅历史兼容，运行时不读取） |
| `storyforge/config.py` | 配置 dataclass 与校验；路径解析 |
| `storyforge/contracts.py` | 全部数据契约 |
| `storyforge/demo.py` | 离线示例（新 schema） |
| `storyforge/doctor.py` | `--check-env`：依赖（importlib.metadata）、ffmpeg、CED、Silero、`model_settings.json` 及 `vision`/`asr` 用途配置（不再检查 api_keys.json 或 git ignore） |
| `scripts/validate_outputs.py` | 两份 JSON/引用/媒体/索引预算校验 |
| `models/silero_vad.onnx` | Silero VAD 权重（MIT；见 `models/README.md`） |

## 3. 数据流

```
probe_media → split_tracks（视频/音频并行）
  ├─ visual: detect_segments → scan_frame_stats → refine_segments
  │            → build_change_signals（scene cuts 在 refine 前捕获）
  │            → sample_frames → summarize_segment
  └─ audio:  scan_sed_windows ┐
             detect_speech_silero ┘→ transcribe(vad_ranges)
             → merge/collapse → refine_event_boundaries → extract_event_clips
  → build_change_records → aggregate → build_documents → write_results
```

## 4. 输出摘要

### `analysis_detail.json`

- `meta`：`source_video`、`processing_mode`、`duration_ms`、`has_audio`、`status`、`models`、`time_basis`、`settings`、`warnings`。
- `overall`：`source`（model/fallback）、标题、一句话摘要、summary、content_type、tone、narrative_structure、main_subjects、locations、keywords、cross_modal_insights、evidence、editing_suggestions。
- `scenes`：与 `dimensions.visual.segments` 一一对应；`scene_id == segment_id`；含 status、summary、tags、narrative_role、cross_modal、highlight、change/event/utterance IDs、usable_ranges。
- `dimensions.visual`：`segments`（frames + change_ids）、`changes`（change_id、scene_id、span、frame_ids、confidence、audio_event_ids、utterance_ids）、`change_signals`、`sampling`、`excluded_ranges`。
- `dimensions.audio`：`status`、`events`（含 alternatives/clip_id/clip_file）、`speech_ranges`（原始 VAD）、`clips`、`warnings`。
- `dimensions.speech`：`status`、`language_requested`、`utterances`（span=VAD 证据，asr_span=留边上传音频）、`transcript`、`warnings`。
- `key_moments`：`moment_id`、span、title/description/reason、scene_id、modalities、detail_ref。
- `timeline`：scene/visual_change/audio_event/utterance/key_moment 的引用型时间线，按 start/type/id 排序。

### `search_index.json`

- 紧凑 JSON，UTF-8 ≤ `output.search_index_max_bytes`（默认 8192）。
- 顶层 `detail_file`、`detail_ref_format=json_pointer`、`lookup_hint`。
- 整体摘要、场景摘要/标签/叙事角色、关键瞬间、facets、transcript_outline、stats、`truncated` 标记。
- 超预算时按 facets → transcript → key_moments → scene text → skeleton → scene subset → overall 的顺序确定性裁剪；完整内容在详细 JSON。

模型输入副本：`frames_model/` 保存 960px/q4 的 JPEG，仅用于上传；`frames/` 保留原图作为证据。关闭 `enable_model_frame_compression` 后才会直接上传原图。`describe_layout="grid"` 会再从这些副本生成 `frames_grid/` 下的 1920×1080 拼图。

### 时间与 ID 约定

- 全部整数毫秒、左闭右开。
- 1-based：`scene_0001`、`change_0001`、`event_0001`、`clip_0001`、`uttr_0001`、`moment_0001`、`signal_0001`；帧 `f{timestamp:08d}`。
- 语音时间戳来自 VAD 句段，不是词级；`meta.time_basis.speech="vad_utterance"`。

### `--frames-only` 抽帧模式

```powershell
.venv\Scripts\python.exe main.py --frames-only "vedio\体育考试.mp4"
```

- 输出 `outputs/<视频名>_frames/`。
- 只抽视频轨（不生成 `media/audio.wav`）。
- 运行 `prepare_visual`：分段、帧差扫描、黑屏/无用片段检测、变化信号、帧预算/抽帧。
- 输出 `frames/` + `frames_manifest.json`；manifest 包含 `segments`、`frames`、`change_signals`、`sampling`、`excluded_ranges`、`settings`。
- 不调用 DashScope/MiMo，不生成 `analysis_detail.json`/`search_index.json`，不生成 `frames_model/`。
- `scripts/validate_outputs.py` 会自动识别 `frames_manifest.json` 并校验。

## 5. 运行与验证

```powershell
# 以下命令在 backend/analysis_engine 目录执行（统一环境在 backend/.venv）
..\.venv\Scripts\python.exe main.py --check-env
..\.venv\Scripts\python.exe main.py --video "vedio\重邮自由搏击.mp4"
..\.venv\Scripts\python.exe main.py --frames-only "vedio\重邮自由搏击.mp4"
..\.venv\Scripts\python.exe scripts\validate_outputs.py outputs\重邮自由搏击
..\.venv\Scripts\python.exe -m storyforge.lookup --index outputs\重邮自由搏击\search_index.json --verify
..\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

模型配置：在 Web「设置 → 模型服务」维护 `<data_dir>/model_settings.json`；手动运行引擎时可用 `--model-settings <路径>` 指向该文件。配置面板：用 Chrome/Edge 打开 `backend/analysis_engine/config_panel.html` 编辑 `config.json`（其中 `api_keys.json` UI 与模型字段为历史遗留）。

> 下面的真实耗时是引入 16/8/8 帧预算、批处理、960/q4 压缩和帧上限之前的历史测量，仅用于说明瓶颈位置；新配置需要重新测量。

最近一次历史真实运行（27.4s，1080p 竖屏，冷缓存约 289s；热缓存约 88s）：

- 画面分支 123.9s（冷）/ 3.7s（热），音频分支 1.7s；并行。
- 27 帧、4 段、16 个信号、23 个 change 帧、2 条 accepted changes。
- 3 个 VAD 句段、3 次 ASR、8 个 SED 事件。
- 汇总成功（曾因 `max_tokens=4096` 截断 JSON；已改为 8192 并要求紧凑 JSON）。
- `search_index.json` 6578 字节，`validate_outputs.py` 与 `lookup --verify` 均通过。

其他真实回归：

| 素材 | 时长 | 画面 | 声音/语言 | 索引 | 结果 |
| --- | --- | --- | --- | --- | --- |
| `vedio/烟花.mp4` | 57.9s | 11 段 / 56 帧 / 41 change 帧 / 15 accepted changes | 11 SED 事件 / 1 VAD 句段 / 1 ASR | 8037 字节（facets 裁剪） | PASS |
| `vedio/体育考试.mp4` | 17.6s | 1 段 / 18 帧 / 16 change 帧 / 7 accepted changes | 6 SED 事件 / 7 VAD 句段 / 7 ASR | 3571 字节 | PASS |
| 合成无音轨 | 4s | 1 段 / 4 帧 / 4 change 帧 | audio unavailable / no speech | 1969 字节 | PASS，`cross_modal=[]` |

体育考试样例的汇总明确把“三/左右/七/八”等口令与抬腿、摆动、拉伸动作对齐，说明跨模态汇总不是简单拼接。

## 6. 配置速查

### visual 关键项

| 键 | 默认 | 说明 |
| --- | --- | --- |
| ~~`dashscope_model`~~ | deprecated | 画面理解与汇总模型改由模型网关 `vision` 用途决定（默认预设 `qwen3.8-flash`），在 Web 设置页配置 |
| `frame_interval_ms` | 2000 | 锚点/采样粒度 |
| `max_frames_per_segment` | 16 | 单段总帧预算 |
| `max_change_signals_per_segment` | 8 | 单段最多保留的变化信号数 |
| `max_change_frames_per_segment` | 8 | 单段 change 帧硬上限；超出按信号强度保留最强 8 个 |
| `change_peak_min_gap_ms` | 1500 | 帧差峰值 NMS 间隔 |
| `change_min_span_ms` | 1000 | 变化证据最小跨度 |
| `change_before_offset_ms` / `change_after_offset_ms` | 1000 / 0 | 差分信号前后偏移 |
| `scene_cut_guard_ms` | 500 | 切点前后单帧信号半径 |
| `change_relocate_search_ms` | 1500 | 排除区间端点 relocate 搜索半径 |
| `frame_fallback_tolerance_ms` | 1000 | 低于此回退不标记 approximate |
| `describe_batch_size` | 4 | separate 模式每批图片数；1 表示逐帧 |
| `describe_layout` | `separate` | `separate` 独立图片；`grid` 固定 2×2 拼图（1920×1080，每格 960×540） |
| `enable_near_duplicate_filter` | true | 请求/拼图前过滤近重复帧 |
| `near_duplicate_max_diff` | 0.02 | 32×32 灰度缩略图平均绝对差阈值（0–1） |
| `enable_model_frame_compression` | true | 为模型另存压缩副本 |
| `model_frame_max_width` / `model_frame_jpeg_quality` | 960 / 4 | 模型副本最大宽度 / JPEG q |
| `describe_concurrency` / `segment_concurrency` | 4 / 3 | 画面模型并发 |

### audio / vad

| 键 | 默认 | 说明 |
| --- | --- | --- |
| `sed_failure_policy` | `hard` | CED 失败硬失败；可改 `soft` |
| `vad.model_path` | `models/silero_vad.onnx` | Silero ONNX |
| `vad.threshold` / `vad.neg_threshold` | 0.5 / 0.35 | 进入/退出语音 |
| `vad.min_speech_ms` / `vad.min_silence_ms` | 250 / 300 | VAD 最短语音/静音 |
| `vad.speech_pad_ms` | 0 | VAD 本身留边；ASR 的 padding 单独控制 |
| `vad.threads` | 1 | ONNX 线程 |

### speech

| 键 | 默认 | 说明 |
| --- | --- | --- |
| ~~`endpoint`~~ | 已移除 | ASR 端点与 Key 由模型网关 `asr` 用途的 `base_url` / `api_key` 决定 |
| ~~`model`~~ | deprecated | ASR 模型由模型网关 `asr` 用途决定（默认预设 `mimo-v2.5-asr`） |
| `language` | `auto` | auto/zh/en |
| `merge_gap_ms` / `max_utterance_ms` | 500 / 30000 | VAD 句段合并/上限 |
| `padding_ms` | 200 | 上传前每侧扩大 |
| `concurrency` / `max_retries` / `max_requests` | 3 / 3 / 200 | 并发/重试/成本上限 |
| `max_base64_bytes` | 9500000 | 整个请求体上限 |
| `payload_style` | `data_uri` | 备选 `raw_base64` |

### aggregation / output

| 键 | 默认 | 说明 |
| --- | --- | --- |
| ~~`aggregation.model`~~ | deprecated | 跨模态汇总模型由模型网关 `vision` 用途决定 |
| ~~`aggregation.max_tokens`~~ | deprecated | 生成参数由模型网关视觉用途配置决定 |
| `single_max_ms` / `single_max_chars` | 180000 / 12000 | 单次汇总阈值 |
| `chunk_max_ms` / `chunk_max_chars` | 180000 / 8000 | 长视频分块 |
| `concurrency` / `max_retries` / `repair_attempts` | 2 / 2 / 1 | 局部并发/重试/JSON 修复 |
| `output.search_index_max_bytes` | 8192 | 索引硬预算 |
| `output.index_max_scenes` | 24 | 超预算时场景子集上限 |

## 7. 已知坑与注意事项

1. **模型调用统一走 `model_gateway`**：`storyforge/llm.py` 是网关门面，视觉与跨模态汇总经 `vision` 用途的 OpenAI 兼容 `/chat/completions`（默认 DashScope `qwen3.8-flash` + base64 data URI）；不再有 DashScope SDK / `MultiModalConversation` 路径。换模型请在「设置 → 模型服务」修改。
2. **汇总输出长度**：`max_tokens=4096` 会把长 JSON 截断成非法 JSON；当前 8192 + “紧凑 JSON/数组上限”提示。若换更长视频仍失败，继续提高或缩小输入。
3. **MiMo 无时间戳**：只能按 VAD 句段定位；不要把 `utterance.span` 当词级字幕时间。
4. **ASR 成本**：`max_requests=200` 是默认上限；长口播视频可能触顶，超出句段 `status=skipped`。
5. **CED 路径**：`config.py` 故意不对 `ced_cli`/`ced_model` 调用 `resolve()`，避免中文路径破坏 ANSI 参数；改这里要谨慎。
6. **API key**：运行时只从 `<data_dir>/model_settings.json` 读取（经 `model_gateway`）；`doctor` 检查该文件与 `vision`/`asr` 用途配置；`api_keys.json` 已弃用，不要提交任何真实 Key。
7. **运行时**：后端与分析引擎共用一套 Python 3.12 环境与依赖（开发用 `backend/.venv`，打包用可移植的 embeddable 运行时）；开发环境的 venv 路径写死，换路径需重建。
8. **并发竞争**：画面 4×3 并发 + CED 4 线程 + ONNX + ASR；核数少时降低并发。
9. **旧 `outputs/`**：旧 schema 阶段文档已清理；未被 Git 跟踪的 `outputs/` 目录可能仍留有旧产物，不作为当前契约。新代码只写 `analysis_detail.json`/`search_index.json`（或 `--frames-only` 的 `frames_manifest.json`）。
10. **索引裁剪**：长视频会裁剪场景/转写/分面；`truncated` 标记和 `warnings` 会说明；完整内容用 `lookup` 查详细 JSON。
11. **测试跳过**：`test_audio_boundaries.EnergyBoundaryTests` 需要 `STORYFORGE_TEST_CONFIG`；它不是 API key，只是本地测试开关。
12. **模型可用性**：账号/区域不同可能不支持默认模型；若不可用，在 Web「设置 → 模型服务」为视觉 / ASR 等用途选择可用模型或自定义端点（不需要改 `config.json` 或 `llm.py`）。
13. **帧预算**：`max_frames_per_segment=16`、`max_change_signals_per_segment=8`、`max_change_frames_per_segment=8`；这是速度/细节的硬取舍，低于 8 的 change 上限会明显减少模型调用。
14. **模型帧副本**：`frames/` 是原图，`frames_model/` 是 960px/q4 副本；删 `frames_model/` 后会按需重建。改变宽度/质量会使帧描述缓存失效一次。
15. **批量描述**：`describe_batch_size=4` 是段内批处理；某批非法/缺项只回退缺失帧，不会重跑整段。
16. **grid 模式**：`describe_layout="grid"` 固定 2×2、总图 1920×1080；每格 960×540，会损失细节并再压缩一次 JPEG。实测 4 帧拼图约 15–30 秒，通常不比独立图片并发快；仅在需要减少请求/上传量时启用。grid 生成物在 `frames_grid/`。
17. **近重复过滤**：在 `_describe_frames` 中按 pending 帧顺序做贪心比较，重复帧复用最早代表帧的描述；阈值过高可能误合并轻微运动帧。
18. **配置面板**：File System Access 只在 Chrome/Edge + 允许的上下文可用；不可用时保存会下载文件。面板不联网；`api_keys.json` 界面仅为历史遗留，模型配置以 Web 设置页为准。

## 8. 后续可做

- 用人工标注评估抽帧变化帧的召回/精确率、ASR 句段边界和跨模态汇总质量。
- 长视频分层汇总的真实样本验证（当前样本均 <180s，只验证了短路径）。
- 用新 16/8/8、批处理和 960/q4 压缩配置重新测量耗时/质量，并和本文件的历史数据对比。
- 可选说话人分离（MiMo ASR 不提供）和词级时间戳（需要支持时间戳的 ASR）。
- 可选索引 embedding/向量检索；当前索引是结构化检索入口。
- 可选把 `debug/`/`cache/` 做得更细，或提供清理命令。

## 9. 原包参考

原可行性验证代码在 `D:\storyforge可行性验证\`：

| 原文件 | 对应本版本 |
| --- | --- |
| `抽帧.py` / `抽帧new.py` | `visual.detect_segments` / `sample_frames` 的算法来源 |
| `分析.py` | `visual.summarize_segment` 的逐帧描述 + 汇总 |
| `video_sound_tags.py` | `audio.scan_sed_windows` / `merge_sed_windows` |
| `ced.cpp/` | CED 运行时，已精简为 `ced-cli.exe` + `ced-base-f16.gguf` 两个文件 |

本版本新增的 VAD/ASR/汇总/索引/检索不在原包中。