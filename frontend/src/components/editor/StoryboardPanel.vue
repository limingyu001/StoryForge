<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Plus, Refresh, VideoPlay } from '@element-plus/icons-vue'

import {
  isClipItem,
  type EditingCandidateRef,
  type EditingShot,
  type ShotStatus,
} from '@/types/editing'
import { useEditingStore } from '@/stores/editing'
import { useStoryboardStore } from '@/stores/storyboard'
import { formatDuration } from '@/utils/time'

const editing = useEditingStore()
const board = useStoryboardStore()

const adding = ref(false)
const intent = ref('')
const target = ref(6000)
const rangeMin = ref(4000)
const rangeMax = ref(8000)

const editingShotId = ref<string | null>(null)
const editIntent = ref('')
const editTarget = ref(6000)
const editMin = ref(0)
const editMax = ref(0)
const editStatus = ref<ShotStatus>('draft')
const editNotes = ref('')

const storyboard = computed(() => board.storyboard)
const reconcileByShot = computed(() => {
  const map: Record<string, { status: string; actual: number; deviation: number }> = {}
  for (const shot of board.reconcile?.shots ?? []) {
    map[shot.shot_id] = {
      status: shot.status,
      actual: shot.actual_duration_ms,
      deviation: shot.deviation_ms,
    }
  }
  return map
})
const selectedClipCandidate = computed<EditingCandidateRef | null>(() => {
  const item = editing.selectedItem
  if (!item || !isClipItem(item)) return null
  return {
    asset_id: item.source.asset_id,
    in_ms: item.source.in_ms,
    out_ms: item.source.out_ms,
    score: null,
    reason: '来自当前片段',
  }
})

watch(
  () => [
    editing.project?.project_id,
    storyboard.value?.id,
    storyboard.value?.revision,
    editing.sequence?.revision,
  ],
  () => {
    if (storyboard.value) void board.loadReconcile()
  },
  { immediate: true },
)

async function createBoard(): Promise<void> {
  try {
    const { value } = await ElMessageBox.prompt('给故事板起个名字', '新建故事板', {
      inputValue: '主故事板',
      confirmButtonText: '创建',
      cancelButtonText: '取消',
    })
    if (value) await board.create(value)
  } catch {
    // Cancelled.
  }
}

async function addShot(): Promise<void> {
  if (!intent.value.trim()) {
    ElMessage.warning('先写一句镜头意图')
    return
  }
  const ok = await board.addShot({
    intent: intent.value.trim(),
    duration_target_ms: Math.max(1, Math.round(target.value)),
    duration_range_ms: [Math.round(rangeMin.value), Math.round(rangeMax.value)],
    candidate_refs: [],
  })
  if (ok) {
    adding.value = false
    intent.value = ''
  } else if (board.error) {
    ElMessage.error(board.error)
  }
}

async function addCandidate(shot: EditingShot): Promise<void> {
  const candidate = selectedClipCandidate.value
  if (!candidate) {
    ElMessage.warning('先选中一个视频片段，再把它添加为候选')
    return
  }
  const ok = await board.updateShot(shot.id, {
    candidate_refs: [...shot.candidate_refs, candidate],
  })
  if (!ok && board.error) ElMessage.error(board.error)
}

async function place(shot: EditingShot, candidate: EditingCandidateRef): Promise<void> {
  const ok = await board.placeShot(shot, candidate)
  if (!ok && board.error) ElMessage.error(board.error)
}

function startEdit(shot: EditingShot): void {
  editingShotId.value = shot.id
  editIntent.value = shot.intent
  editTarget.value = shot.duration_target_ms
  editMin.value = shot.duration_range_ms[0]
  editMax.value = shot.duration_range_ms[1]
  editStatus.value = shot.status
  editNotes.value = shot.notes ?? ''
}

