<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { Download, Refresh, VideoPlay } from '@element-plus/icons-vue'

import { extractErrorMessage } from '@/api/client'
import {
  getAssetLibraryInstalls,
  getLibraryAssetContentUrl,
  listAssetTypes,
  refreshAssetLibrary,
  searchLibraryAssets,
} from '@/api/assetLibrary'
import { useEditingStore } from '@/stores/editing'
import type {
  LibraryAssetCard,
  LibraryTypeInfo,
} from '@/types/assetLibrary'
import { formatBytes } from '@/utils/format'
import { libraryFontFamily } from '@/utils/fonts'
import { formatDuration } from '@/utils/time'

const editing = useEditingStore()

const types = ref<LibraryTypeInfo[]>([])
const activeType = ref('')
const query = ref('')
const items = ref<LibraryAssetCard[]>([])
const total = ref(0)
const page = ref(1)
const pageSize = 12
const loading = ref(false)
const refreshing = ref(false)
const importingId = ref('')
const error = ref('')
const stale = ref(false)
const cachedAt = ref('')
const previewingId = ref('')
const installedIds = ref<Set<string>>(new Set())

const pageCount = computed(() =>
  Math.max(1, Math.ceil(total.value / pageSize)),
)

const visibleTypes = computed(() =>
  types.value.filter((type) => type.asset_count > 0),
)

const importableTypes = new Set([
  'bgm',
  'sfx',
  'fonts',
  'art_text',
  'overlays',
  'motion_graphics',
  'filters',
  'transitions',
])

const VIDEO_FORMATS = new Set(['mp4', 'mov', 'webm', 'm4v'])

function isVideoOverlay(item: LibraryAssetCard): boolean {
  return (
    (item.type === 'overlays' || item.type === 'motion_graphics') &&
    VIDEO_FORMATS.has((item.format ?? '').toLowerCase())
  )
}

function playPreview(event: MouseEvent): void {
  const target = event.currentTarget as HTMLVideoElement | null
  void target?.play().catch(() => {})
}

function pausePreview(event: MouseEvent): void {
  const target = event.currentTarget as HTMLVideoElement | null
  target?.pause()
}

const FALLBACK_LABELS: Record<string, string> = {
  bgm: '背景音乐',
  sfx: '音效',
  fonts: '字体',
  art_text: '艺术字',
  filters: '滤镜',
  overlays: '叠加',
  transitions: '转场',
  motion_graphics: '动态图形',
}

function typeLabel(type: string): string {
  return (
    types.value.find((entry) => entry.type === type)?.display_name ??
    FALLBACK_LABELS[type] ??
    type
  )
}

function canImport(item: LibraryAssetCard): boolean {
  return importableTypes.has(item.type)
}

function previewUrl(item: LibraryAssetCard): string {
  // Build from the configured API base instead of trusting the backend's
  // relative path, so deployments with an absolute API origin still work.
  return getLibraryAssetContentUrl(item.id)
}

function isImported(item: LibraryAssetCard): boolean {
  return (editing.project?.assets ?? []).some(
    (asset) => asset.library?.asset_id === item.id,
  )
}

function isFontImported(item: LibraryAssetCard): boolean {
  return (editing.project?.fonts ?? []).some(
    (font) => font.library?.asset_id === item.id,
  )
}

function isEffectImported(item: LibraryAssetCard): boolean {
  return installedIds.value.has(item.id)
}

function togglePreview(item: LibraryAssetCard): void {
  if (previewingId.value === item.id) {
    previewingId.value = ''
    return
  }
  previewingId.value = item.id
}

function durationLabel(item: LibraryAssetCard): string {
  if (item.duration_ms != null) return formatDuration(item.duration_ms)
  if (item.type === 'fonts') return item.family ?? '字体'
  return item.format?.toUpperCase() ?? ''
}

function sizeLabel(item: LibraryAssetCard): string {
  return item.size == null ? '' : formatBytes(item.size)
}

