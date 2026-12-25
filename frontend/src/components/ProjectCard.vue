<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { Delete, Scissor } from '@element-plus/icons-vue'

import StatusBadge from '@/components/StatusBadge.vue'
import { useMediaProxyStatuses } from '@/composables/useMediaProxyStatuses'
import type { MediaFile, Project } from '@/types/project'
import { ORIENTATION_ASPECT, ORIENTATION_LABELS } from '@/types/project'
import {
  formatBytes,
  formatFileExtension,
  formatShortDate,
  getProjectMediaCount,
  getProjectMediaSize,
} from '@/utils/format'
import {
  cachedThumbnail,
  DEFAULT_THUMBNAIL_WIDTH,
  loadThumbnail,
} from '@/utils/thumbnail'

const props = defineProps<{
  project: Project
  featured?: boolean
}>()

const emit = defineEmits<{
  (event: 'delete', project: Project): void
}>()

const router = useRouter()
const {
  previewUrlFor,
  statusFor,
  error: proxyError,
  hasLoaded: proxyHasLoaded,
} = useMediaProxyStatuses(() => props.project.id)

type CoverState = 'loading' | 'ready' | 'fallback'
type FallbackKind = 'empty' | 'audio' | 'other'

const coverUrl = ref('')
const coverState = ref<CoverState>('loading')
let coverRequest = 0

const coverMedia = computed<MediaFile | undefined>(() => {
  const files = props.project.media_files
  const usable = files.filter((media) => media.file_size > 0)
  const candidates = usable.length ? usable : files
  return (
    candidates.find((media) => media.file_type === 'video') ??
    candidates.find((media) => media.file_type === 'image') ??
    candidates[0]
  )
})
const coverPreviewUrl = computed(() => {
  const media = coverMedia.value
  if (!media) return ''
  return previewUrlFor(media.id, media.file_type)
})
const coverProxyStatusKey = computed(() => {
  const media = coverMedia.value
  if (!media || media.file_type !== 'video') return ''
  const status = statusFor(media.id)
  if (!status) return ''
  return `${status.status}:${status.revision ?? ''}:${status.error ?? ''}:${status.progress ?? ''}`
})
const coverLoadingLabel = computed(() => {
  const media = coverMedia.value
  if (!media || media.file_type !== 'video') return '正在取一帧画面'
  const status = statusFor(media.id)
  if (!status) return '正在准备预览…'
  if (status.status !== 'queued' && status.status !== 'generating') {
    return '正在取一帧画面'
  }
  const value = status.progress
  if (typeof value === 'number' && Number.isFinite(value)) {
    return `正在生成预览代理 ${Math.round(Math.min(100, Math.max(0, value)))}%`
  }
  return '正在生成预览代理…'
})
const mediaCount = computed(() => getProjectMediaCount(props.project))
const totalSize = computed(() => getProjectMediaSize(props.project))
const aspect = computed(() => ORIENTATION_ASPECT[props.project.orientation])
const orientation = computed(() => ORIENTATION_LABELS[props.project.orientation])
const extension = computed(() =>
  coverMedia.value ? formatFileExtension(coverMedia.value.file_name) : '待上传',
)
const agentModeLabel = computed(() => {
  if (props.project.agent_mode === 'storyboard') return '故事板'
  if (props.project.agent_mode === 'shot_list') return '镜头清单'
  return '导演决定'
})
const editActionLabel = computed(() =>
  ['editing', 'rendering', 'completed'].includes(props.project.status)
    ? '继续剪辑'
    : '开始剪辑',
)
const fallbackKind = computed<FallbackKind>(() => {
  if (!coverMedia.value) return 'empty'
  return coverMedia.value.file_type === 'audio' ? 'audio' : 'other'
})
const coverTypeLabel = computed(() => {
  switch (coverMedia.value?.file_type) {
    case 'video':
      return '视频'
    case 'audio':
      return '音频'
    case 'image':
      return '图片'
    case 'art_text':
      return '艺术字'
    default:
      return '素材'
  }
})
const fallbackTitle = computed(() => {
  if (fallbackKind.value === 'empty') return '等待第一段素材'
  if (fallbackKind.value === 'audio') return '音频素材'
  return '画面暂未显影'
})
const fallbackCaption = computed(() => {
  if (fallbackKind.value === 'empty') return '上传视频或图片后，这里会出现项目封面'
  if (fallbackKind.value === 'audio') return coverMedia.value?.file_name ?? '一段声音，等待画面'
  if (coverMedia.value?.file_type === 'video') return coverMedia.value.file_name
  return '这个素材暂时无法生成缩略图'
})
const summary = computed(() => {
  const analyzed = props.project.analysis?.one_line_summary?.trim()
  if (analyzed) return analyzed
  if (!mediaCount.value) {
    return '这里还空着。上传第一段素材，为这个故事定下开场。'
  }
  const frame =
    props.project.orientation === 'portrait'
      ? '竖屏'
      : props.project.orientation === 'square'
        ? '方形'
        : '横屏'
  return `已收录 ${mediaCount.value} 个素材，${frame}故事已经就位。整理节奏、补充镜头，或者直接开始剪辑。`
})
const tags = computed(() =>
  (props.project.analysis?.keywords ?? [])
    .map((keyword) => keyword.trim())
    .filter(Boolean)
    .slice(0, 3),
)

