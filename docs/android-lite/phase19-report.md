# P19 分镜/多轨高级报告（真机验收通过；多视频轨叠层合成挂账）

日期：2026-12-29  
分支：`android-lite`（独立 worktree `E:\\Project\\claude\\Storyforge\\Storyforge-android-lite`，基线提交 `51ee958` P18；P13 转场 v2 按约定跳过；`main` 未改动，未 push）  
状态：**手动故事板、轨道管理、联动组已实现并通过单元测试、类型检查、PC 契约校验、干净构建与 Android 16 真机验收；多视频轨叠层合成经真机探针验证预览冻结，按约定挂账暂停，未写入生产实现**。版本：`0.19.0-p19` / versionCode 20。

## 1. 范围（路线图 P19 + 用户确认的挂账范围）

- **手动故事板**：复用 `storyboards[]` / `storyboard_ref` 与 P3 产出；支持 beats/shots 手动创建、编辑、校验问题/警告、批准、绑定时间线与落地对账。
- **轨道管理**：新建视频/音频/字幕/叠加空轨；删除空轨（锁定轨不可删、仅空轨、不能删除最后一条同类非 overlay 轨、删除后同类型轨道 index 重排）。
- **联动组**：`sequences[].linked_groups[]`（av 联动组，一个视频片段 + 一个音频片段，同素材同区间）；UI/API 创建联动音频、解除联动；分割/裁剪/变速/移动/删除/波纹/复制粘贴联动语义；音频轨允许视频素材片段（PC 对齐）；导出抑制联动视频内嵌原声、由联动音频轨输出。
- **多视频轨叠层合成（挂账）**：真机探针未通过（`CompositionPlayer` 多视频序列预览冻结），未实现合成；视频/图片跨视频轨移动/复制/粘贴/新建视频轨移动仍保持 422 与前端限制，避免“文档可编辑但预览不可见”。探针结果见第 2 节。
- 不改 `EditingDocument 1.7` 契约，保留未知字段。

## 2. 多视频轨叠层合成探针（真机，结论：预览冻结，挂账）

设备 Xiaomi 23117RK66C / Android 16 / API 36（`11ada726`），Media3 1.11.2。临时探针代码与素材验收后已删除，证据保存在忽略目录 `android/dist/p19-probe/`。

- 测试素材：V1 红 0–3s + 绿 3–6s；V2 蓝 1–3s + 黄 4–6s（中间空档）；另含透明 PNG 作上层空档占位。测试结构：`v1_first`（V1 主序列 + V2 `addGap` 副序列）、`v2_first`（V2 主序列 + V1 副序列）、`v2_transparent`（V2 主序列用透明 PNG 占空档 + V1 副序列）。
- **默认 `CompositionPlayer` 不支持多视频序列**：首帧报 `ERROR_CODE_FAILED_RUNTIME_CHECK`，底层 `IllegalStateException: SingleInputVideoGraph.registerInput`。
- **设置 `setVideoGraphFactory(MultipleInputVideoGraph.Factory())` 后仍冻结**（复现 P12 结论）：
  - 三种结构均可 `READY` 并渲染首帧：ready 711–800 ms，首帧 696–796 ms；
  - 之后所有 seek/播放不再产生帧：`total_frames=1`、PTS 固定 0；6 个 seek（500/1500/2500/3500/4500/5500ms）全部超时、`latency_ms=-1`，画面停在首帧（`v2_first` 停在黑帧）；
  - 播放 7s：`v2_first`/`v2_transparent` 的 `currentPosition` 推进到 4470/4516ms 但新增帧 0、`stall_samples=65`；`v1_first` 位置 0、帧 0；3 次 seek+play 循环均 `seek_ok=false`、`play_frames=0`。
  - 确认冻结后未继续扩测透明反向/三层结构。
- **导出侧仅作事实记录**：`v2_transparent` 用 `Transformer` 导出成功（416,329 B，1280×720 H.264 30fps 120 帧 6.000s）；抽帧颜色 0.5s 红 `[240,51,31]`、1.5/2.5s 蓝 `[27,70,231]`、3.5s 绿 `[20,167,26]`、4.5/5.5s 黄 `[248,187,26]`，说明多序列导出层级与透明空档正确，阻塞点只在预览。
- 按用户指令挂账：预览有解再接；本期不开放依赖多视频轨合成的入口。

