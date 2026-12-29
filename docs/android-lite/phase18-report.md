# P18 字体/艺术字/素材库（含在线素材库）报告（真机验收通过）

日期：2026-12-29  
分支：`android-lite`（独立 worktree `E:\Project\claude\Storyforge\Storyforge-android-lite`，基线提交 `3e0e1aa` P17；P13 转场 v2 按约定跳过；`main` 未改动，未 push）  
状态：**随包离线素材库、在线素材库接入（PC 上游契约、ETag 缓存、断网/失败降级）、项目字体导入与选择（随包/在线 WOFF2 转换/本机上传）、离线与在线艺术字模板、贴纸/BGM/音效导入落轨、Canvas 渲染、单测、类型检查、PC 契约校验、干净构建与 Android 16 真机验收全部完成**。版本：`0.18.0-p18` / versionCode 19。

## 1. 范围（路线图 P18 + 追加在线素材库）

- 项目字体：随包离线字体导入、在线字体导入（上游为 WOFF2，在 WebView 内用随包 wawoff2 WebAssembly 转为 TTF 后上传登记，保留 library 来源）、本机 TTF/OTF 上传（拒绝 WOFF/WOFF2/TTC 并给可读错误）；文字样式选择系统/项目字体并写入 `font.asset_id + family`，预览/导出用 Canvas `Typeface.createFromFile` 加载并缓存，失败回退系统字体。
- 艺术字：随包 3 个 SVG 子集模板；在线艺术字模板导入登记 `assets.type=art_text` 与 PC 元数据（canvas/slots/families/fonts/warnings）；新增/编辑叠加 `art_text`（槽位 UI ≤80 字，后端/PC 兼容不强拒更长字符串）；Canvas 轻量 SVG 子集渲染（svg/g/rect/circle/ellipse/line/text，fill/opacity/text-anchor/letter-spacing/translate/scale，忽略 defs/title/filter/mask 等不可见容器）；预览/导出统一经 `CompositionBuilder` 渲染为位图并按 PC 行为以输出宽度居中（艺术字忽略 fit，复用现有叠加变换/关键帧/混合管线）。
- 素材库：保留随包离线库（14 项：贴纸 6、艺术字 3、字体 1、BGM 1、音效 3，总计约 2.96 MiB）；在线素材库按 PC 的只读 Agent API 契约接入（`GET {base}/index`、`GET {base}/assets/{id}/content`、`GET {base}/asset-types`，Bearer 鉴权、Host 头覆盖、可选跳过 TLS），不另造契约。
- 检索在客户端本地完成：本地 Ktor 仅提供索引读取（`GET /api/asset-library/index`）、内容代理/离线内容流（`GET /api/asset-library/assets/{id}/content?source=online|offline`，支持 Range 200/206）和导入写入；不实现服务端关键词/分类/分页检索或向量检索；前端一次拉取索引后在内存做关键词、分类、分页、预览与导入。
- 在线索引 ETag 缓存（`asset_library_cache/online_index.json` + meta，按 base_url 隔离；304 使用缓存）；配置缺失、401/403/404/5xx、超时、连接失败或索引格式异常时降级随包离线库并返回明确 message；设置页可填素材库地址（默认现有线上地址 `https://8.156.41.171:8443/storyforge/api/v1`，默认 Host 头 `storyforge.starring.asia`，默认跳过 TLS 校验）、访问 Key（Keystore AES-GCM 加密存储、回显脱敏）、Host 头与 TLS 选项，支持测试连接/清除 Key/填入默认；任何 Key 不写入 APK。
- 导入落点与离线一致：字体写入文档 `fonts[]`（`fnt_` id、family/format/size/sha256/library/相对路径）并落盘 `assets/fonts/`；贴纸/艺术字/BGM/SFX 写入 `assets/library/{image,art_text,bgm,sfx}/`、SQLite `media_files` 与文档 `assets.items[]`（`source.kind=library`、`source.library`、art_text `text` 元数据、音频 probe/analysis 时长），重复导入返回 `already_imported`；下载/校验/写盘/文档校验任一失败清理临时/已写文件与媒体行，不留半成品资产；受 AI 运行锁与文档校验约束，并写变更日志。
- 不改 `EditingDocument 1.7` 契约，保留未知字段；在线 filters/transitions/motion_graphics 不在本期面板/导入范围（P6/P12 已有内置能力）。

