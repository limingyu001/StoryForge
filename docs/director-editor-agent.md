# 导演 Agent 与剪辑 Agent 实现说明

> 状态：**已实现**（当前主线代码）。
> 本文按代码描述现状；旧版设计稿已移到 [归档/[doc]new-director-editor-agent-design.md](归档/[doc]new-director-editor-agent-design.md)，仅作历史参考。
> 工程文档 schema：1.7（`backend/app/editing/schema.py:36`）。

## 1. 两个角色

| 角色 | 职责 | 不做什么 |
| --- | --- | --- |
| 导演 Agent | 理解用户意图，决定故事结构；产出 storyboard / shotsList / instruction；向用户提问；处理剪辑的结构化回问 | 不写时间线，不调时间线写工具 |
| 剪辑 Agent | 把导演产物落成草稿；按阶段完成粗剪与后期；结构化报告/回问 | 不直接和用户对话；不写正式文档；不提交 checkpoint |

用户只和导演对话。普通阶段的剪辑校验失败由编排层直接把问题作为修复提示重跑剪辑；只有 instruction 路径会通过 `editor.feedback` 事件把问题回给导演。剪辑不直接和用户对话。

入口：

- API：`backend/app/api/routes/agent.py:50`
- 编排：`backend/app/agent/orchestrator.py:66` `TurnOrchestrator`
- 循环基类：`backend/app/agent/loops.py:72` `BaseLoop`；导演/剪辑子类：`:738`、`:743`
- 工具注册：`backend/app/agent/tools.py:87` `Toolbox`

## 2. 三种导演产物

| 产物 | 内容 | 存放位置 | 应用方式 |
| --- | --- | --- | --- |
| storyboard | 3–8 个 beat：purpose、时长范围、倾向/锁定素材、must include/avoid | 草稿 → checkpoint 后 `project.json.storyboards[]` | 剪辑按 beat 选段铺片 |
| shotsList | 每段素材、源出入点、顺序、可选转场 | `director_artifacts.payload_json` | 剪辑严格照单 `apply_shots_list` |
| instruction | 一次局部操作：goal、operation、target、params、expected_outcome | `director_artifacts.payload_json` | 剪辑执行并读回验证 |

- storyboard 的 beat 模型：`backend/app/editing/schema.py:725`；故事板：`:758`。
- 导演工具：`emit_storyboard`、`emit_shots_list`、`emit_instruction`、`ask_user`（`backend/app/agent/director_tools.py:1252`）。
- `preview_only=true` 时只存产物、不启动剪辑；用户之后说“开始剪”时，shotsList 预览会被复用（`backend/app/agent/orchestrator.py:1071`）。

## 3. 一次 turn 的流程

```mermaid
sequenceDiagram
    participant U as 用户
    participant API as Agent API
    participant O as TurnOrchestrator
    participant D as 导演循环
    participant DR as DraftSession
    participant E as 剪辑循环
    participant DB as SQLite
    participant DOC as project.json

    U->>API: POST /agent/sessions/{sid}/messages
    API->>O: start_turn（client_message_id 幂等）
    O->>DB: director_jobs(queued) + turn.started
    O->>DR: create_or_get_draft
    O->>O: turn_planner / mode_hint / agent_mode
    O->>D: 读项目简报、素材卡、时间线、故事板
    D-->>O: emit_* 或 ask_user
    alt ask_user
        O->>DB: job=awaiting_user + user.question
        O-->>U: 返回问题
    else storyboard
        O->>DR: 写入并批准 storyboard、绑定序列
        O->>E: S1 粗剪
        E->>DR: 工具改草稿
        O->>O: 校验 S1
        O->>DOC: checkpoint(first_cut)
        O->>E: S2–S5（按计划）
        O->>DOC: 每个阶段 checkpoint
    else shotsList
        O->>E: S1 + apply_shots_list
        O->>DOC: checkpoint(first_cut)
    else instruction
        O->>E: IX 指令阶段
        O->>DOC: checkpoint(turn_end)
    end
    O->>DB: turn.completed / partial / blocked / failed
```

关键点：

