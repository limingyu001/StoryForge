<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { deleteMedia, getMediaContentUrl } from '@/api/projects'
import { useProjectStore } from '@/stores/projects'
import type { MediaFile } from '@/types/project'

import { getMobileSettings, type MobileModelSettings } from '../api'

const route = useRoute()
const router = useRouter()
const store = useProjectStore()

const projectId = computed(() => String(route.params.projectId || ''))
const project = computed(() =>
  store.currentProject && store.currentProject.id === projectId.value ? store.currentProject : null,
)
const loading = computed(() => store.loadingProject)
const error = computed(() => store.detailError)
const media = computed<MediaFile[]>(() => project.value?.media_files ?? [])

const fileInput = ref<HTMLInputElement | null>(null)
const localError = ref('')
const notice = ref('')
const settings = ref<MobileModelSettings | null>(null)
const broken = ref<Record<string, boolean>>({})
const deletingId = ref('')

const settingsHintFailed = ref(false)
const needsKey = computed(() => !settingsHintFailed.value && settings.value !== null && settings.value.configured_count === 0)
const configuredCount = computed(() => settings.value?.configured_count ?? 0)

async function loadProject() {
  if (!projectId.value) return
  await store.loadProject(projectId.value)
}

async function loadSettingsHint() {
  try {
    settings.value = await getMobileSettings()
    settingsHintFailed.value = false
  } catch {
    settingsHintFailed.value = true
  }
}

async function refreshAll() {
  localError.value = ''
  await Promise.all([loadProject(), loadSettingsHint()])
}

function handleResume() {
  void refreshAll()
}

onMounted(() => {
  window.addEventListener('storyforge:resume', handleResume)
  void refreshAll()
})

onBeforeUnmount(() => window.removeEventListener('storyforge:resume', handleResume))

watch(projectId, () => {
  notice.value = ''
  broken.value = {}
  void refreshAll()
})

function pickFiles() {
  localError.value = ''
  fileInput.value?.click()
}

async function onFilesSelected(event: Event) {
  const input = event.target as HTMLInputElement
  const files = Array.from(input.files || [])
  input.value = ''
  if (!files.length || !project.value) return
  localError.value = ''
  notice.value = ''
  const result = await store.uploadVideos(projectId.value, files)
  if (result.errors.length) {
    localError.value = result.errors.length + ' 个文件导入失败：' + result.errors[0].message
  }
  if (result.uploaded.length) {
    notice.value = '已导入 ' + result.uploaded.length + ' 个素材'
  }
  broken.value = {}
  void loadSettingsHint()
}

function mediaUrl(item: MediaFile): string {
  return getMediaContentUrl(projectId.value, item.id) + '?v=' + encodeURIComponent(project.value?.updated_at || '')
}

function formatSize(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return '0 B'
  if (bytes >= 1024 * 1024 * 1024) return (bytes / 1024 / 1024 / 1024).toFixed(2) + ' GB'
  if (bytes >= 1024 * 1024) return (bytes / 1024 / 1024).toFixed(1) + ' MB'
  if (bytes >= 1024) return Math.round(bytes / 1024) + ' KB'
  return bytes + ' B'
}

function typeLabel(item: MediaFile): string {
  return item.file_type === 'image' ? '图片' : '视频'
}

async function removeMedia(item: MediaFile) {
  if (deletingId.value) return
  if (!window.confirm('从项目中删除「' + item.file_name + '」？')) return
  deletingId.value = item.id
  localError.value = ''
  notice.value = ''
  try {
    await deleteMedia(projectId.value, item.id)
    notice.value = '已删除素材'
    await loadProject()
    void store.loadProjects()
  } catch (caught) {
    localError.value = caught instanceof Error ? caught.message : '删除素材失败'
  } finally {
    deletingId.value = ''
  }
}

function goProjects() {
  void router.push({ name: 'projects' })
}

function goAnalysis() {
  void router.push({ name: 'project-analysis', params: { projectId: projectId.value } })
}

