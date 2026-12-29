# P12 转场 v1 报告（真机验收通过，A 方案）

日期：2026-12-29  
分支：`android-lite`（独立 worktree `E:\Project\claude\Storyforge\Storyforge-android-lite`，基线提交 `33897b1` P11；`main` 未改动，未 push）  
状态：**数据结构/校验、导出渲染、工作台面板、单元测试、PC 契约校验、干净构建与 Android 16 真机验收全部完成**（清单见 `phase12-acceptance.md`）。版本：`0.12.0-p12` / versionCode 14。

## 1. 范围（路线图 P12，按 A 方案）

- 转场数据完全落在既有契约 1.7 `sequences[].transitions[]`：`id(trn_...)`、`track_id`、`from_item_id`、`to_item_id`、`type`、`duration_ms`、`alignment(center/start/end)`、`params{curve}`、`created_at`；未知字段保留。数据结构完整表达视频叠化（类型、时长、对齐、曲线），后续预览有解时只需接渲染，不改数据与校验。
- 本期校验与导出支持：视频 `cross_dissolve`（100–5000ms，默认 500ms，`linear|ease_in_out`，默认 linear）、音频 `audio_crossfade`（50–10000ms，默认 250ms，`linear|equal_power`，默认 equal_power）。其余类型（`slide/wipe/zoom_dissolve`）本期校验明确报「不支持的转场类型」。
- **预览保持硬切**：`CompositionBuilder.buildProjectComposition(..., renderTransitions = false)` 默认关闭，预览/PreviewActivity 调用完全沿用 P11 单 V1 序列路径，不挂叠化、不使用副视频序列、不触碰多条目预览；仅 `RenderManager` 导出传 `renderTransitions = true`。
- 导出侧：视频叠化与音频交叉淡化均在 `CompositionBuilder` 导出路径生效；校验与导出实现一次做全。不在本期：`slide/wipe/zoom_dissolve` 渲染与 UI、预览叠化、字幕/贴纸转场。

## 2. 实现内容

### 2.1 数据结构、目录与校验（新增 `editing/TransitionSupport.kt`）

- 常量/目录：`CROSS_DISSOLVE`、`AUDIO_CROSSFADE`（类型、中文名、轨道类型、`rendererKind`、默认/最小/最大时长、默认 alignment、alignments、curve 选项与默认值）；`catalogJson()` 下发 `transition_catalog`（types/params/curve options）。
- 求值与窗口（对齐 PC）：`window()` 按 `center/start/end` 计算 `[cut-before, cut+after]`（四舍五入）；`dissolveProgress()` 为 linear 或 `ease_in_out` smoothstep `t*t*(3-2t)`；`audioCrossfadeFactor()` 为 linear `p / 1-p` 或 equal_power `sqrt(p) / sqrt(1-p)`。
- 校验：
  - 结构：`id` 必须匹配 `^trn_[a-f0-9]{12}$` 且不重复；`track_id/from_item_id/to_item_id/type/created_at` 必填非空；`duration_ms` 正整数且符合目录 min/max；`alignment` 合法且在目录 alignments；`params` 必须为对象（可缺省），未知参数、非字符串/非法 `curve` 拒绝；参数枚举来自类型目录。
  - 关系：轨道存在、轨道类型匹配 `track_types`（字幕轨无转场）；两端片段存在且均为 clip；两端同一轨道且等于 transition.track_id；`from.end == to.start`（首尾相接，提示空隙/重叠 ms）；时长不超过任一端片段时长；同一对切点唯一。
- `reconcile()`：结构性编辑后统一清理/夹紧转场（删除/移动/裁剪/分割/重排）：端点缺失、跨轨、不连续、类型非法、切点重复直接移除；时长超过短片段的转场夹紧至两片段较短时长，小于目录 min 时移除。

### 2.2 编辑链路、投影与工作台 API

