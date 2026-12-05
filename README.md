# StoryForge

StoryForge 是一个 AI 智能自动剪辑系统。当前版本已经打通「前端工作台 → FastAPI → 业务服务 → PostgreSQL / 本地文件存储」基础闭环，并接入了独立的视频分析引擎：视频可以创建、上传、分析、切块、向量化，并在项目内做语义检索；剪辑工作台已经支持多视频/音频/字幕轨、自定义文字、元素变换与关键帧、混合模式、曲线变速、标准转场参数清单、连续多轨预览，以及带封面的后端 FFmpeg 逐帧合成导出 MP4。导演 Agent 已接入：后端先从数据库汇总项目素材与内容分析，再调用真实模型生成故事板与镜头级方案，前端可以选择成片时长、启动作业、查看进度并审阅完整分镜。剪辑 Agent 仍是下一阶段的接入位置。

分析引擎保持独立进程：后端编排任务、记录进度、落盘两份 JSON、切块、Embedding 和检索；引擎只负责「视频 → 两份 JSON + 中间产物」，不连接数据库。

## 已实现

- 深色风格的 Vue 3 项目工作台（首页项目列表、创建项目、项目详情）
- 上传视频并创建项目；创建时必须选择视频方向（横屏 16:9 / 竖屏 9:16 / 方形 1:1），项目时间线、预览、AI 导演画幅和导出都会沿用它；创建时和详情页都可以一次选择多个视频批量上传，逐个显示上传进度与失败原因
- 项目删除：首页卡片和项目详情页都可以删除项目，二次确认后清理数据库记录、分析结果、导演作业、剪辑工程与整个项目目录
- 一键分析：项目详情点一次即可把所有未完成的视频加入分析队列（已分析跳过、失败重试、索引失败自动重建）
- 项目详情中的原始素材预览、项目元信息、处理流程、分析进度/摘要/场景面板、成片预览占位区
- 导演 Agent：后端从 `analysis_documents` 汇总全局 index（素材清单、场景、高光、台词），调用 DashScope `qwen3.8-flash` 生成故事板与镜头表；前端选择成片时长、启动、轮询进度、查看方案与警告
- 导演作业后台执行：`background=true` 时立即返回，状态按 `queued/loading/briefing/planning/scripting/validating/repairing` 推进；同一项目同时只允许一个作业。前端每 2 秒读取进度，显示已用时、动态进度条、阶段步骤、已读取素材/场景数，以及“第几幕 / 已产出多少镜头”
- 导演方案审阅：项目详情页和剪辑工作台左栏「导演方案」都能查看；工作台会读取最近一版完成的方案，按幕展示 logline、结构、镜头数、总时长、降级原因、自检 warnings 和每个镜头的素材区间/角色/置信度。项目还没有编辑故事板时，进入工作台会自动打开导演方案
- FastAPI 项目 CRUD 基础接口、视频上传、受控媒体流、健康检查
- SQLAlchemy + PostgreSQL 的 `projects` / `media_files` 两张表
- 每个项目独立的文件目录，统一由后端存储服务管理
- 上传文件类型、文件签名、文件名、大小校验；前端不接触服务器文件系统路径
- 视频分析引擎接入：子进程执行、串行任务队列、阶段进度、失败/partial 状态、重启恢复
- 两份分析 JSON 入库（`analysis_documents`），抽取 overall/scene/utterance/moment/frame/audio_event/change 七类语义块
- DashScope `qwen3.7-text-embedding-flash`（1024 维）批量 Embedding、`embedding_cache` 缓存、pgvector HNSW 索引
- 项目内多视频统一语义检索（调试接口），按 `media_id`、kind、时间范围过滤
- 前端分析面板：逐视频状态、进度轮询、overall 摘要、场景列表、点击场景跳转视频时间
- 剪辑工作台：`project.json` schema `1.3`，多视频/音频/字幕轨，同类轨道放不下时自动补轨，也支持手动添加/删除/移动轨道
- 独立音频素材：上传 MP3/WAV/M4A/AAC/FLAC/OGG，素材池显示音频卡片，可直接放到任意音轨叠加音乐
- 多轨连续预览：主时钟驱动播放头，所有可见视频轨按 index 叠加，所有音轨混音，所有字幕轨可同时显示文字
- 元素基础属性：x/y、缩放、旋转、透明度、锚点；变换与透明度支持关键帧（线性/缓入/缓出/缓入缓出）
- 自定义文字：工具栏「文字」在播放头新建；支持字体、字号、字重、斜体、颜色、描边、阴影、背景、对齐、行高、安全区
- 文本转语音：选中文字后在右栏「文字」选择音色与可选语气，调用 MiMo `mimo-v2.5-tts` 生成 WAV 配音；配音作为音频素材保存到项目，并自动放到文字起点所在的音频轨，可在检查器里试听
- 标准转场：`cross_dissolve` / `slide` / `wipe` / `zoom_dissolve` / `audio_crossfade`，参数清单见 `docs/transition-catalog.md` 与 `docs/transition-catalog.json`；不同素材之间也可转场，余量不足时冻结画面并警告
- 导出成片：可自由选择分辨率、帧率和视频码率（含常用预设与自定义），界面实时显示按“视频码率 + 音频 192 kbps”估算的文件大小；后端逐帧合成多轨、文字、变换、关键帧与转场，FFmpeg 编码 MP4（H.264/AAC），后台任务、进度轮询与下载
- 时间线片段操作：添加、移动、左右修剪、分割、删除（留空/波纹）、轨道锁定/静音/独奏/隐藏；右键菜单、拖动播放头、快捷键说明
- 片段检查器精确输入：时间线起点、素材入/出点、字幕时长按秒输入（保留毫秒），速度按倍率输入（0.25×–4×）；变速会同步联动音频，预览与导出都会按新速度处理
- 混合模式：视频片段支持正常、正片叠底、滤色、叠加、变暗/变亮、颜色减淡/加深、强光、柔光、差值、排除；预览用 CSS `mix-blend-mode`，导出用同一套 W3C 公式逐帧合成
- 变速：每条视频/音频片段在片段检查器的“变速”区选择匀速倍速或曲线；曲线用预设或鼠标拖动控制点，按平均速度积分改变片段总时长，整体倍速会与曲线叠加；预览与导出使用同一套源时间映射
- 视频封面：导出时可选“不设置 / 截取时间线某一帧 / 导入图片”，封面会作为 `attached_pic` 流写入 MP4，并可在导出记录里单独查看
- 时间线导航与多选：轨道区滚轮横向滚动、Ctrl+滚轮以指针为锚缩放；Ctrl+点击片段多选，轨道空白处拖动框选；多选后 Delete 批量删除、拖动整组移动，均只产生一个撤销点
- 撤销：每次编辑前保存上一版工程，`Ctrl+Z` / 工具栏「撤销」恢复删除、分割、移动、A/V 联动、轨道状态等操作；历史上限 50 步，保存在 `editing/undo/`
- 素材缩略图：素材池和视频/音频片段显示首帧/音频占位（前端离屏解码生成，缓存复用）
- 素材删除：素材池和项目详情可删除未被时间线引用的素材，连带清理源文件、分析目录、检索块、转录和故事板候选引用；素材仍在时间线使用时拒绝并提示
- 故事板与镜头：创建/编辑/批准、候选区间、从候选铺到 V1、`shot_id` 溯源、时间线对账
- 转录与字幕：从 active 分析 run 导入 VAD 句段、编辑句段、生成字幕、样式与 SRT 导出；生成字幕继续使用共享样式
- A/V 联动：视频片段同时创建音频、联动组的移动/修剪/分割/删除、解除后独立移动
- 素材库滤镜：内置 `warm_film` / `mono` / `cool_tone` / `vivid` / `soft_blur` / `sharpen` / `warm_lut` / `color_correct`，支持颜色矩阵、通道曲线、安全表达式、高斯模糊、锐化和 `.cube` 3D LUT；右侧检查器有独立「滤镜」标签页。在线素材库把 JSON manifest 放入 `ASSET_LIBRARY_DIR/filters/` 即可加载，详见 [docs/asset-library-manifests.md](docs/asset-library-manifests.md)
- 素材库转场：转场 manifest 可选择 `dissolve` / `slide` / `wipe` / `zoom_dissolve` / `audio_crossfade` 渲染原语并配置参数、时长和轨道类型；放到 `ASSET_LIBRARY_DIR/transitions/` 即可加载
- 核心效果：`opacity` / `audio_gain`；`color_correct` 已迁移为内置滤镜，旧工程直接按滤镜渲染
- 标记：时间线绝对时间标记，增删改、不随波纹删除移动
- 命名版本与检查点：项目级完整快照、恢复；`changes.jsonl` change feed 与 409 字段级变更；`workspace/<client_id>.json` 视图状态
- 乐观并发：写请求带 `expected_revision`，冲突返回 409；`idempotency.json` + `meta.last_write` 幂等重放
- 工程文件原子写、`.bak` 与快照恢复；响应 DTO 不暴露 `relative_path` / `provenance` / 快照路径等服务器字段
- UI 动画：当前版本忽略系统“减少动态效果”偏好，强制播放动画

