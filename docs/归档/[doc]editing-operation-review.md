# StoryForge 剪辑阶段操作能力评审

> **归档说明**：本文是历史设计评审，命名的操作/模块可能与当前代码不同。当前 Agent 实现见 [../director-editor-agent.md](../director-editor-agent.md)。

> 版本：v1.0 · 2026-12-02
> 范围：剪辑工作台暴露给导演 Agent、剪辑 Agent 与人类用户的操作能力语义、归属与粒度。
> 不在范围：HTTP 路由、前后端框架、编码器选型、渲染实现、数据库表结构。
> 输入：现有 7 域初步清单 + 已实现的素材分析 / 切块 / 向量检索能力。
> 结论：第四部分给出 P0 最小工具集，建议作为下一阶段 Agent 工具定义与前端操作 API 的共同基线。

---

## 0. 结论摘要

先给结论，后面逐条展开。

1. **现有清单缺少“创建”动作。** 有 move / set_timing / split / remove，却没有 `add_item`。Agent 无法从零搭建时间线，所有现有操作都建立在“片段已经存在”这个未定义的前提上。这是最优先要补的洞。
2. **`set_item_timing` 混淆了三套坐标。** 素材内时间（source in/out）、时间线位置（timeline start）、帧号，是三个独立维度。一个操作同时改三者，Agent 无法表达“只移动不修剪”或“只修剪不移动”，出错后也无法判断错在哪一维。应拆为 `place_item` + `trim_item`。
3. **`remove_item(ripple=true)` 的 ripple 语义不够。** ripple 影响哪些轨道、是否带动 linked 音频、锁定轨道怎么办、标记 / 字幕 / 关键帧是否随动，都没有定义。Agent 无法预测副作用，人类也无法从 UI 解释结果。ripple 必须是枚举 + 作用域，不是布尔值。
4. **转写的对象错了。** `transcribe_clip` 绑定时间线片段，但转写属于素材，且分析引擎已经产出 VAD 句段。时间线片段被修剪、分割后，转写时间轴会失去对应关系。应改为 `transcribe_asset`，字幕再引用 transcript 的句段。
5. **效果域缺少“效果实例”身份。** `apply_effect`、`set_keyframe`、`set_param_track` 三者各自操作，没有稳定的 `effect_id`。Agent 无法把关键帧写回某个具体效果。应合并为 `add_effect`（返回 `effect_id`）+ `set_effect_param`（标量或关键帧数组）。
6. **没有 revision / 乐观并发契约。** 用户手动改完后，Agent 仍基于旧时间线继续写，会静默覆盖人类工作。每个写操作必须接受 `expected_revision`，冲突时返回可读 diff，而不是 last-write-wins。
7. **没有原子计划与事务。** 一个故事板镜头往往需要“检索 → 选区间 → 插入 → 修剪 → 加转场”五步。中途失败会留下半成品时间线。需要 `apply_edit_plan` 或等价的原子复合能力。
8. **故事板没有进入工具面。** 导演 Agent 生成故事板，剪辑 Agent 接收故事板，但清单里没有读、校验、更新故事板的操作，也没有“时间线片段属于哪个镜头”的溯源字段。导演 → 剪辑的交接没有契约。
9. **`analyze_clip` 与已实现的分析引擎重复。** 场景检测、帧、声音事件、台词都已在入库阶段完成。剪辑阶段应读取既有结果，而不是再跑一套分析。
10. **`preview_timeline` 名字有歧义。** 它到底返回渲染视频，还是返回结构检查结果？应拆为 `render_preview`（异步产物）和 `validate_timeline`（结构校验）。

贯穿全文的三条设计原则：

- **三层状态分离**：项目数据（时间线、故事板、版本）／会话机制（session、checkpoint、transaction）／视图状态（缩放、选中、播放头）必须分开。第三层永远不进入共享 API 和项目文档，否则 Agent 的编辑会污染人类的视图，checkpoint 也会变得不可解释。
- **时间基准显式化**：每个时间参数都要能回答“这是素材内时间还是时间线时间、是毫秒还是帧”。返回值同时给毫秒和帧号。
- **Agent 读接口有界**：不返回整份 `analysis_detail.json`，不返回整条时间线的完整 JSON。必须支持摘要视图、时间窗口、字段选择、分页。Agent 的上下文预算是工具设计约束，不是实现细节。

---

## 第一部分：从剪辑师工作流推导操作清单

### 1.1 总览

一个真实剪辑项目不是“先剪再配字幕”这样线性。素材整理、粗剪、精剪、音频、字幕、审阅会反复交叉。但按主导任务划分，仍然可以分成六个阶段，外加两条贯穿线：

```text
素材整理与粗筛 → 粗剪 → 精剪 → 音频处理 → 字幕与包装 → 审阅与导出
        ↑______________________ 贯穿线：检索 / 判断 / 版本 / 回退 ______________________↑
```

两条贯穿线是技术视角最容易漏掉的：

- **检索与判断线**：剪辑师每一个“用哪条素材”的决定，背后都是检索、比较、判断。不是“浏览素材”一个动作。
- **版本与回退线**：剪辑师一直在做“另存一版”“对比上一版”“退回刚才那版”。这不是高级功能，是日常动作。

### 1.2 阶段一：素材整理与粗筛

剪辑师拿到素材后的第一件事不是上时间线，而是“过片”和“打点”。

| 剪辑师实际动作 | 他在解决什么 | 对应能力（建议名） |
| --- | --- | --- |
| 2x / 4x 快放通看，停下回看，逐帧步进找动作峰值和表情 | 在脑内建立素材地图，知道哪条有什么 | `list_assets`、`get_asset`、`get_asset_segments`、`get_frame_image` |
| 边看边按 I / O 打入出点，只保留可用区间 | 把长素材缩成“可用的几秒”，后面铺片不用反复找 | `mark_asset_range` |
| 给整条素材打旗标（Pick / Reject）、星级、颜色标签 | 快速筛掉废条，标出首选条 | `rate_asset`、`tag_asset` |
| 写场记：第几条最好、谁说错、哪句可用、哪段有杂音 | 把脑内判断变成可检索的文字，隔天还能用 | `add_asset_note` |
| 按叙事段落建选择集 / 素材夹（Selects / Bins） | 把“可用镜头”按开场、冲突、结尾归类 | `create_collection`、`add_to_collection` |
| 检查技术参数：分辨率、帧率、VFR、旋转、HDR、声道、采样率、是否双系统录音 | 避免上时间线后才发现不能剪、不同步、竖屏方向错 | `probe_asset` |
| 多机位 / 双系统音频同步 | 让画面和独立录音对齐 | `sync_audio` |
| 同一动作找替条（alt takes），并排比较 | 选表演最好、焦点最准、穿帮最少的一条 | `find_alternate_takes`、`compare_assets` |
| 按台词关键词找“说了某句话”的镜头 | 快速定位对白素材 | `search_transcript`、`search_assets` |
| 对照剧本 / 故事板检查覆盖：每个镜头意图有没有素材、时长够不够 | 在开剪前发现“这个镜头没有可用素材” | `check_coverage`、`evaluate_shot_fit`、`map_shot_to_candidates` |

这一阶段最容易被技术清单漏掉的三个动作：

- **打点不是“设置素材入出点”这么简单**：它是对素材的取舍决定，需要被持久化、可撤销、可被 Agent 引用。
- **场记 / 备注是检索入口**：剪辑师靠它回忆“那条有问题的镜头在哪”，不是靠文件名。
- **覆盖检查发生在开剪前**：如果等剪到一半才发现缺镜头，返工成本极高。导演 Agent 必须能在故事板阶段就做这个判断。

### 1.3 阶段二：粗剪

粗剪的目标是“把故事立起来”，不追求画面精致。

| 剪辑师实际动作 | 他在解决什么 | 对应能力（建议名） |
| --- | --- | --- |
| 按故事板顺序把 A-roll 铺到时间线 | 先让每段内容有位置 | `add_item`（三点编辑）、`create_sequence`、`add_track` |
| 三点编辑：源素材入点 / 出点 + 时间线插入点 | 精确控制“用素材的哪一段、放在哪里” | `add_item` 的 `source_in/out + timeline_start` |
| 插入（Insert）还是覆盖（Overwrite） | 插入会推开后面内容，覆盖会吃掉下面内容 | `add_item(mode=insert/overwrite)` |
| 拖拽修剪头尾，刻意留 handle | 给后面精剪、转场留余量 | `trim_item`、`get_asset_segments` 返回可用 handle |
| 波纹删除废条、闭合空隙 | 让节奏紧凑，不留下黑场 | `delete_item(mode=ripple)`、`ripple_delete_range`、`close_gap` |
| 调整镜头顺序 | 改叙事顺序，试不同讲法 | `place_item`、`move_range` |
| 上 B-roll 覆盖在 A-roll 上 | 用画面覆盖采访 / 旁白，避免长时间大头 | `add_item` 到上层视频轨、`set_opacity` |
| 临时加叠化看节奏 | 判断两个镜头能不能顺 | `add_transition` |
| 按音乐节拍切 | 让剪辑点落在鼓点 / 重音上 | `detect_beats`、`add_marker`、`split_item` |
| 做 J-cut / L-cut：声音先进或画面先出 | 让转场自然，避免声画同时硬切 | `unlink_items`、`set_av_offset`、`place_item` |
| 在时间线加标记：段落、待办、审阅点 | 给未来的自己 / 合作者留路标 | `add_marker` |
| 复制一段做备选版本 | 试两种剪法，不破坏主版本 | `duplicate_item`、`duplicate_sequence` |
| 锁定已定稿的轨道，静音 / 独奏其他轨试听 | 防止误改，专注听某一条 | `set_track_state` |

粗剪阶段的核心不是“移动片段”，而是**决定每个镜头用素材的哪一段、放在哪、以及删除后后面怎么动**。现有清单里的 `move_item` / `set_item_timing` / `remove_item` 正好对应这三件事，但粒度都不对。

### 1.4 阶段三：精剪

精剪是“让每个切点都成立”。

| 剪辑师实际动作 | 他在解决什么 | 对应能力（建议名） |
| --- | --- | --- |
| 逐帧修剪，找动作匹配点（match cut） | 让两个镜头的动作 / 视线 / 构图接得上 | `trim_item`（帧级）、`read_timeline` 返回帧号 |
| 滚动编辑（roll）：移动两个相邻片段的共同切点 | 一段长一点、另一段短一点，总时长不变 | `roll_edit` |
| 滑移编辑（slip）：片段位置不动，只换素材窗口 | 位置对了但内容早了 / 晚了 | `slip_item` |
| 滑动编辑（slide）：片段在时间线上前后挪，前后切点跟着动 | 这段位置不对，但前后内容要接上 | `slide_item` |
| 删口头语、呼吸、重复句 | 让表达干净，不拖节奏 | `detect_silence`、`remove_silence`、`cut_by_transcript` |
| 变速、变速斜坡、定格、倒放 | 强调动作、制造节奏、补时长 | `set_speed`、`freeze_frame` |
| 换条（replace clip）：保持时间线位置，换另一条素材 | 表演 / 画面更好，但结构不变 | `replace_item_source` |
| 重构构图：裁切、缩放、旋转、位置 | 竖屏重构、修正构图、做画中画 | `set_transform` |
| 一级调色：曝光、白平衡、对比、饱和度；套 LUT | 统一不同素材的观感 | `color_correct`、`apply_lut` |
| 二级调色 / 遮罩 / 抠像 | 局部强调、换背景、做视觉风格 | `add_mask`、`add_key` |
| 加标题、下三分之一、片尾字幕 | 交代信息、署名、包装 | `add_title` |
| 反复看片，边看边记“这里要改” | 发现节奏、逻辑、连续性问题 | `add_comment`、`add_marker` |
| 连续性检查：跳轴、跳切、视线匹配、30 度原则 | 让观众不晕、不看出穿帮 | `validate_timeline`、`read_timeline`、`get_frame_image` |
| A/B 对比两个版本 | 判断哪种剪法更好 | `duplicate_sequence`、`compare_versions` |
| Match frame：从时间线片段反查源素材和周围内容 | 想多用一点前后素材，或确认用的是哪条 | `get_item_source` |
| 把一个片段的调色 / 变换 / 效果复制到多个片段 | 统一观感，不重复调 | `copy_item_attributes` |

精剪阶段最容易被漏掉的是 **slip / slide / roll**。它们不是“高级技巧”，而是每天都在用的三种修剪方式。只提供 `trim_item` 会让 Agent 用“删了重加”来模拟，产生不必要的 ID 变化和转场丢失。

### 1.5 阶段四：音频处理

| 剪辑师实际动作 | 他在解决什么 | 对应能力（建议名） |
| --- | --- | --- |
| 统一各段对白电平，单独调某句的增益 | 不让观众频繁调音量 | `analyze_loudness`、`set_gain` |
| 加淡入淡出、切点交叉淡化 | 避免爆音、突兀 | `add_fade`、`add_audio_crossfade` |
| 对白降噪、去混响、去齿音 | 让对白干净 | `denoise`、`dereverb`、`deess` |
| 音乐自动闪避（ducking）：对白出现时音乐压低 | 保证台词清楚 | `duck_under` |
| 删停顿、呼吸声，做 jump cut | 加快节奏，去掉空白 | `detect_silence`、`remove_silence` |
| 按音乐节拍对齐剪辑点 | 让画面和音乐同呼吸 | `detect_beats` |
| 加音乐、音效、环境声 | 建立情绪和空间感 | `add_audio_asset` |
| 混音：EQ、压缩、声像、总线 | 让各元素不打架 | `set_eq`、`set_compressor`、`set_pan` |
| 响度合规：网络 -14 LUFS、广播 -23 LUFS、播客 -16 LUFS | 平台不压音量、不爆音 | `normalize_loudness`、`limit_peaks` |
| 检查削波、真峰值 | 避免失真 | `analyze_loudness`、`qc_report` |
| 音画同步检查 | 避免口型对不上 | `qc_report`、`set_av_offset` |
| 保留 room tone / 环境底噪 | 删停顿后不出现“死寂” | `add_audio_asset`、`set_gain` |

