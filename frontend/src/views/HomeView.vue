<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { Plus, RefreshRight, Search } from '@element-plus/icons-vue'

import CreateProjectDialog from '@/components/CreateProjectDialog.vue'
import ProjectCard from '@/components/ProjectCard.vue'
import { useProjectStore } from '@/stores/projects'
import type { Project, ProjectStatus } from '@/types/project'
import { formatBytes, getProjectMediaCount, getProjectMediaSize } from '@/utils/format'

type FilterKey = 'all' | 'draft' | 'ready' | 'active' | 'done'

const filters: Array<{ key: FilterKey; label: string }> = [
  { key: 'all', label: '全部' },
  { key: 'draft', label: '待上传' },
  { key: 'ready', label: '素材就绪' },
  { key: 'active', label: '处理中' },
  { key: 'done', label: '已完成' },
]

const ACTIVE_STATUSES: ProjectStatus[] = ['analyzing', 'editing', 'rendering']

const store = useProjectStore()
const router = useRouter()

const showCreateDialog = ref(false)
const searchQuery = ref('')
const activeFilter = ref<FilterKey>('all')

onMounted(() => {
  void store.loadProjects()
})

const stats = computed(() => {
  const mediaCount = store.projects.reduce(
    (total, project) => total + getProjectMediaCount(project),
    0,
  )
  const storageBytes = store.projects.reduce(
    (total, project) => total + getProjectMediaSize(project),
    0,
  )
  const completed = store.projects.filter((project) => project.status === 'completed').length

  return [
    {
      label: '项目总数',
      value: String(store.projects.length).padStart(2, '0'),
      unit: 'PROJECTS',
      note: '本地工作区中的全部故事',
    },
    {
      label: '素材文件',
      value: String(mediaCount).padStart(2, '0'),
      unit: 'FILES',
      note: '已安全存入 source 目录',
    },
    {
      label: '素材体积',
      value: formatBytes(storageBytes),
      unit: 'STORAGE',
      note: '本地文件系统占用',
    },
    {
      label: '已完成',
      value: String(completed).padStart(2, '0'),
      unit: 'FINISHED',
      note: '渲染成片的项目',
    },
  ]
})

const filterCounts = computed<Record<FilterKey, number>>(() => {
  return {
    all: store.projects.length,
    draft: store.projects.filter((project) => project.status === 'created').length,
    ready: store.projects.filter((project) => project.status === 'uploaded').length,
    active: store.projects.filter((project) => ACTIVE_STATUSES.includes(project.status)).length,
    done: store.projects.filter((project) => project.status === 'completed').length,
  }
})

const filteredProjects = computed(() => {
  const query = searchQuery.value.trim().toLowerCase()

  return store.projects.filter((project) => {
    if (!matchesFilter(project, activeFilter.value)) return false
    if (!query) return true

    return (
      project.name.toLowerCase().includes(query) ||
      project.media_files.some((media) => media.file_name.toLowerCase().includes(query))
    )
  })
})

const hasActiveFilters = computed(
  () => activeFilter.value !== 'all' || searchQuery.value.trim().length > 0,
)

function matchesFilter(project: Project, filter: FilterKey): boolean {
  switch (filter) {
    case 'draft':
      return project.status === 'created'
    case 'ready':
      return project.status === 'uploaded'
    case 'active':
      return ACTIVE_STATUSES.includes(project.status)
    case 'done':
      return project.status === 'completed'
    default:
      return true
  }
}

function clearFilters() {
  activeFilter.value = 'all'
  searchQuery.value = ''
}

function handleCreated(project: Project) {
  void router.push({ name: 'project-detail', params: { projectId: project.id } })
}
</script>

