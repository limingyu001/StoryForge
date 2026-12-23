> **归档状态：历史审计（归档日期 2026-12-23）**
> 失效原因：本报告基于 2026-12-13 的 HEAD `c8936f5`，其中行号、测试结果（419 passed）与文件结构均已过时；报告多处引用的 `backend/app/rendering/compositor.py`/`TimelineRenderer` 已删除（现为单一 FFmpeg 导出引擎），且其后完成了 SQLite 迁移、统一 Python 运行时、数据目录解耦、无 Key 首启与 Electron 打包。报告中的未修问题未在本轮逐项复核，仅作历史审计记录保留。
> 当前文档：`docs/architecture.md` 与 `docs/research/phase1`–`phase4` 报告。

# StoryForge 代码审查报告

- 审查日期：2026-12-13
- 审查方式：逐文件实读 + 针对性复现脚本 + 合成大文档基准测试
- 代码基线：`main` 分支，工作区干净，当前 HEAD `c8936f5`
- 范围：`backend/app/editing/`、`backend/app/rendering/`、`backend/app/api/routes/editing*.py`、`backend/app/agent/`、`backend/app/services/`（检索 / 视频理解相关）、以及指定的 4 个前端文件
- 不在范围：`node_modules`、`.venv`、已删除的旧 agent 备份、第三方库源码

> 说明：设计稿实际路径是 `docs/director-editor-agent.md`，仓库中不存在 `docs/new-director-editor-agent-design.md`。本报告只以代码为准，不把已删除的旧实现当作现状。

---

## 0. 基线与基准数据

### 0.1 测试基线

命令：

```bash
cd backend
./.venv/Scripts/python.exe -m pytest tests -q
```

结果：

```text
419 passed, 1 skipped, 1 warning in 78.06s (0:01:18)
```

`pytest --collect-only` 收集到 420 条。任务描述中的「491 个测试通过」在当前环境无法复现：
`backend/analysis_engine/tests` 需要 `cv2`，但 `backend/.venv` 中没有安装，且
`analysis_engine/.venv` 中没有 `pytest`。因此本报告把 **419 passed / 1 skipped** 作为回归基线，后续优化按这个基线执行。若 491 包含 analysis_engine 的用例，需要单独在 analysis_engine 的运行环境中执行。

### 0.1.1 部署前提（2026-12-13 修正）

根据项目负责人确认：

- **渲染完全在本机执行**；本机同时运行前端和后端。
- **2 核 2G 服务器只负责在线素材库**，不运行本项目的 FastAPI、渲染器、SQLite/PostgreSQL、向量检索或分析引擎。
- 因此本报告里所有「2G 服务器 OOM」「2 核服务器争抢」的推理已按本机场景重写；本报告的耗时数据来自本地开发机，不代表素材库服务器。

这次修正带来的等级调整：

- 原 P0-1（未鉴权）→ **P2-18**：单机单用户下不构成现实攻击面，但端口一旦被反向代理 / 内网穿透 / 局域网暴露，立刻升级为 P0。
- 原 P0-2（run_id 未按项目隔离）→ **P2-19**：同样是单机场景的纵深防御项，未来多用户或对外暴露时升级为 P0。
- 原 P0-3（scale=10 可能 OOM）→ **P1-13**：本机内存通常更大，但 8 GB 笔记本、多轨关键帧、4K 输出仍有 OOM/长时间卡死风险。

**当前按此部署前提没有 P0 级问题。**

### 0.2 性能基准方法

在本机开发环境（Windows、SQLite、临时 storage）构造 1.5 MB / 1214 个片段 / 20 个素材的合法工程文档，测量：

| 操作 | 耗时 |
| --- | --- |
| `ensure_document`（冷启动后首次） | 0.16–0.18 s |
| `ensure_document`（warm） | 26–34 ms |
| `add_marker`（一次正式写入） | 106–160 ms |
| `apply_draft_operations`（一次 agent 工具写入） | 71–102 ms |
| `model_dump(mode="json")`（整文档） | 4–6 ms |
| `diff_documents`（整文档，只改 1 个字段） | 21–25 ms |
| `validate_document(include_warnings=True)` | 9–12 ms |
| `validate_document(include_warnings=False)` | 2 ms |
| `transition_handles` × 600 个片段 / 599 个转场 | **4.17 s** |

这些数字用于后续优化前后对比；本次只做审查，没有改代码。

---

## 1. P0（会崩 / 会丢数据 / 安全漏洞）

**按 2026-12-13 确认的部署前提（渲染与前后端全部在本机，2C2G 只跑在线素材库），当前无 P0。**

原 P0 条目已按新前提降级并保留在本报告其他章节：

- 未鉴权 API → P2-18（本机端口若被暴露则升回 P0）
- 分析结果 run_id 未按项目隔离 → P2-19（未来多用户 / 暴露端口时升回 P0）
- 渲染 scale=10 的 OOM 风险 → P1-13（本机内存 / 性能问题）

---

## 2. P1（性能瓶颈 / 逻辑错误 / 并发问题）

### P1-1 幂等重发会永久占用项目级 agent 锁，之后所有 turn 都返回 409

**位置**
- `backend/app/agent/orchestrator.py:118-139`（`start_turn`）
- 对照：`backend/app/agent/orchestrator.py:303-309`（`_run_job` 的 `finally` 才释放）

**问题**

```python
with self._lock:
    if project.id in self._active:
        raise AgentTurnBusyError(...)
    self._active.add(project.id)
try:
    message = ...
    if message is not None:
        ...
        if turn_id:
            job = self.store.get_job(db, project.id, str(turn_id))
            return job, True          # ← 直接 return，没有释放 _active
    ...
except Exception:
    with self._lock:
        self._active.discard(project.id)
    raise
```

只要客户端带 `client_message_id` 重发一条已经完成的消息，`start_turn` 就会在 `try` 里直接返回重复 turn，`_active` 永远不会被清理。之后该项目调用 `POST /messages` 都会命中 `AgentTurnBusyError`，直到进程重启。

已复现：

```text
duplicate: True active set after duplicate return: {'project_x'}
second turn blocked: AgentTurnBusyError AGENT_TURN_BUSY
```

**复现方式**：构造一个返回已有 message 的 FakeStore，调用 `start_turn`，再调用一次。

**修复建议**

- 把重复消息检查放在 `_active.add` 之前，或者在重复返回的分支里 `self._active.discard(project.id)`；
- 更稳妥：用 `try/finally` 包住整个「注册活动项目」的过程，只在真正提交后台任务后把所有权交给 `_run_job`；可用一个 `handed_off` 标志区分；
- 补一个单元测试：重复 `client_message_id` 返回 duplicate，随后同一项目可以再次开始新 turn。

**验证**

- 新增上述回归测试；
- 现有 `tests/test_agent_api.py` / `test_agent_orchestrator.py` 全部通过。

---

### P1-2 带效果的片段/字幕无法分割：右半段与左半段共享同一个 `EffectInstance.id`

**位置**
- `backend/app/editing/timeline.py:1067`（`_split_text_locked`）
- `backend/app/editing/timeline.py:1229`（`_split_clip_member`）
- `backend/app/editing/validation.py:413-421`（效果 ID 全局注册）

**问题**

```python
effects=list(item.effects),   # 浅拷贝列表，元素仍是同一个 EffectInstance 对象
```

分割后左右两段拥有同一组 `fx_...` ID。最终 `validate_document` 把效果 ID 注册到全局 `all_ids`：

```python
for effect in item.effects:
    register(effect.id, "效果")
```

于是第二次注册触发「效果 ID 重复」，整个分割写入被拒绝。已复现（片段先 `add_effect` 再 `split`）：

```text
SPLIT FAILED EditingValidationError ['效果 ID 重复：fx_...'] 工程文档校验失败
```

影响：

- 时间线上任何已加滤镜/调色/透明度效果的片段，用户或 agent 都无法分割；
- 联动的 A/V 片段分割同样失败（音频段若有 audio 效果也会失败）；
- 错误信息只写「效果 ID 重复」，用户无法理解原因。

**修复建议**

- 给右半段克隆效果并分配新 ID，例如复用 `_clone_effects`：
  ```python
  effects=self._clone_effects(item.effects, target=track_type_for(split_track))
  ```
  或显式 `EffectInstance(id=new_id("fx"), type=..., params=deepcopy(...))`；
- 左半段保留原 ID（无损）；
- 补测试：`add_item → add_effect(两三个效果) → split_item`，断言两段效果 ID 不同且效果参数一致。

**验证**

- 上述测试通过，两段都能单独 `update_effect`，互不影响。

---

### P1-3 `move_item_to_track` 不处理联动组，移动视频片段后音频留在原位置

**位置**
- `backend/app/editing/tracks.py:133-190`（`_apply_move_item_to_track`）
- 对照：`backend/app/editing/timeline.py:896-945`（`update_item` 的 linked 处理）

**问题**

```python
if target.id != source_track.id:
    source_track.items = [entry for entry in source_track.items if entry.id != item.id]
    target.items.append(item)
item.timeline_start_ms = candidate.timeline_start_ms
```

它只移动目标片段，没有像 `update_item(linked=True)` 或 `batch_move_items` 那样同步联动成员。已复现：

```text
before: video start 20000 audio start 20000
after:  video start 25000 audio start 20000
validate_sequence -> valid True
```

也就是说，移动后画面和原声相差 5 秒，文档仍然「合法」，用户会得到音画不同步但没有任何错误提示。前端拖拽路径会额外发 `followupMoves`，但直接调用 API、agent 的 `move_item_to_track`、或其他客户端不会。

**修复建议**

- 在 `_apply_move_item_to_track` 中：
  - 如果 `item.linked_group_id` 存在，计算 `start_delta`，对同组其他成员做同样的时间线平移；
  - 或者直接拒绝「单独移动联动成员」，要求调用方使用 `batch-move` / `update_item linked=true`；
- 补测试：建立联动组后移动视频，断言音频 start 同步变化，或断言返回 422 并提示使用联动移动。

**验证**

- 新测试通过；现有 `test_editing_linked.py` 通过。

---

### P1-4 每次正式写入做两次整文档 JSON 序列化 + 一次全量 diff + 全量 warnings

**位置**
- `backend/app/editing/core.py:680-698`（`_finalize`）
- `backend/app/editing/store.py:169-180`（`write` 内部 `json.dumps(..., indent=2)`）
- `backend/app/editing/change_log.py:28-74`（`diff_documents`）
- `backend/app/editing/change_log.py:58-70`（列表按下标比较）
- `backend/app/agent/drafts.py:499-541`、`backend/app/agent/drafts.py:604-654`（草稿每一步 / checkpoint）

**问题**

一次普通写入（例如 `add_marker`）会执行：