音频域的关键判断：**“检测”与“编辑”必须分开**。`detect_pauses` 是只读分析，`remove_pauses` 是写操作，且后者是复合操作（切分 + 删除 + 合拢 + 留边 + 交叉淡化）。现有清单把两者并列，但没有区分“分析结果可审阅”和“编辑计划可回滚”。

### 1.6 阶段五：字幕与包装

| 剪辑师实际动作 | 他在解决什么 | 对应能力（建议名） |
| --- | --- | --- |
| 转写，校对专有名词、同音字 | 字幕文本正确 | `transcribe_asset`、`edit_transcript` |
| 断句、控制行长、阅读速度（CPS）、最小 / 最大停留 | 观众来得及读、不跳 | `generate_subtitles` |
| 字幕样式：字体、描边、位置、安全区 | 不同平台不被裁切、不挡脸 | `set_subtitle_style` |
| 双语字幕、说话人标识 | 信息完整、可读 | `add_subtitle_track`、`set_speaker_labels` |
| 动态字幕 / 关键词强调 | 短视频节奏和视觉重点 | `set_subtitle_animation` |
| 片头、片尾、下三分之一字幕 | 交代人物、地点、署名 | `add_title` |
| Logo、水印、边框、暗角、进度条 | 品牌包装、平台适配 | `add_overlay` |
| 字幕与画面逐条对齐、微调时间 | 口型、动作、字幕三者同步 | `retime_subtitles`、`update_subtitle` |
| 导出 SRT / VTT / ASS，或烧录进成片 | 交付平台 / 审阅 | `export_subtitles`、`submit_export(burn_subtitles)` |

字幕域有一个容易忽略的前提：**转写时间基准不是词级**。当前分析引擎的 ASR 只到 VAD 句段，带 200ms 留边。字幕工具必须显式说明这一点，否则 Agent 会以为可以按词级时间切。

### 1.7 阶段六：审阅与导出

| 剪辑师实际动作 | 他在解决什么 | 对应能力（建议名） |
| --- | --- | --- |
| 生成低码率审阅版 | 让导演 / 客户快速看，不用传大文件 | `render_preview` |
| 在时间码上写评论、@人、画圈 | 精确指出“这里有问题” | `add_comment`、`add_annotation` |
| 逐条处理、回复、解决评论 | 不漏反馈 | `list_comments`、`reply_comment`、`resolve_comment` |
| 对比版本、批准 / 打回 | 决定哪一版进入下一阶段 | `compare_versions`、`approve_version`、`reject_version` |
| 设置导出：分辨率、帧率、编码、码率、色彩空间、音频 | 适配平台、控制文件大小 | `list_export_presets`、`submit_export` |
| 导出整片 / 片段 / 静帧 / 字幕 / EDL / XML | 交付成片、封面、字幕、给其他软件 | `submit_export(range)`、`export_stills`、`export_subtitles`、`export_sequence` |
| 渲染队列、检查成片 | 确认没有渲染错误 | `track_export`、`list_exports`、`cancel_export` |
| QC：黑场、冻帧、音画同步、响度、字幕溢出、安全区 | 避免交付事故 | `qc_report`、`validate_timeline` |
| 归档、重链接素材 | 项目迁移后还能打开 | `relink_asset` |

导出域最重要的语义不是“编码参数”，而是**导出必须基于一个不可变快照**。如果渲染过程中时间线继续被 Agent 或人修改，导出的到底是哪一版？`submit_export` 必须接受 `snapshot_revision`，并在结果中报告实际导出的 revision。

### 1.8 两条贯穿线

**检索与判断线**（每个阶段都在发生）：

- `search_assets`：按语义找场景 / 瞬间 / 台词 / 帧 / 声音事件。
- `get_asset_segments`：拿到场景边界、可用区间、handle、质量警告。
- `evaluate_shot_fit`：判断某段素材能否满足某镜头的时长和内容要求。
- `compare_assets`：多条候选并排比较。
- `find_alternate_takes` / `find_similar_shots`：找替条、找补镜。
- `check_coverage`：故事板每个镜头是否有素材。
- `get_item_source`：从时间线反查素材和上下文。

**版本与回退线**：

- `create_version` / `compare_versions` / `restore_version`：人类可读的命名版本。
- `checkpoint` / `restore_checkpoint`：Agent 的内部安全点。
- `get_change_feed`：感知人类或其他 Agent 改了什么。
- `get_timeline_diff`：两个 revision 的结构差异。
- `apply_edit_plan`：多步原子执行，失败整体回滚。

---

## 第二部分：按角色划分操作归属

### 2.1 阅读约定

- 时间统一为整数毫秒，半开区间 `[start, end)`；帧号由序列 `fps` 换算，写操作默认吸附到帧网格。
- `asset` 等同于现有的 `media_id`；`seq` = sequence_id；`trk` = track_id；`it` = item_id；`rev` = expected_revision。
- **◆** 表示现有清单已有条目（部分建议改名）。
- 归属：**导** = 导演 Agent 专用；**剪** = 剪辑 Agent 专用；**共** = 人机共享；**UI** = 仅用户界面。
- 优先级：**P0** = 没有它就无法完成“故事板 → 剪辑 → 预览”的最小闭环；**P1** = 一个可信的剪辑工作台必需；**P2** = 专业增强。
- “返回结构”只列对调用方有决策价值的部分，不列完整字段。

### 2.2 能力总表（按功能域）

#### A. 项目、序列、会话与并发

| 操作名 | 输入参数 | 返回结构 | 解决的问题 | 归属 | 优先级 |
| --- | --- | --- | --- | --- | --- |
| `get_project_context` | project_id | 项目状态、素材摘要、序列列表、故事板指针、项目 revision | Agent 启动时一次拿到工作上下文，避免多次盲查 | 共 | P0 |
| `create_sequence` | project_id, fps, resolution, sample_rate | seq, revision | 从素材建立可编辑时间线，并固定时间基准 | 共 | P0 |
| `list_sequences` | project_id | 序列摘要列表 | 多版本 / 多平台序列枚举 | 共 | P1 |
| `set_sequence_settings` | seq, fps, resolution, color_space, sample_rate, rev | 新 revision、受影响项 | 改变时间基准和导出兼容性 | 共 | P1 |
| `duplicate_sequence` | seq, name | 新 seq、revision | 基于当前版本做备选，不破坏主版本 | 共 | P1 |
| `create_version` | seq, name, description | version_id、snapshot_revision | 人类可读的命名版本，供审阅和回退 | 共 | P1 |
| `list_versions` | seq | 版本列表 | 找到可回退 / 可对比的版本 | 共 | P1 |
| `compare_versions` | version_a, version_b | 结构差异、时长差、镜头差异 | 判断两版剪法差异 | 共 | P1 |
| `restore_version` | version_id, rev | 新 revision | 回到某个命名版本 | 共 | P1 |
| `set_sequence_lock` | seq, locked, rev | revision | 审阅 / 导出期间禁止 Agent 写入 | 共 | P1 |
| `begin_session` ◆ | project_id, purpose | session_id | 把一次 Agent 工作产生的变更归组，便于审阅 | 剪 | P1 |
| `checkpoint` ◆ | session_id, name, scope | checkpoint_id、revision | 高风险批量编辑前保存可恢复点 | 剪 | P0 |
| `restore_checkpoint` | checkpoint_id, rev | 新 revision、恢复摘要 | 回滚到安全点，替代 Agent 的 undo | 剪 | P0 |
| `list_checkpoints` | session_id / seq | checkpoint 列表 | 选择回滚点 | 剪 | P1 |
| `get_change_feed` ◆ | seq, since_revision / since_checkpoint | 变更列表（actor、op、item、旧值、新值） | 感知人类或其他 Agent 改了什么 | 共 | P0 |
| `get_timeline_diff` | seq, from_revision, to_revision | 结构 diff | 在重试或审阅前理解基线变化 | 共 | P0 |
| `apply_edit_plan` | seq, steps[], rev, dry_run, idempotency_key | 新 revision、created / modified / removed、warnings | 多步原子执行，失败整体回滚 | 剪 | P0 |
| `list_capabilities` | 域 / 目标类型 | 可用效果、转场、预设、参数 schema | Agent 发现“有哪些工具和参数可用” | 共 | P0 |

#### B. 素材检索与判断

| 操作名 | 输入参数 | 返回结构 | 解决的问题 | 归属 | 优先级 |
| --- | --- | --- | --- | --- | --- |
| `list_assets` ◆ | project_id, filters, sort, cursor, limit | 素材摘要分页 | 结构化筛选排序：时长、分辨率、日期、标签、评分、是否已用 | 共 | P0 |
| `search_assets` | project_id, query, kinds[], time_range, filters, top_k | 命中块：asset、span、scene_id、score、why、detail_ref | 按语义找场景 / 瞬间 / 台词 / 帧 / 声音事件 | 共（导主用） | P0 |
| `get_asset` ◆ | asset_id, include[] | 技术参数、语义摘要、场景列表、detail_ref | 一次拿到素材全貌，但有界，不返回整份 detail | 共 | P0 |
| `probe_asset` | asset_id | fps、VFR、分辨率、旋转、HDR、声道、采样率、响度 | 上时间线前确认技术兼容性 | 共 | P0 |
| `get_asset_segments` | asset_id, include_handles | 场景 / 镜头边界、可用区间、handle、质量警告 | 知道“这条素材能用哪几段、每段多长” | 共（导主用） | P0 |
| `get_transcript` | asset_id / transcript_id, time_range | 句段、文本、VAD span、asr_span、时间基准 | 读取台词证据，明确不是词级时间 | 共 | P0 |
| `search_transcript` | project_id, query, filters | utterance_id、asset、span、文本 | 按台词关键词定位素材 | 共 | P1 |
| `compare_assets` | asset_ids[], criteria[] | 并排指标：时长、画质、语义匹配、音频质量 | 多条候选 / 替条对比 | 导 | P1 |
| `mark_asset_range` | asset_id, in_ms, out_ms, label | range_id | 记录选用区间 / 入出点，供后续铺片 | 共 | P1 |
| `rate_asset` | asset_id, rating, flag | 更新后的素材摘要 | 过片时快速取舍 | 共 | P1 |
| `tag_asset` | asset_id, tags[], mode | 更新后的标签 | 按主题 / 人物 / 场景组织素材 | 共 | P1 |
| `add_asset_note` | asset_id, time_ms, text | note_id | 场记：谁、在哪、哪条最好、哪段有问题 | 共 | P1 |
| `create_collection` | project_id, name, filter / asset_ids | collection_id | 建选择集 / 素材夹 | 共 | P2 |
| `add_to_collection` | collection_id, asset_ids / range_ids | 更新后的集合 | 按叙事段落组织可用镜头 | 共 | P2 |
| `check_coverage` | storyboard_id / seq | 每镜头：需求时长、可用候选、是否可行、原因 | 开剪前发现缺镜头、时长不够 | 导 | P0 |
| `evaluate_shot_fit` | shot_id, asset_id, span | fits、surplus_ms、deficit_ms、可选方案 | 判断某段素材能否满足某镜头的时长 / 内容要求 | 导 | P0 |
| `find_alternate_takes` | asset_id / shot_id | 候选条列表、差异摘要 | 同一动作找表演更好的替条 | 导 | P2 |
| `find_similar_shots` | asset_id, span, top_k | 相似镜头列表、相似原因 | 补镜、匹配剪辑、找同场景素材 | 导 | P2 |
| `sync_audio` | video_asset, audio_asset, offset_hint | 对齐后的 offset、置信度 | 双系统录音 / 多机位同步 | 共 | P2 |
| `ensure_asset_analysis` | asset_id, force | run_id、状态 | 对未分析素材触发既有分析流水线 | 共 | P1 |
| `get_frame_image` | asset_id, time_ms / frame, size | 图像引用 | 多模态 Agent 或人类确认构图、焦点、穿帮 | 共 | P2 |
| `get_item_source` | item_id | asset、source time、前后 context、场景信息 | Match frame：从时间线反查源素材 | 共 | P1 |
| `find_items_by_asset` | asset_id | 使用该素材的 item 列表 | 换素材前评估影响面 | 共 | P2 |
| `relink_asset` | asset_id, new_source | 更新后的素材、受影响 item | 素材移动 / 改名后恢复在线 | 共 | P2 |

> `◆analyze_clip` 建议移除：场景检测、帧、声音事件、台词已在入库阶段完成。保留 `ensure_asset_analysis` 触发分析，`get_asset_segments` 读取结果即可。

#### C. 故事板

| 操作名 | 输入参数 | 返回结构 | 解决的问题 | 归属 | 优先级 |
| --- | --- | --- | --- | --- | --- |
| `read_storyboard` | project_id / storyboard_id, view | 镜头顺序、意图、时长目标、约束、候选、revision | 剪辑 Agent 接收导演意图的入口 | 导（剪只读） | P0 |
| `create_storyboard` | project_id, brief, constraints | storyboard_id、draft shots | 从用户意图生成故事板 | 导 | P0 |
| `update_storyboard` | storyboard_id, meta, rev | 新 revision | 调整整体风格、平台、时长预算 | 导 | P0 |
| `update_shot` | storyboard_id, shot_id, intent, duration_target, must_include, must_avoid, rev | 新 revision | 调整单个镜头的意图和约束 | 导 | P0 |
| `validate_storyboard` | storyboard_id, policy | 结构 / 逻辑 / 时长 / 约束问题列表 | 在开剪前发现故事板自身矛盾 | 导 | P0 |
| `map_shot_to_candidates` | shot_id, top_k, filters | 候选 asset + span + 匹配理由 + 时长适配 | 把镜头意图映射到具体素材区间 | 导 | P0 |
| `approve_storyboard` | storyboard_id, rev, approver | 锁定基线、revision | 人类确认后成为剪辑基线 | 共 | P1 |
| `get_storyboard_diff` | storyboard_id, from_rev, to_rev | 镜头级差异 | 解释“为什么重剪” | 导 / 剪 | P2 |
| `reconcile_timeline` | storyboard_id, seq | 每镜头：已落地 / 偏离 / 缺失 / 多余 | 时间线是否忠实执行故事板 | 共 | P1 |
| `link_item_to_shot` | item_id, shot_id, rationale | 更新后的 item | 给时间线片段标注所属镜头（provenance） | 剪 | P1 |

