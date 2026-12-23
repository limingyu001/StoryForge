# StoryForge 打包发布研究报告（修订版：本次交付 Windows 安装包；安卓为后续分支备查）

> 日期：2026-12-23 · 性质：研究报告（按产品决策修订）；本报告不包含任何密钥明文。
> 范围（修订后）：本次仅交付 Windows 安装包（Electron 壳、比赛演示 + 小范围分发、不做代码签名），本机安装即用、不部署服务器；用户最多在设置里填写模型 base_url 与 API Key（设置页预置 DashScope/MiMo 默认地址）。安卓不在本次范围，Windows 发布后另开分支开发（技术评估保留在第 3 节备查）。不涉及 macOS / iOS / 服务器 / Docker 自部署。
> 修订记录（2026-12-23）：① 后端与分析引擎合并为一套 Python 3.12 运行时并统一 numpy 等版本，先做 OpenCV 用途审计与黄金样本回归；② Windows 壳改为 Electron（Tauri 留作发布后新分支）；③ 安卓本次不做，但提前落实跨端项目路径规范；④ 不做代码签名，改为验证未签名包在 Defender/SmartScreen 下可安装运行；⑤ SQLite + 应用层 NumPy 余弦检索 + 按项目向量矩阵缓存（超过 3 万 chunk 分批计算）；⑥ 数据目录首启可选、记住选择、重启生效；⑦ 设置页预置默认 base_url，无 Key 可打开并引导。
> 修订记录 2（2026-12-23）：① 黄金样本回归改判据——确定性部分（抽帧、场景切分、VAD、帧差）严格对比，视觉/ASR 等模型调用用录制响应回放或只比结构完整性，不把模型语义差异当回归失败；② 重算体积估算并给出安装包 ≤300 MB 目标上限、CED/FFmpeg 瘦身方案，阶段一结束实报统一运行时组装体积；③ 阻塞清单瘦身——日志/崩溃包、备份恢复、检查更新入口降为 P1 不阻塞发布，许可证问题先记录决策不卡实施。
> 修订记录 3（2026-12-23）：**CED 直接内嵌安装包，不量化、不按需下载**；包体大一些可接受，300 MB 仅作参考目标、不作为硬指标或阻塞项；阶段一结束实报统一运行时与已知组件体积。
> 证据：仓库代码、`docs/`、本机当前环境（Windows 11、Python 3.12.4、Node 24、FFmpeg 9.0.2 full、Java 21、无 Rust/Android SDK）与公开资料。
>
> **实施状态（后续更新）：已按阶段 1–4 实施完成。** 本报告保留为方案与决策依据；文中"现状/差距/估算/待决"章节是方案编写时的代码盘点与计划口径，**不再代表当前实现**。当前事实以代码、`docs/release/windows-packaging.md` 与 `docs/research/phase1-runtime-report.md` ~ `phase4-release-report.md` 为准。

## 实施结果对照（当前事实）

| 主题 | 方案时点 / 计划 | 当前实现 |
| --- | --- | --- |
| Python 运行时 | 两套 venv、numpy 版本冲突 | 已统一：单一 Python 3.12 环境 + `backend/requirements.txt`（`analysis_engine/requirements.txt` 转发 `-r ../requirements.txt`）；`requirements-lock.txt` 39 行；运行时依赖已移除 `psycopg2-binary`/`pgvector` |
| 数据库与检索 | 计划迁 SQLite + NumPy 检索 + 向量矩阵缓存 | 已实现：SQLite（WAL，`<data_dir>/storyforge.db`）+ `EmbeddingBlob`（1024×float32 BLOB）+ NumPy 余弦 + 按项目归一化矩阵 LRU（默认 1 项目、阈值 30000、批 5000）；`session.py` 拒绝非 SQLite URL |
| 数据目录与配置 | 计划 app_home/data_dir 分离、首启选目录 | 已实现：`STORYFORGE_DATA_DIR` > `%APPDATA%\\StoryForge\\app-config.json` 的 `data_dir` > `%LOCALAPPDATA%\\StoryForge`；`Settings` 不再读取 `backend/.env`；首启建目录/复制素材库种子/初始化 SQLite |
| 模型配置 | 计划保留 `storage/model_settings.json` 并迁移旧配置 | 已实现 schema v2、六用途、FastAPI 独占写入；**首启只写空 Key 默认模板，不自动迁移旧 Key**；旧数据仅通过 `backend/scripts/import_legacy_data.py` 显式导入 |
| 静态托管与本地 API | 计划同源托管 + 单实例 + token | 已实现：SPA 静态托管/缓存头、`STORYFORGE_API_TOKEN` 保护 `/api/*`（Cookie 或 `X-StoryForge-Token`）、`desktop_entry.py` 单 worker 127.0.0.1 + 轮转日志/崩溃文件 |
| Electron 壳与安装包 | 计划 Electron + NSIS、未签名 | 已实现：Electron 45 + NSIS x64，固定组件（Python 3.12.4 embeddable、BtbN LGPL 9.1 FFmpeg/FFprobe、Noto 字体、resvg、CED、Silero），`verify_package.py` 32 项扫描；产物 `build/phase4/release/StoryForge-Setup-0.1.0.exe`（434.1 MiB，SHA256 `3f230150…130a7`） |
| 编码与许可 | 讨论 libx264 GPL / 自编精简 FFmpeg | 已落定：随包 BtbN **LGPL** FFmpeg 9.1（扫描拒绝 GPL/nonfree 标志），打包版默认编码器 `h264_mf`；第三方声明 `THIRD_PARTY_NOTICES.txt` 随包 |
| 首启无 Key | 计划应用可打开、AI 功能引导 | 已实现：应用正常启动、本地剪辑/导出可用；模型调用未配置返回 `MODEL_NOT_CONFIGURED`（503）；设置页 `/settings` 配置六用途并支持测试连接 |
| 日志 / 崩溃 | P1：日志轮转与 crash 目录 | 已实现（阶段三/四）：`<data_dir>/logs/backend.log`（10MB×5）、`launcher.log`、`<data_dir>/crash/` |
| 备份/恢复 | P1（不阻塞） | **未实现**：`<data_dir>/backups/` 仅创建目录，前端/后端无备份恢复接口或界面 |
| 检查更新入口 | P1（不阻塞） | **未实现**：Electron 无更新检查菜单/逻辑，仅暴露受限的 `openExternal` IPC |
| 版本号统一 | 计划根 `VERSION` 注入一处生效 | 部分实现：根 `VERSION` 存在，打包脚本校验 `VERSION` 与 `electron/package.json` version 一致；未注入 `VITE_APP_VERSION`，`/api/health` 返回 `settings.app_version`（默认 `0.1.0`） |
| Key 持久化安全 | P2：后续 DPAPI 加密 | **未实现**：Key 仍明文存于 `<data_dir>/model_settings.json`，依赖用户目录 ACL；API 读取脱敏 |
| 干净 VM 验收 | 阶段四必须在干净 VM 测试 Defender/SmartScreen | **未验证**：`vm-acceptance-checklist.md` 全部空白，尚未执行；本机 smoke 报告仅覆盖自动化部分 |
| 安卓分支 | 本次不做 | 未开始，仍为后续分支范围 |

---

## 0. 结论摘要（TL;DR）

| 决策项 | 结论 |
| --- | --- |
| 本次交付范围 | **仅 Windows 安装包**（比赛演示 + 小范围分发，不做代码签名）；安卓不在本次范围，Windows 发布后另开分支开发。 |
| Windows 架构 | **Electron 壳（`nodeIntegration: false`、`contextIsolation: true`，渲染进程只通过 HTTP 调后端）+ NSIS 安装器（electron-builder，用户级免管理员）+ 统一一套 Python 3.12 运行时（后端与分析引擎共用，numpy 等版本统一）+ 后端单 worker 同源托管前端 + 精简 FFmpeg/ffprobe + resvg + CED/VAD 模型**。Tauri 留作产品发布后的新分支方向，本次不做。 |
| 运行时 | 后端与分析引擎合并为一套 Python 运行时、统一 numpy 等依赖版本；先审计 OpenCV 在引擎中的实际用途（能用 FFmpeg+Pillow 替代则移除，不能替代则记录原因）；升级后跑黄金样本回归：**确定性部分（抽帧、场景切分、VAD、帧差）严格对比；视觉/ASR 等云端模型调用用录制响应回放或只比结构完整性**，不拿模型语义差异当回归失败。 |
| 数据库 | **迁移到 SQLite（WAL）+ 应用层 NumPy 余弦检索 + 向量矩阵缓存**（向量存 float32 BLOB）；按项目缓存归一化矩阵，素材增删/重新分析/切换项目时失效；单项目 chunk 超过阈值（默认 30,000）时改为分批计算、不全量驻留内存。不再随包分发 PostgreSQL/pgvector。迁移面小（约 5–6 个文件、6–10 处），测试套件本来就跑 SQLite。 |
| 模型配置 | 保持「用户填 base_url 和 API Key」不变；设置页预置 DashScope/MiMo 等默认地址，用户通常只需填 Key；无 Key 时应用能打开、本地功能可用、AI 功能给出明确引导。 |
| 分发与签名 | 比赛演示 + 小范围分发，**不做代码签名**；未签名安装包可接受，但必须在 Windows Defender/SmartScreen 下实测可安装、可运行，并在分发说明提示可能出现「未知发布者」提示。 |
| 数据目录 | 首次启动可选：默认 `%LOCALAPPDATA%\StoryForge`，允许改到其他盘并记住选择；不做运行中迁移，改目录重启生效；程序目录只读、数据目录可写，两者彻底分离。 |
| 安卓（后续分支） | **本次不做**；保留跨端契约：`project.json` 不写 Windows 绝对路径、路径分隔符统一、字体/效果引用使用相对路径/稳定 ID，保证将来可跨端共用。技术评估（Chaquopy 不可行、WebView+Kotlin 移动轻剪）保留在第 3 节备查。 |
| 许可证 | **先记录决策，不卡实施**：FFmpeg 当前默认 `libx264`（GPL）→ 记录采用 LGPL+硬件编码或 GPL 构建的决策；CED 无许可证文件需记录再分发风险；仓库无根 LICENSE；无内置中文字体（建议随包 OFL 字体）。
| 发布阻塞项 | ① 运行时统一与确定性黄金样本回归；② 密钥与现有用户数据不进包；③ 数据目录解耦与首启选择；④ SQLite + 向量矩阵缓存 + 多线程写入压测；⑤ 前端静态托管 + 端口 + 就绪检测；⑥ 首次启动无 Key 可用且明确引导；⑦ 外部二进制/模型收齐与启动自检；⑧ 未签名包在 Defender/SmartScreen 实测；⑨ 跨端路径规范。**P1（不阻塞发布）**：日志/崩溃包、备份恢复、检查更新入口；**许可证**：先记录决策。 |

**一句话结论**：本次只做 Windows——用 Electron 壳 + 统一 Python 运行时 + SQLite + 同源前端托管，先把数据目录、首启体验和打包链路工程化；安卓与 Tauri 都留到 Windows 发布后的新分支，但本次就先遵守跨端项目路径规范、不写死 Windows 绝对路径。

---

## 1. 运行时依赖盘点

> 以下 1.1–1.8 为**方案编写时**的代码/环境盘点，不代表当前现状；已实施差异见文首「实施结果对照」。

### 1.1 总表（逐项处置）

