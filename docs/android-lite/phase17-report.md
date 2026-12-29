# P17 版本/检查点报告（真机验收通过）

日期：2026-12-29  
分支：`android-lite`（独立 worktree `E:\Project\claude\Storyforge\Storyforge-android-lite`，基线提交 `15e7d86` P16；P13 转场 v2 按约定跳过；`main` 未改动，未 push）  
状态：**版本/检查点存储与索引、快照来源切换、恢复安全流程、最近变更摘要、工作台版本面板、单元测试、前端类型检查、PC 契约校验、干净构建与 Android 16 真机验收全部完成**（清单见 `phase17-acceptance.md`）。版本：`0.17.0-p17` / versionCode 18。

## 1. 范围（路线图 P17）

- 命名版本与检查点：创建、列表、恢复、删除；沿用 PC `editing/snapshots/` 布局（`index.json` + `versions/ver_*.json` + `checkpoints/ckp_*.json`），快照文件不可变，索引独立 revision。
- 草稿/正式快照切换：创建快照时可选来源（当前工作状态 / 草稿 / 正式），条目记录 `source` 与 `source_draft_id`；恢复目标跟随当前编辑上下文并在确认框明示（有活动草稿写入草稿，正式时间线不受影响；无草稿覆盖正式时间线并备份旧正式）。
- 恢复安全：**恢复前强制自动保存当前状态为检查点**；面板内二次确认（不用 `window.confirm`）；恢复前校验快照；原子替换；清空目标撤销/重做历史；正式恢复前备份 `revisions/rev_<n>.json`；修订号单调递增；AI 运行锁校验。
- 最近变更摘要：`editing/changes.jsonl`（PC 兼容字段 + Android 扩展字段，10MB×5 轮转），记录工作台手动 op、撤销/重做、草稿保留/丢弃、恢复；面板显示最近 12 条。
- 不涉及 Media3；不改 `EditingDocument 1.7` 契约；不含 P13 `wipe/slide/zoom_dissolve`。

## 2. 实现内容

### 2.1 纯 JVM 内核

- 新增 `editing/VersionSupport.kt`：
  - 名称（trim、非空、≤120）/描述/会话编号校验；`ver_/ckp_` 编号与快照路径正则；ISO 时间解析与过期格式。
  - `canonicalJson`（对象键排序、紧凑、字符串转义、UTF-8 原样）、`sha256Hex`。
  - `SnapshotIndex` 解析/编码：校验顶层与条目结构（kind 与 id、`snapshot_path` 必须一致且位于 `snapshots/`、sha256 64 位小写）；保留顶层与条目未知字段；损坏索引返回 `corrupt=true` + warning 且按空列表读取。
  - 检查点保留策略：7 天过期、每 session（缺省 `default`）最多 20 个，保留最新。
  - `mergeRestored`：恢复作为新版本写回——`meta.revision` 为当前 revision+1（无当前时快照+1）；保留当前 `name/description/status/created_at/created_by/app_version`；`assets/sequences/storyboards/transcripts` revision 单调递增并更新 `updated_at`；写 `last_write{operation:"restore", actor:"system", transaction_id}`；保留当前 `extensions.director` 绑定（快照缺失时沿用当前并 `needs_reconcile=true`、清理 `applied_detail_instructions`、裁剪 `shot_map` 中不存在的条目并标记 missing/空时清空；两边都有时补齐身份字段、裁剪 shot_map、全无绑定标记 reconcile）。
- 新增 `editing/SnapshotStore.kt`：
  - `SnapshotStore(projectId, editingDir)`：`readIndex`；`createVersion`/`createCheckpoint` 写不可变快照（canonical JSON + 换行，sha256 覆盖实际写入字节）并更新索引（revision+1；检查点创建时裁剪）；索引写失败删除孤儿快照并抛 `EDITING_SNAPSHOT_WRITE_FAILED`；损坏索引重写前备份 `index.json.corrupt-<millis>`。
  - `loadSnapshot`：路径限制在 `snapshots/` 内、文件存在、原始字节 sha256 与索引一致、JSON 可解析、`project_id` 一致、通过 `EditingDocuments.validate` 与 1.7 schema 检查，否则抛 `SnapshotCorruptException`。
  - `delete`：先更新索引（revision+1）再删除快照文件；条目不存在返回 false。
  - 原子写：同目录临时文件 + `fd.sync()` + `ATOMIC_MOVE`（失败回退普通替换），临时文件失败清理。
