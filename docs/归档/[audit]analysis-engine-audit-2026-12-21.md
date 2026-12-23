> **归档状态：历史审计（归档日期 2026-12-23）**
> 失效原因：本报告基线为 `a4a93c2`（2026-12-21）；其中“图片分析未实施”、`retrieval_service` 依赖 PostgreSQL、帧缓存/压缩/近重复等“现状/缺陷”已被后续实现取代（图片分析已实现并默认开启，检索改为 SQLite BLOB + NumPy + 矩阵缓存，HTTP Session 复用与帧缓存修复已落地）。旧行号与待办清单不能直接作为当前代码依据，仅作历史审计记录保留。
> 当前文档：`docs/architecture.md`、`docs/表说明.md`、`backend/analysis_engine/README.md`、`docs/research/phase1-4` 报告。

# StoryForge 素材分析引擎只读审计报告

> 审计日期：2026-12-21  
> 代码基线：`a4a93c2`（工作区存在与本审计无关的既有未提交改动；本审计未修改任何代码）  
> 审计范围：`backend/analysis_engine/`、`backend/app/services/`、`backend/app/api/routes/`、`backend/app/models/`、`backend/app/schemas/`、`backend/model_gateway/`、`frontend/src/` 中与素材分析/检索相关的部分  
> 证据来源：三条并行只读审计线（抽帧与视觉、音频 VAD/SED/ASR、汇总/索引/向量化/检索/图片）+ 主会话交叉核对；`storage/projects/**/debug/run_metrics.json` 中 66 次成功分析运行（2026-12-02 至 2026-12-20，均在 `a4a93c2` 之前）；已有 `analysis_detail.json` 与帧文件的离线只读统计。  
> 结论边界：未修改代码、未新增测试、未调用外部模型、未做线上 A/B；历史运行数据只作为基线，文中“提速收益”除标注“实测”外均为静态分析或离线模拟估算。第二轮图片分析仅为影响面预研，未实施。

---

## 1. 执行摘要

1. **端到端耗时由云端模型等待主导，不是本地抽帧/VAD。** 66 次历史成功运行中，总耗时中位数 125.4s（P90 188.9s，最大 535.3s）；视觉分支中位数 82.0s，聚合中位数 44.6s，音频分支中位数 0.76s；按总耗时求和口径，视觉占 67.2%、聚合占 34.7%、音频占 1.0%、本地视觉准备仅占 1.9%。视觉与音频并行，但聚合必须等两者全部完成。
2. **当前已经有较充分的并发，不应把“加线程”当作首要方案。** 视频/音频 2 线程并行；音频内部 SED 与 VAD 并行、VAD 完成后 ASR 与 SED 并行；视觉按 `segment_concurrency=3` 并发段、每段内按 `describe_concurrency=4` 并发批（理论上限 12 个在途视觉请求）；聚合局部块并发 2。当前缺少的是全局并发预算/限流和结果复用，而不是基础并发结构。
3. **抽帧确实有重复帧去重，但不是感知哈希，且作用域很窄。** 现有 `_filter_near_duplicates` 对**同一段内、缓存未命中的 pending 帧**做 32×32 灰度缩略图平均绝对差 ≤ `near_duplicate_max_diff=0.02` 的贪心比较，发生在模型调用/拼图之前；重复帧不删除，只复用代表帧描述并记录 `near_duplicate_of`。66 次历史运行共 857 帧，只过滤 8 帧（0.93%）；字节完全相同的重复为 0。
4. **升级为“精确哈希 + 全局感知哈希”有收益，但当前语料上不要把预期抬得过高。** 离线模拟中，全局 dHash≤6 若**不保护** `reason=change`/帧差信号帧，可命中约 4%–5% 的帧，但其中大量是变化证据帧；强制保护变化/信号/切点帧后，在现有段内过滤基础上额外只能省约 **0.7%–1.6%** 的图片请求。静态/重复镜头长视频上限更高。去重改动应先做“保护证据帧 + 修复 `near_duplicate_of` 未入缓存”的低风险修复，再按实验阈值启用全局近重复。
5. **最大的“无损”提速来自跨 run 复用与传输层。** 帧描述、段摘要、聚合、ASR 缓存全部放在每次新建的 `analysis/<media_id>/<run_id>/cache/` 下，66 次生产运行 `cache_hits=0`、`summary_cache_hits=0`、`aggregation_cache_hits=0`；重跑、失败重试、改配置重分析都会重新付费调用模型。另有 849 次逐帧 ffmpeg 压缩子进程（总外部命令 1511 次）、引擎子进程每次 HTTP 新建连接、全片被多个阶段重复解码等低风险工程点。
6. **第二步图片分析可行，推荐最小契约方案，不改表结构。** 上传层已支持图片（`file_type=image`、magic 校验、预览）；当前只在 `AnalysisService.start_analysis` 等服务层拒绝。推荐引擎新增 `--image` 单次视觉调用，复用 `analysis_runs/analysis_documents/analysis_chunks` 和现有 `overall/detail` 文档结构，只产出一个 `kind="overall"` 分块（`metadata.media_type="image"`、时间跨度为空）。这样检索服务天然可命中，无需迁移数据库；但必须改分析入口、引擎路由、前端/Agent 的若干“仅视频”判断，并隔离 `pipeline_signature` 以免让已有视频分析结果全部失效。

---

## 2. 当前分析引擎完整流水线

### 2.1 端到端时序

```text
FastAPI POST /projects/{id}/media/{media_id}/analysis  (或 /analysis/start-all)
  -> AnalysisService.start_analysis: 创建 analysis_runs(queued)，提交线程池
  -> AnalysisEngineRunner: 子进程 python analysis_engine/main.py --video ... --output <run_dir>
       probe_media (ffprobe)
       split_tracks (ffmpeg 并行抽视频轨 copy + 音频轨 16k 单声道 wav)
       ┌─ visual 分支 ────────────────────────────────────────────────┐
       │ prepare_visual（全部本地串行）                               │
       │   detect_segments (PySceneDetect)                            │
       │   scan_frame_stats (ffmpeg 1fps 160px + 帧差/清晰度)          │
       │   refine_segments / detect_black_ranges / 不可用区间          │
       │   build_change_signals -> sample_frames（ffmpeg 批量/单点）    │
       │ analyze_visual: segment_concurrency=3 并发 summarize_segment │
       │   cache 查询 -> 段内近重复过滤 -> batch(4) 并发描述(4)          │
       │   -> 段摘要/变化校验（每段 1 次文本模型）                      │
       └──────────────────────────────────────────────────────────────┘
       ┌─ audio 分支（与 visual 并行）───────────────────────────────┐
       │ SED(CED，逐 10s 窗串行子进程) ─┐                             │
       │ VAD(Silero ONNX，逐 32ms)     ─┴ 并行                         │
       │ VAD 完成 -> ASR(MiMo，句段并发 3，与 SED 并行)                │
       │ 等 SED/ASR -> 合并标签 -> 边界精修 -> 裁剪事件 clips           │
       └──────────────────────────────────────────────────────────────┘
       两者都完成 -> build_change_records -> aggregate（短输入 1 次 / 长输入局部并发 2 + 全局 1 次）
       -> build_documents -> 原子写 analysis_detail.json + search_index.json
  -> 后端读回两份 JSON、校验 schema、写 analysis_documents(overall=index, detail=detail)
  -> chunk_builder 切块（7 类） -> EmbeddingService（16 条/批串行 -> gateway 实际 10 条/次串行）
  -> 事务写入 analysis_chunks(is_active=False) -> _activate_run 切换旧/新 active -> 可检索
```

