<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { Delete } from '@element-plus/icons-vue'

import { extractErrorMessage } from '@/api/client'
import { synthesizeTextToSpeech } from '@/api/editing'
import { getMediaContentUrl } from '@/api/projects'
import TransformInspector from '@/components/editor/TransformInspector.vue'
import { useEditingStore } from '@/stores/editing'
import { useSubtitleStore } from '@/stores/subtitles'
import type {
  KeyframeEasing,
  TTSSynthesisResult,
  TextAnimation,
  TextAnimationPreset,
  TextRole,
  TextVisualStyle,
} from '@/types/editing'
import { formatDuration } from '@/utils/time'

const editing = useEditingStore()
const subtitles = useSubtitleStore()

const item = computed(() => editing.selectedItem)
const textItem = computed(() =>
  item.value?.kind === 'text' ? item.value : null,
)

type StyleDraft = Omit<TextVisualStyle, 'animation'> & {
  animation: TextAnimation
}

function defaultAnimation(
  preset: TextAnimationPreset = 'none',
): TextAnimation {
  return {
    preset,
    in_ms: 300,
    out_ms: 300,
    distance_px: 40,
    easing: 'ease_out',
  }
}

const content = ref('')
const independent = ref(false)
const editingShared = ref(false)
const draft = reactive<StyleDraft>({
  font: { family: 'Noto Sans SC', size_px: 54, weight: 600, italic: false },
  fill: { color: '#FFFFFF', opacity: 1 },
  stroke: { color: '#000000', width_px: 4, opacity: 0.9 },
  shadow: {
    color: '#000000',
    opacity: 0,
    blur_px: 6,
    offset_x_px: 0,
    offset_y_px: 2,
  },
  background: { color: '#000000', opacity: 0, padding_px: 0 },
  position: { x_pct: 50, y_pct: 82, anchor: 'center' },
  alignment: 'center',
  line_height: 1.25,
  max_chars_per_line: 18,
  safe_area: { width_pct: 90, height_pct: 90 },
  animation: defaultAnimation(),
})

const lastAnimation = ref<TextAnimation | null>(null)

const animationPresetOptions: Array<{
  value: TextAnimationPreset
  label: string
}> = [
  { value: 'none', label: '无' },
  { value: 'fade', label: '淡入' },
  { value: 'slide_up', label: '上浮淡入' },
  { value: 'slide_down', label: '下滑淡入' },
  { value: 'pop', label: '弹出' },
]

const animationEasingOptions: Array<{
  value: KeyframeEasing
  label: string
}> = [
  { value: 'linear', label: '线性' },
  { value: 'ease_in', label: '缓入' },
  { value: 'ease_out', label: '缓出' },
  { value: 'ease_in_out', label: '缓入缓出' },
]

const animationPreset = computed<TextAnimationPreset>({
  get: () => draft.animation.preset,
  set: (value) => {
    if (value === draft.animation.preset) return
    if (value === 'none') {
      if (draft.animation.preset !== 'none') {
        lastAnimation.value = { ...draft.animation }
      }
      draft.animation = { ...draft.animation, preset: 'none' }
    } else {
      const base = lastAnimation.value ?? defaultAnimation()
      draft.animation = { ...base, preset: value }
      lastAnimation.value = { ...draft.animation }
    }
    scheduleAnimationSave()
  },
})

function updateAnimationNumber(
  field: 'in_ms' | 'out_ms' | 'distance_px',
  value: number | undefined,
): void {
  const maximum = field === 'distance_px' ? 400 : 10000
  const fallback = field === 'distance_px' ? 40 : 300
  draft.animation[field] = Math.round(
    clamp(finite(value, fallback), 0, maximum),
  )
  scheduleAnimationSave()
}

function changeAnimationEasing(value: KeyframeEasing): void {
  if (!animationEasingOptions.some((option) => option.value === value)) return
  draft.animation.easing = value
  scheduleAnimationSave()
}

const ttsVoice = ref('mimo_default')
const ttsStyle = ref('')
const ttsGenerating = ref(false)
const ttsResult = ref<TTSSynthesisResult | null>(null)
const ttsError = ref('')

const ttsVoiceOptions = [
  { value: 'mimo_default', label: '默认音色（中/英）' },
  { value: '冰糖', label: '冰糖 · 中文女声' },
  { value: '茉莉', label: '茉莉 · 中文女声' },
  { value: '苏打', label: '苏打 · 中文男声' },
  { value: '白桦', label: '白桦 · 中文男声' },
  { value: 'Mia', label: 'Mia · 英文女声' },
  { value: 'Chloe', label: 'Chloe · 英文女声' },
  { value: 'Milo', label: 'Milo · 英文男声' },
  { value: 'Dean', label: 'Dean · 英文男声' },
]

const roleOptions: Array<{ value: TextRole; label: string }> = [
  { value: 'subtitle', label: '字幕' },
  { value: 'title', label: '标题' },
  { value: 'lower_third', label: '下三分之一' },
  { value: 'caption', label: '说明文字' },
  { value: 'note', label: '备注文字' },
]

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

