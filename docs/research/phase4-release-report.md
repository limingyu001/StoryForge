# 阶段四报告：Electron 安全壳、Windows 安装包与本机验收

> 日期：2026-12-23 · 版本：0.1.0 · 状态：本机实现与测试完成；**干净 VM 与 Defender/SmartScreen 实测待用户执行**（清单见 `docs/release/vm-acceptance-checklist.md`）。
> 本报告不包含任何真实密钥明文。
> 后续状态注记（文档审查更新）：本报告的产物路径、大小、SHA256、扫描项与脚本/Electron 实现核对一致；文中测试通过数（621 / 346）与性能数据为报告时点记录，本轮未复跑；**干净 VM 与 Defender/SmartScreen 实测仍未执行（未验证）**，`docs/release/vm-acceptance-checklist.md` 仍为空白。

## 1. 交付产物

| 项目 | 值 |
| --- | --- |
| 安装包路径 | `build/phase4/release/StoryForge-Setup-0.1.0.exe`（绝对路径 `E:\Project\claude\Storyforge\main\build\phase4\release\StoryForge-Setup-0.1.0.exe`） |
| 安装包大小 | 455,206,690 字节（434.1 MiB） |
| 安装包 SHA256 | `3f230150dcba92c15a4017906849129564dab3479758859395636925da1630a7` |
| 未打包目录 | `build/phase4/electron-dist/win-unpacked/`（4395 文件，1101.1 MiB） |
| stage 资源 | `build/phase4/stage/`（3593 文件，763,652,819 字节 ≈ 728.3 MiB） |
| 打包报告 | `build/phase4/package-report.json` |
| 扫描报告 | `build/phase4/scan-report.json`（32 项检查全部通过） |
| 打包说明 | `docs/release/windows-packaging.md` |
| VM 验收清单 | `docs/release/vm-acceptance-checklist.md` |

安装包未做代码签名；`StoryForge.exe` 已写入产品元数据（ProductName=StoryForge、FileVersion=0.1.0、CompanyName=StoryForge、自定义图标），仅跳过签名。

## 2. 阶段四改动文件

### 新增

- Electron 壳：`electron/package.json`、`electron/package-lock.json`、`electron/.npmrc`、`electron/electron-builder.yml`、`electron/main.js`、`electron/preload.js`、`electron/assets/icon.png`、`electron/assets/icon.ico`。
- 打包与扫描：`scripts/package-windows.mjs`（一键打包/缓存/组装/扫描/NSIS）、`scripts/verify_package.py`（产物完整性、哈希、密钥/用户数据/开发机路径、运行时导入与 FFmpeg 能力扫描）。
- 根目录：`package.json`（`npm run package`）、`VERSION`（`0.1.0`，与 `electron/package.json` 版本一致性校验）。
- 后端：`backend/app/core/runtime_control.py`（退出回调注册）、`backend/tests/test_token_shutdown.py`（token/退出 3 项测试）。
- 文档：`docs/release/windows-packaging.md`、`docs/release/vm-acceptance-checklist.md`、`docs/research/phase4-release-report.md`。

### 修改

- `backend/app/main.py`：`STORYFORGE_API_TOKEN` 中间件保护全部 `/api`（`X-StoryForge-Token` 头或 HttpOnly SameSite=Strict cookie `storyforge_token`）；`GET /?token=<token>` 校验后设置 cookie 并 302 到 `/` 去除 URL token；未设置环境变量时保持开发/测试开放。
- `backend/app/api/routes/system.py`：新增 `POST /api/system/shutdown`（仅桌面入口启用，受 token 保护）。
- `backend/desktop_entry.py`：改用 `uvicorn.Config` + `Server`，注册 `should_exit` 回调以支持优雅关闭；仍只绑定 `127.0.0.1` 单 worker。
- `backend/app/core/config.py`：`analysis_python` 支持绝对路径（指向包内 `resources/runtime/python.exe`）。
- `backend/analysis_engine/storyforge/config.py`：`FFMPEG_BIN`/`FFPROBE_BIN`/`STORYFORGE_CED_CLI`/`STORYFORGE_CED_MODEL`/`STORYFORGE_VAD_MODEL` 环境变量覆盖。
- `.gitignore`：忽略 `electron/.install-hash`、`electron/dist/`（`build/` 已在忽略中）。

