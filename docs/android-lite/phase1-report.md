# Android Lite · P1 阶段报告

日期：2026-12-26
分支：`android-lite`（worktree：`E:\Project\claude\Storyforge\Storyforge-android-lite`）
状态：**P1 修复版已在真机完成首启/接口/恢复核心回归，等待你补完剩余真机验收项后再进入 P2**。未提交 commit；`main` 仍未改动。

## 1. 本阶段交付

| 项 | 结果 |
| --- | --- |
| 本地服务 | Ktor CIO 仅绑 `127.0.0.1`、端口 `0`（系统临时端口）；每次启动新随机 token + HttpOnly Cookie；`/__bootstrap` 鉴权后重定向首页；绑定失败重试 3 次 |
| 本地数据 | `SQLiteOpenHelper` 直接执行契约 DDL（与 PC 同构 16 表、`user_version=1`、WAL、`busy_timeout=5000`、外键开启）；数据在 `files/storyforge/`；项目目录结构同 PC |
| 项目/素材 | 项目列表、新建、详情、删除；multipart 流式上传（最大 1 GB，写 `.part` 后原子改名，SHA-256、扩展名+魔数校验）；素材列表、删除、内容流（`PartialContent` Range/206） |
| 恢复设计 | 业务状态只在 SQLite/项目目录，不在 WebView；启动时对账，把上一进程遗留的 `queued/running` 分析/导演任务标记为 `failed/PROCESS_INTERRUPTED`；WebView 永不恢复旧端口状态；`onRenderProcessGone` 重建 WebView 并重载当前会话；`onResume` 广播 `storyforge:resume` 触发页面重拉状态 |
| 设置 | Android Keystore AES-GCM 加密文件 `model_settings.enc`；内部保持 PC `schema_version=2` 六用途结构；快速配置（DashScope 4 用途 / MiMo 2 用途）+ 按用途 base_url/模型/Key；测试连接支持 chat、DashScope 原生/OpenAI embedding、MiMo ASR；Key 掩码回显、明文不落 API/日志 |
| 无 Key 引导 | 设置页、项目素材页、故事墙 `ModelKeyNotice` 三处提示；本地建项目/导入/播放不需要 Key；测试/保存/上游错误均为可读中文 |
| 复用前端 | 同一 Vue 工程独立入口 `frontend/android/`：直接复用 `HomeView`（故事墙）、`ProjectsView`/`ProjectCard`/`CreateProjectDialog`、`ModelKeyNotice`、`Element Plus`、`main.css` 等；hash 路由与 PC 路由 name 对齐 |
| 新写页面 | `AndroidShell`（故事墙/我的项目/设置 3 Tab）、`AndroidProjectView`（素材导入/缩略图/删除/无 Key 引导）、`AndroidSettingsView`（快速/高级配置 + 本地服务诊断）、`AndroidEditorPlaceholder` |
| 相册导入 | WebView `onShowFileChooser` → `PickMultipleVisualMedia(10)`（视频+图片，无存储权限）→ 现有上传 API multipart 上传；支持 mp4/mov/mkv/webm/m4v/3gp 与 jpg/png/webp/gif/heic |

## 2. 构建产物

- 路径：`E:\Project\claude\Storyforge\Storyforge-android-lite\android\dist\StoryForge-Android-Lite-debug.apk`
- 大小：**64,802,069 bytes / 61.80 MiB**（修复真机问题后的最终包）
- SHA-256：`fb15ede4c0a9994a4c0cb4b9b5d56ec981d38c228c2f8b246084a0a38e83e6e2`
- 包名 `com.storyforge.lite`；versionCode 2 / versionName `0.1.0-p1`；Android debug 签名（v2 校验通过）；设备当前安装的就是此包
- ABI：仅 `arm64-v8a`；权限：显式 `INTERNET`，合并 `ACCESS_NETWORK_STATE`、`WAKE_LOCK`、`DYNAMIC_RECEIVER_NOT_EXPORTED_PERMISSION`；**无存储/相册/媒体权限**
- 校验：`android/dist/apk-verify.json`，required assets/契约/无 CED/OpenCV/FFmpeg/可疑密钥/签名全部通过
- 体积说明：P1 未做裁剪（P4 统一处理）。Web 资源 67 文件约 7.75 MiB（故事墙 PNG + Element Plus）；ONNX Runtime arm64 32.6 MiB；debug DEX 约 21.7 MiB。增量打包曾出现约 11 MiB 陈旧空洞，本次最终包用 `clean assembleDebug` 重建；`build_android.ps1` 已提供 `-Clean` 开关

## 3. 恢复专项实现映射