const projectFonts = computed(() => editing.project?.fonts ?? [])

const fontSelection = computed(() => {
  const assetId = draft.font.asset_id
  if (assetId) return `project:${assetId}`
  return `system:${draft.font.family}`
})

const missingProjectFont = computed(() => {
  const assetId = draft.font.asset_id
  if (!assetId) return false
  return !projectFonts.value.some((font) => font.id === assetId)
})

function changeFont(value: string): void {
  if (value.startsWith('project:')) {
    const id = value.slice('project:'.length)
    const font = projectFonts.value.find((entry) => entry.id === id)
    if (!font) return
    draft.font.asset_id = font.id
    draft.font.family = font.family
  } else {
    draft.font.asset_id = null
    draft.font.family = value.replace(/^system:/, '')
  }
  scheduleStyleSave()
}

const sharedStyleId = computed(() => {
  const target = textItem.value
  if (!target) return null
  return (
    target.text.style_id ??
    editing.defaultTextStyle?.id ??
    editing.project?.text_styles[0]?.id ??
    null
  )
})

const styleSource = computed<TextVisualStyle | null>(() => {
  const target = textItem.value
  if (!target) return null
  return (
    target.text.style ??
    (sharedStyleId.value
      ? editing.textStylesById[sharedStyleId.value]
      : null) ??
    editing.defaultTextStyle ??
    null
  )
})

const ttsAudioUrl = computed(() => {
  if (!ttsResult.value || !editing.projectId) return ''
  return getMediaContentUrl(editing.projectId, ttsResult.value.media_id)
})

const warnings = computed(() =>
  (editing.project?.warnings ?? []).filter(
    (warning) =>
      warning.includes('字幕') &&
      (!textItem.value || warning.includes(textItem.value.id)),
  ),
)

function copyStyle(style: TextVisualStyle): TextVisualStyle {
  return {
    font: { ...style.font },
    fill: { ...style.fill },
    stroke: { ...style.stroke },
    shadow: { ...style.shadow },
    background: { ...style.background },
    position: { ...style.position },
    alignment: style.alignment,
    line_height: style.line_height,
    max_chars_per_line: style.max_chars_per_line,
    safe_area: { ...style.safe_area },
    animation: style.animation ? { ...style.animation } : null,
  }
}

function applyStyleToDraft(style: TextVisualStyle | null): void {
  if (!style) return
  const copy = copyStyle(style)
  Object.assign(draft, {
    ...copy,
    animation: copy.animation ? { ...copy.animation } : defaultAnimation(),
  })
  lastAnimation.value = copy.animation ? { ...copy.animation } : null
}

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

function normalizedStyle(): TextVisualStyle {
  const style = copyStyle(draft)
  // Element Plus inputs can temporarily hold null / fractional / empty
  // values while the user is typing. Normalize everything to the backend's
  // strict schema before saving.
  style.font.family = String(style.font.family || 'Noto Sans SC')
  style.font.asset_id = style.font.asset_id || null
  style.font.size_px = Math.round(
    clamp(finite(style.font.size_px, 54), 8, 400),
  )
  style.font.weight = Math.round(
    clamp(finite(style.font.weight, 600), 100, 900),
  )
  style.fill.color = safeColor(style.fill.color, '#FFFFFF')
  style.fill.opacity = clamp(finite(style.fill.opacity, 1), 0, 1)
  style.stroke.color = safeColor(style.stroke.color, '#000000')
  style.stroke.width_px = Math.round(
    clamp(finite(style.stroke.width_px, 4), 0, 40),
  )
  style.stroke.opacity = clamp(finite(style.stroke.opacity, 0.9), 0, 1)
  style.shadow.color = safeColor(style.shadow.color, '#000000')
  style.shadow.opacity = clamp(finite(style.shadow.opacity, 0), 0, 1)
  style.shadow.blur_px = clamp(finite(style.shadow.blur_px, 6), 0, 64)
  style.shadow.offset_x_px = clamp(
    finite(style.shadow.offset_x_px, 0),
    -64,
    64,
  )
  style.shadow.offset_y_px = clamp(
    finite(style.shadow.offset_y_px, 2),
    -64,
    64,
  )
  style.background.color = safeColor(style.background.color, '#000000')
  style.background.opacity = clamp(
    finite(style.background.opacity, 0),
    0,
    1,
  )
  style.background.padding_px = Math.round(
    clamp(finite(style.background.padding_px, 0), 0, 80),
  )
  style.position.x_pct = clamp(finite(style.position.x_pct, 50), 0, 100)
  style.position.y_pct = clamp(finite(style.position.y_pct, 82), 0, 100)
  style.line_height = clamp(finite(style.line_height, 1.25), 0.8, 3)
  style.max_chars_per_line = Math.round(
    clamp(finite(style.max_chars_per_line, 18), 1, 1000),
  )
  style.safe_area.width_pct = clamp(
    finite(style.safe_area.width_pct, 90),
    10,
    100,
  )
  style.safe_area.height_pct = clamp(
    finite(style.safe_area.height_pct, 90),
    1,
    100,
  )
  if (!['left', 'center', 'right'].includes(style.alignment)) {
    style.alignment = 'center'
  }
  if (
    !style.animation ||
    style.animation.preset === 'none' ||
    !animationPresetOptions.some(
      (option) => option.value === style.animation?.preset,
    )
  ) {
    style.animation = null
  } else {
    style.animation = {
      preset: style.animation.preset,
      in_ms: Math.round(
        clamp(finite(style.animation.in_ms, 300), 0, 10000),
      ),
      out_ms: Math.round(
        clamp(finite(style.animation.out_ms, 300), 0, 10000),
      ),
      distance_px: Math.round(
        clamp(finite(style.animation.distance_px, 40), 0, 400),
      ),
      easing: animationEasingOptions.some(
        (option) => option.value === style.animation?.easing,
      )
        ? style.animation.easing
        : 'ease_out',
    }
  }
  return style
}