const waveformBars = [28, 52, 38, 76, 48, 92, 62, 44, 82, 56, 96, 68, 40, 74, 50, 86, 58, 34]

function useFallback(): void {
  coverUrl.value = ''
  coverState.value = 'fallback'
}

function handleCoverError(): void {
  useFallback()
}

async function resolveCover(): Promise<void> {
  const request = ++coverRequest
  const media = coverMedia.value
  coverUrl.value = ''

  if (!media) {
    coverState.value = 'fallback'
    return
  }

  const url = coverPreviewUrl.value
  const posterWidth = props.featured ? 960 : DEFAULT_THUMBNAIL_WIDTH

  // 图片可以直接作为封面；视频则从 10% 处取一帧，并复用编辑器同一份缓存。
  if (media.file_type === 'image') {
    if (!url) {
      coverState.value = 'fallback'
      return
    }
    coverUrl.value = url
    coverState.value = 'ready'
    return
  }

  if (media.file_type !== 'video') {
    coverState.value = 'fallback'
    return
  }

  // 视频只在预览代理 direct/ready 后才拿到 URL；生成中显示占位，失败回退封面。
  if (!url) {
    const status = statusFor(media.id)
    if (
      status?.status === 'failed' ||
      proxyError.value ||
      (proxyHasLoaded.value && !status)
    ) {
      coverState.value = 'fallback'
    } else {
      coverState.value = 'loading'
    }
    return
  }

  const cached = cachedThumbnail(url, 0.1, 'ratio', posterWidth)
  if (cached) {
    coverUrl.value = cached
    coverState.value = 'ready'
    return
  }

  coverState.value = 'loading'
  const frame = await loadThumbnail(url, 0.1, 'ratio', posterWidth)
  if (request !== coverRequest) return

  if (frame) {
    coverUrl.value = frame
    coverState.value = 'ready'
  } else {
    coverState.value = 'fallback'
  }
}

watch(
  () =>
    [
      props.project.id,
      coverMedia.value?.id,
      props.featured,
      coverPreviewUrl.value,
      coverProxyStatusKey.value,
      proxyError.value,
      proxyHasLoaded.value,
    ] as const,
  () => {
    void resolveCover()
  },
  { immediate: true },
)

onBeforeUnmount(() => {
  coverRequest += 1
})

function openEditor(): void {
  void router.push({ name: 'project-editor', params: { projectId: props.project.id } })
}
</script>

