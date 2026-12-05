# 导演 Agent 会话式修订方案（修订版）

> 目标：剪辑 Agent 完成首轮剪辑后，用户仍能在剪辑工作台里向导演发送意图。导演根据改动大小选择不同的产物形式：
>
> - **框架级改动**：重新产出/修订镜头列表；
> - **细节级改动**：镜头列表可以完全不变，导演只产出一份「编辑指令」，把用户意图传达给剪辑 Agent，由剪辑 Agent 决定具体怎么实现。
>
> 本文是方案讨论稿，不涉及代码改动。

---

## 0. 先纠正上一版的理解偏差

上一版方案把「细节修改」也纳入了「生成新方案 + 底层操作指令」的框架里，导致两个问题：

1. **让导演做了太多实现层的事**：比如把「整体慢一点」直接翻译成每个镜头的目标毫秒数。这不是导演必须做的，尤其当镜头列表根本不需要变的时候。
2. **没有突出导演产物的两种形态**：框架级改动才需要新镜头列表；细节级改动需要的是一份能准确表达用户意图的编辑指令。

这一版的核心修正是：

> **导演先判断「这次改动是否改变镜头列表」。**
>
> - 改变镜头列表 → 导演产物是**新的故事板/镜头列表**；
> - 不改变镜头列表 → 导演产物是**一份编辑指令**，镜头列表原样保留，具体实现交给剪辑 Agent。

---

## 1. 导演的两种产物

### 1.1 产物 A：StoryboardRevision（框架级）

当用户要改的是「整部片子怎么讲」：

- 增加/删除镜头；
- 替换某个镜头的素材或时间段；
- 调整镜头顺序；
- 改变幕结构、叙事线、开场/结尾；
- 大幅改变总时长或镜头数量。

导演重新规划受影响的幕/镜头，产出新的镜头列表。剪辑 Agent 按新镜头列表重建受影响的故事板和时间线部分。

### 1.2 产物 B：EditInstruction（细节级）

当用户要改的是「镜头还在，但表现方式要变」：

- 某个镜头内再剪短一点、放慢一点；
- 换转场、改构图、加滤镜/调色；
- 改字幕文案、字幕样式、字幕出现时机；
- 加标题、贴纸、悬浮文字；
- 调整某段原声/配乐/闪避；
- 整体色调、整体声音质感、整体文字风格；
- 不改变「有哪些镜头、顺序如何、每个镜头用哪段素材」的其他调整。

导演**不重新生成镜头列表**，而是产出一份编辑指令：

- 用户到底想改什么；
- 改哪里（镜头/片段/时间范围/全局）；
- 期望达到什么效果；
- 哪些东西不能动；
- 怎样算改好了。

剪辑 Agent 拿到这份指令后，自己决定：

- 用哪个时间线片段；
- 加在哪个轨道；
- 用什么滤镜/转场/文字样式；
- 具体关键帧怎么打；
- 是否需要拆分成多个编辑操作。

### 1.3 两者可以混合

一条用户意图可能同时包含两类改动，例如：

> “把第 2 幕删掉，然后给开头加一个标题。”

导演应拆成：

1. 框架级：删除第 2 幕 → 新镜头列表；
2. 细节级：在开头加标题 → 编辑指令。

执行顺序由依赖关系决定；如果细节指令依赖的镜头被框架修改删掉了，导演需要重新定位或反问。

---

## 2. 导演如何判断「框架级」还是「细节级」

判断标准不是用户用了什么词，而是**这次改动是否改变镜头列表本身**。

| 问题 | 是 → 框架级 | 否 → 细节级 |
| --- | --- | --- |
| 是否增加/删除镜头？ | ✓ | |
| 是否替换镜头使用的素材或大段区间？ | ✓ | |
| 是否调整镜头顺序？ | ✓ | |
| 是否改变幕结构/叙事线？ | ✓ | |
| 是否显著改变总时长或镜头数量？ | ✓ | |
| 是否只改镜头内部的入出点、速度、构图？ | | ✓ |
| 是否只改转场、滤镜、调色、字幕、文字层、音频？ | | ✓ |
| 是否只改整体风格/质感，不动镜头集合？ | | ✓ |

### 2.1 几个容易混淆的例子

