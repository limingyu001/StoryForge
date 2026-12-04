<script setup lang="ts">
import { computed } from 'vue'
import { ArrowRight } from '@element-plus/icons-vue'

import StatusBadge from '@/components/StatusBadge.vue'
import type { Project } from '@/types/project'
import {
  formatBytes,
  formatFileExtension,
  formatShortDate,
  getPrimaryVideo,
  getProjectMediaCount,
  getProjectMediaSize,
} from '@/utils/format'

const props = defineProps<{
  project: Project
}>()

const primaryVideo = computed(() => getPrimaryVideo(props.project))
const mediaCount = computed(() => getProjectMediaCount(props.project))
const totalSize = computed(() => getProjectMediaSize(props.project))
const extension = computed(() =>
  primaryVideo.value ? formatFileExtension(primaryVideo.value.file_name) : '待上传',
)
const coverVariant = computed(() => {
  let hash = 0
  for (const character of props.project.id) {
    hash = (hash * 31 + character.charCodeAt(0)) >>> 0
  }
  return hash % 4
})
</script>

<template>
  <RouterLink
    :to="{ name: 'project-detail', params: { projectId: project.id } }"
    class="project-card"
    :aria-label="`打开项目 ${project.name}`"
  >
    <div class="cover" :class="`cover--${coverVariant}`">
      <div class="cover-top">
        <StatusBadge :status="project.status" />
        <span class="format-chip">{{ extension }}</span>
      </div>

      <span class="play-circle" aria-hidden="true">
        <svg viewBox="0 0 40 40" fill="none">
          <path d="m16.5 12.8 11 7.2-11 7.2z" fill="currentColor" />
        </svg>
      </span>

      <div class="cover-bottom">
        <span class="file-name" :title="primaryVideo?.file_name">
          {{ primaryVideo?.file_name ?? '还没有视频' }}
        </span>
        <span class="media-count">{{ mediaCount }} 个视频</span>
      </div>
    </div>

    <div class="card-body">
      <h3 class="card-title" :title="project.name">{{ project.name }}</h3>

      <p class="card-meta">
        {{ mediaCount }} 个视频，{{ formatBytes(totalSize) }}
      </p>

      <div class="card-footer">
        <span class="card-date">{{ formatShortDate(project.updated_at) }} 更新</span>
        <span class="card-open">
          打开
          <el-icon><ArrowRight /></el-icon>
        </span>
      </div>
    </div>
  </RouterLink>
</template>

<style scoped>
.project-card {
  position: relative;
  display: block;
  overflow: hidden;
  border: 1px solid var(--line);
  border-radius: 18px;
  background: #ffffff;
  transition:
    transform 200ms ease,
    border-color 200ms ease,
    box-shadow 200ms ease;
}

.project-card:hover {
  border-color: var(--line-strong);
  box-shadow: var(--shadow-soft);
  transform: translateY(-3px);
}

.project-card:focus-visible {
  outline: 2px solid var(--ember);
  outline-offset: 3px;
}

.cover {
  --cover-bg: #e4f1ea;
  --cover-ink: #4c8c74;
  position: relative;
  display: flex;
  overflow: hidden;
  aspect-ratio: 16 / 10;
  flex-direction: column;
  justify-content: space-between;
  padding: 14px 16px;
  background: var(--cover-bg);
}

.cover--1 {
  --cover-bg: #fdf0da;
  --cover-ink: #b98532;
}

.cover--2 {
  --cover-bg: #e7f0f9;
  --cover-ink: #557fa5;
}

.cover--3 {
  --cover-bg: #f0ebf7;
  --cover-ink: #7e6ba6;
}

.cover-top,
.cover-bottom {
  position: relative;
  z-index: 1;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.format-chip {
  padding: 2px 7px;
  border-radius: 6px;
  color: var(--cover-ink);
  font-size: 10px;
  font-weight: 600;
  background: rgba(255, 255, 255, 0.65);
}

.play-circle {
  position: absolute;
  top: 50%;
  left: 50%;
  z-index: 1;
  display: grid;
  width: 60px;
  height: 60px;
  place-items: center;
  border-radius: 50%;
  color: var(--cover-ink);
  background: rgba(255, 255, 255, 0.78);
  transform: translate(-50%, -50%);
  transition: transform 220ms ease;
}

.play-circle svg {
  width: 38px;
  height: 38px;
}

.project-card:hover .play-circle {
  transform: translate(-50%, -50%) scale(1.05);
}

.file-name {
  max-width: calc(100% - 78px);
  overflow: hidden;
  color: var(--cover-ink);
  font-size: 11px;
  font-weight: 500;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.media-count {
  flex: 0 0 auto;
  color: var(--cover-ink);
  font-size: 10px;
  opacity: 0.8;
}

.card-body {
  padding: 14px 17px 15px;
}

.card-title {
  overflow: hidden;
  color: var(--text);
  font-family: var(--font-display);
  font-size: 18px;
  font-weight: 600;
  letter-spacing: -0.01em;
  line-height: 1.35;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.card-meta {
  margin-top: 4px;
  color: var(--muted);
  font-size: 11px;
}

.card-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-top: 13px;
  padding-top: 11px;
  border-top: 1px solid var(--line);
}

.card-date {
  color: var(--faint);
  font-size: 10px;
}

.card-open {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  color: var(--ember);
  font-size: 11px;
  font-weight: 500;
  transition: gap 160ms ease;
}

.project-card:hover .card-open {
  gap: 6px;
}

@media (max-width: 560px) {
  .card-title {
    font-size: 17px;
  }
}
</style>