## 2. 实现内容

### 2.1 纯 JVM 内核

- `editing/ArtTextSupport.kt`：XML DOM 解析（禁用 DOCTYPE/外部实体）、PC 对齐槽位提取（按规范化文本分组、按最大字号排序、主标题/副标题/文本 N 标签）、canvas（viewBox 优先）、families（过滤通用族）、槽位替换/字体重写/渲染场景指令（含继承属性、组透明度、基础 translate/scale）。
- `editing/FontSupport.kt`：字体魔数与格式识别、TTF/OTF `name` 表读取（nameID 16→1→4，UTF-16BE/ISO-8859-1）、空文件/20MB 上限/WOFF/WOFF2/TTC/损坏字体可读错误、sha256/扩展名/ID 校验。
- `editing/LibrarySupport.kt`：PC 上游索引规范化（保留未知字段/未知顶层字段、tags 去重、format/mime 补全、types 计数与 importable 标记）、base_url/Host 头校验（PC 规则）、安全文件名、library 来源构造、音频时长（秒/毫秒）、按类型导入字节校验（图片魔数、SVG 可解析、音频格式/长度、字体）。
- `editing/EditingSupport.kt`：`fonts[]` 校验与投影、共享样式字体引用校验；投影补 `fonts`、素材 `library`/`art_text`/`tags`、叠加 `art_text` 与 `asset_type=art_text`；同步保留 library 素材名称/kind/library/text/probe 宽高/时长；`assetTypeFor` 支持 art_text。
- `editing/TextStyleSupport.kt`：`TextStyleValues.fontAssetId` 解析与 `font.asset_id` 格式校验。
- `editing/OverlaySupport.kt`：艺术字叠加校验（asset_id/art_text 互斥、模板 ID/引用/类型、slots 对象字符串值）。
- `editing/TimelineEditor.kt`：`addOverlay` 支持 `artText`（与 asset_id 互斥、规范化槽位/保留未知字段、组件 JSON null asset_id）；`updateItem` 支持艺术字槽位更新（必须保留模板、拒绝 null/篡改模板/非字符串槽位）。
- `editing/EditingWorkbenchService.kt`：`existingLibraryImport`、`importLibraryFont`、`importLocalFont`（可带转换字体 library 元数据）、`importLibraryAsset`（原子写盘→媒体登记→文档同步与 patch→校验/保存，失败清理媒体与文件→变更日志）、`resolveProjectFont`；`add_overlay`/`update_overlay` 转发 art_text；变更摘要区分添加/修改艺术字。
- `settings/ModelCatalog.kt` / `ModelSettingsStore.kt`：`asset_library` 默认地址/Host/TLS；旧 P17 空占位自动升级为默认值；公开快照脱敏（不含明文 Key）；更新校验与 Keystore 加密持久化。

### 2.2 在线/离线素材库服务与路由

- `library/AssetLibraryService.kt`：OkHttp 客户端（按配置重建、`verify_tls=false` 时 trust-all + hostname verifier、Host 头覆盖、超时/重定向）；离线索引与随包文件读取/运行期提取；在线 `/index` 条件请求（If-None-Match，200 写缓存与 ETag，304 用缓存）；失败分类降级并返回 message；在线内容流代理（转发 Range/Content-Range/Content-Length/ETag，非 200/206 映射可读错误）；在线素材下载（60MB 上限、流式中断/空内容错误）；测试连接（`/asset-types`，PC 错误码/中文提示）；导入（离线/在线取索引→下载→校验→工作台登记，重复优先返回 `already_imported`）。
- `server/LocalServer.kt`：新增 `GET /api/asset-library/index`、`GET /api/asset-library/assets/{assetId}/content`（离线路由复用 `respondMediaFile` Range；在线流式转发）、`POST /api/projects/{pid}/asset-library/import`、`GET /api/projects/{pid}/fonts/{fontId}/content`、`POST /api/projects/{pid}/fonts/upload`（multipart≤20MB，可选 library_asset JSON 元数据）、`GET/PUT /api/mobile/settings/asset-library`、`POST /api/mobile/settings/asset-library/test`；LibraryException 映射 404/413/422/502/503。
- `StoryForgeApp.kt`：AppContainer 注入 `AssetLibraryService`。

