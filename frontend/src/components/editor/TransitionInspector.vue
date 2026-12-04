<script setup lang="ts">
import { computed, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { Delete, Plus } from '@element-plus/icons-vue'

import { isClipItem } from '@/types/editing'
import { useEditingStore } from '@/stores/editing'
import { formatDuration } from '@/utils/time'

const editing = useEditingStore()

const duration = ref(500)
const alignment = ref<'center' | 'start' | 'end'>('center')

const selectedTransition = computed(() => editing.selectedTransition)
const selectedItem = computed(() => editing.selectedItem)
const selectedTrack = computed(() => editing.selectedTrack)
const sequence = computed(() => editing.sequence)

const nextItem = computed(() => {
  const item = selectedItem.value
  const track = selectedTrack.value
  if (!item || !track) return null
  return (
    track.items
      .filter((entry) => entry.timeline_start_ms > item.timeline_start_ms)
      .sort((a, b) => a.timeline_start_ms - b.timeline_start_ms)[0] ?? null
  )
})

const canAdd = computed(
  () =>
    Boolean(
      selectedItem.value &&
        nextItem.value &&
        selectedTrack.value &&
        isClipItem(selectedItem.value) &&
        isClipItem(nextItem.value) &&
        selectedItem.value.timeline_end_ms === nextItem.value.timeline_start_ms &&
        selectedTrack.value.type !== 'subtitle',
    ),
)

const transitionType = computed<'cross_dissolve' | 'audio_crossfade'>(() =>
  selectedTrack.value?.type === 'audio' ? 'audio_crossfade' : 'cross_dissolve',
)

function itemName(itemId: string): string {
  const item = sequence.value?.tracks
    .flatMap((track) => track.items)
    .find((entry) => entry.id === itemId)
  if (!item) return itemId
  if (item.kind === 'text') return item.text.content
  return editing.assetsById[item.source.asset_id]?.name ?? itemId
}

async function add(): Promise<void> {
  const from = selectedItem.value
  const to = nextItem.value
  const track = selectedTrack.value
  if (!from || !to || !track) return
  const ok = await editing.addTransition({
    track_id: track.id,
    from_item_id: from.id,
    to_item_id: to.id,
    type: transitionType.value,
    duration_ms: Math.max(1, Math.round(duration.value)),
    alignment: alignment.value,
  })
  if (ok) ElMessage.success('转场已添加')
  else if (editing.error) ElMessage.error(editing.error)
}

async function updateDuration(value: number): Promise<void> {
  const transition = selectedTransition.value
  if (!transition) return
  const ok = await editing.updateTransition(transition.id, {
    duration_ms: Math.max(1, Math.round(value)),
  })
  if (!ok && editing.error) ElMessage.error(editing.error)
}

async function updateAlignment(value: 'center' | 'start' | 'end'): Promise<void> {
  const transition = selectedTransition.value
  if (!transition) return
  const ok = await editing.updateTransition(transition.id, { alignment: value })
  if (!ok && editing.error) ElMessage.error(editing.error)
}

async function remove(): Promise<void> {
  const transition = selectedTransition.value
  if (!transition) return
  const ok = await editing.removeTransition(transition.id)
  if (ok) ElMessage.success('转场已删除')
  else if (editing.error) ElMessage.error(editing.error)
}
</script>

<template>
  <section class="transition-inspector">
    <header class="panel-head">
      <div>
        <h2>转场</h2>
        <p>切点上的叠化 / 音频交叉淡化</p>
      </div>
    </header>

    <div v-if="selectedTransition" class="transition-current">
      <div class="transition-title">
        <strong>{{ selectedTransition.type }}</strong>
        <el-button size="small" type="danger" text @click="remove">
          <el-icon><Delete /></el-icon>
          删除
        </el-button>
      </div>
      <p class="transition-pair">
        {{ itemName(selectedTransition.from_item_id) }}
        →
        {{ itemName(selectedTransition.to_item_id) }}
      </p>
      <div class="transition-controls">
        <label>
          时长 ms
          <el-input-number
            size="small"
            :model-value="selectedTransition.duration_ms"
            :min="1"
            :step="100"
            :controls="false"
            @change="updateDuration(Number($event ?? 500))"
          />
        </label>
        <label>
          对齐
          <el-select
            size="small"
            :model-value="selectedTransition.alignment"
            @change="updateAlignment($event as 'center' | 'start' | 'end')"
          >
            <el-option label="居中" value="center" />
            <el-option label="从切点开始" value="start" />
            <el-option label="到切点结束" value="end" />
          </el-select>
        </label>
      </div>
      <span class="transition-length">
        占用 {{ formatDuration(selectedTransition.duration_ms) }}
      </span>
    </div>

    <div v-else class="transition-add">
      <p v-if="canAdd">
        在
        <strong>{{ itemName(selectedItem?.id ?? '') }}</strong>
        与
        <strong>{{ itemName(nextItem?.id ?? '') }}</strong>
        的切点添加转场。
      </p>
      <p v-else>选中两个首尾相接的片段，或点时间线上的转场图标。</p>
      <div class="transition-controls">
        <label>
          时长 ms
          <el-input-number
            v-model="duration"
            size="small"
            :min="1"
            :step="100"
            :controls="false"
          />
        </label>
        <label>
          对齐
          <el-select v-model="alignment" size="small">
            <el-option label="居中" value="center" />
            <el-option label="从切点开始" value="start" />
            <el-option label="到切点结束" value="end" />
          </el-select>
        </label>
      </div>
      <el-button
        size="small"
        type="primary"
        :disabled="!canAdd"
        :loading="editing.saving"
        @click="add"
      >
        <el-icon><Plus /></el-icon>
        添加 {{ transitionType === 'cross_dissolve' ? '叠化' : '音频交叉淡化' }}
      </el-button>
      <p class="transition-note">
        转场需要素材余量；余量不足时请缩短转场或换切点。
      </p>
    </div>

    <div class="transition-list">
      <span class="list-label">这条序列的转场</span>
      <button
        v-for="transition in sequence?.transitions ?? []"
        :key="transition.id"
        type="button"
        class="transition-row"
        :class="{ 'transition-row--active': transition.id === editing.selectedTransitionId }"
        @click="editing.selectTransition(transition.id)"
      >
        <span>{{ transition.type === 'cross_dissolve' ? '叠化' : '音频交叉' }}</span>
        <span>{{ formatDuration(transition.duration_ms) }}</span>
        <span>{{ itemName(transition.from_item_id) }} → {{ itemName(transition.to_item_id) }}</span>
      </button>
      <p v-if="!sequence?.transitions.length" class="transition-empty">还没有转场。</p>
    </div>

    <div v-if="editing.error" class="transition-error">{{ editing.error }}</div>
  </section>
</template>

<style scoped>
.transition-inspector {
  display: flex;
  min-height: 0;
  flex-direction: column;
  gap: 8px;
  overflow: hidden;
  border: 1px solid var(--line);
  border-radius: 16px;
  background: #ffffff;
}

.panel-head {
  padding: 14px 16px 12px;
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

.transition-current,
.transition-add {
  padding: 0 16px;
}

.transition-title {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.transition-title strong {
  color: var(--text-soft);
  font-family: var(--font-mono);
  font-size: 11px;
}

.transition-pair {
  margin: 3px 0 7px;
  color: var(--faint);
  font-size: 9px;
}

.transition-controls {
  display: flex;
  gap: 8px;
  margin: 6px 0;
}

.transition-controls label {
  display: flex;
  flex: 1;
  flex-direction: column;
  gap: 2px;
  color: var(--faint);
  font-size: 8px;
}

.transition-length {
  color: var(--faint);
  font-size: 9px;
}

.transition-add p {
  color: var(--muted);
  font-size: 10px;
  line-height: 1.6;
}

.transition-add strong {
  color: var(--text-soft);
}

.transition-note {
  margin-top: 7px;
  color: var(--faint) !important;
  font-size: 9px !important;
}

.transition-list {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 2px 16px 10px;
}

.list-label {
  color: var(--faint);
  font-size: 9px;
}

.transition-row {
  display: grid;
  gap: 4px;
  padding: 5px 7px;
  border: 1px solid var(--line);
  border-radius: 7px;
  color: var(--faint);
  font-size: 8px;
  text-align: left;
  cursor: pointer;
  background: #fbfcfa;
  grid-template-columns: 48px 44px minmax(0, 1fr);
}

.transition-row span:last-child {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.transition-row--active {
  border-color: var(--steel);
  background: #f2f7fb;
}

.transition-empty {
  color: var(--faint);
  font-size: 9px;
}

.transition-error {
  margin: 0 16px 10px;
  padding: 6px 8px;
  border-radius: 7px;
  color: #a8584d;
  font-size: 9px;
  background: #fdf4f2;
}
</style>