<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ElMessage, type UploadFile } from 'element-plus'
import { Delete, Refresh, Upload } from '@element-plus/icons-vue'

import { getMediaContentUrl } from '@/api/projects'
import AssetLibraryPanel from '@/components/editor/AssetLibraryPanel.vue'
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
const thumbnails = ref<Record<string, string>>({})
const mode = ref<'project' | 'library'>('project')

watch(
  () => props.project?.project_id,
  () => {
    mode.value = 'project'
  },
)

const menuVisible = ref(false)
const menuX = ref(0)
const menuY = ref(0)
const menuItems = ref<ContextMenuItem[]>([])
const menuAsset = ref<EditingAsset | null>(null)
const replaceInput = ref<HTMLInputElement | null>(null)
const replaceAssetTarget = ref<EditingAsset | null>(null)

function mediaUrl(asset: EditingAsset): string {
  if (!props.project?.project_id || !asset.media_id) return ''
  return getMediaContentUrl(props.project.project_id, asset.media_id)
}

function thumbnailFor(asset: EditingAsset): string {
  const url = mediaUrl(asset)
  return url ? thumbnails.value[url] ?? '' : ''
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
  assets,
  (list) => {
    for (const asset of list) ensureThumbnail(asset)
  },
  { immediate: true },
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
        <h2>{{ mode === 'project' ? '素材池' : '在线素材库' }}</h2>
        <p v-if="mode === 'project'">{{ assets.length }} 个素材</p>
        <p v-else>浏览、试听并导入在线素材</p>
      </div>
      <div v-if="mode === 'project'" class="pool-actions">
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

    <div class="pool-mode">
      <button
        type="button"
        :class="{ active: mode === 'project' }"
        @click="mode = 'project'"
      >
        项目素材
      </button>
      <button
        type="button"
        :class="{ active: mode === 'library' }"
        @click="mode = 'library'"
      >
        在线素材库
      </button>
    </div>

    <AssetLibraryPanel v-if="mode === 'library'" />

    <template v-else>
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
        <div class="asset-top">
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
            <span v-else class="asset-thumb-fallback">
              {{ asset.type === 'audio' ? '音频' : '视频' }}
            </span>
            <span class="asset-thumb-play" aria-hidden="true">
              {{ asset.type === 'audio' ? '♪' : '▶' }}
            </span>
            <span v-if="asset.availability === 'offline'" class="asset-thumb-offline">离线</span>
          </div>
          <div class="asset-copy">
            <strong :title="asset.name">{{ asset.name }}</strong>
            <span>{{ durationLabel(asset) }} · {{ sizeLabel(asset) }}</span>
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
          <span class="asset-status" :class="`asset-status--${statusTone(asset.analysis_status)}`">
            {{ statusLabel(asset.analysis_status, asset) }}
          </span>
        </div>

        <div class="asset-foot">
          <span v-if="asset.availability === 'offline'" class="asset-note asset-note--offline">
            素材离线，暂时不能加入时间线。
          </span>
          <span v-else-if="asset.type === 'image' || asset.type === 'art_text'" class="asset-note">
            {{ asset.type === 'art_text' ? '艺术字模板，可编辑文字并放到叠加轨。' : '图片素材，可放到叠加轨。' }}
          </span>
          <span v-else-if="asset.has_audio === false" class="asset-note">
            素材没有音轨，不会创建音频片段。
          </span>
          <span v-else-if="asset.duration_ms === null" class="asset-note">
            时长未知，默认按 5 秒加入，加入后再修剪。
          </span>
          <span v-else class="asset-time">{{ formatDuration(asset.duration_ms) }}</span>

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
    </template>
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
</style>