# 剪辑工作台能力清单与契约

> 状态：P0–P3 已完成（音频淡入淡出/包络、对白区间与音频策略、文字动画、原子事务与复制粘贴、素材替换/重连/在线更新、叠加层效果、区间/草稿渲染、音频波形、一键对白闪避）。
> 说明：本文是工作台能力与契约记录，不再作为“下一阶段计划”。当前工程 schema 为 `1.7`；下文出现的 `1.5` / `1.6` 是这些能力落地时的历史版本。
> Agent 工具是工作台能力的薄适配层；Agent 当前实现见 [director-editor-agent.md](director-editor-agent.md)。

---

## 0. 使用说明

这份文档是下一阶段开发的执行清单，不是产品愿景。

实施时请遵守：

1. **先能力，后 UI，最后工具。** 每个功能先定义数据模型和操作语义，再做 UI；Agent 工具不在本文范围。
2. **每个能力必须有稳定契约。** 输入、输出、约束、错误、幂等、撤销、测试都要明确。
3. **不要新增 Agent 专用分支。** 如果 Agent 需要某个能力，人也要能用；否则不要做。
4. **向后兼容。** 新字段默认值必须让旧工程正常打开；需要时升 schema 版本并补迁移测试。
5. **每完成一项，更新本文状态并补测试。**
6. **验收标准不是“页面能点”，而是“预览和导出一致、失败可回滚、旧工程不坏”。**

---

## 1. 当前能力基线

### 1.1 已经稳定的能力

| 分类 | 能力 | 状态 |
| --- | --- | --- |
| 素材 | 视频/音频/图片上传、素材池、在线素材导入、替换/重连/在线更新 | 可用（P2 已完成） |
| 时间线 | 视频/音频/字幕/叠加轨，移动/裁剪/分割/联动、音频波形 | 可用（P3 已完成） |
| 视频 | 变换、关键帧、混合模式、滤镜、LUT、转场 | 可用 |
| 音频 | 多音轨、静态增益、淡入淡出、音量包络、对白区间、一键闪避、转场交叉淡化、TTS | 可用（P0/P1/P3 已完成），表达力仍有限 |
| 文字 | 共享/独立样式、字体、描边、阴影、背景、安全区、入场/出场动画 | 可用（P1 已完成） |
| 字幕 | 转录导入、自动断句、样式、SRT | 可用 |
| 叠加 | 图片/SVG/GIF 叠加、视频叠加（双视频轨）、混合模式、叠加层滤镜/效果 | 可用（P2 已完成） |
| 艺术字 | 在线模板、槽位编辑、字体自动导入、resvg | 可用 |
| 历史 | 撤销、版本、快照、变更流、revision/幂等、原子批量事务 | 可用（P2 已完成） |
| 渲染 | MP4 导出、封面、渲染任务、区间渲染、草稿画质 | 可用（P3 已完成） |

### 1.2 能力分级

统一用下面的级别描述，后续开发也按这个标准验收：

| 级别 | 含义 |
| --- | --- |
| C0 | 不支持 |
| C1 | 只有 UI，能用但没有稳定操作契约 |
| C2 | 稳定 API + 校验 + 测试，人可稳定使用 |
| C3 | 原子、幂等、可 dry-run、可审计/一次撤销，Agent 可直接复用 |

### 1.3 原缺口与当前状态

以下缺口已在 P0–P3 补齐，保留记录用于说明能力演进：

| 原缺口 | 当前状态 |
| --- | --- |
| 音频只有静态增益 | 已有淡入淡出、音量包络、对白区间、闪避 |
| 文字动画只存字段 | 预览/导出共用 `textAnimation.ts` / `text_render.py` |
| 叠加层不能加效果 | 叠加层复用滤镜/效果链 |
| 没有原子批量事务 | `transactions` / `batch-move` / `batch-delete` / 复制粘贴 |
| 素材不能替换/重连 | `PUT /assets/{asset_id}/content`，支持 clamp |
| 渲染没有区间/草稿质量 | `start_ms/end_ms` 与 `quality=draft|standard|high` |
| 时间线没有音频波形 | `GET /media/{id}/waveform` + 前端波形绘制 |

---

## 2. 优先级总览

| 优先级 | 功能 | 依赖 |
| --- | --- | --- |
| P0 | 音频淡入/淡出 + 音量包络 | 无 |
| P1 | 对白区间读模型 + 音频策略（保留/丢弃/静音/删除原声） | P0 |
| P1 | 文字动画 | 无 |
| P2 | 原子批量编辑 + 复制/粘贴/复制片段 | 无 |
| P2 | 素材替换 / 重新导入 / 断链重连 | 无 |
| P2 | 叠加层效果 | 无 |
| P3 | 区间渲染 / 草稿渲染 / 音频波形 | P0 |
| P3（可选） | 一键对白闪避（基于 P0 包络 + P1 对白区间的便利功能） | P0 + P1 |

