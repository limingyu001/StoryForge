# 《剪辑 Agent 编排设计稿（v1）》审阅记录

> 审阅对象：`docs/editing-agent-orchestration-design.md`
> 审阅方式：只读。未修改原设计稿，也未修改任何业务代码。
> 目的：把设计稿内部的矛盾、与当前代码/契约不一致的地方整理成可逐条处理的问题清单。
> 日期：2026-12-08

---

## 0. 总体判断

设计稿的方向是对的：

- 导演负责“讲什么”，剪辑 Agent 负责“改哪里、怎么用工具表达”；
- LLM 限制在语义解释层，由确定性编译器落事务；
- 一次细节修订对应一次原子事务、一个 revision、一次撤销；
- 说不清、做不了、会覆盖用户修改时明确返回 `needs_clarification` / `unsupported` / `conflict`。

但目前它更像“架构宣言 + 实现清单”，还不是可以直接开工的设计稿。主要问题集中在四处：

1. **计划版本来源没有定死**；
2. **revision 权威与幂等语义没有定死**；
3. **状态、回执、验收契约彼此不一致**；
4. **上下文/语义操作层与现有代码和真实能力不一致**。

其中若干条按文档实现会直接改错方案、产生重复写入或丢用户数据，已在下面标为 P0。

---

## 1. 矛盾速查表

| # | 文档说法 | 实际/自相矛盾之处 |
| --- | --- | --- |
| 1 | 首剪按 `base.plan_revision + 1` 读取新方案 | `StoryboardRevision` 没有携带新 revision；`plan.v{N}.json` 会被同名覆盖；`next_plan_revision()` 存在但未使用 |
| 2 | 上下文同时出现 `project.revision` 与 `sequence.revision` | 代码里基线检查用 `document.meta.revision`，事务检查用 `sequence.revision`，文档未说明哪个是 `artifact.base.editing_revision` |
| 3 | “一次细节修订 = 一条原子事务” | 8.3 又说 apply 后验收失败返回 `partial`；原子事务不存在“部分写盘” |
| 4 | “LLM 不算时间线位置、不拼底层参数” | 6.3 的 `add_pip` / `trim_clip` / `set_framing` / `replace_transition` 直接要求 `transform`、`source_in_ms`、`keyframes`、`duration_ms` |
| 5 | “不要猜、不要静默部分执行” | 6.5 又要求 schema 修复时“只保留合法 operation”，等同于静默少做 |
| 6 | 状态里有 `needs_confirmation` / `needs_clarification` / `awaiting_confirmation` | `ApplyStatus` 没有 `needs_confirmation`，也没有 `cancelled`；文档 4.2 却把 `cancelled` 列为终止状态 |
| 7 | 验收要求 `shot_list_unchanged`、目标字段确实变化、用户修改未被覆盖 | 现有 `validate_edit` 只检查序列合法性、总时长偏差和绑定存在，无法判断字段变化/镜头列表不变 |
| 8 | `user_edits` 是字段级 `fields: ["text.content"]` | 代码只暴露 item 级 `user_modified`，没有字段级记录 |
| 9 | 固定 `AgentContext`，最多 20 个完整 item、80 个窗口 item、12k tokens | 同时又允许 `max_affected_items=150` / `max_affected_shots=150`；全局/幕级指令无法在上下文中覆盖全部目标 |
| 10 | `add_pip` 是 v1 前 8 个操作之一 | §18 明确“不包含视频叠加轨渲染修复”，能编译但未必能正确渲染 |
| 11 | `trim_clip` / `set_speed` 放 P1 | 7.4 的“总时长约束、联动移动后续片段、重建转场”主要就是为它们服务 |
| 12 | 首剪流程：`assemble_first_cut(dry_run=true)` → `validate_edit` | dry-run 不写盘，`validate_edit` 读取的是旧时间线，不是候选文档 |
| 13 | `ApplyPolicy` 已定义 `atomic/best_effort`、`on_conflict=ask` | 文档没有映射这些策略，且 `best_effort` 与“永远原子”的硬规则冲突 |
| 14 | 混合指令会同时产生 `StoryboardRevision` + `DetailEditInstruction` | 文档的 Port/状态机一次只处理一个 artifact，没有定义先后顺序和 revision 刷新 |

