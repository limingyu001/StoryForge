# 剪辑 Agent 开工交接（2026-12-09）

> 用途：让下一个接手的人/Agent 在不依赖聊天记录的情况下，知道当前做了什么、下一步先做什么、代码在哪、怎么验证。
> 仓库根目录：`E:\Project\claude\Storyforge\main`
> 当前分支：`main`
> 当前工作区：有未提交改动，不要自动 commit。
>
> **下一步（2026-12-09）**：核心执行逻辑重设计，见
> [`docs/editing-agent-agentic-redesign.md`](editing-agent-agentic-redesign.md)。
> 新方向是“导演输出故事线 brief，剪辑 Agent 迭代检索素材并产出 EditProposal”；
> 现有的精确镜头表/编排层是 legacy 路径，保留作为回退与对比基线。
>
> **本轮进度（2026-12-09）**：redesign 的 **Phase 0–5 已实现**
> （后端 + 前端卡片），554 passed / 1 skipped；Phase 6（评估）**尚未实现**；
> legacy 路径未删除。详见下方“§1A brief 模式实现进度”。

---

## 0. 先读什么（按顺序）

1. 本文 `docs/editing-agent-handoff.md`
2. **`docs/editing-agent-agentic-redesign.md`（brief-first / agentic editor，下一步实现说明）**
3. `docs/editing-agent-orchestration-design.md`（v2，当前 legacy 编排层设计与实现状态）
4. `docs/editing-agent-orchestration-design-review.md`（审阅记录；P0/P1 问题已接受并写进 v2）
5. `docs/editing-agent-executor-plan.md`（工具执行器实现计划与状态）
6. `docs/editing-agent-tools-design.md`（工具契约）
7. `docs/architecture.md`（整体架构，Agent 工作流一节）

注意：

- 新的 agentic redesign **取代**“继续在固定镜头表上补 P1”的旧方向；
- legacy 路径（首剪/重剪/细节编排）仍然可用，不要删除；
- redesign Phase 0–5 已完成（见 §1A）；下一步从 **Phase 6** 开始，
  不要再重复实现契约/检索/循环/编译器/应用层/导演 artifact 流程。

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
- 测试：`554 passed, 1 skipped`（2026-12-09，Phase 0–5 之后）。

### 未完成

- 区间级重剪（当前 v1 按整条时间线重建，不做只重建受影响区间）；
- 高风险场景仍有部分未覆盖（merged artifact 顺序、150 目标长片、成本/超时实测）；
- 真实模型只做了适配器，未联网验收；
- TTS、素材库音乐自动导入、严格帧网格吸附、高级 PiP、词级字幕未做。

---

## 1A. brief 模式实现进度（2026-12-09，Phase 0–5）

> 本轮的代码只增加新路径，不改 legacy 默认行为。`editing_mode` 默认仍是
> `legacy_plan`；设为 `brief` 后，新的导演会话会生成 `storyline_brief`
> artifact，确认后由剪辑 Agent 生成 `edit_proposal`，再确认才写时间线。
> 当前全量测试：**554 passed, 1 skipped**；前端 `vue-tsc --noEmit` 通过。

### 已实现

| 阶段 | 内容 | 代码 |
| --- | --- | --- |
| Phase 0 | `StorylineBrief` / `MaterialSegment` / `EditProposal` 契约；`editing_mode` 开关（默认 legacy） | `agents/editor/brief/contracts.py`、`core/config.py` |
| Phase 1 | 6 个只读检索工具：`search_material` / `search_transcripts` / `list_media_segments` / `read_material_segment` / `list_assets` / `search_library_assets` | `agents/editor/tools/retrieval.py` |
| Phase 2 | JSON 工具协议、状态机、预算、观察回填、proposal checker 钩子；只允许只读工具 | `agents/editor/brief/agent_loop.py`、`budget.py`、`prompts.py`、`llm.py` |
| Phase 3 | proposal → 原子事务编译器；ripple trim/speed；内存候选时间线与读取；`dry_run_proposal` 能力（通过 checker） | `agents/editor/brief/compiler.py`、`candidate.py` |
| Phase 4 | 一次原子 apply、before/after 验收、失败自动 undo、幂等重放 | `agents/editor/brief/acceptance.py`、`application.py`、`agents/editor/service.py` |
| Phase 5 | 导演 `storyline_brief` artifact、确定性 brief planner、会话修订、`editing_mode` 路由、`edit_proposal` artifact、前端卡片 | `agents/director/brief_planner.py`、`services/director_conversation_service.py`、`frontend/src/components/editor/DirectorArtifactCard.vue` |

