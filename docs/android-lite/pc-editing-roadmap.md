# PC 剪辑能力盘点与分阶段移植路线图（Android Lite）

日期：2026-12-28  
调研范围：`main` 分支 PC 版（只读，未修改）的 `backend/app/editing`、`backend/app/rendering`、`backend/app/effect_library`、`frontend/src/views/EditorView.vue`、`frontend/src/components/editor/*`；Android 侧对照 `android-lite` 的 `EditingSupport.kt`、`CompositionBuilder.kt` 与 `android/contracts/editing-document.schema.json`。  
Media3 版本：`androidx.media3:*:1.11.2`（`android/app/build.gradle.kts`）。

## 0. 结论摘要

- PC 版是「多轨时间线 + 右侧 8 页检查器（片段/滤镜/效果/文字/叠加/转场/轨道/版本）+ 预览舞台 + AI 导演」的桌面编辑器；竖屏壳复用同一套能力。
- 契约 `EditingDocument 1.7` 已经包含完整字段（转场 `transitions`、滤镜/效果 `effects`、变换关键帧 `transform.keyframes`、文字样式/动画 `text.style/animation`、叠加 `OverlayItem`、变速曲线 `speed_curve`、音频 `fade/audio_envelope/audio_gain` 等）；Android 当前只用了其中基础子集。
- **PC 有但导出未实现/无用户入口**：用户级蒙版、抠像/色度键、自由画面裁剪、画布背景、全局水印、视频叠加/画中画导出（数据模型允许但 `layers.py` 只按静态图打开）、音频 EQ/压缩/降噪/独立侧链闪避字段。不要把「PC 已有能力」与「契约扩展」混为一谈。
- Media3 原生可直接落地：颜色矩阵/HSL/对比度滤镜、LUT（`LutEffect/ColorLut`）、静态图片叠加（`OverlayEffect`）、静态音量（`GainProcessor`）、变速（`SpeedProvider`）、文字/图形叠加（现有 `SubtitleBitmapOverlay` + `OverlayEffect` 路线）。
- 需要自研但可控：多点音频包络/淡入淡出（自定义 `AudioProcessor`）、变速曲线求值与音频同步、关键帧变换（自定义 `MatrixTransformation`/`GlEffect`）、擦除/滑动/缩放转场（自定义 GLSL）、混合模式（自定义 GLSL）。
- 成本高、需谨慎：视频转场（Media3 无内置跨片段转场，需多序列合成/自定义 GL，高风险，需先做真机探针）；视频叠加/画中画（PC 自己也不支持，暂缓）；蒙版/抠像（PC 无字段无渲染，属于契约扩展，后置）。

## 1. PC 剪辑能力全量盘点

说明：`items[]` 指 `sequences[].tracks[].items[]`；`tracks[]`/`sequences[]` 为同一序列内对象。所有模型 `extra="allow"`，未知字段保留。`难度` 为 Android Lite 移植难度（低/中/高）；`工作量` 以「1 轮 = 一次完整实现 + 构建 + 真机验收，约 1–3 人日」估算。

### 1.1 基础剪辑与时间线

