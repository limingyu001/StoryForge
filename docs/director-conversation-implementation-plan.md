# 文件级实施计划：导演会话式修订

> 对应方案：`docs/director-conversation-revision-plan.md`
>
> 本文只列「改哪些文件、每个文件做什么、按什么顺序做、怎么验收」，不包含代码实现。
>
> 核心目标：导演在剪辑工作台里接收用户意图，先判断**框架级**还是**细节级**；框架级产出新镜头列表，细节级产出编辑指令；两种产物都交给剪辑 Agent 执行。

---

## 0. 范围与交付

### 0.1 本期范围

1. 导演会话：创建/恢复会话、收发消息、历史记录。
2. 改动分级：框架级 / 细节级 / 混合 / 需要反问。
3. 两种导演产物：
   - `StoryboardRevision`：新镜头列表；
   - `EditInstruction`：细节编辑指令，镜头列表不变。
4. 导演侧上下文：素材索引 + 当前镜头列表 + 剪辑工程摘要 + 会话偏好 + 用户选中项。
5. 产物校验、确认/取消、应用回执、会话状态更新。
6. 剪辑 Agent 端口与 stub：先把「生成指令 → 预览 → 回执」链路跑通；真实执行由后续剪辑 Agent 实现。
7. 前端剪辑工作台的导演对话面板。

### 0.2 不在本期范围

- 剪辑 Agent 的真实时间线执行（本期只定义端口 + stub）。
- 自动首轮剪辑（由剪辑 Agent 后续实现）。
- 多人协作、权限、审批流。
- 语音输入、流式逐字输出（可后续加）。

### 0.3 前置条件

- 导演首版方案已经存在（`director_jobs.plan_json` 有值）。
- 剪辑工程 `editing/project.json` 可以读取；如果没有首轮剪辑绑定，允许「只生成指令、不实际应用」。

### 0.4 与现有代码的冲突审计（必须一起处理）

这份计划不是「全是新文件、完全不动旧代码」。核对现有实现后，有以下冲突/集成点必须纳入实施：

| # | 冲突点 | 现有代码 | 影响 | 修正 |
| --- | --- | --- | --- | --- |
| 1 | 项目删除不会清理新表 | `app/services/project_service.py:53` 只显式删除 `director_events` / `director_jobs` | 新表留下孤儿数据；开启外键时可能删除失败 | `delete_project` 增加 `director_artifacts → director_messages → director_sessions` 删除；更新 `test_project_delete.py` |
| 2 | 读取剪辑工程有副作用 | `app/editing/core.py:348` `ensure_document` 会 bootstrap / 迁移 / 同步素材 / 写盘 | 导演只想读上下文，却可能创建 `project.json`、bump revision、写 change log | 新增只读方法 `read_document_for_view()`；上下文服务用它，不存在时返回空摘要 |
| 3 | 版本恢复/撤销会带回旧的 `extensions.director` | `app/editing/versions.py:197` `_merge_restored` 深拷贝快照，`extensions` 随文档一起恢复 | 绑定可能回退或丢失，会话的 `active_plan_revision` 与工程不一致 | 恢复后做绑定校准；恢复规则明确「绑定元数据保留、指令记录随版本回退」；会话下一轮检测版本不一致并提示 |
| 4 | 新建导演作业与已有会话/方案版本冲突 | `DirectorService.create_job` 会重置 `_checkpoint`，但不会处理 `_revisions` / 会话 | 新作业可能覆盖 `director_plan.json`；旧会话指向旧方案；扁平 `plan.v1.json` 会撞名 | 方案版本按 `plan_job_id` 分目录：`_revisions/{plan_job_id}/plan.v{N}.json`；新建作业时归档该项目的活动会话 |
| 5 | 现有面板读的是 `director_jobs.plan_json` | `frontend/src/components/editor/DirectorPlanPanel.vue` 通过 `getDirectorPlan(job.id)` 读 `job.plan_json` | 会话产生框架修订后，面板仍显示旧方案 | 框架修订应用后，把新方案回写绑定作业的 `plan_json` / `brief_json`，并更新 `updated_at`；细节指令不回写 |
| 6 | 抽离 `_assemble` 风险过高 | `orchestrator.py` 的 `_assemble` 依赖 `store`、`warnings`、`brief`、`provenance` 等实例状态 | 大改容易破坏首版生成和现有测试 | `planning.py` 只抽纯函数（提示词、coerce、evidence、prompt）；`_assemble` / `_generate_act_shots` 留在 orchestrator；修订侧单独实现合并 |
| 7 | 前端类型直接加必填 `shot_key` 会不兼容旧方案 | 旧 `director_jobs.plan_json` 没有该字段 | 前端类型检查/渲染可能报错 | 前端 `DirectorShot.shot_key` 用可选；后端会话创建时懒补齐并写回 |
| 8 | 新路由本身不冲突，但错误处理要独立 | `director.py` / `editing.py` 没有 catch-all 动态路由 | `/sessions`、`/artifacts`、`/editing/agent` 不会撞现有路径 | 新路由单独 `_guard`，不要复用只认识旧异常的 `_guard` |

已确认**不会冲突**的部分：

- `Shot` / `DirectorPlan` 是 `extra="forbid"`，但新增字段有默认值，旧 JSON 仍可解析；
- 新表由 `Base.metadata.create_all` 自动创建，不需要 Alembic；
- `EditingDocument.extensions` 在 `model_copy` / 迁移链中会保留（迁移使用 `model_copy(deep=True)`）；
- 现有测试主要断言镜头数量、字段和状态，不比较完整 plan dict；新增字段不会直接破坏；
- `editing.py` 没有 `/{sequence_id}` 这类 catch-all，`/editing/agent/...` 不会误匹配。

---

## 1. 总体改动地图

```
backend/
├── app/
│   ├── agents/
│   │   ├── director/
│   │   │   ├── contracts.py                 [改] 稳定 shot_key / 方案版本字段
│   │   │   ├── orchestrator.py              [改] 复用抽出的规划/分镜工具
│   │   │   ├── planning.py                  [新] 可复用的规划/分镜/拼装工具
│   │   │   ├── validator.py                 [改] 方案版本 + 指令校验
│   │   │   ├── llm.py                       [改] 新增修订相关 stage
│   │   │   ├── errors.py                    [改] 会话/指令错误码
│   │   │   ├── revision_contracts.py        [新] 会话/两种产物/回执契约
│   │   │   ├── session_state.py             [新] 会话偏好与状态
│   │   │   ├── revision_context.py          [新] 导演侧上下文
│   │   │   ├── editing_view.py              [新] 剪辑工程只读摘要
│   │   │   ├── change_classifier.py         [新] 框架级/细节级判断
│   │   │   ├── intent_parser.py             [新] 自然语言 → RevisionIntent
│   │   │   ├── instruction.py               [新] 细节指令编排与校验
│   │   │   ├── storyboard_revision.py       [新] 局部重规划 → 新镜头列表
│   │   │   ├── revision_orchestrator.py     [新] 修订环总编排
│   │   │   ├── artifact_store.py            [新] 方案版本/指令文件持久化
│   │   │   └── prompts.py                   [新] 修订相关提示词与版本
│   │   └── editor/
│   │       ├── __init__.py                  [新] 剪辑 Agent 包
│   │       ├── contracts.py                 [新] 能力清单/应用请求/回执
│   │       ├── port.py                      [新] EditingAgentPort 协议
│   │       └── stub.py                      [新] 离线 stub
│   ├── models/
│   │   ├── director_session.py              [新] 会话/消息/产物表
│   │   └── __init__.py                      [改] 导出新模型
│   ├── schemas/
│   │   ├── director_conversation.py         [新] 会话 API DTO
│   │   └── editing.py                       [改] 剪辑工程暴露导演绑定
│   ├── services/
│   │   ├── director_context_service.py      [新] 组装导演上下文
│   │   └── director_conversation_service.py [新] 会话业务编排
│   ├── api/
│   │   ├── deps.py                          [改] 新服务依赖
│   │   └── routes/
│   │       ├── director_conversation.py     [新] 会话/产物 API
│   │       └── editing_agent.py             [新] 剪辑 Agent 能力/预览/应用 API
│   ├── editing/
│   │   ├── projection.py                    [改] 投影导演绑定
│   │   ├── core.py                          [改] 只读读取方法（不 bootstrap/不写盘）
│   │   └── versions.py                      [改] 恢复后绑定校准
│   ├── services/project_service.py          [改] 删除项目时清理会话/消息/产物
│   ├── core/
│   │   ├── config.py                        [改] 会话/剪辑 Agent 配置
│   │   └── exceptions.py                    [改] 会话/产物异常
│   └── main.py                              [改] 挂载新路由
├── tests/                                   [新/改] 见第 7 节
└── .env.example                             [改] 新配置项

frontend/
├── src/
│   ├── types/
│   │   ├── directorConversation.ts          [新] 会话/产物类型
│   │   ├── director.ts                      [改] shot_key/plan_revision
│   │   └── editing.ts                       [改] director_binding
│   ├── api/
│   │   └── directorConversation.ts          [新] 会话 API 封装
│   ├── stores/
│   │   └── directorConversation.ts          [新] 会话状态
│   ├── components/editor/
│   │   ├── DirectorWorkspacePanel.vue       [新] 导演方案/对话容器
│   │   ├── DirectorChatPanel.vue            [新] 对话面板
│   │   └── DirectorArtifactCard.vue         [新] 修改卡片
│   └── views/
│       └── EditorView.vue                   [改] 挂载导演工作区
└── package.json                             [无改动]
```

