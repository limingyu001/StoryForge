# 预览代理（Preview Proxy）说明

## 背景与边界

Electron/Chromium 的 `<video>` 在干净 Windows 10 上无法解码 HEVC、10-bit、4:2:2、ProRes 等格式；包内 LGPL 版 FFmpeg 虽能解码，但 Chromium 不会加载第三方解码 DLL。因此项目为**仅预览**场景异步生成浏览器可播放的 H.264 8-bit 4:2:0 + AAC 代理 MP4：

- **使用代理**：项目详情预览、编辑器时间线播放、叠加层、素材池/时间线/项目卡片/故事墙缩略图（前端统一通过 `?preview=1` 内容接口）。
- **不使用代理**：分析与导出渲染始终直接解析项目原始素材文件（`MediaFile.file_path` / `AssetSource.relative_path`），不读取 `proxies/` 目录，也不调用代理服务。
- 在线素材库未导入的远程预览不走本地代理。

## 编码判定（ffprobe）

仅 `file_type == "video"` 的素材参与；音频/图片直接使用原文件。

可直接播放（状态 `direct`，**不转码、不生成代理文件**）需同时满足：

- 视频编码 H.264，像素格式 `yuv420p`（8-bit 4:2:0），Profile 为 Constrained Baseline / Baseline / Main / High；
- 容器为 MP4/MOV/M4V（扩展名与 ffprobe 容器一致）；
- 音轨为 AAC（或无音轨）；
- 非 HDR 传输特性（PQ / HLG 会走代理）。

其余格式（HEVC、10-bit、4:2:2/4:4:4、ProRes、MPEG-2、非 MP4/MOV 容器、非常规 H.264 Profile、不兼容音轨等）标记 `required=true`，后台生成代理。

## 代理参数与取值理由

| 项目 | 取值 | 理由 |
| --- | --- | --- |
| 视频 | H.264 8-bit `yuv420p`（有限范围 tv） | Chromium 在干净 Windows 10 上可硬件/软件解码；全范围素材（`yuvj420p` / `color_range=pc`）会在缩放时转为标准有限范围，避免校验失败与色彩范围兼容问题 |
| 音频 | AAC-LC 128 kbps、立体声、采样率 ≤ 48 kHz | 浏览器通用兼容，避免多声道/96 kHz 播放问题 |
| 容器 | MP4，`+faststart` | 支持 HTTP Range 拖动 |
| 分辨率上限 | 长边 ≤ 1280（16:9 即 720p 级），不放大，宽高取偶数 | 预览窗口/时间线通常不超过 1280 宽；4K 降到 720p 像素量约为 1/9，生成更快、占用更小；导出不受影响。可通过 `MEDIA_PROXY_MAX_LONG_EDGE` 调整（注意：参数变化会改变缓存版本并触发重新生成） |
| 码率上限 | 按 `0.1 bit/像素` 计算，限制在 `600–3000 kbps` | 720p30 约 2.8 Mbps（≤约 1.35 GB/小时），540p30 约 1.5 Mbps；兼顾清晰度、生成速度和磁盘占用 |
| 关键帧间隔 | **1 秒**（`-g round(fps × 1s)`） | 时间线拖动/定位时最多回退约 1 秒，缩短首帧解码等待 |
| 帧率 | 保持源 `avg_frame_rate` 有理数帧率 | 不改变播放速度/时长；VFR 统一转为 CFR |
| 旋转 | `-noautorotate` 保留源 rotation side data | 浏览器按原方向显示，不会双重旋转；缩放作用于存储帧，显示长边仍受同一上限约束 |

### VFR 与起始时间戳归一化

转码命令使用 `-copyts` 保留源时间戳，先以视频流与音频流中最早的 `start_time` 作为公共参考点，用 `setpts=PTS-<ref>/TB` / `asetpts=PTS-<ref>/TB` 归一化到 0 基线，再通过 `-fps_mode cfr -r <avg_frame_rate>` 转为 CFR。这样：

- 非零 `start_time` 的素材不会因重复偏移而被截尾；
- 音视频之间的相对起始偏移保持不变，音画对齐；
- 输出时长与源时长一致，音频尾部完整保留。

### 编码器选择（实测后决定）

首次使用时对 `FFMPEG_BIN` 做一次极小合成帧真实编码自检：优先 `h264_mf`（Windows 10 自带 Media Foundation H.264 编码器，可用时走硬件、同码率体积更小），不可用或实际转码失败时自动回退 `libopenh264`（纯软件，不依赖系统媒体组件）。两者都在包内 LGPL 构建中，不引入 GPL 组件。输出在落盘前会用 ffprobe 校验编码/像素格式/音轨/时长/旋转，失败自动尝试下一个编码器并最终标记可重试的失败状态。

## 缓存与生命周期

- 位置：`storage/projects/{project_id}/proxies/{content_sha256}-{params_version}.mp4`，失败标记为同名 `*.failed.json`。
- `content_sha256` 来自 `MediaFile.content_sha256`（缺失时后台计算），`params_version` 由所有代理参数序列化后哈希得到。内容替换或参数变化会自动失效并重新生成；旧版本文件在成功后清理。
- 后台线程池 + FFmpeg 子进程生成，不阻塞上传、导入、分析接口；上传、在线素材库视频导入、素材替换都会自动入队，首次查询状态也会兜底触发。
- 失败记录错误原因，前端可点击“重试”；删除素材（项目内无其他素材引用相同内容哈希时）或删除项目会取消任务并清理代理与临时文件。

## 接口

- `GET /api/projects/{project_id}/media/{media_id}/proxy`：返回 `{media_id, required, status, error, revision, progress}`，`status` 为 `direct | queued | generating | ready | failed`。
- `POST /api/projects/{project_id}/media/{media_id}/proxy/retry`：清除失败状态并重新入队。
- `GET /api/projects/{project_id}/proxy-status`：返回项目内各素材的状态映射 `items`。
- `GET /api/projects/{project_id}/media/{media_id}/content?preview=1&v=<revision>`：`direct`/`ready` 返回原文件或代理（支持 Range）；`queued/generating/failed` 返回 HTTP 409（`detail.code` 为 `proxy_pending` 或 `proxy_failed`）。不带 `preview=1` 时始终返回原文件。

## 已知限制

- **HDR 10-bit 画面发灰**：第一版代理统一转为 8-bit `yuv420p`，**不做 HDR→SDR 色调映射**，因此 HDR10/HLG（PQ/HLG、BT.2020）素材的预览代理画面会发灰、对比度/色彩偏低。这是预览层的已知限制；分析与导出使用原素材及原色彩信息，最终成片不受代理影响。后续版本再评估色调映射。
- 代理分辨率上限为长边 1280，全屏预览在 1080p 以上屏幕时会略软；需要更高预览清晰度可调高 `MEDIA_PROXY_MAX_LONG_EDGE`（会触发代理重新生成）。
- 代理只服务预览；任何导出/分析/下载原片路径都不应依赖代理文件。