1. `validate_document(...)` 默认 `include_warnings=True`，遍历所有素材、片段、字幕并做文件状态检查；
2. `store.write` 中 `json.dumps(document.model_dump(...), indent=2)`（第一次整文档序列化）；
3. `after = document.model_dump(mode="json")`（第二次整文档序列化）；
4. `diff_documents(before, after)` 对整篇文档逐层比较（列表按下标比较，耗时随片段数线性增长）；
5. 写入 undo 文件 + `.bak` 文件。

实际测量（1.5 MB / 1214 片段）：

```text
add_marker write        106–160 ms
diff_documents          21–25 ms
model_dump              4–6 ms
validate warnings=True  9–12 ms（warnings=False 仅 2 ms）
```

profile 还显示，一次写入中 `json.dumps` 占 store.write 的绝大部分，且对同一文档调用了两次。agent 草稿路径每一步还会再 `deepcopy` 一次文档、再做一次 diff，实测 71–102 ms/工具调用。一个 100 步的剪辑回合，仅这部分就是 7–10 秒；文档越大线性增长。

**修复建议**

- `store.write` 接受已序列化的 bytes / str，避免 `_finalize` 再 dump 一遍；
- `_finalize` 使用 `include_warnings=False`，warnings 在 `ensure_document` / projection 中统一生成一次；
- diff 只对本次操作涉及的对象 / 路径计算（工具层已经知道 `created_items` / `updated_items` / `deleted_item_ids`），而不是整篇文档；
- 草稿步骤使用 `compute_diff=False`，并用操作结果判断 `no_change`（当前已经有 `operation_log`）；
- 如果要保留可读的 `indent=2`，可以先写紧凑 JSON 再格式化，或把 undo/backup 直接复制字节。

**验证**

- 同一 1.5 MB 文档的 `add_marker` 从 ~110 ms 降到 <40 ms；
- `apply_draft_operations` 从 ~80 ms 降到 <30 ms；
- 419 个用例通过；
- change log 的 paths/old/new 内容与优化前等价（用现有冲突/变更流测试校验）。

---

### P1-5 音频转场余量查询是 O(片段 × 转场 × 片段)，600 片段耗时 4.2 秒

**位置**
- `backend/app/rendering/compositor.py:882-902`（`TimelineRenderer.transition_handles`）
- 调用点：`backend/app/rendering/compositor.py:928`

**问题**

```python
def transition_handles(self, track, item):
    for transition in self.transitions_by_track.get(track.id, ()):
        start, end = _transition_window(
            transition,
            next(
                (
                    candidate.timeline_start_ms
                    for candidate in track.items
                    if isinstance(candidate, ClipItem)
                    and candidate.id == transition.to_item_id
                ),
                0,
            ),
        )
        ...
```

每个 item 都重新遍历该轨所有 transition，并在 transition 内部线性扫描 `track.items` 找 `to_item`。`render_audio` 对每个音频 item 调用一次，总复杂度约为 `O(N_items × N_transitions × N_items)`。

实测（600 个片段 + 599 个转场）：

```text
transition_handles x600 with 599 transitions: 4.168 s
```

这还只是余量计算，不含解码和混音。片段数再翻倍会到十几秒甚至分钟级。

**修复建议**

- 在 `TimelineRenderer.__init__` 里预建 `item_start_ms: dict[item_id, int]`，`transition_handles` 直接查表，复杂度降到 `O(items × transitions)`；
- 更好的做法：预建 `handles_by_item: dict[item_id, (left, right)]`，在构造时一次性算完，`render_audio` 直接读取；
- 补性能回归基准（不要求进单测，可在 `scripts/` 下留一个可重复的 bench）。

**验证**

- 同一 600/599 输入下 `transition_handles` 总耗时 <10 ms；
- 现有音频/转场导出测试通过，导出的音频样本与优化前一致（可用 sha256 或 RMS 对比）。

---

### P1-6 `render_audio` 对部分区间也解码整段素材，并一次性分配整条时间线的混音缓冲

**位置**
- `backend/app/rendering/compositor.py:904-1028`（`render_audio`）
- `backend/app/rendering/compositor.py:914-918`（mix 分配）
- `backend/app/rendering/compositor.py:942-948`（`decode_audio` 整段解码）
- `backend/app/rendering/media.py:157-202`（`decode_audio` 使用 `capture_output=True`）

**问题**

```python
total_samples = max(1, int(round(duration_ms / 1000 * self.sample_rate)))
mix = np.zeros((total_samples, 2), dtype=np.float32)
...
samples = decode_audio(
    path,
    start_ms=source_start,
    duration_ms=decode_duration,   # 整段 clip，而不是与导出区间相交的部分
    ...
)
```

1. 混音缓冲固定为「导出区间时长 × 48 kHz × 2 声道 × float32」：1 小时 = 1.38 GB，30 分钟 = 691 MB。本机 8–16 GB 内存下，整段解码 + 复制 + 混音缓冲会占用数 GB，长 BGM 的部分导出仍有 OOM / swap 风险。
2. `decode_duration = source_end - source_start` 是整个 clip 的源区间。即使只导出中间 5 秒，只要一个 BGM clip 覆盖整条时间线，也会把整段 1 小时音频解码到内存：
   - `decode_audio` 的 `capture_output=True` 先拿到完整 `bytes`；
   - `np.frombuffer(...).astype(..., copy=True)` 再复制一份；
   - 仅这一步就约 2 × 1.38 GB。
3. 转场余量、`output_samples` 也按整段 clip 计算，之后才用 `skip` 丢掉区间外的样本，白白消耗 CPU 和内存。

**修复建议**

- `render_audio` 接受 `start_ms/end_ms`，对每个 clip 计算与导出区间的交集，只解码交集 + 余量；
- 混音缓冲改为按块（例如 5–10 秒）流式写入 WAV，而不是一次性 `np.zeros(total_samples)`；
- `decode_audio` 改为流式读取（Popen + 分块 `read`），或至少对「整段 BGM」设置长度上限并分块处理；
- 导出既然在本机执行，建议限制为单任务并给出内存预算。

**验证**

- 导出 1 小时时间线的第 3595–3600 秒：进程 RSS 峰值 <300 MB，输出 5 秒 WAV 与优化前逐样本一致（允许浮点误差）；
- 全量导出 10 分钟时间线 RSS 峰值显著下降；
- 现有 `test_render_*` / 音频测试通过。

---

### P1-7 前端时间线在播放头每 30 ms 更新时整组件重渲染，`itemClass` 还是 O(n²)

**位置**
- `frontend/src/components/editor/TimelineCanvas.vue:332`（`playheadX`）
- `frontend/src/components/editor/TimelineCanvas.vue:480-493`（`itemClass`）
- `frontend/src/components/editor/TimelineCanvas.vue:1761-1767`（播放头模板）
- `frontend/src/composables/useTimelinePlayer.ts:863-868`（`emitPlayhead` 每 30 ms 一次）
- `frontend/src/components/editor/TimelineCanvas.vue:1690-1740`（每个片段都调用 `itemClass` / `clipThumbnail` / `itemWarning`）

**问题**

`playheadMs` 通过 prop 传入，模板中 `playheadX` 依赖它：

```ts
const playheadX = computed(() => msToPx(props.playheadMs, props.pxPerSecond))
```

Vue 的 render effect 依赖 `playheadX`，因此每次播放头更新都会重新执行整个组件 render：所有轨道、所有片段的 v-for 都会重新求值，`itemClass` 每个片段执行一次：

```ts
'clip--audio': item.kind === 'clip' && props.sequence.tracks.some(
  (track) => track.type === 'audio' && track.items.some((entry) => entry.id === item.id),
),
```

对 600 个片段、2 条轨道，这大约每次 render 做 60 万次 `some` 迭代；播放时 ~33 次/秒。`clipThumbnail`、`clipWaveform`、`itemWarning` 也都在模板里被调用两次/多次。素材多、轨道多时，播放会明显掉帧，低配机器上甚至卡顿。

**修复建议**

- 把播放头拆成独立子组件，只在子组件内读取 `playheadMs`，避免整个时间线 render；
- 或者不用 prop 驱动播放头 DOM，改为 `ref` + `transform: translateX(...)` 直接更新（`requestAnimationFrame` 中写 style）；
- 把 `item.id → track.type`、`audioItemIds`、`selectedItemId` 等预计算成 `computed` 的 Set/Map，`itemClass` 只查表；
- `clipThumbnail` / `clipWaveform` / `itemWarning` 在模板里只调用一次（用 computed 或 v-bind 结果），或在父层预生成 style；
- 用 Vue DevTools 或 Performance 面板验证播放时不再触发整棵 v-for 的 patch。

**验证**

- 600 片段工程播放 10 秒，Chrome Performance 中主线程帧预算 <16 ms；
- 播放头移动时实际被 patch 的组件数量从「整个 TimelineCanvas」降为「播放头子组件」。

---

### P1-8 前端修剪速度/速度曲线片段时，把时间线毫秒当成源毫秒

**位置**
- `frontend/src/components/editor/TimelineCanvas.vue:1206-1223`（trim-left 边界）
- `frontend/src/components/editor/TimelineCanvas.vue:1224-1243`（trim-right 边界）
- `frontend/src/components/editor/TimelineCanvas.vue:1330-1342`（ghost）
- `frontend/src/components/editor/TimelineCanvas.vue:1410-1441`（emit）

**问题**

```ts
inMs: isClipItem(state.item) ? state.originIn + delta : undefined,
...
outMs: state.originOut + delta,
```

`delta` 是时间线上的毫秒位移，但 `source_in_ms` / `source_out_ms` 是素材时间。对 `speed != 1` 的片段，正确关系是：

```text
source_delta = timeline_delta × speed × curve_factor
```

当前代码直接相加，导致：

- `speed=2` 的片段向右拖右边缘 1000 ms：ghost 显示 +1000 ms，实际只增加 500 ms 时长，留下 500 ms 空隙；
- 向左拖左边缘 1000 ms：实际只增加 500 ms 时长，但起点前移 1000 ms，片段尾部会侵入后一个片段，触发后端重叠错误或产生非预期结果；
- 速度曲线片段更严重，`delta` 与源时间是非线性映射。

同时 `minDelta`/`maxDelta` 里也把 `source.in_ms`、`assetDuration - originOut` 直接与时间线 delta 比较，边界判断同样错误。

**修复建议**

- 对于常量速度：`sourceDelta = timelineDelta * item.speed`；
- 对于速度曲线：用 `curveProgress` / `timelineLocalMs` 在「新时间线位置」和源位置之间做映射，而不是线性相加；
- 边界计算统一在时间线空间里完成，再转换成源空间；
- 补一个前端单测（或 e2e）：speed=2 的片段向右拖 1 秒，ghost 与保存后的 `duration_ms` 一致，且不重叠。

