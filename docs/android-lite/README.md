# StoryForge Android Lite

轻量安卓版；从 `main` 的 `f19ef22` 以独立 worktree 切出 `android-lite` 分支，PC 版代码与行为不变。

已确认的约束：

- 自包含 APK：本地数据、本地轻量分析、云端模型 API；无服务器算力依赖。
- 不用 Chaquopy、CED、OpenCV、FFmpegKit；导出使用 Media3 Transformer/MediaCodec。
- 导出 720p 主档，`minSdk 29`，只打 `arm64-v8a`；内置 1 首自制免版权 BGM。
- 分阶段推进：每阶段汇报后再进入下一阶段。
- P1 重点验证本地服务在杀进程、切后台、端口变化后的恢复。
- P4 正式验收前，先在真机用合成样例验证 Media3 `CompositionPlayer` 兼容性。

## 当前状态

- P0 已完成（见 `docs/android-lite/phase0-report.md`）。
- P1 已实现；修复版已在真机完成首启/页面/项目上传/Range/切后台/杀进程端口变化/Keystore 回归（见 `docs/android-lite/phase1-report.md`）；剩余长时切后台、`am kill`、旋转与相册选图确认待按 `docs/android-lite/phase1-acceptance.md` 执行。
- P2 已实现，并通过本机自动化校验与真机核心验收（Android 14 无线调试 + 模拟云端：全链路分析、检索、复用、图片、索引失败重试、前台服务/切后台、强停中断对账与重试；见 `docs/android-lite/phase2-report.md` 第 6 节）。剩余补测项（真实 Key 云端、5 分钟后台、`am kill`、旋转、一键分析/start-all UI、Android 15+ mediaProcessing 路径）见 `docs/android-lite/phase2-acceptance.md`。
- P3 已实现，并通过本机自动化校验与 Android 16 真机核心验收（模拟云端：故事板+字幕粗剪、保留/丢弃草稿、精确镜头表、指令删除片段、PC Pydantic 校验、强杀中断对账；见 `docs/android-lite/phase3-report.md` 第 7 节）。剩余补测项（真实 Key 导演/剪辑云端、取消按钮、长时后台、Android 14 回归）见 `docs/android-lite/phase3-acceptance.md`。
- P4 已实现，并通过本机自动化校验与 Android 16 真机验收（模拟云端：CompositionPlayer 合成样例自检、原生预览、720p 导出与 ffprobe/抽帧校验、取消、强杀中断对账、前台服务、降级网页预览、R8 最终包全链路复测；见 `docs/android-lite/phase4-report.md` 第 6 节）。剩余补测项见 `docs/android-lite/phase4-acceptance.md`。
- P5 已实现，并通过本机自动化校验与 Android 16 真机验收（模拟云端：编辑内核与 40 步撤销重做、草稿自动保存、TextureView 原生预览 scrub/播放跟随、缩略图与波形缓存、内置 BGM+音量/静音+倍速、裁剪/分割/排序/删除/字幕编辑、杀进程恢复、导出草稿快照与预览/导出对拍、PC Pydantic 校验、Agent 运行锁定；见 `docs/android-lite/phase5-report.md` 第 6 节）。剩余补测项见 `docs/android-lite/phase5-acceptance.md`。
- P5 真机体验修复已完成并复测（2026-12-28）：时间线播放改为 rAF 外推 60fps 连续滚动（滚动更新 6.4→60 次/秒、最大间隔 216→16.8ms，预览保持 15fps 不掉帧）；全部底部面板改为 Teleport 全视口可滚动 bottom sheet（固定头部/关闭、内容区滚动、键盘适配）；裁剪把手改为拖哪边哪边动、另一边钉住（主轨左缩磁吸补齐、左扩仅填空隙、音频/文字不涟漪）；追加修复左把手裁剪后的字幕同步重叠（系统字幕重排+按固定用户字幕/彼此冲突裁剪，跨切点字幕不再丢失，不改校验器），新增 8 个回归单测（合计 38/38）；见 `docs/android-lite/phase5-experience-fixes.md` 第 9 节。PC 剪辑能力盘点与分阶段移植路线图见 `docs/android-lite/pc-editing-roadmap.md`。
- P6（滤镜与调色 v1）已实现并通过本机自动化校验与 Android 16 真机验收（2026-12-28，设备 11ada726）：6 个颜色滤镜（基础调色/黑白/冷色调/暖调胶片/鲜明/暖调 LUT）+ 面板/开关/滑杆/移除/多滤镜叠加 + 预览与导出共用 Media3 渲染；全量单测 48/48 通过、含滤镜文档经 PC Pydantic 校验；真机完成 A/B/C/D 全部清单并修复了滤镜片段切换时字幕 Overlay 位图被回收导致的 `VIDEO_FRAME_PROCESSING_FAILED`（`render/SubtitleOverlay.kt`）；三组滤镜导出/预览与 PC 参考对拍平均绝对差 1.1–1.6/255、无系统性 linear/sRGB 偏色；见 `docs/android-lite/phase6-report.md` 第 5 节与 `docs/android-lite/phase6-acceptance.md`。
- P7（文字/字幕样式 v1）已实现并通过本机自动化校验与 Android 16 真机验收（2026-12-28，设备 11ada726）：字号/字重、填充、描边、阴影、圆角背景、对齐/锚点、行高、安全区宽度与按安全区宽度自动换行 + 3 个内置模板（经典字幕/黑底字幕/金色标题）+ 应用/取消；全量单测 **55/55** 通过、`vue-tsc` 通过、PC Pydantic 校验通过；真机完成面板/模板/手调/校验拒绝/锁定/杀进程恢复/预览与导出对拍（4 个样式时间点，预览 vs 导出 mean_abs 2.2–2.5，导出 vs PC 参考背景框/换行/锚点/颜色结构一致）；验收中修复了 `update_text` 未转发 `text_style` 的问题；见 `docs/android-lite/phase7-report.md` 第 5 节与 `docs/android-lite/phase7-acceptance.md`。
- P8（变速曲线）已实现并通过本机自动化校验与 Android 16 真机验收（2026-12-28，设备 11ada726）：4 预设（匀速/慢入快出/快入慢出/慢-快-慢）+ 2–8 点自定义曲线（位置/速度/缓动/增删点）+ 整体倍速 + 草稿时长即时更新 + 预览保留；曲线校验/积分时长/切分/字幕映射对齐 PC，Media3 自定义 `SpeedProvider` 驱动视频与音频；全量单测 **64/64**、`vue-tsc` 通过、PC Pydantic 校验通过；真机完成面板/预设/自定义/校验拒绝/扩展字段/撤销重做/匀速共存/锁定/杀进程恢复/预览与导出对拍（导出帧 vs PC 期望源帧 mean_abs 1.15–1.56，错误偏移 9–17；音频包络 corr 0.9967–0.9994、固定延迟约 20–25ms 无漂移）；见 `docs/android-lite/phase8-report.md` 第 5 节与 `docs/android-lite/phase8-acceptance.md`。
- P9（音频增强）已实现并通过本机自动化校验与 Android 16 真机验收（2026-12-28，设备 11ada726）：淡入/淡出、2–64 点音量包络（4 种缓动）、按对白闪避（字幕区间一键生成，默认 -12 dB/200/400 ms、最多 15 段）、`audio_gain`（UI -60..0 dB，后端兼容 -60..12、导出按 PC 截到 0 dB）；PC 音频控制切片/校验/时间增益公式对齐，Media3 自定义 `AudioProcessor` 接入预览/导出；全量单测 **74/74**、`vue-tsc` 通过、PC Pydantic 校验通过；真机完成面板/点表/闪避/校验拒绝/未知字段/撤销重做/分割裁剪/视频面板限制/锁定/杀进程恢复/预览与导出对拍（预览 vs 导出 mean_abs 1.588；导出音频 vs PC 期望包络 corr 0.9959、最佳延迟 10 ms）；验收中修复常数自定义包络扩展字段丢失、分割/复制 effect id 重复两处问题；见 `docs/android-lite/phase9-report.md` 第 5 节与 `docs/android-lite/phase9-acceptance.md`。
- P10（贴纸/图片叠加与混合模式 v1）已实现并通过本机自动化校验与 Android 16 真机验收（2026-12-28，设备 11ada726）：overlay 轨 O1 静态图片贴纸、fit（完整放入/填满裁切/原始大小）、静态变换（x/y/缩放/旋转/透明度）、时长/左右裁剪、选择/复制/删除/撤销重做/锁定/杀进程恢复、4 种常用混合（normal/multiply/screen/overlay，自定义 GLSL；其余 PC 枚举回退 normal 并 warning）；全量单测 **78/78**、`vue-tsc` 通过、PC Pydantic 校验通过、干净构建 APK `0.10.0-p10` / versionCode 12；真机完成探针/面板/校验拒绝/未知字段/预览与导出对拍（4 混合×3 fit overlay 区 mean_abs 1.38–2.14、全图 1.37–1.99、p95≤5.26，预览 vs 导出 1.154；验收中发现并修复 cover fit 未先裁切导致贴纸偏大的问题）；GIF/视频叠加/art_text、叠加层 effects、变换关键帧与多 overlay 轨未在本期范围，详见 `docs/android-lite/phase10-report.md` 第 6 节与 `docs/android-lite/phase10-acceptance.md`。
- P11（变换关键帧）已实现并通过本机自动化校验与 Android 16 真机验收（2026-12-28，设备 11ada726）：clip/文字/贴纸 5 个变换属性（x/y/scale/rotation/opacity）、4 种三次缓动、每属性 ≤200 帧/严格递增/≤时长/值域校验与规范化/分割切点帧、静态变换与关键帧共存；工作台「变换」面板（滑杆/数值/菱形加删/缓动/时间条拖动/时间与数值编辑/重置/应用取消）、时间线「关键帧」徽标；Media3 自定义 GL clip 变换（宽高比校正旋转、opacity 预乘）、图片叠加 fit 纹理+逐帧 uniform、文字逐帧 Canvas 变换（静态缓存保留），预览/导出共用 CompositionBuilder；原生预览单指拖动与双指手势桥接（双指多点触控待补测）；全量单测 **84/84**、`vue-tsc` 通过、4 个真机草稿经 PC Pydantic 校验通过、干净构建 APK `0.11.0-p11` / versionCode 13（53,839,385 B，SHA-256 `eea29e10cb4d39b19f7bf454ef42b081d46a1c2c9b7f6eebceef2930a6008378`）；真机完成片段/叠加/文字关键帧导出与 PC 参考对拍（片段 mean_abs 0.058–3.426、叠加 1.995–4.100、文字质心误差 1.0–1.5px/面积随 scale²/角度随旋转、P10 静态回归 3.218）、综合项目预览 vs 导出 6.292、面板/拖动/手势/22 类 422/未知字段/锁定/杀进程恢复；验收中修复 GL 旋转宽高比斜切、片段 opacity 未乘 RGB、关键帧拖动 inset 偏移；视频片段单独对拍、文字像素级对拍、原生双指手势与帧内未知扩展保留待补测，详见 `docs/android-lite/phase11-report.md` 第 6 节与 `docs/android-lite/phase11-acceptance.md`。