建议严格按顺序做。P0 是后面所有音频能力的基础。

> 进度：P0（音频淡入/淡出 + 音量包络）、P1（对白区间读模型 + 音频策略、文字动画）、P2（原子批量编辑/复制粘贴、素材替换、叠加层效果）与 P3（区间/草稿渲染、音频波形、一键对白闪避）已完成。
>
> 复制/粘贴第一版不重建 A/V 联动组：同时复制视频与联动音频时，两者会作为独立片段粘贴。

---

## 3. P0：音频淡入/淡出 + 音量包络

> 状态：已完成（落地时为 schema 1.6；当前工程 schema 1.7）。公式实现于 `backend/app/rendering/audio_envelope.py`，前端镜像为 `frontend/src/utils/audioEnvelope.ts`；测试见 `backend/tests/test_audio_envelope.py`。

### 3.1 用户动作

- 选中一条音频片段，设置“淡入 1 秒、淡出 2 秒”，预览和导出都能听到。
- 选中一条音乐，在片段内部添加音量包络点，例如：
  - 0 ms：0 dB
  - 5000 ms：-12 dB
  - 12000 ms：-3 dB
- 预览时音量随时间变化；导出 WAV/MP4 的结果一致。
- 包络点和淡入淡出叠加时，结果可预测。

### 3.2 数据模型

新增：

```python
class AudioEnvelopePoint(EditingModel):
    at_ms: int = Field(ge=0)          # 相对片段 timeline_start_ms
    gain_db: float = Field(ge=-60, le=0)
    easing: Literal["linear", "ease_in", "ease_out", "ease_in_out"] = "linear"
```

修改 `ClipItem`：

```python
class ClipItem(EditingModel):
    ...
    fade_in_ms: int = Field(default=0, ge=0)
    fade_out_ms: int = Field(default=0, ge=0)
    audio_envelope: list[AudioEnvelopePoint] | None = None
```

约束：

- 只允许音频轨上的片段使用 `fade_in_ms`、`fade_out_ms`、`audio_envelope`；
  视频轨片段请通过联动音频片段设置。
- `fade_in_ms + fade_out_ms <= item_timeline_duration_ms(item)`；超出时返回 422。
- `audio_envelope` 如存在：
  - 2–64 个点；
  - 按 `at_ms` 严格升序且不重复；
  - `at_ms <= item_timeline_duration_ms(item)`；
  - `gain_db` 在 -60..0。
- 没有包络点时等同于全程 0 dB。

Schema：

- `CURRENT_SCHEMA_VERSION` 从 `1.5` 升到 `1.6`（历史记录；当前为 `1.7`，见 `backend/app/editing/schema.py:36`）。
- 新增 `migrate_v1_5_to_v1_6()`，只补默认值。
- 旧工程打开后 `fade_in_ms=0`、`fade_out_ms=0`、`audio_envelope=None`。

### 3.3 API

复用现有 `PATCH /api/projects/{project_id}/editing/sequences/{sequence_id}/items/{item_id}`。

`UpdateItemRequest` 增加：

```python
fade_in_ms: int | None = Field(default=None, ge=0)
fade_out_ms: int | None = Field(default=None, ge=0)
audio_envelope: list[AudioEnvelopePoint] | None = None
```

注意：

- 显式传 `audio_envelope: null` 表示清除包络，算有效修改；
- 其他字段保持现有局部更新语义；
- 服务端统一校验，不依赖前端。

### 3.4 后端实现

新增 `backend/app/rendering/audio_envelope.py`：

```python
def fade_factor(local_ms: float, duration_ms: int, fade_in_ms: int, fade_out_ms: int) -> float:
    """线性幅度淡入/淡出，返回 0..1。"""

def envelope_factor(local_ms: float, points: list[AudioEnvelopePoint] | None) -> float:
    """按 dB 线性插值，返回 0..1 的线性增益。"""

def audio_gain_factor(item: ClipItem, local_ms: float) -> float:
    """组合淡入淡出 + 包络；不包含 audio_gain 效果和转场包络。"""
```

规则：

- 淡入：`fade_in_ms == 0` 时因子为 1；否则 `local_ms < fade_in_ms` 时 `local_ms / fade_in_ms`，否则 1。
- 淡出：`fade_out_ms == 0` 时因子为 1；否则 `local_ms > duration - fade_out_ms` 时 `(duration - local_ms) / fade_out_ms`，否则 1。
- 两者相乘，夹到 0..1。
- 包络：
  - 第一点之前使用第一点增益；
  - 最后一点之后使用最后一点增益；
  - 两点之间按 easing 插值（dB），再转线性。