| # | 组件 / 依赖 | 现状与证据 | 打包处置 | 说明 |
| --- | --- | --- | --- | --- |
| 1 | Python 3.12 统一运行时 + 后端依赖（FastAPI、uvicorn、SQLAlchemy、pydantic、numpy、Pillow、fonttools、brotli、httpx、python-multipart） | `backend/requirements.txt`；两套 venv 均为 Python 3.12.4；后端 numpy 2.5.5、引擎 numpy 1.26.4 | **打进安装包**（统一 embeddable Python 3.12 + 单一 site-packages，同时供后端与引擎使用） | 后端 venv 实测 190.1 MB；先统一 numpy 等版本并审计 OpenCV 去留；3.13 未验证，统一 3.12。 |
| 2 | `psycopg2-binary`、`pgvector`、`pytest` | `backend/requirements.txt:4,8,14` | **移除**（pytest 仅构建/测试期） | 迁 SQLite 后不再需要；pytest 不应出现在运行依赖。 |
| 3 | 隐式依赖 `certifi` | `app/core/model_gateway_runtime.py:14,48` 直接 import，靠 httpx 传递 | 显式声明并随包 | 冻结时需收集证书数据。 |
| 4 | 分析引擎依赖：numpy 1.26.4、opencv-python 4.11（108.1 MB）、onnxruntime 1.31（45.5 MB）、scenedetect、requests | `backend/analysis_engine/requirements.txt`、`requirements-lock.txt`；引擎 venv 307.8 MB，`.venv` 带开发机绝对路径且不可移动 | **并入统一 Python 运行时**（与后端同一解释器/同一 site-packages）；OpenCV 仅在审计确认无法用 FFmpeg+Pillow 替代时保留 | 与后端 numpy 主版本冲突（1.26 vs 2.5）需先统一并做黄金样本回归；不能用现有 venv 直接拷。 |
| 5 | Silero VAD 模型 | `backend/analysis_engine/models/silero_vad.onnx`（2.1 MB，SHA 校验在 `config.json`，MIT，LICENSE 文件在库） | **打进安装包**（Windows）；安卓端不跑本地 VAD | 运行时不下载模型；缺失即报错。onnxruntime 用 CPUExecutionProvider。 |
| 6 | CED 声音事件模型 + `ced-cli.exe` | `config.json:59-60` → `ced.cpp/ced-cli.exe`（1.3 MB）+ `ced.cpp/ced-base-f16.gguf`（164.3 MB）；目录被 `analysis_engine/.gitignore:8` 忽略；**无许可证文件**；默认 `sed_failure_policy=hard` | **Windows 直接内嵌安装包**（不量化、不按需下载；构建需纳入并校验 SHA256；许可证风险先记录决策）；安卓不打包 | 缺失会导致分析硬失败；包体增加约 165 MB 已被产品接受；CI 必须从受控位置取 CED 并校验 SHA256。 |
| 7 | `model_gateway` 共享包 | `backend/model_gateway/`，核心纯标准库，被 FastAPI 与引擎子进程共同 import | **源码原样随包** | 统一运行时下可被两侧 import；仍通过 `--gateway-root` 显式传绝对路径，避免依赖 `__file__` 推导。 |
| 8 | 前端构建产物 `frontend/dist` | 实测 8.9 MB（76 文件）；Vue 3 + Pinia + Element Plus + Vite；API 基址默认 `/api`（`frontend/src/api/client.ts:3`） | **打进安装包**，由后端同源托管（需新增） | history 路由（`router/index.ts:6`），需 SPA fallback。 |
| 9 | 数据库 PostgreSQL + pgvector | `DATABASE_URL` 必填（`config.py:29`）；`init_db.py:11-50,273-293` 建扩展/HNSW；`models/analysis.py:24,167,184` 用 `Vector(1024)`；`retrieval_service.py:42-65` 用 `cosine_distance` | **改为 SQLite 随应用内嵌**（见第 4 节） | 用户无需安装任何数据库。 |
| 10 | FFmpeg / FFprobe | 默认裸命令名（`config.py:74-75`），需在 PATH；本机 FFmpeg 9.0.2 full 单个 exe 217.3 MB；渲染用 libx264/aac 与 scale/crop/pad/rotate/overlay/blend/maskedmerge/geq/colorchannelmixer/lut3d/gblur/convolution/format 等滤镜（未见 drawtext/libass/frei0r），文字由 Pillow 绘制 | **Windows 随包精简构建**；安卓用 Media3/MediaCodec，必要时 LGPL FFmpeg | 必须显式传绝对路径并固化编解码器/滤镜清单与版本；GPL 合规见第 6 节。 |
| 11 | `resvg.exe` | `backend/bin/resvg.exe`（3.99 MB，已存在但被 `.gitignore:44` 忽略）；用于 SVG 艺术字栅格化（`rendering/svg_raster.py`） | **Windows 随包** | 安卓端无对应 exe；移动 MVP 不含 SVG 艺术字或改用原生矢量渲染。 |
| 12 | 字体 | 无内置 CJK 字体；`rendering/text_render.py:16-49` 硬编码 `C:/Windows/Fonts` 与系统 fallback | **随包 OFL 中文字体**（如 Noto Sans SC / 思源黑体）并设 `EDITING_DEFAULT_FONT_PATH` | 否则安卓/精简 Windows 导出会出现豆腐块；用户仍可导入项目字体。 |
| 13 | 内置效果/素材库种子 | `backend/app/effect_library/manifests/`（14 文件 147 KB）；`storage/asset_library/`（8 文件 143 KB：5 滤镜 + 1 转场 + 1 LUT + installs.json，已受 Git 跟踪） | **打只读模板进包**，首次启动复制到用户数据目录 | 用户可继续在线导入新素材到数据目录。 |
| 14 | 在线素材库 | `asset_library` 客户端，独立 HTTP；`base_url` + 只读 Agent Key 存 `storage/model_settings.json`；缓存 `storage/asset_library_cache`；TTL 过期可返回 stale；二进制不缓存 | **联网、可选、默认不配置** | 当前开发 `.env` 指向固定公网地址并关闭 TLS 校验（`ASSET_LIBRARY_VERIFY_TLS=false`），**不得随包**；默认必须离线可用。 |
| 15 | 云端模型服务（6 个用途） | `model_gateway/purposes.py`：director/editor/vision 走 OpenAI 兼容 `/chat/completions`（默认 DashScope `qwen3.8-flash`）；embedding 走 DashScope 原生或 OpenAI `/embeddings`（`qwen3.7-text-embedding-flash`，固定 1024 维）；asr 走 MiMo chat（`mimo-v2.5-asr`）；tts 走 MiMo chat（`mimo-v2.5-tts`） | **联网 + 用户自备 API Key（base_url 预置默认值）** | 唯一模型配置真源是 `storage/model_settings.json`（schema v2）；设置页预置 DashScope/MiMo 默认地址，用户通常只需填 Key，也可改 base_url/custom/Ollama；不要把任何 Key 预置进包；无 Key 时本地功能可用并引导配置。 |
| 16 | 用户配置 `.env` | `backend/app/core/config.py:16-21` 读 `backend/.env`；开发用；当前含数据库密码/素材库地址 | **不进安装包**；安装版由启动器生成运行时配置/环境变量 | 用户不再手写 `.env`。 |
| 17 | 运行期用户数据 | `storage/projects` 实测 1.62 GB / 2885 文件、10 个项目：source 361 MB、assets 284 MB、renders 490 MB、analysis 472 MB（含 frames/clips 中间物）、editing 15.8 MB；`storage/model_settings.json`（含真实 Key） | **不进安装包**；放用户数据目录 | 构建必须在干净检出或排除清单下进行并扫描产物。 |
| 18 | 构建期工具（Node/Vite/TS/Vitest、Electron/electron-builder、pytest；Android SDK/Gradle 本次不需要） | `frontend/package.json`；本机有 Node 24/Python 3.12/Java 21，无 Rust、无 adb/Android SDK | **仅构建机需要，不随包** | Tauri（Rust/MSVC）留作后续分支，本次不安装；Android 工具链本次不安装。 |

### 1.2 后端与 Python 运行时

- 依赖清单：`backend/requirements.txt:1-14`。原生扩展：`psycopg2-binary`（迁移后移除）、`numpy`（31.1 MB）、`Pillow`（14.9 MB）、`brotli`、`pydantic-core`（Rust 扩展）；纯 Python：`fastapi`、`uvicorn`、`SQLAlchemy`、`fonttools`（19 MB）、`httpx` 等。
- 后端规模：`backend/app` 154 个 `.py`，约 4.85 万行；其中 `agent` 1.47 万、`editing` 1.35 万、`rendering` 0.55 万、`services` 0.44 万；共 17 个路由文件、119 个端点、11 张表。
- 单 worker 强假设：Agent 草稿/线程、分析队列、渲染 worker 都在进程内（`main.py:84-97`、`agent/orchestrator.py`、`rendering/service.py`）。桌面端必须单实例、单 uvicorn worker，不能开多进程/多窗口共享。
- `backend/.venv` 实测 190.1 MB（6675 文件）；**不再用 PyInstaller 冻结后端**，改为后端与分析引擎共用一套 embeddable Python 3.12 + 单一 site-packages（见 2.4），以消除两套运行时和 numpy 版本冲突；Nuitka 不选。

### 1.3 分析引擎与本地模型

- 调用链：`app/services/analysis_engine.py:61-89` 拼命令
  `<analysis_python> <engine_root>/main.py --video|--image <source> --output <dir> --config <config.json> --progress-jsonl <path> --model-settings <model_settings.json> --gateway-root <backend>`；
  `cwd=engine_root`、`CREATE_NO_WINDOW`、stdout/stderr 重定向到 `projects/<id>/logs/analysis-<run>.log`、默认超时 1800s（`config.py:65`）。
- `backend/analysis_engine/README.md` 明确：Windows + Python 3.12，`.venv` 不能移动目录；`doctor.py` 里有虚拟环境检查，统一 embeddable Python 下需放宽为 `importlib.metadata` 判断。
- 引擎不做任何自动下载模型；`--check-env` 只是离线自检。Silero 2.2 MB 有 MIT 许可；CED 约 173.6 MB **无许可文本**；`ced.cpp/` 不在 Git 中。CI 需从受控归档取 CED；许可证风险先记录决策，不卡实施。
- 引擎运行时并与后端统一：一套 embeddable Python 3.12（~25 MB）+ 一套 site-packages（统一版本后的 numpy、Pillow、SQLAlchemy 等 + onnxruntime + 如审计后保留的 OpenCV）+ 源码；若 OpenCV 移除可省约 108 MB。加 CED 164 MB、Silero 2 MB。

### 1.4 模型网关、云端调用与无 Key 行为

- 配置真源：`storage/model_settings.json`（`model_gateway/settings_store.py`），schema v2，原子写、按 mtime 热加载；API 只回传脱敏 Key（`api/routes/model_settings.py`）。首次无该文件时一次性从 `.env`、`analysis_engine/api_keys.json`、`analysis_engine/config.json` 迁移（`legacy_migrate.py`），此后旧文件不再读取。
- 六个用途（`purposes.py:8-15`）：`director`、`editor`、`vision`、`embedding`、`asr`、`tts`；每项可配 provider/protocol/base_url/api_key/model/params。内置 dashscope/openai/deepseek/moonshot/zhipu/siliconflow/ollama/custom。
- 缺 Key/模型时：`resolve.py:134-148` 抛 `ModelNotConfiguredError`，HTTP 503（`errors.py:43-48`）；Agent 转 503，Embedding 在服务层注册为 502「向量化服务不可用」（`embedding_service.py:140-154`）。**应用启动本身不要求任何模型 Key**，只有用到分析/Agent/检索/TTS 时才报错，不会进程崩溃。
- 依赖关系：视频/图片分析需 vision（有音轨还需 asr）；Agent 需 director/editor；分析与 reindex/检索需 embedding；配音需 tts。**纯本地功能**（建项目、上传、播放预览、时间线编辑、波形、抽帧、导出）不调用任何云端模型。
- 分析引擎会在分析前强校验 vision 与（有音轨时）asr（`storyforge/pipeline.py:60-66`）；缺配置即失败并返回明确错误。
- 设置页预置默认地址：DashScope（OpenAI 兼容 `https://dashscope.aliyuncs.com/compatible-mode/v1`；Embedding 走 DashScope 原生地址）与 MiMo（`https://api.xiaomimimo.com/v1`）等已在内置 provider 目录中，用户通常只需填各用途 API Key；无 Key 时应用可打开、本地功能可用，AI 功能给出明确引导。