<template>
  <article
    class="project-card"
    :class="{ 'project-card--featured': featured }"
    :aria-label="project.name"
  >
    <RouterLink
      :to="{ name: 'project-detail', params: { projectId: project.id } }"
      class="project-card__main"
      :aria-label="`打开项目 ${project.name}`"
    >
      <div
        class="project-cover"
        :class="[
          `project-cover--${coverState}`,
          { 'project-cover--has-image': Boolean(coverUrl) },
        ]"
      >
        <img
          v-if="coverUrl"
          :src="coverUrl"
          alt=""
          class="project-cover__image"
          draggable="false"
          @error="handleCoverError"
        />

        <div v-else-if="coverState === 'loading'" class="project-cover__loading" aria-hidden="true">
          <span class="cover-spinner"></span>
          <span>{{ coverLoadingLabel }}</span>
        </div>

        <div
          v-else
          class="project-cover__fallback"
          :class="`project-cover__fallback--${fallbackKind}`"
          aria-hidden="true"
        >
          <div v-if="fallbackKind === 'audio'" class="fallback-wave">
            <i
              v-for="(height, index) in waveformBars"
              :key="index"
              :style="{ height: `${height}%` }"
            ></i>
          </div>
          <svg v-else-if="fallbackKind === 'empty'" viewBox="0 0 56 56" class="fallback-icon">
            <rect x="7" y="12" width="42" height="34" rx="4" />
            <path d="M23 22.5 35 29l-12 6.5Z" />
            <path d="M16 7h24" />
          </svg>
          <svg v-else viewBox="0 0 56 56" class="fallback-icon">
            <rect x="6" y="14" width="44" height="32" rx="4" />
            <path d="m12 14 7-8m6 8 7-8m6 8 7-8" />
            <path d="M18 31h20M18 37h13" />
          </svg>
          <strong>{{ fallbackTitle }}</strong>
          <span>{{ fallbackCaption }}</span>
        </div>

        <div class="project-cover__veil" aria-hidden="true"></div>

        <div class="project-cover__top">
          <StatusBadge :status="project.status" />
          <span class="ratio-chip" :title="orientation">
            <svg viewBox="0 0 16 14" aria-hidden="true">
              <rect x="1.2" y="1.2" width="13.6" height="11.6" rx="1.6" />
              <path d="M1.2 4.2h13.6M4.2 1.2v3M11.8 1.2v3" />
            </svg>
            {{ aspect }}
          </span>
        </div>

        <div class="project-cover__bottom" aria-hidden="true">
          <span v-if="coverUrl" class="film-code">
            <i></i>{{ coverTypeLabel }} / {{ extension }}
          </span>
          <span v-else></span>
          <span class="cover-go">
            <svg viewBox="0 0 16 16">
              <path d="M4.5 11.5 11.5 4.5M6 4.5h5.5V10" />
            </svg>
          </span>
        </div>
      </div>

      <div class="project-card__body">
        <template v-if="featured">
          <p class="spotlight-kicker">
            <span aria-hidden="true"></span>
            NOW SHOWING · 最近更新
          </p>
          <h3 class="card-title" :title="project.name">{{ project.name }}</h3>
          <p class="spotlight-summary">{{ summary }}</p>
          <div v-if="tags.length" class="spotlight-tags" aria-label="内容关键词">
            <span v-for="tag in tags" :key="tag">{{ tag }}</span>
          </div>
        </template>
        <h3 v-else class="card-title" :title="project.name">{{ project.name }}</h3>

        <p class="card-meta">
          <span>{{ mediaCount }} 个素材</span>
          <span>{{ formatBytes(totalSize) }}</span>
          <span>{{ orientation }}</span>
          <span>{{ agentModeLabel }}</span>
        </p>
      </div>
    </RouterLink>

    <footer class="project-card__foot">
      <span class="card-date">{{ formatShortDate(project.updated_at) }} 更新</span>
      <div class="card-actions">
        <button
          type="button"
          class="card-delete"
          title="删除项目"
          :aria-label="`删除项目 ${project.name}`"
          @click="emit('delete', project)"
        >
          <el-icon><Delete /></el-icon>
        </button>
        <button
          v-if="mediaCount > 0"
          type="button"
          class="card-edit"
          @click="openEditor"
        >
          <el-icon><Scissor /></el-icon>
          {{ featured ? editActionLabel : '剪辑' }}
        </button>
        <RouterLink
          :to="{ name: 'project-detail', params: { projectId: project.id } }"
          class="card-detail"
        >
          {{ mediaCount > 0 ? '详情' : '去上传' }}
          <svg viewBox="0 0 14 14" aria-hidden="true">
            <path d="M2.5 7h8M7.5 3.5 11 7l-3.5 3.5" />
          </svg>
        </RouterLink>
      </div>
    </footer>
  </article>
</template>