---

## 2. P0：按文档实现会直接改错或丢数据

### 2.1 `StoryboardRevision` 没有携带新 plan revision，文档却用 `base + 1` 取方案

**原稿位置**：3.1「首剪：StoryboardRevision 且没有绑定」。

文档写：

```text
read_plan_revision(plan_job_id, base.plan_revision + 1)
```

但 `StoryboardRevision` 的 payload 只有 `base.plan_revision`（旧版本），没有“这次修订生成的新版本号”。

**现状**：

- `plan_storyboard_revision` 用 `context.plan.plan_revision + 1` 生成新方案（`backend/app/agents/director/storyboard_revision.py:223`）；
- `DirectorArtifactStore.write_plan_revision` 直接写 `plan.v{N}.json`，同名覆盖（`backend/app/agents/director/artifact_store.py:74-79`），尽管文件注释声称 immutable；
- `DirectorArtifactStore.next_plan_revision()` 已经存在（`backend/app/agents/director/artifact_store.py:63`），但应用代码完全没有使用。

**后果**：

用户连续生成两个“改镜头列表”预览、都不立即应用时，两个 artifact 都会写成 `plan.v2.json`，后一个覆盖前一个。此时应用第一个 artifact，首剪读到的却是第二个方案。取消的 artifact 留下的 plan revision 也仍然可读。

**建议**：

- `StoryboardRevision` 明确携带 `plan_revision`（或持久化 artifact → plan revision 映射）；
- 写入时使用 `next_plan_revision()` 并禁止覆盖；
- 首剪按 artifact 记录的值读取，并校验 artifact 状态（cancelled / unsupported 不得应用）。

---

### 2.2 revision 权威不唯一，幂等键还会随 revision 变化

**原稿位置**：5.1 `AgentContext` 示例、第 10 节 `ApplyReport` 示例。

文档示例同时出现：

```json
"project": { "revision": 42 },
"sequence": { "revision": 40 }
```

但从未说明 `artifact.base.editing_revision` 对应哪一个。

**现状**：

- 导演会话的 `editing_revision` 取自 `document.meta.revision`（`backend/app/services/director_context_service.py:68`）；
- `EditingAgentService` 用它和 `artifact.base.editing_revision` 比较（`backend/app/agents/editor/service.py:120-123`）；
- 真正执行事务时，`expected_revision` 比较的是 `sequence.revision`（`backend/app/editing/transactions.py:59`、`backend/app/editing/plan_apply.py:74`）。

一旦两个 revision 因某次操作不同步，就会出现“基线检查通过、事务检查冲突”或相反的情况。

更危险的是幂等键：

```python
f"director:{artifact.instruction_id}:{sequence.revision}"
```

（`backend/app/agents/editor/service.py:149-152`）

成功 apply 后 `sequence.revision` 变了；如果客户端因响应丢失而重试，同一个 artifact 会生成新的幂等键，`edit_items` 的 replay 机制失效，`add_text_overlay` / `add_pip` 这类新增操作可能重复写入。

**建议**：

- 文档明确两种 revision 的职责：`document.meta.revision` 用于会话基线，`sequence.revision` 用于事务乐观锁；
- `artifact.base.editing_revision` 只对应其中一种，不得混用；
- 幂等键只基于 artifact/instruction id，revision 只用于冲突校验。

---

### 2.3 “没有绑定 = 首剪”不是一个安全判定

**原稿位置**：3.1 的判断条件、3.3 的“不要把删了重铺整条时间线当重剪”。

文档的判定是：

```text
extensions.director.shot_map 为空
或 first_cut_at 为空
```

这是“或”，意味着一个半绑定/历史遗留工程也会被判为首剪，然后走 `replace`。

**现状**：