#### D. 时间线结构

| 操作名 | 输入参数 | 返回结构 | 解决的问题 | 归属 | 优先级 |
| --- | --- | --- | --- | --- | --- |
| `read_timeline` ◆ | seq, view=summary/items/range, window, fields, cursor | 序列元信息、轨道、item、gap、linked group、marker、revision | Agent 读取时间线；有界，不整份倾倒 | 共 | P0 |
| `get_timeline_stats` | seq | 总时长、各轨时长、间隙、重叠、镜头数 | 快速判断结构健康度 | 共 | P1 |
| `add_track` | seq, type=video/audio/subtitle/overlay, index, name | track_id | 新建轨道 | 共 | P0 |
| `remove_track` | track_id, rev, force | 删除结果、受影响 item | 删除空轨 / 合并轨 | 共 | P1 |
| `reorder_track` | track_id, new_index, rev | 新轨道顺序 | 调整图层遮挡顺序 | 共 | P2 |
| `set_track_state` | track_id, locked / muted / solo / hidden, rev | 更新后的轨道 | 防误改、试听、审阅 | 共 | P0 |
| `add_item` | seq, track_id, asset_id, src_in, src_out, timeline_start, mode=insert/overwrite, shot_id, rev | item_id、受影响 item、revision | 三点编辑：从素材区间创建时间线片段 | 共 | P0 |
| `place_item` ◆ | item_id, track_id, timeline_start, mode, rev | 受影响 item、revision | 只移动位置，不改素材窗口 | 共 | P0 |
| `trim_item` | item_id, edge=in/out, new_src_ms, ripple, ripple_scope, rev | 新时长、受影响 item、revision | 只改素材窗口，头 / 尾修剪 | 共 | P0 |
| `split_item` ◆ | item_id, at_ms, basis=timeline/source, linked, rev | left_item_id、right_item_id、revision | 在指定点切成两段 | 共 | P0 |
| `delete_item` ◆ | item_id, mode=lift/ripple, ripple_scope, rev | removed 快照、受影响 item、新时长 | 删除片段；lift 留空 / ripple 合拢 | 共 | P0 |
| `ripple_delete_range` | seq, ranges[], track_ids[], scope, rev | 受影响 item、新时长 | 按时间范围跨轨删除（删停顿 / 去废段） | 共 | P0 |
| `close_gap` | track_id, gap_start, rev | 平移的 item、revision | 只闭合指定空隙 | 共 | P1 |
| `slip_item` | item_id, delta_ms, rev | 新 source in/out、revision | 位置不动，换素材窗口 | 共 | P1 |
| `slide_item` | item_id, delta_ms, rev | 受影响前后 item、revision | 片段前后挪，前后切点联动 | 共 | P1 |
| `roll_edit` | left_item_id, right_item_id, delta_ms, rev | 两段新时长、revision | 移动共同切点，总时长不变 | 共 | P2 |
| `duplicate_item` | item_id, times, offset_ms | 新 item 列表 | 复制片段 / 段落做备选 | 共 | P1 |
| `link_items` | item_ids[], link_type=av/multicam | linked_group_id | A/V 联动，决定 ripple 是否带动音频 | 共 | P0 |
| `unlink_items` | linked_group_id / item_ids | 解除后的 item | 做 J/L cut、单独处理音频 | 共 | P0 |
| `set_av_offset` | item_id, offset_ms, rev | 更新后的 linked group | 音频相对画面提前 / 延后（J/L cut） | 共 | P1 |
| `replace_item_source` | item_id, asset_id, src_in, src_out, fit=keep_duration/use_source/trim_shortest, rev | 更新后的 item | 换条 / 换素材，保持结构 | 共 | P1 |
| `nest_sequence` | seq, item_ids[], name | 新 nested seq、item | 段落嵌套，简化长时间线 | 共 | P2 |
| `unnest_sequence` | item_id | 展开后的 item 列表 | 展开嵌套做细剪 | 共 | P2 |
| `group_items` | item_ids[] | group_id | 逻辑分组，整体移动 / 启用 | 共 | P2 |
| `ungroup_items` | group_id | 解除后的 item | 拆组细调 | 共 | P2 |
| `set_item_enabled` | item_id, enabled, rev | 更新后的 item | 临时禁用片段，不删除 | 共 | P1 |
| `set_speed` | item_id, rate, ramp, ripple, rev | 新时长、受影响 item | 变速 / 变速斜坡 / 倒放 | 共 | P1 |
| `freeze_frame` | item_id, at_ms, duration_ms, rev | 新 item 或更新后的 item | 定格帧并设定时长 | 共 | P1 |
| `add_transition` | left_item_id, right_item_id, type, duration_ms, rev | transition_id、受影响 item | 叠化 / 擦除等转场 | 共 | P1 |
| `remove_transition` | transition_id, rev | 更新后的 item | 移除转场 | 共 | P1 |
| `add_marker` | seq / item, time_ms, name, color, note | marker_id | 段落、待办、审阅点 | 共 | P1 |
| `list_markers` | seq, time_range | marker 列表 | 读取路标 | 共 | P1 |
| `update_marker` | marker_id, fields, rev | 更新后的 marker | 改标记内容 / 时间 | 共 | P1 |
| `remove_marker` | marker_id, rev | 删除结果 | 清理标记 | 共 | P1 |

#### E. 效果、合成与调色

| 操作名 | 输入参数 | 返回结构 | 解决的问题 | 归属 | 优先级 |
| --- | --- | --- | --- | --- | --- |
| `list_effect_catalog` | 目标类型 / 域 | 效果列表、参数范围、是否支持关键帧 | Agent 发现“能用什么效果、参数怎么填” | 共 | P0 |
| `add_effect` ◆ | target=item/track/sequence, effect_type, params, rev | effect_id、revision | 创建效果实例；替代原 `apply_effect` | 共 | P1 |
| `set_effect_param` ◆ | effect_id, param, value / keyframes[], rev | 更新后的 effect、revision | 标量或关键帧序列；合并原 `set_keyframe` + `set_param_track` | 共 | P1 |
| `remove_effect` | effect_id, rev | 删除结果 | 移除效果实例 | 共 | P1 |
| `list_effects` | target | 效果实例及参数 | 读取当前效果链 | 共 | P1 |
| `set_transform` | item_id, position, scale, rotation, crop, anchor, rev | 更新后的 item | 构图重构、竖屏适配、画中画 | 共 | P1 |
| `set_opacity` | item_id, opacity, keyframes, rev | 更新后的 item | 不透明度、淡入淡出 | 共 | P1 |
| `set_blend_mode` | item_id, mode, rev | 更新后的 item | 混合模式 | 共 | P2 |
| `add_mask` | item_id, shape, feather, keyframes | mask_id | 局部调色 / 局部效果 | 共 | P2 |
| `add_key` | item_id, key_type=chroma/luma, params | key_id | 绿幕 / 亮度抠像 | 共 | P2 |
| `color_correct` | item_id, exposure, wb, contrast, saturation, curves, rev | 更新后的 item | 一级调色 | 共 | P1 |
| `apply_lut` | item_id, lut_id, intensity, rev | 更新后的 item | 套 LUT，统一风格 | 共 | P1 |
| `add_title` | seq, text, style, in_ms, out_ms, track_id | title item、revision | 标题 / 下三分之一 / 片尾 | 共 | P1 |
| `add_overlay` | seq, asset_id / shape, position, opacity, time_range | overlay item | Logo / 水印 / 边框 / 暗角 | 共 | P1 |
| `motion_track` | item_id, target_box, range | 跟踪数据、关键帧 | 跟踪主体做贴片 / 马赛克 | 共 | P2 |
| `copy_item_attributes` | source_item_id, target_item_ids[], attributes[] | 更新后的 item 列表 | 把调色 / 变换 / 效果复制到多个片段 | 共 | P1 |

> `◆add_layer` 建议移除：它把“建轨道”“放片段”“做合成”三件事混在一起。用 `add_track` + `place_item` + `set_transform` / `add_effect` 表达。若确实需要调整层，单独提供 P2 的 `add_adjustment_layer`。

#### F. 音频

| 操作名 | 输入参数 | 返回结构 | 解决的问题 | 归属 | 优先级 |
| --- | --- | --- | --- | --- | --- |
| `analyze_loudness` ◆ | target=asset/item/sequence, range | 积分 LUFS、真峰值、动态范围、削波点 | 响度与削波的事实依据；拆自 `analyze_audio` | 共 | P0 |
| `detect_silence` ◆ | target=asset/item/range, min_silence_ms, threshold | 静音区间、置信度、来源（VAD / 能量） | 找停顿；替代 `detect_pauses`，优先复用 VAD | 共 | P0 |
| `detect_beats` | asset_id / range | 节拍点、BPM、强拍 | 音乐卡点 | 共 | P1 |
| `set_gain` | item_id, gain_db, rev | 更新后的 item | 单段增益 | 共 | P1 |
| `normalize_loudness` ◆ | target, target_lufs, true_peak_db, mode=one_pass/two_pass, rev | 调整量、新响度 | 按平台标准归一化；拆自 `normalize_audio` | 共 | P1 |
| `limit_peaks` | target, ceiling_db, rev | 调整量、削波点 | 真峰值限制，防失真 | 共 | P1 |
| `add_fade` | item_id, edge, duration_ms, curve | 更新后的 item | 音频 / 视频淡入淡出 | 共 | P1 |
| `add_audio_crossfade` | item_id / cut_point, duration_ms, rev | 更新后的 item | 切点交叉淡化，防爆音 | 共 | P1 |
| `duck_under` | music_item_id, dialogue_item_ids[], depth_db, attack, release | 关键帧 / 增益曲线 | 对白出现时音乐自动闪避 | 共 | P1 |
| `remove_silence` ◆ | item_id / range, min_silence_ms, keep_pad_ms, crossfade_ms, dry_run, rev | 计划 / 受影响 item | 复合：检测 + 切分 + 波纹删除 + 留边 + 淡化 | 剪 | P1 |
| `add_audio_asset` | seq, asset_id, track_id, timeline_start, src_in/out | audio item | 加音乐 / 音效 / 旁白 | 共 | P1 |
| `denoise` | item_id, strength, model | 更新后的 item | 对白降噪 | 共 | P2 |
| `dereverb` | item_id, strength | 更新后的 item | 去混响 | 共 | P2 |
| `deess` | item_id, frequency, amount | 更新后的 item | 去齿音 | 共 | P2 |
| `set_eq` | item_id, bands[], rev | 更新后的 item | 频段调整 | 共 | P2 |
| `set_compressor` | item_id, threshold, ratio, attack, release | 更新后的 item | 动态压缩 | 共 | P2 |
| `set_pan` | item_id, pan, rev | 更新后的 item | 声像 | 共 | P2 |

> `◆analyze_audio` 建议拆为 `analyze_loudness` / `detect_silence` / `detect_beats`。声音事件已经由分析引擎的 SED 产出，通过 `search_assets(kinds=["audio_event"])` 读取，不重复检测。

#### G. 转录与字幕

| 操作名 | 输入参数 | 返回结构 | 解决的问题 | 归属 | 优先级 |
| --- | --- | --- | --- | --- | --- |
| `transcribe_asset` ◆ | asset_id, language, force | transcript_id、状态、时间基准 | 异步转写素材；替代 `transcribe_clip` | 共 | P0 |
| `edit_transcript` | transcript_id, utterance_id / word, text | 更新后的句段 | 修正错别字 / 专名，保留时间 | 共 | P1 |
| `generate_subtitles` | seq, transcript_id / source, max_chars, max_cps, min_dur, max_dur, gap_ms, track_id | subtitle item 列表 | 从转写生成字幕轨；替代 `apply_transcripts` | 共 | P1 |
| `update_subtitle` | subtitle_item_id, text / start / end / style | 更新后的字幕 | 单条字幕微调 | 共 | P1 |
| `set_subtitle_style` | seq / subtitle_track, font, size, stroke, position, safe_area | 更新后的样式 | 全局字幕样式 | 共 | P1 |
| `retime_subtitles` | subtitle_track, offset_ms / scale / align_to=transcript | 更新后的字幕列表 | 整体平移 / 伸缩 / 重新对齐 | 共 | P1 |
| `add_subtitle_track` | seq, language, style | track_id | 双语 / 多语言字幕轨 | 共 | P1 |
| `set_speaker_labels` | transcript_id, labels | 更新后的句段 | 说话人标识（ASR 不做分离） | 共 | P2 |
| `set_subtitle_animation` | subtitle_item_id, animation, keywords[] | 更新后的字幕 | 动态字幕 / 关键词强调 | 共 | P2 |
| `export_subtitles` | seq / track, format=srt/vtt/ass, range | 文件引用 | 交付字幕文件 | 共 | P1 |
| `cut_by_transcript` ◆ | item_ids / range, transcript_id, utterances[], padding_ms, crossfade_ms, dry_run | 计划 / 受影响 item | 复合：按台词删段；必须可审阅 | 剪 | P1 |

#### H. 审阅、预览与 QC

| 操作名 | 输入参数 | 返回结构 | 解决的问题 | 归属 | 优先级 |
| --- | --- | --- | --- | --- | --- |
| `add_comment` | seq / item, time_range, text, mentions | comment_id | 时间码评论 | 共 | P1 |
| `reply_comment` | comment_id, text | 更新后的评论 | 讨论反馈 | 共 | P1 |
| `resolve_comment` | comment_id, resolution | 更新后的评论 | 标记已处理 | 共 | P1 |
| `list_comments` | seq, status, time_range | 评论列表 | 不漏反馈 | 共 | P1 |
| `add_annotation` | seq, time_ms, drawing, text | annotation_id | 画面圈注 / 箭头 | 共 | P2 |
| `request_review` | seq, version_id, reviewers | review_id、预览版本 | 发起审阅 | 共 | P2 |
| `approve_version` | version_id, note | 审批状态 | 批准进入下一阶段 | 共 | P1 |
| `reject_version` | version_id, reasons[] | 审批状态、关联评论 | 打回并说明原因 | 共 | P1 |
| `render_preview` ◆ | seq, range, quality, snapshot_revision | preview_id、状态 | 异步低码率预览；替代 `preview_timeline` 的渲染含义 | 共 | P0 |
| `validate_timeline` | seq, policy | 结构问题：空轨、重叠、缺失素材、黑场、时长偏差、字幕越界 | 在预览 / 导出前发现硬错误 | 共 | P0 |
| `qc_report` | export_id / seq | 黑场、冻帧、音画同步、响度、削波、安全区 | 成片技术检查 | 共 | P1 |