## 3. 实现内容

### 3.1 纯 JVM 内核

- `editing/StoryboardSupport.kt`（新增）：PC 对齐故事板/Beat/Shot 校验（id `sbd_`/`bt_`/`sht_` 唯一、name 1–120、revision≥1、status/mode 枚举、approved 需批准信息、beats/shots 互斥、order 1..n 连续、beat 范围 low>0 且与故事板总范围相交、shot 目标>0/候选素材存在/区间合法不超时长等）、PC 警告（>12 beat、目标合计超范围、beat 目标不在范围、引用未分析视频、镜头无候选/候选偏差>20%、已批准仍有草稿镜头）、落地对账（beats/shots landed/deviation/missing、孤儿条目）、详情投影（保留未知字段 + issues/warnings/landing）、严格输入构建（保留未知字段）。
- `editing/LinkedGroupSupport.kt`（新增）：`sequence.linked_groups[]` 校验（id `lnk_` 唯一、type=av、恰好 2 片段、片段存在且为 clip、一视频一音频、同素材同 `in_ms/out_ms`、双向 `linked_group_id` 一致、不能重复成员或悬空引用）与新建组。
- `editing/EditingSupport.kt`：`EditingIds.shot()/linkedGroup()`、`ID_PATTERN` 补 `sht`；校验接入故事板/故事板引用/联动组；音频轨素材规则对齐 PC（允许视频素材的 clip 位于音频轨，仍禁止音频素材进视频轨）；投影补 `storyboards[]`、`sequence.storyboard_ref/storyboard/linked_groups`、item `linked_group_id/shot_id`；`timelineSummary` 故事板视图补完整字段与落地。
- `editing/TimelineEditor.kt`：
  - 文档级 mutation 与故事板操作：`createStoryboard`、`updateStoryboard`（beats 列表保留已有 id/未知字段）、`addShot`、`updateShot`、`deleteShot`（自动重排 order）、`approveStoryboard`、`bindStoryboard`（要求已批准、revision 合法，bump 序列 revision）；`createStoryboard` 默认生成 id，故事板 revision 独立递增。
  - `deleteTrack` 与同类型 index 重排。
  - 联动组：`linkGroup`、`unlinkGroup`、`createLinkedAudio`（新建音频轨联动副本，视频无音轨拒绝）；`splitItem` 联动同步分割并为右半新建联动组；`trimClip`/`updateItem` 经过 `mirrorLinkedPartner` 镜像起点/源区间/速度/曲线到另一端（含音频控制 normalize、重叠校验、锁定轨拒绝、失败回滚文档、twin 轨波纹）；`moveItemToTrack` 同步移动 twin 起点；`deleteItem` 联动两端一起删除并清组，支持 `ripple_scope=track/all/all_tracks/linked`；`duplicateItem`/`pasteItem` 清除 `linked_group_id`；`trackCompatibilityError`/`ensureRenderableVideoTarget` 按当前轨类型区分音频轨联动片段。
  - 视频/图片跨非首个可见视频轨仍返回 `EDITING_OPERATION_UNSUPPORTED`（提示更新为多视频轨叠层挂账）。
- `editing/EditingWorkbenchService.kt`：新 op `create_storyboard/update_storyboard/add_shot/update_shot/delete_shot/approve_storyboard/bind_storyboard/delete_track/link_group/unlink_group/create_linked_audio`，扩展 `delete` 的 `ripple_scope`（`linked`/`all_tracks` 兼容），`GET /workbench` 下发 `storyboard_catalog`，变更摘要覆盖全部新 op，沿用撤销重做/草稿/AI 锁定。
- `render/CompositionBuilder.kt`：带 `linked_group_id` 的视频片段抑制内嵌原声（避免与联动音频重复）；音频轨允许视频素材音频-only 片段（`setRemoveVideo(true)`，`probe.has_audio=false` 跳过并 warning）。

### 3.2 前端工作台（`frontend/android/views/AndroidEditorView.vue`）