| 能力 | 契约字段落点 | PC 实现与限制 | Android / Media3 现状 | 难度 | 工作量 |
| --- | --- | --- | --- | --- | --- |
| 分割 | `timeline_start_ms`、`source.in_ms/out_ms`、`duration_ms` | 手动 `S`/右键/检查器，AI `split_item`；仅选中 clip；保留未知字段 | 已实现 `splitItem`（P5） | 已具备 | 0 |
| 裁剪（源入出点/时长） | 同上；图片改 `duration_ms` | 时间线左右手柄 + 检查器精确输入；视频改源入出点，文字/叠加改时长；8px 吸附 | 已实现 `trimClip`；本轮修正左把手右端钉住、主轨磁吸补齐、音频不涟漪 | 已具备 | 0 |
| 删除/波纹 | 无额外字段（`delete_item` mode：lift/ripple） | 工具栏波纹模式/范围（联动组/整条轨/所有轨），多选删除 | UI 仅 ripple 删除；后端支持 lift/ripple；无波纹范围选项 | 低 | 0.5 轮 |
| 复制/粘贴/复制到后 | 无字段（生成新 `itm_`） | Ctrl+C/V/D、右键菜单、多选整组 | 无 | 低 | 0.5–1 轮 |
| 移动/排序/吸附/跨轨 | `track_id`、`timeline_start_ms` | 拖动、跨轨移动、8px 吸附、框选多选；无主轨重排 UI | 长按主轨排序已实现；无跨轨移动/吸附开关/多选 | 中 | 1 轮 |
| 多轨/联动组 | `tracks[].type/state{locked,muted,solo,hidden}`、`linked_groups[]` | 增删 4 类轨、音视频联动/解除、轨道状态 | 有 V1/A1/S1/overlay 轨模型；UI 以 V1/A1/S1 为主；无联动组/solo | 低–中 | 1 轮 |
| 标记 | `markers[]{id,time_ms,name,color,note,item_id}` | 时间线工具栏/右键增删改、跳转 | 无 | 低 | 0.5 轮 |
| 撤销/重做 | 非契约字段（项目历史） | Ctrl+Z，工具条撤销 | 已实现 40 步草稿历史（P5）；非契约字段 | 已具备 | 0 |
| 字幕生成/编辑/SRT | `text_items[]`、`text.role/style`、`transcripts[]` | 按时间线音频生成/重生成、逐条编辑、整批保存、导出 SRT | AI 生成字幕、逐条编辑已具备；缺手动生成/重生成/SRT 导出 | 低 | 0.5–1 轮 |
| 故事板/分镜 | `storyboards[]{mode,beats/shots,...}`、`storyboard_ref` | 手动创建镜头/段落、校验、批准、绑定时间线、候选铺片 | P3 Agent 故事板/粗剪已用；无手动分镜面板 | 中 | 1–2 轮 |
| 素材池/替换 | `assets.items[]`、`source.media_id` | 上传、刷新、加入、联动原声、替换、在线更新、删除 | 项目页导入 + 工作台添加素材；无替换/在线库 | 低–中 | 0.5–1 轮 |

### 1.2 画面效果、文字与图像