- `preserve_user_items` 只保留 `provenance` 为 user 的片段（`backend/app/agents/editor/tools/plan.py:137-146`）；
- 其它 agent 创建片段会被清空；
- 保留的用户片段仍在原绝对时间，新方案又要从头铺轨，二者很容易重叠，最终 dry-run 失败或留下碎片。

**文档没有回答**：时间线是空的、是导演首剪建的、还是用户手工搭的？这三种情况不能共用同一个 `replace` 分支。

**建议**：

- 增加“时间线归属”检查（空时间线 / 由当前 plan 首剪 / 用户手工/混合）；
- 非空时间线必须显式确认，或提供 merge/reconcile 路径；
- `preserve_user_items` 需要处理保留片段与新布局的重叠、转场、绑定关系，而不只是保留 id。

---

### 2.4 一个 turn 产出两个 artifact 的情况完全没设计

**原稿位置**：第 3、4、11 节均按“一次处理一个 artifact”描述。

**现状**：

导演会话的 mixed 分支会同时返回 `StoryboardRevision` 和 `DetailEditInstruction`（`backend/app/agents/director/revision_orchestrator.py:68-106`）。服务层随后按顺序遍历 artifact 并应用（`backend/app/services/director_conversation_service.py:267-273`），但 context 只在 turn 开始时构建一次。

文档没有定义：

- 先应用哪个；
- 框架修订改变镜头/绑定后，detail 的 `base.editing_revision` 和 `item_ids` 如何处理；
- 两个 artifact 是两条事务还是合并成一条；
- 第一个应用成功、第二个冲突时，整体回执是什么状态。

一旦首剪接入 `EditingAgentService`，第二个 artifact 会因为 revision 已变化而直接 `REVISION_CONFLICT`，或者作用在已被替换的旧 item 上。

**建议**：

- 明确混合 turn 的执行顺序：先框架、后细节；
- 框架应用后重建 context，再重新解析 detail 目标；
- 或者把两者编译进同一个事务（若语义允许）；
- 在回执中定义“部分成功”的明确状态和撤销策略。

---

### 2.5 “原子事务”和 `partial` 自相矛盾

**原稿位置**：4.2 终止状态、7.3 原子性、8.3 apply 后验收。

- 4.2 说 `partial` 只在“显式允许分块”时出现；
- 8.3 又说“apply 后验收失败 → 返回 `partial`”。

如果真的是一个原子事务，写盘成功但验收失败，它不是 partial，而是 **applied but verification failed**。

**建议**：

- 明确选择：验收失败自动 undo，返回 `rejected/failed`；
- 或引入 `applied_with_warnings` / `verification_failed`；
- 不要把“已完整写盘但结果不对”和“只应用了一部分”混在同一个 `partial` 里。

---

### 2.6 “只保留合法 operation”违背“不要猜”

**原稿位置**：6.5 LLM 失败处理。

文档写：

```text
Schema 不合法 → 修复一次，只保留合法 operation
```

如果用户要求三件事，其中一件参数非法，静默丢掉它、执行另外两件，就是未经用户同意的部分执行；同样，“目标不存在 → needs_clarification”也没说是一个目标缺失就整体拒绝，还是只跳过它。

**建议**：

- 明确 all-or-nothing：任何 operation 非法/不支持，整个 `EditPlan` 不执行；
- 或明确进入 `partial` 并告诉用户哪些没做、为什么；
- 不允许“静默少做”。

---

## 3. P1：契约与状态机不一致

### 3.1 状态词汇有四套，没有形成映射

**原稿位置**：3.2、4.2、6.5、7.3、第 12 节。

现在同时存在：

- `needs_confirmation`（7.3、12 节）
- `needs_clarification`（3.2、6.5）
- `awaiting_confirmation`（状态机）
- `apply.confirm_required`（`backend/app/agents/director/revision_contracts.py:155-160`）

而 `ApplyStatus` 只有：

```text
applied / partial / rejected / unsupported /
needs_clarification / conflict / failed
```

（`backend/app/agents/editor/contracts.py:14-22`）