### 2.3 渲染

- `render/ArtTextRenderer.kt`：将 `ArtTextSupport.buildScene` 指令按目标输出宽度（保持画布比例）绘制到 ARGB Bitmap；字体按模板元数据/项目字体 family 匹配 `Typeface.createFromFile` 并缓存，找不到时回退系统字体；支持 fill/alpha/rx 圆角矩形/圆/椭圆/线/文本（alignment、letter-spacing、多行）。
- `render/SubtitleOverlay.kt`：接受项目字体文件映射（fontId→File），`typefaceFor` 优先按 `style.font.asset_id` 加载项目字体并合成字重/斜体，加载失败回退原系统逻辑；保留 P6 位图不回收策略。
- `render/CompositionBuilder.kt`：收集文档字体文件与 `ProjectFontRef`，传给字幕/艺术字渲染；叠加收集支持 `art_text`（读取模板→渲染位图→`preloaded` 叠加条目，fit 固定 contain 等价 PC 居中全宽，模板/渲染失败警告跳过）；图片叠加支持预渲染源。
- `render/ImageOverlayEffect.kt`：`OverlayImageEntry` 支持 `preloaded` 位图源与可空 file，沿用 P10/P11 变换/关键帧/混合；release 不回收位图。

### 2.4 前端

- `frontend/android/library.ts`：索引/导入/字体上传/设置 API、素材库类型与本地检索（importable 过滤、按类型、关键词全字段匹配、名称排序、本地分页）、已导入判断、在线 WOFF2→TTF WebView 转换（动态加载 `/wawoff2/decompress_binding.js`，`Module.decompress`）、在线字体转换后 multipart 上传并携带 library 元数据。
- `frontend/android/fonts.ts`：项目字体与素材库字体 `@font-face` 注入与 CSS family 构造（缓存已注入 key）。
- `frontend/android/views/AndroidEditorView.vue`：工作台「素材库」面板（在线/离线状态横幅、降级 message、分类 chips、本地搜索/分页、图片/艺术字/音频/字体预览、导入/已导入/添加按钮、刷新索引、本机 TTF/OTF 选择）；贴纸面板艺术字模板区与素材库入口；音乐面板素材库入口；艺术字叠加编辑槽位（模板元数据与缺失字体警告展示）；文字样式字体预览、系统字体/项目字体选择（写入 asset_id）与字体库入口；类型补充 fonts/art_text/library；sheet 标题艺术字动态文案。
- `frontend/android/views/AndroidSettingsView.vue`：在线素材库卡片（地址、访问 Key 密码框/脱敏占位、Host 头、TLS 校验、保存/测试连接/填入默认/清除 Key、错误与成功提示）。
- `frontend/android/App.vue` 阶段徽标 P18；`android/app/build.gradle.kts` `0.18.0-p18` / 19；`frontend/android/public/wawoff2/` 随包 `decompress_binding.js`（322,684 B）与 LICENSE。
- 随包离线素材 `android/app/src/main/assets/asset_library/`：`index.json` + 14 文件（6 贴纸 PNG、3 艺术字 SVG、Long Cang TTF 子集 2,668,404 B、1 BGM OGG 12.00s、3 SFX OGG 0.85/0.38/1.28s），合计约 3.10 MB。

## 3. 单元测试、类型检查、契约与构建