| 用户说 | 可能的级别 | 导演要判断什么 |
| --- | --- | --- |
| “不要用某某片段” | 通常是框架级 | “片段”指一个素材、一个镜头，还是镜头里的某两秒？如果只是剪掉镜头内的一小段，可能是细节级 |
| “整体节奏慢一点” | 可能是细节级，也可能是框架级 | 如果只是把现有镜头放慢/延长，镜头列表不变 → 细节级；如果为了放慢要删镜头、换结构 → 框架级 |
| “加一段悬浮文字” | 细节级 | 镜头列表不变，只是增加一个文字层 |
| “这句字幕改得口语一点” | 细节级 | 只改字幕文案 |
| “整体色调冷一点” | 细节级 | 只改调色，不动镜头 |
| “把开场换成另一个素材” | 框架级 | 替换镜头素材 |
| “把第 2 幕和第 3 幕对调” | 框架级 | 改变镜头顺序/结构 |

### 2.2 不确定时怎么办

- 上下文足以判断 → 导演在回复里说明自己的判断，并给出改动范围；
- 存在两种以上合理解释 → 反问，不替用户选；
- 判断为细节级，但执行时发现必须动镜头列表 → 停下来，重新向用户确认是否升级为框架级。

不要为「慢一点」「高级一点」这类说法建立固定词表。示例只是示例，导演必须结合当轮上下文理解。

---

## 3. 总体架构

```mermaid
flowchart TD
    U["用户在剪辑工作台<br/>发送意图 + 当前选中项"] --> S["导演会话"]
    S --> C["读取上下文<br/>素材索引 + 当前镜头列表<br/>+ 时间线摘要 + 会话偏好"]
    C --> J{"改动是否改变镜头列表?"}
    J -->|是 / 不确定但偏框架| F["框架级处理<br/>局部重规划受影响的幕/镜头"]
    J -->|否| D["细节级处理<br/>定位目标 + 提炼意图"]
    J -->|两种都有| M["拆分为框架部分 + 细节部分"]
    J -->|无法判断| Q["反问用户"]
    Q --> C
    F --> FV["故事板校验<br/>素材 / 时长 / 证据 / 保护项"]
    D --> DV["编辑指令校验<br/>目标存在 / 不越权 / 可验收"]
    M --> F
    M --> D
    FV --> A["产物 A：StoryboardRevision<br/>新镜头列表"]
    DV --> B["产物 B：EditInstruction<br/>编辑指令"]
    A --> E["剪辑 Agent"]
    B --> E
    E --> R["剪辑工程<br/>故事板 + 时间线"]
    E -->|应用回执| S
    R -->|时间线摘要| C
```

### 3.1 角色边界

| 环节 | 导演 Agent | 剪辑 Agent |
| --- | --- | --- |
| 理解用户原话 | ✓ | ✗（只读导演产物） |
| 判断框架级/细节级 | ✓ | ✗ |
| 决定故事走线、镜头取舍 | ✓（框架级） | ✗ |
| 传达细节修改意图 | ✓（细节级） | 理解并落实 |
| 决定滤镜/转场/文字的具体实现 | ✗ | ✓ |
| 时间线波纹、联动音频、轨道安排 | ✗ | ✓ |
| 冲突检测、原子应用、撤销点 | ✗ | ✓ |
| 应用后验收 | ✓（读回执） | 提供回执 |

---

## 4. 导演 Agent 需要怎么改

### 4.1 新增「导演会话」

导演不再只是一次性作业，而是一个可以持续对话的会话：

```
DirectorSession
├── 关联的首次方案作业（plan_job_id）
├── 当前镜头列表版本（active_plan_revision）
├── 关联的剪辑工程绑定（editing_binding）
├── 会话偏好/约束（禁用素材、风格倾向、必须保留/避开）
├── 对话消息
├── 已下达的编辑指令（细节级）
├── 已应用的框架修订（框架级）
└── 最近一次应用回执
```

会话是「对话」的容器；首次完整生成仍然是一个 `DirectorJob`。

### 4.2 新增「修订环」

修订环独立于原来的 11 状态生成机。它的核心不是「生成」，而是「判断 + 路由」：

```mermaid
stateDiagram-v2
    [*] --> receiving
    receiving --> understanding
    understanding --> clarifying: 目标/对象不明确
    clarifying --> understanding: 用户补充
    understanding --> classifying: 意图明确
    classifying --> clarifying: 框架/细节难判断
    classifying --> replanning: 框架级
    classifying --> instructing: 细节级
    classifying --> splitting: 混合
    splitting --> replanning
    splitting --> instructing
    replanning --> validating_revision
    instructing --> validating_instruction
    validating_revision --> replanning: 方案不合法
    validating_instruction --> instructing: 指令不清晰/不可执行
    validating_revision --> awaiting_confirm: 影响较大
    validating_instruction --> awaiting_confirm: 影响较大
    validating_revision --> awaiting_apply: 小范围或已确认
    validating_instruction --> awaiting_apply: 小范围或已确认
    awaiting_confirm --> awaiting_apply: 用户确认
    awaiting_confirm --> understanding: 用户改口
    awaiting_apply --> applied: 剪辑 Agent 成功
    awaiting_apply --> conflict: 版本冲突/保护项
    conflict --> understanding: 重新协调
    applied --> [*]
```