| 要求 | 代码落点 |
| --- | --- |
| 端口不持久化、每次启动变化 | `LocalServerManager`：`embeddedServer(CIO, port = 0, host = "127.0.0.1")` + `engine.resolvedConnectors()`；无任何端口持久化字段 |
| 会话重建 | `MainActivity.loadServerAndPage()` 等服务就绪后才把当次 `/__bootstrap?token=...` 交给 WebView；Cookie `sf_local_session`，后续静态/API/媒体均要求该 Cookie |
| 切后台恢复 | 服务线程在 Application 容器中；`onResume` 调 `serverManager.onResume()` 并派发 `storyforge:resume`；`App.vue` 重新拉项目列表，项目页/设置页各自重拉 |
| 杀进程恢复 | 进程重启后数据库/WAL 与项目目录仍在；重新生成 token/端口；`JobReconciler` 对账中断任务；Activity 不恢复旧 WebView 状态 |
| 端口变化 | 前端只用相对 `/api` 与 `/api/...` 媒体 URL；路由为 hash 模式；不存在旧端口绝对地址 |
| 绑定失败 | 3 次重试（每次新 token），全失败进入 `Failed`；原生错误页可「重试」重启服务 |
| 渲染进程被杀 | `WebViewClient.onRenderProcessGone` 返回 true，移除旧 WebView、重建并加载当前 bootstrap 地址 |
| 可观测性 | 设置页诊断卡片：server_state、端口、服务代数、绑定地址、进程启动、回到前台次数、中断任务对账、项目数；日志 tag `StoryForgeServer/StoryForgeApp` 不打印 token/Key |

## 4. 真机崩溃与修复记录（P1 修复版）

真机：Xiaomi 23117RK66C（Android 16 / API 36，arm64-v8a）。最初安装的 P1 APK 打开后进入原生错误页（本地服务启动失败），通过 `adb logcat` 定位并修复如下。

### 4.1 崩溃 #1：启动即失败 — PRAGMA 不能走 execSQL

- 日志：`StoryForgeServer: Local server start attempt=1..3 failed: unknown error (code 0 SQLITE_OK): Queries can be performed using SQLiteDatabase query or rawQuery methods only.`
- 根因：`AppDatabase.onConfigure()` 用 `db.execSQL("PRAGMA busy_timeout = 5000")`；Android SQLiteDatabase 把可返回行的 PRAGMA 当作查询，`execSQL` 直接抛错，数据库无法打开；本地服务重试 3 次全失败后进入 `Failed`，原生错误页显示「本地服务启动失败…」。`onOpen()` 的 `PRAGMA synchronous = NORMAL` 存在同类问题。
- 修复：新增 `applyPragma()`，统一用 `db.rawQuery(sql, null).use { it.moveToFirst() }` 执行 PRAGMA；`onConfigure`/`onOpen` 改走该方法。DDL、`user_version=1`、WAL 与表结构不变。
- 文件：`android/app/src/main/java/com/storyforge/lite/data/AppDatabase.kt`

### 4.2 错误 #2：媒体内容 500 — respondFile 第二参数被当作路径片段

- 修复 #1 后继续真机回归发现：`GET /api/projects/{pid}/media/{mid}/content` 返回 500（空 body），会让图片/视频缩略图与后续预览全部失效。
- 根因：`LocalServer.kt` 调用 `call.respondFile(file, mediaMimeType(media).toString())`；Ktor 3.3 该重载把第二个字符串拼进文件路径，实际尝试打开 `.../proof_8e0f0a.png/image/png`，抛 `java.io.IOException: No such file`。
- 修复：改为 `call.respondFile(file)`，由扩展名推断 MIME；同时启用 Ktor `PartialContent`（官方 Range/206 实现）与 `StatusPages`（未处理异常记录 `StoryForgeServer` 日志并返回结构化 JSON 500，不再空 body）。
- 文件：`android/app/src/main/java/com/storyforge/lite/server/LocalServer.kt`、`android/app/build.gradle.kts`（新增 `ktor-server-partial-content`、`ktor-server-status-pages`）

### 4.3 修复后真机回归结果

- 干净安装 + `pm clear` 首启：日志 `Storage ready; reconciled_interrupted_runs=0`、`Local server ready host=127.0.0.1 port=37619 generation=b2c1730b attempt=1`；故事墙正常渲染，crash buffer 为空。
- 页面：故事墙、我的项目（复用 `ProjectsView`）、项目素材页、设置页（含诊断）均正常渲染；无 Key 提示正常。
- API（在 WebView 页面同源 fetch 实测）：`POST /api/projects` 201；multipart 上传 68 B PNG 201；项目状态 `uploaded`、`media_files=1`；`GET .../content` 200（`image/png`）；`Range: bytes=0-7` 206，`Content-Range: bytes 0-7/68`，返回 8 字节。
- 切后台：Home 键后 3 秒用 `am start` 复用任务回前台，端口 40991 / 服务代数 fb193fb4 不变，`resume_count` 1 → 2，页面恢复无白屏。
- 杀进程/端口变化：多次 `am force-stop` 重启，端口/代数均变化（45287→45117→40991→37619），`pm clear` 前项目数据始终保留（`projects_count=1`）。
- 设置加密：保存测试 Key 后 `configured_count=4`、掩码 `sk-t••••cdef`、`model_settings.enc` 3,125 B；拉取文件确认不含明文 Key 且包含 `iv/data` 信封；随后 `pm clear` 清空测试数据。
- 相册入口：点击「＋ 导入」成功唤起系统 Photo Picker（`com.android.photopicker`）；**未完成从 Picker 选图确认→回传上传的完整 UI 路径**（测试时误触桌面图标退出；multipart 上传已通过页面单独实测），请在验收清单里补这一步。
- 测试数据已清理：设备当前为最终 APK + 空项目/无 Key 的干净首启状态。
- 复测：`gradlew :app:testDebugUnitTest` 通过；最终 APK 经 `clean assembleDebug` 重建并通过结构/签名校验。