| 能力 | 契约字段落点 | PC 实现与限制 | Media3 支持评估 | 难度 | 工作量 |
| --- | --- | --- | --- | --- | --- |
| 视频转场（4 种） | `sequences[].transitions[]`：`track_id/from_item_id/to_item_id/type/duration_ms/alignment/params`；manifest：`cross_dissolve`(curve)、`slide`(direction,fade)、`wipe`(direction,softness_px)、`zoom_dissolve`(zoom_from,curve) | 仅同一轨相邻 `ClipItem`、时长≤相邻片段、每切点唯一；`engine.py` 渲染 dissolve/slide/wipe/zoom_dissolve | **Media3 无内置跨片段视频转场**；需多序列合成或自定义 GL/叠加层，预览/导出需共用新管线，必须真机探针 | 中–高 | 2 轮（v1 交叉/擦除 1 轮，v2 其余 1 轮） |
| 音频转场（交叉淡化） | `transitions[].type=audio_crossfade`，`params.curve=linear|equal_power` | 同轨相邻音频片段，`audio_mix.py` 实现 | 需重叠音频序列/自定义混音（`AudioProcessor` 不能跨片段）；与视频转场一起做 | 中 | 随视频转场 0.5 轮 |
| 滤镜/调色/LUT（8 个内置） | `tracks[].items[].effects[]`（`EffectInstance{id,type,enabled,params}`，`EffectParam{mode:"static",value}`）；manifest：`color_correct`（曝光/对比度/饱和度/色温）、`warm_film/cool_tone/mono/vivid`（强度）、`soft_blur`（半径）、`sharpen`（强度）、`warm_lut`（强度，3D `.cube`） | `filters.py`/`ffmpeg_filters.py` 全实现；仅 video 目标；只支持 static 参数（API 拒绝 keyframes） | 颜色类：`RgbMatrix`/`RgbAdjustment`/`HslAdjustment`/`Contrast`；LUT：`LutEffect`+`ColorLut`；模糊/锐化无内置，需自定义 `GlEffect` GLSL | 低（颜色/LUT）/中（模糊/锐化） | 颜色滤镜 1 轮；模糊/锐化 0.5–1 轮 |
| 核心效果（不透明度/音量） | `effects[].type=opacity`（0..1，targets video/text）；`effects[].type=audio_gain`（-60..+12 dB，targets audio/clip） | 导出仅视频 clip 应用 opacity（文字/叠加未接入）；`audio_gain` 正增益被 clamp 到 0 dB | opacity 可自定义 alpha；audio_gain 可 `GainProcessor`/自定义 processor | 低 | 0.5 轮 |
| 混合模式（13 种） | `ClipItem/OverlayItem.blend_mode`：normal/multiply/screen/overlay/darken/lighten/color-dodge/color-burn/hard-light/soft-light/difference/exclusion | `engine.py` 13 种公式；预览也有；文字/音频不适用 | Media3 无内置混合模式，需自定义 GLSL；先做常用 4 种即可 | 中 | 1 轮（随叠加或单独） |
| 变换（静态） | `items[].transform{x,y,scale,rotation,opacity,anchor}`（x/y ±100000，scale 0.01..10，rotation ±3600，opacity 0..1） | 预览内拖动/缩放/旋转、检查器精确输入、方向键微调 | `Presentation`/`ScaleAndRotateTransformation`/自定义 `MatrixTransformation`；文字/叠加走 overlay | 低–中 | 0.5–1 轮 |
| 变换关键帧/动画 | `items[].transform.keyframes{prop:[{at_ms,value,easing}]}`（linear/ease_in/ease_out/ease_in_out，每属性≤200，at_ms 递增且≤时长） | 检查器菱形加删关键帧，时间线关键帧点；导出/预览按帧求值 | Media3 无声明式关键帧；用 `MatrixTransformation.getMatrixAtPresentationTimeUs` 或自定义 `GlEffect` 按帧求值（4 种三次缓动与 PC 对齐） | 中 | 1 轮 |
| 文字样式/字体 | `text_styles[]`、`fonts[]`；`text.style`（字体 family/asset/size/weight/italic、fill、stroke、shadow、background、position/alignment/line_height/max_chars_per_line/safe_area）；`text.role/style_id` | `text_render.py` + `layers.py` 完整渲染（圆角背景、描边、阴影、自动换行、字体回退）；共享样式 | 现有 `SubtitleBitmapOverlay`/`OverlayEffect` 能力可扩展：Android Canvas 绘制位图；字体需打包/项目字体；静态样式可完全一致 | 低–中 | 1 轮（v1 静态样式） |
| 文字动画 | `text.style.animation`（`preset:none/fade/slide_up/slide_down/pop`、`in_ms/out_ms`、`distance_px`、`easing`） | `text_render.py`/`engine.py` 与关键帧叠加，in+out>时长按比例压缩 | 需按时间变化的 overlay；可逐帧/自定义 texture 或预渲染帧；预览与导出共用公式 | 中 | 1 轮 |
| 艺术字模板 | `OverlayItem.art_text{template_asset_id,slots}`；`assets.type=art_text` | SVG→resvg 渲染；槽位替换（≤80 字）；素材库导入 | 需 SVG 解析/槽位替换；Android 无 resvg，需轻量 SVG 子集或后端预渲染资源；可与素材库一起后置 | 中 | 1 轮 |
| 贴纸/图片叠加 | `OverlayItem{asset_id|art_text,duration_ms,transform,blend_mode,fit,effects}`（overlay 轨） | 图片/GIF/SVG 叠加、完整放入/填满/原始大小、混合、时长、变换；无贴纸专用类型（图片叠加即贴纸） | Media3 `OverlayEffect` + `BitmapOverlay/TextureOverlay` 原生支持静态图；GIF 需自解帧；动画贴纸成本中 | 低–中 | 1 轮（图片）+ 0.5–1 轮（GIF/混合） |
| 视频叠加/画中画 | `OverlayItem.asset_id` 允许 video | **PC 导出未实现**（`layers.py` 按 PIL 静态图打开，预览跳过 video）；画中画只能靠上层视频轨 | Media3 多序列合成实验 API；需自研管线；且 PC 无行为可对拍 | 高 | 2 轮+，暂缓 |
| 变速（匀速） | `ClipItem.speed`（API 0.25–4.0） | 检查器/预设/时间线；导出按 `setpts` 重采样 | 已实现 `ConstantSpeedProvider`（P5） | 已具备 | 0 |
| 变速曲线 | `ClipItem.speed_curve{points:[{at:0..1,speed:0.1..10,easing}]}`（2..32 点，首末 0/1） | 速度曲线编辑器、4 预设、点编辑；时长按积分平均速度计算；音频同步重采样 | 自定义 `SpeedProvider`（按段求速度/积分）；音频同步需实测；时长与 PC 公式保持一致 | 中 | 1 轮 |
| 蒙版 | **无字段** | 无用户入口/渲染；仅 wipe 转场内部遮罩 | 需契约扩展 + 自定义 GLSL | 高 | 契约扩展后 1–2 轮 |
| 抠像/色度键 | **无字段** | 无 | 需契约扩展 + 自定义 GLSL | 高 | 契约扩展后 1–2 轮 |
| 画面裁剪框/翻转 | **无字段**（仅时间/源裁剪） | 无 | 部分可由 `Crop`/`MatrixTransformation` 实现 | 中 | 契约扩展后 1 轮 |
| 画幅/画布背景 | `sequences[].format{width,height,fps,sample_rate,color_space}`、项目 orientation；**无 background 字段** | 建项目时选 16:9/9:16/1:1，编辑器只读；无背景色/模糊背景 UI | 画幅已固定 720p 输出；背景需扩展字段与合成画布 | 中 | 契约扩展后 1 轮 |

