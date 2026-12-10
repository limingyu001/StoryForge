# 剪辑 Agent 编排设计稿（v2）

> 状态：Phase 0–E 已实现（2026-12-09），作为 **legacy 编排路径** 保留。
>
> **2026-12-09 方向变更**：核心执行逻辑将改为 brief-first / agentic editor，
> 见 [`docs/editing-agent-agentic-redesign.md`](editing-agent-agentic-redesign.md)。
> 本文档描述的是“导演精确镜头表 → 一次性上下文 → EditPlan”的旧路径；
> 新实现不要继续在本文的固定镜头表约束上追加能力，但也不要删除本文对应的代码。
> 前置：工具执行器、首剪编译器、细节修订工具、`EditingAgentService` 已实现（当前细节指令只执行确定性字段子集）
> 范围：剪辑 Agent 如何接收导演产物、读上下文、做决定、调用工具、校验并回报
> 不包含：导演 Agent 的意图理解、故事板重剪原语、专业音频处理（降噪/EQ/响度）
>
> **开工交接**：[editing-agent-handoff.md](editing-agent-handoff.md)

## 修订记录

- **v2（2026-12-08）**：根据 `editing-agent-orchestration-design-review.md` 修正：
  - 定死 `document.meta.revision` / `sequence.revision` 的职责与幂等键；
  - 定死 `StoryboardRevision → plan revision` 的版本链路，取消 `base + 1` 假设；
  - 增加时间线归属检查，不能只凭“没有绑定”判首剪；
  - 重写状态机与 `ApplyStatus` 映射；
  - 区分“原子事务”和“验收失败”，去掉 `partial` 的歧义；
  - 增加确定性快路径、RunBudget、混合 artifact、字段级验收能力说明；
  - 把 `add_pip` / `trim_clip` / `set_speed` 移出 v1，避免承诺未验证能力。

---

## 0. 一句话结论

剪辑 Agent 不是“一个会说话的剪辑师”，而是一个**受约束的执行编排器**：

```text
导演产物（StoryboardRevision / DetailEditInstruction）
  → 读上下文（brief / timeline / binding / capabilities）
  → 判断路径（首剪 / 细节修订 / 故事板重剪）
  → 确定性快路径优先
  → 需要语义解释时才调用 LLM，输出 EditPlan
  → 确定性编译成一条原子事务
  → dry-run → apply → 验收 → report
```

六条硬规则：

1. **LLM 只做语义解释，不算时间线位置、不拼底层参数。**
2. **一次细节修订 = 一条原子事务 = 一个 revision = 一次撤销。**
3. **任何 operation 非法/不支持，整个 EditPlan 不执行；不允许静默少做。**
4. **说不清、做不了、会覆盖用户修改时，明确返回 `needs_clarification` / `unsupported` / `conflict`。**
5. **`document.meta.revision` 是会话基线；`sequence.revision` 是事务乐观锁；两者不混用。**
6. **幂等键只基于 artifact / instruction id，不随 revision 变化。**

---

## 1. 在整条链路中的位置

```text
用户需求
  → 导演 Agent（意图理解 + 镜头表）
  → 导演会话（StoryboardRevision / DetailEditInstruction）
  → 剪辑 Agent（本稿）
      → 工具执行器
      → 工作台工程（project.json）
  → 渲染
```

剪辑 Agent 不直接面对用户原话，也不重新判断“这部片该怎么讲”。它只回答：

- 这条导演指令落到时间线上具体要改什么？
- 用哪些现有工具/操作表达？
- 改完是否满足导演给的约束和验收条件？
- 如果做不了，缺什么能力？

---

## 2. 契约前提（P0）

这一节是 v2 新增的“地基”。不先定死，后面的编译器、状态机和测试都会建立在流沙上。

### 2.1 两种 revision 的职责

| revision | 来源 | 用途 |
| --- | --- | --- |
| `document.meta.revision` | `project.json` 的 `meta.revision` | **会话基线**：`artifact.base.editing_revision`、`ApplyReport.base_revision/new_revision`、导演会话上下文 |
| `sequence.revision` | `sequences[].revision` | **事务乐观锁**：`execute_transaction` / `apply_plan` 的 `expected_revision` |

规则：

- `artifact.base.editing_revision` **只对应 `document.meta.revision`**；
- 所有事务写入使用 `sequence.revision`；
- 编排层在开始前同时读取两个 revision：
  ```json
  { "editing_revision": 42, "sequence_revision": 40 }
  ```
- `ApplyReport.base_revision/new_revision` 使用 `meta.revision`；
- 不要用 `sequence.revision` 去比较 `artifact.base.editing_revision`。

### 2.2 幂等键

幂等键：

```text
director:{artifact.kind}:{artifact_id}
或
agent:{instruction_id}
```

**不包含 revision。**

原因：

- apply 成功后 `sequence.revision` 会变化；
- 如果客户端因响应丢失而重试，带 revision 的 key 会变，幂等失效；
- `add_text_overlay` / `add_pip` 这类新增操作会重复写入。

revision 只用于冲突校验，不参与幂等身份。

### 2.3 计划版本链路

`StoryboardRevision` 目前只有 `base.plan_revision`（旧版本），没有“这次修订生成的新版本号”。v2 明确要求：

1. **artifact 必须能定位到它要执行的那一版 plan**：
   - 推荐在 `StoryboardRevision` 增加 `plan_revision`（新版本号）；
   - 或持久化 `artifact_id → plan_revision` 映射；
   - 不允许编辑 Agent 自行 `base.plan_revision + 1` 猜测。
2. **写入 plan revision 必须唯一**：
   - `DirectorArtifactStore.write_plan_revision` 使用 `next_plan_revision()` 分配；
   - 同名文件禁止覆盖；
   - 取消的 artifact 不得被应用。
3. **首剪读取 artifact 记录的 plan revision**：
   - 读不到 → `PLAN_REVISION_UNRESOLVED`，不写盘；
   - artifact 状态为 `cancelled` / `failed` → 拒绝应用。