- `:app:testDebugUnitTest`：**199/199 通过**（既有 182 + 新增 17：`ArtTextSupportTest` 5、`FontSupportTest` 3、`LibrarySupportTest` 6、`LibraryEditingTest` 3），无失败/错误/跳过。覆盖：SVG 槽位/字体/场景/invalid、随包 3 模板提取与绘制指令；TTF family 解析与 WOFF/WOFF2/损坏拒绝；默认地址与 URL/Host 校验、索引规范化/未知字段/类型计数/安全文件名/字节校验/随包索引；字体校验与引用、艺术字叠加新增/更新/非法槽位/模板不存在/互斥、同步保留 library/art_text/probe、投影。
- `npx vue-tsc --noEmit -p tsconfig.android.json` 与 `npx vue-tsc --noEmit`（主站）：均 exit 0。
- PC 契约校验（`scripts/android/validate_editing_document.py`，main venv）：真机测试草稿（含在线字体 2 个+本地上传字体 1 个、在线艺术字模板/叠加、在线 BGM 音频素材/片段、离线贴纸、文字样式引用项目字体、library/probe/art_text 扩展字段）`ok:true, schema_version:1.7, assets:4, sequences:1, tracks:4, items:5, clip_items:2, text_items:1`；同工程正式文档 `ok:true`。
- 干净构建（`scripts/android/build_android.ps1 -Clean -Python ..\main\backend\.venv\Scripts\python.exe`）通过：
  - `android/dist/StoryForge-Android-Lite-debug.apk`：**56,932,318 bytes / 54.29 MiB**，SHA-256 `637da0996f82f4a788ee5384a64ef57f996a6127d263cb6684c7b5d64c4d5104`，versionName `0.18.0-p18` / versionCode 19，`verify_apk.py ok:true`（arm64-v8a、dex 1、契约资产 4 项、debug 签名、无禁用库/密钥）。包内确认 `assets/asset_library/` 15 个文件（index.json + 14 素材）、`assets/web/wawoff2/decompress_binding.js` 与 LICENSE、`assets/web/index.html`。
  - 已安装最终 APK 到真机（Android 16 / API 36，设备 11ada726，Xiaomi 23117RK66C）并完成冒烟：版本 `0.18.0-p18`、阶段徽标 P18、默认设置/无 Key 离线降级 14 项、仅剩用户工程；再填 Key 在线索引 144 项且 ETag 缓存命中后清除 Key。

## 4. 真机验收结果

### 4.1 环境与测试工程

- 设备 11ada726（Xiaomi 23117RK66C / Android 16 / API 36）；WebView 通过 `adb forward tcp:9222` + CDP 驱动同源 API 与真实 DOM，设备截屏 `adb exec-out screencap` 采集原生预览画面；`run-as` 读取工程文件/covers/renders。
- 测试工程 `project_413a26883529`（**验收后已删除**）：上传 6s 640×360 15fps H.264/AAC 合成测试视频（ffmpeg testsrc2 + 660Hz 正弦），补写 probe/analysis 时长 6000ms；测试期间通过 UI/API 完成素材库/字体/艺术字/贴纸/音乐/导出/强停重启。
- 用户项目 `project_ac040235aa4d` 未操作；测试用素材库 Key 从 main 本地配置读取后仅写入设备设置，未写入仓库/APK，验收结束已清除；最终工程列表仅剩用户项目。

### 4.2 在线与离线索引/内容流/降级

- 设置默认值（未配置 Key）：`base_url=https://8.156.41.171:8443/storyforge/api/v1`、`host_header=storyforge.starring.asia`、`verify_tls=false`、`agent_key_set=false`；索引 `source=offline, degraded=true, message=未配置素材库访问 Key，已使用离线素材库`，14 项（bgm1/sfx3/fonts1/art_text3/overlays6）；离线内容流 PNG/SVG/TTF 200 且 MIME 正确，BGM Range `bytes=0-99` 返回 206、`Content-Range: bytes 0-99/169117`、`Accept-Ranges: bytes`。
- 配置 Key 后：在线索引 144 项（bgm49/fonts36/art_text48/filters6/transitions5），首次拉取约 571ms；第二次请求 ETag 缓存命中（`index_from_cache=true`）；本地代理在线内容流 SVG 200、字体 WOFF2 Range 206（`bytes 0-63/173692`、魔数 `wOF2`）、MP3 Range 206（`bytes 0-63/7223766`）。
- 网络失败降级：将 base_url 改为 `http://127.0.0.1:1/api/v1` 后刷新索引返回 `source=offline, degraded=true`，message「无法连接在线素材库（...），已降级为离线素材库」，离线 14 项可浏览/预览/导入；随后恢复默认地址。
- 素材库面板顶部横幅显示在线已连接/ETag 缓存命中或降级原因；本地搜索「竖排」得到 1 项（第 1/1 页 · 共 1 项）；分类 chips 显示背景音乐/字体/艺术字（在线），离线时显示视觉叠加 6/音效 3 等；不存在服务端搜索请求。

### 4.3 字体/艺术字/贴纸/音乐导入与落轨

