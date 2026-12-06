<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { Delete, Plus } from '@element-plus/icons-vue'

import { isClipItem } from '@/types/editing'
import { useEditingStore } from '@/stores/editing'
import type {
  TransitionCatalogEntry,
  TransitionParamDefinition,
} from '@/types/editing'
import { formatDuration } from '@/utils/time'

const editing = useEditingStore()

const selectedTransition = computed(() => editing.selectedTransition)
const selectedItem = computed(() => editing.selectedItem)
const selectedTrack = computed(() => editing.selectedTrack)
const sequence = computed(() => editing.sequence)

const type = ref('cross_dissolve')
const duration = ref(500)
const alignment = ref<'center' | 'start' | 'end'>('center')
const params = reactive<Record<string, unknown>>({})

const activeTrack = computed(() => {
  const transition = selectedTransition.value
  if (transition) {
    return sequence.value?.tracks.find((track) => track.id === transition.track_id) ?? null
  }
  return selectedTrack.value
})

const catalog = computed<TransitionCatalogEntry[]>(
  () => editing.transitionCatalog,
)

const availableTypes = computed(() => {
  const trackType = activeTrack.value?.type
  if (!trackType) return catalog.value
  return catalog.value.filter((entry) => entry.track_types.includes(trackType))
})

const currentSpec = computed(
  () => catalog.value.find((entry) => entry.type === type.value) ?? null,
)