- 新增 `editing/ChangeLog.kt`：`editing/changes.jsonl` 追加/读取（PC 字段 `revision/at/actor/transaction_id/op/summary` + `scope/doc_revision/sequence_revision/draft_id` 与 extra）；损坏行跳过、按 revision 去重排序；10MB×5 轮转；`readSince` 过滤并取最新 limit 条；按文件路径加锁支持并发 append。

### 2.2 存储、工作台服务、Agent 与路由

- `editing/EditingDocumentStore.kt`：新增 `editingDir(projectId)`、`replaceCommittedWithBackup`（替换 `project.json` 前复制旧正式到 `revisions/rev_<n>.json` 并沿用 5 份裁剪）、`replaceDraft(..., clearHistory)`（原子替换草稿并按需删除草稿 undo/redo 历史）。
- `editing/EditingWorkbenchService.kt`：
  - `listVersions/createVersion/deleteVersion/restoreVersion`、`listCheckpoints/createCheckpoint/deleteCheckpoint/restoreCheckpoint`、`changes(since, limit)`。
  - 来源解析：`source=current`（默认，有活动草稿取草稿否则正式）/ `draft`（无活动草稿 422 `EDITING_OP_INVALID`）/ `formal`；条目带 `source/source_draft_id`。
  - `expected_index_revision` 可选校验，过期返回 409 `EDITING_INDEX_CONFLICT`；创建/删除/恢复调用 `ensureEditable`（AI 运行中 409 `EDITING_LOCKED_AGENT_RUNNING`）；版本/检查点创建不改当前内容与 `meta.revision`。
  - **恢复安全流程**：查找条目（不存在 404 `EDITING_VERSION_NOT_FOUND`/`EDITING_CHECKPOINT_NOT_FOUND`）→ 校验并加载快照（损坏 422 `EDITING_SNAPSHOT_CORRUPT`）→ 确定目标（活动草稿优先，否则正式）→ `mergeRestored` → 校验恢复文档 → **先创建自动检查点**（名称 `恢复前自动检查点 · <原快照名>`、`created_by=system`、`session_id=restore`、`reason=pre_restore`、来源与当前目标一致；失败则中止恢复）→ 草稿目标原子替换并清空撤销/重做历史，正式目标备份旧正式并原子替换、清理孤儿草稿 → 写 `restore` 变更记录（含 `restored_from`、`backup_checkpoint_id`）→ 返回 `revision/restored_from/warnings/target/draft_id/backup_checkpoint/index_revision`。
  - 手动 op、undo/redo 成功后追加变更摘要（中文 op 摘要如 添加素材/裁剪片段/添加文字/恢复版本「…」/撤销上一步 等），保留草稿/丢弃草稿在 `AgentManager` 中记录。
- `agent/AgentManager.kt`：`keepDraft` 记录 `keep_draft`（保留草稿到正式时间线，scope formal）；`discardDraft` 删除成功后记录 `discard_draft`。
- `server/LocalServer.kt`：新增 PC 对齐路径 `/api/projects/{pid}/editing/versions`（GET/POST）、`/versions/{id}/restore`（POST）、`/versions/{id}`（DELETE）、`/checkpoints`（GET/POST）、`/checkpoints/{id}/restore`（POST）、`/checkpoints/{id}`（DELETE）、`/changes`（GET，`since_revision`/`limit` 校验）；新增 `respondEditingFailure` 映射 404/409/422/500；创建返回 201。

### 2.3 前端工作台