没有 `cancelled`，也没有 `needs_confirmation`。文档 4.2 却把 `cancelled` 列为终止状态。

**建议**：

补一张唯一映射表：**内部状态 → ApplyStatus → artifact 状态 → UI 文案**。否则回执和服务层会各说各话。

---

### 3.2 状态机不完整

**原稿位置**：第 4 节状态图与 4.1 状态表。

Mermaid 里有 `fallback`、`plan_invalid`、`first_cut_rejected`，但 4.1 的状态表没有它们；`routing → needs_clarification` 没有出边；`receiving` / `loading_context` / `resolving_plan` 失败没有终止路径；`validating_plan` 也没有到 `needs_clarification` 的边（6.5 的置信度规则无法落地）。

此外，多处“重试一次”（JSON、schema、plan validation、dry-run、超时）会叠乘，但状态机里没有统一的 attempt 计数器。

**建议**：

- 补齐所有节点和终止边；
- 定义统一的重试/预算计数器；
- 区分“LLM 重新解释”“参数确定性修复”“事务重试”三类重试；
- 为 `dry_run` 的事务校验失败定义独立状态，不要和 `plan_invalid` 混用。

---

### 3.3 验收项超出了 `validate_edit` 的实际能力

**原稿位置**：8.3 apply 后验收。

文档要求验收：

- `shot_list_unchanged`；
- 目标字段确实变化；
- 用户修改未被覆盖；
- 无 overlap、无缺失素材、绑定未断。

但现有 `validate_edit`（`backend/app/agents/editor/tools/verify.py:16-116`）实际只做：

- 序列校验；
- 总时长偏差；
- 绑定是否存在；
- 返回 bound/missing 统计。

它**不知道“期望哪个字段变化”**，也没有 before/after 快照，无法判断“字幕内容确实变了”或“用户修改没被覆盖”。

**建议**：

- 给 `validate_edit` 增加 `expected_changes` / `unchanged_shot_keys` 参数；
- 或在事务前抓快照，由编排层做 diff；
- 明确 `expected_duration_ms` 来源（instruction 约束、acceptance、preserve 字段三者选一）。

---

### 3.4 用户修改保护：承诺是字段级，实现是 item 级

**原稿位置**：5.3 `user_edits`。

文档示例是：

```json
{ "item_id": "itm_...", "updated_by": "user", "fields": ["text.content"] }
```

但现有 `EditingView` 只暴露 item 级 `user_modified`（`backend/app/agents/director/editing_view.py:76-82`），没有字段级记录。

更关键的是**连带影响**：`trim_clip` / `set_speed` 会移动后续片段，`replace_transition` 会改切点，linked A/V 会联动。文档只保护“目标 item”，没有保护被连锁修改的 item、被拆散的 linked group、以及引用被改 item 的 transition。

**建议**：

- 要么实现字段级 provenance，要么把文档改成 item 级语义；
- 保护范围必须包含 collateral targets；
- 明确“用户显式允许覆盖”在指令/artifact 里如何表达（目前 `InstructionConstraints.protect_user_edits` 只有布尔值，没有授权来源）。

---

### 3.5 绑定、联动组、转场的维护没有设计

**原稿位置**：第 7、8、14 节。

`add_text_overlay`、`add_pip`、`trim_clip`、`set_speed` 都会新增/移动 item。但文档从未说明谁来更新：

- `extensions.director.shot_map` 中的 `clip_item_ids` / `text_item_ids` / `item_ids`；
- `sequence.linked_groups` 的 A/V 成对关系；
- 受影响的 `sequence.transitions`。

如果 shot_map 不更新，后续按 `shot_key` 定位、撤销、故事板视图都会失准；如果 linked group 不跟着 trim/speed，音频会漂移。

**建议**：

- 把绑定/联动组/转场维护写成编译器的原子步骤；
- 在验收中增加“shot_map 仍可解析”“linked group 完整”“transition 两端存在”等检查；
- `shot_list_changed` 要按工作台的故事板定义计算，而不是只看 clip 数量。