### 2.2 分阶段实现位置

| 阶段 | 核心函数 / 文件 | 说明 |
|---|---|---|
| 探测/分轨 | `backend/analysis_engine/storyforge/media.py:141-199`；`pipeline.py:54-58` | `probe_media` 与 `split_tracks` 各跑一次 ffprobe；视频/音频抽取 2 线程并发 |
| 镜头切分 | `visual.py:68-97` | PySceneDetect AdaptiveDetector，`threshold=3`、`min_scene_len_frames=15`、`window=2` |
| 帧差/清晰度扫描 | `visual.py:175-228` | ffmpeg 以 `scan_interval_ms=1000`、160px 宽抽缩略图；计算 diff/std/Laplacian blur |
| 长镜头切分/排除区间 | `visual.py:504-560` | `max_segment_ms=30000`/`target=20000`；黑屏 ffmpeg blackdetect；纯色/模糊/冻结由统计阈值判定 |
| 变化信号 | `visual.py:320-453`；`visual_changes.py` | diff 峰值 NMS（1500ms）+ 场景切点信号；每段最多 8 个信号 |
| 选点抽帧 | `visual.py:672-948` | 变化点优先（最多 8 个 change 帧）、锚点补足（`frame_interval_ms=2000`）、总预算 16 帧/段；ffmpeg 单点或按 2500ms 分组批抽 |
| 模型帧副本 | `visual.py:955-999` | 每帧单独启动 ffmpeg，缩到 960px、`-q:v 4` 写入 `frames_model/`；原图留作证据 |
| 近重复过滤 | `visual.py:1043-1094,1373-1429` | 32×32 灰度 MAE ≤ 0.02，仅段内缓存未命中帧；重复帧复用代表描述 |
| 帧描述 | `visual.py:1190-1358` | 默认 `separate`、4 帧/批、批并发 4；严格 JSON 数组，合法但缺项只补缺失帧，整批异常则整批逐帧回退 |
| 段摘要/变化校验 | `visual.py:1552-1607,1629-1743`；`visual_changes.py:39-109` | 每段 1 次文本模型；校验置信度≥0.75、跨度≥1000ms、至少 2 帧且描述不重复；按引用帧首尾重写变化区间 |
| 音频 SED | `storyforge/audio.py:47-121` | 10s 窗、10s hop（无重叠），每窗一个 `ced-cli` 子进程，串行 |
| 音频 VAD | `storyforge/vad.py:144-178` | Silero ONNX，每次调用重建 Session；16k、512 样本/块（32ms），阈值 0.5/0.35 |
| 音频 ASR | `storyforge/asr.py:257-389` | VAD 句段合并/切分/留边 200ms；句段并发 3；走 gateway；仅缓存 ok/empty |
| 音频精修/clips | `storyforge/audio_boundaries.py:102-161`；`audio.py:301-353` | 在 ASR 完成后串行执行；语音按 VAD 裁剪、非语音能量包络精修（10ms hop） |
| 跨模态汇总 | `storyforge/aggregation.py:718-834` | ≤180s 且 ≤12000 字符单次；否则按 180s/8000 字符切块，局部并发 2 再全局 1 次；JSON 修复 1 次 |
| 文档/索引 | `storyforge/indexing.py:612-634`；`output.py:35-62` | 生成 detail(schema 2.0)/index(schema 1.0，≤8192 字节，逐步裁剪)；detail_ref 为 JSON Pointer |
| 后端入库 | `backend/app/services/analysis_service.py:545-631`；`analysis_ingest.py:129-238` | 校验→切块→Embedding→同一事务写 documents/chunks→成功后切换 active |
| 切块 | `backend/app/services/chunk_builder.py:334-680` | 7 类：overall/scene/utterance/moment/frame/audio_event/change；长文本按 1200 字符阈值切分 |
| 向量化 | `backend/app/services/embedding_service.py:206-298` | 文本 hash 去重→查 `embedding_cache`→按 16 条/批串行请求→L2 归一化→逐批独立 session 写缓存 |
| 检索 | `backend/app/services/retrieval_service.py:24-128` | 查询 embedding→余弦距离→project_id+is_active+embedding 非空→可选 media_id/kinds/时间窗→按 kind 配额采样 |

### 2.3 并发、等待 IO 与重复计算

**已在并行：**

- 视频轨/音频轨抽取：`media.py:175-188`，2 线程，各占一个阻塞的 ffmpeg 子进程。
- visual / audio 主分支：`pipeline.py:68-84`，2 线程；聚合等待两者都完成。
- audio 内部：SED 与 VAD 并行（`audio.py:403-425`）；VAD 完成后 ASR 启动并与 SED 并行；ASR 内部再开最多 3 线程（`asr.py:326-334`）。
- 视觉：段级 3 并发（`visual.py:1942-1968`），段内批级 4 并发（`visual.py:1389-1425`）；批并发上限 `3×4=12`，没有全局信号量。
- 聚合：长输入局部块并发 2（`aggregation.py:771-807`），全局调用在全部局部完成后执行；短输入单次调用。

**主要等待点：**

- **模型 HTTP 等待**是当前端到端主耗时：视觉帧描述/段摘要、聚合、ASR 都是同步 HTTP 请求；历史运行中视觉批/摘要与聚合合计占端到端耗时 90% 以上（按阶段求和口径）。
- 本地视觉准备阶段串行等待 ffmpeg/PySceneDetect：`detect_segments`→`scan_frame_stats`→`blackdetect`→`sample_frames`，全片画面轨被 PySceneDetect、缩略图扫描、blackdetect、抽帧多次独立解码。
- 每个模型输入副本由一次 ffmpeg 子进程生成（`_prepare_model_frame`）；历史 66 次运行有 849 次 `model_frame_compressed`，总 `external_commands=1511`。
- 子进程 HTTP 每次调用新建连接：引擎侧 `RequestsTransport.post_json` 直接 `requests.post`（`backend/model_gateway/transport.py:133-155`），未复用 `requests.Session`；FastAPI 进程内的 HttpxTransport 才有连接池。