## 3. Electron 壳实现要点

- **安全基线**：`nodeIntegration: false`、`contextIsolation: true`、`sandbox: true`、`webSecurity: true`、`webviewTag: false`；preload 只暴露 `storyforgeDesktop.getVersion` 与受限的 `openExternal`（仅 https）。导航与新窗口限制为仅 `http://127.0.0.1:<backendPort>`，外部链接交给系统浏览器；仅允许本地 origin 的 `media` 权限；HTTP 响应注入 CSP；只通过 HTTP 访问后端。
- **启动流程**：单实例锁（第二实例聚焦已有窗口）→ 解析 `%APPDATA%\StoryForge\app-config.json`（首启原生对话框选择默认目录或其他目录并写入配置；非法路径/不可写/程序目录内均拒绝）→ 选择端口（优先 `127.0.0.1:17860`，被占用则取空闲端口）→ 生成 32 字节随机 hex token → 以统一运行时 `resources/runtime/python.exe` 启动 `resources/app/backend/desktop_entry.py`，注入数据目录、端口、token、FFmpeg/ffprobe/resvg、分析引擎、字体、`RENDER_VIDEO_ENCODER=h264_mf` 等绝对路径环境变量 → 带 token 轮询 `/api/health`（最长 90s）→ 打开窗口加载 `/?token=...`。
- **退出清理**：关闭主窗口默认隐藏到托盘；托盘支持显示主窗口/重启后端/退出；退出时先 `POST /api/system/shutdown`（带 token），等待最多 5s，必要再对后端进程树 `taskkill /PID /T /F`。

## 4. FFmpeg 选型与 h264_mf 对比

- 采用现成 **BtbN LGPL 9.1** 构建，不自编。zip：`ffmpeg-n9.1-latest-win64-lgpl-9.1.zip`，SHA256 `deddaed10b3f66826c37fb1cebbee54269f0657255f9317a55a67318449b0737`；解压 `ffmpeg.exe` SHA256 `7fbe032ef8f8dfde7f0f69a3880b8b1d5c022464173a4337ef56639ef8d2619f`、`ffprobe.exe` SHA256 `4946b6a1cf609a8c8ba9ea9f93cbf9aa5c66fc203f29a30e5284595f936a3f1b`；版本 `ffmpeg version n9.1-55-g7b14643730-20261222`。构建配置不含 `--enable-gpl`/`--enable-nonfree`/`--enable-libx264`，包含 `h264_mf`、`libopenh264`、`aac`、`mjpeg`、`png` 及全部必需滤镜。
- 渲染测试：`FFMPEG_BIN/FFPROBE_BIN` 指向 LGPL、`RENDER_VIDEO_ENCODER=h264_mf` 运行 `backend/tests/test_editing_render.py` 通过；Electron 打包环境默认注入 `RENDER_VIDEO_ENCODER=h264_mf`（开发/测试默认仍为 libx264，未改后端默认）。
- 质量/码率对比（真实样本 12s、720p30、3000k maxrate 3450k bufsize 6000k）：

| 编码器 | 文件大小 | 码率 | 耗时 |
| --- | --- | --- | --- |
| libx264 veryfast | 4,878,047 B | 3252 kbps | 0.94s |
| h264_mf | 4,917,535 B | 3278.4 kbps | 0.69s |

h264_mf 相对 libx264：SSIM All **0.992661**、PSNR 平均 **48.16 dB**、体积约为 100.8%。结论：差别不大、可用，未切换 GPL 构建。

## 5. 产物扫描结果

