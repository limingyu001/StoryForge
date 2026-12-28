# P5 可编辑剪辑工作台报告

日期：2026-12-28
分支：`android-lite`（独立 worktree `E:\Project\claude\Storyforge\Storyforge-android-lite`，未提交 commit，`main` 未改动）
状态：**P5 已实现并通过本机自动化校验与 Android 16 真机验收（含嵌入预览探针门槛 + 工作台全流程 + 杀进程草稿恢复 + PC Pydantic 校验）**。

## 1. 交付范围

| 项 | 结果 |
| --- | --- |
| 统一编辑内核 | 复用 `EditingDocument` 1.7 + `WorkingTimeline`：新增 `splitItem / trimClip / setSpeed / duplicateItem / reorderMainTrack / setAudio / ensureAsset / touch`；`updateItem` 修复 ripple 时长扩展误报重叠、保留 `source` 未知键、用户编辑字幕转为 `created_by=user`；`syncDocument` 保留非上传资产（内置 BGM）与资产额外字段 |
| 草稿与撤销/重做 | 新增 `EditingWorkbenchService`：首次手动操作自动创建草稿并登记 session `active_draft_id`，每次操作校验后原子保存；撤销/重做快照持久化到 `editing/drafts/<drf>.history.json`（上限 40 步），新操作清空 redo；Agent 写草稿 / keep / discard 清理历史；keep/discard 同时清 session 引用 |
| 并发锁定 | `AgentRepository.hasActiveJobForProject`；Agent 回合 queued/running 时 `POST /editing/ops` 返回 HTTP 409 `EDITING_LOCKED_AGENT_RUNNING`；工作台页面显示锁定横幅、禁用工具栏、顶栏显示「AI 执行中…」 |
| 嵌入预览正式版 | `WorkbenchPreviewController`：在 WebView 上方叠加原生 `TextureView`（SurfaceView 在 WebView 上黑块已排除），单个 `CompositionPlayer`；支持 attach/detach/更新矩形/play/pause/seek/scrub/重建/状态查询；附件与重建带草稿 ID 与起始播放头；播放中重建保留播放态；切后台暂停、离开释放；R8 保留 JS 桥 |
| 预览与导出合成 | `CompositionBuilder` 升级：V1 支持倍速 `setSpeed(SpeedProvider)`、片段音量/静音（`GainProcessor` / `removeAudio`）；A1 音频轨片段（内置 BGM 资产、裁剪、倍速、音量/静音、缺口）；字幕/overlay 不变；主视频序列与音频序列补齐到共同总时长（尾部黑帧/静音），保证预览与导出一致 |
| 导出当前草稿 | `POST /renders` 支持可选 `draft_id`；`RenderManager` 启动时在锁内读取并校验草稿/正式文档快照，把快照传入渲染执行；`RenderJob` 持久化 `draft_id`；导出面板显示当前对象为草稿快照/正式时间线；导出中 UI 锁定编辑 |
| 缩略图/波形缓存 | 新增 `media/MediaCacheManager.kt` + `WaveformMath.kt`：缩略图按 `sha + 高度 + 500ms 桶` 缓存 JPEG；波形用 MediaExtractor/MediaCodec 流式解码并缓存固定 4000 桶 JSON；同 key single-flight + 全局 Semaphore(2)；磁盘 256MB LRU 清理；新增 `/assets/{id}/thumbnail|waveform` 与 `/media/{id}/thumbnail`，原 `/media/{id}/waveform` 改为真实数据 |
| 工作台 UI | 重写 `AndroidEditorView.vue`：竖屏为主/横屏自适应；上半原生预览 + 播放控制，下半居中播放头时间线（V1 缩略图条、S1/overlay 文字条、A1 波形条、时间标尺随缩放/滚动窗口渲染）；拖动时间线 scrub、播放自动跟随、双指缩放/按钮缩放、边缘吸附（10px 阈值）、裁剪把手、长按拖动排序；上下文工具栏（未选中：添加素材/添加文字/添加音乐/撤销/重做；片段：分割/删除/复制/变速/音量/取消；文字：编辑文字/删除）；字幕编辑面板；BGM/音频选择与波形；草稿条保留/丢弃；AI 面板（P3 对话迁移保留）；导出面板（状态/进度/元信息/成片 `<video>`） |
| 最终 APK | `0.5.0-p5` / versionCode 7，53,542,737 bytes（51.06 MiB），SHA-256 `b7b176bd0f1aab0e7c469dfdcf0bae7f45c4dafccd4249280e714cf6408b17b2` |

