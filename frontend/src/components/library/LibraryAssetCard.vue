<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { Download, VideoPlay } from '@element-plus/icons-vue'

import {
  getLibraryAssetContentUrl,
} from '@/api/assetLibrary'
import type { LibraryAssetCard } from '@/types/assetLibrary'
import {
  EFFECT_LIBRARY_TYPES,
  importButtonLabel,
  importDisabledReason,
  isAudioLibraryItem,
  isEffectLibraryItem,
  isVideoLibraryItem,
  libraryTypeLabel,
  structuredFactEntries,
} from '@/utils/assetLibraryPage'
import { formatBytes } from '@/utils/format'
import { libraryFontFamily } from '@/utils/fonts'
import { formatDuration } from '@/utils/time'

const props = defineProps<{
  item: LibraryAssetCard
  importing?: boolean
  projectId?: string | null
}>()

const emit = defineEmits<{
  import: [item: LibraryAssetCard]
}>()

const audioOpen = ref(false)

watch(
  () => props.item.id,
  () => {
    audioOpen.value = false
  },
)

const contentUrl = computed(() => getLibraryAssetContentUrl(props.item.id))
const typeLabel = computed(() => libraryTypeLabel(props.item.type))
const audioItem = computed(() => isAudioLibraryItem(props.item))
const effectItem = computed(() => isEffectLibraryItem(props.item))
const videoItem = computed(() => isVideoLibraryItem(props.item))
const fontPreviewFamily = computed(() =>
  props.item.type === 'fonts' ? libraryFontFamily(props.item) : '',
)
const facts = computed(() => structuredFactEntries(props.item.structured))
const visibleTags = computed(() => (props.item.tags ?? []).slice(0, 8))
const extraTagCount = computed(() => Math.max(0, (props.item.tags?.length ?? 0) - 8))
const alreadyImported = computed(
  () =>
    Boolean(props.item.imported) ||
    (Boolean(props.item.installed) && EFFECT_LIBRARY_TYPES.has(props.item.type)),
)
const importedBadge = computed(() => {
  if (props.item.installed && EFFECT_LIBRARY_TYPES.has(props.item.type)) return '已安装'
  if (props.item.imported) return '已导入'
  return ''
})
const disabledReason = computed(() =>
  importDisabledReason(props.item, props.projectId),
)
const buttonLabel = computed(() => importButtonLabel(props.item))
const buttonDisabled = computed(
  () =>
    alreadyImported.value ||
    Boolean(props.importing) ||
    Boolean(disabledReason.value),
)

function playPreview(event: MouseEvent): void {
  const target = event.currentTarget as HTMLVideoElement | null
  void target?.play().catch(() => {})
}

function pausePreview(event: MouseEvent): void {
  const target = event.currentTarget as HTMLVideoElement | null
  target?.pause()
}

function triggerImport(): void {
  if (buttonDisabled.value) return
  emit('import', props.item)
}

const metaBits = computed(() => {
  const bits: string[] = []
  if (props.item.manifest_id) bits.push(props.item.manifest_id)
  if (props.item.duration_ms != null) bits.push(formatDuration(props.item.duration_ms))
  if (props.item.format) bits.push(props.item.format.toUpperCase())
  if (props.item.size != null && props.item.size > 0) bits.push(formatBytes(props.item.size))
  return bits
})
</script>

