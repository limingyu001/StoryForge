<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { Delete } from '@element-plus/icons-vue'

import { isTextItem } from '@/types/editing'
import { useEditingStore } from '@/stores/editing'
import { useSubtitleStore } from '@/stores/subtitles'
import { formatDuration } from '@/utils/time'

const editing = useEditingStore()
const subtitles = useSubtitleStore()

const item = computed(() => editing.selectedItem)
const textItem = computed(() => (item.value && isTextItem(item.value) ? item.value : null))
const content = ref('')
const showStyleEditor = ref(false)
const styleDraft = reactive({
  font_family: 'Noto Sans SC',
  font_asset_id: null as string | null,
  font_size: 54,
  weight: 600,
  fill_color: '#FFFFFF',
  stroke_width: 4,
  stroke_color: '#000000',
  x_pct: 50,
  y_pct: 82,
  max_chars: 18,
})

let saveTimer: number | undefined

const style = computed(() => {
  const id = textItem.value?.text.style_id ?? editing.defaultTextStyle?.id
  return (
    editing.project?.text_styles.find((entry) => entry.id === id) ??
    editing.defaultTextStyle ??
    null
  )
})

const projectFonts = computed(() => editing.project?.fonts ?? [])

const fontFamilies = [
  'Noto Sans SC',
  'Microsoft YaHei',
  'PingFang SC',
  'Source Han Sans SC',
  'SimSun',
  'KaiTi',
  'Arial',
  'Georgia',
  'Impact',
]

const fontSelection = computed(() => {
  const assetId = styleDraft.font_asset_id
  if (assetId) return `project:${assetId}`
  return `system:${styleDraft.font_family}`
})

function finite(value: unknown, fallback: number): number {
  const number = Number(value)
  return Number.isFinite(number) ? number : fallback
}

function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value))
}

function safeColor(value: unknown, fallback: string): string {
  return typeof value === 'string' && /^#[0-9a-fA-F]{6}$/.test(value)
    ? value
    : fallback
}

function changeSubtitleColor(
  field: 'fill' | 'stroke',
  value: string | null,
): void {
  const color = typeof value === 'string' ? value.trim() : ''
  if (field === 'fill') {
    styleDraft.fill_color = color || '#FFFFFF'
  } else if (!color) {
    styleDraft.stroke_color = '#000000'
    styleDraft.stroke_width = 0
  } else {
    styleDraft.stroke_color = color
  }
}

function changeFont(value: string): void {
  if (value.startsWith('project:')) {
    const id = value.slice('project:'.length)
    const font = projectFonts.value.find((entry) => entry.id === id)
    if (!font) return
    styleDraft.font_asset_id = font.id
    styleDraft.font_family = font.family
  } else {
    styleDraft.font_asset_id = null
    styleDraft.font_family = value.replace(/^system:/, '')
  }
}

const itemWarnings = computed(() =>
  (editing.project?.warnings ?? []).filter(
    (warning) =>
      warning.includes('字幕') &&
      (!textItem.value || warning.includes(textItem.value.id) || !warning.includes('itm_')),
  ),
)

watch(
  () => textItem.value?.id,
  () => {
    content.value = textItem.value?.text.content ?? ''
    if (style.value) {
      styleDraft.font_family = style.value.font.family
      styleDraft.font_asset_id = style.value.font.asset_id ?? null
      styleDraft.font_size = style.value.font.size_px
      styleDraft.weight = style.value.font.weight
      styleDraft.fill_color = style.value.fill.color
      styleDraft.stroke_width = style.value.stroke.width_px
      styleDraft.stroke_color = style.value.stroke.color
      styleDraft.x_pct = style.value.position.x_pct
      styleDraft.y_pct = style.value.position.y_pct
      styleDraft.max_chars = style.value.max_chars_per_line
    }
  },
  { immediate: true },
)

function scheduleContentSave(): void {
  const target = textItem.value
  if (!target) return
  if (saveTimer !== undefined) window.clearTimeout(saveTimer)
  saveTimer = window.setTimeout(() => {
    const value = content.value.trim()
    if (!value || value === target.text.content) return
    void editing.updateClip(target.id, { content: value }).then((ok) => {
      if (!ok && editing.error) ElMessage.error(editing.error)
    })
  }, 450)
}

