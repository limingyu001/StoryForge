# P14 导出增强与封面报告（真机验收通过）

日期：2026-12-29  
分支：`android-lite`（独立 worktree `E:\Project\claude\Storyforge\Storyforge-android-lite`，基线提交 `94edfad` P12；P13 转场 v2 按约定跳过；`main` 未改动，未 push）  
状态：**导出参数/区间/封面/历史/分享保存实现、单元测试、PC 契约校验、干净构建与 Android 16 真机验收全部完成**（清单见 `phase14-acceptance.md`）。版本：`0.14.0-p14` / versionCode 15。

## 1. 范围（路线图 P14）

- 画质/码率：标准/高质量画质档对应码率，支持显式码率选择；请求兼容 PC 字段 `quality / width / height / fps / video_bitrate_kbps / start_ms / end_ms / cover` 并持久化到导出任务。
- 区间导出：`start_ms/end_ms` 时间切片导出，UI 提供整条/区间、起止秒数与播放头快捷按钮。
- 封面：首帧、当前播放头、素材图（项目图片素材或相册上传）；封面抽帧/图片标准化/按成片画幅裁切 JPEG，写入项目 `covers/` 并进入任务结果。
- 历史与成片：导出历史列表可回看/分享/保存到相册/删除；通过系统分享面板分享成片，MediaStore 保存到系统相册。
- 不在本期：P13 `wipe/slide/zoom_dissolve`；封面写入 MP4 attached_pic 流；自定义分辨率/帧率的 UI 入口。

## 2. 实现内容

### 2.1 导出参数与码率（新增 `render/ExportOptions.kt`）

- `RenderOptionsException / CoverSpec / RenderOptions / ResolvedRenderOptions / ExportOptions` 纯 Kotlin 实现，对齐 PC `rendering/service.py` 与 `schemas/editing.py RenderCreateRequest`：
  - `defaultVideoBitrateKbps`：`pixels × fps × 0.10 / 1000` 取整到 500 kbps，夹在 2000..40000（720p30=3000）；`video_bitrate_kbps` 显式覆盖；`quality=high` 默认 ×1.25（720p30=3750）；`estimateSizeBytes` 含 +3% 封装开销；AAC 固定 192 kbps。
  - `parse` 校验 quality（仅 `standard/high`）、宽高成对/16..8192/偶数、fps 1..120、码率 100..100000、start≥0、end>0、start<end、cover 形状与 `cvr_[a-f0-9]{12}`；`resolve` 校验时间线非空、分辨率/偶数/与工程比例 0.5% 容差、区间夹紧与空区间拒绝。
- `RenderJob` / `RenderJobStore` 新增并向后兼容读取：`quality`、`video_bitrate_kbps`、`fps`、`start_ms`、`end_ms`、`timeline_duration_ms`、`cover_mode`、`cover_time_ms`、`cover_id`、`cover_path`；新增 `delete()` 删除任务 JSON。
- `RenderManager.startRender` 接收 `RenderOptions`；解析后在导出前生成区间切片文档；`DefaultEncoderFactory` 设置 `VideoEncoderSettings.setBitrate(requested*1000)` 与 `AudioEncoderSettings.setBitrate(192000)`；失败/校验错误分别返回 `RENDER_OPTIONS_INVALID`（422）等。
- `CompositionBuilder.buildProjectComposition` 增加可选 `outputWidth/outputHeight` 覆盖输出分辨率（默认保持项目方向 720p）。

### 2.2 区间导出（新增 `editing/ExportRangeSupport.kt`）