- P12（转场 v1，A 方案）已实现并通过本机自动化校验与 Android 16 真机验收（2026-12-29，设备 11ada726）：`sequences[].transitions[]` 完整数据结构（id/track_id/from_item_id/to_item_id/type/duration_ms/alignment/params.curve/created_at，未知字段保留）与完整校验/清理（同轨相邻、唯一对、时长不超两端片段、对齐、目录时长、params 枚举/未知参数、经 split 右移 from、裁剪夹紧/删除）；视频 `cross_dissolve`（100–5000ms、linear/ease_in_out）与音频 `audio_crossfade`（50–10000ms、linear/equal_power）；预览保持硬切（`renderTransitions=false`，不生成副视频序列），导出侧主 V1 连续序列出画 GL 渐隐（straight alpha）+ 副视频序列入画窗口、音轨逐片段独立序列叠加转场增益；工作台「转场」面板支持前后切点添加/改时长/曲线/删除与时间线徽标；全量单测 **91/91**、`vue-tsc` 通过、PC Pydantic 校验最终草稿 `ok:true`、干净构建 APK `0.12.0-p12` / versionCode 14（53,906,745 B，SHA-256 `36db4ccabefa1449eb3ea5000d938ae333af0c3dad60deba868e5b2d3097ed0b`）；真机完成 UI 加/改/删转场、16 类非法 422、预览 READY 硬切、导出 `rnd_c36266b6648b`（warnings=[]）：视频叠化 RGB mean_abs 0.00–2.89（ease_in_out）、音频 equal_power 440/880Hz 增益曲线跟随 sqrt 曲线（窗口外 0.989–1.002，核心偏差 ≤0.067）；限制：预览叠化、slide/wipe/zoom_dissolve、压缩音频裁剪相位一致性、转场与关键帧/变速组合待补测，详见 `docs/android-lite/phase12-report.md` 第 6 节与 `docs/android-lite/phase12-acceptance.md`。
- P14（导出增强与封面）已实现并通过本机自动化校验与 Android 16 真机验收（2026-12-29，设备 11ada726）：PC 兼容导出请求（`quality=standard/high`、可选 `video_bitrate_kbps/width/height/fps`、`start_ms/end_ms`、`cover{mode:frame,time_ms|image,cover_id}`）与任务字段持久化；标准默认 3000 kbps（720p30）/高质量 ×1.25/显式码率覆盖（AAC 192 kbps，Media3 `DefaultEncoderFactory`）；`ExportRangeSupport` 对首个序列做区间切片（clip/变速曲线/关键帧/淡入淡出与包络/文字/叠加/转场过滤，未知字段保留）；封面抽帧（`MediaMetadataRetriever`）与图片标准化/中心裁切 JPEG q92（项目 `covers/`、上传与项目图片素材接口、独立 `cover.jpg` 结果，不写 MP4 attached_pic）；导出历史列表可回看/分享/保存到相册（FileProvider + `ACTION_SEND` 系统分享面板、MediaStore `Movies/StoryForge`）/删除（运行中 409）；导出面板新增画质/码率、整条/区间与播放头快捷、首帧/当前播放头/素材图（含相册选择器上传）、历史与封面缩略图；全量单测 **116/116** 通过、`vue-tsc`（含 `tsconfig.android.json`）通过、真机测试工程文档经 PC Pydantic 校验 `ok:true`、干净构建 APK `0.14.0-p14` / versionCode 15（53,994,325 B，SHA-256 `950d948f056033597999db84150e79683d6f61c0da610cdf4c2faac5203691b2`）；真机完成 24/24 API 校验（422/404/409/204 与文件清理）、标准/高质量/显式 6000k 导出对拍（整条、区间 2000–4000、帧/素材图封面、图案视频视频码率 3.60M→5.00M bps）、UI 组合导出与历史回看/分享/保存/删除、相册封面选择上传；验收中修复当前播放头封面标签未选中时固定 00:00；限制：fps 未强制重采样、自定义分辨率成功导出、区间复杂效果组合、封面写入 MP4 流与超大图/HEIC、旧任务 JSON 兼容与孤儿封面对拍待补测，详见 `docs/android-lite/phase14-report.md` 第 6 节与 `docs/android-lite/phase14-acceptance.md`。
- P15（基础编辑长尾）已实现并通过本机自动化校验与 Android 16 真机验收（2026-12-29，设备 11ada726）：复制/粘贴到播放头/复制到后/复制到末尾（保留未知字段、fresh effect id、重叠/锁定/类型校验）、时间线标记增删改与刻度尺/列表跳转（跳转同步原生预览 seek）、轨道静音/独奏/隐藏/锁定与新建轨道（徽标/暗显/独奏提示；`CompositionBuilder` 应用轨道状态并支持多音频轨混音，隐藏/静音/独奏生效；多视频轨叠层合成留 P19 并对非首可见视频轨移动/复制/粘贴返回 422）、跨轨移动（音频/文字/贴图）、精确时间输入（起始时间/视频源入/出点/文字贴图时长；未知素材时长不再阻断精确裁剪）、波纹删除范围（本轨/全部轨）、撤销重做兼容、投影补 `markers`/规范化 `track.state`、PC 校验；验收中修复隐藏轨快速失败触发前台服务崩溃、标记跳转不同步预览、未知素材时长裁剪失败、多视频轨移动静默不可见四处问题；全量单测 **135/135**（新增 19：`LongTailEditingTest` 7 + `TrackStateSupportTest` 12）、`vue-tsc`（安卓+主站）通过、PC Pydantic 校验真机草稿 `ok:true`、最终 APK 69/69 API 校验（31 类非法 422 文档不变 + 38 项有效/撤销/锁定/波纹/跨轨）、干净构建 APK `0.15.0-p15` / versionCode 16（54,035,933 B，SHA-256 `12d942a007382a511d479fd90a04ecaa79d120a62374261fb67d01778dc354ee`）；真机完成标记/轨道状态/复制粘贴/精确裁剪/波纹范围/跨轨新建音频轨/撤销重做/进程恢复 UI 流程、双音频轨静音/独奏 RMS -19.96→-26.00 dB、隐藏字幕导出帧差 7959 像素、最终 APK UI 导出 `rnd_2ca444fb42b7` 与预览对拍 mean_abs 1.657（P3→sRGB，p95 2.25，>30 差异像素 0）；限制：多视频轨叠层合成 P19、联动组/波纹 linked 未做、独奏仅音频轨生效、标记不渲染、未知素材时长裁剪上限不校验、图片源入出点 UI 与其他机型/竖屏未单独验证，详见 `docs/android-lite/phase15-report.md` 第 5 节与 `docs/android-lite/phase15-acceptance.md`。
- P16（录音/TTS）已实现并通过本机自动化校验与 Android 16 真机验收（2026-12-29，设备 11ada726）：原生 `AudioRecord` 麦克风录音（48000Hz/16-bit 单声道 WAV、开始/停止、试听、命名、重录/清理、`RecordingService` microphone 前台服务支持后台录音；`RECORD_AUDIO` 运行时权限与拒绝/永久拒绝降级提示、去设置/重新授权/降级使用配音与已有音频）、TTS 配音（复用云端 `tts` 用途 MiMo `mimo-v2.5-tts`、9 音色 + 可选风格、2000 字上限、422/503/502 错误映射、设置页 TTS 连接测试）；录音/TTS 落为项目 `assets/audio/*.wav` 资产并写入标准 audio clip（不扩展 1.7 契约），`add_audio` 自动避开占用音频轨、冲突时新建 A2/A3 音频轨并支持撤销重做，音频资产时长在无分析运行时保留；全量单测 **156/156**（新增 21：`AudioStudioSupportTest` 15 + `WorkbenchEditingTest` 6）、`vue-tsc`（安卓+主站）通过、PC Pydantic 校验最终真机草稿 `ok:true`、干净构建 APK `0.16.0-p16` / versionCode 17（54,140,617 B，SHA-256 `b102ba8e296aa0f6279ca0747788833620b8712625fa7a6e5e2d5262773f7214`，`verify_apk.py ok:true`）；真机完成 29 项接口/校验（27 通过，空 WAV 按严格格式返回 415，超 100MB 413 仅单测覆盖）、权限弹窗/拒绝/永久拒绝降级、真实录音/后台 2s 持续录音/试听/保存落 A2、配音 UI 9 音色生成、选中文字预填落文字起点、TTS 未配置「去设置」跳转、导出 `rnd_e5dda8bee2c8`（warnings=[]，AAC 44100Hz + H.264 720p 6s）与导出音频 440Hz 配音分量 0.2996/0.2995、预览/导出帧对拍（设备截屏存在全局显示色彩变换，8 色 LUT 补偿后 1000/3000ms mean_abs 6.199/7.137）；限制：真实 MiMo Key 云端、来电/麦克风抢占打断、10 分钟/100MB 自动停止、重录/取消/杀进程清理、超 100MB 413 真机、去设置实际跳转、Agent 锁 409、录音轨逐样本隔离对拍与其他机型/竖屏待补测；按确认不含系统 TTS 兜底，详见 `docs/android-lite/phase16-report.md` 第 5 节与 `docs/android-lite/phase16-acceptance.md`。
- P17（版本/检查点）已实现并通过本机自动化校验与 Android 16 真机验收（2026-12-29，设备 11ada726）：PC 兼容 `editing/snapshots/index.json` + `versions/ver_*.json` + `checkpoints/ckp_*.json` 不可变快照（规范化 JSON + sha256 校验、未知字段保留、索引独立 revision、损坏索引备份、7 天/每 session 20 个检查点裁剪、检查点原子写与索引写失败孤儿清理）；命名版本/检查点创建、列表、恢复、删除与「当前草稿/正式时间线」快照来源切换（条目记录 source/source_draft_id）；恢复安全——恢复前强制自动保存当前状态为检查点（失败中止恢复）、面板内二次确认卡片（恢复/删除均展示名称/来源/时间/revision 与后果说明）、快照路径/哈希/文档校验、原子替换、清空目标撤销重做历史、正式恢复备份 `revisions/rev_<n>.json`、修订号单调递增且保留当前 meta 与 director 绑定、AI 运行锁校验；`editing/changes.jsonl` 最近变更摘要（手动 op/撤销重做/草稿保留丢弃/恢复，10MB×5 轮转）；工作台「版本」面板（来源切换/创建版本/创建检查点/列表/过期与「恢复前自动」徽标/二次确认/最近变更/恢复后刷新投影与预览重建）；全量单测 **182/182**（新增 26：`VersionSupportTest`）、`vue-tsc`（安卓+主站）通过、PC `EditingDocument`/`SnapshotIndex` 校验真机正式文档 revision 6 与快照均 `ok:true`、干净构建 APK `0.17.0-p17` / versionCode 18（54,226,629 B，SHA-256 `7d55ae7e2f0940a3bec8410f07bb5ac8cb98f1a993e4b141010c923870b607ad`，`verify_apk.py ok:true`）；真机完成接口错误矩阵（422/404/409/快照篡改 422）、草稿/正式恢复与自动检查点回滚、正式备份 `rev_3.json`、删除确认/取消、变更流 1–16、杀进程重启持久化（端口 44049→38217 后数据保留）、恢复后导出对拍（A3 vs A4 1s mean_abs 0.5032、2s 全 0；A3 vs 含文字 B2 1s >30 差异像素 6450、2s 0；预览 READY 1000ms 与导出帧 8 色 LUT 补偿后 mean_abs 4.711/p95 10.0）；限制：AI 锁/导出锁真机触发、检查点过期/20 上限/索引损坏与磁盘满真机、多帧预览对拍、其他机型/竖屏、变更流不含 AI 逐工具修改与版本创建删除（与 PC 一致）待补测，详见 `docs/android-lite/phase17-report.md` 第 5 节与 `docs/android-lite/phase17-acceptance.md`。
- P18（字体/艺术字/素材库，含在线素材库）已实现并通过本机自动化校验与 Android 16 真机验收（2026-12-29，设备 11ada726）：随包离线素材库（14 项：贴纸 6/艺术字 3/Long Cang TTF 子集/1 BGM/3 SFX，约 3.10 MB）；在线素材库按 PC 上游契约（`/index`、`/assets/{id}/content`、`/asset-types`，Bearer/Host/TLS 选项）接入，默认现有线上地址 `https://8.156.41.171:8443/storyforge/api/v1`，设置页可填地址/Key（Keystore 加密、脱敏）、Host/TLS、测试连接/清除 Key/填入默认，APK 不含 Key；ETag 索引缓存（304 用缓存）、索引/网络失败降级随包离线库并明确提示；检索/分类/分页全部客户端本地完成，服务端仅索引+内容流（支持 Range 206）；导入落项目 `assets/fonts` 与 `assets/library/{image,art_text,bgm,sfx}` 并登记字体/素材/library/art_text 元数据，重复导入 `already_imported`，失败清理无半成品；在线字体 WOFF2 在 WebView 内用随包 wawoff2 转 TTF 上传，本机 TTF/OTF 上传；文字样式系统/项目字体选择并写入 `font.asset_id`，Canvas `Typeface.createFromFile` 渲染；离线/在线艺术字模板导入、叠加槽位编辑（≤80 字，预览/导出 Canvas 轻量 SVG 子集渲染，以输出宽度居中）；贴纸/BGM/音效导入与落轨；全量单测 **199/199**（新增 17：`ArtTextSupportTest` 5/`FontSupportTest` 3/`LibrarySupportTest` 6/`LibraryEditingTest` 3）、两套 `vue-tsc` 通过、PC Pydantic 校验真机草稿与正式文档 `ok:true`、干净构建 APK `0.18.0-p18` / versionCode 19（56,932,318 B / 54.29 MiB，SHA-256 `637da0996f82f4a788ee5384a64ef57f996a6127d263cb6684c7b5d64c4d5104`，`verify_apk.py ok:true`）；真机完成在线索引 144 项（571ms/ETag 二次命中）、本地搜索、在线内容 Range 代理、在线字体转换/离线字体导入与文字应用、在线艺术字导入槽位改字、在线 BGM 导入落音频轨、不可达降级离线与离线贴纸导入、非法字体 422/缺失素材 404/在线不可达 502 无半成品、设置页测试连接 115ms、强停重启持久化（端口 45969→42573，草稿/3 字体/4 素材/5 条目/设置/ETag 缓存/预览 READY）、导出 `rnd_9a55c1708249`（warnings=[]，1,573,606 B，1280×720 15fps 90 帧 6.000s + AAC 44.1k 单声道）与预览对拍（1.0s mean_abs 34.572/corr 0.8414，4.0s mean_abs 33.402/corr 0.8578，拼图核对艺术字改字/项目字体/贴纸一致，设备显示色彩变换未 LUT 补偿）；限制：在线艺术字仅 SVG 子集（不支持 path/滤镜/mask/描边等）、在线 filters/transitions 不在范围、当前线上无 overlays/sfx、WOFF 不支持、本机字体选择器 UI/分页与设置保存按钮未逐点、无 PC 参考帧与音频波形对拍、仅横屏设备验证；测试工程 `project_413a26883529` 已删除，测试 Key 已清除，`main` 未动，详见 `docs/android-lite/phase18-report.md` 第 5 节与 `docs/android-lite/phase18-acceptance.md`。
- P19（分镜/多轨高级）已实现并通过本机自动化校验与 Android 16 真机验收（2026-12-29，设备 11ada726）：手动故事板（beats/shots 创建/编辑/校验问题与警告/批准/绑定/落地对账，复用 `storyboards[]` 与 P3 产出）；轨道管理（新建视频/音频/字幕/叠加空轨、删除空轨/锁定与非空拒绝/不能删最后一条同类轨（叠加轨除外）/同类型 index 重排）；联动组（`linked_groups[]` av 组、UI 创建联动音频/解除/重建、分割/裁剪/变速/移动/删除/波纹 linked/复制清理联动/锁定拒绝、音频轨允许视频素材片段、导出抑制联动视频内嵌原声由音频轨输出）；**多视频轨叠层合成经真机探针确认 `CompositionPlayer` 多视频序列预览冻结（默认工厂报 `SingleInputVideoGraph.registerInput`；`MultipleInputVideoGraph.Factory` 首帧后全部 seek/播放不出帧，导出侧多序列/透明空档正常），按确认挂账、预览有解再接，视频水平跨轨移动等入口保持 422/前端限制不开放**；全量单测 **209/209**（新增 10：`StoryboardSupportTest` 4/`LinkedGroupEditingTest` 4/`TrackManagementTest` 2）、两套 `vue-tsc` 通过、PC Pydantic 校验最终真机草稿（storyboards 2/items 2）与正式文档 `ok:true`、干净构建 APK `0.19.0-p19` / versionCode 20（57,103,154 B / 54.46 MiB，SHA-256 `db17e9864084b79a39df112723bfa6d149d067fd61af1b786704b97795faa34`，`verify_apk.py ok:true`）；真机完成故事板 UI 全流程、轨道新建/删除、联动创建/解除/重建与 24 项非法 API 422、联动语义 API 分割/裁剪/变速/移动/删除/锁定、基线/最终 UI 导出对拍（`rnd_89d8c5629f1d`/ `rnd_9b37bffc0713`，RMS 均 -21.129 dB、差 0.000 dB 确认无重音）、预览 READY/seek 与截屏抽帧对比（mean_abs 19.333、>30 像素 0%，设备色彩变换未补偿）、强停重启持久化（端口 34997→44987）；限制：镜头 `shot_id` 绑定/多候选 UI/重排、故事板 AI/导出锁真机、部分轨道管理 UI、联动 UI 分割裁剪点击与组合效果、其他机型/竖屏、探针三层/反向结构及多视频轨生产实现均待补测/挂账，探针证据在忽略目录 `android/dist/p19-probe/`，已删除测试工程，`main` 未动，详见 `docs/android-lite/phase19-report.md` 第 6 节与 `docs/android-lite/phase19-acceptance.md`。
- P20（进入空间 · 第一期空间壳）已实现并通过本机自动化校验与 Android 16 真机验收（2026-12-30，设备 11ada726）：故事墙顶栏「进入空间」原生模式选择（头显横屏双眼 / 手持单屏 / 空间校准）；移植 AlbumPro 渲染/姿态/校准/布局核心到 `com.storyforge.lite.space`（30 个源文件，单测 110 项），新增无横滚手持姿态跟踪（`HandheldLookTracker`/`HandheldLookMath`，12 帧预热+限幅，静止零漂移）与 `Rx*Ry` 俯仰顺序；素材墙直接读现有 `projects/media_files`（项目列表顺序 + 项目内上传顺序，只保留 image/video，过滤 audio/art_text；每页 12 项，默认最新页，翻页牌+「第 X / Y 页·共 N 项素材」，封面复用 `MediaCacheManager` 缩略图缓存，缺失显示「图片/视频」占位卡）；注视 1.3s / 手持中心准星点按打开中央大屏（图片高清放大、视频自动播放），同项目其他素材错峰飞入环绕轨道（支持跨页 peers），环绕切换中央对象（旧英雄回轨道重排），返回沿原路径飞回；全空间唯一 Media3 ExoPlayer + SurfaceTexture OES→FBO 纹理，墙/轨道始终封面，播放/暂停与返回素材墙按钮牌，图片播放键暗显；四面墙回正牌（手持回正 Toast，头显回正牌/音量键长按），退出改为注视/点按身后工作室门（无退出牌）；`StudioEnvironment` 重写为 512/面程序化工作室 cubemap（门/门框/把手/门垫/开关/相框、窗框/窗棂/窗帘/蓝天绿意、书桌/抽屉柜/台灯/书本/杯子、窗边绿植、地毯、两张海报、挂钟、木地板拼缝、踢脚线/顶角线、串灯/浮尘 + 窗口/台灯/阳光呼吸光，无外部模型与美术素材；首次生成 1.57s，缓存命中 0ms）；校准沿用 AlbumPro 5 参数范围与 SharedPreferences 持久化（默认 63mm/+0/+0/75°/100%，改值/重开/恢复默认真机通过）；空素材显示「还没有素材」；杀进程重启后项目/空间/缓存/校准恢复；验收中修复 Android 16 预测性返回未拦截、手持横滚/竖屏视野、转身俯仰反转、校准页取值/显示、误触点按阈值、环境首次生成 11.6s 等问题；全量单测 **319/319**（42 类；新增 110）、两套 `vue-tsc` 通过、干净构建 APK `0.20.0-p20` / versionCode 21（57,372,083 B / 54.71 MiB，SHA-256 `565d771a73f2990d005685ed93e3bc0aef46ecf0d654184961d2a69be572f96d`，`verify_apk.py ok:true`）；2026-12-30 试用修复：中央大屏上限放大至 1.42×1.26m、展台距离 1.55m，墙面卡片显示上限 1.60×1.20m，三条环绕轨道统一只铺 50°..310° 避让右侧分析牌预留区，按钮牌下移至 v=-1.02m，命中区域与渲染共用同一常量；视频切换改为每会话全新 ExoPlayer + 新 OES/SurfaceTexture/Surface 完整会话生命周期（先释放旧播放器再释放旧 Surface/SurfaceTexture，经 GL 队列删除旧 OES 纹理，旧回调丢弃）并修复 `hasMedia`/暂停恢复；真机 15 步图片/视频交替切换（4 图 + 11 视频）再返回墙面重开共 13 次视频播放/12 个不同视频全部成功、无 error 且帧率 60fps，暂停/恢复时间码与画面运动确认，横屏 16:9 中央大屏约 832×468px vs 墙卡约 542×305px、临时 9:16 竖屏中央约 421×749px vs 墙竖卡约 181×322px，测试数据已清理并恢复原始数据库；限制：头显佩戴头部转动注视/门退出/回正牌与音量键回正在桌面固定设备上未实机演练（逻辑由 11 项 `GazeControllerTest` 覆盖、手持复用同一动作链路）、手持物理转手机待人工补测（传感器与数学单测通过）、校准对头显画面未做 A/B 对拍、视频声音/循环/打断未测、大量素材与环境动态未量化、仅 Android 16 单机型验证；测试项目与临时校准偏好已清理并恢复原始数据库，`main` 未动，详见 `docs/android-lite/phase20-report.md` 第 6 节与 `docs/android-lite/phase20-acceptance.md`。