## 2. 编辑内核与数据映射

- **split**：要求播放头严格位于选中 clip 内；按 `source.in + round(elapsed × speed)` 换算源分割点，左右半段继承原条目全部未知字段（beat_id/name/provenance 等）、合并 `source` 未知键；右半段新 `itm_` id；源区间连续；总时长变化 ≤1ms 时顺延同轨后续条目并同步系统字幕；不支持 split 文字条目（`EDITING_OPERATION_UNSUPPORTED`）。
- **trim**：右边缘改 `source_out_ms`（图片按 duration）、左边缘改 `source_in_ms`，保持 `timeline_start_ms` 不变并按时长差 ripple 后续条目；图片/视频/音频均限制在素材 probe/analysis 时长内且剩余时长 >0（`EDITING_SOURCE_RANGE`）；视频轨 ripple 调用既有 `syncSubtitleTrackAfterEdit`。
- **reorder**：要求 `ordered_ids` 恰为主视频轨全部条目；按给出顺序从 0 顺序重排并保留各自时长/未知字段；系统字幕按起点所在旧片段平移，随后按时间排序并对固定文字/系统字幕做顺延消重叠（必要时裁剪到新总时长或丢弃溢出项）。
- **duplicate**：复制原条目全部字段，新 id，紧随原条目放置，顺延同轨后续条目与视频轨系统字幕。
- **speed**：0.25–4.0（沿用 Kotlin 校验），时长 `ceil((out-in)/speed)`，ripple 同轨后续与视频轨系统字幕；导出/预览使用 Media3 `SpeedProvider`，`durationUs` 仍为裁切前源时长。
- **音量/静音映射（取舍已确认）**：
  - 所有 clip 写入 item 级扩展键 `audio: { volume: 0..1, muted: boolean }`（契约 `additionalProperties: true`、PC Pydantic `extra="allow"` 均接受并保留；**PC 端忽略该字段，仅 Android 预览/导出生效**——已获用户接受并记录于此）。
  - audio 轨（BGM）片段同时写入原生 `audio_envelope` 两点（`at_ms=0 / 片段时长`，`gain_db = 20*log10(volume)`，`volume=0` 或 muted → `-60dB`，范围 [-60,0]），PC 渲染可识别；trim/speed 后自动重算包络结束点。
  - 视频/图片片段不写 `audio_envelope`（PC validation 仅允许 audio 轨使用），静音/0% 在合成时用 `setRemoveAudio(true)`，0<volume<1 时加 `GainProcessor(DefaultGainProvider)`。
  - `fade_in_ms/fade_out_ms` 字段保留但当前合成未应用淡入淡出（记录为限制）。