- `audio_gain_factor` 只返回包络/淡入淡出的乘积；`audio_gain` 效果仍由现有逻辑处理。

修改音频混音实现（`backend/app/rendering/audio_mix.py` 的 `render_audio_mix` / 增益计算；由 `backend/app/rendering/engine.py` 组装进 FFmpeg 导出图；旧 `compositor.py`/`TimelineRenderer` 已删除）：

- 现有：
  - 基础增益 `audio_gain`；
  - 转场交叉淡化的 `envelope`。
- 新增：
  - 计算每个样本对应的 `timeline_time_ms = place_ms + i / sample_rate * 1000`；
  - `local_ms = timeline_time_ms - item.timeline_start_ms`；
  - `factor = audio_gain_factor(item, local_ms)`；
  - 最终增益 = `base_gain * transition_envelope * factor`；
  - 最后 `clip(0, 1)`。
- 注意转场 handle 可能导致 `local_ms < 0` 或 `> duration`；按上面的边界规则处理。

性能：

- 包络点最多 64 个；逐样本线性查找可以接受，但建议按样本区间分段计算，避免 O(samples × points)。
- 不允许在 `render_audio` 内反复解析 Pydantic 模型。

### 3.5 前端预览

修改 `frontend/src/composables/useTimelinePlayer.ts`：

- 现有 `audioVolume(item)` 只算静态 `audio_gain`。
- 新增 `audioTimeGain(item, timelineMs)`，与后端公式保持一致：
  - 淡入/淡出；
  - 包络线性插值。
- `syncAudio()` 中：
  ```ts
  slot.gain = descriptor.gain * audioVolume(item) * audioTimeGain(item, timeMs)
  slot.element.volume = clamp(slot.gain, 0, 1)
  ```
- 由于 `syncAudio` 会在播放 tick 中调用，音量会随时间变化；不需要 WebAudio。
- HTMLAudioElement 的 `volume` 上限是 1，所以包络限制在 -60..0 dB；正增益仍由 `audio_gain` 效果承担，预览可能被夹到 1，这一点在 UI 文案里说明。

### 3.6 前端 UI

修改 `frontend/src/components/editor/ClipInspector.vue`：

- 仅当 `trackType === 'audio'` 显示“音频”区块。
- 淡入/淡出：
  - 两个 `el-input-number`，单位 ms，范围 0..片段时长；
  - 修改后调用 `updateClip`；
  - 显示“淡入 X ms / 淡出 Y ms”。
- 音量包络：
  - 一个紧凑的列表/表格：
    - 每行：`时间 ms`、`增益 dB`、删除按钮；
    - 底部“添加包络点”；
    - 可选的“按当前播放头添加”。
  - 保存时按 `at_ms` 排序。
  - 提供一个简单的可视化：在 0..时长上画折线（SVG 即可），不要求专业波形。
- 清除包络按钮（`audio_envelope: null`）。
- 所有修改沿用现有 revision/idempotency 流程。

### 3.7 测试

后端：

- `test_audio_envelope.py`：
  - 淡入边界：0、半程、结束；
  - 淡出边界；
  - 包络单点、双点、多点、easing；
  - 淡入+包络叠加；
  - 非法点（乱序、超时长、gain > 0）返回 422。
- `test_editing_render.py` 或新增音频 golden：
  - 生成一段 2 秒正弦 WAV；
  - 加 500ms 淡入/500ms 淡出；
  - 导出 WAV，比较 0.1s、1.0s、1.9s 的 RMS 比例。
- schema 1.5 → 1.6 迁移测试。

前端：

- `npm run type-check` / `npm run build`；
- 手动验收：淡入淡出、包络点、播放/暂停、循环、导出对比。

### 3.8 验收标准

- 旧工程打开后音频行为不变。
- 淡入/淡出在预览和导出中一致。
- 包络在预览和导出中一致。
- 包络点可增删改，保存后刷新仍在。
- 非法包络被 422 拒绝，错误信息指出具体字段。
- 撤销一次能撤销整次包络修改。

---

## 4. P1：对白区间读模型 + 音频策略

> 状态：已完成。接口 `GET /editing/sequences/{sequence_id}/speech-intervals`；实现见 `backend/app/editing/speech.py`，前端在时间线显示“对白”区间条。

### 4.1 为什么不做“自动闪避”作为核心能力

自动闪避不是工作台原语，而是“对白区间 + 音量包络”的组合结果。

如果 Agent 已经知道某一段有人说话，它完全可以：

- 读取对白区间；
- 在该区间生成一组音量包络点；
- 或者直接静音/删除原声。

因此工作台不需要把某一种“闪避策略”固化成一个专用 API。
工作台应该提供的是**可组合的音频原语**：

