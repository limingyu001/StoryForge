# P18 字体/艺术字/素材库真机验收清单（已完成）

设备：Xiaomi 23117RK66C（manet），Android 16 / API 36（serial 11ada726）。  
执行状态：**2026-12-29 已在设备 11ada726 完成下列可执行项**，实测数据见 `phase18-report.md` 第 3–4 节；未覆盖项见第 H 节。  
最终验收 APK：`android/dist/StoryForge-Android-Lite-debug.apk`，56,932,318 bytes（54.29 MiB），SHA-256 `637da0996f82f4a788ee5384a64ef57f996a6127d263cb6684c7b5d64c4d5104`，versionName `0.18.0-p18` / versionCode 19（`verify_apk.py ok:true`），已安装真机完成最终冒烟（版本/阶段 P18/离线降级 14 项/仅用户工程/在线 144 项 ETag 缓存/已清除测试 Key）。主要真机交互在最终构建前的同源 APK 上完成并通过（最终构建差异仅为 ArtTextSupport 忽略 defs/title/filter 等容器、艺术字编辑标题文案与冗余清理）。  
清理：测试工程 `project_413a26883529` 已删除，仅保留用户项目 `project_ac040235aa4d`；测试用素材库 Key 已清除，地址/Host/TLS 恢复默认；adb forward 已移除；应用已强停、logcat 清空；`main` 未动、未 push。

## A. 随包离线素材库与契约

1. 随包 `assets/asset_library/index.json` + 14 素材（overlays 6、art_text 3、fonts 1 Long Cang TTF 子集 2,668,404 B、bgm 1 OGG 12.00s、sfx 3 OGG），总计约 3.10 MB；APK 内确认 15 个 asset_library 文件与 wawoff2 资源。（通过）
2. 离线索引 `GET /api/asset-library/index`（无 Key）返回 `source=offline, degraded=true` 与明确 message，14 项/5 类型；离线内容流图片/SVG/TTF 200 MIME 正确，BGM Range 206 与 `Accept-Ranges: bytes`。（通过）
3. 在线契约按 PC 上游：`GET {base}/index`、`GET {base}/assets/{id}/content`、`GET {base}/asset-types` + Bearer/Host/TLS 选项；未另造契约；服务端无检索路由，检索/分类/分页全在客户端本地。（通过）
4. 文档 `EditingDocument 1.7` 未改；真机草稿经 PC Pydantic 校验 `ok:true, schema_version:1.7, assets:4, sequences:1, tracks:4, items:5, clip_items:2, text_items:1`；正式文档 `ok:true`。（通过）

## B. 在线索引、ETag、流式预览与降级

1. 默认设置：`base_url` 为现有线上地址 `https://8.156.41.171:8443/storyforge/api/v1`、Host `storyforge.starring.asia`、`verify_tls=false`、Key 未配置；APK 内无任何素材库 Key。（通过）
2. 配置用户填写的 Key 后在线索引 144 项（bgm49/fonts36/art_text48/filters6/transitions5），首次约 571ms；第二次请求 ETag 缓存命中（`index_from_cache=true`），客户端可浏览 133 个可导入项（过滤 filters/transitions）。（通过）
3. 在线内容流经本地代理：SVG 200、WOFF2 Range 206（`bytes 0-63/173692`、魔数 `wOF2`）、MP3 Range 206（`bytes 0-63/7223766`）；不把 Key 暴露给 WebView。（通过）
4. 失败降级：base_url 改为不可达 `http://127.0.0.1:1/api/v1` 后刷新索引返回离线库与可读 message「无法连接在线素材库（...），已降级为离线素材库」；无 Key 时提示「未配置素材库访问 Key，已使用离线素材库」；面板显示降级横幅，不白屏不崩溃。（通过）
5. 设置页在线素材库卡片可填地址/Key/Host/TLS；点击「测试连接」返回「连接成功，素材库 Key 有效 · 115 ms」；保存/填入默认/清除 Key 按钮为代码与 API 等价路径验证，未逐一点击 UI。（部分待补测：按钮 UI）
6. 真飞行模式断网未切换；在线导入 60MB/413/415、请求超时、磁盘缓存损坏恢复等边界未逐项真机触发。（待补测）

## C. 客户端本地检索与素材库面板

1. 素材库面板显示在线已连接/ETag 缓存命中横幅、分类 chips（背景音乐 49/字体 36/艺术字 48）、卡片预览（图片/艺术字 SVG/字体字样/音频控件）与分页（6 项/页，共 133 项 23 页）。（通过）
2. 本地关键词搜索「竖排」得到 1 项，分页显示「第 1 / 1 页 · 共 1 项」；清空恢复列表；搜索/筛选/分页无服务端检索请求。（通过）
3. 离线降级时分类 chips 显示背景音乐 1/音效 3/字体 1/艺术字 3/视觉叠加 6，搜索「五角星」命中并导入。（通过）
4. 分页「下一页/上一页」按钮未实际点击（本地分页逻辑与页数显示已验证）。（待补测）

## D. 字体/艺术字/贴纸/音乐导入与落轨