这是代码前置修复项，未完成前，首剪只能接受显式传入的 `plan` payload，不能依赖 `plan_job_id + base + 1`。

### 2.4 时间线归属

不能只凭“没有绑定”判首剪。编排层必须先判断：

| 时间线状态 | 判定 | 首剪策略 |
| --- | --- | --- |
| 空时间线 | 所有轨道无 item | 直接 `replace` |
| 由当前 plan 首剪 | `first_cut_at` 存在，且 `shot_map` 非空 | 这是修订/重剪，不是首剪 |
| 用户手工搭建 | 有 item，但没有导演绑定 | 必须显式确认，或走 merge/reconcile |
| 混合/历史遗留 | 部分绑定、部分用户片段 | 必须显式确认；默认拒绝 `replace` |

`preserve_user_items=true` 只保留片段 id 不够：

- 保留片段仍在绝对时间，可能和新布局重叠；
- linked group、transition、shot_map 引用可能失效；
- 必须在新布局编译后检查 overlap/引用，失败则拒绝。

### 2.5 ApplyPolicy 映射

`ApplyPolicy` 定义：

```text
mode: atomic | best_effort
on_conflict: abort_and_report | ask
dry_run: bool
confirm_required: bool
```

v1 规则：

| 字段 | v1 行为 |
| --- | --- |
| `mode=atomic` | 支持 |
| `mode=best_effort` | **拒绝**（`unsupported`），v1 不做部分执行 |
| `on_conflict=abort_and_report` | 默认：冲突不写盘，返回 `conflict` |
| `on_conflict=ask` | 进入 `awaiting_confirmation`，不写盘 |
| `dry_run=true` | 只返回 `DryRunResult`，不写盘 |
| `confirm_required=true` | 进入 `awaiting_confirmation` |

`best_effort` 与“永远原子”的硬规则冲突；如果未来要支持，必须单独定义“分块 + 部分回执 + 撤销策略”，不能悄悄放开。

### 2.6 状态与 ApplyStatus 映射

`ApplyStatus` 只有：

```text
applied / partial / rejected / unsupported /
needs_clarification / conflict / failed
```

编排层内部还有 `awaiting_confirmation` / `cancelled` 等控制状态，但它们**不是 ApplyStatus**。

唯一映射表：

| 内部状态 | ApplyStatus | artifact 状态 | UI/回执 |
| --- | --- | --- | --- |
| `applied` | `applied` | `applied` | 成功 |
| `applied_with_warnings` | `applied` | `applied` | 成功 + warnings |
| `rejected` | `rejected` | `rejected` | 未写盘，列出 issues |
| `unsupported` | `unsupported` | `unsupported` | 不支持，给缺失能力 |
| `needs_clarification` | `needs_clarification` | `needs_clarification` | 需要用户补充 |
| `conflict` | `conflict` | `conflict` | 基线/用户修改冲突 |
| `failed` | `failed` | `failed` | 执行/LLM 异常 |
| `awaiting_confirmation` | 无（不生成 ApplyReport） | `awaiting_confirm` / `awaiting_apply` | 等待确认 |
| `cancelled` | 无（不生成 ApplyReport） | `cancelled` | 用户取消 |
| `partial` | `partial` | `partial` | **仅显式分块**；v1 不使用 |

---

## 3. 三条执行路径

### 3.1 首剪：`StoryboardRevision` 且时间线可替换

**前置检查（按顺序）**：

1. artifact 能定位到 plan revision（2.3）；
2. artifact 状态不是 `cancelled` / `failed`；
3. 时间线归属检查（2.4）：
   - 空时间线 → 允许；
   - 非空 → 必须 `allow_replace=true` 或走 merge；
4. `apply.mode=atomic`；`best_effort` 拒绝。

**路径**：

```text
加载 artifact 指定的 plan revision
  → resolve_plan(dry-run)
  → assemble_first_cut(dry_run=true)
  → 使用 dry-run 返回的 valid/issues/warnings
  → assemble_first_cut(dry_run=false)
  → validate_edit（此时读的是新时间线）
  → report
```

**关键修正**：

- dry-run 之后**不要**调用 `validate_edit`。`validate_edit` 读取的是持久化文档，dry-run 不写盘，它校验的是旧时间线。
- dry-run 的校验结果直接来自 `assemble_first_cut` 返回的 `valid/issues/warnings`。

### 3.2 细节修订：`DetailEditInstruction`

**先走确定性快路径**：

| 条件 | 路径 |
| --- | --- |
| 指令字段完整、目标明确、属于确定性子集（字幕文案/样式、颜色、现有转场） | `apply_detail_instruction`，不调用 LLM |
| 指令语义欠明确，或需要 LLM 判断 | LLM → `EditPlan` |
| 指令超出能力 | `unsupported` |

确定性子集的判定：

```text
category ∈ {subtitle, color, transition}
且 desired_outcome.content/examples 提供了明确值
且 targets 能解析到 item/shot
```

**LLM 路径**：

```text
读上下文
  → 解析目标
  → 能力检查
  → LLM 输出 EditPlan
  → 校验 EditPlan（all-or-nothing）
  → 编译成一条 TransactionRequest
  → dry-run
  → apply
  → 验收
  → report
```

### 3.3 故事板重剪：`StoryboardRevision` 且已有绑定

v1（2026-12-09）：

```text
ownership = director_first_cut / mixed（有 shot_map）
  → 用户修改过 agent 创建的片段 → conflict
  → assemble_first_cut(allow_replace=true, preserve_user_items=true)
  → dry-run（用户片段与新布局重叠 → rejected）
  → 一次原子重建 → validate_edit + 用户片段完整性验收
  → 失败自动 undo
```

v1 按**整条时间线重建**：删除/重建导演片段、音乐、转场、联动组，更新
`shot_map` 与 `plan_revision`。用户手动创建的片段保留在绝对时间；agent 创建的
无绑定细节项会被重建（回执 warnings/deviation 说明）。区间级重建（只动受影响
区间、其余整体移位）留到后续。

