# P23 进入空间 · 第四期空间语音全局操控报告（实现完成；单测/类型检查/干净构建通过；Xiaomi Android 16 真机手持验收完成，语音识别文本为临时注入 + 本地模拟云端；最终干净包已复测；真实 Key/真实语音待补测）

日期：2026-12-31  
分支：`android-lite`（独立 worktree `E:\Project\claude\Storyforge\Storyforge-android-lite`，基线提交 `cd96f5b`；`main` 未改动，未 push）  
状态：**已实现并通过全量单元测试、两套 `vue-tsc`、干净构建与 Xiaomi 23117RK66C（serial `11ada726`，Android 16）真机手持模式验收；验收使用临时调试注入钩子与本地模拟云端（钩子已在最终构建前移除，最终 APK 复测无钩子）；真实 Cloud Key、真实麦克风语音、真实 TTS 听感、头显 P23 交互等待补测。** 版本：`0.23.0-p23` / versionCode 24。  
最终 APK：`android/dist/StoryForge-Android-Lite-debug.apk`，**57,634,231 bytes / 54.96 MiB**，SHA-256 `acca9f2bba8c034732e495a299be5b52cfeca53cb5d5d91b62a34f4e3fb13762`，`verify_apk.py ok:true`（arm64-v8a、dex 1、契约资产 4 项、debug 签名）。

## 1. 范围

- 将空间语音助手从「基于项目」扩展为「全局操控」，支持全局指令：新建项目、按名称打开/切换到某个项目、查看全部项目列表及各自状态、删除项目、重命名项目、查看正在处理几个项目、打开设置、退出空间。
- 项目内指令保持：开始分析、开始自动剪辑、导出、切换素材（上/下一个或按名称）、打开项目编辑；仍作用于当前项目/当前素材。
- 意图路由分三层：全局指令、项目内指令、闲聊。说的话明确带项目名时作用于该项目；没带时作用于当前打开素材所属项目（或唯一项目）；分不清时先问一句，不猜。
- **只读查询直接回答**（查看全部项目列表、查看正在处理几个项目），不弹确认卡；会改变状态的操作仍先弹现有确认卡（删除类文案写明项目名与不可恢复）。
- **Clarify 挂起续接**：分不清项目先问一句；用户下一句回答项目名（或序号/名称查询）时接上刚才挂起的指令继续执行（删除等仍需确认卡），不把回答发给导演当闲聊；说「取消/算了」可取消挂起。
- **删除当前正打开素材所属项目**：先停止播放、退回素材墙并重建场景刷新，不留下指向已删素材的舞台状态；删除后素材墙不再出现该项目素材。
- 空间内可见结果：新建/删除/重命名后重载素材墙与刷新状态板轮询；结果用 AI 字幕 + Toast 说明做了什么，已配置 TTS 时同步朗读；失败明说原因，不假装成功。
- 项目管理复用现有 `ProjectRepository`（新增 `renameProject` 仅更新现有 `projects` 表名称与 `updated_at`），不改数据库 schema、不改 `EditingDocument 1.7` 契约、不改导演/剪辑 Agent 行为。

## 2. 代码结构与文件

### 2.1 新增文件

- `android/app/src/main/java/com/storyforge/lite/space/SpaceProjectResolver.kt`：
  - `SpaceProjectRef` / `SpaceRouterContext` / `SpaceProjectResolution`（Unique / Ambiguous / NotFound / NoProjects）/ `SpaceMentionResult`；
  - 名称匹配（完整提及最长优先、等长/同名歧义）、显式查询解析（精确相等 → 查询包含项目名 → 项目名包含查询）、当前项目判定（openedProjectId 优先 → 唯一项目 → 歧义）、挂起回答解析（项目名 / `第 N 个` / 名称查询）、提问文案；
  - `SpaceProjectStatusText`：项目列表与处理进度文本（按现有任务阶段/进度输出，空闲明说）。
- `android/app/src/test/java/com/storyforge/lite/space/SpaceGlobalIntentTest.kt`：19 项（全局指令短语与参数/项目名目标/歧义与未找到 Clarify/只读与需确认判定/内部指令带项目名/否定与挂起取消/文案）。
- `android/app/src/test/java/com/storyforge/lite/space/SpaceProjectResolverTest.kt`：19 项（名称匹配/查询解析/当前项目/回答解析/状态与列表文本）。
- 文档：本报告、`docs/android-lite/phase23-acceptance.md`。