### 1.5 外部二进制与随包资产

- FFmpeg 实际用途：探测/抽帧/拆轨（`storyforge/media.py`）、渲染解码与编码（`rendering/engine.py:327-352,2358-2377`，`libx264`/可配编码器 + `yuv420p` + AAC 192k + `+faststart`）、滤镜图（`ffmpeg_filters.py`）、音频解码、波形、字幕转 16k PCM、封面 mjpeg。**没有 drawtext/ass/frei0r**，文字由 Pillow 排版成 PNG 再 overlay，SVG 由 resvg 栅格化。
- 缺失行为：后端启动不检测 FFmpeg/resvg；缺失时渲染任务失败并写 `status.json`，波形降级为空，ffprobe 缺失返回空 probe。安装版必须在启动自检中检查并给出可读诊断。
- 已存在的随包资产：`backend/bin/resvg.exe`（4 MB）、内置 effect manifests（147 KB）、`storage/asset_library` 种子（143 KB）、Silero（2.2 MB）、CED（173.6 MB，需纳入构建）。
- FFmpeg 9.0.2 full 单文件 217.3 MB（ffmpeg+ffprobe 约 434 MB，来源：本机 winget gyan full build 与导出审计 `docs/归档/[audit]video-export-audit-2026-12-21.md`）。应换精简构建（保留实际用到的滤镜与编码器），预计 ffmpeg+ffprobe 合计 80–150 MB（估算，需实测）。

### 1.6 数据库

- 11 张表：`projects`、`media_files`、`analysis_runs`、`analysis_documents`、`analysis_chunks`、`embedding_cache`、`director_sessions/messages/artifacts/events/jobs`。
- PostgreSQL 专属点集中在 3 个文件（详见第 4 节）：`models/analysis.py`（JSONB/Vector）、`db/init_db.py`（extension/HNSW/PG DDL）、`services/retrieval_service.py`（`cosine_distance`）。未发现 `ON CONFLICT`、`ARRAY`、`tsvector`、`SERIAL`、`RETURNING`、`FOR UPDATE` 等原生 SQL。
- 无 Alembic；启动时 `Base.metadata.create_all` + 手工 `ALTER` 补列（同时写了 PG/SQLite 分支）；工程文档 `project.json` 另有自己的 schema 迁移链（1.0→1.7）。
- 测试套件默认用 SQLite 建全表（`tests/conftest.py:21,54`），仅 `test_retrieval_service.py` 在非 PostgreSQL 时跳过。这是迁 SQLite 的最大有利证据。

### 1.7 数据目录、配置与密钥

- 配置加载：`config.py:16-21` 读 `BACKEND_DIR/.env` 与环境变量；`database_url` 必填无默认（`:29`）；所有相对路径以 `__file__` 推导的 `BACKEND_DIR` 为基准（`:9-10,216-262`），不依赖 cwd；`analysis_python` 特意不 resolve 以保留 venv 语义（`:246-250`）；resvg 优先 `BACKEND_DIR/<配置值>`（`:360-368`）；字体硬编码 `C:/Windows/Fonts`。
- 项目目录布局（`app/storage/local.py:51-86,314-447`）：`storage/projects/<project_id>/` 下 `source/`（上传原片，`.part` 原子重命名）、`analysis/<media_id>/<run_id>/analysis_detail.json + search_index.json`、`assets/`（导入素材/字体/TTS/波形）、`editing/project.json` 与 snapshots/undo/changes/workspace、`renders/<rnd_id>/output.mp4` + status.json/snapshot.json/cover.jpg、`logs/`。
- 当前工作区实测 `storage/` 约 1.62 GB，其中 renders 490 MB（可重导出）、analysis 472 MB（含中间物）、source 361 MB、assets 284 MB、editing 15.8 MB。
- 跨端路径约束（本次为安卓后续分支预留）：`project.json`、分析产物与模型设置中不写 Windows 绝对路径；相对路径统一用 `/` 分隔（POSIX 风格，Windows/Android 都兼容）；字体/效果引用使用项目内相对路径或稳定 ID（manifest ID），不存机器绝对路径；`EditingDocument` 结构不变，只在写入/读取边界做规范化与校验。
- 敏感文件：`backend/.env`、`storage/model_settings.json`（6 个用途 Key + 素材库 Key，全部已配置）、`backend/analysis_engine/api_keys.json`（遗留，运行时不读）、`storage/projects/` 用户视频。均被 `.gitignore` 忽略（除 `backend/.env.example` 被 `.gitignore:86` 意外重新忽略——小问题，应修正）。
- 锁/并发：`editing/store.py` 用内存 RLock + OS 文件锁（Windows `msvcrt`），锁超时 5s；单 worker 假设。
- 在线素材库：默认空配置（`settings_store.py:29-36`）；无缓存且未配置/离线时报 `ASSET_LIBRARY_*` 错误；已导入项目的素材/字体会复制进项目目录，之后离线可用。

### 1.8 其他平台相关

- 子进程点：分析引擎、时间线字幕、波形、渲染 FFmpeg、滤镜 probe、ffprobe、resvg、引擎内 ffmpeg/CED。超时只 terminate/kill 顶层进程，**无进程组/Job Object 清理**；父进程被杀时可能残留 ffmpeg/ced（`analysis_engine.py:175-182`、`engine.py:2413-2420`）。渲染任务无总超时。
- Windows 专属：`msvcrt` 文件锁、`CREATE_NO_WINDOW`、`.venv/Scripts/python.exe`、`resvg.exe`、`ced-cli.exe`、`C:/Windows/Fonts`。
- 上传/超时上限：上传 2048 MB（流式落盘，`local.py:201-223`）；录音 100 MB/600s；编辑文档 32 MB；素材库单资源 200 MB；分析超时 1800s；resvg 20s；渲染无总超时。
- 日志：FastAPI 只有控制台 `logging.basicConfig`（`main.py:54`）；分析日志写项目 `logs/` 与 `debug/`；渲染错误日志成功后删除，失败原因写 `status.json`。**无全局文件日志/轮转**。

---

## 2. Windows 打包方案

### 2.1 现状差距（必须先改）

> 本节所列差距已由阶段一至四解决（静态托管、数据目录解耦、SQLite、统一运行时、外部二进制注入、首启无 Key 引导、同源前端、固定端口优先/回退）。阶段三/四实现见对应报告；本机 smoke 已验证健康检查、无 token 401、带 token 200 与 Cookie 属性。

1. **无前端托管**：`main.py` 未挂 `StaticFiles`，`/` 只返回 JSON（`main.py:274-280`）。必须把 `frontend/dist` 挂到静态路径并加 SPA fallback（非 `/api`、`/docs`、`/openapi.json` 的 GET 回退 `index.html`）。history 模式下只 `StaticFiles(html=True)` 不够。
2. **路径与可写目录耦合**：`config.py:9-10` 用 `__file__` 推 `BACKEND_DIR/PROJECT_ROOT`；打包安装后运行数据会落到安装目录（程序目录只读、升级会被覆盖）。必须区分**只读程序目录**与**用户数据目录**，新增 `STORYFORGE_DATA_DIR`（Electron 注入绝对路径环境变量），所有可写路径（storage、asset_library、cache、model_settings、数据库、日志、崩溃、备份）走数据目录。
3. **数据库硬依赖**：`init_db()` 在 async lifespan 中同步阻塞事件循环（`main.py:61-99`），连接 PostgreSQL 无 `connect_timeout`（`session.py:15-18`）；数据库不可用则启动失败。迁 SQLite 后只需快速建表，并加 `connect_timeout`、启动就绪重试。
4. **引擎解释器与网关路径**：`analysis_engine.py:29` 用 `__file__` 推 `backend_dir` 传 `--gateway-root`；统一运行时后同解释器可 import，但仍需显式传绝对路径：`gateway_root`、`analysis_engine_root`、`analysis_python`、`analysis_config`，避免依赖 cwd/`__file__`；后端与引擎共用一套 embeddable Python，不再保留两套 venv。
5. **外部二进制**：FFmpeg/ffprobe/resvg 未统一绝对路径；需配置 `FFMPEG_BIN`/`FFPROBE_BIN`/`RESVG_BIN` 并同步给引擎子进程（引擎 config 的 `media.ffmpeg/ffprobe` 或注入 PATH）。
6. **首次启动与无 Key**：缺 Key 已能启动与报 503，但桌面安装版需要首启向导、就绪检查、错误提示与「测试连接」。当前设置页已有模型设置与测试连接入口（`frontend/src/components/settings/ModelSettingsSection.vue`）。
7. **跨源问题**：缩略图用 `<video>` 画 canvas、LUT 上传 WebGL 纹理（`thumbnail.ts`、`LutVideoCanvas.vue`）。若前端由自定义协议加载而后端在 `127.0.0.1` 会成为跨源污染；**后端同源托管最稳**。
8. **动态端口副作用**：`localStorage` 的 `storyforge.editor.client_id`、缩放、布局按 origin（含端口）隔离（`stores/editing.ts:92,120`）。每次端口变化会丢偏好并累积后端 workspace 文件。优先固定端口（如 17860），冲突再回退空闲端口；中期把这些偏好迁到服务端/Electron 本地配置。

### 2.2 壳方案对比与决策（本次：Electron）

| 维度 | **Electron（本次采用）** | Tauri 2（发布后新分支方向，本次不做） | 纯浏览器 + 后端 |
| --- | --- | --- | --- |
| 安装步骤 | 一个 NSIS 安装包（用户级免管理员），首次启动选数据目录 | 一个 NSIS 安装包 | 一个安装包，需手动打开页面 |
| 体积增量 | 约 150–250 MB（Chromium/Node） | 约 5–15 MB（复用 WebView2） | 无壳，仅后端运行时 |
| 内存 | 约 150–300 MB+ | 约 80–150 MB | 浏览器标签页内存 |
| 启动速度 | 中等（先后端就绪再开窗） | 快 | 取决于浏览器 + 后端冷启动 |
| 渲染一致性 | 自带固定 Chromium，WebGL2/LUT 预览、Range、FormData、AudioWorklet、getUserMedia 最可控 | 依赖系统 WebView2 版本 | 依赖用户浏览器版本/扩展 |
| 维护成本 | 前端团队熟悉（Node 已具备），无需 Rust 工具链 | 需 Rust/MSVC 工具链 | 最低，但托盘/单实例/退出清理自写 |
| 更新 | v1 仅「检查更新 → 打开下载页」，不做静默安装更新 | 后续可接签名 updater | 需自写或手动 |

**决策：本次使用 Electron。** 理由：本机已有 Node 24、无 Rust/MSVC；Electron 自带固定 Chromium，避免 WebView2 版本差异影响 LUT WebGL2 预览与麦克风录音；体积增加在可接受范围（本机最终包体另行实测）。Tauri 留作产品发布后的新分支方向，本次不引入 Rust 工具链、不写 Tauri 配置。

