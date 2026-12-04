# 导演 Agent 设计（v1 · 已实现并接入前端）

实现位置：`backend/app/agents/director/`（状态机、契约、校验、兜底、模型适配）、`backend/app/services/director_index.py`（从数据库汇总项目素材与分析结果）、`backend/app/services/director_service.py`（持久化、后台执行、进度）与 `frontend/src/views/ProjectDetailView.vue`（启动、轮询、方案展示）。前端只提交需求与目标时长，`index` 由后端从项目当前 active 分析结果生成。

链路：`素材理解 → index → 导演（本文）→ 详细剪辑脚本 → 剪辑`。导演只接收上游交付的 index，只向剪辑 Agent 交付一份 `director_plan.json`；上下游各自如何产出与执行，不在本文范围。

**定位一句话**：把 index 里的素材概括细化成可直接执行的镜头级剪辑脚本。它不碰像素、不碰文件路径、不调 FFmpeg，输入是结构化概括 + 用户意图，输出是结构化决策。

---

## 0. 成片定位

**横屏长视频，目标时长 10 分钟（600000 ms）**。下文所有默认值、状态机时限与生成方式都按这一形态设定：镜头以秒级为单位、按幕组织、分批生成。

| 维度 | 取值 |
| --- | --- |
| 输入 | 上游交付的 **1 份 index**（全素材的简略概括，整份内联） |
| 输出 | `director_plan.json`（详细剪辑脚本） |
| 画幅 | `16:9`，输出 1920×1080 |
| 时长 | 默认 600000 ms，允许 ±5%（±30 s） |
| 结构 | 4–6 幕 / 章节，每幕独立生成镜头 |
| 镜头节奏 | 单镜头 2–30 s，全片 ≤ 150 个镜头 |
| 配乐 | 按幕多段 cue 覆盖全片，原声与配乐混音 |

---

## 1. 职责边界

| 做 | 不做 |
| --- | --- |
| 读 index，理解用户需求 | 读视频、抽帧、看画面 |
| 定叙事结构、选段、顺序、每个镜头多长 | 执行剪辑、生成时间线文件、渲染 |
| 决定转场、字幕文案与出现时机、音乐段落 | 生成音乐/字体素材本身 |
| 把每个决策挂回 index 里的证据条目 | 编造 index 里不存在的场景或对白 |
| 自检并输出 warnings | 静默降级（降级必须显式标注） |

**唯一硬约束：可回溯**。任何 shot 都要带 `evidence_refs`，指向 index 中真实存在的 `scene_id` / `moment_id` / `utterance_id`；`source.media_id` 必须是 index 素材清单里的一个。做不到就不许写。

---

## 2. Agent 状态机

### 2.1 状态表（11 态）

| 状态 | 含义 | 进入动作 | 允许停留上限 |
| --- | --- | --- | --- |
| `queued` | 作业已创建，等待 worker | 写 DB + 事件 `job.created` | 5 min |
| `loading` | 加载并校验 index 与素材清单 | 校验 `schema_version`、index 非空、素材清单齐 | 90 s |
| `briefing` | 把自然语言需求解析成结构化 brief | 一次 LLM 调用（可跳过） | 60 s |
| `planning` | 定章节结构（幕划分 + 每幕证据范围） | LLM，输出 `story.acts[]` | 180 s / 次 |
| `scripting` | 按幕循环细化到镜头级（in/out、转场、字幕、音乐） | 每幕一次 LLM，逐幕写 checkpoint；全部幕完成后统一重编 `shot_id` | 180 s / 幕 |
| `validating` | 确定性校验（不调模型） | 跑规则集 R01–R14 | 10 s |
| `repairing` | 带着错误清单定向修复（只重跑出错的幕） | LLM，输入 = 该幕输出 + 该幕错误列表 | 240 s / 次 |
| `awaiting_review` | 等人确认（可选，`policy.hitl=true` 时启用） | 写 `plan.pending.json`，前端展示 | 24 h |
| `completed` | 方案可用，交付剪辑 Agent | 写 `plan.v1.json` + `plan.latest.json` | — |
| `failed` | 失败，附带错误码与已产出部分 | 写 error + 事件 | — |
| `cancelled` | 用户取消 | 在下一个步骤边界退出 | — |