async function saveEdit(shot: EditingShot): Promise<void> {
  const ok = await board.updateShot(shot.id, {
    intent: editIntent.value.trim(),
    duration_target_ms: Math.max(1, Math.round(editTarget.value)),
    duration_range_ms: [Math.round(editMin.value), Math.round(editMax.value)],
    status: editStatus.value,
    notes: editNotes.value.trim() || null,
  })
  if (ok) {
    editingShotId.value = null
  } else if (board.error) {
    ElMessage.error(board.error)
  }
}

async function removeShot(shot: EditingShot): Promise<void> {
  try {
    await ElMessageBox.confirm('删除这个镜头？', '删除镜头', {
      type: 'warning',
      confirmButtonText: '删除',
      cancelButtonText: '取消',
    })
  } catch {
    return
  }
  await board.deleteShot(shot.id)
}

async function approve(): Promise<void> {
  try {
    await ElMessageBox.confirm(
      '批准后时间线可以绑定这一版故事板。批准后仍可继续修改。',
      '批准故事板',
      { confirmButtonText: '批准', cancelButtonText: '先不用' },
    )
  } catch {
    return
  }
  const ok = await board.approve()
  if (ok) ElMessage.success('故事板已批准')
  else if (board.error) ElMessage.error(board.error)
}

async function bind(): Promise<void> {
  const ok = await board.bind()
  if (ok) ElMessage.success('时间线已绑定当前故事板版本')
  else if (board.error) ElMessage.error(board.error)
}

async function runValidate(): Promise<void> {
  const ok = await board.runValidation()
  if (!ok && board.validation?.issues.length) {
    ElMessage.warning(board.validation.issues[0])
  } else if (board.error) {
    ElMessage.error(board.error)
  }
}
</script>

