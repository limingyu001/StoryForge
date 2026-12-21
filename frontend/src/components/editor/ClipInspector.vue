<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { Delete, Link, Plus, Scissor } from '@element-plus/icons-vue'

import { getSpeechIntervals } from '@/api/editing'

import SpeedCurveEditor from '@/components/editor/SpeedCurveEditor.vue'
import TransformInspector from '@/components/editor/TransformInspector.vue'
import { useEditingStore } from '@/stores/editing'
import {
  isClipItem,
  isTextItem,
  type AudioEnvelopePoint,
  type BlendMode,
  type EditingAsset,
  type EditingItem,
  type KeyframeEasing,
  type UpdateItemPayload,
} from '@/types/editing'
import { BLEND_OPTIONS } from '@/utils/blendModes'
import { formatDuration, formatTimecode } from '@/utils/time'

const props = defineProps<{
  item: EditingItem | null
  asset: EditingAsset | null
  fps: number
  playheadMs: number
  disabled: boolean
  trackType: 'video' | 'audio' | 'subtitle' | 'overlay' | null
  linked: boolean
}>()

const emit = defineEmits<{
  (event: 'split'): void
  (event: 'delete'): void
  (event: 'unlink'): void
}>()

type ClipPatch = Omit<UpdateItemPayload, 'expected_revision' | 'idempotency_key'>

const store = useEditingStore()

const startSeconds = ref(0)
const inSeconds = ref(0)
const outSeconds = ref(0)
const durationSeconds = ref(0)
const fadeInMs = ref(0)
const fadeOutMs = ref(0)
const duckDb = ref(-12)
const duckAttackMs = ref(200)
const duckReleaseMs = ref(400)
const ducking = ref(false)

const easingOptions: { value: KeyframeEasing; label: string }[] = [
  { value: 'linear', label: '线性' },
  { value: 'ease_in', label: '缓入' },
  { value: 'ease_out', label: '缓出' },
  { value: 'ease_in_out', label: '缓入缓出' },
]

const assetDurationSeconds = computed<number | undefined>(() => {
  const duration = props.asset?.duration_ms
  if (!duration || duration <= 0) return undefined
  return Number((duration / 1000).toFixed(3))
})
const frameStepSeconds = computed(() =>
  Number((1 / Math.max(props.fps, 1)).toFixed(3)),
)

const itemSignature = computed(() => {
  const item = props.item
  if (!item) return ''
  if (isClipItem(item)) {
    return [
      item.id,
      item.timeline_start_ms,
      item.source.in_ms,
      item.source.out_ms,
      item.speed,
      item.duration_ms,
      item.fade_in_ms ?? 0,
      item.fade_out_ms ?? 0,
      JSON.stringify(item.audio_envelope ?? null),
    ].join(':')
  }
  return [item.id, item.timeline_start_ms, item.duration_ms].join(':')
})

function toSeconds(ms: number): number {
  return Number((ms / 1000).toFixed(3))
}

function toMs(seconds: number | undefined): number | null {
  if (seconds === undefined || Number.isNaN(seconds)) return null
  return Math.max(0, Math.round(seconds * 1000))
}

function syncFromItem(): void {
  const item = props.item
  if (!item) return
  startSeconds.value = toSeconds(item.timeline_start_ms)
  durationSeconds.value = toSeconds(item.duration_ms)
  if (isClipItem(item)) {
    inSeconds.value = toSeconds(item.source.in_ms)
    outSeconds.value = toSeconds(item.source.out_ms)
    fadeInMs.value = item.fade_in_ms ?? 0
    fadeOutMs.value = item.fade_out_ms ?? 0
  } else {
    inSeconds.value = 0
    outSeconds.value = 0
    fadeInMs.value = 0
    fadeOutMs.value = 0
  }
}

watch(itemSignature, syncFromItem, { immediate: true })

const startTimecode = computed(() =>
  formatTimecode(Math.round(startSeconds.value * 1000), props.fps),
)
const inTimecode = computed(() =>
  formatTimecode(Math.round(inSeconds.value * 1000), props.fps),
)
const outTimecode = computed(() =>
  formatTimecode(Math.round(outSeconds.value * 1000), props.fps),
)
const durationHint = computed(() =>
  formatDuration(Math.round(durationSeconds.value * 1000)),
)

async function applyPatch(patch: ClipPatch): Promise<void> {
  const item = props.item
  if (!item || props.disabled) return
  const ok = await store.updateClip(item.id, patch)
  if (!ok) {
    syncFromItem()
    if (store.error) ElMessage.error(store.error)
  }
}