**验证**

- 上述 e2e 用例通过；
- 手动验证 0.5× / 2× / 带速度曲线的片段左右修剪，ghost 与最终时间线一致。

---

### P1-9 读取工程时在项目锁内同步执行 ffprobe，最坏阻塞 60 秒且失败会每次重试

**位置**
- `backend/app/editing/core.py:344-351`（`_load_or_bootstrap_locked` 中的 `sync_assets`）
- `backend/app/editing/core.py:436-440`（`ensure_document` 持锁）
- `backend/app/editing/bootstrap.py:324-334`（`_refresh_asset` 对没有时长的视频重新探测）
- `backend/app/editing/media_probe.py:30-50`（`subprocess.run`，`timeout=60`）
- `backend/app/editing/store.py:59-69`（锁超时 5 秒）

**问题**

`ensure_document` 在 `with self.store.lock(project.id)` 内调用 `_load_or_bootstrap_locked`，后者会 `sync_assets`。对于「视频素材还没有 `probe.duration_ms`」的情况，`_refresh_asset` 会同步调用 ffprobe：

```python
probe_duration_ms = (
    existing_probe
    if existing_probe is not None
    else _probe_duration_ms(media_path, ffprobe_bin)
)
```

`probe_media_file` 的 `subprocess.run(..., timeout=60)`。影响：

- 一个损坏/网络盘/大文件可以让 `GET /editing` 持有项目锁最多 60 秒；
- 其他编辑请求 5 秒锁超时，返回 `EDITING_PROJECT_BUSY`；
- 如果 ffprobe 持续失败，`probe.duration_ms` 仍是 `None`，**每次读取都会重新探测**；
- 这只是读接口，用户刷新页面就可能反复触发。

**修复建议**

- 探测移出项目锁：先在无锁状态探测，再拿锁写回；
- 对探测失败做短期缓存/负缓存（例如在 MediaFile 或内存里记录 `probe_failed_at`，TTL 10 分钟）；
- 给 `_probe_duration_ms` 缩短超时（例如 10 秒），并在后台任务中补探；
- `ensure_document` 的读路径可以先用已有缓存返回，不同步探测。

**验证**

- 用一个 ffprobe 会超时的文件，`GET /editing` 在 1 秒内返回（带 warning），编辑请求不再 409；
- 正常素材的探测行为不变；
- 现有 bootstrap/asset 测试通过。

---

### P1-10 SSE 事件流在事件循环里执行同步 SQLAlchemy 查询

**位置**
- `backend/app/api/routes/agent.py:211-268`（`stream_events`）

**问题**

```python
async def generator():
    while True:
        ...
        with orchestrator.session_factory() as event_db:
            job = event_db.get(DirectorJob, turn_id)
            rows = store.list_events(event_db, turn_id, since_seq=cursor, limit=500)
        ...
        await asyncio.sleep(poll)
```

`asyncio` 生成器运行在事件循环线程里，但 `event_db.get` / `list_events` 是同步阻塞 I/O。每个 SSE 连接每 0.4 秒阻塞一次事件循环（默认 `agent_event_poll_seconds=0.4`）。多个前端连接时，所有 HTTP 请求都会排队等这些查询；在本机上也会放大尾延迟，只是单用户场景影响较小。

**修复建议**

- 改成同步生成器 `def generator()`，让 FastAPI 通过 `iterate_in_threadpool` 执行（Starlette 原生支持）；
- 或把 DB 查询放进 `run_in_threadpool` / `anyio.to_thread.run_sync`；
- 也可以改为「事件写入时 pub/sub + 一个共享的阻塞读取线程」。

**验证**

- 10 个并发 SSE 连接下，普通 `GET /api/projects` P95 延迟不随连接数线性上升；
- 事件推送延迟和终止行为不变。

---

### P1-11 `replace_clip_source` 会丢掉联动音频的淡入淡出/音量包络，并删除相邻转场

**位置**
- `backend/app/agent/editor_tools.py:2001-2112`（`_replace_clip_source`）
- `backend/app/editing/timeline.py:1293-1378`（`delete_item` 对联动组和转场的处理）
- `backend/app/editing/timeline.py:366-423`（`link_audio` 新建音频时 fade/envelope 默认值）

**问题**

`_replace_clip_source` 的实现是「删除旧 item + 新建 item」：

```python
operations = _parse_operations([
    {"op": "delete_item", "item_id": item_id, "payload": {"mode": "lift"}},
    {"op": "add_item", "local_id": "replacement", "payload": payload},
])
```

- 如果旧片段在 A/V 联动组里，`delete_item` 会删除整个组（视频 + 音频）；
- 新视频通过 `link_audio` 重建音频，但 `_add_clip_locked` 创建的音频片段 `fade_in_ms=0`、`fade_out_ms=0`、`audio_envelope=None`，旧音频上的手动调音/闪避全部丢失；
- `delete_item` 会删除所有引用旧 item 的转场（只打 warning），新 item 不会恢复；
- 工具返回的 summary 却写着「保留时间线位置、效果和联动」。

效果（effects）会被 `preserve_effects` 克隆，但音频控制没有；这是一个 agent 主动删除数据的行为。

**修复建议**

- 优先实现「原地替换 source」的原子操作，保留 item id、linked_group_id、effects、fade/envelope 和转场；
- 如果只能 delete+add：
  - 在删除前抓取旧联动音频的 `fade_in_ms` / `fade_out_ms` / `audio_envelope`，新建音频后写回；
  - 记录并恢复相邻转场（from/to 映射到新 item），或在 summary 中明确「转场已删除」；
- 补测试：带联动音频闪避和转场的片段执行 `replace_clip_source`，断言音频控制与转场保留。

**验证**

- 新测试通过；
- 现有 `replace_clip_source` 相关 agent 测试通过。

---

### P1-12 渲染任务没有并发上限，连续提交多个导出会争抢本机内存/CPU

**位置**
- `backend/app/rendering/service.py:51-176`（`RenderService.start` 每次 `threading.Thread(...).start()`）
- `backend/app/api/routes/editing_renders.py:36-77`（每个请求都可以启动一个渲染）

**问题**

`RenderService.active` 只用于状态判断，没有拒绝新任务；每个 `POST /renders` 都会启动一个 daemon 线程，线程内再起 ffmpeg 编码器、多个解码器、整段混音缓冲。假设两个 1080p 导出同时运行：

- 视频帧 RGBA 画布 1920×1080×4 ≈ 8 MB/帧，每帧多个中间图层；
- 音频混音缓冲可达数百 MB；
- 两个线程 + ffmpeg 子进程在本机上会争抢内存/CPU；低内存笔记本上很容易 OOM，即使内存足够，两个导出也会互相拖慢。

**修复建议**

- 引入渲染队列和并发上限（例如默认 1，可配置）；
- 超出时任务状态为 `queued`，由单个 worker 串行执行；
- 在 `RenderService.start` 里直接返回 429/409 或排队的 job；
- 对低内存环境限制输出分辨率/时长。

**验证**

- 连续提交 3 个渲染，最多 1 个 `running`，其余 `queued`；
- RSS 峰值不超过设定预算；
- 现有渲染任务状态测试通过。

---

### P1-13（原 P0-3）渲染器允许 `scale` 到 10，单帧可分配约 0.8 GB 图像

**位置**
- `backend/app/editing/schema.py:271-276`（`ItemTransform.scale` 上限 `10.0`）
- `backend/app/rendering/compositor.py:148-163`（`_zoom_image`）
- `backend/app/rendering/compositor.py:374-391`（`_apply_transform` 缩放分支）

**问题**

```python
class ItemTransform(EditingModel):
    ...
    scale: float = Field(default=1.0, ge=0.01, le=10.0)
```

```python
def _zoom_image(image, scale, width, height):
    resized = image.resize(
        (max(1, int(width * scale)), max(1, int(height * scale))),
        Image.Resampling.BICUBIC,
    )
    canvas = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    ...
```

当 `scale = 10`、输出 1920×1080 时，`resized` 是 19200×10800 RGBA：

```text
19200 × 10800 × 4 bytes ≈ 829 MB（单层、单帧）
```

这还没有算旋转分支的 `expand=True`、`canvas`、PIL 内部临时缓冲和多个视频轨同时渲染。渲染在本机执行：8 GB 内存的笔记本上，多轨同时带高 scale 关键帧就可能触发 `MemoryError`；16 GB 以上机器内存通常够，但 19200×10800 的 bicubic resize 本身非常慢，导出会卡住。只要有一个片段带 `scale: 10` 的关键帧（模型/用户都可能写出来），这仍然是一个需要处理的本机稳定性 / 性能问题，因此记为 **P1**。

**修复建议**

- 渲染层对实际图像尺寸设硬上限：例如 `min(width * scale, 2 * width)`，超出部分用裁剪/降采样替代；或者先把源图缩到目标分辨率，再在目标画布上做 scale，而不是先放大整图。
- `scale` 的 schema 上限可保留（剪辑语义），但渲染器必须有独立的资源上限。
- 旋转分支同理：先按目标画布大小预缩放，再旋转。

**验证**

- 构造 `scale=10` 的片段导出 1 帧，进程 RSS 峰值不超过设定值（例如 300 MB），不抛 `MemoryError`；
- 正常 `scale=1.0/1.5` 的导出画面与现有测试一致。

---

## 3. P2（重复代码 / 可读性 / 小优化）

### P2-1 缓动函数在 4 个后端文件和 2 个前端文件里各写一遍

**位置**
- `backend/app/editing/schema.py:333-343`（`_ease_speed`）
- `backend/app/editing/animation.py:19-29`（`apply_easing`）
- `backend/app/editing/audio_controls.py:14-24`（`_ease`）
- `backend/app/rendering/audio_envelope.py:24-49`（`_ease_scalar` / `_ease_array`）
- `frontend/src/utils/speedCurve.ts:21-32`（`applySpeedEasing`）
- `frontend/src/utils/audioEnvelope.ts`（同类实现）

**问题**：同一个三次缓动公式有 5 份以上实现；任何一处修改（例如新增 easing 类型）都要同步所有副本，否则预览、导出、关键帧、音量包络会不一致。建议抽一个共享的 `easing.py`（后端）和一个前端 `easing.ts`，并用一个跨端测试固定数值。

**验证**：对 `linear/ease_in/ease_out/ease_in_out` 在 0/0.25/0.5/0.75/1 上比较所有调用方输出一致。

---

### P2-2 每次写入都计算全量 warnings，且 markers 的时长计算是 O(markers × items)

**位置**
- `backend/app/editing/core.py:680-684`（`validate_document` 默认 `include_warnings=True`）
- `backend/app/editing/validation.py:626-647`（每个 asset 做 `is_file()`）
- `backend/app/editing/validation.py:832-838`（每个 marker 重新计算整条序列时长）