async function loadTypes(): Promise<void> {
  try {
    const result = await listAssetTypes()
    types.value = result.items
    stale.value = result.stale
    cachedAt.value = result.cached_at
  } catch (raw) {
    // Type failure should not block search; fall back to an empty chip row.
    types.value = []
  }
}

async function loadItems(): Promise<void> {
  loading.value = true
  error.value = ''
  try {
    const result = await searchLibraryAssets({
      type: activeType.value || undefined,
      q: query.value.trim() || undefined,
      page: page.value,
      page_size: pageSize,
    })
    items.value = result.items
    total.value = result.total
    stale.value = result.stale
    cachedAt.value = result.cached_at
  } catch (raw) {
    error.value = extractErrorMessage(raw)
    items.value = []
    total.value = 0
  } finally {
    loading.value = false
  }
}

async function loadInstalls(): Promise<void> {
  try {
    const installs = await getAssetLibraryInstalls()
    const ids = new Set<string>()
    for (const record of Object.values(installs.filters ?? {})) {
      if (record.library_asset_id) ids.add(record.library_asset_id)
    }
    for (const record of Object.values(installs.transitions ?? {})) {
      if (record.library_asset_id) ids.add(record.library_asset_id)
    }
    installedIds.value = ids
  } catch {
    installedIds.value = new Set()
  }
}

async function refreshCatalog(): Promise<void> {
  if (refreshing.value) return
  refreshing.value = true
  try {
    const result = await refreshAssetLibrary()
    cachedAt.value = result.cached_at
    stale.value = result.stale
    await loadTypes()
    await loadInstalls()
    await loadItems()
    ElMessage.success(`素材库已刷新，共 ${result.asset_count} 个素材`)
  } catch (raw) {
    ElMessage.error(extractErrorMessage(raw))
  } finally {
    refreshing.value = false
  }
}

async function importAsset(item: LibraryAssetCard): Promise<void> {
  if (importingId.value || !canImport(item)) return
  importingId.value = item.id
  try {
    const result = await editing.importLibraryAsset(item.id)
    if (!result) {
      ElMessage.error(editing.error || '导入失败')
      return
    }
    if (result.already_imported) {
      ElMessage.info(`「${item.name}」已经在项目里了`)
    } else if (result.kind === 'font') {
      ElMessage.success('字体已导入，可在文字面板中选择')
    } else if (result.kind === 'effect') {
      await loadInstalls()
      ElMessage.success('效果已安装到素材库')
    } else {
      ElMessage.success(`「${item.name}」已导入，可在项目素材中找到`)
    }
  } finally {
    importingId.value = ''
  }
}

function setType(type: string): void {
  if (activeType.value === type) return
  activeType.value = type
  page.value = 1
  previewingId.value = ''
  void loadItems()
}

function goPage(next: number): void {
  const target = Math.min(pageCount.value, Math.max(1, next))
  if (target === page.value) return
  page.value = target
  void loadItems()
}

let searchTimer: number | undefined
watch(query, () => {
  window.clearTimeout(searchTimer)
  searchTimer = window.setTimeout(() => {
    page.value = 1
    void loadItems()
  }, 300)
})

onMounted(() => {
  void loadTypes()
  void loadInstalls()
  void loadItems()
})

onBeforeUnmount(() => {
  window.clearTimeout(searchTimer)
})
</script>

