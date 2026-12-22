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
    if (entry.kind === 'filter') return false
    if (!target.value) return false
    if (entry.targets.includes(target.value)) return true
    return (
      (target.value === 'video' || target.value === 'audio') &&
      entry.targets.includes('clip')
    )
  }),
)

const coreEffects = computed(() => {
  const current = item.value
  if (!current) return []
  return current.effects.filter((effect) => {
    const entry = entryFor(effect.type)
    return entry ? entry.kind !== 'filter' : true
  })
})

const catalogByType = computed(
  () =>
    new Map(
      editing.effectCatalog.map((entry) => [entry.type, entry] as const),
    ),
)

function entryFor(effectType: string): EffectCatalogEntry | undefined {
  return catalogByType.value.get(effectType)
}

function paramLabel(effectType: string, name: string): string {
  return (
    entryFor(effectType)?.params.find((param) => param.name === name)?.label ??
    name
  )
}

function paramRange(
  effectType: string,
  name: string,
): { min?: number; max?: number } {
  const definition = entryFor(effectType)?.params.find(
    (param) => param.name === name,
  )
  return { min: definition?.min, max: definition?.max }
}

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
        <p>滤镜按列表顺序叠加；透明度/音量与素材库滤镜进入预览和导出</p>
      </div>
      <el-button size="small" text @click="editing.refreshLibraries">
        刷新素材库
      </el-button>
    </header>

    <div v-if="!item" class="effect-empty">
      先选中一个片段，再添加效果。
    </div>

    <template v-else>
      <div class="effect-item-name">
        {{ item.kind === 'text' ? item.text.content : editing.selectedAsset?.name || item.id }}
      </div>

      <div v-if="!coreEffects.length" class="effect-empty">
        这个片段还没有核心效果。滤镜请用「滤镜」面板。
      </div>

      <div class="effect-list">
        <article v-for="effect in coreEffects" :key="effect.id" class="effect-card">
          <div class="effect-head">
            <strong>{{ entryFor(effect.type)?.label ?? effect.type }}</strong>
            <el-tag
              v-if="entryFor(effect.type)?.source === 'library'"
              size="small"
              type="success"
              effect="plain"
            >
              素材库
            </el-tag>
            <el-switch
              size="small"
              :model-value="effect.enabled"
              @update:model-value="toggleEffect(effect)"
            />
            <button type="button" class="effect-remove" @click="removeEffect(effect)">
              <el-icon><Delete /></el-icon>
            </button>
          </div>
          <p
            v-if="entryFor(effect.type)?.description"
            class="effect-description"
            :title="entryFor(effect.type)?.description"
          >
            {{ entryFor(effect.type)?.description }}
          </p>
          <div class="effect-params">
            <label v-for="(param, name) in effect.params" :key="name">
              <span :title="paramLabel(effect.type, String(name))">
                {{ paramLabel(effect.type, String(name)) }}
              </span>
              <el-input-number
                size="small"
                :model-value="Number(param.value ?? 0)"
                :min="paramRange(effect.type, String(name)).min"
                :max="paramRange(effect.type, String(name)).max"
                :step="0.05"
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
      <p
        class="effect-note"
        title="这里只放不透明度/音量等核心效果；调色、模糊、锐化与 LUT 请用「滤镜」面板。"
      >
        这里只放不透明度/音量等核心效果；调色、模糊、锐化与 LUT 请用「滤镜」面板。
      </p>
      <p v-if="editing.effectCatalogErrors.length" class="library-error">
        素材库滤镜 manifest 有 {{ editing.effectCatalogErrors.length }} 个错误：
        {{ editing.effectCatalogErrors.slice(0, 2).join('；') }}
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

