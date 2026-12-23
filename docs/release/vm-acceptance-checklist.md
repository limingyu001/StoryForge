# StoryForge Windows 安装包 · 干净虚拟机验收清单

> 交付版本：0.1.0（未代码签名）
> 安装包：`StoryForge-Setup-0.1.0.exe`（455,206,690 字节，434.1 MiB）
> SHA256：`3f230150dcba92c15a4017906849129564dab3479758859395636925da1630a7`
> 本清单由用户自行在干净 VM 中逐项执行并填写结果；本机自动化实测结果见 `docs/research/phase4-release-report.md`，不代表本清单已验证。
> **当前状态：未执行（未验证）** —— 以下所有记录、勾选与结果栏均为空白；完成并填写前，不得在发布说明中宣称已通过干净 VM / Defender / SmartScreen 验收。

## 0. 测试环境记录

| 项目 | 记录 |
| --- | --- |
| 测试日期 / 测试人 | |
| VM 系统版本（winver） | |
| 是否全新系统、是否安装过 StoryForge | |
| 是否安装 Python / Node / FFmpeg / PostgreSQL | 应为「均未安装」 |
| Windows Defender 版本 / 病毒库版本 | |
| Defender 实时保护是否开启（默认应开启） | |
| 网络状态（安装时 / 首次启动时） | |

## 1. 拷贝与校验安装包

- [ ] 将 `StoryForge-Setup-0.1.0.exe` 拷入 VM。
- [ ] 在 VM 中计算哈希并确认与上方 SHA256 完全一致：
  ```powershell
  Get-FileHash .\StoryForge-Setup-0.1.0.exe -Algorithm SHA256
  ```
- [ ] 记录：VM 内哈希是否一致：__________

## 2. 未签名安装包：SmartScreen / Defender 观察（重点）

- [ ] 双击安装包，**先不要关闭任何提示**，记录首次出现的提示并截图：
  - SmartScreen 是否出现「Windows 已保护你的电脑 / Windows protected your PC」：
    □ 出现 □ 未出现；如有，记录提示文字、发布者名称（应为「未知发布者」）；
  - 是否出现蓝色/绿色 SmartScreen 盾牌 UAC 图标；是否弹出 UAC 提权（每用户安装预期**不要求管理员**）：
    □ 要求管理员 □ 未要求；
  - 处理方式：点击「更多信息 / More info」→「仍要运行 / Run anyway」（如有）。
- [ ] 检查 Windows 安全中心 → 病毒和威胁防护 → 保护历史记录：是否出现 Defender 拦截/隔离/删除记录：
  □ 无 □ 有（记录检测名称与处理动作）：__________
- [ ] 检查安装包与解压后文件的 Defender 扫描结果（可右键「使用 Microsoft Defender 扫描」）：
  □ 无威胁 □ 有（记录）：__________
- [ ] 记录首次运行 `StoryForge.exe` 时是否再次出现 SmartScreen/Defender 提示及处理方式：
  __________
- [ ] 若被拦截：记录是否通过「允许在设备上 / 添加排除项」继续，以及提示原文与截图路径：
  __________

## 3. 安装过程

- [ ] 安装向导可选安装目录；使用默认目录或自定义目录均记录：
  - 实际安装路径：__________（默认应为 `%LOCALAPPDATA%\Programs\StoryForge`）
  - 是否要求管理员权限：□ 否 □ 是
- [ ] 安装完成后检查：
  - [ ] 桌面快捷方式「StoryForge」存在；
  - [ ] 开始菜单快捷方式「StoryForge」存在；
  - [ ] 安装目录存在 `StoryForge.exe`、`Uninstall StoryForge.exe`、`resources/app`、`resources/runtime`、`resources/bin`（`ffmpeg.exe`、`ffprobe.exe`、`resvg.exe`）、`resources/app.asar`、`resources/THIRD_PARTY_NOTICES.txt`；
  - [ ] 安装目录中没有 `.env`、`storage/projects`、`model_settings.json`、`api_keys.json`、`node_modules` 等用户/开发内容（可在安装目录递归查找确认）。
- [ ] （可选）检查安装后控制面板「应用」中显示 StoryForge 及卸载入口。

## 4. 首次启动与数据目录选择