<template>
  <div class="home-view">
    <section class="hero">
      <div class="hero-copy">
        <p class="eyebrow">StoryForge / Project workspace</p>
        <h1 class="hero-title">
          项目<span class="title-muted">工作台</span><span class="title-dot">.</span>
        </h1>
        <p class="hero-lede">
          上传原始素材，管理每一次剪辑。导演与剪辑 Agent
          将在同一个项目空间里接力，把零散镜头铸成完整故事。
        </p>
      </div>

      <div class="hero-side">
        <span class="hero-version">SYSTEM / 0.1</span>
        <el-button
          type="primary"
          size="large"
          class="create-button"
          @click="showCreateDialog = true"
        >
          <el-icon><Plus /></el-icon>
          <span>新建项目</span>
        </el-button>
        <p class="hero-hint">
          <span class="hint-line" aria-hidden="true"></span>
          {{ store.hasProjects ? '选择一个项目继续，或开始新的故事' : '从第一段素材开始' }}
        </p>
      </div>
    </section>

    <section class="ledger" aria-label="工作区概览">
      <div v-for="(stat, index) in stats" :key="stat.label" class="ledger-cell">
        <div class="ledger-top">
          <span class="ledger-label">{{ stat.label }}</span>
          <span class="ledger-index">{{ String(index + 1).padStart(2, '0') }}</span>
        </div>
        <div class="ledger-value">
          <strong>{{ stat.value }}</strong>
          <span>{{ stat.unit }}</span>
        </div>
        <p class="ledger-note">{{ stat.note }}</p>
      </div>
    </section>

    <section class="projects-section">
      <div class="section-toolbar">
        <div>
          <p class="eyebrow">Project index</p>
          <h2>最近项目</h2>
        </div>

        <div class="toolbar-controls">
          <el-input
            v-model="searchQuery"
            class="search-input"
            placeholder="搜索项目或素材"
            clearable
          >
            <template #prefix>
              <el-icon><Search /></el-icon>
            </template>
          </el-input>
          <el-button
            class="refresh-button"
            :loading="store.loadingProjects"
            aria-label="刷新项目列表"
            @click="store.loadProjects()"
          >
            <el-icon><RefreshRight /></el-icon>
          </el-button>
        </div>
      </div>

      <div class="filter-row">
        <div class="filter-group">
          <button
            v-for="filter in filters"
            :key="filter.key"
            type="button"
            class="filter-chip"
            :class="{ 'filter-chip--active': activeFilter === filter.key }"
            @click="activeFilter = filter.key"
          >
            {{ filter.label }}
            <span class="filter-count">{{ filterCounts[filter.key] }}</span>
          </button>
        </div>
        <span class="result-count">
          {{ String(filteredProjects.length).padStart(2, '0') }} /
          {{ String(store.projects.length).padStart(2, '0') }}
        </span>
      </div>

      <div v-if="store.listError" class="error-banner" role="alert">
        <span class="error-mark">!</span>
        <div class="error-copy">
          <strong>项目列表加载失败</strong>
          <p>{{ store.listError }}</p>
        </div>
        <el-button text @click="store.loadProjects()">重试</el-button>
      </div>

      <div v-if="store.loadingProjects && store.projects.length === 0" class="project-grid">
        <div v-for="index in 6" :key="index" class="skeleton-card">
          <div class="skeleton-poster"></div>
          <div class="skeleton-body">
            <span class="skeleton-line skeleton-line--title"></span>
            <span class="skeleton-line skeleton-line--meta"></span>
          </div>
        </div>
      </div>

      <div v-else-if="store.projects.length === 0 && !store.listError" class="empty-state">
        <span class="empty-index" aria-hidden="true">00</span>
        <span class="empty-icon" aria-hidden="true">
          <svg viewBox="0 0 48 48" fill="none">
            <rect
              x="6"
              y="11"
              width="36"
              height="26"
              rx="6"
              stroke="currentColor"
              stroke-width="1.2"
            />
            <path d="M14 11v26M34 11v26" stroke="currentColor" stroke-opacity=".25" />
            <path d="m21 19 8 5-8 5z" fill="currentColor" />
          </svg>
        </span>
        <p class="eyebrow eyebrow--plain">Empty workspace</p>
        <h3>还没有故事项目</h3>
        <p class="empty-lede">
          新建一个项目并上传视频，<br />
          StoryForge 会为它建立独立的素材、分析与渲染空间。
        </p>
        <el-button type="primary" @click="showCreateDialog = true">
          <el-icon><Plus /></el-icon>
          创建第一个项目
        </el-button>
      </div>

      <div v-else-if="filteredProjects.length === 0" class="empty-state empty-state--compact">
        <p class="eyebrow eyebrow--plain">No match</p>
        <h3>没有匹配的项目</h3>
        <p class="empty-lede">换一个关键词或筛选条件试试。</p>
        <el-button @click="clearFilters">清除筛选</el-button>
      </div>

      <div v-else class="project-grid">
        <ProjectCard
          v-for="(project, index) in filteredProjects"
          :key="project.id"
          :project="project"
          :index="index"
        />
      </div>

      <div v-if="hasActiveFilters && filteredProjects.length > 0" class="filter-footnote">
        <span>筛选结果：{{ filteredProjects.length }} 个项目</span>
        <button type="button" @click="clearFilters">显示全部</button>
      </div>
    </section>

    <footer class="page-footer">
      <span class="footer-mark">SF</span>
      <p>本地优先的工作台 · Agent pipeline arrives in phase 02</p>
      <span class="footer-phase">PHASE / 01</span>
    </footer>

    <CreateProjectDialog v-model="showCreateDialog" @created="handleCreated" />
  </div>
