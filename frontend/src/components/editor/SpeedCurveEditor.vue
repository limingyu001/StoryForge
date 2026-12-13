<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { Delete } from '@element-plus/icons-vue'

import { useEditingStore } from '@/stores/editing'
import type {
  EditingClipItem,
  KeyframeEasing,
  SpeedCurve,
  SpeedPoint,
} from '@/types/editing'
import {
  SPEED_EASING_LABELS,
  SPEED_MAX,
  SPEED_MIN,
  SPEED_PRESETS,
  addCurvePoint,
  clampSpeed,
  curveArea,
  defaultSpeedCurve,
  removeCurvePoint,
  speedAt,
  speedAtPoint,
  withPointUpdated,
} from '@/utils/speedCurve'
import { formatDuration } from '@/utils/time'

const props = defineProps<{
  item: EditingClipItem
  disabled: boolean
}>()

const store = useEditingStore()

const WIDTH = 260
const HEIGHT = 128
const PADDING_X = 14
const PADDING_Y = 16

const draft = ref<SpeedCurve | null>(null)
const speedDraft = ref(1)
const savingSpeed = ref(false)
const selectedIndex = ref(0)
const draggingIndex = ref<number | null>(null)
const committing = ref(false)

const itemSignature = computed(
  () =>
    `${props.item.id}:${JSON.stringify(props.item.speed_curve ?? null)}:` +
    `${props.item.duration_ms}:${props.item.speed}:` +
    `${props.item.source.in_ms}:${props.item.source.out_ms}`,
)

watch(
  itemSignature,
  () => {
    speedDraft.value = Number(props.item.speed.toFixed(2))
    draft.value = props.item.speed_curve
      ? { points: props.item.speed_curve.points.map((point) => ({ ...point })) }
      : null
    if (draft.value) {
      selectedIndex.value = Math.min(
        selectedIndex.value,
        draft.value.points.length - 1,
      )
    }
  },
  { immediate: true },
)

const enabled = computed(() => Boolean(draft.value))
const points = computed(() => draft.value?.points ?? [])
const selectedPoint = computed<SpeedPoint | null>(
  () => points.value[selectedIndex.value] ?? null,
)
const sourceDurationMs = computed(() =>
  Math.max(0, props.item.source.out_ms - props.item.source.in_ms),
)
const uniformDurationMs = computed(() => {
  const speed = Math.max(0.01, speedDraft.value)
  return Math.max(0, Math.round(sourceDurationMs.value / speed))
})
const averageSpeed = computed(() =>
  draft.value ? curveArea(draft.value) : 1,
)
const curveDurationMs = computed(() => {
  const speed = Math.max(0.01, speedDraft.value) * averageSpeed.value
  return Math.max(0, Math.round(sourceDurationMs.value / speed))
})
const averagePlaybackSpeed = computed(
  () => Math.max(0.01, speedDraft.value) * averageSpeed.value,
)
const realtimeHint = computed(() => {
  if (!draft.value) return ''
  const fastest = Math.max(...draft.value.points.map((point) => point.speed))
  const slowest = Math.min(...draft.value.points.map((point) => point.speed))
  const base = Math.max(0.01, speedDraft.value)
  return `播放范围 ${(base * slowest).toFixed(2)}× – ${(
    base * fastest
  ).toFixed(2)}×`
})

function xFor(at: number): number {
  return PADDING_X + at * (WIDTH - PADDING_X * 2)
}

function yFor(speed: number): number {
  const ratio = Math.log(Math.max(speed, SPEED_MIN) / SPEED_MIN) /
    Math.log(SPEED_MAX / SPEED_MIN)
  return PADDING_Y + (1 - ratio) * (HEIGHT - PADDING_Y * 2)
}

function atFromX(x: number): number {
  return Math.min(
    1,
    Math.max(0, (x - PADDING_X) / (WIDTH - PADDING_X * 2)),
  )
}

function speedFromY(y: number): number {
  const ratio = 1 - (y - PADDING_Y) / (HEIGHT - PADDING_Y * 2)
  return clampSpeed(SPEED_MIN * (SPEED_MAX / SPEED_MIN) ** ratio)
}

const curvePath = computed(() => {
  if (!draft.value) return ''
  const samples: string[] = []
  for (let index = 0; index <= 80; index += 1) {
    const at = index / 80
    const x = xFor(at)
    const y = yFor(speedAt(draft.value, at))
    samples.push(`${index === 0 ? 'M' : 'L'}${x.toFixed(2)},${y.toFixed(2)}`)
  }
  return samples.join(' ')
})