---

## 4. P2：语义层与上下文设计的问题

### 4.1 硬规则“LLM 不拼底层参数”和操作表冲突

**原稿位置**：第 0 节硬规则、6.3 操作表。

第 0 节说：

> LLM 只做语义解释，不算时间线位置、不拼底层参数。

但 6.3 的操作参数里：

- `add_pip` 要求 `transform`、`layout`；
- `trim_clip` 要求 `source_in_ms`、`source_out_ms`；
- `set_framing` 要求 `scale`、`x`、`y`、`keyframes`；
- `replace_transition` 要求 `duration_ms`。

这些都是底层参数。

**建议**：

- 承认这些 op 是例外，并限定 LLM 可填范围；
- 或改成语义参数（例如 `layout: "pip_top_right"`、`style: "warmer"`），由编译器映射到 transform/effect params。

---

### 4.2 缺少“确定性快路径”

**原稿位置**：3.2 细节修订路径。

现有 `apply_detail_instruction` 已经能确定性处理字幕文案/样式、颜色、已有转场替换（`backend/app/agents/editor/service.py` 顶部注释）。但文档的 3.2 对**所有** detail 指令都走“LLM → EditPlan”，只把确定性执行器当 fallback。

**后果**：

“把字幕改成 X”这种完全明确的指令也会产生一次 LLM 调用，增加延迟、成本和不确定性，还多一个失败模式。

**建议**：

- 指令字段完整、目标明确 → 直接走确定性编译器；
- 只有自然语言欠明确时才调用 LLM；
- 文档明确 deterministic fast path 的判定条件。

---

### 4.3 固定 `AgentContext` 与现有 read tools 重复，而且容量对不上

**原稿位置**：第 5 节上下文组装。

文档设计了一个 12k token 的 `AgentContext`，包含 `timeline_window`、`target_items`、`tracks`、`binding.shot_map` 等。但代码里已经有专门的只读工具：

- `get_project_brief`
- `read_timeline`（分页、时间窗、轨道/类型过滤）
- `read_item`
- `list_capabilities`
- `list_text_styles`
- `list_transcripts`

（`backend/app/agents/editor/tools/context.py`）

这实际上是一个**迭代读取 + 工具调用**的上下文模型，而不是一次性打包。文档没有解释为什么还要另做一套固定打包；两套逻辑并行会漂移。

更具体地，文档说 `target_items` 最多 20 个、窗口最多 80 个，但配置又允许 `max_affected_items=150`、`max_affected_shots=150`。一条 `global` 或 `act` 级指令影响 150 个 item 时，LLM 根本看不到全部目标，却被要求输出覆盖它们的操作。

**建议**：

- 二选一：要么采用工具迭代读取，要么明确固定打包是权威上下文并让工具只做补充；
- 定义 global/act 指令的分批策略或确定性展开策略；
- 保证目标 item 永远在上下文中，不被窗口裁掉；
- 补一个 `read_binding` / `resolve_shot` 类工具，或明确编排层可直接读 shot_map。

---

### 4.4 v1 的操作取舍不合理

**原稿位置**：6.3 操作表、7.4 总时长约束、第 18 节。

- `add_pip` 被列为 v1 前 8 个操作之一，但 §18 明确“不包含视频叠加轨渲染修复”。一个能编译但渲染不正确的 PiP 不应进入 v1。
- `trim_clip` / `set_speed` 被放到 P1，但 7.4 整节“总时长约束、联动移动后续片段、重建转场”主要就是为它们服务的。要么把它们拉回 v1，要么把 7.4 一起放到 P1。
- `trim_clip` 的“后续移动”目前没有原语：事务层是逐 item 更新，没有 ripple 工具。这不是“编译器顺手算一下”的问题，需要专门设计连锁更新和用户修改保护。
- linked A/V 在 trim/speed 下必须同步，但所有 op 定义都没提 linked group。
- 一个 shot 可能有多个 `text_item_ids`，`set_subtitle_text` 是改第一条、全部、还是按 cue 匹配？文档没定义。