**问题**

`_finalize` 需要的是「写入是否合法」，但当前也收集了整篇文档的 warning，并对每个素材做文件状态检查。客户端的变更只影响少量片段，却返回整篇文档的警告列表；agent 每一步工具调用也会拿到一堆无关 warning。marker 循环内的 `max(item_timeline_end_ms(...))` 让复杂度从 O(items+markers) 变成 O(markers×items)。

**修复建议**：
- 写入路径使用 `include_warnings=False`；
- 读取投影 / brief 再统一收集一次；
- 序列时长算一次，marker 循环复用。

**验证**：warning 内容与优化前一致（读取接口）；写入耗时下降；现有校验测试通过。

---

### P2-3 `diff_documents` 按下标比较数组，插入/删除片段会生成巨量 diff

**位置**
- `backend/app/editing/change_log.py:58-70`

**问题**

```python
if isinstance(before, list) and isinstance(after, list):
    common = min(len(before), len(after))
    for index in range(common):
        _diff(before[index], after[index], _join(path, index), ops, changed)
```

在数组头部插入/删除一个片段会导致后续所有片段逐个字段比较，产生大量 `replace`/`add`/`remove` 记录。对 1000 个片段的轨道，一次插入可能生成上万条 diff，写入 `changes.jsonl` 并拖慢冲突解析。当前 `_diff` 每次写入还会对整篇文档执行，进一步放大。

**修复建议**：
- 数组按稳定 ID 或 `(id, start_ms)` 做 LCS/对齐，而不是纯下标；
- 或限制 change log 的 ops 数量（已有 200 条 `changed` 上限但 `ops` 没有）；
- 重大操作只记录摘要（operation + ids），详细 diff 按需计算。

**验证**：在 1000 片段轨道头部插入一个片段，生成的 ops 数量从 O(n) 降到 O(1)；`/changes` 输出仍可让前端高亮变更。

---

### P2-4 素材卡 / embedding 缓存存在 N+1 查询

**位置**
- `backend/app/agent/read_tools.py:239-245`（每张卡调用 `_analysis_payload`）
- `backend/app/api/routes/analysis.py:297-303`（每个 asset 一次 `_active_run` + 一次 `get_document_payload`）
- `backend/app/services/embedding_service.py:287-310`（每个文本一次 `db.get`）

**问题**：50 个素材的 cards 接口会产生 100+ 次 SQL；一次 ingest 2000 个 chunk 的 embedding cache 写入会产生约 2000 次 `SELECT`。在本机低配环境下，这些都会放大延迟。

**修复建议**：
- 批量查询 `AnalysisRun`（按 media_id in ...）和 `AnalysisDocument`；
- `_store_cache` 用 `select` 批量取已存在 key，再 `bulk_save_objects` / `insertmanyvalues`；
- 对 cards 结果做短期缓存（按 project revision）。

**验证**：SQL 计数从 N+1 降到固定几次；输出内容不变。

---

### P2-5 LLM 客户端只对传输错误重试一次，429/5xx 直接失败整个 turn

**位置**
- `backend/app/agent/llm.py:116-159`

**问题**

```python
except (httpx.TimeoutException, httpx.TransportError) as exc:
    last_error = exc
    if not transport_retried:
        transport_retried = True
        time.sleep(1.0)
        continue
    break
if response.status_code >= 400:
    if modes and response.status_code in {400, 422}:
        modes.pop(0)
        continue
    raise AgentLLMError(...)
```

429（限流）、500/502/503（上游抖动）都会立即抛错，`BaseLoop.run` 直接返回 failed，用户需要重新发消息。云端 LLM 在高峰期很常见。

**修复建议**：对 408/429/5xx 做指数退避重试（例如最多 3 次，尊重 `Retry-After`），并把重试事件写入 `agent.llm.retry` 事件。

**验证**：mock 429 两次后返回 200，turn 成功并记录 retry 事件；现有 LLM 测试通过。

---

### P2-6 对 `awaiting_user` 的 turn 调用 cancel 不会真正取消

**位置**
- `backend/app/agent/orchestrator.py:187-205`（`cancel`）
- `backend/app/agent/store.py:27-33`（TERMINAL_TURN_STATES 不含 `awaiting_user`）

**问题**

`cancel` 只对终态做早退；`awaiting_user` 不是终态，于是它设置 `cancel_requested=True` 并写入 `turn.cancel_requested` 事件，但没有任何线程会再检查这个 job（它已经在等待用户回答）。job 状态保持 `awaiting_user`，UI 会一直显示「等待回答」，取消按钮无效。

**修复建议**：对 `awaiting_user` 直接 `finish_job(status="cancelled")`，并清空 session 的 pending question / active_draft_id。

**验证**：对 awaiting_user turn 调用 cancel，返回 status=cancelled，后续 answer 返回 409。

---

### P2-7 可以创建时间线时长为 0 的 clip

**位置**
- `backend/app/editing/timeline.py:286-294`（`_add_clip_locked` 计算 `item_duration`，未校验 >0）
- `backend/app/editing/validation.py:423-444`（clip 的校验没有检查时间线时长）

**问题**

```python
item_duration = int(((source_out - source_in) / max(0.1, speed * area)) + 0.5)
```

当 `source_out - source_in` 很小且 `speed * area` 很大时（例如 1 ms / 4× / 10× 曲线），结果四舍五入为 0。已复现：

```text
ADDED zero-duration clip; source range 1ms, speed 4.0
validate_sequence -> valid True
```

这种片段不可见、不可操作，但会占用轨道；渲染器 `clip_at` 永远不会命中它，后续 `timeline` 逻辑可能把它当作 0 长区间造成重叠判断混乱。

**修复建议**：在 `_add_clip_locked` 和 `plan_apply._build_clip` 中要求 `item_duration >= 1 帧`（和 `_update_clip_locked` / `_split_clip_member` 一致），否则返回 `EditingTimeRangeError`；validation 也补一条 clip 时长 >0 的硬校验。

**验证**：上述构造返回 422；现有 split/update 测试通过。

---

### P2-8 `verify_instruction` 的「参数键」校验是空循环，不会报错

**位置**
- `backend/app/agent/instruction.py:648-675`

**问题**

```python
for key, value in params.items():
    if key in {...}:
        continue
    if key in item_before and item_before[key] != item_after[key]:
        continue
```

循环体没有 `else` / `issues.append`，因此参数与结果不一致时不会产生任何 issue。当前只靠「item 是否有任意字段变化」判断，可能把「改了别的字段」误判成指令成功。

**修复建议**：明确每个参数对应的 after 字段并比较；或把 verification 简化为只检查 `expected_outcome` 和 changed 字段，删除这段死代码。

**验证**：构造一个「指令要求 opacity=0.5，编辑却改了 scale」的用例，verification 应返回 issue。

---

### P2-9 ripple 语义在单删和批量删之间不一致

**位置**
- `backend/app/editing/timeline.py:1340-1366`（单删的 ripple）
- `backend/app/editing/timeline.py:1575-1600`（批量删的 ripple）

**问题**：单删 `ripple_scope="all_tracks"` 会对所有轨道平移（即使该轨道没有删除项，也按 primary duration 平移）；批量删的 `all_tracks` 只处理「有删除项的轨道」，其他轨道不动。同名参数在两条路径上行为不同，agent 和 UI 会得到不同结果。

**修复建议**：抽一个统一的 `_ripple_delete` helper，明确 `all_tracks` 的定义（是「所有轨道」还是「所有被删片段所在轨道」），两条路径共用。

**验证**：同一组删除在单删/批量删下结果一致。

---

### P2-10 部分写接口缺少 idempotency_key，重试会重复创建数据

**位置**
- `backend/app/editing/versions.py:34-60`（`create_version`）
- `backend/app/editing/versions.py:77-105`（`create_checkpoint`）
- `backend/app/api/routes/editing_tts.py:24-55`（TTS）
- `backend/app/api/routes/editing_renders.py:36-77`（渲染任务）

**问题**：网络重试或用户双击会创建两个版本/检查点、两段 TTS 音频（并产生云端费用）、两个渲染任务。版本/检查点还有 index revision，但请求本身没有幂等键。TTS 尤其值得处理，因为每次都会调用付费云端 API。

**修复建议**：为这些请求增加 `idempotency_key`，在项目锁内用现有 `IdempotencyLedger` 记录；渲染任务可以用客户端 job key。

**验证**：同一 key 连续提交两次，只创建一个版本/音频/渲染任务，第二次返回 replay。

---

### P2-11 删除素材先写文档再删 DB/文件，失败会留下半截状态；删除项目不清理 director_* 表

**位置**
- `backend/app/api/routes/projects.py:128-145`（`delete_media`）
- `backend/app/services/media_service.py:77-126`（`delete_media`）
- `backend/app/services/project_service.py:53-88`（`delete_project`）

**问题**

- `delete_media` 先 `editing_service.remove_media_asset`（写 project.json），再 `media_service.delete_media`（DB + 文件）。如果后者失败，文档里已经没有该 asset，但 MediaFile/文件还在；下次 `sync_assets` 会以新 asset id 重新加回，旧 asset 上的 tags/rating/notes/library 信息丢失。
- `delete_project` 删除 Project/MediaFile/Analysis*，但没有删除 `director_sessions/messages/artifacts/events/jobs`；这些行会永久残留。
- `delete_project` 不检查是否有正在运行的分析/渲染任务，删除目录后后台 worker 可能写失败。

**修复建议**：删除媒体改成 DB 事务 + 文档写入的可回滚流程（或失败时把 asset 写回）；删除项目显式清理五张 director 表并取消/等待活动任务。

**验证**：模拟 DB 删除失败，文档仍保留 asset；删除项目后五张表无残留。

---

### P2-12 预览/导出不一致：渲染音频忽略 solo；ffprobe 不记录 rotation

**位置**
- `backend/app/rendering/compositor.py:907-912`（只过滤 `muted`，没有 `solo`）
- `frontend/src/composables/useTimelinePlayer.ts:774-780`（预览处理了 `solo`）
- `backend/app/editing/media_probe.py:89-97`（`AssetProbe.rotation` 从未赋值）

**问题**：在音频轨 solo 时，预览只播放 solo 轨，导出却混入所有未静音轨；手机竖拍视频的 rotation 元数据不被读取，渲染器按未旋转画面处理，导出方向错误。两者都是「预览/导出不一致」。

**修复建议**：渲染音频前计算 `anySolo` 并跳过非 solo 轨；ffprobe 读取 `stream.side_data_list` / `tags.rotate` 写入 `probe.rotation`，渲染时应用旋转。

**验证**：solo 时导出 WAV 只含 solo 轨；竖拍素材导出方向与浏览器预览一致。