和生成状态机的区别：

- 生成机是「作业生命周期」，重、慢、可断点续跑；
- 修订环是「一轮对话」，轻、快、以判断和路由为主；
- 只有框架级分支会复用原来的规划/分镜能力；
- 细节级分支不重跑镜头生成。

### 4.3 细节级处理流程

```mermaid
sequenceDiagram
    participant U as 用户
    participant D as 导演会话
    participant P as 当前镜头列表
    participant E as 剪辑Agent
    participant T as 剪辑工程
    U->>D: “把开头这句字幕改得口语一点”
    D->>D: 读取当前镜头列表、时间线摘要、选中项
    D->>D: 判断：镜头列表不变 → 细节级
    D->>D: 定位到字幕所属镜头和时间范围
    D->>D: 提炼意图 + 约束 + 验收标准
    D-->>U: “我会让剪辑 Agent 把这句字幕改得更口语，镜头和时长都不动，是否应用？”
    U->>D: 确认
    D->>E: EditInstruction（不含新镜头列表）
    E->>E: 自己决定用哪个 TextItem、怎么改、是否拆分
    E->>T: 原子应用
    T-->>E: 新 revision
    E-->>D: 回执（实际怎么改的、有无偏差）
    D-->>U: “已改。剪辑 Agent 理解为……，镜头列表未变。”
```

### 4.4 框架级处理流程

```mermaid
sequenceDiagram
    participant U as 用户
    participant D as 导演会话
    participant P as 方案版本
    participant E as 剪辑Agent
    participant T as 剪辑工程
    U->>D: “不要用某某素材”
    D->>D: 判断：会删除/替换镜头 → 框架级
    D->>P: 只重规划受影响的幕
    P-->>D: 新的镜头列表
    D->>D: 校验 + 计算受影响范围
    D-->>U: “会替换 3 个镜头，总时长保持 10:00”
    U->>D: 确认
    D->>E: StoryboardRevision（新镜头列表）
    E->>T: 重建受影响的镜头和时间线片段
    T-->>E: 新 revision
    E-->>D: 回执（替换了哪些、有无偏差）
    D-->>U: “已替换，镜头列表 v4 已生效。”
```

### 4.5 上下文读取

导演需要同时读：

1. **素材索引**：有哪些素材、场景、高光、台词（现有 `IndexView`）；
2. **当前镜头列表**：故事板、镜头表、音频/文字方案（现有 `DirectorPlan`）；
3. **当前剪辑工程摘要**：首轮剪辑后每个镜头实际落在哪个片段、用户改了什么、哪些被锁定。

建议新增导演侧只读视图 `EditingView`，把剪辑工程压缩成：

```
每一幕
  每个导演镜头（shot_key）
    对应的剪辑故事板镜头（shot_id）
    对应的时间线片段（item_ids）
    实际时长、素材、入出点、速度、转场
    是否被用户修改 / 是否锁定 / 是否缺失
  用户新增的片段/文字（不属于任何导演镜头）
  当前文字层、字幕、配乐、总时长
```

### 4.6 影响定位

| 用户表达 | 定位方式 |
| --- | --- |
| 在时间线里选中了某个片段 | 前端把 `item_ids` / `shot_key` 一起发送 |
| “第 3 个镜头”“开头那段” | 结合镜头列表与时间线摘要匹配；多候选则反问 |
| “某某素材/文件名” | 按素材名/ID 匹配，并检查它在镜头列表和时间线中的所有使用 |
| “这 10 秒” | 按播放头/时间范围定位 |
| 语义描述（“吃面的那段”） | 用场景摘要 + 台词 + 高光检索，给出候选让用户确认 |

### 4.7 细节级要传达什么

细节级指令不追求把实现写死，而要把用户的意图传达清楚。至少包含：

- **用户原话**：保留语气和细节，避免二次解释丢失信息；
- **导演的理解**：一句话概括“这次到底要改什么”；
- **目标**：改哪个镜头/片段/时间范围/全局；
- **期望效果**：语义描述、参考例子、必须保留/必须避免；
- **边界**：镜头列表、顺序、时长、其他元素哪些不能动；
- **验收**：怎么判断改好了；
- **持久性**：只改这一版，还是本会话/项目都这样。

### 4.8 会话记忆

