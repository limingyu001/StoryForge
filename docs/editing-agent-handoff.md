# 剪辑 Agent 开工交接（2026-12-08）

> 用途：让下一个接手的人/Agent 在不依赖聊天记录的情况下，知道当前做了什么、下一步先做什么、代码在哪、怎么验证。
> 仓库根目录：`E:\Project\claude\Storyforge\main`
> 当前分支：`main`
> 当前工作区：有未提交改动，不要自动 commit。

---

## 0. 先读什么（按顺序）

1. 本文 `docs/editing-agent-handoff.md`
2. `docs/editing-agent-orchestration-design.md`（v2，编排层设计与实现计划）
3. `docs/editing-agent-orchestration-design-review.md`（审阅记录；P0/P1 问题已接受并写进 v2）
4. `docs/editing-agent-executor-plan.md`（工具执行器实现计划与状态）
5. `docs/editing-agent-tools-design.md`（工具契约）
6. `docs/architecture.md`（整体架构，Agent 工作流一节）

不要重新设计已经定下的东西；先处理 v2 里标为 P0 的代码前置修复。

---

## 1. 当前状态

### 已完成

- Phase 0 五项前置：
  - actor / provenance 分离；
  - 导演绑定写入；
  - `PlanApplier` 一次写盘；
  - 紧凑读/写 DTO；
  - 能力声明修正。
- 工具执行器与 15 个工具：
  - `get_project_brief`
  - `read_timeline`
  - `read_item`
  - `read_binding`（Phase B 新增）
  - `list_capabilities`
  - `list_text_styles`
  - `list_transcripts`
  - `resolve_plan`
  - `assemble_first_cut`
  - `validate_edit`
  - `render`
  - `edit_items`
  - `edit_text`
  - `mix_audio`
  - `apply_detail_instruction`
- 导演方案编译器：
  - `plan_resolver.py`
  - `first_cut.py`
  - `audio_plan.py`
- `EditingAgentService` 实现 `EditingAgentPort`：
  - 细节指令走确定性 `apply_detail_instruction`；
  - 故事板修订返回 `unsupported`；
  - `app/api/deps.py::get_editing_agent` 默认使用它。
- **P0 代码修复（2026-12-08 本轮）**：
  - `StoryboardRevision.plan_revision` 由 artifact store 用
    `next_plan_revision()` 分配；`write_plan_revision` 禁止同名覆盖；
    应用时只读 artifact 记录的版本，不再 `base + 1`；
  - 幂等键改为 `director:{instruction_id}`；重试走幂等 replay，
    不再因为 revision 变化重复写入；
  - `meta.revision`（会话基线）与 `sequence.revision`（事务锁）分开读取、
    分开校验；
  - 时间线归属分类（空 / 导演首剪 / 用户手工 / 混合），replace 需要
    `allow_replace=true`；
  - `validate_edit` 支持 `baseline` + `expected_changes` +
    `unchanged_shot_keys` 的 before/after 验收；
  - `ApplyPolicy`：v1 只支持 `atomic`，`best_effort` → `unsupported`；
    `confirm_required` / `dry_run` / `on_conflict=ask` 停在等待确认，不写盘。
- **Phase A 编排契约与编译器（2026-12-08 本轮）**：
  - `orchestration/contracts.py`：`EditPlan` / 7 个 `SemanticOperation`
    判别联合；
  - `orchestration/compiler.py`：目标解析 + 语义操作 → 单个事务；
    all-or-nothing、用户修改保护、操作/影响上限；
  - `orchestration/validator.py`：编译前校验 + apply 后快照验收；
  - `orchestration/states.py`：内部状态 → `ApplyStatus` / artifact 状态映射；
  - `snapshot.py`：before/after 时间线快照与 diff。
- **Phase B 上下文与 LLM（2026-12-09 本轮）**：
  - `orchestration/context.py`：以读工具为权威的 `AgentContext`；
    目标解析（item/shot/time_range/act/global）、目标优先、窗口有界、
    长音频包络摘要、用户修改/锁定/绑定状态；
  - `read_binding` 读工具：shot_map、act_id、悬空引用；
  - `read_timeline` 补齐 `shot_key`、`created_by/updated_by/user_modified`；
  - `orchestration/prompts.py`：系统提示、操作契约、<data> 包裹与
    `</data>` 转义、3 个 few-shot；
  - `orchestration/llm.py`：`EditPlanLLM` 协议、离线 stub、
    Callable 测试适配器、OpenAI-compatible 适配器与工厂；
  - `orchestration/interpreter.py`：JSON 提取、整体 schema 校验、
    失败重试（附修复提示）、all-or-nothing、instruction_id 归一化；
  - 编译器增加 `instruction=` 作用域校验：计划不能修改指令未授权的目标。