---

### P2-13 超长函数与重复逻辑（可读性）

**位置/函数长度**
- `backend/app/agent/orchestrator.py:311-827`（`TurnOrchestrator._execute`，约 516 行）
- `backend/app/agent/orchestrator.py:1333-1745`（`_run_instruction_turn`，约 412 行）
- `backend/app/editing/validation.py:178-592`（`_collect_errors`，约 414 行）
- `backend/app/agent/director_tools.py:271-505`（`_emit_storyboard`，约 235 行）
- `backend/app/agent/editor_tools.py:874-1049`（`_execute`，约 176 行）

**问题**：以上函数承担了「解析 → 校验 → 状态机 → 事件 → 提交」多个职责，阅读和修改风险高；`_execute` 与 `_run_shot_list_turn` / `_run_instruction_turn` 有大量重复的阶段记录、事件写入和 token 累计代码。

**修复建议**：只做低风险拆分（不改变行为）：
- `_execute` 拆成 `_plan_turn` / `_run_storyboard_flow` / `_finalize_turn`；
- `_collect_errors` 按资产/故事板/序列/转场拆成小函数；
- 抽出通用的 `_emit_stage_event` / `_record_stage_result`。
作为后续单独重构，不混在本次优化里。

**验证**：拆分后 419 个用例通过，事件序列与输出 JSON 不变。

---

### P2-14 `_build_binding` 和部分读工具是嵌套全表扫描

**位置**
- `backend/app/agent/orchestrator.py:2392-2462`（尤其 2446-2450）
- `backend/app/agent/read_tools.py:582-629`（`_find_items` 遍历所有 sequence/track/item）
- `backend/app/agent/read_tools.py:709-726`（`_read_item` 线性查找）

**问题**：`_build_binding` 对每个 beat 的每个 clip_item_id，再遍历所有 track/item 查找时长，最坏 O(beats × clips × items)。读工具每次调用都重新建索引，agent 回合中重复调用会浪费 CPU。当前文档规模下不致命，但和 P1-4 叠加会放大 agent 延迟。

**修复建议**：在 `AgentContext` 或渲染器初始化时建一次 `item_by_id` / `track_by_item` 索引；`build_binding` 直接查表。

**验证**：同一文档下 `_build_binding` 耗时从 O(n²) 降到 O(n)；输出不变。

---

### P2-15 快照文件与索引分两步写，索引写失败会留下孤儿快照

**位置**
- `backend/app/editing/snapshot_store.py:144-197`（`_create` 先写 snapshot 文件，再 `_write_index`）

**问题**：`atomic_write_bytes(target, canonical)` 成功后，如果 `_write_index` 因磁盘满/权限失败，快照文件已存在但索引没有记录，成为孤儿文件；恢复流程也找不到它。反向如果先写索引再写文件，则索引指向不存在的快照，同样危险。当前只影响版本/检查点，不影响 project.json。

**修复建议**：写入失败时清理快照文件；或先写临时索引+文件，最后一次性提交；启动时清理 snapshots 目录中不在索引里的孤儿文件。

**验证**：模拟索引写失败，快照目录不残留新文件；现有版本/检查点测试通过。

---

### P2-16 读路径每次都做整文档 dump + 校验，且 `/editing` 每次都读完整变更日志

**位置**
- `backend/app/editing/core.py:259-369`（`_load_or_bootstrap_locked` 中 `before = document.model_dump(...)`）
- `backend/app/api/routes/editing.py:52-70`（`get_editing_project`）
- `backend/app/editing/change_log.py:134-157`（`_read_all`）
- `backend/app/editing/change_log.py:221-223`（`latest_revision`）

**问题**：`GET /editing` 会：
1. 读取并解析 project.json；
2. 对整文档 `model_dump` 生成 `before`（只为将来可能的 diff）；
3. `validate_document` 全量检查；
4. `sync_assets`；
5. `latest_revision` 读取并解析 changes.jsonl 及最多 5 个轮转文件（单文件上限 10 MB）。

在 1.5 MB 文档上实测 GET 约 30–60 ms，目前可接受；但文档和变更日志增长后会线性变慢。`before` 对纯读请求完全没有必要。

**修复建议**：读路径使用一个不生成 `before`、不校验全量 warnings 的加载函数；`latest_revision` 可以只读最后一个文件末尾（或维护一个轻量 index）；变更流读取设硬上限。

**验证**：`GET /editing` 在 10 MB 文档 / 50 MB change log 下仍保持 <100 ms；返回内容不变。

---

### P2-17 少量魔法数字与生产 `assert`

**位置**
- `backend/app/rendering/compositor.py:310`（`asset_duration - 20`，20 ms 的冻结余量）
- `backend/app/agent/orchestrator.py:2232`（`video_end >= video_target * 0.9`）
- `backend/app/agent/editor_tools.py:1444-1445`（`-12 dB`、`150 ms` 默认值）
- `backend/app/api/routes/editing_common.py:13`（`assert result.sequence is not None`）
- `backend/app/editing/schema.py:884-886`（`+ 0.5` 的取整约定）

**问题**：部分阈值没有命名，散落在业务代码里；`assert` 在 `python -O` 下会被移除，若真的为 None 会变成后续 AttributeError，而不是明确的 500。

**修复建议**：把 20 ms、0.9、默认 duck 参数等提成命名常量；生产路径用显式异常替代 `assert`。这是清理项，不改变行为。

**验证**：测试通过，行为不变。

---

### P2-18（原 P0-1）所有 API 都没有鉴权，且没有项目级资源鉴权

**位置**
- `backend/app/main.py:221-234`（`app.include_router(...)` 全部路由）
- `backend/app/api/deps.py`（没有 `HTTPBearer` / API-Key / 登录依赖）
- `backend/app/api/routes/agent.py:332-418`（草稿读取接口没有 `_require_project`）
- `backend/start-dev.bat:63`（开发服务器绑定 `127.0.0.1`）
- `README.md:27`（明确写着「未实现：多用户/登录/权限」）

**问题**

所有路由都以 `project_id` 为路径参数直接访问，没有身份校验：

```python
# main.py
app.include_router(projects.router, prefix=settings.api_prefix)
app.include_router(editing.router, prefix=settings.api_prefix)
...
app.include_router(agent.router, prefix=settings.api_prefix)
app.include_router(analysis.router, prefix=settings.api_prefix)
```

`CORS` 只限制浏览器来源，不能阻止 curl / 脚本直接调用。任何能访问后端端口的人都可以：

- `GET /api/projects` 枚举全部项目；
- `GET /api/projects/{id}/editing` 读取全部时间线和素材；
- `GET /api/projects/{id}/media/{media_id}/content` 下载原始视频；
- `DELETE /api/projects/{id}` 删除整个项目；
- `POST /api/projects/{id}/agent/sessions/.../messages` 消耗 LLM 费用并修改工程；
- `POST /api/projects/{id}/analysis/start-all` 触发本地 VAD / Ced.cpp 计算。

当前开发脚本绑定 `127.0.0.1`，且按已确认的部署前提，前端、后端、渲染都在本机运行；单机单用户下这属于「已知设计限制」，记为 **P2**。但端口一旦被反向代理、内网穿透、局域网暴露，或者未来支持多用户，这就是一条完整的未授权数据访问链，应立即升级为 **P0**。

**修复建议**

1. 增加一个全局鉴权依赖（静态 API Token 或已有的用户体系），并在 `include_router` 时统一挂载；`/health` 可显式豁免。
2. 所有 `project_id` 路由都在依赖中校验「当前身份拥有该项目」，不要只依赖随机 ID。
3. 草稿读取接口（`get_draft` / `get_draft_project` / `get_draft_brief` / `get_draft_timeline`）补 `_require_project`。
4. 既然部署前提就是「仅本机单用户」，至少：
   - 启动参数强制 `--host 127.0.0.1`；
   - 在 README 和部署脚本中明确禁止对外绑定；
   - 在网关层做来源限制。
   这条按当前前提执行「强制本机 + 文档化」即可；若以后要暴露端口，再补全局 Token。

**验证**

- 无 Token 请求 `GET /api/projects` 返回 401；
- 带错误 Token 返回 401；
- 带正确 Token 访问自己的项目返回 200，访问他人项目返回 404/403；
- 现有 419 个用例在测试环境注入测试身份后仍通过。

---

### P2-19（原 P0-2）分析结果接口只按 `run_id` 查找，没有按项目隔离（IDOR）

**位置**
- `backend/app/api/routes/analysis.py:130-138`（`get_analysis_run`）
- `backend/app/api/routes/analysis.py:152-179`（`get_analysis_detail` / `get_analysis_overall`）
- `backend/app/api/routes/analysis.py:182-193`（`reindex_analysis`）
- `backend/app/services/analysis_service.py:239-243`（`get_run` 只做 `db.get`）

**问题**

这些路由都没有 `project_id`，也没有从 `run` 反查项目并校验权限：

```python
@router.get("/analysis/runs/{run_id}", response_model=AnalysisRunRead)
def get_analysis_run(run_id: str, db: Session = Depends(get_db), ...):
    run = analysis_service.get_run(db, run_id)
    return _to_run_read(run, _media_name(db, run.media_id))
```

`get_analysis_detail` 会返回完整 `analysis_detail.json`（场景、台词、画面描述、关键瞬间）；`reindex_analysis` 允许对任意 run 触发重建索引。单机单用户下这不会形成现实攻击面，因此降级为 **P2（纵深防御）**。但如果未来支持多用户，或者本机端口被局域网/反向代理暴露，只要拿到（或猜到）一个 run_id，就能跨项目读取/重算别人的分析结果。ID 是 `run_` + 12 位随机 hex，猜中概率不高，但会通过日志、分享链接、截图等方式泄露。

**修复建议**

- 路由改成 `GET /projects/{project_id}/analysis/runs/{run_id}`，或保留旧路径但在处理前查询 `run.project_id` 并要求请求方有该项目的访问权限；
- `reindex` 同理；
- 在 `AnalysisService.get_run` 增加可选 `project_id` 参数，避免以后继续漏。

**验证**

- 用项目 A 的 `run_id` 从项目 B 的路径访问返回 404；
- 未授权身份访问返回 401/403；
- 正常项目内的分析详情、重索引行为不变。

---

## 4. 已确认没有问题的安全点

以下项目已逐项检查，未发现可利用问题，记录在此以免重复审查：