const rateLabels = computed(() =>
  [4, 2, 1, 0.5, 0.25].map((speed) => ({
    speed,
    y: yFor(speed),
  })),
)

function beginDrag(index: number, event: PointerEvent): void {
  if (props.disabled) return
  event.stopPropagation()
  selectedIndex.value = index
  draggingIndex.value = index
  ;(event.currentTarget as Element).setPointerCapture(event.pointerId)
}

function handlePointerMove(event: PointerEvent): void {
  if (draggingIndex.value === null || !draft.value) return
  const bounds = (event.currentTarget as Element).getBoundingClientRect()
  const x = ((event.clientX - bounds.left) / bounds.width) * WIDTH
  const y = ((event.clientY - bounds.top) / bounds.height) * HEIGHT
  const index = draggingIndex.value
  const point = draft.value.points[index]
  if (!point) return
  let at = atFromX(x)
  if (index === 0) at = 0
  else if (index === draft.value.points.length - 1) at = 1
  else {
    const previous = draft.value.points[index - 1]?.at ?? 0
    const next = draft.value.points[index + 1]?.at ?? 1
    at = Math.min(next - 0.01, Math.max(previous + 0.01, at))
  }
  draft.value = withPointUpdated(draft.value, index, {
    at: Number(at.toFixed(4)),
    speed: speedFromY(y),
  })
}

async function finishDrag(): Promise<void> {
  if (draggingIndex.value === null) return
  draggingIndex.value = null
  await commit()
}

async function commit(): Promise<void> {
  if (props.disabled || committing.value) return
  if (!draft.value) {
    await applyCurve(null)
    return
  }
  const clean = normalizeDraft(draft.value)
  if (!clean) return
  draft.value = clean
  await applyCurve(clean)
}

function normalizeDraft(curve: SpeedCurve): SpeedCurve | null {
  const ordered = [...curve.points].sort((a, b) => a.at - b.at)
  if (ordered.length < 2) {
    ElMessage.warning('速度曲线至少需要两个控制点')
    return null
  }
  ordered[0] = { ...ordered[0], at: 0 }
  ordered[ordered.length - 1] = { ...ordered[ordered.length - 1], at: 1 }
  for (let index = 1; index < ordered.length; index += 1) {
    if (ordered[index].at <= ordered[index - 1].at) {
      ordered[index] = {
        ...ordered[index],
        at: Math.min(1, ordered[index - 1].at + 0.01),
      }
    }
  }
  return { points: ordered }
}

async function applyCurve(curve: SpeedCurve | null): Promise<void> {
  committing.value = true
  const ok = await store.updateClip(props.item.id, { speed_curve: curve })
  committing.value = false
  if (!ok) {
    draft.value = props.item.speed_curve
    if (store.error) ElMessage.error(store.error)
  }
}

async function setMode(mode: 'uniform' | 'curve'): Promise<void> {
  if (props.disabled || committing.value || savingSpeed.value) return
  if (mode === 'curve') {
    if (draft.value) return
    draft.value = defaultSpeedCurve()
    selectedIndex.value = 0
    await commit()
    return
  }
  if (!draft.value) return
  draft.value = null
  await applyCurve(null)
}

async function commitSpeed(value: number | undefined): Promise<void> {
  if (props.disabled || value === undefined || Number.isNaN(value)) {
    speedDraft.value = Number(props.item.speed.toFixed(2))
    return
  }
  const speed = Number(Math.min(4, Math.max(0.25, value)).toFixed(2))
  speedDraft.value = speed
  savingSpeed.value = true
  const ok = await store.updateClip(props.item.id, { speed })
  savingSpeed.value = false
  if (!ok) {
    speedDraft.value = Number(props.item.speed.toFixed(2))
    if (store.error) ElMessage.error(store.error)
  }
}

async function applyPreset(curve: SpeedCurve): Promise<void> {
  draft.value = { points: curve.points.map((point) => ({ ...point })) }
  selectedIndex.value = 0
  await commit()
}

async function resetCurve(): Promise<void> {
  draft.value = defaultSpeedCurve()
  selectedIndex.value = 0
  await commit()
}

async function addPoint(event: MouseEvent): Promise<void> {
  if (!draft.value || props.disabled) return
  const bounds = (event.currentTarget as Element).getBoundingClientRect()
  const x = ((event.clientX - bounds.left) / bounds.width) * WIDTH
  const y = ((event.clientY - bounds.top) / bounds.height) * HEIGHT
  const next = addCurvePoint(draft.value, atFromX(x))
  const point = { at: atFromX(x), speed: speedFromY(y), easing: speedAtPoint(next, atFromX(x)).easing }
  const index = next.points.findIndex((entry) => Math.abs(entry.at - point.at) < 1e-4)
  if (index >= 0) next.points[index] = point
  draft.value = normalizeDraft(next) ?? next
  selectedIndex.value = Math.max(0, index)
  await commit()
}