1. 在线字体 WOFF2→TTF（WebView wawoff2）导入：得意黑-SmileySans-Oblique → `fnt_8b2746fe1128`，family `Smiley Sans Oblique`，ttf 2,644,032 B，library `fonts_8206a9df69ef` 保留，落 `assets/fonts/`；字体内容流 200 `font/ttf`；重复导入 `already_imported=true` 同 font id。（通过）
2. 本机字体 multipart 上传：7,344 B Long Cang 子集 201 登记 `fnt_1d7181553fbf`（library=null，family Long Cang）；非法字体 `bad.ttf` 422 `EDITING_LIBRARY_INVALID` 可读中文且无残留；原生文件选择器 UI 未实际点击。（部分待补测：文件选择器 UI）
3. 离线字体 Long Cang 导入（`fnt_ada4ca9db9d0`，library `fonts_af8991fa3130`）；文字样式面板显示系统/项目字体，选择后预览字体生效，应用后文字 `style.font={family:"Long Cang",asset_id:"fnt_ada4ca9db9d0"}`。（通过）
4. 在线艺术字「竖排国风-Vertical」导入（`art_text_071f6efec1aa`，SVG 1012 B，7 槽位+缺失字体 warnings 5），「添加艺术字」落 overlay（asset_id=null、art_text 模板/槽位、3000ms）；槽位编辑 春→新 应用后工作台 slots 更新并刷新预览/导出；重复导入返回 already_imported；投影 `asset_type=art_text`。（通过）
5. 在线 BGM「Stoic Morning」导入（2,587,456 B、duration 155.51s→155510ms、license CC BY 4.0）并「加入音频轨」生成 A1 0–6000ms 片段。（通过）
6. 离线贴纸「金色五角星」PNG 38,619 B 导入并「添加贴纸」生成 overlay 3000–6000ms，`asset_type=image`，与艺术字不重叠。（通过）
7. 失败无半成品：离线不存在素材 404 `ASSET_LIBRARY_ASSET_NOT_FOUND`；在线不可达时导入未导入过的在线 art_text 返回 502 `ASSET_LIBRARY_UNAVAILABLE`，导入前后素材数 4→4 且 ID 集一致。（通过）
8. 当前线上索引无 overlays/sfx 类型；在线贴纸/音效导入未真机实测；在线字体转换后的 Canvas 字形渲染/导出未单独对拍；在线 48 个艺术字模板的 SVG 子集覆盖未逐一验证。（待补测/范围限制）

## E. 模式切换与持久化

1. 强停重启后本地端口 45969→42573，草稿 `drf_dd3fb6595099`、字体 3、素材 4、时间线条目 5 均保留；素材库设置 Key 仍为已设置；在线索引 ETag 缓存命中 144 项；原生预览 READY、error=null。（通过）
2. 测试工程已删除，仅剩用户项目 `project_ac040235aa4d`；测试 Key 已清除，默认地址/Host/TLS 恢复；模型用途配置未被修改；adb forward 移除、应用强停、logcat 清空。（通过）

## F. 预览与导出对拍

1. 导出 `rnd_9a55c1708249`（`bgm:false, subtitles:true, quality:standard, draft_id=drf_dd3fb6595099`）成功、`warnings=[]`、1,573,606 B；ffprobe H.264 1280×720 15fps 90 帧 6.000s + AAC 44100Hz 单声道 261 帧，容器 6.041497s。（通过）
2. 原生预览 seek 1000/4000ms 均 READY、positionMs/lastFramePtsMs/lastSeekResultPtsMs 对应 1000/4000、error=null、duration 6000ms。（通过）
3. 设备整屏截屏对齐预览区域（x=36,y=692,1370×770→1280×720）vs 导出抽帧：1.0s mean_abs=34.572/p95=117/luma_corr=0.8414；4.0s mean_abs=33.402/p95=117/luma_corr=0.8578；拼图核对 1.0s 艺术字（含改后「新」）、项目字体文字「点击编辑文字」、基础视频一致，4.0s 金色五角星贴纸与基础视频一致，艺术字/文字按时间窗消失；差异与设备显示色彩变换一致，本期未做 8 色 LUT 补偿。（通过；未 LUT 补偿）
4. 未做 PC resvg/PC 参考视频抽帧对拍；未测 BGM 音频与源音频波形相关性/包络；仅 2 个时间点。（待补测）

## G. 构建与最终 APK

1. 全量单测 **199/199**（新增 17：ArtText 5/Font 3/LibrarySupport 6/LibraryEditing 3）；两套 `vue-tsc` exit 0；PC Pydantic 校验草稿与正式文档 `ok:true`。（通过）
2. 干净构建 APK `0.18.0-p18` / versionCode 19：56,932,318 B（54.29 MiB），SHA-256 `637da0996f82f4a788ee5384a64ef57f996a6127d263cb6684c7b5d64c4d5104`，`verify_apk.py ok:true`；包内 asset_library 15 文件、wawoff2 2 文件、web index 存在。（通过）
3. 最终 APK 已安装真机冒烟：版本/阶段 P18、无 Key 离线降级 14 项、仅用户工程、填 Key 在线 144 项 ETag 缓存命中、随后清除 Key。（通过）

## H. 已知限制/待补测

- 在线艺术字仅轻量 SVG 子集（rect/circle/ellipse/line/text/g，fill/opacity/text-anchor/letter-spacing/translate/scale），不支持 path/rotate/matrix/文本描边/滤镜/mask/渐变；部分在线模板会丢失路径/滤镜/描边效果；未做 PC resvg 参考帧对拍。
- 在线 filters/transitions 不在素材库面板/导入范围；当前线上无 overlays/sfx，在线贴纸/音效未真机；在线字体转换后 Canvas 字形渲染未单独导出对拍；WOFF 不支持；本机字体文件选择器 UI 未点击。
- 预览/导出未做 8 色 LUT 补偿，仅 2 时间点，无 PC 参考视频对拍；BGM 音频波形相关性未测。
- 真飞行模式未切换；在线导入 60MB/413/415、超时、索引/缓存损坏恢复等边界未逐项真机；分页上下页与设置保存/填入默认/清除 Key 的 UI 按钮未逐一点击（对应 API 已验证）。
- 仅 Xiaomi 23117RK66C / Android 16 横屏验证；P13 转场 v2 按约定跳过。