### 新增/修改的关键契约

- `StorylineBrief`（导演侧）：`acts[].beats[]`、`StyleSpec`、`must_keep/avoid`、
  `locked_media_ids/preferred_media_ids`、`apply`。**不含** `media_id`、
  `source_in/out`、镜头顺序。
- `MaterialSegment`：`segment_id`、`run_id`、`media_id`、`asset_id`、时间范围、
  描述/转录/标签/实体/关键时间点/分数/音轨。
- `EditProposal`：13 种 operation（add_clip / replace_clip_source / trim_clip /
  set_speed / split_clip / move_clip / set_framing / add_pip / add_effect /
  add_transition / set_audio / add_text / remove_text_items），判别联合，
  `extra="forbid"`。
- `segment_id` 形态：`seg_{run_id}:{chunk_key}`，由 `tools/retrieval.py`
  生成和解析；`RetrievalService.search` 现在也返回 `chunk_key` / `entity_id`。

### 用法（后端）

```python
from app.agents.editor.brief.agent_loop import BriefAgentLoop
from app.agents.editor.brief.budget import BriefBudget
from app.agents.editor.brief.candidate import make_proposal_checker
from app.agents.editor.brief.application import apply_edit_proposal
from app.agents.editor.tools.executor import ToolExecutor

# 1) 循环：读 brief → 自检索 → 产出 proposal（不写盘）
executor = ToolExecutor(
    db=db, project=project, editing_service=editing_service,
    retrieval_service=retrieval_service, asset_catalog=asset_catalog,
)
checker = make_proposal_checker(
    editing_service=editing_service, db=db, project=project,
)
result = BriefAgentLoop(llm, budget=BriefBudget(), proposal_checker=checker).run(
    brief, executor
)
# result.outcome ∈ proposal / clarification / unsupported / failed
# result.proposal、result.proposal_check["candidate_id"]

# 2) 用户确认后：一次原子 apply + 验收（失败自动 undo）
report = apply_edit_proposal(
    editing_service=editing_service, db=db, project=project,
    brief=brief, proposal=result.proposal,
)
```

服务层也暴露了同样的入口：

```python
editing_agent.propose_brief(brief)          # -> {"ok", "tool": "brief_agent", "result"}
editing_agent.apply_brief(proposal, brief=brief, dry_run=False)
```

`deps.get_editing_agent()` 已经注入 `RetrievalService`、`AssetCatalog` 和
`BriefBudget`（配置项 `EDITING_AGENT_BRIEF_MAX_*`）。

### Phase 5：导演 brief 模式（已实现）

开关：

```bash
# backend/.env
EDITING_MODE=brief      # 默认 legacy_plan
```

两段式确认流程：

```text
导演会话
  → storyline_brief artifact（awaiting_confirm）
      确认 → EditingAgentService.propose_brief()
              → edit_proposal artifact（awaiting_confirm）
                    确认 → EditingAgentService.apply_brief()
                            → 一次原子事务 + 验收 + 失败 undo
```

实现要点：

- `StorylineBrief` 增加 `kind="storyline_brief"`、`base_plan_revision`、
  `plan_revision`、`scope`（`build` / `revise`）、`notes`；
  `EditProposal` 增加 `kind="edit_proposal"`、`brief_snapshot`。
  两者都进入 `DirectorArtifact` 判别联合。
- `brief_planner.build_brief_from_plan()` 把现有 `DirectorPlan` 的镜头按
  **连续 role 段**聚合成 beat：只保留 purpose/mood/时长/目标媒体（soft
  preferred），不复制 source in/out 或镜头顺序。`scope=build` 要求每个 beat
  都被提案覆盖；`scope=revise` 只检查提案实际新增的 beat。
- 新项目首次打开 brief 会话会生成 `storyline_brief` 卡片（替代原来的首剪卡）。
  已存在时间线的项目发消息时生成 `scope=revise` 的 brief，用户原话写入
  `brief.notes`，剪辑 Agent 自己读时间线决定具体操作。
