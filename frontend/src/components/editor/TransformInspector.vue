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
      <el-button size="small" text :disabled="disabled" @click="resetTransform">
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
          :disabled="disabled || (hasKeyframes(property) && !inside)"
          @change="commit(property, Number($event))"
        />
        <button
          type="button"
          class="keyframe-toggle"
          :class="{
            'keyframe-toggle--track': hasKeyframes(property),
            'keyframe-toggle--here': hasKeyframeHere(property),
          }"
          :disabled="disabled || !inside"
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
</style>