| 类型 | 例子 | 存储 |
| --- | --- | --- |
| 一次性要求 | “这一版先不要用开头” | 当前指令 |
| 会话偏好 | “这个项目整体慢一点” | `session_state` |
| 项目约束 | “这个项目永远不要用某素材” | 项目级导演配置 |

建议：

- 「不要用 X」默认按**本会话持续**处理，并在回复里说明；
- 用户说“就这一次”时，只作用于当前指令；
- 用户说“以后都这样”时，写入项目级约束；
- 细节指令也要记录，避免下一次框架级重规划把用户加的文字层/调色/字幕改动冲掉。

### 4.9 导演每轮输出

每轮返回：

1. **自然语言回复**：确认理解、说明判断（框架级/细节级）、指出风险；
2. **反问**（可选）：目标不明确时给候选，不直接执行；
3. **产物**：
   - `StoryboardRevision`（框架级）；
   - `EditInstruction`（细节级）；
   - 或两者都有（混合改动）。

前端展示为一张修改卡片：

```
导演：这条我判断为细节修改，镜头列表不变。
      剪辑 Agent 会把开头那句字幕改得更口语，时长和其他镜头都不动。
[查看指令] [应用] [取消]
```

---

## 5. 产物契约

### 5.1 产物 A：StoryboardRevision

```json
{
  "kind": "storyboard_revision",
  "schema_version": "1.0",
  "revision_id": "rev_...",
  "session_id": "dsn_...",
  "project_id": "project_...",
  "base": {
    "plan_revision": 3,
    "editing_revision": 42
  },
  "intent": {
    "raw_text": "不要用某某素材",
    "summary": "移除该素材，替换受影响的 3 个镜头",
    "scope": "framework"
  },
  "story": {
    "structure": "chaptered",
    "logline": "...",
    "acts": []
  },
  "shots": [
    {
      "shot_key": "shk_...",
      "act_id": "act_2",
      "source": { "media_id": "media_...", "in_ms": 0, "out_ms": 3000 },
      "role": "build",
      "purpose": "...",
      "evidence_refs": { "scene_ids": [], "moment_ids": [], "utterance_ids": [] }
    }
  ],
  "affected_shot_keys": ["shk_a", "shk_b"],
  "preserve": {
    "user_edits": true,
    "unaffected_shots": true,
    "total_duration_ms": 600000
  },
  "human_summary": "替换 3 个镜头，总时长保持 10:00。"
}
```

剪辑 Agent 拿到后：

- 按新镜头列表更新故事板；
- 只重建受影响的镜头/时间线片段；
- 未被影响的镜头保持原样；
- 返回结构差异和应用回执。

### 5.2 产物 B：EditInstruction

```json
{
  "kind": "detail_edit",
  "schema_version": "1.0",
  "instruction_id": "ins_...",
  "session_id": "dsn_...",
  "project_id": "project_...",
  "base": {
    "plan_revision": 3,
    "editing_revision": 42
  },
  "intent": {
    "raw_text": "把开头这句字幕改得口语一点",
    "summary": "修改开头字幕的文案语气，保持镜头列表和时长不变",
    "category": "subtitle_text",
    "scope": "detail",
    "assumptions": ["只改文案，不改字幕样式和出现时机"],
    "persistence": "this_turn"
  },
  "targets": [
    {
      "type": "shot",
      "shot_key": "shk_1",
      "description": "第 1 幕开场镜头",
      "time_range_ms": [12000, 18000]
    }
  ],
  "desired_outcome": {
    "description": "字幕文案更口语、更短，保留原意",
    "examples": ["把“本店于凌晨两点结束营业”改成“凌晨两点，收摊”"],
    "must_keep": ["原意", "时间信息"],
    "must_avoid": ["改变镜头顺序", "增删镜头", "改变总时长"]
  },
  "constraints": {
    "preserve_shot_list": true,
    "preserve_shot_order": true,
    "preserve_total_duration": true,
    "protect_user_edits": true,
    "allowed_changes": ["subtitle_text"],
    "forbidden_changes": ["add_remove_shots", "reorder_shots", "replace_source"]
  },
  "acceptance": [
    { "check": "shot_list_unchanged" },
    { "check": "total_duration_unchanged" },
    { "check": "target_subtitle_updated" }
  ],
  "apply": {
    "mode": "atomic",
    "on_conflict": "abort_and_report",
    "requires_confirmation": false
  },
  "human_summary": "只改开头字幕文案，镜头和时长不变。"
}
```

关键点：

