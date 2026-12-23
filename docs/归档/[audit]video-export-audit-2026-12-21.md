> **归档状态：历史审计（归档日期 2026-12-23）**
> 失效原因：正文基于已被替换的 `backend/app/rendering/compositor.py` 单线程 Python 逐帧合成架构（`compositor.py`、`ffmpeg_graph.py`、`blending.py` 均已删除）。当前导出为单一 FFmpeg 引擎（`backend/app/rendering/engine.py` + `ffmpeg_filters.py` + `audio_mix.py`），没有 Python 逐帧合成器与第二套引擎/回退分支；正文行号、性能数据与“双引擎”建议已失效。文末“实施记录：单引擎替换”与风险/回归清单仍可参考。
> 当前文档：`docs/architecture.md`、`docs/filter-customization.md`、`docs/asset-library-manifests.md`。

# StoryForge 视频导出只读审计报告

> 审计日期：2026-12-21  
> 代码基线：`a4a93c2`（工作区存在与本审计无关的既有未提交改动；本审计未修改任何代码，仅新增本报告文件）  
> 审计范围：`backend/app/rendering/`、`backend/app/api/routes/editing_renders.py`、`backend/app/editing/{text_layout,effect_catalog,schema}.py`、`backend/app/effect_library/`、`frontend/src/components/editor/PreviewStage.vue`、`frontend/src/composables/useTimelinePlayer.ts`、`frontend/src/utils/{filterPipeline,transitionPreview}.ts` 及相关测试。  
> 证据来源：三条并行只读审计线（导出性能、坐标缩放、替代路线）+ 主会话真实样本实测与微基准；实测运行时为项目真实后端环境 `backend/.venv/Scripts/python.exe`（Python 3.12.4、Pillow 11.3.0、numpy 2.5.5）与 FFmpeg 9.0.2 full build。  
> 结论边界：未修改代码、未新增测试、未做线上 A/B；FFmpeg filter graph 与编码器数据来自本机实测原型（覆盖样本的合成子集，不是完整功能等价实现）；WebCodecs 与 Rust 未实现原型，相关提速为基于实测下限的估算，已逐项标注。

---

## 1. 执行摘要

1. **当前导出是单线程 CPU 逐帧合成，瓶颈非常集中：滤镜 > 解码 > 文字 > 拷贝，编码不是瓶颈。** 用真实工程 `project_fd51df1f38e7` 的 0–5s（150 帧、1080×1920@30、1 条视频+2 段滤镜+1 个书法贴纸+2 条字幕轨+2 条音轨）实测：总耗时 **16.864s**（3.37× 实时），其中 `compose_frame` 占 **86.8%**；嵌套计时中 **滤镜 8.988s（53.3%）**、源解码读取 1.729s（10.2%）、文字合成 1.392s（8.3%）、flatten 1.127s（6.7%）、编码管道回压 0.631s（3.7%）、音频混音 0.212s（1.3%）。单帧滤镜微基准 **59.6ms**，其中颜色 33³ LUT 37.3ms、3×3 锐化 27.5ms。

2. **低分辨率导出没有更快，反而在文字阶段出现“分辨率越低越慢”的退化。** 同一 5s 样本以 540×960@30 导出耗时 **9.573s**（像素数只有 1/4，单位像素成本约为 1080p 的 2.3 倍）。原因是文字仍先在 1080×1920 工程画布渲染，再每帧整幅 LANCZOS 缩到 540×960：`text_frame` 占 **5.113s（53.4%）**，其中单次 1080→540 RGBA 缩放微基准 28.8ms/帧；改为按目标分辨率直接渲染并缓存静态文字层可降到 1.45ms/帧。

3. **分辨率缩放 bug 的根源是导出端混用了“工程像素坐标系”和“输出像素坐标系”，但用户猜测的“普通文字字号没缩放”在当前 HEAD 已经被修复。** 提交 `5b7ca08`（2026-12-19）让 `text_frame` 在工程分辨率合成后再缩放到输出（`compositor.py:873-926`）；当前实测 540 输出文字 bbox 为 `[116,690,425,809]`，与 1080 输出等比缩放期望 `[118,692,423,807]` 仅差 ≤2px。  
   仍然出错的是所有走 `_apply_transform` 的元素：**视频/图片 clip、位图/艺术字 overlay、art_text 的 `transform.x/y` 直接按输出像素叠加，未乘 `k = outWidth / projectWidth`**（`compositor.py:397-441`，尤其 `430-438`）。实测同一 art_text 贴纸在 1080×1920 的 alpha bbox 为 `[135,142,868,297]`；540×960 和 720×1280 导出时 bbox 均为 `null`（完全移出画面），而等比缩放期望分别是 `[68,71,434,148]` 和 `[90,95,579,198]`。此外 `fit="original"` 的位图、高斯模糊半径、wipe `softness_px`、以及仅预览生效的视频 `anchor` 也存在同类坐标系不一致；普通文字在“非工程宽高比”输出时会被整体拉伸。

4. **历史 2026-12-12 的低分辨率成片仍能看到用户描述的字幕变大/裁切现象，因为它生成于 `5b7ca08` 之前。** `renders/rnd_518cc9424400`（540×960 draft）中字幕被放大约 2× 并裁切；当前代码重跑 540×960 后字幕恢复正常，但同一成片里书法贴纸消失——这正是尚未修复的 overlay 坐标 bug。两者要分开归因，不能把旧字幕问题当成当前文字路径的问题。

5. **同素材同区间，FFmpeg filter graph 路线实测 1.156s，是当前 Python 流水线的 14.6 倍。** 拆解：纯解码到 1080×1920 yuv420p 0.217s；原生转码（x264 veryfast、6Mbps、AAC 192k）0.786s；加入颜色/锐化等效滤镜 0.949s；再加入预渲染的贴纸 PNG 淡入 + 字幕 PNG overlay 后 **1.156s**（输出 3.42MB；当前 Python 流水线同区间输出 3.05MB，二者同量级）。FFmpeg 滤镜阶段只增加约 0.163s，而 Python 滤镜阶段 8.988s，单看滤镜阶段相差约 55 倍。

6. **硬件编码不是当前的有效杠杆。** 同一 graph 下 `h264_mf`（Windows Media Foundation）为 1.156s，与 libx264 `veryfast` 完全相同，但文件 6.03MB 比 3.42MB 大约 76%；`veryfast→ultrafast` 也只从 1.156s 降到 1.018s。`h264_nvenc` 在本机报错 `-40 Function not implemented`，`h264_qsv`/`h264_amf` 报 `-22`（编码器列表存在≠可用）。当前 Python 流水线里编码写入+收尾只占 4.4%，单独换硬件编码最多省 <4%。**主要矛盾是逐帧 CPU 合成/滤镜，不是编码器。**

7. **推荐“双引擎”而不是 Rust 重写或浏览器端全量替换：**  
   - **通用路径（保真）**：在现有 Python 流水线做低风险优化——滤镜移入 FFmpeg 解码链或原生实现、文字按目标分辨率直接渲染/静态缓存、修正工程坐标换算、减少全帧拷贝；实测结构推算 1080p 5s 可从 16.86s 降到约 6–7s（2.4–2.8×），540p 从 9.57s 降到约 2.5–3s（3.2–3.8×）。  
   - **快速路径（提速）**：对可映射的静态/线性时间线子集使用 FFmpeg filter graph，能力探测失败自动回退 Python 渲染；本样本实测 14.6×，一般可映射时间线预计 5–12×。  
   - **Rust 重写**：本机 FFmpeg 原生管线已经证明解码+滤镜+叠加+编码的下限是 ~1.16s（14.6×），Rust（ffmpeg-next + wgpu）在简单样本上最多逼近这个量级，无法凭速度证明 4–6 人周 MVP / 12–20+ 人周全量重写的合理性；本机还没有 Rust/MSVC/FFmpeg dev 工具链。建议仅在多轨/4K/长片实测显示 FFmpeg graph 仍不够、且 Python 优化到顶后再评估，并优先做 PyO3 热点内核而非整套重写。  
   - **WebCodecs**：适合作为可选的“客户端草稿导出”实验，不足以承担主导出（无 MP4 muxer 依赖、音频编码/混音、浏览器差异、长片内存、失败不可恢复、预览一致性风险）。  
   - 详细对比、分阶段计划与兼容方案见第 5、6 节。

---

## 2. 现状原理

### 2.1 调用链与任务模型

- API：`POST /projects/{project_id}/editing/renders` → `start_render`（`backend/app/api/routes/editing_renders.py:36-77`），同步函数交给 FastAPI 线程池，仅做参数转发。
- 入队与校验：`RenderService.start()`（`backend/app/rendering/service.py:60-182`）校验宽高（16–8192 偶数）、fps（1–120）、码率（100–100000 kbps）、区间；`quality=draft` 且未显式指定宽高时各减半（`service.py:31-33, 97-99`）；默认码率 `default_video_bitrate_kbps` 约为 `width*height*fps*0.10/1000` 后按 500 取整并夹在 2000–40000（`service.py:24-28`）；写 `snapshot.json` 与 `status.json`，随后把任务放入单个 `queue.Queue`。
- 执行：进程内唯一 daemon 线程 `render-worker` 串行消费队列（`service.py:44, 52-54, 170-178, 184-205`）；同一时刻只跑一个导出任务。任务状态按 1% 节流原子写 `status.json`（`service.py:221-229`、`jobs.py:27-33`）。
- 渲染：`_run` 构造 `TimelineRenderer` 并调用 `renderer.render(output, ...)`（`service.py:246-262`）；成功后删除临时 `output.wav` / `output.ffmpeg.log`，回写 `completed/size_bytes`。无取消/暂停接口。
- 封面：`mode=frame` 会额外构造一个 `TimelineRenderer` 再走完整 `compose_frame`（`service.py:279-324`）；每次 `preview_cover` 也新建 renderer（`service.py:326-349`），与主渲染争 CPU。

### 2.2 单帧合成与编码数据流

`TimelineRenderer.render`（`backend/app/rendering/compositor.py:1214-1280`）的固定顺序：