async function commitStart(value: number | undefined): Promise<void> {
  const ms = toMs(value)
  if (ms === null) {
    syncFromItem()
    return
  }
  startSeconds.value = toSeconds(ms)
  await applyPatch({ timeline_start_ms: ms })
}

async function commitIn(value: number | undefined): Promise<void> {
  const item = props.item
  const ms = toMs(value)
  if (!item || !isClipItem(item) || ms === null) {
    syncFromItem()
    return
  }
  if (ms >= item.source.out_ms) {
    ElMessage.warning('素材入点必须小于出点')
    syncFromItem()
    return
  }
  if (assetDurationSeconds.value !== undefined && ms > assetDurationSeconds.value * 1000) {
    ElMessage.warning('素材入点超出素材时长')
    syncFromItem()
    return
  }
  inSeconds.value = toSeconds(ms)
  await applyPatch({ source_in_ms: ms })
}

async function commitOut(value: number | undefined): Promise<void> {
  const item = props.item
  const ms = toMs(value)
  if (!item || !isClipItem(item) || ms === null) {
    syncFromItem()
    return
  }
  if (ms <= item.source.in_ms) {
    ElMessage.warning('素材出点必须大于入点')
    syncFromItem()
    return
  }
  if (assetDurationSeconds.value !== undefined && ms > assetDurationSeconds.value * 1000) {
    ElMessage.warning('素材出点超出素材时长')
    syncFromItem()
    return
  }
  outSeconds.value = toSeconds(ms)
  await applyPatch({ source_out_ms: ms })
}

async function commitDuration(value: number | undefined): Promise<void> {
  const ms = toMs(value)
  if (ms === null || ms <= 0) {
    syncFromItem()
    return
  }
  durationSeconds.value = toSeconds(ms)
  await applyPatch({ duration_ms: ms })
}

const assetName = computed(() => {
  if (props.item && isTextItem(props.item)) return '字幕片段'
  return props.asset?.name ?? '片段素材'
})

const canSplit = computed(() => {
  const item = props.item
  if (!item || props.disabled) return false
  return props.playheadMs > item.timeline_start_ms && props.playheadMs < item.timeline_end_ms
})

const splitHint = computed(() => {
  if (!props.item) return ''
  return canSplit.value
    ? '在当前播放头位置分割'
    : '把播放头放到片段内部才能分割'
})

async function commitBlendMode(value: BlendMode): Promise<void> {
  if (props.disabled) return
  await applyPatch({ blend_mode: value })
}

function clamp(value: number, minimum: number, maximum: number): number {
  return Math.min(maximum, Math.max(minimum, value))
}

const isAudioClip = computed(
  () => Boolean(props.item && isClipItem(props.item)) && props.trackType === 'audio',
)

const itemDurationMs = computed(() => props.item?.duration_ms ?? 0)

const envelopePoints = computed<AudioEnvelopePoint[]>(() => {
  const item = props.item
  if (!item || !isClipItem(item) || !item.audio_envelope) return []
  return [...item.audio_envelope].sort((left, right) => left.at_ms - right.at_ms)
})

const envelopeChart = computed(() => {
  const duration = itemDurationMs.value
  if (envelopePoints.value.length === 0 || duration <= 0) {
    return { polyline: '', dots: [] as { x: number; y: number }[] }
  }
  const dots = envelopePoints.value.map((point) => ({
    x: clamp((point.at_ms / duration) * 100, 0, 100),
    y: 2 + (clamp(-point.gain_db, 0, 60) / 60) * 32,
  }))
  return {
    polyline: dots.map((dot) => `${dot.x},${dot.y}`).join(' '),
    dots,
  }
})

async function commitFade(
  kind: 'in' | 'out',
  value: number | undefined,
): Promise<void> {
  const item = props.item
  if (!item || !isClipItem(item) || props.disabled) return
  const ms = Math.max(0, Math.round(value ?? 0))
  const other = kind === 'in' ? fadeOutMs.value : fadeInMs.value
  if (ms + other > item.duration_ms) {
    ElMessage.warning('淡入和淡出总时长不能超过片段时长')
    syncFromItem()
    return
  }
  if (kind === 'in') fadeInMs.value = ms
  else fadeOutMs.value = ms
  await applyPatch(kind === 'in' ? { fade_in_ms: ms } : { fade_out_ms: ms })
}