<template>
  <section class="storyboard-panel">
    <header class="panel-head">
      <div>
        <h2>故事板</h2>
        <p>{{ storyboard ? `第 ${storyboard.revision} 版` : '还没有故事板' }}</p>
      </div>
      <div v-if="storyboard" class="panel-actions">
        <el-button size="small" @click="runValidate">校验</el-button>
        <el-button
          v-if="storyboard.status !== 'approved'"
          size="small"
          type="primary"
          :loading="board.busy"
          @click="approve"
        >
          批准
        </el-button>
        <el-button v-else size="small" :loading="board.busy" @click="bind">
          绑定时间线
        </el-button>
      </div>
    </header>

    <div v-if="!storyboard" class="board-empty">
      <h3>还没有故事板</h3>
      <p>还没有故事板。先写几个镜头，或者直接从素材铺片。</p>
      <el-button type="primary" :loading="board.busy" @click="createBoard">
        <el-icon><Plus /></el-icon>
        新建故事板
      </el-button>
    </div>

    <template v-else>
      <div v-if="storyboard.status !== 'approved'" class="board-note">
        故事板还没批准，批准后才能绑定时间线。
      </div>
      <div v-if="board.isStale" class="board-note board-note--stale">
        故事板已更新，当前时间线仍基于第
        {{ editing.sequence?.storyboard_ref?.revision ?? 1 }} 版。
      </div>

      <div class="board-title-row">
        <strong>{{ storyboard.name }}</strong>
        <span class="board-status" :class="`board-status--${storyboard.status}`">
          {{ storyboard.status === 'approved' ? '已批准' : '草稿' }}
        </span>
        <span class="board-target">目标 {{ formatDuration(storyboard.target_duration_ms) }}</span>
      </div>

      <div class="shot-list">
        <article
          v-for="shot in storyboard.shots"
          :key="shot.id"
          class="shot-card"
          :class="{ 'shot-card--selected': board.selectedShotId === shot.id }"
          @click="board.selectShot(shot.id)"
        >
          <div class="shot-head">
            <span class="shot-order">{{ shot.order }}</span>
            <div class="shot-copy">
              <strong>{{ shot.intent || '未命名镜头' }}</strong>
              <span>
                目标 {{ formatDuration(shot.duration_target_ms) }} ·
                候选 {{ shot.candidate_refs.length }}
              </span>
            </div>
            <span
              v-if="reconcileByShot[shot.id]"
              class="shot-state"
              :class="`shot-state--${reconcileByShot[shot.id].status}`"
            >
              {{
                reconcileByShot[shot.id].status === 'landed'
                  ? '已落地'
                  : reconcileByShot[shot.id].status === 'missing'
                    ? '缺失'
                    : `偏离 ${reconcileByShot[shot.id].deviation}ms`
              }}
            </span>
          </div>

          <div v-if="shot.candidate_refs.length" class="candidate-list">
            <div
              v-for="(candidate, index) in shot.candidate_refs"
              :key="`${candidate.in_ms}-${candidate.out_ms}-${index}`"
              class="candidate-row"
            >
              <span class="candidate-time">
                {{ formatDuration(candidate.in_ms) }} - {{ formatDuration(candidate.out_ms) }}
              </span>
              <span class="candidate-reason">{{ candidate.reason || '候选区间' }}</span>
              <el-button
                size="small"
                type="primary"
                text
                @click.stop="place(shot, candidate)"
              >
                <el-icon><VideoPlay /></el-icon>
                铺到 V1
              </el-button>
            </div>
          </div>
          <p v-else class="candidate-empty">还没有候选区间。</p>

          <div v-if="editingShotId === shot.id" class="shot-edit">
            <el-input v-model="editIntent" size="small" placeholder="镜头意图" />
            <div class="shot-form-row">
              <label>目标<input v-model.number="editTarget" type="number" min="1" /></label>
              <label>最短<input v-model.number="editMin" type="number" min="0" /></label>
              <label>最长<input v-model.number="editMax" type="number" min="0" /></label>
              <label>
                状态
                <select v-model="editStatus">
                  <option value="draft">草稿</option>
                  <option value="approved">通过</option>
                  <option value="rejected">否决</option>
                </select>
              </label>
            </div>
            <el-input v-model="editNotes" size="small" placeholder="备注" />
            <div class="shot-form-actions">
              <el-button size="small" @click="editingShotId = null">取消</el-button>
              <el-button size="small" type="primary" :loading="board.busy" @click="saveEdit(shot)">
                保存
              </el-button>
            </div>
          </div>
          <div v-else class="shot-actions">
            <el-button size="small" text @click.stop="addCandidate(shot)">
              <el-icon><Plus /></el-icon>
              用当前片段作候选
            </el-button>
            <el-button size="small" text @click.stop="startEdit(shot)">编辑</el-button>
            <el-button size="small" text type="danger" @click.stop="removeShot(shot)">
              删除
            </el-button>
          </div>
        </article>
      </div>

      <div v-if="adding" class="shot-form">
        <el-input v-model="intent" size="small" placeholder="镜头意图，比如：用第一句回答开场" />
        <div class="shot-form-row">
          <label>目标 ms<input v-model.number="target" type="number" min="1" /></label>
          <label>最短<input v-model.number="rangeMin" type="number" min="0" /></label>
          <label>最长<input v-model.number="rangeMax" type="number" min="0" /></label>
        </div>
        <div class="shot-form-actions">
          <el-button size="small" @click="adding = false">取消</el-button>
          <el-button size="small" type="primary" :loading="board.busy" @click="addShot">
            保存镜头
          </el-button>
        </div>
      </div>

      <el-button v-else class="add-shot" size="small" @click="adding = true">
        <el-icon><Plus /></el-icon>
        添加镜头
      </el-button>

      <div v-if="board.validation && !board.validation.valid" class="board-alert">
        {{ board.validation.issues.slice(0, 3).join('；') }}
      </div>
      <div v-else-if="board.validation?.warnings.length" class="board-warn">
        {{ board.validation.warnings.slice(0, 3).join('；') }}
      </div>
      <div v-if="board.error" class="board-alert">{{ board.error }}</div>
      <div class="reconcile-foot">
        <el-button size="small" text @click="board.loadReconcile">
          <el-icon><Refresh /></el-icon>
          刷新对账
        </el-button>
        <span v-if="board.reconcile">
          {{ board.reconcile.shots.filter((shot) => shot.missing).length }} 个缺失镜头
        </span>
      </div>
    </template>
  </section>