以下内容 **明确未实现**：剪辑 Agent（把导演方案自动铺到时间线）、LangGraph、项目级合并 overall、多序列、效果参数关键帧、图片/文字卡、评论审阅、自动故事板候选检索、多用户与权限系统。

## 技术栈

| 层 | 技术 |
| --- | --- |
| 前端 | Vue 3, Vite, TypeScript, Element Plus, Pinia, Axios, Vue Router |
| 后端 | Python 3.11+, FastAPI, Pydantic, SQLAlchemy 2.x |
| 数据库 | PostgreSQL + pgvector |
| 分析引擎 | 独立 Python 3.12 venv，DashScope / MiMo / CED / Silero VAD |
| Embedding | DashScope `qwen3.7-text-embedding-flash`，1024 维 |
| 文件存储 | 本地文件系统（`storage/projects/`） |

## 目录结构

```text
StoryForge/
├── frontend/
│   ├── public/favicon.svg
│   ├── src/
│   │   ├── api/              # Axios 客户端、项目、分析、剪辑接口
│   │   ├── assets/           # 全局样式与设计变量
│   │   ├── components/       # 项目卡片、状态徽标、创建项目弹窗
│   │   │   └── editor/       # 素材池、时间线、片段检查器、预览
│   │   ├── layouts/          # 工作台外壳与导航
│   │   ├── router/
│   │   ├── stores/           # Pinia 项目与剪辑状态
│   │   ├── types/
│   │   ├── utils/
│   │   ├── views/            # 首页、项目详情、剪辑工作台、404
│   │   ├── App.vue
│   │   └── main.ts
│   ├── .env.example
│   ├── package.json
│   └── vite.config.ts
├── backend/
│   ├── app/
│   │   ├── api/
│   │   │   ├── deps.py       # 服务依赖装配
│   │   │   └── routes/
│   │   │       ├── health.py
│   │   │       ├── projects.py
│   │   │       ├── analysis.py
│   │   │       ├── editing.py
│   │   │       ├── editing_effects.py
│   │   │       ├── editing_storyboard.py
│   │   │       ├── editing_subtitles.py
│   │   │       ├── editing_versions.py
│   │   │       └── editing_workspace.py
│   │   ├── core/             # 配置、领域异常、JSON Pointer
│   │   ├── db/               # Engine / Session / 建表 + pgvector 检查
│   │   ├── editing/          # schema/迁移/存储/校验/服务/快照/change feed/workspace
│   │   ├── models/           # SQLAlchemy 模型（含分析四张表）
│   │   ├── schemas/          # Pydantic 请求/响应（含 editing）
│   │   ├── services/         # 项目、素材、分析、切块、Embedding、检索
│   │   ├── storage/          # 本地文件存储服务
│   │   └── main.py
│   ├── analysis_engine/      # 独立分析引擎（子进程调用）
│   │   ├── main.py
│   │   ├── storyforge/       # visual / audio / asr / aggregation / ...
│   │   ├── config.json
│   │   ├── api_keys.json     # 本地密钥文件（Git 忽略，不提交）
│   │   ├── models/           # Silero VAD
│   │   ├── ced.cpp/          # CED 运行时
│   │   └── outputs/          # 本地分析产物（Git 忽略）
│   ├── scripts/
│   │   └── import_analysis.py
│   ├── tests/
│   └── requirements.txt
├── storage/
│   └── projects/             # 运行时项目数据，已被 .gitignore 忽略
├── docs/
│   ├── architecture.md
│   ├── asset-library-manifests.md
│   ├── filter-customization.md
│   ├── postgresql.md
│   ├── [doc]editing-project-file-design.md
│   ├── [doc]editing-operation-review.md
│   └── 表说明.md
├── start-dev.bat             # Windows 一键启动前后端
├── .gitignore
└── README.md
```

## 快速启动

### 一键启动（Windows）

完成下面的前置条件和依赖安装后，双击仓库根目录的 `start-dev.bat`：