const nextItem = computed(() => {
  const item = selectedItem.value
  const track = selectedTrack.value
  if (!item || !track) return null
  return (
    track.items
      .filter((entry) => entry.timeline_start_ms >= item.timeline_end_ms)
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
        selectedTrack.value.type !== 'subtitle' &&
        availableTypes.value.length,
    ),
)

const durationMin = computed(() => currentSpec.value?.min_duration_ms ?? 1)
const durationMax = computed(() => currentSpec.value?.max_duration_ms ?? 10000)
const alignmentOptions = computed(() => currentSpec.value?.alignments ?? ['center', 'start', 'end'])

const alignmentLabels: Record<string, string> = {
  center: '居中跨切点',
  start: '从切点以后',
  end: '在切点之前结束',
}

function labelFor(transitionType: string): string {
  return (
    catalog.value.find((entry) => entry.type === transitionType)?.label ??
    transitionType
  )
}

function itemName(itemId: string): string {
  const item = sequence.value?.tracks
    .flatMap((track) => track.items)
    .find((entry) => entry.id === itemId)
  if (!item) return itemId
  if (item.kind === 'text') return item.text.content
  if (item.kind === 'overlay') return '叠加'
  return editing.assetsById[item.source.asset_id]?.name ?? itemId
}

function defaultAlignment(spec: TransitionCatalogEntry | null): 'center' | 'start' | 'end' {
  return spec?.default_alignment ?? 'center'
}

function fillDefaults(spec: TransitionCatalogEntry | null): void {
  for (const key of Object.keys(params)) delete params[key]
  if (!spec) return
  for (const definition of spec.params) params[definition.name] = definition.default
}

function chooseType(value: string): void {
  type.value = value
  const spec = catalog.value.find((entry) => entry.type === value) ?? null
  if (spec) {
    duration.value = Math.min(
      spec.max_duration_ms,
      Math.max(spec.min_duration_ms, spec.default_duration_ms),
    )
    alignment.value = defaultAlignment(spec)
  }
  fillDefaults(spec)
}

watch(
  () => selectedTransition.value?.id,
  () => {
    const transition = selectedTransition.value
    if (!transition) {
      const first = availableTypes.value[0]
      if (first) chooseType(first.type)
      return
    }
    type.value = transition.type
    duration.value = transition.duration_ms
    alignment.value = transition.alignment
    for (const key of Object.keys(params)) delete params[key]
    for (const [key, value] of Object.entries(transition.params ?? {})) {
      params[key] = value
    }
  },
  { immediate: true },
)

watch(
  () => availableTypes.value.map((entry) => entry.type).join(','),
  () => {
    if (selectedTransition.value) return
    if (!availableTypes.value.some((entry) => entry.type === type.value)) {
      const first = availableTypes.value[0]
      if (first) chooseType(first.type)
    }
  },
)

watch(
  () => currentSpec.value,
  (spec) => {
    if (!spec || selectedTransition.value) return
    for (const definition of spec.params) {
      if (params[definition.name] === undefined) {
        params[definition.name] = definition.default
      }
    }
  },
  { immediate: true },
)

async function add(): Promise<void> {
  const from = selectedItem.value
  const to = nextItem.value
  const track = selectedTrack.value
  if (!from || !to || !track) return
  const ok = await editing.addTransition({
    track_id: track.id,
    from_item_id: from.id,
    to_item_id: to.id,
    type: type.value,
    duration_ms: Math.max(durationMin.value, Math.min(durationMax.value, Math.round(duration.value))),
    alignment: alignment.value,
    params: { ...params },
  })
  if (ok) ElMessage.success('转场已添加')
  else if (editing.error) ElMessage.error(editing.error)
}

async function updateType(value: string): Promise<void> {
  const transition = selectedTransition.value
  if (!transition) {
    chooseType(value)
    return
  }
  const spec = catalog.value.find((entry) => entry.type === value) ?? null
  const defaults = spec
    ? Object.fromEntries(spec.params.map((definition) => [definition.name, definition.default]))
    : {}
  type.value = value
  fillDefaults(spec)
  const ok = await editing.updateTransition(transition.id, {
    type: value,
    params: defaults,
  })
  if (!ok && editing.error) ElMessage.error(editing.error)
}

async function commitDuration(): Promise<void> {
  const transition = selectedTransition.value
  if (!transition) return
  const value = Math.max(
    durationMin.value,
    Math.min(durationMax.value, Math.round(duration.value)),
  )
  duration.value = value
  const ok = await editing.updateTransition(transition.id, { duration_ms: value })
  if (!ok && editing.error) ElMessage.error(editing.error)
}

async function commitAlignment(): Promise<void> {
  const transition = selectedTransition.value
  if (!transition) return
  const ok = await editing.updateTransition(transition.id, {
    alignment: alignment.value,
  })
  if (!ok && editing.error) ElMessage.error(editing.error)
}

async function commitParams(): Promise<void> {
  const transition = selectedTransition.value
  if (!transition) return
  const ok = await editing.updateTransition(transition.id, {
    params: { ...params },
  })
  if (!ok && editing.error) ElMessage.error(editing.error)
}

async function remove(): Promise<void> {
  const transition = selectedTransition.value
  if (!transition) return
  const ok = await editing.removeTransition(transition.id)
  if (ok) ElMessage.success('转场已删除')
  else if (editing.error) ElMessage.error(editing.error)
}

function paramValue(definition: TransitionParamDefinition): unknown {
  return params[definition.name] ?? definition.default
}

function setParam(definition: TransitionParamDefinition, value: unknown): void {
  params[definition.name] = value
  void commitParams()
}
</script>

<template>
  <section class="transition-inspector">
    <header class="panel-head">
      <div>
        <h2>转场</h2>
        <p>按标准清单渲染；可加载素材库 manifest 增加新转场</p>
      </div>
      <el-button size="small" text @click="editing.refreshLibraries">
        刷新素材库
      </el-button>
    </header>

    <div v-if="selectedTransition" class="transition-current">
      <div class="transition-title">
        <strong>{{ labelFor(selectedTransition.type) }}</strong>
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
          类型
          <el-select size="small" :model-value="type" @change="updateType($event as string)">
            <el-option
              v-for="entry in availableTypes"
              :key="entry.type"
              :label="entry.label"
              :value="entry.type"
            />
          </el-select>
        </label>
        <label>
          对齐
          <el-select v-model="alignment" size="small" @change="commitAlignment">
            <el-option
              v-for="option in alignmentOptions"
              :key="option"
              :label="alignmentLabels[option] ?? option"
              :value="option"
            />
          </el-select>
        </label>
      </div>
      <div class="transition-controls">
        <label>
          时长 ms（{{ durationMin }}–{{ durationMax }}）
          <el-input-number
            v-model="duration"
            size="small"
            :min="durationMin"
            :max="durationMax"
            :step="50"
            :controls="false"
            @change="commitDuration"
          />
        </label>
        <span class="transition-length">
          占用 {{ formatDuration(duration) }}
        </span>
      </div>
      <div v-if="currentSpec?.params.length" class="transition-params">
        <label v-for="definition in currentSpec.params" :key="definition.name">
          {{ definition.label ?? definition.name }}
          <el-select
            v-if="definition.type === 'enum'"
            :model-value="paramValue(definition)"
            size="small"
            @change="setParam(definition, $event)"
          >
            <el-option
              v-for="option in definition.options ?? []"
              :key="option"
              :label="option"
              :value="option"
            />
          </el-select>
          <el-switch
            v-else-if="definition.type === 'boolean'"
            :model-value="Boolean(paramValue(definition))"
            size="small"
            @change="setParam(definition, $event)"
          />
          <el-input-number
            v-else-if="definition.type === 'number'"
            :model-value="Number(paramValue(definition))"
            size="small"
            :min="definition.min"
            :max="definition.max"
            :controls="false"
            @change="setParam(definition, Number($event))"
          />
          <el-input
            v-else
            :model-value="String(paramValue(definition))"
            size="small"
            @change="setParam(definition, $event)"
          />
        </label>
      </div>
    </div>

    <div v-else class="transition-add">
      <p v-if="canAdd">
        在
        <strong>{{ itemName(selectedItem?.id ?? '') }}</strong>
        与
        <strong>{{ itemName(nextItem?.id ?? '') }}</strong>
        的切点添加转场。
      </p>
      <p v-else>选中同一轨道上首尾相接的两个片段，或点时间线上的转场条。</p>
      <div class="transition-controls">
        <label>
          类型
          <el-select :model-value="type" size="small" @change="chooseType($event as string)">
            <el-option
              v-for="entry in availableTypes"
              :key="entry.type"
              :label="entry.label"
              :value="entry.type"
            />
          </el-select>
        </label>
        <label>
          对齐
          <el-select v-model="alignment" size="small">
            <el-option
              v-for="option in alignmentOptions"
              :key="option"
              :label="alignmentLabels[option] ?? option"
              :value="option"
            />
          </el-select>
        </label>
      </div>
      <div class="transition-controls">
        <label>
          时长 ms（{{ durationMin }}–{{ durationMax }}）
          <el-input-number
            v-model="duration"
            size="small"
            :min="durationMin"
            :max="durationMax"
            :step="50"
            :controls="false"
          />
        </label>
      </div>
      <div v-if="currentSpec?.params.length" class="transition-params">
        <label v-for="definition in currentSpec.params" :key="definition.name">
          {{ definition.label ?? definition.name }}
          <el-select
            v-if="definition.type === 'enum'"
            v-model="params[definition.name]"
            size="small"
          >
            <el-option
              v-for="option in definition.options ?? []"
              :key="option"
              :label="option"
              :value="option"
            />
          </el-select>
          <el-switch
            v-else-if="definition.type === 'boolean'"
            v-model="params[definition.name]"
            size="small"
          />
          <el-input-number
            v-else-if="definition.type === 'number'"
            v-model="params[definition.name]"
            size="small"
            :min="definition.min"
            :max="definition.max"
            :controls="false"
          />
          <el-input v-else v-model="params[definition.name]" size="small" />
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
        添加 {{ labelFor(type) }}
      </el-button>
      <p class="transition-note">
        不同素材之间也可以转场；素材余量不足时会冻结画面，并在工程警告中提示。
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
        <span>{{ labelFor(transition.type) }}</span>
        <span>{{ formatDuration(transition.duration_ms) }}</span>
        <span>{{ itemName(transition.from_item_id) }} → {{ itemName(transition.to_item_id) }}</span>
      </button>
      <p v-if="!sequence?.transitions.length" class="transition-empty">还没有转场。</p>
    </div>

    <div
      v-if="editing.transitionCatalogErrors.length"
      class="transition-library-error"
    >
      素材库转场 manifest 有 {{ editing.transitionCatalogErrors.length }} 个错误：
      {{ editing.transitionCatalogErrors.slice(0, 2).join('；') }}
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
  overflow: auto;
  border: 1px solid var(--line);
  border-radius: 16px;
  background: #ffffff;
}

.panel-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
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
  align-items: flex-end;
  gap: 8px;
  margin: 6px 0;
}

.transition-controls label,
.transition-params label {
  display: flex;
  flex: 1;
  min-width: 0;
  flex-direction: column;
  gap: 2px;
  color: var(--faint);
  font-size: 8px;
}

.transition-controls :deep(.el-select),
.transition-controls :deep(.el-input-number),
.transition-params :deep(.el-select),
.transition-params :deep(.el-input-number),
.transition-params :deep(.el-input) {
  width: 100%;
}

.transition-params {
  display: grid;
  gap: 5px;
  margin: 6px 0;
  grid-template-columns: repeat(2, minmax(0, 1fr));
}

.transition-length {
  flex: 0 0 auto;
  padding-bottom: 5px;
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

.transition-library-error {
  margin: 8px 12px 0;
  padding: 6px 8px;
  border: 1px solid #e8c9c3;
  border-radius: 6px;
  color: #a04c42;
  font-size: 8px;
  line-height: 1.5;
  background: #fdf4f2;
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
  grid-template-columns: 64px 48px minmax(0, 1fr);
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