## 5. 自动化校验（本机完成）

- `python scripts/android/export_contracts.py --check`：OK（4 个契约快照与 PC 源一致）
- `npx vue-tsc --noEmit -p tsconfig.android.json`：通过（新增 `frontend/tsconfig.android.json`）
- `npm run build:android`：成功（Vue 入口、复用页面与懒加载 chunk 均产出）
- `gradlew :app:compileDebugKotlin`：成功
- `gradlew :app:testDebugUnitTest`：成功（`CoreContractTest` 5 个 JVM 用例：ID 规则、token、文件名清洗、Key 掩码、六用途默认 schema）
- `gradlew clean :app:assembleDebug` + `scripts/android/build_android.ps1`：成功，APK 结构/签名校验通过
- 真机运行：修复 #1/#2 后已完成首启、页面、项目/上传/Range、切后台短时、杀进程端口变化、Keystore、Photo Picker 唤起等回归（详见第 4 节）；长时 5 分钟切后台、`am kill`、旋转与相册选图确认上传仍待按验收清单执行

## 6. 已知限制 / 延期项

- P1 无分析、向量检索、Agent、时间线、预览、导出；`project-editor` 仅为占位页。
- P1 无 Foreground Service（没有长耗时任务；分析/导出服务分别在 P2/P4 接入）。
- 预览代理与波形仅提供兼容 stub（`proxy=direct`、空波形），不生成代理/波形；Range 直出原文件。
- 设置页为 Android 专用轻量 UI，未复用 1000+ 行的 PC `ModelSettingsSection`；后端存储结构与 PC schema v2 保持同构。
- Android 仅允许 `127.0.0.1/localhost` 明文；用户自定义非本机 `http://` base_url 会被 OkHttp 拒绝并给出可读提示（HTTPS 正常）；P2 如需支持局域网 HTTP 再评估网络配置。
- 中断任务对账逻辑已实现，但 P1 没有真实分析任务，真机验收里该计数应为 0；P2 接入分析任务后再验证真实中断场景。
- 真机尚未完成：Photo Picker 选图确认→上传的完整 UI 路径、长时 5 分钟切后台、`am kill` 后台回收、旋转与真实 Key 云端测试；如遇机型差异以验收清单结果为准。
- P1 修复版 versionCode 仍为 2（`0.1.0-p1`），与最初安装包同签名，可 `adb install -r` 覆盖安装。

## 7. 改动文件

- 修改（分支内）：`.gitignore`、`frontend/package.json`、`docs/android-lite/README.md`
- Kotlin（新增）：`android/app/src/main/java/com/storyforge/lite/` 下 `MainActivity.kt`、`StoryForgeApp.kt`、`core/Support.kt`、`data/{StoryForgePaths,AppDatabase,ProjectRepository,JobReconciler}.kt`、`server/{LocalServerManager,LocalServer}.kt`、`settings/{ModelCatalog,ModelSettingsStore,ModelProbeClient}.kt`；`res/xml/network_security_config.xml`；测试 `src/test/java/com/storyforge/lite/CoreContractTest.kt`
- 前端（新增/重写）：`frontend/android/{index.html,main.ts,api.ts,App.vue,android.css}`、`frontend/android/router/index.ts`、`frontend/android/views/{AndroidProjectView,AndroidSettingsView,AndroidEditorPlaceholder}.vue`；删除 P0 占位 `frontend/android/style.css`；`frontend/tsconfig.android.json`
- 构建/脚本：`android/app/build.gradle.kts`（版本 P1、buildConfig、PartialContent/StatusPages 依赖）、`scripts/android/build_android.ps1`（`-Clean`）
- 文档：`docs/android-lite/phase1-acceptance.md`、`docs/android-lite/phase1-report.md`

## 8. 下一步（待确认后进入 P2）

P2 按方案实现本地轻量分析（MediaCodec 抽帧/场景切分、音频解码 + Silero VAD ONNX Runtime Android）、云端 ASR/视觉/embedding、PC 兼容 analysis_detail/search_index/chunk 入库与 1024 维本地点积检索；分析任务使用 Foreground Service，并在真机验证中断对账。当前先停在 P1：请安装本次最终 APK（`-r` 覆盖即可）并按 `phase1-acceptance.md` 补完剩余真机项；你确认后我再开始 P2。