### 2.2 修改文件

- `space/SpaceIntentRouter.kt`：新增全局 `SpaceWorkKind`（CREATE_PROJECT / OPEN_PROJECT / LIST_PROJECTS / DELETE_PROJECT / RENAME_PROJECT / PROJECT_PROCESSING_COUNT / OPEN_SETTINGS / EXIT_SPACE）；新增 `SpaceVoiceIntent.Clarify` 与 Work 可选 `projectId/projectName/newName`；上下文感知分类与中文参数抽取（新建/删除/重命名/打开/切换到项目、列表、处理数量、设置、退出、项目编辑）；`isReadOnly/requiresConfirm/isPendingCancel/describeWithProject/cleanProjectNameInput`；保持 P22 默认行为与 13 项既有单测兼容。
- `space/SpaceVoiceController.kt`：
  - ASR 后同时读取现有项目列表并带 `openedProjectId` 路由；`Clarify` 时存放 `PendingCommand`、用 AI 字幕 + TTS（已配置）提问；下一句尝试解析为项目/新名称续接，解析失败继续追问，取消词清除挂起；不把挂起回答发给导演；
  - 只读查询直接执行并回复（不弹确认卡）；会改状态指令仍 `openConfirm`；
  - 执行新建/删除/重命名（`ProjectRepository`，名称非空且 ≤120 字）、打开项目（回调 Activity）、列表/处理进度（`SpaceStateReader` + `SpaceProjectStatusText`）；失败按可读前缀输出；
  - 结果统一 AI 字幕 + Toast + TTS（已配置时），结束后恢复聆听；项目内指令行为保留，支持带项目名目标。
- `space/SpaceActivity.kt`：
  - 拆分 `ensureVoiceController` / `mountSceneView` / `tearDownSceneView`；新建/删除/重命名成功后 `reloadSpaceData` 在后台重新读取 `SpaceDataSource`，主线程停止视频、重建渲染器与 GLSurfaceView（保留语音控制器、最后语音 UI 快照，清空当前英雄与旧状态快照并立即刷新状态板轮询）；
  - `openProjectFromVoice`：校验项目有可显示素材后请求渲染器打开项目舞台；项目无可显示素材时明确失败；
  - `switchMediaFromVoice` 支持可选项目过滤；`finishSpaceFromVoice` 退出空间；打开设置复用现有 `EXTRA_OPEN_SETTINGS` 结果。
- `space/SpaceRenderer.kt`：新增 `requestOpenProject(projectId)`，GL 线程复用现有 `jumpToProject` 打开项目首个素材并定位舞台。
- `data/ProjectRepository.kt`：新增 `renameProject(projectId, name)`（沿用现有 `projects` 表，更新 name/updated_at；不存在返回 null）。
- `frontend/android/App.vue`：阶段徽标 P22→P23。
- `android/app/build.gradle.kts`：`0.23.0-p23` / versionCode 24。

## 3. 关键实现说明

- **路由优先级**：沿用最早出现短语优先、同位置更长更具体优先；全局「打开项目 X」只在带项目目标且非编辑语义时生效，`打开项目` / `打开项目编辑` 保持 P22 编辑语义；`切换到 X` 仅在 X 精确等于现有项目名时转为打开项目，否则保持切换素材。
- **只读不经确认卡**：`LIST_PROJECTS` 与 `PROJECT_PROCESSING_COUNT` 由 `SpaceIntentRouter.isReadOnly` 标记，控制器直接执行；其余全局/项目内指令均先确认。
- **不猜项目**：显式名称存在多个候选、同名项目、局部名称匹配多个、未找到、未打开素材且有多个项目时均返回 `Clarify`（不弹确认卡、不执行）；下一句回答可由完整项目名/序号/名称查询唯一解析后绑定挂起指令（保留删除确认卡，删除卡片写明目标项目与不可恢复）；重命名缺新名称、新建缺名称也可续接提问。
- **删除当前舞台项目**：确认删除先执行数据库/目录删除并返回结果，然后 `reloadSpaceData` 先调用 `videoPlayer.stop()`（释放当前播放器会话）→ 销毁旧渲染器/GLView → 重新加载素材 → 新场景初始为墙面态；验证时舞台视频会话被释放且显示 `stage=off`，素材墙只剩剩余项目素材。
- **结果可见**：项目列表/处理进度回复直接显示在 AI 字幕并 TTS（已配置）；列表状态复用 `SpaceStateReader` 现有分析/导演/导出任务（不新建表）；项目列表素材数只统计空间可见的 image/video。
- **数据与协议**：不改 schema / EditingDocument 1.7 / Agent 契约；重命名仅更新现有项目行。