- `EditingSupport.kt`：`validate` 构建 trackTypes/items 映射并对 `sequence.transitions` 执行 `TransitionSupport.validateList`；`projection` 的 sequence 增加 `transitions`（保留全部字段）。
- `TimelineEditor.kt`：`mutate` 结束时对结果执行 `TransitionSupport.reconcile`；`splitItem` 将原片段作为 from 的转场重映射到右半片段（to 仍指向左半），切点保持连续；新增 `addTransition/updateTransition/removeTransition`（类型默认按轨道、时长/对齐默认按目录、params 规范化补默认 curve、严格校验并保留未知顶层字段）；`EditingIds.transition()` 生成 `trn_`。
- `EditingWorkbenchService.kt`：`GET /workbench` 增加 `transition_catalog`；新增 `add_transition/update_transition/remove_transition` op（严格类型校验、单步撤销、草稿与 Agent 锁定复用现有链路）。另：`add_media` 在工作台未显式提供 in/out/duration 时默认使用素材完整时长（修复手动「添加素材」缺少源区间导致 `EDITING_SOURCE_RANGE` 的既有问题，不改变显式参数行为）。

### 2.3 导出渲染（预览不画）

- 新增 `render/TransitionEffect.kt`：`CrossDissolveMath.opacityAt(localMs, windowDurationMs, curve, startLocalMs, outgoing)` 与 `CrossDissolveEffect`（自定义 GLSL `GlEffect`，按 `presentationTimeUs` 本地时间求透明度）。导出时作用于主序列出画片段：窗口前 1.0，窗口内 `1 - curveProgress` 渐隐，窗口后 0；shader 输出 **straight alpha**（`vec4(rgb, a*opacity)`），由 `DefaultVideoCompositor` 与下方副序列完成线性混合 `out*(1-p)+in*p`。
- `CompositionBuilder.kt` 视频叠化（仅 `renderTransitions=true`）：
  - 解析转场并按 alignment 计算期望左右余量，按素材余量夹紧（视频用 probe/analysis 时长，图片无限）；余量不足写入 warning；无重叠时保持硬切 warning。期望窗口 `effLeft/effRight` 决定实际叠化窗口，校验时长规则不变。
  - **主 V1 序列保持单一连续序列**（不向主序列引入重叠）：出画片段源出点向右扩展 `effRight` 并挂 `CrossDissolveEffect(outgoing=true, startLocal=winStart-primaryStart)`；入画片段在主序列从 `cut+effRight` 开始、源入点相应后移（主序列时长保持总时长，无黑帧、无多序列空隙覆盖问题）。
  - 每个转场额外构造一条**副视频序列**：仅含该切点的入画片段窗口片段（源区间 `in-effLeft .. in+effRight`，时长 `effLeft+effRight`，`removeAudio=true`，正常片段滤镜/静态变换保留），前置 gap 定位到 `winStart`，不额外补尾 gap。主序列（第一序列）在上层渐隐，副序列在下层显示入画画面；窗口结束主序列直接切入入画后续段，与副序列窗口无缝衔接。副序列仅导出侧生成，预览不生成。
  - 多转场上下衔接片段：主序列按入画 `effRight` 后移起点、出画 `effRight` 后移终点；若窗口重叠导致主片段时长 ≤0 则跳过并 warning（未做复杂重叠窗口合成）。
- 音频交叉淡化（仅 `renderTransitions=true`）：`build_transition_handles` 语义对齐 PC——出画片段向右扩展 `effRight` 源区间并挂 outgoing `TransitionGain`，入画片段向左扩展 `effLeft` 并挂 incoming `TransitionGain`；音轨片段改为逐片段独立 audio-only 序列（前置 gap 定位），由 Media3 多音频序列混音叠加。`AudioSupport.TransitionGain` 提供绝对时间窗口增益（linear/equal_power）；`AudioEnvelopeProcessor` 增加 `placeMs/itemStartMs/transitionGains/resetLocalOnFlush`：原静态增益/fade/包络/audio_gain 链路不变，再乘转场增益；转场分拆序列在 flush 时重置本地时间游标为 0（避免前置 gap 的 StreamMetadata 偏移重复计入），普通非转场路径保持原行为。
- `RenderManager.kt`：导出调用 `buildProjectComposition(..., renderTransitions = true)`；`PreviewActivity`/`WorkbenchPreviewController` 不传该参数，保持硬切。

### 2.4 前端工作台

