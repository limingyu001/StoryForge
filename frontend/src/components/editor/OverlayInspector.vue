<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { Delete } from '@element-plus/icons-vue'

import TransformInspector from '@/components/editor/TransformInspector.vue'
import { useEditingStore } from '@/stores/editing'
import { isOverlayItem, type BlendMode } from '@/types/editing'
import { BLEND_OPTIONS } from '@/utils/blendModes'
import { formatDuration } from '@/utils/time'

const editing = useEditingStore()

const item = computed(() => editing.selectedItem)
const overlayItem = computed(() =>
  isOverlayItem(item.value) ? item.value : null,
)

const artText = computed(() => overlayItem.value?.overlay.art_text ?? null)
const template = computed(() => {
  const content = artText.value
  if (!content) return null
  return (
    editing.project?.assets.find(
      (asset) => asset.id === content.template_asset_id,
    ) ?? null
  )
})
const templateMeta = computed(() => template.value?.art_text ?? null)
const slots = computed(() => templateMeta.value?.slots ?? [])
const overlayAsset = computed(() => {
  const assetId = overlayItem.value?.overlay.asset_id
  return assetId ? editing.assetsById[assetId] ?? null : null
})

const slotDraft = reactive<Record<string, string>>({})
const durationMs = ref(3000)
const fit = ref<'contain' | 'cover' | 'original'>('contain')
const blendMode = ref<BlendMode>('normal')
const enabled = ref(true)

function reset(): void {
  const target = overlayItem.value
  if (!target) return
  durationMs.value = target.duration_ms
  fit.value = target.overlay.fit
  blendMode.value = target.blend_mode
  enabled.value = target.enabled
  for (const key of Object.keys(slotDraft)) delete slotDraft[key]
  const defaults = templateMeta.value?.slots ?? []
  const values = target.overlay.art_text?.slots ?? {}
  for (const slot of defaults) {
    slotDraft[slot.id] = values[slot.id] ?? slot.original
  }
}

watch(
  () => overlayItem.value?.id,
  () => reset(),
  { immediate: true },
)

watch(
  () => templateMeta.value,
  () => reset(),
)

let slotTimer: number | undefined

function scheduleSlotSave(): void {
  const target = overlayItem.value
  if (!target || !artText.value) return
  window.clearTimeout(slotTimer)
  slotTimer = window.setTimeout(() => {
    const content = artText.value
    if (!content) return
    const ok = editing.updateClip(target.id, {
      art_text: {
        template_asset_id: content.template_asset_id,
        slots: { ...slotDraft },
      },
    })
    void ok.then((saved) => {
      if (!saved && editing.error) ElMessage.error(editing.error)
    })
  }, 400)
}

async function changeDuration(): Promise<void> {
  const target = overlayItem.value
  if (!target) return
  const value = Math.max(200, Math.round(Number(durationMs.value) || 0))
  durationMs.value = value
  if (value === target.duration_ms) return
  const ok = await editing.updateClip(target.id, { duration_ms: value })
  if (!ok && editing.error) ElMessage.error(editing.error)
}

async function changeFit(): Promise<void> {
  const target = overlayItem.value
  if (!target) return
  const ok = await editing.updateClip(target.id, { fit: fit.value })
  if (!ok && editing.error) ElMessage.error(editing.error)
}

async function changeBlendMode(): Promise<void> {
  const target = overlayItem.value
  if (!target) return
  const ok = await editing.updateClip(target.id, {
    blend_mode: blendMode.value,
  })
  if (!ok && editing.error) ElMessage.error(editing.error)
}

async function toggleEnabled(value: string | number | boolean): Promise<void> {
  const target = overlayItem.value
  if (!target) return
  enabled.value = Boolean(value)
  const ok = await editing.updateClip(target.id, {
    enabled: enabled.value,
  })
  if (!ok && editing.error) ElMessage.error(editing.error)
}

async function removeItem(): Promise<void> {
  const ok = await editing.deleteSelected()
  if (!ok && editing.error) ElMessage.error(editing.error)
}

const fontWarnings = computed(() =>
  (templateMeta.value?.fonts ?? [])
    .filter((font) => font.missing)
    .map((font) => font.family),
)
const metaWarnings = computed(() => templateMeta.value?.warnings ?? [])
</script>