1. 音量包络（P0）；
2. 对白区间读模型；
3. 原声保留/丢弃/静音/删除的稳定操作。

“一键对白闪避”可以作为 P3 的可选 UI 便利功能，建立在上述原语上，不进入核心契约。

### 4.2 用户动作

- 查看当前片段/时间线上的对白区间。
- 对一段视频：
  - 保留原声；
  - 丢弃原声，只保留画面；
  - 静音原声但保留音频片段；
  - 删除联动音频片段。
- 对一段 BGM：
  - 在对白区间手动添加包络点；
  - 或由 Agent 根据对白区间生成包络点。
- 人可以在时间线上直接看到“哪里有人说话”，不需要自己逐条数字幕。

### 4.3 对白区间读模型

新增只读接口：

```http
GET /api/projects/{project_id}/editing/sequences/{sequence_id}/speech-intervals
```

响应：

```json
{
  "source": "subtitle",
  "intervals": [
    {"start_ms": 1200, "end_ms": 3600},
    {"start_ms": 4200, "end_ms": 6800}
  ],
  "warnings": []
}
```

规则：

- 默认从**字幕轨**的 `TextItem` 生成对白区间；
- 合并重叠/相邻区间；
- 只取启用、未隐藏轨道上的片段；
- 可选 `source=transcript`：从转录句段映射到时间线（后续扩展）；
- 没有任何字幕时返回空数组 + warning，不报错；
- 区间使用时间线绝对毫秒，左闭右开。

这个接口同时服务：

- 工作台的“显示对白区间”；
- 后续 Agent 生成包络点；
- 未来的“一键闪避”便利功能。

### 4.4 音频策略操作

这些能力大部分已经存在，本文要求把它们明确成稳定契约：

| 用户动作 | 现有实现 | 要求 |
| --- | --- | --- |
| 加入视频时不创建联动音频 | `AddItemRequest.link_audio=false` | 保持稳定，前端有明确入口 |
| 丢弃视频原声 | 不创建联动音频，或删除联动音频片段 | 文档/UI 明确“只保留画面” |
| 静音原声 | 轨道 `state.muted` 或片段 `enabled=false` | 保持稳定 |
| 删除原声 | 删除音频轨上的片段 | 保持稳定 |
| 解除联动 | `unlink` | 保持稳定 |
| 音量包络 | P0 新增 | 用于手动/Agent 闪避 |

第一版不新增“detach audio”专用接口；用“解绑 + 静音/删除”组合即可。
如果后续发现 Agent 需要更明确的语义，再加一个 `detach_audio` 操作，而不是把闪避固化。

### 4.5 闪避作为组合能力

示例：BGM 片段 0..30000 ms，对白区间 5000..12000，duck -10 dB，attack 200 ms，release 400 ms。

Agent 或人只需要写入包络点：

```json
[
  {"at_ms": 4800, "gain_db": 0},
  {"at_ms": 5000, "gain_db": -10},
  {"at_ms": 12000, "gain_db": -10},
  {"at_ms": 12400, "gain_db": 0}
]
```

然后 PATCH 该音频片段即可。
首尾淡入淡出仍由 `fade_in_ms` / `fade_out_ms` 处理。

这样：

- 工作台不绑定“闪避”策略；
- Agent 可以按自己的判断决定 duck 深度、attack/release、是否保留原声；
- 人也可以手动调整生成后的包络点。

### 4.6 可选 P3：一键闪避便利按钮

> 状态：已完成。音频片段检查器提供“按对白闪避”，读取对白区间后生成包络点，复用 P0 的 PATCH。

如果后续确认人的使用频率高，可以加一个 UI 按钮：

- 选中音频片段；
- 选择 duck_db / attack / release；
- 点击“按对白闪避”；
- 前端读取 `/speech-intervals`，生成包络点，然后 PATCH。

这个按钮不新增后端专用 API，复用 P0 包络和 4.3 读模型。
它属于便利功能，不是 Agent 必需能力。

### 4.7 测试

- 对白区间：
  - 无字幕 → 空数组 + warning；
  - 单段/多段/重叠/相邻；
  - 隐藏字幕轨不参与；
  - 时间排序正确。
- 音频策略：
  - `link_audio=false` 不创建音频片段；
  - 静音/禁用/删除后导出无原声；
  - 解绑后可单独移动音频。
- 组合闪避：
  - 用 PATCH 写入包络后，预览/导出音量下降；
  - 包络可由前端/Agent 生成，不需要专用接口。

### 4.8 验收标准

- 工作台能返回准确的对白区间。
- 人可以明确选择“保留/丢弃/静音/删除”原声。
- Agent 不需要“自动闪避”专用接口，就能用包络实现闪避。
- 包络结果可手动调整、可撤销。