<template>
  <section class="library-panel">
    <div class="library-toolbar">
      <div class="library-search">
        <input
          v-model="query"
          type="search"
          placeholder="搜索名称、标签、描述…"
          aria-label="搜索在线素材库"
        />
      </div>
      <el-button
        size="small"
        :loading="refreshing"
        title="刷新在线素材库目录"
        @click="refreshCatalog"
      >
        <el-icon><Refresh /></el-icon>
        刷新
      </el-button>
    </div>

    <div v-if="stale" class="library-stale">
      在线素材库暂不可用，正在显示本地缓存的目录。
    </div>

    <div class="library-types">
      <button
        type="button"
        class="type-chip"
        :class="{ active: activeType === '' }"
        @click="setType('')"
      >
        全部
      </button>
      <button
        v-for="type in visibleTypes"
        :key="type.type"
        type="button"
        class="type-chip"
        :class="{ active: activeType === type.type }"
        @click="setType(type.type)"
      >
        {{ type.display_name }}
        <span>{{ type.asset_count }}</span>
      </button>
    </div>

    <div v-if="loading" class="library-loading">
      <span v-for="index in 6" :key="index" class="library-skeleton"></span>
    </div>

    <div v-else-if="error" class="library-error">
      <p>{{ error }}</p>
      <el-button size="small" @click="loadItems">重试</el-button>
    </div>

    <div v-else-if="!items.length" class="library-empty">
      <span class="empty-mark">库</span>
      <h3>没有匹配的素材</h3>
      <p>换个关键词，或点击右上角刷新素材库目录。</p>
    </div>

    <div v-else class="library-grid">
      <article
        v-for="item in items"
        :key="item.id"
        class="library-card"
      >
        <div class="card-media">
          <div
            v-if="item.type === 'filters' || item.type === 'transitions'"
            class="effect-preview"
          >
            <span class="effect-mark">FX</span>
            <span>{{ item.manifest_id || typeLabel(item.type) }}</span>
          </div>
          <video
            v-else-if="isVideoOverlay(item)"
            class="card-video"
            :src="previewUrl(item)"
            muted
            loop
            playsinline
            preload="metadata"
            @mouseenter="playPreview"
            @mouseleave="pausePreview"
          ></video>
          <img
            v-else-if="item.type !== 'bgm' && item.type !== 'sfx' && item.type !== 'fonts'"
            :src="previewUrl(item)"
            alt=""
            loading="lazy"
          />
          <audio
            v-else-if="
              previewingId === item.id &&
              (item.type === 'bgm' || item.type === 'sfx')
            "
            class="card-audio"
            :src="previewUrl(item)"
            autoplay
            controls
            @ended="previewingId = ''"
          ></audio>
          <button
            v-else-if="item.type === 'bgm' || item.type === 'sfx'"
            type="button"
            class="audio-preview"
            :class="{ playing: previewingId === item.id }"
            :aria-label="`试听 ${item.name}`"
            @click="togglePreview(item)"
          >
            <el-icon><VideoPlay /></el-icon>
            <span>试听</span>
          </button>
          <div v-else class="font-preview">
            <span
              class="font-sample"
              :style="{ fontFamily: libraryFontFamily(item) }"
            >
              Aa 字体
            </span>
          </div>
          <span class="type-badge">{{ typeLabel(item.type) }}</span>
          <span
            v-if="isImported(item) || isFontImported(item) || isEffectImported(item)"
            class="imported-badge"
          >
            已导入
          </span>
        </div>

        <div class="card-body">
          <strong :title="item.name">{{ item.name }}</strong>
          <p v-if="item.description" :title="item.description">
            {{ item.description }}
          </p>
          <div class="card-meta">
            <span v-if="item.manifest_id">{{ item.manifest_id }}</span>
            <span v-else>{{ durationLabel(item) }}</span>
            <span v-if="sizeLabel(item)">{{ sizeLabel(item) }}</span>
          </div>
          <p v-if="item.license || item.attribution" class="card-license">
            <span v-if="item.license">授权：{{ item.license }}</span>
            <span v-if="item.attribution"> · {{ item.attribution }}</span>
          </p>
          <div v-if="item.tags.length" class="card-tags">
            <span v-for="tag in item.tags.slice(0, 3)" :key="tag">{{ tag }}</span>
          </div>
        </div>

        <div class="card-foot">
          <el-button
            v-if="canImport(item)"
            size="small"
            type="primary"
            plain
            :loading="importingId === item.id"
            :disabled="
              isImported(item) ||
              isFontImported(item) ||
              isEffectImported(item)
            "
            @click="importAsset(item)"
          >
            <el-icon><Download /></el-icon>
            {{
              isImported(item) || isFontImported(item) || isEffectImported(item)
                ? '已导入'
                : item.type === 'fonts'
                  ? '导入字体'
                  : item.type === 'art_text'
                    ? '导入艺术字模板'
                    : item.type === 'overlays'
                      ? '导入叠加素材'
                      : item.type === 'motion_graphics'
                        ? '导入动态图形'
                        : item.type === 'filters' || item.type === 'transitions'
                          ? '安装到素材库'
                          : '导入到项目'
            }}
          </el-button>
          <el-tooltip
            v-else
            content="该类型将在后续阶段开放导入"
            placement="top"
          >
            <el-button size="small" disabled>后续支持</el-button>
          </el-tooltip>
        </div>
      </article>
    </div>

    <div v-if="pageCount > 1" class="library-pager">
      <el-button size="small" :disabled="page <= 1" @click="goPage(page - 1)">
        上一页
      </el-button>
      <span>{{ page }} / {{ pageCount }}</span>
      <el-button
        size="small"
        :disabled="page >= pageCount"
        @click="goPage(page + 1)"
      >
        下一页
      </el-button>
    </div>

    <footer class="library-foot">
      <span>共 {{ total }} 个素材</span>
      <span v-if="cachedAt">目录缓存：{{ new Date(cachedAt).toLocaleString() }}</span>
    </footer>

    </section>