#### I. 导出

| 操作名 | 输入参数 | 返回结构 | 解决的问题 | 归属 | 优先级 |
| --- | --- | --- | --- | --- | --- |
| `list_export_presets` | platform / resolution | 预设列表 | 平台 / 分辨率 / 码率预设 | 共 | P1 |
| `submit_export` ◆ | seq, preset, range, burn_subtitles, audio_only, snapshot_revision, idempotency_key | export_id、状态 | 提交渲染；必须绑定不可变快照 | 共 | P1 |
| `track_export` ◆ | export_id | 进度、状态、输出引用 | 跟踪渲染 | 共 | P1 |
| `cancel_export` | export_id | 取消结果 | 取消错误渲染 | 共 | P1 |
| `list_exports` | seq | 导出历史 | 找到之前的输出 | 共 | P1 |
| `export_stills` | seq, times[] | 图片引用列表 | 封面 / 审阅静帧 | 共 | P1 |
| `export_sequence` | seq, format=edl/xml/aaf | 文件引用 | 交付给其他剪辑软件 | 共 | P2 |
| `export_audio` | seq, range, format, stems | 音频文件引用 | 混音 / 分轨交付 | 共 | P2 |

### 2.3 四类归属的结论

**导演 Agent 专用（写）**

- `create_storyboard`、`update_storyboard`、`update_shot`、`validate_storyboard`、`map_shot_to_candidates`
- `check_coverage`、`evaluate_shot_fit`、`compare_assets`、`find_alternate_takes`、`find_similar_shots`
- 导演对时间线、素材、转录只有读权限；不得直接调用任何时间线写操作。

**剪辑 Agent 专用（写）**

- 全部时间线结构写操作：`add_item`、`place_item`、`trim_item`、`split_item`、`delete_item`、`ripple_delete_range`、`slip_item`、`slide_item`、`roll_edit`、`add_transition`、`set_speed` 等。
- 全部效果 / 音频 / 字幕写操作。
- `checkpoint`、`restore_checkpoint`、`apply_edit_plan`、`begin_session`。
- `submit_export` 可以由剪辑 Agent 发起，但导出参数应来自用户确认或预设。

**人机共享**

- 大部分读操作：`read_timeline`、`get_asset`、`search_assets`、`get_transcript`、`validate_timeline`。
- 人类和剪辑 Agent 都能写的操作：`add_marker`、`add_comment`、`rate_asset`、`tag_asset`、`set_track_state`、`create_version`、`render_preview`。
- 共享不等于“同样用法”。差异见 2.4。

**仅用户界面**

- 播放、缩放、滚动、选中、面板布局、轨道高度、吸附开关、编辑模式开关、全屏监看、示波器、快捷键、拖拽手势、撤销 / 重做手势。
- 理由见 2.5。

### 2.4 人机共享操作：目的与方式差异

| 操作 | 人类用户 | Agent | 关键差异 |
| --- | --- | --- | --- |
| `trim_item` | 拖拽片段头 / 尾手柄，看着画面找点 | 根据故事板意图、台词边界、动作峰值计算 `source_in/out`，显式选择 ripple | 人类靠视觉反馈，Agent 靠时间参数；Agent 必须声明 ripple 作用域 |
| `split_item` | 用剃刀工具在播放头处点一下 | 指定 `at_ms` + `basis`，拿到左右两个 item_id | 人类不需要知道 ID；Agent 必须拿到新 ID 才能继续 |
| `delete_item` | 按 Delete，配合 UI 的 ripple 模式开关 | 显式传 `mode` + `ripple_scope`，读取受影响列表 | 人类的模式是隐式 UI 状态；Agent 的语义必须显式 |
| `add_item` | 从素材池拖到时间线，或三点编辑 | 传素材区间 + 时间线位置 + insert/overwrite | 人类靠拖拽位置，Agent 靠数值；Agent 需要 `shot_id` 溯源 |
| `search_assets` | 浏览缩略图、按标签筛选 | 语义查询 + 结构化过滤，读 score / span / why | Agent 需要可解释的命中理由，人类靠眼缘 |
| `transcribe_asset` | 点“转写”，等结果，手动改错字 | 触发异步任务、轮询、读句段；不假设词级时间 | Agent 必须知道 VAD 句段的时间精度 |
| `normalize_loudness` | 一边听一边调，靠耳朵和表头 | 先 `analyze_loudness`，再按目标 LUFS 计算 | Agent 没有耳朵，必须先测量再决策 |
| `color_correct` | 看示波器 / 监视器，凭经验调 | 先读分析指标，再设数值；需要 `list_effect_catalog` | Agent 需要参数 schema 和测量值 |
| `submit_export` | 在导出对话框选预设、范围、字幕烧录 | 传 preset + range + snapshot_revision + idempotency_key | Agent 必须绑定快照，避免渲染中途时间线变化 |
| `add_marker` / `add_comment` | 在时间线或画面上点一下，写文字 | 锚定到 item / shot / 时间码，带结构化字段 | 人类锚定视觉位置，Agent 锚定可寻址对象 |

### 2.5 仅用户界面的操作与理由

| 操作 / 状态 | 为什么不适合暴露给 Agent | 归宿 |
| --- | --- | --- |
| 播放 / 暂停 / 变速播放 / 逐帧步进 / 拖动播放头 | 纯观看行为，不改变项目；Agent 无法“看”实时播放 | 视图状态 |
| 时间线缩放 / 滚动 / 适配窗口 | 每个用户不同，持久化会互相干扰 | 视图状态 |
| 选中 / 框选 / 多选 / 清除选择 | 隐式选择会让 Agent 产生“当前对象”歧义；Agent 应显式传 ID | 视图状态 |
| 轨道高度 / 折叠 / 波形显示 / 缩略图密度 | 纯展示偏好 | 视图状态 |
| 面板布局 / 工作区预设 / 全屏监看 | 纯 UI 偏好 | 视图状态 |
| 吸附开关 / 波纹模式开关 / 插入覆盖模式开关 | UI 的默认模式；Agent 每次调用显式传 mode | 视图状态（人类）/ 参数（Agent） |
| 安全区 / 示波器 / 音频表 / 矢量图 | 监看工具；Agent 读数值分析结果，不读示波器 | 视图状态 |
| 撤销 / 重做手势 | Agent 不应撤销人类的编辑；Agent 用 checkpoint / restore | 视图状态（人类）/ 机制（Agent） |
| 剃刀 / 选择 / 修剪 / 抓手工具切换 | 交互工具，不是项目操作 | 视图状态 |
| 拖拽 ghost / 吸附提示 / 对齐参考线 | 交互反馈 | 视图状态 |
| 颜色选择器 / 字体选择器 | UI 控件；结果通过 `color_correct` / `set_subtitle_style` 写入 | 视图控件 |
| 快捷键 / 键位映射 | 个人偏好 | 视图状态 |

原则：**视图状态绝不写入项目文档，也不参与 revision、checkpoint、change feed**。否则 Agent 的一次编辑会把人类的缩放、选中、面板布局一起快照，回滚时污染视图；共享 API 也会因为“当前选中”产生不可预测行为。

### 2.6 导演 → 剪辑的交接契约

故事板不能只是“一段文字 + 镜头列表”。建议每个镜头至少包含：

```text
shot_id, order, intent, duration_target_ms, duration_range_ms,
must_include[], must_avoid[], candidate_refs[{asset_id, span, score}],
status(draft/approved/rejected), notes
```

剪辑 Agent 在执行时承担三项义务：

1. **溯源**：每个 `add_item` 写入 `shot_id` 与 `rationale`；偏离故事板时写 `deviation_reason`。
2. **可审阅**：每个镜头完成后可被 `reconcile_timeline` 对账；缺失 / 超时 / 超短要显式报告。
3. **可回退**：批量执行前 `checkpoint`；用 `apply_edit_plan` 原子提交。

导演 Agent 的验收读取：

- `read_timeline(view=summary)`：总时长、镜头数、结构。
- `reconcile_timeline`：每个 shot 是否落地、是否偏离。
- `validate_timeline`：结构硬错误。
- `render_preview`：最终观感（若导演是多模态）。

导演 Agent **不写时间线**。如果发现故事板不可行，应调用 `update_shot` / `request_revision`，而不是自己改剪辑。

---

## 第三部分：清单粒度与完整性评审

### 3.1 评审口径

对每个条目问四个问题：

1. **意图是否单一**：一次调用是否只表达一个剪辑意图？如果是多个，失败后 Agent 能否知道该退哪一步？
2. **副作用是否可预测**：调用前能否从参数和描述推出“哪些对象会动、动多少”？
3. **返回是否足够继续**：Agent 拿到返回值后，能否不重新读全量状态就执行下一步？
4. **是否与既有能力重复**：分析引擎、检索服务、前端已有的事实，是否又被包装成一个新工具？

### 3.2 现有条目逐项判定

| 现有条目 | 判定 | 问题 | 建议 |
| --- | --- | --- | --- |
| `read_timeline` | 保留但重构 | 只返回“时间线”不够：缺 revision、fps、gap、linked group、item 的 shot 溯源；全量返回会撑爆 Agent 上下文 | 增加 `view=summary/items/range`、`fields`、`cursor`、`window`；固定返回 `revision`、`fps`、`duration_ms`、`gaps`、`linked_groups` |
| `move_item` | 改名 / 合并 | 名字暗示“拖拽”，但 Agent 需要的是“放到哪个轨道、哪个时间、用什么模式”；与 `set_item_timing` 职责重叠 | 改为 `place_item(item_id, track_id, timeline_start, mode)`；跨轨移动、insert/overwrite 都显式 |
| `set_item_timing` | **拆分（根本问题）** | 同时改素材窗口和时间线位置，三套坐标混在一起；无法表达“只移动”“只修剪”；出错后无法定位 | 拆为 `place_item` + `trim_item`；`trim_item` 明确 `edge`、`new_src_ms`、`ripple`、`ripple_scope` |
| `split_item` | 保留，补语义 | 没定义切点基准（时间线还是素材）、linked 音频是否一起切、跨转场怎么处理、返回哪些 ID | 增加 `at_ms` + `basis`、`linked`、`transition_policy`；固定返回 `left_item_id` / `right_item_id` |
| `remove_item` | **拆分 / 重构** | `ripple` 布尔值无法表达作用域；lift 与 ripple 是两种不同意图；锁定轨道、linked 音频、标记 / 字幕 / 关键帧是否随动未定义 | 改为 `delete_item(mode=lift/ripple, ripple_scope=linked/track/all_tracks)`；跨轨批量删除用 `ripple_delete_range` |
| `dry_run` | 改为标准参数 | 独立工具会让每个写操作都要维护两套入口；Agent 容易忘记先 dry-run 再真跑 | 所有写操作支持 `dry_run: bool`；复合操作用 `apply_edit_plan(dry_run=true)`；返回值是结构化 diff，不是 `{ok:true}` |
| `transcribe_clip` | **改名 / 重构** | 对象错了：转写属于素材，不属于时间线片段；片段修剪 / 分割后时间轴失配；重复转写浪费 | 改为 `transcribe_asset(asset_id)`，返回 `transcript_id`；字幕引用 transcript 句段 |
| `apply_transcripts` | 移除 / 合并 | “apply” 到底把转写应用到哪？是生成字幕、附着到片段、还是替换文本？目标不明确 | 用 `generate_subtitles(seq, transcript_id, ...)` 生成字幕轨；需要附着到 item 时用 `link_item_to_transcript`（P2） |
| `cut_by_transcript` | 保留为复合，但必须可审阅 | 黑盒复合：内部会 split + delete + ripple，Agent 无法预演、无法局部修正 | 保留为便捷工具，但必须支持 `dry_run`、返回逐步计划、允许 `utterances[]` 子集；底层原语仍暴露 |
| `detect_pauses` | 改名 / 明确来源 | 名字暗示“检测停顿”，但没说检测范围、阈值、是否复用 VAD；与分析引擎的 VAD 可能给出两套结果 | 改为 `detect_silence(target, min_silence_ms)`；优先返回 `source="vad"` 的既有句段，明确时间基准 |
| `remove_pauses` | 改名 / 复合化 | 单次调用隐藏了切分、删除、合拢、留边、防爆音五个动作；失败后时间线可能半改 | 改为 `remove_silence(...)`，返回计划；内部用 `apply_edit_plan` 原子执行；必须暴露 `keep_pad_ms`、`crossfade_ms` |
| `normalize_audio` | **拆分** | “归一化”可能指峰值归一、响度归一、单段增益、总线限幅，Agent 无法选对；也没有目标值 | 拆为 `analyze_loudness` + `set_gain` + `normalize_loudness(target_lufs)` + `limit_peaks(ceiling_db)` |
| `analyze_audio` | **拆分 / 收窄** | 太笼统：响度、静音、节拍、声音事件是四类不同查询；声音事件已经由 SED 产出 | 拆为 `analyze_loudness`、`detect_silence`、`detect_beats`；事件走 `search_assets(kinds=["audio_event"])` |
| `add_layer` | 移除 | 把“建轨”“放片段”“合成”混在一个词里；不同 Agent 对“layer”理解不一致 | `add_track` + `place_item` + `set_transform` / `add_effect`；调整层单独 P2 |
| `set_keyframe` | 合并 | 关键帧必须依附某个效果参数；没有 `effect_id` 就无法定位；无法表达缓动和多维参数 | 合并进 `set_effect_param(effect_id, param, keyframes[])` |
| `set_param_track` | 合并 | 与 `set_keyframe` 职责重叠；“param track”是内部数据结构，不是剪辑意图 | 同上，统一为 `set_effect_param` |
| `apply_effect` | 改名 / 补身份 | 没有返回 `effect_id`，后续无法改参数；没有区分 item / track / sequence 作用域 | 改为 `add_effect(target, effect_type, params)`，返回 `effect_id` |
| `analyze_clip` | 移除 | 与已实现的分析引擎重复；剪辑阶段再跑场景检测会产生第二套时间边界，和入库结果冲突 | 用 `get_asset_segments` 读既有场景；未分析素材用 `ensure_asset_analysis` |
| `browse_assets` | 改名 / 增强 | “browse” 偏 UI 浏览；缺分页、排序、结构化过滤；Agent 需要的是查询而不是翻页 | 改为 `list_assets(filters, sort, cursor, limit)`；语义检索另用 `search_assets` |
| `inspect_asset` | 改名 / 拆分 | 返回整份分析 JSON 会撑爆上下文；技术参数和语义内容混在一起 | 改为 `get_asset(include[])` 返回摘要 + 引用；技术事实用 `probe_asset`；区间用 `get_asset_segments` |
| `preview_timeline` | **拆分** | 名字歧义：是渲染预览、结构校验，还是数据预览？Agent 无法预期返回的是视频还是报告 | 拆为 `render_preview`（异步产物）+ `validate_timeline`（结构问题）+ `read_timeline`（数据） |
| `begin_agent_session` | 保留，明确不加锁 | 如果它暗示“独占时间线”，会与“人机共享同一份数据”冲突；人类在会话期间不能编辑是不可接受的 | 仅用于变更归组和审计，不获取独占锁；并发靠 revision + change feed |
| `checkpoint` | 保留，明确快照范围 | 没定义快照包含什么：视图状态？评论？导出记录？如果不定义，回滚会误伤 | 快照只包含可编辑项目数据（时间线、故事板、素材标记、轨道状态）；不含评论、导出、视图状态 |
| `list_changes` | 改名 / 补 actor | “changes” 太泛；Agent 需要知道是谁改的、改了哪个对象、旧值 / 新值、基于哪个 revision | 改为 `get_change_feed(since_revision, actor?)`，返回结构化变更；与 `get_timeline_diff` 配合 |
| `submit_export` | 重构 | 太粗：没有预设、范围、字幕烧录、音频-only、快照 revision、幂等键；渲染中途时间线变化会导致“导出的是哪一版”不可知 | 增加 `preset`、`range`、`burn_subtitles`、`snapshot_revision`、`idempotency_key`；结果报告实际导出 revision |
| `track_export` | 保留 | 基本够用；建议补充 `progress`、`stage`、`output_ref`、`error` | 保留，补字段 |