**Electron 安全基线（必须同时满足）**：
- `BrowserWindow.webPreferences`：`nodeIntegration: false`、`contextIsolation: true`、`sandbox: true`、`webSecurity: true`；不向渲染进程暴露 Node/文件系统 API；如确需 preload，只暴露最小白名单（如应用版本、打开下载页），不暴露 `ipcRenderer` 原对象。
- 渲染进程（内置前端）**只通过 HTTP 调后端**（`http://127.0.0.1:<port>/api`，与页面同源）；禁止 `file://` 直载页面或跨源访问后端，避免 canvas/WebGL 跨源污染。
- 禁止任意导航与新窗口：`will-navigate`/`setWindowOpenHandler` 只允许本机 origin 与白名单外链（外链用 `shell.openExternal` 打开）；启用 CSP。
- 保持默认的上下文隔离与进程沙箱，不在主进程与前端之间传输 API Key 明文（Key 由后端写数据目录的 `model_settings.json`，前端只经后端 API 读写脱敏值）。

实现要点：
- **单实例**：`app.requestSingleInstanceLock()`；第二实例聚焦已有窗口。
- **托盘**：显示主窗口 / 重启后端 / 退出；关闭窗口默认最小化托盘，托盘「退出」才终止后端进程树。
- **端口**：先探测固定端口（17860），失败绑 `127.0.0.1:0` 取空闲端口，环境变量传给后端；轮询 `/api/health` 直到 `status=ok` 再创建/显示窗口。只监听 loopback，并加**每次启动随机 token**（由 Electron 注入后端环境变量与首屏请求/cookie）防止本机其他网页/程序调用无鉴权 API。
- **退出清理**：退出时先请求后端优雅关闭并等待数秒，再用 `taskkill /PID <pid> /T /F` 或 Windows Job Object 终止整棵进程树（含 FFmpeg/分析引擎），避免残留。
- **更新（v1）**：菜单/设置里「检查更新」→ 请求版本清单/下载页地址 → 用 `shell.openExternal` 打开发布页，由用户手动下载新安装包；不做静默下载安装、不做差分更新。

### 2.3 推荐架构与安装布局

组件：
- **Electron 壳**：主进程（窗口、托盘、单实例、首启数据目录选择、后端进程管理、检查更新跳转）、最小 preload（不暴露 Node）、NSIS 安装器（electron-builder，`currentUser` 安装到用户目录，免管理员）
- **统一 Python 3.12 运行时**：`resources/runtime/`（Windows embeddable Python 3.12 + 单一 `site-packages`，同时包含后端与分析引擎的统一版本依赖）；后端与分析引擎共用这一个 `python.exe`
- 后端源码 `resources/app/backend/`（含 `desktop_entry.py`，单 worker 起 uvicorn）；`frontend/dist` 作为后端静态资源（`resources/app/frontend/dist`）
- 分析引擎源码 `resources/app/analysis_engine/`（含 models、CED）；`model_gateway` 源码 `resources/app/backend/model_gateway/`（供引擎 import）
- `resources/bin/`：`ffmpeg.exe`、`ffprobe.exe`、`resvg.exe`
- `resources/assets/`：内置 effect manifests、asset_library 模板、随包中文字体

程序目录（只读，安装器写入）：`%LOCALAPPDATA%\Programs\StoryForge\`（`StoryForge.exe` + `resources/`）。升级/重装只替换程序目录。

用户偏好/启动配置（记住数据目录选择、窗口偏好）：`%APPDATA%\StoryForge\app-config.json`（由 Electron 主进程读写，不在程序目录、不在数据目录，避免数据目录切换后丢失选择）。

用户数据目录（可写，首次启动可选）：默认 `%LOCALAPPDATA%\StoryForge\`，用户可改到其他盘（如 `D:\StoryForgeData`），选择后记住；**不做运行中迁移，改目录后重启生效**。

```text
<选定的数据目录>\
  projects\              # 原 storage/projects（source/analysis/editing/assets/renders/logs）
  asset_library\         # 首次从包内模板复制，可写
  asset_library_cache\
  model_settings.json    # 原 storage/model_settings.json（含 Key）
  storyforge.db          # SQLite + WAL 文件
  logs\                  # backend.log 等
  crash\                 # faulthandler/未捕获异常包
  backups\               # 可选备份
```

启动流程：
Electron 单实例检查 → 读取 `%APPDATA%\StoryForge\app-config.json` 中的数据目录；首次启动先显示数据目录选择页（默认 `%LOCALAPPDATA%\StoryForge`，可改盘）→ 创建目录/复制模板/初始化配置 → 选择端口 → 启动 `resources\runtime\python.exe resources\app\backend\desktop_entry.py`（注入 `STORYFORGE_DATA_DIR`、`STORYFORGE_APP_HOME`、`FFMPEG_BIN`、`FFPROBE_BIN`、`RESVG_BIN`、`ANALYSIS_PYTHON`、`ANALYSIS_ENGINE_ROOT`、`ANALYSIS_CONFIG`、`MODEL_SETTINGS_FILE`、端口、token 等绝对路径；重定向日志）→ 轮询 `/api/health` → 显示 BrowserWindow 加载 `http://127.0.0.1:<port>/` → 关闭窗口最小化托盘；退出菜单先优雅关闭后端 → 回收子进程树。

### 2.4 打包关键障碍与改法

- **路径解耦（程序只读/数据可写）**：新增/扩展 `app/core/paths.py` 或 `Settings`：`app_home`（只读程序资源目录；Electron 通过环境变量注入）、`data_dir`（`STORYFORGE_DATA_DIR`，由壳根据首启选择传入，默认 `%LOCALAPPDATA%\StoryForge`）。`storage_root`、`asset_library_dir`、`asset_library_cache_dir`、`model_settings_file`、`database_url`（`sqlite:///<data>/storyforge.db`）、日志/崩溃/备份全部指向 `data_dir`；`analysis_engine_root`、`analysis_python`、`resvg`、`ffmpeg`、`ffprobe`、`model_gateway` 指向 `app_home`。`config.py` 的 validator 不能再用 `BACKEND_DIR` 作为唯一基准；数据目录选择只存 Electron 的 `app-config.json`，改目录重启生效、不做运行中迁移。
- **统一 Python 运行时组装（替代 PyInstaller）**：Windows embeddable Python 3.12（约 25 MB）解压到 `resources/runtime/`，通过 `get-pip` + `pip install --target resources/runtime/site-packages -r requirements-unified.lock` 安装**后端与引擎合并后的一套依赖**（numpy 等统一版本，先完成 OpenCV 审计与黄金样本回归）；修改 `python312._pth` 将 `site-packages` 与 `resources/app` 加入搜索路径；后端与分析引擎共用同一个 `python.exe`。`doctor.py` 的 venv 校验需放宽。引擎 `config.json` 作为只读模板，运行时用数据目录副本或环境变量覆盖 `media.ffmpeg/ffprobe`、`ced_cli/ced_model`。`desktop_entry.py` 直接 `uvicorn.run(app_object, host="127.0.0.1", port=..., workers=1, reload=False)`，不依赖 `__file__` 推根目录。
- **CED**：`ced.cpp/` 不在 Git；构建前从受控归档落到 `resources/app/analysis_engine/ced.cpp/` 并校验 SHA256，**直接完整内嵌安装包，不做量化、不做按需下载**（产品已确认接受约 165 MB 体积）；许可证风险记录决策，不卡实施。
- **FFmpeg 构建**：准备清单并做启动/导出验收（`libx264` 或替代编码器、`aac`、`overlay`、`lut3d`、`gblur`、`convolution`、`blend`、`maskedmerge`、`geq`、`colorchannelmixer`、`scale/crop/pad/rotate/fps/trim`）。建议脚本在启动时 `-version` + 抽检关键滤镜，不满足就明确报错。
- **依赖锁与可复现**：当前后端无 lock、`pytest` 在运行依赖里；合并后生成一份运行用 lock 与一份 dev 依赖，拆出 `requirements.txt`（运行）与 `requirements-dev.txt`。统一 Python 3.12；OpenCV 若审计确认可移除，则同步删除依赖并回归。

### 2.5 体积估算与瘦身策略（修订 2：CED 内嵌）

> **更正**：上一版分项下限合计实为 150+150+15+80+165+15 = 675 MB，上限合计 350+250+25+150+165+30 = 970 MB，原文「750–950 MB」汇总有误。**本版定案：CED 完整内嵌（约 165 MB），不量化、不按需下载；300 MB 仅作参考目标，不作为硬指标或发布阻塞。** 低风险瘦身照常做（OpenCV 审计去留、删除缓存/测试/pip、FFmpeg 精简、Electron 清理未用 locale），但都不为凑 300 MB 牺牲功能；**阶段一结束实报统一运行时与已知组件组装体积，并据实测更新本表**。

**体积预算（目标值，需实测）**

| 组成 | 当前/上限参考 | 处置/瘦身方案 | 解压目标 |
| --- | --- | --- | --- |
| 统一 Python 3.12 运行时 + 单一 site-packages | 250–350 MB（含 OpenCV 108 MB） | 按阶段一审计决定 OpenCV 去留（保留则如实增加约 108 MB）；删除 pip/测试/缓存/__pycache__、不需要的 stdlib（tkinter/test 等）；一套 site-packages 去重 | 150–220 MB（若保留 OpenCV 约 260–330 MB） |
| Electron 运行时 | 约 150–250 MB | 删除未用 locale（仅保留 zh-CN/en-US）、asar 打包、清理非必要资源 | 150–200 MB |
| FFmpeg + ffprobe | 80–150 MB（本机 full 434 MB） | 自编精简构建：只启用实际用到的解复用/解码/AAC/libx264（或替代编码器）与渲染滤镜（scale/crop/pad/rotate/overlay/blend/maskedmerge/geq/colorchannelmixer/lut3d/gblur/convolution/format 等），strip、避免 full build；评估能否用 `ffmpeg -i` 替代 ffprobe 少带一个 exe | 40–70 MB |
| CED（ced-cli + gguf） | 165 MB | **直接完整内嵌安装包（不量化、不按需下载）** | 165 MB |
| Silero、resvg、字体、前端 dist、内置资产、源码 | 25–40 MB | 字体只带 1 个常规字重 OFL 中文字体；保留 resvg/Silero/前端 dist；源码很小 | 25–40 MB |
| **合计解压安装（估算）** | — | 上述目标合计 | **约 530–695 MB**（OpenCV 保留时约 638–803 MB） |
| **NSIS 压缩安装包（参考，非硬指标）** | — | LZMA 压缩后约为解压体积的 45–60% | 约 240–420 MB，以实际组装/打包测量为准 |

（若保留便携 PostgreSQL 会再增加约 250–350 MB；迁 SQLite 后不需要。）

**阶段一实测（2026-12-23，Windows x64，Python 3.12.4 embeddable + 单一 site-packages，详见 `docs/research/phase1-runtime-report.md`）**

| 组成 | 实测（1 MiB = 1,048,576 B） |
| --- | --- |
| embeddable Python 3.12.4 + 启动器 | 21.3 MiB |
| site-packages（含 OpenCV，numpy 2.5.5 + opencv-python 4.11.0.86） | 290.5 MiB |
| **统一运行时合计（含 OpenCV，原始 / 清理 `__pycache__` 后）** | **311.8 MiB / 270.7 MiB** |
| 其中 OpenCV 净贡献（cv2 目录 + dist-info） | 108.3 MiB |
| 统一运行时合计（不含 OpenCV，原始 / 清理后） | 203.5 MiB / 162.5 MiB |
| embeddable zip 下载包 | 10.6 MiB |
| CED 目录（完整内嵌，不量化） | 165.6 MiB |
| Silero VAD / resvg / frontend dist / 内置资产 | 2.1 / 3.8 / 8.9 / 0.2 MiB |
| 当前本机 FFmpeg full（ffmpeg + ffprobe，仅参考，阶段四换精简构建） | 434.4 MiB |