async function deletePoint(): Promise<void> {
  if (!draft.value) return
  const next = removeCurvePoint(draft.value, selectedIndex.value)
  if (next === draft.value) return
  draft.value = { points: [...next.points] }
  selectedIndex.value = Math.max(0, selectedIndex.value - 1)
  await commit()
}

function updateSelected(patch: Partial<SpeedPoint>): void {
  if (!draft.value) return
  draft.value = withPointUpdated(draft.value, selectedIndex.value, patch)
}

async function commitSelectedAt(value: number | undefined): Promise<void> {
  if (value === undefined || Number.isNaN(value) || !draft.value) return
  const index = selectedIndex.value
  const isEdge = index === 0 || index === draft.value.points.length - 1
  if (isEdge) return
  const previous = draft.value.points[index - 1]?.at ?? 0
  const next = draft.value.points[index + 1]?.at ?? 1
  const at = Math.min(next - 0.01, Math.max(previous + 0.01, value / 100))
  updateSelected({ at: Number(at.toFixed(4)) })
  await commit()
}

async function commitSelectedSpeed(value: number | undefined): Promise<void> {
  if (value === undefined || Number.isNaN(value)) return
  updateSelected({ speed: clampSpeed(value) })
  await commit()
}

async function commitSelectedEasing(value: KeyframeEasing): Promise<void> {
  updateSelected({ easing: value })
  await commit()
}

const easingOptions = Object.entries(SPEED_EASING_LABELS).map(
  ([value, label]) => ({ value: value as KeyframeEasing, label }),
)
</script>