- **不含新镜头列表**；
- **不规定具体时间线操作**；
- `preserve_shot_list: true` 是硬约束；
- 剪辑 Agent 可以自己决定用哪个 TextItem、要不要拆成多条字幕、样式是否微调（除非 `allowed_changes` 限制）；
- 剪辑 Agent 在回执里必须说明 `interpreted_as`（它把指令理解成了什么）和 `shot_list_changed: false`。

### 5.3 细节指令的常见类别

| 类别 | 例子 | 剪辑 Agent 的自由度 |
| --- | --- | --- |
| `subtitle_text` | 改字幕文案/语气 | 选 TextItem、拆分句子 |
| `subtitle_style` | 换字体/颜色/描边 | 应用样式、保持可读性 |
| `text_overlay` | 加标题/贴纸/悬浮文字 | 选轨道、做动效、打关键帧 |
| `color_grade` | 整体色调冷一点 | 选滤镜/LUT、调强度 |
| `transition` | 这个转场换成叠化 | 选转场类型/时长 |
| `audio_mix` | 这里音乐轻一点 | 调增益/闪避/淡入淡出 |
| `pacing` | 这段再慢一点 | 调入出点/速度，或在允许范围内微调 |
| `framing` | 这个镜头推近一点 | 裁切/缩放/关键帧 |
| `motion` | 加一点手持感 | 选可用的动效/效果 |

如果剪辑 Agent 的能力不支持某类改动，应返回 `unsupported`，导演再向用户解释或换方案。

---

## 6. 剪辑 Agent 需要怎么兼容

### 6.1 首轮剪辑就要建立绑定

这是所有后续对话的前提。首轮剪辑完成时，剪辑 Agent 必须写入：

```json
{
  "extensions": {
    "director": {
      "session_id": "dsn_...",
      "plan_job_id": "job_...",
      "plan_revision": 1,
      "first_cut_at": "...",
      "shot_map": {
        "shk_a1": {
          "act_id": "act_1",
          "storyboard_id": "sbd_...",
          "shot_id": "sht_...",
          "clip_item_ids": ["itm_..."],
          "text_item_ids": [],
          "status": "landed"
        }
      },
      "applied_detail_instructions": []
    }
  }
}
```

要求：

- 每个导演镜头有稳定 `shot_key`，与显示顺序解耦；
- 一个镜头可以对应多个时间线片段（用户手动分割后）；
- 用户新增的片段/文字标记为 `user_created`；
- 首轮未铺满或部分失败的镜头标记 `missing` / `partial`；
- 细节指令应用后，记录到 `applied_detail_instructions`，供后续框架级重规划时保留。

### 6.2 接受两种导演产物

| 产物 | 剪辑 Agent 要做的事 |
| --- | --- |
| `StoryboardRevision` | 按新镜头列表更新故事板，重建受影响的镜头和时间线片段 |
| `EditInstruction` | 理解语义指令，自己决定具体编辑操作，保证镜头列表不变 |

剪辑 Agent 不需要理解用户原话，但需要理解导演的**语义指令**。这是和上一版最大的区别：细节级不是执行导演写死的底层操作，而是执行导演传达的意图。

### 6.3 提供能力清单

导演不应该假设剪辑 Agent 什么都能做。剪辑 Agent 应暴露：

```json
{
  "supported_detail_categories": [
    "subtitle_text",
    "subtitle_style",
    "text_overlay",
    "color_grade",
    "transition",
    "audio_mix",
    "pacing",
    "framing"
  ],
  "limits": {
    "speed_range": [0.5, 2.0],
    "max_text_chars": 60,
    "max_affected_shots_per_instruction": 150
  },
  "text_animations": ["fade", "float", "slide_up"],
  "transition_types": ["cross_dissolve", "fade", "slide", "wipe", "zoom_dissolve", "audio_crossfade"],
  "supports_dry_run": true,
  "supports_atomic_apply": true
}
```

导演编排细节指令时参考能力清单：

- 不支持的类别不生成，或改用支持的替代；
- 超出限制时拆分指令或向用户说明；
- 文字动效/转场类型从清单里选。

### 6.4 细节指令的解释层

剪辑 Agent 需要一个「语义 → 具体操作」的解释层，可以是模型驱动，也可以是规则 + 模型混合。它要输出：

```json
{
  "interpreted_as": "把 shk_1 对应的字幕 TextItem 改写为更口语的文案，不改变样式和时间",
  "planned_operations": [
    { "type": "update_text_content", "target_item_id": "itm_...", "new_text": "凌晨两点，收摊" }
  ],
  "confidence": 0.86,
  "questions": []
}
```

如果解释不清或做不到：