`validating` 与 `repairing` 是唯一的回边；`awaiting_review` 被打回时回到 `planning`（带反馈）。其余一律单向，禁止跳跃（例如 `loading` 不能直接到 `scripting`）。

**`scripting` 内部的按幕循环不产生新的状态迁移**：worker 在该状态内遍历 `story.acts[]`，逐幕调用模型、逐幕落 checkpoint，全部完成后一次性进入 `validating`。10 分钟片长的镜头表被切成 4–6 份，单次 LLM 输出始终控制在可稳定解析的规模。

### 2.2 迁移表

| From | 事件 / 守卫 | To | 说明 |
| --- | --- | --- | --- |
| `queued` | `START` | `loading` | worker 抢占，写 `attempts+1` |
| `loading` | `LOADED`（schema 匹配 + index 非空 + 素材清单齐） | `briefing` | 缺任一项按 fatal 处理 |
| `loading` | `SOURCE_TOO_SHORT` 且 `short_source_action=fail_fast` | `failed` | `E102` |
| `loading` | `SOURCE_TOO_SHORT` 且 `short_source_action=clamp_to_source` | `briefing` | `target_duration_ms` 夹到素材总长，写 `warnings[]` |
| `loading` | `LOAD_ERROR` 且 `retry<2` | `loading` | 指数退避 2s / 6s |
| `loading` | `LOAD_ERROR` 且 `retry=2` | `failed` | `E101` |
| `briefing` | `BRIEF_READY` | `planning` | |
| `briefing` | `BRIEF_AMBIGUOUS` | `planning` | 用默认值补齐，写 `warnings[]`，**不阻断** |
| `planning` | `STRUCTURE_READY` | `scripting` | |
| `planning` | `MODEL_RETRYABLE` 且 `retry<2` | `planning` | 429 / 5xx / 超时 |
| `planning` | `MODEL_FATAL` 或预算耗尽 | `failed` | `E201` / `E401` |
| `scripting` | 幕完成且还有下一幕 | `scripting` | 状态内循环，写 `acts/{act_id}.json`，**不写迁移事件**；进度靠 checkpoint 而非 `director_events` |
| `scripting` | 全部幕完成 + 拼装重编号 | `validating` | 从 `acts/*.json` 合并、统一重编 `shot_id` |
| `scripting` | `MODEL_RETRYABLE` 且 `retry<2` | `scripting` | 仅重试当前幕，已完成幕不动 |
| `scripting` | `MODEL_FATAL` | `failed` | `E202`，已完成幕的 checkpoint 保留可续跑 |
| `validating` | `VALID` 且 `hitl` | `awaiting_review` | |
| `validating` | `VALID` 且 `!hitl` | `completed` | |
| `validating` | `INVALID` 且 `repair<2` | `repairing` | 传完整错误列表 |
| `validating` | `INVALID` 且 `repair=2` | `awaiting_review` / `completed` | 用**降级方案**兜底，标 `degraded=true`、`E301` |
| `repairing` | `REPAIRED` | `validating` | 不允许 repairing→repairing |
| `awaiting_review` | `APPROVED` | `completed` | 记录 reviewer + 时间 |
| `awaiting_review` | `REJECTED` 且 `revision<2` | `planning` | 反馈并入 brief |
| `awaiting_review` | `REJECTED` 且 `revision=2` | `failed` | `E501`，保留最后方案 |
| `awaiting_review` | 超 24h 无响应 | `completed` | 按 `policy.review_timeout_action`（默认自动通过） |
| 任意 | `CANCEL` | `cancelled` | 协作式取消：只在幕边界生效 |
| 任意 | `TIMEOUT`（整体 45 min） | `failed` | `E601`；长片按幕生成，5 幕 × 180 s ≈ 15 min 模型时间 + 重试余量 |

### 2.3 不变量（invariants）