- `AndroidEditorView.vue`：
  - 选中 clip（视频/图片/音频）工具栏新增「转场」按钮（显示该片段关联转场数）；音频/视频均可打开紧凑底部面板（保持预览可见）。
  - 「转场」面板列出所选片段所在轨道的相邻首尾相接切点（前切点/后切点），每切点显示类型中文名、默认/范围、当前状态；根据轨道类型自动使用 `cross_dissolve` 或 `audio_crossfade`；时长数字输入（min/max）+ 曲线下拉；未添加时「添加转场」，已存在时可「应用修改」「删除转场」；全部受 `canEditNow`/导出锁定约束；文档中已有转场会显示「转场 XXXms」时间线徽标。
  - 面板说明明确「视频叠化仅导出生效，预览保持硬切；音频交叉淡化在导出混音中生效」。
- 版本升级 `0.12.0-p12` / versionCode 14；`App.vue` 阶段徽标 P12、`AndroidProjectView.vue` 副标题升级 P12。

## 3. 单元测试与构建校验

- `npx vue-tsc --noEmit -p tsconfig.android.json`：通过。
- `:app:testDebugUnitTest`：**91/91 通过**（既有 84 + 新增 7）：
  - `TransitionSupportTest`（4）：窗口/曲线（linear/ease_in_out/equal_power、边界）、目录默认与增改删、未知字段保留与投影、音频默认转场、分割重映射/裁剪夹紧/删除清理、15+ 类非法结构/关系/参数/时长/对齐/ID/轨道/切点校验。
  - `TransitionRenderMathTest`（2）：`CrossDissolveMath`（含 outgoing/localStart 偏移）与 `AudioSupport.transitionGainFactor`/processor `gainAt` 组合静态增益与跨窗口边界。
  - `AudioEnvelopeProcessorTest`（+1）：`resetLocalOnFlush` 忽略 gap 偏移并按本地 0 起算。
- PC Pydantic 校验（`validate_editing_document.py`）：真机最终草稿 `drf_8cf602cf64a0` 返回 `ok:true, schema_version:"1.7", assets:4, tracks:2, items:4, clip_items:4`。
- 干净构建：`build_android.ps1 -Clean -Python main/backend/.venv/Scripts/python.exe` 通过：
  - `android/dist/StoryForge-Android-Lite-debug.apk`，**53,906,745 bytes / 51.41 MiB**，SHA-256 `36db4ccabefa1449eb3ea5000d938ae333af0c3dad60deba868e5b2d3097ed0b`，versionName `0.12.0-p12` / versionCode 14，`verify_apk.py ok:true`（arm64-v8a、dex 1、契约资产 4 项、debug 签名）。最终 APK 已安装真机并完成导出 `rnd_c36266b6648b`。

## 4. 真机验收结果（Android 16 / API 36，设备 11ada726，Xiaomi 23117RK66C）

> 测试项目 `project_f3bee3a7fce2`（已删除）：V1 两段 4s H.264 视频（纯红 `#E02020` / 纯蓝 `#2040E0`，1280×720 30fps，无音轨）裁为 0–3000ms（源 0–3000）与 3000–6000ms（源 500–3500）；A1 两段 4s 48k 立体声 WAV 正弦（440Hz / 880Hz）裁为 0–3000ms（源 0–3000）与 3000–6000ms（源 500–3500）；总时长 6000ms。

### 4.1 工作台面板、添加/改时长/删除