async function changeStyle(): Promise<void> {
  if (!style.value) return
  const ok = await subtitles.updateStyle(style.value.id, {
    font: {
      ...style.value.font,
      family: styleDraft.font_family || 'Noto Sans SC',
      asset_id: styleDraft.font_asset_id || null,
      size_px: Math.round(clamp(finite(styleDraft.font_size, 54), 8, 400)),
      weight: Math.round(clamp(finite(styleDraft.weight, 600), 100, 900)),
    },
    fill: {
      ...style.value.fill,
      color: safeColor(styleDraft.fill_color, '#FFFFFF'),
    },
    stroke: {
      ...style.value.stroke,
      width_px: Math.round(
        clamp(finite(styleDraft.stroke_width, 4), 0, 40),
      ),
      color: safeColor(styleDraft.stroke_color, '#000000'),
    },
    position: {
      ...style.value.position,
      x_pct: clamp(finite(styleDraft.x_pct, 50), 0, 100),
      y_pct: clamp(finite(styleDraft.y_pct, 82), 0, 100),
    },
    max_chars_per_line: Math.round(
      clamp(finite(styleDraft.max_chars, 18), 1, 1000),
    ),
  })
  if (ok) ElMessage.success('字幕样式已更新')
  else if (subtitles.error) ElMessage.error(subtitles.error)
}

async function removeItem(): Promise<void> {
  const ok = await editing.deleteSelected()
  if (!ok && editing.error) ElMessage.error(editing.error)
}
</script>

<template>
  <section class="subtitle-inspector">
    <header class="panel-head">
      <div>
        <h2>字幕</h2>
        <p>编辑选中字幕的内容与样式</p>
      </div>
      <el-button
        v-if="textItem"
        size="small"
        type="danger"
        text
        @click="removeItem"
      >
        <el-icon><Delete /></el-icon>
        删除
      </el-button>
    </header>

    <div v-if="!textItem" class="subtitle-empty">
      选中 S1 上的一条字幕，再修改内容和样式。
    </div>

    <template v-else>
      <div class="subtitle-meta">
        <span>{{ formatDuration(textItem.timeline_start_ms) }} - {{ formatDuration(textItem.timeline_end_ms) }}</span>
        <span>{{ textItem.text.role }}</span>
      </div>
      <el-input
        v-model="content"
        type="textarea"
        :rows="3"
        resize="none"
        maxlength="200"
        placeholder="字幕内容"
        @input="scheduleContentSave"
      />
      <div class="subtitle-row">
        <span>样式</span>
        <el-select
          v-model="textItem.text.style_id"
          size="small"
          placeholder="默认样式"
          @change="editing.updateClip(textItem.id, { style_id: $event })"
        >
          <el-option
            v-for="entry in editing.project?.text_styles ?? []"
            :key="entry.id"
            :label="entry.name"
            :value="entry.id"
          />
        </el-select>
        <el-button size="small" text @click="showStyleEditor = !showStyleEditor">
          编辑样式
        </el-button>
      </div>

      <div v-if="showStyleEditor && style" class="style-editor">
        <div class="style-row">
          <span>字体</span>
          <el-select
            :model-value="fontSelection"
            size="small"
            filterable
            @change="changeFont($event as string)"
          >
            <el-option-group label="系统字体">
              <el-option
                v-for="family in fontFamilies"
                :key="`system:${family}`"
                :label="family"
                :value="`system:${family}`"
              />
            </el-option-group>
            <el-option-group v-if="projectFonts.length" label="项目字体">
              <el-option
                v-for="font in projectFonts"
                :key="`project:${font.id}`"
                :label="`${font.name}（${font.family}）`"
                :value="`project:${font.id}`"
              />
            </el-option-group>
          </el-select>
        </div>
        <div class="style-grid">
          <label>字号<input v-model.number="styleDraft.font_size" type="number" min="8" /></label>
          <label>字重<input v-model.number="styleDraft.weight" type="number" min="100" step="100" /></label>
          <label>最大行长<input v-model.number="styleDraft.max_chars" type="number" min="1" /></label>
          <label>描边<input v-model.number="styleDraft.stroke_width" type="number" min="0" /></label>
          <label>X %<input v-model.number="styleDraft.x_pct" type="number" min="0" max="100" /></label>
          <label>Y %<input v-model.number="styleDraft.y_pct" type="number" min="0" max="100" /></label>
        </div>
        <div class="color-row">
          <el-color-picker
            v-model="styleDraft.fill_color"
            size="small"
            @change="changeSubtitleColor('fill', $event as string | null)"
          />
          <span>填充色</span>
          <el-color-picker
            v-model="styleDraft.stroke_color"
            size="small"
            @change="changeSubtitleColor('stroke', $event as string | null)"
          />
          <span>描边色</span>
        </div>
        <el-button size="small" type="primary" :loading="subtitles.busy" @click="changeStyle">
          应用样式
        </el-button>
      </div>

      <div v-if="itemWarnings.length" class="subtitle-warn">
        {{ itemWarnings.slice(0, 4).join('；') }}
      </div>
      <div v-if="editing.error" class="subtitle-error">{{ editing.error }}</div>
      <p class="subtitle-note">字幕只预览样式，不是最终渲染。</p>
    </template>
  </section>