- **Phase C 状态机与执行（2026-12-09 本轮）**：
  - `orchestration/orchestrator.py`：确定性快路径 → LLM 解释 → 编译 →
    dry-run → 一次 apply → 快照验收 → 回执；
  - 状态历史（receiving / loading_context / routing / … / reporting）；
  - 用户修改：快路径和 LLM 路径都按实际修改的 item 检查；
    序列锁定直接 conflict；
  - `REVISION_CONFLICT` / `PROJECT_BUSY` 重试一次；
  - 验收硬失败自动 undo，返回 `rejected`，不产生 `partial`；
  - `EditingAgentService` 接入 orchestrator；`deps` 默认注入编辑 Agent LLM
    （stub 时语义指令返回 needs_clarification，明确指令仍走确定性路径）。
- **Phase D 首剪路径（2026-12-09 本轮）**：
  - `orchestration/orchestrator.py::run_storyboard`：
    artifact 方案版本加载 → 时间线归属检查 → `assemble_first_cut(dry_run)`
    → 一次 apply → `validate_edit` 验收 → 回执；
  - 首剪在空时间线执行；已有导演绑定时走 **重剪**（`_run_recut`），
    用户手工/未绑定时间线返回 `conflict`；
  - `artifact.plan_revision` 缺失或方案文件不可用 → `rejected`，不写盘；
  - 首剪验收失败自动 undo；
  - `EditingAgentService.apply/dry_run` 现在同时路由
    `DetailEditInstruction` 和 `StoryboardRevision`；
  - mixed turn：框架先应用，成功后重建 context、rebase detail 的基线，
    再应用细节；框架失败或等待确认时，后续 artifact 标记 `failed`，不执行；
  - 初始方案入口：空时间线项目创建导演会话时，自动生成一张
    “把导演方案铺成首剪”的 `StoryboardRevision` 卡片（`awaiting_confirm`），
    复用对话里的确认/取消/回执 UI；已有片段/绑定或已有 storyboard artifact
    时不重复生成；这张待确认卡片不会阻塞用户继续提问。
- **重剪（2026-12-09 本轮）**：
  - `run_storyboard` 在已有导演绑定时走 `_run_recut`：
    `assemble_first_cut(allow_replace=true, preserve_user_items=true)`；
  - v1 重剪按**整条时间线重建**：删除/重建导演片段、音乐、转场、联动组，
    更新 `shot_map` 与 `plan_revision`；用户手动创建的片段保留在绝对时间；
  - 用户修改过任何 agent 创建的片段 → `conflict`，不覆盖；
  - 保留的用户片段与新布局重叠 → dry-run 失败 → `rejected`；
  - 重剪后 `validate_edit` + 用户片段完整性验收，失败自动 undo；
  - 回执带 `shot_list_diff`（added/removed/reordered/source_changed）
    和 deviation，明确“整条时间线重建”；
  - 同一 plan revision 重复应用 → `rejected`。
- **Phase E 失败处理（2026-12-09 本轮）**：
  - `orchestration/budget.py`：`RunBudget`（LLM/工具/token/成本/操作/影响上限）；
    `BudgetedExecutor` / `BudgetedEditPlanLLM` 在调用前检查、调用后计数；
  - 每次 turn 使用独立的预算计数，回执带 `budget` 快照；
  - 重试矩阵：LLM JSON/schema 与超时共享受限重试；dry-run
    `VALIDATION_FAILED` / `ITEM_OVERLAP` 做一次确定性修复；
    `REVISION_CONFLICT` / `PROJECT_BUSY` 事务重试一次；用户修改/不支持不重试；
  - fallback：LLM 失败后重新尝试确定性执行器，仍不可降级则返回
    `unsupported` + warnings，不猜；
  - 预算耗尽在调用前中止，返回 `failed`，不写盘；