## 4. 单元测试、类型检查与构建

- `:app:testDebugUnitTest`：**431/431 通过**（48 个测试类，0 失败/0 错误/0 跳过）；P22 基线 393/46，新增 `SpaceGlobalIntentTest` 19 + `SpaceProjectResolverTest` 19（共 +38），既有 `SpaceIntentRouterTest` 13 项保持通过。
- `npx vue-tsc --noEmit` 与 `npx vue-tsc --noEmit -p tsconfig.android.json` 均 exit 0。
- 干净构建（`scripts/android/build_android.ps1 -Clean -Python ../main/backend/.venv/Scripts/python.exe`，含契约快照检查与 `npm run build:android`）通过；`verify_apk.py` 返回 `ok:true`；APK 57,634,231 B / 54.96 MiB，SHA-256 `acca9f2bba8c034732e495a299be5b52cfeca53cb5d5d91b62a34f4e3fb13762`，`versionName=0.23.0-p23` / `versionCode=24`。
- 验收用的临时调试钩子（应用内调试配置广播 + 空间内识别文本注入广播）已在最终构建前全部移除并恢复干净源码；最终源码 grep `P23_DEBUG|debugInjectText|p23Debug` 计数 0；最终 APK 安装后在原始数据上发送旧调试广播无接收日志（`Broadcast completed: result=0`），进入空间正常（`space load: media=5`，60fps）。

## 5. 真机验收结果

设备：Xiaomi 23117RK66C / Android 16 / API 36（serial `11ada726`），1440×3200，手持单屏模式。  
验收方式：备份原始数据后写入最小测试库（项目「湖边」2 素材、「旅行A」1 素材、「旅行B」1 素材；另向「湖边」写入一份既有格式 running 导出任务 JSON progress=40 验证状态），安装临时验收包，通过应用内调试广播注入「已识别文本」走同一 `SpaceVoiceController` 路由/确认/回复链路，模型配置指向 PC 本地模拟云端（`127.0.0.1:18089/v1`，adb reverse；返回导演 done 决策 JSON 与 0.35s WAV TTS）。详细证据截图与脚本保留在忽略目录 `android/dist/p23-test/`。

- **只读查询直接回答（不弹确认卡）**：
  - 注入「查看全部项目列表和各自状态」：日志 `voice query result kind=LIST_PROJECTS msg=共 3 个项目：1）湖边（2 个素材，导出中 40%）；2）旅行B（1 个素材，空闲）；3）旅行A（1 个素材，空闲）。` 无 `confirm open`；TTS 合成/播放完成，字幕完整两行可见（`list_projects.png`）。
  - 注入「查看正在处理几个项目」：直接回复 `当前正在处理 1 个项目：湖边（导出中 40%）。`；删除后再次查询回复 `当前没有正在处理的项目。`（日志 `voice query result kind=PROJECT_PROCESSING_COUNT`）。