</template>

<style scoped>
.home-view {
  display: flex;
  flex-direction: column;
  min-height: calc(100vh - 110px);
}

.hero {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 48px;
  padding: 14px 0 42px;
  border-bottom: 1px solid var(--line);
}

.hero-copy {
  max-width: 740px;
}

.hero-title {
  margin-top: 20px;
  font-family: var(--font-display);
  font-size: clamp(46px, 6.4vw, 78px);
  font-weight: 600;
  letter-spacing: -0.045em;
  line-height: 1.02;
}

.title-muted {
  color: #696c73;
}

.title-dot {
  color: var(--ember);
}

.hero-lede {
  max-width: 560px;
  margin-top: 22px;
  color: var(--muted);
  font-size: 14px;
  line-height: 1.85;
}

.hero-side {
  display: flex;
  flex: 0 0 auto;
  align-items: flex-end;
  flex-direction: column;
  gap: 14px;
  padding-bottom: 4px;
}

.hero-version {
  color: var(--faint);
  font-family: var(--font-mono);
  font-size: 8px;
  letter-spacing: 0.16em;
}

.create-button {
  min-height: 48px;
  padding: 0 22px;
  border-radius: 12px;
  font-size: 13px;
  box-shadow: 0 12px 32px rgba(237, 139, 85, 0.16);
}

.hero-hint {
  display: flex;
  align-items: center;
  gap: 8px;
  color: var(--faint);
  font-family: var(--font-mono);
  font-size: 8px;
  letter-spacing: 0.02em;
}

.hint-line {
  width: 14px;
  height: 1px;
  background: var(--faint);
}

.ledger {
  display: grid;
  margin: 0 0 48px;
  border-bottom: 1px solid var(--line);
  grid-template-columns: repeat(4, minmax(0, 1fr));
}

.ledger-cell {
  padding: 27px 26px 24px;
  border-right: 1px solid var(--line);
}

.ledger-cell:first-child {
  padding-left: 0;
}

.ledger-cell:last-child {
  border-right: 0;
}

.ledger-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.ledger-label {
  color: var(--muted);
  font-size: 11px;
  font-weight: 500;
}

.ledger-index {
  color: #3e4147;
  font-family: var(--font-mono);
  font-size: 8px;
  letter-spacing: 0.1em;
}

.ledger-value {
  display: flex;
  align-items: baseline;
  gap: 7px;
  margin-top: 12px;
}

.ledger-value strong {
  font-family: var(--font-display);
  font-size: clamp(28px, 3vw, 38px);
  font-weight: 600;
  letter-spacing: -0.03em;
  line-height: 1;
}

.ledger-value span {
  color: var(--faint);
  font-family: var(--font-mono);
  font-size: 7px;
  letter-spacing: 0.08em;
}

.ledger-note {
  margin-top: 8px;
  color: var(--faint);
  font-size: 10px;
  line-height: 1.5;
}

.projects-section {
  flex: 1;
}

.section-toolbar {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 30px;
}

.section-toolbar h2 {
  margin-top: 9px;
  font-family: var(--font-display);
  font-size: clamp(28px, 3.2vw, 38px);
  font-weight: 600;
  letter-spacing: -0.03em;
  line-height: 1.15;
}

.toolbar-controls {
  display: flex;
  align-items: center;
  gap: 9px;
}

.search-input {
  width: 250px;
}

.search-input :deep(.el-input__wrapper) {
  min-height: 38px;
  padding: 1px 12px;
  border-radius: 10px;
  background: rgba(255, 255, 255, 0.02);
}