- **内置 BGM 资产**：`EditingDocuments.builtinBgmAssetId()` = `ast_` + sha256(`builtin_bgm:v1`).take(12)；首次添加音乐时把随包 `builtin_bgm.ogg` 物化到项目 `assets/bgm/builtin_bgm.ogg`，资产 `source.kind=generated`、`media_id=null`、probe 时长 12000ms；`syncDocument` 改为保留 `media_id=null` 的非上传资产并合并已有资产额外字段（tags/notes/marked_ranges/flag/rating/text/未知键）。默认片段时长取 `min(12s, 当前时间线剩余时长)`（不足 500ms 则用全 12s）。
- **校验**：`EditingDocuments.validate` 新增 `audio` 扩展字段类型/范围检查、audio 轨 `fade_in/out ≥0 且和 ≤ 时长`、`audio_envelope` 点数 2–64、`at_ms ∈ [0, 时长]`、`gain_db ∈ [-60,0]`。
- **投影**：`EditingDocuments.projection` 新增 `track_type`、clip 的 `asset_duration_ms / media_id / fade_in_ms / fade_out_ms / volume / muted`；状态额外提供 `orientation / agent_busy / locked / lock_reason / can_undo / can_redo / undo_count / redo_count / active_draft_id / builtin_bgm_asset_id`。
- **未知字段保留**：现有 item 更新合并 `source`（不再重建丢键）、资产同步合并而非整体替换、新增操作复制原条目全部未知键；顶层 `extensions` 等保持不动。

## 3. 服务端 API 与工作台服务

- `GET /api/projects/{pid}/workbench?draft_id=`：返回工作台状态（草稿优先：指定 draft_id → session active draft → 正式文档）；含投影、锁定状态、撤销/重做计数、草稿信息。
- `POST /api/projects/{pid}/editing/ops`：`{op, draft_id?, ...}`；op 支持 `split / trim / speed / audio / delete / duplicate / reorder / update_text / add_text / add_media / add_music / undo / redo`；返回最新工作台状态；错误映射：409 `EDITING_LOCKED_AGENT_RUNNING`、422 `EDITING_*`（含 `EDITING_ITEM_NOT_FOUND / EDITING_SPLIT_POSITION / EDITING_SOURCE_RANGE / EDITING_REORDER_INVALID / EDITING_VALIDATION_FAILED` 等）、404 `PROJECT_NOT_FOUND`。
- `GET /api/projects/{pid}/assets/{assetId}/thumbnail|waveform`、`GET /api/projects/{pid}/media/{mediaId}/thumbnail`、`GET /api/projects/{pid}/media/{mediaId}/waveform`：复用 `MediaCacheManager`；波形响应保持 `{id, points, duration_ms, sample_rate, peaks, cached, warnings}`。
- `POST /api/projects/{pid}/renders`：新增可选 `draft_id`；快照校验失败返回 422 `RENDER_TIMELINE_INVALID`；`renderJobJson` 暴露 `draft_id`。
- 新增 `EditingWorkbenchService`（容器装配）：统一项目级互斥（`synchronized(lock)`）覆盖读/改/校验/写；历史文件由 `EditingDocumentStore` 提供 `loadHistory/saveHistory/deleteHistory`，`deleteDraft / keepDraft / cleanupOrphanDrafts` 同步清理历史（清理规则区分 `drf_xxx.json` 与 `drf_xxx.history.json`）。

## 4. 预览控制器与合成

- `WorkbenchPreviewController`（render 包）：
  - 叠加视图：`TextureView` 加入 `MainActivity.root` 顶层；JS 上报 `getBoundingClientRect()` CSS 坐标，原生按 density 换 px（根布局窗口 insets padding 自动对齐），`updatePreviewRect` 更新位置/尺寸；尺寸变化时在 `onSurfaceTextureSizeChanged` 与 `view.post` 重新 `setVideoSurface(Surface, Size)`。
  - 播放器：单个 `CompositionPlayer`，`setScrubbingModeEnabled(true)`；`setComposition(composition, startPositionMs)` + `seekTo(start)`；`VideoFrameMetadataListener` 记录帧 PTS/seek 延迟，`Player.Listener` 记录状态/首帧/错误；播放中重建前记录 `playWhenReady` 并在应用后恢复。
  - 文档读取：`draftId` 非空读 `loadDraft`，否则 `loadSynced`；`CompositionBuilder.buildProjectComposition(..., bgm=false, subtitles=true)`；读文档与合成在后台单线程执行，代际号丢弃过期结果；错误/播放器错误通过状态回传，前端 overlay 显示并解绑露出 HTML 错误层。
  - 生命周期：`MainActivity.onStop` 暂停、`onDestroy` 释放、WebView renderer 重建时 detach；`SFNative` 桥方法：`attachPreview(projectId, draftId, startPositionMs, l, t, w, h)`、`updatePreviewRect`、`detachPreview`、`previewPlay/Pause/Seek/SetScrubbing/Rebuild(projectId, draftId, startMs)/GetState`；保留 `openPreview/openSelfCheck`（旧全屏预览/自检仍可用）。