- **可观测性与长 turn 优化（2026-12-09 本轮）**：
  - 导演对话新增动作级进度：`GET /projects/{id}/director/sessions/{sid}/progress`
    （`client_message_id` 可选），前端发送时轮询并显示
    “正在理解你的修改 / 正在重规划 X/Y 幕 / 正在把修改应用到时间线”+ 已用时；
  - 进度不是模型思维链，只暴露动作阶段；单 uvicorn worker、进程内、15 分钟 TTL；
  - 多幕框架修订改为最多 3 幕并发调用模型，缩短 5 幕重规划的串行时间；
  - 前端 POST 超时后会继续轮询进度，后台完成则自动拉取消息/artifact，
    不再把已完成的 turn 当作失败丢弃；
  - 确认一条基线已变化的 artifact 时，会把它标记为 `conflict` 并写入回执
    （“时间线基线已变化，请重新生成修改”），不再保留一个只能反复失败的
    应用按钮；
  - 导演模型调用失败（`DirectorJobError`）现在映射为 HTTP 502 + 具体错误
    并记录日志，不再返回不透明的 HTTP 500；
  - artifact id 不再信任模型输出的占位值（如 `ins_temp`）：只接受
    `ins_[0-9a-f]{12}`，否则重新生成；`_persist_artifact` 还会在数据库
    主键冲突时分配新 id，避免 `director_artifacts_pkey` 冲突导致 500；
  - 变更分类增加确定性兜底：intent category 为 `structure` / `asset`
    且没有细节操作时，强制走 framework，避免被模型误判为 detail 后
    返回“剪辑 Agent 不支持 structure 类修改”；
  - “按当前故事线开始/执行剪辑、生成或应用现有时间线”这类**动作意图**，
    在时间线未绑定时直接生成一张“按当前故事线铺设首剪”的
    StoryboardRevision（自动应用或等待确认），不再落入细节 EditPlan 校验；
  - 前端 auto 模式在聊天请求里自动应用 artifact 后，现在会执行
    `editing.reload()` 并刷新导演会话（binding_ready）；确认路径也会刷新会话，
    避免“卡片已应用但时间线还是旧的”；
  - 新增语义操作 `remove_text_items`：按 role / 内容子串删除**非导演绑定**的
    文字（章节卡、标题、下三分之一）；镜头绑定字幕仍需故事板修订；
    `read_timeline` / AgentContext 补齐 `text_role`，act/shot/time_range 的
    授权范围也覆盖该区间内的非绑文字。
- 测试：`491 passed, 1 skipped`（最近一次完整运行）。

### 未完成

- 区间级重剪（当前 v1 按整条时间线重建，不做只重建受影响区间）；
- 高风险场景仍有部分未覆盖（merged artifact 顺序、150 目标长片、成本/超时实测）；
- 真实模型只做了适配器，未联网验收；
- TTS、素材库音乐自动导入、严格帧网格吸附、高级 PiP、词级字幕未做。

---

## 2. 运行与测试

先确认工作区：

```bash
cd E:\Project\claude\Storyforge\main
git status --short
```

当前有未提交改动；不要自动 commit。

在仓库根目录执行：

```bash
backend/.venv/Scripts/python.exe -m pytest backend/tests -q
```

最近结果：

```text
491 passed, 1 skipped
```

只跑相关测试：

```bash
backend/.venv/Scripts/python.exe -m pytest backend/tests/test_editing_tool_executor.py -q
backend/.venv/Scripts/python.exe -m pytest backend/tests/test_editing_tool_plan.py -q
backend/.venv/Scripts/python.exe -m pytest backend/tests/test_editing_tool_edit.py -q
backend/.venv/Scripts/python.exe -m pytest backend/tests/test_editing_agent_service.py -q
backend/.venv/Scripts/python.exe -m pytest backend/tests/test_editing_transactions_extended.py -q
```

注意：

- 不要用系统 Python（没有 pytest）；使用 `backend/.venv/Scripts/python.exe`。
- 测试使用 SQLite + 临时 storage，不需要 PostgreSQL。
- 前端没有改动，不需要 `npm run build`。

---

## 3. 代码地图

### 3.1 工具执行器

```text
backend/app/agents/editor/tools/
├── common.py       # ToolSpec / ToolRegistry / ToolContext / ToolResponse / 错误映射
├── executor.py     # ToolExecutor：参数校验、project 注入、agent actor、紧凑返回
├── context.py      # 读工具
├── plan.py         # resolve_plan / assemble_first_cut
├── edit.py         # edit_items / edit_text / mix_audio / apply_detail_instruction
└── verify.py       # validate_edit / render
```

