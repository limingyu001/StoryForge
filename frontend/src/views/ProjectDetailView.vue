<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage, type UploadFile } from 'element-plus'
import {
  ArrowLeft,
  Clock,
  CopyDocument,
  Film,
  Lock,
  MagicStick,
  Upload,
  UploadFilled,
  VideoPlay,
} from '@element-plus/icons-vue'

import { extractErrorMessage } from '@/api/client'
import { getMediaContentUrl } from '@/api/projects'
import StatusBadge from '@/components/StatusBadge.vue'
import { useProjectStore } from '@/stores/projects'
import { STATUS_META, type ProjectStatus } from '@/types/project'
import {
  formatBytes,
  formatDateTime,
  formatFileExtension,
  formatShortDate,
  getPrimaryVideo,
  getProjectMediaCount,
  getProjectMediaSize,
} from '@/utils/format'
import { validateVideoFile, VIDEO_ACCEPT } from '@/utils/upload'

type PreviewMode = 'source' | 'render'
type PipelineState = 'done' | 'current' | 'idle'

interface PipelineStep {
  code: string
  title: string
  description: string
  state: PipelineState
  tag?: string
}

const STATUS_ORDER: ProjectStatus[] = [
  'created',
  'uploaded',
  'analyzing',
  'editing',
  'rendering',
  'completed',
]

const promptIdeas = ['60 秒电影感预告', '保留对白，压缩节奏', '突出情绪高光与卡点']

const analysisSlots = [
  { label: '镜头切分', code: 'SHOT MAP', bars: [58, 34, 72] },
  { label: '台词转写', code: 'TRANSCRIPT', bars: [74, 48, 61] },
  { label: '情绪曲线', code: 'EMOTION ARC', bars: [42, 68, 51] },
]

const store = useProjectStore()
const route = useRoute()

const projectId = computed(() => String(route.params.projectId ?? ''))
const project = computed(() => {
  const current = store.currentProject
  return current && current.id === projectId.value ? current : null
})

const previewMode = ref<PreviewMode>('source')
const selectedMediaId = ref('')
const agentPrompt = ref('')
const playbackError = ref('')

watch(
  projectId,
  async (id) => {
    if (!id) return
    previewMode.value = 'source'
    selectedMediaId.value = ''
    playbackError.value = ''
    agentPrompt.value = ''

    const loaded = await store.loadProject(id)
    if (!loaded) return
    selectedMediaId.value = getPrimaryVideo(loaded)?.id ?? ''
  },
  { immediate: true },
)

watch(selectedMediaId, () => {
  playbackError.value = ''
})

const mediaCount = computed(() =>
  project.value ? getProjectMediaCount(project.value) : 0,
)
const totalSize = computed(() =>
  project.value ? getProjectMediaSize(project.value) : 0,
)
const selectedMedia = computed(() => {
  if (!project.value) return undefined
  return (
    project.value.media_files.find((media) => media.id === selectedMediaId.value) ??
    getPrimaryVideo(project.value)
  )
})
const videoUrl = computed(() => {
  if (!project.value || !selectedMedia.value) return ''
  return getMediaContentUrl(project.value.id, selectedMedia.value.id)
})
const projectCode = computed(() => {
  if (!project.value) return '—'
  return project.value.id.replace(/^project_/, '').slice(-6).toUpperCase()
})
const statusHint = computed(() =>
  project.value ? STATUS_META[project.value.status].hint : '',
)
const pipelineSteps = computed<PipelineStep[]>(() => {
  if (!project.value) return []

  const statusIndex = STATUS_ORDER.indexOf(project.value.status)
  const hasSource = project.value.media_files.length > 0
  const futureTag = '待接入'

  return [
    {
      code: '01',
      title: '素材入库',
      description: '原始视频写入独立项目目录',
      state: hasSource ? 'done' : 'current',
    },
    {
      code: '02',
      title: '内容分析',
      description: '镜头、台词与情绪节奏',
      state: statusIndex > 2 ? 'done' : statusIndex === 2 ? 'current' : 'idle',
      tag: statusIndex < 2 ? futureTag : undefined,
    },
    {
      code: '03',
      title: '剪辑规划',
      description: '故事结构、字幕与声音方案',
      state: statusIndex > 3 ? 'done' : statusIndex === 3 ? 'current' : 'idle',
      tag: statusIndex < 3 ? futureTag : undefined,
    },
    {
      code: '04',
      title: '渲染输出',
      description: '由执行器生成最终成片',
      state: statusIndex > 4 ? 'done' : statusIndex === 4 ? 'current' : 'idle',
      tag: statusIndex < 4 ? futureTag : undefined,
    },
  ]
})

async function handleUpload(uploadFile: UploadFile) {
  const raw = uploadFile.raw
  if (!raw || !project.value) return

  const error = validateVideoFile(raw)
  if (error) {
    ElMessage.error(error)
    return
  }

  try {
    const media = await store.uploadVideo(project.value.id, raw)
    selectedMediaId.value = media.id
    previewMode.value = 'source'
    ElMessage.success('视频已上传并写入 source 目录')
  } catch (uploadError) {
    ElMessage.error(extractErrorMessage(uploadError))
  }
}

function selectMedia(mediaId: string) {
  selectedMediaId.value = mediaId
  previewMode.value = 'source'
}

function handleVideoError() {
  playbackError.value = '当前浏览器无法播放此视频编码，请尝试使用 MP4 (H.264)。'
}

async function copyProjectId() {
  if (!project.value) return
  try {
    await navigator.clipboard.writeText(project.value.id)
    ElMessage.success('项目 ID 已复制')
  } catch {
    ElMessage.error('复制失败，请手动选择项目 ID')
  }
}