- `CompositionBuilder`：
  - A1 音频轨启用片段组成单个 `TRACK_TYPE_AUDIO` 序列（按时间线插入 gap；静音/0% 用 gap 保持时序）；clip 音量 <1 用 `GainProcessor(DefaultGainProvider.Builder(factor).build())`，静音/0% 用 `setRemoveAudio(true)`（音频轨用 gap）；支持音频 clip 倍速。
  - V1 视频片段支持 `ConstantSpeedProvider`（`SpeedProvider`，`getSpeed=speed`、`getNextSpeedChangeTimeUs=TIME_UNSET`）与音量/静音；图片逻辑不变。
  - **序列等长修复**：主视频序列与音频序列都补齐到 `max(视频结束, 音频结束)`，避免 BGM 长于视频时预览停在最后一帧而导出视频流提前结束；尾部输出黑帧+静音/音轨。
  - 旧 `bgmEnabled` 开关在无音频轨片段时仍可用（兼容旧接口/导出），与音频轨并存时忽略并写 warning；`buildCompatComposition` 不变（自检）。

## 5. 缩略图与波形缓存

- `media/MediaCacheManager.kt`：
  - `thumbnail(sourceFile, cacheKey, mediaType, timeMs, heightPx): File?`：视频按 500ms 桶取帧（`MediaMetadataRetriever.getScaledFrameAtTime`，`OPTION_CLOSEST_SYNC` 失败回退 `OPTION_CLOSEST`，独立 retriever try/finally release）；图片 `BitmapFactory` 采样缩放；高度夹 160–240，JPEG q80；缓存路径 `cache/thumbs/<key>/<height>_<bucketMs>.jpg` / `image_<height>.jpg`；命中直接返回不解码；失败返回 null。
  - `waveform(sourceFile, cacheKey, points): WaveformResult?`：MediaExtractor+MediaCodec 流式解码首音轨（16-bit/float/8-bit PCM、多声道取最大幅值），`PeakAccumulator` 有界内存（512 帧/块、50 万块上限合并），固定 4000 桶写 `cache/waveforms/<key>.json`；`points` 1–4000 二次 max-pool 聚合，值域 0..1（按满幅归一化）；命中 `cached=true` 不解码；无音轨/异常返回 null。
  - 并发：per-key `ConcurrentHashMap` 锁 + 双重检查；全局 `Semaphore(2)`；原子写临时文件+rename；`trimDiskCache` 256MB LRU（跳过 30s 内文件与 .tmp）。
- 前端：`WaveformCanvas.vue` 按片段源区间截取峰值绘制 canvas；模块级 LRU 24 个资产峰值缓存；缩略图每片段最多 8 张（按宽度自适应）；时间线刻度仅渲染可视窗口 ± 缓冲。

## 6. 真机验收记录

设备：Xiaomi 23117RK66C（manet），Android 16 / API 36，HyperOS OS3.0；模拟云端 + 假 Key；测试前备份 `model_settings.enc`（sha256 `e587a50f…`）。测试工程 `project_be7c1c021f97`「P5工作台测试」（landscape，demo.mp4，AI 生成 2 片段/4 字幕/12.5s 并保留为正式时间线）。真机 UI 操作用 CDP 在 WebView 页面内派发真实 DOM click / PointerEvent / TouchEvent（裁剪把手、长按排序、双指缩放等手势为合成指针/触摸事件，机制已在真机 WebView 验证；物理手指复测仍建议）。