**重复计算/重复读取：**

- `probe_media` 与 `split_tracks` 各做一次 ffprobe（`media.py:144,157`）。
- 帧描述缓存位于 run 目录，且指纹包含 `timestamp_ms` 与完整原图 SHA-256；同一画面换时间戳/跨 run 无法命中。生产 66 次运行 `cache_hits=0`、`summary_cache_hits=0`、`aggregation_cache_hits=0`。
- 聚合在短输入路径重复 `_input_payload`/`_json`（`aggregation.py:206-207,747-748`）；`build_scene_bundles`、`build_change_records` 在聚合与 `build_documents` 各构建一次（`aggregation.py:728`、`indexing.py:620-623`）。
- `chunk_builder` 中 `_frame_chunk_candidates` 在 frames 与 changes 两段各扫描一次；scene 循环对每个 scene 扫描全部 changes（O(scenes×changes)）；`text_sha256` 在切块、入库、embedding 内多次重复计算。
- Embedding 服务按 16 条/批串行；gateway 对 qwen3.7 embedding 实际按 10 条上限拆成串行 HTTP（`catalog.py:331`、`gateway.py:486-516`），因此 ingest 的 `embedding_calls` 会低估真实 HTTP 次数。
- 音频：`media/audio.wav` 被 SED、VAD、ASR 切片、边界精修、事件 clips 多次读取；ASR 写出的 `clips/speech/*.wav` 又计算 SHA-256、再 `read_bytes()` 上传；边界精修和 clips 在 ASR 后才串行执行，与 ASR 无数据依赖。
- 音轨/语音时间线字幕（`--timeline-audio`）每次在临时目录渲染混音并跑 VAD/ASR，临时目录随请求删除，跨请求永远冷缓存（`backend/app/services/timeline_subtitles.py:86-119`）。

### 2.4 历史运行基线（66 次成功运行，只读统计）

数据位于 `storage/projects/**/debug/run_metrics.json`，筛选 `mode=analysis` 且 `status=success`；时间为引擎阶段耗时，不含后端切块/Embedding/入库。合计总耗时 9313.2s；各阶段求和会因 visual/audio 并行重叠而超过 100%。

| 指标 | 合计 | 中位数 | P90 | 最大 |
|---|---:|---:|---:|---:|
| 总耗时（s） | 9313.2 | 125.44 | 188.85 | 535.32 |
| visual 分支（s） | 6256.6（67.2%） | 82.01 | 143.06 | 428.72 |
| aggregation（s） | 3227.7（34.7%） | 44.56 | 61.66 | 254.79 |
| audio 分支（s） | 90.7（1.0%） | 0.76 | 2.50 | 8.50 |
| 本地视觉准备 4 阶段合计（s） | 176.8（1.9%） | 2.04 | 4.68 | 18.56 |
| probe+split（s） | 16.1（0.2%） | 0.21 | 0.26 | 1.25 |

| 计数器（66 次合计） | 数值 |
|---|---:|
| 视觉段 / 非空段 | 98 / 97 |
| 采样帧 | 857 |
| 帧描述请求（图片数） | 849 |
| 帧描述批次 | 252 |
| 段摘要请求 | 97 |
| 聚合请求 | 66 |
| ASR 请求 | 57 |
| 经现有近重复过滤剔除的帧 | 8（0.93% 的 857 帧） |
| 压缩模型帧 / 外部命令 | 849 / 1511 |
| 帧描述缓存 / 摘要缓存 / 聚合缓存命中 | 0 / 0 / 0 |

> 说明：这 66 次运行发生在 `a4a93c2` 之前，当前代码已包含并发批描述/段并发逻辑，但仍未做跨 run 缓存；因此这些数字作为“瓶颈位置”的基线可信，**不是当前 HEAD 的新 A/B 基准**。第二步实施时需要固定同一组视频重跑前后对比。

---

## 3. 抽帧与重复帧去重专项

### 3.1 现有实现到底是什么

- **算法**：`_near_duplicate_signature` 用 OpenCV 读灰度、`INTER_AREA` 缩到 32×32、归一化到 [0,1]；`_filter_near_duplicates` 对当前代表帧计算平均绝对差，≤ `near_duplicate_max_diff=0.02` 判为近重复（`visual.py:1043-1094`）。这是低分辨率灰度 L1 帧差，**不是内容哈希、dHash、pHash、SSIM**。
- **作用域**：只在 `summarize_segment -> _describe_frames` 内，对**同一视觉段**的 `pending` 帧执行；`pending` 是缓存未命中的帧，缓存命中的帧不参与比较，跨段不比较（`visual.py:1383-1384,1648-1667`）。
- **时机**：位于模型调用、批次切分、grid 拼图之前，因此命中的帧不进入模型图片输入。
- **结果处理**：不删除帧、不改变时间轴；仅令 `near_duplicate_of=代表帧`，并把代表帧的描述赋给重复帧（`visual.py:1427-1429,1680-1685`）。重复帧仍会以文本行进入段摘要 prompt。
- **实测效果**：离线复现当前段内 32×32 L1≤0.02，恰好得到 8 帧，与 66 次运行的 `near_duplicate_frames_filtered=8` 一致；说明有效但命中率极低。
- **已发现缺陷**：
  1. 帧缓存条目只保存 `size/fingerprint/description`，没有保存 `near_duplicate_of`（`visual.py:1687-1691`）；同目录二次运行时缓存命中会恢复为 `None`，而摘要指纹包含该字段（`visual.py:1487`），会造成摘要缓存 miss 且输出元数据不一致。
  2. 过滤可能吞掉变化证据：最大单次样本中当前过滤 6 帧，其中 5 帧为 `reason=change` 且被最终变化/信号引用；由于帧仍在列表中且复用描述，变化前后的“独立观察”会丢失，两个近重复帧描述相同还可能被 `parse_summary` 的“证据描述需至少两种”规则拒绝（`visual_changes.py:95-97`）。
  3. 压缩副本 `frames_model/{原名}` 只按 mtime 复用（`visual.py:951-971`），同目录修改宽度/质量参数后可能继续使用旧压缩图，而描述缓存指纹已按新参数失效，导致缓存键与实际模型输入不一致。

### 3.2 离线去重模拟（857 帧、66 次运行）