- **目录穿越**：`LocalStorageService.get_media_path`、`resolve_project_relative_path`、`resolve_editing_relative_path`、`resolve_analysis_path` 都会 `resolve()` 后检查 `project_dir` 是否在 `parents` 中；项目/媒体/运行/渲染/封面/字体 ID 都有正则约束（`backend/app/storage/local.py:153-164, 341-355, 399-471`）。
- **上传文件名**：`_sanitize_filename` 去掉路径分隔符、控制字符、Windows 保留名（`local.py:479-494`）。
- **快照路径**：`SnapshotStore.load_snapshot` 校验 `snapshots_root` 和 sha256（`snapshot_store.py:223-247`）。
- **云 API Key**：只在服务端配置/`analysis_api_keys.json` 中读取，未写入前端或日志；仓库中 `.env`、`api_keys.json` 未被 Git 跟踪（`.gitignore`）。
- **命令执行**：ffmpeg/ffprobe/resvg 都以 argv 列表调用，没有 shell；路径来自受控 storage。
- **project.json 原子写**：临时文件 + fsync + `os.replace`，并保留 `.bak`/undo（`store.py:157-208`）。

---

## 5. 后续优化顺序建议

1. 当前按本机部署前提没有 P0；P2-18 / P2-19 只在对外暴露端口或引入多用户时升级处理。
2. 先处理会直接导致功能失败或数据不一致的 P1：P1-1、P1-2、P1-3、P1-8（前端修剪）、P1-11、P1-13（scale 上限）。
3. 然后做有测量数据的性能优化：P1-4（写入路径）、P1-5（转场余量）、P1-6（音频混入内存）、P1-7（前端重渲染）、P1-9（ffprobe 锁内探测）、P1-10（SSE）、P1-12（本机渲染并发）。
4. 最后按 P2 清理重复代码、长函数、N+1 和幂等缺口。

每项优化按任务要求单独提交：改一个点 → 跑相关测试 → 把改动文件、审查编号、测试命令/结果、性能前后对比追加到本文件。

---

## 6. 汇总

| 严重程度 | 数量 |
| --- | --- |
| P0 | 0 |
| P1 | 13 |
| P2 | 19 |

**P0 清单（当前无）**

按 2026-12-13 的部署前提，当前无 P0。原 P0-1 → P2-18，原 P0-2 → P2-19，原 P0-3 → P1-13。

**已复现的问题**

- P1-1：重复 `client_message_id` 后 `_active={'project_x'}`，第二次 turn 返回 `AGENT_TURN_BUSY`
- P1-2：带 effect 的 clip 分割失败，错误为「效果 ID 重复」
- P1-3：联动视频移动到另一轨后 video=25000ms、audio=20000ms，`validate_sequence` 仍为 `valid=True`
- P2-7：`source_out_ms=1, speed=4` 的 clip 时间线时长为 0，`validate_sequence` 仍为 `valid=True`

**尚未覆盖/需要确认**

- 「491 个测试」与当前 419 passed / 1 skipped 的差异（analysis_engine 测试环境缺 pytest/cv2）。
- 本机内存容量与预期的最大导出时长；这决定 P1-6、P1-12、P1-13 的优先级。
- 是否会在任何场景下把本机后端端口暴露给局域网 / 反向代理；若会，P2-18 / P2-19 立即升级为 P0 处理。

---

## 7. 优化记录

> 约束：只改后端性能，不改变 HTTP 接口、`EditingDocument` 结构、数据库表结构。

### O-1（对应 P1-5）预计算转场余量，消除 O(片段 × 转场 × 片段) 查询

**改动文件**
- `backend/app/rendering/compositor.py`

**改动内容**
- `TimelineRenderer.__init__` 在建立 `transitions_by_track` 后一次性预计算
  `transition_handles_by_item: dict[item_id, (left, right)]`；
- `transition_handles()` 从「每个 item 遍历所有 transition，并在 transition 内线性扫描 track.items 找 to_item」改为直接查表；
- 渲染期 sequence 是不可变快照，预计算结果在整个 render 内有效，没有缓存失效问题。

**测试**
```bash
./.venv/Scripts/python.exe -m pytest tests/test_editing_render.py \
  tests/test_render_range_quality.py tests/test_render_settings.py \
  tests/test_audio_envelope.py tests/test_editing_effects_transitions.py -q
```
结果：`38 passed, 1 warning in 5.65s`。

**性能对比（600 个片段 + 599 个转场）**
- 优化前：`transition_handles` × 600 = **4168 ms**；
- 优化后：renderer 初始化（含预计算）**1.26 ms**，`transition_handles` × 600 = **0.052 ms**；
- 合计约 **4.17 s → 1.3 ms**，且 `render_audio` 每个音频 item 都会调用，收益会随片段数放大。

**行为**
- 无接口变化；余量计算结果与旧实现一致。对 1200 个片段 / 599 个转场的工程逐 item 比较，
  新实现与旧嵌套算法的 `(left, right)` 完全一致（0 个 mismatch）；现有渲染/转场测试通过。

---

### O-2（对应 P2-4）批量写入 embedding 缓存，消除逐行 `db.get`

**改动文件**
- `backend/app/services/embedding_service.py`

**改动内容**
- `_store_cache` 从「每条 embedding 一次 `db.get` + 一次 `db.add`」改为：
  1. 一次 `SELECT text_sha256 ... WHERE text_sha256 IN (...)` 批量取已存在 key；
  2. 用 SQLAlchemy Core `insert(EmbeddingCache)` 执行 executemany，避免 ORM unit-of-work 开销；
- 仍然保留原来的冲突处理：并发插入导致 `IntegrityError` 时 rollback 并记录 warning。

**测试**
```bash
./.venv/Scripts/python.exe -m pytest tests/test_embedding_service.py \
  tests/test_retrieval_service.py tests/test_analysis_service.py \
  tests/test_analysis_reuse.py -q
```
结果：`20 passed, 1 skipped in 4.59s`。

**性能对比（2000 条 1024 维向量，SQLite）**
- 优化前（逐行 `db.get` + ORM add）：**1.67 s**；
- 优化后（批量 select + Core executemany）：**0.92 s**；
- 约 **45%** 提升；查询次数从 2000 次 `SELECT` 降为 1 次。

**行为**
- 缓存内容、去重语义、冲突回滚行为不变；无接口/表结构变化。

---

### O-3（对应 P1-6，部分）部分导出只解码与导出区间相交的音频片段

**改动文件**
- `backend/app/rendering/compositor.py`

**改动内容**
- `render_audio` 先计算每个 clip 与 `[start_ms, start_ms + duration_ms)` 的交集
  `range_start / range_end`；
- 若交集没有覆盖 clip 的整个可见区间，则用 `source_position_ms` 把交集边界映射回源时间，只解码这段源区间（前后各留 10 ms 插值余量）；
- `_audio_timeline_samples` 的 `place_ms` / `output_samples` 改为交集区间，绝对采样偏移也按交集计算；
- 转场窗口查找改用 `self.item_start_ms` 表，去掉每帧 `to_start()` 的线性扫描。

**范围说明**
- 本次只解决了「部分导出仍然解码整段 BGM」的问题；完整导出时 `mix` 仍按整条导出时长一次性分配。该剩余部分已在后续 O-11 中改为 30 秒块混音，P1-6 现已完成。

**测试**
```bash
./.venv/Scripts/python.exe -m pytest tests/test_editing_render.py \
  tests/test_render_range_quality.py tests/test_render_settings.py \
  tests/test_audio_envelope.py tests/test_editing_effects_transitions.py \
  tests/test_media_audio.py -q
```
结果：`41 passed, 1 warning in 6.25s`。

**性能对比（60 秒 BGM，导出第 30–32 秒，48 kHz 立体声）**
- 优化前：`render_audio` **0.308 s**，解码 60 秒音频；
- 优化后：`render_audio` **0.084 s**，只解码约 2 秒音频；
- 约 **3.7×** 提升；解码内存从约 23 MB（60 秒 f32 立体声）降到约 0.8 MB（2 秒），1 小时 BGM 的对应比例相同。

**输出一致性**
- 完整导出 WAV：优化前后 sha256 完全一致（`5267667debc1b214…`）；
- 部分导出 WAV：优化前后 sha256 完全一致（`381ae4af05288228…`）；
- 逐采样比较无差异。
- 额外构造了「两段音频 + 2× 变速 + 淡入淡出 + audio_crossfade 转场」的工程：
  完整导出第 3–13 秒的采样与直接导出 `start_ms=3000, duration_ms=10000` 的输出
  **逐采样完全一致（max diff = 0）**，验证了变速/转场/包络下的区间映射。

---

### O-4（对应 P1-4 / P2-3）减少一次整文档 dump、复用已编码字节、diff 跳过未变子树

**改动文件**
- `backend/app/editing/store.py`
- `backend/app/editing/core.py`
- `backend/app/editing/versions.py`
- `backend/app/editing/undo.py`
- `backend/app/editing/mutation_core.py`
- `backend/app/editing/change_log.py`

**改动内容**
1. `EditingStore.write` 现在返回已经 `model_dump` 的 payload；`_finalize`、`_persist_loaded_if_needed`、`_restore_entry`、`undo` 直接复用它生成 change log，不再对同一文档做第二次 `model_dump`。
2. `store.write` 只保留 UTF-8 编码后的 bytes（写入文件时直接写 binary），不再先保留 text 再让 `TextIOWrapper` 二次编码。
3. `MutationCore._outcome` 在 `compute_diff=False`（transaction / plan apply）时不再生成 `after` 文档 dump。
4. `diff_documents._diff` 在进入子节点前先做 `before == after` 的 C 层比较；相等就跳过整棵子树，不再为未变 item 构造路径和递归。输出与旧算法完全一致。

**测试**
```bash
./.venv/Scripts/python.exe -m pytest tests/test_editing_changes.py \
  tests/test_editing_store.py tests/test_editing_service.py \
  tests/test_editing_undo.py tests/test_editing_versions.py \
  tests/test_editing_drafts.py tests/test_editing_transactions.py \
  tests/test_editing_transactions_extended.py -q
```
结果：`51 passed, 1 warning in 5.60s`。

另外做了 500 组随机嵌套 JSON 的差分测试：新 `diff_documents` 与旧实现的 `ops` / `changed` 输出逐字节相同。

**性能对比（1.5 MB / 1214 片段文档）**
- `diff_documents`（只改 1 个字段）：**21–25 ms → ~1 ms**；
- `add_marker` 正式写入：优化前 3 次采样中位数 **111 ms**；优化后 10 次采样中位数 **85.2 ms**（p90 116.9 ms）；
- 单次写入约减少 **20–25%**；文档越大、未变片段越多，diff 的收益越明显。

**行为**
- change log 的 `ops` / `changed` 内容不变；project.json 的字节内容不变（仅去掉了重复的文本编码步骤）；无接口/结构/表变化。

---

### O-5（对应 P2-2）marker 超出时长警告只计算一次序列时长

**改动文件**
- `backend/app/editing/validation.py`

**改动内容**
- `_collect_warnings` 中原来在每个 marker 循环内都执行一次
  `max(item_timeline_end_ms(item) for ...)`；改为在循环外算一次 `marker_duration`，marker 循环只做比较。