### 3.2 首剪与编排素材

```text
backend/app/agents/editor/
├── plan_resolver.py  # DirectorPlan → ResolvedPlan
├── first_cut.py      # ResolvedPlan → PlanApplyRequest
├── audio_plan.py     # 音乐闪避包络
├── service.py        # EditingAgentPort 实现
├── contracts.py      # ApplyReport / DryRunResult / capabilities
├── ownership.py      # 时间线归属分类（空/导演首剪/用户/混合）
├── snapshot.py       # before/after 快照、diff、验收
├── orchestration/
│   ├── contracts.py  # EditPlan / SemanticOperation
│   ├── compiler.py   # 语义操作 → 原子 TransactionOperation[]
│   ├── validator.py  # 编译前校验 + apply 后验收
│   ├── states.py     # 内部状态 → ApplyStatus / artifact 状态
│   ├── context.py    # AgentContext（读工具为权威、有界）
│   ├── prompts.py    # 系统提示 / 操作契约 / few-shot
│   ├── llm.py        # EditPlanLLM 协议、stub、OpenAI-compatible
│   ├── interpreter.py# JSON 解析 + all-or-nothing 重试
│   ├── budget.py     # RunBudget + 预算化 executor/LLM
│   └── orchestrator.py# 快路径 / LLM / 首剪 / fallback → apply → verify → report
├── port.py           # EditingAgentPort
└── stub.py           # 离线 stub（测试/回退）
```

### 3.3 工作台底座

```text
backend/app/editing/
├── plan_apply.py     # PlanApplier：一次构建/校验/写盘
├── binding.py        # extensions.director 写入与校验
├── transactions.py   # 扩展事务：item/effect/transition/track/link/split/move + local_id
├── core.py           # write_as(actor) / current_actor / _finalize
├── timeline.py       # 片段/效果/转场/联动/轨道操作
├── tracks.py         # 轨道操作
├── projection.py     # 完整/紧凑投影
└── versions.py       # 版本恢复 + 绑定裁剪
```

### 3.4 API

```text
backend/app/api/routes/editing.py
  GET  /editing/brief
  GET  /editing/sequences/{id}/timeline
  PUT  /editing/director-binding
  POST /editing/plan
  POST /editing/transactions?compact=true

backend/app/api/routes/director_conversation.py
  GET  /director/sessions/{id}/progress   # 动作级 turn 进度
```

### 3.5 相关测试

```text
backend/tests/editing_agent_helpers.py
backend/tests/test_editing_actor_binding.py
backend/tests/test_editing_compact.py
backend/tests/test_editing_plan_apply.py
backend/tests/test_editing_tool_plan.py
backend/tests/test_editing_tool_executor.py
backend/tests/test_editing_tool_edit.py
backend/tests/test_editing_agent_service.py
backend/tests/test_editing_transactions_extended.py
backend/tests/test_editing_phase0.py
backend/tests/test_editing_plan_compiler.py
backend/tests/test_editing_agent_context.py
backend/tests/test_editing_agent_interpreter.py
backend/tests/test_editing_agent_orchestrator.py
backend/tests/test_editing_first_cut.py
backend/tests/test_editing_mixed_turn.py
backend/tests/test_editing_agent_budget.py
backend/tests/test_editing_initial_first_cut.py
backend/tests/test_editing_recut.py
backend/tests/test_editing_agent_progress.py
```

---

## 4. P0 代码修复（本轮已完成，保留作为验收依据）

这些是 v2 设计稿第 2 节和 Phase 0 的内容。**已完成，下一步是 Phase B。**

### 4.1 计划版本链路

问题：

- `StoryboardRevision` 只有旧 `base.plan_revision`，没有新版本号；
- `storyboard_revision.py` 用 `context.plan.plan_revision + 1` 生成新 plan；
- `DirectorArtifactStore.write_plan_revision` 直接写 `plan.v{N}.json`，同名覆盖；
- `DirectorArtifactStore.next_plan_revision()` 存在但未被使用。

要改：

1. `backend/app/agents/director/revision_contracts.py`：
   - `StoryboardRevision` 增加 `plan_revision`（新版本号），或增加 artifact→plan revision 映射。
