# P3 AI 导演/剪辑 Agent + 时间线报告

日期：2026-12-27
分支：`android-lite`（独立 worktree `E:\Project\claude\Storyforge\Storyforge-android-lite`，未提交 commit）
状态：**P3 已实现并通过本机自动化校验与 Android 16 真机验收（模拟云端），等待确认后进入 P4**。

## 1. 交付范围

| 项 | 结果 |
| --- | --- |
| 时间线（EditingDocument 1.7） | 文件存储 `projects/<id>/editing/project.json`，结构对齐 PC Pydantic 模型；已用真机生成的 project.json 通过 PC `EditingDocument.model_validate` 校验 |
| 草稿/版本 | 草稿 `editing/drafts/<drf>.json`；保留时覆盖正式时间线并把旧版快照到 `editing/revisions/rev_<n>.json`（保留最近 5 个） |
| 时间线操作 | add_track / add_item(clip,text) / update_item / delete_item(lift,ripple) / move_item_to_track / add_text / apply_shots_list（确定性铺片）/ generateSubtitles（分析台词映射），全部带范围、重叠、轨道类型校验 |
| Agent 精简循环 | 导演循环（读工具 + emit_storyboard / emit_shots_list / emit_instruction / ask_user）→ 剪辑 `first_cut` / `instruction` 循环（execute_operations / add_text / add_track / report_stage）；`shot_list` 走确定性铺片 |
| Agent 数据 | 复用 PC 同构 `director_sessions / director_messages / director_jobs / director_events / director_artifacts` 五表，无 schema 变更 |
| 服务端 API | 会话、消息、回合、事件、产物、editing 投影、草稿 keep/discard，共 12 个端点（见第 4 节） |
| Android 前端 | 新增剪辑工作台 `AndroidEditorView.vue`（时间线视图 + 草稿保留/丢弃 + AI 对话/执行过程），取代原占位页 |
| 前台服务 | 复用 P2 修复后的 `AnalysisForegroundService`（通知文案「AI 剪辑中」/「导演思考中…」/「剪辑执行中…」），与 WebView 生命周期解耦 |
| 中断对账 | `JobReconciler`（已有）把中断的 `director_jobs` 置为 `failed/PROCESS_INTERRUPTED`；`AgentManager` 启动时清理孤儿草稿 |
| 验收辅助 | `mock_cloud.py` 增加导演/剪辑决策脚本（mock-director / mock-editor）；`validate_editing_document.py` 调 PC Pydantic 模型校验任意 project.json |
| 最终 APK | `0.3.0-p3` / versionCode 5，68,073,241 bytes（64.92 MiB），SHA-256 `57081a1f7d645f3505968d290ccc9a8997b10495e702b600430b78d1ccf1b5f2` |

## 2. 时间线模型与操作