| 策略 | 命中/剔除帧数 | 占 857 帧 | 说明 |
|---|---:|---:|---|
| 字节完全相同的 SHA-256 | 0 | 0% | 当前语料无字节级重复 |
| 现有段内 32×32 L1≤0.02 | 8 | 0.93% | 与生产计数一致 |
| 全局 dHash≤6（不保护 change） | 39 | 4.6% | 主会话独立模拟；其中大量为 `reason=change` |
| 全局 dHash≤6 + 强制保护 change/信号/切点 | 在现有 8 帧基础上额外约 6 帧 | 额外约 0.7% | 视觉审计线按保护规则模拟，不同 resize 实现略有差异 |
| 全局 dHash≤8 + 强制保护 | 额外约 14 帧 | 额外约 1.6% | 阈值越宽越触及被最终引用的锚点证据 |

> 两套离线脚本的 dHash resize 实现/保护条件不同，因此给出区间而非单点精确值。结论一致：**不保护变化帧时收益看似 4%–5%，但会伤证据；保护变化/信号帧后，当前语料额外节省只有约 1% 量级**。高度静态/重复镜头长视频会更高（样本中单条静态视频 dHash≤6 命中可达 8/10 帧，但其中有大量 change 候选）。

### 3.3 建议插入点与策略

**推荐位置：** `prepare_visual()` 返回之后、`analyze_visual()` 启动段级线程池之前（`visual.py:1919-1942` 之间），增加纯本地、确定性的全局去重阶段：

1. 先按帧文件计算内容 SHA-256（精确重复，零语义风险）+ dHash64（近重复）；
2. 按时间/段顺序贪心建立全局代表表；B 段重复帧映射到 A 段代表帧；
3. 通过预计算映射传给各段 `summarize_segment`，只跳过重复帧的图片上传，复用代表描述；**不删帧、不改时间戳、不改 `change_signals`**；
4. **保护规则**（默认强制）：`reason=change`、带 `change_signal_id`、场景切点 `scene_cut_guard_ms=500` 邻域、转场/排除区间边界帧不参与跨段合并；必要时用 `FrameStat.diff > motion_threshold=8` 做运动门控；
5. 新策略版本纳入 `_summary_fingerprint`/缓存 policy 版本；同时把 `near_duplicate_of` 存进帧缓存条目，修复 warm run 缺陷。

**不建议：** 在 `_select_points`/`sample_frames` 之前按帧差删点（会改变变化信号配对和证据时间轴）；用帧差峰值检测替代去重（两者职责不同）；用跨段“等待代表帧描述”的阻塞设计（并发下可能死锁/结果依赖调度顺序，若做跨段复用应使用预计算映射或只复用已完成结果）。

### 3.4 能省多少视觉调用

设段帧数 `n_i`、批大小 `B=4`、非空段数 `S`：图片数从 `Σn_i` 降为 `Σ(n_i-d_i)`；批次数为 `Σceil((n_i-d_i)/B)`；段摘要仍是每段 1 次、聚合 1 次，**不会因去重减少**。因此：

- 当前平均语料（每段约 8.7 帧、2.6 批）：保护 change 后额外减少约 0.7%–1.6% 图片，批次可能 0–1 批，总模型调用节省约 0.5%–1.5%；**单靠去重无法显著降低端到端耗时**。
- 中等多段视频（20–65 帧）：现有 + 全局受保护去重合计约省 1%–5% 图片，批次 0–2 批。
- 高度静态/重复镜头长视频：若重复率 10%–20%，图片和批次可省约 10%–20%；这是去重真正的上限场景。
- 若未来决定“允许变化帧复用描述”（仅当产品接受变化证据以文本映射而非独立观察呈现），全局 dHash≤6 可省约 4%–5% 图片，但必须配套质量回归测试和人工抽检，不能默认打开。

---

## 4. 可提速点清单（按收益/改动量排序）

> 排序原则：优先“无需改变输出语义、单位改动收益高”的项。历史占比为 66 次运行求和口径；具体收益数字除标注外为估算。

