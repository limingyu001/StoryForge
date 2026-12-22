<script setup lang="ts">
import { computed } from 'vue'
import { ElMessage } from 'element-plus'
import { Refresh } from '@element-plus/icons-vue'

import { useEditingStore } from '@/stores/editing'
import type { EditingItem, TransformProperty } from '@/types/editing'
import {
  TRANSFORM_LABELS,
  TRANSFORM_LIMITS,
  TRANSFORM_PROPERTIES,
  evaluateTransform,
  identityTransform,
  keyframeAt,
} from '@/utils/keyframes'

const props = defineProps<{
  item: EditingItem
  disabled: boolean
}>()

const store = useEditingStore()
const locked = computed(
  () =>
    props.disabled ||
    store.saving ||
    store.readOnly ||
    Boolean(store.selectedTrack?.state.locked),
)

const localMs = computed(() =>
  Math.max(0, store.playheadMs - props.item.timeline_start_ms),
)
const inside = computed(
  () =>
    store.playheadMs >= props.item.timeline_start_ms &&
    store.playheadMs <= props.item.timeline_end_ms,
)
const values = computed(() => evaluateTransform(props.item.transform, localMs.value))

function hasKeyframes(property: TransformProperty): boolean {
  return (props.item.transform.keyframes[property]?.length ?? 0) > 0
}

function hasKeyframeHere(property: TransformProperty): boolean {
  return Boolean(keyframeAt(props.item.transform, property, localMs.value))
}

function limit(property: TransformProperty): [number, number] {
  return TRANSFORM_LIMITS[property]
}

function step(property: TransformProperty): number {
  if (property === 'scale') return 0.01
  if (property === 'opacity') return 0.01
  return 1
}

async function commit(property: TransformProperty, raw: number | undefined): Promise<void> {
  if (raw === undefined || Number.isNaN(raw)) return
  const [min, max] = limit(property)
  const value = Math.min(max, Math.max(min, Number(raw)))
  let ok = false
  if (hasKeyframes(property) && inside.value) {
    ok = await store.addTransformKeyframe(
      props.item.id,
      property,
      store.playheadMs,
      value,
    )
  } else {
    ok = await store.updateTransform(props.item.id, { [property]: value })
  }
  if (!ok && store.error) ElMessage.error(store.error)
}

async function toggleKeyframe(property: TransformProperty): Promise<void> {
  if (!inside.value) {
    ElMessage.info('把播放头放到元素时长内再打关键帧')
    return
  }
  let ok = false
  if (hasKeyframeHere(property)) {
    ok = await store.removeTransformKeyframe(
      props.item.id,
      property,
      store.playheadMs,
    )
  } else {
    ok = await store.addTransformKeyframe(
      props.item.id,
      property,
      store.playheadMs,
      values.value[property],
    )
  }
  if (!ok && store.error) ElMessage.error(store.error)
}

async function resetTransform(): Promise<void> {
  const ok = await store.updateTransform(props.item.id, identityTransform())
  if (!ok && store.error) ElMessage.error(store.error)
}
</script>

<template>
  <section class="transform-inspector">
    <div class="transform-head">
      <div>
        <h3>基础属性</h3>
        <p>位置、缩放、旋转与透明度；菱形可记录关键帧。</p>
      </div>
      <el-button size="small" text :disabled="locked" @click="resetTransform">
        <el-icon><Refresh /></el-icon>
        重置
      </el-button>
    </div>

    <div class="transform-rows">
      <div v-for="property in TRANSFORM_PROPERTIES" :key="property" class="transform-row">
        <span class="transform-label">{{ TRANSFORM_LABELS[property] }}</span>
        <el-input-number
          size="small"
          :model-value="Number(values[property].toFixed(property === 'scale' ? 2 : 1))"
          :min="limit(property)[0]"
          :max="limit(property)[1]"
          :step="step(property)"
          :controls="false"
          :disabled="locked || (hasKeyframes(property) && !inside)"
          @change="commit(property, Number($event))"
        />
        <button
          type="button"
          class="keyframe-toggle"
          :class="{
            'keyframe-toggle--track': hasKeyframes(property),
            'keyframe-toggle--here': hasKeyframeHere(property),
          }"
          :disabled="locked || !inside"
          :title="
            hasKeyframeHere(property)
              ? '删除当前时刻关键帧'
              : '在当前时刻添加关键帧'
          "
          @click="toggleKeyframe(property)"
        >
          ◇
        </button>
      </div>
    </div>
    <p class="transform-hint">
      关键帧时间相对元素起点；已有动画的属性在播放头处修改数值会更新/新增关键帧。
    </p>
  </section>