1. **幂等**：`input_hash = sha256(index.generated_at_utc + index_hash + intent.raw_text + 归一化 params + plan_schema_version)`。上游重跑分析导致 index 变化时 hash 必变，不能复用旧方案。同 hash 已有 `completed` 作业则直接复用。
2. **事件可重放**：每次迁移追加 `director_events`，`seq` 单调递增；任意状态可由事件流重建。
3. **断点续跑（幕级粒度）**：`planning` 写 `structure.json`；`scripting` **每完成一幕**写 `acts/{act_id}.json`。进程崩溃后从最后一个完成的幕继续，已付过费的幕不重跑。校验失败修复时只重跑报错的幕，其余幕原样复用。
4. **成本硬上限**：累计 `cost_usd > budget.max_cost_usd`（默认 1.20，按 4–6 幕多次调用计）立即停，走降级或 `failed(E401)`。
5. **不静默降级**：任何 fallback 必须写 `degraded=true` + `degrade_reason`，前端要能显示。
6. **可取消**：每个耗时步骤前检查取消标记，已写产物保留但标记 `cancelled`。

### 2.4 降级方案（fallback）

当模型反复给不出合法 JSON，不允许"什么都不返回"。按 index 里的场景条目拼一个确定性粗剪：

1. 按 `story.acts[]` 把全片切成同等数量的时间窗，`index.scenes` 按 `span.start_ms` 归到对应窗。
2. 每个时间窗内按 `narrative_role` 排序（开场 → 发展 → 高潮 → 结尾 → 其他），优先取 `highlight=true` 的场景中心，每段 `min(scene.duration, max_shot_ms)`。
3. 相邻镜头默认硬切，不加字幕、不加音乐（`audio_plan.mode="native_only"`）。
4. 单幕凑不满 `target_ms` 时按时间窗顺序补该窗内下一场景；全片仍不足则按 `policy.short_source_action` 处理，禁止靠复制镜头灌满时长。
5. `degraded=true`，`warnings` 写明"由规则兜底生成，仅供预览"。

---

## 3. IN 格式（DirectorInput）

### 3.1 结构

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `schema_version` | string | ✓ | 固定 `"1.0"` |
| `job_id` | string | ✓ | `job_<12hex>` |
| `project_id` | string | ✓ | 现有 `project_<12hex>` |
| `index` | object | ✓ | 上游交付的全素材简略概括，**整份内联**，见 3.5 |
| `intent` | object | ✓ | 见 3.2 |
| `constraints` | object | ✓ | 见 3.3 |
| `policy` | object | ✓ | 见 3.4 |

素材清单（各 `media_id` 与时长、画幅）从 index 读取，不单独作为顶层字段传入。导演只拿元数据，不拿任何文件路径。

### 3.2 `intent`（用户意图，输入侧唯一的主观信息）

| 字段 | 类型 | 默认 | 说明 |
| --- | --- | --- | --- |
| `raw_text` | string | — | 用户原话，如"把这批夜市素材剪成 10 分钟横屏纪录片感的片子，按时间顺序讲完一晚" |
| `target_duration_ms` | int | 600000 | 目标时长 10 分钟，允许 ±5%（±30 s） |
| `must_keep` | string[] | `[]` | 必须保留的内容描述（关键词，非 ID） |
| `must_avoid` | string[] | `[]` | 必须删掉的内容（如"不要展示食物的那段"） |
| `platform` | enum | `"generic"` | `bilibili` / `youtube` / `generic` / `douyin`（长片默认 `generic`） |
| `aspect_ratio` | enum | `"16:9"` | `16:9` / `9:16` / `1:1` |
| `language` | enum | `"zh"` | 字幕语言 |
| `style_hint` | string[] | `[]` | 风格倾向：`documentary` / `cinematic` / `vlog` / `observational`；`fast_cut` 与长片默认节奏冲突，需显式指定 |
| `music` | enum | `"auto"` | `auto` / `none` / `library` |

**briefing 的产出**不是新格式，而是把上表**补齐并归一**：模糊字段填默认值，`style_hint` 去重，`target_duration_ms` 夹到 `[60000, 1800000]`，`target_acts` 夹到 `[4, 6]`，并把用户的自然语言要求抽成 `must_keep/must_avoid` 的关键词列表。所有补齐动作写进 `brief.assumptions[]`，让人能看见系统替他做了哪些决定。

### 3.3 `constraints`（工程约束，由后端给，用户不可见）