2. `backend/app/agents/director/storyboard_revision.py`：
   - 生成新 plan 时使用 `next_plan_revision()` 分配唯一版本。
3. `backend/app/agents/director/artifact_store.py`：
   - 写入时禁止覆盖同名文件；已存在则报错或分配下一个版本。
4. 首剪读取 artifact 记录的 plan revision，不允许 `base + 1` 猜测。
5. 已取消/失败的 artifact 不得应用。

### 4.2 幂等键

当前代码（`backend/app/agents/editor/service.py`）：

```python
f"director:{artifact.instruction_id}:{sequence.revision}"
```

问题：apply 成功后 `sequence.revision` 变化，客户端重试会生成新 key，幂等失效，新增操作可能重复写入。

改为：

```python
f"director:{artifact.instruction_id}"
```

revision 只用于冲突校验，不参与幂等身份。

### 4.3 revision 职责

- `artifact.base.editing_revision` 对应 `document.meta.revision`；
- `execute_transaction` / `apply_plan` 的 `expected_revision` 对应 `sequence.revision`；
- `ApplyReport.base_revision/new_revision` 使用 `meta.revision`；
- 在 `EditingAgentService` / 编排层同时读取两个值，不要混用。

相关位置：

- `backend/app/services/director_context_service.py`：`editing_revision = document.meta.revision`
- `backend/app/editing/transactions.py`：事务检查 `sequence.revision`
- `backend/app/editing/plan_apply.py`：`apply_plan` 检查 `sequence.revision`
- `backend/app/agents/editor/service.py`：Port 基线检查

### 4.4 时间线归属检查

不能只凭“没有绑定”判首剪。需要区分：

| 状态 | 判定 | 策略 |
| --- | --- | --- |
| 空时间线 | 所有轨道无 item | 允许 `replace` |
| 当前 plan 首剪 | `first_cut_at` + `shot_map` 非空 | 这是修订，不是首剪 |
| 用户手工搭建 | 有 item、无导演绑定 | 必须显式确认或 merge |
| 混合/历史遗留 | 部分绑定、部分用户片段 | 默认拒绝 `replace` |

`preserve_user_items` 只保留 id 不够，必须检查重叠、linked group、transition、shot_map。

### 4.5 `validate_edit` 验收能力

当前 `backend/app/agents/editor/tools/verify.py` 只做：

- 序列结构校验；
- 总时长偏差；
- 绑定是否存在。

它不能判断：

- shot_list 是否变化；
- 目标字段是否真的变化；
- 用户修改是否被覆盖；
- linked group / transition 是否完整。

要做：

- 在编排层抓 before/after 快照做 diff；
- 或扩展 `validate_edit` 支持 `expected_changes` / `unchanged_shot_keys` / `progress` 等参数；
- 不要在 dry-run 后调用读持久化文档的 `validate_edit`。

### 4.6 ApplyPolicy

`backend/app/agents/director/revision_contracts.py::ApplyPolicy`：

```text
mode: atomic | best_effort
on_conflict: abort_and_report | ask
dry_run: bool
confirm_required: bool
```

v1 规则：

- 只支持 `atomic`；
- `best_effort` 返回 `unsupported`；
- `on_conflict=ask` 进入 `awaiting_confirmation`，不写盘；
- `confirm_required=true` 进入 `awaiting_confirmation`。

### 4.7 本轮落地位置

| 项 | 代码 | 测试 |
| --- | --- | --- |
| 计划版本链路 | `agents/director/revision_contracts.py`、`artifact_store.py`、`services/director_conversation_service.py` | `test_editing_phase0.py` |
| 幂等键 / replay | `agents/editor/service.py` | `test_editing_agent_service.py`、`test_editing_phase0.py` |
| revision 职责 | `agents/editor/service.py` | 同上 |
| 时间线归属 | `agents/editor/ownership.py`、`tools/plan.py` | `test_editing_phase0.py` |
| before/after 验收 | `agents/editor/snapshot.py`、`tools/verify.py` | `test_editing_phase0.py` |
| ApplyPolicy | `agents/editor/service.py`、`director_conversation_service.py` | `test_editing_phase0.py` |

---

## 5. 下一步实现顺序

### Phase A：契约与编译（无 LLM）——已完成

