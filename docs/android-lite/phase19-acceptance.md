# P19 分镜/多轨高级真机验收清单（已完成，多视频轨叠层挂账）

设备：Xiaomi 23117RK66C（manet），Android 16 / API 36（serial 11ada726）。验收过程未修改 `model_settings.enc`；结束删除测试工程（仅保留用户项目 `project_ac040235aa4d`）；移除 adb forward、强停应用、清空 logcat/crash、恢复屏幕设置；`main` 未动，未 push。  
执行状态：**2026-12-29 已在设备 11ada726 完成 A–D 全部可执行项；多视频轨叠层合成探针见 E 节（冻结挂账）**。

最终验收 APK：`android/dist/StoryForge-Android-Lite-debug.apk`，57,103,154 bytes（54.46 MiB），SHA-256 `db17e9864084b79a39df112723bfa6d149d067fd61af1b786704b97795faa34`，versionName `0.19.0-p19` / versionCode 20（`verify_apk.py ok:true`），已安装真机并确认启动。

## A. 手动故事板

1. 工作台工具栏出现「分镜」按钮；打开「分镜故事板」面板（包含新建故事板/故事板列表/分镜信息/段落或镜头列表）。
2. beats：新建 `UI手动分镜`（`sbd_9d580ff3a6e7`，2 beats，r1）→ 修改基础信息（名称/简述/目标/总范围；非法下限>上限本地拒绝）→ 编辑段落并添加第 3 段（保留已有 beat id 与未知字段、新 beat 生成 `bt_` id，order 连续，超范围警告显示）→ 批准（status=approved、approved_by=user、approved_at、revision+1）→ 绑定（sequence.storyboard_ref 指向该故事板 revision、序列 revision 递增）。（通过，见报告 5 节）
3. shots：新建 `UI镜头分镜`（`sbd_660f45fe1f92`）→ 添加 2 镜头 → 编辑镜头 1（意图/目标/范围/状态/单个候选素材与入出点/备注）→ 非法候选出点超素材时长被 422 拒绝且原文档不变 → 删除镜头 2 后 order 重排为 1 → 批准并绑定成功。（通过）
4. 故事板列表显示模式/状态/已绑定徽标，面板显示校验问题与提示、落地状态（missing 徽标与 actual ms）。（通过）
5. 故事板数据保留未知字段/已有 beat id，并最终草稿/正式文档经 PC Pydantic 校验 `ok:true`。（通过）

## B. 轨道管理

1. 点击轨道标签打开「轨道状态」sheet，含「轨道开关」与「轨道管理」两节；V1 非空时「删除此空轨」禁用。（通过）
2. 「新建音频轨」新增 A2（空），A2 打开 sheet 后「删除此空轨」启用并删除成功；剩余同类型轨道 index 自动重排（A1 1→0），轨道回到 V1/A1。（通过）
3. 删除最后一条视频/音频轨、删除非空轨、删除锁定空轨、删除未知轨由单元测试/API 矩阵覆盖；新建视频/字幕/叠加与最后叠加轨规则由单元测试覆盖（真机未逐项点击，待补测）。（部分真机/部分单测）

## C. 联动组与渲染

1. 视频片段操作 sheet 显示「联动组」与「创建联动音频」；点击后生成音频轨联动副本与 `lnk_` 组，两端 `linked_group_id` 一致、同素材同源区间；时间线出现 2 个「联动」徽标；sheet 显示另一端信息。（通过）
2. 「解除联动」后组与两边 `linked_group_id` 清空；再次点击「创建联动音频」重建新组；API 整理为最终单 V1/A1 单联动组状态。（通过）
3. API 联动语义：split 3000ms 产生两侧新右手与 `lnk_` 新组；trim 5000ms 两端同步；speed 2× 两端同步；move start 1000 两端同步；delete `ripple_scope=linked` 两端与组删除；从音频端 lift 删除两端；duplicate 副本无 `linked_group_id`；以上均撤销恢复；锁定音频轨后从视频端裁剪返回 422 `EDITING_LINKED_GROUP_INVALID` 且文档不变，解锁恢复。（通过）
4. 非法 API 矩阵 24 项全部 422 且文档摘要不变；未批准故事板绑定返回 `EDITING_STORYBOARD_NOT_APPROVED`；新增视频轨后移动视频片段到非首可见视频轨返回 422 `EDITING_OPERATION_UNSUPPORTED` 且文档不变，撤销新建轨恢复。（通过）
5. 导出基线 `rnd_89d8c5629f1d` 556,526 B / H.264 720p 15fps 90 帧 6.033s + AAC 44.1k 1ch，RMS -21.129 dB；最终 UI 导出 `rnd_9b37bffc0713` 556,524 B / H.264 720p 15fps 90 帧 6.033s + AAC 44.1k 2ch，warnings=[]，单声道下混 RMS -21.129 dB（差 0.000 dB，样本数相同），确认未双倍输出。（通过）
6. 原生预览 READY（attach ready 248ms/首帧 245ms），seek 1000/3000/1000 的 `lastSeekResultPtsMs` 与 position 一致、error=null；1000ms 截屏裁剪预览区与导出帧对比 mean_abs 19.333、>30 差异像素 0%（未做设备显示色彩变换补偿）。（通过）