function usePrompt(prompt: string) {
  agentPrompt.value = prompt
}

function previewAgentLaunch() {
  if (!agentPrompt.value.trim()) return
  ElMessage.info('导演 Agent 尚未接入。需求入口与项目上下文已预留，将在下一阶段启用。')
}

function retryLoad() {
  if (projectId.value) {
    void store.loadProject(projectId.value)
  }
}
</script>

<template>
  <div class="detail-view">
    <!-- Loading -->
    <div v-if="store.loadingProject" class="detail-skeleton" aria-label="正在加载项目">
      <span class="skeleton-block skeleton-back"></span>
      <span class="skeleton-block skeleton-eyebrow"></span>
      <span class="skeleton-block skeleton-title"></span>
      <div class="skeleton-grid">
        <span class="skeleton-block skeleton-panel skeleton-panel--large"></span>
        <div class="skeleton-side">
          <span class="skeleton-block skeleton-panel"></span>
          <span class="skeleton-block skeleton-panel skeleton-panel--tall"></span>
        </div>
      </div>
    </div>

    <!-- Load error -->
    <section v-else-if="!project" class="error-state">
      <span class="error-code">PROJECT / LOST</span>
      <h1>项目无法打开</h1>
      <p>{{ store.detailError || '没有找到这个项目，或后端服务暂时不可用。' }}</p>
      <div class="error-actions">
        <el-button type="primary" @click="retryLoad">重新加载</el-button>
        <RouterLink to="/" custom v-slot="{ navigate }">
          <el-button @click="navigate">返回工作台</el-button>
        </RouterLink>
      </div>
    </section>

    <!-- Project workspace -->
    <template v-else>
      <RouterLink to="/" class="back-link">
        <el-icon><ArrowLeft /></el-icon>
        项目列表
      </RouterLink>

      <header class="project-hero">
        <span class="hero-ghost" aria-hidden="true">{{ projectCode }}</span>

        <div class="hero-copy">
          <p class="eyebrow">Project / {{ projectCode }}</p>
          <div class="title-row">
            <h1>{{ project.name }}</h1>
            <StatusBadge :status="project.status" />
          </div>
          <div class="hero-meta">
            <span class="meta-item">
              <el-icon><Clock /></el-icon>
              {{ formatDateTime(project.created_at) }}
            </span>
            <span class="meta-divider" aria-hidden="true"></span>
            <span>{{ mediaCount }} 个素材</span>
            <span class="meta-divider" aria-hidden="true"></span>
            <span>{{ formatBytes(totalSize) }}</span>
          </div>
          <p class="status-hint">{{ statusHint }}</p>
        </div>

        <div class="hero-actions">
          <el-upload
            class="upload-action"
            :auto-upload="false"
            :show-file-list="false"
            :accept="VIDEO_ACCEPT"
            :disabled="store.uploading"
            :on-change="handleUpload"
          >
            <el-button type="primary" :loading="store.uploading">
              <el-icon><Upload /></el-icon>
              上传视频
            </el-button>
          </el-upload>
          <el-button class="ghost-button" @click="copyProjectId">
            <el-icon><CopyDocument /></el-icon>
            项目 ID
          </el-button>
        </div>
      </header>

      <div class="detail-grid">
        <div class="primary-column">
          <section class="preview-panel">
            <div class="preview-head">
              <div class="preview-tabs" role="tablist" aria-label="预览模式">
                <button
                  type="button"
                  class="preview-tab"
                  :class="{ 'preview-tab--active': previewMode === 'source' }"
                  role="tab"
                  :aria-selected="previewMode === 'source'"
                  @click="previewMode = 'source'"
                >
                  原始素材
                </button>
                <button
                  type="button"
                  class="preview-tab"
                  :class="{ 'preview-tab--active': previewMode === 'render' }"
                  role="tab"
                  :aria-selected="previewMode === 'render'"
                  @click="previewMode = 'render'"
                >
                  成片预览
                  <span class="tab-lock">LOCK</span>
                </button>
              </div>

              <div class="preview-tools">
                <el-select
                  v-if="project.media_files.length > 1"
                  v-model="selectedMediaId"
                  class="source-select"
                  size="small"
                  placeholder="选择素材"
                >
                  <el-option
                    v-for="media in project.media_files"
                    :key="media.id"
                    :label="media.file_name"
                    :value="media.id"
                  />
                </el-select>
                <span class="source-count">{{ String(mediaCount).padStart(2, '0') }} FILES</span>
              </div>
            </div>

            <div v-if="store.uploading" class="upload-strip">
              <div class="upload-strip-copy">
                <span>正在写入 source /</span>
                <span>{{ store.uploadProgress }}%</span>
              </div>
              <el-progress
                :percentage="store.uploadProgress"
                :show-text="false"
                :stroke-width="2"
                color="#ed8b55"
              />
            </div>

            <div v-if="previewMode === 'source'" class="video-stage">
              <video
                v-if="selectedMedia && videoUrl"
                :key="videoUrl"
                class="video-player"
                :src="videoUrl"
                controls
                preload="metadata"
                playsinline
                @error="handleVideoError"
              ></video>

              <div v-else class="preview-empty">
                <span class="empty-icon">
                  <el-icon :size="24"><UploadFilled /></el-icon>
                </span>
                <p class="eyebrow eyebrow--plain">Source required</p>
                <h3>还没有原始素材</h3>
                <p>上传一段视频，让这个项目真正开始。</p>
                <el-upload
                  :auto-upload="false"
                  :show-file-list="false"
                  :accept="VIDEO_ACCEPT"
                  :disabled="store.uploading"
                  :on-change="handleUpload"
                >
                  <el-button type="primary" :loading="store.uploading">
                    <el-icon><Upload /></el-icon>
                    选择视频
                  </el-button>
                </el-upload>
              </div>

              <span class="stage-tag">SRC / {{ projectCode }}</span>
              <span class="stage-tag stage-tag--right">CONTROLLED STREAM</span>

              <div v-if="playbackError" class="playback-error">{{ playbackError }}</div>
            </div>

            <div v-else class="render-stage">
              <span class="render-orbit" aria-hidden="true"></span>
              <span class="render-icon">
                <el-icon :size="25"><VideoPlay /></el-icon>
              </span>
              <p class="eyebrow eyebrow--plain">Render output</p>
              <h3>成片将在这里出现</h3>
              <p>执行器尚未接入。渲染完成后，成片会通过同一受控接口在此预览。</p>
              <span class="render-lock">
                <el-icon><Lock /></el-icon>
                LOCKED / PHASE 02
              </span>
            </div>

            <div class="preview-foot">
              <template v-if="selectedMedia">
                <span class="foot-label">SOURCE</span>
                <span class="foot-name" :title="selectedMedia.file_name">
                  {{ selectedMedia.file_name }}
                </span>
                <span class="foot-size">{{ formatBytes(selectedMedia.file_size) }}</span>
              </template>
              <span v-else class="foot-empty">等待素材入库</span>
              <span class="foot-hosted">通过后端流式读取</span>
            </div>
          </section>

          <section class="analysis-panel">
            <div class="panel-head">
              <div>
                <span class="panel-kicker">Analysis</span>
                <h2>内容分析</h2>
              </div>
              <span class="panel-code">ANALYSIS / RESERVED</span>
            </div>

            <div class="analysis-body">
              <div class="analysis-intro">
                <span class="analysis-icon">
                  <el-icon :size="22"><MagicStick /></el-icon>
                </span>
                <div>
                  <h3>等待导演 Agent</h3>
                  <p>
                    分析结果将写入项目独立的 analysis 目录。镜头切分、台词转写和情绪节奏会在这里汇成故事线。
                  </p>
                </div>
                <span class="pending-tag">PENDING</span>
              </div>

              <div class="analysis-slots">
                <div
                  v-for="slot in analysisSlots"
                  :key="slot.code"
                  class="analysis-slot"
                >
                  <div class="slot-head">
                    <span>{{ slot.label }}</span>
                    <span>{{ slot.code }}</span>
                  </div>
                  <div class="slot-bars" aria-hidden="true">
                    <span
                      v-for="(width, barIndex) in slot.bars"
                      :key="barIndex"
                      :style="{ width: `${width}%` }"
                    ></span>
                  </div>
                </div>
              </div>
            </div>

            <div class="analysis-foot">
              <el-icon><Lock /></el-icon>
              分析算法尚未接入 · 文件位置已经预留
            </div>
          </section>
        </div>

        <aside class="side-column">
          <section class="info-panel">
            <div class="panel-head">
              <div>
                <span class="panel-kicker">Metadata</span>
                <h2>项目信息</h2>
              </div>
              <span class="panel-code">PROJECT META</span>
            </div>

            <dl class="info-list">
              <div class="info-row">
                <dt>状态</dt>
                <dd><StatusBadge :status="project.status" /></dd>
              </div>
              <div class="info-row">
                <dt>创建时间</dt>
                <dd>{{ formatDateTime(project.created_at) }}</dd>
              </div>
              <div class="info-row">
                <dt>最后更新</dt>
                <dd>{{ formatDateTime(project.updated_at) }}</dd>
              </div>
              <div class="info-row">
                <dt>项目 ID</dt>
                <dd class="id-cell">
                  <code :title="project.id">{{ project.id }}</code>
                  <button
                    type="button"
                    class="copy-id"
                    aria-label="复制项目 ID"
                    @click="copyProjectId"
                  >
                    <el-icon><CopyDocument /></el-icon>
                  </button>
                </dd>
              </div>
              <div class="info-row">
                <dt>素材目录</dt>
                <dd class="mono-text">source / · {{ mediaCount }} 个文件</dd>
              </div>
            </dl>

            <div class="media-block">
              <div class="media-head">
                <span>源文件</span>
                <span>SOURCE FILES</span>
              </div>

              <div v-if="project.media_files.length" class="media-list">
                <button
                  v-for="media in project.media_files"
                  :key="media.id"
                  type="button"
                  class="media-item"
                  :class="{ 'media-item--active': media.id === selectedMediaId }"
                  :aria-pressed="media.id === selectedMediaId"
                  @click="selectMedia(media.id)"
                >
                  <span class="media-badge">{{ formatFileExtension(media.file_name) }}</span>
                  <span class="media-copy">
                    <strong :title="media.file_name">{{ media.file_name }}</strong>
                    <span>{{ formatBytes(media.file_size) }} · {{ formatShortDate(media.created_at) }}</span>
                  </span>
                  <span v-if="media.id === selectedMediaId" class="media-live">预览中</span>
                  <el-icon v-else class="media-film"><Film /></el-icon>
                </button>
              </div>
              <p v-else class="media-empty">尚未上传任何素材</p>
            </div>

            <p class="info-foot">
              文件由后端存储服务托管，前端不会直接访问服务器文件系统。
            </p>
          </section>

          <section class="pipeline-panel">
            <div class="panel-head">
              <div>
                <span class="panel-kicker">Workflow</span>
                <h2>剪辑流程</h2>
              </div>
              <span class="panel-code">PIPELINE</span>
            </div>

            <div class="pipeline">
              <div
                v-for="(step, index) in pipelineSteps"
                :key="step.code"
                class="pipeline-step"
                :class="`pipeline-step--${step.state}`"
              >
                <div class="step-rail">
                  <span class="step-dot">{{ step.code }}</span>
                  <span v-if="index < pipelineSteps.length - 1" class="step-line"></span>
                </div>
                <div class="step-copy">
                  <div class="step-title">
                    <h3>{{ step.title }}</h3>
                    <span v-if="step.tag" class="step-tag">{{ step.tag }}</span>
                  </div>
                  <p>{{ step.description }}</p>
                </div>
              </div>
            </div>

            <div class="pipeline-note">
              <el-icon><Lock /></el-icon>
              分析、剪辑与渲染将在 Agent 接入后启用
            </div>
          </section>

          <section class="agent-panel">
            <div class="agent-head">
              <span class="agent-icon">
                <el-icon :size="19"><MagicStick /></el-icon>
              </span>
              <div>
                <span class="panel-kicker">Director Agent</span>
                <h2>导演 Agent</h2>
              </div>
              <span class="agent-state">
                <span class="agent-signal" aria-hidden="true"></span>
                未接入
              </span>
            </div>

            <p class="agent-desc">
              描述你想要的节奏、情绪或成片方向。入口已经预留，Agent 工作流将在下一阶段接入。
            </p>

            <div class="prompt-ideas">
              <button
                v-for="idea in promptIdeas"
                :key="idea"
                type="button"
                class="prompt-idea"
                @click="usePrompt(idea)"
              >
                {{ idea }}
              </button>
            </div>

            <el-input
              v-model="agentPrompt"
              class="agent-input"
              type="textarea"
              :rows="4"
              maxlength="500"
              resize="none"
              placeholder="例如：把素材剪成 60 秒电影感预告，保留对白，节奏由慢到快…"
            />

            <div class="agent-actions">
              <span class="prompt-count">{{ agentPrompt.length }} / 500</span>
              <el-button
                type="primary"
                class="agent-launch"
                :disabled="!agentPrompt.trim()"
                @click="previewAgentLaunch"
              >
                <el-icon><MagicStick /></el-icon>
                启动导演 Agent
              </el-button>
            </div>

            <div class="agent-context">
              <span>CONTEXT</span>
              <code>project_id</code>
              <span class="context-value" :title="project.id">{{ project.id }}</span>
            </div>
          </section>
        </aside>
      </div>

      <footer class="detail-footer">
        <span>STORYFORGE / PROJECT SPACE</span>
        <span>{{ projectCode }} · {{ formatDateTime(project.updated_at) }}</span>
      </footer>
    </template>
  </div>