---

## 2. 后端：契约与核心算法

### 2.1 `backend/app/agents/director/contracts.py`（改）

目标：让镜头在多次修订之间保持稳定身份，让方案带版本信息。

新增字段：

| 模型 | 字段 | 默认 | 说明 |
| --- | --- | --- | --- |
| `Shot` | `shot_key` | `""` | 稳定 ID，跨方案版本不变；显示用 `shot_id` 仍可重编号 |
| `DirectorPlan` | `session_id` | `""` | 所属导演会话 |
| `DirectorPlan` | `plan_revision` | `1` | 方案版本号 |
| `DirectorPlan` | `parent_plan_revision` | `None` | 上一版版本号 |
| `DirectorPlan` | `revision_reason` | `""` | 本次修订原因 |

实现要点：

- `shot_key` 可选，保证旧方案/旧测试仍能解析；
- 首次生成时由 `orchestrator.py` 或 `planning.py` 统一赋值；
- 局部重规划时，未受影响的镜头沿用旧 `shot_key`，新镜头生成新 key；
- `shot_id` 仍然表示成片顺序，可以重编号；
- 方案 JSON 的 `schema_version` 本期不强制升级，新增字段按可选字段处理，避免影响现有校验和测试。

### 2.2 `backend/app/agents/director/planning.py`（新）

目标：把当前 `orchestrator.py` 里**纯逻辑**的规划/分镜工具抽出来，供首次生成和会话修订共用。

建议包含：

- `build_planning_context(inp, view) -> dict`
- `preset_structure(inp) -> str`
- `coerce_story(payload, inp, view) -> Story | None`
- `planning_prompt(context, inp) -> str`
- `build_act_evidence(act, index) -> dict`
- `scripting_prompt(act, inp, view, story) -> str`
- `coerce_shots(raw, act_id) -> list[dict]`
- `ensure_shot_keys(plan) -> DirectorPlan`

明确**不抽取**：

- `_generate_act_shots`：它依赖 `self._story` / `self.inp` / checkpoint 逻辑，且是 stub 的答案钥匙；
- `_assemble`：它依赖 `self.store`、`self.warnings`、`self._brief`、`self.model_name`、`self.input_hash` 等实例状态，整体搬移风险高；
- `_do_*` 状态机方法。

修订侧需要合并新方案时，在 `storyboard_revision.py` 里单独实现「替换受影响镜头 + 保留未受影响镜头」的纯函数，不复用 `_assemble`。

要求：

- 只做纯逻辑，不读文件、不写 DB；
- 行为与当前 `orchestrator.py` 保持一致；
- 抽完后 `orchestrator.py` 调用这些函数，现有 `test_orchestrator.py` / `test_contracts.py` / `test_validator.py` 必须全部通过。

### 2.3 `backend/app/agents/director/revision_contracts.py`（新）

定义会话修订的契约，建议包含：

| 类型 | 用途 |
| --- | --- |
| `ChangeScope` | `framework / detail / mixed / unclear` |
| `ChangeCategory` | `structure / asset / pacing / subtitle / text_overlay / color / audio / transition / framing / style / other` |
| `Persistence` | `this_turn / session / project` |
| `EditTarget` | `act / shot / item / time_range / global / text_overlay` |
| `DesiredOutcome` | 语义描述、示例、must_keep、must_avoid |
| `InstructionConstraints` | `preserve_shot_list`、`preserve_shot_order`、`preserve_total_duration`、`protect_user_edits`、允许/禁止的改动 |
| `AcceptanceCheck` | 镜头列表不变、时长不变、目标已改等 |
| `RevisionIntent` | 原话、摘要、类别、范围、目标、期望、持久性、假设、是否需要反问、置信度 |
| `StoryboardRevision` | 框架级产物：新故事板 + 新镜头列表 |
| `DetailEditInstruction` | 细节级产物：意图 + 目标 + 期望 + 约束 + 验收，不含新镜头列表 |
| `DirectorArtifact` | 两种产物的判别联合（`kind` 区分） |
| `ApplyReport` | 剪辑 Agent 回执：实际怎么改、镜头列表是否变、偏差、撤销点 |
| `ChangeDecision` | 分级结果：scope、理由、受影响幕/镜头、是否反问 |
| `RevisionTurnResult` | 一轮对话的完整结果：回复、产物列表、状态 |

关键校验：

- `DetailEditInstruction.constraints.preserve_shot_list` 必须为 `True`；
- 细节指令的 `forbidden_changes` 至少包含增删/重排/替换素材；
- `DirectorArtifact` 用 `kind` 做判别联合，避免序列化歧义；
- 所有时间沿用整数毫秒、左闭右开。

### 2.4 `backend/app/agents/director/session_state.py`（新）

目标：保存会话偏好，避免「不要用 X」下一轮就忘。

建议包含：

```python
@dataclass
class SessionState:
    preferences: dict
    banned_media_ids: list[str]
    banned_shot_keys: list[str]
    style_hints: list[str]
    must_keep: list[str]
    must_avoid: list[str]
    summary: str
    pending_artifact_ids: list[str]
    last_applied_artifact_id: str | None
    last_apply_report: dict | None
```

行为：

- `merge_intent(intent)`：按 `persistence` 写入偏好；
- `to_prompt_payload()`：只输出压缩后的状态，不塞完整历史；
- `from_json()` / `to_json()`：与 DB `session_state_json` 对应；
- 细节指令的应用记录也要保留，防止后续框架级重规划把文字层/调色冲掉。

### 2.5 `backend/app/agents/director/editing_view.py`（新）

目标：把剪辑工程压缩成导演能读的只读摘要，不引入对 `app.editing` 的运行时依赖。

建议包含：

```python
@dataclass(frozen=True)
class EditingItemView:
    item_id: str
    kind: str
    track_id: str
    start_ms: int
    duration_ms: int
    asset_id: str | None
    source_in_ms: int | None
    source_out_ms: int | None
    speed: float
    shot_id: str | None
    created_by: str
    updated_by: str | None
    locked: bool

@dataclass(frozen=True)
class EditingShotView:
    director_shot_key: str | None
    storyboard_shot_id: str | None
    item_ids: list[str]
    status: str          # landed / missing / partial / manual_override
    actual_duration_ms: int
    source_media_id: str | None
    user_modified: bool
    locked: bool

@dataclass
class EditingView:
    total_duration_ms: int
    shots: list[EditingShotView]
    items: list[EditingItemView]
    text_items: list[EditingItemView]
    orphans: list[EditingItemView]
    binding_ready: bool
    binding_plan_revision: int | None
    warnings: list[str]
```

输入：

- `document`：`editing/project.json` 解析后的 dict；
- `binding`：`extensions.director`；
- `plan`：当前导演方案。

行为：