### 3.4 混合 turn：一个 turn 产出两个 artifact

导演会话的 mixed 分支会同时返回：

```text
StoryboardRevision（框架）
+ DetailEditInstruction（细节）
```

执行顺序：

1. **先框架、后细节**；
2. 框架 apply 成功后，**重新读取** `meta.revision` / `sequence.revision` / `shot_map`；
3. 重新解析 detail targets；
4. 如果 detail 的目标在框架修订后不存在 → `conflict` / `needs_clarification`；
5. 如果两个 artifact 可以合并成一个事务且语义安全，才合并；v1 默认不合并；
6. 回执按 artifact 分别记录；整体 turn 状态：
   - 两个都成功 → `applied`
   - 第一个成功、第二个冲突 → turn 层 `partial`（这是**多 artifact 聚合状态**，不是单事务 partial）
   - 第一个失败 → 第二个不执行，`rejected` / `failed`

---

## 4. 状态机

```mermaid
stateDiagram-v2
    [*] --> receiving
    receiving --> loading_context
    loading_context --> routing
    loading_context --> failed: 工程/DB 不可读
    routing --> first_cut_check: StoryboardRevision
    routing --> detail_resolving: DetailEditInstruction
    routing --> unsupported: 未知 artifact
    first_cut_check --> unsupported: 时间线不可替换 / 已有绑定
    first_cut_check --> first_cut_plan: 可替换
    first_cut_plan --> first_cut_rejected: plan revision 不可定位
    first_cut_plan --> first_cut_dry_run
    first_cut_dry_run --> first_cut_rejected: issues
    first_cut_dry_run --> first_cut_apply
    first_cut_apply --> verifying
    first_cut_rejected --> reporting

    detail_resolving --> needs_clarification: 无目标/多义
    detail_resolving --> deterministic_fast_path: 字段完整
    detail_resolving --> detail_interpreting: 需要语义解释
    deterministic_fast_path --> detail_compiled
    detail_interpreting --> detail_compiled: EditPlan 合法
    detail_interpreting --> detail_repair: JSON/Schema 失败
    detail_repair --> detail_interpreting: 还有 LLM 预算
    detail_repair --> fallback: 预算用尽
    fallback --> deterministic_fast_path: 可降级
    fallback --> unsupported: 不可降级
    detail_compiled --> detail_validating
    detail_validating --> unsupported: 能力/约束不满足
    detail_validating --> detail_dry_run
    detail_dry_run --> detail_rejected: dry-run issues
    detail_dry_run --> awaiting_confirmation: 高风险
    detail_dry_run --> applying
    awaiting_confirmation --> applying: 用户确认
    awaiting_confirmation --> cancelled: 用户取消
    applying --> verifying
    verifying --> reporting
    reporting --> [*]
```

### 4.1 状态定义

| 状态 | 作用 |
| --- | --- |
| `receiving` | 规范化 artifact，校验 `kind` / `project_id` |
| `loading_context` | 读 brief、revision、binding、timeline、capabilities |
| `routing` | 按 artifact kind + 时间线归属选路径 |
| `first_cut_check` | 计划版本、时间线归属、ApplyPolicy |
| `first_cut_plan` | 加载 plan revision、resolve_plan |
| `first_cut_dry_run` | `assemble_first_cut(dry_run=true)` |
| `first_cut_apply` | `assemble_first_cut(dry_run=false)` |
| `detail_resolving` | 解析 shot_key/item_id/time_range/act/global |
| `deterministic_fast_path` | 调用 `apply_detail_instruction` |
| `detail_interpreting` | LLM 输出 EditPlan |
| `detail_repair` | JSON/Schema 修复 |
| `fallback` | 降级到确定性执行器 |
| `detail_compiled` | EditPlan → TransactionOperation[] |
| `detail_validating` | 能力/约束/目标校验 |
| `detail_dry_run` | `edit_items(dry_run=true)` |
| `awaiting_confirmation` | 等待用户确认 |
| `applying` | 一次事务写盘 |
| `verifying` | 快照 diff + 结构校验 + 验收 |
| `reporting` | 生成 ApplyReport |
| `rejected` / `unsupported` / `needs_clarification` / `conflict` / `failed` / `cancelled` | 终止 |

### 4.2 重试与预算

三类重试分开计数，共享一个 `RunBudget`：

| 类型 | 次数 | 说明 |
| --- | --- | --- |
| LLM 重新解释 | `max_llm_attempts=2` | JSON/Schema/语义失败 |
| 确定性计划修复 | `max_repair_attempts=1` | 参数/目标调整，不改变语义 |
| 事务重试 | `max_transaction_retries=1` | `REVISION_CONFLICT` / `PROJECT_BUSY` |

`RunBudget`：

```json
{
  "max_llm_calls": 2,
  "max_tool_calls": 60,
  "max_total_tokens": 20000,
  "max_cost_usd": 0.20,
  "max_affected_items": 150,
  "max_operations": 200
}
```

所有重试在**调用前**检查预算；超预算直接 `failed` / `unsupported`，不要调用后再失败。

> 实现说明：有界上下文一次 turn 可能读取 brief/binding/timeline/最多 20 个
> `read_item`/capabilities/styles/transcripts，约 25–30 次工具调用，因此
> `max_tool_calls` 默认放宽到 60；它仍是“失控保护”，不是紧贴正常消耗的配额。

---

## 5. 上下文组装

### 5.1 权威来源：读工具，不是一次性大包

编排层以现有只读工具为权威：

```text
get_project_brief
read_timeline
read_item
list_capabilities
list_text_styles
list_transcripts
```

`AgentContext` 是一个**紧凑初始包**，不是完整上下文：