</template>

<style scoped>
.detail-view {
  min-height: calc(100vh - 110px);
}

/* --- Header -------------------------------------------------------------- */

.back-link {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  margin-bottom: 27px;
  color: var(--muted);
  font-family: var(--font-mono);
  font-size: 9px;
  letter-spacing: 0.06em;
  transition: color 160ms ease;
}

.back-link:hover {
  color: var(--ember);
}

.project-hero {
  position: relative;
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 34px;
  margin-bottom: 30px;
  padding-bottom: 28px;
  border-bottom: 1px solid var(--line);
}

.hero-ghost {
  position: absolute;
  right: 0;
  bottom: 16px;
  color: rgba(255, 255, 255, 0.022);
  font-family: var(--font-display);
  font-size: 128px;
  font-weight: 700;
  letter-spacing: -0.06em;
  line-height: 0.8;
  pointer-events: none;
  user-select: none;
}

.hero-copy {
  position: relative;
  z-index: 1;
  min-width: 0;
}

.title-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 14px;
  margin-top: 10px;
}

.title-row h1 {
  font-family: var(--font-display);
  font-size: clamp(34px, 4.4vw, 56px);
  font-weight: 600;
  letter-spacing: -0.035em;
  line-height: 1.1;
}

.hero-meta {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  margin-top: 15px;
  color: var(--muted);
  font-family: var(--font-mono);
  font-size: 9px;
  letter-spacing: 0.03em;
}