| 优先级 | 提速点 | 证据 | 预期收益 | 改动量 | 风险/契约 | 建议 |
|---|---|---|---|---|---|---|
| P0 | **跨 run 内容寻址缓存**：帧描述/段摘要/聚合/ASR/SED/VAD 按素材或内容指纹缓存到项目级/全局目录，而不是随 run 删除 | `visual.py:1432`、`aggregation.py:41-42`、`asr.py:30`；`analysis_service.py:420-425`；66 次运行缓存命中均为 0 | 重跑/失败重试/改配置重分析可省 849 级图片调用与数十秒聚合；首次分析无收益 | 中 | 中：必须可靠包含模型、prompt、参数、配置版本；注意跨项目隔离与清理 | 第二步优先设计并落地最小版（先帧描述+段摘要+聚合） |
| P0 | **引擎侧复用 HTTP 连接**：`RequestsTransport` 持线程安全/线程局部 `requests.Session`，配置连接池 | `backend/model_gateway/transport.py:133-155`；`bootstrap.py:16-28`；ASR/视觉/聚合每次请求新建 TCP/TLS | 每次请求省建连握手；请求数越多越明显（57 次 ASR、252 批视觉、66 次聚合） | 小 | 低：不改输出；验证代理/证书/超时语义 | 可立即做，先做基准计时 |
| P0 | **模型帧副本改进程内生成或抽帧时同步产出**：用 cv2/imencode 替换每帧一次 ffmpeg 子进程 | `visual.py:955-999`；66 次共 849 次压缩、外部命令 1511 次 | 本地子进程和磁盘临时操作大幅减少；长视频/高分辨率更明显；历史样本本地准备仅约 2s/run，端到端增幅有限 | 小 | 低–中：像素/文字质量需对比；把压缩实现版本写入缓存指纹 | 可立即做 |
| P1 | **近重复去重补强**：修复 `near_duplicate_of` 缓存缺失；新增精确 SHA + 全局 dHash/L1 双阈值，默认保护 change/信号/切点；只跳过上传、不删帧 | `visual.py:1043-1094,1379-1429,1687-1691`；离线模拟见第 3.2 节 | 当前语料额外约 0.7%–1.6% 图片（受保护）；静态/重复长视频 10%–20%；修复正确性缺陷 | 中 | 中：阈值/保护规则必须回归，避免伤变化证据；不改输出 schema | 先做缓存修复+保护规则，阈值校准后开启全局 |
| P1 | **合并全片解码 + 抽帧并发**：把 blackdetect 融入缩略图扫描或一次 ffmpeg 输出统计与黑屏；并行抽帧分组；去掉重复 ffprobe | `visual.py:175-228,132-163,817-948,1761-1816`；`media.py:144,157`；本地视觉准备 66 次共 176.8s（占 1.9%，最大单次 18.6s） | 当前短视频约省 1–3s/次；长/高分辨率视频和 CPU 紧张时收益放大 | 中 | 中：黑屏边界/排除区间数值可能变化，需要版本化与对比测试；去重 ffprobe 无风险 | 先做 ffprobe 去重与抽帧组并发；合并解码需校准黑屏语义 |
| P1 | **汇聚阶段优化**：`concurrency` 2→3/4（需质量/限流测试）；避免短输入重复构造 payload；全局缓存命中前置检查；长视频切块构建复用 | `aggregation.py:157-226,747-825`；历史聚合中位数 44.6s（求和占 34.7%） | 长输入局部块多时可缩短；当前短视频多为单次调用，主要是调参/减少重复 CPU；跨 run 缓存仍是最关键 | 小–中 | 中：改 `config.json` 会改变视频 `pipeline_signature`；高并发可能触发 429；输出不变 | 先做无契约变化的构造重构；并发调整需配套限流和签名策略 |
| P1 | **Embedding 批次并行并贴合 gateway 上限**：按 10 条切分并发；减少重复 hash/独立 session 写入；`api_calls` 反映真实 HTTP | `embedding_service.py:206-298`；`gateway.py:486-516`；`catalog.py:331`；历史引擎指标不含此段耗时 | 长视频帧块多时冷缓存入库明显缩短；当前短视频块数少收益有限 | 中 | 中：限流、并发写缓存冲突、计数语义变化；无响应契约变化 | 在第二步或单独迭代中做，先加基准 |
| P1 | **时间线字幕持久缓存**：`--timeline-audio` 改用项目级缓存目录，保留 ASR/VAD 结果 | `backend/app/services/timeline_subtitles.py:86-119`；`asr.py:301,349-350` | 同一成片重复生成字幕/失败重试可省 VAD+ASR 费用；对普通视频分析无影响 | 中 | 低–中：缓存隔离、清理、失败不缓存 | 若字幕流程会被重复触发，优先做 |
| P1 | **音频分支小优化**：精修+clips 与 ASR 并行；SED 窗口有限并发/批处理（需确认 ced-cli 能力）；VAD Session 复用；ASR 缓存命中时避免重复写/读 WAV | `audio.py:403-484`；`audio_boundaries.py`；`vad.py:144-178`；`asr.py:148-185,225,247,332` | 历史音频分支中位数 0.76s、P90 2.5s、最大 8.5s（含 11 次 ASR 4.4s）；对端到端收益 <1%–3%，高语音密度长视频/纯音频模式才有感 | 小–中 | 低（并行精修）；中（SED 并发/CPU 竞争）；重新分段会改输出，风险高不建议 | 精修并行可顺手做；SED 批处理先验证 CLI；不要盲目改 10s 窗口 |
| P2 | **SED/VAD/边界精修结果缓存**：按音频摘要+配置缓存到共享目录 | `audio.py:80-121`；`vad.py:144-178`；`audio_boundaries.py:102-161` | 跨 run 重跑省 0.6–2.3s；首次运行无收益 | 中 | 中：缓存键遗漏模型/阈值会产出错误事件 | 并入跨 run 缓存总体设计 |
| P2 | **索引/切块微优化**：`fit_index` 避免多轮全量 JSON 测量；`build_documents` 复用聚合已建 bundles/changes；`build_chunks` 一次构建 frame/change 映射并复用 hash | `indexing.py:469-634`；`output.py:43-61`；`chunk_builder.py:264-303,505-610` | CPU 秒级/毫秒级；帧/场景越多越明显；不影响端到端模型等待 | 小 | 低：必须保证排序、8KB 裁剪和 key 完全一致 | 有空再做，配套黄金输出对比 |
| P2 | **检索侧优化**：相同 query 的进程内 LRU（带 model/dim 失效）；按需增加 media_type 过滤；评估候选池/quota | `retrieval_service.py:36-120`；`embedding_service.py:206-258` | 重复查询免一次 embedding 网络往返；单次查询主要耗时仍是查询 embedding | 小 | 低–中：缓存一致性与 DTO 扩展 | 图片检索落地时一并评估 |
| 实验 | **调整视觉 batch/压缩尺寸/并发/布局**：`describe_batch_size` 4→6/8、更高并发、降分辨率、grid 模式 | `config.json:31-56`；`visual.py:1244-1358`；文档记录 grid 4 帧约 15–30s、通常不更快 | 可能减少请求轮次但增加漏项/细节损失/429；历史已有 960/q4 压缩 | 小（调参） | 中–高：质量下降风险；需业务基准集 | 不在无质量基准时调参；默认保持 separate、960/q4 |

**关于“音频分支占比很小”的说明：** 历史视频分析中音频只占约 1%（中位 0.76s），常规端到端优化应聚焦视觉/聚合/缓存；音频并发与缓存优化主要服务无视觉分摊的时间线字幕、长口播或大批量重复分析场景。另注意 `--timeline-audio` 每次冷缓存是独立于视频分析的明确浪费点。

---

## 5. 第二步图片素材分析：影响面预研（未实施）

### 5.1 现状

- **上传已支持图片**：`allowed_image_extensions` 包含 png/jpg/jpeg/webp/gif/svg（`backend/app/core/config.py:53`）；`LocalStorageService.save_video_upload` 按后缀+文件头魔数识别为 `media_type="image"`（`storage/local.py:168-232,499-519`）；`MediaService.upload_video` 写入 `media_files.file_type="image"` 和 `content_sha256`（`media_service.py:26-48`）；已有 `backend/tests/test_media_audio.py:69-109` 覆盖 PNG 上传与编辑素材 overlay。
- **分析入口拒绝图片**：
  - `AnalysisService.start_analysis`：`audio` 拒绝，`!= "video"` 统一拒绝（`analysis_service.py:391-394`）；
  - `start_all_analysis` SQL 只选 `file_type == "video"`（`analysis_service.py:268-277`）；
  - 引擎 `main.py` 没有 `--image` 模式；`probe_media` 要求有视频流/有效时长（`storyforge/media.py:141-150`）；
  - `GET .../analysis-window` 对非视频返回 409（`api/routes/analysis.py:378-383`）；Agent `probe_asset` 对非视频直接返回“没有内容分析”（`agent/read_tools.py:416-421`）。
- **检索层不排斥图片**：`RetrievalService.search` 只过滤 `project_id + is_active + embedding 非空`，不检查 `MediaFile.file_type`，`kinds` 是开放列表（`retrieval_service.py:42-65`）；只要图片 run 激活且有 chunk，默认检索可命中。但带时间窗的检索会因 `start_ms/end_ms IS NOT NULL` 排除无时间图片块（`retrieval_service.py:57-64`）。
- **前端仍是视频专用**：`ProjectDetailView.vue` 仅把 video 纳入可分析列表、非视频行显示“无需内容分析”，`seekToMedia` 对非视频直接 return；`AnalysisSearchPanel.vue` 的素材下拉只列 `file_type === 'video'`；`format.ts` 固定 7 类 kind 选项。

