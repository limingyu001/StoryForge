<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ElMessage, type UploadFile } from 'element-plus'
import { Delete, Refresh, Upload } from '@element-plus/icons-vue'

import { useMediaProxyStatuses } from '@/composables/useMediaProxyStatuses'
import EditorContextMenu, {
  type ContextMenuItem,
} from '@/components/editor/EditorContextMenu.vue'
import type { AnalysisStatus, EditingAsset, EditingProject } from '@/types/editing'
import { formatBytes } from '@/utils/format'
import { cachedThumbnail, loadThumbnail } from '@/utils/thumbnail'
import { formatDuration } from '@/utils/time'
import {
  validateMediaFile,
  validateVideoFile,
  MEDIA_ACCEPT,
} from '@/utils/upload'

const props = defineProps<{
  project: EditingProject | null
  busy: boolean
  uploading: boolean
  uploadProgress: number
  selectedAssetId: string | null
  linkAudio: boolean
}>()

const emit = defineEmits<{
  (event: 'add', payload: { assetId: string; linkAudio: boolean }): void
  (event: 'select', assetId: string): void
  (event: 'update:linkAudio', value: boolean): void
  (event: 'upload', file: File): void
  (event: 'refresh'): void
  (event: 'delete', asset: EditingAsset): void
  (
    event: 'replace',
    payload: { assetId: string; file: File },
  ): void
  (event: 'update-library', asset: EditingAsset): void
}>()

const assets = computed<EditingAsset[]>(() => props.project?.assets ?? [])
const proxy = useMediaProxyStatuses(() => props.project?.project_id ?? '')
const {
  statusFor,
  previewUrlFor,
  retry: retryProxy,
  refresh: refreshProxy,
  hasLoaded: proxyHasLoaded,
  error: proxyError,
  isRetrying,
} = proxy
const thumbnails = ref<Record<string, string>>({})
const menuVisible = ref(false)
const menuX = ref(0)
const menuY = ref(0)
const menuItems = ref<ContextMenuItem[]>([])
const menuAsset = ref<EditingAsset | null>(null)
const replaceInput = ref<HTMLInputElement | null>(null)
const replaceAssetTarget = ref<EditingAsset | null>(null)

function mediaUrl(asset: EditingAsset): string {
  if (!props.project?.project_id || !asset.media_id) return ''
  return previewUrlFor(asset.media_id, asset.type)
}

function thumbnailFor(asset: EditingAsset): string {
  const url = mediaUrl(asset)
  return url ? thumbnails.value[url] ?? '' : ''
}

type AssetProxyPhase = 'none' | 'loading' | 'pending' | 'failed' | 'error' | 'ready'

function proxyPhase(asset: EditingAsset): AssetProxyPhase {
  if (asset.type !== 'video' || !asset.media_id) return 'none'
  const status = statusFor(asset.media_id)
  if (status?.status === 'failed') return 'failed'
  if (status?.status === 'direct' || status?.status === 'ready') return 'ready'
  if (proxyError.value) return 'error'
  if (status) return 'pending'
  if (!proxyHasLoaded.value) return 'loading'
  return 'error'
}

function isProxyIssue(asset: EditingAsset): boolean {
  const phase = proxyPhase(asset)
  return phase === 'failed' || phase === 'error'
}

function proxyLabel(asset: EditingAsset): string {
  const phase = proxyPhase(asset)
  if (phase === 'pending') {
    const value = statusFor(asset.media_id ?? '')?.progress
    if (typeof value === 'number' && Number.isFinite(value)) {
      return `生成中 ${Math.round(Math.min(100, Math.max(0, value)))}%`
    }
    return '生成中…'
  }
  if (phase === 'loading') return '准备预览…'
  if (phase === 'failed' || phase === 'error') return '预览失败'
  return ''
}

async function retryAssetProxy(asset: EditingAsset): Promise<void> {
  if (!asset.media_id) return
  if (statusFor(asset.media_id)?.status === 'failed') {
    await retryProxy(asset.media_id)
  } else {
    await refreshProxy()
  }
}