| 字段 | 默认 | 说明 |
| --- | --- | --- |
| `min_shot_ms` | 2000 | 单镜头下限；横屏长片镜头要站得住，低于 2 s 视为抖动 |
| `max_shot_ms` | 30000 | 单镜头上限；纪录片式长镜头可放宽到 45 s |
| `max_shots` | 150 | 全片镜头总数上限 |
| `target_acts` | 5 | 目标幕数（4–6），也等于 `scripting` 的模型调用次数 |
| `max_shots_per_act` | 40 | 单幕镜头上限，保证单次 LLM 输出可稳定解析 |
| `max_subtitle_chars` | 24 | 单条字幕字数（16:9 横向空间比竖屏宽） |
| `allow_speed_change` | true | 是否允许变速（0.5×–2×） |
| `allow_reframe` | true | 是否允许裁切/推拉（统一不同素材画幅、构图微调） |
| `max_cost_usd` | 1.20 | 单作业成本上限（按幕多次调用） |
| `max_repair_attempts` | 2 | 修复轮次上限 |

这组默认值绑定「10 分钟 / 16:9 / 横屏长片」这一形态，不是通用常数。由后端按项目传入、可覆盖，校验器 R03 / R08 / R11 读的是传入值。

长片有两个硬约束，短片不会遇到：

- **单次输出规模**：150 个镜头一次性让模型吐 JSON 会撞上输出 token 上限并被截断。按幕拆分是刚需，不是优化。
- **素材总时长**：`loading` 检查 index 素材清单里 `Σ duration_ms ≥ target_duration_ms`。不足时按 `policy.short_source_action` 处理：`fail_fast` 直接 `failed(E102)`；`clamp_to_source` 把目标时长夹到素材总长并写 `warnings[]`。两种情况都**禁止复制镜头凑时长**。

### 3.4 `policy`

| 字段 | 默认 | 说明 |
| --- | --- | --- |
| `hitl` | false | 是否要人工确认（true 时走 `awaiting_review`） |
| `dry_run` | false | 只到 `validating` 就停，用于联调 |
| `narrative_preset` | `"chronological"` | `auto` / `three_act` / `chronological` / `chaptered` / `hook_first`；长片默认按时间线分章 |
| `short_source_action` | `"fail_fast"` | 素材总时长不足：`fail_fast`（报错）/ `clamp_to_source`（成片缩到素材总长并写 warning） |
| `review_timeout_action` | `"auto_approve"` | 人工超时后的行为 |

### 3.5 index 的用法

index 的具体字段由上游定义，本文只约定导演**如何消费**它。导演从中读取：

- **素材清单**：`media_id`、时长、画幅、帧率
- **场景条目**：`scene_id`、时间区间、简述、`narrative_role`、是否 `highlight`
- **高光瞬间**：`moment_id`
- **台词摘要**：`utterance_id`
- **全局统计与 facets**、以及 `truncated` / `generated_at_utc` 等元信息

消费规则：

1. index 整份内联进 prompt，`generated_at_utc` 参与 `input_hash`。
2. `evidence_refs` **原样引用 index 里的 ID**，不拼接、不推断；查不到就报错，**禁止猜**。
3. `shots[].source.in_ms/out_ms` 是**各素材内的局部毫秒**；成片全局时间轴由 shots 顺序累加得到，两套时间不要混用。
4. `index.truncated=true` 时写 `warnings[]`，提示证据可能不完整，并在 `self_check` 里检查幕划分是否只覆盖了部分素材。
5. 导演不获取 index 之外的任何证据。需要比 index 更细的信息时，以现有粒度为准，在 `warnings[]` 里标注"证据粒度不足"，不得虚构细节。

---

## 4. OUT 格式（DirectorPlan）

### 4.1 顶层

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `schema_version` | string | `"1.0"`，与 IN 独立演进 |
| `job_id` / `project_id` | string | 原样回传 |
| `status` | enum | `ok` / `degraded` |
| `degraded_reason` | string\|null | `status=degraded` 时必填 |
| `brief` | object | 归一后的 intent（含 `assumptions[]`） |
| `story` | object | 叙事骨架（见 4.2） |
| `shots` | array | 镜头表（见 4.3），**核心产物** |
| `audio_plan` | object | 见 4.4 |
| `text_plan` | object | 见 4.5 |
| `render_spec` | object | 见 4.6 |
| `self_check` | object | 见 4.7 |
| `provenance` | object | 模型、版本、tokens、成本、耗时、尝试次数、`input_hash`、`index_hash` |

### 4.2 `story`