<style scoped>
.project-card {
  position: relative;
  container-type: inline-size;
  display: flex;
  min-width: 0;
  height: 100%;
  flex-direction: column;
  overflow: hidden;
  color: var(--ink-900);
  background:
    radial-gradient(110% 80% at 100% 0%, rgba(255, 255, 255, 0.6), transparent 52%),
    linear-gradient(180deg, #fffaf0, #f7eedf);
  border: 1px solid rgba(49, 35, 22, 0.24);
  border-radius: 7px;
  box-shadow:
    0 1px 0 rgba(255, 255, 255, 0.7) inset,
    0 2px 3px rgba(35, 28, 22, 0.1),
    0 14px 26px -20px rgba(48, 29, 12, 0.62);
  transition:
    transform 220ms var(--ease-paper),
    box-shadow 220ms var(--ease-paper),
    border-color 220ms var(--ease-paper);
}

.project-card:hover,
.project-card:focus-within {
  border-color: rgba(143, 42, 33, 0.44);
  box-shadow:
    0 1px 0 rgba(255, 255, 255, 0.8) inset,
    0 4px 8px rgba(35, 28, 22, 0.1),
    0 26px 38px -22px rgba(48, 29, 12, 0.66);
  transform: translateY(-4px);
}

/* 按下：从悬停的抬起状态落回原位并微微缩小，像被手指压住 */
.project-card:active {
  border-color: rgba(143, 42, 33, 0.44);
  box-shadow:
    0 1px 0 rgba(255, 255, 255, 0.8) inset,
    0 2px 5px rgba(35, 28, 22, 0.12);
  transform: translateY(0) scale(0.985);
  transition:
    transform 90ms var(--ease-paper),
    box-shadow 90ms var(--ease-paper);
}

.project-card__main {
  display: flex;
  min-width: 0;
  flex: 1 1 auto;
  flex-direction: column;
  color: inherit;
  text-decoration: none;
}

.project-card__main:focus-visible {
  outline-offset: -3px;
}

/* ---------- 封面：真实画面优先 ---------- */

.project-cover {
  position: relative;
  isolation: isolate;
  width: 100%;
  aspect-ratio: 16 / 9;
  flex: 0 0 auto;
  overflow: hidden;
  color: var(--paper-50);
  background:
    radial-gradient(90% 120% at 22% 12%, rgba(224, 177, 112, 0.28), transparent 54%),
    linear-gradient(145deg, #352b23, #191511);
}

.project-cover::after {
  position: absolute;
  inset: 0;
  z-index: 1;
  background-image: var(--grain);
  background-size: 150px 150px;
  content: "";
  mix-blend-mode: soft-light;
  opacity: 0.18;
  pointer-events: none;
}

.project-cover__image {
  position: absolute;
  inset: 0;
  z-index: 0;
  width: 100%;
  height: 100%;
  object-fit: cover;
  transition: transform 520ms cubic-bezier(0.2, 0.7, 0.2, 1);
}

.project-card:hover .project-cover__image,
.project-card:focus-within .project-cover__image {
  transform: scale(1.045);
}

.project-cover__veil {
  position: absolute;
  inset: 0;
  z-index: 1;
  background:
    linear-gradient(180deg, rgba(17, 13, 10, 0.48) 0%, transparent 31%),
    linear-gradient(0deg, rgba(17, 13, 10, 0.7) 0%, rgba(17, 13, 10, 0.1) 38%, transparent 56%);
  opacity: 0;
  pointer-events: none;
  transition: opacity 200ms ease;
}

.project-cover--has-image .project-cover__veil {
  opacity: 1;
}

.project-cover__top,
.project-cover__bottom {
  position: absolute;
  right: 13px;
  left: 13px;
  z-index: 3;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  pointer-events: none;
}

.project-cover__top {
  top: 12px;
  align-items: flex-start;
}

.project-cover__bottom {
  bottom: 11px;
}

.project-cover :deep(.status-pill) {
  border-color: rgba(35, 28, 22, 0.5);
  border-radius: 3px;
  box-shadow: 0 2px 8px rgba(15, 10, 6, 0.24);
  font-size: 10px;
  line-height: 1.55;
  backdrop-filter: blur(4px);
}

.ratio-chip {
  display: inline-flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 5px;
  min-height: 23px;
  padding: 2px 8px;
  color: #fff8e8;
  background: rgba(24, 19, 15, 0.64);
  border: 1px solid rgba(255, 244, 224, 0.22);
  border-radius: 3px;
  box-shadow: 0 2px 8px rgba(15, 10, 6, 0.2);
  font-family: var(--font-mono);
  font-size: 10px;
  font-weight: 700;
  letter-spacing: 0.03em;
  line-height: 1;
  backdrop-filter: blur(7px);
}

.ratio-chip svg {
  width: 13px;
  height: 12px;
  fill: none;
  stroke: currentColor;
  stroke-linecap: round;
  stroke-linejoin: round;
  stroke-width: 1.25;
}

.film-code {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: #fff6e5;
  font-family: var(--font-mono);
  font-size: 9.5px;
  font-weight: 700;
  letter-spacing: 0.08em;
  line-height: 1;
  text-shadow: 0 1px 4px rgba(0, 0, 0, 0.7);
  text-transform: uppercase;
}

.film-code i {
  width: 5px;
  height: 5px;
  background: #f0bf5d;
  border-radius: 50%;
  box-shadow: 0 0 0 2px rgba(240, 191, 93, 0.23);
}

.cover-go {
  display: grid;
  width: 32px;
  height: 32px;
  flex: 0 0 auto;
  color: var(--ink-900);
  background: rgba(252, 248, 238, 0.94);
  border: 1px solid rgba(255, 255, 255, 0.78);
  border-radius: 50%;
  box-shadow: 0 4px 12px rgba(15, 10, 6, 0.32);
  place-items: center;
  transition:
    transform 220ms var(--ease-paper),
    background-color 220ms var(--ease-paper),
    color 220ms var(--ease-paper);
}

.cover-go svg {
  width: 15px;
  height: 15px;
  fill: none;
  stroke: currentColor;
  stroke-linecap: round;
  stroke-linejoin: round;
  stroke-width: 1.65;
}

.project-card:hover .cover-go,
.project-card:focus-within .cover-go {
  color: var(--paper-50);
  background: var(--thread-600);
  border-color: rgba(255, 255, 255, 0.3);
  transform: translate(2px, -2px);
}

.project-cover__loading,
.project-cover__fallback {
  position: absolute;
  inset: 0;
  z-index: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 9px;
  text-align: center;
}

.project-cover__loading {
  color: rgba(252, 248, 238, 0.68);
  font-family: var(--font-mono);
  font-size: 10px;
  letter-spacing: 0.06em;
}

.cover-spinner {
  width: 24px;
  height: 24px;
  border: 1.5px solid rgba(252, 248, 238, 0.2);
  border-top-color: var(--note-yellow);
  border-radius: 50%;
  animation: cover-spin 0.9s linear infinite;
}

@keyframes cover-spin {
  to {
    transform: rotate(360deg);
  }
}

.project-cover__fallback {
  padding: 24px 28px 34px;
  color: rgba(252, 248, 238, 0.82);
}

.fallback-icon {
  width: 42px;
  height: 42px;
  fill: none;
  stroke: rgba(252, 248, 238, 0.72);
  stroke-linecap: round;
  stroke-linejoin: round;
  stroke-width: 1.5;
}

.project-cover__fallback strong {
  color: var(--paper-50);
  font-family: var(--font-display);
  font-size: 16px;
  font-weight: 700;
  letter-spacing: 0.01em;
}

.project-cover__fallback > span {
  max-width: 240px;
  overflow: hidden;
  color: rgba(252, 248, 238, 0.52);
  font-size: 10px;
  line-height: 1.4;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.project-cover__fallback--audio {
  background:
    radial-gradient(ellipse at 50% 40%, rgba(104, 143, 119, 0.42), transparent 58%),
    linear-gradient(145deg, #293a32, #15201b);
}

.fallback-wave {
  display: flex;
  height: 42px;
  align-items: center;
  gap: 3px;
  margin-bottom: 3px;
}

.fallback-wave i {
  width: 3px;
  min-height: 5px;
  background: linear-gradient(180deg, #f3d684, #d76f5f);
  border-radius: 99px;
  opacity: 0.88;
}

/* ---------- 文案区 ---------- */

.project-card__body {
  display: flex;
  min-width: 0;
  flex: 1 1 auto;
  flex-direction: column;
  gap: 8px;
  padding: 15px 16px 13px;
}

.card-title {
  overflow: hidden;
  color: var(--ink-900);
  font-family: var(--font-display);
  font-size: 21px;
  font-weight: 700;
  line-height: 1.28;
  letter-spacing: -0.012em;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.card-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 8px;
  margin-top: auto;
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 10px;
  letter-spacing: 0.01em;
  line-height: 1.5;
}

.card-meta span {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  white-space: nowrap;
}

.card-meta span + span::before {
  width: 3px;
  height: 3px;
  background: var(--ink-300);
  border-radius: 50%;
  content: "";
}

/* ---------- 底栏操作 ---------- */

.project-card__foot {
  display: flex;
  min-height: 58px;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 10px 13px 11px 16px;
  border-top: 1px dashed rgba(35, 28, 22, 0.17);
}

.card-date {
  flex: 0 0 auto;
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 10px;
  letter-spacing: 0.01em;
  white-space: nowrap;
}

.card-actions {
  display: inline-flex;
  min-width: 0;
  align-items: center;
  gap: 6px;
}

.card-delete {
  display: grid;
  width: 34px;
  height: 36px;
  padding: 0;
  color: var(--ink-300);
  background: transparent;
  border: 1px solid transparent;
  border-radius: 4px;
  place-items: center;
  transition:
    color var(--dur-fast),
    background-color var(--dur-fast),
    border-color var(--dur-fast);
}

.card-delete .el-icon {
  font-size: 15px;
}

.card-delete:hover {
  color: var(--danger);
  background: var(--thread-100);
  border-color: rgba(166, 47, 37, 0.22);
}

.card-edit {
  display: inline-flex;
  min-height: 38px;
  align-items: center;
  gap: 6px;
  padding: 0 15px;
  color: var(--paper-50);
  background: var(--ink-900);
  border: 1px solid var(--ink-900);
  border-radius: 5px;
  box-shadow: 0 2px 0 rgba(35, 28, 22, 0.18);
  font-size: 13px;
  font-weight: 700;
  white-space: nowrap;
  transition:
    background-color var(--dur-fast),
    border-color var(--dur-fast),
    transform var(--dur-fast);
}

.card-edit .el-icon {
  font-size: 14px;
}

.card-edit:hover {
  background: var(--thread-600);
  border-color: var(--thread-700);
  transform: translateY(-1px);
}

.card-detail {
  display: inline-flex;
  min-height: 38px;
  align-items: center;
  gap: 3px;
  padding: 0 2px;
  color: var(--thread-700);
  font-size: 12.5px;
  font-weight: 700;
  white-space: nowrap;
}

.card-detail svg {
  width: 13px;
  height: 13px;
  fill: none;
  stroke: currentColor;
  stroke-linecap: round;
  stroke-linejoin: round;
  stroke-width: 1.6;
  transition: transform var(--dur-fast);
}

.card-detail:hover svg {
  transform: translateX(2px);
}

/* ---------- 最近更新：横向主卡 ---------- */

.project-card--featured {
  border-color: rgba(49, 35, 22, 0.3);
  border-radius: 8px;
  box-shadow:
    0 1px 0 rgba(255, 255, 255, 0.8) inset,
    0 3px 5px rgba(35, 28, 22, 0.12),
    0 30px 48px -30px rgba(43, 25, 9, 0.78);
}

.project-card--featured:hover,
.project-card--featured:focus-within {
  transform: translateY(-3px);
}

.spotlight-kicker,
.spotlight-summary,
.spotlight-tags {
  display: none;
}

@media (min-width: 1120px) {
  .project-card--featured .project-card__main {
    display: grid;
    min-height: 312px;
    grid-template-columns: minmax(0, 1.1fr) minmax(0, 0.9fr);
  }

  .project-card--featured .project-cover {
    height: 100%;
    min-height: 312px;
    aspect-ratio: auto;
  }

  .project-card--featured .project-cover__top {
    top: 18px;
    right: 18px;
    left: 18px;
  }

  .project-card--featured .project-cover__bottom {
    right: 20px;
    bottom: 18px;
    left: 20px;
  }

  .project-card--featured .cover-go {
    width: 36px;
    height: 36px;
  }

  .project-card--featured .project-card__body {
    position: relative;
    justify-content: center;
    gap: 11px;
    padding: 27px 31px 23px 32px;
    background:
      radial-gradient(100% 90% at 100% 0%, rgba(235, 203, 112, 0.2), transparent 54%),
      linear-gradient(155deg, rgba(255, 255, 255, 0.45), transparent 48%);
  }

  .project-card--featured .project-card__body::before {
    position: absolute;
    top: 0;
    bottom: 0;
    left: 0;
    width: 1px;
    background: rgba(35, 28, 22, 0.16);
    content: "";
  }

  .spotlight-kicker {
    display: flex;
    align-items: center;
    gap: 8px;
    color: var(--thread-700);
    font-family: var(--font-mono);
    font-size: 10px;
    font-weight: 700;
    letter-spacing: 0.11em;
    line-height: 1.4;
  }

  .spotlight-kicker span {
    width: 7px;
    height: 7px;
    background: var(--thread-600);
    border-radius: 50%;
    box-shadow: 0 0 0 3px rgba(182, 58, 46, 0.14);
  }

  .project-card--featured .card-title {
    display: -webkit-box;
    overflow: hidden;
    font-size: clamp(29px, 2.55vw, 37px);
    line-height: 1.17;
    letter-spacing: -0.025em;
    text-overflow: unset;
    white-space: normal;
    -webkit-box-orient: vertical;
    -webkit-line-clamp: 2;
  }

  .spotlight-summary {
    display: -webkit-box;
    max-width: 470px;
    overflow: hidden;
    color: var(--ink-700);
    font-size: 13.5px;
    line-height: 1.72;
    -webkit-box-orient: vertical;
    -webkit-line-clamp: 2;
  }

  .spotlight-tags {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
  }

  .spotlight-tags span {
    padding: 3px 8px;
    color: var(--ink-700);
    background: rgba(234, 220, 195, 0.56);
    border: 1px solid rgba(68, 56, 45, 0.16);
    border-radius: 3px;
    font-size: 10.5px;
    line-height: 1.35;
  }

  .project-card--featured .card-meta {
    margin-top: 1px;
    font-size: 10.5px;
  }

  .project-card--featured .project-card__foot {
    min-height: 62px;
    padding: 11px 24px 12px 28px;
    background: rgba(246, 238, 221, 0.58);
  }

  .project-card--featured .card-date {
    font-size: 10.5px;
  }

  .project-card--featured .card-actions {
    gap: 9px;
  }

  .project-card--featured .card-edit {
    min-height: 40px;
    padding: 0 18px;
    font-size: 13px;
  }

  .project-card--featured .card-detail {
    font-size: 12px;
  }
}

@container (max-width: 330px) {
  .project-card__body {
    gap: 6px;
    padding: 12px 11px 10px;
  }

  .card-title {
    font-size: 18px;
  }

  .project-card__foot {
    min-height: 58px;
    gap: 4px;
    padding: 9px 10px 9px 11px;
  }

  .card-meta span:nth-child(n + 2) {
    display: none;
  }

  .card-date,
  .card-detail {
    display: none;
  }

  .card-actions {
    width: 100%;
    gap: 6px;
  }

  .card-delete {
    width: 36px;
    height: 40px;
  }

  .card-edit {
    min-height: 40px;
    flex: 1 1 auto;
    justify-content: center;
    padding: 0 8px;
    gap: 5px;
    font-size: 12.5px;
  }
}

@media (max-width: 360px) {
  .project-card__body {
    padding: 11px 10px 9px;
  }

  .card-title {
    font-size: 17px;
  }

  .project-card__foot {
    padding-right: 8px;
    padding-left: 9px;
  }

  .card-edit {
    gap: 0;
    padding: 0 6px;
    font-size: 12px;
  }

  .card-edit .el-icon {
    display: none;
  }
}

/* 手机：卡片右上角删除键放大到 40px 可点 */
@media (max-width: 767px) {
  .card-delete {
    width: 40px;
    height: 40px;
  }

  .card-delete .el-icon {
    font-size: 17px;
  }
}
</style>