- 返回 `needs_clarification` + 问题，由导演转述给用户；
- 不要自行猜测一个相差很远的实现；
- 如果必须偏离指令，记录 `deviations` 并说明原因。

### 6.5 必须保证镜头列表不变（细节级）

细节级指令应用前后，剪辑 Agent 要显式计算并返回：

```json
{
  "shot_list_changed": false,
  "shot_list_diff": {
    "added": [],
    "removed": [],
    "reordered": [],
    "source_changed": []
  }
}
```

如果执行过程中发现必须增删/重排镜头：

- 停止应用；
- 返回 `requires_framework_change: true`；
- 由导演向用户确认是否升级为框架级改动。

这是防止「说好只改字幕，结果把镜头也动了」的关键保护。

### 6.6 保护用户编辑

时间线项/文字项需要标记来源：

| 标记 | 含义 | 默认行为 |
| --- | --- | --- |
| `director` | 导演首轮或框架修订生成 | 可被新指令修改 |
| `editing_agent` | 剪辑 Agent 生成 | 可被新指令修改 |
| `user` | 用户手动创建/修改 | 默认保护 |
| `locked` | 用户锁定 | 永远保护 |

细节指令的 `constraints.protect_user_edits` 明确要求保护。剪辑 Agent 遇到保护项时：

- 默认跳过并回报；
- 需要修改时返回冲突，由导演询问用户；
- 不允许悄悄覆盖。

### 6.7 原子应用、撤销与幂等

- 一次指令 = 一个事务；
- 应用前保存版本/撤销点；
- 全部成功才提交，失败回滚；
- `instruction_id` 幂等；
- `base.editing_revision` 并发保护；
- 长任务异步执行并回报状态。

### 6.8 返回结构化回执

```json
{
  "instruction_id": "ins_...",
  "status": "applied | partial | rejected | unsupported | needs_clarification",
  "base_revision": 42,
  "new_revision": 43,
  "interpreted_as": "...",
  "applied_operations": [
    {
      "type": "update_text_content",
      "target_item_ids": ["itm_..."],
      "summary": "字幕文案改为“凌晨两点，收摊”"
    }
  ],
  "shot_list_changed": false,
  "shot_list_diff": { "added": [], "removed": [], "reordered": [], "source_changed": [] },
  "deviations": [],
  "conflicts": [],
  "warnings": [],
  "total_duration_ms": 600000,
  "undo_version_id": "ver_..."
}
```

导演拿到回执后：

- 检查 `shot_list_changed` 是否符合指令；
- 检查验收条件；
- 把 `interpreted_as` 和偏差告诉用户；
- 不符合时建议重试、回滚或升级为框架级。

---

## 7. 数据模型与 API 草案

### 7.1 数据表

| 表 | 用途 | 关键字段 |
| --- | --- | --- |
| `director_sessions` | 对话会话 | `id, project_id, plan_job_id, status, active_plan_revision, session_state_json` |
| `director_messages` | 对话消息 | `id, session_id, role, text, structured_json, artifact_id, created_at` |
| `director_artifacts` | 导演产物 | `id, session_id, kind(storyboard_revision/detail_edit), status, base_plan_revision, base_editing_revision, payload_json, apply_report_json` |

`director_artifacts` 一个表容纳两种产物，用 `kind` 区分；这样对话、确认、应用、审计的流程一致。

### 7.2 文件

```
storage/projects/{project_id}/editing/
├── director_plan.json                 # 当前镜头列表（框架级产物）
├── _revisions/
│   ├── plan.v1.json
│   └── plan.v2.json
├── _instructions/
│   ├── ins_xxx.json                   # 细节指令原文
│   └── ins_xxx.report.json            # 应用回执
└── _checkpoint/ ...
```

细节指令不产生新镜头列表，所以不进 `_revisions/`；框架级产物才产生新方案版本。

### 7.3 导演 API

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| `POST` | `/projects/{id}/director/sessions` | 创建/恢复会话 |
| `GET` | `/projects/{id}/director/sessions/{sid}` | 会话状态、偏好、当前方案版本 |
| `GET` | `/projects/{id}/director/sessions/{sid}/messages` | 对话历史 |
| `POST` | `/projects/{id}/director/sessions/{sid}/messages` | 发送意图（可带当前选中项） |
| `POST` | `/projects/{id}/director/artifacts/{aid}/confirm` | 确认应用 |
| `POST` | `/projects/{id}/director/artifacts/{aid}/cancel` | 取消 |
| `GET` | `/projects/{id}/director/artifacts/{aid}` | 产物详情 + 回执 |

发送消息请求：

