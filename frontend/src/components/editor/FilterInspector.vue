<script setup lang="ts">
import { computed, reactive } from 'vue'
import { ElMessage } from 'element-plus'
import { Delete, Plus } from '@element-plus/icons-vue'

import { useEditingStore } from '@/stores/editing'
import {
  isClipItem,
  isOverlayItem,
  type EditingClipItem,
  type EditingEffect,
  type EditingOverlayItem,
  type EffectCatalogEntry,
  type EffectParamDefinition,
} from '@/types/editing'

const editing = useEditingStore()

const item = computed(() => editing.selectedItem)
const trackType = computed(() => editing.selectedTrack?.type ?? null)
const videoClip = computed<EditingClipItem | EditingOverlayItem | null>(() => {
  const current = item.value
  if (!current) return null
  if (isClipItem(current) && trackType.value === 'video') return current
  if (isOverlayItem(current)) return current
  return null
})

const filters = computed(() =>
  editing.effectCatalog.filter(
    (entry) => entry.kind === 'filter' && entry.targets.includes('video'),
  ),
)

const catalogByType = computed(
  () => new Map(filters.value.map((entry) => [entry.type, entry])),
)

const applied = computed(() => {
  const clip = videoClip.value
  if (!clip) return [] as Array<{ effect: EditingEffect; entry: EffectCatalogEntry }>
  return clip.effects
    .map((effect) => {
      const entry = catalogByType.value.get(effect.type)
      return entry ? { effect, entry } : null
    })
    .filter(
      (entry): entry is { effect: EditingEffect; entry: EffectCatalogEntry } =>
        Boolean(entry),
    )
})

const drafts = reactive<Record<string, number>>({})

function draftKey(effectId: string, name: string): string {
  return `${effectId}:${name}`
}

function draftValue(effect: EditingEffect, name: string): number {
  const key = draftKey(effect.id, name)
  if (drafts[key] !== undefined) return drafts[key]
  const value = effect.params[name]?.value
  return typeof value === 'number' ? value : 0
}

function setDraft(effect: EditingEffect, name: string, value: number): void {
  drafts[draftKey(effect.id, name)] = Number(value)
}

function definition(
  entry: EffectCatalogEntry,
  name: string,
): EffectParamDefinition | undefined {
  return entry.params.find((param) => param.name === name)
}

async function addFilter(entry: EffectCatalogEntry): Promise<void> {
  const clip = videoClip.value
  if (!clip) return
  const params = Object.fromEntries(
    entry.params.map((param) => [
      param.name,
      { mode: 'static' as const, value: param.default },
    ]),
  )
  const ok = await editing.addEffect(clip.id, entry.type, params)
  if (!ok && editing.error) ElMessage.error(editing.error)
}

async function toggle(effect: EditingEffect): Promise<void> {
  const clip = videoClip.value
  if (!clip) return
  const ok = await editing.updateEffect(clip.id, effect, {
    enabled: !effect.enabled,
  })
  if (!ok && editing.error) ElMessage.error(editing.error)
}

async function commitParam(
  effect: EditingEffect,
  name: string,
  value: number | number[] | undefined,
): Promise<void> {
  const clip = videoClip.value
  if (!clip) return
  const next = typeof value === 'number' ? value : draftValue(effect, name)
  setDraft(effect, name, next)
  const ok = await editing.updateEffect(clip.id, effect, {
    params: {
      ...effect.params,
      [name]: { mode: 'static', value: next },
    },
  })
  if (!ok) {
    if (editing.error) ElMessage.error(editing.error)
    delete drafts[draftKey(effect.id, name)]
  }
}

async function remove(effect: EditingEffect): Promise<void> {
  const clip = videoClip.value
  if (!clip) return
  const ok = await editing.removeEffect(clip.id, effect.id)
  if (!ok && editing.error) ElMessage.error(editing.error)
}

async function clearFilters(): Promise<void> {
  const clip = videoClip.value
  if (!clip) return
  for (const entry of [...applied.value]) {
    const ok = await editing.removeEffect(clip.id, entry.effect.id)
    if (!ok) break
  }
}