type ColorField = 'fill' | 'stroke' | 'shadow' | 'background'

function changeColor(field: ColorField, value: string | null): void {
  const color = typeof value === 'string' ? value.trim() : ''
  if (field === 'fill') {
    draft.fill.color = color || '#FFFFFF'
  } else if (field === 'stroke') {
    if (!color) {
      draft.stroke.color = '#000000'
      draft.stroke.width_px = 0
    } else {
      draft.stroke.color = color
    }
  } else if (field === 'shadow') {
    if (!color) {
      draft.shadow.color = '#000000'
      draft.shadow.opacity = 0
    } else {
      draft.shadow.color = color
    }
  } else if (!color) {
    draft.background.color = '#000000'
    draft.background.opacity = 0
  } else {
    draft.background.color = color
  }
  scheduleStyleSave()
}

function resetDraft(): void {
  const target = textItem.value
  if (!target) return
  ttsResult.value = null
  ttsError.value = ''
  content.value = target.text.content
  independent.value = Boolean(target.text.style)
  editingShared.value = false
  const style = target.text.style ?? styleSource.value
  applyStyleToDraft(style)
}

watch(
  () => textItem.value?.id,
  () => resetDraft(),
  { immediate: true },
)

let contentTimer: number | undefined
let styleTimer: number | undefined
let animationTimer: number | undefined

function scheduleContentSave(): void {
  const target = textItem.value
  if (!target) return
  window.clearTimeout(contentTimer)
  contentTimer = window.setTimeout(() => {
    const value = content.value.trim()
    if (!value || value === target.text.content) return
    void editing.updateClip(target.id, { content: value }).then((ok) => {
      if (!ok && editing.error) ElMessage.error(editing.error)
    })
  }, 450)
}

function scheduleStyleSave(): void {
  const target = textItem.value
  if (!target) return
  if (!independent.value && !editingShared.value) return
  window.clearTimeout(styleTimer)
  styleTimer = window.setTimeout(() => {
    const style = normalizedStyle()
    if (independent.value) {
      void editing
        .updateClip(target.id, { text_style: style })
        .then((ok) => {
          if (!ok && editing.error) ElMessage.error(editing.error)
        })
      return
    }
    const sharedId = sharedStyleId.value
    if (!sharedId) return
    void subtitles
      .updateStyle(sharedId, {
        font: { ...style.font },
        fill: { ...style.fill },
        stroke: { ...style.stroke },
        shadow: { ...style.shadow },
        background: { ...style.background },
        position: { ...style.position },
        alignment: style.alignment,
        line_height: style.line_height,
        max_chars_per_line: style.max_chars_per_line,
        safe_area: { ...style.safe_area },
      })
      .then((ok) => {
        if (!ok && subtitles.error) ElMessage.error(subtitles.error)
      })
  }, 400)
}

function scheduleAnimationSave(): void {
  const target = textItem.value
  if (!target) return
  window.clearTimeout(animationTimer)
  animationTimer = window.setTimeout(() => {
    const style = normalizedStyle()
    if (independent.value) {
      void editing
        .updateClip(target.id, { text_style: style })
        .then((ok) => {
          if (!ok && editing.error) ElMessage.error(editing.error)
        })
      return
    }
    const sharedId = sharedStyleId.value
    if (!sharedId) return
    void subtitles
      .updateStyle(sharedId, { animation: style.animation })
      .then((ok) => {
        if (!ok && subtitles.error) ElMessage.error(subtitles.error)
      })
  }, 350)
}

function toggleSharedEditor(): void {
  editingShared.value = !editingShared.value
  if (editingShared.value) applyStyleToDraft(styleSource.value)
}