async function saveEnvelope(raw: AudioEnvelopePoint[]): Promise<void> {
  if (props.disabled) return
  if (raw.length < 2 || raw.length > 64) {
    ElMessage.warning('包络点需要 2–64 个')
    return
  }
  const sorted = [...raw].sort((left, right) => left.at_ms - right.at_ms)
  for (let index = 1; index < sorted.length; index += 1) {
    if (sorted[index].at_ms <= sorted[index - 1].at_ms) {
      ElMessage.warning('包络点时间不能重复')
      syncFromItem()
      return
    }
  }
  await applyPatch({
    audio_envelope: sorted.map((point) => ({ ...point })),
  })
}

function nextFreeAt(desired: number, points: AudioEnvelopePoint[]): number {
  const duration = itemDurationMs.value
  const used = new Set(points.map((point) => point.at_ms))
  if (!used.has(desired)) return desired
  for (let delta = 1; delta <= duration; delta += 1) {
    if (desired + delta <= duration && !used.has(desired + delta)) {
      return desired + delta
    }
    if (desired - delta >= 0 && !used.has(desired - delta)) {
      return desired - delta
    }
  }
  return desired
}

async function addEnvelopePoint(): Promise<void> {
  const item = props.item
  if (!item || !isClipItem(item) || props.disabled) return
  const duration = item.duration_ms
  const points = envelopePoints.value
  if (points.length >= 64) {
    ElMessage.warning('包络点最多 64 个')
    return
  }
  if (points.length === 0) {
    if (duration <= 0) return
    await saveEnvelope([
      { at_ms: 0, gain_db: 0, easing: 'linear' },
      { at_ms: duration, gain_db: 0, easing: 'linear' },
    ])
    return
  }
  const desired = Math.round(
    clamp(props.playheadMs - item.timeline_start_ms, 0, duration),
  )
  await saveEnvelope([
    ...points,
    { at_ms: nextFreeAt(desired, points), gain_db: 0, easing: 'linear' },
  ])
}

async function commitEnvelopePoint(
  index: number,
  field: 'at_ms' | 'gain_db',
  value: number | undefined,
): Promise<void> {
  const points = envelopePoints.value.map((point) => ({ ...point }))
  const point = points[index]
  if (!point) return
  if (field === 'at_ms') {
    point.at_ms = Math.round(clamp(value ?? 0, 0, itemDurationMs.value))
  } else {
    point.gain_db = Math.round(clamp(value ?? 0, -60, 0) * 10) / 10
  }
  await saveEnvelope(points)
}

async function commitEnvelopeEasing(
  index: number,
  value: KeyframeEasing,
): Promise<void> {
  const points = envelopePoints.value.map((point) => ({ ...point }))
  const point = points[index]
  if (!point) return
  point.easing = value
  await saveEnvelope(points)
}

async function removeEnvelopePoint(index: number): Promise<void> {
  const points = envelopePoints.value.map((point) => ({ ...point }))
  if (points.length <= 2) {
    ElMessage.warning('至少保留两个包络点；可以用“清除”移除整条包络')
    return
  }
  points.splice(index, 1)
  await saveEnvelope(points)
}

async function clearEnvelope(): Promise<void> {
  if (props.disabled) return
  await applyPatch({ audio_envelope: null })
}