- 新增「分镜」按钮与「分镜故事板」面板：新建 beats/shots 故事板、列表选择/已绑定徽标、基础信息保存、段落列表增删/上移下移/保存（保留 id）、镜头添加/编辑（意图/目标/范围/状态/单个候选素材区间/备注）/删除、校验问题与提示、批准、绑定、落地状态徽标。
- 轨道状态 sheet 新增加「轨道管理」：新建视频/音频/字幕/叠加空轨、删除当前空轨（非空/锁定/最后同类轨禁用）、重排说明。
- 条目操作 sheet 新增「联动组」：显示联动组与另一端、创建联动音频、解除联动；时间线视频/音频条目显示「联动」徽标；删除波纹范围新增「联动」chip 与文案；视频跨轨移动保留挂账限制文案。
- 联动音频片段按当前轨类型判定移动兼容（不误判为视频片段）；`App.vue` 阶段徽标 P19；`android/app/build.gradle.kts` 版本 `0.19.0-p19` / versionCode 20。

## 4. 单元测试、类型检查、契约与构建

- `:app:testDebugUnitTest`：**209/209 通过**（既有 199 + 新增 10：`StoryboardSupportTest` 4、`LinkedGroupEditingTest` 4、`TrackManagementTest` 2），无失败/跳过。
- `npx vue-tsc --noEmit -p tsconfig.android.json` 与 `npm run type-check` 均 exit 0。
- PC Pydantic 校验（`scripts/android/validate_editing_document.py`，main venv）：
  - 真机最终草稿 `drf_ebf545143154`：`ok:true, schema_version:1.7, revision:1, assets:1, sequences:1, tracks:2, items:2, clip_items:2, text_items:0, storyboards:2`（含 2 个手写故事板、批准/绑定引用、联动组/音频轨视频素材片段）。
  - 真机正式文档：`ok:true, schema_version:1.7, tracks:2, items:1, clip_items:1, storyboards:0`。
- 干净构建（`build_android.ps1 -Clean -Python main/backend/.venv/Scripts/python.exe`）通过：
  - `android/dist/StoryForge-Android-Lite-debug.apk`：**57,103,154 bytes / 54.46 MiB**，SHA-256 `db17e9864084b79a39df112723bfa6d149d067fd61af1b786704b97795faa34`，versionName `0.19.0-p19` / versionCode 20，`verify_apk.py ok:true`（arm64-v8a、dex 1、契约资产 4 项、debug 签名）。最终 APK 已安装真机，`dumpsys package` 确认版本，启动后本地服务 ready。

## 5. 真机验收结果（Android 16 / API 36，设备 11ada726）

测试工程 `project_c6a59af52b6b`（验收后已删除）：上传 6s 1280×720 15fps 红色视频（带 440Hz AAC 音频），初始 V1 片段 source 0–6000ms；测试通过页面 CDP 驱动真实 UI 与同源 API。

