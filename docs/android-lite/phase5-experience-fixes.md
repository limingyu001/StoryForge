# P5 真机体验修复记录（播放时间线 / 底部面板 / 裁剪把手）

日期：2026-12-28  
分支：`android-lite`（独立 worktree `E:\Project\claude\Storyforge\Storyforge-android-lite`，未 commit，`main` 未改动）  
真机：Xiaomi 23117RK66C（manet），Android 16 / API 36，HyperOS OS3.0；模拟云端 + 假 Key（测试后已恢复用户真实配置）。  
说明：本轮只做体验修复与 PC 能力盘点（见 `pc-editing-roadmap.md`），不实现新剪辑功能。

## 1. 交付摘要

| 项 | 结果 |
| --- | --- |
| 1. 播放时间线卡顿 | 定位为「原生位置缓存 150ms + JS 100ms 轮询 + `scrollLeft` 跳变」，非 Vue 大范围重渲染也不是预览解码问题。改为原生 80ms 采样 + `positionAgeMs` 时钟年龄，JS 用 rAF 外推 60fps 连续滚动、10Hz 刷新 Vue 响应式状态；修复后时间线 60 次/秒滚动、最大间隔 16.8ms、预览 15.0fps 不变、播放中 0 次缩略图/波形请求 |
| 2. 底部面板显示不全/不能滚动 | 根因：`mask` 贴到视口底部（`top:52px; bottom:0`），面板底部 58px 被底部标签栏覆盖；AI 输入框正好落在被遮挡区；无固定头部/关闭区、无键盘视口适配。改为 `Teleport to body` 的全视口遮罩 + 固定在标签栏之上的 flex 列 `bottom sheet`（82% / 680px 上限），固定头部+关闭按钮+下拉把手，内容区独立滚动，AI 输入框固定底部；绑定 `visualViewport` 适配输入法；支持遮罩点击、关闭按钮、下拉手势关闭 |
| 3. 裁剪把手手感 | 根因：左把手拖动预览把 `previewStartMs` 钉在原起点、只缩短右端；后端 `trimClip` 直接复用 `updateItem`，起点永不变。改为「拖哪边哪边动、另一边钉住」：左把手右拖预览左端跟手、右端固定，主轨提交时该片段及后续片段整体左移补齐空缺（磁吸），左拖只允许进入已有空隙且不越过素材起点/前一片段；右把手左端固定并 ripple；非主轨（音频/文字）保持原轨移动起点/入点、不 ripple；字幕与音频包络同步 |
| 自动化 | `vue-tsc --noEmit -p frontend/tsconfig.android.json` 通过；`:app:testDebugUnitTest` **38/38 通过**（新增 3 个左把手裁剪用例 + 左裁剪字幕重叠 4 个 + 右裁剪字幕冲突 1 个，`WorkbenchEditingTest` 17 例）；草稿经 PC Pydantic `validate_editing_document.py` 校验 `ok:true, schema_version:1.7` |
| 修复版 APK（含字幕同步修复） | 53,561,109 bytes（51.08 MiB），SHA-256 `50a415abe40b2071f5d3fb1bbcfc1309f8dc4dd18ef856ac148d7fc0d18f17dc`，versionName `0.5.0-p5` / versionCode 7（同版本号、新构建）；`verify_apk.py` `ok:true`，dex 1、arm64-v8a；真机已安装此包完成验证与清理 |

## 2. 问题 1：时间线播放一卡一卡

### 2.1 定位（先测量、再修）

真机测试工程：新建 `project_844385576aa7`「P5体验修复测试」，上传 `demo.mp4`（源 15fps、20s），模拟分析 + mock 导演/剪辑生成 2 片段/4 字幕/12.5s 并保留为正式时间线；横屏工程、竖屏工作台、52px/s 缩放、视口 411×875 CSS。使用页面内 rAF 采样 + MutationObserver + PerformanceObserver + 原生 `previewGetState()` 采样 + `dumpsys gfxinfo` 同时记录。