async function toggleIndependent(value: string | number | boolean): Promise<void> {
  const target = textItem.value
  if (!target) return
  const enabled = Boolean(value)
  independent.value = enabled
  if (enabled) {
    const style = styleSource.value
    applyStyleToDraft(style)
    const ok = await editing.updateClip(target.id, {
      text_style: style ? copyStyle(style) : copyStyle(draft),
    })
    if (!ok && editing.error) ElMessage.error(editing.error)
  } else {
    const ok = await editing.updateClip(target.id, { text_style: null })
    if (!ok && editing.error) ElMessage.error(editing.error)
  }
}

async function changeRole(role: TextRole): Promise<void> {
  const target = textItem.value
  if (!target) return
  const ok = await editing.updateClip(target.id, { role })
  if (!ok && editing.error) ElMessage.error(editing.error)
}

async function generateVoice(): Promise<void> {
  const target = textItem.value
  if (!target || ttsGenerating.value) return
  const text = (content.value.trim() || target.text.content).trim()
  if (!text) {
    ElMessage.warning('先写一点要朗读的文字')
    return
  }

  ttsGenerating.value = true
  ttsError.value = ''
  try {
    if (content.value.trim() && content.value.trim() !== target.text.content) {
      const saved = await editing.updateClip(target.id, {
        content: content.value.trim(),
      })
      if (!saved) throw new Error(editing.error || '文字保存失败')
    }

    const result = await synthesizeTextToSpeech(editing.projectId, {
      text,
      voice: ttsVoice.value,
      style: ttsStyle.value.trim() || null,
    })
    ttsResult.value = result

    const reloaded = await editing.syncAssets()
    if (!reloaded) {
      throw new Error(editing.error || '配音素材同步失败，请刷新后再试')
    }
    const asset = editing.project?.assets.find(
      (item) => item.media_id === result.media_id,
    )
    if (!asset) {
      throw new Error('配音素材还没有同步到工程里，请刷新后再试')
    }
    const placed = await editing.addClip(asset.id, target.timeline_start_ms, {
      linkAudio: false,
      sourceInMs: 0,
      sourceOutMs: result.duration_ms,
      select: false,
    })
    if (!placed) throw new Error(editing.error || '配音没有放到时间线')
    ElMessage.success(
      `配音已生成，并放到 ${formatDuration(target.timeline_start_ms)} 的音轨`,
    )
  } catch (error) {
    ttsError.value = extractErrorMessage(error)
    ElMessage.error(ttsError.value)
  } finally {
    ttsGenerating.value = false
  }
}

async function removeItem(): Promise<void> {
  const ok = await editing.deleteSelected()
  if (!ok && editing.error) ElMessage.error(editing.error)
}
</script>