1. **音频先整段同步混完**：`render_audio`（`compositor.py:957-1170`）按 30s 分块，逐块对每个相交音频 item 调 `decode_audio`（每次启动一个 FFmpeg `subprocess.run`，`media.py:157-202`）做重采样、增益/包络、转场交叉淡化，写 16-bit 立体声 WAV。视频帧循环要等混音结束才开始。
2. **编码器只启动一次**：`VideoEncoder`（`media.py:205-303`）启动单个 FFmpeg：rawvideo rgb24 stdin（`media.py:227-236`）→ `libx264 -pix_fmt yuv420p -preset veryfast`，有码率时 `-b:v/maxrate=1.15×/bufsize=2×`（`media.py:251-273`），可选第二路音频 WAV（AAC 192k）和第三路封面 JPEG（attached_pic），最后 `-movflags +faststart`（`media.py:274-297`）。**没有逐帧临时 PNG**。
3. **逐帧循环**（`compositor.py:1254-1267`）：`time_ms = start_ms + i*1000/fps` → `flatten(compose_frame(time_ms, i))` → `encoder.write(base)`（`frame.tobytes()` + 阻塞写管道，`media.py:305-320`）。每 5 帧上报进度，每 30 帧清理超过 `fps*5` 帧未用的解码器。
4. **compose_frame**（`compositor.py:1173-1195`）：新建整幅 RGBA 画布 → 按 `track.index` 排序的 video 轨逐轨 `video_track_frame` 并 `composite_layer` → `overlay_frame` → `text_frame` 并与画布 `Image.alpha_composite`。
5. **视频取帧**（`ClipFrameDecoder`，`media.py:45-155`）：每个 clip item 首次取帧时启动一个常驻 FFmpeg 子进程，参数 `-ss <首请求源时间> -an -vf fps=<导出fps>,scale=<输出W>:<输出H>:force_original_aspect_ratio=decrease:flags=bicubic,pad=...,format=rgba -f rawvideo -pix_fmt rgba -`（`media.py:74-102`）。Python 逐帧 `stdout.read(frame_size)` 后 `Image.frombytes("RGBA", ...)`（`media.py:104-117`）。它**不是整段一次性解码，也不是每帧重启 FFmpeg**；但每个活跃 clip 一个子进程，转场时 from/to 各一个；帧号不能回退（`media.py:119-135`），变速/反向读取会复用旧帧。
6. **滤镜**（`compositor.py:389-395`、`filters.py`）：`compile_filter_chain` 按 item 缓存编译结果；颜色矩阵/曲线合并成一个 33³ 的 `ImageFilter.Color3DLUT` 全局缓存（`filters.py:270-312`，缓存上限 8 条，满了整表清空）；3D LUT 走 numpy 浮点路径；空间操作在 RGB 上做 `GaussianBlur`/3×3 `Kernel`（`filters.py:239-266`）。每帧至少 `getchannel(A) + convert(RGB) + LUT + [spatial] + convert(RGBA) + putalpha`。实测样本的视频 clip 挂了 `detail_crisp`（矩阵+3×3 锐化，来自 `storage/asset_library/filters` 自定义库）和 `warm_film`（矩阵）两个滤镜，**二者合并到一次 Color3DLUT + 一次 3×3 Kernel 执行**。
7. **变换**（`_apply_transform`，`compositor.py:397-441`）：`scale` 用 `_zoom_image`（放大先中心裁剪再 bicubic 到输出画布，缩小时 bicubic 后居中贴到新画布，`compositor.py:152-181`）；`rotation` 用 bicubic `rotate(expand=True)` 再新建画布居中；`opacity<1` 走 `_scale_alpha`（`compositor.py:143-151`）；`x/y` 非 0 时再新建整幅输出画布并 `alpha_composite`，偏移直接取 `int(round(values["x"])) / int(round(values["y"]))`（`compositor.py:430-438`）。scale=1/rotation=0/opacity=1/x=y=0 时零拷贝直接返回解码帧。注意 `anchor` 未读取，缩放旋转恒以画布中心为原点。
8. **转场**（`compositor.py:454-519`）：`dissolve` → `Image.blend`；`slide` → 整幅画布+两次 `alpha_composite`；`wipe` → 每帧用 numpy 构造整幅 L 掩码 + `Image.composite`，柔边参数 `softness_px` 直接按输出像素使用（`compositor.py:487-507`）；`zoom_dissolve` → 两次 `_zoom_image` + 两次 `_scale_alpha` + `alpha_composite`。
9. **混合**（`blending.py:77-109`）：`normal` 走 `Image.alpha_composite`（整幅新分配）；其余 11 种可分离混合每帧 numpy 全帧 float32 计算。overlay 和视频轨共用。
10. **Overlay / 艺术字**（`compositor.py:638-771`）：静态图或 SVG/art_text 只栅格化一次并缓存整幅输出画布（`compositor.py:678-771`）；art_text 走 `art_text.py` 槽位/字体族重写 + `ResvgRasterizer` 子进程（`svg_raster.py:90-144`，`-w 输出宽度`，每个 overlay 一次）。几何无关键帧时缓存变换后的整幅画布，之后每帧只按 opacity 做 `_scale_alpha`（`compositor.py:773-813`）；opacity<1 会整幅拷贝。overlay 的几何变换同样走 `_apply_transform`，因此 `x/y` 也存在输出像素直加问题。
11. **文字/字幕**（`compositor.py:873-926`、`text_render.py`）：字幕就是 `subtitle` 轨上的 `TextItem`，烧录进画面。每个 text item 的排版块只构建一次（换行、字体加载、阴影模糊、描边、圆角背景，`text_render.py:226-326`）；但每帧仍重新按动画/变换 resize、rotate、alpha，并在**工程分辨率画布**（`sequence.format.width × height`）新建图层、`alpha_composite` 到工程画布（`compositor.py:900-922`）；若输出尺寸≠工程尺寸，再把整幅工程画布 `resize` 到输出（`compositor.py:923-925`）。
12. **flatten**（`compositor.py:1197-1200`）：`Image.new("RGB")` + `base.paste(canvas, mask=canvas.getchannel("A"))`，每帧一次全帧 A 通道提取和 RGB 拷贝；随后 `tobytes` 再拷贝一次进管道。

### 2.3 能力全集（导出必须保留的语义）

| 能力 | 现状实现位置 |
|---|---|
| 多轨视频/图片、按 index 叠层 | `compositor.py:1173-1195`；解码输出已 letterbox 到输出尺寸 `media.py:74-101` |
| transform（x/y/scale/rotation/opacity/anchor/keyframes） | `schema.py:271-276`、`compositor.py:397-441`；无 crop/mask 字段，裁剪由 source in/out 表达 |
| 变速（常量 speed + speed_curve） | `editing/speed.py`；`compositor.py:338` `source_ms` |
| 12 种 W3C 可分离 blend | `blending.py:10-21, 77-109` |
| 滤镜/特效/LUT | manifest 颜色矩阵/曲线/3D LUT/mix + 空间 gaussian_blur/sharpen；`filters.py`；最多同时 2 个内置/资产库滤镜可合并；表达式为白名单 AST，仅静态参数 |
| 文字样式/动画 | 字体文件/系统回退、fill、stroke、shadow+blur、圆角背景、对齐、行高、safe_area、fade/slide_up/slide_down/pop（`text_render.py:170-224, 226-390`） |
| 自定义字体 | 项目字体优先，系统/Noto/DejaVu 回退（`text_render.py:80-150`） |
| SVG/art_text | 模板 SVG 槽位替换、字体族重写、resvg CLI 栅格化（`art_text.py`、`svg_raster.py`） |
| 转场 | dissolve/slide/wipe/zoom_dissolve + audio_crossfade（`compositor.py:123, 454-519, 928-952`） |
| 音频混音 | 30s 分块、f32 解码、逐声道 np.interp 变速、增益（≤0dB）、线性 fade、dB 包络、linear/equal_power 转场；硬裁剪，无响度归一（`compositor.py:957-1170`、`audio_envelope.py`） |
| 输出 | MP4 x264 veryfast/yuv420p、码率约束、AAC 192k、+faststart、attached_pic 封面；区间 start/end；draft/standard/high |

### 2.4 历史整段导出作为基线

同一工程 `project_fd51df1f38e7`（50.367s，10 视频、4 art_text、11 音频、20 字幕）的既有渲染记录（`renders/*/status.json` 的 `created_at→updated_at`）：

| 任务 | 规格 | 输出大小 | 墙钟耗时 | 相对时长 |
|---|---|---|---|---|
| `rnd_13d7ef17fb33` | 1080×1920@24, standard 5Mbps | 28.87MB | 136.8s | 2.72× |
| `rnd_35d950d5154d` | 1080×1920@30, high 7.5Mbps | 43.12MB | 169.5s | 3.36× |
| `rnd_889e99423c1f` | 720×1280@24, standard 2Mbps | 12.33MB | 66.0s | 1.31× |
| `rnd_518cc9424400` | 540×960@30, draft 700kbps | 5.18MB | 49.0s | 0.97× |

四条均在 2026-12-12 完成，早于 `5b7ca08`（2026-12-19）；其中 540 draft 是第 4 节历史字幕放大现象的直接证据。

---

## 3. 实测数据

### 3.1 测试环境与样本

- 机器：Windows 11 22631，Intel Core i7-14700HX（20 核 28 线程），NVIDIA RTX 4060 Laptop（另有 3 个虚拟显示适配器），FFmpeg 9.0.2 full build（gyan）。
- 运行时：`backend/.venv/Scripts/python.exe` — Python 3.12.4、Pillow 11.3.0、numpy 2.5.5；图像库版本会影响 LUT/缩放的绝对耗时，因此主数据全部使用真实后端 venv。FFmpeg 9.0.2 具备 libx264、h264_nvenc/qsv/amf/mf、overlay/drawtext/ass/xfade/lut3d/colorchannelmixer/unsharp 等。
- 样本：`storage/projects/project_fd51df1f38e7`，真实工程与真实导出素材。实测区间 **0–5000ms**，输出 **1080×1920@30、6000kbps、AAC 192k**，共 **150 帧**。区间内活动内容：1 段 720×1280 HEVC 源视频放大到 1080×1920（挂 `detail_crisp` + `warm_film` 两个滤镜）、1 个国风书法 art_text 贴纸（300–4800ms，opacity 0→1 淡入 300–800ms）、2 条字幕轨各 1 条字幕（300–4800ms）、音频轨（源视频音频 + BGM）。该区间未包含转场与变速曲线。
- 计时方式：在临时目录用独立脚本对 `TimelineRenderer` 和 `ClipFrameDecoder`/`VideoEncoder` 的方法做 `perf_counter` 包裹，不改仓库代码。`compose_frame`、`video_track_frame`、`text_frame` 等为包含子项的墙钟累计，**百分比相加会超过 100%**；`encoder.write` 包含 `tobytes()` 与管道阻塞等待。微基准取 10–20 次中位数。
- 复测：FFmpeg 对照命令重复 3 次取中位数，结果波动 <0.03s。