- 打开两个命令行窗口，分别启动 FastAPI（`http://127.0.0.1:8000`，带 `--reload`）和 Vite（默认 `http://127.0.0.1:5173`，监听 `0.0.0.0`；如果 5173 已被其他项目占用，会自动改用 `5180`）
- 等待两个服务就绪后自动打开浏览器
- 关闭 “StoryForge Backend” 和 “StoryForge Frontend” 两个窗口即可停止
- 启动前会检查 `backend/.env`、`backend/.venv` 和 `frontend/node_modules`

### 0. 前置条件

- Python 3.11+（已在 Python 3.12 验证）
- Node.js 18+（已在 Node 24 验证）
- PostgreSQL 14+（本机验证版本 19）
- pgvector 扩展（见 1.5；检索必需）
- FFmpeg / FFprobe 在 PATH 中（分析引擎与成片导出都需要；也可用 `FFMPEG_BIN` / `FFPROBE_BIN` 覆盖）
- 系统可执行 `psql`，或使用 pgAdmin 等工具

### 1. 创建 PostgreSQL 数据库

```sql
-- 在 psql 或 pgAdmin 中执行
CREATE ROLE storyforge WITH LOGIN PASSWORD 'replace_with_your_password';
CREATE DATABASE storyforge OWNER storyforge;
```

更完整的数据库初始化说明（包括手动建表 SQL）见 [docs/postgresql.md](docs/postgresql.md)。

### 1.5 安装 pgvector

```bat
set "PGROOT=D:\Program Files\PostgreSQL\19"
cd /d D:\
git clone --branch v0.8.7 https://github.com/pgvector/pgvector.git pgvector
cd pgvector
nmake /F Makefile.win
nmake /F Makefile.win install
```

以上命令需要在 **x64 Native Tools Command Prompt for VS**（管理员）中执行。安装后由 `postgres` 超级用户创建一次扩展：

```bat
"D:\Program Files\PostgreSQL\19\bin\psql.exe" -U postgres -d storyforge -c "CREATE EXTENSION vector;"
```

后端启动时会再次检查扩展；不可用时会直接报错。详细步骤见 [docs/postgresql.md](docs/postgresql.md)。

### 2. 配置并启动后端

```bash
cd backend

# Windows
python -m venv .venv
.venv\Scripts\activate
# macOS / Linux: python3 -m venv .venv && source .venv/bin/activate

pip install -r requirements.txt
```

复制环境变量模板：

```bash
# Windows PowerShell
Copy-Item .env.example .env
# macOS / Linux / Git Bash
cp .env.example .env
```

编辑 `backend/.env`，至少修改：

```dotenv
DATABASE_URL=postgresql+psycopg2://storyforge:你的密码@127.0.0.1:5432/storyforge
```

如果密码包含 `@`、`:`、`/` 等字符，需要先做 URL 编码。

启动：

```bash
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

- API 文档：<http://127.0.0.1:8000/docs>
- 健康检查：<http://127.0.0.1:8000/api/health>

首次启动且 `AUTO_CREATE_TABLES=true` 时，会自动创建 `projects`、`media_files`、分析相关四张表，以及 pgvector 扩展和 HNSW 索引。数据库连接失败或缺少 pgvector 时，后端会在启动阶段直接报错。

### 2.5 准备分析引擎

分析引擎有自己的虚拟环境，**不能直接把标准 venv 目录搬到另一台机器**；换路径后重建：

```bash
cd backend/analysis_engine
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt -i https://mirrors.aliyun.com/pypi/simple/
.venv\Scripts\python.exe main.py --check-env
.venv\Scripts\python.exe main.py --demo --output outputs\demo_check
```

`api_keys.json` 需要真实的 DashScope 与 MiMo key，已加入 `.gitignore` 并从 Git 跟踪中移除，只保留本地文件。仓库中只提交 `api_keys.example.json` 模板；不要提交真实 key。后端 Embedding 默认复用 `dashscope.api_key`。

### 3. 配置并启动前端

另开一个终端：

```bash
cd frontend
npm install
npm run dev
```

打开 <http://localhost:5173>。开发服务器会把 `/api` 代理到 `http://127.0.0.1:8000`，因此前端不需要单独配置后端地址。

可选的前端环境变量见 `frontend/.env.example`：

- `VITE_API_BASE_URL`：默认 `/api`。如果前后端分别部署、不使用 Vite 代理，改成完整地址，例如 `http://localhost:8000/api`。

### 4. 验证闭环

1. 首页点击「新建项目」，输入名称并可一次选择多个本地视频。
2. 创建成功后进入项目详情页，视频通过受控 API 播放。
3. 检查文件系统中出现：

   ```text
   storage/projects/project_<id>/
   ├── source/<你的视频文件>
   ├── analysis/
   ├── assets/frames/
   ├── assets/audio/
   ├── editing/
   ├── renders/
   └── logs/
   ```

4. 刷新首页，可以看到项目、素材数量、体积和上传状态。
5. 在项目详情页点击某个视频的「开始分析」，或直接点「一键分析 N 个视频」把所有未完成的视频一起加入队列；观察状态 `queued → running → succeeded/partial`，项目状态变为 `analyzing → analyzed`。
6. 完成后右侧显示 overall 摘要与场景列表；点击场景，原始视频会跳到对应时间。
7. 文件系统中出现 `analysis/{media_id}/{run_id}/analysis_detail.json`、`search_index.json` 和中间产物。
8. 回到项目详情，点击「进入剪辑工作台」；首次打开会生成 `editing/project.json`，包含素材库和一条默认序列（V1/A1/S1）。
9. 从左侧素材池把视频拖到 V1，或点「加入时间线」；拖动片段、拖左右手柄修剪、把播放头放进片段后按 `S` 分割、按 `Delete` 删除。
10. 刷新浏览器或重启后端再进入，时间线内容从 `project.json` 恢复；`editing/project.json.bak` 保存上一次成功写入。
11. P1 故事板：切到左栏「故事板」，新建故事板、添加镜头、用当前片段作候选、批准后绑定时间线，点「铺到 V1」。
12. P1 转录/字幕：选中一个已分析素材，打开左栏「转录」导入转录；编辑句段后「生成字幕到 S1」，在右栏「字幕」改内容/样式，或导出 SRT。
13. P1 音频/联动：素材池默认开启「同时创建音频」，加入视频后 A1 自动出现音频片段；检查器可解除联动后单独移动音频。
14. 多轨/文字/关键帧：工具栏「轨道」添加 V2/A2/S2；「文字」在播放头新建文字，可在右侧改字体/描边/阴影；片段或文字的「基础属性」里点菱形添加关键帧。
15. 转场：选中同一轨道首尾相接的两个片段（可以不同素材），在右栏「转场」选类型、时长、对齐与参数；时间线上会显示转场条。
16. 导出：点标题栏「导出成片」，先选分辨率和帧率（竖屏项目会给出 1080×1920、720×1280 等预设，也可直接输入宽高），再调视频码率；界面会实时显示预估文件大小。按需选择封面（当前时间线画面或导入图片），点「开始导出」。后台逐帧合成并显示进度，完成后下载 MP4，也可单独查看封面。静音/隐藏轨道会反映到成片。
17. 效果/标记：右栏「效果」加 `opacity`/`audio_gain`；播放头放在标尺上按 `M` 加标记。
18. 版本/界面恢复：右栏「版本」创建命名版本并恢复；播放头、缩放、横向滚动与选中状态会写入 `editing/workspace/<client_id>.json`，刷新后恢复。
19. 导演 Agent：完成所有视频分析后，在项目详情右栏填写需求、选择成片时长并「启动导演 Agent」。后端先从数据库汇总素材与分析结果，再调用 `DIRECTOR_LLM_MODEL` 生成方案；右侧状态会按读取素材 → 规划故事板 → 生成分镜推进，完成后可「查看完整方案」。真实模型一次运行通常需要数分钟，页面刷新后会自动恢复轮询。
20. 文本转语音：选中一条文字，在右栏「文字」里选择 MiMo 音色、可选填写语气，点「生成配音」。生成的 WAV 会保存为项目音频素材，并自动放到这条文字起点所在的音频轨；检查器里可以直接试听，音频片段也能继续移动、修剪和导出。