1. **探针（先行门槛，已单独汇报）**：TextureView 叠加与对齐 OK；SurfaceView 在 WebView 上黑块被排除；暂停 seek 6 点误差 0–33ms（≤1 帧）、出帧延迟 83–186ms；快速拖动 37 次 seek 合并，最终 seek 5550→5600（差 50ms，<1 帧 66.7ms）延迟 215ms；重建首帧 216–233ms、setComposition 调用 42–72ms、合成构建 19–29ms；区域 resize 后 rebind 有短暂过渡后填满。
2. **打开工作台**：`#/projects/project_be7c1c021f97/editor` 正常渲染：原生预览叠加对齐、居中播放头、V1 2 片段（10 缩略图瓦片）、S1 4 字幕、A1 轨、刻度 3 个、工具栏默认「添加素材 添加文字 添加音乐 撤销 重做」；`previewGetState` attached=true READY 1280×720 12500ms。
3. **Scrub**：滚动时间线到 2500ms → 时间 00:02/00:12；预览 seek 请求 2500ms → 帧 PTS 2533ms、延迟 102ms；截屏时间码 `00:00:02.533` + 字幕「现在我们一起在厨房做晚饭。」与播放头一致。
4. **播放与自动跟随**：点播放 2.6s 后 preview 位置 4940ms、页面时间 00:04、scrollLeft=256.86（=4940×0.052）；点暂停后停止并同步位置 5030ms。
5. **分割**：选中第一段（0–6000）在 2500ms 点「分割」→ 自动创建草稿 `drf_b68bc9fbb518`、3 片段（0–2500 / 2500–6000 / 6000–12500）、总时长 12500ms、undo_count=1、草稿徽标与草稿条出现；预览重建 startMs=2500 无错误；界面 3 个片段与所选把手显示。
6. **裁剪**：拖动第一段右把手 -26px（≈-500ms）→ 第一段 0–2000（out=2000）、第二段起点 2000、第三段 5500、总时长 12000；系统字幕同步调整（第一条 1152ms/848ms，后续 4236 / 5652 / 9236ms）；预览无错误，2.5s 帧对应源 3.000s（第二段源 2500 开始）。
7. **长按排序**：长按第三段 520ms 后拖到最左（`is-reordering=true` 生效）→ 顺序 C/A/B：起点 0/6500/8500，总时长 12000；系统字幕按新顺序重映射并无重叠（152/3736/7652/10736ms）；undo_count=3。
8. **删除 + 撤销/重做**：点「删除」→ 2 片段 5500ms，undo=4；点「撤销」→ 3 片段 12000ms、redo=1；点「重做」→ 2 片段 5500ms；再撤销恢复 3 片段。
9. **字幕编辑**：选中字幕 → 工具栏切为「编辑文字/删除/取消选择」；打开面板改内容与起止时间。先填 1.2–3.8s → 被重叠校验拒绝（提示「时间线重叠：…3736–6500 ms 与 1200–3800 ms 冲突」，面板保持打开）；改 1.0–3.5s 保存成功：内容「工作台编辑字幕测试」、start=1000、dur=2500、`created_by=user`；面板关闭、预览重新附着草稿无错误。
10. **添加 BGM + 波形 + 音量 + 裁剪**：时间线回 0 后点「添加音乐」→ 选「内置 BGM」→ 草稿新增音频轨片段 0–12000（asset `ast_f2430a2d75d7`「内置 BGM」generated，asset_duration=12000），资产列表新增该音频资产；`GET /assets/ast_f2430a2d75d7/waveform?points=200` 返回 200=200、duration_ms=12000、sample_rate=44100、maxPeak≈0.149、cached=true；页面 canvas 绘制 1 个。选中音频 → 音量面板设 40% 应用 → `volume=0.4, muted=false`；右把手拖 -52px（-1000ms）→ 音频 0–11000（out=11000）、总时长仍 12000；音量包络随裁剪重算为 2 点（见第 15 节 project.json 数据）。
11. **倍速（预览对拍）**：选中第一段（源 1000–7500，6500ms）变速 1.5× → 新时长 4334ms、后续起点 4334/6334、总时长 11000ms（受 11000ms BGM 轨决定）；预览重建 build=4ms、setComposition=67ms、首帧 338ms、无错误；scrub 到 2000ms → 预览帧 PTS=2000ms、截屏源时间码 `00:00:04.000`、字幕「工作台编辑字幕测试」；随后撤销变速 → 时长 12000ms、速度回 1×，重做 → 时长 11000ms、速度 1.5×，预览 durationMs 与状态同步，无错误。
12. **双指缩放/按钮缩放**：`+` 按钮 52→65px/s；合成两指 TouchEvent（间距 100→170px）65→111px/s；两次 `−` → 71px/s；片段宽度随缩放由 225→282→479→307px；内容宽度/播放头对齐正常。
13. **杀进程重进**：`am force-stop com.storyforge.lite` 后重启 → 打开工作台：`draft_id=drf_b68bc9fbb518`、`is_draft=true`、`undo_count=8`、`can_undo=true`、片段（0/4334/6334，1.5×）、BGM（0–11000，0.4）、字幕 4 条（含用户编辑字幕）全部恢复；草稿条显示；预览 attached=true、draftId 同上、READY、durationMs=11000、无错误。
14. **导出与对拍**：
    - 修复前导出 `rnd_0f7a00a5faea`：成片视频流 9.833s、音频 11.077s；预览在 10.4s 冻结在末帧（PTS 9766ms）→ 发现尾部一致性问题。
    - 修复（主/音频序列等长补齐）后重新导出 `rnd_ba4955cd18ad`（草稿快照 `drf_b68bc9fbb518`）：succeeded，1280×720，duration_ms=11064，2,554,934 bytes，`c2.qti.avc.encoder` / `c2.android.aac.encoder`，warnings=[]。
    - 下载后 ffprobe：视频 h264 1280×720 11.000s / 215 帧（avg≈19.5fps，首段 15fps×1.5 倍速），音频 aac 22050Hz 单声道 11.111s，容器 11.077–11.111s；`volumedetect` mean=-28.1dB / max=-8.8dB（含 BGM 40% 混音与片段原声，音轨有信号）。
    - 抽帧对拍：2.0s 帧与预览一致（1.5× 片段源 4.000s + 字幕「工作台编辑字幕测试」）；7.0s 为第三段源 ≈3.166s；10.4s 为纯黑尾部帧（BGM 继续）；修复后预览 scrub 10440ms → PTS=10440ms、画面黑帧、durationMs=11000，与成片尾部一致。
    - 导出面板显示「导出完成 / 1280×720 / 00:11 / 2.4 MB / c2.qti.avc.encoder」与成片 `<video>`；导出期间 UI 锁定编辑。