- `sliceDocument(doc, startMs, endMs)` 对首个 sequence 做时间切片并零平移，保留全部未知字段且不修改输入：
  - clip：交集裁剪、新 `timeline_start_ms/source.in_ms/out_ms`、匀速按倍速换算源区间、`speed_curve` 通过 `sliceCurve` 取子区间（局部 p 夹紧并保留点字段）；`transform.keyframes` 通过 `sliceTransform`+normalize 平移；音频轨/含音频字段条目的 `fade_in_ms/fade_out_ms` 残余与 `audio_envelope` 经 `AudioSupport.sliceEnvelope` 双切。
  - text/overlay：更新 `duration_ms` 与 transform 关键帧。
  - transitions：仅保留两端存活、原首尾相接、窗口完全落在区间内且切片后仍连续的同轨合法转场，其余丢弃。
  - 条目按 `(timeline_start_ms,id)` 排序。

### 2.3 渲染、封面、历史与分享保存

- 新增 `render/CoverGenerator.kt`：上传/素材图标准化（非空、≥16px、最长边 ≤4096、铺黑底、JPEG q92、上限 32 MB）；`fitCover` 按 PC ImageOps.fit 中心裁切/缩放；`generateFrameCover` 用 `MediaMetadataRetriever` 从成片按时间抽帧（`OPTION_CLOSEST`→`OPTION_CLOSEST_SYNC`→`frameAtTime` 回退）；`cropPlan` 纯几何供单测。
- `RenderManager.finishSuccess` 在导出成功后生成 `covers/<renderId>_cover.jpg`：帧模式按时间线绝对 `time_ms` 夹紧到导出区间并换算成片偏移；图片模式读取 `covers/<cover_id>.jpg` 中心裁切到输出画幅；失败记录 warning 不改变导出成功状态。新增 `deleteRender`（queued/running 返回冲突；删除任务 JSON、成片、封面）与 `renderFilePath`。
- `LocalServer`：
  - `POST /renders` 解析 PC 兼容字段并区分 422 `RENDER_OPTIONS_INVALID` / `RENDER_TIMELINE_INVALID` / 409 `RENDER_ACTIVE`。
  - 新增 `POST /projects/{pid}/renders/covers`（multipart 上传封面，32 MB 上限、标准化后存 `covers/cvr_*.jpg`）、`POST .../covers/from-asset`（项目图片素材转封面；非图片素材 422）、`GET .../covers/{coverId}/file`、`GET .../renders/{id}/cover`、`DELETE .../renders/{id}`（运行中 409，删除任务/成片/封面，不存在 404）。
  - `renderJobJson` 增加 quality/bitrate/fps/start/end/timeline/cover_mode/cover_path/cover_url/estimated_size_bytes。
- 原生分享/保存：
  - 新增 `render/RenderFileSharer.kt`：`FileProvider` 授权 `ACTION_SEND`（video/mp4）系统分享面板；`MediaStore.Video.Media` 写入 `Movies/StoryForge`（IS_PENDING，API 29+ 无需存储权限）。
  - `MainActivity` `SFNative` 新增 `shareRender(projectId,renderId)` 与 `saveRenderToGallery(projectId,renderId)`（校验项目/任务 id，解析成功成片，UI 线程启动分享，同步复制到相册并返回可读结果）；`AndroidManifest.xml` 注册 `androidx.core.content.FileProvider`，新增 `res/xml/file_paths.xml` 暴露 `files/storyforge/projects/`。

### 2.4 前端工作台

- 新增 `frontend/android/exportOptions.ts`：与 Kotlin 同公式的码率/高质量倍率/预估大小/区间夹紧/格式化。
- `AndroidEditorView.vue` 导出面板重写为分区可滚动：
  - 画质档（标准/高质量显示自动码率）+ 自动/2/3/4/6 Mbps 码率档 + 当前摘要（画质·码率·区间·预计大小）。
  - 整条/区间导出切换、开始/结束秒输入（0.1s 步进）、从播放头开始/到播放头结束、非法区间错误与禁用开始。
  - 封面：不设置/首帧/当前播放头/素材图；项目图片素材网格（`from-asset`）、从相册选择（file input 上传 multipart）、封面预览；当前播放头标签始终显示页面当前播放头（验收中发现并修复了未选中时标签固定 00:00 的问题）。
  - 当前任务状态（含质量/码率/区间/封面已生成/分享/保存到相册）+ 历史列表（封面缩略图、状态、规格、区间、大小、时间、回看内嵌 video、分享、保存、删除）；导出中禁用选项与开始、显示取消。
  - 打开导出面板时重置表单并清理历史展开项。