```json
{
  "structure": "chaptered",
  "logline": "从出摊到收摊，按时间顺序讲完夜市这一晚。",
  "acts": [
    {"act_id": "act_1", "purpose": "出摊与备料", "target_ms": 100000, "media_ids": ["media_01"], "scene_ids": ["scene_0001"]},
    {"act_id": "act_2", "purpose": "第一波客人", "target_ms": 130000, "media_ids": ["media_01", "media_02"], "scene_ids": ["scene_0004"]},
    {"act_id": "act_3", "purpose": "忙碌高峰", "target_ms": 150000, "media_ids": ["media_02"], "scene_ids": ["scene_0007"]},
    {"act_id": "act_4", "purpose": "收摊前的闲聊", "target_ms": 140000, "media_ids": ["media_03"], "scene_ids": ["scene_0011"]},
    {"act_id": "act_5", "purpose": "收灯与尾声", "target_ms": 80000, "media_ids": ["media_03"], "scene_ids": ["scene_0015"]}
  ]
}
```

`structure` 取值：`chaptered` / `chronological` / `three_act` / `hook_first` / `montage`；长片默认 `chaptered`。`acts[].target_ms` 之和必须落在目标时长的 ±5%。`media_ids` 声明该幕可用哪几个素材，`scene_ids` 声明该幕的主要证据范围。

### 4.3 `shots[]`（一个镜头一条）

| 字段 | 类型 | 必填 | 规则 |
| --- | --- | --- | --- |
| `shot_id` | string | ✓ | `shot_0001` 起，1-based，连续不跳号（按幕生成时用幕内临时号，拼装时统一重编） |
| `act_id` | string | ✓ | 必须存在于 `story.acts`，且该幕 `media_ids` 包含本镜头的 `media_id` |
| `source` | object | ✓ | `{media_id, in_ms, out_ms}`，`0 ≤ in < out ≤ 该 media 的 duration_ms`；**`in/out` 是素材内局部时间，不是成片时间轴** |
| `role` | enum | ✓ | `hook` / `build` / `turn` / `payoff` / `outro` |
| `purpose` | string | ✓ | 一句话说明这场戏在干什么，≤ 40 字 |
| `evidence_refs` | object | ✓ | `{scene_ids:[], moment_ids:[], utterance_ids:[]}`，至少一个非空 |
| `speed` | float | | 0.5–2.0，默认 1.0；`allow_speed_change=false` 时必须为 1.0 |
| `transition_in` | enum | | `cut` / `fade` / `dissolve` / `whip`，默认 `cut` |
| `transition_ms` | int | | 0–800，`cut` 时必须 0 |
| `framing` | object | | `{mode: "original"|"crop_center"|"kenburns", scale: 1.0-1.5}` |
| `subtitle` | object\|null | | `{text, style, position, in_offset_ms, out_offset_ms}` |
| `audio` | object | | `{keep_native: bool, native_gain_db, music_cue_id: string\|null, duck_db}` |
| `confidence` | float | ✓ | 0–1，模型自评；< 0.5 的镜头必须写 `uncertain_reason` |
| `uncertain_reason` | string | | 低置信时的原因 |

示例：

```json
{
  "shot_id": "shot_0003",
  "act_id": "act_2",
  "source": {"media_id": "media_02", "in_ms": 16400, "out_ms": 28600},
  "role": "build",
  "purpose": "展示备料与出餐的连续动作",
  "evidence_refs": {"scene_ids": ["scene_0004"], "moment_ids": ["moment_0003"], "utterance_ids": ["uttr_0006", "uttr_0007"]},
  "speed": 1.0,
  "transition_in": "dissolve",
  "transition_ms": 300,
  "framing": {"mode": "kenburns", "scale": 1.04},
  "subtitle": {"text": "出摊前先把料备齐", "style": "caption_bottom", "position": "bottom", "in_offset_ms": 400, "out_offset_ms": -200},
  "audio": {"keep_native": true, "native_gain_db": 0, "music_cue_id": "cue_02", "duck_db": -8},
  "confidence": 0.82
}
```

### 4.4 `audio_plan`

| 字段 | 说明 |
| --- | --- |
| `mode` | `native_only` / `music_over` / `music_only` / `ducked_mix` |
| `music_cues[]` | `{cue_id, asset_id, act_id, in_ms, out_ms, gain_db, fade_in_ms, fade_out_ms, mood}`，**成片全局时间轴** |
| `native_policy` | `{keep_dialogue: bool, mute_original: bool, normalize_lufs: number}` |
| `silence_ranges[]` | 明确要静音的区间 `{start_ms, end_ms, reason}` |