- **手动故事板（UI）**：新建 beats `sbd_9d580ff3a6e7`（`UI手动分镜`，2 beats，r1）；非法范围（下限 9 > 上限 3）本地拒绝并显示错误；保存基础信息（改名 `UI手动分镜改`、目标 5000ms、范围 [2000,6000]，r2）；编辑段落并添加第 3 段（保留已有 id `bt_9a4b8603efb6`/`bt_6015a924361e`，新 id `bt_0031ed53e453`，r3，目标合计 7500ms 显示超范围提示）；批准（r4，status=approved，approved_by=user，approved_at 存在）；绑定（sequence.storyboard_ref={sbd_9d580ff3a6e7,4}，seq rev2），列表显示「段落 · 已批准 · 已绑定」。
- **镜头故事板（UI）**：新建 shots `sbd_660f45fe1f92`（`UI镜头分镜`）；添加 2 个镜头 `sht_89a443ceae44`/`sht_7fb47ebc4cd0`；编辑镜头 1（意图「改后镜头」、目标 4000ms、范围 [3000,5000]、状态 approved、候选 `ast_970a74f91ad3` 500–3500ms、备注「保留高光」，r4）；删除镜头 2（r5，剩余镜头 order 重排为 1）；将候选出点改 9s 保存被后端拒绝并显示「镜头候选区间超出素材时长：sht_89a443ceae44」，文档保持 r5/out 3500；恢复后保存、批准并绑定（r7，storyboard_ref={sbd_660f45fe1f92,7}），保留偏差 >20% 提示。
- **轨道管理（UI）**：V1 非空时「删除此空轨」禁用；新建音频空轨 `A2`（`trk_be910f33d64f`, index 2）；A2 空轨删除按钮启用并删除成功，同类型 A1 index 由 1 重排为 0，轨道恢复 V1/A1。
- **联动组（UI + API）**：
  - UI 视频片段 `itm_6f39d6592b3d` 点「创建联动音频」生成 A1 联动片段 `itm_0eb0734ca4e8` 与组 `lnk_bf1098bbd858`（同素材、同源区间 0–6000ms、linked_group_id 双向一致，素材音轨类型为 video）；「解除联动」后组 0、linked 计数 0；再次「创建联动音频」生成 `lnk_3cfbdc8e7206`（A2 联动片段 `itm_2995836f3a45`），时间线出现 2 个「联动」徽标；随后 API 整理为最终单联动状态 V1/A1 各 1 片段同属 `lnk_3cfbdc8e7206`。
  - API 联动语义：分割 3000ms → V1/A1 各 2 片段、2 个组（左 `lnk_3cfbdc8e7206`，右新组 `lnk_3a9d23744bb3`），撤销恢复；裁剪源出点 5000 → 两端 source_out=5000、音频时长 5000，撤销；变速 2× → 两端 speed=2、时长 3000，撤销；移动起点 1000 → 两端 start=1000，撤销；联动波纹删除 `ripple_scope=linked` → V1/A1 清空、组 0，撤销；从音频端 `mode=lift` 删除 → 两端与组移除，撤销；复制到末尾的副本 `linked_group_id=null`，撤销；锁定 A1 后裁剪 V1 → 422 `EDITING_LINKED_GROUP_INVALID`「联动组包含锁定轨道」且文档快照不变，解锁恢复。
  - 非法矩阵 24 项全部 422 且文档摘要不变：缺少故事板名、beat order 不连续/范围不相交、非法候选越界、缺失/未批准/越界 revision 绑定、beats 故事板加镜头、删除/编辑不存在镜头或故事板、删除最后视频/音频轨、非空轨、未知轨、非法 ripple_scope、link_group 少项/同项/缺项/已联动、unlink 不存在、create_linked_audio 已联动/缺项/音频轨片段；未批准故事板绑定返回 `EDITING_STORYBOARD_NOT_APPROVED`；草稿故事板撤销恢复。
  - 跨视频轨移动：新建空视频轨成功（200），移动视频片段到该轨返回 422 `EDITING_OPERATION_UNSUPPORTED` 且文档不变，撤销新建轨恢复 V1/A1。
- **导出与音频/画面验收**：
  - 基线导出（创建联动前，API）`rnd_89d8c5629f1d`：succeeded，556,526 B，1280×720 H.264 15fps 90 帧 + AAC 44100Hz 单声道 261 帧，6.033401s，warnings=[]，音频 RMS **-21.129 dB**。
  - 最终 UI 导出（批准/绑定镜头故事板 + 单联动组，点击「导出」→「开始导出 720p」，导出中按钮显示「导出中…/取消导出」）`rnd_9b37bffc0713`：succeeded，556,524 B，1280×720 H.264 15fps 90 帧 + AAC 44100Hz 2 声道 261 帧，6.033401s，warnings=[]，任务 `draft_id=drf_ebf545143154`；单声道下混 RMS **-21.129 dB**，与基线差 **0.000 dB**、样本数均 265,664 → 联动视频内嵌原声已抑制、音频仅由联动音频轨输出一次（非双倍 +6 dB）；输出声道由基线单声道变为双声道，内容/RMS 一致。
  - 原生预览：最终草稿 `READY`（attached=true，duration 6000，build 4ms，attach ready 248ms，首帧 245ms）；`previewSeek(1000/3000/1000)` 结果 `lastSeekResultPtsMs=1000/3000/1000`、position 一致、error=null；采集 1000ms 设备截屏裁剪预览实际区域 (35,690)-(1405,1460)（1370×770）缩放 1280×720 与导出 1000ms 帧对比：**mean_abs=19.333、>30 差异像素 0%**，预览均值 `[221,70,48]`、导出 `[239,49,29]`（差异来自设备显示色彩变换，未做色彩配置/LUT 补偿）。