### 1.3 音频

| 能力 | 契约字段落点 | PC 实现与限制 | Media3 支持评估 | 难度 | 工作量 |
| --- | --- | --- | --- | --- | --- |
| 淡入淡出 | `ClipItem.fade_in_ms/fade_out_ms`（≥0，仅 audio 轨校验） | 线性淡入淡出，`audio_envelope.py` 混音 | 自定义 `AudioProcessor`（逐 PCM 样本乘增益）；Android 当前未应用 | 低–中 | 0.5 轮（随 P9） |
| 音量包络 | `audio_envelope:[{at_ms,gain_db:-60..0,easing}]`（2..64 点，相对片段时间线起点，严格递增） | dB 线性插值→线性增益，支持多段 | 自定义 `AudioProcessor`；`GainProcessor` 仅静态；Android 目前只写两点包络、合成未读取 | 中 | 1 轮（随 P9） |
| 按对白闪避 | 无独立字段；前端/Agent 将语音区间折算为 `audio_envelope`（默认 -12dB/attack 200/release 400，≤15 段） | `ClipInspector.vue` 按对白闪避按钮、AI `duck_audio` | 复用包络处理器；Android 可在 JS 生成包络点 | 低 | 0.5 轮（依赖包络） |
| 音频增益/交叉淡化 | `effects[].type=audio_gain`、`transitions[].type=audio_crossfade` | audio_gain -60..+12（导出 clamp 0）；交叉淡化 linear/equal_power | 自定义 processor / 重叠音频混音 | 低–中 | 0.5 轮 |
| 录音/配音 | 非契约字段（生成音频资产 + audio clip） | 麦克风录音：暂停/继续/停止、电平波形、监听静音、预听/重录/保存落轨 | Android `AudioRecord`/`MediaRecorder` + 前台服务 mic 类型 + 权限；无 Media3 依赖 | 中 | 1 轮 |
| TTS | 非契约字段（TTS 媒体 + 文字） | 9 音色+风格，配音落文本起点 | Android 系统 TTS 或已有云端 provider；落为项目音频资产 | 中 | 1 轮 |
| EQ/压缩/降噪/混响/变调 | **无字段** | 无 | 无内置，需自研 DSP 或后置 | 高 | 不列入近期 |

### 1.4 项目级、导出与辅助能力

| 能力 | 契约/存储落点 | PC 实现 | Android 现状 / 评估 | 难度 | 工作量 |
| --- | --- | --- | --- | --- | --- |
| 导出预设/范围/码率 | 导出请求 `RenderCreatePayload{width,height,fps,video_bitrate_kbps,quality,range_ms,cover}`（非文档字段） | 草稿/标准/高质量、分辨率/帧率/码率/区间、AAC 192k、进度、历史、下载 MP4 | 现固定 720p + H.264/AAC，支持取消/进度/当前任务；无码率/范围/质量预设/历史列表 | 低–中 | 1 轮 |
| 封面 | 导出请求 `cover{mode:frame,time_ms|mode:image,cover_id}`；项目 `covers/` | 截帧或上传图片、标准化、输出 cover.jpg | 无 | 低 | 0.5 轮 |
| 版本/检查点/变更流 | 项目存储（不属 EditingDocument） | 命名版本/检查点创建、恢复、删除、最近变更 | 无（有草稿历史/快照基础设施可复用） | 中 | 1 轮 |
| 素材库/在线库 | 外部 manifests（滤镜/转场/字体/艺术字/叠加/动态图形）；文档 `fonts[]` 等 | 安装/搜索/分页/试听/导入 BGM、SFX、字体、艺术字、叠加 | 随包 1 首 BGM；无在线库 | 中 | 1–2 轮（先离线、后在线） |
| 故事板/分镜编辑 | `storyboards[]`、`storyboard_ref` | 镜头/段落手动模式、校验、批准、绑定、对账 | P3 AI 已产出；无手动编辑 UI | 中 | 1–2 轮 |
| 快捷键/多选/框选/右键 | 无字段 | 桌面快捷键、框选、右键上下文 | 移动端用长按/底部操作条替代；仅长按排序 | 低–中 | 0.5–1 轮（基础） |
| AI 导演/剪辑 | Agent 契约（`agent-contract.json`） | 全量计划/故事板/剪辑/草稿；API 与审批 | P3/P5 已实现基础导演+剪辑、草稿/锁定；差异项按 P3 限制 | 已具备基础 | 按需补 |