15. **保留到时间线 + PC 校验**：关闭导出面板后点草稿条「保留到时间线」→ `is_draft=false, draft_id=null, revision=3, duration=11000, draftBar=false`，预览改读正式文档无错误。`editing/project.json` 16,366 bytes；`scripts/android/validate_editing_document.py`（PC Pydantic）返回 `ok:true, schema_version:1.7, assets:2, sequences:1, tracks:3, items:8, clip_items:4, text_items:4, storyboards:1`。原始数据：video `[(0, in1000, out7500, speed1.5), (4334, 0, 2000, 1.0), (6334, 2500, 6000, 1.0)]`；audio `[(0, 0, 11000, {volume:0.4, muted:false}, audio_envelope 两点 gain_db=-7.9588)]`；texts 1 条用户 + 3 条系统；assets 含 `ast_f2430a2d75d7`「内置 BGM」type=audio kind=generated。
16. **Agent 锁定**：模拟云端启动新回合 `turn_ff26c0c9d9a6`（queued）后：`GET /workbench` → `locked=true, agent_busy=true, lock_reason="AI 导演/剪辑正在执行，手动编辑已锁定"`；`POST /editing/ops` → HTTP 409 `EDITING_LOCKED_AGENT_RUNNING`；重载工作台页面显示锁定横幅「AI 导演/剪辑正在执行，手动编辑已锁定」、顶栏「AI 执行中…」、工具栏按钮全部禁用；回合结束后产生新草稿且锁定解除。
17. **清理**：删除测试项目（204，剩余仅 `project_ac040235aa4d`「gqq口播」）；恢复 `model_settings.enc`（sha256 由备份恢复为 `e587a50f…`）并删除 `.bak`；移除 forward/reverse；停止模拟云端；force-stop；crash buffer 为空、无残留前台服务。