<template>
  <section class="text-inspector">
    <header class="panel-head">
      <div>
        <h2>文字</h2>
        <p>编辑内容、排版、配音与基础属性</p>
      </div>
      <el-button
        v-if="textItem"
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

    <div v-if="!textItem" class="text-empty">
      选中一条文字或字幕后，在这里修改内容、字体、描边、阴影与关键帧。
    </div>

    <div v-else class="text-body">
      <div class="text-meta">
        <span>{{ formatDuration(textItem.timeline_start_ms) }} - {{ formatDuration(textItem.timeline_end_ms) }}</span>
        <span>{{ formatDuration(textItem.duration_ms) }}</span>
      </div>

      <el-input
        v-model="content"
        type="textarea"
        :rows="3"
        resize="none"
        maxlength="300"
        placeholder="输入文字内容"
        @input="scheduleContentSave"
      />

      <div class="tts-panel">
        <div class="tts-head">
          <div>
            <strong>文本转语音</strong>
            <span>MiMo mimo-v2.5-tts</span>
          </div>
          <el-button
            size="small"
            type="primary"
            :loading="ttsGenerating"
            :disabled="editing.saving || !content.trim()"
            @click="generateVoice"
          >
            生成配音
          </el-button>
        </div>

        <div class="tts-row">
          <span>音色</span>
          <el-select
            v-model="ttsVoice"
            size="small"
            :disabled="ttsGenerating"
          >
            <el-option
              v-for="option in ttsVoiceOptions"
              :key="option.value"
              :label="option.label"
              :value="option.value"
            />
          </el-select>
        </div>

        <el-input
          v-model="ttsStyle"
          size="small"
          maxlength="200"
          :disabled="ttsGenerating"
          placeholder="语气/风格，可选。例如：轻快、语速稍快"
        />

        <p class="tts-hint">
          生成后会把配音作为音频素材放到这条文字的起点；朗读内容就是上面的文字。
        </p>

        <div v-if="ttsResult" class="tts-result">
          <div class="tts-result-meta">
            <span :title="ttsResult.file_name">{{ ttsResult.file_name }}</span>
            <span>{{ formatDuration(ttsResult.duration_ms) }}</span>
          </div>
          <audio
            class="tts-audio"
            :src="ttsAudioUrl"
            controls
            preload="none"
          ></audio>
        </div>

        <p v-if="ttsError" class="tts-error">{{ ttsError }}</p>
      </div>

      <div class="text-row">
        <span>角色</span>
        <el-select
          :model-value="textItem.text.role"
          size="small"
          @change="changeRole($event as TextRole)"
        >
          <el-option
            v-for="option in roleOptions"
            :key="option.value"
            :label="option.label"
            :value="option.value"
          />
        </el-select>
      </div>

      <div class="text-row">
        <span>独立样式</span>
        <el-switch
          :model-value="independent"
          size="small"
          :disabled="editing.saving"
          @change="toggleIndependent"
        />
        <span class="row-note">
          {{ independent ? '仅本条文字' : '跟随共享样式' }}
        </span>
      </div>

      <div v-if="!independent" class="text-row">
        <span>共享样式</span>
        <el-select
          :model-value="textItem.text.style_id ?? ''"
          size="small"
          placeholder="默认样式"
          @change="editing.updateClip(textItem.id, { style_id: $event || null })"
        >
          <el-option
            v-for="style in editing.project?.text_styles ?? []"
            :key="style.id"
            :label="style.name"
            :value="style.id"
          />
        </el-select>
        <el-button size="small" text :disabled="subtitles.busy" @click="toggleSharedEditor">
          {{ editingShared ? '收起共享样式' : '编辑共享样式' }}
        </el-button>
      </div>

      <div v-if="independent || editingShared" class="style-editor">
        <p v-if="editingShared" class="shared-hint">
          正在修改共享样式，所有引用它的字幕会一起变化。
        </p>
        <div class="style-grid">
          <label>
            字体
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
          </label>
          <label>
            字号
            <el-input-number
              v-model="draft.font.size_px"
              size="small"
              :min="8"
              :max="400"
              :controls="false"
              @change="scheduleStyleSave"
            />
          </label>
          <label>
            字重
            <el-select v-model="draft.font.weight" size="small" @change="scheduleStyleSave">
              <el-option :value="300" label="细" />
              <el-option :value="400" label="常规" />
              <el-option :value="600" label="半粗" />
              <el-option :value="700" label="粗" />
              <el-option :value="900" label="特粗" />
            </el-select>
          </label>
          <label>
            斜体
            <el-switch v-model="draft.font.italic" size="small" @change="scheduleStyleSave" />
          </label>
          <label>
            行高
            <el-input-number
              v-model="draft.line_height"
              size="small"
              :min="0.8"
              :max="3"
              :step="0.05"
              :controls="false"
              @change="scheduleStyleSave"
            />
          </label>
          <label>
            对齐
            <el-select v-model="draft.alignment" size="small" @change="scheduleStyleSave">
              <el-option value="left" label="左对齐" />
              <el-option value="center" label="居中" />
              <el-option value="right" label="右对齐" />
            </el-select>
          </label>
        </div>

        <p v-if="missingProjectFont" class="font-warning">
          当前引用的项目字体已不存在，预览/导出会回退到系统字体。
        </p>
        <p v-else-if="projectFonts.length" class="font-hint">
          项目字体来自在线素材库；单字重字体的粗细/斜体可能由系统合成。更多字体请到左侧「在线素材库 → 字体」导入。
        </p>

        <div class="style-subhead">填充与描边</div>
        <div class="color-grid">
          <label>
            文字色
            <el-color-picker
              v-model="draft.fill.color"
              size="small"
              @change="changeColor('fill', $event as string | null)"
            />
          </label>
          <label>
            不透明度
            <el-input-number
              v-model="draft.fill.opacity"
              size="small"
              :min="0"
              :max="1"
              :step="0.05"
              :controls="false"
              @change="scheduleStyleSave"
            />
          </label>
          <label>
            描边色
            <el-color-picker
              v-model="draft.stroke.color"
              size="small"
              @change="changeColor('stroke', $event as string | null)"
            />
          </label>
          <label>
            描边宽
            <el-input-number
              v-model="draft.stroke.width_px"
              size="small"
              :min="0"
              :max="40"
              :controls="false"
              @change="scheduleStyleSave"
            />
          </label>
        </div>

        <div class="style-subhead">阴影</div>
        <div class="color-grid">
          <label>
            阴影色
            <el-color-picker
              v-model="draft.shadow.color"
              size="small"
              @change="changeColor('shadow', $event as string | null)"
            />
          </label>
          <label>
            不透明度
            <el-input-number
              v-model="draft.shadow.opacity"
              size="small"
              :min="0"
              :max="1"
              :step="0.05"
              :controls="false"
              @change="scheduleStyleSave"
            />
          </label>
          <label>
            模糊
            <el-input-number
              v-model="draft.shadow.blur_px"
              size="small"
              :min="0"
              :max="64"
              :controls="false"
              @change="scheduleStyleSave"
            />
          </label>
          <label>
            水平偏移
            <el-input-number
              v-model="draft.shadow.offset_x_px"
              size="small"
              :min="-64"
              :max="64"
              :controls="false"
              @change="scheduleStyleSave"
            />
          </label>
          <label>
            垂直偏移
            <el-input-number
              v-model="draft.shadow.offset_y_px"
              size="small"
              :min="-64"
              :max="64"
              :controls="false"
              @change="scheduleStyleSave"
            />
          </label>
        </div>

        <div class="style-subhead">背景与布局</div>
        <div class="color-grid">
          <label>
            背景色
            <el-color-picker
              v-model="draft.background.color"
              size="small"
              @change="changeColor('background', $event as string | null)"
            />
          </label>
          <label>
            背景不透明度
            <el-input-number
              v-model="draft.background.opacity"
              size="small"
              :min="0"
              :max="1"
              :step="0.05"
              :controls="false"
              @change="scheduleStyleSave"
            />
          </label>
          <label>
            内边距
            <el-input-number
              v-model="draft.background.padding_px"
              size="small"
              :min="0"
              :max="80"
              :controls="false"
              @change="scheduleStyleSave"
            />
          </label>
          <label>
            水平定位 %
            <el-input-number
              v-model="draft.position.x_pct"
              size="small"
              :min="0"
              :max="100"
              :controls="false"
              @change="scheduleStyleSave"
            />
          </label>
          <label>
            垂直定位 %
            <el-input-number
              v-model="draft.position.y_pct"
              size="small"
              :min="0"
              :max="100"
              :controls="false"
              @change="scheduleStyleSave"
            />
          </label>
          <label>
            安全宽度 %
            <el-input-number
              v-model="draft.safe_area.width_pct"
              size="small"
              :min="10"
              :max="100"
              :controls="false"
              @change="scheduleStyleSave"
            />
          </label>
        </div>
      </div>

      <div class="animation-panel">
        <div class="animation-head">
          <strong>动画</strong>
          <span class="row-note">
            {{ independent ? '仅本条文字' : '共享样式：所有引用字幕一起变化' }}
          </span>
        </div>
        <div class="animation-grid">
          <label>
            预设
            <el-select v-model="animationPreset" size="small">
              <el-option
                v-for="option in animationPresetOptions"
                :key="option.value"
                :label="option.label"
                :value="option.value"
              />
            </el-select>
          </label>
          <template v-if="draft.animation.preset !== 'none'">
            <label>
              入场 ms
              <el-input-number
                :model-value="draft.animation.in_ms"
                size="small"
                :min="0"
                :max="10000"
                :step="50"
                :controls="false"
                @change="(value: number | undefined) => updateAnimationNumber('in_ms', value)"
              />
            </label>
            <label>
              出场 ms
              <el-input-number
                :model-value="draft.animation.out_ms"
                size="small"
                :min="0"
                :max="10000"
                :step="50"
                :controls="false"
                @change="(value: number | undefined) => updateAnimationNumber('out_ms', value)"
              />
            </label>
            <label>
              位移 px
              <el-input-number
                :model-value="draft.animation.distance_px"
                size="small"
                :min="0"
                :max="400"
                :step="5"
                :controls="false"
                @change="(value: number | undefined) => updateAnimationNumber('distance_px', value)"
              />
            </label>
            <label>
              缓动
              <el-select
                :model-value="draft.animation.easing"
                size="small"
                @change="(value: KeyframeEasing) => changeAnimationEasing(value)"
              >
                <el-option
                  v-for="option in animationEasingOptions"
                  :key="option.value"
                  :label="option.label"
                  :value="option.value"
                />
              </el-select>
            </label>
          </template>
        </div>
        <p class="animation-hint">
          入场/出场从文字片段的首尾计算，并与关键帧位置、缩放、透明度叠加。
        </p>
      </div>

      <TransformInspector :item="textItem" :disabled="editing.saving" />

      <div v-if="warnings.length" class="text-warn">
        {{ warnings.slice(0, 4).join('；') }}
      </div>
      <div v-if="editing.error" class="text-error">{{ editing.error }}</div>
      <p class="text-note">
        自定义文字默认使用独立样式；关闭后会跟随共享样式。基础属性中的位置是相对排版锚点的偏移。
      </p>
    </div>
  </section>