.search-input :deep(.el-input__inner) {
  font-size: 12px;
}

.search-input :deep(.el-input__prefix) {
  color: var(--faint);
}

.refresh-button {
  width: 38px;
  height: 38px;
  padding: 0;
  border-color: var(--line);
  border-radius: 10px;
  color: var(--muted);
  background: rgba(255, 255, 255, 0.02);
}

.refresh-button:hover {
  border-color: var(--line-strong);
  color: var(--text);
  background: rgba(255, 255, 255, 0.04);
}

.filter-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 20px;
  margin: 27px 0 25px;
}

.filter-group {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
}

.filter-chip {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  height: 30px;
  padding: 0 11px;
  border: 1px solid transparent;
  border-radius: 8px;
  color: var(--muted);
  font-size: 11px;
  cursor: pointer;
  background: transparent;
  transition:
    color 160ms ease,
    border-color 160ms ease,
    background 160ms ease;
}

.filter-chip:hover {
  color: var(--text-soft);
  background: rgba(255, 255, 255, 0.025);
}

.filter-chip--active {
  border-color: var(--line);
  color: var(--text);
  background: rgba(255, 255, 255, 0.045);
}

.filter-count {
  color: var(--faint);
  font-family: var(--font-mono);
  font-size: 8px;
}

.filter-chip--active .filter-count {
  color: var(--ember);
}

.result-count {
  flex: 0 0 auto;
  color: var(--faint);
  font-family: var(--font-mono);
  font-size: 9px;
  letter-spacing: 0.08em;
}

.project-grid {
  display: grid;
  gap: 22px;
  grid-template-columns: repeat(3, minmax(0, 1fr));
}

.error-banner {
  display: flex;
  align-items: center;
  gap: 14px;
  margin-bottom: 20px;
  padding: 14px 16px;
  border: 1px solid rgba(222, 123, 112, 0.18);
  border-radius: 12px;
  background: rgba(222, 123, 112, 0.055);
}

.error-mark {
  display: grid;
  width: 25px;
  height: 25px;
  flex: 0 0 auto;
  place-items: center;
  border: 1px solid rgba(222, 123, 112, 0.28);
  border-radius: 50%;
  color: var(--danger);
  font-family: var(--font-mono);
  font-size: 11px;
}

.error-copy {
  min-width: 0;
  flex: 1;
}

.error-copy strong {
  color: #e3aca5;
  font-size: 12px;
  font-weight: 600;
}

.error-copy p {
  margin-top: 2px;
  color: #a97d77;
  font-size: 11px;
  line-height: 1.5;
}

.skeleton-card {
  overflow: hidden;
  border: 1px solid var(--line);
  border-radius: var(--radius-xl);
  background: var(--panel);
}

.skeleton-poster,
.skeleton-line {
  background: linear-gradient(
    90deg,
    rgba(255, 255, 255, 0.025) 25%,
    rgba(255, 255, 255, 0.055) 50%,
    rgba(255, 255, 255, 0.025) 75%
  );
  background-size: 200% 100%;
  animation: shimmer 1.8s linear infinite;
}

.skeleton-poster {
  aspect-ratio: 16 / 9;
}

.skeleton-body {
  display: flex;
  flex-direction: column;
  gap: 11px;
  padding: 20px;
  border-top: 1px solid var(--line);
}

.skeleton-line {
  display: block;
  height: 10px;
  border-radius: 3px;
}

.skeleton-line--title {
  width: 62%;
  height: 16px;
}

.skeleton-line--meta {
  width: 34%;
}

.empty-state {
  position: relative;
  display: flex;
  overflow: hidden;
  align-items: center;
  flex-direction: column;
  padding: 72px 24px 66px;
  border: 1px dashed rgba(255, 255, 255, 0.12);
  border-radius: var(--radius-xl);
  text-align: center;
  background:
    radial-gradient(420px 260px at 50% 0%, rgba(237, 139, 85, 0.055), transparent 70%),
    rgba(255, 255, 255, 0.01);
}

.empty-index {
  position: absolute;
  top: -24px;
  right: 24px;
  color: rgba(255, 255, 255, 0.025);
  font-family: var(--font-display);
  font-size: 170px;
  font-weight: 700;
  letter-spacing: -0.08em;
  line-height: 1;
  pointer-events: none;
}