- [ ] 启动前确认 `%APPDATA%\StoryForge\app-config.json` 与 `%LOCALAPPDATA%\StoryForge` **均不存在**（若之前测试过，删除后再测）。
- [ ] 启动 StoryForge：
  - [ ] 出现「StoryForge 首次启动」原生对话框，按钮为「使用默认目录 / 选择其他目录… / 退出」；
  - [ ] 选「选择其他目录…」并指定一个非系统盘或自定义目录（如 `D:\StoryForgeData`），确认后应用启动；
  - [ ] 检查 `%APPDATA%\StoryForge\app-config.json` 已生成，内容包含 `data_dir` 且等于所选绝对路径；
  - [ ] 检查所选数据目录下生成 `projects/`、`asset_library/`、`asset_library_cache/`、`backups/`、`crash/`、`logs/`、`storyforge.db`、`model_settings.json`；
  - [ ] 再次启动不再弹首启对话框，直接使用记住的目录。
- [ ] 额外验证（可另起一次首次启动）：
  - [ ] 选「使用默认目录」后，数据目录为 `%LOCALAPPDATA%\StoryForge`；
  - [ ] 在首启对话框点「退出」应直接退出、不启动后端。
  - （若测试默认目录后想重测自定义目录，删除 `%APPDATA%\StoryForge\app-config.json` 再启动。）

## 5. 首启无 Key 体验与界面

- [ ] 主界面正常渲染（故事墙/首页、侧栏、设置齿轮），无白屏、无资源 404、无乱码/豆腐块。
- [ ] 顶部显示「尚未配置模型 API Key，AI 功能不可用；本地剪辑与导出可正常使用。」引导条，点击「去设置」可进入设置页。
- [ ] 设置页显示模型 Key 提示与「数据目录」区域；六个用途的 `base_url` 已预置（DashScope/MiMo 等），Key 均为空（不预置任何真实 Key）。
- [ ] 新建一个本地项目 → 能看到项目详情/编辑器界面；不配置 Key 也能进行本地项目、素材导入、剪辑时间线操作与导出（按下方第 9 项验证导出）。
- [ ] 检查 `model_settings.json` 中所有 `api_key`/`agent_key` 字段为空，`asset_library.base_url` 未预置开发环境地址（应为空或未配置状态）。

## 6. 数据目录设置（重启生效）

- [ ] 进入设置页 → 数据目录，显示当前数据目录。
- [ ] 选择另一个新的空目录并保存；页面提示需重启生效。
- [ ] 完全退出后重启应用：新数据目录生效，新目录生成完整数据布局；旧目录数据仍在、未被删除。
- [ ] 输入非法目录（如程序安装目录、相对路径、指向文件的路径）应被拒绝并给出可读错误，不应崩溃。

## 7. 本地安全与后端绑定

- [ ] 应用运行时，在 PowerShell 执行：
  ```powershell
  Get-NetTCPConnection -State Listen | Where-Object { $_.OwningProcess -in (Get-Process StoryForge,python -ErrorAction SilentlyContinue).Id } | Select-Object LocalAddress,LocalPort,OwningProcess
  ```
  确认后端只监听 `127.0.0.1`（默认端口 17860，或冲突时的其他回环端口），**没有** `0.0.0.0` / `::` 监听。
- [ ] 用系统浏览器（而非应用窗口）访问 `http://127.0.0.1:17860/api/health` → 应返回 **401**。
- [ ] 浏览器访问 `http://127.0.0.1:17860/api/system/data-dir` → 应返回 **401**。
- [ ] 浏览器访问 `http://127.0.0.1:17860/` → 前端静态页可加载，但所有 `/api` 请求为 401（没有 token 无法操作数据接口）。
- [ ] 检查 `<数据目录>/logs/launcher.log`：日志中不出现后端 token 明文。
- [ ] 渲染进程安全配置核对（开发或抓包工具辅助，可选）：`nodeIntegration=false`、`contextIsolation=true`、`sandbox=true`；应用只访问 `http://127.0.0.1:<port>`；外部链接在系统浏览器打开。
- [ ] 页面加载后地址栏/标题不应带 `?token=`（应用内无地址栏，可检查启动 URL 应已 302 到 `/`，token 换为 HttpOnly Cookie）。

## 8. 端口冲突回退

- [ ] 关闭 StoryForge，在 PowerShell 占用 17860（保持窗口不关闭）：
  ```powershell
  $l = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, 17860); $l.Start(); Read-Host '占用中，按回车释放'; $l.Stop()
  ```