<template>
  <section class="speed-curve">
    <header class="speed-head">
      <div>
        <h3>变速</h3>
        <p>正常倍速或曲线变速都会改变片段总时长。</p>
      </div>
    </header>

    <div class="speed-modes" role="tablist" aria-label="变速方式">
      <button
        type="button"
        class="speed-mode"
        :class="{ 'speed-mode--active': !enabled }"
        :disabled="disabled || committing || savingSpeed"
        @click="setMode('uniform')"
      >
        匀速
      </button>
      <button
        type="button"
        class="speed-mode"
        :class="{ 'speed-mode--active': enabled }"
        :disabled="disabled || committing || savingSpeed"
        @click="setMode('curve')"
      >
        曲线
      </button>
    </div>

    <template v-if="!enabled">
      <div class="uniform-speed">
        <el-input-number
          v-model="speedDraft"
          size="small"
          :min="0.25"
          :max="4"
          :step="0.05"
          :precision="2"
          :controls="false"
          :disabled="disabled || committing || savingSpeed"
          @change="commitSpeed"
        />
        <span class="speed-unit">×</span>
        <span class="speed-duration">
          成片 {{ formatDuration(uniformDurationMs) }}
        </span>
      </div>
      <p class="chart-hint">
        原素材 {{ formatDuration(sourceDurationMs) }}；倍速越大，片段越短。
      </p>
    </template>

    <template v-else-if="draft">
      <div class="base-speed">
        <span>整体倍速</span>
        <el-input-number
          v-model="speedDraft"
          size="small"
          :min="0.25"
          :max="4"
          :step="0.05"
          :precision="2"
          :controls="false"
          :disabled="disabled || committing || savingSpeed"
          @change="commitSpeed"
        />
        <span class="speed-unit">×</span>
        <span class="speed-duration">
          成片 {{ formatDuration(curveDurationMs) }}
        </span>
      </div>

      <div class="preset-row">
        <button
          v-for="preset in SPEED_PRESETS"
          :key="preset.label"
          type="button"
          class="preset-chip"
          :disabled="disabled || committing"
          @click="applyPreset(preset.curve)"
        >
          {{ preset.label }}
        </button>
        <button
          type="button"
          class="preset-chip preset-chip--ghost"
          :disabled="disabled || committing"
          @click="resetCurve"
        >
          重置
        </button>
      </div>

      <svg
        class="curve-chart"
        :viewBox="`0 0 ${WIDTH} ${HEIGHT}`"
        role="img"
        aria-label="速度曲线编辑"
        @pointermove="handlePointerMove"
        @pointerup="finishDrag"
        @pointerleave="finishDrag"
        @dblclick="addPoint"
      >
        <rect
          :x="1"
          :y="1"
          :width="WIDTH - 2"
          :height="HEIGHT - 2"
          rx="8"
          class="chart-bg"
        />
        <line
          v-for="label in rateLabels"
          :key="label.speed"
          :x1="PADDING_X"
          :x2="WIDTH - PADDING_X"
          :y1="label.y"
          :y2="label.y"
          class="chart-grid"
        />
        <text
          v-for="label in rateLabels"
          :key="`label-${label.speed}`"
          :x="2"
          :y="label.y + 3"
          class="chart-label"
        >
          {{ label.speed }}×
        </text>
        <path :d="curvePath" class="chart-curve" />
        <circle
          v-for="(point, index) in points"
          :key="`${index}-${point.at}`"
          :cx="xFor(point.at)"
          :cy="yFor(point.speed)"
          :r="index === selectedIndex ? 5.5 : 4"
          class="chart-point"
          :class="{ 'chart-point--selected': index === selectedIndex }"
          @pointerdown="beginDrag(index, $event)"
          @click.stop="selectedIndex = index"
        />
      </svg>
      <p class="chart-hint">
        双击图表加控制点，拖动圆点调整；曲线平均倍速决定总时长。
      </p>

      <div v-if="selectedPoint" class="point-editor">
        <div class="point-row">
          <span class="point-title">
            控制点 {{ selectedIndex + 1 }} / {{ points.length }}
          </span>
          <el-button
            v-if="selectedIndex > 0 && selectedIndex < points.length - 1"
            size="small"
            text
            :disabled="disabled || committing"
            @click="deletePoint"
          >
            <el-icon><Delete /></el-icon>
            删除
          </el-button>
        </div>
        <div class="point-fields">
          <label>
            <span>位置</span>
            <el-input-number
              :model-value="Math.round(selectedPoint.at * 100)"
              :min="0"
              :max="100"
              :step="1"
              :precision="0"
              :controls="false"
              :disabled="disabled || selectedIndex === 0 || selectedIndex === points.length - 1"
              @change="commitSelectedAt"
            />
            <em>%</em>
          </label>
          <label>
            <span>速度</span>
            <el-input-number
              :model-value="selectedPoint.speed"
              :min="SPEED_MIN"
              :max="SPEED_MAX"
              :step="0.05"
              :precision="2"
              :controls="false"
              :disabled="disabled"
              @change="commitSelectedSpeed"
            />
            <em>×</em>
          </label>
          <label class="easing-field">
            <span>缓动</span>
            <el-select
              :model-value="selectedPoint.easing"
              size="small"
              :disabled="disabled || selectedIndex === points.length - 1"
              @change="commitSelectedEasing"
            >
              <el-option
                v-for="option in easingOptions"
                :key="option.value"
                :label="option.label"
                :value="option.value"
              />
            </el-select>
          </label>
        </div>
      </div>

      <p class="speed-average">
        曲线平均 {{ averageSpeed.toFixed(2) }}× · 整体
        {{ averagePlaybackSpeed.toFixed(2) }}×；{{ realtimeHint }}
      </p>
    </template>
  </section>
</template>

<style scoped>
.speed-curve {
  padding: 12px 16px 4px;
  border-top: 1px dashed var(--line);
}

.speed-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
}

.speed-head h3 {
  font-family: var(--font-display);
  font-size: 12px;
  font-weight: 700;
}

.speed-head p {
  max-width: 200px;
  margin-top: 2px;
  color: var(--faint);
  font-size: 9px;
  line-height: 1.5;
}

.speed-modes {
  display: flex;
  gap: 4px;
  margin-top: 8px;
}

.speed-mode {
  flex: 1;
  padding: 4px 8px;
  border: 1px solid var(--line);
  border-radius: 8px;
  color: var(--muted);
  font-size: 9px;
  cursor: pointer;
  background: #fbfcfa;
}

.speed-mode--active {
  border-color: var(--ember);
  color: var(--ember);
  background: var(--ember-soft);
}

.speed-mode:disabled {
  cursor: not-allowed;
  opacity: 0.55;
}

.uniform-speed,
.base-speed {
  display: flex;
  align-items: center;
  gap: 5px;
  margin-top: 8px;
}

.base-speed > span:first-child {
  color: var(--faint);
  font-size: 9px;
}

.uniform-speed :deep(.el-input-number),
.base-speed :deep(.el-input-number) {
  width: 74px;
}

.uniform-speed :deep(.el-input__inner),
.base-speed :deep(.el-input__inner) {
  height: 24px;
  font-family: var(--font-mono);
  font-size: 9px;
  text-align: right;
}

.speed-unit {
  color: var(--faint);
  font-size: 9px;
}