</template>

<style scoped>
.library-panel {
  display: flex;
  min-height: 0;
  flex: 1;
  flex-direction: column;
  gap: 8px;
  overflow: auto;
  padding: 10px;
  /* 卡片网格按面板自身宽度排 1/2/3 列（手机全宽面板和桌面窄栏都适用） */
  container-type: inline-size;
}

.library-toolbar {
  display: flex;
  align-items: center;
  gap: 6px;
}

.library-search {
  flex: 1;
}

.library-search input {
  width: 100%;
  height: 28px;
  padding: 0 10px;
  border: 1px solid var(--line);
  border-radius: 8px;
  color: var(--text-soft);
  font-size: 11px;
  background: #fbfcfa;
  outline: none;
}

.library-search input:focus {
  border-color: #9dc5b2;
  background: #ffffff;
}

.library-stale {
  padding: 6px 9px;
  border: 1px solid #f4e3c5;
  border-radius: 8px;
  color: #8a7560;
  font-size: 9px;
  line-height: 1.5;
  background: #fdf8ee;
}

.library-types {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.type-chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 3px 8px;
  border: 1px solid var(--line);
  border-radius: 999px;
  color: var(--muted);
  font-size: 9px;
  background: #fbfcfa;
  cursor: pointer;
}

.type-chip span {
  color: var(--faint);
  font-family: var(--font-mono);
  font-size: 8px;
}

.type-chip.active {
  border-color: var(--ember);
  color: var(--ember);
  background: var(--ember-soft);
}

.library-loading {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 8px;
}

