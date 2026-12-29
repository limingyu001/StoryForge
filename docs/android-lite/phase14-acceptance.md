# P14 导出增强与封面真机验收清单（已完成）

设备：Xiaomi 23117RK66C（manet），Android 16 / API 36（serial 11ada726）。验收过程未修改 `model_settings.enc`；结束删除全部测试项目（仅保留用户项目 `project_ac040235aa4d`）；恢复 `screen_off_timeout=600000`、`svc power stayon false`，移除 adb forward/reverse，强停应用，清空 logcat；删除设备相册测试文件、推入图片与 `ui.xml`；本地忽略目录 `android/dist/p14-test` 移至回收站；`main` 未动，未 push。  
执行状态：**2026-12-29 已在设备 11ada726 完成下列全部可执行项**，实测数据见 `phase14-report.md` 第 3–4 节；未覆盖项见第 E 节。

最终验收 APK：`android/dist/StoryForge-Android-Lite-debug.apk`，53,994,325 bytes（51.49 MiB），SHA-256 `950d948f056033597999db84150e79683d6f61c0da610cdf4c2faac5203691b2`，versionName `0.14.0-p14` / versionCode 15（`verify_apk.py ok:true`），已安装真机并完成最终 UI 导出 `rnd_be8a2cfa15e1`。

## A. 导出面板、画质/码率、区间与封面

1. 打开工作台导出面板：标题「导出 720p」，显示 1280×720 · 30 fps、画质标准（自动 3.0 Mbps）/高质量（自动 3.8 Mbps）、码率自动/2.0/3.0/4.0/6.0 Mbps、整条/区间导出、封面不设置/首帧/当前播放头/素材图、历史 3 条（封面缩略图绿/蓝/红）、面板可滚动（内容 1274/621 CSS）。（通过）
2. 区间校验：开始 5 / 结束 1 显示错误「结束时间必须大于开始时间（00:05–00:01）」且开始按钮 disabled；恢复 1–5 后摘要「高质量 · 6.0 Mbps · 00:01–00:05 · 预计 3.0 MB」、按钮可用。（通过）
3. 播放头：时间线滚到 2s（预览 positionMs=2000、lastSeekResultPtsMs=2000、工具栏 00:02 / 00:06），重开面板显示「当前播放头（00:02）」与提示「将从成片 00:02 处抽取画面」；「从播放头开始」→ 开始 2/结束 6，「到播放头结束」→ 2/2.001（合法无错误）。（通过；验收中修复未选中时标签固定 00:00，并在最终 APK 复测）
4. 素材图：项目图片素材 `green.png` 点击后调用 from-asset，预览 800×600 加载成功无错误；「从相册选择图片」打开系统图片选择器（`com.android.photopicker/.hyper.HyperMainActivity`），选择推入相册的绿色图片并确认后返回 App，上传生成 `cvr_feb7a43a0bd6` 且预览 800×600 加载成功无错误。（通过）
5. UI 组合导出：高质量 + 6.0 Mbps + 区间 1–5s + 素材图 `green.png`；导出中开始按钮「导出中…」disabled、出现取消按钮、画质/区间/封面选项 disabled；约 1.8s 完成，历史 3→4，任务 `rnd_8cc0966211eb`（high 6000、1000–5000、511,888 B、duration_ms 4010、warnings=[]），4.033s/120 帧/1280×720/30fps，t=0.2/1.9s 红、t=2.2/3.9s 蓝，cover 绿色 1280×720。（通过）

## B. 接口、契约与校验

1. 18 类非法 `POST /renders` 全部 422 `RENDER_OPTIONS_INVALID` 且任务数不变（quality/宽高/宽高比/奇数/fps/码率/start/end/start>=end/区间为空/cover 各类）。（通过，见报告 4.2）
2. 封面接口：非法字节 422 `COVER_INVALID`；`green.png` multipart 上传 201 `cvr_f6cf806abc01`；from-asset 传视频素材 422 `COVER_INVALID`；from-asset 图片素材成功。（通过）
3. 删除：不存在 404；运行中 DELETE 409 `RENDER_ACTIVE`；完成后 DELETE 204、再次 GET 404、设备上成片与封面文件删除。（通过）
4. PC Pydantic 校验（`validate_editing_document.py`）：两个真机测试工程文档均 `ok:true, schema_version:"1.7"`（A assets 3 / tracks 2 / items 2 / clips 2；B assets 1 / tracks 2 / items 1 / clips 1）。（通过）
5. 单元测试 **116/116**（既有 91 + 新增 25：ExportOptionsSupportTest 13、ExportRangeSupportTest 11、CoverGeneratorMathTest 1）；`vue-tsc -p tsconfig.android.json --noEmit` 与 `npm run type-check` 均 exit 0；`build_android.ps1 -Clean` 干净构建 `verify_apk.py ok:true`。（通过）

