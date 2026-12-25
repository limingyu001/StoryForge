# StoryForge Windows 打包说明

> 适用版本：0.1.0 · 最后更新：2026-12-23
> 打包入口：仓库根目录的 `npm run package`（等价于 `node scripts/package-windows.mjs`）。
> 验证状态：打包脚本、扫描项与 0.1.0 安装包产物/报告已有记录（见 `docs/research/phase4-release-report.md`）；**干净虚拟机安装/首启/导出、Defender 与 SmartScreen 尚未实测验证**，见 `docs/release/vm-acceptance-checklist.md`。

## 1. 一条命令做什么

在仓库根目录执行：

```powershell
npm run package
```

脚本按固定顺序完成：

1. **版本号同步与 Electron 依赖缓存检查**：先读取根 `VERSION.txt` 作为唯一版本来源（缺失时回退 `electron/package.json`），自动把 `electron/package.json` 与 `electron/package-lock.json` 的顶层 `version` 同步为同一值（无需手动改两处）。随后比较 `electron/package.json` + `electron/package-lock.json` 的依赖内容哈希（忽略 `version` 字段，marker：`electron/.install-hash`），未变化直接复用 `electron/node_modules`；仅升级版本号不会触发 `npm install`。
2. **前端构建**：在 `frontend/` 执行 `npm run build`（`vue-tsc --noEmit && vite build`），产物进入 `frontend/dist`。
3. **统一 Python 运行时缓存检查**：比较 `backend/requirements-lock.txt` 的 SHA256 与 Python embeddable zip 的 SHA256（marker：`build/phase4/stage/runtime/.package-cache.json`），未变化直接复用。
4. **资源组装（stage）**：重建 `build/phase4/stage/app` 与 `stage/bin`，按白名单复制后端、模型网关、分析引擎入口/源码/模型/CED、前端 `dist`、素材库种子、字体、FFmpeg/ffprobe/resvg 与第三方声明 `THIRD_PARTY_NOTICES.txt`；同时清理 `site-packages/bin` 与 `__pycache__`，并抹除 `ced-cli.exe` 内编译期断言路径（只改 stage 副本，不动仓库源文件）。
5. **产物扫描**：执行 `scripts/verify_package.py`，输出 `build/phase4/scan-report.json`；任一检查失败会中止，不会继续生成安装包。
6. **NSIS 安装包**：在 `electron/` 执行 `npx --no-install electron-builder --win nsis --x64 --config electron-builder.yml`（设置 `CSC_IDENTITY_AUTO_DISCOVERY=false` 跳过签名自动发现），输出目录 `build/phase4/electron-dist/`。
7. **发布归档与报告**：复制安装包到 `build/phase4/release/`，写入 `build/phase4/package-report.json`（版本、安装包 SHA256/字节数、stage 统计、缓存命中、各阶段耗时）。

产物位置：

| 产物 | 路径 |
| --- | --- |
| 安装包 | `build/phase4/release/StoryForge-Setup-<version>.exe` |
| 未打包目录（排错用） | `build/phase4/electron-dist/win-unpacked/` |
| 打包报告 | `build/phase4/package-report.json` |
| 扫描报告 | `build/phase4/scan-report.json` |
| 组装中间目录 | `build/phase4/stage/` |
| 下载缓存 | `build/phase4/cache/`（Python embeddable zip、FFmpeg LGPL zip、Noto 字体） |

`build/` 已被 `.gitignore` 忽略，所有中间产物与发布文件都不会进入 Git。

## 2. 环境与前置条件

- Windows 10/11 x64，PowerShell 与 `curl.exe` 可用。
- Node.js 24+ / npm 11+（前端与 Electron 构建）。
- 宿主机 `python`（3.12.4）在 PATH 中：用于向 embeddable 运行时 `pip install --target` 与执行扫描探针/解压 FFmpeg zip。
- 首次运行需要网络访问：npmmirror（Electron 依赖/二进制/electron-builder NSIS 工具）、阿里云 PyPI 镜像（运行时 site-packages）、jsDelivr（OFL 字体）、GitHub 代理镜像（固定版本 BtbN FFmpeg zip）。下载完成后都走本地缓存。
- 不需要安装 Visual Studio / Rust / Java；安装包不需要管理员权限（每用户安装）。

## 3. 常见改动该跑什么、预计耗时

以下是本机（Windows 11，Node 24，缓存已存在）的实测/估算耗时；首次下载和冷构建会更久。所有场景最终都应执行 `npm run package` 生成可分发安装包。