### 3.2 当前 Python 流水线分阶段耗时（真实 venv）

**1080×1920@30，5s，150 帧，6000kbps：总耗时 16.864s，112.43ms/帧，3.37× 实时。**

| 计时项 | 累计(s) | 占 render 总耗时 | 调用次数 | 说明 |
|---|---:|---:|---:|---|
| `render_audio` | 0.212 | 1.3% | 1 | 视频循环前同步混音 + 写 WAV |
| `decode_frame_at` | 1.729 | 10.2% | 150 | 读 FFmpeg rawvideo RGBA 管道 + `Image.frombytes`（含子进程解码/缩放等待） |
| `clip_filters` | **8.988** | **53.3%** | 150 | `apply_video_filters`：两个滤镜合并后的 Color3DLUT + 3×3 锐化 + 通道转换 |
| `apply_video_transform` | 0.003 | 0.0% | 150 | 样本 x/y=0、scale=1，几乎零成本 |
| `video_track_frame`（含以上） | 10.847 | 64.3% | 150 | 解码 + 滤镜 + 变换 + 转场分支/查找 |
| `overlay_frame` | 0.418 | 2.5% | 150 | 1 个 art_text 贴纸的 alpha/合成；栅格化只发生一次（`overlay_image_get` 0.061s） |
| `text_frame` | **1.392** | **8.3%** | 150 | 2 条字幕每帧生成图层并 alpha_composite 到工程画布；`text_layer` 0.469s（270 次 = 2 条字幕 × 150 帧，排版块仅首次构建 2 次） |
| `compose_frame`（含以上） | **14.642** | **86.8%** | 150 | 含画布分配、视频底层合成、overlay、文字；单帧均值 97.61ms，中位 96.73ms，P95 106.02ms，最大 247.84ms |
| `composite_layer`（嵌套合计） | 1.424 | 8.4% | 285 | 视频底层 150 次 + overlay 135 次（normal 路径 `Image.alpha_composite`） |
| `flatten` | 1.127 | 6.7% | 150 | RGBA→RGB 粘贴（A 通道提取 + 新 RGB 图） |
| `encoder_write` | 0.631 | 3.7% | 150 | `tobytes()` + 写 rawvideo 管道（编码并发进行，此处是回压等待） |
| `encoder_close` / `init` | 0.110 / 0.027 | 0.7% / 0.2% | 1 / 1 | 收尾 flush + faststart |
| `render` 总墙钟 | **16.864** | 100% | — | 其余 ~0.12s 为循环/进度/临时文件清理 |

**540×960@30，5s，150 帧：总耗时 9.573s，63.82ms/帧，1.92× 实时。**

| 计时项 | 累计(s) | 占比 | 说明 |
|---|---:|---:|---|
| `render_audio` | 0.207 | 2.2% | 与分辨率无关 |
| `compose_frame` | 8.849 | 92.4% | 均值 58.99ms，中位 60.67ms，P95 66.92ms，最大 176.68ms |
| ├ `video_track_frame` | 3.078 | 32.2% | 其中 `decode_frame_at` 0.466s（4.9%）、`clip_filters` 2.482s（25.9%） |
| ├ `text_frame` | **5.113** | **53.4%** | 2 条字幕仍按 1080×1920 工程空间渲染，再整幅 LANCZOS 缩到 540×960 |
| ├ `overlay_frame` | 0.142 | 1.5% | 视觉上已出画，alpha 为空，实际只做了少量空合成 |
| `composite_layer`（嵌套） | 0.366 | 3.8% | 285 次 |
| `flatten` | 0.280 | 2.9% | 540 像素量 |
| `encoder_write` | 0.118 | 1.2% | 管道回压很小 |
| `encoder_close` / `init` | 0.053 / 0.031 | 0.6% / 0.3% | — |
| `render` 总墙钟 | **9.573** | 100% | 像素数仅 1080p 的 1/4，耗时却有 56.8% |

**微基准（同一帧/同一文字层，中位数）：**

| 微基准 | 耗时 | 解读 |
|---|---:|---|
| `apply_filter_chain` 完整链（2 个滤镜） | **59.6ms/帧** | 与 150 帧实测 8.988s/150=59.9ms 吻合 |
| 仅颜色（合并 Color3DLUT + 通道转换） | 37.3ms/帧 | 33³ LUT 在 1080×1920 上约 37ms，占滤镜阶段 62% |
| 仅空间（含通道转换/锐化） | 27.5ms/帧 | 3×3 `ImageFilter.Kernel` 单独在 RGB 上 21.5ms |
| `getchannel("A")` / `convert("RGB")` / `convert("RGBA")` | 0.6 / 2.1 / 2.2ms | 通道转换本身不是大头，大头是 LUT 与 Kernel |
| 旧 540 文字整帧：1080 合成 + LANCZOS 到 540 | **33.2ms/帧** | 1080 合成 6.2ms + 1080×1920 RGBA→540×960 LANCZOS 28.8ms |
| 直接 540 渲染 + 静态层缓存后合成 | **1.45ms/帧** | 比旧路径快约 23× |
| 直接 540 渲染但每帧重画文字层 | 5.77ms/帧 | 仍比旧路径快约 5.7× |
| `flatten` 1080 / `flatten+tobytes` 1080 | 7.3 / 10.7ms | `tobytes` 约 3.4ms；`encoder_write` 实测 4.2ms/帧 |

### 3.3 FFmpeg 路线与编码器对照实测（同素材、同 5s、同 1080×1920@30）

FFmpeg 原型使用同一条真实源视频、同一个由当前 Python 渲染器一次生成的 art_text PNG（带 0.3–0.8s alpha 淡入）与字幕 PNG（两条字幕合并渲染一次）、以及当前 `render_audio` 预先混好的 5s WAV；颜色/锐化用 `colorchannelmixer` + `unsharp` 近似，输出参数 `libx264 -preset veryfast -pix_fmt yuv420p -b:v 6000k -maxrate 6900k -bufsize 12000k` + AAC 192k + `+faststart`。当前 Python 流水线同规格输出为 3.05MB（3,053,709 字节），FFmpeg 原型输出 3.42MB（3,422,799 字节）。

| 实验 | 3 次耗时(s) | 中位数(s) | 输出大小 | 相对当前 Python(16.864s) |
|---|---|---:|---:|---:|
| 纯解码到 1080×1920 yuv420p（`-f null`） | 0.217 / 0.224 / 0.214 | 0.217 | — | 仅解码阶段 |
| 纯转码：scale/pad → x264 veryfast + AAC | 0.798 / 0.786 / 0.770 | **0.786** | 3.44MB | 21.5×（不含滤镜/叠加的下限） |
| 转码 + 滤镜近似（colorchannelmixer + unsharp） | 0.913 / 0.995 / 0.949 | **0.949** | 3.42MB | 17.8× |
| 滤镜 + art_text PNG 淡入 overlay + 字幕 PNG overlay | 1.156 / 1.156 / 1.158 | **1.156** | 3.42MB | **14.6×** |
| graph + ultrafast | 1.051 / 1.009 / 1.018 | 1.018 | 3.75MB | 16.6× |
| graph + superfast | 1.095 / 1.071 / 1.087 | 1.087 | 3.39MB | 15.5× |
| graph + fast | 1.490 / 1.498 / 1.500 | 1.498 | 3.52MB | 11.3× |
| graph + medium | 1.764 / 1.753 / 1.717 | 1.753 | 3.48MB | 9.6× |
| graph + `h264_mf`（硬件编码） | 1.266 / 1.156 / 1.127 | 1.156 | **6.03MB** | 14.6×（与 veryfast 同速，文件大 76%） |
| graph + `h264_nvenc` | 失败 | — | — | 错误 `-40 Function not implemented`（单独 lavfi 测试同样失败） |
| graph + `h264_qsv` / `h264_amf` | 失败 | — | — | 错误 `-22 Invalid argument`（单独 lavfi 测试同样失败） |

**解读：**

- FFmpeg 路线把“逐帧 Python 滤镜”换成 C/SIMD 原生滤镜，滤镜阶段从 8.988s 降到约 0.16s（约 55×）；把“逐帧文字/贴纸合成”换成一次栅格化 + 两次 overlay，从约 1.8s 降到约 0.21s（约 9×）。解码+编码+封装本身的固定成本约 0.79s，解码单独仅 0.22s。
- 原型覆盖的是本样本的合成子集（静态字幕、单个静态位置贴纸+淡入、可近似颜色滤镜、预混音频），**未覆盖**逐帧移动的关键帧变换、文字动画、转场、变速曲线、非 normal 混合、逐样本音频包络、封面。因此 14.6× 是该样本的“快速路径上限实测”，完整功能等价实现不会全部命中，预计一般可映射时间线 5–12×。
- 硬件编码没有跑赢 x264 veryfast；`ultrafast` 也只省 12%。当前优化重点应放在合成，而不是编码器。

---

## 4. 分辨率缩放 bug 审计

### 4.1 核心结论

预览端使用 **工程坐标 × frameScale**：`frameScale = frameWidth / sequence.format.width`（`PreviewStage.vue:496-500`），文字的 `x/y`、字号、描边、阴影、内边距全部乘 `scaleFactor`（`PreviewStage.vue:290, 318, 321, 325, 328`），贴纸 `transform.x/y` 也乘 `scaleFactor`（`PreviewStage.vue:404, 430`），视频 clip 在 `useTimelinePlayer.ts:378-388` 同样乘 `frameScale`。**预览端没有错。**