</template>

<style scoped>
.subtitle-inspector {
  display: flex;
  min-height: 0;
  flex-direction: column;
  gap: 7px;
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

.subtitle-empty {
  padding: 28px 18px;
  color: var(--faint);
  font-size: 11px;
  text-align: center;
}

.subtitle-meta {
  display: flex;
  justify-content: space-between;
  padding: 9px 16px 0;
  color: var(--faint);
  font-family: var(--font-mono);
  font-size: 9px;
}

.subtitle-inspector > :deep(.el-textarea) {
  margin: 0 16px;
  width: auto;
}

.subtitle-inspector :deep(.el-textarea__inner) {
  font-size: 12px;
  line-height: 1.6;
}

.subtitle-row {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 0 16px;
  color: var(--faint);
  font-size: 9px;
}

.subtitle-row :deep(.el-select) {
  flex: 1;
}

.style-editor {
  margin: 4px 16px;
  padding: 9px;
  border: 1px solid var(--line);
  border-radius: 9px;
  background: #fbfcfa;
}

.style-row {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 6px;
  color: var(--faint);
  font-size: 8px;
}

.style-row :deep(.el-select) {
  flex: 1;
}

.style-grid {
  display: grid;
  gap: 5px;
  grid-template-columns: repeat(3, minmax(0, 1fr));
}

.style-grid label {
  display: flex;
  flex-direction: column;
  gap: 2px;
  color: var(--faint);
  font-size: 8px;
}

.style-grid input {
  width: 100%;
  padding: 3px 4px;
  border: 1px solid var(--line);
  border-radius: 5px;
  font-size: 10px;
}

.color-row {
  display: flex;
  align-items: center;
  gap: 5px;
  margin: 7px 0;
  color: var(--faint);
  font-size: 8px;
}

.subtitle-warn,
.subtitle-error {
  margin: 0 16px;
  padding: 6px 8px;
  border-radius: 7px;
  color: #8a7560;
  font-size: 9px;
  line-height: 1.5;
  background: #fdf8ee;
}

.subtitle-error {
  color: #a8584d;
  background: #fdf4f2;
}

.subtitle-note {
  padding: 0 16px 12px;
  color: var(--faint);
  font-size: 9px;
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

.style-editor,
.style-grid,
.color-row {
  padding: 8px;
  background: var(--bold-paper, #f3f0e4);
  border: 2px solid var(--bold-ink, #0a0a0a);
}

.style-row {
  padding: 5px 0;
  border-bottom: 1px solid #d8d5c8;
  font-size: 11px;
}

.style-row:last-child {
  border-bottom: 0;
}

.style-row > label,
.style-row > span:first-child {
  color: var(--bold-muted, #5f5f57);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 800;
  letter-spacing: 0.1em;
  text-transform: uppercase;
}

.subtitle-row {
  padding: 6px 8px;
  background: var(--bold-panel, #fffdf4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  border-bottom-width: 0;
}

.subtitle-row:last-child {
  border-bottom-width: 2px;
}

.subtitle-empty {
  color: var(--bold-muted, #5f5f57);
  background: var(--bold-paper, #f3f0e4);
  border: 2px dashed var(--bold-ink, #0a0a0a);
  font-size: 12px;
  text-align: center;
}

.subtitle-error {
  color: #fff;
  background: var(--bold-red, #ff3b30);
  border: 2px solid var(--bold-ink, #0a0a0a);
  font-size: 11px;
  font-weight: 700;
}

.subtitle-warn {
  color: var(--bold-ink, #0a0a0a);
  background: var(--bold-warn, #ffcf6b);
  border: 2px solid var(--bold-ink, #0a0a0a);
  font-size: 11px;
  font-weight: 600;
}

.subtitle-inspector :deep(.el-button) {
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

.subtitle-inspector :deep(.el-button:hover:not(.is-disabled)) {
  color: var(--bold-panel, #fffdf4);
  background: var(--bold-ink, #0a0a0a);
}

.subtitle-inspector :deep(.el-button--primary) {
  color: var(--bold-acid-ink, #080b20);
  background: var(--bold-acid, #6f8cff);
  border-color: var(--bold-ink, #0a0a0a);
}

.subtitle-inspector :deep(.el-input__wrapper),
.subtitle-inspector :deep(.el-select__wrapper),
.subtitle-inspector :deep(.el-textarea__inner),
.subtitle-inspector :deep(.el-input-number) {
  background: var(--bold-paper, #f3f0e4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  box-shadow: none;
}</style>