- [ ] 启动 StoryForge：应用仍能正常打开并工作；用 `Get-NetTCPConnection` 确认后端监听了其他回环端口（非 17860）。
- [ ] 关闭应用并释放测试监听。

## 9. 本地剪辑与导出（h264_mf 硬件编码路径）

- [ ] 新建项目（无需 API Key），导入一段本地视频素材（建议 10–30 秒、带音频）。
- [ ] 在编辑器做简单裁剪/拼接/加一段文字或素材，执行导出。
- [ ] 导出成功，生成 MP4 并可在系统播放器播放（画面/声音正常、无花屏/音画不同步）。
- [ ] 用 `ffprobe`（或用应用内信息）确认输出为 H.264 视频 + AAC 音频；记录分辨率、时长、文件大小/码率：
  __________
- [ ] 检查 `<数据目录>/logs/` 与项目日志中无导出崩溃；检查导出使用包内 `resources/bin/ffmpeg.exe`（不依赖系统 PATH）。
- [ ] 若导出失败或画质明显异常：记录错误信息、素材规格与失败现象（这是阶段四重点观察项）。

## 10. 托盘、单实例与退出清理

- [ ] 点击窗口关闭按钮：窗口隐藏到系统托盘，后端仍在运行；托盘图标可见。
- [ ] 托盘右键菜单：「显示主窗口」可恢复窗口；「重启后端」后界面可重新加载/可用；「退出」完全退出。
- [ ] 再次启动第二个实例：不产生第二个后端/窗口，而是聚焦已有窗口（单实例锁）。
- [ ] 托盘「退出」后 5 秒内检查任务管理器 / PowerShell：`Get-Process StoryForge,python -ErrorAction SilentlyContinue` 中不应残留本应用进程（应在 `resources\runtime\python.exe` 启动的 python 进程退出后全部结束）。
- [ ] 检查 `<数据目录>/logs/launcher.log` 末尾有正常关闭记录（后端优雅退出或强制结束记录）。

## 11. 断网场景

- [ ] 断开 VM 网络（禁用网卡或飞行模式）后启动应用：能正常启动、进入首页、打开本地项目、导出本地视频。
- [ ] 触发 AI 功能（未配置 Key 或断网）：给出可读的中文错误/引导，不白屏、不崩溃、不泄露堆栈细节。

## 12. 卸载

- [ ] 先完全退出 StoryForge（托盘退出）。
- [ ] 通过「设置 → 应用 → StoryForge → 卸载」或安装目录 `Uninstall StoryForge.exe` 执行卸载。
- [ ] 卸载完成后检查：
  - [ ] 安装目录 `%LOCALAPPDATA%\Programs\StoryForge` 已移除；
  - [ ] 桌面与开始菜单快捷方式已移除；
  - [ ] 用户数据目录（如 `D:\StoryForgeData` 或 `%LOCALAPPDATA%\StoryForge`）仍然保留（设计如此，不随卸载删除）；
  - [ ] `%APPDATA%\StoryForge\app-config.json` 是否保留：□ 保留 □ 已删除（记录即可）；
  - [ ] 任务管理器中无残留 StoryForge/python 进程。
- [ ] 重新安装一次并启动，确认数据目录配置与数据仍可复用（可选）。

## 13. 结果汇总

| # | 验收项 | 结果（通过/失败/未测） | 备注/截图路径 |
| --- | --- | --- | --- |
| 1 | 安装包哈希一致 | | |
| 2 | SmartScreen 提示记录与处理 | | |
| 3 | Defender 无拦截/已记录 | | |
| 4 | 安装（无需管理员、快捷方式、目录内容无敏感数据） | | |
| 5 | 首次启动数据目录选择与配置写入 | | |
| 6 | 无 Key 首启界面与引导 | | |
| 7 | 数据目录设置重启生效、非法目录拒绝 | | |
| 8 | 后端只绑 127.0.0.1、无 token 401 | | |
| 9 | 端口冲突回退 | | |
| 10 | 本地剪辑与导出（h264_mf） | | |
| 11 | 托盘/单实例/退出清理 | | |
| 12 | 断网可用 | | |
| 13 | 卸载清理 | | |

失败项请附：操作步骤、提示原文、截图、`<数据目录>/logs/launcher.log` 与项目日志片段（**不要粘贴任何 API Key**）。