| 改动内容 | 示例文件 | 建议命令 | 实际步骤与预计耗时（本机） |
| --- | --- | --- | --- |
| 只改前端 | `frontend/src/**` | `npm run package` | 前端构建 ~20s + stage ~1–2s + 扫描 ~8s + electron-builder ~90–110s，合计约 **2 分钟**。只想验证构建与扫描可用 `node scripts/package-windows.mjs --skip-installer`（约 30s，不产出安装包）。 |
| 只改后端 / 引擎 Python 源码 | `backend/app/**`、`backend/model_gateway/**`、`backend/desktop_entry.py`、`backend/analysis_engine/storyforge/**` | `node scripts/package-windows.mjs --skip-frontend`（或 `npm run package`） | runtime、FFmpeg、Electron 依赖全部命中缓存：stage ~1–2s + 扫描 ~8s + electron-builder ~90s，合计约 **1 分 45 秒**；加前端构建约 **2 分钟**。 |
| 只改 Electron 壳 | `electron/main.js`、`electron/preload.js`、`electron/electron-builder.yml` | `node scripts/package-windows.mjs --skip-frontend` | 同上约 **1 分 45 秒**（Electron 依赖缓存命中）。 |
| 改 Python 依赖 | `backend/requirements.txt`、`backend/requirements-lock.txt` | 先更新 lock 文件，再 `npm run package` | lock SHA256 变化会触发重新解压 embeddable Python 并 `pip install --no-deps --target site-packages -r backend/requirements-lock.txt`（约 70s，走阿里云镜像），随后扫描与 electron-builder，合计约 **3–3.5 分钟**。强制重装可加 `--rebuild-runtime`。 |
| 改 Electron 依赖 | `electron/package.json`、`electron/package-lock.json` | `npm run package` | 依赖哈希变化会触发 `npm install`（npmmirror）；如果 `electron.exe` 缺失，脚本会再用 `ELECTRON_MIRROR=https://npmmirror.com/mirrors/electron/` 运行 `install.js`。耗时取决于网络。 |
| 升级 FFmpeg / 字体 / 固定组件 | 固定版本常量 | 更新 `scripts/package-windows.mjs` 中 URL+SHA256 与 `scripts/verify_package.py` 中 `EXPECTED_SHA256`，删除对应 `build/phase4/cache/` 子目录后重新 `npm run package` | 重新下载并校验固定 SHA256；扫描会再次校验哈希、LGPL 配置、版本、滤镜与编码器。 |
| 只验证组装与扫描（不打安装包） | — | `node scripts/package-windows.mjs --skip-installer` | 约 10–12s（含前端构建约 30s），产出 `stage/` 与 `scan-report.json`。 |
| 版本号升级 | 仅 `VERSION.txt` | 修改根 `VERSION.txt`（如 `0.4.0`）后 `npm run package` | 脚本自动同步 `electron/package.json` 与 `electron/package-lock.json` 的版本号，并用于安装包文件名、`app.getVersion()` 与报告；无需再手动改第二处。 |

### 脚本参数

| 参数 | 作用 |
| --- | --- |
| `--skip-frontend` | 跳过前端构建，复用现有 `frontend/dist`。 |
| `--skip-installer` | 完成 stage 组装与扫描后停止，不运行 electron-builder。 |
| `--skip-scan` | 跳过 `verify_package.py`（不建议用于发布）。 |
| `--rebuild-runtime` | 忽略运行时缓存标记，强制重新解压并安装 site-packages。 |

## 4. 缓存策略

| 缓存 | 位置 | 命中条件 | 失效/重建方式 |
| --- | --- | --- | --- |
| Electron 依赖 | `electron/node_modules` + `electron/.install-hash` | `electron/package.json` 与 `package-lock.json` 哈希一致且 `electron.exe` 存在 | 改 Electron 依赖或删除 marker |
| 统一 Python 运行时 | `build/phase4/stage/runtime` + `.package-cache.json` | `backend/requirements-lock.txt` SHA256 与 embeddable zip SHA256 一致 | 改 lock 或加 `--rebuild-runtime` |
| FFmpeg LGPL | `build/phase4/cache/ffmpeg/` | zip SHA256 固定且解压出的 exe 哈希匹配 | 替换缓存或更新脚本常量 |
| OFL 字体 | `build/phase4/cache/fonts/` | 文件 SHA256 固定 | 替换缓存或更新脚本常量 |
| 前端 `dist` | `frontend/dist` | 每次默认重建（可用 `--skip-frontend` 跳过） | 重新执行构建 |
| stage 的 `app` / `bin` | `build/phase4/stage/` | 每次重建；二进制 copyFileCached 按大小跳过 | 删除 `build/phase4/stage/` 后重跑 |

固定组件版本（写死在 `scripts/package-windows.mjs` 与 `scripts/verify_package.py`）：

