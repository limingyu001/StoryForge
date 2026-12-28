# Android Lite · P0 阶段报告

日期：2026-12-26
分支：`android-lite`（从 `main` `f19ef22` 切出）
独立 worktree：`E:\Project\claude\Storyforge\Storyforge-android-lite`
状态：**P0 完成，等待确认后再进入 P1**。未提交 commit。

## 1. 本阶段完成内容

| 项 | 结果 |
| --- | --- |
| 分支隔离 | 独立 worktree；`main` 工作区与提交均未改动，原有未提交修改保持原样 |
| 构建链 | JDK 21.0.8 + Gradle 8.13 + AGP 8.13.2 + Kotlin 2.2.21；compileSdk/targetSdk 36、minSdk 29、仅 `arm64-v8a` |
| Android SDK | 补装 `platforms;android-36`、`build-tools;36.0.0`；AGP 另外自动安装了 `build-tools;35.0.0` |
| 最小 APK | 可安装 Debug APK，锁定 WebView 通过 `WebViewAssetLoader` 加载随包 Vue 页面；无业务功能 |
| Android 前端入口 | 同一 Vue 工程的独立入口 `frontend/android/`，Vite 构建到 `android/app/src/main/assets/web/` |
| 共享契约快照 | 从 PC 源码真实导出 SQLite schema、EditingDocument schema、Agent 提示词/工具快照，并带 `--check` 校验 |
| 依赖预验证 | Media3 1.11.2、ONNX Runtime Android 1.31.0、Ktor Server CIO 3.3.3、OkHttp 4.12.0 已解析并打入 APK |
| APK 校验 | 结构/ABI/禁止组件/密钥扫描/签名校验全部通过 |

## 2. 构建产物

- 路径：`E:\Project\claude\Storyforge\Storyforge-android-lite\android\dist\StoryForge-Android-Lite-debug.apk`
- 大小：**57,541,032 bytes / 54.88 MiB**
- SHA-256：`a830711be08747de7208ac6ed544196714dc18299b1bf5dd6b7fa978b94622d4`
- 包名：`com.storyforge.lite`，versionName `0.1.0-p0`（versionCode 1）
- 签名：Android debug 证书，APK Signature Scheme v2 验证通过
- 校验明细：`android/dist/apk-verify.json`

体积构成（压缩后）：

| 项 | 大小 | 说明 |
| --- | ---: | --- |
| `lib/arm64-v8a/libonnxruntime.so` | 32.62 MiB | Silero VAD 运行时；仅保留 arm64 |
| debug DEX（4 个） | 21.46 MiB | 未压缩/未 R8，已包含后续阶段要用的 Media3/Ktor/OkHttp 等未使用依赖 |
| 资源与 assets | 约 0.47 MiB | 含 Web 入口（67 KB）与契约快照（约 349 KB） |

说明：P0 实测 54.88 MiB，略高于方案中自定的 50 MB 参考目标。主因是 ONNX Runtime arm64（32.6 MiB）与未裁剪的 debug DEX；CED/OpenCV/FFmpeg 均不存在。后续在 P4 接入完成后可按实际使用依赖裁剪或启用 release 混淆/压缩再评估，不作为 P0 阻塞项。

APK 中合并到的权限（P0）：`INTERNET`（显式声明）；`ACCESS_NETWORK_STATE`、`WAKE_LOCK`、`com.storyforge.lite.DYNAMIC_RECEIVER_NOT_EXPORTED_PERMISSION`（由 AndroidX/Media3 传递合并）。P0 尚未启用前台服务/通知权限。

## 3. 契约快照（`android/contracts/`）

`scripts/android/export_contracts.py` 直接导入 PC 源码生成，不手抄；`--check` 重新生成并逐字节比较，PC 源变化会失败。

| 文件 | 大小 | 内容 |
| --- | ---: | --- |
| `sqlite-schema.json` | 50,796 B | 在临时 SQLite 上调用 PC `init_db()` 后导出：schema_version=1、user_version=1、16 张表、33 个索引 |
| `sqlite-schema.sql` | 10,244 B | 同一建库结果的完整 DDL |
| `editing-document.schema.json` | 77,371 B | PC `EditingDocument`（schema 1.7）Pydantic JSON Schema，13 个顶层字段 |
| `agent-contract.json` | 220,053 B | prompt_version `phase4-v1`；导演 26 个工具、剪辑 6 个阶段共 33 个去重工具；提示词快照（max_steps=10）、决策协议与 response format |

16 张表 = 11 张核心表（projects/media_files/analysis_runs/analysis_documents/analysis_chunks/embedding_cache/director_sessions/director_messages/director_artifacts/director_events/director_jobs）+ 5 张资产库表（library_*，Android MVP 可空置但结构保持同构）。

Gradle 的 `syncContractAssets` 将这些文件同步进 APK `assets/contracts/`；`verify_apk.py` 已确认 4 个文件均在 APK 内。

## 4. 复现命令

```powershell
$py = 'E:\Project\claude\Storyforge\main\backend\.venv\Scripts\python.exe'
cd E:\Project\claude\Storyforge\Storyforge-android-lite
& $py scripts/android/export_contracts.py --check
& '.\scripts\android\build_android.ps1' -Python $py
```

说明：契约脚本需要安装后端依赖的 Python（本机使用 `main/backend/.venv` 只读解释器）；Gradle/Maven 下载使用华为云与阿里云 Maven 镜像优先、Google Maven 与 Maven Central 兜底，并设置了 HTTP 超时。

## 5. 本阶段未做 / 下一步（P1）

P0 不包含：Ktor 本地服务、SQLite 运行时建库、项目/素材导入、分析、向量检索、Agent、预览、导出、FGS、设置页。APK 仅在构建与静态层面验证，**未在真机/模拟器安装运行**（本机无模拟器、无已连接真机）。

P1 开始时按顺序做：本地 Ktor 服务（端口 0 + 每次启动随机 token/Cookie + Range）→ WebView 切到 `http://127.0.0.1:<port>/` → SQLite/项目目录 → 故事墙/项目列表/新建 → Photo Picker 导入 → 设置与加密 Key → 再按 `docs/android-lite/README.md` 的 A–E 场景专项验证杀进程、切后台、端口变化恢复。P1 汇报后再进入 P2。