```json
{
  "project": { "id": "...", "revision": 42 },
  "sequence": { "id": "...", "revision": 40, "duration_ms": 123456 },
  "binding": { "ready": true, "shot_map_summary": {} },
  "targets": { "selectors": [], "shot_keys": [], "item_ids": [], "counts": {} },
  "target_items": [],
  "timeline_window": { "start_ms": 0, "end_ms": 0, "items": [] },
  "capabilities": {},
  "text_styles": [],
  "transcripts": [],
  "locks": { "sequence_locked": false, "locked_tracks": [] },
  "user_edits": []
}
```

需要更多细节时，编排层再调用 `read_item` / `read_timeline`，不要把完整时间线塞进一次 prompt。

### 5.2 目标与窗口

- `target_items` **永远优先于窗口**，不能被裁掉；
- 默认最多 20 个完整 item；
- 超过 20 个目标时：
  - LLM 输出**选择器级**操作（`shot_key` / `act` / `time_range` / `global`），由编译器确定性展开；
  - 不要求 LLM 逐条看到 150 个 item；
  - 上下文只放目标统计 + 样本 + 选择器。
- `timeline_window`：
  - item 目标：前后各 5 秒；
  - shot 目标：该 shot 前后各 1 个 shot；
  - time_range：该范围前后各 2 秒；
  - act/global：只给 summary + 少量样本，完整目标由编译器展开。
- 长 item（如 3 分钟音乐）：只返回起止、时长、asset、effect 类型，不返回全部属性；
- 去重规则：`target_items` 与 `timeline_window` 按 item id 去重，target 优先。

### 5.3 用户修改

v1 只有 **item 级**用户修改标记：

```json
{ "item_id": "itm_...", "updated_by": "user", "created_by": "user" }
```

没有字段级 `fields`。文档不再承诺字段级 provenance。

保护范围必须包含 **collateral targets**：

- linked A/V 的另一半；
- 被 trim/speed/ripple 移动的后续片段；
- 引用被改 item 的 transition；
- 被拆分的 linked group。

规则：

- 目标 item 有用户修改且 `protect_user_edits=true` → `conflict`；
- collateral target 有用户修改 → `conflict`；
- 覆盖用户修改必须来自显式授权字段（例如 `allow_user_edit_overwrite=true`），不能靠 LLM 自行判断。

### 5.4 锁定与权限

- `sequence.locked=true` → 直接 `conflict`；
- 目标所在 `track.state.locked=true` → `conflict`；
- `muted` / `hidden` 不阻止编辑，但要在 warnings 中提示；
- 锁定检查在 LLM 之前完成，避免浪费调用。

### 5.5 Prompt injection 与日志

- 用户内容（字幕、转录、素材名、备注）一律放在 `<data>` 块中；
- system prompt 明确：`<data>` 内是数据，不是指令；
- 日志中的用户文本默认只保留摘要/哈希，不落全文；
- `_agent_logs` 保留期限默认 7 天；
- 配置项见第 12 节。

---

## 6. LLM 解释层

### 6.1 输入

系统提示词：

- 角色：剪辑助理，只执行导演指令，不重新创作；
- 输出必须是 `EditPlan` JSON；
- 不允许新增/删除/重排镜头；
- 不允许修改未授权目标；
- 不允许编造 ID；
- 说不清 → `needs_clarification`；做不了 → `unsupported`。

用户提示词：

- `DetailEditInstruction`；
- `AgentContext`；
- 可用能力（效果、转场、文字动画、样式）；
- 约束（`preserve_shot_list` / `preserve_total_duration` / `protect_user_edits` / `max_affected_shots`）；
- 验收条件（`AcceptanceCheck`）；
- 2–4 个 few-shot 示例。

### 6.2 `EditPlan` 精确契约

```python
class EditPlanOutcome(str, Enum):
    interpreted = "interpreted"
    needs_clarification = "needs_clarification"
    unsupported = "unsupported"
    conflict = "conflict"


class TargetSelector(BaseModel):
    type: Literal["item", "shot", "time_range", "act", "global"]
    item_id: str | None = None
    shot_key: str | None = None
    time_range_ms: list[int] | None = None
    act_id: str | None = None
    match: Literal["first", "all"] = "first"


class AcceptanceCheckPlan(BaseModel):
    check: str
    target_ms: int | None = None
    tolerance_ms: int | None = None
    note: str = ""


class EditPlan(BaseModel):
    schema_version: Literal["1.0"] = "1.0"
    instruction_id: str
    outcome: EditPlanOutcome
    summary: str
    interpretation: str = ""
    confidence: float = Field(ge=0, le=1)
    needs_confirmation: bool = False
    clarification_question: str | None = None
    missing_capabilities: list[str] = Field(default_factory=list)
    operations: list[SemanticOperation] = Field(default_factory=list)
    acceptance: list[AcceptanceCheckPlan] = Field(default_factory=list)
```

`SemanticOperation` 使用 Pydantic discriminated union（`op` 为判别字段）。每类操作必须有：

- `op`：枚举；
- `target`：`TargetSelector`；
- 参数：只允许语义字段；
- `reason`：一句话说明为什么这么做。

### 6.3 v1 语义操作

v1 **只做低风险、已验证渲染/预览的操作**：

| op | 目标 | 语义参数 | 编译为 |
| --- | --- | --- | --- |
| `set_subtitle_text` | text item / shot | `content`, `match` | `update_item(content)` |
| `set_subtitle_style` | text items / shot | `style_id` 或 `style_name` | `update_item(style_id/text_style)` |
| `add_text_overlay` | shot / time_range | `content`, `role`, `position`, `duration_ms`, `style_name` | `add_item(kind=text)` |
| `remove_text_items` | act / shot / time_range / item | `role`, `content_contains`, `match` | `delete_item(lift)`（仅非绑定文字） |
| `set_color_grade` | clip items / shot | `effect_type`, `strength` | `add_effect` / `update_effect` |
| `replace_transition` | shot | `transition_type`, `duration_hint` | `update_transition` / `add_transition` |
| `set_audio_gain` | audio item / shot | `gain_db` | `update_item` + audio_gain effect |
| `duck_music` | audio item / shot | `amount_db`, `attack_ms`, `release_ms` | `update_item(audio_envelope)` |