如果不想重新跑分析，可用已有样例 JSON 回填演示项目：

```bash
cd backend
.venv\Scripts\python.exe scripts/import_analysis.py
```

## 环境变量

后端所有配置通过 `backend/.env` 或进程环境变量提供，`backend/.env` 不会提交到 Git。

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `DATABASE_URL` | **必填** | SQLAlchemy 连接串，PostgreSQL 示例：`postgresql+psycopg2://user:pass@host:5432/db` |
| `AUTO_CREATE_TABLES` | `true` | 启动时调用 `CREATE TABLE IF NOT EXISTS` 等价逻辑 |
| `STORAGE_ROOT` | `../storage/projects` | 项目根目录。相对路径相对 `backend/` 解析 |
| `ASSET_LIBRARY_DIR` | `../storage/asset_library` | 素材库 manifest 根目录，下含 `filters/`、`transitions/` |
| `MAX_UPLOAD_SIZE_MB` | `2048` | 单个上传文件上限 |
| `ALLOWED_VIDEO_EXTENSIONS` | `.mp4,.mov,.avi,.mkv,.webm,.m4v` | 允许的上传后缀 |
| `CORS_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173` | 逗号分隔的允许来源 |
| `DEBUG` | `false` | 控制日志级别 |
| `ANALYSIS_ENGINE_ROOT` | `./analysis_engine` | 引擎目录，相对 `backend/` |
| `ANALYSIS_PYTHON` | `./analysis_engine/.venv/Scripts/python.exe` | 引擎解释器 |
| `ANALYSIS_CONFIG` | `./analysis_engine/config.json` | 引擎配置 |
| `ANALYSIS_API_KEYS_FILE` | `./analysis_engine/api_keys.json` | 引擎/Embedding key 文件 |
| `ANALYSIS_TIMEOUT_SECONDS` | `1800` | 单次分析超时 |
| `ANALYSIS_MAX_CONCURRENCY` | `1` | 分析 Worker 数；默认串行 |
| `ANALYSIS_KEEP_RUNS` | `2` | 每个视频保留最近几次 run 的中间产物 |
| `ANALYSIS_AUTO_START` | `false` | 预留；当前上传后不自动分析 |
| `DIRECTOR_LLM_BACKEND` | `openai` | `openai` 走 OpenAI 兼容接口；`stub` 为离线确定性导演（测试用） |
| `DIRECTOR_LLM_BASE_URL` | `https://dashscope.aliyuncs.com/compatible-mode/v1` | 模型兼容接口地址 |
| `DIRECTOR_LLM_MODEL` | `qwen3.8-flash` | 导演模型名 |
| `DIRECTOR_LLM_API_KEY` | 空 | 为空时复用 `analysis_engine/api_keys.json -> dashscope.api_key` |
| `DIRECTOR_LLM_TIMEOUT_SECONDS` | `120` | 单次模型调用超时 |
| `DIRECTOR_LLM_MAX_TOKENS` | `8192` | 单次模型输出上限 |
| `DIRECTOR_LLM_COST_PER_1K_TOKENS` | `0.002` | 仅用于导演内部成本上限估算，不是真实账单 |
| `DIRECTOR_MAX_WORKERS` | `2` | 后台导演作业线程数 |
| `DIRECTOR_CONVERSATION_CONTEXT_MESSAGES` | `12` | 每轮导演对话带回的历史消息数 |
| `DIRECTOR_CONVERSATION_MAX_AFFECTED_SHOTS` | `40` | 单次修订最多影响的镜头数 |
| `DIRECTOR_DETAIL_AUTO_APPLY_MAX_SHOTS` | `5` | 细节修改自动应用的影响上限 |
| `DIRECTOR_CONVERSATION_TIMEOUT_SECONDS` | `120` | 单轮导演对话超时 |
| `EDITING_AGENT_BACKEND` | `stub` | 剪辑 Agent 实现；当前只有离线 stub |
| `EDITING_AGENT_BASE_URL` | 空 | 预留：独立部署的剪辑 Agent 地址 |
| `EDITING_AGENT_TIMEOUT_SECONDS` | `120` | 剪辑 Agent 调用超时 |
| `TTS_MODEL` | `mimo-v2.5-tts` | 文本转语音模型 |
| `TTS_VOICE` | `mimo_default` | 默认预置音色 |
| `TTS_TIMEOUT_SECONDS` | `120` | 单次 TTS 请求超时 |
| `TTS_MAX_CHARS` | `2000` | 单次朗读字数上限 |
| `MIMO_API_KEY` | 空 | 为空时复用 `analysis_engine/api_keys.json -> mimo.api_key` |
| `MIMO_BASE_URL` | 空 | 为空时复用 `analysis_engine/api_keys.json -> mimo.base_url` |
| `VECTOR_BACKEND` | `pgvector` | 向量存储后端 |
| `EMBEDDING_PROVIDER` | `dashscope` | `dashscope` 或测试用 `fake` |
| `EMBEDDING_MODEL` | `qwen3.7-text-embedding-flash` | Embedding 模型 |
| `EMBEDDING_DIM` | `1024` | 向量维度 |
| `EMBEDDING_BATCH_SIZE` | `16` | 每批文本数 |
| `EMBEDDING_REGION` | `beijing` | 决定默认 DashScope endpoint |
| `EMBEDDING_BASE_URL` | 空 | 覆盖默认 endpoint |
| `EMBEDDING_API_KEY` | 空 | 为空时读取 `api_keys.json -> dashscope.api_key` |
| `EMBED_MAX_FRAME_CHUNKS_PER_RUN` | `2000` | 单次 run 的帧块上限 |
| `EDITING_LOCK_TIMEOUT_SECONDS` | `5` | 剪辑工程文件锁等待上限；超时返回 503 |
| `EDITING_MAX_DOCUMENT_MB` | `32` | `project.json` 读取/写入大小上限 |
| `EDITING_DEFAULT_FPS` | `30` | 新建序列的默认帧率 |
| `EDITING_DEFAULT_WIDTH` | `1920` | 新建序列的默认宽（横屏长边；竖屏/方形按项目方向换算） |
| `EDITING_DEFAULT_HEIGHT` | `1080` | 新建序列的默认高（横屏短边；竖屏/方形按项目方向换算） |
| `EDITING_DEFAULT_SAMPLE_RATE` | `48000` | 新建序列的默认音频采样率 |
| `EDITING_DEFAULT_COLOR_SPACE` | `sdr_rec709` | 新建序列的默认色彩空间 |
| `EDITING_DEFAULT_LANGUAGE` | `zh-CN` | 工程文档语言默认值 |