导出端分成两套坐标系：

- **正确的一套（普通文字）**：`text_frame` 在 `sequence.format.width × height` 工程分辨率绘制文字（`compositor.py:873-922`），再整幅缩放到输出（`compositor.py:923-925`）；因此字号、描边、阴影、位置、换行均按 `k` 等比缩放。
- **缺失缩放的一套（其余元素）**：`_apply_transform` 工作在用 `self.width/self.height`（输出尺寸）创建的画布上，但 `transform.x/y` 作者值/关键帧单位是**工程像素**（以画面中心为原点，`schema.py:271-276`；由 `text_layout.transform_for_position` 用工程宽高生成，`text_layout.py:48-57`），却被原样当输出像素相加（`compositor.py:430-438`）。视频 clip、位图 overlay、art_text overlay 都走它（`compositor.py:773-813`）。

即：**偏移误差 = `((1-k)·x, (1-k)·y)`，其中 `k = outWidth / projectWidth`；输出越小，元素中心越向原偏移方向多偏。** `scale`/`rotation`/`opacity` 是相对量，在等比输出下本身正确；错的是以像素为单位的量。

**为什么用户看到“文字变大”而当前代码文字又是对的：** 历史版本中文字也确实未缩放，`rnd_518cc9424400`（2026-12-12，540×960）成片里两条字幕被放大约 2× 并被画布左/右/下裁切；当前 HEAD 在 2026-12-19 的 `5b7ca08` 已改为工程空间合成后缩放。当前低分辨率导出仍会出现“贴纸消失、位置偏移、模糊/擦除变粗、original 图片变大”，只是普通文字字号这一项已经正常。若用户最近一次看到“文字变大”的成片来自旧任务或旧构建，请以当前 HEAD 重跑对比。

### 4.2 字段单位与两条路径换算

令 `projectW/H = sequence.format.width/height`，`outW/H = 导出输出宽高`，`s = frameWidth/projectW`（预览），`k = outW/projectW`，`kx = outW/projectW`、`ky = outH/projectH`。

| 元素/字段 | 单位 | 预览换算 | 导出换算 | 一致？ |
|---|---|---|---|---|
| `format.width/height`；render 请求 `width/height` | 绝对像素 | 预览框由 `frameStyle` 等比 fit（`PreviewStage.vue:476-494`） | 输出画布 `self.width/height`（`compositor.py:246-253` 附近） | 基准 |
| `ItemTransform.x/y`、x/y 关键帧 | **工程像素**，原点画面中心 | `x*s, y*s`（`PreviewStage.vue:318, 404, 430`；`useTimelinePlayer.ts:380-386`） | **直接用原值**作为输出像素（`compositor.py:430-438`） | ❌ 少乘 `k` |
| `scale` | 无单位倍率 | `scale` | `_zoom_image` 相对输出画布 | ✅ 等比一致 |
| `rotation` | 度 | `rotate(deg)` | `rotate(..., expand=True)` 居中 | ✅ 一致 |
| `opacity` | 0–1 | CSS opacity | `_scale_alpha` | ✅ 一致 |
| `anchor`（视频） | 枚举 | `transform-origin: anchor`（`useTimelinePlayer.ts:141-150, 386`） | `_apply_transform` 不读取，恒中心 | ❌ 既有不一致 |
| 文字 `font.size_px`、`stroke.width_px`、`shadow.*_px`、`background.padding_px`、`animation.distance_px` | 工程像素 | 乘 `s`（`PreviewStage.vue:303-328`） | 在工程画布按原值绘制后整体乘 `k`（`compositor.py:873-925`） | ✅ 当前一致（性能差） |
| `position.x_pct/y_pct` | 0–100 百分比，遗留 | 不参与定位（仅 `anchor`） | 迁移归一为 50 后被忽略（`text_layout.py:43-48`、`text_render.py:372-383`） | ⚠️ 遗留字段无效果 |
| `safe_area.width_pct/height_pct` | 百分比 | `max-width: width_pct%` | 仅 `width_pct` 用于换行宽度（`text_render.py:239`）；`height_pct` 未用 | ✅/⚠️ |
| `max_chars_per_line` | 字符数 | 未用 | 未用（实际按 `safe_area` 逐字符换行） | ⚠️ 存储字段未生效 |
| overlay `fit=contain/cover` | 相对输出框适配 | `object-fit` | `_fit_overlay_image` 相对输出画布（`compositor.py:652-674`） | ✅ |
| overlay `fit=original` | 原生位图像素 | `object-fit:none`，不乘 `s`，按预览 CSS 像素（`PreviewStage.vue:427`） | 原始位图像素直接贴到输出画布（`compositor.py:643-650`） | ❌ 两边都不按工程缩放，低分辨率导出相对变大 |
| art_text / SVG 栅格化基准 | 模板 SVG 宽高/viewBox | 请求 `width=工程宽度` 后用 `<img>` 铺满（`PreviewStage.vue:96-101, 404`） | resvg `-w 输出宽度`（`compositor.py:720-748`、`svg_raster.py:117-123`） | ✅ 矢量相对比例一致；`x/y` 仍受上项影响 |
| 高斯模糊 `gaussian_blur.radius` | 工程像素 | `radius * frameScale`（`filterPipeline.ts:206-217`） | 直接作为输出像素半径（`filters.py:243-245`；`compositor.py:389-395, 761-769`） | ❌ 少乘 `k` |
| 锐化 `sharpen.amount` | 无单位核系数 | 3×3 核系数 | 3×3 核系数 | ✅ 系数一致（3×3 邻域随分辨率略变，非坐标偏移） |
| wipe `softness_px` | 标称像素 | `softnessPx / 4` 作为百分数、上限 20%（`transitionPreview.ts:94-105`） | 直接按输出像素做掩码宽度（`compositor.py:487-507`） | ❌ 公式不同且未乘 `k` |
| dissolve / slide / zoom_dissolve | 百分比/倍率 | 按预览框百分比 | 按 `self.width/height` 百分比/倍率 | ✅ |
| 文字非等比输出 | — | 预览始终锁定工程比例 | `text_frame` 整体 `resize` 到输出宽高，比例不同即拉伸（`compositor.py:923-925`） | ❌ 仅当 out 宽高比≠工程比 |
| 音频字段 | — | — | 不参与几何 | — |

补充：没有发现独立 `shape`/`watermark` 类型；水印只能以 overlay 位图或 art_text 实现，因此受影响的“贴纸/水印”都归入 overlay/art_text。转场效果参数中仅 wipe 有像素量；滤镜中仅 gaussian_blur 有像素量。

### 4.3 数值复现

**解析例子（1920×1080 工程，以下 x/y 为工程像素，原点中心）：**

- `y = 324px`（即画面高度 82%）：
  - 1280×720（`k=2/3`）：当前中心 `360 + 324 = 684px`（95% 高度）；正确应为 `360 + 216 = 576px`（80%），向下多偏 `(1-2/3)*324 = 108px`。
  - 960×540（`k=1/2`）：当前 `270 + 324 = 594px`（110% 高度，中心出画）；正确 `270 + 162 = 432px`（80%），多偏 162px。
- `x = 300px`：1280 当前 `640 + 300 = 940`（73.44%），应 `640 + 200 = 840`（65.625%），多偏 100px；960 当前 `480 + 300 = 780`（81.25%），应 `480 + 150 = 630`（65.625%），多偏 150px。
- `font_size = 60` 的普通文字：1920 输出 60px；1280 输出 40px；960 输出 30px，相对高度恒 3.125%；当前代码已验证（工程 1080×1920 下字号 36 → 540 输出约 18px，字幕框整体等比）。

**真实样本当前代码实测（`project_fd51df1f38e7` 的 art_text 贴纸与两条字幕，t=1.2s）：**

| 输出 | 1080×1920 基准 bbox | 当前实际 bbox | 等比缩放期望 bbox | 结论 |
|---|---|---|---|---|
| art_text overlay @1080 | `[135,142,868,297]` | `[135,142,868,297]` | `[135,142,868,297]` | 基准 |
| art_text overlay @720 | — | **`null`** | `[90,95,579,198]` | 贴纸完全出画（`y=-768` 原样使用：贴纸矩形被推到画布上方） |
| art_text overlay @540 | — | **`null`** | `[68,71,434,148]` | 同上 |
| 两条字幕合并 @1080 | `[236,1384,846,1614]` | `[236,1384,846,1614]` | — | 基准 |
| 两条字幕合并 @720 | — | `[155,920,566,1078]` | `[157,923,564,1076]` | 误差 ≤2px（取整/LANCZOS），已修复 |
| 两条字幕合并 @540 | — | `[116,690,425,809]` | `[118,692,423,807]` | 误差 ≤2px，已修复 |

**其他换算数值例子：**

- `fit="original"` 的 400px 宽位图：1920 工程下占 20.83%；1280 导出仍 400px 占 31.25%；960 导出占 41.67%，相对放大 1.5×/2×。`contain/cover` 则始终约 20.83%。
- `gaussian_blur radius=8px`：1920 应 8px，1280 应 5.33px，960 应 4px；当前 1280/960 仍是 8px，相对模糊宽度放大 1.5×/2×。
- `wipe softness_px=16`：预览恒为 `16/4 = 4%`；导出 1920 为 `16/1920 = 0.83%`、1280 为 1.25%、960 为 1.67%，既与预览公式不一致，又随分辨率降低而变宽。

### 4.4 受影响元素与根源文件

