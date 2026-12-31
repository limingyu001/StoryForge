# P23 验收清单（进入空间 · 第四期空间语音全局操控）

日期：2026-12-31  
设备：Xiaomi 23117RK66C（serial `11ada726` / Android 16 / API 36 / 1440×3200），手持单屏模式。  
方式说明：语音识别文本通过临时应用内调试广播注入（验收包含临时钩子，已在最终构建前全部移除并重建干净包），模型请求走 PC 本地模拟云端（`127.0.0.1:18089/v1`，adb reverse）；确认卡确认/取消为真实拖动准星 + 点按。  
标记：`[x]` 最终干净包/构建/环境已验证；`[~]` 真机上用临时注入文本 + 模拟云端/种子任务验证；`[ ]` 待补测。

## A. 路由与只读查询

- [~] 「查看全部项目列表和各自状态」直接回答、不弹确认卡：日志 `voice query result kind=LIST_PROJECTS`，回复包含 3 个项目名、素材数与状态（湖边 2 个素材 导出中 40%；旅行B/旅行A 空闲），无 `confirm open`；字幕完整显示（`list_projects.png`）。
- [~] 「查看正在处理几个项目」直接回答、不弹确认卡：回复 `当前正在处理 1 个项目：湖边（导出中 40%）。`；删除后回复 `当前没有正在处理的项目。`
- [~] 会改状态操作仍需确认卡：新建/打开/重命名/删除/设置/退出/项目内指令均先出现确认卡。
- [x] 只读判定纯逻辑单测：`LIST_PROJECTS`/`PROJECT_PROCESSING_COUNT` `isReadOnly=true`、`requiresConfirm=false`。

## B. 全局项目操作

- [~] 新建项目：「新建项目 测试项目」确认卡 `新建项目「测试项目」` → 确认 → `已新建项目「测试项目」`，`space reload: media=4`，项目目录新增；列表查询出现「测试项目（0 个素材，空闲）」（`create_confirm.png`）。
- [~] 按名称打开/切换项目：「打开项目 湖边」确认卡 `打开项目「湖边」` → 确认 → 已打开项目、`jump project=project_p23a`、`hero video start`；「打开项目 湖光」「打开项目 旅行A」「打开项目 旅行B」均打开对应项目首个素材（`after_open_project.png`、`opened_travelA.png`）。
- [~] 重命名项目：「把项目 湖边 重命名为 湖光」确认卡 `将项目「湖边」重命名为「湖光」` → 确认 → `已将项目「湖边」重命名为「湖光」`、`space reload: media=4`；后续列表/打开/删除使用新名。
- [~] 删除确认卡取消：「删除项目 旅行」→ 问句列候选 → 回答「旅行B」→ 确认卡写明 `删除项目「旅行B」及全部素材与文件（不可恢复）` → 准星 CancelAction 点按 → `confirm cancelled by user`，列表仍有 4 个项目含旅行B。
- [~] 删除确认卡确认（当前打开视频项目）：「删除项目」（当前舞台项目湖光）→ 确认卡 `删除项目「湖光」及全部素材与文件（不可恢复）`（项目名完整可读，`delete_current_confirm.png`）→ 确认 → `已删除项目「湖光」`；列表 3 个项目无湖光；项目目录删除。
- [~] 删除/重命名/新建没有假装成功：非法/失败路径有可读错误前缀映射；单测覆盖空名称/超长名称由控制器校验（真机未单独触发空名称）。

## C. 分不清项目先问并续接

- [~] 「打开项目 旅行」→ `clarify pending=true q=有多个项目匹配「旅行」：「旅行B」、「旅行A」…`，不弹确认卡、不执行（`clarify_open.png`）。
- [~] 下一句回答「旅行A」→ 挂起续接 `pending resolved kind=OPEN_PROJECT project=旅行A` → 打开项目确认卡 `打开项目「旅行A」`；模拟云端日志行数未增加（5→5），未发给导演；确认真实打开项目舞台。
- [~] 「删除项目 旅行」→ Clarify；回答「旅行B」→ 续接生成删除确认卡（仍需确认）。
- [x] 单测覆盖：同名/局部匹配歧义、未找到、未打开素材多项目歧义、否定词与挂起取消词（`SpaceGlobalIntentTest`、`SpaceProjectResolverTest`）。

## D. 删除当前项目退墙