**建议**：

- v1 先做字幕/样式/颜色/转场等低风险 op；
- `add_pip` 等渲染能力验证后再纳入；
- `trim_clip` / `set_speed` 要么和 ripple 原语一起设计，要么明确 P1；
- 每个 op 补“影响 item 数量上限”和“linked group 行为”。

---

### 4.5 重试、预算、成本没有统一计数器

**原稿位置**：6.5、9.1、第 12 节。

`EDITING_AGENT_MAX_ATTEMPTS=2`，但 6.5 的 JSON 重试、schema 修复、9.1 的 `VALIDATION_FAILED` 重试、dry-run 重试、超时重试各自“一次”，组合起来可能产生 5–6 次 LLM/工具调用。

`MAX_COST_USD=0.20` 也没有预估和中断机制。12k 上下文 + 2–4 个 few-shot 示例也没有 token 预算分配。

**建议**：

- 定义一个请求级预算对象：总 LLM 调用次数、总 tool 调用次数、总 token/成本上限；
- 所有重试共享同一个预算；
- 超预算时在调用前停止，而不是调用后 `failed`。

---

### 4.6 首剪 dry-run 后接 `validate_edit` 是空校验

**原稿位置**：3.1 首剪路径。

文档写：

```text
assemble_first_cut(dry_run=true)
  → validate_edit
  → assemble_first_cut(dry_run=false)
  → validate_edit
```

但 `assemble_first_cut(dry_run=true)` 不写盘，`validate_edit` 读取的是**旧时间线**，不是候选文档。因此第一个 `validate_edit` 校验的是应用前的工程，不是将要应用的方案。

**建议**：

- 首剪 dry-run 的校验直接使用 `assemble_first_cut` 返回的 `valid/issues/warnings`；
- 或者给 `validate_edit` 传入候选文档；
- 不要在 dry-run 后调用读持久化文档的校验工具。

---

### 4.7 v1 操作与工作台能力之间有未验证的假设

- `add_text_overlay` 创建 `TextItem`，但 TextItem 属于字幕轨；文档没有说清“叠加文字”应该落字幕轨还是 overlay 轨。
- `add_pip` 选择 V2 视频轨还是 overlay 轨，取决于素材类型；文档没有给选择规则。
- `set_audio_gain` 作用于 linked A/V 时，应该只改音频 item，不应改视频 item；文档没有定义目标展开规则。
- `replace_transition` 遇到“一个 shot 由多个 clip item 组成”时，不知道改哪个边界；文档没有定义。
- `set_speed` / `trim_clip` 改变时长后，字幕、overlay、music cue、transition 是否跟着移动，没有说明。

这些都需要在编译器/验收层明确，否则实现时会边写边猜。

---

## 5. 测试计划缺口

**原稿位置**：第 15 节。

现有 15.2 以 happy path 和简单失败为主，缺少以下高风险场景：

- 连续生成两个未应用的修订，再应用第一个（版本覆盖）；
- artifact 取消后再应用另一个修订；
- 首剪时时间线非空、或含用户手工片段；
- mixed turn 两个 artifact 的顺序与 revision 刷新；
- 网络重试导致新增操作重复（幂等键）；
- 目标字段本来就和期望值相同（no-op 是否算成功）；
- 用户修改了下游片段，trim/ripple 是否越权；
- 150 个目标的全局指令与上下文预算；
- linked A/V 的 trim/speed；
- 一个 shot 多条字幕；
- 转场时长影响总时长与后续片段；
- 取消/超时/成本上限；
- 上下文预算耗尽后的行为；
- dry-run 确实不写盘（包括 ensure_document 的同步副作用）；
- 首剪 dry-run 校验的是候选文档而非旧文档。

另外，15.1 说“状态机状态转换”要测，但 4.1 的状态表本身不完整，无法写测试。

---

## 6. 文档自身的结构与口径问题

### 6.1 现状与目标态混写