### 5.2 推荐最小契约方案

**一句话：引擎加 `--image`；一次视觉模型调用产出 overall 同构对象；复用现有两文档 + 一个 `overall` chunk 入库；检索零改即可命中；不改数据库表。**

- **引擎**：`main.py` 新增 `--image`，调用新模块（建议 `storyforge/image_analysis.py`）：
  - 本地校验图片可解码并读取宽高（不跑 ffprobe 视频流、不跑 split_tracks、VAD、SED、ASR、聚合）；
  - 通过现有 gateway `Purpose.VISION` 发**恰好一次**图片请求（图片 + 严格 JSON prompt），要求返回 `title/one_line_summary/summary/content_type/tone/keywords/main_subjects/locations`；
  - 解析失败时按“确定性 fallback”写 `overall.source="fallback"` 和 warning，不二次调用模型（保持“看一次图”）；
  - 产出 `analysis_detail.json`：`schema_version="2.0"`、`meta.media_type="image"`、`meta.processing_mode="image_analysis"`、`duration_ms=null`、`has_audio=false`；`overall` 与视频同构（`narrative_structure=[]`、`cross_modal_insights=[]`、`editing_suggestions=[]`、证据 ID 数组为空）；`scenes=[]`、`key_moments=[]`、`timeline=[]`；`dimensions.visual/audio/speech` 保留键，内部 `segments/changes/events/utterances` 均为 `[]`（满足现有 `validate_documents`）；
  - 产出 `search_index.json`：`schema_version="1.0"`、`overall` 复用现有投影、空 scenes/key_moments/facets、stats 全 0；`fit_index` 天然≤8KB。
- **标签**：最小方案复用 `overall.keywords` 作为标签（可加 metadata 中的 `tags` 副本，不改顶层 schema）；若产品要求独立 `tags` 字段，再作为可选字段扩展并在切块文本/前端类型中同步。
- **后端**：`analysis_service.start_analysis` 允许 `image`（仍拒绝 audio/其他）；`start_all_analysis` 查询改为 video+image（可加 feature flag）；`AnalysisEngineRunner.build_command` 按 `media.file_type` 传 `--image`/`--video`；`ingest_run` 与 `chunk_builder` 基本零改动（空 scenes 时只生成 `overall` chunk）；`overall` chunk 的 `start_ms/end_ms` 为 `None`，`metadata.media_type="image"`。
- **检索**：默认、`media_id`、`kinds=["overall"]` 均可命中图片 overall；时间窗查询不返回图片（保持 SQL 现状并写入文档）。可选：`RetrievalItem` 增加 `media_type`，`AnalysisSearchRequest` 增加可选 `media_types` 过滤。
- **chunk kind 选择**：推荐 `kind="overall"`、`chunk_key="overall"`、`ref="/overall"`；不新增 kind，现有 7 类、前端筛选、`test_chunk_builder` 契约全部不变。若必须按“图片”单独筛选，再新增 `kind="image"`（需同步前端选项和文档，且 `kinds=["overall"]` 不会命中图片）。
- **数据库**：最小方案不改任何表/列；`analysis_chunks.kind` 为 `String(20)` 无枚举，`start_ms/end_ms` 可空，`AnalysisRun.duration_ms/has_audio` 可空，均能承载。运行类型可由 `media_id -> media_files.file_type` 推导；如 UI/Agent 需要显式字段，再给 `AnalysisRunRead`/`RetrievalItem` 加 join 计算的 optional `media_type`，避免迁移。

### 5.3 需要改动的文件清单

**分析引擎：**

- `backend/analysis_engine/main.py`：新增互斥 `--image` 参数、分发到图片分析入口、泛化错误文案。
- `backend/analysis_engine/storyforge/image_analysis.py`（新增）：单次视觉调用、严格 JSON 解析、fallback、构造 `AnalysisResult`/空分支结果与 overall。
- `backend/analysis_engine/storyforge/pipeline.py`：新增 `analyze_image(source, output_dir, config)`，不执行 probe/split/VAD/SED/ASR/aggregation，不触发 `ensure_models_configured("asr")`。
- `backend/analysis_engine/storyforge/indexing.py`：`meta` 新增可选 `media_type`（视频默认 `"video"` 以保持旧输出兼容）；image 时 `duration_ms=None`、空 dimensions 仍输出键；`build_change_records/build_scene_bundles` 对空结果安全。
- `backend/analysis_engine/storyforge/contracts.py`：可选增加 `media_type`/图片宽高字段，保持已有字段顺序与默认值兼容。
- `backend/analysis_engine/scripts/validate_outputs.py`：支持 `meta.media_type=="image"` 时空 scenes/timeline/duration 为空的校验（并校验 overall.summary 非空）。
- **避免修改** `backend/analysis_engine/config.json`（会改变所有视频的 `pipeline_signature`）；图片复用现有 `aggregation` 阈值和 `vision` purpose 设置。若确需图片专用参数，放独立配置或独立版本常量，不进入视频签名。

**后端：**

- `backend/app/services/analysis_service.py`：允许 image；`start_all_analysis` 纳入 image；`_execute_run` 把 media_type 传给 runner；`_find_reusable_run` 增加同 `file_type` 条件，并为图片使用独立版本/签名命名空间；图片 `duration_ms=None/has_audio=False` 正常落库。
- `backend/app/services/analysis_engine.py`：`build_command/run` 接收 media_type 或 mode，切换 `--image`/`--video`；错误文案“源视频文件不存在”→“源素材文件不存在”。
- `backend/app/services/chunk_builder.py`：最小改动仅在 overall chunk metadata 增加 `media_type`，并确保无时长时 `start_ms/end_ms=None`；如采用新 kind 才新增分支。
- `backend/app/services/retrieval_service.py`：最小不改；可选 SELECT `MediaFile.file_type` 返回 `media_type`、增加 `media_types` 过滤。
- `backend/app/services/analysis_ingest.py`：若保持空 dimensions 结构则无需改；否则需放宽 `validate_documents`。建议不改，以保持校验一致性。
- `backend/app/schemas/analysis.py`：`AnalysisRunRead` 可选加 `media_type`；`RetrievalItem` 可选加 `media_type`；`AnalysisSearchRequest` 可选加 `media_types`。
- `backend/app/api/routes/analysis.py`：类型判断在 service；若加返回字段在 `_to_run_read` 填值；`analysis-window` 需决策：保持图片 409，或新增图片 overall 返回分支（推荐先保持 409，前端对图片不显示时间窗入口）。
- `backend/app/agent/read_tools.py`、`backend/app/services/analysis_window.py`：Agent `probe_asset` 当前对非视频返回无分析；若要求 Agent 能“看见”图片描述，需要放开并返回 overall 摘要/tags；`search_material` 已可返回图片结果，无需改。`analysis_window.build_asset_card` 可读取图片 overall（structure/highlights 为空）。
- `backend/app/db/init_db.py` / models：最小方案不改；仅当决定落库 `AnalysisRun.media_type` 时补 nullable/default 列和双数据库迁移。

