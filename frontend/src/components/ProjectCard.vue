<script setup lang="ts">
import { computed } from 'vue'
import { ArrowRight, Delete } from '@element-plus/icons-vue'

import StatusBadge from '@/components/StatusBadge.vue'
import type { Project } from '@/types/project'
import { ORIENTATION_LABELS } from '@/types/project'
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

const emit = defineEmits<{
  (event: 'delete', project: Project): void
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
        <span class="cover-chips">
          <span class="format-chip">{{ ORIENTATION_LABELS[project.orientation] }}</span>
          <span class="format-chip">{{ extension }}</span>
          <button
            type="button"
            class="card-delete"
            title="删除项目"
            aria-label="删除项目"
            @click.stop.prevent="emit('delete', project)"
          >
            <el-icon><Delete /></el-icon>
          </button>
        </span>
      </div>

      <span class="play-circle" aria-hidden="true">
        <svg viewBox="0 0 40 40" fill="none">
          <path d="m16.5 12.8 11 7.2-11 7.2z" fill="currentColor" />
        </svg>
      </span>

      <div class="cover-bottom">
        <span class="file-name" :title="primaryVideo?.file_name">
          {{ primaryVideo?.file_name ?? '还没有素材' }}
        </span>
        <span class="media-count">{{ mediaCount }} 个素材</span>
      </div>
    </div>

    <div class="card-body">
      <h3 class="card-title" :title="project.name">{{ project.name }}</h3>

      <p class="card-meta">
        {{ mediaCount }} 个素材，{{ formatBytes(totalSize) }}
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

.cover-chips {
  display: flex;
  align-items: center;
  gap: 4px;
}

.format-chip {
  padding: 2px 7px;
  border-radius: 6px;
  color: var(--cover-ink);
  font-size: 10px;
  font-weight: 600;
  background: rgba(255, 255, 255, 0.65);
}

.card-delete {
  display: grid;
  width: 21px;
  height: 21px;
  padding: 0;
  border: 0;
  border-radius: 6px;
  place-items: center;
  color: var(--cover-ink);
  cursor: pointer;
  background: rgba(255, 255, 255, 0.65);
  opacity: 0.56;
  transition:
    opacity 160ms ease,
    background 160ms ease,
    color 160ms ease;
}

.project-card:hover .card-delete,
.card-delete:focus-visible {
  opacity: 1;
}

.card-delete:hover {
  color: #b55f54;
  background: rgba(255, 255, 255, 0.92);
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
/* ===== Gether Bold UI 皮肤层（追加，靠后覆盖） ===== */
.project-card {
  background: var(--bold-panel, #fffdf4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  border-radius: 0;
  box-shadow: 4px 4px 0 var(--bold-ink, #0a0a0a);
  transition:
    transform 0.18s var(--bold-ease, ease),
    box-shadow 0.18s var(--bold-ease, ease);
}

.project-card:hover {
  border-color: var(--bold-ink, #0a0a0a);
  box-shadow: 7px 7px 0 var(--bold-ink, #0a0a0a);
  transform: translate(-3px, -3px);
}

.project-card:focus-visible {
  outline: 3px solid var(--bold-acid, #6f8cff);
  outline-offset: 3px;
}

/* 封面：黑场 + 主色文字，四个变体统一（一屏一主色） */
.cover,
.cover--1,
.cover--2,
.cover--3 {
  --cover-bg: var(--bold-ink, #0a0a0a);
  --cover-ink: var(--bold-acid-text, #b3c4ff);
  padding: 12px 14px;
  border-bottom: 2px solid var(--bold-ink, #0a0a0a);
  background: var(--bold-ink, #0a0a0a);
}

.format-chip {
  padding: 2px 6px;
  color: var(--bold-acid-text, #b3c4ff);
  background: transparent;
  border: 1px solid currentColor;
  border-radius: 0;
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 800;
  letter-spacing: 0.1em;
  text-transform: uppercase;
}

.card-delete {
  width: 22px;
  height: 22px;
  color: var(--bold-acid-text, #b3c4ff);
  background: transparent;
  border: 1px solid currentColor;
  border-radius: 0;
  opacity: 0.7;
}

.card-delete:hover {
  color: #fff;
  background: var(--bold-red, #ff3b30);
  border-color: #fff;
  opacity: 1;
}

.play-circle {
  width: 52px;
  height: 52px;
  color: var(--bold-acid-ink, #080b20);
  background: var(--bold-acid, #6f8cff);
  border: 2px solid var(--bold-paper, #f3f0e4);
  border-radius: 0;
}

.project-card:hover .play-circle {
  transform: translate(-50%, -50%);
}

.play-circle svg {
  width: 32px;
  height: 32px;
}

.file-name,
.media-count {
  color: var(--bold-acid-text, #b3c4ff);
  font-family: var(--bold-mono, monospace);
  font-size: 10px;
  letter-spacing: 0.06em;
  opacity: 1;
}

.card-body {
  padding: 14px 16px 12px;
}

.card-title {
  color: var(--bold-ink, #0a0a0a);
  font-family: var(--bold-display, sans-serif);
  font-size: 17px;
  font-weight: 900;
  letter-spacing: -0.02em;
}

.card-meta {
  margin-top: 6px;
  color: var(--bold-muted, #5f5f57);
  font-family: var(--bold-mono, monospace);
  font-size: 10px;
  letter-spacing: 0.06em;
}

.card-footer {
  margin-top: 12px;
  padding-top: 10px;
  border-top: 2px solid var(--bold-ink, #0a0a0a);
}

.card-date {
  color: var(--bold-muted, #5f5f57);
  font-family: var(--bold-mono, monospace);
  font-size: 10px;
  letter-spacing: 0.06em;
}

.card-open {
  color: var(--bold-ink, #0a0a0a);
  font-family: var(--bold-body, sans-serif);
  font-size: 11px;
  font-weight: 800;
}

.project-card:hover .card-open {
  gap: 5px;
  color: var(--bold-ink, #0a0a0a);
}

@media (prefers-reduced-motion: reduce) {
  .project-card,
  .play-circle {
    transition: none;
  }
}</style>