- 选中 videoA：工具栏出现 `分割/删除/复制/滤镜/变换/变速/音频/转场/取消选择`；打开「转场」面板标题为「转场」，列出「后切点 · videoA.mp4 → videoB.mp4」；默认显示「交叉叠化 · 尚未添加 · 允许 100–5000 ms」，时长默认 500、曲线 linear；面板高度 263px，top=612 CSS > 预览 host bottom=392.8，预览保持 attached。
- UI 加视频转场：点「添加转场」→ 文档新增 `trn_a7687dfcf22e`（type=cross_dissolve, duration=500, alignment=center, params.curve=linear, created_at 存在），撤销 8，时间线出现「转场 500ms」徽标。
- UI 改视频转场：时长输入 1000、曲线选 ease_in_out、点「应用修改」→ 同一 id 更新为 `duration_ms=1000, params.curve=ease_in_out`，撤销 9，徽标「转场 1000ms」，面板回显「已有转场 1000 ms」。
- 音频片段（内置 BGM 阶段）工具栏同样有「转场」；面板显示「音频交叉淡化」默认 250ms/equal_power；UI 添加 `trn_bd932254f57e` → 改时长为 1000（equal_power）成功，撤销 10→11。
- UI 删视频转场：点「删除转场」→ 视频转场移除，仅保留音频转场，撤销 12，面板回到「尚未添加」，视频徽标消失；随后 UI 重新添加视频转场（1000ms / ease_in_out）成功（撤销 13），两个转场均保留。
- 最终干净包验收使用 WAV 音频资产重建草稿 `drf_8cf602cf64a0` 后，通过 UI 重新给视频与音频切点各添加 1000ms 转场（`trn_54c0449f1349` cross_dissolve/ease_in_out、`trn_5c5f94a26a69` audio_crossfade/equal_power），时间线两处「转场 1000ms」徽标，撤销 12。
- 16 类非法转场 API 输入全部 422 且文档/撤销不变（undo 13→13、transitions 完全一致）：重复切点、`wipe` 不支持、音频类型用于视频轨、跨轨配对、时长 50/6000/3500（超过片段 3000）、非法 curve `equal_power` 用于视频、未知参数 `foo`、params 非对象、alignment `left`、缺 transition_id、缺 from/to、remove 不存在 id、duration 字符串、update 无字段；错误码 `EDITING_VALIDATION_FAILED` / `EDITING_OP_INVALID` / `EDITING_TRANSITION_NOT_FOUND`。

### 4.2 预览保持硬切

- 转场面板打开期间与关闭后预览均为 `READY`（previewGetState status=3, attached=true, error=null）；`SFNative.previewSeek(2900)` / `previewSeek(3100)` 返回 `lastSeekResultPtsMs=2900/3100` 且保持 READY，无冻结/崩溃；预览使用 `renderTransitions=false` 单 V1 序列路径，不画叠化。

### 4.3 导出对拍（视频叠化 + 音频淡化）

最终 APK 通过 UI 导出 `rnd_c36266b6648b`：**579,613 bytes**，1280×720 H.264 30fps 180 帧 6.000s + AAC 44100Hz 立体声 6.0439s，**warnings=[]**。PC 校验同草稿 `ok:true`。

**视频 `cross_dissolve`（切点 3000ms，时长 1000ms center，曲线 ease_in_out；窗口 [2500,3500]）**：以 16×9 平均 RGB 对拍，A(2000)=`[238,48,28]`、B(4000)=`[25,67,229]`，期望 = A*(1-eased)+B*eased：

| t(ms) | eased | 实测 RGB | 期望 RGB | mean_abs |
| --- | --- | --- | --- | --- |
| 2400 | 0.0000 | [238,48,28] | [238,48,28] | 0.00 |
| 2500 | 0.0000 | [238,48,28] | [238,48,28] | 0.00 |
| 2750 | 0.1562 | [201,52,63] | [204.7,51.0,59.4] | 2.78 |
| 3000 | 0.5000 | [132,58,126] | [131.5,57.5,128.5] | 1.17 |
| 3250 | 0.8438 | [54,65,201] | [58.3,64.0,197.6] | 2.89 |
| 3500 | 1.0000 | [25,67,229] | [25,67,229] | 0.00 |
| 3600 | 1.0000 | [25,67,229] | [25,67,229] | 0.00 |

（首轮导出暴露并修复：① 多序列首序列在上层且 gap 视频为黑帧，原入画淡入方案导致窗口内仍为 A、3500ms 后黑帧；改为「主序列出画淡出 + 副序列入画不透明窗口」，主序列保持连续，窗口结束无缝切进入画后续段。② 自定义 GL 预乘 RGB/alpha 在合成器被再次乘 alpha 得到 `A*(1-p)^2+B*p`，改为 straight alpha 后线性对拍通过。）