## 7. 自动化与构建

- `frontend`: `vue-tsc --noEmit -p tsconfig.android.json` 通过。
- JVM 单测 `:app:testDebugUnitTest`：**30/30 通过**（CoreContract 5 + AnalysisCore 6 + AgentCore 6 + MediaCachePureTest 4 + WorkbenchEditingTest 9）。`WorkbenchEditingTest` 覆盖：split 不变量与未知字段/源字段保留、trim ripple 与系统字幕同步、delete/duplicate、reorder 与字幕消重叠、speed 时长与 ripple（0.5×/2×/越界）、audio 音量/静音/native audio_envelope 与裁剪重算、视频片段音量扩展键、用户编辑字幕转 user、syncDocument 保留 BGM 资产/未知字段、EditHistory 撤销/重做/redo 清空/上限。
- 干净构建 `build_android.ps1 -Clean -Python <main backend venv>` 成功；`verify_apk.py` `ok:true`；APK 53,542,737 bytes（51.06 MiB），dex 1，arm64-v8a，sha `b7b176bd…`。

## 8. 已知限制 / 与 PC 的差异

- **音量扩展键**：视频/图片片段的 `audio:{volume,muted}` 为 Android 扩展字段，PC 端保留但渲染忽略（已确认取舍）；audio 轨片段通过 native `audio_envelope` 兼容 PC。`fade_in_ms/fade_out_ms` 字段保留但合成未做淡入淡出增益渐变。
- **添加音乐**：当前导入入口只支持视频/图片，因此“添加音乐”提供随包内置 BGM（物化为项目 `generated` 音频资产）与项目已有音频资产；暂不支持从相册/文件选择新音频文件。
- **倍速**：范围 0.25–4.0×，未实现 `speed_curve` 变速曲线；不保证保调（Media3 `SpeedParameters` 默认 `shouldMaintainPitch=false`）；倍速片段混排导出帧率可能为源帧率×倍速（实测 1280×720 h264 11s/215 帧 avg≈19.5fps），预览与导出一致。
- **字幕编辑**：用户修改后的字幕（`created_by=user`）脱离系统自动同步（删除/修剪/重排片段时不会自动移动/删除），这是为避免用户编辑被覆盖的有意行为；系统字幕仍自动同步；重排时的系统字幕消重叠为启发式（必要时顺延/裁剪/丢弃溢出项）。
- **撤销/重做**：只覆盖手动操作；Agent 写草稿/keep/discard 清空历史；每草稿上限 40 步；撤销回到首次操作前的快照时草稿内容等于正式版（可丢弃或继续编辑）。撤销/重做后 sequence.revision/meta.updated_at 会递增。
- **预览**：原生叠加使用 TextureView（SurfaceView 在 WebView 上方黑块）；覆盖区域不响应 WebView 点击（播放控制在预览区外）；面板打开时暂停并解绑预览，关闭后按当前播放头重建；`CompositionPlayer` 为 `@ExperimentalApi`，暂停 scrub 出帧延迟约 80–215ms（15fps 素材实测误差 ≤1 帧）；区域尺寸变化后 rebind 有短暂过渡；锁屏/切后台会暂停，返回后由 `storyforge:resume` 同步状态。
- **长工程性能**：已做可视刻度窗口、每片段缩略图上限 8、前端波形峰值/图片缓存 LRU、服务端缩略图/波形 single-flight+并发 2+磁盘 256MB 配额；但片段 DOM 未做完全窗口虚拟化、缩略图未做原生内存 LRU、缓存未按媒体删除即时清理；未做 10 分钟/数百片段级长工程压力实测。
- **测试方式**：真机 UI 交互通过 WebView CDP 派发 DOM click / 合成 PointerEvent / 合成 TouchEvent 驱动，状态与画面证据完整；物理手指触控（双指缩放、长按排序、裁剪拖动）与横屏旋转 UI 适配尚未人工复测。
- **导出尾段**：音频/视频序列补齐到共同总时长，尾部为黑帧+音频；容器时长（AAC 帧对齐约 +0.1s）会略大于文档 `duration_ms`（实测 11.111s vs 11000ms），视频流严格 11.000s；P4 独立全屏预览/自检 Activity 保留但工作台页面未放自检入口（可在后续设置/调试入口加回）。
- **真机范围**：仅 Android 16 + 模拟云端验证；Android 14 回归、真实 Key 云端、其它厂商编码器/解码器差异未复测。