- 有 `shot_map` 时按映射建立镜头 ↔ 片段关系；
- 没有映射时标记 `binding_ready=False`，但仍可从故事板和时间线给出摘要；
- 识别用户修改（`provenance.updated_by == "user"`）、新建（`created_by == "user"`）、锁定；
- `to_prompt_payload()` 按幕/镜头压缩，避免每轮塞完整工程。

### 2.6 `backend/app/agents/director/revision_context.py`（新）

目标：一轮对话需要的全部上下文。

建议包含：

```python
@dataclass
class RevisionContext:
    project_id: str
    session_id: str
    plan: DirectorPlan
    index: dict
    index_view: IndexView
    editing: EditingView
    session_state: SessionState
    selection: SelectionContext | None
    recent_messages: list[dict]
    capabilities: EditingAgentCapabilities | None
```

方法：

- `to_prompt_payload()`：给模型的压缩上下文；
- `resolve_targets(intent) -> list[ResolvedTarget]`：
  - `item_id` → 时间线项 → 导演镜头；
  - `storyboard_shot_id` → 绑定 → 导演镜头；
  - `shot_key` → 方案镜头；
  - `act_id` → 该幕全部镜头；
  - `time_range` → 与时间线重叠的镜头/片段；
  - 语义描述 → 从场景摘要/台词/高光给出候选；
- `protected_targets()`：用户修改/新建/锁定项；
- `find_shot(shot_key)`、`find_act(act_id)`。

### 2.7 `backend/app/agents/director/change_classifier.py`（新）

目标：判断框架级 / 细节级 / 混合 / 需要反问。

建议函数：

```python
def classify_change(
    intent: RevisionIntent,
    context: RevisionContext,
    llm: DirectorLLM,
) -> ChangeDecision
```

流程：

1. 模型根据上下文输出 `scope`、理由、受影响幕/镜头、是否需要反问；
2. 确定性守卫复核：
   - 如果模型说细节级，但意图包含增删/替换/重排镜头 → 提升为框架级；
   - 如果模型说框架级，但没有实际改变镜头集合/顺序/素材 → 降级为细节级（或标记待确认）；
   - 若影响多个幕且没有明确要求 → 标记需要确认；
   - 若目标无法定位 → `unclear` + 反问。
3. 不建立关键词表；分类依据是「是否改变镜头列表」和当轮上下文。

### 2.8 `backend/app/agents/director/intent_parser.py`（新）

目标：自然语言 → `RevisionIntent`。

建议函数：

```python
def parse_revision_intent(
    text: str,
    context: RevisionContext,
    llm: DirectorLLM,
) -> RevisionIntent
```

要求：

- 输入包含：用户原话、当前镜头列表摘要、时间线摘要、会话偏好、选中项、最近几轮对话；
- 输出严格 JSON，解析失败重试一次；
- 目标 ID 必须来自上下文，不允许编造；
- `needs_clarification=true` 时给出具体问题；
- 保留用户原话，不要只留摘要。

### 2.9 `backend/app/agents/director/instruction.py`（新）

目标：细节级指令的编排与校验。

建议函数：

- `compose_detail_instruction(intent, context, llm) -> DetailEditInstruction`
- `validate_instruction(instruction, context, capabilities) -> ValidationReport`
- `normalize_instruction(instruction) -> DetailEditInstruction`

编排要求：

- 不含新镜头列表；
- 明确 `preserve_shot_list`、`preserve_shot_order`、`preserve_total_duration`；
- 明确允许/禁止的改动；
- 用户明确指定的效果原样保留；用户没指定的，不替剪辑 Agent 写死实现；
- 目标描述要让人和剪辑 Agent 都能看懂。

校验要求：

- 目标存在；
- 类别在剪辑 Agent 能力清单内；
- 文字层内容/时间范围合法；
- 不越权改镜头结构；
- 目标是用户保护项时，要求确认或拒绝；
- 验收项都在能力范围内。

### 2.10 `backend/app/agents/director/storyboard_revision.py`（新）

目标：框架级改动 → 新镜头列表。

建议函数：

```python
def plan_storyboard_revision(
    intent: RevisionIntent,
    decision: ChangeDecision,
    context: RevisionContext,
    llm: DirectorLLM,
) -> StoryboardRevision
```

流程：

1. 确定受影响的幕/镜头；
2. 只对受影响幕调用模型，生成新镜头；未受影响的镜头原样保留；
3. 新镜头分配 `shot_key`；被替换的镜头可选择沿用旧 key（表示同一叙事位置）或新 key；
4. 合并成新方案，`plan_revision = current + 1`，`parent_plan_revision = current`；
5. 跑现有 R01–R14 校验；
6. 校验失败时做一次定向修复；仍失败则返回错误，要求用户确认或降级；
7. 写入新方案版本文件；
8. 返回 `StoryboardRevision`。

### 2.11 `backend/app/agents/director/revision_orchestrator.py`（新）

目标：修订环总编排，不依赖 FastAPI/DB。

建议类：

```python
class DirectorRevisionOrchestrator:
    def handle_message(
        self,
        text: str,
        selection: SelectionContext | None,
        context: RevisionContext,
    ) -> RevisionTurnResult: ...

    def confirm_artifact(
        self,
        artifact: DirectorArtifact,
        context: RevisionContext,
    ) -> ArtifactApplyResult: ...
```

`handle_message` 流程：

1. `parse_revision_intent`
2. 如果 `needs_clarification` → 返回反问
3. `classify_change`
4. 按 scope 分流：
   - framework → `plan_storyboard_revision`
   - detail → `compose_detail_instruction`
   - mixed → 两者都做，返回多个产物
   - unclear → 反问
5. 产物校验
6. 判断应用策略：
   - 细节级、非破坏、影响小 → 直接进入 `awaiting_apply`；
   - 全局/删除/改变时长/影响大 → `awaiting_confirm`；
7. 如果是自动应用，调用 `EditingAgentPort.dry_run/apply`；
8. 汇总回复、产物、应用回执。

`confirm_artifact`：

1. 校验 base 版本；
2. 调用剪辑 Agent dry-run（如果需要）；
3. 调用 apply；
4. 校验回执：
   - 细节级必须 `shot_list_changed=false`；
   - 验收项通过；
   - 偏差是否可接受；
5. 更新会话状态。

### 2.12 `backend/app/agents/director/artifact_store.py`（新）

目标：方案版本、指令、回执的文件持久化。

建议类：

```python
class DirectorArtifactStore:
    def __init__(self, editing_dir: Path): ...
    def next_plan_revision(self) -> int: ...
    def write_plan_revision(self, plan: DirectorPlan) -> Path: ...
    def read_plan_revision(self, revision: int) -> DirectorPlan | None: ...
    def write_instruction(self, instruction: DetailEditInstruction) -> Path: ...
    def read_instruction(self, instruction_id: str) -> DetailEditInstruction | None: ...
    def write_report(self, report: ApplyReport) -> Path: ...
    def read_report(self, artifact_id: str) -> ApplyReport | None: ...
```

路径：

```
editing/_revisions/{plan_job_id}/plan.v{N}.json
editing/_instructions/{instruction_id}.json
editing/_instructions/{instruction_id}.report.json
```

要求：

- 复用 `app.editing.atomic.atomic_write_json`；
- 路径限制在项目的 `editing/` 下，禁止 `..`；
- 读取失败返回 `None` 并记录 warning；
- 方案版本文件只增不改；
- `director_plan.json` 仍作为「当前方案」的兼容入口，更新为最新版本。

### 2.13 `backend/app/agents/director/prompts.py`（新）

集中管理修订相关提示词：

- `revision_intent_prompt(context, text)`
- `change_classify_prompt(intent, context)`
- `detail_instruction_prompt(intent, context, capabilities)`
- `story_revision_prompt(intent, act, evidence, current_shots)`

要求：

- 提示词带版本号，写入 `provenance.prompt_version`；
- 明确要求「只输出 JSON」「ID 必须来自上下文」「不要编造素材/镜头」；
- 明确区分「导演的理解」与「用户原话」；
- 细节级提示词强调：不要输出镜头列表，不要替剪辑 Agent 写实现细节。

### 2.14 `backend/app/agents/director/llm.py`（改）

在 `StubLLM.complete` 中新增 stage：