1. 每个 turn 创建 `director_jobs` 行；`id` 就是外部可见的 `turn_id`（`backend/app/agent/models.py:147`）。
2. 事件写入 `director_events`，前端可轮询 `GET /turns/{turn_id}/events` 或订阅 `GET /turns/{turn_id}/events/stream`（SSE）（`backend/app/api/routes/agent.py:191`、`:211`）。
3. 用户可取消：`POST /turns/{turn_id}/cancel`，草稿丢弃，正式文档不变（`backend/app/agent/orchestrator.py:187`）。
4. 导演提问后 turn 进入 `awaiting_user`；`POST /turns/{turn_id}/answers` 创建续跑 turn，复用 TTL 内的草稿（`orchestrator.py:207`）。

## 4. 模式路由

编排层在导演之前做一次轻量路由，决定本轮是重建、后期、回答、精确清单还是局部指令：

| mode | 含义 | 后续 |
| --- | --- | --- |
| `rebuild` | 改故事线/补画面/改总时长 | 导演 + S1，再按计划跑 S2–S5 |
| `post` | 只改某一类后期 | 跳过导演和 S1，只跑指定阶段 |
| `shot_list` | 用户要精确镜头表 | 导演 `emit_shots_list` → 严格应用 |
| `instruction` | 局部明确修改 | 导演 `emit_instruction` → IX |
| `answer` | 只回答，不动时间线 | 导演直接回答 |

- 路由实现：`backend/app/agent/turn_planner.py:99`；模式集合在 `:20`。
- 显式 `mode_hint=shot_list|instruction` 绕过路由（`orchestrator.py:394`）。
- 项目创建时锁定 `agent_mode=storyboard|shot_list`，会覆盖重建模式的选择；instruction/answer 不受影响（`orchestrator.py:468`、`backend/app/models/project.py:58`）。
- LLM 路由失败时才退回关键词规则（`orchestrator.py:432`）。

## 5. 导演循环

导演是工具循环，不是一次性结构化输出：

1. 拼 system prompt + 当前用户消息 + 工具结果。
2. 调 OpenAI 兼容 chat-completions。
3. 解析严格 JSON 决策：`tool` / `emit` / `ask` / `report` / `done`（`backend/app/agent/protocol.py:126`、`:166`）。
4. `tool` 执行只读工具并把结果压缩后回填；`emit` 执行产物工具并校验；`ask` 结束本轮等用户回答。
5. 协议解析失败会追加修复提示，最多 2 次；输出被 `max_tokens` 截断会明确记录（`backend/app/agent/loops.py:187-222`）。
6. 有循环保护：重复工具/参数、连续相同错误、长时间无有效变更会提前结束（`loops.py:227`、`agent.loop_guard` 事件）。

导演只读工具（`backend/app/agent/read_tools.py:1414` 起）：

```text
get_project_brief       项目摘要、画幅、轨数、素材计数、故事板绑定
list_assets             素材列表
get_asset_cards         批量素材卡
search_material         语义检索
probe_asset             素材时间窗细节（场景/瞬间/台词/声音/帧）
read_timeline_summary   时间线自然语言摘要
read_window             按时间窗读多轨片段
read_timeline           read_window 的分页别名
find_items              按轨道/类型/时间/素材/beat/文本找片段
read_selection          当前选中与播放头
read_item               单个 item 完整字段
read_storyboard         当前故事板或指定 artifact
analyze_timeline_gaps   轨道空洞与覆盖率
reconcile_storyboard    每个 beat 是否落地/时长/缺失
read_dependencies       样式、字体、转录、联动、转场、标记
read_capabilities       当前阶段可用操作/效果/转场/样式
list_capabilities       read_capabilities 的别名
read_speech_intervals   人声区间
search_library          在线素材库搜索
list_operations         操作目录
describe_operation      操作详情
```

素材读取分层：默认素材卡 → 按需 `probe_asset` → 定向 `search_material`。不默认把整份 `analysis_detail.json` 塞进上下文。

## 6. 剪辑阶段

固定阶段定义在 `backend/app/agent/stages.py:46`：

| 阶段 | 代码 | 目标 | checkpoint |
| --- | --- | --- | --- |
| 粗剪 | S1 `first_cut` | 按 storyboard 把 V1/A1 铺出来，beat 覆盖、顺序、总时长合规 | `first_cut` |
| 精剪 | S2 `fine_cut` | 修剪、删停顿、分割、转场、变速 | `fine_cut` |
| 视觉 | S3 `visual` | 滤镜/调色、transform/blend、叠加、艺术字 | `visual` |
| 音频 | S4 `audio` | BGM/SFX、增益、淡入淡出/包络、闪避、TTS | `audio` |
| 字幕 | S5 `subtitles` | 转录导入、生成字幕、共享样式 | `subtitles` |
| 指令 | IX `instruction` | 只完成导演 instruction，不重排故事 | `turn_end` |
| 收尾 | E `turn_end` | 提交本轮未提交的变更 | `turn_end` |