async function applyDucking(): Promise<void> {
  const item = props.item
  const current = store.sequence
  if (!item || !isClipItem(item) || !current || props.disabled) return
  ducking.value = true
  try {
    const result = await getSpeechIntervals(store.projectId, current.id)
    const clipStart = item.timeline_start_ms
    const clipEnd = clipStart + item.duration_ms
    const speech = result.intervals
      .map((interval) => ({
        start: Math.max(clipStart, interval.start_ms) - clipStart,
        end: Math.min(clipEnd, interval.end_ms) - clipStart,
      }))
      .filter(
        (interval) => interval.end > interval.start && interval.end > 0,
      )
    if (!speech.length) {
      ElMessage.info('当前音频片段范围内没有对白区间')
      return
    }
    const maxIntervals = Math.floor((64 - 2) / 4)
    if (speech.length > maxIntervals) {
      ElMessage.warning('对白区间过多，仅使用前 15 段生成包络')
      speech.splice(maxIntervals)
    }
    const duration = item.duration_ms
    const attack = Math.max(0, Math.round(duckAttackMs.value))
    const release = Math.max(0, Math.round(duckReleaseMs.value))
    const gain = clamp(Math.round(duckDb.value), -60, 0)
    const points: AudioEnvelopePoint[] = []
    for (const interval of speech) {
      const start = clamp(Math.round(interval.start), 0, duration)
      const end = clamp(Math.round(interval.end), 0, duration)
      if (end <= start) continue
      if (start > 0 && attack > 0) {
        points.push({
          at_ms: Math.max(0, start - attack),
          gain_db: 0,
          easing: 'ease_in_out',
        })
      }
      points.push({ at_ms: start, gain_db: gain, easing: 'ease_in_out' })
      points.push({ at_ms: end, gain_db: gain, easing: 'ease_in_out' })
      if (end < duration && release > 0) {
        points.push({
          at_ms: Math.min(duration, end + release),
          gain_db: 0,
          easing: 'ease_in_out',
        })
      }
    }
    const byTime = new Map<number, AudioEnvelopePoint>()
    for (const point of points) {
      byTime.set(point.at_ms, point)
    }
    if (!byTime.has(0)) {
      byTime.set(0, { at_ms: 0, gain_db: 0, easing: 'linear' })
    }
    if (!byTime.has(duration)) {
      byTime.set(duration, {
        at_ms: duration,
        gain_db: 0,
        easing: 'linear',
      })
    }
    const envelope = Array.from(byTime.values()).sort(
      (left, right) => left.at_ms - right.at_ms,
    )
    if (envelope.length < 2 || envelope.length > 64) {
      ElMessage.warning('生成的对白包络点数量不合法，请调整对白区间')
      return
    }
    await applyPatch({ audio_envelope: envelope })
    ElMessage.success(`已按对白生成 ${envelope.length} 个包络点`)
  } catch {
    ElMessage.error('读取对白区间失败')
  } finally {
    ducking.value = false
  }
}

const kindLabel = computed(() => {
  if (!props.item) return ''
  if (isTextItem(props.item)) return '字幕'
  if (props.trackType === 'audio') return '音频'
  return '视频'
})
</script>