- 在线字体（UI）：字体分类「得意黑-SmileySans-Oblique」从在线索引 WOFF2（`fonts_8206a9df69ef`）经 WebView wawoff2 转为 TTF 上传，登记 `fnt_8b2746fe1128`、family `Smiley Sans Oblique`、format `ttf`、2,644,032 B、library asset_id 保留，文件落 `assets/fonts/`；字体内容流 200 `font/ttf` 2,644,032 B；重复导入返回 `already_imported=true` 同一 font id。
- 本地字体上传（multipart API）：上传 7,344 B Long Cang 常用字子集为「本地测试字体.ttf」→ 201、family `Long Cang`、`library=null`、`assets/fonts/fnt_1d7181553fbf-本地测试字体.ttf`；非法字节 `bad.ttf` → 422 `EDITING_LIBRARY_INVALID`「不是有效的 TTF/OTF 字体文件」，未新增字体/文件（UI 文件选择器未实际点击，见限制）。
- 离线字体（UI）：离线库「Long Cang」导入登记 `fnt_ada4ca9db9d0`（library `fonts_af8991fa3130`、2,668,404 B）；文字样式面板出现系统字体（Noto Sans SC/sans-serif/serif/monospace）与项目字体（得意黑/Long Cang），选中 Long Cang 后预览 style 使用 `sf-project-font-fnt_ada4ca9db9d0`，点「应用」后工作台文字 `style.font={family:"Long Cang", asset_id:"fnt_ada4ca9db9d0"}`。
- 在线艺术字（UI）：搜索「竖排」导入「竖排国风-Vertical」（`art_text_071f6efec1aa`，SVG 1012 B，库来源保留，模板元数据 7 个槽位、缺失字体 warnings 5 项），点「添加艺术字」创建 overlay（`asset_id` 为空、`art_text.template_asset_id=ast_c0576b81a17f`、slots text_1..7，时长 3000ms）；「编辑艺术字」槽位区显示 7 个输入，改 text_1 春→新并应用后工作台叠加 slots.text_1=`新`，预览/导出刷新；重复导入该艺术字返回 `already_imported=true`。
- 在线 BGM（UI）：搜索「Stoic Morning」导入（`bgm_93fe39eb7636`，index 2,587,456 B，duration 155.51s → 文档 asset duration 155510ms、library license `CC BY 4.0`），点「加入音频轨」生成 A1 片段 0–6000ms（source_out 6000ms）。
- 离线贴纸（UI，在降级离线状态下）：可视化叠加分类搜索「五角星」导入「金色五角星」（`overlays_50cbe680b039`，PNG 38,619 B），点「添加贴纸」生成第二个 overlay 3000–6000ms，`asset_type=image`，与艺术字不重叠。
- 失败无半成品：离线不存在素材 → 404 `ASSET_LIBRARY_ASSET_NOT_FOUND`；在线库不可达时导入未导入过的 `art_text_0b13e176ed88`（source=online）→ 502 `ASSET_LIBRARY_UNAVAILABLE`「在线素材库索引不可用，请刷新素材库后重试」，导入前后素材数 4→4、ID 集完全一致。

### 4.4 设置页与持久化

- 设置页「在线素材库」卡片渲染地址/Key 密码框/Host 头/TLS 校验/保存/测试连接/填入默认/清除 Key；点击「测试连接」返回「连接成功，素材库 Key 有效 · 115 ms」。
- 强停重启（`am force-stop` 后重启）：本地端口 45969→42573；测试工程草稿 `drf_dd3fb6595099` 保留，字体 3（得意黑/Long Cang/本地测试字体）、素材 4（video=p18_test.mp4、art_text=竖排国风-Vertical、audio=Stoic Morning、image=金色五角星）、时间线条目 5（视频/音频/艺术字/贴纸/文字）均保留；素材库设置 Key 仍为已设置，在线索引 ETag 缓存命中（144 项），原生预览 READY、error=null。

### 4.5 预览与导出对拍