</template>

<style scoped>
.transform-inspector {
  padding: 10px;
  border: 1px solid var(--line);
  border-radius: 10px;
  background: #fbfcfa;
}

.transform-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
}

.transform-head h3 {
  color: var(--text-soft);
  font-family: var(--font-display);
  font-size: 12px;
  font-weight: 700;
}

.transform-head p {
  margin-top: 2px;
  color: var(--faint);
  font-size: 9px;
  line-height: 1.5;
}

.transform-rows {
  display: flex;
  flex-direction: column;
  gap: 5px;
  margin-top: 8px;
}

.transform-row {
  display: grid;
  grid-template-columns: 58px minmax(0, 1fr) 22px;
  align-items: center;
  gap: 6px;
}

.transform-label {
  color: var(--muted);
  font-size: 10px;
}

.transform-row :deep(.el-input-number) {
  width: 100%;
}

.keyframe-toggle {
  display: grid;
  width: 20px;
  height: 20px;
  padding: 0;
  border: 1px solid var(--line-strong);
  border-radius: 4px;
  place-items: center;
  color: var(--faint);
  font-size: 12px;
  line-height: 1;
  cursor: pointer;
  background: #ffffff;
}

.keyframe-toggle--track {
  border-color: var(--butter);
  color: var(--butter);
}

.keyframe-toggle--here {
  color: #ffffff;
  background: var(--butter);
}

.keyframe-toggle:disabled {
  cursor: not-allowed;
  opacity: 0.4;
}

.transform-hint {
  margin-top: 7px;
  color: var(--faint);
  font-size: 9px;
  line-height: 1.5;
}
/* ===== Gether Bold UI 皮肤层（追加，靠后覆盖） ===== */

.panel-head,
.transform-head {
  padding-bottom: 8px;
  border-bottom: 2px solid var(--bold-ink, #0a0a0a);
}

.panel-head h2,
.panel-head h3,
.transform-head h2,
.transform-head h3 {
  margin: 0;
  color: var(--bold-ink, #0a0a0a);
  font-family: var(--bold-display, sans-serif);
  font-size: 14px;
  font-weight: 900;
  letter-spacing: -0.02em;
}

.section-title,
.menu-label,
.transform-label,
.subtitle-meta,
.overlay-hint,
.overlay-note,
.transform-hint,
.version-desc,
.change-actor,
.shortcut-note,
.agent-events {
  color: var(--bold-muted, #5f5f57);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 800;
  letter-spacing: 0.12em;
  text-transform: uppercase;
}

.transform-rows {
  display: grid;
  gap: 0;
}

.transform-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 6px 0;
  border-bottom: 1px solid #d8d5c8;
}

.transform-row:last-child {
  border-bottom: 0;
}

.transform-row input,
.transform-row :deep(.el-input__wrapper) {
  color: var(--bold-ink, #0a0a0a);
  background: var(--bold-paper, #f3f0e4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  font-family: var(--bold-mono, monospace);
  font-size: 10px;
  font-weight: 700;
}

.keyframe-toggle {
  padding: 2px 7px;
  color: var(--bold-ink, #0a0a0a);
  background: var(--bold-panel, #fffdf4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 800;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  cursor: pointer;
}

.keyframe-toggle--track {
  color: var(--bold-acid-ink, #080b20);
  background: var(--bold-acid, #6f8cff);
}

.keyframe-toggle--here {
  color: #fff;
  background: var(--bold-ink, #0a0a0a);
}

.transform-inspector :deep(.el-button) {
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

.transform-inspector :deep(.el-button:hover:not(.is-disabled)) {
  color: var(--bold-panel, #fffdf4);
  background: var(--bold-ink, #0a0a0a);
}

.transform-inspector :deep(.el-button--primary) {
  color: var(--bold-acid-ink, #080b20);
  background: var(--bold-acid, #6f8cff);
  border-color: var(--bold-ink, #0a0a0a);
}

.transform-inspector :deep(.el-input__wrapper),
.transform-inspector :deep(.el-select__wrapper),
.transform-inspector :deep(.el-textarea__inner),
.transform-inspector :deep(.el-input-number) {
  background: var(--bold-paper, #f3f0e4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  box-shadow: none;
}</style>