## P0 命令

契约快照需要带后端依赖的 Python（P0 在构建机上使用 `main/backend/.venv` 的 Python）：

```powershell
cd E:\Project\claude\Storyforge\Storyforge-android-lite
& 'E:\Project\claude\Storyforge\main\backend\.venv\Scripts\python.exe' scripts/android/export_contracts.py --check
cd frontend
npm ci
npm run build:android
cd ..\android
.\gradlew.bat :app:assembleDebug --no-daemon --console=plain
```

一键构建、复制 APK 并校验：

```powershell
powershell -ExecutionPolicy Bypass -File scripts/android/build_android.ps1 -Python 'E:\Project\claude\Storyforge\main\backend\.venv\Scripts\python.exe'
```

产物：`android/dist/StoryForge-Android-Lite-debug.apk`（debug 签名）。

## 契约快照（从 PC 源生成，不是手抄）

- `android/contracts/sqlite-schema.json` / `sqlite-schema.sql`：对 PC `backend/app/db/init_db.py` 在临时 SQLite 上真实建库后导出的表、列、外键、索引与 DDL。
- `android/contracts/editing-document.schema.json`：PC `EditingDocument`（schema 1.7）的 Pydantic JSON Schema。
- `android/contracts/agent-contract.json`：PC 提示词、决策协议、response format、导演/剪辑各阶段工具 schema 的快照（prompt max_steps=10）。
- 构建时由 Gradle `syncContractAssets` 同步进 APK `assets/contracts/`；`export_contracts.py --check` 在 PC 源变化时报错。