## 5. P1：文字动画

> 状态：已完成（沿用 schema 1.6）。实现见 `backend/app/rendering/text_render.py` 与 `frontend/src/utils/textAnimation.ts`；测试见 `backend/tests/test_text_animation.py`。

### 5.1 用户动作

- 选中字幕/文字，选择“淡入”“上浮淡入”“下滑淡入”“弹出”等预设；
- 设置入场时长、出场时长、位移距离；
- 预览和导出中，文字按时间出现/消失；
- 共享样式上的动画会影响所有引用它的字幕。

### 5.2 数据模型

新增：

```python
TextAnimationPreset = Literal[
    "none",
    "fade",
    "slide_up",
    "slide_down",
    "pop",
]

class TextAnimation(EditingModel):
    preset: TextAnimationPreset = "none"
    in_ms: int = Field(default=300, ge=0, le=10000)
    out_ms: int = Field(default=300, ge=0, le=10000)
    distance_px: int = Field(default=40, ge=0, le=400)
    easing: Literal["linear", "ease_in", "ease_out", "ease_in_out"] = "ease_out"
```

修改：

```python
class TextVisualStyle(EditingModel):
    ...
    animation: TextAnimation | None = None
```

兼容：

- 旧工程中的 `animation` 可能是 `{}`/`null`；Pydantic 默认值处理。
- 不需要单独升级；这些字段已随 P0 落地时的 schema 1.6 合并（当前 1.7）。
- `typewriter` 暂不在 P1 范围；后续单独设计。

### 5.3 动画语义（必须前后端一致）

时间：

- `local_ms = timeline_time - item.timeline_start_ms`
- `duration = item.duration_ms`
- `in_ms = min(animation.in_ms, duration)`
- `out_ms = min(animation.out_ms, max(0, duration - in_ms))`
- 如果 `in_ms + out_ms > duration`，按比例缩小。

入场：

- `t_in = clamp(local_ms / in_ms, 0, 1)`，按 easing 映射；
- 出场：
  - `t_out = clamp((duration - local_ms) / out_ms, 0, 1)`，按 easing 映射；
- `progress = min(t_in, t_out)`。

预设：

| preset | opacity | offset_y | scale |
| --- | --- | --- | --- |
| `fade` | `progress` | 0 | 1 |
| `slide_up` | `progress` | `distance * (1 - progress)` | 1 |
| `slide_down` | `progress` | `-distance * (1 - progress)` | 1 |
| `pop` | `progress` | 0 | `0.85 + 0.15 * progress` |
| `none` | 1 | 0 | 1 |

说明：

- `offset_y` 正值向下；和现有 transform 的 y 方向保持一致。
- 最终位置 = item transform（相对画面中心） + 动画 offset；文字样式不再提供位置，`position.anchor` 只决定文字块的左/中/右对齐基准。
- 最终 opacity = item transform opacity × 动画 opacity。
- 缩放以文字块中心为锚点。

### 5.4 后端实现

修改 `backend/app/rendering/text_render.py`：

- 新增 `evaluate_text_animation(animation, local_ms, duration_ms) -> {opacity, offset_y, scale}`。
- `render_text_layer()`：
  1. 取缓存的 `TextBlock`；
  2. 按动画 scale 缩放 block image；
  3. 按动画 offset_y 平移；
  4. 应用动画 opacity；
  5. 再走现有 item transform（scale/rotate/opacity/x/y）；
  6. 合成到画布。
- 注意缓存：`TextBlock` 可以缓存；动画只影响缩放/平移/透明度，不需要重新排版。
- `render_text_block()` 不变。

前端：

- 新增 `frontend/src/utils/textAnimation.ts`，实现同一套公式。
- `PreviewStage.textLayerStyle()`：
  - `animation` 值合并进 CSS `opacity`、`transform`；
  - 保持 `willChange`。
- `TextInspector.vue`：
  - 动画预设下拉；
  - 入场时长、出场时长、距离、easing；
  - 修改后按现有样式保存逻辑写入共享样式或独立样式；
  - 共享样式提示“所有引用字幕会一起变化”。

### 5.5 测试

- 后端单测：
  - `none`、`fade`、`slide_up`、`slide_down`、`pop` 在 t=0、入场中、稳定段、出场中、结束时的 opacity/offset/scale；
  - `in+out > duration` 的比例缩小；
  - 渲染一帧，检查文字块 bbox 随 offset 移动。
- 前端：
  - 类型检查；
  - 手动对比同一时间点的预览与导出帧。
- Golden：
  - 固定字体、固定文本，导出 t=首帧、入场中点、稳定段、出场中点四张 PNG 对比。

### 5.6 验收标准