### 3.3 太粗：需要拆分的条目与调用序列

#### 3.3.1 `set_item_timing` → `place_item` + `trim_item`

原设计的问题：一次调用同时改“素材用哪一段”和“放在时间线哪里”。Agent 说“把这段往后挪 2 秒”，它可能只改 `timeline_start`；说“这段开头多留 1 秒”，它改 `source_in` 并改变时长。两种意图的 ripple 行为完全不同，但工具只有一个入口。

```text
# 原：意图不可分辨
set_item_timing(item_id="item_12", timeline_start_ms=12000,
                source_in_ms=5000, source_out_ms=9000)
```

```text
# 新：拆成两个意图，原子提交
apply_edit_plan(
  sequence_id="seq_1",
  expected_revision=42,
  dry_run=false,
  steps=[
    {op:"place_item", item_id:"item_12", track_id:"trk_v1",
     timeline_start_ms:12000, mode:"overwrite"},
    {op:"trim_item", item_id:"item_12", edge:"in",
     new_source_in_ms:5000, ripple:false},
    {op:"trim_item", item_id:"item_12", edge:"out",
     new_source_out_ms:9000, ripple:false}
  ]
)
```

如果只是“往后挪”，就只调 `place_item`；如果只是“开头多留 1 秒”，就只调 `trim_item`。失败时错误码能直接指出是位置冲突还是素材边界越界。

#### 3.3.2 `remove_item(ripple=true)` → `delete_item` + `ripple_delete_range`

原设计的问题：`ripple=true` 没有说“哪些轨道跟着动”。删除一个带 linked 音频的视频片段，音频是否跟着合拢？上面的字幕轨、B-roll 轨是否跟着动？锁定轨怎么办？Agent 只能猜。

```text
# 原：副作用不可预测
remove_item(item_id="item_12", ripple=true)
```

```text
# 新：显式声明模式与作用域
delete_item(
  item_id="item_12",
  mode="ripple",              # lift = 留空；ripple = 合拢
  ripple_scope="linked",      # linked = 只带动联动组；track = 整轨；all_tracks = 所有同步轨
  expected_revision=42
)
```

跨轨批量删停顿：

```text
ripple_delete_range(
  sequence_id="seq_1",
  ranges=[{start_ms:8120, end_ms:9200}, {start_ms:15020, end_ms:15600}],
  track_ids=["trk_v1", "trk_a1"],
  scope="all_tracks",
  expected_revision=43
)
```

#### 3.3.3 `normalize_audio` → 测量 + 决策 + 限制

原设计的问题：Agent 不知道当前响度，也不知道目标是什么。`normalize_audio` 可能把一段安静对白推爆，也可能把音乐压得过低。

```text
analyze_loudness(target="sequence", sequence_id="seq_1")
# → { integrated_lufs: -21.3, true_peak_db: -2.1, clipping_points: [] }

normalize_loudness(target="sequence", target_lufs=-14,
                   true_peak_db=-1.0, mode="two_pass",
                   expected_revision=42)
limit_peaks(target="sequence", ceiling_db=-1.0, expected_revision=43)
```

单段修正则用 `set_gain`，不要动全局：

```text
set_gain(item_id="item_a1", gain_db=4.2, expected_revision=42)
```

#### 3.3.4 `apply_effect` + `set_keyframe` + `set_param_track` → `add_effect` + `set_effect_param`

原设计的问题：三个操作没有共享的 `effect_id`。Agent 先 `apply_effect`，再 `set_keyframe` 时不知道关键帧属于哪个效果；`set_param_track` 又像在操作一条独立轨道。

```text
# 原：三件套，身份断裂
apply_effect(item_id="item_12", effect="gaussian_blur")
set_keyframe(item_id="item_12", param="radius", t=0, value=0)
set_param_track(item_id="item_12", param="radius", track=[...])
```

```text
# 新：效果实例 + 参数（标量或关键帧）
add_effect(target={type:"item", id:"item_12"},
           effect_type="gaussian_blur",
           params={"radius":0})
# → { effect_id:"fx_3", revision:43 }

set_effect_param(
  effect_id="fx_3",
  param="radius",
  keyframes=[
    {t_ms:0,    value:0,  ease:"linear"},
    {t_ms:800,  value:18, ease:"ease_out"},
    {t_ms:2400, value:18, ease:"linear"}
  ],
  expected_revision=43
)
```

#### 3.3.5 `remove_pauses` → `remove_silence`（计划 + 原子执行）

原设计的问题：删停顿不是“删掉静音”一个动作。它要切分片段、删除区间、合拢后续、保留呼吸留边、在切点加交叉淡化。任何一步失败，时间线都会半改。

```text
detect_silence(item_id="item_12", min_silence_ms=350, keep_pad_ms=120)
# → { ranges:[{start_ms:8120,end_ms:9200}, ...], source:"vad" }

apply_edit_plan(
  sequence_id="seq_1",
  expected_revision=44,
  dry_run=true,
  steps=[
    {op:"split_item", item_id:"item_12", at_ms:8120, basis:"timeline"},
    {op:"split_item", item_id:"item_12", at_ms:9200, basis:"timeline"},
    {op:"ripple_delete_range", ranges:[{start_ms:8120,end_ms:9200}],
     ripple_scope:"linked"},
    {op:"add_audio_crossfade", at_ms:8120, duration_ms:30}
  ]
)
# 审阅 dry_run 返回的时长变化和受影响片段后，再用 dry_run=false 执行
```

#### 3.3.6 `submit_export` → 快照 + 预设 + 范围 + 幂等

原设计的问题：没有说导出哪一版、哪个范围、是否烧字幕。渲染是长任务，期间时间线可能被改。

```text
validate_timeline(sequence_id="seq_1")

submit_export(
  sequence_id="seq_1",
  preset="web_1080p_h264",
  range={type:"sequence"},
  burn_subtitles=true,
  snapshot_revision=57,
  idempotency_key="exp_master_001"
)
# → { export_id:"exp_9", status:"queued", snapshot_revision:57 }

track_export(export_id="exp_9")
```

### 3.4 太细 / 重复：需要合并或移除的条目

| 条目 | 问题 | 处理 |
| --- | --- | --- |
| `move_item` + `set_item_timing` | 两个工具都能改位置，职责重叠；Agent 不知道该用哪个 | 合并为 `place_item` + `trim_item` 两个正交维度 |
| `set_keyframe` + `set_param_track` | 都在操作“参数随时间变化”，只是数据结构不同 | 合并为 `set_effect_param`，统一接受 `value` 或 `keyframes[]` |
| `apply_transcripts` + `transcribe_clip` | 一个负责转写，一个负责应用，但“应用”没有定义目标 | 转写归 `transcribe_asset`；应用归 `generate_subtitles` |
| `analyze_clip` + 分析引擎 | 场景检测、帧、事件、台词已入库 | 移除；用 `get_asset_segments` / `search_assets` |
| `add_layer` | 轨道、片段、合成三合一 | 移除；拆为 `add_track` + `place_item` + `set_transform` |
| `dry_run` | 独立工具，容易漏用 | 改为所有写操作的标准参数 |
| `preview_timeline` | 渲染和校验混在一起 | 拆为 `render_preview` + `validate_timeline` |
| `browse_assets` + `inspect_asset` | “浏览”和“详查”边界模糊，都容易返回过多数据 | 改为 `list_assets` + `get_asset` + `get_asset_segments` 三层 |

### 3.5 只有 AI 需要、人不需要的机制性操作

| 操作 | 为什么人不需要 | 为什么 Agent 需要 |
| --- | --- | --- |
| `dry_run` 参数 | 人类拖拽时 UI 已经实时预览“松手后会怎样” | Agent 必须在落盘前检查副作用，尤其是 ripple 和批处理 |
| `checkpoint` / `restore_checkpoint` | 人类用 Ctrl+Z / 版本历史，不需要显式命名检查点 | Agent 的长链条操作需要可编程的安全点；不能用 undo，因为会撤销人类编辑 |
| `get_change_feed` | 人类在 UI 里能看到别人改了哪里，或靠实时协作提示 | Agent 必须轮询“基线是否变了”，否则会基于旧 revision 写入 |
| `apply_edit_plan` | 人类用多次拖拽组合，UI 负责即时反馈 | Agent 需要一次原子提交多步意图，避免中间态 |
| `list_capabilities` | 人类从菜单里看到可用效果，不需要 schema | Agent 需要知道效果类型、参数范围、是否支持关键帧 |
| `read_timeline(view=summary)` | 人类看时间线本身就是视觉的 | Agent 需要摘要视图控制上下文预算 |
| `expected_revision` | 人类不需要手动传版本号 | Agent 需要乐观并发，冲突时重规划 |
| `idempotency_key` | 人类不会因为网络超时重复提交同一操作 | Agent 重试时必须避免重复插入片段 |

### 3.6 只有人需要、AI 不需要的操作

| 操作 / 状态 | 为什么 Agent 不需要 |
| --- | --- |
| 播放 / 拖动播放头 / 逐帧步进 | Agent 不“看”实时播放；它读时间线和帧图像 |
| 时间线缩放 / 滚动 / 适配窗口 | 纯视觉操作，不影响项目数据 |
| 选中 / 框选 / 多选 | Agent 应显式传 ID，不能依赖隐式选择 |
| 轨道高度 / 波形显示 / 缩略图密度 | 展示偏好 |
| 面板布局 / 工作区 / 全屏 | 个人工作环境 |
| 示波器 / 音频表 / 安全区叠加 | Agent 读数值分析结果，不读仪表 |
| 剃刀 / 选择 / 修剪 / 抓手工具 | 交互工具，不是项目操作 |
| 撤销 / 重做手势 | Agent 用 checkpoint；通用 undo 可能撤销人类工作 |
| 快捷键 / 键位映射 | 个人偏好 |
| 最终审美判断 / 批准成片 | 这是人的责任；`approve_version` 在实践中应由人执行 |

### 3.7 根本性问题（需要直接改设计，不是改名字）

1. **没有创建操作，时间线无法从零搭建。** `add_item` 必须是第一等公民。它不是“移动”的变体，而是把素材区间变成时间线片段。没有它，导演 Agent 的故事板无法落地。
2. **时间坐标没有统一模型。** 一个 item 至少有三个时间：素材入点、素材出点、时间线起点；还有一个派生值：时间线终点。任何“设置时间”的操作都必须说明改哪一个。建议 item 固定字段：`source_in_ms`、`source_out_ms`、`timeline_start_ms`、`speed`，并由此派生 `timeline_end_ms`。
3. **ripple 不是布尔值，是一组作用域决策。** 至少包括：是否合拢、带动哪些轨、是否跟随 linked 组、锁定轨如何处理、标记 / 字幕 / 转场是否随动。必须枚举，不能藏在 `true` 里。
4. **转写的生命周期挂错了对象。** 转写是素材级资源，字幕是时间线级对象。两者之间是“引用 + 映射”，不是“转写片段”。否则每次修剪都要重新转写，或者字幕时间对不上。
5. **没有 revision / 并发契约。** “Agent 与用户操作同一份项目数据”这句话的工程含义是：必须有乐观并发、冲突返回、变更订阅。否则一定出现静默覆盖。
6. **没有原子计划。** 多步编辑要么全成，要么全不成。`checkpoint` 是事后恢复，`apply_edit_plan` 是事前保证，两者都需要。
7. **效果缺少实例身份。** `effect_id` 是 Agent 后续改参数、删效果、读效果链的唯一锚点。没有它，效果域的工具无法组合。
8. **故事板没有进入工具面，片段没有镜头溯源。** 导演 → 剪辑的交接目前只有一句“接收故事板”，没有 schema、没有校验、没有 `shot_id`、没有偏离记录。这会导致“剪辑 Agent 剪完了，但没人知道它是否执行了导演意图”。
9. **读接口无界。** `inspect_asset` 返回整份 detail、`read_timeline` 返回整条时间线，都会让 Agent 在长项目上直接超上下文。读接口必须分页 / 窗口 / 字段选择。
10. **预览与导出没有快照语义。** 渲染是异步长任务，时间线会继续变。导出必须绑定 `snapshot_revision`，否则“导出的是哪一版”不可回答。