- `App.vue` 阶段徽标 P14；`AndroidProjectView.vue` 副标题更新 P14 摘要；`app/build.gradle.kts` 版本升级 `0.14.0-p14` / versionCode 15。

## 3. 单元测试与构建校验

- `npx vue-tsc --noEmit -p tsconfig.android.json`：通过（exit 0）。
- `npm run type-check`（主站 `vue-tsc --noEmit`）：通过（exit 0）。
- `:app:testDebugUnitTest`：**116/116 通过**（既有 91 + 新增 25）：
  - `ExportOptionsSupportTest`（13）：码率公式（720p30=3000、1080p30=6000、720p60=5500、下限 2000/上限 40000）、预估大小、解析默认/完整/cover、quality/宽高/范围/奇数/fps/码率/start-end/cover 各类非法、resolve 质量/码率 high、宽高比 0.5% 容差、区间夹紧与空区间、cover 透传。
  - `ExportRangeSupportTest`（11）：三段连续视频切片、丢弃区间外/零时长并按 id 排序、文字/叠加与 transform 关键帧平移、未知字段保留且不改输入、变速源区间换算、speed_curve 子曲线（首末 0/1 与时长）、音频 fade/envelope 切片、音频轨与视频轨差异、内部转场保留/跨边界丢弃/切点连续性、非法区间异常。
  - `CoverGeneratorMathTest`（1）：`cropPlan` 16:9 精确缩放、方形源上下裁切、竖屏源左右裁切。
- PC Pydantic 校验（`validate_editing_document.py`）：真机两个测试工程文档均 `ok:true, schema_version:"1.7"`（A：revision 2, assets 3, tracks 2, items 2, clips 2；B：revision 2, assets 1, tracks 2, items 1, clips 1）。
- 干净构建（`build_android.ps1 -Clean -Python main/backend/.venv/Scripts/python.exe`）通过：
  - `android/dist/StoryForge-Android-Lite-debug.apk`，**53,994,325 bytes / 51.49 MiB**，SHA-256 `950d948f056033597999db84150e79683d6f61c0da610cdf4c2faac5203691b2`，versionName `0.14.0-p14` / versionCode 15，`verify_apk.py ok:true`（arm64-v8a、dex 1、契约资产 4 项、debug 签名）。
  - 最终 APK 已安装真机（`dumpsys package` 确认 versionCode 15 / versionName 0.14.0-p14），完成最终 UI 导出复测 `rnd_be8a2cfa15e1`。

## 4. 真机验收结果（Android 16 / API 36，设备 11ada726，Xiaomi 23117RK66C）

### 4.1 环境与测试工程

- 设备通过 adb 直连；本机通过 `adb forward` 访问本地服务与 WebView DevTools，使用 CDP 驱动 WebView 页面与读取 DOM/状态；所有导出均为真机原生 Media3 渲染，成片/封面通过 `adb exec-out run-as ... cat` 拉回主机后用 ffprobe 与 ffmpeg 抽帧对拍。
- 测试工程 A `project_d89fa6c4cd16`（已删除）：V1 两段 3s 1280×720 30fps 纯色 H.264 视频（红 `#E02020` 0–3000ms、蓝 `#2040E0` 3000–6000ms，源 0–3000），项目图片素材 `green.png`（800×600 纯绿 `#20C020`）。测试工程 B `project_b5f61e455e1f`（已删除）：V1 一段 4s 1280×720 30fps `testsrc2` 图案视频（源 0–4000），用于实际码率对比。
- 说明：本机上传接口不写入素材 probe 时长且未运行云端分析，测试通过直接写入已校验的 `editing/project.json` 补齐素材 probe 时长与 clip 时间线（PC Pydantic 校验 `ok:true`）；之后所有导出/封面/历史/分享/保存/删除均走真实本地服务 API 与 UI。