| 指标（4.5s 播放窗口） | 修复前 | 修复后 |
| --- | --- | --- |
| JS rAF 帧率 | 60.1 fps（p50 16.6ms，max 16.8ms） | 60.1 fps（p50 16.6ms，max 16.8ms） |
| 长任务（>50ms） | 1 次 / 64ms（起播阶段） | 0 次 / 0ms |
| 时间线 `scrollLeft` 更新次数 | **29 次（6.4 次/秒）** | **270 次（60.0 次/秒）** |
| 单次滚动步长 | 平均 **7.74px** | 平均 **0.893px/帧**（52px/s ÷ 60fps≈0.867） |
| 滚动更新间隔 | 平均 150.4ms / **最大 216.2ms** | 平均 16.64ms / **最大 16.8ms** |
| 时间线相对原生实时位置的偏差 | 跟随 150ms 缓存值（实际滞后约 0–150ms；靠 100ms 轮询追） | 播放中采样漂移约 **8ms**（时钟外推 + 年龄补偿） |
| 原生预览帧率 | 15.0 fps（ΔframeCount=66；与源 15fps 一致，无掉帧） | 15.0 fps（ΔframeCount=66；无掉帧） |
| `gfxinfo` 总帧/卡顿 | 182 帧，Janky 1（0.55%），p50 9ms / p90 12ms / p99 18ms | 502 帧，Janky 1（0.20%），p50 8ms / p90 11ms / p99 13ms |
| Vue 变更/秒（MutationObserver） | 2.0 次/秒 | 2.4 次/秒 |
| 播放中缩略图/波形资源请求 | 0 | 0 |
| 暂停后位置对齐 | — | `previewPos=4450ms` vs 时间线 4412ms（差 38ms，<1 个 15fps 帧 66.7ms） |

### 2.2 根因

1. `WorkbenchPreviewController.statusTicker` 每 **150ms** 才把 `player.currentPosition` 写入 `positionMs`；JS `previewGetState()` 读到的是缓存值，且 JS 以 `setInterval(100)` 轮询。
2. 每次轮询 JS 直接把 `scrollLeft` 目标跳到 `positionMs × pxPerMs`（约 7.8px 一跳），所以虽然 rAF 60fps、Vue 渲染不慢，时间线视觉上仍是 6.4 次/秒的阶梯式跳动，最大间隔 216ms。
3. 预览解码/播放本身由原生 `CompositionPlayer` + TextureView 独立推进，实测源 15fps 帧全到齐；修复前的卡顿是**时间线滚动节奏**问题，而不是预览掉帧。
4. 播放期间缩略图/波形没有重复解码：`clipThumbUrls()` 返回同一批 URL（Vue keyed 复用），`WaveformCanvas` props 未变不重绘；实测播放中资源请求为 0。

### 2.3 修复内容

- 原生 `WorkbenchPreviewController.kt`：
  - `statusTicker` 采样间隔 150ms → **80ms**；新增 `positionSampledAt` 与状态字段 `positionAgeMs`（仅播放中返回缓存年龄，0–500ms 截断）；play/pause 时立即刷新 `positionMs/playing/positionSampledAt`。
- 前端 `AndroidEditorView.vue`：
  - 新增 `playbackLivePosition()`/`syncPlaybackClock()`：以原生返回的 `positionMs + positionAgeMs` 为锚点，用 `performance.now()` 在 rAF 中**每帧外推**；每 100ms 轮询重新锚定一次（只修正时钟偏差，不驱动滚动）。
  - `startPlaybackRaf()`：每帧直接把 `scrollEl.scrollLeft = clamp(pos × pxPerMs)`（小数像素），不再走 Vue 响应式驱动的跳变；只有每 100ms 才写 `currentMs.value` 与 `scrollLeft.value`（Vue 10Hz 重渲染，避免 60fps 整页 diff）。
  - `onScroll` 在 `playing=true` 时直接返回，避免每帧滚动事件再次触发 Vue 更新；暂停/拖动仍按原逻辑工作。
  - `pausePlayback()` 用外推位置暂停并在 ±300ms 内用原生状态校正，避免暂停瞬间回跳。
  - `handleResume` 在后台恢复且仍在播放时重同步时钟。