## 9. 改动文件

- Kotlin 新增：`editing/EditHistory.kt`、`editing/EditingWorkbenchService.kt`、`media/WaveformMath.kt`、`media/MediaCacheManager.kt`、`render/WorkbenchPreviewController.kt`（P5 探针演进为正式控制器）
- Kotlin 修改：`editing/TimelineEditor.kt`（split/trim/speed/duplicate/reorder/setAudio/ensureAsset/touch、updateItem 修复与未知字段保留、文本 user 化）、`editing/EditingSupport.kt`（内置 BGM/audioState/audioEnvelopeJson、资产/源字段保留、投影字段、validate 音频规则）、`editing/EditingDocumentStore.kt`（history 文件读写/清理、清理规则修正）、`agent/AgentRepository.kt`（hasActiveJobForProject、clearSessionDraftRef）、`agent/AgentManager.kt`（keep/discard 清 session 引用）、`render/CompositionBuilder.kt`（音频轨/倍速/音量/静音/序列等长）、`render/RenderManager.kt` + `render/RenderJobStore.kt`（草稿快照/`draft_id`）、`render/WorkbenchPreviewController.kt`（草稿/起始播放头/播放态保持）、`MainActivity.kt`（P5 预览桥与生命周期）、`server/LocalServer.kt`（workbench/ops/assets 缓存/renders draft_id/health/workbench_enabled）、`StoryForgeApp.kt`（mediaCache/workbenchEditing 装配）、`app/build.gradle.kts`（versionCode 7 / `0.5.0-p5`）
- 测试：新增 `android/app/src/test/java/com/storyforge/lite/WorkbenchEditingTest.kt`（9 用例）、`MediaCachePureTest.kt`（4 用例）
- 前端：重写 `frontend/android/views/AndroidEditorView.vue`；新增 `frontend/android/components/WaveformCanvas.vue`；修改 `frontend/android/App.vue`（阶段 P5）、`frontend/android/views/AndroidProjectView.vue`（文案）
- 文档：`docs/android-lite/phase5-report.md`、`docs/android-lite/phase5-acceptance.md`（新增）；`docs/android-lite/README.md`（P5 状态与 APK 信息）

## 10. 下一步

1. P5 最终 APK 为 `b7b176bd0f1aab0e7c469dfdcf0bae7f45c4dafccd4249280e714cf6408b17b2`（`0.5.0-p5` / versionCode 7）。
2. 建议补测/后续（不阻塞）：物理手指手势与横屏旋转人工复测、长工程（多分钟/几十片段）性能与内存压测、真实音频文件导入、淡入淡出渲染、速度曲线与保调、缩略图内存 LRU/媒体删除缓存清理、Android 14 回归与真实 Key 全链路。
3. 待确认是否进入下一阶段（如成片保存相册/分享、导出历史/清理、P4 自检入口回归设置页等）。