- [~] 删除当前播放视频所属项目：确认后日志 `SpaceVideoPlayer releasePlayer session=2` / `stop` / `videoPlaying=false`、`space reload: media=2`、`stage=off`；素材墙只剩剩余 2 张素材、无被删项目素材（`after_delete_current.png`），`currentHeroMedia` 置空，无残留舞台。

## E. 设置与退出

- [~] 打开设置：「打开设置」确认卡 `打开设置页` → 确认 → 空间结束，`MainActivity` 进入设置页（「设置 · StoryForge 轻剪」「已配置 6/6 个模型用途」，`after_open_settings.png`）。
- [~] 退出空间：「退出空间」确认卡 → 确认 → `SpaceActivity` 结束、焦点回 `MainActivity`（`exit_confirm.png`、`after_exit_space.png`）。

## F. 项目内指令回归

- [~] 切换素材：「切换到下一个素材」→ 确认卡 → `已切换到素材：p23a1.png`、`hero image key=project_p23a:media_p23a1`。
- [~] 开始分析：「开始分析」→ 确认卡 `开始分析当前打开的素材` → `已开始分析`。
- [~] 开始自动剪辑：「开始自动剪辑」→ 确认卡 `开始自动剪辑当前项目` → `已开始自动剪辑项目「旅行A」`，模拟云端收到导演请求。
- [~] 导出：「导出」→ 确认卡 `导出当前项目的成片` → 可读失败 `无法开始导出：时间线为空，无法导出`。
- [~] 打开项目编辑：「打开项目编辑」→ 确认卡 `打开当前项目的编辑页` → 空间结束，进入 `#/projects/project_p23b/editor` 剪辑工作台（`after_open_edit.png`）。

## G. 闲聊回归

- [~] 「你好 请介绍一下当前项目」直接发导演（无确认卡），`chat send chars=12`、模拟导演回复、`chat reply chars=45`、TTS 播放与 AI 字幕（`after_chat2.png`）。
- [~] 设备 `director_messages` 确认上下文：`[空间上下文] 当前项目：湖边（project_p23a）；当前打开的素材：p23a1.png（image，640×480）\n[用户说] 你好 请介绍一下当前项目`。

## H. 杀进程恢复

- [~] 空间打开旅行B舞台后 `am force-stop`，重启进空间：新 pid 22326、`space load: media=2`；「有哪些项目」回复 3 个项目（旅行A / 测试项目 / 旅行B），新建与删除结果持久化，无崩溃（`after_kill_relaunch.png`）。

## I. 构建与最终包

- [x] 全量单测 **431/431**（48 类，0 失败/0 错误/0 跳过；新增 38）。
- [x] 两套 `vue-tsc` exit 0。
- [x] 干净构建 APK `0.23.0-p23` / versionCode 24，57,634,231 B / 54.96 MiB，SHA-256 `acca9f2bba8c034732e495a299be5b52cfeca53cb5d5d91b62a34f4e3fb13762`，`verify_apk.py ok:true`。
- [x] 临时验收钩子已全部移除并恢复源码（grep 计数 0）；最终干净 APK 安装后在原始数据上冒烟：首页 P23、进入手持空间 `space load: media=5`、60fps、旧调试广播无接收、返回键退回 MainActivity。
- [x] 设备原始数据恢复：原始 4 个项目 / 7 条 media 行核对一致；`model_settings.enc` SHA-256 与备份一致（`f4af9bfa…`）；测试项目目录已删除；模拟云端已停止、adb reverse 已移除、临时文件与 logcat 已清。
- [x] 报告与 README 已更新；`main` 未动、未 push。

## J. 明确待补测（不可视为通过）

- [ ] 真实 MiMo/DashScope Key 云端链路（ASR/TTS/导演/分析）。
- [ ] 真实麦克风语音输入驱动 P23 全局指令（本次用临时文本注入）。
- [ ] 真实 TTS 出声听感、视频压低听感与真实打断回声。
- [ ] 真实时间线项目导出成功流程（本次仅空时间线可读失败）。
- [ ] 真实视觉分析/自动剪辑模型成功产出结果（本次仅 mock 发起与可读回复）。
- [ ] 真实 RenderManager 运行中导出在项目列表/状态板的进度刷新（本次为既有格式 running 任务 JSON 种子）。
- [ ] 头显模式 P23 交互（1.3s 注视确认/取消、Clarify 提问）与物理转头。
- [ ] 重名/超长项目名确认卡截断外观、挂起提问后口头「取消」在真机触发、其他机型/横屏手持。