**前端（若要在 UI 中发起分析/看到/检索图片）：**

- `frontend/src/views/ProjectDetailView.vue`：`videoMedia`→可分析素材（含 image）；非视频不再一律显示“无需内容分析”；图片行支持开始/重试/重新分析/进度；`seekToMedia`/`handleSearchSelect` 对图片改为选中/预览而非时间线 seek；文案“视频”→“素材”。
- `frontend/src/components/detail/AnalysisSearchPanel.vue`：素材下拉纳入 image，标签“全部素材”；允许选图片结果；时间窗对图片不生效需提示。
- `frontend/src/components/detail/format.ts`：仅当新增 kind 时改 7 类下拉；`overall` 方案无需改。
- `frontend/src/types/analysis.ts`、`frontend/src/api/analysis.ts`：同步可选 `media_type`/`tags` 等 DTO 字段。
- 前端测试：目前未发现 `ProjectDetailView`/`AnalysisSearchPanel` 专项测试，需补图片按钮显示、结果选中/预览、检索过滤等用例。

### 5.4 接口变化汇总

| 接口 | 变化 |
|---|---|
| `POST /api/projects/{project_id}/media/{media_id}/analysis` | 请求不变；允许 `media_id` 指向 `file_type=image`；响应 `AnalysisRunRead` 可增加 optional `media_type`（不改也能工作） |
| `POST /api/projects/{project_id}/analysis/start-all` | 语义扩展为视频+图片（建议由 feature flag 控制）；请求/响应结构不变 |
| `GET /api/analysis/runs/{run_id}/detail` | 返回 image detail（与视频同构、空 dimensions），无需改路由 |
| `GET /api/analysis/runs/{run_id}/overall` | 返回 image `search_index`（现有投影不含完整 summary；若图片 UI 需要完整描述，前端改调 `/detail` 或在 index overall 增加可选 summary） |
| `POST /api/projects/{project_id}/analysis/search` | 请求体不变即可搜到图片 `overall`；图片无时间跨度，带 `start_ms/end_ms` 不返回图片；可选新增 `media_types` 与返回 `media_type` |
| `GET .../analysis-window` | 图片无时间窗；建议保持 409 或新增独立图片 overview 响应（需确认） |
| 数据库 | 最小方案无 DDL；不新增表/列/枚举；`analysis_documents` 仍为 `overall`(index)+ `detail`(detail) 两行 |

### 5.5 不破坏现有视频流水线和已入库数据的策略

1. **视频输出保持原样**：新增字段全部可选/有默认值；`meta.media_type` 旧数据缺省视为 video；不改变 7 类 chunk 与 `pipeline_signature` 的既有计算语义。
2. **不改共享 `config.json`**：其整文件哈希决定所有视频的 `pipeline_signature`（`analysis_service.py:69-87`）；图片专用参数/提示词版本独立管理，`_find_reusable_run` 增加同 `file_type` 约束，最好给图片单独的 signature 命名空间。
3. **不迁移旧表**：沿用现有 run/documents/chunks/embedding_cache；`is_active` 切换与旧 active 保留逻辑通用；旧视频 run 不受影响。
4. **feature flag 灰度**：例如 `ENABLE_IMAGE_ANALYSIS` 默认关闭；关闭时保持现有 409/跳过行为，开启后才允许图片进入分析队列，便于分阶段回滚。
5. **复用隔离**：防止图片 overall 文本与视频错误复用同一 run；内容相同的图片跨项目可复用 JSON（如实现），但必须与视频使用不同 signature 来源。
6. **回归保护**：运行现有分析引擎测试、后端分析/切块/检索测试、前端新增图片用例；对视频样例逐字段对比 `analysis_detail.json`/`search_index.json`（除时间戳类字段外应一致），确保既有视频结果不被图片功能改变。

### 5.6 第二步开始前建议确认的点

- 图片分析是否先加后端 feature flag（建议加），以及是否同时改前端入口。
- 标签是否复用 `overall.keywords`（推荐最小改动），还是新增可选 `overall.tags`。
- 图片是否需要在 `/overall` 返回完整 `summary`，还是前端改读 `/detail`。
- `analysis-window` 与 Agent `probe_asset` 对图片：先保持“无窗口分析/不暴露”，还是同步放开只读 overall。
- 去重全局阈值/保护规则是否按本报告建议先做“精确+受保护 dHash≤6”，还是仅修复现有 L1 缺陷。

---

## 6. 风险、文档不一致与测试缺口

### 6.1 高优先级代码风险

- **去重缓存一致性**：`near_duplicate_of` 未持久化到帧缓存，同目录 warm run 可能丢标记并导致摘要缓存 miss（`visual.py:1665,1687-1691`）。
- **压缩副本缓存未失效**：`frames_model` 目标名不含压缩参数，只按 mtime 复用；改参数后模型输入可能与描述缓存指纹不一致（`visual.py:951-971,1457-1473`）。
- **非 ASCII 路径**：`scan_frame_stats` 用 `cv2.imread` 直接读临时 JPEG（`visual.py:209`），而其他位置使用 `imdecode` 兼容非 ASCII（`visual.py:1011-1024`）；Windows 中文用户名/临时路径下可能读取失败并导致统计时间点错位。
- **激活失败残留 inactive 行**：`ingest_run` 已提交 documents/chunks 后，`_activate_run` 或最终 commit 失败只标记 index failed，不清理数据；检索不会命中，但会累积死数据（`analysis_service.py:626-629,1028-1042`）。
- **复用签名覆盖不足**：`pipeline_signature` 只含 `ANALYSIS_PIPELINE_VERSION + config.json`，不包含 `storage/model_settings.json` 的模型/参数、prompt 代码版本、embedding 模型；换模型但不改 config 可能错误复用旧结果（`analysis_service.py:63-87`）。
- **入库校验弱于引擎校验**：`validate_documents` 不校验 index 字节上限、具体 schema 版本、帧/事件时间范围和 index key_moments 的 detail_ref；DB fallback 重序列化 index 还可能超过 8KB（`analysis_ingest.py:48-116`、`analysis_service.py:817-833`）。
- **Embedding 缓存键过粗**：仅 `(text_sha256, model, dim)`，不含 provider/region/`text_type`；query 与 document 同文本会共享向量；换 provider/参数而 model 名不变会误命中（`models/analysis.py:178-187`、`embedding_service.py:218-225`）。
- **Embedding 真实调用数被低估**：服务层 16 条/批串行，gateway 对 qwen3.7 按 10 条拆 HTTP，`api_calls` 只计 provider 调用次数（`embedding_service.py:232-250`、`catalog.py:331`、`gateway.py:486-516`）。