function goEditor() {
  void router.push({ name: 'project-editor', params: { projectId: projectId.value } })
}
</script>

<template>
  <div class="android-page workbench">
    <div class="android-page-head">
      <button type="button" class="android-back" @click="goProjects">← 项目</button>
      <div>
        <h1 class="android-title">{{ project?.name || '项目素材' }}</h1>
        <p class="android-subtitle">本地 SQLite 项目 · 相册导入视频/图片 · P17 新增版本与检查点（命名版本/检查点创建与列表、草稿/正式快照来源切换、二次确认恢复并自动备份当前状态、最近变更摘要），沿用录音与配音、基础编辑长尾、导出增强、变换关键帧、贴纸/图片叠加、可编辑工作台、AI 剪辑、滤镜、文字样式、变速曲线、音频增强、预览与 720p 导出</p>
      </div>
    </div>

    <div v-if="needsKey" class="android-banner">
      <span>尚未配置模型 API Key：本地建项目、导入、播放可用；素材分析与检索将在配置后启用。</span>
      <RouterLink to="/settings">去设置</RouterLink>
    </div>
    <div v-else-if="settings && !settingsHintFailed" class="android-banner is-success">
      <span>已配置 {{ configuredCount }}/{{ settings.purposes.length }} 个模型用途；素材分析、检索与 AI 导演/剪辑时间线已接入。</span>
      <RouterLink to="/settings">模型设置</RouterLink>
    </div>

    <div v-if="loading && !project" class="android-card loading-card">
      <div class="android-spinner"></div>
      <span>正在读取项目…</span>
    </div>

    <div v-else-if="error && !project" class="android-card">
      <p class="android-error">{{ error }}</p>
      <div class="android-actions">
        <button type="button" class="android-btn android-btn--primary" @click="refreshAll">重试</button>
        <button type="button" class="android-btn" @click="goProjects">返回项目列表</button>
      </div>
    </div>

    <template v-else-if="project">
      <section class="android-card">
        <div class="section-head">
          <div>
            <h2 class="android-card-title">素材（{{ media.length }}）</h2>
            <p class="android-card-desc">支持一次选多个视频/图片。文件保存在应用私有项目目录，不依赖服务器。</p>
          </div>
          <div class="head-actions">
            <button type="button" class="android-btn" @click="goAnalysis">素材分析</button>
            <button type="button" class="android-btn android-btn--accent" :disabled="store.uploading" @click="pickFiles">
              {{ store.uploading ? '导入中…' : '＋ 导入' }}
            </button>
          </div>
        </div>

        <input
          ref="fileInput"
          class="file-input"
          type="file"
          accept="video/*,image/*,.mp4,.mov,.mkv,.webm,.m4v,.3gp,.jpg,.jpeg,.png,.webp,.gif,.heic,.heif"
          multiple
          @change="onFilesSelected"
        />

        <div v-if="store.uploading" class="upload-progress">
          <div class="upload-progress-bar"><span :style="{ width: store.uploadProgress + '%' }"></span></div>
          <p class="android-note">{{ store.uploadCurrentName || '准备导入…' }} · {{ store.uploadProgress }}%</p>
        </div>

        <p v-if="localError" class="android-error">{{ localError }}</p>
        <p v-if="notice" class="android-success">{{ notice }}</p>

        <div v-if="!media.length" class="android-empty empty-block">
          <p class="android-empty-title">还没有素材</p>
          <p class="android-empty-desc">
            从系统相册选择视频或图片开始。已支持本地抽帧/VAD 分析、语义检索与 AI 导演/剪辑；预览与导出在 P4 接入。
          </p>
          <button type="button" class="android-btn android-btn--primary" @click="pickFiles">
            从相册导入视频/图片
          </button>
        </div>

        <div v-else class="media-grid">
          <article v-for="item in media" :key="item.id" class="media-card">
            <div class="media-thumb">
              <img
                v-if="!broken[item.id] && item.file_type === 'image'"
                :src="mediaUrl(item)"
                :alt="item.file_name"
                loading="lazy"
                @error="broken[item.id] = true"
              />
              <video
                v-else-if="!broken[item.id]"
                :src="mediaUrl(item) + '#t=0.1'"
                muted
                playsinline
                preload="metadata"
                @error="broken[item.id] = true"
              ></video>
              <div v-else class="media-fallback">{{ typeLabel(item) }}</div>
              <span class="media-kind">{{ typeLabel(item) }}</span>
            </div>
            <div class="media-meta">
              <p class="media-name">{{ item.file_name }}</p>
              <p class="media-size">{{ formatSize(item.file_size) }}</p>
            </div>
            <button
              type="button"
              class="android-btn android-btn--sm android-btn--danger media-delete"
              :disabled="deletingId === item.id"
              @click="removeMedia(item)"
            >
              {{ deletingId === item.id ? '删除中…' : '删除' }}
            </button>
          </article>
        </div>
      </section>

      <section class="android-card next-card">
        <h2 class="android-card-title">下一步</h2>
        <p class="android-card-desc">
          已接入抽帧/场景切分、Silero VAD、云端 ASR/视觉、本地向量检索与导演/剪辑 Agent 时间线；P4 接入预览与 720p 导出。
        </p>
        <div class="android-actions next-actions">
          <button type="button" class="android-btn android-btn--primary" @click="goAnalysis">去分析素材</button>
          <button type="button" class="android-btn" @click="goEditor">进入 AI 剪辑</button>
          <RouterLink class="android-btn" to="/settings">模型设置</RouterLink>
        </div>
      </section>
    </template>
  </div>