function ensureThumbnail(asset: EditingAsset): void {
  if (
    asset.type === 'audio' ||
    asset.type === 'image' ||
    asset.type === 'art_text'
  ) {
    return
  }
  const url = mediaUrl(asset)
  if (!url || thumbnails.value[url]) return
  const cached = cachedThumbnail(url)
  if (cached) {
    thumbnails.value[url] = cached
    return
  }
  void loadThumbnail(url).then((data) => {
    if (data) thumbnails.value[url] = data
  })
}

watch(
  () => assets.value.map((asset) => [asset.id, asset.media_id, mediaUrl(asset)] as const),
  () => {
    for (const asset of assets.value) ensureThumbnail(asset)
  },
  { immediate: true },
)

// 上传/替换素材后状态表可能还没有新素材，已加载过状态时补拉一次。
watch(
  () => assets.value.map((asset) => `${asset.id}:${asset.media_id}:${asset.type}`).join('|'),
  (key) => {
    if (key && proxyHasLoaded.value) void refreshProxy()
  },
)

function openAssetMenu(event: MouseEvent, asset: EditingAsset): void {
  menuAsset.value = asset
  const items: ContextMenuItem[] = [
    {
      id: 'add',
      label:
        asset.type === 'art_text' || asset.type === 'image'
          ? '加入叠加轨末尾'
          : '加入时间线末尾',
      hint: '追加',
      disabled: asset.availability === 'offline' || props.busy,
    },
    {
      id: 'refresh',
      label: '刷新素材与分析状态',
      disabled: props.busy,
    },
  ]
  if (asset.type !== 'art_text') {
    items.push({
      id: 'replace',
      label:
        asset.availability === 'offline'
          ? '重新关联本地文件…'
          : '替换素材文件…',
      disabled: props.busy,
    })
  }
  if (asset.library?.asset_id && asset.type !== 'art_text') {
    items.push({
      id: 'update-library',
      label: '更新到最新版本',
      disabled: props.busy,
    })
  }
  items.push(
    { id: 'divider-delete', divider: true },
    {
      id: 'delete',
      label: '删除素材',
      danger: true,
      disabled: props.busy,
    },
  )
  menuItems.value = items
  menuX.value = event.clientX
  menuY.value = event.clientY
  menuVisible.value = true
}

function closeMenu(): void {
  menuVisible.value = false
  menuAsset.value = null
}

function handleMenuSelect(id: string): void {
  const asset = menuAsset.value
  if (!asset) return
  if (id === 'add') {
    emit('add', {
      assetId: asset.id,
      linkAudio:
        asset.type === 'audio' || asset.has_audio === false
          ? false
          : props.linkAudio,
    })
  } else if (id === 'refresh') {
    emit('refresh')
  } else if (id === 'replace') {
    pickReplacement(asset)
  } else if (id === 'update-library') {
    emit('update-library', asset)
  } else if (id === 'delete') {
    emit('delete', asset)
  }
}

function pickReplacement(asset: EditingAsset): void {
  replaceAssetTarget.value = asset
  const input = replaceInput.value
  if (!input) return
  input.value = ''
  input.click()
}

function onReplacementPicked(event: Event): void {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  const asset = replaceAssetTarget.value
  replaceAssetTarget.value = null
  input.value = ''
  if (!file || !asset) return
  const error = validateMediaFile(file)
  if (error) {
    ElMessage.error(error)
    return
  }
  emit('replace', { assetId: asset.id, file })
}
const warnings = computed(() =>
  (props.project?.warnings ?? [])
    .filter((warning) => !warning.includes('还是空的'))
    .slice(0, 3),
)

const STATUS_LABELS: Record<AnalysisStatus, string> = {
  missing: '未分析',
  queued: '排队中',
  running: '分析中',
  ready: '已分析',
  failed: '分析失败',
}

