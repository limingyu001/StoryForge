# Android Lite · P1 真机验收清单

APK：`android/dist/StoryForge-Android-Lite-debug.apk`（包名 `com.storyforge.lite`，debug 签名，仅 arm64-v8a，要求 Android 10/API 29 及以上）。

> 请使用 **2026-12-26 21:35 之后构建的修复版**（SHA-256 `fb15ede4c0a9994a4c0cb4b9b5d56ec981d38c228c2f8b246084a0a38e83e6e2`）。最早一版 P1 包存在 SQLite PRAGMA 启动失败与媒体内容 500 两个问题，已在修复版解决；同签名可用 `adb install -r` 覆盖安装。

> P1 范围：本地服务 + SQLite + 项目/素材导入 + 设置与无 Key 引导 + 恢复诊断。**P1 还没有分析、向量检索、Agent、预览、导出**，这些从 P2 起接入，不需要在本清单里测。

## 0. 准备

```powershell
$adb = "$env:LOCALAPPDATA\Android\Sdk\platform-tools\adb.exe"
$apk = "E:\Project\claude\Storyforge\Storyforge-android-lite\android\dist\StoryForge-Android-Lite-debug.apk"
& $adb devices
& $adb install -r $apk
# 可选：只看应用日志（不会打印 API Key 或本地会话 token）
& $adb logcat -c
& $adb logcat -s StoryForgeApp StoryForgeServer StoryForgeSettings StoryForgeDb
```

准备至少 1 段手机相册里的视频和 1 张图片。若手机开启了“旋转锁定”，配置变更测试（场景 E）可跳过。

## 1. 首次启动与本地服务

1. 启动「StoryForge 轻剪」。预期：短暂显示「正在启动本地服务…」后进入故事墙；底部为「故事墙 / 我的项目 / 设置」三个 Tab；无白屏、无闪退。
2. 进入「设置」→ 拉到底部「本地服务诊断」。记录：**端口、服务代数、项目数量、进程启动、回到前台次数**。
3. 预期：`服务状态 = ready`、`端口 > 0`、`绑定地址 = 127.0.0.1`；日志中有一行 `Local server ready host=127.0.0.1 port=... generation=...`（不包含 token）。

## 2. 项目与素材（本地 SQLite）

1. 从故事墙或「我的项目」新建项目，名称随意（如「P1 验收」），横屏/竖屏均可。
2. 在创建弹窗或项目素材页点导入，用系统相册选择 1 个视频 + 1 张图片（可一次多选）。
3. 预期：
   - 上传进度走完后，项目素材页出现 2 张卡片，视频/图片可显示缩略图或首帧（HEVC/HEIC 在该机型 WebView 不支持时显示占位，不崩溃）。
   - 返回故事墙/我的项目，项目卡片出现且素材数正确。
   - 杀掉并重启应用后，项目和素材仍在；缩略图仍可加载（Range 请求正常）。
4. 删除一个素材、再删除项目：预期列表同步消失；重新启动后不复活。
5. 可选文件核对：
   ```powershell
   & $adb shell run-as com.storyforge.lite ls -l files/storyforge
   & $adb shell run-as com.storyforge.lite ls -l files/storyforge/projects
   ```
   应看到 `storyforge.db`（以及可能的 `-wal/-shm`）、`projects/<project_id>/` 子目录（source、assets、editing、renders 等）。

## 3. 无 Key 引导与设置加密

1. 未配置任何 Key 时：设置页顶部应显示「尚未配置模型 API Key…」；项目素材页显示「去设置」横幅；故事墙应显示「尚未配置模型 API Key」提示条（可点「去设置」）。
2. 设置 → 快速配置：两个 Key 都留空点保存，预期报「请至少填写一个 API Key」。
3. 若有 Key（可选）：
   - 填 DashScope Key → 保存，预期显示「已保存并加密存储」，Key 输入框清空，用途卡片显示 `已保存 sk-…` 掩码；点「测试连接」应有可读结果（成功，或明确的上游错误）。
   - 切后台再回来，Key 仍处于已保存状态，输入框为空（不缓存明文草稿）。
   - 文件检查：
     ```powershell
     & $adb shell run-as com.storyforge.lite ls -l files/storyforge/model_settings.enc
     # 用你保存的 Key 片段检查明文不会出现在加密文件中（不要把输出贴到公开地方）
     & $adb shell run-as com.storyforge.lite cat files/storyforge/model_settings.enc | Select-String -SimpleMatch "<你的Key片段>"
     ```
     预期：文件存在；第二条无匹配（文件是 Keystore AES-GCM 密文信封）。