.effect-description {
  margin-top: 4px;
  color: var(--faint);
  font-size: 8px;
  line-height: 1.5;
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

.library-error {
  margin: 0 14px 12px;
  padding: 6px 8px;
  border: 1px solid #e8c9c3;
  border-radius: 6px;
  color: #a04c42;
  font-size: 8px;
  line-height: 1.5;
  background: #fdf4f2;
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

.effect-card {
  padding: 8px;
  background: var(--bold-panel, #fffdf4);
  border: 2px solid var(--bold-ink, #0a0a0a);
}

.effect-head,
.effect-item-name {
  color: var(--bold-ink, #0a0a0a);
  font-family: var(--bold-display, sans-serif);
  font-size: 12px;
  font-weight: 900;
}

.effect-description,
.effect-note {
  color: var(--bold-muted, #5f5f57);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  letter-spacing: 0.06em;
}

.effect-add {
  color: var(--bold-acid-ink, #080b20);
  background: var(--bold-acid, #6f8cff);
  border: 2px solid var(--bold-ink, #0a0a0a);
  font-family: var(--bold-body, sans-serif);
  font-size: 11px;
  font-weight: 800;
  cursor: pointer;
}

.effect-remove {
  color: var(--bold-red, #ff3b30);
  background: transparent;
  border: 2px solid currentColor;
  cursor: pointer;
}

.effect-remove:hover {
  color: #fff;
  background: var(--bold-red, #ff3b30);
}

.effect-params {
  padding: 8px;
  background: var(--bold-paper, #f3f0e4);
  border: 2px solid var(--bold-ink, #0a0a0a);
}

.effect-empty {
  color: var(--bold-muted, #5f5f57);
  background: var(--bold-paper, #f3f0e4);
  border: 2px dashed var(--bold-ink, #0a0a0a);
  font-size: 12px;
  text-align: center;
}

.library-error {
  color: #fff;
  background: var(--bold-red, #ff3b30);
  border: 2px solid var(--bold-ink, #0a0a0a);
  font-size: 11px;
  font-weight: 700;
}

.effect-inspector :deep(.el-button) {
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

.effect-inspector :deep(.el-button:hover:not(.is-disabled)) {
  color: var(--bold-panel, #fffdf4);
  background: var(--bold-ink, #0a0a0a);
}

.effect-inspector :deep(.el-button--primary) {
  color: var(--bold-acid-ink, #080b20);
  background: var(--bold-acid, #6f8cff);
  border-color: var(--bold-ink, #0a0a0a);
}

.effect-inspector :deep(.el-input__wrapper),
.effect-inspector :deep(.el-select__wrapper),
.effect-inspector :deep(.el-textarea__inner),
.effect-inspector :deep(.el-input-number) {
  background: var(--bold-paper, #f3f0e4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  box-shadow: none;
}
/* —— 紧凑重排：对象名一行、空态收成内联提示、参数块贴紧卡片 —— */
.effect-item-name {
  padding: 1px 0 4px;
  color: var(--ink-700);
  font-family: var(--font-mono);
  font-size: 10px;
  font-weight: 600;
  border-bottom: 1px dashed var(--ed-line);
}

.effect-empty {
  padding: 6px 8px;
  color: var(--ink-500);
  background: var(--ed-surface-2);
  border: 1px dashed var(--ed-line-strong);
  border-radius: 4px;
  font-size: 10px;
  line-height: 1.4;
  text-align: left;
}

.effect-description {
  display: -webkit-box;
  overflow: hidden;
  margin-top: 2px;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 1;
}

.effect-head strong {
  font-size: 11px;
}

.effect-card {
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.effect-params {
  margin-top: 0;
  padding: 4px 5px;
  gap: 3px 5px;
  background: var(--ed-surface-2);
  border: 1px solid var(--ed-line);
  border-radius: 4px;
}

.effect-params label {
  gap: 3px;
}

.effect-params :deep(.el-input-number) {
  flex: 1 1 0;
  width: auto;
  min-width: 0;
}

.effect-add {
  padding: 2px 0 0;
  color: var(--ink-700);
  background: transparent;
  border: 0;
  font-size: 10px;
  font-weight: 600;
  cursor: default;
}

.effect-add > span {
  color: var(--ink-500);
  font-size: 9px;
  font-weight: 700;
}

.effect-note {
  display: -webkit-box;
  overflow: hidden;
  padding: 0;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 1;
}

.library-error {
  margin: 0;
  padding: 4px 6px;
  font-size: 9px;
  font-weight: 600;
}
</style>