```json
{
  "text": "把开头这句字幕改得口语一点",
  "selection": {
    "item_ids": ["itm_..."],
    "shot_keys": ["shk_..."],
    "time_range_ms": [12000, 18000]
  },
  "mode": "auto | preview_only | apply_directly"
}
```

响应：

```json
{
  "message": { "role": "director", "text": "这条我判断为细节修改……" },
  "artifact": {
    "id": "ins_...",
    "kind": "detail_edit",
    "status": "awaiting_confirm",
    "human_summary": "只改开头字幕文案，镜头和时长不变。"
  }
}
```

### 7.4 剪辑 Agent API

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| `GET` | `/projects/{id}/editing/agent/capabilities` | 能力清单 |
| `POST` | `/projects/{id}/editing/agent/artifacts/dry-run` | 预览（两种产物都支持） |
| `POST` | `/projects/{id}/editing/agent/artifacts/apply` | 应用 |
| `GET` | `/projects/{id}/editing/agent/artifacts/{aid}` | 应用状态/回执 |

---

## 8. 场景示例

### 8.1 「不要用某某片段」

**先判断「片段」指什么：**

| 指什么 | 级别 | 做法 |
| --- | --- | --- |
| 一个素材文件 | 框架级 | 禁用素材，替换所有使用它的镜头 |
| 一个完整镜头 | 框架级 | 删除/替换该镜头 |
| 某个镜头里的两秒 | 细节级 | 只调整该镜头的入出点，镜头列表不变 |

如果导演判断为框架级：

- 局部重规划受影响的幕；
- 产出 `StoryboardRevision`；
- 剪辑 Agent 重建受影响的镜头和时间线片段；
- 校验禁用素材没有残留。

如果导演判断为细节级：

- 产出 `EditInstruction`，`preserve_shot_list: true`；
- 目标镜头和要剪掉的区间；
- 剪辑 Agent 调整入出点，验证镜头列表未变。

回复示例：

> 这条会删掉/替换 3 个镜头，属于框架级改动。我会用同幕的夜景空镜替换，总时长保持 10:00。

### 8.2 「整体节奏慢一点」

导演先判断这句话在当前上下文里意味着什么：

- 如果只是把现有镜头放慢/延长，镜头列表不变 → 细节级；
- 如果为了放慢需要删镜头、换结构 → 框架级；
- 如果存在两种合理解释 → 反问。

细节级指令示例：

```json
{
  "kind": "detail_edit",
  "intent": {
    "raw_text": "整体节奏慢一点",
    "summary": "在不改变镜头列表的前提下，让整体节奏更舒缓",
    "category": "pacing"
  },
  "targets": [{ "type": "global" }],
  "desired_outcome": {
    "description": "镜头停留更从容，切点更少；优先通过调整镜头内部时长/速度实现，不增删镜头",
    "must_keep": ["镜头列表", "镜头顺序"],
    "must_avoid": ["增删镜头", "重排镜头"]
  },
  "constraints": {
    "preserve_shot_list": true,
    "preserve_shot_order": true,
    "preserve_total_duration": true,
    "allowed_changes": ["shot_duration", "speed", "transition_duration"]
  }
}
```

剪辑 Agent 自己决定每个镜头怎么调、是否用变速、调多少，并在回执里说明。

### 8.3 「给整体加一段悬浮文字」

这是典型细节级：

- 导演确定文案、时间范围、位置、样式、动效；
- 产出 `EditInstruction`，不产生新镜头列表；
- 剪辑 Agent 决定放在哪个文字轨、用什么 TextItem、怎么打关键帧。

指令示例：

```json
{
  "kind": "detail_edit",
  "intent": {
    "raw_text": "给整体加一段悬浮文字",
    "summary": "在开头增加一条悬浮标题",
    "category": "text_overlay"
  },
  "targets": [{ "type": "time_range", "time_range_ms": [12000, 18000] }],
  "desired_outcome": {
    "description": "画面顶部出现一条悬浮文字，淡入后轻微上浮，结束前淡出",
    "content": "凌晨两点，最后一班地铁",
    "must_keep": ["镜头列表", "原有字幕"],
    "must_avoid": ["遮挡主体", "改变镜头时长"]
  },
  "constraints": {
    "preserve_shot_list": true,
    "preserve_total_duration": true,
    "allowed_changes": ["add_text_overlay"]
  }
}
```

### 8.4 「这句字幕改得口语一点」

纯细节级：

- 镜头列表不变；
- 目标字幕定位；
- 剪辑 Agent 选 TextItem、改写文案、必要时拆分句子；
- 回执验证 `shot_list_changed: false`。

### 8.5 「整体色调冷一点」

纯细节级：