4. 清除应用数据或卸载重装后，Key 配置应恢复为未配置（不依赖云端/服务器）。

## 4. 恢复专项 A：切后台 5 分钟

1. 打开「设置」诊断，记下 **端口、服务代数、回到前台次数**。
2. 按 Home 键把应用切到后台，等待 5 分钟（不要划掉任务）。
3. 回到应用。预期：
   - 不白屏；页面自动刷新（故事墙/项目列表重新拉取）。
   - 诊断里端口与服务代数不变（进程仍存活），回到前台次数 +1。
   - 项目和素材仍在。

## 5. 恢复专项 B：杀进程后重开（端口变化）

1. 记录当前 **端口、服务代数** 与项目数量。
2. 执行：
   ```powershell
   & $adb shell pidof com.storyforge.lite
   & $adb shell am force-stop com.storyforge.lite
   # 重新打开应用（或手点桌面图标）
   & $adb shell monkey -p com.storyforge.lite -c android.intent.action.MAIN 1
   ```
3. 预期：
   - 应用重新启动并正常进入故事墙；无白屏/闪退。
   - 设置 → 诊断：**服务代数一定变化，端口应变化**（极端情况下系统可复用同一端口，但 token 必然重建）；项目数量与素材保持；回到前台次数重新从 1 开始。
   - 日志出现新的 `Local server ready ... port=... generation=...`，且不比上一次少。
   - 旧页面不会加载旧端口；如果新端口恰好相同，Cookie 也由新的 `__bootstrap` 重新签发。

## 6. 恢复专项 C：后台杀缓存进程（`am kill`）

1. 切到后台（按 Home），记录 `pidof` 结果。
2. 执行：
   ```powershell
   & $adb logcat -c
   & $adb shell am kill com.storyforge.lite
   & $adb shell pidof com.storyforge.lite
   & $adb shell monkey -p com.storyforge.lite -c android.intent.action.MAIN 1
   ```
3. 若重启前 `pidof` 为空（进程被杀）：预期与「专项 B」一致（新服务代数/端口、数据保留、无白屏）。若进程未被系统回收：预期端口不变、页面经 resume 事件刷新，同样通过。
4. 再次进入设置 → 诊断，确认「中断任务对账」为数字（P1 没有分析任务时应为 0）；「上次启动错误」为空。

## 7. 恢复专项 D：连续冷启动与配置变更

1. 连续两次执行 `am force-stop` 后启动，每次都记录诊断中的服务代数/端口：预期服务代数每次不同；端口通常不同；项目数量一致。
2. （若未锁定旋转）进入任一页面后旋转屏幕：预期页面不白屏、服务代数不变；Activity 不因旋转重启服务。
3. 页面内返回手势/返回键：子页面先返回上一页，到达根页面后再退出应用。

## 8. P1 通过标准

- 场景 1–7 全部通过；没有白屏、闪退或需要重装才能恢复的情况。
- 杀进程后项目/素材数据保留；服务新端口/新代数可见；旧端口页面不会继续使用。
- 设置中没有任何明文 Key 回显；加密文件存在且不含明文 Key 片段。
- 已知非阻塞项：P1 暂无分析/Agent/预览/导出；APK 体积在 P4 统一处理；P1 未实现前台服务（当前没有长耗时任务）。

## 9. 出问题时的最小排查

```powershell
& $adb logcat -d -s StoryForgeApp StoryForgeServer StoryForgeSettings StoryForgeDb AndroidRuntime chromium
```

- 白屏：查看 `StoryForgeServer` 的 `Local server ready/failed` 与 `AndroidRuntime`。
- 导入失败：查看 `StoryForgeServer` 的 `Upload failed` / `receiveMultipart failed`。
- 视频缩略图空白但素材存在：设备 WebView 解码/取帧问题，记录机型与 Android 版本即可，不阻塞 P1；P2 分析抽帧会使用 MediaCodec 原生实现。