1. **视频 clip 的位置（含 x/y 关键帧）**：`backend/app/rendering/compositor.py:397-441`（`_apply_transform`，关键行 `430-438`）；调用处 `compositor.py:422-429` 与 `586-594`。预览对照 `frontend/src/composables/useTimelinePlayer.ts:378-388`。
2. **位图/艺术字 overlay 的位置**：`compositor.py:773-813`（`_overlay_layer` 调 `_apply_transform`）；art_text 入口 `compositor.py:684-741`；预览对照 `PreviewStage.vue:388-406, 414-436`。
3. **位图 overlay `fit="original"` 的尺寸**：`compositor.py:638-650`；预览 `PreviewStage.vue:427`。
4. **视频与 overlay 的高斯模糊半径**：`backend/app/rendering/filters.py:239-245` + `compositor.py:389-395, 761-769`；预览对照 `filterPipeline.ts:206-217`。
5. **wipe 转场柔边**：`compositor.py:487-507`；预览对照 `transitionPreview.ts:94-105`。
6. **视频 `anchor` 仅预览生效**：`useTimelinePlayer.ts:141-150, 386` vs `compositor.py:397-441`。
7. **普通文字/字幕**：字号/位置路径当前正常（`compositor.py:873-926`、`text_render.py:226-390`），不作为当前缩放 bug 的根因；但它对低分辨率导出造成 53.4% 的性能开销，且非等比输出会被拉伸。历史版本（`5b7ca08` 之前）确实有字号放大问题，旧导出文件 `rnd_518cc9424400` 可复现。

> 额外发现（非分辨率问题）：实测样本的 `detail_crisp` 来自 `storage/asset_library/filters`，只有服务使用真实 `backend/.venv` 且 `get_settings().asset_library_dir` 生效时才会加载（`effect_catalog.py:53-59`、`registry.py:204-236`）。若某个部署环境未正确加载资产库目录，导出会静默跳过该滤镜，而预览/其他环境可能仍应用它，建议后续加能力缺失告警。

### 4.5 修复方向：统一到工程坐标系（推荐方案）

**推荐继续把“工程像素（以工程画面中心为原点）”作为唯一作者坐标系，不强制引入新的持久化字段。** 原因：现有工程里的 `transform.x/y`、字号、描边、阴影、padding 本来就是按工程分辨率写入的（`text_layout.transform_for_position` 用工程宽高计算；Inspector 也以工程像素显示）；预览已经统一乘 `frameScale`。只要导出端在需要像素的地方统一乘 `kx/ky`，历史工程无需迁移即可修正。归一化坐标可作为可选演进，但会引入 schema 迁移与双读复杂度。

需要改动的位置（实施阶段）：

- **后端几何比例**：`TimelineRenderer.__init__` 计算 `sx = self.width / self.sequence.format.width`、`sy = self.height / self.sequence.format.height`；`_apply_transform` 中 `x/y`（含 `evaluate_transform` 返回的关键帧值）在合成前乘 `sx/sy`；overlay 共用此函数即可一并修复。旋转/缩放中心仍按画布中心，但 `anchor` 若要支持，需要一并实现或以显式“仅中心”约束 + 前端对齐。
- **滤镜/转场像素量**：`apply_filter_chain` 增加 `pixel_scale` 参数，`gaussian_blur` 半径乘比例（`filters.py:239-245`）；overlay 路径同样传入；`transition_image` 的 wipe 掩码宽度乘 `sx`（`compositor.py:487-507`），并把前端 `transitionPreview.ts` 改为基于工程宽度：`softness_px / projectWidth * 100`（不再硬编码 `/4`）。3×3 sharpen 核保持无单位。
- **fit=original**：后端在 `_fit_overlay_image` 用 `sx/sy` 缩放原生位图；前端在 `objectFit:none` 时显式设 `width = naturalWidth * s`、`height = naturalHeight * s`，与导出统一。
- **文字改为按目标分辨率直接渲染 + 静态缓存**：在输出尺寸画布上，用缩放后的 `font.size_px、stroke.width_px、shadow.*_px、padding_px、animation.distance_px、transform.x/y` 调 `render_text_block/render_text_layer`；换行前在“工程坐标系”完成测量并保留断行（或按缩放后的宽度重新测量并对比断行一致性），避免不同分辨率断行差异；无动画/无几何关键帧的文字层按 item+输出分辨率缓存整幅 RGBA，只按 opacity 做淡入淡出；有 scale/rotation/pop/slide 动画的文字在输出分辨率直接渲染/变换，不再走“工程画布→LANCZOS”。这同时解决 540 导出 `text_frame` 占 53.4% 的退化。
- **非等比输出**：当前 API 允许任意偶数宽高；预览锁定工程比例，导出却直接拉伸文字/填充。二选一：渲染层把工程画面 letterbox 到输出矩形（所有坐标用 `sx/sy` 映射并加黑边），或在 API/UI 限制宽高比与工程一致（推荐先限制 + 报错，简单且不易产生隐蔽拉伸）。若保留非等比，需要明确“拉伸”还是“letterbox”，不能两套路径各自为政。
- **前端小修**：保持 `frameScale` 换算；修正 wipe 百分比与 `fit=original`；`fontSize` 的 `Math.max(10, ...)` 仅作为极小预览的显示保护，但在导出对照测试中需排除或取消下限，避免预览字号与大分辨率不一致；统一视频 `anchor`（后端实现或前端忽略）。

**兼容性评估：**

- **零字段迁移**：不改变 `ItemTransform.x/y`、`TextVisualStyle.font.size_px` 等字段语义，历史工程读取后由导出乘 `k`，旧项目重新导出即修复。
- **已存文件名/渲染任务不变**：`snapshot.json`、`status.json`、输出路径、API 契约、`RenderCreateRequest` 均不变；只是渲染结果几何变化（预期修复）。旧渲染任务的历史输出文件不会自动重渲。
- **若未来要引入归一化字段**：升 `schema_version`（当前 1.7），迁移时 `x_norm = x / sequence.format.width`、`y_norm = y / height`，旧字段保留双读一版，再退出；切忌在未升版本时混用两种单位。
- **兼容风险点**：文字换行取整（逐字符测量）、描边/阴影/圆角 padding 的像素取整、关键帧缓动值单位同步、`anchor` 与旋转中心、竖屏/方形用各自宽高比例、非等比输出、SVG 无 `viewBox` 时 resvg `-w` 的高度推导、以及项目字体在 Pillow/浏览器度量差异（目前预览用 CSS/浏览器字体，导出用 Pillow，断行本来就可能略有差异，改为目标分辨率后要加黄金帧容忍阈值）。

### 4.6 建议补充的回归测试

- 跨分辨率几何 bbox：对视频 clip、位图 overlay、art_text overlay 的 `x/y`（含关键帧）、`scale/rotation`，在 1920×1080 与 1280×720、960×540 输出上比较归一化 bbox，误差 ≤ 2–4px（参考现有 `backend/tests/test_editing_text_position.py:153-167` 对文字的断言方式）。
- 分辨率敏感参数：`fit=original` 位图占比、`gaussian_blur` 半径、wipe `softness_px` 在 1920/1280/960 与预览 CSS 的对应断言。
- 文字：静态字幕跨 1080/720/540 bbox 一致；有 `slide_up/pop/fade` 动画的字幕抽 3 个时间点对比；`safe_area` 换行在目标分辨率不改断行；非等比输出（若允许）验证 letterbox 或明确报错。
- 前端：`PreviewStage.vue` / `filterPipeline.ts` / `transitionPreview.ts` 对 `frameScale`、wipe 百分比、`object-fit:original` 的单元测试（目前基本空白）。
- 性能回归：在 CI 或独立 benchmark 脚本中固定 5s 真实样本，拆分记录 audio/decode/filter/overlay/text/flatten/encode，设墙钟预算，防止低分辨率文字整幅缩放这类退化回归。

---

## 5. 替代路线评估

> 提速倍数的统一参照：当前真实 venv 流水线，5s、1080×1920@30、含 1 视频+2 滤镜+1 art_text+2 字幕+2 音轨样本 = **16.864s**。除标注“实测”外，其余为基于实测分项的结构推算或估算，实施前应以第 6 节阶段 0 的固定 benchmark 复核。

### 5.1 路线①：优化现有 Python 流水线

**可行性：最高，保留全部现有语义与部署方式，不新增依赖。** 依据实测分项，优化点按收益排序：

1. **滤镜移出 Python 逐帧路径（最大单点收益，实测 8.988s / 53.3%）**：当前每帧 59.6ms，全部花在 Pillow Color3DLUT（37.3ms）与 3×3 Kernel（27.5ms）及通道往返。可选：
   - 把已编译的静态颜色矩阵/曲线/空间参数烘焙成 FFmpeg 原生滤镜（`colorchannelmixer/lut3d/curves/unsharp`）追加到 `ClipFrameDecoder` 的 `-vf` 中，让解码子进程输出已调色的 RGBA/RGB 帧；FFmpeg 对照实测滤镜阶段仅增约 0.16s/150 帧（≈1.1ms/帧），比 Python 59.9ms/帧快约 55 倍，单此一项 5s 样本从 16.86s 降到约 8.0s（**2.1×**）。需要把 manifest 表达式求值结果映射成 FFmpeg 参数，并保证预览 WebGL/SVG filter 视觉一致。
   - 若暂不改解码链，可把 LUT 应用改为 numpy/cv2 向量化或预生成按通道 LUT + 合并运算，空间锐化用 Pillow `UnsharpMask`/专用 C 实现；但这只是把 37ms+21ms 降到几毫秒量级，不如直接交给 FFmpeg。
2. **文字按目标分辨率直接渲染 + 静态层缓存（低分辨率收益最大，实测 540 下 5.113s / 53.4%）**：按 4.5 节的缩放方案，在输出尺寸画布上用缩放后的样式指标渲染；对无动画/无逐帧几何变化的字幕缓存整幅 RGBA，仅 opacity 变化时走 alpha。微基准 540 路径 33.2ms/帧 → 静态缓存 1.45ms/帧、每帧重画 5.77ms/帧。1080 下 `text_frame` 1.392s 也可降到约 0.3–0.5s；540 下从 9.57s 降到约 4.5–5.0s（**约 2×**），叠加滤镜优化后约 2.3–2.8s（**3.4–4.2×**）。
3. **减少全帧拷贝/分配**：`flatten` 1.127s（6.7%）+ `encoder_write` 0.631s + 各层 `composite_layer` 1.424s。优化如：不透明全屏视频底层直接以 RGB 输出（解码器 `format=rgb24` 用于无透明合成场景）、避免每帧 `getchannel("A")` 与整幅 RGBA→RGB 粘贴、合并 normal 合成、直接写 `memoryview`；预计再省 0.5–1.2s（约 5–8%→15%）。
4. **并行与流水**：Python 侧当前单线程逐帧；在一台 20 核 28 线程机器上，x264 自身多线程，但合成线程只吃 1 核。可把时间线切成若干段交给多个进程各自合成并编码后 concat（需要处理跨段转场/音频与精确帧边界），或用线程池流水化帧合成与有序写管道。考虑 raw RGBA 管道解码 1.73s、flatten/编码 1.7s 的固有成本，分段并行可把 1080p 进一步压到约 4–5s（**3.5–4×**），但工程复杂度、内存占用（每 worker 同时持有多个 1080p RGBA 帧）与数值一致性风险显著高于前 3 项，不作为第一批必做。
5. **编码器参数/硬件编码**：实测 `ultrafast` 比 `veryfast` 只快约 12%（graph 1.018 vs 1.156），且文件更大；`h264_mf` 同速但文件大 76%；nvenc/qsv/amf 本机不可用。当前编码回压仅占 3.7%，**不建议把硬件编码当作主要优化**；可作为可配置选项并在部署机探测后启用，注意质量/码率/颜色空间验证。