| stage | stub 行为 |
| --- | --- |
| `revision_intent` | 从 `context["intent"]` 返回 |
| `change_classify` | 从 `context["decision"]` 返回 |
| `detail_instruction` | 从 `context["instruction"]` 返回 |
| `story_revision` | 从 `context["story"]` / `context["shots"]` 返回 |

目的：让所有会话测试离线可跑，不依赖真实模型。

真实适配器不需要改协议，只是会收到新的 stage 和提示词。

### 2.15 `backend/app/agents/director/validator.py`（改）

新增：

- `validate_revision(new_plan, inp, view) -> ValidationReport`：复用 R01–R14，增加：
  - `shot_key` 非空且不重复；
  - 未受影响的 `shot_key` 必须保留；
  - `plan_revision = parent + 1`；
  - 新镜头素材/区间合法。
- `validate_instruction(instruction, context, capabilities) -> ValidationReport`：
  - `preserve_shot_list=True`；
  - 禁止项包含结构改动；
  - 目标存在；
  - 类别受支持；
  - 文字内容/时间合法；
  - 保护项处理正确。
- `normalize_revision(plan, view)`：沿用 `normalize_plan`，补充版本字段。

### 2.16 `backend/app/agents/director/errors.py`（改）

新增错误码：

| 码 | 含义 | 建议 HTTP |
| --- | --- | --- |
| `E701` | 修改目标无法定位 | 422 |
| `E702` | 细节类别/效果不受剪辑 Agent 支持 | 422 |
| `E703` | 细节执行需要改动镜头列表，需升级为框架级 | 409 |
| `E704` | 方案/时间线基线冲突 | 409 |
| `E705` | 导演会话不可用或状态异常 | 409 |
| `E706` | 剪辑 Agent 尚未接入/无法应用 | 503 |

`E301` 继续用于方案校验降级；`E701–E706` 用于会话修订。

---

## 3. 后端：服务、持久化与 API

### 3.1 `backend/app/models/director_session.py`（新）

三张表：

#### `director_sessions`

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | String(40) PK | `dsn_...` |
| `project_id` | String(40) FK projects.id | 项目 |
| `plan_job_id` | String(40) FK director_jobs.id | 首版方案作业 |
| `status` | String(32) | `active / archived` |
| `active_plan_revision` | Integer | 当前方案版本 |
| `session_state_json` | Text | 偏好/摘要/待处理产物 |
| `created_at` / `updated_at` | DateTime | |

索引：`(project_id, status)`、`(plan_job_id)`。

#### `director_messages`

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | String(40) PK | `msg_...` |
| `session_id` | String(40) FK | |
| `role` | String(16) | `user / director / system` |
| `text` | Text | 消息正文 |
| `structured_json` | Text | 意图/分级结果/反问选项 |
| `artifact_ids_json` | Text | 本轮产生的产物 ID 列表 |
| `client_message_id` | String(64) nullable | 幂等键 |
| `created_at` | DateTime | |

唯一约束：`(session_id, client_message_id)`（允许 NULL）。

#### `director_artifacts`

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | String(40) PK | `rev_... / ins_...` |
| `session_id` | String(40) FK | |
| `project_id` | String(40) FK | |
| `kind` | String(32) | `storyboard_revision / detail_edit` |
| `status` | String(32) | 见状态表 |
| `base_plan_revision` | Integer | |
| `base_editing_revision` | Integer | |
| `payload_json` | Text | 完整产物 |
| `report_json` | Text nullable | 应用回执 |
| `human_summary` | String(512) | 卡片摘要 |
| `created_at` / `updated_at` / `applied_at` | DateTime | |

索引：`(session_id, status)`、`(project_id, created_at)`。

产物状态：

```
draft → awaiting_confirm → awaiting_apply → applying → applied
                        ↘ cancelled          ↘ partial / failed
```

### 3.2 `backend/app/models/__init__.py`（改）

导出：

- `DirectorSession`
- `DirectorMessage`
- `DirectorArtifact`

### 3.3 `backend/app/db/init_db.py`（改/不改）

- 本期只新增表，不改旧表列；`Base.metadata.create_all` 会自动建表。
- 如果后续给旧表加列，再补 `_ensure_director_columns()`。
- 建议在 `init_db` 注释中写明：新表由 `create_all` 创建，无需 Alembic。

### 3.4 `backend/app/schemas/director_conversation.py`（新）

API DTO：

- `DirectorSessionCreate`：`plan_job_id: str | None`
- `DirectorSessionRead`：会话 ID、项目、方案版本、状态、`binding_ready`、`first_cut_ready`
- `DirectorSelection`：`item_ids`、`storyboard_shot_ids`、`time_range_ms`、`act_id`
- `DirectorMessageCreate`：`text`、`selection`、`mode`、`client_message_id`
- `DirectorMessageRead`：角色、正文、产物 ID、时间
- `DirectorArtifactRead`：ID、kind、status、摘要、payload、report
- `DirectorTurnRead`：`message`、`artifacts: list[DirectorArtifactRead]`、`needs_clarification`
- `DirectorArtifactConfirm`：`expected_editing_revision`（可选）
- `EditingAgentCapabilitiesRead`

`mode`：

- `auto`：按分级策略自动应用或等待确认；
- `preview_only`：只生成产物，不应用；
- `apply_directly`：生成后直接应用（仍受保护项/冲突检查）。

### 3.5 `backend/app/services/director_context_service.py`（新）

职责：

- 从 DB 读取导演作业和方案；
- 读取剪辑工程；
- 构建 `RevisionContext`；
- 不写业务状态。

主要函数：

```python
def build_context(
    db,
    storage,
    editing_service,
    project_id: str,
    session: DirectorSession,
    plan: DirectorPlan,
    selection: DirectorSelection | None,
) -> RevisionContext
```

实现要点：

- 从 `DirectorJob.input_json` 恢复 `DirectorInput` 和 `IndexView`；
- 从会话的 `active_plan_revision` 读方案文件，读不到则用 `director_jobs.plan_json`；
- **不要用 `EditingService.ensure_document`**：它会在工程不存在时 bootstrap、迁移、同步素材并写盘。新增只读方法 `EditingService.read_document_for_view(project_id) -> EditingDocument | None`：
  - 先 `store.document_exists(project_id)`；
  - 存在则 `store.read_or_recover(project_id)`，不 persist、不 sync；
  - 不存在返回 `None`，`EditingView` 标记 `binding_ready=False`；
- 用 `EditingView.from_context` 生成摘要；
- 读取最近 N 条消息（N 来自配置）；
- 读取剪辑 Agent 能力清单；
- 解析选中项：`item_ids` → 时间线项 → 绑定镜头；`storyboard_shot_ids` → 绑定镜头。

### 3.6 `backend/app/services/director_conversation_service.py`（新）

职责：会话业务编排 + 持久化 + 调用修订环和剪辑 Agent。

主要方法：

| 方法 | 作用 |
| --- | --- |
| `create_session(db, project_id, plan_job_id=None)` | 找最近完成的导演作业，创建/恢复会话 |
| `get_session(db, project_id, session_id)` | 读取会话 |
| `list_messages(db, project_id, session_id, after=None)` | 对话历史 |
| `post_message(db, project_id, session_id, payload)` | 处理一轮对话 |
| `get_artifact(db, project_id, artifact_id)` | 产物详情 |
| `confirm_artifact(db, project_id, artifact_id)` | 确认并应用 |
| `cancel_artifact(db, project_id, artifact_id)` | 取消 |
| `list_capabilities(db, project_id)` | 剪辑 Agent 能力 |

实现要点：

- 会话创建时：
  - 必须有已完成的导演方案；
  - **优先绑定剪辑工程 `extensions.director.plan_job_id` 指向的作业**；没有绑定或绑定作业不存在时，才退回「最近完成」的导演作业；
  - 若旧方案缺少 `shot_key`/`plan_revision`，本次就地补齐并写 `_revisions/{plan_job_id}/plan.v1.json`；
  - `binding_ready` 由 `EditingView` 判断；
  - 如果该项目的活动会话绑定的是旧作业，而用户新建了导演作业：归档旧会话，不覆盖旧会话的版本文件；