<template>
  <section class="overlay-inspector">
    <header class="panel-head">
      <div>
        <h2>叠加</h2>
        <p>{{ artText ? '艺术字模板' : '图片/视频叠加' }}</p>
      </div>
      <el-button
        v-if="overlayItem"
        size="small"
        type="danger"
        text
        :disabled="editing.saving"
        @click="removeItem"
      >
        <el-icon><Delete /></el-icon>
        删除
      </el-button>
    </header>

    <div v-if="!overlayItem" class="overlay-empty">
      选中叠加轨上的艺术字或图片后，在这里编辑内容与位置。
    </div>

    <div v-else class="overlay-body">
      <div class="overlay-meta">
        <span>{{ formatDuration(overlayItem.timeline_start_ms) }} - {{ formatDuration(overlayItem.timeline_end_ms) }}</span>
        <span>{{ formatDuration(overlayItem.duration_ms) }}</span>
      </div>

      <div class="overlay-row">
        <span>启用</span>
        <el-switch
          :model-value="enabled"
          size="small"
          :disabled="editing.saving"
          @change="toggleEnabled"
        />
      </div>

      <div v-if="artText" class="overlay-section">
        <div class="section-title">
          {{ template?.name || '艺术字模板' }}
          <span v-if="templateMeta">
            {{ templateMeta.canvas.width }} × {{ templateMeta.canvas.height }}
          </span>
        </div>
        <label
          v-for="slot in slots"
          :key="slot.id"
          class="slot-field"
        >
          <span>
            {{ slot.label }}
            <em v-if="slot.font_family">{{ slot.font_family }}</em>
          </span>
          <el-input
            v-model="slotDraft[slot.id]"
            size="small"
            maxlength="80"
            :placeholder="slot.original"
            @input="scheduleSlotSave"
          />
        </label>
        <p v-if="!slots.length" class="overlay-hint">
          这个模板没有可编辑文字。
        </p>
      </div>

      <div v-else-if="overlayAsset" class="overlay-section">
        <div class="section-title">
          {{ overlayAsset.name }}
          <span>{{ overlayAsset.width }} × {{ overlayAsset.height }}</span>
        </div>
      </div>

      <div class="overlay-row">
        <span>适配</span>
        <el-select
          v-model="fit"
          size="small"
          :disabled="editing.saving"
          @change="changeFit"
        >
          <el-option value="contain" label="完整放入" />
          <el-option value="cover" label="填满裁切" />
          <el-option value="original" label="原始大小" />
        </el-select>
      </div>

      <div class="overlay-row">
        <span>混合模式</span>
        <el-select
          v-model="blendMode"
          size="small"
          :disabled="editing.saving"
          @change="changeBlendMode"
        >
          <el-option
            v-for="option in BLEND_OPTIONS"
            :key="option.value"
            :label="option.label"
            :value="option.value"
          />
        </el-select>
      </div>

      <div class="overlay-row">
        <span>时长 ms</span>
        <el-input-number
          v-model="durationMs"
          size="small"
          :min="200"
          :max="3600000"
          :step="100"
          :controls="false"
          @change="changeDuration"
        />
      </div>

      <div v-if="fontWarnings.length" class="overlay-warn">
        字体缺失：{{ fontWarnings.join('、') }}。预览/导出可能使用回退字体。
      </div>
      <p
        v-for="warning in metaWarnings"
        :key="warning"
        class="overlay-warn"
      >
        {{ warning }}
      </p>

      <TransformInspector :item="overlayItem" :disabled="editing.saving" />

      <p class="overlay-note">
        艺术字由服务端 resvg 渲染；槽位文字变化后预览会自动刷新。
      </p>
      <p class="overlay-note">
        {{
          overlayItem.effects.length
            ? `已应用 ${overlayItem.effects.length} 个效果；到右侧「滤镜 / 效果」标签继续管理。`
            : '叠加层支持滤镜和效果：切到右侧「滤镜 / 效果」标签即可添加，只影响叠加层本身。'
        }}
      </p>
      <div v-if="editing.error" class="overlay-error">{{ editing.error }}</div>
    </div>
  </section>
</template>

<style scoped>
.overlay-inspector {
  display: flex;
  min-height: 0;
  flex-direction: column;
  gap: 7px;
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

.overlay-empty {
  padding: 28px 18px;
  color: var(--faint);
  font-size: 11px;
  text-align: center;
}

.overlay-body {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 0 16px 14px;
}

.overlay-meta {
  display: flex;
  justify-content: space-between;
  color: var(--faint);
  font-family: var(--font-mono);
  font-size: 9px;
}

.overlay-section {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 9px;
  border: 1px solid #d8e9e0;
  border-radius: 10px;
  background: #f4faf6;
}

.section-title {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  color: var(--text-soft);
  font-size: 11px;
  font-weight: 600;
}

.section-title span {
  color: var(--faint);
  font-family: var(--font-mono);
  font-size: 8px;
  font-weight: 400;
}

.slot-field {
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.slot-field > span {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 6px;
  color: var(--muted);
  font-size: 9px;
}

.slot-field em {
  overflow: hidden;
  color: var(--faint);
  font-family: var(--font-mono);
  font-size: 8px;
  font-style: normal;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.overlay-row {
  display: flex;
  align-items: center;
  gap: 8px;
  color: var(--faint);
  font-size: 9px;
}

.overlay-row > span {
  flex: 0 0 56px;
}

.overlay-row :deep(.el-select),
.overlay-row :deep(.el-input-number) {
  flex: 1;
}

.overlay-warn,
.overlay-error {
  padding: 6px 8px;
  border-radius: 7px;
  color: #8a7560;
  font-size: 9px;
  line-height: 1.5;
  background: #fdf8ee;
}

.overlay-error {
  color: #a8584d;
  background: #fdf4f2;
}

.overlay-hint,
.overlay-note {
  color: var(--faint);
  font-size: 9px;
  line-height: 1.5;
}
</style>