## P2 本地分析与检索（已实现）

- 本地：MediaExtractor/MediaMetadataRetriever/MediaCodec 探测、音频解码为 16k mono WAV、1fps 灰度帧差场景切分与变化信号、抽帧（JPEG 证据帧 + 960px/q77 模型副本）、Silero VAD ONNX Runtime Android（与 PC 同模型，`assets/models/silero_vad.onnx`）。
- 云端：chat/vision、MiMo ASR（`input_audio`，data URI/raw_base64）、DashScope 原生或 OpenAI 协议 1024 维 embedding；请求/重试/错误形状对齐 PC `model_gateway`。
- 产物与入库：PC 兼容 `analysis_detail.json` schema 2.0（indent=2）、`search_index.json` schema 1.0（≤8192 字节预算裁剪）、`analysis_documents`/`analysis_chunks`（7 类块、JSON Pointer ref、1024 维 float32 小端 BLOB）、`embedding_cache`；检索为项目内激活块 float32 点积 + 去重 + 模态配额。
- 调度：`AnalysisManager` 进程级串行队列 + `AnalysisForegroundService`（mediaProcessing 通知）+ 跨项目复用 + 重建索引；进程重启由 `JobReconciler` 标记中断（`PROCESS_INTERRUPTED`）。
- 前端：`/projects/:projectId/analysis`（状态轮询、进度、摘要/场景/详情、语义检索）；项目页入口；项目列表/故事墙显示 `project.analysis` 摘要。
- 验收辅助：`scripts/android/mock_cloud.py`（仅 Python 标准库，监听 8089；配合 `adb reverse tcp:8089 tcp:8089` 可在不配置真实 Key 时完成真机全链路；环境变量 `SF_MOCK_DELAY=<秒>` 可给每个请求加延迟，用于前台服务/中断测试）；本机测试素材在 `android/dist/p2-test/`（忽略目录）。
- P2 最终 APK：`android/dist/StoryForge-Android-Lite-debug.apk`，67,689,383 bytes / 64.55 MiB，SHA-256 `527addd7620567c301af7921537477e2dc406d69927810eefa1b799fad333f4a`，versionName `0.2.0-p2.1` / versionCode 4（修复「开始分析后闪退」：前台服务直接调用平台 `startForeground(id, notification, type)`，绕开 androidx.core 1.15 掩码把 `mediaProcessing` 清成 `none` 的问题，并在首选类型被拒时回退 `dataSync`；Android 14 与 Android 16 真机均已验证）。
- 限制（无 CED/SED、轻量场景切分、串行任务、不持久化 ASR/摘要缓存等）见 `phase2-report.md` 第 7 节。

## P3 AI 导演/剪辑 Agent + 时间线（已实现）