- 文档顶层：`schema_version="1.7"`、`document_type="storyforge.editing_project"`、`project_id`、`meta`（name/revision/created_at/updated_at/app_version/created_by/status）、`settings`（默认分辨率按项目 orientation 生成 1080×1920 或 1920×1080，fps 30、sample_rate 48000）、`assets`、`sequences`、`storyboards`、`collections/fonts/text_styles/transcripts` 空数组、`extensions={}`。
- `assets.items[]` 由 `media_files` + 最新分析 run 同步：`id=ast_<12hex>`（由 media_id 的 SHA-256 确定性生成，重同步稳定）、`type`（video/image/audio）、`source{kind:"uploaded", media_id, relative_path, sha256, size_bytes, probe{duration_ms,...}}`、`analysis{status: missing/queued/running/ready/failed, run_id, duration_ms}`。
- 主序列：`id=seq_<...>`，默认轨 V1(video)/A1(audio) 由 project_id 确定性生成 id，字幕轨 S1 在首次加字时创建；`format` 与 `settings.default_resolution` 一致。
- 片段：`clip` 项 `source{asset_id,in_ms,out_ms}`、`speed`（0.25–4.0，默认 1）、`timeline_start_ms`、`beat_id`、`provenance.created_by`（agent/system）；图片素材 `source {0, duration_ms}`（默认 5000ms）。文字项包含 `text{content, role, language, style{font/fill/stroke/shadow/background/position/line_height/max_chars_per_line}}`，默认字幕位置 `y_pct=82`、标题 `y_pct=15`。
- 操作错误码：`EDITING_ITEM_OVERLAP`、`EDITING_SOURCE_RANGE`、`EDITING_ASSET_NOT_FOUND`、`EDITING_ASSET_DURATION_UNKNOWN`、`EDITING_TRACK_NOT_FOUND`、`EDITING_TRACK_TYPE_MISMATCH`、`EDITING_TRACK_LOCKED`、`EDITING_TEXT_EMPTY`、`EDITING_SHOTS_LIST_INVALID`、`EDITING_OPERATION_UNSUPPORTED`、`EDITING_VALIDATION_FAILED`。
- `generateSubtitles`：遍历 V1 已启用片段，把分析详情 `dimensions.speech.utterances`（status=ok）按源区间 `[in_ms,out_ms)` 裁剪后按 speed 映射到时间线；重叠/重复（同文本且起点相差 <300ms）/过短（<300ms）跳过；系统字幕 `provenance.created_by="system"`。
- 字幕同步：`delete_item(mode=ripple)` 删除视频片段时，自动删除与片段区间重叠的系统字幕并左移其后系统字幕；`update_item(ripple=true)` 缩短片段时裁掉落在被裁尾部的系统字幕并平移后续系统字幕（用户手工文字项不动）。
- 版本：每次操作 bump `sequence.revision` 与 `meta.updated_at`；`keepDraft` 把 `meta.revision` 设为正式版本 +1 并快照上一版。
- `EditingDocuments.validate` 做结构与语义校验（id 正则、轨道/条目唯一、素材引用、源区间、重叠、文本角色等），草稿保留前与回合结束前都会执行。

## 3. Agent 精简循环

- 契约来源：APK 内置 `assets/contracts/agent-contract.json`（`prompt_version=phase4-v1`，`max_steps=10`，PC 导出的导演/剪辑提示词、`decision_text` 与工具 JSON Schema 子集）。
- 决策协议：`AgentProtocol.parse` 支持 `tool / emit / ask / report / done`，兼容裸 `{"tool":...}`、别名 `tool_call/finish`、Markdown 围栏、JSON 前后夹杂文字以及字符串形式的 `arguments/args/input`；解析失败最多自动修复 2 次（`repair_count` 累计）。
- 导演工具：`get_project_brief`、`list_assets`、`get_asset_cards`、`probe_asset`、`read_timeline_summary`、`read_storyboard`、`read_item`；`emit_storyboard`、`emit_shots_list`、`emit_instruction`；`ask_user`。产物写入 `director_artifacts`（kind=`storyboard`/`shot_list`/`instruction`，状态 `draft→draft|applied|discarded|failed`），payload 规范化（故事板 beats 默认范围/目标时长、镜头表项校验、指令 operations 合并 params/payload 并限制支持的操作集合）。
- 剪辑工具：读工具 + `execute_operations`（`add_item`/`update_item`/`delete_item`/`add_track`/`add_text`/`move_item_to_track`，支持 `target.item_ids` 广播与 `params/payload` 合并；整批原子：任一失败不落地并返回错误码给模型）+ `add_text` + `add_track` + `report_stage`；使用 `prompts.editor.first_cut` 与 `prompts.editor.instruction`。
- 回合流程（单 worker 协程串行）：用户消息 → 导演循环 → `done/ask` 直接结束（`result.kind=answer|question`）；`emit storyboard` → 创建草稿 + 绑定故事板 + 导演/剪辑上下文 → 剪辑 `first_cut` 循环；`constraints.subtitles.enabled=true` 时剪辑结束后按分析台词生成系统字幕；`emit shots_list` → 确定性 `applyShotsList`（不调用剪辑模型）；`emit instruction` → 剪辑 `instruction` 循环。循环结束后校验草稿（`EditingDocuments.validate`），通过则保存并完成，返回 `result{kind:"draft", draft_id, artifact_id, summary, timeline{...}, warnings}`；会话 `active_draft_id` 指向草稿。
- 上下文：导演拿到 `[用户消息]`、最近 6 条历史、`[PROJECT_BRIEF]`、`[CURRENT_TIMELINE]`、播放头/选中；剪辑拿到 `[STAGE]`、`[项目简报]`、`[STORYBOARD]` 或 `[INSTRUCTION]`、`[CURRENT_TIMELINE]` 与阶段目标/字幕开关说明。工具目录仅包含本阶段允许的工具子集。
- 保留/丢弃：`keepDraft` 校验草稿 → 写正式 `project.json` + 旧版快照 → artifact `applied` → 清会话 active_draft → 追加助手消息；`discardDraft` 删除草稿 → artifact `discarded` → 清 active_draft → 助手消息。
- 取消：`cancelTurn` 置 `cancel_requested` + 内存标记，每次模型调用与工具执行前检查，抛出取消后删除草稿、artifact 置 `discarded`、job `cancelled`。
- 并发与前台：`AgentManager` 单 worker + `pending` 计数；回合开始时启动 `AnalysisForegroundService` 并更新通知文案，结束时 `pending==0` 停止；运行中会话有活跃任务时再发消息返回 409 `AGENT_TURN_ACTIVE`；`client_message_id` + 文本哈希去重返回已有 turn（`duplicate=true`）。
- 模型调用：`CloudModelClient.chatMessages` 走同一套重试/错误/脱敏逻辑；用途 `director`（默认温度取设置，缺失 0.4）与 `editor`（缺失 0.2），`max_output_tokens` 取模型设置。
- 进程中断：`JobReconciler` 把 `director_jobs` 的 `queued/running` 置 `failed/PROCESS_INTERRUPTED`；重启后首次调用 `AgentManager` 清理未被任何会话引用的草稿文件，会话读取时若 `active_draft_id` 文件缺失则清空。