```text
A1 EditPlan / SemanticOperation（Pydantic discriminated union）  ✅
A2 目标解析（item / shot / time_range / act / global）           ✅
A3 语义操作编译器（v1 的 7 个 op）                               ✅
A4 before/after 验收 diff                                        ✅
A5 单元测试                                                      ✅
```

文件：

```text
backend/app/agents/editor/orchestration/
├── contracts.py
├── compiler.py
├── validator.py
└── states.py
```

测试：`backend/tests/test_editing_plan_compiler.py`。

已知 Phase A 限制：

- `add_text_overlay` 新增的文字不会写入 `extensions.director.shot_map`（v1 限制，
  编译器会返回 warning）；
- v1 编译器只产出已有事务原语能表达的操作，不做 trim/speed/PiP；
- `set_subtitle_text` 默认 `match=first`；需要全部修改必须显式 `match=all`。

### Phase B：上下文与 LLM——已完成

```text
B1 AgentContext / 读工具（新增 read_binding，补齐 timeline 字段）  ✅
B2 prompt + 操作契约 + stub LLM + OpenAI-compatible 适配器          ✅
B3 JSON 提取 / 整体 schema 校验 / 失败重试 / all-or-nothing          ✅
B4 场景测试（上下文、重试、作用域、端到端编译）                      ✅
```

文件：`orchestration/context.py`、`prompts.py`、`llm.py`、`interpreter.py`。

测试：`test_editing_agent_context.py`、`test_editing_agent_interpreter.py`。

已知 Phase B 限制：

- 真实模型适配器已实现，但默认 `EDITING_AGENT_BACKEND=stub`，未联网验收；
- 上下文每次 turn 最多放 20 个完整目标 item，其余交给编译器按选择器展开；
- 用户修改仍是 item 级，没有字段级 provenance。

### Phase C：状态机与执行——已完成

```text
C1 orchestrator（快路径 / LLM / 状态历史）                          ✅
C2 dry-run → apply → verify → report                                ✅
C3 接入 EditingAgentService（deps 注入编辑 Agent LLM）              ✅
C4 冲突 / 用户修改 / 锁定 / revision 重试 / 验收失败自动 undo        ✅
```

文件：`orchestration/orchestrator.py`。

测试：`test_editing_agent_orchestrator.py`（12 个）。

已知 Phase C 限制：

- 重试矩阵与预算（RunBudget、max_tool_calls、成本上限）留到 Phase E；
- 验收失败用项目级 `undo` 回滚，回滚会抬升 revision。

### Phase D：首剪路径——已完成

```text
D1 StoryboardRevision 首剪（空时间线 → assemble_first_cut）        ✅
D2 artifact.plan_revision 加载（不读 job 当前版本）                 ✅
D3 时间线归属：空 / 导演首剪 / 用户手工 / 混合                       ✅
D4 mixed turn：框架 → 重建 context → rebase detail → 细节           ✅
D5 初始方案首剪卡片（空时间线会话自动生成，复用确认 UI）            ✅
D6 重剪：已有导演绑定 → 新 plan revision → 整条时间线重建          ✅
```

文件：`orchestration/orchestrator.py::run_storyboard / _run_recut`、
`EditingAgentService`、`director_conversation_service.py`。

测试：`test_editing_first_cut.py`（8 个）、`test_editing_mixed_turn.py`（2 个）、
`test_editing_recut.py`（5 个）。

已知 Phase D / 重剪限制：

- v1 重剪按整条时间线重建，不做“只重建受影响区间”；
- agent 创建的细节项（如无绑定的叠加文字）会被重建，用户片段保留并验收；
- 用户修改过 agent 创建的片段时直接 `conflict`，不支持“确认后覆盖”；
- 用户手工/未绑定时间线仍返回 `conflict`，没有 merge/reconcile；
- 首剪/重剪验收用 `validate_edit`，不创建 workbench 故事板。

### Phase E：失败处理——已完成

```text
E1 RunBudget（LLM/工具/token/成本/操作/影响上限）                   ✅
E2 统一重试矩阵（LLM / 修复 / 事务 / 不重试）                        ✅
E3 fallback：LLM 失败 → 确定性执行器 → unsupported                  ✅
E4 预算/重试/fallback 场景测试                                       ✅
```

文件：`orchestration/budget.py`、`orchestrator.py::_fallback_after_llm_failure`。