- 新增 `frontend/android/versions.ts`：`SnapshotSource/VersionEntry/VersionCreateResult/CheckpointCreateResult/RestoredFromRef/RestoreResult/ChangeRecord/ChangeFeed` 类型与 9 个 API 函数（直接用 `apiClient`，错误向上抛由 `errText` 展示）。
- `frontend/android/views/AndroidEditorView.vue`：
  - `SheetName` 新增 `versions`；工具栏无选中新增「版本」按钮（仅查看入口，不加编辑锁禁用；面板内写操作按 `canEditNow` 禁用）；sheet 标题「版本与检查点」；关闭时清理确认态。
  - 面板顶部显示当前工作状态（草稿/正式）与恢复目标说明、锁定提示、错误提示；有活动草稿时显示「当前草稿 / 正式时间线」来源切换（无草稿仅正式时间线）；创建版本（名称 ≤120 必填/描述可选）与创建检查点（名称可选、`session_id=android`），创建来源按切换与当前草稿态确定；创建成功后清空输入、提示并刷新列表。
  - 版本列表（名称/来源徽标/revision/时间/描述/恢复/删除）；检查点列表（名称/来源/时间/过期时间/`reason=pre_restore` 显示「恢复前自动」/恢复/删除）；最近变更倒序显示最近 12 条（`#revision 摘要`、scope 徽标、actor、时间）与刷新按钮。面板打开按需加载三类数据。
  - **二次确认卡片（防误操作）**：恢复与删除均先展开面板内确认卡，不使用 `window.confirm`。恢复卡展示名称/类型/来源/创建时间/快照 revision，并明确文案：有草稿时「恢复会用该快照覆盖当前草稿并清空草稿的撤销/重做历史；正式时间线不受影响。恢复前会自动把当前状态保存为检查点，可在检查点列表恢复。」；无草稿时「恢复会用该快照覆盖当前正式时间线并清空相关历史；旧正式文档会备份到 revisions。恢复前会自动把当前状态保存为检查点，可在检查点列表恢复。」；删除卡说明「仅移除快照文件与记录，当前时间线不受影响」。确认按钮受 `canEditNow`/busy 保护，取消仅收起确认卡。
  - 恢复成功后提示「已恢复「名称」，恢复前状态已存为检查点」，清空选中条目、`loadWorkbench()` 刷新投影并触发预览重建，再刷新版本/检查点/变更列表；删除成功后刷新列表。
- `frontend/android/App.vue` 阶段徽标 P17；`AndroidProjectView.vue` 简介更新；`android/app/build.gradle.kts` 版本 `0.17.0-p17` / versionCode 18。

### 2.4 验收中发现与说明

- 修正恢复不存在版本时的 404 文案多一个空格（`版本 不存在` → `版本不存在`），修正后重跑全量单测与最终干净构建；最终 APK 已安装真机冒烟确认该文案与面板列表。
- 真机对比导出时首次以 `subtitles:false` 导出，文字不参与渲染导致基线/改动导出帧相同；改为默认（字幕/文字开启）重新导出 A3/B2/A4 完成真实文字差异对拍。
- 验收测试素材为未分析视频，手工写入 probe/analysis 时长 6000ms；工作台 `loadSynced` 会在每次读取时刷新该资产的 `updated_at`/`assets.revision`/`meta.updated_at`（既有 P5 同步行为，非 P17 引入）。损坏快照恢复被拒后已核对：`meta.revision`、`last_write`、条目、revisions 文件、检查点/版本数量均未变化，仅上述同步时间戳变化。

## 3. 单元测试、类型检查、契约与构建

- `:app:testDebugUnitTest`：**182/182 通过**（既有 156 + 新增 26：`VersionSupportTest` 26，覆盖 VersionSupport 11 项、SnapshotStore 10 项、ChangeLog 5 项），无失败/错误/跳过。
  - 覆盖：名称/描述/时间/canonical JSON/sha256；索引未知字段与损坏场景、id/路径/sha 校验；检查点过期与每 session 20 上限；`mergeRestored` 修订号/身份保留/导演绑定保留与 shot_map 裁剪；快照创建/读取/篡改拒绝/删除/索引损坏备份；变更日志追加/过滤/损坏行跳过/轮转去重/24 并发 append。