</template>

<style scoped>
.storyboard-panel {
  display: flex;
  min-height: 0;
  flex-direction: column;
  overflow: hidden;
  border: 1px solid var(--line);
  border-radius: 16px;
  background: #ffffff;
}

.panel-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
  padding: 14px 14px 12px;
  border-bottom: 1px solid var(--line);
}

.panel-head h2 {
  font-family: var(--font-display);
  font-size: 16px;
  font-weight: 700;
}

.panel-head p {
  margin-top: 2px;
  color: var(--faint);
  font-size: 10px;
}

.panel-actions {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 4px;
}

.board-empty {
  display: flex;
  align-items: center;
  flex: 1;
  flex-direction: column;
  justify-content: center;
  padding: 34px 18px;
  text-align: center;
}

.board-empty h3 {
  font-size: 13px;
  font-weight: 600;
}

.board-empty p {
  margin: 5px 0 14px;
  color: var(--faint);
  font-size: 11px;
  line-height: 1.6;
}

.board-note {
  padding: 7px 14px;
  border-bottom: 1px solid #f4e3c5;
  color: #8a7560;
  font-size: 10px;
  background: #fdf8ee;
}

.board-note--stale {
  border-bottom-color: #d9e6f0;
  color: #527d9e;
  background: #f2f7fb;
}

.board-title-row {
  display: flex;
  align-items: center;
  gap: 7px;
  padding: 10px 14px 6px;
}

.board-title-row strong {
  font-size: 13px;
}

.board-status {
  padding: 1px 6px;
  border-radius: 999px;
  color: var(--muted);
  font-size: 9px;
  background: var(--surface-soft);
}

.board-status--approved {
  color: #3f7a5c;
  background: #e4f2e9;
}

.board-target {
  margin-left: auto;
  color: var(--faint);
  font-size: 9px;
}

.shot-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  overflow-y: auto;
  padding: 6px 10px;
}

.shot-card {
  padding: 9px 10px;
  border: 1px solid var(--line);
  border-radius: 10px;
  background: #fbfcfa;
  cursor: pointer;
}

.shot-card--selected {
  border-color: var(--ember);
  background: #ffffff;
}

.shot-head {
  display: flex;
  align-items: flex-start;
  gap: 7px;
}

.shot-order {
  display: grid;
  width: 20px;
  height: 20px;
  flex: 0 0 auto;
  place-items: center;
  border-radius: 50%;
  color: var(--ember-bright);
  font-family: var(--font-mono);
  font-size: 9px;
  background: var(--ember-soft);
}

.shot-copy {
  display: flex;
  min-width: 0;
  flex: 1;
  flex-direction: column;
  gap: 2px;
}