`build/phase4/scan-report.json`：**PASS，32 项检查，0 失败**；扫描对象 stage 3593 文件 / 763,652,819 字节；秘密值全量比对（`secret_values_checked=4`，从 `storage/model_settings.json`、`backend/analysis_engine/api_keys.json`、`backend/.env` 内存读取真实密钥值，不输出明文，全部未出现在 stage）。

覆盖项：

- 必需文件 19 项 + 固定 SHA256 5 项（Silero VAD、CED 模型、ffmpeg、ffprobe、OFL 字体）。
- 禁止文件/用户数据：无 `.env`、`api_keys.json`、`model_settings.json`、`.venv`、`__pycache__`、`node_modules`、`.git`、视频/数据库/项目数据；无项目开发路径 `E:\Project\claude\Storyforge\main` 与本机用户路径 `C:\Users\lmy53`。
- 运行时 `python312._pth` 正确包含 `site-packages`、`..\app\backend`、`..\app\analysis_engine`、`import site`；真实运行时 import 探针输出 `runtime-ok`（`PYTHONDONTWRITEBYTECODE=1`，不污染 stage）。
- FFmpeg：无 GPL/nonfree 标志、版本 9.1、必需滤镜全部存在、`h264_mf`/`aac`/`mjpeg`/`png` 编码器存在。

扫描过程中处理的问题（已固化到脚本）：

1. `runtime/site-packages/bin` 的 pip 控制台脚本包装器内嵌开发机 Python shebang，且运行时不需要 → 打包时删除该目录。
2. `ced-cli.exe` 内嵌 15 处编译期断言源路径 `C:\Users\lmy53\Desktop\temp\ced.cpp\...` → 打包时对 stage 副本做等长替换（`ced.cpp\` + 零填充），不修改仓库源文件与程序逻辑。
3. 扫描探针不写 `.pyc`，打包前递归清理 `__pycache__`/`.pyc`。
4. 密钥采集改为路径感知，只采信真正密钥字段的值并跳过 `env:` 引用/短占位符；通用正则仅扫项目自身文件，第三方库文档字符串中的示例 PostgreSQL URL 不再误报；真实密钥值仍全量比对。
5. 扫描脚本中未预编译的开发机路径正则在首次运行时导致 `AttributeError`，已修复为预编译字节正则。
6. 说明：`resvg.exe` 与部分上游预编译 `.pyd` 含 CI 构建路径 `C:\Users\runneradmin`（上游 GitHub runner），不属于本开发机路径或用户数据，未在拦截范围内。

## 6. 本机实测结果

测试环境：Windows 11（10.0.22631 x64）、Node 24.21.0、npm 11.19.0；宿主机 Defender 实时保护关闭、无可用 VM 工具，因此 **未在本机验证 Defender/SmartScreen 与干净虚拟机**。

### 6.1 构建与缓存

- 首次冷构建（阶段四）：前端构建 19.6s、统一运行时组装+安装依赖 69.8s、stage 约 1.8s、扫描 7.9s、首次 electron-builder 107.3s。
- 缓存命中构建（最终交付）：Electron 依赖 0s、运行时 0s（lock 未变）、stage 1.1s、扫描 9.3s、electron-builder 77.8s；三个阶段缓存均命中。

### 6.2 未打包版与首次启动 / 端口回退

使用隔离的临时 `APPDATA`/`LOCALAPPDATA` 与数据目录，`STORYFORGE_SMOKE_TEST=1` 自动记录并退出：

| 场景 | 端口 | 数据目录/配置 | 健康检查 | 页面 | 安全自检 | 退出 |
| --- | --- | --- | --- | --- | --- | --- |
| 未打包版（已有配置） | 17860 | 指定临时数据目录 | `status=ok`（database/storage ok） | `/ `，标题「主页 · StoryForge」，截图成功 | 无 token health=401、data-dir=401；带 token data-dir=200；cookie 存在、HttpOnly=true、SameSite=strict | 进程 exit 0；日志显示后端优雅关闭（`Finished server process`），无残留 Python |
| 首次启动（无配置、无数据目录） | 17860 | 自动使用 `%LOCALAPPDATA%\StoryForge` 并写入 `%APPDATA%\StoryForge\app-config.json` | ok | 标题正常、截图成功 | 同上全部通过 | exit 0 |
| 端口回退（先用 TcpListener 占用 17860） | **5269** | 指定临时数据目录 | ok | 标题正常、截图成功 | 同上全部通过 | exit 0 |

- 应用内地址最终为 `http://127.0.0.1:<port>/`（无 `?token=`），token 已通过 302 换为 HttpOnly Cookie；`launcher.log` 未记录 token。
- 页面截图确认为 StoryForge 首页（故事墙、侧栏、无 Key 引导条「尚未配置模型 API Key，AI 功能不可用；本地剪辑与导出可正常使用。 去设置」）。
- 已实现日志/自检：`launcher.log` 中启动自检全部 `[OK]`（data_dir、model_settings、frontend_dist、analysis_engine、analysis_config、ffmpeg、ffprobe、resvg、ced_cli、ced_model、vad_model）。