- 时间线：PC 兼容 `EditingDocument` schema 1.7 子集存于 `projects/<id>/editing/project.json`（草稿在 `editing/drafts/`，保留时旧版快照到 `editing/revisions/rev_<n>.json`）；`WorkingTimeline` 支持 add_track / add_item(clip,text) / update_item / delete_item(lift,ripple) / move_item_to_track / add_text / apply_shots_list / generateSubtitles（按分析台词映射）并带范围/重叠/类型校验；删除/修剪视频片段时同步系统字幕。
- Agent 精简循环：直接读取 APK 内 `assets/contracts/agent-contract.json` 的 PC 提示词/决策协议/工具 Schema；导演循环（读工具 + emit_storyboard / emit_shots_list / emit_instruction / ask_user）→ 剪辑 `first_cut` / `instruction` 循环（execute_operations / add_text / add_track / report_stage）；`shot_list` 走确定性铺片；会话/回合/事件/产物复用 `director_*` 五表；单 worker 串行 + 前台服务复用 + 取消 + 中断对账与孤儿草稿清理。
- 本地 API：`/api/projects/{pid}/editing/project?draft_id=`、`/agent/sessions`、`/agent/sessions/{sid}[/messages]`、`/agent/turns/{tid}[/events|/cancel]`、`/agent/artifacts/{aid}`、`/agent/drafts/{did}/keep|discard`；`/api/health` 增加 `editing_enabled/agent_enabled`。
- 前端：`/projects/:projectId/editor` 剪辑工作台（时间线草稿/正式视图、故事板 beats 落地、比例条+字幕刻度、轨道条目列表、草稿保留/丢弃、AI 对话 + 快捷提示 + 执行过程 + 取消）。
- 验收辅助：`scripts/android/mock_cloud.py` 支持 `mock-director` / `mock-editor` 脚本化决策；`scripts/android/validate_editing_document.py` 用 PC Pydantic 模型校验 `project.json`。
- P3 最终 APK：`android/dist/StoryForge-Android-Lite-debug.apk`，68,073,241 bytes / 64.92 MiB，SHA-256 `57081a1f7d645f3505968d290ccc9a8997b10495e702b600430b78d1ccf1b5f2`，versionName `0.3.0-p3` / versionCode 5（修复分析详情 `dimensions.speech/visual` 嵌套读取导致字幕为空；真机 Android 16 + 模拟云端已验证）。
- 限制（不跑 turn_planner、剪辑仅 first_cut/instruction、字幕来自分析台词映射、ask 作为普通回复、单活跃草稿、无撤销入口等）见 `phase3-report.md` 第 8 节。
## P4 预览 + 720p 导出（已实现）

- 合成与预览：`CompositionBuilder` 把正式 `EditingDocument` 的 V1 视频/图片片段（裁切/图片时长/空隙/缺失跳过与 warning）、subtitle/overlay 文字（`SubtitleBitmapOverlay` + `OverlayEffect`）与循环 BGM 音频序列投影为 Media3 `Composition`，经 `Presentation` 统一缩放；`PreviewActivity` 用 `CompositionPlayer` + `SurfaceView` 原生预览，并支持随包合成样例自检（结果写 `files/storyforge/p4check_result.json`，日志 `StoryForgePreview: compat_check ok/failed`）。
- 720p 导出：`RenderManager` 用 `Transformer`（H.264 + AAC，按 orientation 选 720×1280 / 720×720 / 1280×720）在独立 `HandlerThread` 串行执行，复用 `AnalysisForegroundService` 租约（holder `render`）；任务落盘 `projects/<id>/renders/jobs/rnd_<12hex>.json`，输出 `renders/export_<rid>.mp4`；支持取消（删除部分输出）与启动时中断对账（`failed / PROCESS_INTERRUPTED`）。
- 本地 API：`POST/GET /api/projects/{pid}/renders`、`GET /renders/{rid}`、`POST /renders/{rid}/cancel`、`GET /renders/{rid}/file`（Range）、`GET /api/mobile/p4check`、`GET /api/mobile/bgm/file`；`/api/health` 增加 `render_enabled/preview_enabled`；`MainActivity` 注入 `SFNative.openPreview/openSelfCheck` 原生桥。
- 前端：剪辑工作台的「预览与导出（720p）」与「P4 播放兼容性自检」卡片（BGM 开关、原生预览、网页降级预览、导出/取消、进度/产物/编码器信息、成片 `<video>`、最近自检结果）；降级网页预览按 V1 顺序播放视频片段并叠加 BGM 与字幕。
- 随包素材：`assets/bgm/builtin_bgm.ogg`（自制免版权，44.1kHz 单声道 Vorbis，12.000 秒，37,520 B）；`assets/p4check/sample.mp4`（3.000 秒 640×360 H.264/AAC，180,656 B）与 `sample.png`（33,510 B）。
- 体积优化：debug 构建启用 R8（minify + shrinkResources）+ `proguard-rules.pro`（JS 桥、ONNX Runtime/native 方法保留，Ktor 可选依赖 dontwarn），移除未使用的 `media3-ui`，BGM 由 WAV 改 OGG、样例视频由 20 秒缩为 3 秒；APK 由 67.24 MiB 降至 50.88 MiB（dex 8 → 1）。
- P4 最终 APK：`android/dist/StoryForge-Android-Lite-debug.apk`，53,353,061 bytes / 50.88 MiB，SHA-256 `d5e5ef7d68b4ed14e1420da71d35d45d76775f20fa3b1bf5453ee9d17834a606`，versionName `0.4.0-p4` / versionCode 6（真机 Android 16 + 模拟云端全链路验证；R8 最终包复测原生桥/自检/分析/Agent/预览/导出/降级预览）。
- 限制（输出规格/字样子集/无相册分享/任务历史不清理/降级预览静音/仅 Android 16 模拟云端验证等）见 `phase4-report.md` 第 8 节。


## P5 可编辑剪辑工作台（已实现）

- 复用链路：继续以 P3 `EditingDocument 1.7` / `WorkingTimeline` / 草稿与 Agent 为唯一文档模型，P4 `CompositionBuilder` / `RenderManager` 为唯一合成与导出链路，不另造数据模型。
- 编辑内核：`TimelineEditor` 新增 `splitItem`（源点按倍速换算、继承未知字段/beat/provenance、系统字幕同步）、`trimClip`（左右源入出点 + ripple + 字幕同步）、`setSpeed`（0.25–4.0×，ripple + 字幕/音频包络重算）、`setAudio`（item 级扩展 `audio:{volume,muted}`；audio 轨同步原生 `audio_envelope` 两点 `gain_db=20log10(volume)`，静音 -60dB）、`duplicateItem`、`reorderMainTrack`（从 0 重排 + 系统字幕重映射/消重叠）；`updateItem` 修复 ripple 扩展误报并保留 `source` 未知键。所有操作 `validate()` 后原子保存草稿。
- 撤销/重做：`EditHistory` 纯函数栈（默认 40 步），快照持久化到 `editing/drafts/<drf>.history.json`；Agent 写入或 keep/discard 清理历史。
- 工作台服务：`EditingWorkbenchService` 项目级串行，`GET /api/projects/{pid}/workbench?draft_id=` 返回投影 + 方向/锁定/撤销态/活跃草稿/内置 BGM 资产；`POST /api/projects/{pid}/editing/ops` 支持 split / trim / speed / audio / delete / duplicate / reorder / update_text / add_text / add_media / add_music / undo / redo；首次手动操作自动建草稿并登记 session；Agent 回合活跃时 409 `EDITING_LOCKED_AGENT_RUNNING`；内置 BGM 物化为 `assets/bgm/builtin_bgm.ogg`（`kind=generated`、`media_id=null`），`syncDocument` 保留非上传资产。
- 预览控制器：`WorkbenchPreviewController`（探针演进为正式版）用单 `CompositionPlayer` + `TextureView` 叠加（SurfaceView 在 WebView 上显示黑块，故改用 TextureView + `setVideoSurface(Surface, Size)`），支持 attach/updateRect/detach/play/pause/seek/scrubbing/rebuild，草稿优先正式兜底，重建保留播放态并上报错误。
- 预览/导出对拍与修复：`CompositionBuilder` 新增 A1 音频轨序列（gap/静音、音量 `GainProcessor`、静音用 gap、音频倍速）、V1 视频 `ConstantSpeedProvider` 与音量/静音/removeAudio；主视频与音频序列补齐到共同总时长（尾部黑帧/静音），修复 BGM 长于视频时预览冻结末帧/导出视频流提前结束的不一致。`POST /renders` 支持 `draft_id`，`RenderManager` 在锁内快照并校验草稿/正式文档，任务持久化 `draftId`；旧 `bgm` 开关保留兼容（有音频轨时忽略并 warning）。
- 缩略图/波形缓存：`MediaCacheManager` 缩略图 500ms 桶 + 高度 160–240 JPEG q80 存 `cache/thumbs/<key>/<height>_<bucketMs>.jpg`；波形 MediaExtractor/MediaCodec 流式解码固定 4000 桶 JSON 存 `cache/waveforms/<key>.json`，按请求 points 聚合；per-key 锁 + 全局 Semaphore(2) + 原子写 + `trimDiskCache(256MB)`；API `GET /api/projects/{pid}/assets/{assetId}/thumbnail|waveform`、`GET /api/projects/{pid}/media/{mediaId}/thumbnail`；前端 `WaveformCanvas.vue` 按源区间画峰值并做 24 资产 LRU。
- 工作台 UI：`frontend/android/views/AndroidEditorView.vue` 重写为剪映式竖屏工作台（原生预览半屏 + 居中固定播放头 + V1 缩略图/文字/音频波形轨 + 标尺 + 双指缩放/± + 滚动 scrub + 自动滚动跟随 + 把手裁剪+吸附 + 长按排序 + 上下文工具栏 + 字幕/变速/音量/添加素材/添加音乐/导出/AI 对话面板 + Agent 锁定横幅），面板打开暂停并 detach 原生预览；路由参数变化 `watch(projectId)` 复用；导出期间锁定编辑。
- 兼容性取舍：视频片段音量写 item 级扩展 `audio:{volume,muted}`，PC Pydantic `extra=allow` 会保留但忽略该字段；audio 轨片段额外同步原生 `audio_envelope`；fade 字段保留但暂未渲染。以上已写入 `phase5-report.md`。
- 测试与校验：`WorkbenchEditingTest` 9 例 + `MediaCachePureTest` 4 例，合计 `:app:testDebugUnitTest` 30/30 通过；`vue-tsc --noEmit -p frontend/tsconfig.android.json` 通过；导出项目 `project.json` 经 PC `validate_editing_document.py` 校验 `ok:true, schema_version:1.7`。
- P5 最终 APK：`android/dist/StoryForge-Android-Lite-debug.apk`，53,542,737 bytes / 51.06 MiB，SHA-256 `b7b176bd0f1aab0e7c469dfdcf0bae7f45c4dafccd4249280e714cf6408b17b2`，versionName `0.5.0-p5` / versionCode 7（真机 Xiaomi 23117RK66C / Android 16 + 模拟云端全链路验证；测试项目、配置与桥接已清理，用户项目 `project_ac040235aa4d` 未动）。
- 限制（视频片段音量 PC 忽略、fade 未渲染、仅内置 BGM+已有音频资产、缩略图/波形缓存 256MB 上限、未做物理手势/横屏/长工程压力/真实 Key 全链路验证等）见 `phase5-report.md` 第 7 节，补测清单见 `phase5-acceptance.md`。