`music_cues[].asset_id` 指向素材库曲目，由后端映射到真实 ID；导演只说"要什么情绪的曲子 + 用哪一段"，不负责选文件。

**长片配乐约束**：曲库单曲多为 3–4 分钟，覆盖不了 10 分钟。导演按幕给多段 cue，相邻 cue 用 `fade_out_ms` / `fade_in_ms` 交叉淡入淡出；同一曲目可在不同幕复用（换段落或循环），但必须在 `mood` 里说明意图。`native_only` 模式下 `music_cues` 必须为空。多素材时 `native_policy.normalize_lufs` 是全局目标，各素材原声响度差异由下游逐段归一化。

### 4.5 `text_plan`

| 字段 | 说明 |
| --- | --- |
| `title` | 标题文案（≤ 20 字） |
| `chapter_cards[]` | 章节卡 `{act_id, text, in_ms, out_ms}`，长片分章时每幕一张（可空） |
| `subtitles[]` | `{text, shot_id, in_offset_ms, out_offset_ms, style}`，必须落在对应 shot 区间内 |
| `lower_thirds[]` | 下三分之一信息条 `{text, in_ms, out_ms}`，全局时间轴 |
| `hashtags[]` | 平台标签（仅 bilibili/douyin 用） |

字幕硬规则：单条 ≤ `max_subtitle_chars`（默认 24 字）；相邻两条间隔 ≥ 300 ms；不得整段照抄 transcript（`text_plan.subtitles[].text` 与 `utterance.text` 完全相同的比例 > 70% 时给 warning，提示"像流水账字幕"）。开场由 `chapter_cards[]` 章节卡承担。

### 4.6 `render_spec`

`{width, height, fps, video_codec, audio_codec, bitrate_kbps, total_duration_ms, aspect_ratio}`。横屏默认 `1920×1080` / `16:9`，`fps` 取主素材帧率（多素材不一致时由下游统一到 25 或 30），`bitrate_kbps` 建议 8000–12000。

`total_duration_ms` 必须等于 `Σ shots[i].duration × speed 倒数 - Σ transition_ms`，误差 0 ms（由校验器算，导演给的只作参考，**以校验结果为准**）。`shots[].source.in_ms/out_ms` 是各素材的局部时间，成片时间轴由 shots 顺序累加得到，两者不要混用。

### 4.7 `self_check`

| 字段 | 说明 |
| --- | --- |
| `coverage` | 实际用到素材时长 / index 素材清单总时长 |
| `media_balance` | 各素材被用到的时长占比，全片只用了一个素材时写 warning |
| `highlights_used` | 用到的高光 moment 占全部 highlight 的比例 |
| `act_balance` | 各幕实际时长 / `target_ms` 的偏差，> ±15% 写 warning |
| `warnings[]` | 结构化的自我怀疑，如"高潮段证据不足" |
| `unused_top` | 没用上的前 3 个高光 moment（供人判断是否漏了） |

---

## 5. 校验规则（validating 阶段，全确定性）

| 编号 | 规则 | 失败处理 |
| --- | --- | --- |
| R01 | JSON 可解析，无多余顶层字段，必填齐全 | `E010` → 修复 |
| R02 | `in_ms < out_ms`，且都在**该 `media_id` 对应素材**的 `[0, duration_ms]` 内 | `E011` → 修复 |
| R03 | 单镜头时长 ≥ `min_shot_ms`，≤ `max_shot_ms` | `E012` → 修复 |
| R04 | `shot_id` 连续无重复，`act_id` 存在且该幕 `media_ids` 含本镜头 `media_id` | `E013` → 修复 |
| R05 | `evidence_refs` 至少一个非空且 ID 在 index 中真实存在 | `E014` → 修复 |
| R06 | 镜头按时间轴顺序排列（允许非线性，但需 `story.structure=montage`） | `E015` → 修复 |
| R07 | 总时长在目标 ±5%（±30 s）内 | `E016` → 修复（附差值提示） |
| R08 | 字幕区间落在所属 shot 内，单条 ≤ `max_subtitle_chars` | `E017` → 修复 |
| R09 | `music_cue_id` 均被 `audio_plan.music_cues` 定义；`native_only` 时 cues 为空 | `E018` → 修复 |
| R10 | `speed=1.0` 当 `allow_speed_change=false`；`transition_ms=0` 当 `cut` | `E019` → 修复 |
| R11 | 镜头数量 ≤ `max_shots`，单幕 ≤ `max_shots_per_act`，幕数在 `target_acts ±1` | `E020` → 修复 |
| R12 | 同一素材区间被两个 shot 重叠使用 | `E021` → warning（不是错误，蒙太奇允许复用） |
| R13 | `evidence_refs` 的 ID 在 index 中归属的 `media_id` 与 `source.media_id` 一致 | `E022` → 修复 |
| R14 | `music_cues[]` 不越出 `total_duration_ms`，相邻 cue 有 fade 交叠 | `E023` → warning |