.meta-item {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}

.meta-divider {
  width: 2px;
  height: 2px;
  border-radius: 50%;
  background: var(--faint);
}

.status-hint {
  margin-top: 8px;
  color: var(--faint);
  font-size: 11px;
}

.hero-actions {
  position: relative;
  z-index: 1;
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 8px;
  padding-bottom: 20px;
}

.upload-action {
  display: inline-flex;
}

.upload-action :deep(.el-upload) {
  display: inline-flex;
}

.ghost-button {
  border-color: var(--line);
  color: var(--text-soft);
  background: rgba(255, 255, 255, 0.02);
}

.ghost-button:hover {
  border-color: var(--line-strong);
  color: var(--text);
  background: rgba(255, 255, 255, 0.04);
}

/* --- Grid ---------------------------------------------------------------- */

.detail-grid {
  display: grid;
  align-items: start;
  gap: 22px;
  grid-template-columns: minmax(0, 1.58fr) minmax(320px, 0.82fr);
}

.primary-column,
.side-column {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 22px;
}

/* --- Preview ------------------------------------------------------------- */

.preview-panel {
  overflow: hidden;
  border: 1px solid var(--line);
  border-radius: var(--radius-xl);
  background: var(--panel);
}

.preview-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 13px 16px;
  border-bottom: 1px solid var(--line);
}

.preview-tabs {
  display: flex;
  gap: 2px;
  padding: 3px;
  border: 1px solid var(--line);
  border-radius: 9px;
  background: rgba(0, 0, 0, 0.16);
}

.preview-tab {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  height: 28px;
  padding: 0 11px;
  border: 0;
  border-radius: 6px;
  color: var(--muted);
  font-size: 11px;
  font-weight: 500;
  cursor: pointer;
  background: transparent;
  transition:
    color 160ms ease,
    background 160ms ease;
}

.preview-tab:hover {
  color: var(--text-soft);
}