**预期提速（基于分项实测）**：1080p 5s：滤镜迁移后 ~2.1×；再加文字/拷贝优化 ~2.4–2.8×（16.86s → 6–7s）；加分段并行上限约 3.5–4×。540p 5s：文字+滤镜修复后 3.4–4.2×（9.57s → 2.3–2.8s）。  
**改动量**：集中在 `backend/app/rendering/{compositor,media,filters,text_render}.py` 与可能的配置项；前端只需配合 4.5 节 wipe/original 修正。**估算**：MVP（滤镜/文字/几何 + 埋点）约 1–1.5 人周；含拷贝重构与分段并行约 2–3 人周。  
**风险**：滤镜表达式→FFmpeg 参数映射的正确性与色差、文字断行/度量在新分辨率下变化、并行段边界与转场/变速语义、缓存失效（跨项目字体/样式变更）。  
**对预览/导出一致性**：最可控；但“把滤镜搬到 FFmpeg”“按目标分辨率重排文字”仍可能带来像素级差异，需要黄金帧回归（SSIM/PSNR 与 bbox 断言）。  
**结论**：**必做，作为通用保真路径和所有低风险修复的载体。**

### 5.2 路线②：FFmpeg filter graph 合成

**实测依据**：同一 5s 样本，graph + x264 veryfast 1.156s = **14.6×**；纯转码下限 0.786s（21.5×）；解码单独 0.217s；滤镜增量 ~0.16s；叠加两层增量 ~0.21s。**实测为“静态预渲染层 + 可近似颜色滤镜 + 预混音频”的快速路径原型，不是全功能等价。** 对可映射时间线，预期 **5–12×**；对包含大量逐帧动画文字、复杂转场/变速/混合的时间线，收益会下降甚至不如 Python 通用路径。

**可映射 / 难映射能力：**

- 直接映射：单轨/多轨视频或图片的切点与顺序拼接（trim/setpts/concat 或 overlay + enable）、缩放/裁剪/旋转（scale/crop/rotate，静态或简单线性表达式）、`contain/cover` 叠加、静态/关键帧较简单的 overlay 位置、颜色矩阵/曲线/3D LUT（把 manifest 编译结果烘焙为 `colorchannelmixer/curves/lut3d`）、`unsharp/gblur`、x264 码率参数、AAC、`+faststart`、切点硬切、简单音频音量/淡入淡出/交叉淡化（`volume/afade/acrossfade/amix`）、drawtext/ASS 的简单静态字幕。
- 需预栅格化复用现有 Python/resvg：art_text SVG（槽位替换+字体族重写）、项目字体文本样式（Pillow 排版/圆角背景/描边/阴影）可像原型一样**每 item 只渲染一次 PNG**，再用 overlay 放置；文字动画（fade/slide/pop）对静态 PNG 用 `fade/overlay 表达式` 只能做有限近似，逐字符排版/换行仍需 Pillow 预先栅格化。
- 很难无损映射：逐帧缩放/位移的文字动画（pop 缩放 + slide 像素偏移）、多段关键帧缓动（`editing/animation.py` 的 ease 曲线）、speed_curve 的 Simpson 积分时间映射、转场 handle 越界、11 种非 normal W3C 直通 alpha 混合、3D LUT 与曲线复合的逐像素舍入、`zoom_dissolve` 精确语义、音频逐样本 dB 包络/变速曲线/equal_power 手写公式/`audio_gain` 夹断、非等比输出、封面 attached_pic 细节。部分可做表达式但维护成本高且与预览漂移。

**集成方式**：新增策略模块（如 `app/rendering/ffmpeg_graph.py`）和 `render_engine` 配置；在 `RenderService._run` 里对 `document` 做能力探测与“可映射计划”编译：
- 能映射 → 一次生成过滤图；复杂文字/overlay 复用到现有 `TimelineRenderer` 做一次性层栅格化（或直接用 `render_text_layer` 输出 PNG）；音频两选一：复用 `render_audio` 生成 WAV（保证现有混音语义，5s 样本 0.21s）或简单情况用 FFmpeg `amix`；调 FFmpeg 单进程输出，沿用同一 `VideoEncoder` 参数与 `jobs` 状态/进度解析（解析 `-progress pipe` 或按帧估算进度）。
- 不能映射/FFmpeg 版本缺能力 → 自动回退现有 `TimelineRenderer`；任务状态、`snapshot.json`、输出路径、API 契约不变。
- 部署：需要 FFmpeg full build（本机满足；应在启动检查/README 固化版本与滤镜清单）；无新增 Python 依赖。Windows 下 FFmpeg 路径/字体路径/引号处理是主要集成细节。

**改动量与成本估算**：MVP（能力路由 + 静态/线性时间线 + 预渲染层 + 基础音频 + 回退 + 黄金帧测试）约 **2–3 人周**；若要覆盖全部转场/逐帧文字动画/音频包络并保持等价，约 **6–10+ 人周**，且仍难做到严格等价。  
**风险**：三套语义（预览 DOM/CSS、Python Pillow、FFmpeg filter graph）漂移；FFmpeg 版本与构建差异；颜色空间（yuv420p vs RGBA）与叠加舍入；复杂计划编译失败需可靠回退；音频预混若仍用 Python 则长片音频耗时保留（本样本占比小，30s 块/多音频项需另测）。  
**一致性**：对可映射子集，经“同一层 PNG 由现有渲染器一次生成 + 参考帧对比”可控制误差；对文字动画/转场等强近似项必须禁止快路径或接受产品级差异阈值。  
**结论**：**推荐作为快速路径先落地可映射子集，严格能力探测 + 回退，不追求第一版全功能等价。** 本样本 14.6× 是明确可复现的收益证据。

### 5.3 路线③：Rust 重构导出模块（ffmpeg-next 解码 + wgpu/GPU 合成）

**可行性**：技术上可行，但需要从零重写第 2.3 节全量语义，且当前机器没有 `rustc/cargo/cl`、仓库无 FFmpeg 开发库（`.h/.lib`）；需要安装 Rust + MSVC + FFmpeg dev 库并随应用分发，或构建 Python 扩展（PyO3）/独立 sidecar。集成方式：
- Sidecar 二进制：Python `RenderService` 生成 `snapshot.json`（已有）与渲染参数，通过子进程调用 Rust，读取 JSON 进度并写回 `status.json`/输出文件；回退容易，但跨进程协议、Windows 打包、日志/错误处理要新建。
- PyO3 扩展：Python 加载 Rust 模块，接口最紧，但需要为 Python 版本/ABI/Windows 构建轮子，CI 与本地开发成本最高。
- 不适合嵌在现有 `TimelineRenderer` 内逐帧回调（跨语言每帧调用开销与 GIL 管理抵消收益）。

**性能预期依据**：本机已实测 FFmpeg（libav 解码 + SIMD 滤镜 + overlay + x264）完整 graph 1.156s（14.6×），纯转码下限 0.786s。Rust ffmpeg-next 复用同一 libav 解码/编码库，wgpu 合成再加 GPU 上传/回读/同步；对简单样本最多接近 1.0–1.5s（约 **11–16×**），不会超过原生管线量级；对几十层 overlay/4K 场景 GPU 合成可能有额外优势，但当前样本没有证据，且文字排版/resvg/音频等仍要 CPU，GPU↔CPU 拷贝可能抵消收益。  
**开发量估算**：MVP（单视频+基础 overlay+硬切+基础滤镜/音频）约 **4–6 人周**；全功能对齐（文字排版/全部动画/转场/混合/音频包络/变速/封面/字幕/质检）约 **12–20+ 人周**，另加构建/CI/分发与持续双实现维护。  
**风险/维护成本**：高。需要重新实现 Pillow 文字度量/断行/描边/阴影/圆角背景（文本栈 cosmic-text/swash 与 Pillow 度量不同）、W3C 混合、表达式求值、resvg 集成、音频 DSP；预览是第三套实现，一致性回归成本成倍增加。  
**结论**：**当前不建议整套 Rust 重写。** 只有第 1、2 阶段落地后，若仍存在大量超出 FFmpeg graph 能力的复杂场景且实测 Python 合成是主要成本，才考虑把**滤镜/合成热点**做成 PyO3/C++/Rust 内核，而非重写整个导出模块。

### 5.4 路线④：浏览器端 WebCodecs 导出

**现状与可行性**：前端 `package.json` 无 muxer/WebCodecs 相关依赖，`frontend/src` 无 `VideoEncoder/AudioEncoder/OffscreenCanvas` 使用；预览是 DOM `<video>` + CSS transform/混合 + SVG filter + WebGL2 LUT（`PreviewStage.vue:156, 708`、`LutVideoCanvas.vue:52, 443`），并非逐像素合成管线。WebCodecs 只提供编码帧接口，**不含 MP4 muxer**（需引入 mp4-muxer 等）、不含音频混音/编码、不含文字排版/字体度量/resvg，需在 Worker 中用 Canvas2D/WebGL2 逐帧合成、WebAudio OfflineAudioContext 混音、自行封装 MP4 并上传到后端/对象存储保存。需要安全上下文与 Chromium 系浏览器；H.264/码率控制/分辨率上限依赖浏览器与 GPU；长片受内存、解码并发、后台页签节流限制；页签关闭/崩溃不可恢复。