- **新建项目**：注入「新建项目 测试项目」→ 确认卡 action `新建项目「测试项目」`（`create_confirm.png`）；手持拖动准星至 ConfirmAction 点按确认 → 日志 `confirm accepted`、`已新建项目「测试项目」`、`space reload: media=4`，设备新增项目目录 `project_405095d06b8f`；列表查询显示「测试项目（0 个素材，空闲）」。
- **按名称打开/切换项目**：注入「打开项目 湖边」→ 确认卡 `打开项目「湖边」` → 确认 → `voice open project result: 已打开项目「湖边」`、`jump project=project_p23a`、`hero video start key=project_p23a:media_p23a0`、`CREATE/READY/isPlaying=true`；后续「打开项目 湖光」「打开项目 旅行A」「打开项目 旅行B」同样打开项目首素材（`after_open_project.png`、`opened_travelA.png`、`stage_hu_guang.png`）。
- **重命名项目**：注入「把项目 湖边 重命名为 湖光」→ 确认卡 `将项目「湖边」重命名为「湖光」`（`rename_confirm.png`）→ 确认 → `已将项目「湖边」重命名为「湖光」`、`space reload: media=4`；列表显示「湖光」，后续打开/列表/删除均使用新名称。
- **删除确认卡取消**：注入「删除项目 旅行」→ Clarify 问句列出「旅行B」「旅行A」；回答「旅行B」→ 挂起续接生成确认卡 `删除项目「旅行B」及全部素材与文件（不可恢复）`（`delete_confirm.png`）；拖动准星至 CancelAction 点按 → `confirm cancelled by user id=confirm_7`；列表仍为 4 个项目且含「旅行B」。
- **删除当前打开视频所属项目**：打开的舞台为「湖光」视频且播放中（`isPlaying=true` / `videoPlaying=true`）；注入「删除项目」（未带项目名，作用于当前舞台项目）→ 确认卡 `删除项目「湖光」及全部素材与文件（不可恢复）`（`delete_current_confirm.png`，项目名完整可读）→ 确认 → `已删除项目「湖光」`、`SpaceVideoPlayer releasePlayer session=2`、`stop`、`videoPlaying=false`、`space reload: media=2`、`stage=off`；项目目录 `project_p23a` 被删除；列表变为 3 个项目且无「湖光」；素材墙仅剩 2 张素材（`after_delete_current.png`）。
- **项目列表与状态**：seed 导出任务时回复含 `湖边（2 个素材，导出中 40%）` 与空闲项目；删除后自动恢复全空闲；处理后状态来自现有 `SpaceStateReader`。
- **项目内指令回归**：
  - 切换素材：注入「切换到下一个素材」→ 确认卡 `切换到下一个素材` → `已切换到素材：p23a1.png`、`hero image key=project_p23a:media_p23a1`；
  - 开始分析：注入「开始分析」→ 确认卡 `开始分析当前打开的素材` → `已开始分析`（mock 分析后续失败属模拟云端非真实分析结果）；
  - 开始自动剪辑：注入「开始自动剪辑」→ 确认卡 `开始自动剪辑当前项目` → `已开始自动剪辑项目「旅行A」`，模拟云端记录到导演 Agent 请求；
  - 导出：注入「导出」→ 确认卡 `导出当前项目的成片` → 可读失败 `无法开始导出：时间线为空，无法导出`（与 P22 行为一致）；
  - 打开项目编辑：注入「打开项目编辑」→ 确认卡 `打开当前项目的编辑页` → 空间结束，`MainActivity` 打开 `#/projects/project_p23b/editor`，UI 标题「剪辑工作台 · StoryForge 轻剪」（`after_open_edit.png`）。
- **闲聊回归**：注入「你好 请介绍一下当前项目」→ 日志 `chat send chars=12`、模拟导演请求、`chat reply chars=45`、TTS 播放并显示 AI 字幕；设备 `director_messages` 中用户消息为 `[空间上下文] 当前项目：湖边（project_p23a）；当前打开的素材：p23a1.png（image，640×480）\n[用户说] 你好 请介绍一下当前项目`（`after_chat2.png`）。
- **分不清先问并续接，不发给导演**：
  - 注入「打开项目 旅行」→ 日志 `clarify pending=true q=有多个项目匹配「旅行」：「旅行B」、「旅行A」。请说出完整项目名，或说「取消」。`，无确认卡（`clarify_open.png`）；下一句「旅行A」→ `pending resolved kind=OPEN_PROJECT project=旅行A` → 确认卡 `打开项目「旅行A」`（`clarify_confirm.png`）；模拟云端日志行数在回答前后不变（5→5），未发给导演；确认后打开 `project_p23b` 舞台。
  - 注入「删除项目 旅行」→ Clarify（`clarify_delete.png`）；回答「旅行B」→ `pending resolved kind=DELETE_PROJECT project=旅行B` → 删除确认卡。
  - 挂起提问后说「取消」为取消词由单测 `isPendingCancel` 覆盖，未单独在真机触发。