function swatchFor(entry: EffectCatalogEntry): string {
  const known: Record<string, string> = {
    warm_film: 'linear-gradient(135deg, #f4c47c, #8d4a2f)',
    warm_lut: 'linear-gradient(135deg, #f7c36f, #9b4b2d)',
    cool_tone: 'linear-gradient(135deg, #8fc7e8, #334e7a)',
    mono: 'linear-gradient(135deg, #f5f5f5, #6d6d6d)',
    vivid: 'linear-gradient(135deg, #ff8a65, #4f9cff)',
    soft_blur: 'linear-gradient(135deg, #d9e6ea, #9fb6bf)',
    sharpen: 'linear-gradient(135deg, #eeeeee, #5a5a5a)',
    color_correct: 'linear-gradient(135deg, #ffd7a8, #678dc9)',
  }
  if (known[entry.type]) return known[entry.type]
  let hash = 0
  for (const char of entry.type) hash = (hash * 31 + char.charCodeAt(0)) % 360
  return `linear-gradient(135deg, hsl(${hash} 60% 72%), hsl(${(hash + 50) % 360} 45% 42%))`
}

function paramPercent(
  entry: EffectCatalogEntry,
  effect: EditingEffect,
  name: string,
): number {
  const spec = definition(entry, name)
  if (!spec || typeof spec.min !== 'number' || typeof spec.max !== 'number') {
    return 0
  }
  const span = spec.max - spec.min
  if (span <= 0) return 0
  return Math.min(
    100,
    Math.max(0, ((draftValue(effect, name) - spec.min) / span) * 100),
  )
}
</script>

<template>
  <section class="filter-inspector">
    <div v-if="!videoClip" class="filter-empty">
      <span class="empty-mark">镜</span>
      <strong>先选中一个视频片段</strong>
      <p>滤镜只作用于视频片段，音频和文字请用各自的面板。</p>
    </div>

    <template v-else>
      <div class="filter-section">
        <div class="section-head">
          <span>当前滤镜<em v-if="applied.length">{{ applied.length }}</em></span>
          <button
            v-if="applied.length"
            type="button"
            class="text-button"
            :disabled="editing.saving"
            @click="clearFilters"
          >
            清空
          </button>
        </div>

        <div v-if="!applied.length" class="filter-empty filter-empty--inline">
          这个片段还没有滤镜。下面选一个试试。
        </div>

        <article
          v-for="{ effect, entry } in applied"
          :key="effect.id"
          class="applied-filter"
          :class="{ 'applied-filter--off': !effect.enabled }"
        >
          <div class="applied-head">
            <span class="filter-swatch" :style="{ background: swatchFor(entry) }"></span>
            <div class="applied-title">
              <strong>{{ entry.label }}</strong>
              <span>
                {{ entry.source === 'library' ? '素材库' : '内置' }}
                <template v-if="entry.category"> · {{ entry.category }}</template>
              </span>
            </div>
            <el-switch
              size="small"
              :model-value="effect.enabled"
              @update:model-value="toggle(effect)"
            />
            <button type="button" class="remove-button" @click="remove(effect)">
              <el-icon><Delete /></el-icon>
            </button>
          </div>
          <p v-if="entry.description" class="applied-desc" :title="entry.description">{{ entry.description }}</p>
          <div class="param-list">
            <label v-for="(_param, name) in effect.params" :key="name" class="param-row">
              <span
                class="param-name"
                :title="definition(entry, String(name))?.label ?? String(name)"
              >
                {{ definition(entry, String(name))?.label ?? name }}
              </span>
              <el-slider
                :model-value="paramPercent(entry, effect, String(name))"
                :min="0"
                :max="100"
                :step="1"
                :show-tooltip="false"
                :disabled="!effect.enabled || editing.saving"
                @input="
                  setDraft(
                    effect,
                    String(name),
                    (definition(entry, String(name))?.min ?? 0) +
                      (((definition(entry, String(name))?.max ?? 1) -
                        (definition(entry, String(name))?.min ?? 0)) *
                        Number($event)) /
                        100,
                  )
                "
                @change="
                  commitParam(
                    effect,
                    String(name),
                    (definition(entry, String(name))?.min ?? 0) +
                      (((definition(entry, String(name))?.max ?? 1) -
                        (definition(entry, String(name))?.min ?? 0)) *
                        Number($event)) /
                        100,
                  )
                "
              />
              <em>{{ draftValue(effect, String(name)).toFixed(2) }}</em>
            </label>
          </div>
        </article>
      </div>

      <div class="filter-section">
        <div class="section-head">
          <span>可用滤镜<em v-if="filters.length">{{ filters.length }}</em></span>
          <button
            type="button"
            class="text-button"
            title="刷新在线素材库目录"
            @click="editing.refreshLibraries"
          >
            刷新素材库
          </button>
        </div>
        <div class="filter-gallery">
          <button
            v-for="entry in filters"
            :key="entry.type"
            type="button"
            class="filter-card"
            :disabled="editing.saving"
            @click="addFilter(entry)"
          >
            <span class="filter-swatch" :style="{ background: swatchFor(entry) }"></span>
            <span class="filter-card-text">
              <strong>{{ entry.label }}</strong>
              <em>{{ entry.category || (entry.source === 'library' ? '素材库' : '内置') }}</em>
            </span>
            <el-icon class="add-icon"><Plus /></el-icon>
          </button>
        </div>
        <p v-if="!filters.length" class="filter-empty filter-empty--inline">
          素材库没有可用滤镜。
        </p>
      </div>

      <p v-if="editing.effectCatalogErrors.length" class="library-error">
        素材库滤镜 manifest 有 {{ editing.effectCatalogErrors.length }} 个错误：
        {{ editing.effectCatalogErrors.slice(0, 2).join('；') }}
      </p>
    </template>
  </section>