## 4. 本地 HTTP API

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/projects/{pid}/editing/project?draft_id=` | 时间线投影（不带 draft_id 为正式版本；`is_draft`/`draft_id` 区分）；包含 `sequence{tracks[items]}`、`storyboard`、`assets`、`counts`、`revision` |
| POST | `/api/projects/{pid}/agent/sessions` | 获取/创建 active 会话 |
| GET | `/api/projects/{pid}/agent/sessions/{sid}` | 会话信息 |
| GET | `/api/projects/{pid}/agent/sessions/{sid}/messages?limit=` | 会话消息 + `active_draft_id` + `current_turn_id`（Android 增补） |
| POST | `/api/projects/{pid}/agent/sessions/{sid}/messages` | `{text, client_message_id?, playhead_ms?, selection?}` → 202 `{turn_id, session_id, status, duplicate}` |
| GET | `/api/projects/{pid}/agent/turns/{tid}` | 回合状态与结果（`result`、`error_code`、`error_message`、`stage`、`draft_id`） |
| GET | `/api/projects/{pid}/agent/turns/{tid}/events?since_seq=&limit=` | 执行事件流（`turn.started`、`director.step/tool`、`artifact.created`、`editor.step/tool`、`draft.updated`、`subtitles.generated`、`draft.ready`、`turn.completed/failed/cancelled` 等） |
| POST | `/api/projects/{pid}/agent/turns/{tid}/cancel` | 请求取消 |
| GET | `/api/projects/{pid}/agent/artifacts/{aid}` | 产物（payload/report/human_summary/status） |
| POST | `/api/projects/{pid}/agent/drafts/{did}/keep` | 保留草稿（校验、写正式、快照、返回 `{kept, revision, project}`） |
| POST | `/api/projects/{pid}/agent/drafts/{did}/discard` | 丢弃草稿 |

错误映射：`404 PROJECT_NOT_FOUND / AGENT_SESSION_NOT_FOUND / AGENT_TURN_NOT_FOUND / AGENT_ARTIFACT_NOT_FOUND / AGENT_DRAFT_NOT_FOUND`、`409 AGENT_TURN_ACTIVE`、`422 VALIDATION_ERROR / EDITING_VALIDATION_FAILED`；`/api/health` 新增 `editing_enabled=true`、`agent_enabled=true`；删除项目时级联清理 director_* 五表与项目目录。

## 5. Android 前端（`AndroidEditorView.vue`）

- 路由 `/projects/:projectId/editor` 由占位页替换为剪辑工作台；项目页文案更新并新增「进入 AI 剪辑」入口；顶栏阶段标识改为 P3。
- 时间线卡片：草稿/正式徽标、总时长/片段/字幕/版本统计；草稿时显示「保留到时间线」「丢弃」横幅；故事板名称/目标时长与每个 beat 的落地状态 chip；V1 比例条 + 字幕刻度条；按轨道列出片段（时间、素材名、源区间、beat、倍速）与字幕文本；空态引导先去「素材分析」。
- AI 面板：会话消息气泡（用户/导演、问题选项列表）、3 条快捷提示（点击填入输入框）、运行状态条（spinner + 阶段文案 + 取消按钮）、可展开的「执行过程」事件列表（中文事件摘要）、输入框（Enter 发送、Shift+Enter 换行、忙碌禁用）。
- 初始化恢复：进入页面创建/获取会话，拉取消息与 `active_draft_id`，若存在运行中的 turn 则恢复轮询并回放事件；`storyforge:resume` 回到前台时刷新。

## 6. 构建与自动化校验

### 最终 APK
- 路径：`android/dist/StoryForge-Android-Lite-debug.apk`
- 大小：**68,073,241 bytes / 64.92 MiB**
- SHA-256：`57081a1f7d645f3505968d290ccc9a8997b10495e702b600430b78d1ccf1b5f2`
- versionCode 5 / versionName `0.3.0-p3`；`minSdk 29`、`compileSdk/targetSdk 36`；仅 `arm64-v8a`；debug 签名（v2 通过）
- 资产：模型与契约同 P2；原生库 `libonnxruntime.so` / `libonnxruntime4j_jni.so`；`android/dist/apk-verify.json` ok=true、errors=[]
- 与设备一致性：`adb pull` 设备内 base.apk 的 SHA-256 与上值一致

### 已执行的命令与结果
- `scripts/android/build_android.ps1 -Clean -Python <main/backend/.venv python>`：通过（contracts --check、前端 `build:android`、Gradle clean assembleDebug、APK 结构/签名校验）；最后一次 clean 构建耗时约 1m50s
- `vue-tsc --noEmit -p tsconfig.android.json`：通过
- `gradlew :app:testDebugUnitTest`：通过，共 **17** 个 JVM 用例
  - 原有 `CoreContractTest` 5 个、`AnalysisCoreTest` 6 个保持通过
  - 新增 `AgentCoreTest` 6 个：`decisionProtocolParsesEnvelopes`（tool/emit/ask/report/done、围栏/裸对象/别名/字符串 arguments/非法输出）、`editingDocumentInitialAndSyncFollowPcSchemaSubset`（1.7 结构与同步、资产 revision、改名）、`timelineClipOperationsValidateAndRipple`（追加、重叠/越界/素材不存在拒绝且不污染、ripple 修剪、字幕添加/更新/重叠/空文本、ripple 删除）、`shotsListLayoutSubtitlesAndProjection`（镜头表批量原子校验、字幕映射/幂等/切点外忽略、摘要与投影）、`deletingFirstClipRippleKeepsSystemSubtitlesInSync`（删片段时系统字幕删除+平移）、`storyboardAttachBindsSequenceAndTracksBeatLanding`（故事板绑定、beat 落地计数、草稿投影）
- PC Pydantic 校验：`scripts/android/validate_editing_document.py` 对 JVM 样例与真机生成的 `project.json` 均返回 `ok:true`（schema 1.7、tracks 3、items 6、clip 2、text 4、storyboards 1）
- `mock_cloud.py` 导演/剪辑脚本离线自测通过（故事板流程 2 步、删除指令流程、精确镜头表流程、剪辑 first_cut 与 instruction 流程）

## 7. 真机验证结果（Android 16，模拟云端）

设备：Xiaomi 23117RK66C，HyperOS OS3.0（V816），Android 16（API 36），arm64-v8a，USB 调试 `11ada726`。方法：安装 APK 后用 WebView CDP 在页面同源上下文调用本地 API 并读取 DOM；`adb`/`run-as` 检查前台服务、草稿/正式文件与日志；模拟云端 `SF_MOCK_DELAY=1`（每请求延迟 1 秒）+ `adb reverse tcp:8089`，视觉/ASR/向量/导演/剪辑均指向假 Key 模拟模型（测试结束后恢复用户真实配置）。

| # | 用例 | 结果与证据 |
| --- | --- | --- |
| 1 | 覆盖安装与数据保护 | 通过。`adb install -r` 安装 `0.3.0-p3`；用户项目与设置保留。测试前 `run-as` 备份 `files/storyforge/model_settings.enc`，测试后恢复并删除备份：设置快照 `configured_count=6`，6 个用途掩码与原配置一致（`sk-w••••ciyQ` / `sk-w••••Uhqu` / `sk-c••••s1q9`），用户项目 `project_ac040235aa4d`（「gqq口播」）完好 |
| 2 | 测试项目与分析 | 通过。创建 `project_be74a81e17ca`（「P3真机测试」），上传 `demo.mp4`（1,200,640B，multipart/cookie 经临时 `adb forward` 走本地服务）→ `media_1ea41d2df114`；模拟云端分析 `run_fcb9f3c7d471`：`succeeded/ready/done/100`，日志 `Analysis ready chunks=21` |
| 3 | 故事板 + 字幕回合（导演循环→剪辑 first_cut） | 通过。POST 消息「按分析结果剪一个 12 秒左右的成片，并加上字幕」→ `turn_f8d0df75810e`，事件 1–15：`director.step(list_assets)` → `director.tool` → `director.step(emit_storyboard)` → `artifact.created(storyboard)` → `draft.storyboard_attached(2 beats)` → `editor.stage.started(first_cut)` → `editor.execute_operations(add_item×2)` → `draft.updated(rev 4, 2 items)` → `report_stage` → `subtitles.generated(created=4)` → `draft.ready(2 clips/4 subs/12500ms)` → `turn.completed`；结果 `draft_id=drf_e62766f27592`、warnings=[]。运行中 `dumpsys activity services`：`isForeground=true foregroundId=4201 types=0x00002000`（mediaProcessing，uidState TOP）；草稿投影：V1=demo.mp4 0–6000ms(源0–6000)+6000–12500ms(源1000–7500)，S1=4 条系统字幕（1152/4736/6152/9736ms，文本来自分析台词，源重叠区随片段重复映射） |
| 4 | 保留草稿与 PC 契约校验 | 通过。`POST .../drafts/drf_e62766f27592/keep` → `kept=true, revision=2, is_draft=false`，正式投影 counts 2 clips/4 subtitles/6 items；`editing/project.json` 13,419B、`editing/revisions/rev_1.json` 2,906B；拉取 project.json 经 PC `EditingDocument.model_validate` 校验：`{"ok":true,"schema_version":"1.7","revision":2,"assets":1,"sequences":1,"tracks":3,"items":6,"clip_items":2,"text_items":4,"storyboards":1}` |
| 5 | 指令修改（导演 instruction→剪辑执行） | 通过。消息「删掉第一个片段」→ `turn_7148a4b45ca0`：`director.read_timeline_summary` → `emit_instruction(delete_item, target item_ids, mode=ripple)` → 剪辑 `execute_operations` → 草稿 `drf_a77e797c53fa`：1 个视频片段（源 1000–7500→时间线 0–6500ms）、字幕自动同步为 2 条（152ms/3736ms）、总时长 6500ms。随后 `discard` → 正式时间线仍为 revision 2（2 clips/4 subtitles），不受影响 |
| 6 | 精确镜头表（确定性铺片） | 通过。消息「按精确镜头表剪 6 秒，加字幕」→ `turn_89989d159468`：`emit_shots_list(items=1, source 0–6000)` → 事件 `editor.stage.started(deterministic=apply_shots_list)` → `subtitles.generated(2)` → `draft.ready(1 clip/2 subs/6000ms)`，无剪辑模型调用；草稿 1 片段 0–6000ms + 字幕 1152/4736ms；随后在页面上点击「丢弃」→ 提示「已丢弃 AI 草稿，时间线保持原样」 |
| 7 | 剪辑工作台页面渲染与交互 | 通过。导航到 `#/projects/project_be74a81e17ca/editor` 后 DOM 检查：标题「P3真机测试」、副标题「AI 导演 / 剪辑 · 草稿时间线（EditingDocument 1.7）」、模型已配置横幅、「时间线」卡片、草稿横幅与「保留到时间线」「丢弃」按钮、「AI 草稿」徽标、统计（总时长/视频片段/字幕/版本）、片段与字幕文本均渲染；模型配置、时间线投影与消息列表与 API 一致；点击丢弃按钮触发接口并更新界面 |
| 8 | AI 任务运行中强杀 → 中断对账 | 通过。慢速模拟云端下启动回合（`turn_d94feb0c080d`），~2.6s 后 `am force-stop`；重启日志 `Storage ready; reconciled_interrupted_runs=1`；查询 turn：`status=failed, stage=editor, error_code=PROCESS_INTERRUPTED, error_message=应用进程曾被终止，任务已标记为中断, draft_id=drf_82196fd704d6`；重启后 `editing/drafts/` 为空（已创建的半成品草稿被孤儿清理），会话可继续使用 |
| 9 | 锁屏状态限制（新发现，记录） | 测试中设备自动息屏进入安全锁屏（`deviceLocked=1`, `mDreamingLockscreen=true`）时，系统拒绝应用启动前台服务：`startForegroundService() not allowed due to mAllowStartForeground false`（uidState `TPSL`）。应用只记录 `W/StoryForgeAnalysis` 警告、不崩溃，分析/AI 任务继续在进程内执行；用户解锁（`deviceLocked=0`）后 FGS 正常进入前台（`isForeground=true types=0x00002000`）。结论：Android 10+ 后台/FGS 受限场景下前台服务启动失败已被安全降级（不影响结果正确性，但进程不在前台保护内） |
| 10 | 清理 | 通过。`DELETE /api/projects/project_be74a81e17ca` → 204，项目列表仅剩用户项目 `project_ac040235aa4d`；恢复 `model_settings.enc` 并删除备份；移除 `adb forward tcp:9222`、`adb reverse tcp:8089` 与临时 `tcp:18080`；停止模拟云端；force-stop 应用；`adb logcat -b crash` 为空；安装 APK SHA-256 与交付一致 |