- `npx vue-tsc --noEmit -p tsconfig.android.json`：exit 0；`npx vue-tsc --noEmit`（主站）：exit 0。
- PC 契约校验（`scripts/android/validate_editing_document.py` + PC `SnapshotIndex`/`EditingDocument`）：真机正式文档（revision 6）`ok:true, schema_version:1.7, assets:1, sequences:1, tracks:2, items:1, clip_items:1, text_items:0`；真机快照（正式基线 v1 revision 2、草稿修改版 v2 revision 2、正式改动 B 自动备份 revision 3）均 `ok:true`；PC `SnapshotIndex` 解析真机索引 `schema_version=1.0, revision=17, versions=5, checkpoints=7`；5+7 个快照文件原始字节 sha256 与索引全部一致。
- 干净构建（`scripts/android/build_android.ps1 -Clean -Python ..\main\backend\.venv\Scripts\python.exe`）通过：
  - `android/dist/StoryForge-Android-Lite-debug.apk`：**54,226,629 bytes / 51.71 MiB**，SHA-256 `7d55ae7e2f0940a3bec8410f07bb5ac8cb98f1a993e4b141010c923870b607ad`，versionName `0.17.0-p17` / versionCode 18，`verify_apk.py ok:true`（arm64-v8a、dex 1、契约资产 4 项、debug 签名、无禁用库/密钥）。
  - 已安装最终 APK 到真机（Android 16 / API 36，设备 11ada726，Xiaomi 23117RK66C）。

## 4. 真机验收结果

### 4.1 环境与测试工程

- 设备 11ada726（Xiaomi 23117RK66C / Android 16 / API 36）；WebView 通过 `adb forward tcp:9222` + CDP 驱动同源 API 与真实 DOM；`run-as` 读取工程文件、快照与索引。
- 测试工程 `project_1c50238783d7`（**验收后已删除**）：上传 6s 640×360 15fps 合成测试视频（ffmpeg testsrc2 + 660Hz 正弦），写入 asset probe/analysis 时长 6000ms，正式时间线建立 6s 视频片段基线；测试期间通过真实本地 API/UI 创建/恢复/删除版本与检查点、导出与杀进程重启。
- 用户项目 `project_ac040235aa4d` 未操作；`model_settings.enc` 前后 SHA-256 均为 `e587a50f3f81a7caccf796b0935110fa3c74ca25c02bdbf928b1e5f6afe1959d`（未改设置）。

### 4.2 接口与数据