> 真实数据库密码只存在于本地 `.env`，仓库中的 `.env.example` 使用占位符。剪辑工作台 P1 假设单 uvicorn worker；多 worker 部署会让进程内锁和快照索引竞争。

## API

基础前缀：`/api`

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/health` | 返回 API、数据库、存储健康状态 |
| `GET` | `/projects` | 项目列表（含素材摘要） |
| `POST` | `/projects` | 创建项目，请求体 `{ "name": "项目名称", "orientation": "landscape" \| "portrait" \| "square" }`；`orientation` 必填 |
| `DELETE` | `/projects/{project_id}` | 删除项目，同时清理素材文件、分析数据、导演作业和整个项目目录，不可恢复 |
| `GET` | `/projects/{project_id}` | 项目详情（含 `media_files`） |
| `POST` | `/projects/{project_id}/upload` | `multipart/form-data` 上传视频，字段名 `file` |
| `GET` | `/projects/{project_id}/media/{media_id}/content` | 受控读取素材内容，支持 HTTP Range，用于播放器预览 |
| `POST` | `/projects/{project_id}/director` | 创建导演作业；省略 `index` 时后端从项目素材与 active 分析结果汇总；`background=true` 立即返回并后台执行 |
| `GET` | `/projects/{project_id}/director/jobs` | 项目导演作业列表（按开始时间倒序） |
| `GET` | `/projects/{project_id}/director/jobs/{job_id}` | 作业状态、阶段、成本与错误 |
| `GET` | `/projects/{project_id}/director/jobs/{job_id}/progress` | 实时进度：素材/场景数、已用时、已完成幕数、已产出镜头数；前端每 2 秒轮询 |
| `POST` | `/projects/{project_id}/director/jobs/{job_id}/run` | 执行或续跑一个 queued/failed 作业 |
| `GET` | `/projects/{project_id}/director/jobs/{job_id}/plan` | 读取 `DirectorPlan` JSON（未生成时 404） |
| `POST` | `/projects/{project_id}/director/jobs/{job_id}/cancel` | 取消未结束的作业 |
| `POST` | `/projects/{project_id}/director/jobs/{job_id}/review` | `{approve, feedback}`，用于 `policy.hitl=true` 的人工确认 |
| `POST` | `/projects/{project_id}/director/sessions` | 创建/恢复导演对话会话；优先绑定剪辑工程里的首轮方案 |
| `GET` | `/projects/{project_id}/director/sessions/{session_id}` | 会话状态、当前方案版本、首轮绑定状态 |
| `GET` | `/projects/{project_id}/director/sessions/{session_id}/messages` | 对话历史 |
| `POST` | `/projects/{project_id}/director/sessions/{session_id}/messages` | 发送修改意图；返回导演回复、`storyboard_revision` 或 `detail_edit` 产物 |
| `GET` | `/projects/{project_id}/director/artifacts/{artifact_id}` | 修改产物详情与应用回执 |
| `POST` | `/projects/{project_id}/director/artifacts/{artifact_id}/confirm` | 确认并应用修改 |
| `POST` | `/projects/{project_id}/director/artifacts/{artifact_id}/cancel` | 取消未应用的修改 |
| `GET` | `/projects/{project_id}/editing/agent/capabilities` | 剪辑 Agent 能力清单（当前为 stub） |
| `POST` | `/projects/{project_id}/editing/agent/artifacts/dry-run` | 剪辑 Agent 预览修改 |
| `POST` | `/projects/{project_id}/editing/agent/artifacts/apply` | 剪辑 Agent 应用修改（当前 stub 返回 `unsupported`） |
| `POST` | `/projects/{project_id}/media/{media_id}/analysis?force=false` | 启动分析，202 + run；已有 active run 时普通启动 409 |
| `POST` | `/projects/{project_id}/analysis/start-all` | 一键分析：把所有未完成视频加入队列；已分析跳过、失败重试、索引失败重建，返回逐视频动作汇总 |
| `GET` | `/analysis/runs/{run_id}` | 查询状态、阶段、进度、warnings/error |
| `GET` | `/projects/{project_id}/analysis` | 每个视频的最新 run 列表 |
| `GET` | `/analysis/runs/{run_id}/detail` | 返回 `analysis_detail.json` payload |
| `GET` | `/analysis/runs/{run_id}/overall` | 返回 `search_index.json` payload |
| `POST` | `/analysis/runs/{run_id}/reindex` | 只重跑切块/Embedding/入库，202 |
| `POST` | `/projects/{project_id}/analysis/search` | 调试用向量检索（非 Agent 正式工具） |
| `GET` | `/projects/{project_id}/editing` | 打开剪辑工作台；首次调用生成 `editing/project.json`，返回素材、序列、settings、warnings |
| `POST` | `/projects/{project_id}/editing/undo` | 撤销上一步编辑，返回恢复后的完整工程；没有历史时 409 `EDITING_UNDO_UNAVAILABLE` |
| `POST` | `/projects/{project_id}/upload` | 上传视频或音频素材（MP4/MOV/… 或 MP3/WAV/M4A/AAC/FLAC/OGG） |
| `DELETE` | `/projects/{project_id}/media/{media_id}` | 删除未被时间线使用的素材；同时清理源文件、分析结果和引用 |
| `POST` | `/projects/{project_id}/editing/sequences/{sequence_id}/items` | 添加视频/音频/文字片段；`expected_revision` 必填，可省略 `track_id`（自动选空闲同类轨，必要时补轨）和 `timeline_start_ms`（默认追加） |
| `POST` | `/projects/{project_id}/editing/sequences/{sequence_id}/items/{item_id}/move-to-track` | 把片段移动到另一条兼容轨道 |
| `POST` | `/projects/{project_id}/editing/sequences/{sequence_id}/tracks` | 添加视频/音频/字幕轨道 |
| `DELETE` | `/projects/{project_id}/editing/sequences/{sequence_id}/tracks/{track_id}` | 删除空轨道（同类型至少保留一条） |
| `PATCH` | `/projects/{project_id}/editing/sequences/{sequence_id}/items/{item_id}` | 移动 / 左右修剪 / 启用片段；至少提交一个字段 |
| `POST` | `/projects/{project_id}/editing/sequences/{sequence_id}/items/{item_id}/split` | 在时间线绝对时间 `at_ms` 分割片段 |
| `DELETE` | `/projects/{project_id}/editing/sequences/{sequence_id}/items/{item_id}?expected_revision=N&mode=lift&ripple_scope=linked` | 删除片段；`lift` 留空、`ripple` 前移，作用域 `linked`/`track`/`all_tracks` |
| `POST` | `/projects/{project_id}/editing/sequences/{sequence_id}/items/batch-move` | 一次移动多个片段（可跨轨）；自动保持 A/V 联动组同步，校验终点重叠，单次 revision |
| `POST` | `/projects/{project_id}/editing/sequences/{sequence_id}/items/batch-delete` | 一次删除多个片段；联动组自动展开，支持 `lift`/`ripple`，单次 revision |
| `PATCH` | `/projects/{project_id}/editing/sequences/{sequence_id}/tracks/{track_id}` | 轨道锁定/静音/独奏/隐藏 |
| `POST` | `/projects/{project_id}/editing/sequences/{sequence_id}/linked-groups` | 手动建立 A/V 联动 |
| `DELETE` | `/projects/{project_id}/editing/sequences/{sequence_id}/linked-groups/{group_id}` | 解除联动 |
| `GET` | `/projects/{project_id}/editing/sequences/{sequence_id}/validate` | 时间线校验 |
| `POST/GET/PATCH` | `/projects/{project_id}/editing/storyboards...` | 故事板、镜头、校验、批准、绑定、对账 |
| `POST` | `/projects/{project_id}/editing/assets/{asset_id}/transcript/import` | 从 active 分析 run 导入转录 |
| `PATCH` | `/projects/{project_id}/editing/transcripts/{transcript_id}/segments/{segment_id}` | 修改转录句段 |
| `POST` | `/projects/{project_id}/editing/sequences/{sequence_id}/subtitles/generate` | 从转录生成 S1 字幕 |
| `GET` | `/projects/{project_id}/editing/sequences/{sequence_id}/subtitles/export` | 导出 SRT |
| `PATCH` | `/projects/{project_id}/editing/text-styles/{style_id}` | 修改字幕样式 |
| `POST` | `/projects/{project_id}/editing/tts` | 文本转语音：`{text, voice?, style?}`，调用 MiMo `mimo-v2.5-tts`，返回生成的音频 `media_id`/时长；音频落盘为项目音频素材 |
| `GET/POST` | `/projects/{project_id}/editing/effects/catalog`、`.../items/{item_id}/effects` | 核心效果 + 素材库滤镜目录，以及效果增删改 |
| `GET` | `/projects/{project_id}/editing/effects/luts/{filter_type}` | 获取 LUT 滤镜的 RGBA8 3D 纹理（供预览 WebGL 使用） |
| `GET` | `/projects/{project_id}/editing/transitions/catalog` | 内置 + 素材库转场参数清单；含 `source`、`version`、`errors` |
| `POST/PATCH/DELETE` | `/projects/{project_id}/editing/sequences/{sequence_id}/transitions...` | 转场增删改，支持 `type` / `params` |
| `POST` | `/projects/{project_id}/editing/renders` | 后台导出 MP4；可带 `cover`，以及可选的 `width` / `height` / `fps` / `video_bitrate_kbps` 覆盖序列规格，返回任务状态 |
| `POST` | `/projects/{project_id}/editing/renders/covers` | 上传封面图片，返回 `cover_id` |
| `POST` | `/projects/{project_id}/editing/renders/cover-preview` | 截取时间线某一帧作为封面预览（PNG） |
| `GET` | `/projects/{project_id}/editing/renders`、`.../renders/{job_id}` | 导出任务列表/进度 |
| `GET` | `/projects/{project_id}/editing/renders/{job_id}/cover` | 下载成片封面 |
| `GET` | `/projects/{project_id}/editing/renders/{job_id}/file` | 下载已完成的 MP4 |
| `POST/PATCH/DELETE` | `/projects/{project_id}/editing/sequences/{sequence_id}/markers...` | 标记增删改 |
| `GET/POST/DELETE` | `/projects/{project_id}/editing/versions`、`.../checkpoints` | 命名版本与检查点 |
| `GET` | `/projects/{project_id}/editing/changes?since_revision=N` | change feed |
| `GET/PUT` | `/projects/{project_id}/editing/workspace?client_id=...` | 视图状态（不进 revision） |

示例：

```bash
curl -X POST http://127.0.0.1:8000/api/projects \
  -H "Content-Type: application/json" \
  -d '{"name":"城市夜行的三分半"}'