S2–S5 是否运行由 `turn_planner` 与故事板 `constraints` 共同决定（`backend/app/agent/stages.py:471`）。没有实际变更的阶段记 `checkpoint.skipped`，不产生空 revision。

剪辑工具按阶段裁剪（`backend/app/agent/editor_tools.py:2330`）：

| 工具 | 阶段 | 作用 |
| --- | --- | --- |
| `execute_operations` | 全部 | 原子执行一批 transaction op |
| `run_operation` | 全部 | 按操作目录执行低频/复合操作 |
| `add_text` | S1/S5 | 批量加字幕/标题/文字 |
| `add_track` | 全部 | 新建视频/音频/字幕/叠加轨 |
| `report_stage` | 全部 | 结束阶段并输出结构化报告 |
| `apply_shots_list` | S1 | 严格应用 shotsList |
| `import_asset` | S3/S4 | 从在线素材库导入 BGM/SFX/滤镜/叠加 |
| `audio_edit` / `duck_audio` / `tts` | S4 | 音频包络、闪避、语音合成 |
| `update_text_style` | S3/S5 | 改共享文本样式 |
| `import_transcript` / `generate_subtitles` | S5 | 转录导入、字幕生成 |

所有写工具最终进入 `MutationCore` 或草稿字幕/样式方法；一次工具调用只推进 `draft_revision`（`backend/app/editing/drafts.py:280-508`）。

### S1 的确定性排程与收敛

S1 把创作选择和数值排程分开：LLM 只负责为每个 beat 选择素材并写入
`beat_id`，程序负责满足硬约束。

- 每次成功的 S1 写入后，工具立即附带权威 `stage_check`，其中包含
  `valid`、`hard_defect_score`、量化缺口和具体 `issues`。它直接复用提交前的
  校验（`backend/app/agent/stage_validation.py`），不再维护另一套结构检查。
- `valid=true` 时系统立即自动结束粗剪并提交 checkpoint，不再多调用一次模型
  让它在 warning 或理想目标上继续试探。
- 循环按硬缺陷分和草稿状态指纹判断进展。分数连续不创新低或同一状态反复
  出现时先提示调用 `report_stage`；仍不收敛则停机并交由确定性求解器接管。
- 求解器（`backend/app/editing/first_cut.py`）保留 LLM 已选素材和入点，只在
  素材剩余时长、beat 硬范围和 90% 覆盖门槛内调整 `source_out_ms`，连续重排
  V1，并把相同位移同步到联动 A1。它优先只修正越界 beat，再仅为满足整体
  覆盖补足差额。
- 缺少 beat、需要换更长素材或约束本身无解时，求解器不做猜测或半成品写入，
  而是返回明确的不可行原因。自动修复及前后数值以 `editor.auto_repair` 事件
  记录，草稿变化仍通过 `draft.updated` / `draft.diff` 推给工作台。

## 7. 草稿与 checkpoint

- `DraftSession`：完整 `EditingDocument` 副本 + `base_editing_revision` / `base_sequence_revision` / `base_assets_revision` + `draft_revision`（`backend/app/editing/drafts.py:34`）。
- 草稿只在进程内，按 `EDITING_DRAFT_TTL_SECONDS`（默认 1800）回收；一个项目同时只允许一个活跃草稿（`drafts.py:98`）。
- 阶段结束 `commit_draft`：
  1. 幂等检查 `checkpoint:{turn_id}:{stage}`；
  2. 比较草稿基线与正式文档 revision；
  3. 合并正式文档最新的素材/字体池；
  4. 若内容无变化，返回 `committed=false`，不写盘；
  5. 全文档校验，`EditingStore.write` 原子写，记 undo，追加 change feed，记幂等；
  6. 归一化各对象 revision（`drafts.py:545-728`）。
- 冲突返回 `EditingDraftConflictError`，turn 以 `checkpoint.failed` 结束，不自动合并（`orchestrator.py:2622`）。