const STATUS_TONES: Record<AnalysisStatus, string> = {
  missing: 'neutral',
  queued: 'active',
  running: 'active',
  ready: 'ready',
  failed: 'error',
}

function statusLabel(status: AnalysisStatus, asset?: EditingAsset): string {
  if (asset?.type === 'audio') return '音频'
  if (asset?.type === 'image') return '图片'
  if (asset?.type === 'art_text') return '艺术字'
  return STATUS_LABELS[status]
}

function statusTone(status: AnalysisStatus): string {
  return STATUS_TONES[status]
}

function sizeLabel(asset: EditingAsset): string {
  return asset.size_bytes === null ? '大小未知' : formatBytes(asset.size_bytes)
}

function durationLabel(asset: EditingAsset): string {
  if (asset.type === 'image') return '图片素材'
  if (asset.type === 'art_text') return '艺术字模板'
  return asset.duration_ms === null
    ? '时长未知'
    : formatDuration(asset.duration_ms)
}

/** 卡片底部的补充提示：只有离线、无音轨、时长未知等特殊情况才占一行，其余不占位。 */
function assetNote(asset: EditingAsset): string {
  if (asset.availability === 'offline') return '素材离线，暂时不能加入时间线。'
  if (asset.type === 'image') return '图片素材，可放到叠加轨。'
  if (asset.type === 'art_text') return '艺术字模板，可编辑文字并放到叠加轨。'
  if (asset.has_audio === false) return '素材没有音轨，不会创建音频片段。'
  if (asset.duration_ms === null) return '时长未知，默认按 5 秒加入，加入后再修剪。'
  return ''
}

function canDrag(asset: EditingAsset): boolean {
  return asset.availability === 'online' && !props.busy
}

function onDragStart(event: DragEvent, asset: EditingAsset): void {
  if (!canDrag(asset) || !event.dataTransfer) {
    event.preventDefault()
    return
  }
  event.dataTransfer.effectAllowed = 'copy'
  event.dataTransfer.setData('application/x-storyforge-asset', asset.id)
  event.dataTransfer.setData('text/plain', asset.id)
}

function handleChange(uploadFile: UploadFile): void {
  const raw = uploadFile.raw
  if (!raw) return
  const error = validateVideoFile(raw)
  if (error) {
    ElMessage.error(error)
    return
  }
  emit('upload', raw)
}
</script>