**性能预期依据**：本机硬件编码实测 `h264_mf` 与 x264 veryfast 同速（1.156s），说明该机器上编码不是瓶颈，合成/解码才是。浏览器端若用 WebGL2/Canvas 合成 + GPU 编码，短草稿可能达到客户端实时或数倍实时（在高端桌面估算墙钟 5s 成片约 1–3s，即约 **5–15×**，但这是未验证估算），同时把 CPU 合成从服务器卸载到用户机；低端机、集显、Safari/Firefox、长片或大量文字层时可能大幅变慢甚至失败。**当前没有原型，不能给出可信实测倍数，也不建议作为主导出路径。**

**改动量与成本**：MVP（切点+基础变换+基础滤镜/文字草稿，无完整转场/音频包络）约 **3–4 人周**；全功能与现有语义完全等价代价高且受浏览器能力约束，可能长期无法等价。前端新增 muxer 依赖，后端需新增“接收客户端渲染结果”的端点/任务模型（或直接走现有上传与项目存储），并处理分片上传、失败重试、鉴权与文件校验。  
**风险**：浏览器/设备碎片化、内存与长片稳定性、音频同步与 muxer 兼容、字体加载与版权字体、无法保证输出码率/质量一致、预览 DOM 与导出 Canvas 两套合成逻辑仍可能漂移。  
**一致性**：若把预览也迁移到同一 Canvas/WebGL 管线可提升一致率，但改动远超前端导出本身；否则是第三套语义，且难以服务端回归测试。  
**结论**：**只作为可选的“快速草稿/离线客户端导出”实验**，在用户明确接受损失部分滤镜/转场/字体保真与浏览器限制后，再按阶段 3 小范围试验；不替代服务器主路径。

### 5.5 路线对比表

| 维度 | ① 优化 Python 流水线 | ② FFmpeg filter graph | ③ Rust（ffmpeg-next + wgpu） | ④ 浏览器 WebCodecs |
|---|---|---|---|---|
| 提速（相对当前 16.864s/5s） | 实测分项推算：1080p 先 2.1×→2.4–2.8×；加并行上限约 3.5–4×；540p 3.4–4.2× | **实测原型 14.6×**（同素材子集）；可映射时间线预计 5–12× | 估算 11–16×（不超过原生管线量级；wgpu 合成未验证） | 未验证；理论上高端桌面 5–15×，设备差异极大 |
| 提速依据 | 滤镜 53.3% + 文字低分辨率 53.4% + 拷贝 15% 的实测分项；FFmpeg 滤镜仅 ~1.1ms/帧 | 实测 1.156s vs 16.864s；转码下限 0.786s，解码单独 0.217s | 上限由 FFmpeg 实测 1.156s/0.786s 约束；GPU 合成收益无本机数据 | 硬件编码实测不优于 x264；客户端卸载服务器 CPU，但无原型数据 |
| 主要改动面 | `rendering/{filters,text_render,compositor,media}.py` + 配置；前端 wipe/original 小修 | 新增 graph 计划器/执行器 + 能力路由 + 回退 + 预渲染层；FFmpeg full build 检查 | 新 Rust crate/sidecar 或 PyO3；全部语义重写；构建/打包/CI/分发 | 新前端合成/编码/muxer/Worker；后端接收端点；任务模型 |
| 开发量（估算，人周） | 1–1.5（MVP） / 2–3（含并行） | 2–3（MVP） / 6–10+（全等价） | 4–6（MVP） / 12–20+（全量） | 3–4（MVP） / 高且受限 |
| 新增依赖/部署 | 无 | 要求 FFmpeg full build（本机满足；Win 打包需固化） | Rust/MSVC/FFmpeg dev libs/DLL；本机当前缺失 | 前端 muxer npm 包；浏览器能力探测 |
| 风险 | 中低：滤镜映射色差、断行/取整、并行段边界 | 中高：三套语义漂移、复杂能力不可映射、颜色/音频舍入 | 高：双实现漂移、工具链/打包、长期维护 | 高：浏览器碎片化、内存/长片、muxer/音频、失败不可恢复 |
| 预览/导出一致性影响 | 低（需黄金帧阈值与 bbox 回归） | 中（子集可做到近一致；复杂文字/转场/音频需回退） | 高（新增第二套实现） | 中高（DOM 预览与 Canvas 导出易漂移；统一预览则改动大） |
| 维护成本 | 低 | 中高 | 高 | 中高 |
| 适用定位 | **通用保真路径（默认）** | **可映射计划的快速路径** | 条件成熟后的热点内核，不做整模块重写 | 可选草稿/离线实验，不做主路径 |
| 建议 | **立即做** | **第二阶段做 MVP + 回退** | **暂缓** | **可选试验** |

### 5.6 推荐方案

采用 **“通用 Python 保真路径 + FFmpeg 快速路径”双引擎**，分三步走：

1. **先修正确性与最痛的热点（路线①前 3 项）**：统一工程坐标换算（含 overlay/video x/y、fit=original、blur、wipe、anchor，以及目标分辨率文字渲染）；把滤镜执行交给 FFmpeg 解码链或原生实现；补黄金帧/跨分辨率 bbox/性能回归。此步不改变任务模型，风险最低，且能立刻消除低分辨率退化与贴纸丢失。
2. **再上 FFmpeg 快速路径**：只对“可映射计划”启用，复用现有文字/贴图一次栅格化与音频预混；复杂计划自动回退 Python。以本样本（14.6×）与另选的两类样本（简单单轨、复杂转场/文字动画）建立基准，按 P50/P95 耗时与 SSIM/PSNR 决定启用策略。
3. **暂不投入 Rust 整模块重写，WebCodecs 仅做实验**：若后续真实语料显示复杂计划占比高、FFmpeg 快速路径命中率低且 Python 优化到顶，再针对“滤镜、混合、关键帧合成”等热点做 PyO3/Rust/GPU 内核，保留现有任务/状态/预览契约，避免全量重写。

---

## 6. 分阶段实施计划

> 以下工期为粗略估算，需在阶段 0 用团队实际人力与基准校准；所有阶段都以“不破坏既有任务/快照/API、可回退”为前提。

| 阶段 | 主要工作 | 交付物与验收 | 估算 | 预期效果（本机 5s 样本） |
|---|---|---|---|---|
| **0. 基线、埋点与几何修复** | ① 固定 3 类真实样本（简单单轨；本报告 rich 样本；含转场+变速+文字动画）与固定输出规格，落 benchmark 脚本；② 在渲染器加入可选 `render_stats.json` 分项计时（audio/decode/filter/overlay/text/flatten/encode），默认关闭或仅调试写入；③ 按 4.5 节修后端 `sx/sy` 缩放、overlay/art_text x/y、fit=original、blur、wipe，前端同步 wipe/original/anchor；④ 补跨分辨率 bbox、黄金帧与预览单测 | 基线数据归档；几何 bbox 在 1920/1280/960、横/竖屏下误差 ≤2–4px；旧工程无需迁移重导出即修复；黄金帧 SSIM/PSNR 达产品阈值；现有渲染测试全绿 | 3–5 人日 | 正确性修复；性能基线可复现 |
| **1. 通用路径热点优化（路线①）** | ① 滤镜编译结果接入 `ClipFrameDecoder` 的 FFmpeg `-vf` 链（或等价原生实现），覆盖矩阵/曲线/3D LUT/gaussian_blur/sharpen 参数映射与回退；② 文字按输出分辨率直接渲染（缩放 font/stroke/shadow/padding/animation/safe_area），静态文字层缓存，动画文字走目标分辨率变换；③ 减少 `flatten`/通道拷贝（不透明底层 RGB、避免重复全帧 alpha_composite、复用缓冲）；④ 可选配置 `render_encoder`（先保持 libx264 veryfast，硬件编码仅探测到可用时启用并做质量对比）；⑤ 进度/状态写入与路径 stat 缓存等小项 | 1080p rich 样本 ≤7s（≥2.4×），540p ≤3s（≥3.2×）；滤镜阶段不再随帧耗时 60ms；540 文字阶段 ≤0.8s；黄金帧通过；无功能回退 | 1–1.5 人周 | 1080p 16.86s → ~6–7s；540p 9.57s → ~2.5–3s；全部时间线受益 |
| **2. FFmpeg 快速路径（路线② MVP）** | ① 定义可映射能力探测：静态/简单关键帧 transform、预栅格化文字/art_text（带 opacity fade）、可烘焙滤镜、x264/AAC 参数、基础切点/转场；② 实现 `ffmpeg_graph.py`：计划编译、层 PNG 准备（复用现有 renderer 一次）、音频复用 `render_audio` 输出 WAV、调用 FFmpeg、进度解析；③ `RenderService` 引擎路由 + FFmpeg 版本/滤镜探测 + 失败自动回退；④ 用 3 类样本做 P50/P95 与 SSIM/PSNR 对照，记录命中率 | rich 样本（全部命中）端到端 ≤2s（≥8×）或达到阶段 0 目标的 8–10×；未命中样本自动回退且输出像素一致；新增快路径单测与回归；快路径命中率/耗时指标可见 | 2–3 人周 | rich 样本 14.6× 原型收敛到 ≥8–10× 工程实现；一般可映射时间线 5–12× |
| **3. 可选深化（按数据决定）** | ① 若命中率低/仍有长尾：扩展 graph 能力（xfade/关键帧表达式/更完整的音频链）或做分段并行；② WebCodecs 草稿实验（仅 Chromium、明确功能范围、客户端失败回退服务端）；③ 仅在仍有明确热点时评估 PyO3/Rust/GPU 内核，不做全量重写 | 每项独立开关与回退；有量化收益报告才进入主线；不达标则关闭/移除 | 视数据（2 人周/项起） | 视数据 |

**建议决策门（阶段 2 后）：**

- 若快路径命中率（按真实工程数/导出次数）低于约 30%，优先继续做路线①通用路径和计划编译覆盖率，不扩第三条渲染语义。
- 若快路径命中率高且质量回归通过，默认路由可对可行计划启用快路径，但保留 `render_engine=python` 一键回退。
- 任何阶段若发现像素/时间轴/音频回归，优先回退 Python 通用路径；不要为了提速牺牲正确性（尤其坐标 bug 修复必须先在阶段 0 独立完成并验收）。