## 8. 校验、修复与回问

- 剪辑阶段结束先跑 `_validate_stage`；有 issue 时把问题作为修复提示重跑当前阶段，最多 `AGENT_EDITOR_REPAIR_ROUNDS`（默认 2）轮（`orchestrator.py:955-987`）。
- instruction 路径额外把问题通过 `editor.feedback` 事件回给导演；导演可修订 instruction 或 `ask_user`；最多 2 轮（`orchestrator.py:1432-1543`）。
- 校验/步数/冲突失败：
  - `blocked`：卡在需要用户决定的问题上；
  - `partial`：部分阶段已提交，当前阶段未完成；
  - `failed`：无法继续；
  - `cancelled`：用户取消。
  草稿保留供预览/丢弃/人工保留：用户可点“保留草稿”，绕过阶段校验把未提交草稿写入正式时间线（记一次撤销点；修订冲突仍会拒绝，避免覆盖并发编辑）。已提交的早期 checkpoint 保留。
- 导演 `ask_user` 与剪辑反馈都写入事件，前端可展示问题并提交答案。
- 重建轮次中，改顺序、删错场景、修正叙事逻辑由导演和 S1 完成；`fine_cut.enabled`
  的持久化默认值不会单独启动 S2。只有用户额外明确要求修剪、节奏、转场或变速
  时才追加精剪，避免把一个可选的开放探索阶段交给没有具体目标的模型。
- 只读不做总次数限制。循环保护按工具结果的信息量判断：成功写入后清空读取台账；
  草稿未变化时，若再次请求已返回过的完全相同数据，才累计冗余读取并提示复用
  结论，继续重复才终止。不同参数的合理探索不会触发该保护。
- 明确且机械的修改要求使用确定性执行器并带提交后置条件。例如“移除全部字幕”
  直接在一个草稿事务里删除字幕片段，不调用字幕 LLM，也不允许触发 ASR、转录导入
  或 `generate_subtitles`。提交前若仍存在任何字幕片段，该阶段校验直接判定失败。
  其他视觉/音频阶段会收到边界约束，不代替字幕执行器增删字幕。

## 9. 事件与状态

turn 状态（`backend/app/agent/models.py:159`、`backend/app/agent/store.py:27`）：

```text
queued → running → completed / partial / blocked / failed / cancelled
                 ↘ awaiting_user →（answers）新 turn
```

主要事件：

```text
turn.started / turn.completed / turn.failed / turn.blocked / turn.cancelled
turn.awaiting_user / turn.cancel_requested / turn.interrupted
agent.turn.plan
agent.llm.started / agent.llm.completed / agent.llm.failed
agent.protocol_error / agent.loop_guard / agent.final_report
agent.tool.started
director.artifact / director.feedback.revised / user.question
editor.stage.plan / editor.stage.started / editor.stage.report
editor.feedback
draft.updated / draft.diff
checkpoint.started / checkpoint.committed / checkpoint.skipped / checkpoint.failed
```

事件只记录动作级进度，不记录模型思维链。

## 10. API

前缀：`/api/projects/{project_id}/agent`（`backend/app/api/routes/agent.py:50`）。

```text
POST /sessions
GET  /sessions/{session_id}
POST /sessions/{session_id}/messages        # client_message_id 幂等
GET  /turns/{turn_id}
POST /turns/{turn_id}/cancel
POST /turns/{turn_id}/answers
GET  /turns/{turn_id}/events?since_seq=
GET  /turns/{turn_id}/events/stream         # SSE
GET  /artifacts/{artifact_id}
GET  /operations?category=&stage=&read_only=
GET  /operations/{name}
GET  /drafts/{draft_id}
GET  /drafts/{draft_id}/project
GET  /drafts/{draft_id}/brief
GET  /drafts/{draft_id}/timeline
POST /drafts/{draft_id}/discard
POST /drafts/{draft_id}/keep           # 用户人工保留未通过校验的草稿并写入正式时间线
```

草稿读接口返回与正式文档相同的 DTO，额外带 `draft_revision`。

## 11. 持久化