</template>

<style scoped>
.text-inspector {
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

.text-empty {
  padding: 28px 18px;
  color: var(--faint);
  font-size: 11px;
  text-align: center;
}

.text-body {
  display: flex;
  flex-direction: column;
  gap: 7px;
  padding: 0 16px 14px;
}

.text-meta {
  display: flex;
  justify-content: space-between;
  color: var(--faint);
  font-family: var(--font-mono);
  font-size: 9px;
}

.tts-panel {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 10px;
  border: 1px solid #d8e9e0;
  border-radius: 10px;
  background: #f4faf6;
}

.tts-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
}

.tts-head strong {
  display: block;
  color: var(--text-soft);
  font-size: 11px;
}

.tts-head span {
  color: var(--faint);
  font-family: var(--font-mono);
  font-size: 8px;
}

.tts-row {
  display: flex;
  align-items: center;
  gap: 6px;
  color: var(--faint);
  font-size: 9px;
}

.tts-row > span {
  flex: 0 0 28px;
}

.tts-row :deep(.el-select) {
  flex: 1;
}

.tts-hint {
  color: var(--faint);
  font-size: 9px;
  line-height: 1.5;
}

.tts-result {
  padding: 7px 8px;
  border: 1px solid var(--line);
  border-radius: 8px;
  background: #ffffff;
}