- 创建版本：`POST /editing/versions` 正式来源 201（`ver_be3fea2a8075`，`source=formal`，`index_revision=2`）；有草稿时草稿来源 201（`ver_aa99416357c4`，`source=draft`，`source_draft_id=drf_7d9e2ee2a411`，`index_revision=3`）；有草稿时正式来源 201（`ver_3720793acb94`，`source=formal`，`index_revision=4`）；快照路径 `snapshots/versions/ver_*.json` 且 sha256 与实际写入字节一致。
- 创建检查点：命名 `POST /editing/checkpoints {name:"手动检查点 A",source:"draft"}` 201（`ckp_23d43c404421`，`expires_at=2027-01-05T10:53:21.460Z` 恰为 7 天后，`session_id=android`）；默认名创建 201 名称为「检查点」；自动备份检查点 `created_by=system`、`session_id=restore`、`reason=pre_restore`。
- 错误矩阵（均未改变列表）：空名/121 字名称 422 `EDITING_OP_INVALID`；非法 source 422；无活动草稿选 `source=draft` 422「当前没有活动草稿，无法快照草稿」；`expected_index_revision=999` 409 `EDITING_INDEX_CONFLICT`；恢复不存在版本 404 `EDITING_VERSION_NOT_FOUND`；非法/不存在版本删除 404；不存在检查点删除 404 `EDITING_CHECKPOINT_NOT_FOUND`；`since_revision=-1` / `limit=0` 422；不存在工程 404 `PROJECT_NOT_FOUND`；最终 APK 冒烟确认 404 文案为「版本不存在：ver_…」。
- 草稿恢复（有活动草稿 3000ms+文字 1 条 → 恢复正式基线版本）：`POST /versions/ver_be3fea2a8075/restore` 200，`target=draft`；草稿回到 6000ms / 视频 1 / 文字 0，`undo_count=0`；正式 `project.json` 恢复前后 SHA-256 均为 `0e185511…f44428`（未变）；自动生成「恢复前自动检查点 · 正式基线 v1」（`source=draft`、`reason=pre_restore`）；变更流新增 `restore` 记录（scope draft）。
- 自动检查点回滚：UI 恢复该自动检查点后草稿回到 3000ms / 文字 1 / `undo_count=0`，再次生成新的自动检查点，变更流新增 `恢复检查点「恢复前自动检查点 · 正式基线 v1」`。
- 无草稿正式恢复：先丢弃草稿，加入文字「正式改动 B」并保留到正式（revision 3，文字 1）。UI 二次确认文案为正式覆盖说明；确认恢复后 `target=formal`、`meta.revision=4`、文字 0 / 视频 1，旧正式备份 `revisions/rev_3.json` 生成，`project.json` SHA-256 由 `fe2a133f…` 变为 `8bb17854…`，保留当前 `meta.name=P17验收工程`、`created_at`、`status`、`app_version`，`last_write.result.operation=restore`；自动检查点 `ckp_7a48743e16f3`（`source=formal`、`reason=pre_restore`）；变更流 `restore` 记录含 `restored_from={type:"version",id:"ver_be3fea2a8075",revision:2}` 与 `backup_checkpoint_id`。
- 正式检查点回滚：`POST /checkpoints/ckp_7a48743e16f3/restore` 200，`target=formal`，revision 5，文字恢复为 1（正式改动 B）；再恢复正式基线版本 revision 6、文字 0、生成新自动备份检查点 `ckp_b44fba642ad5`。
- 损坏快照拒绝：将测试版本 `ver_bab7bfb3c529` 快照文件改写为 `{broken` 后恢复返回 422 `EDITING_SNAPSHOT_CORRUPT`、「快照 sha256 不一致」；`meta.revision`（4）、`last_write`、时间线条目、revisions 文件、版本/检查点数量均未变化（`project.json` 哈希变化来自工作台 GET 对未分析测试资产的同步时间戳刷新，见 2.4）。
- 删除与取消：UI 删除「UI 正式快照」先点取消，版本数保持 6；确认删除「损坏快照测试」后版本 5 且快照文件移除；UI 确认删除检查点「UI 检查点」后检查点 5。最终清理前版本 5、检查点 7（含 3 个恢复前自动与 4 个手动/默认检查点）。
- 最近变更摘要：变更流 revision 1–16 覆盖 `add_media`（添加素材）、`keep_draft`（保留草稿到正式时间线）、`trim`（裁剪片段）、`add_text`（添加文字）、`restore`（恢复版本/检查点，scope draft/formal、含 restored_from/backup_checkpoint_id）、`undo`（撤销上一步）、`redo`（重做操作）、`discard_draft`（丢弃草稿，恢复正式时间线）；面板倒序显示最近 12 条并随操作刷新。
- 杀进程持久化：`am force-stop` 重启后本地服务端口变化（44049 → 38217），重新加载工作台仍为正式 revision 6 / 6000ms / 视频 1，版本 5、检查点 7、变更 12（当时值）全部保留并可在面板列出。

### 4.3 版本面板 UI（最终 APK 冒烟 + 前序同源 APK 全流程）

- 工作台阶段徽标显示 P17；无选中工具栏出现「版本」；打开 sheet 标题「版本与检查点」。
- 无草稿时显示「当前工作状态：正式 · 恢复会覆盖正式时间线（旧正式自动备份）」与「快照来源：正式时间线」；有草稿时显示「当前工作状态：草稿 · 恢复会写入当前草稿（正式时间线不变）」并出现「当前草稿 / 正式时间线」切换。
- 通过 UI 创建「UI 草稿版本」（说明「真机面板创建」，来源草稿，sha 与草稿快照一致 `6c4d3b84…`）、检查点「UI 检查点」、切换来源到正式时间线创建「UI 正式快照」（来源正式）；列表显示来源/草稿徽标、revision/时间/描述、检查点过期时间，「恢复前自动」徽标显示正常。
- 恢复确认卡（草稿/正式）与删除确认卡文案符合设计，取消不改变数据，确认后列表/工作台状态/最近变更同步刷新；关闭面板后原生预览重新挂载为 `attached=true, state=READY, error=null`。

### 4.4 预览与导出对拍