| 表 | 内容 |
| --- | --- |
| `director_sessions` | 一个项目一条活跃会话；`active_draft_id`、`current_turn_id`、`session_state_json` |
| `director_messages` | 用户/导演消息；`client_message_id` 幂等 |
| `director_artifacts` | `kind` = `storyboard_beats` / `shot_list` / `instruction`；`payload_json` / `report_json` / `base_*_revision` / `status` |
| `director_events` | `seq` + `event` + `payload_json`，用于轮询/SSE 重放 |
| `director_jobs` | 一次 turn：状态、stage、draft、token、cost、model、error、cancel |

模型：`backend/app/agent/models.py`。启动时 `init_db` 创建 SQLite 表并补列/建索引（`PRAGMA user_version = 1`）；`AgentStore.recover_interrupted` 收尾遗留 running/queued turn（`backend/app/db/init_db.py`、`backend/app/main.py`）。

故事板提交后进入 `project.json.storyboards[]`；shotsList/instruction 只在 artifact 表中保留交付快照，应用结果进入时间线。

## 12. 配置

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `AGENT_ENABLED` | `true` | 启用 Agent |
| `AGENT_DIRECTOR_STORYBOARD_STEPS` | `12` | storyboard 导演步数 |
| `AGENT_DIRECTOR_SHOTS_STEPS` | `1000` | shotsList 导演步数 |
| `AGENT_DIRECTOR_INSTRUCTION_STEPS` | `1000` | instruction 导演步数 |
| `AGENT_EDITOR_STAGE_STEPS` | `400` | 每阶段剪辑步数 |
| `AGENT_EDITOR_REPAIR_ROUNDS` | `2` | 阶段校验失败重跑轮数 |
| `AGENT_TURN_PLANNER_ENABLED` | `true` | 启用 LLM 路由 |
| `AGENT_HISTORY_MESSAGES` | `32` | 消息窗口 |
| `AGENT_MAX_INPUT_CHARS` | `160000` | 单次模型调用输入字符预算（有效预算取模型上下文预算与该值的较小者） |
| `AGENT_RUN_INLINE` | `false` | 测试用；生产后台线程执行 |
| `AGENT_EVENT_POLL_SECONDS` | `0.4` | SSE 轮询间隔 |

模型配置（`base_url`、API Key、director/editor 模型名、温度、单次输出上限等）已迁移到 `<data_dir>/model_settings.json` 的 `director` / `editor` 用途，在「设置 → 模型服务」维护（接口 `/api/settings/models`）。运行时不再读取 `AGENT_BASE_URL`、`AGENT_API_KEY`、`AGENT_DIRECTOR_MODEL`、`AGENT_EDITOR_MODEL`、`AGENT_*_TEMPERATURE`、`AGENT_MAX_OUTPUT_TOKENS` 等旧环境变量；缺失 Key 时经 `model_gateway` 映射为 `AgentConfigError`（503）。

上表为进程环境变量（运行时不读取 `.env` 文件），完整定义见 `backend/app/core/config.py`。

## 13. 与归档设计稿的差异

旧设计稿（`docs/归档/[doc]new-director-editor-agent-design.md`）中的以下设想**没有按原文实现**：

- 没有使用 provider native tool calling；实现统一使用严格 JSON 决策协议（`backend/app/agent/protocol.py:16`）。
- 草稿没有落盘到 `editing/drafts/`；只在进程内，TTL 回收。
- SSE 端点是 `/turns/{id}/events/stream`，不是 `/events`；`/events` 是轮询。
- `director_plan.json` 不是当前产物。
- 冲突后不会自动重放操作，也不会自动合并；只提示重试或丢弃。
- 当前没有独立 Agent 评测集、自动多模态审片、用户偏好持久化。

## 14. 来源

- 编排：`backend/app/agent/orchestrator.py`（`TurnOrchestrator`、`start_turn` 等）
- 循环：`backend/app/agent/loops.py:72`、`:738`
- 协议：`backend/app/agent/protocol.py:16`、`:126`
- 路由：`backend/app/agent/turn_planner.py:20`、`:99`
- 阶段：`backend/app/agent/stages.py:46`、`:471`
- 导演工具：`backend/app/agent/director_tools.py:1252`
- 剪辑工具：`backend/app/agent/editor_tools.py:2330`
- 读工具：`backend/app/agent/read_tools.py:1414`
- 操目录：`backend/app/agent/operation_registry.py:141`
- 草稿/提交：`backend/app/editing/drafts.py:34`、`:545`
- 数据表：`backend/app/agent/models.py:23`
- API：`backend/app/api/routes/agent.py:50`