</template>

<style scoped>
.workbench {
  max-width: 860px;
  margin: 0 auto;
}

.loading-card {
  display: flex;
  align-items: center;
  gap: 10px;
  color: var(--android-muted);
  font-size: 13px;
}

.section-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
}

.section-head .android-btn {
  flex: none;
}

.head-actions {
  display: flex;
  flex: none;
  gap: 8px;
}

.file-input {
  position: absolute;
  width: 1px;
  height: 1px;
  opacity: 0;
  pointer-events: none;
}

.upload-progress {
  margin-top: 12px;
}

.upload-progress-bar {
  height: 6px;
  border-radius: 999px;
  background: rgba(40, 32, 20, 0.08);
  overflow: hidden;
}

.upload-progress-bar span {
  display: block;
  height: 100%;
  border-radius: inherit;
  background: #c88a3d;
  transition: width 0.2s ease;
}

.empty-block {
  margin-top: 14px;
}

.media-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
  margin-top: 14px;
}

.media-card {
  display: flex;
  flex-direction: column;
  min-width: 0;
  border: 1px solid var(--android-line);
  border-radius: 14px;
  overflow: hidden;
  background: #fffdf9;
}

.media-thumb {
  position: relative;
  aspect-ratio: 1 / 1;
  background: #e7dfd0;
  overflow: hidden;
}

.media-thumb img,
.media-thumb video {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}

.media-fallback {
  width: 100%;
  height: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
  color: #7d7465;
  font-size: 12px;
  font-weight: 600;
}

.media-kind {
  position: absolute;
  left: 7px;
  top: 7px;
  padding: 2px 7px;
  border-radius: 999px;
  background: rgba(22, 19, 15, 0.72);
  color: #f4ead9;
  font-size: 10px;
  font-weight: 600;
}

.media-meta {
  padding: 9px 9px 2px;
  min-width: 0;
}

.media-name {
  margin: 0;
  font-size: 12px;
  font-weight: 600;
  line-height: 1.45;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.media-size {
  margin: 2px 0 0;
  color: var(--android-muted);
  font-size: 11px;
}

.media-delete {
  margin: 8px 9px 9px;
  align-self: flex-start;
}

.next-card {
  margin-top: 12px;
}

.next-actions {
  margin-top: 10px;
}

@media (min-width: 620px) {
  .media-grid {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}
</style>