### 4.2 参数、封面与删除 API 校验（24/24 通过）

- 18 类非法 `POST /renders` 全部 422 `RENDER_OPTIONS_INVALID` 且任务数不变：quality=draft/4k、仅宽、奇数宽、宽高越界、宽高比不符、fps 0/121、码率 99/100001、start -1、end 0、start>=end、start 超出时间线、cover mode 非法、cover frame 负时间、cover image id 非法、cover image 不存在；错误文案与 PC 一致（如「不支持的导出画质」「导出分辨率需要同时提供宽和高」「导出宽高比需要与工程比例一致」等）。
- 封面接口：非法字节上传 422 `COVER_INVALID`「无法识别封面图片，请使用 JPG、PNG 或 WebP」；`green.png` multipart 上传 201 `cvr_f6cf806abc01`；`from-asset` 传视频素材 422 `COVER_INVALID`「只能选择图片素材作为封面」；`from-asset` 传 `green.png` 素材成功生成 `cvr_6da069b25b2b`。
- 删除：不存在任务 404；运行中任务 DELETE 409 `RENDER_ACTIVE`；完成后 DELETE 204、再次 GET 404、设备上任务成片与封面文件已删除。

### 4.3 导出对拍（API，全部 `warnings=[]`）

| 用例 | render_id | 任务字段 / 结果 | ffprobe / 抽帧 / 封面 |
| --- | --- | --- | --- |
| 整条标准 3000k + 首帧封面 | `rnd_11547ff0e8fe` | succeeded, 566,981 B, duration_ms 6010, quality standard, bitrate 3000, start/end 0/6000, cover frame | 1280×720 H.264 30fps 180 帧（视频 28,640 bps）+ AAC 44.1k 立体声 191,706 bps 6.033s；t=0.1/2.8s 红 [237,49,28]，t=3.2/5.8s 蓝 [24,70,230]；cover.jpg 6,162 B 1280×720，颜色 [238,49,31] 红 |
| 区间 2000–4000 + 封面绝对 3500ms | `rnd_dcaf9e540f63` | succeeded, 456,805 B, duration_ms 2010, standard 3000, start/end 2000/4000, cover frame | 1280×720 30fps 60 帧 2.033s + AAC 191,710 bps；t=0.1/0.9s 红，t=1.2/1.9s 蓝（切点正确前移 1s）；cover.jpg 蓝色 [26,69,230]（3500 绝对时间换算到区间内 1500ms） |
| 整条高质量 3750k + 素材图封面 | `rnd_11f2d38ae4d6` | succeeded, 566,971 B, duration_ms 6010, quality high, bitrate 3750, cover_mode image | 1280×720 30fps 180 帧 6.033s；cover.jpg 6,160 B 1280×720，绿色 [30,189,32]（800×600 居中裁切缩放） |
| 图案视频标准自动 3000k | `rnd_676f46885b4c` | succeeded, 2,296,044 B, duration_ms 4010, standard 3000, cover frame 1000 | 1280×720 H.264 30fps 120 帧 4.033s；视频 3,596,938 bps，总 4,554,060 bps；AAC 191,707 bps |
| 图案视频显式 6000k | `rnd_221133e12dbe` | succeeded, 2,997,931 B, duration_ms 4010, standard + video_bitrate_kbps 6000 | 1280×720 H.264 30fps 120 帧 4.033s；视频 5,000,712 bps，总 5,946,209 bps；AAC 191,707 bps；较 3000k 文件 +30.6%、视频码率 +39.0% |

- 结论：标准/高质量默认码率与显式码率字段生效（实际码率受设备 c2 编码器码率控制影响不等于请求值，但方向/量级变化明确）；区间导出帧内容与时长正确（video 60/120 帧 + AAC 尾部约 33ms 与既有导出行为一致）；帧封面/素材图封面/区间封面换算均正确。