.tts-result-meta {
  display: flex;
  justify-content: space-between;
  gap: 8px;
  color: var(--muted);
  font-size: 9px;
}

.tts-result-meta span:first-child {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.tts-result-meta span:last-child {
  flex: 0 0 auto;
  font-family: var(--font-mono);
}

.tts-audio {
  width: 100%;
  height: 30px;
  margin-top: 5px;
}

.tts-error {
  padding: 6px 8px;
  border-radius: 7px;
  color: #a8584d;
  font-size: 9px;
  line-height: 1.5;
  background: #fdf4f2;
}

.text-row {
  display: flex;
  align-items: center;
  gap: 6px;
  color: var(--faint);
  font-size: 9px;
}

.text-row > span:first-child {
  flex: 0 0 56px;
}

.text-row :deep(.el-select) {
  flex: 1;
}

.row-note {
  color: var(--faint);
  font-size: 9px;
}

.style-editor {
  padding: 9px;
  border: 1px solid var(--line);
  border-radius: 9px;
  background: #fbfcfa;
}

.shared-hint {
  margin-bottom: 6px;
  color: var(--ember);
  font-size: 9px;
  line-height: 1.5;
}

.style-grid {
  display: grid;
  gap: 5px;
  grid-template-columns: repeat(3, minmax(0, 1fr));
}

.style-grid label,
.color-grid label {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 2px;
  color: var(--faint);
  font-size: 8px;
}

.style-grid :deep(.el-select),
.style-grid :deep(.el-input-number) {
  width: 100%;
}

.font-warning {
  margin-top: 6px;
  padding: 5px 7px;
  border-radius: 6px;
  color: #a8584d;
  font-size: 8px;
  line-height: 1.5;
  background: #fdf4f2;
}

.font-hint {
  margin-top: 5px;
  color: var(--faint);
  font-size: 8px;
  line-height: 1.5;
}

.style-subhead {
  margin: 9px 0 5px;
  color: var(--muted);
  font-size: 9px;
  font-weight: 600;
}

.color-grid {
  display: grid;
  gap: 5px;
  grid-template-columns: repeat(3, minmax(0, 1fr));
}

.color-grid :deep(.el-input-number) {
  width: 100%;
}

.animation-panel {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 9px;
  border: 1px solid var(--line);
  border-radius: 9px;
  background: #fbfcfa;
}

.animation-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
}

.animation-head strong {
  color: var(--text-soft);
  font-size: 10px;
}

.animation-grid {
  display: grid;
  gap: 5px;
  grid-template-columns: repeat(3, minmax(0, 1fr));
}

.animation-grid label {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 2px;
  color: var(--faint);
  font-size: 8px;
}

.animation-grid :deep(.el-select),
.animation-grid :deep(.el-input-number) {
  width: 100%;
}

.animation-hint {
  color: var(--faint);
  font-size: 8px;
  line-height: 1.5;
}

.text-warn,
.text-error {
  padding: 6px 8px;
  border-radius: 7px;
  color: #8a7560;
  font-size: 9px;
  line-height: 1.5;
  background: #fdf8ee;
}

.text-error {
  color: #a8584d;
  background: #fdf4f2;
}