</template>

<style scoped>
.filter-inspector {
  display: flex;
  min-height: 0;
  flex-direction: column;
  overflow: auto;
  padding: 14px 14px 18px;
  border: 1px solid var(--line);
  border-radius: 16px;
  background: #ffffff;
}

.filter-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
  padding-bottom: 11px;
  border-bottom: 1px solid var(--line);
}

.filter-head h2 {
  font-family: var(--font-display);
  font-size: 16px;
  font-weight: 700;
}

.filter-head p {
  margin-top: 3px;
  color: var(--faint);
  font-size: 9px;
  line-height: 1.5;
}

.filter-empty {
  display: flex;
  align-items: center;
  flex-direction: column;
  gap: 5px;
  padding: 42px 16px;
  color: var(--faint);
  text-align: center;
}

.empty-mark {
  display: grid;
  width: 44px;
  height: 44px;
  margin-bottom: 4px;
  place-items: center;
  border-radius: 14px;
  color: var(--ember);
  font-size: 16px;
  background: var(--ember-soft);
}

.filter-empty strong {
  color: var(--text-soft);
  font-size: 12px;
}

.filter-empty p {
  max-width: 220px;
  font-size: 9px;
  line-height: 1.6;
}

.filter-empty--inline {
  padding: 4px 2px;
  align-items: flex-start;
  font-size: 9px;
  text-align: left;
}

.filter-section {
  padding-top: 11px;
}

.section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 4px;
  color: var(--text-soft);
  font-size: 10px;
  font-weight: 600;
}

.section-head em {
  margin-left: 4px;
  color: var(--faint);
  font-family: var(--font-mono);
  font-size: 8px;
  font-style: normal;
  font-weight: 600;
}

.text-button {
  padding: 0;
  border: 0;
  color: var(--faint);
  font-size: 9px;
  background: transparent;
  cursor: pointer;
}

.text-button:hover {
  color: var(--ember);
}

.applied-filter {
  margin-bottom: 4px;
  padding: 6px 7px;
  border: 1px solid var(--line);
  border-radius: 10px;
  background: #fbfcfa;
}

.applied-filter--off {
  opacity: 0.55;
}

.applied-head {
  display: flex;
  align-items: center;
  gap: 5px;
}

.filter-swatch {
  flex: 0 0 auto;
  width: 20px;
  height: 20px;
  border: 1px solid rgba(38, 50, 45, 0.12);
  border-radius: 6px;
}

.applied-title {
  display: flex;
  min-width: 0;
  flex: 1;
  flex-direction: column;
}

