<script setup lang="ts">
import { computed } from 'vue'
import { ElMessage } from 'element-plus'
import { Delete, Plus } from '@element-plus/icons-vue'

import type { EditingEffect, EffectCatalogEntry } from '@/types/editing'
import { useEditingStore } from '@/stores/editing'

const editing = useEditingStore()

const item = computed(() => editing.selectedItem)
const trackType = computed(() => editing.selectedTrack?.type ?? null)

const target = computed(() => {
  if (!item.value) return null
  if (item.value.kind === 'text') return 'text'
  return trackType.value === 'audio' ? 'audio' : 'video'
})

const available = computed<EffectCatalogEntry[]>(() =>
  editing.effectCatalog.filter((entry) => {
    if (!target.value) return false
    if (entry.targets.includes(target.value)) return true
    return (
      (target.value === 'video' || target.value === 'audio') &&
      entry.targets.includes('clip')
    )
  }),
)

async function addEffect(entry: EffectCatalogEntry): Promise<void> {
  if (!item.value) return
  const params = Object.fromEntries(
    entry.params.map((param) => [
      param.name,
      { mode: 'static' as const, value: param.default },
    ]),
  )
  const ok = await editing.addEffect(item.value.id, entry.type, params)
  if (!ok && editing.error) ElMessage.error(editing.error)
}

async function toggleEffect(effect: EditingEffect): Promise<void> {
  if (!item.value) return
  const ok = await editing.updateEffect(item.value.id, effect, {
    enabled: !effect.enabled,
  })
  if (!ok && editing.error) ElMessage.error(editing.error)
}

async function changeParam(
  effect: EditingEffect,
  name: string,
  value: number,
): Promise<void> {
  if (!item.value) return
  const ok = await editing.updateEffect(item.value.id, effect, {
    params: {
      ...effect.params,
      [name]: { mode: 'static', value: Number(value) },
    },
  })
  if (!ok && editing.error) ElMessage.error(editing.error)
}

async function removeEffect(effect: EditingEffect): Promise<void> {
  if (!item.value) return
  const ok = await editing.removeEffect(item.value.id, effect.id)
  if (!ok && editing.error) ElMessage.error(editing.error)
}
</script>

<template>
  <section class="effect-inspector">
    <header class="panel-head">
      <div>
        <h2>效果</h2>
        <p>只保存静态参数；透明度/音量在预览与导出生效</p>
      </div>
    </header>

    <div v-if="!item" class="effect-empty">
      先选中一个片段，再添加效果。
    </div>

    <template v-else>
      <div class="effect-item-name">
        {{ item.kind === 'text' ? item.text.content : editing.selectedAsset?.name || item.id }}
      </div>

      <div v-if="!item.effects.length" class="effect-empty">
        这个片段还没有效果。
      </div>

      <div class="effect-list">
        <article v-for="effect in item.effects" :key="effect.id" class="effect-card">
          <div class="effect-head">
            <strong>{{ effect.type }}</strong>
            <el-switch
              size="small"
              :model-value="effect.enabled"
              @update:model-value="toggleEffect(effect)"
            />
            <button type="button" class="effect-remove" @click="removeEffect(effect)">
              <el-icon><Delete /></el-icon>
            </button>
          </div>
          <div class="effect-params">
            <label v-for="(param, name) in effect.params" :key="name">
              <span>{{ name }}</span>
              <el-input-number
                size="small"
                :model-value="Number(param.value ?? 0)"
                :step="0.1"
                :controls="false"
                @change="changeParam(effect, String(name), Number($event ?? 0))"
              />
            </label>
          </div>
        </article>
      </div>

      <div class="effect-add">
        <span>添加效果</span>
        <el-button
          v-for="entry in available"
          :key="entry.type"
          size="small"
          :loading="editing.saving"
          @click="addEffect(entry)"
        >
          <el-icon><Plus /></el-icon>
          {{ entry.label }}
        </el-button>
      </div>
      <p class="effect-note">
        效果参数只支持静态值；透明度与音量会进入预览和导出，调色暂不渲染。效果数组顺序即应用顺序。
      </p>
    </template>
  </section>
</template>

<style scoped>
.effect-inspector {
  display: flex;
  min-height: 0;
  flex-direction: column;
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

.effect-item-name {
  padding: 9px 16px;
  border-bottom: 1px dashed var(--line);
  overflow: hidden;
  color: var(--text-soft);
  font-size: 11px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.effect-empty {
  padding: 26px 18px;
  color: var(--faint);
  font-size: 11px;
  text-align: center;
}

.effect-list {
  display: flex;
  flex-direction: column;
  gap: 7px;
  padding: 10px 12px;
}

.effect-card {
  padding: 9px 10px;
  border: 1px solid var(--line);
  border-radius: 10px;
  background: #fbfcfa;
}

.effect-head {
  display: flex;
  align-items: center;
  gap: 6px;
}

.effect-head strong {
  flex: 1;
  color: var(--text-soft);
  font-family: var(--font-mono);
  font-size: 10px;
}

.effect-remove {
  display: grid;
  width: 20px;
  height: 20px;
  padding: 0;
  place-items: center;
  border: 1px solid var(--line);
  border-radius: 6px;
  color: var(--faint);
  cursor: pointer;
  background: #ffffff;
}

.effect-params {
  display: grid;
  gap: 5px;
  margin-top: 7px;
  grid-template-columns: repeat(2, minmax(0, 1fr));
}

.effect-params label {
  display: flex;
  align-items: center;
  gap: 4px;
  color: var(--faint);
  font-size: 8px;
}

.effect-params label span {
  width: 52px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.effect-params :deep(.el-input-number) {
  flex: 1;
  width: 100%;
}

.effect-add {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px;
  padding: 0 12px 8px;
}

.effect-add > span {
  margin-right: auto;
  color: var(--faint);
  font-size: 9px;
}

.effect-note {
  padding: 0 14px 12px;
  color: var(--faint);
  font-size: 9px;
  line-height: 1.5;
}
</style>