**音频 `audio_crossfade`（切点 3000ms，时长 1000ms center，曲线 equal_power）**：对导出 AAC 取左声道（L/R 完全一致，rms diff=0），以 50ms 窗对 440Hz(A) / 880Hz(B) 做单频幅值投影并除以各自源幅值（源 440/880 幅值均为 0.0884）；期望 A=`sqrt(1-p)`, B=`sqrt(p)`：

| t(ms) | A 实测 | A 期望 | B 实测 | B 期望 |
| --- | --- | --- | --- | --- |
| 2000–2400 | 0.995–1.000 | 1.000 | 0.000 | 0.000 |
| 2500 | 0.985 | 0.975 | 0.105 | 0.224 |
| 2700 | 0.873 | 0.866 | 0.453 | 0.500 |
| 2900 | 0.755 | 0.742 | 0.640 | 0.671 |
| 3000 | 0.695 | 0.671 | 0.708 | 0.742 |
| 3100 | 0.616 | 0.592 | 0.776 | 0.806 |
| 3300 | 0.430 | 0.387 | 0.899 | 0.922 |
| 3400 | 0.291 | 0.224 | 0.955 | 0.975 |
| 3500 | 0.014 | 0.000 | 0.999 | 1.000 |
| 3600–4500 | 0.000 | 0.000 | 0.989–1.002 | 1.000 |

- 窗口外 A/B 增益与 1.0 一致（±0.011）；窗口内两条 sqrt 曲线形状正确，采样窗内最大偏差 0.119（2500ms 边界 50ms 窗跨 0→0.05 斜率最大处；核心 2600–3400ms 偏差 ≤0.067，含 50ms FFT 窗跨变增益与 AAC 编码误差）；无硬切/双侧全开。

## 5. 清理与文档

- 删除测试项目 `project_f3bee3a7fce2`，设备仅剩用户项目 `project_ac040235aa4d`（gqq口播）；未修改 `model_settings.enc`。
- 恢复 `screen_off_timeout=600000`、`svc power stayon false`；移除 adb forward；强停应用；清空 logcat；删除本地忽略目录 `android/dist/p12-test`；`main` 未改动、未 push。
- 更新 `docs/android-lite/README.md`，新增本报告与 `phase12-acceptance.md`；按约定提交 `feat(android-lite): P12 转场 v1`。

## 6. 阶段限制与未验证项

- **预览**：按 A 方案预览不渲染叠化（硬切），仅导出渲染；未来预览有解时复用 `sequences[].transitions[]` 数据/校验即可接渲染，不改数据。
- **类型范围**：仅实现 `cross_dissolve` 与 `audio_crossfade`；`slide/wipe/zoom_dissolve` 目录未启用、校验拒绝为不支持（后续 P13 扩展目录/校验/渲染）。
- **对齐与曲线**：真机导出只覆盖 center 对齐与 `ease_in_out` / `equal_power`；`start/end` 对齐、`linear` 仅单测窗口/曲线数学，未逐一真机导出对拍。
- **音频素材**：交叉淡化真机对拍使用 WAV PCM 440/880Hz 独立音频资产；内置 BGM（Ogg Vorbis）从同一文件 split 后做同源交叉淡化时观察到 Media3 源区间裁剪/解码偏移约 38ms 导致相位抵消，改用独立 WAV 资产后增益曲线正确；压缩音频（ogg/m4a）在音频转场中的裁剪起点精度/相位一致性未全面验证，待补测或后续对源音频重采样对齐。音频转场与静态音量/fade/包络/audio_gain 叠加仅在单测覆盖（真机素材为默认音量、无 envelope/fade）。
- **视频组合**：转场片段与滤镜/静态变换/文字/贴纸/字幕未在真机组合逐一导出；片段变换关键帧/变速曲线叠加转场时副序列片段本地时间未做偏移补偿（未验证/当前限制）；多转场窗口在极短片段上重叠时主序列可能跳过并 warning，未做重叠合成；视频转场仅测试视频片段（图片片段路径已实现但未真机对拍）。
- **其他**：仅 landscape 1280×720、Android 16 设备 11ada726；portrait/square、其他 GPU/Android 版本、长工程性能、导出取消中途转场清理未单独验证；真机验收中设备曾自动休眠断开一次，人工重连后继续完成。