- 导出 `rnd_9a55c1708249`（`bgm:false, subtitles:true, quality:standard, draft_id=drf_dd3fb6595099`）成功：`warnings=[]`，1,573,606 B，ffprobe H.264 1280×720 15fps 90 帧 6.000s + AAC 44100 Hz 单声道，容器 6.041497s；输出包含视频、在线 BGM 音频、在线艺术字（改槽位后）、离线项目字体文字与离线贴纸。
- 原生预览：1000ms/4000ms seek 后 `state=READY、positionMs=lastFramePtsMs=lastSeekResultPtsMs=1000/4000、error=null`，6000ms 时长。
- 设备整屏截屏裁剪原生预览画面（对齐区域 x=36,y=692,1370×770，缩放到 1280×720）与导出抽帧对比：1.0s `mean_abs=34.572, p95=117, luma_corr=0.8414`；4.0s `mean_abs=33.402, p95=117, luma_corr=0.8578`；肉眼/拼图核对 1.0s 竖排艺术字（含改后的「新」字）、Long Cang 文字「点击编辑文字」、视频画面一致；4.0s 金色五角星贴纸与视频画面一致，艺术字/文字按时间窗消失；差异来自设备屏幕显示色彩变换（本期未做 8 色 LUT 补偿，见限制）。

### 4.6 清理

- 删除测试工程 `project_413a26883529`（204）；`GET /api/projects` 与设备 `files/storyforge/projects` 仅剩用户项目 `project_ac040235aa4d`；清除测试素材库 Key 并恢复默认地址/Host/TLS（`agent_key_set=false`，默认 base_url/host/tls），模型用途配置未改动；移除 adb forward，应用已强停，logcat 已清空；未改动 `main`、未 push。

## 5. 限制与待补测

- 在线艺术字为轻量 SVG 子集渲染，不支持 path/transform rotate/matrix/文本描边/滤镜/mask/渐变等完整 SVG；当前 48 个在线模板中部分包含 path/filter/mask 或变换，可能丢失装饰/效果（真机只实测「竖排国风」模板，离线 3 模板由单测覆盖）；未做 PC resvg 渲染参考帧的像素对拍（待补测）。缺失字体 family 使用系统回退字体并给出 warnings。
- 在线索引包含的 filters/transitions 不在素材库面板/导入范围（沿用 P6/P12 内置滤镜/转场实现）；当前线上索引无 overlays/sfx 类型，在线贴纸/音效导入路径未在真机实测（离线贴纸与在线 BGM/art_text/字体已实测）。
- 在线字体 WOFF2 转换依赖 WebView 内随包 wawoff2（322,684 B）；WOFF 格式明确拒绝；仅实测 1 个在线字体转换（得意黑 2.64MB）与 1 个 7KB 本机 TTF 上传，转换后字体在 Canvas 预览/导出中的实际字形渲染未单独对拍（导出文字使用的是离线 Long Cang 项目字体）；UI 原生文件选择器未实际点击（仅验证 multipart API 与 UI 入口代码）。
- 预览/导出对拍仅 2 个时间点、未做 8 色 LUT 显示色彩补偿；BGM 导出音频未做与源音频的波形相关性/包络对拍（仅确认 AAC 音轨存在且时长 6.0s）；未做 PC 参考视频抽帧对拍。
- 真断网（飞行模式）未切换验证，降级通过缺 Key 与不可达 base_url 验证；在线导入 60MB/413/415、请求超时、ETag 首次 200 后 304 的磁盘缓存恢复（重启后第二次请求 cache 命中已测）等边界主要代码路径未逐项真机触发；索引列表分页仅测搜索 1 项与默认 6 项/页，下一页 UI 未点击（本地分页逻辑由代码与页数计算验证）。
- 设置页「保存/填入默认/清除 Key」按钮 UI 未逐个点击（通过 API 验证同等逻辑，测试连接按钮已点击）；仅 Xiaomi 23117RK66C / Android 16 横屏验证，其他机型/竖屏未测；P13 转场 v2 按约定跳过。

## 6. 结论

P18 字体/艺术字/素材库（含在线素材库）已按路线图与追加要求完成，并通过本机自动化校验（199/199 单测、两套 vue-tsc、PC Pydantic 契约校验、干净构建 APK）与 Android 16 真机验收（在线索引/ETag/流式 Range、本地搜索、字体 WOFF2 转换/本机上传/离线字体选择、在线/离线艺术字与槽位编辑、在线 BGM、离线贴纸、失败无半成品、断网降级、预览/导出对拍、强停持久化与最终 APK 冒烟）；未验证项已明确标注待补测。验收清单见 `docs/android-lite/phase18-acceptance.md`。