## 3. 问题 2：底部弹出面板显示不全且不能滚动

### 3.1 修复前实测（AI 面板）

- `innerH=875`，`.android-tabs` 占 `top=817..875`（58px）；`.wb-sheet` 为 `top=604..875`（高 271px），`.wb-sheet-head=616..644`，`.wb-composer=809..861`。输入框/发送按钮有 44–58px 落在标签栏下面；`elementFromPoint` 在底部命中标签栏而不是 sheet；面板贴在 `top:52px; bottom:0` 的 mask 上。
- 面板无固定关闭区；`overflow-y:auto` 但内容区贴着底部，键盘弹起时也不会让出空间；AI 输入框被遮挡。

### 3.2 修复内容

- 模板改为 `<Teleport to="body">`：遮罩 `position: fixed; left:0; right:0; top:0; height:100%` 覆盖整个 WebView 视口（包含原底部标签栏区域，标签栏不再遮挡面板），底部对齐；`.wb-sheet` 为 flex 列、`max-height: min(82% 视口高, 680px)`，圆角、溢出隐藏。
- 统一面板结构：顶部下拉把手 `.wb-sheet-grab`（高 18px）→ 固定头部 `.wb-sheet-head`（标题 + 「关闭」按钮，不再随内容滚走）→ 唯一滚动区 `.wb-sheet-body`（`flex:1; min-height:0; overflow-y:auto; -webkit-overflow-scrolling:touch; overscroll-behavior:contain; touch-action:pan-y`）→ AI 面板专属固定底部输入区 `.wb-composer`（不参与滚动，键盘弹起时始终可见）。
- 标题由 `sheetTitle` 统一计算（AI 导演/剪辑、导出 720p、添加素材到主轨、添加音乐/BGM、编辑文字、变速、音量/静音）；删除各面板重复头部。
- 键盘/安全区适配：监听 `window.resize`、`visualViewport.resize/scroll`，`sheetMaskStyle` 用 `visualViewport.height/offsetTop` 设置遮罩可视区域（高度/顶偏移），sheet 最大高度按可视高度 82% 计算（上限 680px）；`focusin` 延迟 260ms 重新测量并把焦点输入框 `scrollIntoView({block:'nearest'})`；`.wb-sheet-mask` 底部保留 `env(safe-area-inset-bottom)`，输入区底部再加安全区垫高。
- 关闭方式：固定头部「关闭」按钮、点击遮罩空白处（`@click.self`）、下拉把手向下拖 >72px 松开（PointerEvent + setPointerCapture，拖动时关闭过渡）；打开面板时重置拖动偏移与滚动位置，AI 加载消息后滚到底部。

### 3.3 修复后实测

| 检查项 | 结果 |
| --- | --- |
| 遮罩/面板几何（无键盘，AI 面板） | 遮罩 0–875；sheet 569–875（max-height 680px）；header 587–628；body 628–801；composer 801–875；底部 `elementFromPoint` 命中 textarea 而不再是标签栏；关闭按钮可命中 |
| 内容超高滚动 | 临时在 body 追加 1400px 内容：`scrollHeight=1573, clientHeight=547`；真实触摸 `adb shell input swipe` 后 `scrollTop 0 → 142`；程序设置 `scrollTop=150` 生效 |
| 键盘弹起 | 点击输入框后 `mInputShown=true`；`visualViewport.height` 875→567；遮罩高度变 567、sheet 261–567、composer 493–567、textarea 503–555，`composerInView=true`；截图确认不遮挡 |
| 全部 7 个面板 | AI/导出/添加素材/添加音乐/编辑文字/变速/音量均打开正常、标题正确、固定关闭按钮存在、sheet 底部=875（覆盖标签栏上方）；逐个点击关闭后遮罩移除、原生预览重新 attached 且 READY、无错误 |
| 遮罩点击关闭 | 打开「添加素材」后点击遮罩，遮罩关闭、预览重新 attached READY |