---

## 7. 未验证事项、风险与审计边界

1. **FFmpeg filter graph 原型仅覆盖样本子集**：5s 区间、1 条视频、1 个静态位置 art_text + 淡入、2 条静态字幕合并 PNG、颜色/锐化近似、预混 WAV；未实测逐帧移动 overlay、逐字文字动画、转场、变速曲线、非 normal 混合、音频逐样本包络/转场、封面、多段拼接、长片（10 分钟+）与 4K。未做 PSNR/SSIM/VMAF 视觉质量对照；因此 14.6× 应理解为“快速路径上限实测”，不是完整等价实现的承诺。
2. **Rust 与 WebCodecs 没有原型**：相关提速倍数、工期、部署成本均为基于本机实测下限与代码结构的估算；Rust 工具链（rustc/cargo/cl、FFmpeg dev 库）在本机不存在，WebCodecs 未做浏览器能力探测与长片内存测试。
3. **硬件编码可用性依赖环境**：本机 `h264_nvenc` 报 `-40`、`h264_qsv`/`h264_amf` 报 `-22`，只有 `h264_mf` 可用；不代表其他部署机。硬件编码的质量、色深（`p010/yuv420`）、码率控制、B 帧/延迟需单独验收。
4. **坐标 bug 的样本方向**：实测样本工程是 1080×1920 竖屏（源视频 720×1280），但坐标换算代码对横屏/竖屏/方形是同一套 `self.width/height` 与工程像素逻辑；1920×1080 横屏的数值例子由代码公式推导，未另起 1920×1080 真实成片做端到端渲染。建议阶段 0 增加 1920×1080 横屏样本的 bbox 断言。
5. **历史渲染与当前 HEAD 的差异**：`rnd_518cc9424400` 等 2026-12-12 的旧成片生成于 `5b7ca08` 之前；本报告对历史成片只用于证明旧版字幕放大现象，当前代码行为以 2026-12-21 的实测为准。
6. **预览与导出字体渲染引擎不同**：预览使用浏览器 CSS 字体，导出使用 Pillow FreeType；即使坐标统一，断行/字形宽度仍可能存在 1–3px 级差异（实测文字 bbox 差 ≤2px 是在当前样本与字体回退路径下）。跨分辨率重新换行可能改变断行，需要阶段 0 用目标分辨率重排并做黄金帧对比，或保留工程空间断行再缩放。
7. **音频未做专项长片/多轨性能审计**：本次 5s 样本 `render_audio` 仅 0.212s（1.3%）；30s 分块 × 每音频项一个 FFmpeg 子进程的结构在 10 分钟、几十个音频项或 BGM 交叉淡化场景下占比会上升，建议在阶段 0 的 10 分钟样本中单独计时。
8. **测试与基线**：未运行仓库既有测试套件（只读审计），未修改任何代码；工作区原有的未提交修改未被触碰。本报告新增的基准脚本/帧图仅保存在系统临时目录 `%TEMP%/sf-audit`，未进入仓库。
9. **其他已观察但超出本次主问题的风险**：`ClipFrameDecoder.frame_at` 对 `target < current_index` 钳制并复用旧帧（`media.py:119-135`），变速曲线/反向读取或转场 handle 提前取帧可能输出错帧，建议后续专项审计；`_COLOR_LUT_CACHE` 满 8 条整表清空（`filters.py:309-310`）在多 clip 多参数时可能抖动；`overlay_cache`/`overlay_geometry_cache` 每 overlay 最多驻留两张全分辨率 RGBA（长片多贴纸内存需关注）；进度每 1% 原子写 `status.json` 属可接受小开销。

---

## 附录 A：复现实验配置

**A.1 Python 分项计时样本（临时脚本，不修改仓库）：**

- 工程：`storage/projects/project_fd51df1f38e7/editing/project.json` 通过 `EditingDocument.model_validate` 载入；使用 `LocalStorageService(root=storage/projects)` 与 `SimpleNamespace` 配置（`ffmpeg_bin="ffmpeg"`、`resolved_resvg_bin="backend/bin/resvg.exe"`）。
- 解释器：`backend/.venv/Scripts/python.exe`（确保加载 `storage/asset_library/filters` 自定义滤镜）。
- 输出：`TimelineRenderer(doc, ..., width=1080, height=1920, fps=30).render(out, progress, video_bitrate_kbps=6000, start_ms=0, end_ms=5000)`，另跑 `width=540,height=960`。
- 计时包裹点：`ClipFrameDecoder.frame_at`、`TimelineRenderer.video_track_frame/apply_video_filters/apply_video_transform/overlay_frame/_overlay_image/_overlay_layer/text_frame/compose_frame/flatten/render_audio`、`blending.composite_layer`、`filters.apply_filter_chain`、`text_render.render_text_block/render_text_layer`、`VideoEncoder.__init__/write/close`；`perf_counter` 累计墙钟，输出 JSON。
- 微基准：取同一解码帧 RGBA 1080×1920，对完整滤镜链、仅颜色、仅空间、`convert/getchannel`、`flatten`、`tobytes` 各跑 10–20 次取中位数；文字取 t=1200ms 的两条活动字幕层，比较“1080 合成+LANCZOS 到 540”与“按 0.5 缩放样式直接 540 渲染/缓存合成”。

**A.2 FFmpeg 快速路径原型命令（核心部分，实际以参数列表传给 `subprocess.run` 避免 Windows 引号问题）：**

```text
ffmpeg -y -v error -ss 0 -t 5 -i <source.mp4>
  -loop 1 -framerate 30 -t 5 -i overlay_1080.png
  -loop 1 -framerate 30 -t 5 -i text_1080.png
  -i audio_5s.wav
  -filter_complex "
    [0:v]fps=30,scale=1080:1920:force_original_aspect_ratio=decrease:flags=bicubic,
          pad=1080:1920:(ow-iw)/2:(oh-ih)/2:color=black,format=yuv420p,
          colorchannelmixer=rr=1.06:rg=0.02:gr=0.01:gg=1.01:bg=0.01:bb=0.94,
          unsharp=3:3:0.7:3:3:0[v0];
    [1:v]format=rgba,fade=t=in:st=0.3:d=0.5:alpha=1[ov];
    [v0][ov]overlay=x=135:y=142:enable='between(t,0.3,4.8)'[v1];
    [2:v]format=rgba[txt];
    [v1][txt]overlay=x=236:y=1384:enable='between(t,0.3,4.8)'[v2]"
  -map "[v2]" -map 3:a:0 -t 5
  -c:v libx264 -preset veryfast -pix_fmt yuv420p
  -b:v 6000k -maxrate 6900k -bufsize 12000k
  -c:a aac -b:a 192k -movflags +faststart <out.mp4>
```

说明：`overlay_1080.png` / `text_1080.png` 是从当前渲染器 `overlay_frame` / `text_frame` 输出中按 alpha bbox 裁出的紧致图层；overlay 位置 `x=135,y=142` 是原始 bbox 再应用当前 `transform(-162,-768)` 的结果（1080 基准下正确位置）；`text_1080.png` 取 300–4800ms 内两个字幕轨的合并渲染。实际引擎中该图层每 item 只生成一次，且坐标修复后按输出比例换算。验证时需将 `h264_nvenc/qsv/amf` 的可选探测与失败回退纳入部署检查。

**A.3 关键文件索引（按阅读顺序）：**

- `backend/app/rendering/service.py` — 任务队列、参数校验、封面、任务状态
- `backend/app/rendering/compositor.py` — 主循环（`1214`）、`compose_frame`（`1173`）、文字（`873`）、变换（`397`）、overlay（`773`）、转场（`454`）、音频（`957`）、flatten（`1197`）
- `backend/app/rendering/media.py` — `ClipFrameDecoder`（`45`）、`decode_audio`（`157`）、`VideoEncoder`（`205`）
- `backend/app/rendering/filters.py` — 滤镜编译/Color3DLUT/空间滤镜（`117`、`239`、`270`、`315`）
- `backend/app/rendering/text_render.py` — 文字排版与动画（`226`、`329`）
- `backend/app/rendering/svg_raster.py`、`art_text.py` — resvg 与艺术字模板
- `backend/app/editing/schema.py` — `ItemTransform`（`271`）、文字样式（`373` 起）、`SequenceFormat`（`630`）
- `frontend/src/components/editor/PreviewStage.vue` — `frameScale` 与文字/overlay 换算（`290`、`318`、`404`、`430`、`496`）
- `frontend/src/utils/filterPipeline.ts`、`transitionPreview.ts` — 模糊半径与 wipe 百分比
- `frontend/src/composables/useTimelinePlayer.ts` — 视频 transform 与 anchor

## 实施记录：单引擎替换（2026-12-22）

按产品决策，本报告原先的“双引擎 + Python 回退”方案调整为**只保留 FFmpeg 单引擎**：

- 新增 `backend/app/rendering/engine.py`：统一负责时间线规划、转场、几何关键帧、速度曲线、叠加/文字动画、混合模式、编码与封面封装，不再有回退分支。
- 新增 `backend/app/rendering/layers.py`：仅做静态素材准备（文字块、SVG/art_text、位图 fit、静态变换与滤镜预烘焙）。
- 新增 `backend/app/rendering/audio_mix.py`：从旧合成器拆出的采样级音频混音，由单引擎并行调用。
- 删除 `compositor.py`、`ffmpeg_graph.py`、`blending.py`，以及 `media.py` 中的逐帧解码/编码器、`filters.py` 中的 Python 滤镜应用、`text_render.py` 中的逐帧文字层。
- 删除 `render_engine` / `render_ffmpeg_filters_enabled` 配置与回退状态字段；导出、封面帧预览、剪后字幕原声混音全部走新引擎。
- 真实工程对照：逐帧对比旧合成器，多数场景 MAE 约 0.3–6（转场/软切约 1–2.5）；无回退路径。
- 验证：`backend/tests` 全量 **546 passed, 1 skipped**；前端 **227 passed**，`npm run type-check` 通过；基准脚本已改为单引擎 `storyforge.render_benchmark/3`。

（报告完）