.empty-icon {
  display: grid;
  width: 74px;
  height: 74px;
  margin-bottom: 23px;
  place-items: center;
  border: 1px solid rgba(237, 139, 85, 0.22);
  border-radius: 50%;
  color: var(--ember);
  background: rgba(237, 139, 85, 0.06);
}

.empty-icon svg {
  width: 38px;
  height: 38px;
}

.empty-state h3 {
  margin-top: 12px;
  font-family: var(--font-display);
  font-size: 27px;
  font-weight: 600;
  letter-spacing: -0.02em;
}

.empty-lede {
  margin: 10px 0 23px;
  color: var(--muted);
  font-size: 12px;
  line-height: 1.8;
}

.empty-state--compact {
  padding: 54px 24px;
}

.empty-state--compact .empty-lede {
  margin-bottom: 18px;
}

.filter-footnote {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-top: 22px;
  padding-top: 16px;
  border-top: 1px solid var(--line);
  color: var(--faint);
  font-family: var(--font-mono);
  font-size: 9px;
  letter-spacing: 0.03em;
}

.filter-footnote button {
  padding: 0;
  border: 0;
  color: var(--muted);
  font-family: var(--font-mono);
  font-size: 9px;
  cursor: pointer;
  background: none;
  transition: color 160ms ease;
}

.filter-footnote button:hover {
  color: var(--ember);
}

.page-footer {
  display: flex;
  align-items: center;
  gap: 14px;
  margin-top: 64px;
  padding-top: 20px;
  border-top: 1px solid var(--line);
  color: var(--faint);
  font-family: var(--font-mono);
  font-size: 8px;
  letter-spacing: 0.06em;
}

.footer-mark {
  display: grid;
  width: 23px;
  height: 23px;
  place-items: center;
  border: 1px solid var(--line);
  border-radius: 6px;
  color: var(--muted);
  font-size: 8px;
}

.footer-phase {
  margin-left: auto;
  color: #44474d;
}

@media (max-width: 1240px) {
  .project-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 900px) {
  .home-view {
    min-height: auto;
  }

  .hero {
    padding-top: 8px;
  }

  .hero-title {
    font-size: clamp(42px, 10vw, 62px);
  }

  .ledger {
    margin-bottom: 38px;
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .ledger-cell:nth-child(2) {
    border-right: 0;
  }

  .ledger-cell:nth-child(-n + 2) {
    border-bottom: 1px solid var(--line);
  }

  .ledger-cell:nth-child(3) {
    padding-left: 0;
  }
}

@media (max-width: 760px) {
  .hero {
    align-items: flex-start;
    flex-direction: column;
    gap: 30px;
  }

  .hero-side {
    width: 100%;
    align-items: flex-start;
    flex-direction: row;
    flex-wrap: wrap;
    gap: 12px;
  }

  .hero-version {
    width: 100%;
  }

  .section-toolbar {
    align-items: flex-start;
    flex-direction: column;
    gap: 18px;
  }

  .toolbar-controls {
    width: 100%;
  }

  .search-input {
    flex: 1;
    width: auto;
  }

  .filter-row {
    align-items: flex-start;
    flex-direction: column;
    gap: 12px;
  }

  .filter-group {
    width: 100%;
    flex-wrap: nowrap;
    gap: 3px;
    overflow-x: auto;
    padding-bottom: 2px;
    scrollbar-width: none;
  }

  .filter-group::-webkit-scrollbar {
    display: none;
  }

  .filter-chip {
    flex: 0 0 auto;
    gap: 5px;
    padding: 0 8px;
    font-size: 10px;
  }

  .result-count {
    align-self: flex-end;
  }

  .page-footer p {
    max-width: 240px;
  }
}

@media (max-width: 580px) {
  .hero-title {
    font-size: 44px;
  }

  .ledger-cell {
    padding: 20px 16px;
  }

  .ledger-value strong {
    font-size: 28px;
  }

  .project-grid {
    gap: 16px;
    grid-template-columns: 1fr;
  }

  .empty-state {
    padding: 50px 20px;
  }

  .empty-index {
    font-size: 120px;
  }

  .page-footer {
    flex-wrap: wrap;
    margin-top: 46px;
  }

  .footer-phase {
    width: 100%;
    margin-left: 0;
  }
}
</style>