## P5 真机体验修复与 PC 能力盘点（2026-12-28）

- **播放时间线**：根因是原生位置缓存 150ms + JS 100ms 轮询导致的阶梯式 `scrollLeft` 跳变（非 Vue 重渲染/预览解码问题）。原生改为 80ms 采样并暴露 `positionAgeMs`；前端用 rAF 按锚点外推连续滚动，Vue 响应式仅 10Hz 更新。修复前后实测（同一真机测试工程 4.5s 播放窗口）：时间线滚动更新 6.4→**60.0 次/秒**，平均步长 7.74→**0.893px**，最大更新间隔 216.2→**16.8ms**；JS rAF 均 60.1fps；长任务 1 次/64ms→0；`gfxinfo` Janky 0.55%→0.20%；原生预览 15.0fps 不变（源 15fps）；播放中缩略图/波形请求 0；暂停位置差 38ms（<1 帧）。详见 `docs/android-lite/phase5-experience-fixes.md`。
- **底部面板**：改为 `Teleport to body` 的全视口遮罩 + flex 列 bottom sheet（最大 82% / 680px），固定头部/关闭按钮/下拉把手，`.wb-sheet-body` 独立滚动（`overscroll-behavior:contain`），AI 输入区固定底部；监听 `visualViewport` 适配键盘（实测 875→567，输入区始终在键盘上方）；支持关闭按钮、遮罩点击、下拉 >72px 关闭。7 个面板全部真机冒烟通过。
- **裁剪把手**：前端拖动预览改为「拖哪边哪边动、另一边钉住」；后端 `trimClip` 改为自定义实现：主轨左缩磁吸（片段回到原起点+后续整体左移、系统字幕同步）、主轨左扩仅允许进入空隙、非主轨（音频/文字）移动起点/入点不涟漪、右把手左端固定 ripple；图片按时间线时长处理。新接口字段 `edge`/`duration_ms`（向后兼容）。新增 8 个单测（`WorkbenchEditingTest` 17 例，合计 38/38）；真机验证了左把手预览/提交/边界夹紧、音频裁剪、真实触摸右把手与真实触摸面板滚动/键盘；草稿经 PC Pydantic 校验 `ok:true, schema_version:1.7`。
- **追加修复（左把手裁剪后「条目内时间重叠」）**：根因为左裁剪磁吸重映射系统字幕后，跨切点字幕被误删、平移字幕与固定用户字幕/其他字幕相撞；`TimelineEditor` 改为统一 `transformSystemSubtitles`（只移动系统字幕、跨切点裁剪到边界、按固定字幕与已保留系统字幕裁剪冲突），未放宽校验。新增 5 个回归用例（主轨无重叠、字幕同步无重叠、总时长、左扩空隙、倍速取整、右裁剪用户字幕冲突）；真机复测左把手右拖缩短（B 6000–11500、S4 裁成 8904–11500、用户字幕 6152–8904 不变）、左把手左拖扩长（空隙内 B 5500–11500、字幕不变）、右把手缩短（B 5500–11000、S4 8904–11000）均无报错且预览 READY；草稿经 PC Pydantic 校验通过。
- **P5 修复版 APK（历史，含字幕同步修复）**：53,561,109 bytes / 51.08 MiB，SHA-256 `50a415abe40b2071f5d3fb1bbcfc1309f8dc4dd18ef856ac148d7fc0d18f17dc`，versionName `0.5.0-p5` / versionCode 7。

## P10 贴纸/图片叠加（真机验收通过）

- 新增 `editing/OverlaySupport.kt`：OverlayItem 校验（fit/blend_mode/asset/art_text/transform 范围，保留未知字段）、投影/合并、PC 12 种混合公式与 alpha-aware 合成、fitPlacement 尺寸。
- 编辑链路：`TimelineEditor.addOverlay` 自动建 O1 轨（仅图片、拒绝 `.gif`）；`updateItem/trimClip/moveItemToTrack` 支持 overlay；`EditingWorkbenchService` 新增 `add_overlay/update_overlay` op 与 `overlay_catalog`；`EditingSupport` 校验/投影补 overlay 与 `counts.overlay_items`。
- 渲染：新增 `render/ImageOverlayEffect.kt`——Canvas 两阶段预渲染（先 fit 到画框位图并按帧裁切，再 zoom/rotate/opacity/translate）与自定义 Media3 `GlEffect`/`BaseGlShaderProgram`/`GlProgram` GLSL，`normal/multiply/screen/overlay` 按 PC alpha 公式混合；`CompositionBuilder` 在 `Presentation` 后、文字 `OverlayEffect` 前接入，跳过 art_text/视频/GIF/缺文件/坏图并 warning；预览与导出共用。
- 前端：工作台「贴纸」面板（图片列表过滤 GIF，点选添加 3000ms 到 O1）、O1 贴纸条目（缩略图/fit/混合徽标）、选中「编辑贴纸/复制/删除/取消选择」与贴纸面板（fit 3/混合 4/起点时长/5 变换滑杆/应用取消/锁定）、左右裁剪走 `update_overlay`；版本 `0.10.0-p10` / versionCode 12。
- 验收数据：探针（multiply+contain+旋转缩放透明度）预览/导出通过且 overlay 区 mean_abs 1.329；正式 4 混合×3 fit 导出 overlay 区 1.381–2.136、全图 1.374–1.990、p95≤5.262、bias -0.945..-1.147；`difference` 回退 normal 带 warning；预览 vs 导出 1.154/p95 3.0；16 类非法输入 422、未知 transform 字段保留、导出锁定、杀进程恢复、PC Pydantic `ok:true`。最终 APK：`android/dist/StoryForge-Android-Lite-debug.apk`，53,799,089 bytes / 51.31 MiB，SHA-256 `fe2a158e85a4e1a300bdbb59023d099f3ed5c186995c19b8606c1f1b17ac0ae4`（`verify_apk.py ok:true`，最终包复测导出 warnings=[]）。发现并修复 cover fit 未先裁切问题（修复前全图 4.042→修复后 1.990）。测试项目已删除，配置已恢复，仅保留用户项目 `project_ac040235aa4d`，`main` 未动、未 push。

## P9 音频增强（真机验收通过）

- 新增 `editing/AudioSupport.kt`：PC `audio_envelope.py/audio_controls.py` 对应数学与控制点操作（线性淡入淡出、2–64 点 dB 包络+三次缓动、`audio_gain` 取值/截断、点校验、`sliceEnvelope/trimEnvelope/fitAudioControls/splitFades`、`applyAudioGain`、旧式 2 点常数镜像识别），未知点字段保留。
- 编辑链路：`EditingSupport.validate/projection` 校验并提供 `audio_envelope/audio_gain_db`；`TimelineEditor.setAudio` 原子写入 volume/muted/fade/`audio_envelope`/`audio_gain`，自定义包络为绝对增益（改 volume 平移 dB、静音硬归零且不改点形），旧式镜像随 volume/muted 同步；`updateItem` 支持淡入淡出/包络读写清除；`splitItem/trimClip` 按 PC 规则切片/裁剪包络与拆分淡入淡出，分割/复制副本重新生成 effect id；`EditingWorkbenchService` 扩展 `audio` op 并新增 `GET /api/projects/{pid}/workbench/speech-intervals`（字幕/转录区间合并）。
- 渲染：新增 `render/AudioEnvelopeProcessor.kt`（Media3 `BaseAudioProcessor`，支持 PCM 16-bit/float，按 `StreamMetadata.positionOffsetUs` 片段本地时间逐帧应用静态增益×fade×包络，seek/flush 重置游标）；`CompositionBuilder` 在 A1 音频轨应用完整链路（包络/volume 回退 × `audio_gain` × fade × envelope，静音跳过），V1 内嵌音轨仅应用 volume×`audio_gain`；预览与导出继续共用同一 Composition；真机探针验证偏移片段淡入淡出位置、-6 dB 相对基线 0.4988（理论 0.5012）与预览 seek/播放无错。
- 前端：新增 `frontend/android/audioEnvelope.ts`（公式/校验/归一化/常数镜像识别/对白闪避生成）；`AndroidEditorView.vue` 原音量面板升级为「音频增强」紧凑底部面板（保留预览、`max-height=min(42vh,380px)`）：基础音量/静音/增益、淡入淡出、自定义包络开关/拉平/SVG 图/2–64 点点表（时间/增益/缓动/增删/播放头加点）、按对白闪避参数与一键生成、应用/取消；视频片段仅显示基础音量与增益；`WaveformCanvas.vue` 在音频片段波形上叠加包络线；片段/工具栏徽标显示「包络」「增益 XdB」「音频（包络）」；版本升级为 `0.9.0-p9` / versionCode 11。
- 测试：新增 `AudioSupportTest` 7 例 + `AudioEnvelopeProcessorTest` 3 例，全量 **74/74 通过**；`vue-tsc` 通过；探针草稿、分割/裁剪草稿与最终验收草稿经 PC `validate_editing_document.py` 返回 `ok:true, schema_version:1.7`。
- **真机验收（2026-12-28，设备 11ada726 / Android 16 / API 36）**：面板布局/预览保留（sheet top=507、预览 bottom=441 无重叠）、滑杆/包络开关/加点删除/拉平、对白闪避生成 10 点并编辑时间/增益/缓动、应用后徽标与草稿正确；视频面板仅基础音量/增益；20 类非法输入 422 拒绝且文档不变、未知点字段保留、撤销重做；分割（3000ms，左右淡入淡出/包络切片、effect id 不重复）与裁剪（4000ms，包络 7 点）真机成功且 PC 校验通过；导出锁定禁用工具栏；杀进程重启草稿完整恢复；导出 `rnd_bee58f18d13a`（654,448 B，1280×720 H.264 180 帧 6.000s / AAC 44100 Hz 立体声 6.0459s，warnings=[]）；预览 vs 导出 mean_abs **1.588**（1000/3000 ms，P3→sRGB）；导出音频 vs PC 期望包络 corr **0.99586**、最佳延迟 **10 ms**、平均比值误差 0.0272（淡入/-6 dB/闪避/淡出分区匹配）。
- **P9 最终验收 APK（已安装真机复测）**：`android/dist/StoryForge-Android-Lite-debug.apk`，53,747,405 bytes / 51.26 MiB，SHA-256 `864232836500f405ac74b5e78bfe0bbe8165bc0de13f7243abc5b9f3a41eaef7`，versionName `0.9.0-p9` / versionCode 11（`verify_apk.py ok:true`）。
- 清理：测试项目 `project_ef67e275bde7` / `project_70700163e1c4` / `project_8d1a087da3e1` / `project_4c5597dbc8fe` / `project_4434c690e20d` 已删除，仅剩用户项目 `project_ac040235aa4d`；`model_settings.enc` 已恢复（sha `e587a50f…`）并删 `.bak`；未启动 mock 云端、adb forward/reverse 已移除、应用已强停、logcat/crash 已清；`main` 未动。
- 阶段限制/待补测：UI 点表上限 64、无图上拖点；`audio_gain` UI 仅 -60..0 dB（后端接受 -60..12、导出正增益截 0 dB）；V1 内嵌视频原声 `audio_gain` 实际听感/导出未单独实测；预览端出声录音对拍未做（共用 Composition 且预览 seek/播放无错）；含 `transcripts` 文档的闪避映射与 Agent 通用 `update_item` 音频字段真机路径未测；仅 Android 16 设备验证。