<template>
  <article class="asset-note" :class="{ 'is-imported': alreadyImported }">
    <div class="asset-note__media">
      <div v-if="effectItem" class="effect-preview">
        <span class="effect-mark">FX</span>
        <span class="effect-label">{{ item.manifest_id || item.name }}</span>
      </div>
      <video
        v-else-if="videoItem"
        class="media-fill"
        :src="contentUrl"
        muted
        loop
        playsinline
        preload="metadata"
        @mouseenter="playPreview"
        @mouseleave="pausePreview"
      ></video>
      <template v-else-if="audioItem">
        <audio
          v-if="audioOpen"
          class="audio-player"
          :src="contentUrl"
          preload="none"
          autoplay
          controls
          @ended="audioOpen = false"
        ></audio>
        <button
          v-else
          type="button"
          class="audio-trigger"
          :aria-label="`试听 ${item.name}`"
          @click="audioOpen = true"
        >
          <el-icon><VideoPlay /></el-icon>
          <span>试听</span>
        </button>
      </template>
      <div v-else-if="item.type === 'fonts'" class="font-preview">
        <span class="font-sample" :style="{ fontFamily: fontPreviewFamily }">
          Aa 字体
        </span>
        <span class="font-family">{{ item.family || item.name }}</span>
      </div>
      <img
        v-else
        class="media-fill"
        :src="contentUrl"
        :alt="item.name"
        loading="lazy"
      />
      <span class="type-badge">{{ typeLabel }}</span>
      <span v-if="importedBadge" class="imported-badge">{{ importedBadge }}</span>
    </div>

    <div class="asset-note__body">
      <header class="asset-note__head">
        <strong :title="item.name">{{ item.name }}</strong>
        <span class="type-inline">{{ typeLabel }}</span>
      </header>
      <p v-if="item.description" class="asset-desc" :title="item.description">
        {{ item.description }}
      </p>
      <p v-if="item.recall_reason" class="recall-reason">
        召回：{{ item.recall_reason }}
      </p>

      <div v-if="facts.length" class="fact-list">
        <span v-for="fact in facts" :key="fact.key" class="fact-chip">
          <i>{{ fact.label }}</i>{{ fact.value }}
        </span>
      </div>

      <p v-if="item.license || item.attribution" class="license-line">
        <span v-if="item.license">授权：{{ item.license }}</span>
        <span v-if="item.attribution"> · 署名：{{ item.attribution }}</span>
      </p>

      <div v-if="visibleTags.length" class="tag-list">
        <span v-for="tag in visibleTags" :key="tag">{{ tag }}</span>
        <span v-if="extraTagCount > 0" class="tag-more">+{{ extraTagCount }}</span>
      </div>
    </div>

    <footer class="asset-note__foot">
      <div class="meta-line">
        <span v-for="bit in metaBits" :key="bit">{{ bit }}</span>
      </div>
      <el-button
        size="small"
        type="primary"
        plain
        :loading="importing"
        :disabled="buttonDisabled"
        @click="triggerImport"
      >
        <el-icon v-if="!alreadyImported"><Download /></el-icon>
        {{ buttonLabel }}
      </el-button>
      <p
        v-if="disabledReason && !alreadyImported"
        class="import-hint"
      >
        {{ disabledReason }}
      </p>
    </footer>
  </article>
</template>

<style scoped>
.asset-note {
  position: relative;
  display: flex;
  min-width: 0;
  flex-direction: column;
  border: 1px solid rgba(35, 28, 22, 0.2);
  border-radius: 4px;
  background: var(--paper-50);
  box-shadow: var(--note-shadow-rest);
  transition:
    transform var(--dur-fast) var(--ease-paper),
    box-shadow var(--dur-fast) var(--ease-paper),
    border-color var(--dur-fast) var(--ease-paper);
}

.asset-note::before {
  position: absolute;
  top: -7px;
  left: 50%;
  z-index: 2;
  width: 64px;
  height: 15px;
  background:
    linear-gradient(180deg, rgba(255, 255, 255, 0.28), transparent),
    rgba(235, 203, 112, 0.72);
  box-shadow: 0 1px 2px rgba(35, 28, 22, 0.16);
  content: "";
  transform: translateX(-50%) rotate(-1.4deg);
  pointer-events: none;
}

.asset-note:hover {
  border-color: rgba(182, 58, 46, 0.45);
  box-shadow: var(--note-shadow-hover);
  transform: translateY(-2px) rotate(-0.25deg);
}

.asset-note:active {
  box-shadow: var(--note-shadow-rest);
  transform: translateY(0) scale(0.985);
  transition:
    transform 90ms var(--ease-paper),
    box-shadow 90ms var(--ease-paper);
}