<template>
  <aside class="asset-pool">
    <header class="pool-head">
      <div>
        <h2>素材</h2>
        <p>{{ assets.length }} 个素材 · 拖到轨道或点加入</p>
      </div>
      <div class="pool-actions">
        <el-upload
          :auto-upload="false"
          :show-file-list="false"
          :accept="MEDIA_ACCEPT"
          :disabled="uploading || busy"
          :on-change="handleChange"
        >
          <el-button size="small" type="primary" :loading="uploading">
            <el-icon><Upload /></el-icon>
            上传素材
          </el-button>
        </el-upload>
        <el-button size="small" :disabled="busy" @click="emit('refresh')">
          <el-icon><Refresh /></el-icon>
          刷新素材
        </el-button>
      </div>
    </header>

    <div v-if="uploading" class="pool-progress">
      <span>正在上传 {{ uploadProgress }}%</span>
      <el-progress
        :percentage="uploadProgress"
        :show-text="false"
        :stroke-width="3"
        color="#4c8c74"
      />
    </div>

    <div class="pool-toggle">
      <span>加入视频时创建联动原声（关闭则只保留画面）</span>
      <el-switch
        size="small"
        :model-value="linkAudio"
        @update:model-value="emit('update:linkAudio', Boolean($event))"
      />
    </div>

    <div v-if="warnings.length" class="pool-warnings">
      <p v-for="warning in warnings" :key="warning">{{ warning }}</p>
    </div>

    <div v-if="!assets.length" class="pool-empty">
      <span class="empty-mark">影</span>
      <h3>还没有素材</h3>
      <p>还没有素材，先上传视频、音频或图片。</p>
    </div>

    <div v-else class="asset-list">
      <article
        v-for="asset in assets"
        :key="asset.id"
        class="asset-card"
        :class="{
          'asset-card--offline': asset.availability === 'offline',
          'asset-card--selected': asset.id === selectedAssetId,
        }"
        :draggable="canDrag(asset)"
        @dragstart="onDragStart($event, asset)"
        @click="emit('select', asset.id)"
        @contextmenu.stop.prevent="openAssetMenu($event, asset)"
      >
        <div class="asset-thumb">
          <img
            v-if="asset.type === 'image' || asset.type === 'art_text'"
            :src="mediaUrl(asset)"
            alt=""
            loading="lazy"
            draggable="false"
          />
          <img
            v-else-if="thumbnailFor(asset)"
            :src="thumbnailFor(asset)"
            alt=""
            loading="lazy"
            draggable="false"
          />
          <span
            v-else-if="
              asset.type === 'video' &&
              proxyPhase(asset) !== 'none' &&
              proxyPhase(asset) !== 'ready'
            "
            class="asset-thumb-fallback asset-thumb-proxy"
            :class="{ 'asset-thumb-proxy--failed': isProxyIssue(asset) }"
          >
            {{ proxyLabel(asset) }}
          </span>
          <span v-else class="asset-thumb-fallback">
            {{ asset.type === 'audio' ? '音频' : '视频' }}
          </span>
          <button
            v-if="asset.type === 'video' && isProxyIssue(asset)"
            type="button"
            class="asset-proxy-retry"
            :disabled="isRetrying(asset.media_id ?? '')"
            @click.stop="retryAssetProxy(asset)"
          >
            {{ isRetrying(asset.media_id ?? '') ? '重试中' : '重试' }}
          </button>
          <span class="asset-thumb-play" aria-hidden="true">
            {{ asset.type === 'audio' ? '♪' : '▶' }}
          </span>
          <span v-if="asset.availability === 'offline'" class="asset-thumb-offline">离线</span>
          <span class="asset-status" :class="`asset-status--${statusTone(asset.analysis_status)}`">
            {{ statusLabel(asset.analysis_status, asset) }}
          </span>
        </div>
        <div class="asset-copy">
          <strong :title="asset.name">{{ asset.name }}</strong>
          <span class="asset-meta">{{ durationLabel(asset) }} · {{ sizeLabel(asset) }}</span>
          <span
            v-if="asset.library"
            class="asset-source"
            :title="
              [asset.library.license, asset.library.attribution]
                .filter(Boolean)
                .join(' · ') || '来自在线素材库'
            "
          >
            素材库 · {{ asset.library.type }}
          </span>
        </div>

        <div class="asset-foot">
          <span
            v-if="assetNote(asset)"
            class="asset-note"
            :class="{ 'asset-note--offline': asset.availability === 'offline' }"
            :title="assetNote(asset)"
          >
            {{ assetNote(asset) }}
          </span>
          <div class="asset-actions">
            <el-button
              size="small"
              type="primary"
              plain
              :disabled="asset.availability === 'offline' || busy"
              @click.stop="emit('add', {
                assetId: asset.id,
                linkAudio:
                  asset.type === 'audio' || asset.has_audio === false
                    ? false
                    : linkAudio,
              })"
            >
              {{
                asset.type === 'image' || asset.type === 'art_text'
                  ? '加入叠加轨'
                  : '加入时间线'
              }}
            </el-button>
            <el-button
              size="small"
              text
              type="danger"
              title="删除素材"
              :disabled="busy"
              @click.stop="emit('delete', asset)"
            >
              <el-icon><Delete /></el-icon>
            </el-button>
          </div>
        </div>
      </article>
    </div>

    <footer class="pool-foot">
      拖动素材到任意兼容轨道，或点“加入时间线”追加到末尾。
    </footer>

    <EditorContextMenu
      :visible="menuVisible"
      :x="menuX"
      :y="menuY"
      :items="menuItems"
      @select="handleMenuSelect"
      @close="closeMenu"
    />
    <input
      ref="replaceInput"
      type="file"
      class="hidden-input"
      :accept="MEDIA_ACCEPT"
      @change="onReplacementPicked"
    />
  </aside>
