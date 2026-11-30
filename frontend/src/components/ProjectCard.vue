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
  index: number
}>()

const primaryVideo = computed(() => getPrimaryVideo(props.project))
const mediaCount = computed(() => getProjectMediaCount(props.project))
const totalSize = computed(() => getProjectMediaSize(props.project))
const extension = computed(() =>
  primaryVideo.value ? formatFileExtension(primaryVideo.value.file_name) : 'NO SOURCE',
)
const posterVariant = computed(() => {
  let hash = 0
  for (const character of props.project.id) {
    hash = (hash * 31 + character.charCodeAt(0)) >>> 0
  }
  return hash % 4
})
const sequence = computed(() => String(props.index + 1).padStart(2, '0'))
</script>

<template>
  <RouterLink
    :to="{ name: 'project-detail', params: { projectId: project.id } }"
    class="project-card"
    :style="{ animationDelay: `${Math.min(index, 9) * 45}ms` }"
    :aria-label="`打开项目 ${project.name}`"
  >
    <div class="poster" :class="`poster--${posterVariant}`">
      <span class="film-rail film-rail--left" aria-hidden="true"></span>
      <span class="film-rail film-rail--right" aria-hidden="true"></span>
      <span class="poster-ghost" aria-hidden="true">{{ sequence }}</span>

      <div class="poster-top">
        <span class="poster-code">FRAME / {{ sequence }}</span>
        <StatusBadge :status="project.status" />
      </div>

      <div class="poster-center">
        <span class="frame-icon" aria-hidden="true">
          <svg viewBox="0 0 40 40" fill="none">
            <rect
              x="5.5"
              y="9.5"
              width="29"
              height="21"
              rx="5"
              stroke="currentColor"
              stroke-width="1.2"
            />
            <path d="M12 10v20M28 10v20" stroke="currentColor" stroke-opacity=".25" />
            <path d="m17.4 15.8 7.2 4.2-7.2 4.2z" fill="currentColor" />
          </svg>
        </span>
        <span class="poster-format">{{ extension }}</span>
      </div>

      <div class="poster-bottom">
        <span class="poster-file" :title="primaryVideo?.file_name">
          {{ primaryVideo?.file_name ?? '等待上传原始素材' }}
        </span>
        <span class="poster-count">{{ String(mediaCount).padStart(2, '0') }}</span>
      </div>
    </div>

    <div class="card-body">
      <h3 class="card-title" :title="project.name">{{ project.name }}</h3>

      <div class="card-meta">
        <span>{{ mediaCount }} 个素材</span>
        <span class="meta-divider" aria-hidden="true"></span>
        <span>{{ formatBytes(totalSize) }}</span>
      </div>

      <div class="card-footer">
        <span class="card-date">{{ formatShortDate(project.updated_at) }} 更新</span>
        <span class="card-arrow" aria-hidden="true">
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
  border-radius: var(--radius-xl);
  background: var(--panel);
  opacity: 0;
  animation: card-in 520ms cubic-bezier(0.22, 1, 0.36, 1) forwards;
  transition:
    transform 260ms cubic-bezier(0.22, 1, 0.36, 1),
    border-color 260ms ease,
    box-shadow 260ms ease;
}

.project-card:hover {
  border-color: rgba(237, 139, 85, 0.28);
  box-shadow:
    0 24px 56px rgba(0, 0, 0, 0.36),
    0 0 0 1px rgba(237, 139, 85, 0.06);
  transform: translateY(-5px);
}

.project-card:focus-visible {
  outline: 2px solid var(--ember);
  outline-offset: 3px;
}