### 3.8 关键调用序列合集

**序列 1：按故事板铺一个镜头（三点编辑 + 溯源）**

```text
map_shot_to_candidates(shot_id="shot_03", top_k=5)
evaluate_shot_fit(shot_id="shot_03", asset_id="media_7",
                  span={start_ms:12000, end_ms:18500})
# → { fits:true, surplus_ms:1500, options:["trim_tail","slow_down_0.9"] }

add_item(
  sequence_id="seq_1", track_id="trk_v1", asset_id="media_7",
  source_in_ms=12000, source_out_ms=18000,
  timeline_start_ms=42000, mode="insert",
  shot_id="shot_03", expected_revision=42
)
# → { item_id:"item_31", revision:43, affected:[...] }
```

**序列 2：转写 → 生成字幕**

```text
transcribe_asset(asset_id="media_3", language="zh", force=false)
# → { transcript_id:"tr_2", status:"running" }  → 轮询状态
get_transcript(transcript_id="tr_2", time_range=null)
generate_subtitles(
  sequence_id="seq_1", transcript_id="tr_2",
  max_chars=18, max_cps=9, min_dur_ms=800, gap_ms=80,
  track_id="trk_sub_zh", expected_revision=43
)
```

**序列 3：删停顿（先计划，后原子执行）**

```text
detect_silence(item_id="item_31", min_silence_ms=350, keep_pad_ms=120)
apply_edit_plan(sequence_id="seq_1", expected_revision=43, dry_run=true, steps=[
  {op:"split_item", item_id:"item_31", at_ms:8120, basis:"timeline"},
  {op:"split_item", item_id:"item_31", at_ms:9200, basis:"timeline"},
  {op:"ripple_delete_range", ranges:[{start_ms:8120,end_ms:9200}],
   ripple_scope:"linked"},
  {op:"add_audio_crossfade", at_ms:8120, duration_ms:30}
])
# 审阅 dry_run 的 duration_delta、affected_items 后：
apply_edit_plan(sequence_id="seq_1", expected_revision=43, dry_run=false, steps=[...])
```

**序列 4：人类改完后 Agent 感知基线变化**

```text
read_timeline(sequence_id="seq_1", view="summary")
# → { revision:42, duration_ms:..., items_count:... }

# 人类在 UI 里移动了 item_7，revision 变为 43

delete_item(item_id="item_12", mode="ripple", expected_revision=42)
# → 409 REVISION_CONFLICT {
#      current_revision:43,
#      changed:[{item_id:"item_7", field:"timeline_start_ms", old:..., new:...}]
#   }

get_change_feed(sequence_id="seq_1", since_revision=42)
# → 读取变更，重新规划；用 expected_revision=43 重试
```

**序列 5：效果 + 关键帧**

```text
add_effect(target={type:"item", id:"item_31"},
           effect_type="gaussian_blur", params={"radius":0})
# → { effect_id:"fx_3", revision:43 }

set_effect_param(effect_id="fx_3", param="radius", keyframes=[
  {t_ms:0, value:0, ease:"linear"},
  {t_ms:800, value:18, ease:"ease_out"},
  {t_ms:2400, value:18, ease:"linear"}
], expected_revision=43)
```

**序列 6：响度合规**

```text
analyze_loudness(target="sequence", sequence_id="seq_1")
normalize_loudness(target="sequence", target_lufs=-14,
                   true_peak_db=-1.0, mode="two_pass",
                   expected_revision=43)
limit_peaks(target="sequence", ceiling_db=-1.0, expected_revision=44)
```

**序列 7：导出（快照 + 幂等）**

```text
validate_timeline(sequence_id="seq_1")
submit_export(sequence_id="seq_1", preset="web_1080p_h264",
              range={type:"sequence"}, burn_subtitles=true,
              snapshot_revision=57, idempotency_key="exp_master_001")
track_export(export_id="exp_9")
```

---

## 第四部分：缺失的关键操作

下面只列现有清单没有、但流程上必要的条目。已在第二部分出现过的操作，这里补充它“为什么缺了会卡住”。

### 4.1 故事板与导演→剪辑交接

| 名称 | 解决的具体问题 | 归属 | 优先级 | 关键参数 | 返回 |
| --- | --- | --- | --- | --- | --- |
| `read_storyboard` | 剪辑 Agent 没有入口读取镜头顺序、意图、时长目标、约束 | 导（剪只读） | P0 | project_id / storyboard_id, view | 镜头列表、约束、revision |
| `create_storyboard` | 导演 Agent 无法把用户意图落成结构化中间产物 | 导 | P0 | project_id, brief, constraints | storyboard_id、draft shots |
| `update_storyboard` / `update_shot` | 故事板需要迭代；不能只能生成一次 | 导 | P0 | storyboard_id, shot_id, fields, rev | 新 revision |
| `validate_storyboard` | 故事板自身可能矛盾：时长超预算、镜头意图重复、约束冲突 | 导 | P0 | storyboard_id, policy | 问题列表 |
| `map_shot_to_candidates` | “这个镜头该用哪段素材”没有工具，剪辑 Agent 只能盲搜 | 导 | P0 | shot_id, top_k, filters | 候选 asset + span + 匹配理由 |
| `approve_storyboard` | 故事板需要人类确认后才能成为剪辑基线 | 共 | P1 | storyboard_id, rev, approver | 锁定状态 |
| `reconcile_timeline` | 剪完后没人知道是否忠实执行了故事板 | 共 | P1 | storyboard_id, seq | 每镜头：已落地 / 偏离 / 缺失 |
| `link_item_to_shot` | 时间线片段没有镜头溯源，无法对账、无法解释重剪 | 剪 | P1 | item_id, shot_id, rationale | 更新后的 item |
| `get_storyboard_diff` | 故事板改版后，剪辑 Agent 不知道要重剪哪些镜头 | 导 / 剪 | P2 | storyboard_id, from_rev, to_rev | 镜头级 diff |

### 4.2 检索与判断

| 名称 | 解决的具体问题 | 归属 | 优先级 | 关键参数 | 返回 |
| --- | --- | --- | --- | --- | --- |
| `search_assets` | 现有 `browse_assets` 只能浏览，不能按语义 / 台词 / 声音事件检索 | 共（导主用） | P0 | project_id, query, kinds, filters, top_k | 命中块 + span + score + why |
| `get_asset_segments` | 不知道素材有哪些可用区间、每段多长、有没有 handle | 共（导主用） | P0 | asset_id, include_handles | 场景 / 镜头边界、可用区间 |
| `probe_asset` | 不知道 fps / VFR / 旋转 / 声道，上时间线后才发现不兼容 | 共 | P0 | asset_id | 技术参数 |
| `get_transcript` | 没有台词证据，无法按内容选镜头或做字幕 | 共 | P0 | asset_id / transcript_id, range | 句段 + span + 时间基准 |
| `search_transcript` | 知道台词但不知道在哪条素材、哪个时间 | 共 | P1 | project_id, query | utterance + asset + span |
| `evaluate_shot_fit` | 素材够不够这个镜头的时长？不够时是变速、换条还是补 B-roll？ | 导 | P0 | shot_id, asset_id, span | fits、surplus / deficit、可选方案 |
| `check_coverage` | 开剪前不知道哪个镜头没素材，剪到一半才返工 | 导 | P0 | storyboard_id / seq | 每镜头可行性 |
| `compare_assets` | 多条候选 / 替条只能凭感觉选 | 导 | P1 | asset_ids, criteria | 并排指标 |
| `find_alternate_takes` | 同一动作有多条，找不到“另一条更好的” | 导 | P2 | asset_id / shot_id | 替条列表 |
| `find_similar_shots` | 需要补镜 / 匹配剪辑，但不知道哪条视觉相似 | 导 | P2 | asset_id, span, top_k | 相似镜头 |
| `mark_asset_range` | 过片时打的点没有持久化，后续铺片要重新找 | 共 | P1 | asset_id, in, out, label | range_id |
| `get_item_source` | 时间线上的片段对应源素材哪一段？前后还有什么？ | 共 | P1 | item_id | asset、source time、context |
| `ensure_asset_analysis` | 新上传素材还没分析，检索和区间都为空 | 共 | P1 | asset_id, force | run_id、状态 |
| `get_frame_image` | 多模态 Agent 需要看构图 / 焦点 / 穿帮；纯文本无法判断 | 共 | P2 | asset_id, time, size | 图像引用 |

### 4.3 时间线结构

| 名称 | 解决的具体问题 | 归属 | 优先级 | 关键参数 | 返回 |
| --- | --- | --- | --- | --- | --- |
| `add_item` | **没有创建操作，时间线无法从零搭建** | 共 | P0 | seq, track, asset, src_in/out, timeline_start, mode, shot_id | item_id、受影响项 |
| `place_item` | 只移动位置；与修剪解耦 | 共 | P0 | item_id, track, timeline_start, mode | 受影响项 |
| `trim_item` | 只改素材窗口；头 / 尾分别修剪 | 共 | P0 | item_id, edge, new_src_ms, ripple, scope | 新时长、受影响项 |
| `delete_item` | 删除片段；lift / ripple 两种意图 | 共 | P0 | item_id, mode, ripple_scope | removed、受影响项 |
| `ripple_delete_range` | 按时间范围跨轨删除（删停顿、去废段） | 共 | P0 | seq, ranges, track_ids, scope | 受影响项 |
| `close_gap` | 只闭合指定空隙，不动其他内容 | 共 | P1 | track_id, gap_start | 平移项 |
| `slip_item` | 位置对了但素材窗口早了 / 晚了 | 共 | P1 | item_id, delta_ms | 新 source in/out |
| `slide_item` | 片段位置不对，但前后切点要接上 | 共 | P1 | item_id, delta_ms | 前后受影响项 |
| `roll_edit` | 移动共同切点，总时长不变 | 共 | P2 | left_item, right_item, delta | 两段新时长 |
| `duplicate_item` | 复制段落做备选版本 | 共 | P1 | item_id, times, offset | 新 item |
| `replace_item_source` | 换条 / 换素材但保持结构 | 共 | P1 | item_id, asset, src_in/out, fit | 更新后的 item |
| `set_speed` | 变速 / 变速斜坡 / 倒放；会改变时长和后续位置 | 共 | P1 | item_id, rate, ramp, ripple | 新时长、受影响项 |
| `freeze_frame` | 定格补时长 / 强调瞬间 | 共 | P1 | item_id, at, duration | 新 item |
| `add_transition` | 叠化 / 擦除；需要前后 handle | 共 | P1 | left, right, type, duration | transition_id |
| `set_item_enabled` | 临时禁用片段但不删除 | 共 | P1 | item_id, enabled | 更新后的 item |
| `nest_sequence` | 长时间线需要段落嵌套 | 共 | P2 | seq, item_ids, name | nested seq |
| `group_items` | 逻辑分组，整体移动 / 启用 | 共 | P2 | item_ids | group_id |

### 4.4 轨道、联动与组织

| 名称 | 解决的具体问题 | 归属 | 优先级 | 关键参数 | 返回 |
| --- | --- | --- | --- | --- | --- |
| `add_track` / `remove_track` | 没有轨道管理，B-roll、字幕、音乐无处可放 | 共 | P0 / P1 | seq, type, index | track_id |
| `set_track_state` | 轨道不能锁定 / 静音 / 独奏 / 隐藏，容易误改 | 共 | P0 | track_id, locked/muted/solo/hidden | 更新后的轨道 |
| `link_items` / `unlink_items` | 不知道 A/V 是否联动；ripple 行为不可控；做不了 J/L cut | 共 | P0 | item_ids, link_type | linked_group_id |
| `set_av_offset` | 做 J/L cut 需要音频相对画面提前 / 延后 | 共 | P1 | item_id, offset_ms | 更新后的 linked group |
| `reorder_track` | 图层遮挡顺序不对 | 共 | P2 | track_id, new_index | 新顺序 |
| `create_collection` / `add_to_collection` | 过片后没有选择集，素材无法按叙事段落组织 | 共 | P2 | project_id, name, asset_ids | collection_id |
| `rate_asset` / `tag_asset` / `add_asset_note` | 过片的取舍和场记没有落点，隔天就忘 | 共 | P1 | asset_id, rating/tags/note | 更新后的素材 |

### 4.5 标记、评论、版本与审阅

| 名称 | 解决的具体问题 | 归属 | 优先级 | 关键参数 | 返回 |
| --- | --- | --- | --- | --- | --- |
| `add_marker` / `list_markers` / `update_marker` / `remove_marker` | 剪辑师靠标记标段落、待办、审阅点；没有标记就无法协作 | 共 | P1 | seq/item, time, name, color | marker_id |
| `add_comment` / `reply_comment` / `resolve_comment` / `list_comments` | 审阅反馈只能口头说，无法精确到时间码 | 共 | P1 | seq/item, time_range, text | comment_id |
| `create_version` / `list_versions` / `compare_versions` / `restore_version` | 只能线性覆盖，无法 A/B 对比、无法回到上一版 | 共 | P1 | seq, name, version_id | version_id |
| `approve_version` / `reject_version` | 审阅没有结论，流程无法推进 | 共 | P1 | version_id, note/reasons | 审批状态 |
| `get_timeline_diff` | Agent 不知道人类改了什么，无法安全重试 | 共 | P0 | seq, from_rev, to_rev | 结构 diff |
| `set_sequence_lock` | 审阅 / 导出期间 Agent 仍可写入，可能改坏已批准的版本 | 共 | P1 | seq, locked | revision |

### 4.6 并发、原子性与回退