curl -X POST http://127.0.0.1:8000/api/projects/project_xxxxxxxxxxxx/upload \
  -F "file=@/path/to/video.mp4"
```

错误处理约定：

- `404`：项目或素材不存在；素材文件缺失时访问流接口也会返回 404
- `415`：后缀不被允许，或文件内容与视频容器签名不匹配
- `413`：超过 `MAX_UPLOAD_SIZE_MB`
- `422`：请求参数校验失败（FastAPI / Pydantic）
- `500`：未预期的存储或服务异常（不会向客户端泄漏服务器路径）

剪辑接口的错误统一返回 `{ "detail": { "code", "message", ... } }`：

| HTTP | code | 场景 |
| --- | --- | --- |
| `409` | `EDITING_REVISION_CONFLICT` | `expected_revision` 过期，前端提示刷新 |
| `409` | `EDITING_SEQUENCE_LOCKED` | 序列或轨道被锁定 |
| `503` | `EDITING_PROJECT_BUSY` | 另一个写入占用工程文件锁 |
| `404` | `EDITING_ASSET_NOT_FOUND` / `EDITING_ITEM_NOT_FOUND` / `EDITING_SEQUENCE_NOT_FOUND` / `EDITING_TRACK_NOT_FOUND` | 引用对象不存在 |
| `422` | `EDITING_ITEM_OVERLAP` / `EDITING_SOURCE_RANGE_EXCEEDED` / `EDITING_INVALID_TIME_RANGE` / `EDITING_VALIDATION_FAILED` | 同轨重叠、素材窗口越界、非法时间、文档校验失败 |
| `409` | `EDITING_TRACK_LOCKED` / `EDITING_STORYBOARD_NOT_APPROVED` / `EDITING_ANALYSIS_NOT_READY` / `EDITING_TRANSCRIPT_EXISTS` | 轨道锁定、故事板未批准、分析未就绪、重复导入转录 |
| `422` | `EDITING_KEYFRAMES_NOT_SUPPORTED` / `EDITING_EFFECT_UNSUPPORTED` / `EDITING_TRANSITION_INVALID_CUT` / `EDITING_LINKED_GROUP_INVALID` | 效果参数关键帧暂不支持、非法转场/参数、联动组非法；素材余量不足改为 warning（冻结画面） |
| `404` | `EDITING_STORYBOARD_NOT_FOUND` / `EDITING_SHOT_NOT_FOUND` / `EDITING_TRANSCRIPT_NOT_FOUND` / `EDITING_TEXT_STYLE_NOT_FOUND` / `EDITING_EFFECT_NOT_FOUND` / `EDITING_TRANSITION_NOT_FOUND` / `EDITING_LINKED_GROUP_NOT_FOUND` / `EDITING_MARKER_NOT_FOUND` / `EDITING_VERSION_NOT_FOUND` / `EDITING_CHECKPOINT_NOT_FOUND` | P1 引用对象不存在 |
| `409` | `EDITING_CHANGE_FEED_GAP` | change feed 请求区间已经轮转丢失，需要刷新增量 |
| `500` | `EDITING_DOC_UNRECOVERABLE` / `EDITING_DOC_TOO_LARGE` / `EDITING_UNSUPPORTED_SCHEMA` / `EDITING_SCHEMA_MIGRATION_FAILED` / `EDITING_SNAPSHOT_CORRUPT` | 主文件/备份/快照都不可用、文档超限、schema 不支持、1.0→1.1 迁移失败、快照校验失败 |

## 数据模型

### `projects`

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | `VARCHAR(40)` PK | 形如 `project_ab12cd34ef56` |
| `name` | `VARCHAR(120)` | 项目名称 |
| `status` | `VARCHAR(32)` | `created` / `uploaded` / `analyzing` / `editing` / `rendering` / `completed` / `failed` |
| `created_at` | `TIMESTAMPTZ` | 创建时间 |
| `updated_at` | `TIMESTAMPTZ` | 更新时间，由 ORM 自动刷新 |

### `media_files`

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | `VARCHAR(40)` PK | 形如 `media_ab12cd34ef56` |
| `project_id` | `VARCHAR(40)` FK | 级联删除到 `projects.id` |
| `file_name` | `VARCHAR(255)` | 展示用文件名（已清洗路径与控制字符） |
| `file_path` | `VARCHAR(500)` | 相对项目目录的路径，如 `source/video.mp4`，**不通过 API 暴露** |
| `file_type` | `VARCHAR(32)` | 当前为 `video` |
| `file_size` | `BIGINT` | 字节数 |
| `created_at` | `TIMESTAMPTZ` | 入库时间 |

### 分析相关表

| 表 | 作用 |
| --- | --- |
| `analysis_runs` | 一次视频分析任务：引擎状态、索引状态、阶段、进度、产物路径、warnings/error、`is_active` |
| `analysis_documents` | 每次 run 恰好两条：`overall`（`search_index.json`）和 `detail`（`analysis_detail.json`），保存 JSONB payload 与 sha256 |
| `analysis_chunks` | 七类语义块（overall/scene/utterance/moment/frame/audio_event/change）、JSON Pointer `ref`、时间范围、`vector(1024)` |
| `embedding_cache` | `(text_sha256, model, dim)` 维度的文本向量缓存 |

`analysis_chunks` 使用 HNSW `vector_cosine_ops`，`is_active` 与 active run 同步；`uq_active_run_per_media` 保证每个视频最多一个 active run。

## 分析流程

```text
点击开始分析
  → analysis_runs(queued) + 项目 analyzing
  → 单线程 Worker 串行执行 analysis_engine/main.py
  → debug/progress.jsonl 驱动 stage/progress 轮询
  → 校验两份 JSON → analysis_documents
  → 七类切块 → DashScope Embedding（缓存）→ analysis_chunks
  → 新 run active、旧 run inactive → 项目 analyzed
  → 前端显示 overall + 场景，点击场景跳转视频时间