<template>
  <aside class="clip-inspector">
    <header class="inspector-head">
      <h2>片段检查器</h2>
      <p>看看选中片段的素材窗口</p>
    </header>

    <div v-if="!item" class="inspector-empty">
      <span class="empty-mark">片</span>
      <h3>还没有选中片段</h3>
      <p>点一个片段看看。</p>
    </div>

    <template v-else>
      <div class="inspector-asset">
        <span class="asset-label">{{ kindLabel }}</span>
        <strong :title="assetName">{{ assetName }}</strong>
        <span v-if="asset?.availability === 'offline'" class="offline-tag">素材离线</span>
      </div>

      <dl class="inspector-rows">
        <div class="inspector-row inspector-row--edit">
          <dt>时间线起点</dt>
          <dd class="edit-field">
            <div class="edit-line">
              <el-input-number
                v-model="startSeconds"
                class="edit-number"
                size="small"
                :min="0"
                :step="frameStepSeconds"
                :precision="3"
                :controls="false"
                :disabled="disabled"
                @change="commitStart"
              />
              <span class="edit-unit">秒</span>
            </div>
            <span class="edit-timecode">{{ startTimecode }}</span>
          </dd>
        </div>

        <template v-if="isClipItem(item)">
          <div class="inspector-row inspector-row--edit">
            <dt>素材入点</dt>
            <dd class="edit-field">
              <div class="edit-line">
                <el-input-number
                  v-model="inSeconds"
                  class="edit-number"
                size="small"
                  :min="0"
                  :max="assetDurationSeconds"
                  :step="frameStepSeconds"
                  :precision="3"
                  :controls="false"
                  :disabled="disabled"
                  @change="commitIn"
                />
                <span class="edit-unit">秒</span>
              </div>
              <span class="edit-timecode">{{ inTimecode }}</span>
            </dd>
          </div>
          <div class="inspector-row inspector-row--edit">
            <dt>素材出点</dt>
            <dd class="edit-field">
              <div class="edit-line">
                <el-input-number
                  v-model="outSeconds"
                  class="edit-number"
                size="small"
                  :min="0"
                  :max="assetDurationSeconds"
                  :step="frameStepSeconds"
                  :precision="3"
                  :controls="false"
                  :disabled="disabled"
                  @change="commitOut"
                />
                <span class="edit-unit">秒</span>
              </div>
              <span class="edit-timecode">{{ outTimecode }}</span>
            </dd>
          </div>
          <div
            v-if="trackType === 'video'"
            class="inspector-row inspector-row--edit"
          >
            <dt>混合模式</dt>
            <dd class="edit-field">
              <el-select
                :model-value="item.blend_mode"
                size="small"
                class="blend-select"
                :disabled="disabled"
                @change="commitBlendMode"
              >
                <el-option
                  v-for="option in BLEND_OPTIONS"
                  :key="option.value"
                  :label="option.label"
                  :value="option.value"
                />
              </el-select>
            </dd>
          </div>
          <div class="inspector-row">
            <dt>片段时长</dt>
            <dd>{{ formatDuration(item.duration_ms) }}</dd>
          </div>
          <div class="inspector-row">
            <dt>结束位置</dt>
            <dd>{{ formatTimecode(item.timeline_end_ms, fps) }}</dd>
          </div>
        </template>

        <template v-if="isAudioClip">
          <div class="audio-section-head">
            <span>音频</span>
            <span class="audio-section-hint">预览与导出使用同一套音量曲线</span>
          </div>
          <div class="inspector-row inspector-row--edit">
            <dt>淡入</dt>
            <dd class="edit-field">
              <div class="edit-line">
                <el-input-number
                  v-model="fadeInMs"
                  class="edit-number"
                  size="small"
                  :min="0"
                  :max="itemDurationMs"
                  :step="100"
                  :precision="0"
                  :controls="false"
                  :disabled="disabled"
                  @change="(value: number | undefined) => commitFade('in', value)"
                />
                <span class="edit-unit">ms</span>
              </div>
            </dd>
          </div>
          <div class="inspector-row inspector-row--edit">
            <dt>淡出</dt>
            <dd class="edit-field">
              <div class="edit-line">
                <el-input-number
                  v-model="fadeOutMs"
                  class="edit-number"
                  size="small"
                  :min="0"
                  :max="itemDurationMs"
                  :step="100"
                  :precision="0"
                  :controls="false"
                  :disabled="disabled"
                  @change="(value: number | undefined) => commitFade('out', value)"
                />
                <span class="edit-unit">ms</span>
              </div>
            </dd>
          </div>
          <div class="inspector-row envelope-head-row">
            <dt>音量包络</dt>
            <dd class="envelope-actions">
              <el-button
                size="small"
                text
                :disabled="disabled || envelopePoints.length >= 64"
                @click="addEnvelopePoint"
              >
                <el-icon><Plus /></el-icon>
                添加
              </el-button>
              <el-button
                size="small"
                text
                :disabled="disabled || envelopePoints.length === 0"
                @click="clearEnvelope"
              >
                清除
              </el-button>
            </dd>
          </div>
          <div v-if="envelopePoints.length" class="envelope-editor">
            <svg
              class="envelope-chart"
              viewBox="0 0 100 36"
              preserveAspectRatio="none"
              aria-label="音量包络预览"
            >
              <line x1="0" y1="2" x2="100" y2="2" class="chart-guide" />
              <line x1="0" y1="34" x2="100" y2="34" class="chart-guide" />
              <polyline
                :points="envelopeChart.polyline"
                class="chart-polyline"
              />
              <circle
                v-for="(dot, index) in envelopeChart.dots"
                :key="`dot-${index}`"
                :cx="dot.x"
                :cy="dot.y"
                r="1.2"
                class="chart-dot"
              />
            </svg>
            <div
              v-for="(point, index) in envelopePoints"
              :key="`point-${index}`"
              class="envelope-row"
            >
              <el-input-number
                :model-value="point.at_ms"
                class="envelope-number"
                size="small"
                :min="0"
                :max="itemDurationMs"
                :step="100"
                :precision="0"
                :controls="false"
                :disabled="disabled"
                @change="(value: number | undefined) => commitEnvelopePoint(index, 'at_ms', value)"
              />
              <span class="edit-unit">ms</span>
              <el-input-number
                :model-value="point.gain_db"
                class="envelope-number envelope-gain"
                size="small"
                :min="-60"
                :max="0"
                :step="1"
                :precision="1"
                :controls="false"
                :disabled="disabled"
                @change="(value: number | undefined) => commitEnvelopePoint(index, 'gain_db', value)"
              />
              <span class="edit-unit">dB</span>
              <el-select
                :model-value="point.easing"
                class="easing-select"
                size="small"
                :disabled="disabled"
                @change="(value: KeyframeEasing) => commitEnvelopeEasing(index, value)"
              >
                <el-option
                  v-for="option in easingOptions"
                  :key="option.value"
                  :label="option.label"
                  :value="option.value"
                />
              </el-select>
              <el-button
                text
                size="small"
                class="envelope-remove"
                :disabled="disabled || envelopePoints.length <= 2"
                @click="removeEnvelopePoint(index)"
              >
                <el-icon><Delete /></el-icon>
              </el-button>
            </div>
            <p class="envelope-note">
              0 dB 为原始音量，-60 dB 接近静音；HTML 预览的音量上限为 0 dB，正增益请用音频增益效果。
            </p>
          </div>
          <p v-else class="envelope-empty">
            暂无包络点，音频按 0 dB 播放。添加后可在片段内画音量折线。
          </p>

          <div class="duck-panel">
            <div class="duck-head">
              <div>
                <strong>按对白闪避</strong>
                <span>读取当前序列的对白区间，生成音量包络点。</span>
              </div>
              <el-button
                size="small"
                type="primary"
                text
                :loading="ducking"
                :disabled="disabled"
                @click="applyDucking"
              >
                生成包络
              </el-button>
            </div>
            <div class="duck-grid">
              <label>
                闪避音量 dB
                <el-input-number
                  v-model="duckDb"
                  size="small"
                  :min="-60"
                  :max="0"
                  :step="1"
                  :controls="false"
                  :disabled="disabled"
                />
              </label>
              <label>
                进入 ms
                <el-input-number
                  v-model="duckAttackMs"
                  size="small"
                  :min="0"
                  :max="2000"
                  :step="50"
                  :controls="false"
                  :disabled="disabled"
                />
              </label>
              <label>
                退出 ms
                <el-input-number
                  v-model="duckReleaseMs"
                  size="small"
                  :min="0"
                  :max="2000"
                  :step="50"
                  :controls="false"
                  :disabled="disabled"
                />
              </label>
            </div>
          </div>
        </template>

        <template v-if="isTextItem(item)">
          <div class="inspector-row inspector-row--edit">
            <dt>时长</dt>
            <dd class="edit-field">
              <div class="edit-line">
                <el-input-number
                  v-model="durationSeconds"
                  class="edit-number"
                size="small"
                  :min="0.001"
                  :step="0.1"
                  :precision="3"
                  :controls="false"
                  :disabled="disabled"
                  @change="commitDuration"
                />
                <span class="edit-unit">秒</span>
              </div>
              <span class="edit-timecode">{{ durationHint }}</span>
            </dd>
          </div>
          <div class="inspector-row">
            <dt>结束位置</dt>
            <dd>{{ formatTimecode(item.timeline_end_ms, fps) }}</dd>
          </div>
          <div class="inspector-row">
            <dt>字幕内容</dt>
            <dd class="text-cell">{{ item.text.content }}</dd>
          </div>
        </template>

        <template v-if="linked">
          <div class="inspector-row">
            <dt>联动</dt>
            <dd>已联动（视频 + 音频）</dd>
          </div>
        </template>
      </dl>

      <TransformInspector
        v-if="isClipItem(item) && trackType === 'video'"
        :item="item"
        :disabled="disabled"
      />
      <SpeedCurveEditor
        v-if="isClipItem(item)"
        :item="item"
        :disabled="disabled"
      />

      <div class="inspector-actions">
        <el-button type="primary" :disabled="!canSplit" @click="emit('split')">
          <el-icon><Scissor /></el-icon>
          分割
        </el-button>
        <el-button :disabled="disabled" @click="emit('delete')">
          <el-icon><Delete /></el-icon>
          删除
        </el-button>
      </div>
      <div v-if="linked" class="inspector-link">
        <el-button size="small" text @click="emit('unlink')">
          <el-icon><Link /></el-icon>
          解除联动
        </el-button>
        <span>解除后可单独调整音频；删除音频片段即可只保留画面。</span>
      </div>
      <p v-if="splitHint" class="inspector-hint">{{ splitHint }}</p>
    </template>

    <footer class="inspector-foot">
      快捷键：S 分割，Delete 删除，空格播放/暂停，M 标记，L 解除联动，Ctrl+Z 撤销；按 ? 查看全部。
    </footer>
  </aside>