### 4.4 UI 面板、区间、封面、历史、分享与保存

- 面板打开：标题「导出 720p」，显示「1280×720 · 30 fps」、画质「标准（自动 3.0 Mbps）/高质量（自动 3.8 Mbps）」、码率「自动/2.0/3.0/4.0/6.0 Mbps」、区间「整条（00:06）/区间导出」、封面「不设置/首帧/当前播放头/素材图」；历史 3 条（含封面缩略图：绿/蓝/红）。页面 CSS 视口约 411×875，sheet 高 680、内容可滚动 1274/621；打开导出面板时原生预览按现有 sheet 逻辑 detach（表单可滚动，见限制）。
- 区间校验：输入开始 5 / 结束 1 显示「结束时间必须大于开始时间（00:05–00:01）」且开始按钮 disabled；恢复 1–5 后恢复可用，摘要「高质量 · 6.0 Mbps · 00:01–00:05 · 预计 3.0 MB」。
- 播放头：通过时间线滚轮定位到 2s（preview READY, positionMs=2000, lastSeekResultPtsMs=2000，工具栏 00:02 / 00:06），重开面板后「当前播放头（00:02）」、提示「将从成片 00:02 处抽取画面」；「从播放头开始」→ 开始 2 / 结束 6；「到播放头结束」（播放头=开始）→ 2 / 2.001（与 PC 保护逻辑一致，合法无错误）。验收中发现并修复：未选中当前播放头时按钮标签固定显示 00:00，已改用 `exportPlayheadMs` 并在最终 APK 复测通过。
- 素材图封面：项目素材网格点击 `green.png` 后调用 `from-asset`，预览加载 800×600、无错误；点击「从相册选择图片」拉起系统 `com.android.photopicker/.hyper.HyperMainActivity`，向设备相册推入绿色测试图并在选择器勾选/确认后返回 App，前端上传生成 `cvr_feb7a43a0bd6` 且预览加载 800×600、无错误（选择器全流程通过）。
- UI 组合导出：选择高质量 + 6.0 Mbps + 区间 1–5s + 素材图 `green.png`，点击「开始导出区间」：提交后开始按钮变「导出中…」且 disabled、出现取消按钮、画质/区间/封面选项 disabled、状态徽标「排队中」；约 1.8s 完成，历史 3→4，新任务 `rnd_8cc0966211eb`（high 6000, start 1000/end 5000, 511,888 B, duration_ms 4010）；ffprobe 4.033s 120 帧 1280×720 30fps + AAC 191,707 bps；t=0.2/1.9s 红、t=2.2/3.9s 蓝；cover.jpg 6,160 B 1280×720 绿色 [30,189,32]。
- 历史回看：点击首条「回看」后按钮变「收起」，卡片内嵌 video `src=/api/projects/.../renders/rnd_8cc0966211eb/file?v=...`，`readyState=4`、`duration=4.033401`、无错误；再次点击收起。
- 分享：点击「分享」→ 页面提示「已打开系统分享面板」，设备 `mCurrentFocus=com.android.intentresolver/com.android.intentresolver.ChooserActivity`（topResumedActivity ChooserActivity），返回键可关闭。
- 保存到相册：点击「保存」→ 提示「已保存到相册 Movies/StoryForge」，设备生成 `/sdcard/Movies/StoryForge/StoryForge_rnd_8cc0966211eb.mp4`，大小 511,888 B 与成片一致（验收后已清理）。
- 历史删除：点击该任务「删除」→ 提示「已删除导出记录」，历史 4→3，首条变为上一任务 `rnd_11f2d38ae4d6`，状态卡同步更新；API 任务 3 条，设备上该任务的 mp4 与封面文件已删除。

### 4.5 最终干净 APK 复测