.text-note {
  color: var(--faint);
  font-size: 9px;
  line-height: 1.5;
}
/* ===== Gether Bold UI 皮肤层（追加，靠后覆盖） ===== */
.text-inspector {
  --line: var(--bold-ink, #0a0a0a);
  --line-strong: var(--bold-ink, #0a0a0a);
  --panel: var(--bold-panel, #fffdf4);
  --surface-soft: var(--bold-paper, #f3f0e4);
  --text: var(--bold-ink, #0a0a0a);
  --text-soft: #2a2a26;
  --muted: var(--bold-muted, #5f5f57);
  --faint: #8a877b;
  --ember: var(--bold-ink, #0a0a0a);
  --ember-soft: var(--bold-paper, #f3f0e4);
  --font-display: var(--bold-display, "Unbounded", sans-serif);
  --font-mono: var(--bold-mono, "Courier New", monospace);
}

.panel-head {
  padding-bottom: 8px;
  border-bottom: 2px solid var(--bold-ink, #0a0a0a);
}

.panel-head h2,
.panel-head h3 {
  margin: 0;
  color: var(--bold-ink, #0a0a0a);
  font-family: var(--bold-display, sans-serif);
  font-size: 14px;
  font-weight: 900;
  letter-spacing: -0.02em;
}

.panel-head p {
  margin: 3px 0 0;
  color: var(--bold-muted, #5f5f57);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 700;
  letter-spacing: 0.12em;
  text-transform: uppercase;
}

/* 分组小标题 */
.style-subhead,
.animation-head,
.tts-head,
.text-meta {
  color: var(--bold-muted, #5f5f57);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 800;
  letter-spacing: 0.14em;
  text-transform: uppercase;
}

.text-warn,
.font-warning,
.tts-error,
.text-error {
  padding: 7px 9px;
  color: var(--bold-ink, #0a0a0a);
  background: var(--bold-warn, #ffcf6b);
  border: 2px solid var(--bold-ink, #0a0a0a);
  font-size: 11px;
  font-weight: 700;
  line-height: 1.6;
}

.text-error,
.tts-error {
  color: #fff;
  background: var(--bold-red, #ff3b30);
}

/* 表单行 */
.text-row {
  gap: 6px;
  padding: 6px 0;
  border-bottom: 1px solid #d8d5c8;
}

.text-row:last-child {
  border-bottom: 0;
}

.text-row > label,
.text-row > span:first-child {
  color: var(--bold-muted, #5f5f57);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 800;
  letter-spacing: 0.1em;
  text-transform: uppercase;
}

.style-editor,
.text-body,
.tts-panel,
.animation-panel,
.font-hint,
.shared-hint,
.row-note,
.text-note,
.tts-hint,
.animation-hint {
  color: var(--bold-muted, #5f5f57);
  font-size: 11px;
  line-height: 1.7;
}

.style-editor,
.tts-panel,
.animation-panel {
  padding: 10px;
  background: var(--bold-paper, #f3f0e4);
  border: 2px solid var(--bold-ink, #0a0a0a);
}

/* 颜色 / 动画格子 */
.color-grid,
.style-grid,
.animation-grid {
  gap: 6px;
}

.color-grid :deep(button),
.animation-grid :deep(button),
.style-grid :deep(button) {
  border: 2px solid var(--bold-ink, #0a0a0a);
  background: var(--bold-panel, #fffdf4);
}

.color-grid :deep(button.is-active),
.animation-grid :deep(button.is-active),
.style-grid :deep(button.is-active) {
  color: var(--bold-acid-ink, #080b20);
  background: var(--bold-acid, #6f8cff);
  box-shadow: inset 0 0 0 2px var(--bold-panel, #fffdf4);
}

/* TTS 结果 */
.tts-result,
.tts-audio {
  background: var(--bold-panel, #fffdf4);
  border: 2px solid var(--bold-ink, #0a0a0a);
}

.tts-result-meta {
  color: var(--bold-muted, #5f5f57);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 700;
  letter-spacing: 0.08em;
  text-transform: uppercase;
}

.text-empty {
  padding: 18px 12px;
  color: var(--bold-muted, #5f5f57);
  background: var(--bold-paper, #f3f0e4);
  border: 2px dashed var(--bold-ink, #0a0a0a);
  font-size: 12px;
  text-align: center;
}

/* Element Plus 控件 */
.text-inspector :deep(.el-button) {
  min-height: 28px;
  padding: 0 10px;
  color: var(--bold-ink, #0a0a0a);
  background: var(--bold-panel, #fffdf4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  font-family: var(--bold-body, sans-serif);
  font-size: 11px;
  font-weight: 800;
  box-shadow: none;
}

.text-inspector :deep(.el-button:hover:not(.is-disabled)) {
  color: var(--bold-panel, #fffdf4);
  background: var(--bold-ink, #0a0a0a);
}

.text-inspector :deep(.el-button--primary) {
  color: var(--bold-acid-ink, #080b20);
  background: var(--bold-acid, #6f8cff);
  border-color: var(--bold-ink, #0a0a0a);
}

.text-inspector :deep(.el-input__wrapper),
.text-inspector :deep(.el-select__wrapper),
.text-inspector :deep(.el-textarea__inner) {
  background: var(--bold-paper, #f3f0e4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  box-shadow: none;
}

.text-inspector :deep(.el-input-number) {
  border: 2px solid var(--bold-ink, #0a0a0a);
}

.text-inspector :deep(.el-slider__runway) {
  background: var(--bold-paper, #f3f0e4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  height: 8px;
}

.text-inspector :deep(.el-slider__bar) {
  background: var(--bold-acid, #6f8cff);
}

.text-inspector :deep(.el-slider__button) {
  width: 14px;
  height: 14px;
  border: 2px solid var(--bold-ink, #0a0a0a);
  background: var(--bold-panel, #fffdf4);
}

.text-inspector :deep(.el-switch__core) {
  border: 2px solid var(--bold-ink, #0a0a0a);
}

.text-inspector :deep(.el-color-picker__trigger) {
  border: 2px solid var(--bold-ink, #0a0a0a);
}</style>