- Python embeddable 3.12.4（`python-3.12.4-embed-amd64.zip`）。
- FFmpeg：BtbN `ffmpeg-n9.1-latest-win64-lgpl-9.1.zip`，zip SHA256 `deddaed10b3f66826c37fb1cebbee54269f0657255f9317a55a67318449b0737`；其中 `ffmpeg.exe` SHA256 `7fbe032e…2619f`、`ffprobe.exe` SHA256 `4946b6a1…36a3f1b`。**必须保持 LGPL**：扫描器会拒绝 `--enable-gpl` / `--enable-nonfree` / `--enable-libx264`。
- 字体：Noto Sans CJK SC `NotoSansSC-Regular.otf`（OFL 1.1），SHA256 `2c76254f…5b74b`。
- 模型：Silero VAD、CED 模型哈希在扫描脚本中固定校验。

## 5. 产物扫描（`scripts/verify_package.py`）

可单独运行：

```powershell
python scripts/verify_package.py --target build/phase4/stage --output build/phase4/scan-report.json
```

检查项（共 32 项）：

- 必需文件存在性（运行时、后端、引擎、模型、前端、字体、ffmpeg/ffprobe/resvg）。
- 固定二进制/模型 SHA256（Silero、CED、ffmpeg、ffprobe、字体）。
- 禁止内容：`.env*`、`api_keys.json`、`model_settings.json`、`.venv`、`__pycache__`、`.pytest_cache`、`node_modules`、`.git`、`vedio`、`outputs`、`.pyc/.db/.sqlite/.mp4` 等，以及任何用户项目数据（`storage/projects`）。
- 密钥与开发机路径：在内存中读取 `storage/model_settings.json`、`backend/analysis_engine/api_keys.json`、`backend/.env` 的真实密钥值（不打印明文）并全量比对 stage；对项目自身文件用正则检查 `sk-`、PostgreSQL URL、`E:\Project\claude\Storyforge\main`、`C:\Users\lmy53`；第三方 site-packages 仅做开发机路径检查（库文档字符串里的示例 URL/SPDX 文本不算泄漏）。
- 运行时 `python312._pth` 与真实 import 探针（`PYTHONDONTWRITEBYTECODE=1`，不污染 stage）。
- FFmpeg：LGPL 构建标志、版本号 `ffmpeg version n9.1`、必需滤镜列表、必需编码器 `h264_mf`/`aac`/`mjpeg`/`png`。

> 说明：`resvg.exe` 与部分上游预编译 `.pyd` 内含 CI 构建路径 `C:\Users\runneradmin`（上游 GitHub runner），不属于本开发机路径或用户数据；扫描仅拦截本机开发路径（`C:\Users\lmy53`）与项目路径。

## 6. 打包后的本机快速验证

```powershell
# 1) 未打包目录冒烟（需临时 APPDATA 与数据目录）
$env:STORYFORGE_SMOKE_TEST = '1'
$env:STORYFORGE_SMOKE_REPORT = '<临时路径>\smoke-report.json'
& 'build/phase4/electron-dist/win-unpacked/StoryForge.exe'

# 2) 静默安装 / 卸载（每用户安装，默认目录 %LOCALAPPDATA%\Programs\StoryForge）
Start-Process 'build/phase4/release/StoryForge-Setup-0.1.0.exe' -ArgumentList '/S' -Wait
& "$env:LOCALAPPDATA\Programs\StoryForge\Uninstall StoryForge.exe" /S
```

smoke 模式会自动使用临时 APPDATA 下的配置（未配置时自动选默认数据目录并写入 `app-config.json`），输出健康检查、无 token 401、带 token 200、cookie HttpOnly/SameSite、页面标题与截图，随后自动退出并优雅关闭后端。完整验收项见 `docs/release/vm-acceptance-checklist.md`。

## 7. 常见问题

- **electron-builder 报 `EBUSY ... app.asar`**：确认没有正在运行的 StoryForge；若开发工具/索引器仍占用旧目录，打包输出已改为 `build/phase4/electron-dist`，避开旧 `electron/dist`。必要时重启资源管理器或结束占用进程后重试。
- **扫描失败**：查看 `build/phase4/scan-report.json` 的 `failures`。新增项目文件若包含真实密钥/开发机路径需先清理；新增第三方包若被通用正则误报，应仅对项目自身文件做通用扫描，不得跳过真实密钥值比对。
- **FFmpeg 下载失败**：GitHub 直连不可用时脚本会依次尝试 `ghfile.geekertao.top`、`gh.monlor.com`、`ghfast.top`、`gh-proxy.com` 代理镜像；也可手工把 zip 放到 `build/phase4/cache/ffmpeg/ffmpeg-n9.1-latest-win64-lgpl-9.1.zip`（必须哈希一致）。
- **运行时重新安装慢**：仅当 `backend/requirements-lock.txt` 变化或传 `--rebuild-runtime` 才会重装；未变化时 0 秒命中缓存。
- **版本号问题**：只需检查根 `VERSION.txt` 是否为合法版本号（如 `0.4.0`）；脚本会自动同步 `electron/package.json` 与 `electron/package-lock.json`，无需手动改两处。