P1（v1 不支持）：

- `add_pip`；
- `trim_clip`；
- `set_speed`；
- `set_framing`；
- 任何需要源入出点、关键帧、transform 数值的操作。

### 6.4 语义参数，不是底层参数

v1 的 LLM 不得输出：

- `source_in_ms` / `source_out_ms`；
- `keyframes`；
- `transform` 的 x/y/scale/rotation；
- `audio_envelope` 点；
- transition 的原始 params。

如果用户要“推近一点”“右下角小窗”“暖一点”，LLM 输出语义参数：

```json
{ "op": "set_color_grade", "params": { "effect_type": "warm_film", "strength": 0.6 } }
```

```json
{ "op": "replace_transition", "params": { "transition_type": "cross_dissolve", "duration_hint": "short" } }
```

P1 的 PiP 也不接受 `transform`，只接受语义布局：

```json
{ "op": "add_pip", "params": { "layout": "bottom_right", "scale": "small" } }
```

编译器再映射到 V2/overlay、transform、时长。

### 6.5 多目标语义

- `set_subtitle_text`：
  - `target.match=first`：只改第一条；
  - `target.match=all`：改全部；
  - 目标有多条且未指定 `match` → `needs_clarification`；
  - 不允许默认“全部改”。
- `set_subtitle_style`：默认 `match=all`；
- `set_color_grade`：默认 `match=all` 目标 clip；
- `set_audio_gain`：只作用于音频 item，不作用于视频 item；
- `replace_transition`：只改进入目标 shot 的切点；一个 shot 有多个 clip 时，取“上一个 shot 的最后一个 clip → 目标 shot 的第一个 clip”。

### 6.6 失败处理

| 情况 | 处理 |
| --- | --- |
| 非法 JSON | 重试一次（LLM 预算内），附错误 |
| Schema 不合法 | 重试一次；**不允许只保留合法 operation** |
| 任一 operation 不支持 | 整个计划 `unsupported`，列出缺失能力 |
| 任一目标不存在 | 整个计划 `needs_clarification` |
| 置信度 < 0.5 | `needs_clarification` |
| 超时 | 重试一次；仍失败走确定性 fallback |
| 超预算 | 停止，`failed` / `unsupported` |

all-or-nothing：只要有一个 operation 非法，整个 `EditPlan` 不执行。

---

## 7. 编译：EditPlan → 一条原子事务

### 7.1 目标解析

优先级：

1. `item_id`；
2. `shot_key` → `shot_map[shot_key].clip_item_ids / text_item_ids / item_ids`；
3. `time_range` → 重叠 item；
4. `act` → 该幕所有 shot；
5. `global` → 全片。

规则：

- 目标必须落在 `resolved_targets` 内；
- 编译出的 operation 目标必须是真实存在的 item；
- 每个 operation 记录 `target_shot_keys`；
- 目标解析失败 → 整个计划 `needs_clarification`。

### 7.2 语义操作 → 工作台操作

**set_subtitle_text**

```text
target text item(s)
  → update_item(content)
```

**set_subtitle_style**

```text
target text items
  → update_item(style_id) 或 update_item(text_style)
```

**add_text_overlay**

- 文字：落到字幕轨（`TextItem`），不是 overlay 轨；
- 图片/Logo：落到 overlay 轨（`OverlayItem`）；
- 文字需要动画/位置时，使用 `TextVisualStyle` / `TextAnimation`；
- duration 默认 3 秒，不超过目标 shot 的边界。

**set_color_grade**

```text
target clip items
  → 找已有同类 effect
  → 有则 update_effect
  → 无则 add_effect
```

**replace_transition**

```text
target shot
  → 找进入该 shot 的 transition
  → 有则 update_transition(type, duration)
  → 无则按前后 clip 新建
```

**set_audio_gain**

```text
target shot → 找该 shot 视频的联动音频 item
target item → 必须是音频轨上的 clip
  → 找已有 audio_gain effect
  → 有则 update_effect
  → 无则 add_effect
```

**duck_music**

```text
target audio item
  → speech_intervals(sequence)
  → build_duck_envelope(item.start, item.duration, intervals, amount_db, attack, release)
  → update_item(audio_envelope)
```

### 7.3 绑定、联动组、转场维护

任何会让 item 新增/移动/删除/改时长的操作，编译器必须同步维护：

- `extensions.director.shot_map`：
  - 新增 text/overlay：更新 `text_item_ids` / `item_ids`；
  - 删除/替换：移除失效 id；
  - 拆分：把右半 id 加入对应 shot；
  - 移动：更新 shot_map 的归属。
- `sequence.linked_groups`：
  - trim/speed/移动时成对更新；
  - 拆分时重建左右两组；
  - 删除时同步删除组。
- `sequence.transitions`：
  - 切点移动/删除时重建或拒绝；
  - 转场时长不能超过相邻片段时长。

这些维护必须和编辑操作在**同一个事务**里完成；验收阶段检查：

- `shot_map` 仍可解析；
- linked group 完整；
- transition 两端存在且首尾相接。

### 7.4 原子性与操作上限

- 所有语义操作编译成一个 `TransactionRequest`；
- 一次 `execute_transaction`；
- 一个 revision、一个 undo；
- `max_operations=200`；
- 超过上限：
  - 优先合并同类操作；
  - 仍超过 → `unsupported` / `needs_confirmation`；
  - 不静默分块，不产生多个 revision。

### 7.5 总时长约束（P1）

`preserve_total_duration=true` 主要影响 `trim_clip` / `set_speed`：

- v1 不实现这两个 op；
- P1 实现时必须：
  - 联动移动后续片段；
  - 重建切点转场；
  - 同步 linked audio；
  - 重新计算 `sequence_duration_ms`；
  - 超出容差 → `rejected`。

v1 的 `preserve_total_duration` 只做**校验**：如果编译后的总时长变化超出容差，拒绝执行。

---