### 真机发现并修复的问题

1. **字幕未生成（分析详情嵌套读取错误）**：首轮真机回合 `subtitles.generated(created=0)` 并告警「素材没有可用的分析台词」。排查发现 P2 详情文档的语音/视觉数据位于 `dimensions.speech.utterances`、`dimensions.visual.changes/segments` 下，而 `AgentToolbox` 与 `AgentManager.utterancesForDoc` 直接从顶层读取 `speech`/`visual`（实际为 null）。修复为先取 `detail.dimensions ?: detail` 再读子字段；重建 APK（`57081a1f…`）后复测同一用例生成 4 条字幕（第 3 节用例 3）。
2. **`Editor` 删除片段后字幕不同步（提前修复）**：在设计 `delete_item(ripple)` 时补充了系统字幕同步逻辑（删除重叠字幕+平移后续），并在真机用例 5 验证（152ms/3736ms 与片段对齐）。
3. **文档/构建**：`EditingDocumentStore` 使用 `ExperimentalSerializationApi`（`prettyPrintIndent`）产生编译警告（不影响构建），后续可加 `@OptIn`。

## 8. 已知限制 / 与 PC 的差异

- **精简循环**：不运行 PC 的 `turn_planner`（导演直接根据用户消息与上下文决策）；剪辑只跑 `first_cut` 与 `instruction` 两个阶段，不提供 `fine_cut` / `visual` / `audio` / `subtitles` 独立阶段；不支持效果/滤镜、转场、动画关键帧、共享文字样式、特效/音效/BGM 素材库、变速曲线、联动音视频组（`linked_groups` 恒为空，视频片段自带原声由 P4 播放/导出直接使用）。
- **字幕**：由系统按已有分析台词映射（不重新转写时间线原声、不额外调用 ASR）；`constraints.subtitles.enabled=true` 时自动生成；删除/修剪只同步 `created_by=system` 的字幕，不移动用户自建文字；`add_text` 工具与 `add_item(kind=text)` 仍可用于手工字幕/标题（如标题写在 overlay 轨）。
- **ask_user**：`ask` 决策以一条 assistant 消息返回（turn `completed`、`result.kind="question"`），不进入 PC 的 `awaiting_user`/answers 流程；用户直接回复下一条消息即可。
- **草稿**：同一会话只有一个活跃草稿；新消息、保留或丢弃都会使旧草稿失效；状态为 `draft → applied/discarded/failed`，不支持 artifact 级撤销/无限版本（正式版本保留最近 5 个快照，无 UI 撤销入口）。
- **幂等**：仅支持基于 `client_message_id` + 文本哈希的回合去重（返回已有 turn，`duplicate=true`），不写 PC 的 `idempotency` 表；没有独立事务表，草稿内批量操作依靠内存内 copy 原子提交并在每次工具调用后落盘。
- **中断**：进程被杀时 `director_jobs` 由 `JobReconciler` 标记 `PROCESS_INTERRUPTED`，孤儿草稿在下次进入 Agent 时清理；中断的回合不会自动在会话消息里追加失败提示（turn 详情/事件可见错误码），用户重新发送即可。
- **模型与协议**：决策协议用文本提示 + 宽松 JSON 解析（未传 provider 的 `response_format=json_schema`），跨 provider 通用但依赖模型遵循「只输出 JSON」；已做最多 2 次自动修复。
- **图片素材**：可作为时间线片段（`duration_ms` 默认 5 秒），无 pan/zoom 动画；`probe` 宽高/帧率字段留空（schema 允许 null），序列格式固定 fps 30。
- **真机验证范围**：仅在 Android 16 + 模拟云端验证；真实 Key 的导演/剪辑模型对精简工具集与提示词的遵循度、真实耗时/费用尚未验证；取消按钮与长时后台（锁屏/切后台继续跑 AI 任务）未做真机专项；Android 14 未回归 P3。