.poster {
  --poster-glow: rgba(237, 139, 85, 0.34);
  --poster-deep: #17120f;
  position: relative;
  display: flex;
  overflow: hidden;
  aspect-ratio: 16 / 9;
  flex-direction: column;
  justify-content: space-between;
  padding: 17px 20px 15px;
  background:
    radial-gradient(125% 130% at 78% 2%, var(--poster-glow), transparent 55%),
    linear-gradient(155deg, #1b1e23 0%, var(--poster-deep) 76%);
}

.poster::before {
  position: absolute;
  inset: 0;
  background-image:
    linear-gradient(rgba(255, 255, 255, 0.035) 1px, transparent 1px),
    linear-gradient(90deg, rgba(255, 255, 255, 0.035) 1px, transparent 1px);
  background-size: 42px 42px;
  mask-image: linear-gradient(180deg, rgba(0, 0, 0, 0.7), transparent 72%);
  content: "";
  opacity: 0.55;
  pointer-events: none;
}

.poster::after {
  position: absolute;
  right: -50px;
  bottom: -88px;
  width: 190px;
  height: 190px;
  border: 1px solid rgba(255, 255, 255, 0.08);
  border-radius: 50%;
  box-shadow:
    0 0 0 24px rgba(255, 255, 255, 0.018),
    0 0 0 55px rgba(255, 255, 255, 0.012);
  content: "";
  pointer-events: none;
  transition: transform 500ms cubic-bezier(0.22, 1, 0.36, 1);
}

.project-card:hover .poster::after {
  transform: scale(1.08) translate(-4px, -4px);
}

.poster--1 {
  --poster-glow: rgba(126, 160, 191, 0.27);
  --poster-deep: #111a21;
}

.poster--2 {
  --poster-glow: rgba(140, 170, 139, 0.24);
  --poster-deep: #131a16;
}

.poster--3 {
  --poster-glow: rgba(192, 147, 146, 0.22);
  --poster-deep: #1b1415;
}

.film-rail {
  position: absolute;
  top: 43px;
  bottom: 43px;
  z-index: 1;
  width: 8px;
  opacity: 0.8;
  background-image: radial-gradient(
    circle at center,
    rgba(4, 5, 7, 0.82) 0 2px,
    transparent 2.4px
  );
  background-size: 100% 16px;
  pointer-events: none;
}

.film-rail--left {
  left: 6px;
}

.film-rail--right {
  right: 6px;
}

.poster-ghost {
  position: absolute;
  top: -24px;
  right: 15px;
  color: rgba(255, 255, 255, 0.035);
  font-family: var(--font-display);
  font-size: 150px;
  font-weight: 700;
  letter-spacing: -0.08em;
  line-height: 1;
  pointer-events: none;
  user-select: none;
}

.poster-top,
.poster-bottom {
  position: relative;
  z-index: 2;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.poster-code {
  color: rgba(242, 239, 232, 0.42);
  font-family: var(--font-mono);
  font-size: 8px;
  letter-spacing: 0.14em;
}

.poster-center {
  position: absolute;
  top: 50%;
  left: 50%;
  z-index: 2;
  display: flex;
  align-items: center;
  transform: translate(-50%, -50%);
}

.frame-icon {
  display: grid;
  width: 68px;
  height: 68px;
  place-items: center;
  border: 1px solid rgba(255, 255, 255, 0.1);
  border-radius: 50%;
  color: rgba(255, 255, 255, 0.7);
  background: rgba(8, 9, 12, 0.3);
  backdrop-filter: blur(10px);
  transition:
    border-color 260ms ease,
    color 260ms ease,
    transform 380ms cubic-bezier(0.22, 1, 0.36, 1);
}

.frame-icon svg {
  width: 36px;
  height: 36px;
}

.project-card:hover .frame-icon {
  border-color: rgba(237, 139, 85, 0.45);
  color: var(--ember-bright);
  transform: scale(1.06);
}

.poster-format {
  position: absolute;
  left: calc(100% + 14px);
  padding: 3px 6px;
  border: 1px solid rgba(255, 255, 255, 0.12);
  border-radius: 4px;
  color: rgba(255, 255, 255, 0.45);
  font-family: var(--font-mono);
  font-size: 7px;
  letter-spacing: 0.05em;
  white-space: nowrap;
}

.poster-file {
  max-width: calc(100% - 50px);
  overflow: hidden;
  color: rgba(255, 255, 255, 0.46);
  font-family: var(--font-mono);
  font-size: 9px;
  letter-spacing: 0.015em;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.poster-count {
  display: grid;
  min-width: 26px;
  height: 18px;
  place-items: center;
  border: 1px solid rgba(255, 255, 255, 0.1);
  border-radius: 4px;
  color: rgba(255, 255, 255, 0.45);
  font-family: var(--font-mono);
  font-size: 8px;
}

.card-body {
  padding: 18px 20px 17px;
  border-top: 1px solid var(--line);
}

.card-title {
  overflow: hidden;
  font-family: var(--font-display);
  font-size: 20px;
  font-weight: 600;
  letter-spacing: -0.015em;
  line-height: 1.35;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.card-meta {
  display: flex;
  align-items: center;
  gap: 9px;
  margin-top: 8px;
  color: var(--muted);
  font-family: var(--font-mono);
  font-size: 9px;
  letter-spacing: 0.03em;
}

.meta-divider {
  width: 2px;
  height: 2px;
  border-radius: 50%;
  background: var(--faint);
}

.card-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-top: 17px;
  padding-top: 13px;
  border-top: 1px solid rgba(255, 255, 255, 0.055);
}

.card-date {
  color: var(--faint);
  font-family: var(--font-mono);
  font-size: 9px;
  letter-spacing: 0.02em;
}

.card-arrow {
  display: grid;
  width: 25px;
  height: 25px;
  place-items: center;
  border: 1px solid var(--line);
  border-radius: 50%;
  color: var(--muted);
  transition:
    color 220ms ease,
    border-color 220ms ease,
    background 220ms ease,
    transform 220ms ease;
}

.project-card:hover .card-arrow {
  border-color: var(--ember);
  color: #1a0f08;
  background: var(--ember);
  transform: translateX(2px);
}

@keyframes card-in {
  from {
    opacity: 0;
    transform: translateY(12px);
  }
  to {
    opacity: 1;
    transform: translateY(0);
  }
}

@media (max-width: 560px) {
  .poster-ghost {
    font-size: 120px;
  }

  .card-title {
    font-size: 18px;
  }
}
</style>