- 四种预设都能在预览和导出中看到一致效果。
- 动画不影响文字排版/换行。
- 旧工程无动画时行为不变。
- 共享样式动画修改后，所有引用字幕一起变化。
- 关键帧 transform 和动画可以叠加，结果可预测。

---

## 6. P2：原子批量编辑 + 复制/粘贴/复制片段

> 状态：已完成。`POST /editing/transactions`（add/update/delete、dry-run、幂等）一次校验一次写盘；前端 Ctrl+C / Ctrl+V / Ctrl+D。

### 6.1 用户动作

- 框选多个片段，复制，把播放头移到某处，粘贴；所有片段一次性出现。
- 选中片段，按 Ctrl+D 复制一份到后面。
- 一次撤销把所有粘贴出来的片段一起删掉。
- 如果其中某个片段位置非法，整次粘贴失败，时间线不变。

### 6.2 为什么需要

- 人编辑多片段时，逐个 API 调用容易出现半成品；
- 未来 Agent 应用整份计划也需要一个原子入口；
- 这也是“批量编辑”工作台能力，不是 Agent 专属。

### 6.3 API（第一版）

新增：

```http
POST /api/projects/{project_id}/editing/transactions
```

请求：

```json
{
  "operations": [
    {"op": "add_item", "payload": {...}},
    {"op": "update_item", "item_id": "itm_x", "payload": {...}},
    {"op": "delete_item", "item_id": "itm_y", "payload": {...}}
  ],
  "dry_run": false,
  "expected_revision": 12,
  "idempotency_key": "ui-paste-01"
}
```

第一版仅支持：

- `add_item`（clip/text/overlay）
- `update_item`
- `delete_item`

后续再加效果/转场/轨道操作。

响应：

- `200` / `201`：返回最终 sequence、created/updated/deleted items、warnings；
- `dry_run=true`：只校验，不写盘，返回 issues/warnings；
- `422`：任一 operation 非法；
- `409`：revision 冲突。

### 6.4 后端实现要点

难点：现有 `TimelineMixin` 的 `_add_*_locked` / `_update_*_locked` 都直接调 `_finalize` 写盘。

建议分两步：

1. **抽取纯变更函数**：
   - `apply_add_item(document, sequence, request, now) -> created_items`
   - `apply_update_item(document, sequence, item_id, request, now) -> updated_items`
   - `apply_delete_item(document, sequence, item_id, request, now) -> deleted_ids`
   - 这些函数只修改传入的文档副本，不写盘。
2. **事务执行器**：
   - 加载文档；
   - `candidate = document.model_copy(deep=True)`；
   - 按 operations 顺序调用纯变更函数；
   - 统一跑 `validate_document(candidate)`；
   - 失败：不写盘，返回问题；
   - 成功：一次 `_finalize`/一次 change log/一次 undo 快照。
   - 在 change log 中记录 `operation="transaction"` 和每个子操作的摘要。

不要：

- 在事务内调用会自己 lock/finalize 的公开方法；
- 写多次文件；
- 把部分成功当作成功。

### 6.5 前端：复制/粘贴

`useEditingStore`：

- `clipboard`：保存被复制片段的深拷贝（clip/text/overlay），包含相对时间、transform、effects、text style。
- `copySelection()`：复制当前选中项；保持相对时间。
- `pasteAtPlayhead()`：
  - 计算每个片段的新 `timeline_start_ms = playhead + (原 start - 选区最早 start)`；
  - 新 ID、`provenance.created_by="user"`；
  - 调用事务接口；
  - 选中粘贴出的片段。
- `duplicateSelection(offsetMs=0)`：
  - 类似粘贴，但以原片段位置 + 偏移为基准；
  - 默认偏移 = 片段时长。
- 联动组：
  - 复制视频片段时，如果其联动音频也被选中，两个都复制；
  - 新片段建立新的联动组，避免和原组混在一起；
  - 第一版可以先复制为无联动，文档标注限制，后续补齐。

快捷键：

- `Ctrl/Cmd+C`：复制；
- `Ctrl/Cmd+V`：粘贴到播放头；
- `Ctrl/Cmd+D`：原位向后复制一份。

### 6.6 测试

- 事务：
  - 多操作成功一次写盘；
  - 任一操作失败全部回滚；
  - dry_run 不写盘；
  - 幂等重放；
  - revision 冲突。
- 复制/粘贴：
  - 单片段、多片段、跨轨道；
  - 相对时间保持；
  - 撤销一次全部消失；
  - 文本样式/transform/effects 被复制。
- 前端手动验收。

### 6.7 验收标准

- 粘贴多个片段只产生一次 revision。
- 撤销一次全部撤销。
- 任一目标位置重叠/非法时整次粘贴失败，时间线不变。
- dry-run 能返回可读的冲突列表。

---