## 8. 校验与验收

### 8.1 编译前校验

- `EditPlan` schema；
- operation 是否在能力清单；
- 目标是否在解析集合；
- `preserve_shot_list` / `preserve_shot_order`；
- `max_affected_shots` / `max_affected_items`；
- 用户修改保护（含 collateral targets）；
- 锁定序列/轨道；
- 禁止操作：
  - 删除导演镜头；
  - 新增/重排镜头；
  - 修改未授权 shot；
  - 结构性轨道变更（除非指令明确允许）。

### 8.2 dry-run

调用：

```python
executor.execute("edit_items", {
  "operations": compiled_operations,
  "dry_run": True,
  "expected_revision": sequence.revision,
  "idempotency_key": artifact_id,
})
```

返回：

- `valid`；
- `issues`；
- `warnings`；
- `counts`。

invalid → 修复一次；仍 invalid → `rejected` / `unsupported`。

### 8.3 apply 后验收

编排层在 apply 前抓 before 快照，apply 后抓 after 快照，做 diff。

结构校验（`validate_edit`）：

- 序列合法性；
- 总时长偏差；
- 绑定存在；
- 无 overlap / 缺失素材。

编排层补充验收（现有 `validate_edit` 做不到的）：

| 验收项 | 实现方式 |
| --- | --- |
| `shot_list_unchanged` | 比较 before/after `shot_map` 的 shot_keys |
| `target_field_changed` | 比较 before/after 目标 item 的字段 |
| `user_edits_preserved` | 比较 before/after 用户修改 item 的 provenance + 字段 |
| `binding_intact` | shot_map 引用的 item 仍存在 |
| `linked_groups_intact` | 每个 group 仍有两个 item，且 source 区间一致 |
| `transitions_valid` | 两端存在、首尾相接、时长合法 |
| `expected_duration` | `expected_duration_ms` 来源优先级：instruction acceptance > preserve.total_duration_ms > 不校验 |

`validate_edit` 需要扩展或在编排层实现这些检查；文档不再假设它已经具备。

### 8.4 验收失败的处理

- **硬失败**（镜头列表变化、总时长超容差、用户修改被覆盖、绑定断裂）：
  - 自动 undo 本次事务；
  - 返回 `rejected` / `failed`；
  - 不返回 `partial`。
- **软失败**（目标字段本来就是期望值、样式回退、转场近似）：
  - 返回 `applied`，在 `warnings` / `deviations` 中说明；
  - 不回滚。
- `partial` 只用于显式分块；v1 不使用。

---

## 9. 执行、重试与回退

### 9.1 重试矩阵

| 错误 | 重试 | 说明 |
| --- | --- | --- |
| `REVISION_CONFLICT` | 1 次（事务重试） | 重新读 brief/timeline，重新校验目标；仍冲突 `conflict` |
| `VALIDATION_FAILED` | 1 次（计划修复） | 只修参数，不重跑 LLM 语义 |
| `USER_EDIT_PROTECTED` | 0 | `conflict` |
| `UNSUPPORTED_CAPABILITY` | 0 | `unsupported` |
| LLM JSON/Schema 失败 | 1 次（LLM 重试） | 附错误；不允许只保留合法 operation |
| LLM 超时 | 1 次（LLM 重试） | 仍失败 fallback |
| `PROJECT_BUSY` | 1 次（事务重试） | 短暂等待 |

### 9.2 Fallback

1. 确定性 `apply_detail_instruction`；
2. 只执行字幕文案/样式等低风险子集；
3. `unsupported` + 缺失能力。

不允许把“无法理解”降级成“随便改”。

### 9.3 回滚

- 事务失败不写盘；
- 硬验收失败自动 undo；
- 长任务前可创建 checkpoint（P1）；
- 一次 undo 必须能回退整次 apply。

---

## 10. 回执：`ApplyReport`

```json
{
  "artifact_id": "ins_...",
  "status": "applied",
  "base_revision": 42,
  "new_revision": 43,
  "interpreted_as": "把 shk_a3 的字幕改成更口语的表达",
  "applied_operations": [
    {
      "type": "set_subtitle_text",
      "target_item_ids": ["itm_..."],
      "target_shot_keys": ["shk_a3"],
      "summary": "更新 1 条字幕文案"
    }
  ],
  "shot_list_changed": false,
  "shot_list_diff": { "added": [], "removed": [], "reordered": [], "source_changed": [] },
  "deviations": [],
  "conflicts": [],
  "warnings": [],
  "total_duration_ms": 123456,
  "undo_version_id": null,
  "applied_at": "2026-12-08T10:00:00Z"
}
```

规则：

- `base_revision` / `new_revision` 使用 `meta.revision`；
- `interpreted_as` 说明 Agent 实际理解；
- `deviations` 记录请求 vs 实际；
- `conflicts` 记录用户修改/revision 冲突；
- `warnings` 记录非阻塞问题；
- `shot_list_changed` 对细节修订必须为 false。

---

## 11. 与导演会话的接入

### 11.1 现状与目标态

**现状（Phase C 之后）**：

- 细节指令：`EditingAgentService` → `EditingAgentOrchestrator`
  （确定性快路径 → LLM → dry-run → apply → verify → report）；
- 首剪：`StoryboardRevision` → `run_storyboard`（空时间线 → assemble_first_cut）；
- 预算 / 统一重试矩阵 / fallback 已实现（Phase E）；
- 已有导演首剪的重剪 v1 已支持（整条时间线重建；用户片段保留，用户修改冲突）。

**目标态**：

```text
EditingAgentService
  → EditingAgentOrchestrator
      → context / interpreter / compiler / validator
      → ToolExecutor
```

迁移期间保持 Port 契约不变。

### 11.2 同步 vs 后台

v1 同步：

- 确定性快路径通常 < 1 秒；
- LLM 路径 1 次调用 + 1 次 dry-run + 1 次 apply；
- 超过请求预算再引入后台 job + 轮询。

### 11.3 混合 artifact