- 框架类修订仍复用 legacy `DirectorRevisionOrchestrator` 来理解意图并生成新
  plan；但**不持久化** shot-level artifact，只持久化派生 brief。确认 brief
  时才把新 plan revision 激活到 session。
- `confirm_artifact` 对 brief 调用 `propose_brief`，成功则持久化
  `edit_proposal` 并新增一条导演消息；前端确认后会 `loadMessages()`，
  因此提案卡片会自动出现。
- 前端 `DirectorArtifactCard` 支持四种 kind：
  `storyboard_revision` / `detail_edit` / `storyline_brief` / `edit_proposal`；
  brief 显示幕/节拍/时长/节奏，proposal 显示操作数、beat 覆盖、时长变化、
  重复片段和验收结果。
- 提案在**展示给用户之前**就会经过 `make_proposal_checker` 的编译、dry-run
  和 brief 验收；beat 未覆盖/时长不符会作为 repair hint 回喂模型重试，
  而不是等用户点“应用”后才失败。
- `EditingAgentService` 现在保存 `self.llm`，brief 模式在没有独立
  `brief_llm` 时复用导演/剪辑共用的模型（修复 `object has no attribute 'llm'`）。
- **Bounded planner（build 模式，替代自由工具循环）**：
  `scope=build` 不再让模型自己调工具检索，而是：
  1. 后端按 beat 确定性预选候选素材（`brief/planner.py`）：
     preferred_media + 分析片段的 moment/scene/utterance/frame，
     按关键词重合与叙事优先级排序；没有分析块时给同一素材的多个
     不重叠窗口作为 fallback；前面段已用的区间会被排除；
  2. LLM 每段只做一次“从候选里选段”的受限规划（最多一次修复），
     输出紧凑的 `clip_plan`（beat_id + segment_id/media_id + 入出点 +
     可选文字），不接触工具；
  3. 代码把 `clip_plan` 展开成 `add_clip` / `add_text`，走正常的
     编译、dry-run、局部验收；所有段合并成一个 `EditProposal`，
     仍然只 apply 一次（一个 revision / 一次 undo）。
  - 每段默认 2 次 LLM 上限、60k tokens / $0.60；预算几乎不会被耗尽。
  - 候选里为每个 beat 保留多个长素材窗口（默认 4 个 slots），避免只有
    2–3s 的语义片段、无法填满 10–15s 的 beat；planner 允许一个 beat 组合
    多个 clip。
  - **时长是软约束**：不强制每个 beat 达到 target（2.5s beat 用 1s 快切
    可以是正确的），也不在这一段硬卡 stage 总时长；最终合并后的完整
    brief 才用 10% 容差验收总时长。跨 beat 只有“几乎相同区间”（重叠 ≥80%）
    才判重复。
  - 每段失败会在 report 里带 `stages`：段号、beat、候选数、attempts、
    LLM 次数、tokens、errors；前端卡片渲染为逐行“生成详情”。
  - `scope=revise` 仍用 `BriefAgentLoop` 处理针对性修改，不受本 planner
    影响。
- **thinking 显式关闭**：编辑 Agent 请求体带 `enable_thinking=false`
  （配置 `EDITING_AGENT_ENABLE_THINKING`），并解析
  `completion_tokens_details.reasoning_tokens` 便于诊断。长 planner 不再
  把预算花在隐藏推理上。
- **生成进度**：确认 brief 时，后端用 `progress_registry` 的
  `brief:<artifact_id>` key 更新阶段；前端轮询现有 progress 接口并显示
  “第 2/6 段：正在预选候选素材 / 正在生成剪辑规划 / 正在校验”，
  而不是只有一个转圈。
- 前端确认按钮在请求期间禁用并显示“处理中…”，同时阻止重复提交和
  并发聊天发送。
- **显式重新生成 brief（A）**：
  `POST /projects/{id}/director/sessions/{sid}/brief/regenerate`
  （`BriefRegenerateRequest`）不经过镜头意图解析，直接用当前导演方案重建
  `storyline_brief`；会取消同会话里所有 pending artifact（包括旧提案），
  并新增一条导演消息。前端 brief 卡片有“重新生成”按钮。