</template>

<style scoped>
.clip-inspector {
  display: flex;
  min-height: 0;
  flex-direction: column;
  overflow: auto;
  border: 1px solid var(--line);
  border-radius: 16px;
  background: #ffffff;
}

.inspector-head {
  padding: 14px 16px 12px;
  border-bottom: 1px solid var(--line);
}

.inspector-head h2 {
  font-family: var(--font-display);
  font-size: 16px;
  font-weight: 700;
}

.inspector-head p {
  margin-top: 2px;
  color: var(--faint);
  font-size: 10px;
}

.inspector-empty {
  display: flex;
  align-items: center;
  flex: 1;
  flex-direction: column;
  justify-content: center;
  padding: 34px 18px;
  text-align: center;
}

.empty-mark {
  display: grid;
  width: 46px;
  height: 46px;
  margin-bottom: 10px;
  place-items: center;
  border-radius: 14px;
  color: var(--ember);
  font-size: 16px;
  background: var(--ember-soft);
}

.inspector-empty h3 {
  font-size: 13px;
  font-weight: 600;
}

.inspector-empty p {
  margin-top: 4px;
  color: var(--faint);
  font-size: 11px;
}

.inspector-asset {
  display: flex;
  align-items: center;
  gap: 7px;
  padding: 12px 16px;
  border-bottom: 1px dashed var(--line);
}