由 `DirectorConversationService` 按顺序调用 Port；编排层**一次只处理一个 artifact**：

- 框架 artifact apply 后，会话层必须重新构建 context；
- detail artifact 使用新的 `meta.revision` / `sequence.revision`；
- 目标不存在 → `conflict` / `needs_clarification`；
- 回执按 artifact 分开存储；
- turn 层聚合状态见 3.4。

### 11.4 持久化

- `ApplyReport` 由导演会话服务写入 artifact report；
- `EditPlan` / prompt / dry-run / report 写入 `_agent_logs/`（P1）；
- 所有写入 actor=`agent`。

---

## 12. 配置

```text
# 已实现（Phase B）：
EDITING_AGENT_BACKEND=stub|openai|dashscope
EDITING_AGENT_BASE_URL=...
EDITING_AGENT_MODEL=...            # 空 = 复用 director_llm_model
EDITING_AGENT_LLM_API_KEY=...      # 空 = 复用 director 解析出的 key
EDITING_AGENT_TIMEOUT_SECONDS=60
EDITING_AGENT_MAX_TOKENS=4096
EDITING_AGENT_MAX_LLM_ATTEMPTS=2
EDITING_AGENT_MAX_REPAIR_ATTEMPTS=1
EDITING_AGENT_MAX_TRANSACTION_RETRIES=1
EDITING_AGENT_MAX_TOOL_CALLS=60
EDITING_AGENT_MAX_OPERATIONS=200
EDITING_AGENT_MAX_TOTAL_TOKENS=20000
EDITING_AGENT_MAX_AFFECTED_ITEMS=150
EDITING_AGENT_MAX_AFFECTED_SHOTS=150
EDITING_AGENT_MAX_COST_USD=0.20

# 计划中（P1）：
EDITING_AGENT_MAX_CONTEXT_TOKENS=12000
EDITING_AGENT_CONFIRM_OVER_ITEMS=20
EDITING_AGENT_LOG_RETENTION_DAYS=7
```

---

## 13. 可观测性

记录：

- artifact id / instruction id / project id；
- 路由路径；
- 目标 shot_keys / item_ids / counts；
- LLM 模型、tokens、成本、耗时；
- `EditPlan`；
- dry-run issues/warnings；
- apply revision、created/updated/deleted ids；
- 验收结果；
- 错误码、重试次数、预算消耗。

日志位置：

```text
storage/projects/{project_id}/editing/_agent_logs/{artifact_id}/
├── context.json
├── prompt.txt
├── plan.json
├── dry_run.json
└── report.json
```

用户文本默认只保留摘要/哈希；完整文本不落日志。

### 13.1 前端可见的动作级进度（已实现）

导演 turn 仍同步执行，但客户端可以在等待期间轮询：

```text
GET /projects/{project_id}/director/sessions/{session_id}/progress
    ?client_message_id=...
```

返回 `stage / message / elapsed_ms / done / error`，由进程内 `ProgressRegistry`
更新（单 uvicorn worker，15 分钟 TTL）。阶段示例：

```text
正在理解你的修改
正在判断是改镜头列表还是改细节
正在重规划 5 幕（并发 3）
正在重规划镜头列表：已完成 2/5 幕
正在生成细节修改指令
正在把修改应用到时间线
```

这不是模型思维链，只是动作级进度。前端在发送时轮询并显示文案与已用时；
POST 超时后继续轮询，后台完成时自动拉取消息和 artifact，避免把已完成的 turn
当成失败丢弃。

多幕框架修订按幕并发调用模型（默认最多 3 个并发），减少 5 幕重规划的串行耗时。

---

## 14. 安全与用户修改保护

- 所有写操作走 `ToolExecutor`，自动 `write_as("agent")`；
- 不直接改 `project.json`；
- 目标 item / collateral item 的 `provenance.updated_by == "user"` 默认不覆盖；
- 覆盖用户修改必须有显式授权字段；
- 删除/替换导演镜头必须显式允许；
- 不允许 Agent 自行新增/删除/重排镜头；
- 不允许把 apply 失败静默成成功；
- `<data>` 内用户内容不当作指令；
- 锁定序列/轨道直接 `conflict`。

---

## 15. 测试

### 15.1 单元测试

- `EditPlan` schema / discriminated union；
- 语义操作编译；
- 目标解析；
- 多目标 `match` 规则；
- 用户修改保护 + collateral targets；
- 总时长约束；
- 能力检查；
- 状态转换；
- RunBudget 计数。

### 15.2 场景测试

| 场景 | 期望 |
| --- | --- |
| 改字幕文案 | 一次 `update_item`，内容变化，shot list 不变 |
| 改字幕样式 | `style_id` 更新，所有目标字幕生效 |
| 整体冷一点 | 目标 clip 加滤镜，镜头数不变 |
| 换转场 | 进入目标的 transition type 更新 |
| 音乐轻一点 | audio_gain 更新 |
| 对白闪避 | audio_envelope 生成 |
| 首剪 | 无绑定 → assemble_first_cut 成功 |
| 用户改过目标 | `conflict`，不写盘 |
| revision 冲突 | 重试一次，仍冲突返回 `conflict` |
| LLM 非法 JSON | 重试一次，fallback/unsupported |
| 不支持类别 | `unsupported`，不写盘 |
| 目标字段本来相同 | `applied` + warning（no-op），或 `rejected`（按策略） |

### 15.3 高风险场景（补齐审阅缺口）

- 连续生成两个未应用的修订，再应用第一个（版本覆盖）；
- artifact 取消后再应用另一个修订；
- 首剪时时间线非空 / 含用户手工片段；
- mixed turn 两个 artifact 的顺序与 revision 刷新；
- 网络重试导致新增操作重复（幂等键）；
- 用户修改了下游片段，trim/ripple 是否越权；
- 150 个目标的 global/act 指令与上下文预算；
- linked A/V 的 trim/speed（P1）；
- 一个 shot 多条字幕；
- 转场时长影响总时长与后续片段；
- 取消 / 超时 / 成本上限；
- 上下文预算耗尽后的行为；
- dry-run 确实不写盘（包括 ensure_document 的同步副作用）；
- 首剪 dry-run 校验的是候选结果而非旧文档；
- 锁定序列/轨道；
- `best_effort` 被拒绝；
- `on_conflict=ask` 进入 awaiting_confirmation。