</template>

<style scoped>
.hidden-input {
  display: none;
}

.asset-pool {
  display: flex;
  min-height: 0;
  flex-direction: column;
  overflow: hidden;
  border: 1px solid var(--line);
  border-radius: 16px;
  background: #ffffff;
}

.pool-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
  padding: 14px 14px 12px;
  border-bottom: 1px solid var(--line);
}

.pool-head h2 {
  font-family: var(--font-display);
  font-size: 16px;
  font-weight: 700;
}

.pool-head p {
  margin-top: 2px;
  color: var(--faint);
  font-size: 10px;
}

.pool-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 4px;
}

.pool-actions :deep(.el-upload) {
  display: inline-flex;
}

.pool-mode {
  display: flex;
  gap: 4px;
  padding: 7px 14px;
  border-bottom: 1px solid var(--line);
  background: #fbfcfa;
}

.pool-mode button {
  flex: 1;
  padding: 5px 8px;
  border: 1px solid transparent;
  border-radius: 8px;
  color: var(--muted);
  font-size: 10px;
  background: transparent;
  cursor: pointer;
}

.pool-mode button.active {
  border-color: var(--line);
  color: var(--text-soft);
  background: #ffffff;
  box-shadow: 0 1px 2px rgba(29, 37, 34, 0.05);
}

.pool-progress {
  padding: 8px 14px;
  border-bottom: 1px solid var(--line);
  color: var(--muted);
  font-size: 10px;
  background: #fbfcfa;
}

.pool-progress :deep(.el-progress) {
  margin-top: 5px;
}

.pool-toggle {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 7px 14px;
  border-bottom: 1px solid var(--line);
  color: var(--muted);
  font-size: 10px;
  background: #fbfcfa;
}

.pool-warnings {
  padding: 8px 14px;
  border-bottom: 1px solid #f4e3c5;
  background: #fdf8ee;
}

.pool-warnings p {
  color: #8a7560;
  font-size: 10px;
  line-height: 1.6;
}

.pool-empty {
  display: flex;
  align-items: center;
  flex: 1;
  flex-direction: column;
  justify-content: center;
  padding: 32px 18px;
  text-align: center;
}

.empty-mark {
  display: grid;
  width: 46px;
  height: 46px;
  margin-bottom: 10px;
  place-items: center;
  border-radius: 14px;
  color: var(--ember);
  font-size: 16px;
  background: var(--ember-soft);
}

.pool-empty h3 {
  font-size: 13px;
  font-weight: 600;
}

.pool-empty p {
  margin-top: 4px;
  color: var(--faint);
  font-size: 11px;
  line-height: 1.6;
}

.asset-list {
  display: flex;
  min-height: 0;
  flex: 1;
  flex-direction: column;
  gap: 7px;
  overflow-y: auto;
  padding: 10px;
}

.asset-card {
  padding: 10px;
  border: 1px solid var(--line);
  border-radius: 12px;
  background: #fbfcfa;
  cursor: grab;
  transition:
    border-color 160ms ease,
    background 160ms ease;
}

.asset-card:hover {
  border-color: #cfe3d7;
  background: #ffffff;
}

.asset-card:active {
  cursor: grabbing;
}

.asset-card--offline {
  cursor: not-allowed;
  opacity: 0.68;
}

.asset-card--selected {
  border-color: var(--ember);
  background: #ffffff;
  box-shadow: 0 0 0 1px var(--ember);
}

.asset-top {
  display: flex;
  align-items: flex-start;
  gap: 8px;
}