.asset-label {
  flex: 0 0 auto;
  padding: 1px 6px;
  border-radius: 999px;
  color: var(--ember-bright);
  font-size: 9px;
  background: var(--ember-soft);
}

.inspector-asset strong {
  overflow: hidden;
  color: var(--text-soft);
  font-size: 12px;
  font-weight: 500;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.offline-tag {
  flex: 0 0 auto;
  margin-left: auto;
  color: #b55f54;
  font-size: 9px;
}

.inspector-rows {
  display: flex;
  flex-direction: column;
  margin: 0;
  padding: 8px 16px 4px;
}

.inspector-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 7px 0;
  border-bottom: 1px dashed var(--line);
}

.inspector-row:last-child {
  border-bottom: 0;
}

.inspector-row dt {
  color: var(--faint);
  font-size: 10px;
}

.inspector-row dd {
  margin: 0;
  color: var(--text-soft);
  font-family: var(--font-mono);
  font-size: 10px;
  text-align: right;
}

.inspector-row--edit {
  align-items: center;
}

.inspector-row--edit dt {
  padding-top: 0;
}

/* 数值与对应时间码并排一行，不再上下两行各占 24px。 */
.edit-field {
  display: flex;
  min-width: 0;
  flex-direction: row;
  align-items: center;
  justify-content: flex-end;
  gap: 5px;
}

.edit-line {
  display: flex;
  align-items: center;
  gap: 3px;
}

.edit-number {
  width: 92px;
}

.edit-number :deep(.el-input__wrapper) {
  padding: 0 6px;
}

.edit-number :deep(.el-input__inner) {
  height: 24px;
  font-family: var(--font-mono);
  font-size: 10px;
  text-align: right;
}

.edit-unit {
  color: var(--faint);
  font-size: 9px;
}

.blend-select {
  width: 118px;
}

.blend-select :deep(.el-select__wrapper) {
  min-height: 24px;
  padding: 0 6px;
  font-size: 10px;
}

.edit-timecode {
  flex: 0 0 auto;
  color: var(--faint);
  font-family: var(--font-mono);
  font-size: 8px;
  line-height: 1;
  white-space: nowrap;
}

.audio-section-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  margin-top: 4px;
  padding: 10px 0 2px;
  border-top: 1px dashed var(--line);
  color: var(--text-soft);
  font-size: 10px;
  font-weight: 600;
}

.audio-section-hint {
  color: var(--faint);
  font-size: 8px;
  font-weight: 400;
}

.envelope-head-row {
  align-items: center;
}

.envelope-actions {
  display: flex;
  align-items: center;
  gap: 2px;
}

.envelope-actions :deep(.el-button) {
  margin-left: 0;
  padding: 2px 5px;
  font-size: 9px;
}

.envelope-editor {
  padding: 4px 0 2px;
}

.envelope-chart {
  display: block;
  width: 100%;
  height: 48px;
  margin-bottom: 4px;
  border-radius: 6px;
  background: var(--ember-soft);
}

.chart-guide {
  stroke: rgba(120, 120, 120, 0.28);
  stroke-dasharray: 2 2;
  stroke-width: 0.4;
}

.chart-polyline {
  fill: none;
  stroke: var(--ember-bright);
  stroke-linecap: round;
  stroke-linejoin: round;
  stroke-width: 1;
  vector-effect: non-scaling-stroke;
}

.chart-dot {
  fill: var(--ember);
  stroke: #ffffff;
  stroke-width: 0.5;
  vector-effect: non-scaling-stroke;
}

.envelope-row {
  display: flex;
  align-items: center;
  gap: 3px;
  padding: 2px 0;
}

.envelope-number {
  width: 58px;
}

.envelope-gain {
  width: 56px;
}

.easing-select {
  width: 72px;
}

.easing-select :deep(.el-select__wrapper) {
  min-height: 24px;
  padding: 0 4px;
  font-size: 9px;
}

.envelope-remove {
  margin-left: auto;
  padding: 0 2px;
}

.envelope-note,
.envelope-empty {
  padding: 4px 0 2px;
  color: var(--faint);
  font-size: 8px;
  line-height: 1.5;
}