## 7. P2：素材替换 / 重新导入 / 断链重连

> 状态：已完成。`PUT /projects/{id}/assets/{asset_id}/content`（clamp 可选）保留 asset/media ID；在线素材 `replace=true` 更新项目副本；素材池右键“替换/重新关联/更新到最新版本”。

### 7.1 用户动作

- 素材池里选中一个视频/图片/音频，点“替换素材”，选择新文件。
- 时间线上的引用位置、裁剪、效果、字幕都不变。
- 在线素材更新后，项目里可以“重新导入/更新”，保留素材 ID 和时间线引用。
- 素材文件丢失（离线）时，可以“重新关联”到本地文件。

### 7.2 API

新增：

```http
PUT /api/projects/{project_id}/assets/{asset_id}/content
Content-Type: multipart/form-data

file=@new.mp4
```

- 保留 `asset.id`，尽量保留 `media_id`；
- 更新 `MediaFile` 的文件名、路径、大小；
- 更新 `EditingAsset.source` 的 relative_path/sha256/probe；
- 重新探测时长/分辨率/音频；
- 时间线片段仍引用同一个 `asset_id`；
- 如果新素材时长变短，片段 `source.out_ms` 超出时：
  - 默认拒绝（422），并列出受影响片段；
  - 支持 `clamp=true` 将出点夹到新时长，并写 warning。

在线更新：

```http
POST /api/projects/{project_id}/asset-library/import
{
  "library_asset_id": "bgm_xxx",
  "replace": true
}
```

- 已导入时重新下载，覆盖项目副本；
- 保留 `EditingAsset.id`/`asset_id`；
- 更新 sha256/version；
- 字体/效果更新走各自已有的安装逻辑。

### 7.3 实现要点

- 文件写入使用原子替换：先写临时文件，再替换旧文件；失败恢复旧文件。
- 数据库事务：先更新文件，再提交 DB；失败删除新文件/恢复旧文件。
- 音频/视频/图片分别校验文件头。
- 更新后调用 `validate_document`；如果片段越界，按上面的策略处理。
- 字体替换：更新 `document.fonts` 记录和字体文件；需要校验新字体。
- 效果替换：更新 `.installs.json` 和本地 manifest/LUT；失败回滚。

### 7.4 前端

- AssetPool 卡片/右键菜单新增“替换素材”。
- 文件选择对话框，复用上传校验。
- 替换前提示“时间线引用会保留，但裁剪范围可能失效”。
- 替换后刷新工程；离线素材显示“重新关联”。
- 在线素材显示“更新到最新版本”。

### 7.5 测试

- 替换视频/图片/音频成功；
- 新素材时长更短时默认 422；
- clamp 模式写 warning；
- 替换失败旧文件仍可用；
- 在线替换保留 asset id；
- 片段引用不变。

### 7.6 验收标准

- 替换后时间线不需要重新添加片段。
- 失败不会破坏原素材。
- 旧素材文件被清理，不残留孤儿文件。

---

## 8. P2：叠加层效果

> 状态：已完成。`OverlayItem.effects` 复用滤镜 manifest；导出在叠加层栅格化后应用滤镜链，预览用同一套 SVG/WebGL 滤镜。

### 8.1 用户动作

- 选中图片/艺术字叠加层，加一个滤镜/模糊/锐化；
- 效果只作用于叠加层，不影响下面的视频；
- 可以和混合模式、透明度、变换叠加。

### 8.2 后端

- `OverlayItem.effects` 允许非空；
- 校验目标为 `video`；
- 在叠加层构建与滤镜应用路径中（`backend/app/rendering/engine.py` 组装图层，`rendering/filters.py` 编译滤镜链，`rendering/ffmpeg_filters.py` 生成 FFmpeg 滤镜图）：
  1. 加载/光栅化出 RGBA overlay image；
  2. 应用 `compile_filter_chain(item, cache)` + `apply_filter_chain()`；
  3. 再走 transform/blend。
- 复用现有滤镜 manifest 体系；
- 不支持：

  - 轨道级效果；
  - 叠加层音频效果；
  - 转场效果。

### 8.3 前端

- `EffectInspector` 支持选中 overlay item；
- 或在“叠加”检查器里加“效果”区块；
- 效果列表、参数、启用/禁用与视频片段一致；
- 预览用与导出一致的滤镜链（前端 `filterPipeline` 支持图片层）。

### 8.4 测试

- 图片叠加加 LUT/模糊，导出帧变化；
- 艺术字叠加加滤镜；
- 效果开关/参数更新；
- 撤销。

### 8.5 验收标准

- 叠加层效果只影响自身；
- 预览和导出视觉一致；
- 旧工程无 overlay 效果时行为不变。

---

## 9. P3：区间渲染 / 草稿渲染 / 音频波形