| 名称 | 解决的具体问题 | 归属 | 优先级 | 关键参数 | 返回 |
| --- | --- | --- | --- | --- | --- |
| `get_project_context` | Agent 每次启动要多次查询才能拼出上下文 | 共 | P0 | project_id | 项目 / 序列 / 素材 / 故事板指针 / revision |
| `get_change_feed` | 人类改完后 Agent 不知道，继续基于旧基线写 | 共 | P0 | seq, since_revision | 变更列表（actor、op、旧值、新值） |
| `expected_revision` | 没有乐观并发，last-write-wins 会静默覆盖 | 共 | P0 | 每个写操作 | 冲突时返回 diff |
| `apply_edit_plan` | 多步编辑中途失败留下半成品 | 剪 | P0 | seq, steps, dry_run, idempotency_key | 原子结果或计划 |
| `checkpoint` / `restore_checkpoint` | Agent 长链条操作没有安全点；通用 undo 会撤销人类工作 | 剪 | P0 | session, name, scope | checkpoint_id |
| `idempotency_key` | 网络超时重试导致重复插入片段 | 共 | P0 | 每个写操作 | 幂等结果 |
| `begin_session` | 一次 Agent 工作的变更无法归组审阅 | 剪 | P1 | project_id, purpose | session_id |
| `list_capabilities` | Agent 不知道有哪些效果 / 转场 / 预设可用 | 共 | P0 | 域 / 目标类型 | 能力与参数 schema |

### 4.7 预览、校验与导出

| 名称 | 解决的具体问题 | 归属 | 优先级 | 关键参数 | 返回 |
| --- | --- | --- | --- | --- | --- |
| `render_preview` | 没有低码率预览，导演 / 客户无法快速看 | 共 | P0 | seq, range, quality, snapshot_revision | preview_id、状态 |
| `validate_timeline` | 空轨、重叠、缺失素材、黑场、时长偏差没人检查 | 共 | P0 | seq, policy | 问题列表 |
| `qc_report` | 成片黑场、冻帧、音画不同步、响度不合规 | 共 | P1 | export_id / seq | QC 报告 |
| `list_export_presets` | Agent 不知道平台预设，容易传错参数 | 共 | P1 | platform / resolution | 预设列表 |
| `cancel_export` / `list_exports` | 渲染错了无法取消；找不到之前的输出 | 共 | P1 | export_id / seq | 状态 / 历史 |
| `export_stills` | 封面 / 审阅静帧无法导出 | 共 | P1 | seq, times | 图片引用 |
| `export_subtitles` | 字幕只能烧录，无法交付 SRT / VTT | 共 | P1 | seq / track, format | 文件引用 |
| `export_sequence` | 无法交付 EDL / XML / AAF 给其他软件 | 共 | P2 | seq, format | 文件引用 |
| `export_audio` | 无法交付混音 / 分轨 | 共 | P2 | seq, range, format | 文件引用 |

### 4.8 五个最关键缺口

如果只能先补五件事，按顺序是：

1. **`add_item` + `place_item` / `trim_item` 的正交拆分。** 没有创建，后面全是空谈；没有正交拆分，Agent 无法精确控制“移动”和“修剪”。
2. **revision + `expected_revision` + `get_change_feed`。** 这是“人机共享同一份数据”的前提。没有它，Agent 越能干，越容易静默覆盖人类工作。
3. **故事板工具 + `shot_id` 溯源。** 没有它，导演 Agent 的产出无法被剪辑 Agent 消费，也无法验收。
4. **`apply_edit_plan` + `checkpoint` / `restore_checkpoint`。** 没有它，任何多步剪辑都可能留下半成品；Agent 也不敢做长链条操作。
5. **有界检索 + `evaluate_shot_fit` / `check_coverage`。** 没有它，Agent 要么选错素材，要么把整份分析 JSON 塞进上下文后失控。

### 4.9 P0 最小工具集

**导演 Agent（约 14 个）**

```text
get_project_context
list_assets
search_assets
get_asset
get_asset_segments
get_transcript
probe_asset
check_coverage
evaluate_shot_fit
map_shot_to_candidates
read_storyboard
create_storyboard
update_shot / update_storyboard
validate_storyboard
read_timeline(view=summary)     # 只读验收
```

**剪辑 Agent（约 25 个）**

```text
get_project_context
read_storyboard
read_timeline
search_assets
get_asset
get_asset_segments
get_transcript
probe_asset
create_sequence
add_track
set_track_state
add_item
place_item
trim_item
split_item
delete_item
ripple_delete_range
link_items
checkpoint
restore_checkpoint
apply_edit_plan
get_change_feed
render_preview
validate_timeline
list_capabilities
submit_export / track_export   # 产品闭环需要；纯剪辑阶段可后置
```

P1 再补：`slip_item` / `slide_item` / `roll_edit`、`add_transition`、`set_speed`、`set_transform`、`color_correct`、`analyze_loudness` / `normalize_loudness`、`transcribe_asset` / `generate_subtitles`、`add_marker` / `add_comment`、`create_version` / `compare_versions`、`qc_report`。

---

## 第五部分：操作描述（description）的写法规范

### 5.1 为什么剪辑场景的描述更难

普通 CRUD 工具的描述只需要说“改什么字段”。剪辑工具不行，因为：

- **同一个动作在剪辑语境里有不同意图。** “删除片段”可能是“不要这个镜头”，也可能是“这里留空等补拍”，还可能是“删掉但让后面跟上”。三者对应不同的 ripple 语义。
- **副作用是空间性的。** 改一个片段会改变后面所有片段的绝对时间、总时长、转场、字幕、标记。描述必须说清“谁动、谁不动”。
- **时间有多个基准。** 素材内时间、时间线时间、帧号。描述不说清，Agent 一定算错。
- **失败不是异常，是常态。** 锁定轨道、素材离线、切点落在转场上、ripple 会推动锁定轨——这些都需要“下一步怎么办”，而不是一句“操作失败”。

### 5.2 description 模板

建议每个工具的描述包含以下字段（可直接作为工具 schema 的 description 结构）：

```text
name:                 工具名，动词开头，稳定名词
summary:              一句话：动词 + 对象 + 结果。不要形容词。
when_to_use:          3~6 条典型剪辑意图，用剪辑师的语言
when_not_to_use:      容易误用的场景，并指向替代工具
context_in_editing:   这个动作在成片语境下意味着什么；它改变什么、不改变什么
prerequisites:        可检查的前置条件（序列未锁、轨道未锁、素材在线、revision 匹配）
parameters:           每个参数：类型、单位 / 时间基准、默认值、语义
side_effects:         显式列出：哪些对象会动、哪些不会动、总时长如何变化
returns:              新 ID、revision、affected_items、deltas、warnings
dry_run:              true 时返回什么（结构化 diff，不是 {ok:true}）
idempotency:          是否支持 idempotency_key；重复调用返回什么
failure_and_recovery: 错误码 → 含义 → 是否可重试 → 下一步动作
examples:             至少一个安全用法 + 一个边界用法
anti_patterns:        不要用它做什么；常见误解
```

写描述的七条硬规则：

1. **先写剪辑语义，再写参数。** 第一段必须回答“这在成片里意味着什么”，而不是“这个接口接收什么”。
2. **时间参数必须带单位和基准。** `at_ms` 是时间线时间还是素材时间？`new_src_ms` 是素材内时间？写不清楚就等于埋雷。
3. **副作用必须枚举“会动”和“不会动”。** 例如：“ripple 会移动同轨后续片段和 linked 音频；不会移动标记、评论、未 link 的字幕。”
4. **返回值必须够下一步用。** 至少返回新 ID、revision、affected_items。Agent 不应该为了拿新 ID 再读一次全量时间线。
5. **失败要写恢复动作。** 不只写错误码，要写“重新读时间线”“改用 lift”“请求用户解锁”这类可执行建议。
6. **复合工具必须返回计划。** 任何内部会 split / delete / ripple 的便捷工具，都要支持 `dry_run` 并返回逐步计划。
7. **不要用“智能”“自动优化”“根据需要”这类词。** Agent 会把它当成自由裁量权，而剪辑需要确定性。

### 5.3 示例一：`remove_item`

> 说明：这里保留你现有命名。如果采纳第三部分的建议，把 `remove_item` 换成 `delete_item`，语义不变。

```yaml
name: remove_item

summary: 从时间线上删除一个片段，并根据 mode 决定是否合拢空隙；不删除源素材。

when_to_use:
  - 用户明确说“去掉这个镜头 / 这一段”，且要的是时间线删除，不是隐藏
  - 故事板重排后，移除不再需要的镜头
  - 删除废条、重复条、误插入的片段
  - 删掉一个镜头并让后面内容跟上（mode=ripple）

when_not_to_use:
  - 只想让片段暂时不出现，之后可能恢复 → set_item_enabled(false)
  - 想删除素材库里的文件 → 本工具不触碰素材，也不存在素材删除工具
  - 想删除效果 / 轨道 / 标记 / 评论 → remove_effect / remove_track / remove_marker / resolve_comment
  - 想删掉一段静音但保留片段结构 → remove_silence（它会先切分再删区间）

context_in_editing: |
  remove 在剪辑语境中是“从成片里拿掉这个镜头”。它改变总时长和后续片段的相对关系：
  - mode=lift：留下空隙，后续片段不动。适合留白、等补拍、保留音乐节拍位置。
  - mode=ripple：后面的片段整体前移，闭合空隙。适合删废条、加快节奏。
  ripple 不是“只移动同一轨”。默认会带动 linked 音频；ripple_scope 决定是否影响其他轨。
  删除片段不等于删除素材：素材、分析结果、transcript 都保留，之后仍可重新插入。

prerequisites:
  - 序列未锁定（sequence.locked=false）
  - item 存在，且属于当前 sequence
  - item 所在轨道未锁定
  - mode=ripple 时，ripple_scope 覆盖的轨道均未锁定
  - expected_revision 与序列当前 revision 一致

parameters:
  item_id:
    type: string
    semantics: 要删除的时间线片段 ID；不接受“第几个片段”这类位置引用
  mode:
    type: enum[lift, ripple]
    default: lift
    semantics: lift=留空；ripple=合拢。默认保守，避免意外移动后续内容
  ripple_scope:
    type: enum[linked, track, all_tracks]
    default: linked
    semantics: 仅 mode=ripple 时有效。linked=只带联动组；track=整条轨道；all_tracks=所有同步轨
  expected_revision:
    type: integer
    semantics: 乐观并发版本号；不匹配时拒绝写入并返回 diff
  dry_run:
    type: boolean
    default: false
    semantics: true 时只返回将删除的快照、将移动的片段和时长变化，不落盘
  idempotency_key:
    type: string
    semantics: 重试安全；相同 key 的重复调用返回首次结果

side_effects:
  - 被删片段上的效果、关键帧、转场会被移除
  - 跨切点的转场会被裁掉或删除，并在 warnings 中报告
  - mode=ripple 时，受影响片段的 timeline_start 前移被删时长；总时长减少
  - linked 音频默认跟随视频一起删除；unlink 后可单独删除
  - 时间线标记、评论不会移动（它们锚定绝对时间）
  - 未 link 的字幕片段不会自动跟随；需要单独处理
  - 素材库、分析结果、transcript 不受影响

returns:
  removed_item: 被删片段快照（asset、source range、effects、shot_id），供人工核对和日志
  affected_items: [{item_id, old_start_ms, new_start_ms}]
  new_duration_ms: 新总时长
  duration_delta_ms: 变化量（负数）
  revision: 新版本号
  warnings: 例如“跨切点转场已移除”“锁定轨道未参与 ripple”

dry_run:
  returns: {would_remove, would_shift, duration_delta_ms, warnings}
  note: 不改变 revision，不写日志

idempotency:
  supported: true
  behavior: 相同 idempotency_key 的重复调用返回首次结果；item 已不存在时返回 already_removed=true

failure_and_recovery:
  ITEM_NOT_FOUND:
    meaning: item_id 不存在或不属于当前序列
    retryable: false
    recovery: 重新调用 read_timeline(view=items) 获取有效 ID；不要猜 ID
  REVISION_CONFLICT:
    meaning: 人类或其他 Agent 已修改序列，expected_revision 过期
    retryable: true
    recovery: 调用 get_change_feed(since_revision=expected_revision) 读取变更，重新规划后用新 revision 重试
  SEQUENCE_LOCKED:
    meaning: 序列处于审阅 / 导出锁定状态
    retryable: false
    recovery: 报告用户；不要尝试解锁；等待锁定解除
  TRACK_LOCKED:
    meaning: 目标片段所在轨道被锁定
    retryable: false
    recovery: 报告用户并请求解锁；或改用未锁定轨道上的等价操作
  RIPPLE_WOULD_MOVE_LOCKED_TRACK:
    meaning: ripple_scope 覆盖了锁定轨道，操作被整体拒绝，未发生部分写入
    retryable: false
    recovery: 改用 mode=lift；或缩小 ripple_scope=linked；或请用户解锁
  ITEM_ALREADY_GONE:
    meaning: 幂等重试时片段已不存在
    retryable: false
    recovery: 视为成功，继续后续步骤

examples:
  - 删掉一个镜头并让后面内容跟上：
    remove_item(item_id="item_12", mode="ripple", ripple_scope="linked",
                expected_revision=42)
  - 只留空，不移动后续内容：
    remove_item(item_id="item_12", mode="lift", expected_revision=42)
  - 先预演：
    remove_item(item_id="item_12", mode="ripple", ripple_scope="linked",
                dry_run=true, expected_revision=42)

anti_patterns:
  - 不要用 remove_item + place_item 手动模拟 ripple；直接用 mode=ripple，避免中间态
  - 不要在未读时间线的情况下按“第 3 个片段”猜测 ID
  - 不要用 remove_item 删除素材文件；它只作用于时间线
  - 不要假设 ripple 只影响同一轨道；默认 linked 组会跟随
```

### 5.4 示例二：`split_item`