## P8 变速曲线（真机验收通过）

- 新增 `editing/SpeedCurveSupport.kt`：PC `SpeedCurve` 数学（分段三次缓动求值、Simpson 16 步积分、`curveProgress` / 40 次二分反解、`sourcePositionMs` / `timelineLocalMs`）、PC 积分时长 `floor(source/(speed×area)+0.5)`（无曲线保留 P5 ceil）、2–32 点/首末 0-1/严格递增/点速度 0.1–10/easing 校验与归一化（保留未知字段）、按 PC 规则切分曲线、4 个预设目录、Media3 源时间分段生成。
- 编辑链路：`EditingSupport.validate/projection/itemDurationMs` 曲线感知；`TimelineEditor.updateItem/setPlayback` 原子读写 `speed/speed_curve`（null 清除、非对象 `EDITING_OP_INVALID`）、`addClip` 可选曲线、`splitItem` 按曲线源点切分并切分曲线、`trimClip` 用有效倍速重算时长并保留曲线、`generateSubtitles` 用曲线反解映射台词；`EditingWorkbenchService` 的 `speed` op 支持仅 speed/仅 speed_curve/两者并新增 `speed_curve` 别名，`GET /workbench` 下发 `speed_curve_presets`；Agent add_item/update_item 透传曲线。
- 渲染：`CompositionBuilder` 新增 `CurveSpeedProvider`（源时间分段常数逼近 PC 曲线，等速曲线退化常量），V1 视频（含内嵌音频）与 A1 音频轨共用；曲线片段时长/gap 用 PC 公式，视频片段设 `setFrameRate(30)` 上限；预览/导出继续共用同一 Composition。
- 前端：新增 `frontend/android/speedCurve.ts`；工作台「变速」面板改为紧凑底部面板（保留原生预览、`max-height=min(42vh,380px)`）：匀速/曲线模式、整体倍速 0.25–4× 与快捷值、4 预设+重置、SVG 曲线图（双击加点/拖动圆点）、2–8 点自定义（位置 1–99%、速度 0.1–10×、缓动 4 选 1、添加/删除控制点）、平均/整体倍速与播放范围、草稿片段时长即时更新、应用/取消；片段徽标显示「曲线」；版本升级为 `0.8.0-p8` / versionCode 10，阶段标签 P8。
- 测试：新增 `SpeedCurveSupportTest` 9 例，全量 **64/64 通过**；`vue-tsc` 通过；含曲线文档与真机最终草稿经 PC `validate_editing_document.py` 校验 `ok:true, schema_version:1.7`。
- **真机验收（2026-12-28，设备 11ada726 / Android 16 / API 36）**：面板/预览保留、4 预设、自定义点编辑/增删/8 点上限、取消不写文档、应用预设（4348ms）与自定义曲线（3791ms）、12 类非法输入 422 拒绝且文档不变、`speed_curve` 别名与扩展字段保留、撤销重做、匀速 1.5× 共存（4000ms）与恢复、导出锁定禁用工具栏、杀进程恢复、预览播放均通过；导出 `rnd_65ac2f1cf58e`（1,390,092 B，1280×720 H.264 90 帧视频 4.347s / AAC 4.415s，warnings=[]）；预览 vs 导出 mean_abs 1.83–2.14；导出帧 vs PC `source_position_ms` 期望源帧 mean_abs 1.15–1.56（错误偏移 9–17，首末帧 1.15/1.46）；音频包络 vs PC 曲线重采样参考 corr 0.9967–0.9994、固定延迟约 20–25ms、无累积漂移。
- **P8 最终验收 APK（已安装真机复测）**：`android/dist/StoryForge-Android-Lite-debug.apk`，53,708,993 bytes / 51.22 MiB，SHA-256 `37e1eea153da74ea0b1374a6550c4fa7acda5aa18fa1f523ee204f198dfc5c97`，versionName `0.8.0-p8` / versionCode 10（`verify_apk.py ok:true`）。
- 清理：测试项目 `project_d34ead23de4d` 已删除，仅剩用户项目 `project_ac040235aa4d`；真实配置已恢复（sha `e587a50f…`）并删 `.bak`；mock 云端已停、adb forward/reverse 已移除、应用已强停、logcat/crash 已清；未 commit，`main` 未动。
- 阶段限制：输出为 Media3 原生 VFR（本次 90 帧/4.347s；高倍速已设 30fps 上限），与 PC 固定 30fps 帧数不同但时间映射一致；音频由 Media3 Sonic 处理（不保调，固定约 20–25ms 延迟，AAC 音频流比视频长约 67ms）；UI 曲线点上限 8（后端 2–32）、点速度 0.1–10×；图片曲线仅影响时长；无曲线 ceil vs 曲线 round 可能差 1ms。

## P7 文字/字幕样式 v1（真机验收通过）

- 新增 `editing/TextStyleSupport.kt`：PC `TextVisualStyle` 子集默认值/深合并/有效样式解析（`text.style → style_id → default_text_style_id → 首个 text_styles → 角色默认`）/字段校验（颜色/透明度/字号/字重/描边/阴影/背景/位置锚点/对齐/行高/安全区/animation，保留未知 PC 扩展字段）；3 个内置模板 `classic_subtitle`（经典字幕）/ `boxed_caption`（黑底字幕）/ `gold_title`（金色标题）；纯函数缩放/换行/块边界/锚点定位（对齐 PC `text_render.py`/`layers.py`）。
- 编辑链路：`EditingSupport.validate` 校验 `text.style`、`text_styles[]`、`style_id` 与 `default_text_style_id` 引用；投影返回补全后的有效样式；`TimelineEditor` 对 `text_style/style/position` 深合并并拒绝非对象，`addText` 指定 `style_id` 且无显式样式补丁时省略内联样式以启用共享样式；`EditingWorkbenchService.update_text` 原样转发样式字段（修复验收中发现的遗漏）；`GET /workbench` 下发 `text_style_presets`。
- 渲染：`render/SubtitleOverlay.kt` 重写为 PC 规则——`sequence.format`→输出帧缩放、安全区宽度逐字符换行、圆角背景（opacity>0 且 padding>0）、描边膨胀阴影+模糊、描边/填充、行对齐、块锚点（左/中/右）；PC 文档按 `item.transform.x/y`+anchor 定位，旧 Android 文档回退 `style.position.x_pct/y_pct`；支持字重/斜体/字体回退；保留 P6 位图生命周期修复；预览/导出共用 `CompositionBuilder` 与同一解析/渲染。
- 前端：选中文字/字幕工具栏新增「样式」按钮，打开「文字样式」面板（保留原生预览、`max-height=min(42vh,380px)`、位于预览下方）：3 个模板卡片 + 字号/粗细/填充色+透明度/描边色+宽+透明度/阴影色+透明度+模糊+水平/垂直偏移/背景色+透明度+内边距/对齐/锚点/行高/安全区宽；选择模板只改草稿，「应用」写入并刷新预览，「取消」丢弃；全部控件受 `canEditNow` 锁定约束；版本升级为 `0.7.0-p7` / versionCode 9。
- 测试：新增 `TextStyleSupportTest` 7 例，全量 **55/55 通过**；`vue-tsc` 通过；PC 模板/共享样式文档与真机编辑后草稿经 `validate_editing_document.py` 返回 `ok:true, schema_version:1.7`。
- **真机验收（2026-12-28，设备 11ada726 / Android 16 / API 36）**：面板布局/预览保留、3 模板选择与取消不改文档、应用模板、手调 9 项控件、7 类非法输入 422 拒绝且文档不变、导出锁定禁用「样式」、杀进程恢复、共享 `style_id` 解析均通过；导出带字幕 `rnd_e60e80ffd67f`（1,508,105 B，6.000s，90 帧 720p15，warnings=[]）与基线 `rnd_ea26c68b4738`；预览 vs 导出 mean_abs 2.21–2.50；与 PC `render_text_block` 参考对比：黑底背景框 bbox 误差 ≤1px、长字幕双方均 2 行、金色标题左锚点一致、白色/金色 mask 质心误差数像素（字体平台差异）。
- **真机发现并修复的问题**：`EditingWorkbenchService.update_text` 未转发 `text_style/style/position/style_id/role`，导致面板应用无效且非法样式不被拒；修复为原样转发后重新 55/55 单测与干净构建，真机完整复测通过。
- **P7 最终验收 APK（已安装真机复测）**：`android/dist/StoryForge-Android-Lite-debug.apk`，53,671,017 bytes / 51.18 MiB，SHA-256 `b0ab4041bd7d9db68a28e57b1972721cd2baf2fc29e6274f7d0d0a53064ab87f`，versionName `0.7.0-p7` / versionCode 9（`verify_apk.py ok:true`）。
- 清理：测试项目 `project_eaec1bd5edc3` 已删除，仅剩用户项目 `project_ac040235aa4d`；真实配置已恢复（sha `e587a50f…`）并删 `.bak`；mock 云端已停、adb forward/reverse 已移除、应用已强停、logcat/crash 已清；未 commit，`main` 未动。
- 阶段限制：字体文件/项目字体与艺术字留 P18；`text.style.animation` 仅校验保留不渲染；文字 transform 仅用于 PC 文档 x/y 定位（缩放/旋转/opacity/关键帧留 P11）；`max_chars_per_line` 保留/校验但按 PC 当前行为只按 `safe_area.width_pct` 折行。