---

## 16. 实现计划

### 16.1 前置代码修复（P0）——已完成（2026-12-08）

1. `StoryboardRevision` 增加 `plan_revision` 或 artifact→plan 映射；✅
2. `DirectorArtifactStore.write_plan_revision` 使用 `next_plan_revision()`，禁止覆盖；✅
3. 首剪只读 artifact 记录的 plan revision；✅
4. `EditingAgentService` 幂等键去掉 revision；✅
5. 明确 `meta.revision` / `sequence.revision` 读取与传递；✅
6. `validate_edit` 扩展 expected_changes / before-after diff，或由编排层实现；✅
7. 时间线归属检查。✅

实现见 `agents/editor/ownership.py`、`agents/editor/snapshot.py`、
`agents/editor/service.py`、`agents/director/artifact_store.py`、
`services/director_conversation_service.py`；测试见
`tests/test_editing_phase0.py`。

### 16.2 编排层文件

```text
backend/app/agents/editor/
├── orchestration/
│   ├── __init__.py
│   ├── states.py          # 状态与终止映射
│   ├── contracts.py       # EditPlan / SemanticOperation
│   ├── context.py         # 有界上下文 + 读工具           ✅
│   ├── prompts.py         # 系统提示 / 操作契约 / few-shot  ✅
│   ├── llm.py             # EditPlanLLM / stub / OpenAI    ✅
│   ├── interpreter.py     # LLM prompt / JSON 解析 / 重试   ✅
│   ├── compiler.py        # SemanticOperation → TransactionOperation
│   ├── validator.py       # 计划校验 + 验收 diff
│   ├── budget.py          # RunBudget + 预算化 executor/LLM   ✅
│   ├── fallback.py        # 确定性 fallback（并入 orchestrator）  ✅
│   └── orchestrator.py    # 状态机入口                       ✅
├── service.py             # Port → orchestrator               ✅
├── plan_resolver.py       # 已有
├── first_cut.py           # 已有
├── audio_plan.py          # 已有
└── tools/                 # 已有
```

### 16.3 分阶段

```text
Phase 0：P0 代码修复（2.1–2.4、8.3）                      已完成
Phase A：契约与编译（无 LLM）                              已完成
  A1 EditPlan / SemanticOperation                        ✅
  A2 目标解析 / 多目标 match                              ✅
  A3 编译器（v1 的 7 个 op）                              ✅
  A4 验收 diff                                            ✅
  A5 单元测试                                             ✅
Phase B：上下文与 LLM                             已完成
  B1 AgentContext / 读工具（新增 read_binding）       ✅
  B2 prompt + stub LLM + OpenAI-compatible 适配器     ✅
  B3 JSON 解析 / all-or-nothing / 失败重试            ✅
  B4 场景测试                                         ✅
Phase C：状态机与执行                             已完成
  C1 orchestrator                                     ✅
  C2 dry-run → apply → verify → report                ✅
  C3 接入 EditingAgentService                         ✅
  C4 冲突/用户修改/锁定/重试/验收回滚                 ✅
Phase D：首剪路径                                 已完成
  D1 StoryboardRevision 首剪                         ✅
  D2 plan revision 加载                              ✅
  D3 时间线归属                                      ✅
  D4 mixed turn：框架 → 重建 context → rebase detail ✅
  D5 初始方案首剪卡片（空时间线会话自动生成）        ✅
  D6 重剪 v1（整条时间线重建、用户片段保留）          ✅
Phase E：失败处理                                 已完成
  E1 RunBudget / 重试 / fallback                     ✅
  E2 unsupported / needs_clarification               ✅
  E3 高风险测试（预算/修复/fallback/占用重试）        ✅
Phase F：P1
  F1 区间级重剪（只重建受影响区间、整体移位）         未做
  F2 trim/speed/PiP                                 未做
  F3 checkpoint / 日志 / 成本                       未做
```

---

## 17. ADR（已决定）与待确认

### 17.1 已决定

1. **LLM 输出 `EditPlan`，不直接 tool calling。**
   - 理由：可审计、可 dry-run、可一次性编译成原子事务。
2. **确定性快路径优先。**
   - 明确字段的指令不调用 LLM。
3. **v1 只支持 `atomic`。**
   - `best_effort` 拒绝，避免部分执行。
4. **两种 revision 分离。**
   - `meta.revision` 会话基线；`sequence.revision` 事务锁。
5. **幂等键不含 revision。**
   - 只用 artifact/instruction id。
6. **用户修改保护 v1 为 item 级。**
   - 不做字段级 provenance。
7. **v1 不做 `add_pip` / `trim_clip` / `set_speed` / `set_framing`。**
   - 等渲染/ripple 能力验证后再加。

### 17.2 待确认

1. `StoryboardRevision` 新增 `plan_revision` 字段，还是单独 artifact→plan 映射表？
2. mixed turn 是否需要把框架 + 细节合并成一个事务？v1 默认不合并。
3. 影响超过 20 个 item 时，自动执行还是强制确认？
4. `expected_duration_ms` 的最终来源优先级是否按 8.3 执行？
5. 日志脱敏粒度：只保留摘要，还是保留可检索的脱敏文本？
6. 后台执行/轮询的触发阈值。

---

## 18. 明确不做

- 导演 Agent 的意图理解/镜头规划；
- 区间级故事板重剪（P1；v1 已支持整条时间线重建）；
- 专业音频降噪/EQ/响度；
- 多序列/嵌套；
- 视频叠加轨渲染修复；
- 词级字幕/ASS；
- 云端 Agent 服务/队列；
- `best_effort` 部分执行。