前置说“`EditingAgentService` 已实现”，11.1 又说它“调用 `EditingAgentOrchestrator`”；但当前 `backend/app/agents/editor/service.py:136-154` 是直接调用 `ToolExecutor`。

这不是错，但应该明确标成“目标态 / 迁移点”，否则读者会以为现状已满足。

### 6.2 范围前后矛盾

第 6 行写“不包含专业音频/调色能力”，6.3 却有 `set_color_grade`、`set_audio_gain`、`duck_music`；§18 又把范围收窄成“专业降噪/EQ/响度”。

建议统一为：“基础调色/音量包含，专业音频处理不包含”。

### 6.3 待确认问题里混入了已决定的问题

比如：

- “LLM 输出 EditPlan 还是 tool calling”其实 0 节和 6.4 已经做了选择；
- “确认策略”又和 12 节“默认自动 apply”冲突。

设计稿应该记录 ADR（决定 + 理由），只把真正未决的问题留在末尾。

### 6.4 缺少可编码的精确契约

`EditPlan` / `SemanticOperation` 只有示例，没有：

- 字段类型、必填项、枚举；
- 每类操作的参数模型（建议 Pydantic discriminated union）；
- `schema_version` 兼容策略；
- 目标类型与操作的合法组合。

两个人照这份文档实现，会做出不兼容的 JSON。

### 6.5 `EditPlan` 没有“做不了”的结构化出口

文档要求返回 `needs_clarification` / `unsupported`，但 `EditPlan` 只有 `confidence`、`needs_confirmation`、`unsupported_reason`，没有：

- `outcome` 枚举（interpreted / needs_clarification / unsupported / conflict）；
- `clarification_question` 字段；
- 结构化的“缺少什么能力”。

编排器只能猜。

### 6.6 `acceptance` 类型不一致

artifact 里是 `AcceptanceCheck` 对象，`EditPlan` 示例里是字符串列表；编译器无法稳定映射。

### 6.7 上下文窗口语义未定义

- `timeline_window` 的“目标前后 5 秒”没有定义 `act` / `global` / 多目标时怎么取；
- `target_items` 与 window 是否重叠、去重；
- 长 item（如三分钟音乐）是否完整返回；
- 目标 item 超过 20 个时截断规则。

### 6.8 缺少锁定/权限语义

- `sequence.locked`；
- `track.state.locked` / `muted` / `hidden`；
- 锁定轨道应该直接 `conflict`，而不是靠用户修改保护兜底。

### 6.9 缺少 prompt injection 与日志脱敏

上下文会包含字幕、转录、素材名等用户内容；文档没有说明：

- 如何把这些内容当数据而不是指令；
- `_agent_logs` 里的 prompt / EditPlan 是否包含用户内容；
- 保留期限、脱敏策略。

### 6.10 `ApplyPolicy` 没有被使用

`backend/app/agents/director/revision_contracts.py:155-160` 定义了：

- `mode: atomic | best_effort`
- `on_conflict: abort_and_report | ask`
- `dry_run`
- `confirm_required`

文档没有映射这些字段，尤其 `best_effort` 与“永远原子”的硬规则冲突。需要明确 v1 是否直接拒绝 `best_effort`，以及 `on_conflict=ask` 如何进入 `awaiting_confirmation`。

---

## 7. 如果只改三件事

1. **把计划版本链路定死**：`StoryboardRevision` 携带新 `plan_revision`，用 `next_plan_revision()` 分配并禁止覆盖；首剪按 artifact 记录的版本读，取消的 artifact 不可应用。
2. **统一 revision 与幂等语义**：明确 `document.meta.revision` 是会话基线、`sequence.revision` 是事务乐观锁；幂等键只用 artifact/instruction id。
3. **重写状态机与契约映射**：一张表覆盖所有 `ApplyStatus`、artifact 状态、确认/澄清/取消/partial 的语义，并把 `validate_edit` 的验收能力写清楚——做不到的验收项要么补工具，要么从文档里删掉。

这三件不定，后面的编译器、上下文和测试都会建立在流沙上。