测试：`test_editing_agent_budget.py`（9 个）。

已知 Phase E 限制：

- `max_tool_calls` 默认 60（上下文读取较多，比设计稿的 12 更宽）；
- token/成本在调用后记账，下一次调用前检查；
- 未做真实模型超时/成本实测。

### Phase F：P1

- 区间级重剪 / 换素材 / 整体移位优化；
- trim/speed/PiP；
- checkpoint / 日志 / 成本。

---

## 6. 不可破坏的约束

1. **一次细节修订 = 一条原子事务 = 一个 revision = 一次撤销。**
2. **任何 operation 非法/不支持，整个 EditPlan 不执行。**
3. **不允许静默分块/静默少做。**
4. **LLM 只输出语义计划，不输出底层毫秒/关键帧/transform。**
5. **所有写入走 `ToolExecutor`，自动 `write_as("agent")`。**
6. **用户修改默认保护；覆盖必须显式授权。**
7. **`meta.revision` 是会话基线，`sequence.revision` 是事务锁。**
8. **幂等键不含 revision。**
9. **不允许 Agent 自行新增/删除/重排镜头。**
10. **说不清/做不了就返回 `needs_clarification` / `unsupported`，不要猜。**

---

## 7. 工具执行器用法

```python
from app.agents.editor.tools.executor import ToolExecutor

executor = ToolExecutor(
    db=db,
    project=project,
    editing_service=editing_service,
    render_service=render_service,
    session_id="agent-session",
)

brief = executor.execute("get_project_brief", {})
timeline = executor.execute("read_timeline", {"page_size": 100})

result = executor.execute("assemble_first_cut", {
    "plan_job_id": "job_...",
    "expected_revision": brief["result"]["sequence"]["revision"],
    "dry_run": True,
})

result = executor.execute("edit_items", {
    "operations": [...],
    "expected_revision": sequence_revision,
})
```

`ToolExecutor.execute` 返回：

```json
{ "ok": true, "tool": "...", "result": {} }
```

错误：

```json
{ "ok": false, "tool": "...", "error": { "code": "...", "message": "...", "issues": [] } }
```

---

## 8. 已知限制

- 首剪绑定只写 `clip_item_ids` / `text_item_ids`，不创建 workbench 故事板；
- 素材库音乐未自动导入；
- TTS 未接入 `mix_audio`；
- 严格 fps 帧网格吸附未做；
- `render.preview_frame` 返回 base64；
- 重剪 v1 按整条时间线重建（会删除非用户片段并重建；用户片段保留）；
- 视频叠加轨渲染未验证；视频画中画应走 V2 视频轨；
- 高级 PiP（圆角/描边/阴影/蒙版）未做；
- 词级字幕/ASS 未做；
- `best_effort` 未实现，v1 拒绝；
- `add_text_overlay` 不更新 `shot_map`（Phase A 编译器 warning）；
- 已有导演首剪的重剪（区间重建）尚未实现；
- 真实编辑 Agent 模型只做了适配器，默认仍是 stub；
- 高风险长片/merged artifact/超时实测尚未补齐。

---

## 9. 交接检查清单

下一个 Agent 开工前确认：

- [ ] 已读 `editing-agent-orchestration-design.md` v2；
- [ ] 已读审阅记录，知道 P0 问题；
- [ ] 已确认 `backend/.venv/Scripts/python.exe -m pytest backend/tests -q` 通过；
- [ ] 知道当前工作区有未提交改动，不自动 commit；
- [x] Phase 0（plan revision、幂等键、revision 职责、时间线归属、validate_edit、ApplyPolicy）已完成；
- [x] Phase A 的 `EditPlan` / `compiler` / `validator` / `states` 已完成；
- [x] Phase B 的 `AgentContext` / prompts / LLM stub / interpreter 已完成；
- [x] Phase C 的 orchestrator（dry-run → apply → verify → report）已完成；
- [x] Phase D 的 StoryboardRevision 首剪与 mixed turn 已完成；
- [x] Phase E 的 RunBudget / 重试矩阵 / fallback 已完成；
- [x] 重剪 v1（整条时间线重建、用户片段保留、用户修改冲突）已完成；
- [ ] 下一步是 P1（Phase F）：区间级重剪、trim/speed/PiP、checkpoint/日志；或先补高风险测试。