> 状态：已完成。渲染请求支持 `start_ms/end_ms` 与 `quality`；新增 `GET /media/{media_id}/waveform`，时间线音频片段显示缓存波形。

### 9.1 区间渲染

- 渲染请求增加 `start_ms`、`end_ms`；
- 只渲染选区，输出时长 = end - start；
- 前端 RenderDialog 增加“仅导出选区”；
- 验收：时间线、封面、音频都按区间处理。

### 9.2 草稿渲染

- 渲染请求增加 `quality: "draft" | "standard" | "high"`；
- draft：更低分辨率/码率，快速预览；
- 不改变最终导出逻辑；
- 验收：draft 明显更快，文件更小。

### 9.3 音频波形

- 后端生成音频峰值数据：
  - `GET /api/projects/{id}/media/{media_id}/waveform?points=2000`；
  - 返回归一化 peaks（0..1），或 PNG；
  - 缓存到项目目录。
- 前端在音频片段上绘制波形；
- 大文件异步生成/缓存；
- 验收：音频轨显示波形，缩放时清晰。

---

## 10. 横切要求

### 10.1 Schema

- 本文 P0/P1 需要的字段已在 schema `1.6` 合并（当前 `1.7`）；
- `migrate_v1_5_to_v1_6()` 只补默认值（已完成）；
- 更新 `test_editing_migration.py` 的版本/ revision 断言；
- 旧工程打开后行为不变。

### 10.2 错误与校验

- 所有新字段由后端统一校验；
- 错误使用现有 `EditingValidationError` / `EDITING_VALIDATION_FAILED`；
- 错误信息必须指出具体字段和原因。

### 10.3 幂等与并发

- 新端点必须支持 `expected_revision`；
- 需要重试的操作支持 `idempotency_key`；
- 一次事务只产生一个 revision。

### 10.4 撤销

- 每个用户动作一次撤销；
- 批量/事务/包络修改/替换都必须可一次撤销；
- 复用现有 undo/snapshot 机制。

### 10.5 审计

- 工作台阶段保持 `actor="user"`；
- 新能力不要提前引入 Agent 专用 actor；
- 但变更摘要要能看出“包络修改”“替换素材”“事务”等操作。

### 10.6 测试

每个能力至少：

- 后端单元测试；
- API 测试；
- schema 迁移测试；
- 前端 `npm run type-check` / `npm run build`；
- 预览/导出视觉或音频一致性测试。

---

## 11. 建议实施顺序

```text
1. schema 1.6 + AudioEnvelopePoint + ClipItem 字段 + 迁移（已完成）
2. 后端 audio_envelope 公式 + render_audio 接入 + 测试
3. 前端预览 audioTimeGain + ClipInspector 淡入淡出/包络 UI
4. 对白区间读模型 + 音频策略明确化 + 测试
5. TextAnimation 模型 + 后端渲染 + 前端预览/UI + golden
6. 事务执行器 + 复制/粘贴/复制片段
7. 素材替换/重新导入
8. 叠加层效果
9. 区间/草稿渲染、音频波形
```

每一步都应保持主分支可运行：

- 旧工程可打开；
- 现有测试全绿；
- 前端可构建；
- 新功能有独立测试。

---

## 12. 完成定义（Definition of Done）

一个能力完成，必须同时满足：

- [ ] 数据模型/迁移完成，旧工程兼容
- [ ] 后端校验完整，非法输入返回 422
- [ ] API 支持 revision + 幂等（如适用）
- [ ] 预览与导出一致
- [ ] 可一次撤销
- [ ] 前端入口清晰，人可独立完成操作
- [ ] 有后端单测/API 测试
- [ ] 前端 type-check/build 通过
- [ ] 文档更新
- [ ] 没有引入 Agent 专用逻辑

---

## 13. 能力契约模板

后续新增能力时，复制这个模板填写：

```md
## 能力：<名称>

### 用户动作
...

### 输入
...

### 输出
...

### 前置条件 / 约束
...

### 原子性
- 是否单次写盘：
- 失败回滚：

### 幂等 / 并发
- expected_revision：
- idempotency_key：

### 撤销 / 审计
- 是否一次撤销：
- change log operation：

### 错误
| code | 场景 | 用户可读信息 |
| --- | --- | --- |

### 预览 / 导出一致性
...

### 测试
- 后端：
- 前端：
- golden：

### 验收标准
- [ ] ...
```

---

## 14. 明确不做

本阶段不做：

- Agent 工具定义/编排/提示词；
- 结构化 `motion_graphics`；
- 多机位、蒙版、跟踪、专业调色面板；
- 移动端；
- 云端协作；
- 素材库 Admin 功能扩展。

这些能力等剪辑工作台契约稳定后再单独设计。