OpenCV 审计结论：`scenedetect 0.7.3` 包入口强制 `import cv2`，`SceneManager/AdaptiveDetector` 依赖 `cv2.resize/cvtColor`，移除必须替换场景检测实现且不能保证确定性产物不变，故**保留 OpenCV**（体积计入上表）；若后续仍要移除需另行批准并重新校准。

### 2.6 数据目录、备份迁移、日志、端口

> 实施注记：数据目录选择/记住选择/日志轮转/crash 目录/端口回退与离线素材库默认关闭已实现；**备份/恢复 UI 与自动导入向导未实现**，旧数据仅通过 `backend/scripts/import_legacy_data.py` 显式导入。

- **首次数据目录选择**：首次启动显示目录选择（默认 `%LOCALAPPDATA%\StoryForge`，允许选其他盘）；选择结果写入 `%APPDATA%\StoryForge\app-config.json` 并记住；修改数据目录仅保存设置，提示重启生效，不做运行中迁移；程序目录保持只读，数据目录可写，互不混放。
- **数据迁移**：首次启动检测旧开发环境（`backend/.env`、`storage/projects`、`storage/asset_library`、`storage/model_settings.json`）时提供「导入现有数据」向导（复制文件 + 一次性 PG→SQLite 迁移脚本转换 11 张表并校验行数）。新用户直接初始化。
- **备份/恢复**：设置页提供「备份到 ZIP」与「从 ZIP 恢复」：SQLite 用 `VACUUM INTO` 或 WAL checkpoint 后复制 `.db`，连同 `data/projects`（可排除可重建的 `renders/`、`frames/`、`clips/` 缓存以减小体积）。项目目录本身自包含（source/analysis/editing/assets），可单项目导出/迁移。
- **日志**：无控制台时启动器把后端 stdout/stderr 写 `logs/backend.log` 并按大小轮转（如 5×10 MB）；后端用 `RotatingFileHandler`；开启 `faulthandler` 与 `sys.excepthook` 写 `crash/`；分析/渲染日志继续落项目目录；前端 `window.onerror`/`unhandledrejection` 可选上报后端落盘；「导出诊断包」ZIP 汇总日志/版本/环境（不含 Key，日志需脱敏）。
- **端口冲突**：固定首选端口 + 回退空闲端口；单实例保证不会自己冲突；后端只绑 `127.0.0.1`；若端口被其他程序占用，自动换端口并等健康检查。

### 2.7 签名、更新、版本号（按本次定位调整）

> 实施注记：不做代码签名与未签名分发已落实；**应用内「检查更新 → 打开下载页」入口未实现**；根 `VERSION` 已存在且打包时校验与 `electron/package.json` 一致，但未注入 `VITE_APP_VERSION`（`/api/health` 返回 `settings.app_version`）。Defender/SmartScreen 实测仍待执行（未验证）。

- **不做代码签名（本次决策）**：发布定位为比赛演示 + 小范围分发，未签名安装包可接受；**发布前必须在 Windows Defender 与 SmartScreen 下实测**：下载后不被 Defender 直接隔离、可完成安装与启动；SmartScreen 出现「Windows 已保护你的电脑」时可通过「更多信息 → 仍要运行」继续，并在分发说明中写明该提示与操作方式。不采购 OV/EV 证书、不做时间戳签名；Tauri/正式公开分发时再考虑签名与信誉积累。
- **杀毒误报**：不用 UPX、不用单文件自解压、不在用户目录释放随机 exe；Electron + 统一 embeddable Python 的目录结构保持稳定可执行文件名；先在本机 Defender 与干净虚拟机实测，必要时向 Microsoft Defender 提交误报。
- **安装器**：electron-builder NSIS（`currentUser` 安装到用户目录，免管理员），支持选择安装目录/快捷方式/卸载；不推荐 MSIX（多子进程/数据目录在容器化虚拟化下问题多）。
- **更新（v1）**：只做「检查更新 → 打开下载页」：主进程请求一个版本/下载页地址（可写在配置或远程静态 JSON），有新版本时用 `shell.openExternal` 打开下载页，由用户手动下载安装新包；不做静默下载安装、不做差分更新、不内置 updater 验签。升级安装保留用户数据目录（数据目录不在程序目录内）；数据库 schema 变更需向后兼容。后续新分支再评估自动更新。
- **版本号统一**：现 `backend/app/__init__.py:3`、`config.py:24`、`frontend/package.json:3` 各写 `0.1.0`，无根 `VERSION`。建立根 `VERSION`（纯数字 semver），构建脚本注入：Electron `package.json`/安装包版本、前端 `VITE_APP_VERSION`、`/api/health` 返回；发布前校验一致。

---

## 3. 安卓方案（本次不实施；Windows 发布后新分支备查）

> **本次不实施**：安卓留到 Windows 发布后另开分支开发。下列路线评估与手机/许可/商店分析保留作为后续分支输入；本次仅提前落实 3.5 的跨端项目路径契约（`project.json` 不写 Windows 绝对路径、路径分隔符统一、字体/效果相对路径引用）。

### 3.1 三条路线对比

| 路线 | 改造成本 | 性能/体验 | 关键障碍 | 结论 |
| --- | --- | --- | --- | --- |
| **A. Chaquopy / BeeWare 把 Python 后端打进 APK** | 中高（需大量交叉编译与适配） | 差：启动慢、内存高、后台易被回收、APK 300 MB+ | `pydantic-core`、`opencv-python`(108 MB)、`onnxruntime`(45 MB) 无现成 Chaquopy 保障，需自编 Android wheel；FastAPI/uvicorn 的 ASGI 运行方式需适配；`ced-cli.exe`/`resvg.exe`/FFmpeg subprocess **根本无法在 Android 执行**；Chaquopy MIT 开源商用无许可障碍，但工程风险不可控 | **不推荐作为主线**；仅在验证全链路 wheel 可用后局部试点 |
| **B. WebView/Capacitor 套壳 + Kotlin 重写本地核心** | 中（复用 Vue 移动端 UI，重写约 25–35 个端点等价能力） | 好：原生编码/文件/后台，UI 迭代快 | 需实现本地 HTTP 子集服务或 JS Bridge；项目数据格式与桌面保持兼容；分析能力降级到云端/轻量端侧 | **推荐** |
| **C. Kotlin 原生重写核心 + UI** | 最高（70k 行 Vue 作废，约 6–9 人月+） | 最好 | 成本高、迭代慢、与桌面 UI 分裂 | 远期可选，不作为 MVP |

**必须重写范围依据**：后端 119 个端点中，editing 系列约 71 个（editing 21、effects 12、versions 9、storyboard 9、renders 8、library 4、subtitles 3、recordings 2、workspace 2、tts 1），agent 16、analysis 10、projects 8、model_settings 4、settings_asset_library 3、health 1。移动 MVP 只需覆盖约 25–35 个等价端点（projects、时间线读写、renders、model_settings、字幕/文字/基础效果）。现有前端已具备移动端适配：`MobileTabBar.vue`、`MobileEditorTabs.vue`、`MobileSheet.vue`、`usePortrait.ts`，约 189 处 `@media`；但手机竖屏预览区仅约 23dvh / 126px，直接操控需放大编辑态（见 `docs/research/preview-direct-manipulation-feasibility.md`）。

### 3.2 推荐路线：安卓「移动轻剪 / 伴侣版」（Phase 2）

**架构**：与 Windows 同构的「本地服务 + 同源 WebView」——
- Android 应用内启动一个 Kotlin 本地 HTTP 服务（Ktor/NanoHTTPD 等，仅绑 `127.0.0.1` 随机端口），**同源托管随包前端静态资源**并提供受限 API 子集 + 媒体 Range 流；
- WebView 加载 `http://127.0.0.1:<port>/`；现有前端只需在构建时保持相对 `/api`（可复用同一套 Vue 代码与移动端布局）；
- 原生能力（选图/选文件、导出到相册、录音权限、通知、设置）通过 JS Interface/Capacitor 插件暴露；
- 数据存应用私有目录（Room/SQLite + 文件目录），与桌面共用 `project.json` schema 1.7 与素材目录约定，支持项目文件夹导入/导出（通过系统文件选择器/分享）。

**移动 MVP 功能边界**（明确不做全量对齐）：
- 做：项目列表/新建/导入导出、素材导入（Photo Picker/SAF）、预览播放、时间线裁剪/分割/排序/变速、字幕与文字叠加、基础滤镜/LUT、录音与配音、TTS（云端）、1080p 导出（Media3 + MediaCodec，H.264/AAC）到相册、模型设置（base_url + API key，存 Android Keystore/EncryptedSharedPreferences）、无 Key 可打开与引导。
- 暂不做：完整多轨混合/全部转场/复杂文字动画/SVG 艺术字/本地 CED/本地 OpenCV 分析/语义检索/完整 Agent 自动剪辑（后续可做云端 ASR/视觉与轻量 Agent，或仅在 Windows 端提供）。

**工期估算**：MVP 约 **8–12 周（1.5–2 人月）**；补齐常用效果、版本历史与云端分析再 +8–12 周；全量对齐不建议在可预见周期内承诺。

### 3.3 FFmpeg 在安卓上的方案与许可证

- **原 ffmpeg-kit 已停止维护**：2025-01-06 归档，制品于 2025-04-01 从 Maven Central 下架，不应新接入。社区 fork（如 `ffmpegkit-maintained/ffmpeg`、16KB 适配 fork）可作备选，但需自行做 16KB 对齐、CVE 审计与长期维护评估。
- **官方推荐替代：AndroidX Media3 Transformer**（Apache-2.0）：支持转码、转封装、裁剪、拼接、音频处理与 Effect/GLSL 特效，使用平台硬件编解码（MediaCodec），包体小、无 GPL 问题；但没有与 `lut3d/gblur/convolution/overlay` 一一对应的滤镜，需要用 Effect/Shader 重写或降级。
- **许可证**：`libx264` 是 GPL，含 x264 的 FFmpeg/ffmpeg-kit `-gpl` 构建会使分发整体承受 GPLv3 义务。**闭源商用推荐 Media3 + MediaCodec 硬件编码**；确需 FFmpeg 滤镜时用 **LGPL 构建（不带 `--enable-gpl`/x264）**，动态链接可替换、随包附许可证与源码获取说明；避免 GPL 构建，除非应用开源或取得法务批准。
- Windows 同理：当前默认 `libx264` 是 GPL 构建。可选 (a) LGPL FFmpeg + 硬件编码（`h264_mf`/`h264_nvenc`/`h264_qsv`；导出审计实测 `h264_mf` 同速但 6 Mbps 下文件大约 76%，需调码率/质量验收）或 OpenH264；(b) 保留 GPL 构建并在法务/负责人书面确认后履行 GPL 义务（附许可证、源码获取方式、构建脚本；作为独立可执行文件分发）。**在对外发布前必须二选一并记录决策**。

### 3.4 手机特有问题与对策