.asset-note.is-imported {
  border-color: rgba(77, 122, 102, 0.55);
}

.asset-note__media {
  position: relative;
  display: grid;
  width: 100%;
  aspect-ratio: 4 / 3;
  place-items: center;
  overflow: hidden;
  background: #1d2522;
  border-bottom: 1px solid rgba(35, 28, 22, 0.16);
}

.media-fill {
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.effect-preview {
  display: flex;
  max-width: 88%;
  align-items: center;
  gap: 8px;
  color: #d8e8df;
  font-family: var(--font-mono);
  font-size: 11px;
}

.effect-mark {
  display: grid;
  width: 36px;
  height: 36px;
  flex: 0 0 auto;
  place-items: center;
  border: 1px solid rgba(255, 255, 255, 0.28);
  border-radius: 8px;
  color: #f0b68d;
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.08em;
}

.effect-label {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.audio-player {
  width: 92%;
  height: 34px;
}

.audio-trigger {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 7px 14px;
  border: 1px solid rgba(255, 255, 255, 0.28);
  border-radius: 999px;
  color: #fff;
  font-size: 12px;
  background: rgba(255, 255, 255, 0.09);
  cursor: pointer;
}

.audio-trigger:hover {
  border-color: #f0b68d;
  color: #f0b68d;
}

.font-preview {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 6px;
  color: #e8f0eb;
}

.font-sample {
  font-size: 24px;
  letter-spacing: 0.06em;
}

.font-family {
  max-width: 88%;
  overflow: hidden;
  color: rgba(232, 240, 235, 0.65);
  font-family: var(--font-mono);
  font-size: 10px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.type-badge,
.imported-badge {
  position: absolute;
  top: 7px;
  padding: 2px 7px;
  border-radius: 4px;
  color: #fff;
  font-size: 10px;
  line-height: 1.4;
  background: rgba(29, 37, 34, 0.78);
}

.type-badge {
  left: 7px;
}

.imported-badge {
  right: 7px;
  background: rgba(63, 122, 98, 0.94);
}

.asset-note__body {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 7px;
  padding: 11px 12px 9px;
}

.asset-note__head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
}

.asset-note__head strong {
  min-width: 0;
  overflow: hidden;
  color: var(--ink-900);
  font-family: var(--font-display);
  font-size: 15px;
  line-height: 1.25;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.type-inline {
  flex: 0 0 auto;
  color: var(--ink-500);
  font-size: 10px;
  font-weight: 600;
}

.asset-desc {
  display: -webkit-box;
  margin: 0;
  overflow: hidden;
  color: var(--ink-700);
  font-size: 12px;
  line-height: 1.55;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 3;
}

.recall-reason {
  margin: 0;
  color: var(--thread-600);
  font-size: 10px;
  line-height: 1.45;
}

.fact-list {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.fact-chip {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  max-width: 100%;
  padding: 2px 6px;
  border: 1px solid rgba(35, 28, 22, 0.14);
  border-radius: 3px;
  color: var(--ink-700);
  font-size: 10px;
  background: var(--paper-100);
}

.fact-chip i {
  color: var(--ink-500);
  font-style: normal;
}

.license-line {
  margin: 0;
  color: var(--ink-500);
  font-size: 10px;
  line-height: 1.45;
}

.tag-list {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.tag-list span {
  padding: 1px 6px;
  border-radius: 999px;
  color: var(--ink-700);
  font-size: 10px;
  background: rgba(182, 58, 46, 0.08);
}

.tag-list .tag-more {
  color: var(--ink-500);
  background: transparent;
}

.asset-note__foot {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin-top: auto;
  padding: 8px 12px 11px;
  border-top: 1px dashed rgba(35, 28, 22, 0.18);
}

.meta-line {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 8px;
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 10px;
}

.asset-note__foot :deep(.el-button) {
  align-self: flex-start;
}

.import-hint {
  margin: 0;
  color: #8a5a35;
  font-size: 10px;
  line-height: 1.4;
}
</style>