- **打开设置**：注入「打开设置」→ 确认卡 `打开设置页` → 确认 → 日志 `voice open settings`，回到 `MainActivity` 设置页（「设置 · StoryForge 轻剪」「已配置 6/6 个模型用途」，`after_open_settings.png`）。
- **退出空间**：注入「退出空间」→ 确认卡 `退出空间`（`exit_confirm.png`）→ 确认 → 日志 `voice exit space`，`SpaceActivity` 结束，窗口焦点回到 `MainActivity`（`after_exit_space.png`）。
- **杀进程恢复**：在空间打开「旅行B」舞台后 `am force-stop`；重新启动并进入手持空间：新 pid 22326、`space load: media=2`；注入「有哪些项目」返回 `共 3 个项目：1）旅行A（1 个素材，空闲）；2）测试项目（0 个素材，空闲）；3）旅行B（1 个素材，空闲）。`；新建、改名（后改名项目被删）、删除结果与模拟配置均持久化，无崩溃（`before_kill.png`、`after_kill_relaunch.png`）。
- **最终干净包复测**：恢复原始数据并安装最终 APK `0.23.0-p23` 后启动：首页显示 P23；进入手持空间 `space load: media=5`、`resume mode=HANDHELD hasSensor=true`、`fps=60.9 stage=off`；旧调试注入广播无任何接收日志；返回键退出空间回到 `MainActivity`。

### 5.1 清理与恢复

- 停止本地模拟云端并移除 `adb reverse`；删除设备 `/data/local/tmp` 测试文件与 `/sdcard/p23_ui*.xml`；卸载临时包替换为最终干净 APK；清空 logcat。
- 原始数据备份：测试前备份 `storyforge.db`（1,810,432 B，SHA-256 `2e50401c029e6662648c68b3bf049193fdf8a07a1096eba6f1a9b3f03ed97e59`）与 `storyforge.db-wal`/`-shm`、`model_settings.enc`（4,005 B，SHA-256 `f4af9bfa14bd32b01e1f1fa286ad8a2405a48f81f36618bcf3fc9a83428ee76b`）。**注意**：检查备份库时直接用 SQLite 打开了备份文件，触发 WAL checkpoint（WAL 合并进主库，备份主库变为 1,814,528 B、SHA-256 `e0504a4ad13df524880ca8884cc2eb8f2a3bec6c48be47c303f3de61a8b181af`，`-wal/-shm` 被合并移除）；已核对该库仍完全保留测试前的 4 个项目（gqq口播 / P19真机验收 / 体育考试 / 重邮自由搏击）与 7 条 media 行及原表结构。
- 已将 checkpoint 后的原始逻辑库与 `model_settings.enc` 恢复到设备并核对 SHA-256（DB `e0504a4a…`、配置 `f4af9bfa…` 与备份一致）；删除测试项目目录（`project_p23a/b/c`、`project_405095d06b8f`），仅保留原 4 个用户项目目录；最终 APK 冒烟后设备只有空 WAL/SHM（DB 哈希仍为 `e0504a4a…`，配置哈希 `f4af9bfa…`）。`main` 未动、未 push。

## 6. 限制与待补测

- **真实 Key 云端链路待补测**：本次所有模型请求走 PC 本地模拟云端；未使用真实 MiMo/DashScope Key 验证真实 ASR/TTS/导演/分析调用。
- **真实语音输入待补测**：真机验收用临时应用内调试广播注入「已识别文本」，未使用真实麦克风收音 → Silero VAD → 单句 ASR 链路；P22 已有的常听链路逻辑未改，但 P23 新指令的真人口播识别准确率/误识待补测。
- **真实 TTS 听感待补测**：模拟 TTS 返回 0.35s WAV，已验证合成/播放开始结束与字幕；未验证真实音色、长文本合成、视频压低听感与真实打断。
- **真实模型执行结果**：开始分析/开始自动剪辑仅验证发起与可读回复，模拟云端不是真实视觉分析/导演结果；导出只验证空时间线可读失败，真实时间线导出成功流程未在本期重测。
- **状态板既有任务数据**：项目列表中的「导出中 40%」通过写入一份既有格式 running 导出任务 JSON 验证 `SpaceStateReader` 状态汇总与刷新，不是真实 `RenderManager` 运行中导出；分析/剪辑并发多任务状态板布局与刷新沿用 P21 覆盖。
- **头显模式 P23 交互待补测**：本期仅 Xiaomi 手持模式验收；头显 1.3s 注视确认/取消、Clarify 提问交互依赖既有 `GazeController`/共用手持确认链路，未佩戴实机验证。
- **其他边界**：重名项目/超长项目名在确认卡上的截断外观未逐点验证；Clarify 续接的「取消」在真机未单独触发（纯函数单测覆盖）；其他机型/横屏手持未测。