- 干净构建 APK 安装后：阶段徽标 P14；项目 A 工作台预览 READY（1280×720, 6000ms）；时间线位置 2s 时导出面板「当前播放头（00:02）」标签正确。
- 最终 APK 通过 UI 导出 `rnd_be8a2cfa15e1`：standard 3000、整条 0–6000、首帧封面，succeeded、566,971 B、duration_ms 6010、warnings=[]；ffprobe 6.033s 180 帧 1280×720 30fps；t=0.1s 红 [237,49,28]、t=3.2s 蓝 [24,70,230]；cover.jpg 1280×720 红 [238,49,31]。

## 5. 清理与文档

- 删除测试项目 `project_d89fa6c4cd16`、`project_b5f61e455e1f`，设备仅剩用户项目 `project_ac040235aa4d`（gqq口播）；未修改 `model_settings.enc`。
- 删除相册测试文件 `StoryForge_rnd_8cc0966211eb.mp4`、推入相册的 `/sdcard/Pictures/P14-green.png`、`/sdcard/ui.xml`；恢复 `svc power stayon false`、`screen_off_timeout=600000`；移除 adb forward；强停应用；清空 logcat；本地忽略目录 `android/dist/p14-test` 已移至回收站；`main` 未改动、未 push。
- 新增 `phase14-report.md` / `phase14-acceptance.md` 并更新 `docs/android-lite/README.md`；按约定提交 `feat(android-lite): P14 导出增强与封面`。

## 6. 阶段限制与未验证项

- **帧率/自定义分辨率**：`fps` 与 `width/height` 支持解析/校验/任务持久化，`CompositionBuilder` 支持输出宽高覆盖，但 Media3 1.11.2 `VideoEncoderSettings.Builder` 无 `setFrameRate`，未强制重采样输出帧率；真机导出均为源 30fps/720p。自定义分辨率成功导出与自定义 fps 实际输出未真机验证（待补测）；UI 不暴露分辨率/帧率选择。
- **实际码率**：请求码率生效但设备 c2 编码器实际码率不等于请求值（3000k 请求实测视频 3.60Mbps、6000k 请求实测 5.00Mbps；纯色片段码率极低无法体现），不同机型/素材的码率偏差未验证。
- **封面**：封面为独立 `cover.jpg` 结果文件，不写入 MP4 attached_pic 流；无导出前帧封面预览（仅导出成功后生成）；成片抽帧来自导出 MP4（含编码后的画面），与 PC 独立渲染帧可能有细微差异；32 MB 上限/超大图、HEIC、EXIF 旋转、JPEG/WebP 实际导出封面未在真机逐一验证（PNG 上传与项目 PNG 素材已测）。
- **区间导出**：真机仅验证两段纯色视频无音频轨/文字/贴纸/转场/关键帧/变速曲线的区间切片与封面换算；切片逻辑对文字/叠加/关键帧/变速曲线/音频包络与淡入淡出/转场由 11 个单测覆盖，未在真机组合导出对拍；区间视频 4.033s 含 AAC 尾部 33ms、成片 120 帧（30fps×4s）与整条一致；无真实有声素材的区间音频对拍。
- **历史/删除**：历史删除无二次确认（一键删除）；上传生成的 `covers/cvr_*.jpg` 在任务删除后不会自动回收，仅在删除整个项目时清理；旧版 P12 任务 JSON 向后兼容读取路径未在真机单独构造旧文件验证（代码提供默认值）。
- **分享/保存**：系统分享仅验证 ChooserActivity 打开，未验证具体目标 App 接收视频；保存到相册仅在 Android 16 验证，重复保存覆盖/去重策略未验证；仅 landscape 1280×720、单设备，portrait/square、其他 GPU/Android 版本、长工程与导出过程中杀进程恢复区间/封面场景未验证。
- **预览**：导出面板较高，打开时原生预览 detach（沿用现有 sheet 避让逻辑），无法在面板内边看预览边调封面/区间；如需保留预览可后续压缩面板首屏高度或拆分步骤。