## 2. 分阶段移植路线图

排序原则：优先「用户感知强、实现成本低」；每期一团，控制在一轮内可完成、可构建、可真机验收；强依赖先做（例如转场依赖多序列合成探针，文字动画依赖文字样式渲染管线）。  
统一验收：`:app:testDebugUnitTest` 全绿；`vue-tsc` 通过；导出文档经 `validate_editing_document.py`（PC Pydantic）通过；真机（Xiaomi 23117RK66C / Android 16）上完成「编辑 → 预览 → 导出对拍（ffprobe + 抽帧）」；干净构建 APK 并更新报告。

| 顺序 | 阶段 | 一轮内的范围 | 关键实现要点 | Media3 方案 | 预估 |
| --- | --- | --- | --- | --- | --- |
| 1 | **P6 滤镜与调色 v1** | 6 个颜色滤镜（`color_correct`、`mono`、`cool_tone`、`warm_film`、`vivid`、`warm_lut`）+ 开关/强度参数 + 预设名称；预览/导出对拍 | 读写 `items[].effects[]` 的 static 参数；投影/校验补 `effects` 结构与范围；底部滤镜面板；与 PC manifest 参数一致 | `RgbMatrix`/`RgbAdjustment`/`HslAdjustment`/`Contrast` + `LutEffect`/`ColorLut`（warm.cube）；预览 `CompositionBuilder` 与导出共用 | 1 轮 |
| 2 | **P7 文字/字幕样式 v1** | 字号、颜色、描边（颜色/宽度）、阴影（模糊/偏移/透明度）、背景（颜色/透明度/内边距）、对齐/锚点、字体粗细；3 个内置样式模板；应用/取消 | 读写 `text.style`（TextVisualStyle 子集）；字幕/文字面板扩展；`SubtitleBitmapOverlay` 用 Paint/StaticLayout 绘制；长文本换行与安全区 | `OverlayEffect` + 位图 overlay（现有路线扩展），无需新 GL；预览/导出同一渲染函数 | 1 轮 |
| 3 | **P8 变速曲线** | 4 个预设（匀速/慢入快出/快入慢出/慢-快-慢）+ 2–8 点自定义曲线（点位置/速度/缓动）；时长即时更新；预览/导出对拍 | 读写 `speed`/`speed_curve`；时长按 PC 积分公式；UI 曲线点编辑简化为底部曲线面板；校验 2–32 点/首末 0/1 | 自定义 `SpeedProvider`（分段线性/缓动、按积分时间）；核对音频同步与倍速首末帧；与 P5 匀速共存 | 1 轮 |
| 4 | **P9 音频增强** | 淡入/淡出、2–64 点音量包络、按对白闪避（由字幕区段一键生成包络）、`audio_gain`（-60..0 dB 简化）；预览/导出对拍 | 读写 `fade_in_ms/fade_out_ms/audio_envelope` 与 `audio_gain`；Android 投影补包络点；本地点表/开关 UI；与现有 `audio` 扩展音量合成顺序明确 | 自定义 `AudioProcessor`（逐样本包络/淡入淡出/增益）接入 `CompositionBuilder` 音频序列；与 `GainProcessor` 兼容；波形上叠加包络线 | 1 轮 |
| 5 | **P10 贴纸/图片叠加与混合 v1** | overlay 轨添加图片贴纸；`fit`（放入/填满/原始）、静态变换（位置/缩放/旋转/透明度）、时长/裁剪；常用混合（normal/multiply/screen/overlay）；选择/删除 | 读写 `OverlayItem`（`asset_id/fit/transform/duration_ms/blend_mode`）；投影/校验补 overlay；工作台增加 O1 轨与贴纸面板；`CompositionBuilder` 构造 overlay 序列 | `OverlayEffect` + `BitmapOverlay`；混合用自定义 GLSL（先 4 种）；预览/导出共用；GIF 先不支持 | 1 轮 |
| 6 | **P11 变换关键帧** | 选中 clip/文字/叠加显示 5 个变换属性；支持 4 种缓动、加/删/拖关键帧（简化时间线菱形或面板）；静态变换与关键帧共存 | 读写 `transform`/`transform.keyframes`；校验每属性 ≤200/递增/值域；预览手势（移动/双指缩放旋转）与面板数值 | 自定义 `MatrixTransformation` 按 `presentationTimeUs` 插值（与 PC 三次缓动公式一致）；opacity 用 alpha；文字/叠加需接入同一求值器 | 1 轮（先做基础键） |
| 7 | **P12 转场 v1** | 视频 `cross_dissolve` + 音频 `audio_crossfade`（linear/equal_power）；仅同轨相邻、时长≤两片段；对白/字幕不受影响 | 读写 `sequences[].transitions[]` 与 params；校验同轨相邻/唯一切点；工作台切点接口（选择两相邻片段添加转场）；预览/导出对拍 | **先做真机探针**：Media3 多序列合成 + alpha 混合或自定义 `GlEffect`；音频重合序列/混音；探针不过则停并商量降级（如仅淡入淡出） | 1 轮 + 探针 |
| 8 | **P13 转场 v2** | `wipe`（方向/柔和）、`slide`（方向/渐隐）、`zoom_dissolve`（缩放/曲线）；参数面板；更多转场 UI | 复用 P12 管线；按 PC 参数范围校验；预览/导出对拍 | 自定义 GLSL 实现擦除/滑动/缩放混合；复用多序列探针结论 | 1 轮 |
| 9 | **P14 导出增强与封面** | 画质档（标准/高质量对应码率）、导出区间（当前/整条）、封面（首帧/当前播放头/素材图）；历史列表可回看/删除；成片分享/保存（系统分享面板） | 扩展 `POST /renders` 请求字段与 `RenderJob` 持久化；`RenderManager` 传入 Media3 参数；封面抽帧/图片标准化；导出面板扩展 | `Transformer` 码率/分辨率/帧率/裁剪区间；`MediaMetadataRetriever` 抽帧；项目 `covers/` 目录；封面进任务结果 | 1 轮 |
| 10 | **P15 基础编辑长尾** | 复制/粘贴/复制到后、标记增删与跳转、轨道静音/独奏/隐藏、跨轨移动、精确时间输入、波纹范围（简化）；即时手感修补 | 前端交互与工作台 op 扩展；`EditHistory` 兼容；服务端投影补 `track_state/markers`；PC 校验 | 不涉及 Media3 | 0.5–1 轮 |
| 11 | **P16 录音/TTS 配音** | 麦克风录音（开始/停止/试听/命名/插入音频轨）、TTS（内置音色选择，生成音频片段） | Android 录音权限 + `FOREGROUND_SERVICE_MICROPHONE`/mediaProcessing；`MediaRecorder`/`AudioRecord`；TTS 调已有云端或系统 TTS；落项目资产与 audio clip；撤回/删除 | 非 Media3；录音文件 WAV/M4A 入 `assets`，由现有音频序列渲染；需真机权限/打断测试 | 1 轮 |
| 12 | **P17 版本/检查点** | 命名版本/检查点创建、列表、恢复、删除；草稿/正式快照切换；最近变更摘要 | 复用项目存储与草稿快照，新增版本目录与索引；工作台版本面板；恢复走原子替换与历史清理 | 不涉及 Media3 | 1 轮 |
| 13 | **P18 字体/艺术字/素材库** | 项目字体导入与选择；内置艺术字模板（少量）；贴纸/音乐素材库（先离线随包，后在线）；预设模板 | 复用 PC manifest 结构，Android 包内/下载资源；字体 TTF 加载到 Canvas；艺术字 SVG 子集/预渲染；面板分类/搜索 | 文字/叠加仍走位图 overlay；资源缓存与体积控制（R8/压缩） | 1–2 轮（拆分） |
| 14 | **P19 分镜/多轨高级** | 手动故事板（镜头/段落）、多轨管理、联动组等高级功能 | 复用 `storyboards[]` 与 P3 产出；工作台精简 UI；跨轨移动 | 不涉及新 Media3 效果 | 2 轮（后置） |