## P6 滤镜与调色 v1（真机验收通过）

- 6 个内置颜色滤镜（`color_correct/mono/cool_tone/warm_film/vivid/warm_lut`）：Android 侧 `FilterCatalog` 对齐 PC manifest 参数与范围，`items[].effects[]` 读写与校验、`filter_add/filter_update/filter_remove` 操作接入草稿/撤销/Agent 锁定；渲染在 `ColorFilterPipeline`：矩阵类用 Media3 `RgbMatrix`（4x5→4x4 列主序，含身份混合/alpha 保留），`vivid` 与 `warm_lut` 烘焙为 17³ `SingleColorLut`，`warm.cube` 随包于 `assets/filters/warm.cube`，预览/导出共用 `CompositionBuilder`。
- 工作台新增「滤镜」面板（启用开关/滑杆/移除/添加预设/多滤镜按序叠加，面板打开时保留原生预览并限制高度避免遮挡），片段条显示滤镜徽标；版本升级为 `0.6.0-p6` / versionCode 8。
- 测试：新增 `FilterEditingTest` 5 例 + `ColorFilterPipelineTest` 5 例（PC 公式矩阵/样例像素、vivid、真实 warm.cube 解析与烘焙对拍、异常 cube 拒绝、默认值合并），全量 **48/48 通过**；`vue-tsc` 通过；含 6 个滤镜的文档经 PC Pydantic `validate_editing_document.py` 返回 `ok:true`。
- **真机验收（2026-12-28，设备 11ada726 / Android 16 / API 36）**：按 `phase6-acceptance.md` 完成 A/B/C/D 全部项，结果见 `phase6-report.md` 第 5 节。要点：面板/6 预设添加/滑杆/开关/移除/越界与未知参数拒绝/多滤镜顺序/撤销重做/杀进程恢复全部通过；导出锁定与 Agent 锁定期间工具栏/面板禁用；三组滤镜（基础调色+黑白、冷色调+暖调胶片、鲜明+暖调 LUT）导出与 PC 参考对拍平均绝对差 1.11–1.63/255、bias ≤1.3，不存在系统性 linear/sRGB 色偏；导出后重编辑再导出快照包含新参数；`soft_blur/sharpen` 导出警告跳过且无资源缺失；PC 兼容文档（6 滤镜 + soft_blur/sharpen）导入无校验错、未知效果显示为不可调条目并保留；图片片段滤镜预览/导出正常（灰度导出 vs PC 参考 mean_abs 0.69）；多 LUT 冷启动首帧 278ms / ready 289ms，连续 9 次滑杆重建 ready 224–347ms、无报错；R8 包全链路通过。
- **真机发现并修复的 Bug**：含滤镜片段切换（逐片段 effects 变化）后，Media3 重建 Overlay 着色器时会复用同一 `SubtitleBitmapOverlay` 实例并调用其 `release()`；原实现回收了缓存与 blank 位图，导致字幕空档帧（约 6.0s/9.5s）上传已回收位图，预览/导出报 `VIDEO_FRAME_PROCESSING_FAILED`（`bitmap is recycled`）。修复 `render/SubtitleOverlay.kt`：`release()` 不再回收位图，blank 惰性创建且取图自愈；复测配置预览/导出均成功。
- **P6 最终验收 APK（已安装真机复测）**：`android/dist/StoryForge-Android-Lite-debug.apk`，53,634,693 bytes / 51.15 MiB，SHA-256 `fe76012ccff735c1009dac5bb7a99d2705138d75c79e92c60bdc13490dacccd1`，versionName `0.6.0-p6` / versionCode 8（`verify_apk.py ok:true`，APK 内含 `assets/filters/warm.cube` 137,655 B）。
- 清理：测试项目 `project_9fd41f85cacc` / `project_629c79a7b29d` 已删除，仅剩用户项目 `project_ac040235aa4d`；真实配置已恢复（sha `e587a50f…`）并删 `.bak`；mock 云端已停、adb forward/reverse 已移除、应用已强停、logcat 已清；未 commit，`main` 未动。
- 阶段限制：`soft_blur`/`sharpen` 跳过并 warning（后续 GLSL）；`opacity`/`audio_gain` 无 P6 UI；P6 仅 SDR 720p，HDR 未验证。
- **PC 剪辑能力盘点与路线图**：`docs/android-lite/pc-editing-roadmap.md`（基于 `main` 只读调研）：全量能力表（契约字段落点 / Media3 支持 / 难度 / 工作量）、按「用户感知强×成本低」排序的 P6–P19 单轮阶段路线、PC 与契约均缺失能力的 1.8 可选字段扩展建议（蒙版/抠像/裁剪/背景/水印/ducking/封面/视频叠加语义/LUT 资产化）。
- **待复测**：物理手指左把手与底部面板下拉关闭手势（P5 体验项）。


## P1 本地服务恢复（实现与验收重点）

设计约束：

1. 本地 Ktor 服务只绑 `127.0.0.1`，使用端口 `0` 让系统分配临时端口；**任何地方都不持久化端口**。每次进程启动重新生成端口与 HttpOnly Cookie；WebView 在服务就绪后才加载当次地址。
2. 业务状态（项目、任务、进度、结果）只存在 SQLite 与项目目录，不存在 WebView 内存或 JS 存储里；WebView 只是视图。前后台切换时页面轮询被节流不影响任务，回到前台后重新拉取状态即可恢复。
3. 分析/导出任务进入 Foreground Service（`mediaProcessing`），与 WebView 生命周期解耦；Android 回收 Activity 或 WebView 时任务继续，通知展示进度。
4. 进程被系统/用户杀死后：启动时执行一次对账（`JobReconciler`），把数据库中仍为 `queued/running` 的分析/导出任务标记为 `interrupted/failed`（写可读错误，不留下僵尸 running）；项目数据、WAL 中的已完成结果保留。MVP 不做断点续跑，但必须给用户明确状态和可重试入口。
5. Activity 因进程死亡重建时不能恢复旧端口的 WebView 状态；配置变更（旋转等）才保留 WebView 状态。重定向/导航只允许当前本地 origin。
6. 服务绑定失败（端口分配异常）时重新尝试端口 0；WebView 加载前做就绪探测，失败显示原生可读错误而非白屏。

P1 必测场景（真机用 `adb`/开发面板）：

- A. 切后台 5 分钟再回来：页面重新拉取任务状态，进度继续/已完成，不出现断连白屏。
- B. 分析或导出运行中杀进程（`adb shell am force-stop com.storyforge.lite` 或 `am kill`）：重新打开后端口变化、Cookie 重建、项目与已完成数据在；中断任务显示「已中断」而非永久 running，可重试。
- C. 旋转/配置变更：不重启服务，不丢 WebView 页面状态。
- D. 连续两次冷启动：端口不同，API 与媒体地址仍可用（证明无端口硬编码）。
- E. WebView 渲染进程被杀（`onRenderProcessGone`）：原生重建 WebView 并重新加载当前本地地址，不崩溃。

## P4 真机前置门槛（CompositionPlayer 合成样例）

在接入真实导出 UI 前，APK 内提供独立的「P4 兼容性自检」入口：用随包合成素材构造一个包含「两段裁切拼接 + 1 张图片 + BGM 混音 + 字幕叠加」的 `Composition`，用 `CompositionPlayer` 播放，并展示设备型号、Android 版本、解码器/结果。真机确认可播放后，才开始 P4 导出验收；失败则记录机型与错误并走 WebView 顺序预览降级路径。

> 2026-12-27 已在 Xiaomi 23117RK66C / Android 16 通过：`compat_check ok device="Xiaomi 23117RK66C" sdk=36 size=1280x720`（修复了裁切片段 `durationUs` 需传裁切前源时长、以及循环 BGM 条目需显式时长两处问题，详见 `phase4-report.md` 第 6.1 节）。