- **强停重启持久化**：`am force-stop` 后重启，进程 pid 变化、本地端口 34997→44987；草稿 `drf_ebf545143154` 保留（items=2、linked_groups=1、2 个故事板均 approved、storyboard_ref={sbd_660f45fe1f92,7}、undo=23），打开编辑器阶段徽标 P19、原生预览 `READY/duration 6000/error=null`。
- **清理**：测试工程 `project_c6a59af52b6b` 已删除（204），设备仅剩用户项目 `project_ac040235aa4d`（gqq口播）；adb forward 已移除；应用已强停；logcat/crash 已清；`screen_off_timeout=600000`、`svc power stayon false`；未修改 `model_settings.enc`；`main` 未动。探针证据保留在主机忽略目录 `android/dist/p19-probe/`；设备应用私有目录残留 `files/storyforge/p19probe_*` 探针文件（本机删除策略未允许通过 adb shell 删除，不影响项目与设置）。

## 6. 限制与待补测

- **多视频轨叠层合成（挂账）**：未实现；真机探针确认 `CompositionPlayer` 多视频序列预览冻结（默认工厂报错，`MultipleInputVideoGraph.Factory` 首帧后全部 seek/播放不出帧），导出多序列/透明空档正常；视频/图片跨视频轨移动/复制/粘贴/新建视频轨移动仍 422 拒绝；UI 限制文案已更新但 P19 未重新点击视频条目跨轨区确认按钮隐藏（沿用 P15 结构）。预览有解后再立项接续。
- **故事板**：真机仅验证 beats/shots 手动创建/编辑/校验拒绝/批准/绑定/持久化与 PC 校验；shot 落地均为 missing（未在 UI/真机为视频片段绑定 `shot_id`，P19 未提供镜头绑定 UI）；镜头候选 UI 仅支持单个候选区间（保存时以表单单个候选覆盖，PC/后端支持多候选数组但 UI 会折叠）；镜头无可视化重排（仅按添加顺序，删除自动重排已验证）；beats 的 landed/deviation 与 P3 自动产出故事板在真机未复测（P3 兼容性由既有 AgentCoreTest 与文档校验覆盖）；AI/导出锁定期间故事板按钮禁用仅沿用 `canEditNow` 与后端锁定逻辑，真机未触发 AI/导出锁；故事板 UI 撤销/重做未逐键点击（草稿创建撤销经 API 验证）。
- **轨道管理**：UI 仅深测新建音频空轨/删除空轨/非空禁用/重排；新建视频/字幕/叠加轨、删除最后叠加轨、锁定空轨删除禁用由单元测试覆盖，真机未逐项点击；不支持轨道改名（PC update_track 也只更新状态）。
- **联动组**：真机 API 验证分割/裁剪/变速/移动/删除/波纹 linked/复制 strip/锁定拒绝，UI 验证创建/解除/重建/徽标与入口；UI 分割/裁剪按钮对联动片段未逐一点击（走后端同一 op）；粘贴清联动关系未真机（复制已测）；`ripple_scope=all` 联合联动组、联动片段叠加转场/滤镜/变换/自定义包络、多音频轨静音/独奏与联动组合、联动素材无音轨/缺失文件路径未真机逐项验证；PC 校验通过但未做 PC 侧真实渲染参考帧对拍。
- **预览/导出对拍**：仅纯色红测试素材与 1 个时间点；设备截屏未做显示色彩变换补偿，mean_abs 19.333 高于 P15 纯色基线，需后续按色彩配置补偿或 PC 参考帧复核；最终导出 AAC 为 2 声道（基线 1 声道），仅验证单声道下混 RMS/样本数一致，未做声道分离或频谱相关性对拍。
- **其他**：仅 Xiaomi 23117RK66C / Android 16 / 横屏；竖屏/其他机型/Android 14 回归未测；P13 转场 v2 仍跳过。