.preview-tab--active {
  color: var(--text);
  background: rgba(255, 255, 255, 0.065);
}

.tab-lock {
  padding: 1px 4px;
  border: 1px solid var(--line);
  border-radius: 3px;
  color: var(--faint);
  font-family: var(--font-mono);
  font-size: 6px;
  letter-spacing: 0.06em;
}

.preview-tools {
  display: flex;
  align-items: center;
  gap: 11px;
}

.source-select {
  width: 150px;
}

.source-select :deep(.el-select__wrapper) {
  min-height: 29px;
  border-radius: 7px;
  background: rgba(255, 255, 255, 0.025);
  box-shadow: 0 0 0 1px var(--line) inset;
}

.source-select :deep(.el-select__placeholder) {
  font-family: var(--font-mono);
  font-size: 9px;
}

.source-count {
  margin-left: auto;
  color: var(--faint);
  font-family: var(--font-mono);
  font-size: 8px;
  letter-spacing: 0.08em;
}

.upload-strip {
  padding: 10px 17px 8px;
  border-bottom: 1px solid var(--line);
  background: rgba(237, 139, 85, 0.035);
}

.upload-strip-copy {
  display: flex;
  justify-content: space-between;
  margin-bottom: 6px;
  color: var(--muted);
  font-family: var(--font-mono);
  font-size: 8px;
  letter-spacing: 0.04em;
}

.upload-strip-copy span:last-child {
  color: var(--ember);
}

.upload-strip :deep(.el-progress-bar__outer) {
  background: rgba(255, 255, 255, 0.06);
}

.video-stage {
  position: relative;
  display: grid;
  overflow: hidden;
  min-height: 320px;
  aspect-ratio: 16 / 9;
  place-items: center;
  background:
    radial-gradient(ellipse at 50% 45%, rgba(255, 255, 255, 0.045), transparent 58%),
    #050608;
}

.video-player {
  width: 100%;
  height: 100%;
  object-fit: contain;
  background: #050608;
}

.stage-tag {
  position: absolute;
  top: 12px;
  left: 14px;
  color: rgba(255, 255, 255, 0.4);
  font-family: var(--font-mono);
  font-size: 7px;
  letter-spacing: 0.11em;
  pointer-events: none;
}

.stage-tag--right {
  right: 14px;
  left: auto;
}

.playback-error {
  position: absolute;
  right: 16px;
  bottom: 16px;
  left: 16px;
  padding: 9px 12px;
  border: 1px solid rgba(222, 123, 112, 0.24);
  border-radius: 8px;
  color: #e2a59e;
  font-size: 11px;
  text-align: center;
  background: rgba(22, 10, 10, 0.8);
  backdrop-filter: blur(8px);
}

.preview-empty {
  display: flex;
  align-items: center;
  flex-direction: column;
  padding: 42px 24px;
  text-align: center;
}

.empty-icon {
  display: grid;
  width: 56px;
  height: 56px;
  margin-bottom: 17px;
  place-items: center;
  border: 1px solid rgba(237, 139, 85, 0.24);
  border-radius: 50%;
  color: var(--ember);
  background: rgba(237, 139, 85, 0.07);
}

.preview-empty h3 {
  margin-top: 9px;
  font-family: var(--font-display);
  font-size: 23px;
  font-weight: 600;
  letter-spacing: -0.02em;
}

.preview-empty > p:not(.eyebrow) {
  margin: 7px 0 19px;
  color: var(--muted);
  font-size: 12px;
}

.render-stage {
  position: relative;
  display: flex;
  overflow: hidden;
  min-height: 320px;
  align-items: center;
  flex-direction: column;
  justify-content: center;
  aspect-ratio: 16 / 9;
  padding: 36px 24px;
  text-align: center;
  background:
    linear-gradient(180deg, rgba(255, 255, 255, 0.016), transparent),
    repeating-linear-gradient(
      90deg,
      transparent 0,
      transparent 42px,
      rgba(255, 255, 255, 0.018) 42px,
      rgba(255, 255, 255, 0.018) 43px
    ),
    #080a0d;
}

.render-orbit {
  position: absolute;
  width: 300px;
  height: 300px;
  border: 1px solid rgba(255, 255, 255, 0.05);
  border-radius: 50%;
  box-shadow:
    0 0 0 40px rgba(255, 255, 255, 0.012),
    0 0 0 92px rgba(255, 255, 255, 0.008);
}

.render-icon {
  position: relative;
  display: grid;
  width: 54px;
  height: 54px;
  margin-bottom: 17px;
  place-items: center;
  border: 1px solid var(--line-strong);
  border-radius: 50%;
  color: var(--muted);
  background: rgba(255, 255, 255, 0.025);
}

.render-stage h3 {
  position: relative;
  margin-top: 9px;
  font-family: var(--font-display);
  font-size: 23px;
  font-weight: 600;
  letter-spacing: -0.02em;
}

.render-stage > p:not(.eyebrow) {
  position: relative;
  max-width: 380px;
  margin-top: 7px;
  color: var(--muted);
  font-size: 11px;
  line-height: 1.7;
}

.render-lock {
  position: relative;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  margin-top: 17px;
  padding: 4px 8px;
  border: 1px solid var(--line);
  border-radius: 5px;
  color: var(--faint);
  font-family: var(--font-mono);
  font-size: 7px;
  letter-spacing: 0.07em;
}

.preview-foot {
  display: flex;
  min-height: 40px;
  align-items: center;
  gap: 10px;
  padding: 0 17px;
  border-top: 1px solid var(--line);
  color: var(--muted);
  font-family: var(--font-mono);
  font-size: 8px;
  letter-spacing: 0.02em;
}

.foot-label {
  color: var(--faint);
  font-size: 7px;
  letter-spacing: 0.1em;
}