### 6.3 安装包静默安装 / 已安装版运行 / 卸载

- 静默安装 `StoryForge-Setup-0.1.0.exe /S`：退出码 0；安装到 `%LOCALAPPDATA%\Programs\StoryForge`；桌面与开始菜单快捷方式创建成功；`StoryForge.exe` 元数据为 StoryForge / 0.1.0，安装目录含 `resources/{app,bin,runtime,app.asar,THIRD_PARTY_NOTICES.txt,elevate.exe}`。
- 已安装版冒烟：进程 exit 0；端口 17860；健康检查 ok；标题「主页 · StoryForge」；截图成功；无 token health=401、data-dir=401；带 token data-dir=200；cookie HttpOnly/SameSite=strict；无残留进程。
- 静默卸载：启动器退出后等待 `Un_A.exe` 异步完成，约 10s 后确认安装目录、开始菜单与桌面快捷方式均已移除；用户数据目录按设计保留（本次使用临时目录）。

### 6.4 自动化测试

- 后端：`build/phase2/runtime-venv/Scripts/python.exe -m pytest backend/tests -q` → **621 passed**（2 warnings，141.27s）。
- 前端：`npm test -- --run` → **42 个测试文件、346 个测试通过**（6.83s）。
- 渲染编码器 h264_mf 测试：`backend/tests/test_editing_render.py` 通过。

## 7. 未验证项与已知风险

1. **SmartScreen / Defender 实测未做**：宿主机无 VM 工具且 Defender 实时保护关闭；未签名 NSIS 安装包在干净 VM 的提示文本、处理方式与 Defender 检测结果需按 `docs/release/vm-acceptance-checklist.md` 由用户实测填写。
2. **首启对话框「选择其他目录…」的交互路径未自动化**：本机 smoke 模式走的是自动确认默认目录分支；原生对话框按钮与选目录流程列入 VM 清单第 4 项。
3. **未做代码签名**：安装包与 exe 均为未签名状态，SmartScreen 可能提示「未知发布者」；分发说明需告知用户。
4. **CED 音频事件模型许可证未知**：`ced-cli.exe` 与 `ced-base-f16.gguf` 按原样打包，许可条款未随上游提供，风险已记录在 `THIRD_PARTY_NOTICES.txt` 与发布方案中。
5. **h264_mf 与 libx264 存在轻微视觉差异**：SSIM 0.9927、PSNR 48.16 dB、体积约 100.8%，已确认可用；导出后建议在 VM 清单第 10 项实测真实素材画质/兼容性。

## 8. 结论

阶段四的 Electron 安全壳、统一资源组装、固定 LGPL FFmpeg、产物扫描、一键打包脚本与说明文档、本机安装/运行/卸载实测均已完成并通过；当前最终安装包为 `build/phase4/release/StoryForge-Setup-0.1.0.exe`，SHA256 `3f230150dcba92c15a4017906849129564dab3479758859395636925da1630a7`。等待用户在干净 VM 完成 Defender/SmartScreen 与清单逐项验收后最终确认。