```

失败时引擎状态为 `failed`，项目回到 `uploaded`（若没有旧的 active run）；引擎成功但索引失败时保留 `succeeded/partial + index_status=failed`，可只重跑 reindex。后端重启会把 running 标记失败、queued 重新入队。

## 文件存储与安全

- 所有项目文件都位于 `STORAGE_ROOT/{project_id}/` 下，项目创建时即建立 7 个子目录。
- 项目 ID 由后端生成，存储层使用严格正则校验，避免路径穿越。
- 上传文件名只保留 basename，清洗路径分隔符、控制字符和非法字符；重名文件自动追加短随机后缀。
- 除后缀外，会读取文件头做容器签名检查（MP4/MOV/M4V 的 `ftyp`、AVI 的 `RIFF...AVI `、MKV/WebM 的 EBML）。这只是基础校验，不是完整的媒体探测。
- 上传使用 `.part` 临时文件并在成功后原子重命名；超限或失败会清理临时文件。
- 数据库中只保存项目内相对路径；对外 API 只返回 `project_id` / `media_id`，播放时由后端解析并校验真实路径。
- 剪辑工程文档位于 `editing/project.json`，同目录还有 `project.json.bak`（上一次成功写入）和运行时 `.project.lock`：

```text
storage/projects/project_<id>/editing/
├── project.json                 # 唯一可编辑真源（schema 1.3）
├── project.json.bak             # 上一次成功写入
├── project.json.pre-1.1.*       # 1.0 → 1.1 迁移前备份
├── .project.lock                # 进程内 + 跨进程文件锁
├── changes.jsonl                # 追加式变更流（10MB × 5 轮转）
├── idempotency.json             # 幂等账本
├── undo/*.json                  # 每次用户编辑前的上一版工程，最多 50 份
├── workspace/<client_id>.json   # 视图状态，不进 revision
└── snapshots/
    ├── index.json               # 版本/检查点索引
    ├── versions/ver_*.json      # 不可变命名版本
    └── checkpoints/ckp_*.json   # 不可变检查点
```

- 写入顺序为：读 → 改 → Pydantic 校验 → 语义校验 → 临时文件 + fsync → 记录撤销点（用户编辑）→ 备份当前主文件 → 原子替换 → 追加 change feed → 幂等记账。撤销恢复完整文档并递增 revision，不进入 idempotency 重放。主文件损坏时自动尝试 `.bak`，再尝试最新快照；恢复写回不会用损坏文件覆盖唯一好备份。
- 工程文档 schema 1.0 打开时自动迁移到 1.1：先写 `project.json.pre-1.1.*`，补齐默认文本样式和 P1 字段，revision +1；迁移失败保留原文件并返回 `EDITING_SCHEMA_MIGRATION_FAILED`。
- `storage/projects/*`、`.env`、`node_modules/`、`.venv/` 等均已加入 `.gitignore`。

## 为后续 Agent / 执行器预留的位置

- **按 `project_id` 获取上下文**：Agent 调用后端服务读取项目与素材元数据，而不是依赖本地绝对路径。
- **`analysis/{media_id}/{run_id}/`**：每次分析的两份 JSON 与中间产物；数据库保留 JSONB payload 和语义块。
- **`editing/`**：schema 1.3 工程文档（多轨 + 素材库 + 故事板 + 转录 + 文字样式 + 效果/转场/标记 + 元素变换/关键帧 + 混合模式/速度曲线），以及版本快照、撤销历史、change feed、幂等账本和 workspace。
- **`covers/`**：导入的封面图片；渲染时按成片画幅裁切。
- **`renders/`**：导出任务目录，每个任务包含 `snapshot.json`、`status.json`、`cover.jpg` 与 `output.mp4`；通过 `editing/renders` 接口查询和下载。
- **`assets/frames/`、`assets/audio/`**：关键帧、音频等中间资产。
- **`logs/analysis-{run_id}.log`**：每个分析 run 的引擎 stdout/stderr。
- **Agent 接入点**：后续 Agent 通过 `RetrievalService` 取证据，不直接读 JSON 文件；`analysis_documents.payload` + JSON Pointer 用于回查完整证据。
- **状态枚举**：当前实际产生 `created → uploaded → analyzing → analyzed → editing`（首次成功写入工程文件后进入 `editing`；`analyzing` 期间不覆盖）；`rendering/completed` 留给后续阶段。
- **渲染预览**：`GET /projects/{id}/media/{media_id}/content` 的受控流式读取方式可复用于成片预览。

更详细的架构边界见 [docs/architecture.md](docs/architecture.md)。

## 常用命令

```bash
# 后端
cd backend
.venv\Scripts\activate          # Windows
uvicorn app.main:app --reload   # 开发启动
.venv\Scripts\python.exe -m pytest tests -q   # 后端测试
.venv\Scripts\python.exe scripts/import_analysis.py  # 回填样例 JSON

# 分析引擎
cd backend/analysis_engine
.venv\Scripts\python.exe main.py --check-env

# 前端
cd frontend
npm run dev                     # 开发启动
npm run build                   # 类型检查 + 生产构建
npm run preview                 # 预览生产构建
```

## 常见问题

- **启动后端时报数据库连接错误**：确认 PostgreSQL 服务已启动，库和用户已创建，`DATABASE_URL` 中的密码已做 URL 编码。需要临时不建表可设置 `AUTO_CREATE_TABLES=false`，但业务接口仍需要可用数据库。
- **前端提示无法连接后端**：确认 FastAPI 监听 8000 端口，并在浏览器直接打开 <http://127.0.0.1:8000/api/health>。
- **上传返回 415**：检查后缀和文件内容。文件头签名不匹配时也会返回 415。
- **视频无法播放**：优先使用 MP4（H.264/AAC）或 WebM。浏览器不支持某些 AVI/MKV 编码，但文件仍会正确保存。
- **找不到上传文件**：默认存储位置是仓库根目录的 `storage/projects/{project_id}/source/`；若修改了 `STORAGE_ROOT`，以实际配置为准。
- **启动报 pgvector 错误**：确认 `CREATE EXTENSION vector;` 已由 `postgres` 执行，见 [docs/postgresql.md](docs/postgresql.md)。
- **分析一直停在 aggregation**：跨模态汇总依赖 DashScope；查看 `storage/projects/{project_id}/logs/analysis-{run_id}.log` 和 `analysis/{media_id}/{run_id}/debug/progress.jsonl`。
- **分析失败但视频没问题**：检查 `api_keys.json` 的 DashScope/MiMo key、FFmpeg 是否在 PATH、CED 可执行文件是否完整；失败 run 的 `error` 字段会保留日志尾部。
- **检索没有结果**：确认 run 的 `index_status=ready` 且 `is_active=true`；`index_status=failed` 时调用 reindex 或重新分析。
- **Embedding 502**：检查 `EMBEDDING_API_KEY` 或 `api_keys.json -> dashscope.api_key`；服务不会在日志中打印密钥。
- **剪辑提示“这个项目在另一个窗口被改过”**：同一项目在两个标签页同时写入，旧标签页的 `sequence.revision` 已过期；点刷新重新载入工程文档。
- **剪辑返回 503 `EDITING_PROJECT_BUSY`**：另一个写入仍持有工程文件锁；等待保存结束后重试。P1 只支持单 uvicorn worker。
- **剪辑工作台打开失败 `EDITING_DOC_UNRECOVERABLE`**：`project.json`、`.bak` 和快照都无法解析；现场会保留，不会自动清空，需要人工检查。
- **转场提示“素材余量不足”**：转场会使用片段入出点之外的素材余量；余量不足时预览/导出会冻结画面，可缩短转场、换切点或给片段留出余量。
- **导入转录返回 `EDITING_ANALYSIS_NOT_READY`**：该素材还没有 `index_status=ready` 的 active 分析 run；先完成内容分析。
- **字幕片段修改失败 `EDITING_TRACK_LOCKED`**：S1 或对应轨道被锁定；在右栏「轨道」解锁后重试。
- **版本恢复提示 `EDITING_SNAPSHOT_CORRUPT`**：快照文件的 sha256 与索引不一致；该快照不可用，其他版本不受影响。
- **change feed 返回 `EDITING_CHANGE_FEED_GAP`**：请求的起点早于轮转保留范围；从当前 revision 重新拉取。