.asset-thumb {
  position: relative;
  display: grid;
  width: 82px;
  height: 50px;
  flex: 0 0 auto;
  overflow: hidden;
  place-items: center;
  border-radius: 9px;
  color: #cbd6d0;
  font-size: 9px;
  background: #1d2522;
}

.asset-thumb img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.asset-thumb-fallback {
  color: #98a8a0;
  font-size: 9px;
  letter-spacing: 0.08em;
}

.asset-thumb-play {
  position: absolute;
  right: 5px;
  bottom: 4px;
  display: grid;
  width: 16px;
  height: 16px;
  border-radius: 50%;
  place-items: center;
  color: #1d2522;
  font-size: 8px;
  background: rgba(233, 169, 78, 0.9);
  pointer-events: none;
}

.asset-thumb-offline {
  position: absolute;
  top: 4px;
  left: 5px;
  padding: 1px 5px;
  border-radius: 5px;
  color: #ffffff;
  font-size: 8px;
  background: rgba(181, 95, 84, 0.9);
}

.asset-copy {
  display: flex;
  min-width: 0;
  flex: 1;
  flex-direction: column;
  gap: 3px;
}

.asset-copy strong {
  overflow: hidden;
  color: var(--text-soft);
  font-size: 12px;
  font-weight: 600;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.asset-copy span {
  color: var(--faint);
  font-family: var(--font-mono);
  font-size: 10px;
}

.asset-copy .asset-source {
  width: fit-content;
  padding: 1px 5px;
  border-radius: 999px;
  color: #3f7a5c;
  font-family: inherit;
  font-size: 8px;
  background: #e4f2e9;
}

.asset-status {
  flex: 0 0 auto;
  padding: 1px 6px;
  border-radius: 999px;
  color: var(--muted);
  font-size: 9px;
  white-space: nowrap;
  background: var(--surface-soft);
}

.asset-status--active {
  color: #a97623;
  background: #fdf1dc;
}

.asset-status--ready {
  color: #3f7a5c;
  background: #e4f2e9;
}

.asset-status--error {
  color: #b55f54;
  background: #fbe9e7;
}

.asset-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  margin-top: 8px;
  padding-top: 7px;
  border-top: 1px dashed var(--line);
}

.asset-note {
  color: var(--faint);
  font-size: 9px;
  line-height: 1.5;
}

.asset-note--offline {
  color: #b55f54;
}

.asset-time {
  color: var(--muted);
  font-family: var(--font-mono);
  font-size: 10px;
}