**暂缓/不列入近期**：视频叠加/画中画（PC 导出也未支持，需先确定契约语义与 PC 渲染）；蒙版/抠像/画面裁剪框/画布背景/水印（PC 无字段无实现，见第 3 节扩展后另立阶段）；音频 EQ/压缩/降噪/混响；多选/框选（移动端体验优先长按操作条）；文字动画（可在 P7 后单独 1 轮插入）；`soft_blur`/`sharpen` 滤镜（P6 后 0.5–1 轮自定义 GLSL 补丁）；LUT 用户直导。

## 3. 契约缺失与扩展建议（保持 1.7 向后兼容）

### 3.1 已存在字段但尚未落地/有落差（不需要扩展契约，先补实现）

- `OverlayItem.asset_id` 允许 video，但 PC 导出只用 PIL 打开静态图（视频叠加/画中画无渲染路径）；动工前需先定义循环/原声/时长语义。
- `EffectParam.mode="keyframes"` 与 `keyframes/extrapolation` 已在 schema/Android 快照中存在，但 PC API 拒绝、校验仅接受 `static`；如做滤镜参数关键帧，建议直接实现该既有字段的 typed `{at_ms,value,easing}`，不要另造字段。
- `solo` 在轨道状态中但 PC 导出未应用；`opacity` 效果在文字/叠加上契约允许但 PC 导出忽略；`audio_gain` 导出 clamp 到 0 dB。
- `ItemTransform.anchor` 对文字渲染未读取（文字用 `text.style.position.anchor`）；`TextItem.speed` 存在但更新 API 拒绝；`sequence.format` 无修改入口；`collections[]` 强制为空。