- **存储与权限**：项目数据放应用私有目录（`filesDir`）；导入用 Android 13+ Photo Picker（无需存储权限）或 SAF；导出用 `MediaStore` 插入 `Movies/StoryForge`（`IS_PENDING` 原子完成）；不要申请 `MANAGE_EXTERNAL_STORAGE`。API 33+ 按类型用 `READ_MEDIA_VIDEO`/`READ_MEDIA_AUDIO` 或直接 Photo Picker。
- **后台导出被杀**：Android 14+ 用 Foreground Service，声明类型 `mediaProcessing`（必要时 `dataSync`），配 `FOREGROUND_SERVICE_MEDIA_PROCESSING`、`POST_NOTIFICATIONS` 运行时权限、常驻进度通知与运行时 `WakeLock`；任务队列/重试交给 WorkManager，持久化任务 checkpoint，被中断后可恢复或明确报告失败；引导用户关闭电池优化/允许后台运行；不要依赖 `onDestroy` 收尾。
- **发热降频**：监听 `PowerManager.getCurrentThermalStatus`，`MODERATE` 及以上降为 720p/降低码率/暂停排队；默认限制 1080p、串行导出、启用硬件编码、避免边充边导；超长项目分段导出并合并。
- **录音/麦克风**：WebView 中 `getUserMedia` 需 Manifest `RECORD_AUDIO` + 运行时申请 + `WebChromeClient.onPermissionRequest` 显式 `grant(resources)`，否则静默失败；需要安全上下文（localhost 视为安全）。
- **屏幕适配**：target 35+ 强制 edge-to-edge，需处理 WindowInsets/刘海/手势条，键盘 `adjustResize`；以竖屏为主，保留横屏编辑兜底；触摸热区 ≥44px。
- **签名与上架**：Google Play 用 AAB + Play App Signing，签名 v2/v3；**2026-08-31 起新应用与更新必须 target Android 16（API 36）**（可申请延期至 2026-11-01）；**2025-11-01 起面向 Android 15+ 的应用在 64 位设备必须支持 16KB page**，新增原生库（FFmpeg/ONNX 等）须按 16KB 对齐。国内商店通常要 APK、工信部 APP 备案、软件著作权、隐私政策/权限说明/SDK 清单与用户同意；含 AI 生成内容需按《人工智能生成合成内容标识办法》做显式/隐式标识并留内容审核机制（以各商店最新规范为准）。
- **Key 存储**：Android 用 Keystore 加密的 EncryptedSharedPreferences/DataStore 保存；JSON 配置中不回显明文；不写日志。

### 3.5 两平台共用 vs 必须分开

**共用（作为跨端契约，带版本号与契约测试）**：
- `project.json` schema（当前 1.7）与迁移语义、素材目录布局（source/assets/audio/fonts/renders）；
- **跨端路径规范（本次就落实）**：项目文件与工程文档不写 Windows 绝对路径；相对路径统一用 `/` 分隔；字体引用用项目内相对路径，效果/转场引用用 manifest ID 或相对路径；素材引用用项目内相对路径或 ID；`EditingDocument` 结构保持不变，仅在读写边界规范化与校验；
- `model_settings` 结构与 OpenAI 兼容接口协议（chat/embedding/ASR/TTS 的 base_url + API key）；
- 提示词模板与 Agent JSON 输出协议（`backend/app/agent/prompts.py` 约 17 KB）；
- effect manifest 格式与 LUT `.cube`、时间线/字幕数据结构；
- 前端 Vue 代码与移动端布局（WebView 同源加载）。

**必须分开**：
- 后端运行时（Windows：Python/FastAPI；Android：Kotlin 本地服务）；
- 数据库访问与迁移（SQLAlchemy+SQLite vs Room/SQLite；schema 保持同构）；
- 渲染导出（Pillow/NumPy/FFmpeg vs Media3 Transformer + MediaCodec）；
- 分析引擎（Python 子进程 + OpenCV/ONNX/CED vs 云端 API 或端侧轻量模型，MVP 不做本地分析）；
- 壳、更新、权限、后台、文件选择、通知、签名（Electron/NSIS vs Android WebView/Foreground Service/商店）。

---

## 4. 数据库方案

### 4.1 现状与可迁移面

- 本次按产品决策落地 SQLite（方案见 4.2）；以下盘点证据保留。
- 唯一强绑定 PostgreSQL/pgvector 的点：`models/analysis.py:22-29,167,184`（JSONB、`Vector(1024)`）；`retrieval_service.py:42-65`（`cosine_distance` + `ORDER BY`）；`init_db.py:11-50,273-293`（`CREATE EXTENSION vector`、HNSW 部分索引、PG 专用 DDL/ALTER）。`embedding_cache` 与 `analysis_documents.payload` 只是 JSON 读写，SQLite 的 JSON/TEXT 可直接承载。
- 已有基础：`init_db.py` 已写 SQLite 分支（`PRAGMA table_info` 补列）；`tests/conftest.py` 全量测试用 SQLite 建 11 张表；仅检索集成测试跳过 PG（`tests/test_retrieval_service.py:41-42`）。PostgreSQL 侧无存储过程、无原生 `ON CONFLICT`/`ARRAY`/`tsvector` 等。

### 4.2 推荐并实施：SQLite（WAL）+ 应用层向量检索 + 向量矩阵缓存

- **驱动**：SQLAlchemy 内置 `sqlite+pysqlite`，`database_url` 默认 `sqlite:///<data_dir>/storyforge.db`；`connect_args={"check_same_thread": False, "timeout": 15}`；连接事件执行 `PRAGMA journal_mode=WAL`、`PRAGMA synchronous=NORMAL`、`PRAGMA foreign_keys=ON`、`PRAGMA busy_timeout=5000`。
- **向量列**：新增可移植类型（如 `EmbeddingBlob(TypeDecorator)`，`LargeBinary`，写入 `numpy.asarray(v, dtype=np.float32).tobytes()`，读取 `np.frombuffer`）；去掉 `pgvector.Vector` 依赖；`embedding_dim` 保留校验 1024。
- **检索**：改 `RetrievalService.search`：先按 `project_id + is_active + embedding IS NOT NULL` 及过滤条件（media_id/kinds/时间范围）取候选行；用 NumPy 计算归一化向量的点积（余弦相似度）取 top-k；返回结构与排序语义不变。典型单项目 chunk 数为数百到数千，精确检索毫秒级且无 ANN 召回损失；超大规模再评估 `sqlite-vec`（**不作为 v1 必需依赖**）。
- **向量矩阵缓存（本次新增）**：按 `project_id` 缓存归一化后的 `float32` 矩阵（chunk 向量按行堆叠，向量写入时已归一化）及对应的轻量元数据/行索引映射；命中缓存时查询只做 `query_vec @ matrix.T` 后按过滤条件筛选并取 top-k。**失效时机**：项目内素材新增/删除/替换、分析入库完成/重新分析/active run 切换、embedding 重新生成、项目切换（切换时释放非当前项目缓存，默认只保留当前项目/LRU 1 个；应用重启自然失效）；缓存读写加锁保证多线程安全。**大项目分块**：单项目活跃 chunk 数超过阈值（默认 30,000）时不全量构建/驻留矩阵，按 media 或 chunk id 区间分批（每批 ≤ 5,000–10,000 行）加载计算每批 top-k，再归并全局 top-k，结果语义与全量计算一致；阈值可配置，需有单测覆盖阈值两侧与失效路径。
- **JSONB**：统一用 `JSON()`（移除 `pgvector`/`JSONB` import；如需保留 PG 兼容可继续 `JSON().with_variant(JSONB, "postgresql")`）。
- **并发**：分析入库、Agent、渲染各自线程写入，SQLite 写并发有限。用 WAL + busy_timeout + 短事务 + 应用层写锁/重试（捕获 `database is locked` 指数退避）；入库按批提交；`Base.metadata.create_all` 放启动早期、完成后再接请求。**验收要求**：多线程写入压测（模拟分析入库/Agent/渲染并发写）无 `database is locked` 失败。
- **建库/索引**：`init_db` 在 SQLite 上创建普通索引及部分唯一索引 `uq_active_run_per_media ON analysis_runs(media_id) WHERE is_active`（SQLite 支持 partial index）；不建 HNSW/不建扩展。`Base.metadata.create_all` + 轻量 schema 版本表/PRAGMA `user_version` 管理后续迁移（后续再考虑 Alembic）。
- **依赖清理**：`requirements.txt` 移除 `psycopg2-binary`、`pgvector`；保留 `SQLAlchemy`。

### 4.3 迁移成本与步骤

| 文件 | 改动 | 量级 |
| --- | --- | --- |
| `backend/app/models/analysis.py` | 去 JSONB/pgvector，向量列换 BLOB TypeDecorator | 小 |
| `backend/app/services/retrieval_service.py`（可新增 `vector_cache.py`） | `cosine_distance` → NumPy 余弦 + top-k；按项目归一化矩阵缓存、失效与 >3 万 chunk 分批计算 | ~120–200 行 |
| `backend/app/db/init_db.py` | SQLite 建索引/迁移分支，禁用 PG 扩展与 HNSW | 小 |
| `backend/app/db/session.py` | SQLite 默认、PRAGMA、超时/线程参数、写重试 | 小 |
| `backend/app/core/config.py` | `database_url` 默认值由 data_dir 推导 | 小 |
| `backend/app/services/embedding_service.py` | `EmbeddingCache.embedding` 读写适配 BLOB；相关写入后触发/通知缓存失效 | 小 |
| `requirements.txt` | 移除 psycopg2/pgvector/pytest（pytest 拆到 dev） | 小 |
| `backend/tests/test_retrieval_service.py` | 改为 SQLite 检索测试（不再 skip）；补缓存命中/失效与分批 top-k 一致性单测 | 中 |
| 多线程写入压测 | 模拟分析入库、Agent、渲染并发写，断言无 `database is locked` | 中 |
| 一次性迁移脚本 | 旧 PG → SQLite（逐表复制、向量转 BLOB、校验行数/计数） | 1–2 天 |

**总计**：核心改造约 3–5 人日 + 缓存/并发/回归测试 1–2 人日；旧数据迁移脚本另计。**结论：在 Windows 首发前完成**，避免「Windows 先带便携 PostgreSQL、安卓再换 SQLite」做两遍，也消除 PostgreSQL 子进程、端口、initdb、升级备份和 ~300 MB 包体。

### 4.4 备选：保留 PostgreSQL（仅记录，不推荐）

- Windows：随包便携 PostgreSQL + pgvector，启动器 `initdb` 到用户目录并拉起 postgres 子进程，随机端口、等待 `pg_isready`，停止时优雅关闭；增加约 250–350 MB；升级/备份需 pg_dump/restore；杀毒/端口/权限/崩溃残留问题多。
- 安卓：**不可行**（用户无法安装 PG，安卓也不能运行标准 PG 服务）。
- 仅当「必须 1 周内出内部 Windows 包且完全不能碰存储层」时作为临时过渡；正式发布前仍要完成 SQLite 迁移。

---

## 5. 首次启动体验

### 5.1 启动流程与建库

1. Electron 检查单实例 → 读取 `%APPDATA%\StoryForge\app-config.json` 的数据目录选择；**首次启动显示数据目录选择页**（默认 `%LOCALAPPDATA%\StoryForge`，可改到其他盘，例如 `D:\StoryForgeData`），选择后记住；之后在设置中改目录仅保存配置并提示**重启生效**，不做运行中迁移。
2. 初始化数据目录：创建目录、首次复制 `asset_library` 模板与默认配置（不放任何 Key），日志/崩溃/备份目录一并创建；程序目录只读。
3. 启动后端（统一 Python 运行时）→ `init_db` 在 SQLite 上 `create_all` + 索引/补列（毫秒到秒级），记录 schema 版本；不再连接外部数据库、不建扩展。
4. 初始化 `model_settings.json`：若不存在则写入 schema v2 默认配置（六用途预置 DashScope/MiMo 默认 `base_url` 与默认模型、Key 为空）；**不迁移开发机密钥**；从旧数据导入时才复制旧文件。
5. 后端就绪（`/api/health` 返回 storage/database ok）→ 显示窗口加载同源前端。
6. 前端检测模型配置状态：六个用途均未配置（无 Key）时，首页/设置页顶部显示**明确但不阻塞的横幅**：「尚未配置模型 API Key，AI 功能不可用；本地剪辑与导出可正常使用 → 去设置」。
7. 首次引导（可跳过）：模型配置（base_url 已预填、用户只需填 API Key + 测试连接）、可选素材库配置、数据目录说明/导入旧数据。