- 导出（默认开启文字/字幕、`bgm:false`、`quality:"standard"`，均 `succeeded`、`warnings=[]`）：
  - A3 基线正式 A（恢复后）：`rnd_dcf06496a3a2`，1,516,780 B；ffprobe H.264 1280×720 15fps 90 帧 6.000s + AAC，容器 6.033s。
  - B2 正式改动 B（含文字「正式改动 B」0.5–1.5s）：`rnd_56a1cd9d6af3`，1,536,368 B。
  - A4 再次恢复基线 A：`rnd_969706659384`，1,508,234 B。
- 导出帧对比（1.0s / 2.0s）：A3 vs A4 在 1s `mean_abs=0.5032, p95=3, max=43, >30 像素 67`，2s 全 0（恢复后内容一致，极小差异来自编码）；A3 vs B2 在 1s `mean_abs=1.2547, p95=3, max=255, >30 像素 6450`（文字区域差异），2s `mean_abs=0.0056, >30 像素 0`（文字窗口外一致），证明正式恢复准确恢复/移除文字与时间线内容。
- 原生预览：基线 A 上 `state=READY`，`previewSeek(1000)` 后 `positionMs=lastFramePtsMs=lastSeekResultPtsMs=1000, error=null`，截图预览画面区域 1370×770（物理坐标 x=35,y=554，16:9，位于 WebView screenY=138 下）。
- 预览 vs 导出（A4 1.0s 帧缩放至 1370×770）：原始直接对比 `mean_abs=31.984, p95=117, luma_corr=0.8897`（设备屏幕显示色彩变换）；采集 DOM 8 色校准点 (10/250 组合) 屏幕实测值：黑 (10,10,10)、红 (229,52,38)、绿 (115,246,76)、蓝 (10,10,240)、黄 (250,250,84)、品红 (229,52,242)、青 (115,246,248)、白 (250,250,250)，以 8 色三线性前向 LUT 补偿后 **mean_abs=4.711, p95=10.0**。

### 4.5 清理

- 删除测试工程 `project_1c50238783d7`（204）；`GET /api/projects` 仅剩用户项目 `project_ac040235aa4d`（gqq口播）；设备 `files/storyforge/projects` 仅该目录。
- 移除 `adb forward tcp:9222`；应用已强停，logcat 已清空；`model_settings.enc` 哈希未变；未改动 `main`、未 commit、未 push。本机临时验收脚本/对拍素材位于 `%TEMP%\sf_p17*`，未写入仓库。

## 5. 限制与待补测

- AI 运行锁 `EDITING_LOCKED_AGENT_RUNNING`（409）与导出锁定下版本面板写按钮禁用未在真机单独触发（沿用既有 `ensureEditable`/`canEditNow` 机制与代码路径，静态检查通过）。
- 检查点 7 天过期过滤、每 session 20 个裁剪、索引损坏备份恢复、索引写失败孤儿清理、快照路径穿越/JSON 损坏/文档校验失败、变更日志轮转与并发 append 仅 JVM 单测覆盖，未在真机通过改系统时间/造磁盘满逐项触发；真机损坏快照实测为 sha256 不一致路径。
- 恢复后原生预览自动重建未在真机直接观察（恢复后重新加载/关闭面板后预览 READY 已确认）；预览/导出对拍基于 1.0s 单帧与 8 色 LUT 补偿，未做多时间点/多帧序列比对。
- 变更流记录范围：工作台手动 op、撤销/重做、草稿保留/丢弃、恢复；AI 草稿内的逐次工具修改不逐条记录，版本/检查点创建删除不记入变更流（与 PC 变更流语义一致）。自动恢复检查点遵循 7 天/20 个保留策略（长期找回受此限制）。
- 仅 Xiaomi 23117RK66C / Android 16 / 横屏工作台（CSS 411×875、DPR 3.5）验证；其他机型、竖屏、系统字体缩放未测。P13 转场 v2 按约定跳过。

## 6. 结论

P17 版本/检查点已按路线图范围完成并通过本机自动化校验（182/182 单测、两套 vue-tsc、PC Pydantic/索引校验、干净构建 APK）与 Android 16 真机验收（草稿/正式快照来源切换、创建/列表/恢复/删除、恢复前自动检查点与二次确认防误操作、原子替换与历史清理、损坏快照拒绝、最近变更摘要、杀进程持久化、恢复后预览/导出对拍）；未验证项已在上节明确标注。验收清单见 `docs/android-lite/phase17-acceptance.md`。