### 3.2 PC 与契约都缺失的能力与建议扩展

建议：全部作为 schema **1.8 的可选字段**（缺省 `null`/空即保持 1.7 行为），仅非空时校验；`schema_version` 升 minor 为 `"1.8"`（PC 校验只看 major=1）；旧 1.7 端因 `extra="allow"`/Android 保留未知字段可无损读写；不要改动既有字段语义或枚举。若需要更快试水，可先在 `extensions["editor_v2"]` 存放原型，但正式功能应落正式可选字段，避免长期双轨。

| 新增可选字段 | 类型 / 默认 | 校验要点 | 兼容/迁移 |
| --- | --- | --- | --- |
| `items[].crop` | `CropRect|null=null`：`{x_pct,y_pct,width_pct,height_pct}` 0..100 | `x+width≤100`、`y+height≤100`；仅 Clip/Overlay；渲染先 crop 再 fit/transform | null=不裁剪 |
| `items[].mask` | `MaskSpec|null=null`：`{shape:"rect"|"ellipse"|"linear"|"image", rect?, feather_px:0..256=0, rotation_deg:-360..360=0, invert:false, asset_id?}` | image 模式要求 `asset_id` 为图片；仅 Clip/Overlay | null=无蒙版；Media3 需自定义 GLSL/alpha mask |
| `items[].chroma_key` | `ChromaKeySpec|null=null`：`{color:"#00FF00", similarity:0..1=0.4, smoothness:0..1=0.1, spill:0..1=0}` | Hex 6 位；仅 Clip/Overlay；也可实现为新的 `effects[].type` 避免加字段 | null=关闭 |
| `sequences[].background` | `SequenceBackground|null=null`：`{mode:"color"|"image"|"blur"|"transparent"="color", color:"#000000", asset_id?, blur_px:0..128=0}` | image 模式 asset 必须为图片；transparent 仅 RGBA 输出有意义（当前导出垫黑需明确） | null=现状黑底 |
| `sequences[].watermark` | `WatermarkSpec|null=null`：`{enabled:true, kind:"text"|"image"|"art_text", text?, asset_id?, position:"top_left"|"top_right"|"bottom_left"|"bottom_right"|"center"="bottom_right", x_pct/y_pct:0..100, width_pct:1..100, opacity:0..1=0.8}` | text 非空或 asset 类型匹配；最后绘制、不参与命中 | null=无水印 |
| `items[].ducking`（音频） | `DuckingSpec|null=null`：`{source:"speech"|"track"="speech", duck_db:-60..0=-12, attack_ms:0..5000=200, release_ms:0..5000=400}` | 仅音频轨 ClipItem；与 `audio_envelope` 同时存在时约定先包络后乘 ducking | null=维持现有包络/前端预生成；PC 可逐步从预生成 envelope 迁移到动态侧链 |
| `meta.cover`（可选持久化） | `CoverRef|null=null`：`{mode:"frame"|"image", time_ms?, cover_id?}` | 与渲染请求 `CoverFrameSelection/CoverImageSelection` 同规则 | null=封面仍只存在渲染请求；避免破坏现有请求语义 |
| `items[].playback`（视频叠加/PiP） | `{loop:false, mute_source:true}|null=null` | 仅 `OverlayItem` 且 asset 为 video；语义需 PC/Android 渲染同时支持后才启用 | null=保持现状（视频叠加无渲染） |
| `luts[]` / `assets.type` 扩展（用户 LUT/字体/模板资产化） | 可选 `luts[]{id,name,relative_path,format:"cube",size:int}` 或扩展 asset 类型枚举（仅新增值） | 文件格式/大小（cube 3D size 2–129、≤16MB）；仅新值进入校验；旧端按未知类型保留 | 缺省空；不改变现有 `assets.type` 已有 4 值语义；如不想改枚举可用文档级 `luts[]` |