.speed-duration {
  margin-left: auto;
  color: var(--text-soft);
  font-family: var(--font-mono);
  font-size: 9px;
}

.preset-row {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  margin-top: 9px;
}

.preset-chip {
  padding: 3px 7px;
  border: 1px solid var(--line);
  border-radius: 999px;
  color: var(--text-soft);
  font-size: 9px;
  background: #fbfcfa;
  cursor: pointer;
}

.preset-chip:hover {
  border-color: var(--ember);
  color: var(--ember);
}

.preset-chip--ghost {
  color: var(--faint);
}

.curve-chart {
  display: block;
  width: 100%;
  margin-top: 9px;
  overflow: visible;
  touch-action: none;
  cursor: crosshair;
}

.chart-bg {
  fill: #f7faf8;
  stroke: var(--line);
}

.chart-grid {
  stroke: #e8eeea;
  stroke-dasharray: 2 3;
}

.chart-label {
  fill: var(--faint);
  font-family: var(--font-mono);
  font-size: 7px;
}

.chart-curve {
  fill: none;
  stroke: var(--ember);
  stroke-linecap: round;
  stroke-width: 2;
}

.chart-point {
  fill: #ffffff;
  stroke: var(--ember);
  stroke-width: 2;
  cursor: grab;
}

.chart-point--selected {
  fill: var(--ember);
}

.chart-hint {
  margin-top: 3px;
  color: var(--faint);
  font-size: 8px;
}

.point-editor {
  margin-top: 8px;
  padding-top: 7px;
  border-top: 1px dashed var(--line);
}

.point-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.point-title {
  color: var(--faint);
  font-size: 9px;
}

.point-fields {
  display: grid;
  gap: 6px;
  margin-top: 5px;
  grid-template-columns: 1fr 1fr;
}

.point-fields label {
  display: flex;
  align-items: center;
  gap: 3px;
  color: var(--faint);
  font-size: 8px;
}

.point-fields label span {
  flex: 0 0 38px;
}

.point-fields :deep(.el-input-number) {
  width: 68px;
}

.point-fields :deep(.el-input__wrapper) {
  padding: 0 5px;
}

.point-fields :deep(.el-input__inner) {
  height: 22px;
  font-family: var(--font-mono);
  font-size: 9px;
  text-align: right;
}

.point-fields em {
  font-style: normal;
}

.easing-field {
  grid-column: 1 / -1;
}

.easing-field :deep(.el-select) {
  width: 100%;
}

.speed-average {
  margin-top: 6px;
  color: var(--faint);
  font-size: 8px;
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

.speed-modes {
  display: flex;
  gap: 0;
}

.speed-mode {
  cursor: pointer;
  border-right-width: 0;
}

.speed-mode:last-child {
  border-right-width: 2px;
}

.preset-row {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.preset-chip {
  cursor: pointer;
}

.curve-chart {
  background: var(--bold-paper, #f3f0e4);
  border: 2px solid var(--bold-ink, #0a0a0a);
}

.chart-bg {
  fill: var(--bold-paper, #f3f0e4);
}

.chart-grid {
  stroke: #c9c5b6;
}

.chart-curve {
  stroke: var(--bold-ink, #0a0a0a);
  stroke-width: 2;
}

.chart-point {
  fill: var(--bold-acid, #6f8cff);
  stroke: var(--bold-ink, #0a0a0a);
  stroke-width: 2;
}

.chart-point--selected {
  fill: var(--bold-ink, #0a0a0a);
}

.chart-label,
.chart-hint,
.speed-average,
.speed-duration,
.speed-unit,
.base-speed,
.uniform-speed,
.point-title {
  color: var(--bold-muted, #5f5f57);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 800;
  letter-spacing: 0.08em;
}

.point-editor,
.point-fields,
.point-row,
.easing-field {
  padding: 8px;
  background: var(--bold-paper, #f3f0e4);
  border: 2px solid var(--bold-ink, #0a0a0a);
}

.speed-curve :deep(.el-button) {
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

.speed-curve :deep(.el-button:hover:not(.is-disabled)) {
  color: var(--bold-panel, #fffdf4);
  background: var(--bold-ink, #0a0a0a);
}

.speed-curve :deep(.el-button--primary) {
  color: var(--bold-acid-ink, #080b20);
  background: var(--bold-acid, #6f8cff);
  border-color: var(--bold-ink, #0a0a0a);
}

.speed-curve :deep(.el-input__wrapper),
.speed-curve :deep(.el-select__wrapper),
.speed-curve :deep(.el-textarea__inner),
.speed-curve :deep(.el-input-number) {
  background: var(--bold-paper, #f3f0e4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  box-shadow: none;
}</style>