- **brief meta 快路径（B）**：brief 模式下，`重新生成 brief` / `整个` /
  `重写现有 brief 文本` 等 meta 请求会绕过 legacy 镜头级
  `DirectorRevisionOrchestrator`，直接重建 brief，避免无休止澄清。
  “更新 brief 里的第二幕”这类有具体目标的请求仍走正常解析，不误触。
- 重新生成目前是“按当前 DirectorPlan 重建 brief”，不会改写
  logline/act purpose 文本；真正的 brief 文本编辑 / 导演直接写 brief 属于
  Phase 6。

### 编译与验收的 v1 边界

- `add_clip` 自动追加到目标轨末尾；可用 `timeline_start_ms` 显式定位；
  `v2/a2` 轨道缺失时会先 `add_track` 并用 local_id 引用。
- `trim_clip` / `set_speed` 的 `ripple=true` 会移动同轨（以及联动兄弟轨）
  的后续片段；扩展时先移远片段，收缩时先改本片段，避免瞬时重叠。
- `replace_clip_source` 只能改**同一 asset** 的入出点；换素材（不同 asset）
  返回 `unsupported`（事务层还没有 replace-source-asset 原语）。
- `add_pip` 返回 `unsupported` + `video_pip_render`，等待渲染验证。
- `set_framing` 只映射 mode/scale；`anchor` 非 center 会写 warning。
- 验收：`beat_coverage`、`duration_within_tolerance`、`must_keep_present`、
  `must_avoid_absent`、`locked_media_used`、`user_edits_preserved`、
  `linked_groups_intact`、`render_supported` 为硬检查；
  `no_duplicate_segments` 默认 warning，提案显式声明或
  `strict_duplicates=true` 时升级为硬失败。
- `must_keep/avoid` 目前按 asset id / media id / library id / 文件名 /
  标签 / 文字内容做解析；无法解析的 token 只写 warning，不误杀。
- 验收失败自动 undo，并**删除该 proposal 的幂等键**，允许同一提案在修正
  brief 后重试。

### mixed turn 延迟确认修复（2026-12-09）

实际试用发现：混合请求（改镜头列表 + 只改细节）里，框架卡片应用后，
如果用户**分别确认**两张卡片，细节卡片会报“时间线基线已变化”。

原因：细节指令是按框架的新镜头表生成的，但 `base.editing_revision` 仍是
框架应用前的时间线版本。同轮自动应用会调用 `_rebase_detail_record`；
`confirm_artifact`（用户后点“应用”）没有这一步。

修复：

- `DetailEditInstruction` 增加 `follows_artifact_id`；
  `post_message` 持久化 artifact 后把 detail 链接到同一轮已存储的
  framework record id（不能用模型给的 revision_id，artifactId 由 store 分配）。
- 新增 `_rebase_followup_detail`：仅当父框架 `status=applied` 且
  `parent.report.new_revision == context.editing_revision` 时，才把细节的
  `base.editing_revision/plan_revision` 重定位到当前时间线；中间有其它写入
  则保持原基线，走正常 conflict，避免静默套用旧目标。
- 细节卡片先于框架卡片确认时直接 no-op，不会把新镜头表的指令应用旧时间线。
- 测试：`test_editing_mixed_turn.py` 新增
  `test_late_confirm_rebases_detail_after_framework`（共 3 个）。

已知限制：重剪 v1 会删除并重建全部导演片段，**item id 会变**。如果细节指令
用 `item_id` 定位旧片段，rebase 后仍可能找不到目标；混合轮应优先用
act / shot_key / time_range 定位。截图中的“素材入出点不在帧网格上”“转场
素材余量不足”是 validation warning（帧网格/转场 handle），与本次冲突无关。

### 尚未实现（下一步）

- **Phase 6**：10–20 个项目/场景的 legacy vs brief 评估；成本/延迟实测；
  再决定是否默认 brief。
- Phase 5 v1 的 brief planner 是**确定性转换**（从现有 DirectorPlan 聚合），
  还没有让导演模型直接写 brief 的 prompt/validator。后续可加
  `brief_prompts.py` / `brief_validator.py`，失败时回退到确定性转换。
- brief 模式下“整条时间线重建”尚未实现：`scope=revise` 的提案只在现有
  时间线上增删改；框架类修订会生成新 brief，但剪辑 Agent 不会自动删除
  旧导演片段并重建。真正替换整条时间线需要新的 replace-timeline 原语。