## D. 恢复、构建与清理

1. 强停重启（`am force-stop`）后端口 34997→44987，草稿 `drf_ebf545143154` 保留（items=2、linked_groups=1、2 个故事板 approved、storyboard_ref、undo=23），编辑器阶段徽标 P19、预览 READY/duration 6000/error=null。（通过）
2. 全量单测 209/209、两套 vue-tsc exit 0、PC Pydantic 校验最终草稿/正式文档 `ok:true`、干净构建 APK 与 `verify_apk.py ok:true`、真机版本号确认 0.19.0-p19/20。（通过）
3. 清理：测试工程删除（仅剩用户项目 `project_ac040235aa4d`）；adb forward 移除；应用强停；logcat/crash 清空；屏幕设置恢复；`main` 未动、未 push。（通过；设备应用私有目录残留 p19probe_* 探针文件，见 E 节）

## E. 多视频轨叠层合成探针（挂账，未进入生产实现）

1. 默认 `CompositionPlayer` 多视频序列首帧报 `SingleInputVideoGraph.registerInput` 异常（`ERROR_CODE_FAILED_RUNTIME_CHECK`）。（冻结前置失败）
2. 使用 `MultipleInputVideoGraph.Factory()` 后三种结构（v1_first/v2_first/v2_transparent）都能 READY/首帧（ready 711–800ms、首帧 696–796ms），但之后 total_frames=1、PTS 固定 0；6 个 seek 全部超时；7s 播放位置推进 4470–4516ms 但帧数 0、stall_samples=65（v1_first 位置 0/帧 0）；3 次 seek+play 循环 seek_ok=false/play_frames=0。（确认预览冻结，挂账）
3. 导出侧仅记录事实：v2_transparent 经 Transformer 导出 416,329 B、1280×720 H.264 30fps 120 帧 6.000s；抽帧红/蓝/蓝/绿/黄/黄符合透明占位与层级预期。（导出可用但预览阻塞，暂不接）
4. 探针临时源码/素材/清单入口已删除；主机证据位于忽略目录 `android/dist/p19-probe/`；设备私有目录残留 p19probe_* 结果文件（未影响项目和设置）。

## F. 未验证/待补测

- 多视频轨叠层合成：预览解冻结前不接；依赖入口保持 422/前端限制；UI 视频跨轨区按钮隐藏未在 P19 重新点击确认。
- 故事板：镜头片段 `shot_id` 绑定与 landed/deviation 真机路径、多候选镜头 UI（当前单候选表单）、镜头重排 UI、P3 产出故事板真机复测、AI/导出锁定下故事板按钮、故事板 UI 撤销/重做逐键验证、beats/shots 故事板在 PC 渲染参考对拍均待补测。
- 轨道管理：新建视频/字幕/叠加轨与删除最后叠加轨/锁定空轨的 UI 点击；无轨道改名（PC 同）。
- 联动组：UI 分割/裁剪按钮对联动片段的逐一点击、粘贴清联动、`ripple_scope=all` 联动、联动与转场/滤镜/变换/包络/多音频轨静音独奏组合、无音轨/缺失素材错误路径、PC 参考渲染对拍待补测。
- 预览/导出：仅纯色红 1 个时间点，设备色彩变换未补偿；导出声道 1ch→2ch 只核对单声道下混 RMS/样本数，未做声道分离/频谱相关对拍；仅 Xiaomi 23117RK66C / Android 16 横屏，竖屏/其他机型/Android 14 未测。