> 说明：底部标签栏在面板打开时被全屏遮罩覆盖（模态行为），因此不会出现“标签栏盖住面板底部”的问题；关闭面板后标签栏/页面恢复原状。

## 4. 问题 3：裁剪把手手感

### 4.1 修复前行为

- 前端 `onTrimMove` 中左把手始终把 `previewStartMs` 设为 `origStart`，只缩短 `previewDurationMs`，所以拖动体验是「左端不动、右端缩短」，与剪映相反。
- 后端 `trimClip` 直接调用 `updateItem(source_in/out)`：`timeline_start_ms` 永不改变，只有 `source_in_ms` 增加/减少并 ripple 后续条目；图片片段左把手甚至无有效变化。

### 4.2 新语义（与实现一致）

- **拖哪边哪边动、另一边钉住**：
  - 左把手：预览中片段左端跟随指针、右端固定（`previewStartMs = origEnd − previewDurationMs`，源入点随位移 × speed 变化）；左边界夹在「素材源起点 0」与「前一片段结束 / 时间线 0」之间，右边界保留至少 100ms 源时长。
  - 右把手：左端固定、右端跟随指针；受素材总时长限制；非主轨还受后一片段起点限制（主轨右扩会 ripple 后续片段）。
- **主视频轨提交（磁吸）**：
  - 左把手向右缩：最终片段回到原起点（`oldStart`，与上一片段紧贴）并缩短对应 δ，**该片段及后续所有主轨片段整体左移 δ** 补齐空缺；系统字幕从 `oldStart` 起整体左移 δ，落入被裁掉前缀的字幕被裁剪或删除。
  - 左把手向左扩：只允许进入已有空隙（`desiredStart ≥ 前一片段结束` 且 ≥0），起点左移、源入点前移、右端与后续片段不动；内容与字幕时间映射不变。越过前一片段返回 `EDITING_ITEM_OVERLAP`，越过素材起点返回 `EDITING_SOURCE_RANGE`。
  - 右把手：左端固定，右端移动 δ；主轨后续片段与系统字幕按 δ ripple（保持既有 P5 行为）。
- **非主轨**（音频轨、文字/叠加轨）：左把手移动 `timeline_start_ms` 与源入点、右端固定，不 ripple 后续；右把手固定左端、移动右端，不 ripple；仍做重叠与素材范围校验；音频片段在裁剪后重算两点 `audio_envelope`。
- **图片片段**：以时间线时长为准，`duration_ms`/`edge` 传入后端；主轨同样遵循左缩磁吸、左扩仅填空隙、右扩 ripple；不改源入点。
- **接口**：`POST /editing/ops` 的 `trim` 新增可选 `edge: "left"|"right"` 与 `duration_ms`（图片/兼容用）；`WorkingTimeline.trimClip` 新增可选 `edge`/`timelineDurationMs` 参数（旧调用 `in_ms`/`out_ms` 保持可用）。裁剪结果保留条目未知字段、更新 `provenance.updated_by`、`updated_at`，每次操作进入 40 步撤销历史。

### 4.3 真机验证（草稿 `drf_034ed7ebd126`，正式项目初始 2 片段 0–6000 / 6000–12500）