.duck-panel {
  margin-top: 6px;
  padding: 8px;
  border: 1px solid var(--line);
  border-radius: 8px;
  background: #fbfcfa;
}

.duck-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
}

.duck-head strong {
  display: block;
  color: var(--text-soft);
  font-size: 10px;
}

.duck-head span {
  color: var(--faint);
  font-size: 8px;
  line-height: 1.5;
}

.duck-grid {
  display: grid;
  gap: 5px;
  margin-top: 6px;
  grid-template-columns: repeat(3, minmax(0, 1fr));
}

.duck-grid label {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 2px;
  color: var(--faint);
  font-size: 8px;
}

.duck-grid :deep(.el-input-number) {
  width: 100%;
}

.text-cell {
  max-width: 180px;
  font-family: var(--font-body) !important;
  line-height: 1.5;
  overflow-wrap: anywhere;
}

.inspector-actions {
  display: flex;
  gap: 6px;
  padding: 10px 16px 0;
}

.inspector-actions :deep(.el-button) {
  flex: 1;
}

.inspector-link {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 4px 16px 0;
  color: var(--faint);
  font-size: 9px;
}

.inspector-hint {
  padding: 7px 16px 0;
  color: var(--faint);
  font-size: 9px;
  line-height: 1.5;
}

.inspector-foot {
  margin-top: auto;
  padding: 11px 16px;
  border-top: 1px solid var(--line);
  color: var(--faint);
  font-size: 9px;
  line-height: 1.6;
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

.inspector-row {
  padding: 6px 0;
  border-bottom: 1px solid #d8d5c8;
}

.inspector-row:last-child {
  border-bottom: 0;
}

.asset-label {
  color: var(--bold-muted, #5f5f57);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 800;
  letter-spacing: 0.1em;
  text-transform: uppercase;
}

.edit-field,
.edit-number,
.edit-timecode,
.edit-unit,
.blend-select,
.easing-select {
  color: var(--bold-ink, #0a0a0a);
  background: var(--bold-paper, #f3f0e4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  font-family: var(--bold-mono, monospace);
  font-size: 10px;
  font-weight: 700;
}

.edit-field:focus,
.edit-number:focus,
.edit-timecode:focus {
  outline: none;
  box-shadow: inset 0 -3px 0 var(--bold-acid, #6f8cff);
}

.inspector-actions,
.inspector-foot,
.inspector-link,
.audio-section-hint,
.envelope-note,
.inspector-hint {
  color: var(--bold-muted, #5f5f57);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 700;
  letter-spacing: 0.08em;
}

.envelope-editor,
.duck-panel {
  padding: 8px;
  background: var(--bold-paper, #f3f0e4);
  border: 2px solid var(--bold-ink, #0a0a0a);
}

.envelope-head-row,
.duck-head,
.envelope-head,
.envelope-gain,
.envelope-number,
.envelope-actions {
  color: var(--bold-ink, #0a0a0a);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 800;
}

.envelope-chart,
.chart-guide {
  background: var(--bold-paper, #f3f0e4);
  border-color: #c9c5b6;
}

.chart-polyline {
  stroke: var(--bold-ink, #0a0a0a);
}

.chart-dot {
  background: var(--bold-acid, #6f8cff);
  border: 2px solid var(--bold-ink, #0a0a0a);
}

.envelope-remove {
  color: #fff;
  background: var(--bold-red, #ff3b30);
  border: 2px solid var(--bold-ink, #0a0a0a);
}

.inspector-empty, .envelope-empty {
  color: var(--bold-muted, #5f5f57);
  background: var(--bold-paper, #f3f0e4);
  border: 2px dashed var(--bold-ink, #0a0a0a);
  font-size: 12px;
  text-align: center;
}

.clip-inspector :deep(.el-button) {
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

.clip-inspector :deep(.el-button:hover:not(.is-disabled)) {
  color: var(--bold-panel, #fffdf4);
  background: var(--bold-ink, #0a0a0a);
}

.clip-inspector :deep(.el-button--primary) {
  color: var(--bold-acid-ink, #080b20);
  background: var(--bold-acid, #6f8cff);
  border-color: var(--bold-ink, #0a0a0a);
}

.clip-inspector :deep(.el-input__wrapper),
.clip-inspector :deep(.el-select__wrapper),
.clip-inspector :deep(.el-textarea__inner),
.clip-inspector :deep(.el-input-number) {
  background: var(--bold-paper, #f3f0e4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  box-shadow: none;
}</style>