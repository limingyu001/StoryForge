<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { Delete, Link, Scissor } from '@element-plus/icons-vue'

import SpeedCurveEditor from '@/components/editor/SpeedCurveEditor.vue'
import TransformInspector from '@/components/editor/TransformInspector.vue'
import { useEditingStore } from '@/stores/editing'
import {
  isClipItem,
  isTextItem,
  type BlendMode,
  type EditingAsset,
  type EditingItem,
  type UpdateItemPayload,
} from '@/types/editing'
import { formatDuration, formatTimecode } from '@/utils/time'

const props = defineProps<{
  item: EditingItem | null
  asset: EditingAsset | null
  fps: number
  playheadMs: number
  disabled: boolean
  trackType: 'video' | 'audio' | 'subtitle' | null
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
const speedValue = ref(1)
const durationSeconds = ref(0)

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
    speedValue.value = Number(item.speed.toFixed(2))
  } else {
    inSeconds.value = 0
    outSeconds.value = 0
    speedValue.value = 1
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
const speedDurationHint = computed(() => {
  const item = props.item
  if (!item || !isClipItem(item)) return ''
  const speed = Math.max(speedValue.value, 0.01)
  return `成片 ${formatDuration(
    Math.round((item.source.out_ms - item.source.in_ms) / speed),
  )}`
})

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

async function commitSpeed(value: number | undefined): Promise<void> {
  if (value === undefined || Number.isNaN(value)) {
    syncFromItem()
    return
  }
  const speed = Number(Math.min(4, Math.max(0.25, value)).toFixed(2))
  speedValue.value = speed
  await applyPatch({ speed })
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

const BLEND_OPTIONS: Array<{ value: BlendMode; label: string }> = [
  { value: 'normal', label: '正常' },
  { value: 'multiply', label: '正片叠底' },
  { value: 'screen', label: '滤色' },
  { value: 'overlay', label: '叠加' },
  { value: 'darken', label: '变暗' },
  { value: 'lighten', label: '变亮' },
  { value: 'color-dodge', label: '颜色减淡' },
  { value: 'color-burn', label: '颜色加深' },
  { value: 'hard-light', label: '强光' },
  { value: 'soft-light', label: '柔光' },
  { value: 'difference', label: '差值' },
  { value: 'exclusion', label: '排除' },
]

async function commitBlendMode(value: BlendMode): Promise<void> {
  if (props.disabled) return
  await applyPatch({ blend_mode: value })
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
          <div class="inspector-row inspector-row--edit">
            <dt>速度</dt>
            <dd class="edit-field">
              <div class="edit-line">
                <el-input-number
                  v-model="speedValue"
                  class="edit-number"
                size="small"
                  :min="0.25"
                  :max="4"
                  :step="0.05"
                  :precision="2"
                  :controls="false"
                  :disabled="disabled"
                  @change="commitSpeed"
                />
                <span class="edit-unit">×</span>
              </div>
              <span class="edit-timecode">{{ speedDurationHint }}</span>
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

        <template v-else-if="isTextItem(item)">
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
        <span>解除后可单独调整音频，做 J/L cut。</span>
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
  align-items: flex-start;
}

.inspector-row--edit dt {
  padding-top: 3px;
}

.edit-field {
  display: flex;
  min-width: 0;
  flex-direction: column;
  align-items: flex-end;
  gap: 2px;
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
  color: var(--faint);
  font-family: var(--font-mono);
  font-size: 8px;
  white-space: nowrap;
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
</style>