### 5.2 没填 Key 时的行为（当前已有基础）

- 启动不依赖 Key：`lifespan` 只建目录、建库、加载设置；缺 Key 时调用分析/Agent/TTS/Embedding 才返回 503 `MODEL_NOT_CONFIGURED`（Embedding 为 502 文案「向量化服务不可用」），前端应把错误转成可读提示并引导到设置页，而不是弹「未知错误」。
- 本地功能可用：创建项目、上传、预览、时间线编辑、波形、抽帧、导出 MP4 均不调模型。
- 建议在设置页/首页把每个能力依赖的用途写清（Agent→导演/剪辑；视频分析→视觉+ASR；检索→向量；配音→TTS），并提供「测试连接」逐项验证（现有 `ModelSettingsSection.vue` 已有测试连接按钮，可复用并强化错误展示）。
- 设置页预置 DashScope/MiMo 等默认 base_url（来自内置 provider 目录：DashScope 兼容 `https://dashscope.aliyuncs.com/compatible-mode/v1`、MiMo `https://api.xiaomimimo.com/v1`，Embedding 用 DashScope 原生地址），用户通常只需填 API Key；不要预置任何可用 Key；允许用户修改 base_url 或只配一个 OpenAI 兼容端点完成基础对话用途。
- 无 Key 时：应用可打开、本地功能（建项目/上传/预览/剪辑/导出）全部可用；AI 入口（分析/Agent/检索/TTS）给出明确引导到设置页，并保留后端 503/502 的可读提示，不崩溃、不出现「未知错误」。

### 5.3 素材库与设置

- 在线素材库默认关闭；用户可在设置里填 base_url + 只读 Agent Key；离线/未配置时编辑器不报错（错误限于素材库入口并给「去配置/离线不可用」提示）；改用安全 TLS 默认开启，禁止随包关闭校验的开发配置。
- 内置滤镜/转场/LUT 首次复制到数据目录 `asset_library`，之后由用户/在线库更新；项目字体/导入素材落在项目 `assets/`，保证项目可独立迁移。
- 数据目录可在设置中查看、修改（保存后提示重启生效，不做自动迁移）与备份/恢复；默认 `%LOCALAPPDATA%\StoryForge`，用户可选其他盘。

---

## 6. 发布前必须解决的问题清单

> 实施注记：本清单为方案时点待办。P0 阻塞项（数据目录、SQLite、静态托管/端口/token、无 Key 引导、外部二进制与模型收编、运行时统一、扫描隔离密钥）均已实现；**第 8 项未签名包 Defender/SmartScreen 干净 VM 实测仍待执行（未验证）**；**第 10 项备份/恢复、第 11 项检查更新入口未实现**；第 17 项 Key 仍为明文文件（DPAPI 未实现）；其余项以当前代码与阶段报告为准。

| # | 问题 | 平台 | 严重度 | 处理建议 |
| --- | --- | --- | --- | --- |
| 1 | **密钥与用户数据进包**：工作区存在 `backend/.env`、`storage/model_settings.json`、`analysis_engine/api_keys.json`、`storage/projects` 1.62 GB | Windows | P0 阻塞 | 干净构建 + 排除清单 + 构建后扫描产物（禁止出现 `api_key`/`sk-`/用户视频/仓库路径）；扫描确认包内只有模板；沿用 `.gitignore` 但构建脚本仍需独立排除。 |
| 2 | **数据目录解耦 + 首启可选目录**：默认数据落安装目录；`database_url` 必填；`.venv` 不可移动；冻结 `__file__` | Windows | P0 阻塞 | app_home/data_dir 分离；默认 `%LOCALAPPDATA%\StoryForge`，首启可选其他盘并记住（`%APPDATA%\StoryForge\app-config.json`）；改目录重启生效、不做运行中迁移；全部路径可注入绝对路径。 |
| 3 | **数据库嵌入式化 + 向量矩阵缓存**：PG/pgvector 用户装不了 | Windows | P0 阻塞 | 按第 4 节迁 SQLite + NumPy 检索 + 按项目归一化矩阵缓存（素材增删/重新分析/切项目失效；>30,000 chunk 分批计算）；清理依赖。 |
| 4 | **前端托管缺失 + 跨源 + 动态端口** | Windows | P0 阻塞 | FastAPI 挂静态资源 + SPA fallback；固定端口优先/自动回退；同源加载；localStorage 偏好迁移到服务端/Electron 配置。 |
| 5 | **首次启动与无 Key 体验** | Windows | P0 阻塞 | 首启数据目录选择与引导；设置页预置 DashScope/MiMo 默认地址（只需填 Key）；无 Key 可打开并横幅提示；错误 503/502 可读化；测试连接。 |
| 6 | **外部二进制与模型收齐/自检**：FFmpeg/FFprobe/resvg/CED 版本、滤镜能力、SHA256；缺 CED 时 `hard` 失败 | Windows | P0 阻塞 | 固化 FFmpeg 构建（先用本机 full 验收流程、尽量精简）并自动化验收（编码器/滤镜导出黄金样本）；CED 从受控归档入包并校验；启动自检与可读错误。 |
| 7 | **许可证记录**：FFmpeg 含 x264 的 GPL；CED 无许可文本；无根 LICENSE；中文字体授权 | Windows | P1（记录决策，不卡实施） | 先记录 FFmpeg 构建选型（libx264 GPL vs LGPL+硬件编码）与 CED 再分发风险，随包附 THIRD_PARTY_NOTICES/分发说明；不阻塞阶段推进；发布前确认记录即可。 |
| 8 | **未签名安装包在 Defender/SmartScreen 下验证（本次不做代码签名）** | Windows | P0 验证 | 比赛演示 + 小范围分发接受未签名：在 Windows Defender 与 SmartScreen 下实测下载/安装/运行；分发说明写明「未知发布者」与「更多信息→仍要运行」；记录验证结果；Tauri/正式发行新分支再考虑签名。 |
| 9 | **日志与崩溃反馈**：无文件日志/轮转/崩溃包 | Windows | P1（不阻塞发布） | 有余力时做：壳重定向日志 + Python 文件日志轮转 + faulthandler/crash 目录 + 一键导出诊断包（脱敏、不含 Key）；不作为发布阻塞。 |
| 10 | **数据备份与迁移**：项目/配置/DB 备份恢复 | Windows | P1（不阻塞发布） | 有余力时做：设置页备份 ZIP/恢复、单项目导出、旧环境导入；不作为发布阻塞。 |
| 11 | **更新入口与版本号**：无 `VERSION`、版本多处硬编码、无更新通道 | Windows | P1（不阻塞发布） | 建议统一 `VERSION` 注入；检查更新入口（v1 仅「检查更新 → 打开下载页」，`shell.openExternal`）有余力再做，不作为发布阻塞。 |
| 12 | **进程清理与超时**：父进程退出遗留 ffmpeg/ced；渲染无总超时 | Windows | P1（首发前） | Electron 退出时优雅关闭后端后 `taskkill /T /F` 或 Job Object 终止进程树；各 subprocess 进程树终止；渲染总超时与取消。 |
| 13 | **并发与数据库锁定**：SQLite 多线程写入 | Windows | P1（首发前） | WAL/busy_timeout/短事务/重试 + 多线程写入压测（验收：无 `database is locked`）；分析入库批量提交。 |
| 14 | **在线素材库配置安全**：开发配置指向固定公网并关闭 TLS 校验 | Windows | P1 | 不进包；运行时默认关闭；TLS 校验默认开启；用户自填。 |
| 15 | **单实例与本地 API 防护**：无鉴权、任意本机进程可调 API | Windows | P1 | 单实例锁；仅绑 127.0.0.1；随机启动 token 校验；CORS 收紧。 |
| 16 | **中文字体导出** | Windows | P1（不阻塞发布） | 优先随包 OFL 字体 + 默认字体路径（Windows 系统通常有 CJK 字体可兜底）；移除对 `C:/Windows/Fonts` 的唯一依赖。 |
| 17 | **Key 持久化安全**：`model_settings.json` 明文 | Windows | P2（可发布后） | 依赖用户目录 ACL 先上线；后续 DPAPI 加密；日志与 API 脱敏已具备。 |
| 18 | **Android 发布与上架**：target API 36、16KB page、签名、备案/软著/隐私 | Android（后续分支） | 后续 | 本次不做；材料见 3.4，发布后新分支再执行。 |
| 19 | **Android 功能范围与预期管理** | Android（后续分支） | 后续 | 明确「移动轻剪」定位与不支持清单。 |
| 20 | **依赖可复现与体积**：后端无 lock；`pytest` 在运行依赖；FFmpeg full 过大 | Windows | P1/P2 | 合并统一 lock（阶段一）、拆 dev 依赖、精简 FFmpeg；体积后续优化。 |
| 21 | **运行时统一 + OpenCV 审计 + 黄金样本回归**：两套 venv、numpy 版本冲突 | Windows | P0 阻塞 | 合并为一套 Python 3.12 运行时与统一依赖版本；审计 OpenCV 用途（能用 FFmpeg+Pillow 替代则移除并写明依据，不能替代则记录原因）；回归判据：确定性部分（抽帧、场景切分、VAD、帧差）严格对比，视觉/ASR 等模型调用用录制响应回放或只比结构完整性，不把模型语义差异当失败；阶段一结束实报统一运行时组装体积。 |
| 22 | **跨端路径规范**：项目文件若写 Windows 绝对路径/反斜杠将堵死安卓 | Windows | P1（本次落实） | `project.json`/分析产物/模型设置不写绝对路径；相对路径统一 `/`；字体用项目内相对路径、效果用 manifest ID/相对路径；`EditingDocument` 结构不变，在读写边界规范化与校验。 |

---

## 7. 分阶段实施计划（本次，按产品决策）

> 每阶段开始前先简述做法并等待确认；每阶段完成后跑测试、汇报改动文件和结果，确认后再进入下一阶段。**不改后端接口语义与 `EditingDocument` 结构**；确需改动先说明理由并等待批准。能并行的工作用子 agent 并行。

### 阶段一：运行时统一 + OpenCV 审计 + 黄金样本回归
- **统一依赖与运行时**：合并后端与引擎的 Python 依赖，统一 numpy 等版本，生成一份统一 lock；剔除 pytest 等非运行依赖；在单一 Python 3.12 环境（新 venv，不复用旧 venv）同时安装两侧依赖，验证 FastAPI 后端与引擎都可运行、无版本冲突。
- **OpenCV 审计**：逐处梳理 `backend/analysis_engine` 中 `cv2` 的实际调用（抽帧/读帧、场景检测 scenedetect 的依赖、图像差异/缩放/滤镜等），评估能否用 FFmpeg（抽帧/缩放/像素格式）+ Pillow/NumPy 等价替代；能替代则改代码并移除 `opencv-python`；不能替代的逐项说明原因与保留体积成本。
- **兼容性验证**：统一环境跑后端测试、引擎 `--check-env`、引擎自检、分析相关测试；确认原有 3.12 行为不变。
- **黄金样本回归对比（修订判据）**：选代表性黄金样本（`backend/analysis_engine/vedio` 的 3 个样本及 `outputs` / 测试 fixtures，含音轨与画面变化），升级前旧环境、升级后统一环境各跑一遍：
  - **确定性部分严格对比**：抽帧结果（帧数量/时间点/图像）、场景切分边界、VAD 语音区间、帧差/变化信号等，要求一致（仅允许明确的浮点噪声/文件路径/运行元数据差异，不允许边界或数值实质变化）；
  - **模型调用部分不比较语义**：视觉/ASR/汇总等云端模型调用使用**录制响应回放**（固定模型响应夹具，隔离云端抖动）或**只校验结构完整性**（字段齐全、JSON 可解析、引用可解析、chunk 数量与类型分布符合预期）；不拿模型输出语义差异当回归失败；
  - 记录逐项对比报告与结论，确定性部分通过才继续。