.pool-foot {
  padding: 9px 14px 11px;
  border-top: 1px solid var(--line);
  color: var(--faint);
  font-size: 9px;
  line-height: 1.6;
  background: #fbfcfa;
}
/* ===== Gether Bold UI 皮肤层（追加，靠后覆盖） ===== */
.asset-pool {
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

/* 头部：标题不换行，按钮靠右并可自动折行 */
.pool-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding-bottom: 8px;
  border-bottom: 2px solid var(--bold-ink, #0a0a0a);
}

.pool-head h2 {
  margin: 0;
  color: var(--bold-ink, #0a0a0a);
  font-family: var(--bold-display, sans-serif);
  font-size: 15px;
  font-weight: 900;
  letter-spacing: -0.02em;
  line-height: 1.2;
  white-space: nowrap;
}

.pool-head p {
  margin: 3px 0 0;
  color: var(--bold-muted, #5f5f57);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 700;
  letter-spacing: 0.12em;
  text-transform: uppercase;
}

.pool-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: flex-end;
  gap: 6px;
  margin-left: auto;
}

/* 模式切换：方块页签 */
.pool-mode {
  padding: 2px;
  background: var(--bold-paper, #f3f0e4);
  border: 2px solid var(--bold-ink, #0a0a0a);
}

.pool-mode :deep(button),
.pool-toggle {
  padding: 3px 8px;
  color: var(--bold-muted, #5f5f57);
  background: transparent;
  border: 2px solid transparent;
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 800;
  letter-spacing: 0.1em;
  text-transform: uppercase;
  cursor: pointer;
}

.pool-mode :deep(button.is-active),
.pool-mode :deep(.is-active),
.pool-toggle.is-active {
  color: var(--bold-acid-ink, #080b20);
  background: var(--bold-acid, #6f8cff);
  border-color: var(--bold-ink, #0a0a0a);
}

/* 素材卡 */
.asset-list {
  gap: 8px;
}

.asset-card {
  background: var(--bold-panel, #fffdf4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  transition:
    transform 0.16s var(--bold-ease, ease),
    box-shadow 0.16s var(--bold-ease, ease),
    background-color 0.16s var(--bold-ease, ease);
}

.asset-card:hover {
  box-shadow: 4px 4px 0 var(--bold-ink, #0a0a0a);
  transform: translate(-2px, -2px);
}

.asset-card--selected {
  color: var(--bold-acid-ink, #080b20);
  background: var(--bold-acid, #6f8cff);
  box-shadow: inset 0 0 0 2px var(--bold-ink, #0a0a0a);
}

.asset-card--selected .asset-copy strong,
.asset-card--selected .asset-copy span,
.asset-card--selected .asset-time {
  color: var(--bold-acid-ink, #080b20);
}

.asset-card--offline {
  border-style: dashed;
  opacity: 0.7;
}

.asset-thumb {
  background: var(--bold-ink, #0a0a0a);
  border-right: 2px solid var(--bold-ink, #0a0a0a);
}

.asset-thumb-fallback,
.asset-thumb-offline {
  color: var(--bold-acid-text, #b3c4ff);
  background: var(--bold-ink, #0a0a0a);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 800;
  letter-spacing: 0.1em;
  text-transform: uppercase;
}

.asset-thumb-proxy--failed {
  color: #fff;
  background: var(--bold-red, #ff3b30);
}

.asset-proxy-retry {
  position: absolute;
  bottom: 4px;
  left: 4px;
  padding: 1px 6px;
  color: var(--bold-acid-ink, #080b20);
  background: var(--bold-acid, #6f8cff);
  border: 2px solid var(--bold-ink, #0a0a0a);
  font-family: var(--bold-mono, monospace);
  font-size: 8px;
  font-weight: 800;
  cursor: pointer;
}

.asset-proxy-retry:disabled {
  cursor: default;
  opacity: 0.6;
}

.asset-thumb-play {
  color: var(--bold-acid-ink, #080b20);
  background: var(--bold-acid, #6f8cff);
  border: 2px solid var(--bold-paper, #f3f0e4);
}

.asset-copy strong {
  color: var(--bold-ink, #0a0a0a);
  font-family: var(--bold-body, sans-serif);
  font-size: 12px;
  font-weight: 800;
}

.asset-copy span,
.asset-time,
.asset-note,
.pool-foot,
.pool-progress {
  color: var(--bold-muted, #5f5f57);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 700;
  letter-spacing: 0.06em;
}

.asset-foot {
  border-top: 1px solid #d8d5c8;
}

/* 状态胶囊 */
.asset-status {
  padding: 1px 5px;
  color: var(--bold-ink, #0a0a0a);
  background: var(--bold-panel, #fffdf4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 800;
  letter-spacing: 0.08em;
  text-transform: uppercase;
}

.asset-status--ready {
  color: var(--bold-acid-ink, #080b20);
  background: var(--bold-acid, #6f8cff);
}

.asset-status--active {
  color: var(--bold-ink, #0a0a0a);
  background: var(--bold-warn, #ffcf6b);
}

.asset-status--error {
  color: #fff;
  background: var(--bold-red, #ff3b30);
}

/* 空态 / 提示 */
.pool-empty {
  color: var(--bold-muted, #5f5f57);
  background: var(--bold-paper, #f3f0e4);
  border: 2px dashed var(--bold-ink, #0a0a0a);
}

.empty-mark {
  color: var(--bold-ink, #0a0a0a);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 800;
  letter-spacing: 0.14em;
  text-transform: uppercase;
}

.pool-warnings,
.asset-note--offline {
  color: var(--bold-ink, #0a0a0a);
  background: var(--bold-warn, #ffcf6b);
  border: 2px solid var(--bold-ink, #0a0a0a);
  font-size: 11px;
  font-weight: 600;
}

/* Element Plus 按钮 */
.asset-pool :deep(.el-button) {
  min-height: 26px;
  padding: 0 8px;
  color: var(--bold-ink, #0a0a0a);
  background: var(--bold-panel, #fffdf4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  font-family: var(--bold-body, sans-serif);
  font-size: 11px;
  font-weight: 800;
  box-shadow: none;
}

.asset-pool :deep(.el-button:hover:not(.is-disabled)) {
  color: var(--bold-panel, #fffdf4);
  background: var(--bold-ink, #0a0a0a);
}

.asset-pool :deep(.el-button--primary) {
  color: var(--bold-acid-ink, #080b20);
  background: var(--bold-acid, #6f8cff);
  border-color: var(--bold-ink, #0a0a0a);
}

/* —— 网格：按面板宽度排 1/2/3 列；封面用 4:3 大窗口，看得清画面 —— */
.asset-pool {
  container-type: inline-size;
}

.asset-list {
  display: grid;
  /* 滚动容器高度固定，行高必须按内容走，否则 auto 行会被压成 0（只剩边框） */
  grid-auto-rows: max-content;
  grid-template-columns: minmax(0, 1fr);
  align-items: stretch;
  align-content: start;
  gap: 8px;
  padding: 8px;
}

@container (min-width: 316px) {
  .asset-list {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@container (min-width: 560px) {
  .asset-list {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}

.asset-card {
  display: flex;
  min-width: 0;
  flex-direction: column;
  padding: 0;
  overflow: hidden;
  border-radius: 6px;
}

.asset-thumb {
  width: 100%;
  height: auto;
  aspect-ratio: 4 / 3;
  border-right: 0;
  border-bottom: 1px solid var(--ed-line);
  border-radius: 0;
}

.asset-thumb-fallback {
  font-size: 10px;
}

.asset-thumb-play {
  right: 4px;
  bottom: 4px;
  width: 15px;
  height: 15px;
  font-size: 7px;
}

.asset-thumb-offline {
  top: 4px;
  right: 4px;
  left: auto;
}

.asset-status {
  position: absolute;
  top: 4px;
  left: 4px;
  padding: 0 4px;
  font-size: 8px;
  line-height: 1.55;
}

.asset-copy {
  flex: 0 0 auto;
  gap: 2px;
  padding: 5px 6px 0;
}

.asset-copy strong {
  font-size: 12px;
}

.asset-copy span,
.asset-copy .asset-source {
  font-size: 9px;
}

.asset-foot {
  display: flex;
  flex-direction: column;
  align-items: stretch;
  gap: 4px;
  margin-top: auto;
  padding: 4px 6px 6px;
  border-top: 0;
}

.asset-note {
  display: -webkit-box;
  overflow: hidden;
  font-size: 9px;
  line-height: 1.35;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 1;
}

.asset-note--offline {
  padding: 0;
  color: #a04c42;
  background: transparent;
  border: 0;
  font-size: 9px;
  font-weight: 600;
}

.asset-actions {
  display: flex;
  align-items: center;
  gap: 3px;
}

.asset-actions :deep(.el-button) {
  min-height: 24px !important;
  height: 24px !important;
  padding: 0 5px !important;
  font-size: 11px !important;
}

.asset-actions :deep(.el-button--primary) {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
}

.asset-actions :deep(.el-button--primary span) {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.asset-actions :deep(.el-button.is-text) {
  width: 24px;
  flex: 0 0 24px;
  padding: 0 !important;
}
</style>