.foot-name {
  max-width: 54%;
  overflow: hidden;
  color: var(--text-soft);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.foot-size {
  color: var(--faint);
}

.foot-hosted {
  margin-left: auto;
  color: #484b51;
}

.foot-empty {
  color: var(--faint);
}

/* --- Analysis ------------------------------------------------------------ */

.analysis-panel,
.info-panel,
.pipeline-panel,
.agent-panel {
  border: 1px solid var(--line);
  border-radius: var(--radius-xl);
  background:
    linear-gradient(180deg, rgba(255, 255, 255, 0.018), transparent 110px),
    var(--panel);
}

.panel-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  padding: 18px 20px 15px;
  border-bottom: 1px solid var(--line);
}

.panel-kicker {
  display: block;
  margin-bottom: 4px;
  color: var(--faint);
  font-family: var(--font-mono);
  font-size: 7px;
  letter-spacing: 0.13em;
  text-transform: uppercase;
}

.panel-head h2,
.agent-head h2 {
  font-family: var(--font-display);
  font-size: 18px;
  font-weight: 600;
  letter-spacing: -0.01em;
  line-height: 1.3;
}

.panel-code {
  color: #464951;
  font-family: var(--font-mono);
  font-size: 7px;
  letter-spacing: 0.08em;
}

.analysis-body {
  display: grid;
  gap: 26px;
  padding: 20px;
  grid-template-columns: minmax(0, 0.9fr) minmax(0, 1.1fr);
}

.analysis-intro {
  display: flex;
  align-items: flex-start;
  gap: 13px;
}

.analysis-icon {
  display: grid;
  width: 42px;
  height: 42px;
  flex: 0 0 auto;
  place-items: center;
  border: 1px solid rgba(237, 139, 85, 0.18);
  border-radius: 11px;
  color: var(--ember);
  background: rgba(237, 139, 85, 0.06);
}

.analysis-intro h3 {
  color: var(--text-soft);
  font-size: 13px;
  font-weight: 600;
}

.analysis-intro p {
  margin-top: 5px;
  color: var(--muted);
  font-size: 11px;
  line-height: 1.7;
}

.pending-tag {
  margin-left: auto;
  color: var(--faint);
  font-family: var(--font-mono);
  font-size: 7px;
  letter-spacing: 0.08em;
}

.analysis-slots {
  display: flex;
  flex-direction: column;
  gap: 11px;
}

.analysis-slot {
  padding: 9px 11px;
  border: 1px solid rgba(255, 255, 255, 0.055);
  border-radius: 8px;
  background: rgba(0, 0, 0, 0.12);
}

.slot-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 7px;
  color: var(--faint);
  font-family: var(--font-mono);
  font-size: 7px;
  letter-spacing: 0.05em;
}

.slot-head span:first-child {
  color: var(--muted);
  font-family: var(--font-body);
  font-size: 9px;
}

.slot-bars {
  display: flex;
  gap: 4px;
}

.slot-bars span {
  height: 3px;
  border-radius: 2px;
  background: rgba(255, 255, 255, 0.06);
}

.analysis-foot {
  display: flex;
  align-items: center;
  gap: 7px;
  padding: 10px 20px 12px;
  border-top: 1px solid var(--line);
  color: var(--faint);
  font-family: var(--font-mono);
  font-size: 8px;
  letter-spacing: 0.02em;
}

/* --- Metadata ------------------------------------------------------------ */

.info-list {
  display: flex;
  flex-direction: column;
  margin: 0;
  padding: 8px 20px 4px;
}

.info-row {
  display: grid;
  align-items: center;
  gap: 12px;
  padding: 10px 0;
  border-bottom: 1px dashed rgba(255, 255, 255, 0.055);
  grid-template-columns: 68px minmax(0, 1fr);
}

.info-row:last-child {
  border-bottom: 0;
}

.info-row dt {
  color: var(--faint);
  font-size: 10px;
}

.info-row dd {
  min-width: 0;
  margin: 0;
  color: var(--text-soft);
  font-family: var(--font-mono);
  font-size: 9px;
  letter-spacing: 0.015em;
}

.id-cell {
  display: flex;
  align-items: center;
  gap: 5px;
}