## C. 导出对拍（ffprobe + 抽帧）

1. 整条标准 3000k + 首帧封面 `rnd_11547ff0e8fe`：566,981 B、duration_ms 6010、warnings=[]；1280×720 H.264 30fps 180 帧 6.033s + AAC 191,706 bps；t=0.1/2.8s 红 [237,49,28]，t=3.2/5.8s 蓝 [24,70,230]；cover.jpg 6,162 B 1280×720 红 [238,49,31]。（通过）
2. 区间 2000–4000 + 封面绝对 3500ms `rnd_dcaf9e540f63`：456,805 B、duration_ms 2010；1280×720 30fps 60 帧 2.033s + AAC 191,710 bps；t=0.1/0.9s 红，t=1.2/1.9s 蓝；cover 蓝 [26,69,230]。（通过）
3. 整条高质量 3750k + 项目图片素材封面 `rnd_11f2d38ae4d6`：566,971 B、duration_ms 6010、quality high/bitrate 3750；1280×720 30fps 180 帧；cover.jpg 1280×720 绿 [30,189,32]。（通过）
4. 图案视频码率对比：标准自动 3000 `rnd_676f46885b4c` 2,296,044 B / 视频 3,596,938 bps / 总 4,554,060 bps；显式 6000 `rnd_221133e12dbe` 2,997,931 B / 视频 5,000,712 bps / 总 5,946,209 bps（均 1280×720 30fps 120 帧 4.033s、AAC 191,707 bps、warnings=[]）。（通过；实际值受编码器码率控制不等于请求值）
5. UI 组合导出 `rnd_8cc0966211eb`：511,888 B、high 6000、1000–5000；4.033s 120 帧 1280×720 30fps + AAC 191,707 bps；t=0.2/1.9s 红、t=2.2/3.9s 蓝；cover 绿色 1280×720。（通过）
6. 最终干净 APK 通过 UI 导出 `rnd_be8a2cfa15e1`：566,971 B、duration_ms 6010、warnings=[]；6.033s 180 帧 1280×720 30fps；t=0.1s 红、t=3.2s 蓝；cover 红 1280×720。（通过）

## D. 历史、分享、保存与清理

1. 回看：首条「回看」→ 按钮变「收起」，内嵌 video `src=/api/projects/.../renders/.../file?v=...`，readyState=4、duration=4.033401、error=null。（通过）
2. 分享：提示「已打开系统分享面板」，`mCurrentFocus=com.android.intentresolver/com.android.intentresolver.ChooserActivity`，返回键关闭。（通过）
3. 保存到相册：提示「已保存到相册 Movies/StoryForge」，设备生成 `/sdcard/Movies/StoryForge/StoryForge_rnd_8cc0966211eb.mp4`（511,888 B，与成片一致）。（通过）
4. UI 删除：点击首条「删除」→ 历史 4→3、首条变为 `rnd_11f2d38ae4d6`、状态卡同步、提示「已删除导出记录」；API 任务 3 条；设备上被删任务 mp4/封面已清除。（通过）
5. 清理：共享测试项目 2 个已删除，仅剩 `project_ac040235aa4d`；相册测试文件、`/sdcard/Pictures/P14-green.png`、`/sdcard/ui.xml` 已删；设备设置恢复；adb forward 移除；应用强停；logcat 清空；本地 `android/dist/p14-test` 已回收；`main` 未动；按约定提交且未 push。（通过）

## E. 未验证/待补测

- 自定义分辨率成功导出（API 支持、CompositionBuilder 宽高覆盖已实现，仅验证非法/宽高比拒绝，未真机导出成功对拍）；自定义 fps 实际输出（Media3 1.11.2 `VideoEncoderSettings` 无 `setFrameRate`，未强制帧率；真机均为 30fps/720p）；UI 不暴露分辨率/帧率。
- 实际码率与请求值偏差（c2 编码器；仅验证方向/量级），不同机型/素材未验证。
- 区间导出与转场/关键帧/变速曲线/音频包络/文字/贴纸的组合真机对拍（切片逻辑仅单测覆盖）；真实有声素材区间音频对拍。
- 封面写入 MP4 attached_pic 流、导出前帧封面预览、32MB 超大图/HEIC/EXIF 旋转/JPEG/WebP 真机封面导出。
- 旧版 P12 任务 JSON 真机读取兼容（字段默认值已实现但未构造旧文件验证）；上传 `covers/cvr_*.jpg` 的孤儿封面回收；删除二次确认。
- 系统分享目标 App 实际接收成片；保存到相册重复保存策略；portrait/square、其他 GPU/Android 版本、长工程、导出中杀进程恢复区间/封面等场景。
- 导出面板打开时原生预览 detach（现有 sheet 避让逻辑），不能边看预览边调整封面/区间；如产品要求保留预览，需调整面板高度或交互。