- `post_message`：
  - 校验会话/项目；
  - 如果已有 `applying` 产物，返回冲突；
  - 幂等：`client_message_id` 已存在则返回原结果；
  - 保存用户消息；
  - 构建上下文；
  - 调 `DirectorRevisionOrchestrator.handle_message`；
  - 保存导演消息和产物；
  - 按应用策略自动应用或等待确认；
  - 返回 `DirectorTurnRead`；
- `confirm_artifact`：
  - 校验状态和基线；
  - 调剪辑 Agent `apply`；
  - 保存回执；
  - 更新会话状态/偏好；
  - 若回执 `shot_list_changed=true` 而产物是细节级 → 标记失败/需升级；
  - 若应用成功，更新 `active_plan_revision`（框架级）或记录细节指令（细节级）；
  - **框架级应用成功后，回写绑定 `DirectorJob.plan_json` / `brief_json` / `updated_at`**，否则现有 `DirectorPlanPanel` 仍会显示旧方案；同时更新 `director_plan.json` 和 `director_jobs` 记录；
  - 细节级不回写 `director_jobs.plan_json`，只在 `director_artifacts`、`editing/extensions.director` 和会话状态中记录。
- 并发：
  - 同一会话同时只允许一个 `applying`；
  - 应用时依赖剪辑工程的 revision CAS；
  - 失败时保留产物和回执，方便重试/排查。

### 3.7 `backend/app/agents/editor/contracts.py`（新）

剪辑 Agent 的对外契约：

- `EditingAgentCapabilities`：支持的细节类别、限制、文字动效、转场类型、是否支持 dry-run/原子应用。
- `DryRunResult`：预计影响项、镜头列表是否变化、时长变化、冲突/警告。
- `ApplyRequest`：产物 + base revision + apply mode。
- `ApplyReport`：状态、interpreted_as、实际操作、镜头列表差异、偏差、冲突、撤销点。
- `EditingOperation`：剪辑 Agent 内部的执行操作（不是导演产物）。

### 3.8 `backend/app/agents/editor/port.py`（新）

```python
class EditingAgentPort(Protocol):
    def capabilities(self) -> EditingAgentCapabilities: ...
    def dry_run(self, artifact: DirectorArtifact, editing_revision: int) -> DryRunResult: ...
    def apply(self, artifact: DirectorArtifact, editing_revision: int) -> ApplyReport: ...
```

导演只依赖这个协议；真实剪辑 Agent 可以同进程实现，也可以走 HTTP 适配器。

### 3.9 `backend/app/agents/editor/stub.py`（新）

`StubEditingAgent`：

- `capabilities()`：返回一组静态能力，覆盖字幕、文字层、转场、调色、音频、节奏、构图；
- `dry_run()`：
  - 框架级：按新镜头列表计算将新增/删除/修改的镜头；
  - 细节级：返回 `shot_list_changed=false`，并给出目标项；
  - 不写盘；
- `apply()`：
  - 本期返回 `status="unsupported"` / `reason="剪辑 Agent 尚未接入"`；
  - 明确不修改工程文件；
  - 测试中可注入 `FakeEditingAgent` 模拟成功回执。

### 3.10 `backend/app/api/routes/director_conversation.py`（新）

路由前缀：`/projects/{project_id}/director`

端点：

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| `POST` | `/sessions` | 创建/恢复会话 |
| `GET` | `/sessions/{session_id}` | 会话状态 |
| `GET` | `/sessions/{session_id}/messages` | 消息列表 |
| `POST` | `/sessions/{session_id}/messages` | 发送意图 |
| `GET` | `/artifacts/{artifact_id}` | 产物详情 |
| `POST` | `/artifacts/{artifact_id}/confirm` | 确认应用 |
| `POST` | `/artifacts/{artifact_id}/cancel` | 取消 |

错误映射：

- `DirectorSessionNotFoundError` → 404
- `DirectorArtifactNotFoundError` → 404
- `DirectorArtifactConflictError` → 409
- `DirectorInstructionInvalidError` → 422
- `EditingAgentUnavailableError` → 503

### 3.11 `backend/app/api/routes/editing_agent.py`（新）

路由前缀：`/projects/{project_id}/editing/agent`

端点：

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| `GET` | `/capabilities` | 能力清单 |
| `POST` | `/artifacts/dry-run` | 预览两种产物 |
| `POST` | `/artifacts/apply` | 应用产物 |
| `GET` | `/artifacts/{artifact_id}` | 应用状态/回执 |

本期这些端点只接 stub；真实剪辑 Agent 接入后替换依赖即可。

### 3.12 `backend/app/api/deps.py`（改）

新增：

- `get_director_conversation_service()`（`lru_cache`）
- `get_editing_agent()`（根据配置返回 stub/真实实现）
- 在 `main.py` 的 lifespan 关闭时清理缓存。

### 3.13 `backend/app/main.py`（改）

- 导入并挂载 `director_conversation.router`、`editing_agent.router`；
- lifespan 中关闭会话服务（如有线程池）；
- 异常处理沿用通用 `DirectorJobConflictError` / 新增异常。

### 3.14 `backend/app/core/exceptions.py`（改）

新增：

- `DirectorSessionNotFoundError`
- `DirectorArtifactNotFoundError`
- `DirectorArtifactConflictError`
- `DirectorInstructionInvalidError`
- `EditingAgentUnavailableError`

### 3.15 `backend/app/core/config.py` + `backend/.env.example`（改）

新增配置：

| 配置 | 默认 | 说明 |
| --- | --- | --- |
| `DIRECTOR_CONVERSATION_CONTEXT_MESSAGES` | `12` | 每轮带多少条历史消息 |
| `DIRECTOR_CONVERSATION_MAX_AFFECTED_SHOTS` | `40` | 单次修订最多影响的镜头数 |
| `DIRECTOR_DETAIL_AUTO_APPLY_MAX_SHOTS` | `5` | 细节级自动应用的影响上限 |
| `DIRECTOR_CONVERSATION_TIMEOUT_SECONDS` | `120` | 单轮理解/编排超时 |
| `EDITING_AGENT_BACKEND` | `stub` | `stub / internal / http` |
| `EDITING_AGENT_BASE_URL` | `""` | HTTP 适配器地址 |
| `EDITING_AGENT_TIMEOUT_SECONDS` | `120` | 剪辑 Agent 调用超时 |

### 3.16 `backend/app/schemas/editing.py` + `backend/app/editing/projection.py`（改）

目的：让前端知道首轮剪辑是否已经建立导演绑定。

- 新增 `EditingDirectorBindingRead`：
  - `session_id`
  - `plan_revision`
  - `first_cut_at`
  - `shot_map`（简化版：shot_key → storyboard_shot_id / item_ids / status）
- `EditingProjectRead` 增加 `director_binding: EditingDirectorBindingRead | None`
- `build_projection` 从 `document.extensions.get("director")` 读取并投影。

如果首轮剪辑尚未实现，该字段为空；前端显示「剪辑 Agent 尚未完成首轮剪辑，当前只能生成指令」。

### 3.17 `backend/app/editing/core.py` + `service.py`（改）

新增只读方法，避免导演读上下文时产生副作用：

```python
def read_document_for_view(self, project_id: str) -> EditingDocument | None:
    if not self.store.document_exists(project_id):
        return None
    document, _recovered_from = self.store.read_or_recover(project_id)
    return document
```

要求：

- 不调用 `_load_or_bootstrap_locked`；
- 不 persist、不 sync assets、不写 change log；
- 文档损坏时返回 `None` 并记录 warning，不在这里抛致命错误；
- `EditingService` 继承 `EditingCore`，直接暴露给服务层。

### 3.18 `backend/app/services/project_service.py`（改）

`delete_project` 需要显式清理新表，顺序：

```
director_artifacts
→ director_messages
→ director_sessions
→ director_events
→ director_jobs
→ ...
```

原因：

- 现有实现不依赖数据库级联（SQLite 可能未开启外键）；
- `director_sessions.plan_job_id` 指向 `director_jobs.id`，先删 job 会留下孤儿或触发 FK 错误；
- 更新 `test_project_delete.py`，断言会话/消息/产物行也被删除。

### 3.19 `backend/app/editing/versions.py`（改）

版本恢复/撤销会恢复整个 `EditingDocument`，包括 `extensions.director`。需要定义并实现校准规则：