.applied-title strong {
  overflow: hidden;
  color: var(--text-soft);
  font-size: 11px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.applied-title span {
  color: var(--faint);
  font-size: 8px;
}

.remove-button {
  display: grid;
  width: 20px;
  height: 20px;
  padding: 0;
  place-items: center;
  border: 1px solid var(--line);
  border-radius: 6px;
  color: var(--faint);
  background: #ffffff;
  cursor: pointer;
}

.applied-desc {
  display: -webkit-box;
  overflow: hidden;
  margin-top: 2px;
  color: var(--faint);
  font-size: 8px;
  line-height: 1.45;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 1;
}

/* 参数行：标签 | 滑块 | 数值 三列并排一行，比上下两行省一半高度。 */
.param-list {
  display: flex;
  flex-direction: column;
  gap: 0;
  margin-top: 3px;
}

.param-row {
  display: grid;
  min-height: 22px;
  align-items: center;
  gap: 6px;
  color: var(--faint);
  font-size: 9px;
  grid-template-columns: 60px minmax(0, 1fr) 34px;
}

.param-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.param-row em {
  color: var(--text-soft);
  font-family: var(--font-mono);
  font-size: 9px;
  font-style: normal;
  font-variant-numeric: tabular-nums;
  text-align: right;
}

.param-row :deep(.el-slider) {
  height: 18px;
}

.param-row :deep(.el-slider__button) {
  width: 10px;
  height: 10px;
}

.param-row :deep(.el-slider__runway) {
  height: 4px;
}

.filter-gallery {
  display: grid;
  gap: 5px;
  grid-template-columns: repeat(auto-fill, minmax(118px, 1fr));
}

.filter-card {
  display: flex;
  align-items: center;
  gap: 5px;
  min-width: 0;
  padding: 4px 5px;
  border: 1px solid var(--line);
  border-radius: 6px;
  text-align: left;
  background: #ffffff;
  cursor: pointer;
}

.filter-card:hover {
  border-color: var(--ember);
  background: #fbfdfb;
}

.filter-card-text {
  display: flex;
  min-width: 0;
  flex: 1;
  flex-direction: column;
}

.filter-card-text strong {
  overflow: hidden;
  color: var(--text-soft);
  font-size: 10px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.filter-card-text em {
  overflow: hidden;
  color: var(--faint);
  font-size: 8px;
  font-style: normal;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.add-icon {
  flex: 0 0 auto;
  color: var(--faint);
  font-size: 11px;
}

.library-error {
  margin-top: 10px;
  padding: 6px 8px;
  border: 1px solid #e8c9c3;
  border-radius: 6px;
  color: #a04c42;
  font-size: 8px;
  line-height: 1.5;
  background: #fdf4f2;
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

.filter-card {
  background: var(--bold-panel, #fffdf4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  transition:
    transform 0.16s var(--bold-ease, ease),
    box-shadow 0.16s var(--bold-ease, ease),
    background-color 0.16s var(--bold-ease, ease);
}

.filter-card:hover {
  box-shadow: 4px 4px 0 var(--bold-ink, #0a0a0a);
  transform: translate(-2px, -2px);
}

.filter-section {
  border-top: 1px solid #d8d5c8;
}

.filter-swatch {
  border: 2px solid var(--bold-ink, #0a0a0a);
}

.applied-filter {
  background: var(--bold-panel, #fffdf4);
  border: 2px solid var(--bold-ink, #0a0a0a);
}

.applied-filter--off {
  border-style: dashed;
  opacity: 0.7;
}

.applied-desc {
  color: var(--bold-muted, #5f5f57);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  letter-spacing: 0.06em;
}

.remove-button {
  color: var(--bold-red, #ff3b30);
  background: transparent;
  border: 2px solid currentColor;
  cursor: pointer;
}

.remove-button:hover {
  color: #fff;
  background: var(--bold-red, #ff3b30);
}

.text-button {
  color: var(--bold-ink, #0a0a0a);
  background: none;
  border: 0;
  border-bottom: 2px solid var(--bold-acid, #6f8cff);
  font-family: var(--bold-body, sans-serif);
  font-size: 11px;
  font-weight: 800;
  cursor: pointer;
}

.add-icon {
  color: var(--bold-acid-ink, #080b20);
  background: var(--bold-acid, #6f8cff);
  border: 2px solid var(--bold-ink, #0a0a0a);
}

.library-error {
  color: #fff;
  background: var(--bold-red, #ff3b30);
  border: 2px solid var(--bold-ink, #0a0a0a);
  font-size: 11px;
  font-weight: 700;
}

.filter-empty {
  color: var(--bold-muted, #5f5f57);
  background: var(--bold-paper, #f3f0e4);
  border: 2px dashed var(--bold-ink, #0a0a0a);
  font-size: 12px;
  text-align: center;
}

.filter-inspector :deep(.el-button) {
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

.filter-inspector :deep(.el-button:hover:not(.is-disabled)) {
  color: var(--bold-panel, #fffdf4);
  background: var(--bold-ink, #0a0a0a);
}

.filter-inspector :deep(.el-button--primary) {
  color: var(--bold-acid-ink, #080b20);
  background: var(--bold-acid, #6f8cff);
  border-color: var(--bold-ink, #0a0a0a);
}

.filter-inspector :deep(.el-input__wrapper),
.filter-inspector :deep(.el-select__wrapper),
.filter-inspector :deep(.el-textarea__inner),
.filter-inspector :deep(.el-input-number) {
  background: var(--bold-paper, #f3f0e4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  box-shadow: none;
}</style>