.shot-copy strong {
  overflow: hidden;
  color: var(--text-soft);
  font-size: 11px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.shot-copy span {
  color: var(--faint);
  font-size: 9px;
}

.shot-state {
  flex: 0 0 auto;
  padding: 1px 5px;
  border-radius: 999px;
  color: var(--faint);
  font-size: 8px;
  background: var(--surface-soft);
}

.shot-state--landed {
  color: #3f7a5c;
  background: #e4f2e9;
}

.shot-state--missing {
  color: #b55f54;
  background: #fbe9e7;
}

.shot-state--deviation {
  color: #a97623;
  background: #fdf1dc;
}

.candidate-list {
  display: flex;
  flex-direction: column;
  gap: 3px;
  margin-top: 6px;
  padding-top: 6px;
  border-top: 1px dashed var(--line);
}

.candidate-row {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 9px;
}

.candidate-time {
  flex: 0 0 auto;
  color: var(--ember-bright);
  font-family: var(--font-mono);
}

.candidate-reason {
  overflow: hidden;
  flex: 1;
  color: var(--faint);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.candidate-empty {
  margin-top: 6px;
  color: var(--faint);
  font-size: 9px;
}

.shot-actions {
  display: flex;
  justify-content: space-between;
  margin-top: 4px;
}

.shot-edit {
  display: flex;
  flex-direction: column;
  gap: 5px;
  margin-top: 6px;
  padding-top: 6px;
  border-top: 1px dashed var(--line);
}

.shot-edit select {
  padding: 3px 4px;
  border: 1px solid var(--line);
  border-radius: 5px;
  font-size: 10px;
}

.shot-form {
  margin: 4px 10px;
  padding: 10px;
  border: 1px solid var(--line);
  border-radius: 10px;
  background: #fbfcfa;
}

.shot-form-row {
  display: flex;
  gap: 6px;
  margin-top: 7px;
}

.shot-form-row label {
  display: flex;
  flex-direction: column;
  gap: 2px;
  color: var(--faint);
  font-size: 8px;
}

.shot-form-row input {
  width: 64px;
  padding: 4px 5px;
  border: 1px solid var(--line);
  border-radius: 5px;
  font-size: 10px;
}

.shot-form-actions {
  display: flex;
  justify-content: flex-end;
  gap: 4px;
  margin-top: 8px;
}

.add-shot {
  margin: 4px 10px 8px;
}

.board-alert,
.board-warn {
  margin: 4px 10px;
  padding: 6px 8px;
  border-radius: 7px;
  color: #a8584d;
  font-size: 9px;
  line-height: 1.5;
  background: #fdf4f2;
}

.board-warn {
  color: #8a7560;
  background: #fdf8ee;
}

.reconcile-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-top: auto;
  padding: 7px 12px;
  border-top: 1px solid var(--line);
  color: var(--faint);
  font-size: 9px;
  background: #fbfcfa;
}
/* ===== Gether Bold UI 皮肤层（追加，靠后覆盖） ===== */

.list-label,
.history-label,
.param-label,
.output-label,
.audio-section-head,
.section-head,
.row-note,
.board-note,
.transcript-meta {
  color: var(--bold-muted, #5f5f57);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 800;
  letter-spacing: 0.14em;
  text-transform: uppercase;
}

.panel-head,
.filter-head,
.inspector-head,
.speed-head,
.render-current-head {
  padding-bottom: 8px;
  border-bottom: 2px solid var(--bold-ink, #0a0a0a);
}

.panel-head h2,
.panel-head h3,
.filter-head h2,
.inspector-head h2,
.speed-head h2,
.render-current-head h2 {
  margin: 0;
  color: var(--bold-ink, #0a0a0a);
  font-family: var(--bold-display, sans-serif);
  font-size: 14px;
  font-weight: 900;
  letter-spacing: -0.02em;
}

.empty-mark {
  color: var(--bold-ink, #0a0a0a);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 800;
  letter-spacing: 0.14em;
  text-transform: uppercase;
}
.type-chip,
.imported-badge,
.type-badge,
.shot-order,
.shot-state,
.board-status,
.track-count,
.offline-tag,
.preset-chip,
.speed-mode,
.cover-mode,
.output-chip,
.segment-time,
.segment-speaker,
.candidate-time,
.applied-title {
  padding: 1px 6px;
  color: var(--bold-ink, #0a0a0a);
  background: var(--bold-panel, #fffdf4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 800;
  letter-spacing: 0.08em;
  line-height: 1.6;
  text-transform: uppercase;
  white-space: nowrap;
}

.shot-state--approved,
.board-status--approved,
.shot-state--landed,
.speed-mode--active,
.cover-mode--active,
.output-chip--active,
.preset-chip.is-active,
.type-chip.is-active,
.imported-badge {
  color: var(--bold-acid-ink, #080b20);
  background: var(--bold-acid, #6f8cff);
}

.shot-state--deviation {
  color: var(--bold-ink, #0a0a0a);
  background: var(--bold-warn, #ffcf6b);
}

.shot-state--missing,
.offline-tag {
  color: #fff;
  background: var(--bold-red, #ff3b30);
}

.shot-card {
  background: var(--bold-panel, #fffdf4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  transition:
    transform 0.16s var(--bold-ease, ease),
    box-shadow 0.16s var(--bold-ease, ease),
    background-color 0.16s var(--bold-ease, ease);
}

.shot-card:hover {
  box-shadow: 4px 4px 0 var(--bold-ink, #0a0a0a);
  transform: translate(-2px, -2px);
}

.shot-card--selected {
  color: var(--bold-acid-ink, #080b20);
  background: var(--bold-acid, #6f8cff);
  box-shadow: inset 0 0 0 2px var(--bold-ink, #0a0a0a);
}

.candidate-row {
  background: var(--bold-panel, #fffdf4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  transition:
    transform 0.16s var(--bold-ease, ease),
    box-shadow 0.16s var(--bold-ease, ease),
    background-color 0.16s var(--bold-ease, ease);
}

.candidate-row:hover {
  box-shadow: 4px 4px 0 var(--bold-ink, #0a0a0a);
  transform: translate(-2px, -2px);
}

.shot-head,
.shot-copy strong {
  color: var(--bold-ink, #0a0a0a);
  font-family: var(--bold-display, sans-serif);
  font-size: 12px;
  font-weight: 900;
}

.shot-copy span,
.candidate-reason,
.reconcile-foot {
  color: var(--bold-muted, #5f5f57);
  font-size: 11px;
  line-height: 1.7;
}

.shot-form,
.candidate-list {
  padding: 8px;
  background: var(--bold-paper, #f3f0e4);
  border: 2px solid var(--bold-ink, #0a0a0a);
}

.storyboard-panel :deep(button) {
  color: var(--bold-ink, #0a0a0a);
  background: var(--bold-panel, #fffdf4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  font-family: var(--bold-body, sans-serif);
  font-size: 11px;
  font-weight: 800;
  cursor: pointer;
}

.storyboard-panel :deep(.add-shot) {
  color: var(--bold-acid-ink, #080b20);
  background: var(--bold-acid, #6f8cff);
}

.board-warn, .board-alert, .board-note--stale {
  color: var(--bold-ink, #0a0a0a);
  background: var(--bold-warn, #ffcf6b);
  border: 2px solid var(--bold-ink, #0a0a0a);
  font-size: 11px;
  font-weight: 600;
}

.board-empty, .candidate-empty {
  color: var(--bold-muted, #5f5f57);
  background: var(--bold-paper, #f3f0e4);
  border: 2px dashed var(--bold-ink, #0a0a0a);
  font-size: 12px;
  text-align: center;
}

.storyboard-panel :deep(.el-button) {
  min-height: 26px;
  padding: 0 9px;
  color: var(--bold-ink, #0a0a0a);
  background: var(--bold-panel, #fffdf4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  font-family: var(--bold-body, sans-serif);
  font-size: 11px;
  font-weight: 800;
  box-shadow: none;
}

.storyboard-panel :deep(.el-button:hover:not(.is-disabled)) {
  color: var(--bold-panel, #fffdf4);
  background: var(--bold-ink, #0a0a0a);
}

.storyboard-panel :deep(.el-button--primary) {
  color: var(--bold-acid-ink, #080b20);
  background: var(--bold-acid, #6f8cff);
  border-color: var(--bold-ink, #0a0a0a);
}

.storyboard-panel :deep(.el-input__wrapper),
.storyboard-panel :deep(.el-select__wrapper),
.storyboard-panel :deep(.el-textarea__inner),
.storyboard-panel :deep(.el-input-number) {
  background: var(--bold-paper, #f3f0e4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  box-shadow: none;
}</style>