| 操作 | 拖动中（预览） | 提交后状态 |
| --- | --- | --- |
| 第一段左把手右拖 +52px（吸附到 1152ms） | 片段 `left 205.5→265.4`、`right` 固定 517.5；第二段保持 517.5 不动；显示吸附线；`is-trimming` 生效 | 草稿创建；第一段 `start=0, dur=4848, in=1152, out=6000`；第二段左移至 `start=4848`；总时长 11348；4 条系统字幕同步平移/裁剪（0/2752、3584/1264、5000/2752、8584/2764）；预览重建到新草稿 READY |
| 第一段左把手左拖 −40px（已在 0、源起点可扩但无空隙） | 左侧被夹在 0，片段矩形不变 | 无操作、undo_count 仍 1、文档不变 |
| 第二段左把手左拖 −40px（已紧贴第一段） | 夹在上一片段边界，矩形不变 | 无操作、undo_count 仍 1、文档不变 |
| 第二段右把手右拖 +26px | `left` 固定 257.6、`right 595.6→621.6` | `start=4848` 不变，`out=7500→8000`，`dur=6500→7000`，总时长 11848，预览 READY durationMs=11848；undo_count=2 |
| **真实手指触摸**（`adb input swipe` 在右把手中心 693,1968→763,1968） | — | `out 8000→8390`、`dur 7390`、总时长 12238、undo_count=3（真实触摸 pointer 事件链路通过） |
| 添加内置 BGM（音乐面板）后音频左把手右拖 +52px | 音频条 `left 821.2→873.2`、`right 1445.2` 固定 | 音频 `start 11841→12841, dur 12000→11000, in 0→1000, out=12000`，右端 23841 不变（非主轨不 ripple）；undo_count 累计到 6 |
| 音频左把手左拖 −20px（回填空隙） | 音频条 `left 873.2→853.2`、`right` 固定 | `start=12456, dur=11385, in=615, out=12000`，右端仍 23841；不越过源起点/前一片段 |

此外：当前草稿经 PC Pydantic `validate_editing_document.py` 校验返回 `ok:true, schema_version:1.7, assets:2, sequences:1, tracks:3, items:7, clip_items:3, text_items:4, storyboards:1`。

## 5. 自动化与构建

- `vue-tsc --noEmit -p frontend/tsconfig.android.json`：通过。
- `:app:testDebugUnitTest`：**38/38 通过**（CoreContractTest 5、AnalysisCoreTest 6、AgentCoreTest 6、MediaCachePureTest 4、WorkbenchEditingTest 17；含左裁剪主轨/字幕无重叠、总时长、扩展仅填空隙、倍速取整、右裁剪字幕冲突等回归用例；见第 9 节追加修复）。
- 干净构建：`scripts/android/build_android.ps1 -Clean -Python <main/backend/.venv python>` 成功；`verify_apk.py ok:true`；APK `53,561,109 bytes / 51.08 MiB`，SHA-256 `50a415abe40b2071f5d3fb1bbcfc1309f8dc4dd18ef856ac148d7fc0d18f17dc`，versionName `0.5.0-p5` / versionCode 7，dex 1、arm64-v8a、debug v2 签名（含第 9 节字幕修复；初版体验修复构建为 `452a7981…`）。

## 6. 真机测试环境与清理

- 测试前备份 `files/model_settings.enc` → `files/model_settings.enc.bak`（sha256 `e587a50f3f81a7caccf796b0935110fa3c74ca25c02bdbf928b1e5f6afe1959d`）；测试使用假 Key + `scripts/android/mock_cloud.py`（反向代理 8089）。
- 测试结束：删除测试项目 `project_844385576aa7`（204，仅剩用户项目 `project_ac040235aa4d`「gqq口播」）；恢复 `files/storyforge/model_settings.enc` 并校验 sha256 回到 `e587a50f…`、删除 `.bak`；停止模拟云端；移除 adb forward 9222/reverse 8089；强停应用；清空 crash buffer；确认无残留前台服务。设备保留修复版 APK（`452a7981…`）。

## 7. 改动文件

- Android：`editing/TimelineEditor.kt`（`trimClip` 新语义 + `syncSubtitleTrackAfterLeftTrim`）、`editing/EditingWorkbenchService.kt`（trim 参数）、`render/WorkbenchPreviewController.kt`（80ms 采样、`positionAgeMs`、play/pause 立即刷新）、`app/src/test/java/com/storyforge/lite/WorkbenchEditingTest.kt`（+3 用例）。
- 前端：`frontend/android/views/AndroidEditorView.vue`（播放外推 rAF + 10Hz 响应式、`onScroll` 播放期忽略、Teleport 底部面板+视口/键盘适配+拖动关闭、裁剪拖动预览/边界/提交与图片/音频处理）。
- 文档：`docs/android-lite/phase5-experience-fixes.md`（本文件）、`docs/android-lite/pc-editing-roadmap.md`（PC 盘点与路线图）、`README.md`（状态/路线图链接/修复版 APK）。
- 未改 `CompositionBuilder`/导出链路；未 commit；`main` 未动。