- 恢复后保留绑定元数据（`session_id`、`plan_job_id`、`shot_map` 的基础结构）；
- `applied_detail_instructions` 按被恢复到的版本重算或标记失效；
- `first_cut_at` 保留；
- 如果快照早于首轮剪辑、没有绑定：
  - 不要静默丢弃当前绑定；
  - 标记会话 `needs_reconcile`，下一轮导演对话先提示用户重新建立绑定；
- 在下一次导演消息前，`DirectorConversationService` 读取当前文档的 `director_binding`，与会话的 `active_plan_revision` 比较；不一致时返回 `E704` 或提示重新校准。

撤销/恢复的语义建议：

> 撤销一次导演修改，应该同时撤销时间线变化和对应的指令记录；但不应丢失「首轮剪辑绑定」本身。

---

## 4. 前端

### 4.1 `frontend/src/types/directorConversation.ts`（新）

类型：

- `DirectorChangeScope`
- `DirectorArtifactKind`
- `DirectorArtifactStatus`
- `DirectorSession`
- `DirectorMessage`
- `DirectorSelection`
- `DirectorArtifactBase`
- `StoryboardRevisionArtifact`
- `DetailEditArtifact`
- `DirectorApplyReport`
- `DirectorCapabilities`
- `DirectorTurnResponse`

### 4.2 `frontend/src/types/director.ts`（改）

- `DirectorShot` 增加 `shot_key?: string`（**可选**：旧方案可能没有，后端会话创建时才懒补齐）
- `DirectorPlan` 增加 `session_id?`、`plan_revision?`、`parent_plan_revision?`、`revision_reason?`
- 保持现有字段兼容，新增字段都用可选。

### 4.3 `frontend/src/types/editing.ts`（改）

- 新增 `EditingDirectorBinding`
- `EditingProject` 增加 `director_binding?: EditingDirectorBinding | null`

### 4.4 `frontend/src/api/directorConversation.ts`（新）

函数：

- `createDirectorSession(projectId, payload?)`
- `getDirectorSession(projectId, sessionId)`
- `listDirectorMessages(projectId, sessionId, after?)`
- `sendDirectorMessage(projectId, sessionId, payload)`
- `getDirectorArtifact(projectId, artifactId)`
- `confirmDirectorArtifact(projectId, artifactId, payload?)`
- `cancelDirectorArtifact(projectId, artifactId)`
- `getEditingAgentCapabilities(projectId)`

超时：

- 发送消息 120s；
- 确认/应用 120s；
- 其余 30s。

### 4.5 `frontend/src/stores/directorConversation.ts`（新）

Pinia store：

状态：

- `session`
- `messages`
- `artifactsById`
- `activeArtifactId`
- `sending`
- `applying`
- `loading`
- `error`
- `capabilities`

计算：

- `pendingArtifacts`
- `latestArtifact`
- `bindingReady`
- `contextSelection`（从 editing store 读取选中项/播放头）

动作：

- `ensureSession()`
- `loadMessages()`
- `sendMessage(text, mode)`
- `confirmArtifact(id)`
- `cancelArtifact(id)`
- `refreshArtifact(id)`
- `reset()`

要点：

- 发送时自动带 `selection`：`item_ids`、`storyboard_shot_ids`（当前选中故事板镜头）、`time_range_ms`（播放头附近/选中片段）；
- 应用状态异步时轮询 artifact；
- 应用成功后调用 `editing.reload()`，确保时间线刷新；
- 冲突时展示后端消息，不吞错。

### 4.6 `frontend/src/components/editor/DirectorWorkspacePanel.vue`（新）

职责：把「导演方案」和「导演对话」放在同一个入口。

结构：

```
< DirectorWorkspacePanel >
  ├── 子标签：方案 / 对话
  ├── DirectorPlanPanel（现有）
  └── DirectorChatPanel（新）
```

要求：

- 保留现有 `DirectorPlanPanel` 不动；
- 默认打开「方案」；如果有待处理产物，默认打开「对话」；
- 宽度适配左栏 280px / 240px / 210px。

### 4.7 `frontend/src/components/editor/DirectorChatPanel.vue`（新）

职责：对话主面板。

内容：

- 顶部：会话状态、当前方案版本、绑定状态；
- 消息列表：用户/导演气泡；
- 反问卡片：选项按钮；
- 修改卡片：`DirectorArtifactCard`；
- 底部输入框：
  - textarea；
  - 上下文 chip：「引用：片段 X / 第 2 幕 / 00:12」；
  - 发送按钮；
  - 字数限制（例如 500 字）。
- 状态：加载中、发送中、应用中、错误。

交互：

- Enter 发送，Shift+Enter 换行；
- 选中时间线片段后，chip 自动更新；
- 发送后清空输入框；
- 滚动到底部；
- 应用成功后刷新剪辑工程。

### 4.8 `frontend/src/components/editor/DirectorArtifactCard.vue`（新）

职责：展示两种产物，避免用户混淆。

框架级：

- 标题：「这条会改变镜头列表」
- 摘要：`human_summary`
- 变化：新增/删除/替换/重排的镜头数
- 时长变化
- 按钮：预览 / 应用 / 取消

细节级：

- 标题：「这条不改镜头列表」
- 摘要：`human_summary`
- 目标：镜头/时间范围
- 约束：镜头列表不变、时长不变、保护用户编辑
- 按钮：查看指令 / 应用 / 取消

应用后：

- 状态：已应用 / 部分成功 / 失败 / 冲突
- `interpreted_as`：剪辑 Agent 的理解
- `shot_list_changed`：未变/变了
- 偏差/警告
- 撤销这次修改
- 查看差异

### 4.9 `frontend/src/views/EditorView.vue`（改）

改动点：

- 导入 `DirectorWorkspacePanel` 替代 `DirectorPlanPanel`；
- 左栏「导演方案」标签改为「导演」；
- 渲染 `<DirectorWorkspacePanel :project-id="projectId" :assets-by-id="store.assetsById" />`；
- 保留 `directorPlanAvailable` 小圆点逻辑；
- 可选：如果有待处理产物或对话未读，显示提示点；
- 不新增右栏标签，避免空间不足。

### 4.10 `frontend/src/components/editor/DirectorPlanPanel.vue`（小改，可选）

- 在方案摘要里显示 `plan_revision`（例如「方案 v3」）；
- 如果 `status=degraded`，保持现有提示；
- 其他不动。

### 4.11 `frontend/src/components/editor/StoryboardPanel.vue`（不改）

本期不需要动故事板面板。镜头 `shot_key` 只用于后台定位，不要求用户看到。

---

## 5. 剪辑 Agent 兼容层

### 5.1 本期已落地

- `backend/app/agents/editor/contracts.py`
- `backend/app/agents/editor/port.py`
- `backend/app/agents/editor/stub.py`
- `backend/app/api/routes/editing_agent.py`
- `backend/app/agents/director/editing_view.py`（读取绑定）

### 5.2 剪辑 Agent 实现时需要新增的文件

> 这些文件本期不实现，但计划里先定好位置，避免后续改导演侧。

| 文件 | 职责 |
| --- | --- |
| `backend/app/agents/editor/binding.py` | 读写 `extensions.director`；`shot_key ↔ storyboard shot ↔ timeline item` 映射 |
| `backend/app/agents/editor/interpreter.py` | 细节指令的语义解释：`EditInstruction` → `EditingOperation[]` |
| `backend/app/agents/editor/executor.py` | 原子执行时间线操作（重定时/替换/文字层/调色等） |
| `backend/app/agents/editor/validation.py` | 应用前校验、应用后验收（镜头列表是否变、约束是否满足） |
| `backend/app/agents/editor/capabilities.py` | 能力清单生成 |
| `backend/app/agents/editor/service.py` | 剪辑 Agent 门面：dry-run / apply / 回执 |
| `backend/app/agents/editor/http_adapter.py` | 如果剪辑 Agent 独立部署，提供 HTTP 适配器 |

### 5.3 首轮剪辑的兼容要求

剪辑 Agent 首轮剪辑完成时必须：