**测试**
```bash
./.venv/Scripts/python.exe -m pytest tests/test_editing_validation.py \
  tests/test_editing_markers_tracks.py tests/test_editing_changes.py -q
```
结果：`15 passed in 0.80s`。

**性能对比（1200 片段 + 1000 marker）**
- 优化前：marker 时长循环 **341.1 ms**；
- 优化后：**0.357 ms**；
- 约 **950×**；完整的 `collect_warnings` 现在约 2.5 ms。

**行为**
- warning 的数量和文本不变；无接口/结构变化。

---

### O-6（对应 P1-4）用 pydantic-core 序列化 project.json，保持两空格缩进不变

**改动文件**
- `backend/app/editing/store.py`

**改动内容**
- `EditingStore.write` 不再调用纯 Python 的 `json.dumps(payload, indent=2)`，改为
  `document.model_dump_json(indent=2)`（pydantic-core 的 Rust 序列化器）；
- 增加 `_contains_nonfinite(payload)` 扫描。原因：pydantic 会把 `NaN/Infinity` 序列化成
  `null`，而旧实现 `allow_nan=False` 会直接失败；保留旧的 fail-fast 语义，避免写出无法读回 float 字段的文档；
- 仍然先 `model_dump` 一次，因为 change log/diff 需要 dict；输出文本再做 UTF-8 编码。

**测试**
```bash
./.venv/Scripts/python.exe -m pytest tests/test_editing_store.py \
  tests/test_editing_changes.py tests/test_editing_service.py \
  tests/test_editing_undo.py tests/test_editing_versions.py \
  tests/test_editing_drafts.py tests/test_editing_transactions.py \
  tests/test_editing_transactions_extended.py -q
```
结果：`51 passed, 1 warning in 6.59s`。

**输出一致性**
- 对 1.53 MB / 1214 片段的真实 project.json，磁盘字节与旧
  `json.dumps(ensure_ascii=False, indent=2, allow_nan=False) + "\n"` **完全一致**；
- 因此两空格缩进、字段顺序、UTF-8、Git diff 可读性都不变。

**性能对比**
- 单独序列化 1.5 MB 文档：`json.dumps(indent=2)` **41.4 ms** → `model_dump_json(indent=2)` **7.8 ms**（约 **5.3×**）；有限值扫描约 5.3 ms；
- `add_marker` 正式写入：O-4 后的中位数 85.2 ms → 本次 **69.1 ms**（10 次采样，p90 110.3 ms）；
- 相对最初 111 ms 中位数，累计约 **38%** 降幅。

**行为**
- project.json 字节不变；异常语义（NaN/Infinity 失败）不变；无接口/结构/表变化。

---

### O-7（对应 P1-10）SSE 轮询的同步 DB 查询移到线程池

**改动文件**
- `backend/app/api/routes/agent.py`

**改动内容**
- 把 `stream_events` 里每次轮询的 `event_db.get` / `store.list_events` / `event_read`
  提取为同步函数 `poll_events`；
- 在 `async def generator` 中用 `await run_in_threadpool(poll_events)` 调用；
- `cursor` 提到 `stream_events` 外层作用域，generator 用 `nonlocal` 更新，事件顺序/游标语义不变。

**测试**
```bash
./.venv/Scripts/python.exe -m pytest tests/test_agent_api.py \
  tests/test_agent_store_protocol.py -q
```
结果：`8 passed, 1 warning in 1.00s`。

**性能对比（模拟每次 DB 查询阻塞 50 ms，共 10 次）**
- 优化前（在 async generator 里直接 `time.sleep` 模拟同步 DB）：事件循环最大停顿 **504 ms**；
- 优化后（`run_in_threadpool`）：最大停顿 **29.9 ms**；
- 事件循环不再被单个 SSE 连接的 DB 查询卡住。

**行为**
- SSE 事件内容、顺序、`since_seq` 游标和终止条件不变；无接口变化。

---

### O-8（对应 P2-14）`_build_binding` 用 item 索引替代嵌套全表扫描

**改动文件**
- `backend/app/agent/orchestrator.py`

**改动内容**
- `_build_binding` 在第一次遍历轨道时同时建立 `item_by_id` 索引；
- 计算每个 beat 的 clip 时长时，从 `item_by_id.get(item_id)` 直接取 item，不再对每个
  `clip_item_id` 遍历所有轨道和所有片段。

**测试**
```bash
./.venv/Scripts/python.exe -m pytest tests/test_agent_orchestrator.py \
  tests/test_agent_stages.py tests/test_agent_phase3.py -q
```
结果：`38 passed in 7.89s`。

**性能对比（500 beat + 600 片段）**
- 优化前：beat 时长统计的嵌套循环 **31.5 ms**；
- 优化后：整个 `_build_binding` **0.72 ms**；
- 约 **44×**，且 beat/片段越多收益越大。

**行为**
- beat_map 内容、status 判定和返回结构不变；无接口变化。

---

### O-9（对应 P2-16 的 change-log 部分）`latest_revision` 只读日志尾部

**改动文件**
- `backend/app/editing/change_log.py`

**改动内容**
- 新增 `_tail_revision`：从文件末尾最多读 1 MB，倒序找第一条可解析的 `revision`；
- `latest_revision` 对 base + 轮转文件逐个读尾部，取最大的 revision；
- 空文件直接跳过；尾部无法解析时回退到原来的 `_read_all`，保证损坏日志的兼容性；
- `GET /editing` 每次都会调用 `latest_revision`，所以这项优化直接影响页面刷新/轮询。

**测试**
```bash
./.venv/Scripts/python.exe -m pytest tests/test_editing_changes.py \
  tests/test_editing_service.py tests/test_editing_store.py -q
```
结果：`21 passed in 1.54s`。

额外验证了「空 base + 轮转 .1」「base 有数据」「尾部损坏回退」三种情况，revision 结果符合预期。

**性能对比（50,000 条记录 / 7.5 MB changes.jsonl）**
- 优化前：`latest_revision` **204 ms**；
- 优化后：**2 ms**；
- 约 **100×**；轮转文件越多、日志越大收益越明显。

**行为**
- 返回的 revision 语义不变；损坏日志仍回退到全量读取；无接口变化。

---

### O-10（对应 P2-16 的 `/changes` 部分）`read_since` 的近期变更只解析日志尾部

**改动文件**
- `backend/app/editing/change_log.py`

**改动内容**
- 新增 `_tail_records`：从最新非空文件尾部最多读 1 MB，解析成记录；
- `read_since` 在 `since_revision > 0` 时先看尾部：
  - 若尾部最小 revision <= `since_revision`，说明所有更新的记录都在尾部，
    直接过滤并保留原有的 gap 检查；
  - 否则说明需要的窗口跨到了更早的文件，回退到原来的 `_read_all` 全量读取，
    行为和 gap 检测完全不变；
- `since_revision == 0`（请求完整 feed）仍然走全量读取，避免改变首屏语义。

**测试**
```bash
./.venv/Scripts/python.exe -m pytest tests/test_editing_changes.py \
  tests/test_editing_service.py tests/test_editing_versions.py -q
```
结果：`14 passed in 2.11s`。

**性能对比（50,000 条记录 / 7.5 MB changes.jsonl）**
- `since=49990`（最近 10 条）：**186.9 ms → 36.8 ms**；
- `since=49000`（最近 1000 条，limit=100）：**186.9 ms → 22.6 ms**；
- `since=10`（窗口跨全文件）：仍为 186.9 ms，走全量回退，行为不变。

**行为**
- 返回记录、排序、limit、`EditingChangeFeedGapError` 语义不变；无接口变化。

---

### O-11（对应 P1-6，完成项）`render_audio` 改为 30 秒块混音、按块写 WAV

**改动文件**
- `backend/app/rendering/compositor.py`

**改动内容**
- 预解析所有音频 item 的路径、余量、源区间等不变状态；
- 输出按 `AUDIO_RENDER_BLOCK_SECONDS = 30` 秒分块：
  - 每块分配 `block_len × 2` 的 float32 混音缓冲；
  - 每个 item 只解码与当前块相交的源区间（沿用 O-3 的映射与 10 ms 余量）；
  - 淡入淡出/包络/转场都按绝对采样时间计算，结果与整条混音一致；
  - 每块立即 `np.clip` → int16 → 写入 WAV，不再保留整条时间线的 mix 数组；
- 新增 `transitions_by_item` 索引，避免每个块对每个 item 扫描整轨转场。

**测试**
```bash
./.venv/Scripts/python.exe -m pytest tests/test_editing_render.py \
  tests/test_render_range_quality.py tests/test_render_settings.py \
  tests/test_audio_envelope.py tests/test_editing_effects_transitions.py \
  tests/test_media_audio.py -q
```
结果：`41 passed, 1 warning in 6.51s`。

**输出一致性**
- 60 秒 BGM 完整导出：与改写前 sha256 完全一致（`5267667debc1b214…`）；
- 60 秒 BGM 第 30–32 秒导出：与改写前 sha256 完全一致（`381ae4af05288228…`）；
- 「2× 变速 + 淡入淡出 + audio_crossfade」场景：完整/部分导出均与改写前逐字节一致。

**性能对比（600 秒 BGM 完整导出，48 kHz 立体声）**
- 峰值 RSS：**2490.8 MB → 238.7 MB**（约 **10.4×** 下降）；
- 耗时：**4.54 s → 4.66 s**（约 2.6% 的额外解码启动开销）；
- 内存不再随导出时长线性增长，只与 30 秒块大小有关。

**行为**
- WAV 输出逐字节一致；`render_audio` 签名/返回值不变；无接口/结构/表变化。

---

### O-12（对应 P2-4，完成项）素材卡批量解析 run/document

**改动文件**
- `backend/app/agent/read_tools.py`
- `backend/app/api/routes/analysis.py`
- `backend/app/services/analysis_service.py`

**改动内容**
- 新增 `_batch_analysis_payloads` / `_batch_active_runs`：
  - 先批量查显式 `asset.analysis.run_id`；
  - 再按 `media_id IN (...)` 批量查 active run（按 `created_at` 倒序取第一条）；
  - 最后按 `run_id IN (...)` 批量查 `AnalysisDocument`；
- `get_asset_cards`（agent 读工具和 HTTP 路由）从「每个 asset 2 次查询」改为固定 2 次查询；
- agent 读工具在批量查询失败时回退原来的逐 asset 逻辑，保留 failures 信息；
- `AnalysisService` 新增 `get_document_payloads` 批量读取方法。

**测试**
```bash
./.venv/Scripts/python.exe -m pytest tests/test_agent_tools.py \
  tests/test_agent_orchestrator.py tests/test_analysis_assets_api.py \
  tests/test_agent_stages.py -q
```
结果：`51 passed, 1 warning in 8.26s`。