## 9. 改动文件

- Kotlin 新增（`android/app/src/main/java/com/storyforge/lite/`）：
  - `editing/EditingSupport.kt`（EditingDocument 1.7 构建/同步/校验/投影/摘要/故事板绑定）、`editing/TimelineEditor.kt`（`WorkingTimeline`：轨道与片段/文字操作、镜头表铺片、字幕映射与同步）、`editing/EditingDocumentStore.kt`（project.json/草稿/版本快照/孤儿清理）
  - `agent/AgentContract.kt`（读取契约快照）、`agent/AgentProtocol.kt`（决策 JSON 解析/修复）、`agent/AgentRepository.kt`（director_* 五表仓储与读模型）、`agent/AgentToolbox.kt`（读工具/项目简报/素材卡/probe）、`agent/AgentManager.kt`（导演/剪辑精简循环、草稿保留丢弃、取消、前台服务与并发调度）
- Kotlin 修改：`StoryForgeApp.kt`（容器装配）、`data/ProjectRepository.kt`（删除项目级联清理 director_* 表）、`server/LocalServer.kt`（P3 路由、health、导入）、`analysis/CloudModelClient.kt`（`chatMessages` 多轮对话）、`app/build.gradle.kts`（versionCode 5 / versionName `0.3.0-p3`）
- 测试：`android/app/src/test/java/com/storyforge/lite/AgentCoreTest.kt`（6 个用例）
- 前端：新增 `frontend/android/views/AndroidEditorView.vue`；修改 `frontend/android/router/index.ts`（指向剪辑工作台）、`frontend/android/App.vue`（阶段 P3）、`frontend/android/views/AndroidProjectView.vue`（文案与「进入 AI 剪辑」）；删除 `frontend/android/views/AndroidEditorPlaceholder.vue`
- 脚本：`scripts/android/mock_cloud.py`（新增导演/剪辑决策脚本 mock-director/mock-editor）、`scripts/android/validate_editing_document.py`（新增：PC Pydantic 校验工具）
- 文档：`docs/android-lite/phase3-report.md`、`docs/android-lite/phase3-acceptance.md`（新增）；`docs/android-lite/README.md`（P3 状态、APK 信息）

## 10. 下一步

1. P3 已通过本机自动化校验与 Android 16 真机核心验收；最终 APK 为 `57081a1f7d645f3505968d290ccc9a8997b10495e702b600430b78d1ccf1b5f2`（`0.3.0-p3`）。
2. 建议补测（不阻塞进入 P4，可按 `phase3-acceptance.md`）：真实 Key 导演/剪辑云端验证、取消按钮、切后台/锁屏长时运行、Android 14 回归、以及 P1/P2 遗留项（真实 Key 云端、5 分钟后台、`am kill`、旋转、Photo Picker、一键分析 UI、真实 Key 分析）。
3. 进入 P4：先做随包合成样例的 `CompositionPlayer` 真机兼容性自检；随后实现由 `EditingDocument` 投影生成 `Composition` 的预览与 720p 导出（两段裁切拼接 + 图片 + 内置 BGM 混音 + 字幕叠加），完成后汇报。