1. 为每个导演镜头建立 `shot_key` → 故事板镜头 → 时间线片段的映射；
2. 写入 `editing/project.json` 的 `extensions.director`；
3. 记录 `plan_revision` 和 `first_cut_at`；
4. 保留用户后续手动编辑的来源标记；
5. 如果首轮未铺满，标记 `missing/partial`。

没有这些信息时：

- 导演仍可生成细节指令；
- 前端显示「剪辑 Agent 尚未完成首轮绑定」；
- 「应用」按钮禁用，只允许预览。

---

## 6. 数据与迁移

### 6.1 新表

由 `Base.metadata.create_all` 自动创建：

- `director_sessions`
- `director_messages`
- `director_artifacts`

不需要修改旧表；不需要 Alembic。

### 6.2 旧方案兼容

- `Shot.shot_key` 默认空；`DirectorPlan.plan_revision` 默认 1；
- 会话创建时检查旧方案，缺失则补齐：
  - 按镜头内容生成稳定 `shot_key`（例如 `shk_{act_id}_{sha1(media_id:in:out:role)[:8]}`），避免按序号生成导致插入镜头后 key 漂移；
  - 写 `_revisions/{plan_job_id}/plan.v1.json`；
  - 保留原 `director_plan.json` 兼容，并回写 `director_jobs.plan_json`；
- 新建导演作业时：
  - 归档该项目的活动会话（`status=archived`），或要求用户新建会话；
  - 方案版本按 `plan_job_id` 分目录，避免与旧作业的 `plan.v1.json` 撞名；
- 可选脚本：`backend/scripts/backfill_director_shot_keys.py`
  - 批量给历史 `director_jobs.plan_json` 补字段；
  - 按 `plan_job_id` 写各自的 `_revisions/`；
  - 只在需要批量整理历史数据时运行。

### 6.3 文件目录

```
storage/projects/{project_id}/editing/
├── director_plan.json
├── _revisions/
│   ├── job_aaa.../
│   │   ├── plan.v1.json
│   │   └── plan.v2.json
│   └── job_bbb.../
│       └── plan.v1.json
├── _instructions/
│   ├── ins_xxx.json
│   └── ins_xxx.report.json
└── _checkpoint/ ...
```

说明：

- 现有 `CheckpointStore` 仍写顶层 `plan.v1.json` / `plan.latest.json` / `director_plan.json`，不在本期改动；
- 会话版本存到 `_revisions/{plan_job_id}/`，与现有生成产物并存；
- `director_plan.json` 始终指向「当前应用版本」，供现有面板和后续剪辑 Agent 读取。

---

## 7. 测试计划

### 7.1 新增后端测试

| 文件 | 覆盖 |
| --- | --- |
| `backend/tests/test_revision_contracts.py` | 两种产物契约、判别联合、preserve_shot_list 校验、序列化 |
| `backend/tests/test_change_classifier.py` | 框架/细节/混合/反问；不同说法、相同意图；不依赖关键词 |
| `backend/tests/test_revision_intent.py` | 意图解析、目标解析、未知 ID 剔除、反问 |
| `backend/tests/test_detail_instruction.py` | 细节指令编排/校验；禁止结构改动；保护项；能力不支持 |
| `backend/tests/test_storyboard_revision.py` | 局部重规划；未受影响 shot_key 保留；plan_revision 递增；R01–R14 |
| `backend/tests/test_director_editing_view.py` | 有/无 binding；孤儿片段；用户修改/锁定识别；时间线摘要 |
| `backend/tests/test_director_artifact_store.py` | 方案版本写入/读取；指令/回执；路径安全；原子写 |
| `backend/tests/test_director_conversation_service.py` | 会话创建/恢复；消息幂等；产物持久化；确认/取消；冲突 |
| `backend/tests/test_director_conversation_api.py` | 端点状态码/DTO；错误映射；selected item 解析 |
| `backend/tests/test_editing_agent_stub.py` | 能力清单；dry-run；apply=unsupported；不修改工程 |
| `backend/tests/test_editing_agent_binding.py` | （后续）首轮绑定；细节应用后 shot_list_changed=false |

### 7.2 修改现有测试

| 文件 | 改动 |
| --- | --- |
| `backend/tests/test_contracts.py` | `Shot.shot_key`、`DirectorPlan` 版本字段默认值 |
| `backend/tests/test_orchestrator.py` | 抽离 `planning.py` 后行为不变；首版方案有 `shot_key` |
| `backend/tests/test_validator.py` | 新增 `validate_instruction` / revision 校验 |
| `backend/tests/test_editing_schema.py` | `director_binding` 投影可选字段 |
| `backend/tests/test_editing_api.py` | `GET /editing` 返回 `director_binding`（无绑定时为 null） |

### 7.3 测试夹具

在 `backend/tests/conftest.py` 增加：

- `completed_director_job`：带 `plan_json` 的已完成作业；
- `director_plan`：带 `shot_key`、`plan_revision` 的方案；
- `editing_document_with_binding`：带 `extensions.director.shot_map` 的剪辑工程；
- `director_session`：会话记录；
- `fake_editing_agent`：返回成功/部分成功/冲突/需要升级等回执；
- `stub_director_llm`：新 stage 的确定性输出。

### 7.4 测试命令

```bash
cd backend
.venv/Scripts/python.exe -m pytest tests/test_revision_contracts.py tests/test_change_classifier.py tests/test_detail_instruction.py tests/test_storyboard_revision.py tests/test_director_conversation_service.py tests/test_director_conversation_api.py -q

# 回归
.venv/Scripts/python.exe -m pytest tests/test_orchestrator.py tests/test_contracts.py tests/test_validator.py tests/test_editing_api.py tests/test_editing_storyboard.py -q
```

### 7.5 前端检查

```bash
cd frontend
npm run type-check
npm run build
```

---

## 8. 实施顺序

### 里程碑 0：稳定 ID 与绑定（前置）

- [x] `contracts.py` 增加 `shot_key` / 方案版本字段
- [x] `DirectorPlan` 模型校验器自动补齐稳定 `shot_key`，无需改 `orchestrator.py` 的 `_assemble`
- [ ] `planning.py` 只抽纯函数；`_assemble` / `_generate_act_shots` 留在 orchestrator（**推迟到里程碑 1**，本轮刻意不做大重构）
- [x] `validator.py` 校验 `shot_key` 非空且不重复
- [x] `editing_view.py` + `editing/projection.py` 暴露导演绑定
- [x] `editing/core.py` 增加只读 `read_document_for_view`，上下文服务不使用 `ensure_document`
- [x] `artifact_store.py` 按 `plan_job_id` 分目录读写方案版本/指令文件
- [x] `project_service.py` 删除项目时清理 artifact/message/session
- [x] `versions.py` 定义恢复后的绑定校准规则
- [x] 回归测试：`test_orchestrator.py`、`test_contracts.py`、`test_validator.py`、`test_editing_api.py`、`test_project_delete.py`、`test_editing_versions.py`

**完成标准**：首版方案每个镜头都有稳定 `shot_key`；旧方案可懒补齐；读上下文不写盘；删除项目不留孤儿；版本恢复不会静默丢绑定；现有测试全绿。

**实施进度（本轮）**：

- 已改：`contracts.py`、`validator.py`、`editing_view.py`、`artifact_store.py`、`models/director_session.py`、`models/__init__.py`、`editing/core.py`、`editing/projection.py`、`schemas/editing.py`、`editing/versions.py`、`services/project_service.py`
- 已加测试：`tests/test_director_foundation.py`；扩展 `tests/test_project_delete.py`、`tests/conftest.py`
- 测试结果：`pytest tests -q` → 261 passed, 1 skipped
- 未做：`planning.py` 纯函数抽离，留到里程碑 1 与修订环一起做

### 里程碑 1：导演推理核心

- [x] `revision_contracts.py`
- [x] `session_state.py`
- [x] `prompts.py`
- [x] `llm.py` 新增 stage
- [x] `intent_parser.py`
- [x] `change_classifier.py`
- [x] `instruction.py`
- [x] `storyboard_revision.py`
- [x] `revision_context.py`
- [x] `revision_orchestrator.py`
- [x] `planning.py` 纯函数抽离（提示词 / coerce / evidence）
- [x] 对应单测：`test_revision_contracts.py`、`test_revision_intent.py`、`test_change_classifier.py`、`test_detail_instruction.py`、`test_storyboard_revision.py`、`test_revision_orchestrator.py`