```yaml
name: split_item

summary: 在指定时间点把一个片段切成左右两段，返回两段的 ID；总时长不变。

when_to_use:
  - 要在片段中间插入 B-roll / 转场 / 字幕卡
  - 要删掉片段中间的一段（先 split 再 delete 中间段）
  - 要对同一素材的前后两半分别调色 / 变速 / 加效果
  - 要把音频和画面在某一点分开处理（配合 unlink）

when_not_to_use:
  - 只是想改变片段长度 → trim_item（split 不会改变总时长）
  - 只想移动片段 → place_item
  - 想删掉一段静音 / 台词 → remove_silence / cut_by_transcript（它们内部会 split）
  - 切点正好在片段边界 → 不是 split，直接操作相邻片段

context_in_editing: |
  split 在剪辑语境中是“在这里下刀”。它创建一个新的切点，但不改变总时长。
  原始片段保留左半段和原 ID；右半段获得新 ID。这样 Agent 可以稳定地继续引用左半段。
  如果片段是 linked A/V，默认音视频一起切；unlink 后可以只切其中一条。
  如果切点落在转场中间，默认拒绝（SPLIT_ON_TRANSITION），因为转场需要前后 handle，
  强行切会把转场语义破坏。需要先 remove_transition 或移动切点。

prerequisites:
  - 序列未锁定；片段所在轨道未锁定
  - item 存在，且属于当前 sequence
  - at_ms 严格位于片段内部（不含首尾边界）
  - 若片段带转场，切点不能落在转场区间内
  - expected_revision 与序列当前 revision 一致

parameters:
  item_id:
    type: string
    semantics: 要切分的片段 ID
  at_ms:
    type: integer
    semantics: 切点。配合 basis 解释
  basis:
    type: enum[timeline, source]
    default: timeline
    semantics: timeline=时间线绝对时间；source=素材内时间。不传时按 timeline，避免歧义
  linked:
    type: boolean
    default: true
    semantics: true 时 linked 组内的音频 / 视频一起切；false 时只切目标片段
  transition_policy:
    type: enum[reject, remove]
    default: reject
    semantics: 切点落在转场上时，reject=报错；remove=先移除转场再切
  expected_revision:
    type: integer
    semantics: 乐观并发版本号
  dry_run:
    type: boolean
    default: false
  idempotency_key:
    type: string

side_effects:
  - 原片段变为左半段，保留原 item_id
  - 右半段创建为新 item，获得新 item_id
  - 总时长不变；后续片段位置不变（split 不 ripple）
  - 片段上的效果 / 关键帧按切点分配到两侧；跨切点的关键帧会被拆分
  - linked 音频默认一起切；不 linked 时只切目标
  - 时间线标记、评论不移动；它们锚定绝对时间
  - 切点处不会自动加音频交叉淡化；需要 add_audio_crossfade 单独处理

returns:
  left_item_id: 左半段 ID（通常等于原 item_id）
  right_item_id: 右半段新 ID
  left: {source_in_ms, source_out_ms, timeline_start_ms, timeline_end_ms}
  right: {source_in_ms, source_out_ms, timeline_start_ms, timeline_end_ms}
  revision: 新版本号
  warnings: 例如“关键帧已拆分”“linked 音频已同步切分”

dry_run:
  returns: {would_create, left, right, warnings}
  note: 不改变 revision

idempotency:
  supported: true
  behavior: 相同 idempotency_key 的重复调用返回首次的 left/right ID

failure_and_recovery:
  ITEM_NOT_FOUND:
    meaning: item_id 不存在
    retryable: false
    recovery: read_timeline 获取有效 ID
  SPLIT_POINT_OUTSIDE_ITEM:
    meaning: at_ms 不在片段内部，或恰好等于首尾边界
    retryable: true
    recovery: 读取片段范围后修正 at_ms；边界情况改用 trim_item 或操作相邻片段
  SPLIT_ON_TRANSITION:
    meaning: 切点落在转场区间，转场无法安全拆分
    retryable: true
    recovery: 移动 at_ms 到转场外；或先 remove_transition，再 split，再按需重建转场
  SOURCE_RANGE_EXCEEDED:
    meaning: basis=source 时，切点超出素材实际可用范围
    retryable: false
    recovery: 用 get_asset_segments 确认素材可用区间
  TRACK_LOCKED:
    meaning: 轨道被锁定
    retryable: false
    recovery: 请求用户解锁
  REVISION_CONFLICT:
    meaning: 序列已被修改
    retryable: true
    recovery: get_change_feed + 重新规划

examples:
  - 在时间线 8200ms 处切：
    split_item(item_id="item_31", at_ms=8200, basis="timeline",
               linked=true, expected_revision=43)
    # → { left_item_id:"item_31", right_item_id:"item_32", revision:44 }
  - 在素材内 5000ms 处切：
    split_item(item_id="item_31", at_ms=5000, basis="source",
               linked=true, expected_revision=43)
  - 预演切点：
    split_item(item_id="item_31", at_ms=8200, basis="timeline",
               dry_run=true, expected_revision=43)

anti_patterns:
  - 不要用 split_item + delete_item 模拟 trim_item；会多出一个切点和一次 ripple
  - 不要用 split_item 改变片段长度；它不改变总时长
  - 不要猜测 at_ms；先 read_timeline 拿到 item 的 source / timeline 范围
  - 不要在转场中间硬切；先处理转场
  - 不要假设 split 会自动加音频交叉淡化；切点可能爆音
```

### 5.5 错误码与恢复语汇

| 错误码 | 含义 | 可重试 | 建议恢复动作 |
| --- | --- | --- | --- |
| `ITEM_NOT_FOUND` | 片段不存在或不属于当前序列 | 否 | 重新 `read_timeline` 取有效 ID |
| `TRACK_NOT_FOUND` | 轨道不存在 | 否 | 重新 `read_timeline` 取轨道 |
| `SEQUENCE_LOCKED` | 序列被锁定 | 否 | 报告用户，等待解锁 |
| `TRACK_LOCKED` | 轨道被锁定 | 否 | 请求解锁或换轨 |
| `REVISION_CONFLICT` | 版本号过期 | 是 | `get_change_feed` + 重新规划 |
| `IDEMPOTENT_REPLAY` | 相同幂等键已执行 | 否 | 视为成功，读首次结果 |
| `INVALID_TIME_RANGE` | start >= end 或越界 | 是 | 修正范围 |
| `SOURCE_RANGE_EXCEEDED` | 超出素材可用范围 | 否 | `get_asset_segments` 确认区间 |
| `SPLIT_POINT_OUTSIDE_ITEM` | 切点不在片段内部 | 是 | 修切点；边界改用 trim |
| `SPLIT_ON_TRANSITION` | 切点落在转场 | 是 | 移动切点或先移除转场 |
| `RIPPLE_WOULD_MOVE_LOCKED_TRACK` | ripple 会推动锁定轨 | 否 | 改 lift / 缩小 scope / 请求解锁 |
| `ASSET_OFFLINE` | 素材文件不可用 | 否 | `relink_asset` 或报告用户 |
| `ANALYSIS_NOT_READY` | 素材分析未完成 | 是 | 轮询 `ensure_asset_analysis` 状态 |
| `TRANSCRIPT_NOT_READY` | 转写未完成 | 是 | 轮询 `transcribe_asset` 状态 |
| `UNSUPPORTED_EFFECT` | 效果类型不存在 | 否 | `list_effect_catalog` 查可用效果 |
| `EFFECT_PARAM_OUT_OF_RANGE` | 参数越界 | 是 | 读 schema 修正参数 |
| `INSUFFICIENT_HANDLE` | 转场 / 变速缺少前后余量 | 否 | 缩短转场或改用其他镜头 |
| `EXPORT_IN_PROGRESS` | 同一序列已有导出 | 否 | `track_export` 或 `cancel_export` |
| `EXPORT_SNAPSHOT_STALE` | 快照 revision 已过期 | 是 | 重新 `validate_timeline` 后提交新快照 |
| `SUBTITLE_OVERFLOW` | 字幕超出安全区 / 阅读速度 | 是 | 调整断句 / 样式 |

### 5.6 description 反模式

| 反模式 | 为什么有害 | 改法 |
| --- | --- | --- |
| “智能地调整片段” | Agent 无法判断“智能”的标准 | 写具体参数和判定规则 |
| “自动优化音频” | 不知道优化目标（响度？峰值？降噪？） | 拆成测量 + 目标值 + 限制器 |
| `ripple: true` 不说明范围 | 副作用不可预测 | 枚举 mode + scope，并列出受影响对象 |
| 不写时间基准 | Agent 把素材时间当时间线时间 | 参数名带 `_ms` + `basis` |
| 不返回新 ID | Agent 无法继续操作切分后的片段 | 固定返回 left/right 或 created IDs |
| 失败只写“操作失败” | Agent 只能盲目重试 | 错误码 + 可重试性 + 下一步 |
| 把 UI 手势写进描述 | Agent 会试图“拖拽” | 描述数据语义，不描述交互 |
| 声称幂等但没有 key | 重试会重复插入 | 明确 `idempotency_key` 语义 |
| 工具名 `manage_*` / `process_*` | 职责不清，Agent 难以选择 | 用明确动词：add / place / trim / split / delete |
| 复合工具隐藏内部步骤 | 失败后无法定位，无法预演 | 返回 plan，支持 dry_run |

---

## 附录 A：面向操作的 Timeline 数据模型

不讨论存储实现，只定义操作语义需要的最小字段。

```text
Sequence {
  id, project_id, name,
  fps, resolution, sample_rate, color_space,
  duration_ms, revision, locked
}

Track {
  id, sequence_id, type(video|audio|subtitle|overlay),
  index, name,
  locked, muted, solo, hidden, sync_locked
}

Item {
  id, sequence_id, track_id, asset_id,
  source_in_ms, source_out_ms,          # 素材内时间，半开区间
  timeline_start_ms,                     # 时间线绝对时间
  timeline_end_ms,                       # 派生：start + (source_out-source_in)/speed
  speed, enabled,
  linked_group_id,                       # A/V 联动组
  shot_id,                               # 故事板溯源
  effects[], transitions[],
  provenance { created_by, rationale, deviation_reason }
}

Marker  { id, sequence_id, item_id?, time_ms, name, color, note }
Comment { id, sequence_id, item_id?, time_range, text, author, status }
Version { id, sequence_id, name, snapshot_revision, created_by, created_at }
Checkpoint { id, session_id, sequence_id, name, snapshot_revision, scope }
Export  { id, sequence_id, preset, range, snapshot_revision, status, output_ref }
```

三条不变量：

1. `timeline_end_ms = timeline_start_ms + round((source_out_ms - source_in_ms) / speed)`。
2. 所有时间半开区间，默认吸附到 `1000/fps` 的帧网格。
3. `revision` 每个序列单调递增；任何写操作成功都 +1；失败不改变 revision。

## 附录 B：命名与单位约定

| 约定 | 规则 |
| --- | --- |
| 时间参数 | 一律 `_ms` 后缀；需要帧时用 `_frame`；不要混用 |
| 时间基准 | 素材内时间用 `source_*`；时间线用 `timeline_*`；切点用 `at_ms` + `basis` |
| ID | 不透明字符串；禁止位置引用（“第 3 个片段”） |
| 创建 | `add_*`（item / track / effect / marker / comment） |
| 位置 | `place_item`，不用 `move_item`（move 暗示拖拽） |
| 修剪 | `trim_item`（改素材窗口）、`slip_item`（换窗口不改位置）、`slide_item`（改位置联动前后）、`roll_edit`（移共同切点） |
| 删除 | `delete_item`（片段）、`remove_*`（效果 / 轨道 / 标记 / 评论） |
| 更新 | `set_*` 只用于标量 / 配置；结构变化用专门动词 |
| 复合 | `apply_edit_plan` 或带 `dry_run` 的领域复合工具 |
| 版本 | 每个写操作接受 `expected_revision`，返回新 `revision` |
| 角色 | `actor = human / director_agent / editor_agent`，写入 change feed |

## 附录 C：原清单 → 建议清单迁移索引

| 原条目 | 建议 |
| --- | --- |
| `read_timeline` | 保留，增加有界视图 / revision / gaps / linked groups |
| `move_item` | → `place_item` |
| `set_item_timing` | → `place_item` + `trim_item` |
| `split_item` | 保留，补 `basis` / `linked` / 转场策略 / 返回双 ID |
| `remove_item` | → `delete_item`（mode + scope）+ `ripple_delete_range` |
| `dry_run` | → 所有写操作的标准参数 |
| `transcribe_clip` | → `transcribe_asset` |
| `apply_transcripts` | → `generate_subtitles` |
| `cut_by_transcript` | 保留为复合工具，必须返回计划 + 支持 dry_run |
| `detect_pauses` | → `detect_silence`，优先复用 VAD |
| `remove_pauses` | → `remove_silence`，复合 + 原子计划 |
| `normalize_audio` | → `analyze_loudness` + `set_gain` + `normalize_loudness` + `limit_peaks` |
| `analyze_audio` | → `analyze_loudness` / `detect_silence` / `detect_beats`；事件走检索 |
| `add_layer` | 移除 → `add_track` + `place_item` + `set_transform` |
| `set_keyframe` / `set_param_track` | → `set_effect_param` |
| `apply_effect` | → `add_effect`（返回 `effect_id`） |
| `analyze_clip` | 移除 → `get_asset_segments` / `ensure_asset_analysis` |
| `browse_assets` | → `list_assets` + `search_assets` |
| `inspect_asset` | → `get_asset` + `probe_asset` + `get_asset_segments` |
| `preview_timeline` | → `render_preview` + `validate_timeline` |
| `begin_agent_session` | 保留，明确不加锁、只做变更归组 |
| `checkpoint` | 保留，明确快照范围（不含视图 / 评论 / 导出） |
| `list_changes` | → `get_change_feed` |
| `submit_export` | 重构：preset / range / burn_subtitles / snapshot_revision / idempotency_key |
| `track_export` | 保留，补 progress / stage / output_ref / error |

---

> 本文的优先级与归属是设计建议，不是实现承诺。真正落地时，建议先实现第四部分 4.9 的 P0 工具集，用两个真实视频跑通“故事板 → 粗剪 → 预览 → 导出”闭环，再按 P1 补齐精剪、音频、字幕与审阅。