校验器只读结构化字段，不调模型，10 秒内跑完。修复轮次用尽仍不过 → 走 2.4 的确定性兜底，`status=degraded`。

---

## 6. 错误码

| 码 | 含义 | 是否可重试 | 对外文案 |
| --- | --- | --- | --- |
| `E101` | index 缺失 / schema 不匹配 / index 为空 | 否 | 素材分析结果不可用，请重新分析 |
| `E102` | 素材总时长不足目标成片 | 否 | 素材时长不够，无法生成 10 分钟成片 |
| `E201` | 叙事规划模型失败 | 视情况 | 规划失败，请重试 |
| `E202` | 分镜细化模型失败（按幕粒度） | 视情况 | 分镜生成失败，请重试 |
| `E301` | 校验未通过，已降级 | 否（但可人工改） | 方案已按规则兜底，建议人工检查 |
| `E401` | 成本超预算 | 否 | 本次生成超出成本上限 |
| `E501` | 人工连续打回 | 否 | 方案多次未通过，请补充更明确的需求 |
| `E601` | 超时 | 是 | 生成超时，请重试 |

`E010`–`E023` 为校验错误码（内部修复用，不直接对外），统一映射成 `E301` 的对外文案。

对外只暴露 `code` + 中文文案，堆栈与 prompt 只进 `logs/`。

---

## 7. 持久化与产物

### 7.1 表（提案，不是最终 DDL）

```
director_jobs
  id, project_id, status, input_hash, brief_json, plan_json,
  degraded(bool), error_code, attempts, repair_count, revision_count,
  cost_usd, tokens_in, tokens_out, model, prompt_version,
  started_at, finished_at, updated_at
  unique(input_hash) where status='completed'

director_events
  id, job_id, seq, from_state, to_state, event, payload_json, at
  unique(job_id, seq)
```

### 7.2 文件

```
storage/projects/{project_id}/editing/
├── brief.json               归一后的需求
├── director_plan.json       最终方案（= plan.latest.json）
├── _checkpoint/
│   ├── structure.json       planning 产出
│   ├── acts/                scripting 幕级输出
│   │   └── {act_id}.json    单幕镜头表（幕级 checkpoint）
│   ├── shots.raw.json       拼装 + 全局重编 shot_id 后的全量镜头（未校验）
│   └── validation.json      最近一次校验结果
└── _logs/
    ├── director.log
    └── prompts/{seq}.json   每次模型调用的输入输出快照（脱敏）
```

`director_plan.json` 是导演 Agent 的唯一交付物。时间单位统一整数毫秒、左闭右开；`shots[].source.in_ms/out_ms` 是素材局部时间，`music_cues[]` / `lower_thirds[]` / `render_spec.total_duration_ms` 是成片全局时间。

---

## 8. v1 默认取值

以下为导演 Agent 自身的策略默认值，实现时按此落地：

| 项 | 默认值 |
| --- | --- |
| 人工确认（HITL） | 关（`hitl=false`），前端保留 `awaiting_review` 入口 |
| 配乐 | 只给情绪 + 段落 + 时长，不指定素材库文件 |
| 降级交付 | 允许直接交付，但必须 `degraded=true` 且前端标黄 |
| 镜头节奏 | 见 3.3；按 `target_duration_ms` 由后端传入，不做硬编码常量 |
| 素材不足 | `short_source_action=fail_fast` |

确认后我再按这份契约写实现（`backend/app/agents/director/` + 迁移脚本 + 单测），不会提前动代码。