## 8. 已知限制与待手工复测

- 本轮真实触摸验证了「点击输入框弹键盘」「面板内容滑动」「右把手拖动」；左把手拖动、边界夹紧、音频裁剪使用合成 PointerEvent（与 P5 相同机制）验证，建议物理手指再体验一遍左把手与长按。
- 底部面板下拉关闭手势已实现（>72px），本轮未做物理手指下拉关闭的独立真机验证（关闭按钮与遮罩点击已验证）。
- 裁剪磁吸在主轨提交后片段起点回到原位置（右端缩短、后续整体左移）；这是主轨连续性的必然结果，若产品期望保留片段前空隙可后续加“留空/非磁吸”开关（长尾阶段）。
- 本次未重新执行导出与预览对拍（导出链路未改；裁剪/面板/播放修复未触及 `CompositionBuilder`/`RenderManager`；草稿通过 PC 校验、预览重建 READY）。
- 旧 `fade_in/out` 仍未渲染；视频片段音量扩展键 PC 忽略等 P5 限制不变。

## 9. 追加修复：左把手裁剪后「条目内时间重叠」

### 9.1 复现与定位

- 报错来自 \`EditingDocuments.validate\` 对**同轨条目时间重叠**的校验（\`轨道 <trackId> 内条目时间重叠：<itemId>\`），未放宽校验。
- 用与 P5 测试工程相同的初始数据（视频 A 0–6000、B 6000–12500；系统字幕 1152–3904、4736–6000、6152–8904、9736–12500）编写回归用例：
  1. **跨切点字幕**：B 左裁剪 1000ms（磁吸 shift=1000、oldStart=6000）时，跨入 B 的旧字幕（5500–6500）在旧逻辑中被误删（\`e-shift == s\` 时未加入列表），导致字幕丢失；更一般地，跨切点字幕被错误平移后还会与平移后的下一条字幕相撞。
  2. **用户字幕冲突**：若 6152–8904 已被用户编辑为 \`created_by=user\`，系统字幕 9736–12500 平移后变为 8736–11500，与固定的用户字幕重叠，旧逻辑不做冲突裁剪 → \`validate()\` 报「条目内时间重叠」，工作台操作 422。
- 另外发现右把手 ripple 平移系统字幕时，也可能与固定用户字幕相撞，本次一并收敛到同一套字幕重排逻辑。

### 9.2 修复

- \`TimelineEditor.kt\` 用统一的 \`transformSystemSubtitles\` 替换两套字幕同步：
  - **只改系统字幕**（\`provenance.created_by == system\`），用户字幕保持不动。
  - 左裁剪缩：
    - \`e ≤ oldStart\` 的字幕不变；
    - 跨过 \`oldStart\` 的字幕裁剪到 \`oldStart\`（不丢失、不拖尾）；
    - \`s ≥ oldStart\` 的字幕映射为 \`[max(oldStart, s-shift), e-shift)\`，落在被裁前缀且不跨过新边界者丢弃。
  - 右裁剪 ripple：保持原有时长变化语义（缩尾截断/丢弃、后续平移、扩展平移）。
  - **冲突裁剪**：所有映射后的系统字幕按新起点排序，对每条按固定用户字幕时间区间裁剪（左侧相撞截断右端，起点落在固定字幕内则移到其右端，空则丢弃），并与上一条保留的系统字幕去重（\`ns < previousEnd\` 时右移起点或丢弃）；始终保持半开区间 \`[start,end)\` 不重叠。
  - 不修改校验器，不放松任何范围/重叠检查。
- 左裁剪调用只在 \`shift > 0\` 时触发同步；左扩（进入空隙）不改字幕（内容时间映射不变）。

### 9.3 回归测试（\`:app:testDebugUnitTest\` 38/38 通过，\`WorkbenchEditingTest\` 17 例）

新增 5 个用例：

1. \`leftTrimClipBCompactsMainTrackWithoutSubtitleOverlapAcrossBoundary\`：跨切点字幕保留并裁剪到 6000，后续系统字幕平移无重叠；主轨 A 0–6000、B 6000–11500、总时长 11500；\`validate\` 为空。
2. \`leftTrimClipBAvoidsOverlapWithUserSubtitle\`：用户字幕 7000–8000 不变；系统字幕 8200–10000 平移后 7200–9000 与用户字幕相撞被裁成 8000–9000；主轨无重叠；总时长 11500。
3. \`leftTrimExtendsIntoGapWithoutOverlapAndKeepsSubtitles\`：左把手左拖扩长进入空隙，A 0–2000、B 2000–6000（dur 4000），字幕 3500–4500 不变；总时长 6000。
4. \`leftTrimWithSpeedRoundingKeepsMainTrackContiguous\`：1.5× 片段左裁剪取整后主轨仍连续（A dur 3667、B start 3667、总长 5667）。
5. \`rightTrimSystemSubtitlesAvoidOverlapWithUserSubtitle\`：右裁剪平移系统字幕与固定用户字幕相撞时裁成 6000–6200，用户字幕 6200–6800 不变，无重叠。

### 9.4 真机复测（Xiaomi 23117RK66C / Android 16，模拟云端 + 假 Key；测试项目 \`project_c431837c0523\`）

准备：用 API 将第三条字幕（6152–8904）改为用户字幕（草稿 \`drf_4bdb01c2a343\`），随后复现“系统字幕平移与用户字幕冲突”的原始触发场景；每次操作后读取工作台状态与预览状态。

| 操作 | 拖动中（预览） | 提交后状态 |
| --- | --- | --- |
| **左把手右拖缩短**（选中 B，+52px ≈ 1000ms） | B `left 205.5→257.5`、`right 543.5` 固定；A 不变 | 无报错；B `start=6000, dur=5500, in=2000, out=7500`；总时长 **11500**；用户字幕 6152–8904 不变；系统字幕 S4 由 8736–11500 裁成 **8904–11500（dur 2596）**；A 0–6000 与 B 6000–11500 无缝无重叠；预览 READY durationMs=11500；undo=2 |
| **左把手左拖扩长**（先 `delete mode=lift` 移除 A 腾出 0–6000 空隙；选中 B，−26px ≈ −500ms） | B `left 205.5→179.5`、`right 491.5` 固定 | 无报错；B `start=5500, dur=6000, in=1500, out=7500`，右端仍 11500；总时长 11500；字幕全部不变且无重叠；预览 READY durationMs=11500；undo=4 |
| **右把手缩短**（−26px ≈ −500ms） | B `left 51.5` 固定、`right 363.5→337.5` | 无报错；B `start=5500, dur=5500, in=1500, out=7000`；总时长 **11000**；系统字幕 S4 裁成 8904–11000（dur 2096），用户字幕 6152–8904 不变；预览 READY durationMs=11000；undo=5 |

- 草稿 \`drf_4bdb01c2a343\` 经 PC Pydantic \`validate_editing_document.py\` 校验：\`ok:true, schema_version:1.7, assets:1, sequences:1, tracks:3, items:5, clip_items:1, text_items:4, storyboards:1\`。
- 环境清理：测试项目已删除（仅剩用户项目 \`project_ac040235aa4d\`）；\`files/storyforge/model_settings.enc\` 已从备份恢复（sha256 \`e587a50f3f81a7caccf796b0935110fa3c74ca25c02bdbf928b1e5f6afe1959d\`）并删除备份；模拟云端已停、端口转发已清、应用已强停、crash buffer 已清空；设备保留最新修复版 APK。

### 9.5 最新 APK

- 干净构建（\`build_android.ps1 -Clean\`）：53,561,109 bytes / 51.08 MiB，SHA-256 \`50a415abe40b2071f5d3fb1bbcfc1309f8dc4dd18ef856ac148d7fc0d18f17dc\`，versionName \`0.5.0-p5\` / versionCode 7，\`verify_apk.py ok:true\`；未 commit，\`main\` 未动。