补充建议：

- `text.style.animation`/`transform.keyframes`/`speed_curve`/`audio_envelope` 已在 1.7，不建议另造同义字段；如要给 `EffectParam.keyframes` 增强类型，建议直接在既有可选对象内约定 `{at_ms,value,easing}` 并补校验/迁移默认值。
- 封面目前属于渲染请求而非文档；若产品要“保存封面”，优先加 `meta.cover`（可选），不要改 `EditingDocument` 顶层必填结构。
- Android 端扩展约定：`EditingSupport.projection` 只投影所需字段，`validate` 新增字段做类型/范围校验但不能拒绝未知字段；`syncDocument`/草稿保存继续保留未知键；契约快照通过 `scripts/android/export_contracts.py --check` 从 PC 生成，不手抄。

## 4. Android/Media3 移植的关键约束与风险

1. **预览/导出单一管线**：P5 已确立 `CompositionBuilder` 同时供 `WorkbenchPreviewController` 与 `RenderManager` 使用；新增效果必须两者共用同一实现并做抽帧/时长/音频对拍，不做两套逻辑。
2. **探针先行**：视频转场（多序列/自定义 GL）、变换关键帧、混合模式、多点音频包络在全面铺 UI 前，先用独立探针在真机测首帧延迟、预览帧率、导出兼容与帧准确性；探针不过就停下调整范围。
3. **Media3 1.11.2 API 限制**：`CompositionPlayer` 的 `setScrubbingModeEnabled`/多序列合成等可能属实验/未稳定 API；`GlEffect` 自定义 shader 在预览与 Transformer 硬件编码下的行为需逐项真机验证；模糊/锐化/LUT 的 GLSL 精度与色彩空间（sRGB/线性）需与 PC 抽帧比对。
4. **音频范围**：Media3 只对显式音频序列/片段做处理；视频内嵌原声需要 `setAudio`/现有 clip 音频扩展；自定义 `AudioProcessor` 要注意 PCM 格式/声道/采样率协商与 seek 后状态重置。
5. **契约快照同步**：任何 1.8 字段先在 PC schema/validation 实现并导出新快照，Android 再消费；不得 Android 单方面造字段导致 PC 校验/互通失败（视频片段 `audio` 扩展键的 PC 忽略取舍已记录在 P5 报告，新字段不走此例外）。
6. **体积与 R8**：LUT/字体/艺术字/贴纸模板会增加资产与 native 体积；优先复用 `.cube`/WebP/压缩字体，保持 720p 主档与 arm64-v8a 单 ABI；新增反射/JS 桥保持 proguard 规则。

## 5. 主要证据文件（只读）

- PC 契约/校验：`backend/app/editing/schema.py`（`ItemTransform:271`、`SpeedCurve:313`、`TextAnimation:456`、`TextVisualStyle:471`、`EffectParam:512`、`EffectInstance:519`、`AudioEnvelopePoint:526`、`OverlayItem:587`、`SequenceFormat:630`、`EditingDocument:841`）、`validation.py`、`effect_catalog.py:11-25`、`transition_catalog.py`、`effect_library/manifests/{filters,transitions}`。
- PC 渲染：`backend/app/rendering/{engine.py,filters.py,ffmpeg_filters.py,layers.py,text_render.py,audio_envelope.py,audio_mix.py,service.py}`。
- PC 前端：`frontend/src/views/EditorView.vue`、`frontend/src/components/editor/{ClipInspector,FilterInspector,EffectInspector,TransformInspector,TextInspector,OverlayInspector,TransitionInspector,SpeedCurveEditor,TimelineCanvas,PreviewStage,RenderDialog}.vue`、`frontend/src/components/editor/shell/*`。
- Android 现状：`android/contracts/editing-document.schema.json`、`android/app/src/main/java/com/storyforge/lite/editing/{TimelineEditor,EditingSupport}.kt`、`render/CompositionBuilder.kt`。