**性能对比（50 个 asset，每个都有 active run + overall document）**
- 优化前：逐 asset 解析 payload **42.39 ms**，约 100 次 SQL；
- 优化后：批量解析 **3.10 ms**，固定 2 次 SQL；
- 约 **13.7×**。

**行为**
- run 选择规则不变（显式 run_id 优先，否则取 active run）；卡片内容和省略数量不变；
- 无接口/结构/表变化。

---

### O-13（对应 P1-9，部分）ffprobe 失败结果短 TTL 负缓存

**改动文件**
- `backend/app/editing/media_probe.py`

**改动内容**
- `probe_media_file` 增加进程内负缓存：
  - key = `(path, st_mtime_ns, st_size, ffprobe_bin)`；
  - 只缓存「空结果」（duration/fps/width/height/has_audio 全为空）的失败探测，TTL 60 秒；
  - 成功探测不缓存（结果已经写进 document，正常不会重复探测）；
  - 文件 mtime/size 变化会自然失效；最多 512 条，按时间淘汰；
  - 缓存项返回 `model_copy(deep=True)`，避免调用方修改缓存对象。

**测试**
```bash
./.venv/Scripts/python.exe -m pytest tests/test_asset_replace.py \
  tests/test_asset_library.py tests/test_media_audio.py \
  tests/test_media_delete.py tests/test_analysis_assets_api.py \
  tests/test_analysis_service.py -q
```
结果：`44 passed, 1 warning in 31.81s`。

**性能对比（模拟 ffprobe 每次耗时 500 ms 且失败）**
- 优化前：连续两次探测 **2 × 500 ms = 1000 ms**；
- 优化后：第一次 500 ms，第二次 **0.22 ms**（缓存命中）；
- 修改文件 mtime 后下一次会重新探测（500 ms），失效逻辑正常。

**行为/范围**
- 只影响失败探测的重复调用；成功探测路径不变；无接口变化。
- P1-9 仍为部分完成：第一次探测仍在项目锁内、最长 60 秒；本次只减少同一失败素材的重复阻塞。

---

### O-14（对应 P1-12）渲染任务改为单 worker 队列

**改动文件**
- `backend/app/rendering/service.py`

**改动内容**
- `RenderService` 增加一个进程内 `queue.Queue` 和单个 daemon worker；
- `start` 只写 snapshot/status（`queued`）并投递任务，不再为每个请求启动线程；
- worker 串行执行 `_run`，因此同时最多 1 个渲染；
- `_queued` 集合区分「排队中」和「重启后遗留」：
  - `list_jobs` / `get_job` 不会再把仍在内存队列里的任务误标为 failed；
  - 进程重启后 `_queued` 为空，遗留的 queued/running 仍按原逻辑标记 failed。

**测试**
```bash
./.venv/Scripts/python.exe -m pytest tests/test_editing_render.py \
  tests/test_render_range_quality.py tests/test_render_settings.py -q
```
结果：`20 passed, 1 warning in 3.74s`。

**并发验证（两个各 0.2 s 的模拟渲染任务）**
- 总耗时 **0.46 s**，最大并发 **1**，两个任务最终都 completed；
- 排队中的任务调用 `list_jobs` 仍返回 `queued`，不会被误判为中断。

**行为**
- HTTP 接口不变；`POST /renders` 仍返回 202 和 `queued` 状态，只是现在会按队列串行执行；
- 低内存机器不会因为同时点两次导出而同时跑两个 1080p 渲染。

---

### O-15（对应 P1-13）放大变换改为「先裁剪源图、再缩放到输出尺寸」

**改动文件**
- `backend/app/rendering/compositor.py`

**改动内容**
- `_zoom_image` 在 `scale > 1` 时不再创建 `W*scale × H*scale` 的大图：
  - 直接裁剪源图中心 `W/scale × H/scale` 区域；
  - 再 resize 到输出画布 `W × H`；
- `scale <= 1` 的缩小分支保持原实现。

**测试**
```bash
./.venv/Scripts/python.exe -m pytest tests/test_editing_render.py \
  tests/test_render_range_quality.py tests/test_render_settings.py \
  tests/test_editing_effects_transitions.py -q
```
结果：`24 passed, 1 warning in 4.34s`。

**输出一致性/性能（1920×1080 RGBA）**
| scale | 旧实现 | 新实现 | 像素差 |
| --- | --- | --- | --- |
| 1.5× | 84 ms | 26 ms | maxdiff 0 |
| 2× | 134 ms | 23 ms | maxdiff 0 |
| 4× | 469 ms | 19 ms | maxdiff 0 |
| 10× | 触发 PIL `DecompressionBombError` | 16 ms | 正常输出 |

- 1.5×/2×/4× 与旧实现**逐像素完全一致**；
- 10× 不再分配 19200×10800 RGBA（约 829 MB），也不会触发 PIL 的像素上限；
- 峰值内存不再随 scale 放大，只与输出画布大小相关。

**行为**
- 正常 scale 的输出逐像素不变；scale 10 从「报错/崩溃」变为可正常渲染；无接口/结构变化。

---

### O-16（对应 P1-9，完成读路径）读工程时把视频 ffprobe 移到后台线程

**改动文件**
- `backend/app/editing/media_probe.py`
- `backend/app/editing/bootstrap.py`
- `backend/app/editing/core.py`

**改动内容**
- `media_probe` 增加 `PROBE_BACKGROUND` ContextVar、`probe_media_file_async`、成功/失败双 TTL 缓存（成功 300 s、失败 60 s）和 in-flight 去重；
- `ensure_document` 在持有项目锁期间设置 `PROBE_BACKGROUND=True`：
  - 视频缺时长时不再同步等 ffprobe，而是投递 daemon 线程并立即返回；
  - 下一次读取会从缓存拿到结果，写入 document 并正常 bump revision；
- 音频探测仍保持同步（文件小、测试/上传后需要立即得到时长）；
- 写路径（`add_item` 等）仍保持同步探测，避免在时长未知时按默认 5 秒建片段。

**测试**
```bash
./.venv/Scripts/python.exe -m pytest tests/test_media_audio.py \
  tests/test_editing_bootstrap.py tests/test_project_agent_mode.py -q
```
结果：`12 passed, 1 warning in 1.86s`。

**性能对比（模拟 ffprobe 每次 500 ms 的视频素材）**
- 优化前：第一次 `GET /editing` 在项目锁内等待 **≥500 ms**（真实坏文件最长 60 s）；
- 优化后：第一次 `ensure_document` **6.7 ms**，后台探测 1 次；第二次读取 **8.7 ms** 并拿到 `duration_ms=12345`；
- 读路径不再被 ffprobe 阻塞；同一文件的并发读取通过 in-flight 去重只探测一次。

**行为**
- 视频上传后的第一次读取可能暂时显示时长未知，下一次读取补齐；音频不受影响；
- 写路径仍同步探测以保证入点/出点准确；无接口/结构/表变化。

---

### 本轮批次回归（O-1 ~ O-16）

**全量后端测试**
```bash
cd backend
./.venv/Scripts/python.exe -m pytest tests -q
```
结果：`419 passed, 1 skipped, 1 warning in 75.49s`。测试套件总时长受本机 I/O 影响较大（审查基线 78.06s，另几次运行 72.56s / 74.79s / 77.42s / 78.81s / 79.30s / 79.64s），不作为优化指标；各项微基准以上面的单点数据为准。

**改动文件**
```text
backend/app/agent/orchestrator.py
backend/app/agent/read_tools.py
backend/app/api/routes/agent.py
backend/app/api/routes/analysis.py
backend/app/editing/bootstrap.py
backend/app/editing/change_log.py
backend/app/editing/core.py
backend/app/editing/media_probe.py
backend/app/editing/mutation_core.py
backend/app/editing/store.py
backend/app/editing/undo.py
backend/app/editing/validation.py
backend/app/editing/versions.py
backend/app/rendering/compositor.py
backend/app/rendering/service.py
backend/app/services/analysis_service.py
backend/app/services/embedding_service.py
```

**本轮已优化的审查项**

| 审查项 | 状态 | 优化记录 |
| --- | --- | --- |
| P1-4 写入路径 | 部分完成 | O-4、O-6 |
| P1-5 转场余量 | 完成 | O-1 |
| P1-6 音频渲染内存/解码 | 完成 | O-3、O-11 |
| P1-9 ffprobe 锁内探测 | 完成（读路径） | O-13、O-16（读路径后台化；写路径仍同步） |
| P1-10 SSE 轮询 | 完成 | O-7 |
| P1-12 渲染并发上限 | 完成 | O-14 |
| P1-13 scale 极端值 | 完成 | O-15 |
| P2-2 marker warnings | 部分完成 | O-5 |
| P2-3 diff 全表扫描 | 部分完成 | O-4（仅跳过未变子树；数组按下标对齐的问题仍在） |
| P2-4 素材卡/embedding N+1 | 完成 | O-2、O-12 |
| P2-14 binding/读工具扫描 | 部分完成 | O-8（binding 部分；`_read_item` / `_find_items` 线性扫描仍在） |
| P2-16 change-log/读路径 | 部分完成 | O-9、O-10（change-log；读路径未改） |

合计：**7 项完成**（P1-5、P1-6、P1-9 读路径、P1-10、P1-12、P1-13、P2-4），**5 项部分完成**（P1-4、P2-2、P2-3、P2-14、P2-16），共 16 条优化记录。

**未改项与原因**
- P1-1、P1-2、P1-3、P1-8、P1-11：属于功能/数据一致性 bug，不是纯性能问题；按「只做性能优化」的要求本轮未改。
- P1-7：前端渲染性能，本轮按「只改后端」未动。
- P1-9：读路径已在 O-13 + O-16 完成；写路径仍同步探测以保证片段时长准确。
- P1-6：已在 O-3 + O-11 完成，部分导出和完整导出的解码/混音内存都已按区间/块限制。
- P1-4：写入路径已明显优化；`validate_document(include_warnings=True)` 和读路径仍保留原行为，避免改变 warnings 返回内容。
- P2-2：只修了 marker 的 O(n²)；写入时仍收集整篇文档 warnings，避免改变接口返回的 warnings。
- P2-3：diff 已跳过未变子树，但数组仍按下标比较；头部插入/删除片段时仍会生成大量 ops。
- P2-4：已在 O-2 + O-12 完成（embedding 缓存 + 素材卡）。
- P2-14：`_build_binding` 已修；`_read_item` / `_find_items` 等读工具仍是线性扫描，未改。
- P2-16：change log 的 `latest_revision` / 近期 `read_since` 已优化；`ensure_document` 读路径仍做整文档 dump + 全量校验。

---