**完成标准**：用 stub LLM 可以跑通：
- 「改字幕」→ 细节产物；
- 「删镜头/换素材」→ 框架产物；
- 「删第 2 幕并加标题」→ 两个产物；
- 「改一下开头」→ 反问。

**实施进度**：已完成；20 个修订测试通过，全量 281 passed。

### 里程碑 2：持久化与 API

- [x] `models/director_session.py` + `models/__init__.py`
- [x] `schemas/director_conversation.py`
- [x] `director_context_service.py`
- [x] `director_conversation_service.py`
- [x] `api/routes/director_conversation.py`
- [x] `api/routes/editing_agent.py`
- [x] `api/deps.py` + `main.py`
- [x] `core/exceptions.py` + `core/config.py` + `.env.example`
- [x] `agents/editor/contracts.py` + `port.py` + `stub.py`
- [x] API/服务测试：`test_director_conversation_service.py`、`test_director_conversation_api.py`、`test_editing_agent_stub.py`

**完成标准**：
- 创建会话 → 发消息 → 返回产物；
- 确认细节产物 → stub 返回 unsupported，工程不变；
- 消息幂等；基线冲突返回 409；
- 会话状态和偏好能持久化。

**实施进度**：已完成；后端全量 289 passed, 1 skipped。

### 里程碑 3：前端对话工作台

- [x] `types/directorConversation.ts` / `director.ts` / `editing.ts`
- [x] `api/directorConversation.ts`
- [x] `stores/directorConversation.ts`
- [x] `DirectorWorkspacePanel.vue`
- [x] `DirectorChatPanel.vue`
- [x] `DirectorArtifactCard.vue`
- [x] `EditorView.vue` 接入
- [x] `npm run type-check` / `npm run build`

**完成标准**：
- 剪辑工作台左栏「导演」里可以切换「方案 / 对话」；
- 发送消息能带当前选中片段；
- 框架级/细节级卡片区分清楚；
- 细节卡片显示「镜头列表不变」；
- 应用/取消/错误状态可用；
- 剪辑 Agent 未接入时明确提示，不误导用户。

**实施进度**：已完成；`npm run type-check` 和 `npm run build` 通过。

### 里程碑 4：真实剪辑 Agent 接入（后续）

- [ ] `agents/editor/binding.py`
- [ ] `agents/editor/interpreter.py`
- [ ] `agents/editor/executor.py`
- [ ] `agents/editor/validation.py`
- [ ] `agents/editor/capabilities.py`
- [ ] `agents/editor/service.py`
- [ ] 首轮剪辑写入绑定
- [ ] 细节指令原子执行 + 镜头列表不变校验
- [ ] 框架产物重建受影响部分
- [ ] 撤销/版本/回执打通
- [ ] 端到端测试

**完成标准**：
- 细节指令应用后 `shot_list_changed=false`；
- 框架产物只重建受影响镜头；
- 用户保护项不被覆盖；
- 应用失败可回滚；
- 回执包含 `interpreted_as`、偏差、撤销点。

---

## 9. 验收标准

### 9.1 框架级

- 用户说「不要用某素材」/「删掉第 2 幕」/「把开场换掉」；
- 导演产出 `StoryboardRevision`；
- 新方案版本号 +1，未受影响的 `shot_key` 保留；
- R01–R14 通过；
- 前端卡片明确显示「会改变镜头列表」；
- 剪辑 Agent 只重建受影响的镜头/时间线片段。

### 9.2 细节级

- 用户说「这句字幕改口语一点」/「加悬浮文字」/「整体色调冷一点」；
- 导演产出 `DetailEditInstruction`；
- **不产生新镜头列表**；
- `preserve_shot_list=true`；
- 前端卡片明确显示「不改镜头列表」；
- 剪辑 Agent 回执 `shot_list_changed=false`；
- 如果实现必须改镜头，返回 `requires_framework_change`，由导演反问用户。

### 9.3 混合

- 一条消息拆成框架产物 + 细节产物；
- 前端按顺序展示；
- 执行顺序有依赖时，先框架后细节；
- 细节目标被框架删除时，导演重新定位或反问。

### 9.4 反问

- 目标不明确 → 给候选；
- 框架/细节不确定 → 问「改镜头本身还是改镜头里的表现」；
- 不做关键词硬编码，不替用户猜。

### 9.5 安全

- 用户手动修改/新建/锁定的内容默认不被覆盖；
- 基线冲突不强行应用；
- 细节级不能偷偷改镜头列表；
- 所有产物、回执、应用记录可追溯；
- 应用失败可撤销。

---

## 10. 风险与回滚

| 风险 | 影响 | 应对 |
| --- | --- | --- |
| 抽离 `planning.py` 改变首版生成行为 | 现有导演方案回归 | 先做纯函数抽取 + 全量回归测试；必要时保留旧实现开关 |
| 旧方案没有 `shot_key` | 会话无法定位 | 会话创建时懒补齐；提供批量回填脚本 |
| 剪辑 Agent 未接入 | 细节指令只能预览 | stub 明确返回 unsupported；前端不显示「已应用」 |
| 分类错误（细节误判为框架） | 镜头列表被不必要地改动 | 确定性守卫 + 影响范围确认 + 可在应用前预览 |
| 分类错误（框架误判为细节） | 剪辑 Agent 无法完成 | 剪辑 Agent 返回 `requires_framework_change`，导演升级 |
| 用户手工编辑被覆盖 | 用户不满 | 默认保护 + 冲突回报；应用前显示影响项 |
| 上下文过大/成本高 | 慢、贵 | 压缩摘要；只带最近 N 条消息；局部重规划只读受影响幕 |
| 并发修改 | 版本冲突 | base revision CAS；同一会话单产物应用 |
| 产物文件损坏 | 无法确认 | 原子写 + 读取失败回退 DB `plan_json` + 警告 |
| 删除项目漏删新表 | 孤儿数据/外键失败 | 按 `artifacts → messages → sessions → events → jobs` 顺序清理；补 `test_project_delete.py` |
| 导演读上下文产生写盘副作用 | 工程被意外 bootstrap/改 revision | 用只读 `read_document_for_view`，禁止在上下文服务调用 `ensure_document` |
| 撤销/恢复丢绑定 | 会话无法继续定位 | 恢复后保留绑定元数据，重算指令记录，必要时标记 `needs_reconcile` |
| 新导演作业与旧会话/版本撞名 | 方案版本错乱 | 版本按 `plan_job_id` 分目录；新建作业时归档活动会话 |
| 现有面板显示旧方案 | 用户看到过期分镜 | 框架修订应用后回写 `director_jobs.plan_json` |

回滚策略：

- 新表/新文件独立，不影响现有导演生成；
- `EditorView` 的导演入口可回退到只渲染 `DirectorPlanPanel`；
- 真实剪辑 Agent 接入前，stub 不修改工程，风险可控。

---

## 10.1 已确认的语义决策

1. **撤销一次导演修改**：
   - 同时撤销时间线变化和对应的编辑指令记录；
   - 不丢失「首轮剪辑绑定」本身；
   - 恢复后若绑定与会话版本不一致，标记 `needs_reconcile`，下一轮对话先提示。

2. **重新生成整版导演方案**：
   - 归档该项目现有的活动会话；
   - 旧会话和旧方案版本保留可查，但不允许继续基于旧方案对话；
   - 用户需要从新方案创建新会话。

这两条按上述语义实现，不再作为开放问题。

---

## 11. 交付物清单

1. 本文档：`docs/director-conversation-implementation-plan.md`
2. 方案文档：`docs/director-conversation-revision-plan.md`
3. 后端契约、算法、服务、API、模型、测试
4. 前端类型、API、store、组件、工作台接入
5. 剪辑 Agent 端口/stub 与能力清单
6. 配置项与 README 更新

---

## 12. 建议的下一步

先做**里程碑 0**，因为它是所有后续工作的地基：

1. `shot_key` 与方案版本字段；
2. `planning.py` 抽取；
3. `EditingView` 与 `director_binding` 投影；
4. `artifact_store.py`。

这一步做完并回归通过后，再进入修订环和 API，能避免后面反复改数据契约。