.id-cell code {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.copy-id {
  display: grid;
  width: 23px;
  height: 23px;
  flex: 0 0 auto;
  padding: 0;
  place-items: center;
  border: 1px solid var(--line);
  border-radius: 5px;
  color: var(--faint);
  cursor: pointer;
  background: transparent;
  transition:
    color 160ms ease,
    border-color 160ms ease;
}

.copy-id:hover {
  border-color: var(--line-strong);
  color: var(--ember);
}

.mono-text {
  color: var(--muted) !important;
}

.media-block {
  margin: 3px 20px 0;
  padding-top: 12px;
  border-top: 1px solid var(--line);
}

.media-head {
  display: flex;
  justify-content: space-between;
  margin-bottom: 8px;
  color: var(--faint);
  font-family: var(--font-mono);
  font-size: 7px;
  letter-spacing: 0.08em;
}

.media-head span:first-child {
  color: var(--muted);
  font-family: var(--font-body);
  font-size: 10px;
}

.media-list {
  display: flex;
  flex-direction: column;
  gap: 5px;
  max-height: 176px;
  overflow-y: auto;
}

.media-item {
  display: flex;
  width: 100%;
  align-items: center;
  gap: 9px;
  padding: 8px;
  border: 1px solid transparent;
  border-radius: 8px;
  color: inherit;
  text-align: left;
  cursor: pointer;
  background: transparent;
  transition:
    border-color 160ms ease,
    background 160ms ease;
}

.media-item:hover {
  border-color: var(--line);
  background: rgba(255, 255, 255, 0.022);
}

.media-item--active {
  border-color: rgba(237, 139, 85, 0.2);
  background: rgba(237, 139, 85, 0.045);
}

.media-badge {
  display: grid;
  width: 36px;
  height: 33px;
  flex: 0 0 auto;
  place-items: center;
  border: 1px solid var(--line);
  border-radius: 6px;
  color: var(--muted);
  font-family: var(--font-mono);
  font-size: 6px;
  letter-spacing: 0.03em;
  background: rgba(0, 0, 0, 0.15);
}

.media-item--active .media-badge {
  border-color: rgba(237, 139, 85, 0.24);
  color: var(--ember);
}

.media-copy {
  display: flex;
  min-width: 0;
  flex: 1;
  flex-direction: column;
  gap: 2px;
}

.media-copy strong {
  overflow: hidden;
  color: var(--text-soft);
  font-size: 10px;
  font-weight: 500;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.media-copy span {
  color: var(--faint);
  font-family: var(--font-mono);
  font-size: 7px;
}

.media-live {
  flex: 0 0 auto;
  color: var(--ember);
  font-family: var(--font-mono);
  font-size: 7px;
}

.media-film {
  flex: 0 0 auto;
  color: var(--faint);
}

.media-empty {
  padding: 4px 0 11px;
  color: var(--faint);
  font-size: 10px;
}

.info-foot {
  margin: 14px 20px 0;
  padding: 11px 0 15px;
  border-top: 1px solid var(--line);
  color: var(--faint);
  font-size: 9px;
  line-height: 1.65;
}

/* --- Pipeline ------------------------------------------------------------ */

.pipeline {
  display: flex;
  flex-direction: column;
  padding: 15px 20px 3px;
}

.pipeline-step {
  display: flex;
  gap: 12px;
  min-height: 54px;
}

.step-rail {
  display: flex;
  width: 24px;
  flex: 0 0 auto;
  align-items: center;
  flex-direction: column;
}

.step-dot {
  display: grid;
  width: 24px;
  height: 24px;
  flex: 0 0 auto;
  place-items: center;
  border: 1px solid var(--line);
  border-radius: 50%;
  color: var(--faint);
  font-family: var(--font-mono);
  font-size: 7px;
  background: var(--panel);
}

.step-line {
  width: 1px;
  flex: 1;
  margin: 4px 0;
  background: var(--line);
}

.pipeline-step--done .step-dot {
  border-color: rgba(123, 189, 157, 0.32);
  color: var(--success);
  background: rgba(123, 189, 157, 0.08);
}

.pipeline-step--done .step-line {
  background: rgba(123, 189, 157, 0.24);
}

.pipeline-step--current .step-dot {
  border-color: var(--ember);
  color: #1a0e08;
  background: var(--ember);
  box-shadow: 0 0 14px rgba(237, 139, 85, 0.22);
}

.step-copy {
  padding: 2px 0 15px;
}

.step-title {
  display: flex;
  align-items: center;
  gap: 7px;
}

.step-title h3 {
  color: var(--muted);
  font-size: 11px;
  font-weight: 500;
}

.pipeline-step--done .step-title h3,
.pipeline-step--current .step-title h3 {
  color: var(--text-soft);
}

.step-copy p {
  margin-top: 2px;
  color: var(--faint);
  font-size: 9px;
}

.step-tag {
  padding: 1px 4px;
  border: 1px solid var(--line);
  border-radius: 3px;
  color: #4d5057;
  font-family: var(--font-mono);
  font-size: 6px;
  letter-spacing: 0.04em;
}

.pipeline-note {
  display: flex;
  align-items: center;
  gap: 6px;
  margin: 0 20px 15px;
  padding: 9px 10px;
  border: 1px solid rgba(255, 255, 255, 0.05);
  border-radius: 7px;
  color: var(--faint);
  font-family: var(--font-mono);
  font-size: 7px;
  letter-spacing: 0.015em;
  background: rgba(0, 0, 0, 0.12);
}

/* --- Agent --------------------------------------------------------------- */

.agent-panel {
  position: relative;
  overflow: hidden;
  padding: 18px 20px 15px;
  border-color: rgba(237, 139, 85, 0.15);
  background:
    radial-gradient(340px 180px at 104% -10%, rgba(237, 139, 85, 0.11), transparent 70%),
    linear-gradient(180deg, rgba(255, 255, 255, 0.018), transparent 110px),
    var(--panel);
}

.agent-head {
  display: flex;
  align-items: center;
  gap: 10px;
}

.agent-icon {
  display: grid;
  width: 37px;
  height: 37px;
  flex: 0 0 auto;
  place-items: center;
  border: 1px solid rgba(237, 139, 85, 0.24);
  border-radius: 10px;
  color: var(--ember);
  background: rgba(237, 139, 85, 0.08);
}

.agent-head > div {
  min-width: 0;
}

.agent-state {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  margin-left: auto;
  padding: 3px 7px;
  border: 1px solid var(--line);
  border-radius: 5px;
  color: var(--faint);
  font-family: var(--font-mono);
  font-size: 7px;
  letter-spacing: 0.04em;
}

.agent-signal {
  width: 4px;
  height: 4px;
  border-radius: 50%;
  background: var(--faint);
}

.agent-desc {
  margin-top: 13px;
  color: var(--muted);
  font-size: 10px;
  line-height: 1.7;
}

.prompt-ideas {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
  margin-top: 12px;
}

.prompt-idea {
  padding: 4px 7px;
  border: 1px solid var(--line);
  border-radius: 5px;
  color: var(--faint);
  font-size: 8px;
  cursor: pointer;
  background: rgba(255, 255, 255, 0.015);
  transition:
    color 160ms ease,
    border-color 160ms ease;
}

.prompt-idea:hover {
  border-color: rgba(237, 139, 85, 0.25);
  color: var(--text-soft);
}

.agent-input {
  margin-top: 11px;
}

.agent-input :deep(.el-textarea__inner) {
  padding: 11px 12px;
  border-radius: 9px;
  font-size: 11px;
  line-height: 1.7;
  background: rgba(0, 0, 0, 0.17);
}

.agent-actions {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-top: 9px;
}

.prompt-count {
  color: var(--faint);
  font-family: var(--font-mono);
  font-size: 7px;
}

.agent-launch {
  height: 31px;
  padding: 0 11px;
  border-radius: 7px;
  font-size: 10px;
}

.agent-context {
  display: flex;
  min-width: 0;
  align-items: center;
  gap: 6px;
  margin-top: 13px;
  padding-top: 11px;
  border-top: 1px solid var(--line);
  color: var(--faint);
  font-family: var(--font-mono);
  font-size: 7px;
  letter-spacing: 0.02em;
}

.agent-context code {
  padding: 1px 4px;
  border: 1px solid var(--line);
  border-radius: 3px;
  color: var(--muted);
  font-size: 7px;
}

.context-value {
  overflow: hidden;
  color: #4b4e55;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* --- Footer -------------------------------------------------------------- */

.detail-footer {
  display: flex;
  justify-content: space-between;
  gap: 20px;
  margin-top: 46px;
  padding-top: 17px;
  border-top: 1px solid var(--line);
  color: #46494f;
  font-family: var(--font-mono);
  font-size: 7px;
  letter-spacing: 0.08em;
}

/* --- Skeleton / error ---------------------------------------------------- */

.skeleton-block {
  display: block;
  border-radius: 8px;
  background: linear-gradient(
    90deg,
    rgba(255, 255, 255, 0.025) 25%,
    rgba(255, 255, 255, 0.055) 50%,
    rgba(255, 255, 255, 0.025) 75%
  );
  background-size: 200% 100%;
  animation: shimmer 1.8s linear infinite;
}

.skeleton-back {
  width: 80px;
  height: 10px;
  margin-bottom: 40px;
}

.skeleton-eyebrow {
  width: 120px;
  height: 9px;
  margin-bottom: 17px;
}

.skeleton-title {
  width: min(460px, 70%);
  height: 48px;
  margin-bottom: 34px;
}

.skeleton-grid {
  display: grid;
  gap: 22px;
  grid-template-columns: minmax(0, 1.58fr) minmax(320px, 0.82fr);
}

.skeleton-panel {
  height: 260px;
  border-radius: var(--radius-xl);
}

.skeleton-panel--large {
  height: 520px;
}

.skeleton-panel--tall {
  height: 380px;
}

.skeleton-side {
  display: flex;
  flex-direction: column;
  gap: 22px;
}

.error-state {
  display: flex;
  min-height: 62vh;
  align-items: center;
  flex-direction: column;
  justify-content: center;
  padding: 40px 20px;
  text-align: center;
}

.error-code {
  color: var(--ember);
  font-family: var(--font-mono);
  font-size: 9px;
  letter-spacing: 0.14em;
}

.error-state h1 {
  margin-top: 15px;
  font-family: var(--font-display);
  font-size: clamp(34px, 5vw, 54px);
  font-weight: 600;
  letter-spacing: -0.03em;
}

.error-state p {
  max-width: 430px;
  margin-top: 12px;
  color: var(--muted);
  font-size: 12px;
  line-height: 1.7;
}

.error-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 23px;
}

/* --- Responsive ---------------------------------------------------------- */

@media (max-width: 1180px) {
  .detail-grid,
  .skeleton-grid {
    grid-template-columns: minmax(0, 1.45fr) minmax(290px, 0.8fr);
  }

  .analysis-body {
    grid-template-columns: 1fr;
    gap: 18px;
  }
}

@media (max-width: 980px) {
  .detail-grid,
  .skeleton-grid {
    grid-template-columns: 1fr;
  }

  .detail-footer {
    margin-top: 34px;
  }
}

@media (max-width: 760px) {
  .project-hero {
    align-items: flex-start;
    flex-direction: column;
    gap: 20px;
  }

  .hero-ghost {
    font-size: 90px;
  }

  .hero-actions {
    width: 100%;
    padding-bottom: 0;
  }

  .preview-head {
    align-items: flex-start;
    flex-direction: column;
    gap: 10px;
  }

  .preview-tools {
    width: 100%;
    justify-content: space-between;
  }

  .source-select {
    width: min(220px, 70%);
  }

  .video-stage,
  .render-stage {
    min-height: 240px;
    aspect-ratio: 16 / 10;
  }

  .stage-tag--right {
    display: none;
  }

  .foot-name {
    max-width: 40%;
  }

  .foot-hosted {
    display: none;
  }

  .analysis-body {
    padding: 17px;
  }

  .detail-footer {
    flex-direction: column;
    gap: 5px;
  }
}

@media (max-width: 520px) {
  .back-link {
    margin-bottom: 20px;
  }

  .title-row h1 {
    font-size: 34px;
  }

  .preview-tab {
    padding: 0 9px;
    font-size: 10px;
  }

  .tab-lock {
    display: none;
  }

  .preview-empty,
  .render-stage {
    min-height: 280px;
    padding: 32px 18px;
  }

  .hero-actions :deep(.el-button) {
    flex: 1;
  }

  .hero-actions .upload-action,
  .hero-actions .upload-action :deep(.el-upload) {
    flex: 1;
  }

  .agent-actions {
    align-items: stretch;
    flex-direction: column;
  }

  .prompt-count {
    text-align: right;
  }

  .agent-launch {
    width: 100%;
  }
}
</style>