- 镜头列表不变；
- 剪辑 Agent 选择调色/滤镜实现；
- 如果能力不支持，返回 `unsupported`，导演向用户说明。

---

## 9. UI 交互建议

### 9.1 位置

剪辑工作台右栏新增「导演」标签页，或左栏故事板旁增加对话入口。推荐右栏，和检查器/字幕/效果面板并列。

### 9.2 修改卡片要显示「产物类型」

框架级：

```
导演：这条会改变镜头列表。
      删除 2 个镜头，插入 1 个镜头，总时长保持 10:00。
[预览镜头变化] [应用] [取消]
```

细节级：

```
导演：这条不改镜头列表。
      交给剪辑 Agent：把开头字幕改得更口语，镜头和时长不变。
[查看指令] [应用] [取消]
```

这样用户能清楚知道：导演这次是在「改故事板」还是「给剪辑 Agent 下达细节指令」。

### 9.3 应用后展示剪辑 Agent 的理解

```
已应用 · 时间线 v43 → v44
剪辑 Agent 理解为：修改了 shk_1 的字幕文案，样式和时机未变。
镜头列表：未变。
[撤销这次修改] [查看差异]
```

### 9.4 上下文引用

- 用户选中片段时，输入框上方出现「引用：片段 A / 第 2 幕」；
- 用户拖播放头时，可以一键引用「当前位置」；
- 发消息时把选中项作为结构化上下文。

### 9.5 反问交互

- 框架/细节不确定时：
  > 这条你想改的是「镜头本身」还是「镜头里的表现」？
  > [换镜头/删镜头] [只改画面/字幕/声音]
- 持续性：
  > [只改这一版] [本会话都这样] [整个项目都这样]

---

## 10. 实施阶段建议

### 阶段 0：契约与稳定 ID（前置）

- 导演方案增加 `plan_revision`、`shot_key`；
- 剪辑 Agent 首轮剪辑写入 `extensions.director` 绑定；
- 时间线项保留 `shot_id`，并区分用户/导演/剪辑 Agent 来源。

### 阶段 1：导演会话 + 改动分级 + 两种产物（不依赖剪辑 Agent 实现）

- 新增会话/消息/产物表与 API；
- 导演修订环：理解 → 分级 → 定位 →（重规划 | 细节指令）→ 校验；
- 先支持几个代表性细节类别：字幕文案、文字层、转场、调色；
- 剪辑 Agent 用 stub 返回 dry-run 结果；
- 前端对话面板 + 修改卡片 + 预览。

### 阶段 2：剪辑 Agent 执行两种产物

- 细节指令：语义解释层 + 具体编辑操作 + 镜头列表不变的验证；
- 框架产物：按新镜头列表重建受影响部分；
- 原子应用、版本/撤销、冲突检测、应用回执；
- 打通「确认 → 应用 → 回执 → 导演验收」闭环。

### 阶段 3：全局能力与体验

- 全局节奏、音频、转场、字幕联动；
- 会话偏好/项目约束；
- 应用后自动验收与失败回滚；
- 多轮对话记忆与主动建议。

---

## 11. 已确认的决策与仍待确认的问题

### 已确认

1. **导演有两种产物**：
   - 框架级 → 新镜头列表（`StoryboardRevision`）；
   - 细节级 → 编辑指令（`EditInstruction`），镜头列表不变。
2. **应用方式**：分级应用。小范围、非破坏性修改直接应用并支持撤销；全局/破坏性修改先预览确认。
3. **偏好记忆**：「不要用 X」这类要求默认本会话持续，并在回复中告诉用户。
4. **首期范围**：先做导演会话 + 改动分级 + 两种产物契约 + 剪辑 Agent stub。
5. **不做关键词规则**：示例只是示例，导演按上下文判断，必要时反问。

### 仍待确认

1. **细节指令的粒度**：导演给到「期望效果 + 约束」即可，还是要给到「建议使用哪种滤镜/样式」？
   建议前者，具体实现交给剪辑 Agent；如果用户明确指定了效果，导演再原样传递。
2. **细节指令是否需要更新导演方案**：镜头列表不变时，是否只在会话/剪辑工程里记录，不回写 `director_plan.json`？
   建议细节指令不产生新镜头列表，只在会话和剪辑工程中记录；如果改的是方案里已有的字段（如转场、字幕），可以做轻量回写，但不重跑镜头生成。
3. **手工编辑保护**：导演默认不碰用户手动改过的内容，还是可以告知后修改？
   建议默认保护，需明确同意才动。
4. **总时长**：细节调整默认保持原总时长，还是允许变化？
   建议默认保持，做不到时反问。