- “不要重复片段”只能作为提案/验收约束（`no_duplicate_segments` 默认
  warning）；legacy 时间线上已有的重复片段不会被自动清除。
- `import_library_asset` 仍是既有独立写路径，尚未作为 brief 工具接入循环
  （当前 `search_library_assets` 只读，选中后需另行导入）。
- 前端卡片合并在 `DirectorArtifactCard.vue` 内实现，没有拆成独立的
  `BriefCard.vue` / `ProposalCard.vue` 组件。
- 真实模型只做了契约/prompt 接入，尚未联网评估 brief 质量。

### 本轮新增测试

```text
backend/tests/test_brief_contracts.py        (5)
backend/tests/test_editor_retrieval_tools.py (5)
backend/tests/test_editor_agent_loop.py      (11)
backend/tests/test_brief_compiler.py         (15)
backend/tests/test_brief_apply.py            (11)
backend/tests/test_brief_planner.py          (4)
backend/tests/test_director_brief.py         (11)
```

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
554 passed, 1 skipped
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
- 前端改动后跑 `cd frontend && npm run type-check`；不需要 `npm run build`。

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
├── brief/            # 新：brief-first / agentic editor（Phase 0–5）
│   ├── contracts.py  # StorylineBrief / MaterialSegment / EditProposal
│   ├── agent_loop.py # JSON 工具循环、预算、状态、proposal checker
│   ├── budget.py     # BriefBudget（LLM/tool/search/candidate/wall-clock）
│   ├── prompts.py    # brief 系统提示与逐步 prompt
│   ├── llm.py        # StubBriefAgentLLM
│   ├── compiler.py   # EditProposal → 原子 TransactionOperation[]
│   ├── planner.py    # build：确定性候选 + 单次受限 clip_plan
│   ├── candidate.py  # 内存候选 + make_proposal_checker + 候选读取
│   ├── acceptance.py # beat/duration/must-keep/duplicate/user-edit 验收
│   └── application.py# 一次 apply + 验收 + 失败 undo + 幂等
├── tools/retrieval.py# 新：6 个只读素材检索工具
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

backend/app/agents/director/
└── brief_planner.py  # 新：DirectorPlan → StorylineBrief（Phase 5）

frontend/src/
├── components/editor/DirectorArtifactCard.vue  # 四种 artifact kind
├── stores/directorConversation.ts               # confirm 后刷新消息/时间线
└── types/directorConversation.ts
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
# brief 模式（Phase 0–4）
backend/tests/test_brief_contracts.py
backend/tests/test_editor_retrieval_tools.py
backend/tests/test_editor_agent_loop.py
backend/tests/test_brief_compiler.py
backend/tests/test_brief_apply.py
backend/tests/test_brief_planner.py
backend/tests/test_director_brief.py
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

> **方向变更（2026-12-09）**：以下 Phase A–E 是已完成的 legacy 编排路径，
> 继续保留；新的核心执行逻辑重设计见
> [`editing-agent-agentic-redesign.md`](editing-agent-agentic-redesign.md)。
> **不要继续按旧的 Phase F/P1 方向加固定镜头表能力**。redesign 的
> Phase 0–5 已完成（§1A），新实现从 **Phase 6** 开始。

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

测试：`test_editing_first_cut.py`（8 个）、`test_editing_mixed_turn.py`（3 个）、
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
- [x] legacy 编排 Phase 0–E、重剪 v1、初始卡片、进度、remove_text_items 已完成；
- [x] redesign Phase 0：brief/material/proposal 契约 + `editing_mode` 开关；
- [x] redesign Phase 1：6 个只读检索工具；
- [x] redesign Phase 2：JSON 工具循环、预算、状态机、stub 测试；
- [x] redesign Phase 3：proposal 编译器、ripple、候选 dry-run 与读取；
- [x] redesign Phase 4：一次原子 apply、验收、失败 undo、幂等；
- [x] redesign Phase 5：`storyline_brief` / `edit_proposal` artifact、
      确定性 brief planner、会话修订、`editing_mode` 路由、前端卡片。
- [ ] 下一步 redesign Phase 6：评估集与 legacy vs brief 对比，再决定默认模式。
      **不要删除 legacy 路径。**