### 6.2 文档与代码不一致（需在后续同步）

- 分析引擎 README/HANDOFF 仍描述 DashScope `MultiModalConversation` 与旧 API key 流程；实际视觉/聚合/ASR 均已走 `model_gateway` + `storage/model_settings.json`（`llm.py:149-206`、`backend/model_gateway/gateway.py:541-600`）。
- `config.py` 注释称 `model_max_retries/model_temperature` 已废弃，但 `visual.py:1620-1626` 与 `llm.py:185-191` 仍显式传给 gateway；`model_retry_backoff_ms` 则被忽略（`llm.py:174`、`gateway.py:781-787`）。当前两处值恰好一致，改其一会产生“改了不生效/互相覆盖”的误判。
- `config.json` 中并发/batch/layout/压缩/近重复等视觉调优字段与 `storage/model_settings.json` 的 vision params 重复；引擎实际只读 `config.json`，改模型设置面板的这些 vision 调优字段不会影响引擎。
- ASR 的 `concurrency / max_retries / timeout / payload_style` 实际优先取 `model_settings.json`，`config.json` 中 `speech` 段的对应字段多数已废弃；仅 `max_requests` 仍直接生效（`asr.py:73-82,290`、`gateway.py:554-557`）。
- 文档说“缺失/非法时只对缺失帧逐帧回退”；实际整批异常/非法 JSON 会回退整批每一帧，只有 JSON 合法但缺部分 frame_id 才只补缺失帧（`visual.py:1284-1304`、`test_batch_compression.py:112-119`）。
- `OutputConfig` 的 `index_max_key_moments/index_max_utterances/index_scene_summary_chars/index_utterance_chars` 在 `indexing.py` 运行时不生效（硬编码 8/4/60/60）；仅 `index_max_scenes` 生效。
- 音频边界审计字段 `analysis_hop_ms=30` 写死，而实际 VAD 块为 32ms（`audio_boundaries.py:132`、`vad.py:8`）；`asr_retries/asr_payload_fallbacks` 计数器在 gateway 迁移后未再递增（当前样本中 ASR fallback 恒为 0，不能反映真实重试/降级）。
- 历史 README/HANDOFF 的实测耗时（27.4s 视频冷 289s/热 88s）早于当前批处理/压缩/预算配置，只能说明瓶颈位置，不能当作当前性能承诺。

### 6.3 测试覆盖与缺口

- **已有覆盖**：`test_visual_sampling.py`（选点/变化信号）、`test_visual_changes.py`（变化校验/缓存失效）、`test_batch_compression.py`（960 压缩/批描述回退/grid/近重复复用）、`test_pipeline_parallel.py`（visual/audio 并行与聚合等待）、`test_vad.py`/`test_asr.py`/`test_audio_merge.py`/`test_audio_boundaries.py`、`test_analysis_service.py`/`test_analysis_reuse.py`、`test_chunk_builder.py`、`test_embedding_service.py`、`test_retrieval_service.py`（依赖 PostgreSQL，SQLite 跳过）、`test_media_audio.py`（图片上传）。
- **关键缺口**：
  1. 近重复过滤与缓存组合（warm run 摘要缓存、部分缓存命中+部分 pending、跨段去重保护 change 证据）无测试；
  2. 压缩副本参数变更后的重建/失效无测试；`scan_frame_stats` 非 ASCII 路径、抽帧批回退、black detect/unusable 区间无充分测试；
  3. 图片分析全链路（上传→分析→单次视觉→入库→检索→前端/Agent）完全不存在；当前对 audio/image 的 409 分支也无测试；
  4. 最终激活失败后的数据清理、Embedding 写入并发与真实 gateway 拆批、query/document 共享缓存键、DB fallback 重序列化 index 超 8KB 无测试；
  5. 聚合 repair 成功、缓存命中、局部并发顺序、索引逐级裁剪分支、`--timeline-audio` 缓存冷启动无测试；
  6. 前端图片/视频混合列表的分析按钮、检索筛选、结果跳转/预览无测试。

---

## 7. 审计结论与下一步

- **现状结论**：分析主链路结构清晰、并行基础已具备，当前端到端瓶颈是视觉帧描述/段摘要与聚合的云模型 HTTP 等待；本地视觉准备、音频分支在常规视频中占比很小；真正低风险的加速点是跨 run 结果缓存、HTTP 连接复用、进程内帧压缩、合并重复解码，以及受保护的近重复去重修复。
- **去重结论**：已有段内 32×32 灰度 L1 过滤（非感知哈希），当前平均收益 <1%，且存在误伤变化证据与缓存元数据缺陷；建议按第 3.3 节两阶段落地：先修缓存+保护规则，再实验校准全局 dHash/L1 阈值。若目标是显著降低平均耗时，必须同时做跨 run 缓存与模型调用/传输优化，不能只依赖去重。
- **图片分析结论**：上传、检索底座和 run/document/chunk 模型已具备复用条件；推荐 `--image` 单次视觉调用 + 空 dimensions 同构 detail + `overall` chunk 的最小方案，无需数据库迁移；关键工作是放开各层 video-only 限制、隔离 pipeline signature、更新前端与 Agent 并补完整回归测试。
- **本阶段改动文件**：仅本审计报告 `docs/audits/analysis-engine-audit-2026-12-21.md`（新增）；**未修改任何代码，未运行单元测试/外部模型/数据库写入**；所有提速与去重节省为历史数据统计或离线模拟估算。
- **第二步进入条件**：等待用户确认本报告及第 5.6 节设计选择；确认后按“子 Agent 分模块改、主 Agent 集成回归、同文件不并发写”的方式实施，并用同一组视频记录改造前后阶段耗时、模型调用数、图片数、批次数与检索命中结果。

---

### 附：后续步骤（确认后）建议交付顺序

1. **阶段 A（视频提速与去重）**：跨 run 缓存最小版、HTTP Session 复用、帧压缩进程内化、近重复缓存修复+受保护全局去重；跑分析引擎全量测试；用固定视频集对比前后阶段耗时与模型调用数。
2. **阶段 B（图片分析后端/引擎）**：`--image` + 单次视觉 + 文档/入库/检索 + feature flag；跑后端分析/切块/检索/媒体测试。
3. **阶段 C（前端与 Agent）**：图片分析入口、素材筛选、结果预览、按需放开 Agent 只读图片描述；跑前端构建与新增测试。
4. **每阶段报告**：改动文件清单、测试命令与结果、同素材改造前后对比数据（总耗时、visual/aggregation 耗时、帧描述图片数/批次数、缓存命中数、近重复过滤数）。