- **组装体积实测**：阶段一结束时组装统一运行时（embeddable Python + 单一 site-packages，区分含/不含 OpenCV）并实测体积，连同 CED（内嵌约 165 MB）、FFmpeg 等已知组件汇总上报，更新 2.5 表作参考。**CED 直接内嵌、不量化、不按需下载；300 MB 不是硬指标。**

**验收**：一套运行时同时启动后端与引擎；后端测试全绿；OpenCV 审计有明确结论与证据；确定性黄金样本部分严格一致、模型部分结构完整/回放一致；上报实测组装体积。

### 阶段二：SQLite 迁移 + 向量矩阵缓存
- 按 4.2/4.3 落地：SQLite 默认（WAL、busy_timeout、foreign_keys、check_same_thread）、移除 psycopg2/pgvector、`EmbeddingBlob`、`init_db` SQLite 索引/补列、`RetrievalService` NumPy 余弦检索。
- 向量矩阵缓存：按项目缓存归一化 `float32` 矩阵；素材增删/替换、重新分析/active run 切换、embedding 重新生成、切换项目时失效；单项目活跃 chunk 超过 30,000 时按批（每批 ≤5,000–10,000）计算并归并 top-k，不全量驻留；线程安全。
- 测试：检索测试改为在 SQLite 上跑通（不再 skip）；补缓存命中/失效/切换项目/阈值两侧/分批与全量结果一致性单测；多线程写入压测（模拟分析入库、Agent、渲染并发写）断言无 `database is locked`；后端全量测试通过。

**验收**：无 PostgreSQL/pgvector 可启动并完成分析→检索→Agent→导出闭环；检索测试在 SQLite 上通过；缓存单测与多线程写入压测通过；接口语义不变。

### 阶段三：数据目录解耦 + 前端静态托管 + 首次启动流程
- 数据目录：`app_home`（只读程序资源）与 `data_dir`（可写）彻底分离；`STORYFORGE_DATA_DIR`；默认 `%LOCALAPPDATA%\StoryForge`，首次启动可选其他盘并记住（Electron 配置 `%APPDATA%\StoryForge\app-config.json`）；改目录重启生效、不做运行中迁移；storage/asset_library/cache/model_settings/db/日志/崩溃全走数据目录。
- 后端：同源托管 `frontend/dist` + SPA fallback；`desktop_entry.py` 单 worker；`/api/health` 就绪；启动自检、日志与异常钩子基础；CORS 收紧；路径读写边界规范化（项目文件不写 Windows 绝对路径、相对路径用 `/`、字体/效果相对引用，`EditingDocument` 结构不变）。
- 首次启动：默认 `model_settings.json` 模板（DashScope/MiMo 默认 base_url、空 Key）；无 Key 提示与 AI 引导；设置页默认地址预填、用户只需填 Key；测试连接；503/502 错误可读化。
- 配置不再强制 `backend/.env`/`DATABASE_URL`；提供旧数据导入/迁移脚本（可选）；备份/恢复入口（本阶段或阶段四完成）。

**验收**：无需 `.env`/外部数据库即可启动；指定数据目录生效且程序目录只读可验证；前端同源访问、刷新路由不 404；首次启动可选目录并记住；无 Key 打开正常并显示引导；导出 `project.json` 中不含 Windows 绝对路径与反斜杠路径。

### 阶段四：Electron 壳 + 安装包 + 干净 Windows 虚拟机验收
- Electron：单实例、窗口、托盘、数据目录首启选择与记住、统一 Python 后端启动与健康等待、退出清理进程树、端口冲突回退、基础日志重定向；检查更新→打开下载页为 P1 可选（不阻塞发布）；安全基线 `nodeIntegration: false`、`contextIsolation: true`、`sandbox: true`、CSP、导航/外链白名单，渲染进程只经 HTTP 调后端。
- 打包：统一 Python 运行时 + 后端/引擎/网关源码 + 前端 dist + FFmpeg/ffprobe + resvg + CED/VAD + 中文字体 + 内置资产；electron-builder NSIS `currentUser` 安装包；构建后扫描确认无 `.env`、无真实 Key、无用户数据、无开发机绝对路径。
- 干净 Windows 虚拟机（无 Python/Node/FFmpeg）验收：**免管理员安装；断网启动；建项目、上传、剪辑、导出；无 Key 提示；填 Key 后分析/Agent/检索/TTS 全链路；包内无任何真实 Key 和用户数据**；同时实测未签名包在 Windows Defender/SmartScreen 下可下载、安装、运行并记录提示处理方式。

**验收**：以上全部通过；未改后端接口语义与 `EditingDocument` 结构；每阶段结果经确认后再进入下一阶段。

### 本次不做（发布后新分支）
- 安卓安装包与上架：Windows 发布后新分支（本次只落实跨端项目路径规范）。
- Tauri 壳、代码签名、静默自动更新/差分更新、DPAPI Key 加密、云端同步、Nuitka/性能优化等：发布后评估。

### 什么不解决不能发 vs 可以后置（本次范围）

- **不能发（阻塞）**：阶段一至四验收项；第 6 节 #1–#6、#8、#12、#13、#21、#22——运行时统一 + 确定性黄金样本回归、密钥/用户数据不进包、数据目录解耦与首启选择、SQLite + 向量矩阵缓存 + 多线程写入压测、前端静态托管 + 端口、无 Key 引导与默认地址预置、外部二进制/模型收齐与启动自检、未签名包在 Defender/SmartScreen 实测、进程清理、跨端路径规范。
- **P1（不阻塞发布，有余力再做）**：第 6 节 #7（许可证先记录决策）、#9 日志/崩溃包、#10 备份恢复、#11 检查更新入口与版本统一、#14 素材库安全、#15 单实例/local API 防护、#16 中文字体。
- **可发布后**：代码签名；安卓与 Tauri 新分支；静默自动更新/差分更新；DPAPI Key 加密；自动崩溃上报；性能优化；sqlite-vec；便携 PostgreSQL（已弃用）。

---

## 8. 需要改动的代码清单（汇总）

| 文件/新增 | 改动 |
| --- | --- |
| `backend/app/core/config.py` | `app_home`/`data_dir`；SQLite 默认 `database_url`；所有路径基准可注入；`frontend_dist_dir`、`gateway_root`；`connect_timeout`；不再强制 `.env` |
| `backend/app/main.py` | 挂载静态前端 + SPA fallback；启动自检；文件日志/异常钩子；可选 token 中间件 |
| `backend/desktop_entry.py`（新） | 读取端口/数据目录环境变量，单 worker 启动 uvicorn，日志重定向 |
| `backend/app/db/session.py`、`init_db.py` | SQLite 默认 + PRAGMA/WAL/busy_timeout/重试；SQLite 索引/部分唯一索引；schema 版本 |
| `backend/app/models/analysis.py` | 去 pgvector/JSONB，`EmbeddingBlob` 类型 |
| `backend/app/services/retrieval_service.py`（+ `vector_cache.py`） | NumPy 余弦检索（接口不变）；按项目归一化矩阵缓存、失效与 >30,000 chunk 分批计算 |
| `backend/app/services/embedding_service.py` | 向量缓存读写适配 BLOB；写入后触发/通知矩阵缓存失效 |
| `backend/app/services/analysis_engine.py` | `gateway_root`/解释器/引擎根目录显式配置；进程树终止 |
| `backend/analysis_engine/storyforge/config.py`、`doctor.py`、`main.py` | 允许绝对路径覆盖 FFmpeg/CED/resvg；放宽 venv 检查；`--gateway-root` 透传 |
| `backend/analysis_engine/`（OpenCV 审计相关） | 阶段一按审计结果用 FFmpeg+Pillow 替代 cv2 调用或记录保留原因；统一 numpy 版本 |
| `backend/app/rendering/*`、`services/waveform_service.py`、`services/timeline_subtitles.py`、`editing/media_probe.py` | FFmpeg/FFprobe/resvg 绝对路径；渲染总超时；取消清理进程树 |
| `backend/app/editing/`（读写边界） | 路径规范化：项目文件不写 Windows 绝对路径、相对路径统一 `/`、字体/效果相对路径或 ID；不改变 `EditingDocument` 结构 |
| `backend/requirements.txt` + `analysis_engine/requirements.txt` → 统一运行/dev 拆分 + lock | 统一 numpy 等版本；去 psycopg2/pgvector/pytest；显式 certifi；OpenCV 按审计结果 |
| `frontend/src/api/client.ts`、`routes`、`stores/editing.ts`、Settings/Home | 保持相对 `/api`；无 Key 横幅/引导；503/502 可读错误；设置页默认 base_url 预填；clientId/偏好迁服务端或 Electron 配置（可选） |
| `frontend/src/views/SettingsView.vue`、`components/settings/*` | 首启引导、能力-用途说明、默认地址预填（只需填 Key）、测试连接、数据目录修改（重启生效）、备份恢复入口、素材库默认关闭 |
| `electron/` 新工程（主进程/preload/渲染加载） | 单实例、托盘、数据目录首启选择与记忆、后端进程管理/健康检查/退出清理、检查更新→下载页、安全基线（nodeIntegration off、contextIsolation on、sandbox、CSP） |
| 新增构建脚本 | 统一 Python embeddable 运行时组装（单 site-packages）；FFmpeg 能力验收；electron-builder NSIS 配置；版本注入；包内容扫描（无 Key/无用户数据）；旧 PG→SQLite 迁移脚本 |
| 安卓新工程 | **本次不做**（Windows 发布后新分支） |

---

## 9. 未验证事项与后续验证建议

1. **干净 VM 验收未执行**：安装包在干净 Windows VM 中的安装/首启/选择数据目录/导出/卸载，以及 Windows Defender 与 SmartScreen 的拦截与提示，均未实测验证（`docs/release/vm-acceptance-checklist.md` 仍为空白）。
2. **未实现项（P1）**：数据目录备份/恢复 UI、应用内检查更新入口、`VITE_APP_VERSION` 注入、Key 的 DPAPI 加密；当前 Key 明文存于 `<data_dir>/model_settings.json`。
3. **历史数据未重跑**：阶段一至四报告中的测试通过数（如后端 608/618/621、前端 346）、黄金样本浮点差异、性能/体积数据与安装包哈希均为各自时点记录，本次文档修订未重新执行测试或打包；安装包哈希已与 `build/phase4/release` 现有文件核对一致。
4. **安卓分支未开始**：Chaquopy/Media3 等评估仅作后续参考，未做原型验证。
5. **本机 smoke 范围有限**：`phase4` 的本机 smoke 只覆盖健康检查、token 401/200、Cookie 属性与自动退出；不代表干净机器上的完整人工验收。

---

### 参考来源（外部）

- Google Play 目标 API 级别要求：<https://developer.android.com/google/play/requirements/target-sdk>
- Android 16 KB page 支持：<https://developer.android.com/guide/practices/page-sizes>
- FFmpeg 许可证与法律说明：<https://www.ffmpeg.org/legal.html>
- Media3 Transformer：<https://developer.android.com/media/media3/transformer/transformations>
- FFmpegKit 原仓库（已归档）/ 社区维护 fork：<https://github.com/arthenica/ffmpeg-kit>、<https://github.com/ffmpegkit-maintained/ffmpeg>
- Chaquopy 文档与许可：<https://chaquo.com/chaquopy/doc/current/android.html>、<https://chaquo.com/chaquopy/license/>
- Tauri 2 Updater：<https://v2.tauri.app/plugin/updater/>