.library-skeleton {
  height: 150px;
  border-radius: 8px;
  background: linear-gradient(90deg, #f4f6f3 25%, #eef2ee 50%, #f4f6f3 75%);
  background-size: 200% 100%;
  animation: library-shimmer 1.2s infinite;
}

@keyframes library-shimmer {
  from {
    background-position: 200% 0;
  }
  to {
    background-position: -200% 0;
  }
}

.library-error,
.library-empty {
  display: flex;
  align-items: center;
  flex-direction: column;
  gap: 6px;
  padding: 24px 12px;
  color: var(--faint);
  font-size: 10px;
  text-align: center;
}

.library-empty h3 {
  color: var(--text-soft);
  font-size: 12px;
}

.empty-mark {
  display: grid;
  width: 42px;
  height: 42px;
  place-items: center;
  border-radius: 12px;
  color: var(--ember);
  font-size: 14px;
  background: var(--ember-soft);
}

.library-grid {
  display: grid;
  /* 行高始终按卡片内容计算，避免网格容器高度受限时行被压扁 */
  grid-auto-rows: max-content;
  grid-template-columns: minmax(0, 1fr);
  align-items: stretch;
  gap: 8px;
}

@container (min-width: 316px) {
  .library-grid,
  .library-loading {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@container (min-width: 560px) {
  .library-grid,
  .library-loading {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}

.library-card {
  display: flex;
  min-width: 0;
  flex-direction: column;
  overflow: hidden;
  border: 1px solid var(--line);
  border-radius: 8px;
  background: #fbfcfa;
  transition: border-color 160ms ease, background 160ms ease;
}

.library-card:hover {
  border-color: #cfe3d7;
  background: #ffffff;
}

.card-media {
  position: relative;
  display: grid;
  width: 100%;
  height: auto;
  /* 封面窗口用 4:3，比 16:10 更高，卡片里的画面看得更清 */
  aspect-ratio: 4 / 3;
  place-items: center;
  overflow: hidden;
  background: #1d2522;
}

.card-media img,
.card-media .card-video {
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.card-audio {
  width: 92%;
  height: 30px;
}

.effect-preview {
  display: flex;
  max-width: 100%;
  align-items: center;
  gap: 6px;
  padding: 0 6px;
  color: #d8e8df;
  font-family: var(--font-mono);
  font-size: 9px;
}

.effect-preview > span:last-child {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.effect-mark {
  display: grid;
  width: 30px;
  height: 30px;
  place-items: center;
  border: 1px solid rgba(255, 255, 255, 0.28);
  border-radius: 8px;
  color: var(--ember);
  font-size: 10px;
  font-weight: 700;
  letter-spacing: 0.08em;
}

.audio-preview {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 6px 12px;
  border: 1px solid rgba(255, 255, 255, 0.24);
  border-radius: 999px;
  color: #ffffff;
  font-size: 10px;
  background: rgba(255, 255, 255, 0.08);
  cursor: pointer;
}

.audio-preview.playing {
  border-color: var(--ember);
  color: var(--ember);
}

.font-preview {
  display: grid;
  place-items: center;
  color: #e8f0eb;
}

.font-sample {
  font-size: 22px;
  letter-spacing: 0.08em;
}

.type-badge,
.imported-badge {
  position: absolute;
  top: 5px;
  padding: 1px 6px;
  border-radius: 5px;
  font-size: 8px;
  color: #ffffff;
  background: rgba(29, 37, 34, 0.72);
}

.type-badge {
  left: 5px;
}

.imported-badge {
  right: 5px;
  background: rgba(76, 140, 116, 0.92);
}

.card-body {
  display: flex;
  min-width: 0;
  flex: 1 1 auto;
  flex-direction: column;
  gap: 2px;
  padding: 5px 6px 0;
}

.card-body strong {
  overflow: hidden;
  color: var(--text-soft);
  font-size: 11px;
  font-weight: 600;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.card-body p {
  display: -webkit-box;
  overflow: hidden;
  color: var(--faint);
  font-size: 9px;
  line-height: 1.35;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 1;
}

.card-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 1px 6px;
  color: var(--muted);
  font-family: var(--font-mono);
  font-size: 8px;
}

.card-license {
  overflow: hidden;
  color: var(--faint);
  font-size: 8px;
  line-height: 1.4;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.card-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 3px;
  padding-top: 2px;
}

.card-tags span {
  padding: 1px 5px;
  border-radius: 999px;
  color: var(--muted);
  font-size: 8px;
  background: var(--surface-soft);
}

.card-foot {
  display: flex;
  justify-content: flex-end;
  margin-top: auto;
  padding: 4px 6px 6px;
}

.card-foot :deep(.el-button) {
  width: 100%;
  min-height: 22px !important;
  height: 22px !important;
  padding: 0 4px !important;
  font-size: 10px !important;
}

.card-foot :deep(.el-button .el-icon) {
  margin-right: 2px;
}

.library-pager {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  color: var(--faint);
  font-family: var(--font-mono);
  font-size: 9px;
}

.library-foot {
  display: flex;
  justify-content: space-between;
  gap: 8px;
  padding-top: 4px;
  border-top: 1px dashed var(--line);
  color: var(--faint);
  font-size: 8px;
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

.library-card {
  background: var(--bold-panel, #fffdf4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  transition:
    transform 0.16s var(--bold-ease, ease),
    box-shadow 0.16s var(--bold-ease, ease),
    background-color 0.16s var(--bold-ease, ease);
}

.library-card:hover {
  box-shadow: 4px 4px 0 var(--bold-ink, #0a0a0a);
  transform: translate(-2px, -2px);
}

.library-toolbar {
  padding-bottom: 8px;
  border-bottom: 2px solid var(--bold-ink, #0a0a0a);
}

.library-search {
  color: var(--bold-ink, #0a0a0a);
  background: var(--bold-paper, #f3f0e4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  font-size: 12px;
  font-weight: 600;
}

.library-types {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.card-media,
.effect-preview,
.font-preview {
  background: var(--bold-ink, #0a0a0a);
  border-bottom: 2px solid var(--bold-ink, #0a0a0a);
}

.font-sample,
.effect-mark {
  color: var(--bold-acid-text, #b3c4ff);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 800;
  letter-spacing: 0.1em;
}

.card-body strong {
  color: var(--bold-ink, #0a0a0a);
  font-size: 12px;
  font-weight: 800;
}

.card-meta,
.card-foot,
.card-license,
.library-foot,
.library-pager {
  color: var(--bold-muted, #5f5f57);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 700;
  letter-spacing: 0.06em;
}

.library-stale {
  color: var(--bold-ink, #0a0a0a);
  background: var(--bold-warn, #ffcf6b);
  border: 2px solid var(--bold-ink, #0a0a0a);
  font-size: 11px;
}

.library-skeleton {
  background: var(--bold-ink, #0a0a0a);
  border: 2px solid var(--bold-ink, #0a0a0a);
  opacity: 0.1;
}

.library-error {
  color: #fff;
  background: var(--bold-red, #ff3b30);
  border: 2px solid var(--bold-ink, #0a0a0a);
  font-size: 11px;
  font-weight: 700;
}

.library-empty, .library-loading {
  color: var(--bold-muted, #5f5f57);
  background: var(--bold-paper, #f3f0e4);
  border: 2px dashed var(--bold-ink, #0a0a0a);
  font-size: 12px;
  text-align: center;
}

.library-panel :deep(.el-button) {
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

.library-panel :deep(.el-button:hover:not(.is-disabled)) {
  color: var(--bold-panel, #fffdf4);
  background: var(--bold-ink, #0a0a0a);
}

.library-panel :deep(.el-button--primary) {
  color: var(--bold-acid-ink, #080b20);
  background: var(--bold-acid, #6f8cff);
  border-color: var(--bold-ink, #0a0a0a);
}

.library-panel :deep(.el-input__wrapper),
.library-panel :deep(.el-select__wrapper),
.library-panel :deep(.el-textarea__inner),
.library-panel :deep(.el-input-number) {
  background: var(--bold-paper, #f3f0e4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  box-shadow: none;
}

/* —— 字体预览：预览区大小不变，示例字改成跟随卡片宽度的大字（旧皮肤层把字号压成了 9px） —— */
.card-media {
  container-type: inline-size;
}

.font-preview {
  width: 100%;
  height: 100%;
  padding: 0 6px;
}

.font-sample {
  max-width: 100%;
  overflow: hidden;
  font-size: 30px;
  font-size: clamp(22px, 21cqw, 36px);
  font-weight: 700;
  line-height: 1.1;
  letter-spacing: 0.02em;
  text-overflow: ellipsis;
  white-space: nowrap;
}
</style>