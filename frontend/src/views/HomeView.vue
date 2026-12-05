<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Plus, RefreshRight, Search } from '@element-plus/icons-vue'

import { extractErrorMessage } from '@/api/client'
import CreateProjectDialog from '@/components/CreateProjectDialog.vue'
import ProjectCard from '@/components/ProjectCard.vue'
import { useProjectStore } from '@/stores/projects'
import type { Project, ProjectStatus } from '@/types/project'
import { formatBytes, getProjectMediaCount, getProjectMediaSize } from '@/utils/format'

type FilterKey = 'all' | 'draft' | 'ready' | 'active' | 'done'

const filters: Array<{ key: FilterKey; label: string }> = [
  { key: 'all', label: '全部' },
  { key: 'draft', label: '待上传' },
  { key: 'ready', label: '待分析' },
  { key: 'active', label: '处理中' },
  { key: 'done', label: '已完成' },
]

const ACTIVE_STATUSES: ProjectStatus[] = ['analyzing', 'editing', 'rendering']
const DONE_STATUSES: ProjectStatus[] = ['analyzed', 'completed']

const store = useProjectStore()
const router = useRouter()

const showCreateDialog = ref(false)
const searchQuery = ref('')
const activeFilter = ref<FilterKey>('all')

onMounted(() => {
  void store.loadProjects()
})

const summary = computed(() => {
  const mediaCount = store.projects.reduce(
    (total, project) => total + getProjectMediaCount(project),
    0,
  )
  const storageBytes = store.projects.reduce(
    (total, project) => total + getProjectMediaSize(project),
    0,
  )
  const finished = store.projects.filter((project) =>
    DONE_STATUSES.includes(project.status),
  ).length

  return [
    { label: '项目', value: String(store.projects.length), hint: '在工作区里' },
    { label: '视频', value: String(mediaCount), hint: '已放进项目' },
    { label: '占用空间', value: formatBytes(storageBytes), hint: '保存在本地' },
    { label: '已完成', value: String(finished), hint: '分析或剪辑完成' },
  ]
})

const filterCounts = computed<Record<FilterKey, number>>(() => {
  return {
    all: store.projects.length,
    draft: store.projects.filter((project) => project.status === 'created').length,
    ready: store.projects.filter((project) => project.status === 'uploaded').length,
    active: store.projects.filter((project) => ACTIVE_STATUSES.includes(project.status)).length,
    done: store.projects.filter((project) => DONE_STATUSES.includes(project.status)).length,
  }
})

async function handleDeleteProject(project: Project): Promise<void> {
  try {
    await ElMessageBox.confirm(
      `删除「${project.name}」？项目里的素材、分析结果和剪辑工程都会一起删除，无法恢复。`,
      '删除项目',
      {
        type: 'warning',
        confirmButtonText: '删除项目',
        cancelButtonText: '取消',
        confirmButtonClass: 'el-button--danger',
      },
    )
  } catch {
    return
  }
  try {
    await store.deleteProject(project.id)
    ElMessage.success('项目已删除')
  } catch (error) {
    ElMessage.error(extractErrorMessage(error))
  }
}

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
      return DONE_STATUSES.includes(project.status)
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
        <p class="eyebrow">你的视频工作区</p>
        <h1 class="hero-title">把素材，慢慢剪成故事。</h1>
        <p class="hero-lede">
          上传视频，StoryForge 会帮你读懂画面、声音和对白，
          把零散的片段整理成可以继续剪的故事。
        </p>
      </div>

      <div class="hero-side">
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
          {{ store.hasProjects ? '挑一个项目继续，或者开始新的故事。' : '从一段视频开始就好。' }}
        </p>
      </div>
    </section>

    <section class="summary-strip" aria-label="工作区概览">
      <div v-for="item in summary" :key="item.label" class="summary-card">
        <span class="summary-label">{{ item.label }}</span>
        <strong class="summary-value">{{ item.value }}</strong>
        <span class="summary-hint">{{ item.hint }}</span>
      </div>
    </section>

    <section class="projects-section">
      <div class="section-toolbar">
        <div>
          <h2>我的项目</h2>
          <p class="section-sub">
            {{ store.projects.length ? `一共 ${store.projects.length} 个项目` : '还没有项目' }}
          </p>
        </div>

        <div class="toolbar-controls">
          <el-input
            v-model="searchQuery"
            class="search-input"
            placeholder="搜索项目或视频"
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
        <span class="result-count">显示 {{ filteredProjects.length }} 个</span>
      </div>

      <div v-if="store.listError" class="error-banner" role="alert">
        <span class="error-mark">!</span>
        <div class="error-copy">
          <strong>项目列表没加载出来</strong>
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
        <span class="empty-icon" aria-hidden="true">
          <svg viewBox="0 0 48 48" fill="none">
            <rect
              x="7"
              y="12"
              width="34"
              height="24"
              rx="7"
              stroke="currentColor"
              stroke-width="1.8"
            />
            <path d="m21 19 8.5 5-8.5 5z" fill="currentColor" />
          </svg>
        </span>
        <h3>还没有项目</h3>
        <p class="empty-lede">
          新建一个项目，把第一段视频放进来。<br />
          它会自动拥有自己的素材、分析和小小的故事空间。
        </p>
        <el-button type="primary" @click="showCreateDialog = true">
          <el-icon><Plus /></el-icon>
          新建第一个项目
        </el-button>
      </div>

      <div v-else-if="filteredProjects.length === 0" class="empty-state empty-state--compact">
        <h3>没有找到匹配的项目</h3>
        <p class="empty-lede">换个关键词，或者看看全部项目。</p>
        <el-button @click="clearFilters">看看全部</el-button>
      </div>

      <div v-else class="project-grid">
        <ProjectCard
          v-for="project in filteredProjects"
          :key="project.id"
          :project="project"
          @delete="handleDeleteProject"
        />
      </div>

      <div v-if="hasActiveFilters && filteredProjects.length > 0" class="filter-footnote">
        <span>当前筛选出 {{ filteredProjects.length }} 个项目</span>
        <button type="button" @click="clearFilters">显示全部</button>
      </div>
    </section>

    <footer class="page-footer">
      <span>StoryForge</span>
      <p>把零散镜头，整理成你喜欢的样子。</p>
      <span>本地优先</span>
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
  padding: 10px 0 34px;
}

.hero-copy {
  max-width: 720px;
}

.hero-title {
  margin-top: 14px;
  font-family: var(--font-display);
  font-size: clamp(38px, 5.4vw, 62px);
  font-weight: 700;
  letter-spacing: -0.035em;
  line-height: 1.15;
}

.hero-lede {
  max-width: 540px;
  margin-top: 18px;
  color: var(--muted);
  font-size: 14px;
  line-height: 1.85;
}

.hero-side {
  display: flex;
  flex: 0 0 auto;
  align-items: flex-end;
  flex-direction: column;
  gap: 10px;
  padding-bottom: 4px;
}

.create-button {
  min-height: 46px;
  padding: 0 20px;
  border-radius: 12px;
  font-size: 13px;
  box-shadow: 0 8px 20px rgba(76, 140, 116, 0.16);
}

.hero-hint {
  color: var(--faint);
  font-size: 11px;
}

.summary-strip {
  display: grid;
  gap: 10px;
  margin-bottom: 40px;
  grid-template-columns: repeat(4, minmax(0, 1fr));
}

.summary-card {
  display: flex;
  min-height: 94px;
  flex-direction: column;
  justify-content: center;
  gap: 2px;
  padding: 15px 17px;
  border: 1px solid var(--line);
  border-radius: 16px;
  background: #ffffff;
}

.summary-label {
  color: var(--muted);
  font-size: 11px;
}

.summary-value {
  color: var(--text);
  font-family: var(--font-display);
  font-size: 24px;
  font-weight: 700;
  letter-spacing: -0.02em;
  line-height: 1.25;
}

.summary-hint {
  color: var(--faint);
  font-size: 10px;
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
  font-family: var(--font-display);
  font-size: clamp(24px, 2.7vw, 32px);
  font-weight: 700;
  letter-spacing: -0.02em;
  line-height: 1.25;
}

.section-sub {
  margin-top: 3px;
  color: var(--muted);
  font-size: 12px;
}

.toolbar-controls {
  display: flex;
  align-items: center;
  gap: 8px;
}

.search-input {
  width: 240px;
}

.search-input :deep(.el-input__wrapper) {
  min-height: 38px;
  padding: 1px 12px;
  border-radius: 10px;
  background: #ffffff;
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
  background: #ffffff;
}

.refresh-button:hover {
  border-color: var(--line-strong);
  color: var(--text);
  background: var(--surface-soft);
}

.filter-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 20px;
  margin: 22px 0 20px;
}

.filter-group {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.filter-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 32px;
  padding: 0 12px;
  border: 1px solid transparent;
  border-radius: 999px;
  color: var(--muted);
  font-size: 12px;
  cursor: pointer;
  background: transparent;
  transition:
    color 160ms ease,
    border-color 160ms ease,
    background 160ms ease;
}

.filter-chip:hover {
  color: var(--text-soft);
  background: var(--surface-soft);
}

.filter-chip--active {
  border-color: #d8e9e0;
  color: var(--ember-bright);
  background: var(--ember-soft);
}

.filter-count {
  color: var(--faint);
  font-size: 10px;
}

.filter-chip--active .filter-count {
  color: var(--ember);
}

.result-count {
  flex: 0 0 auto;
  color: var(--faint);
  font-size: 11px;
}

.project-grid {
  display: grid;
  gap: 18px;
  grid-template-columns: repeat(3, minmax(0, 1fr));
}

.error-banner {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 20px;
  padding: 13px 15px;
  border: 1px solid #f0d3cf;
  border-radius: 14px;
  background: #fdf4f2;
}

.error-mark {
  display: grid;
  width: 24px;
  height: 24px;
  flex: 0 0 auto;
  place-items: center;
  border-radius: 50%;
  color: #b55f54;
  font-size: 13px;
  font-weight: 700;
  background: #fbe7e4;
}

.error-copy {
  min-width: 0;
  flex: 1;
}

.error-copy strong {
  color: #a8584d;
  font-size: 12px;
  font-weight: 600;
}

.error-copy p {
  margin-top: 1px;
  color: #a97a73;
  font-size: 11px;
  line-height: 1.5;
}

.skeleton-card {
  overflow: hidden;
  border: 1px solid var(--line);
  border-radius: 18px;
  background: #ffffff;
}

.skeleton-poster,
.skeleton-line {
  background: linear-gradient(
    90deg,
    #f1f5f1 25%,
    #e7ede8 50%,
    #f1f5f1 75%
  );
  background-size: 200% 100%;
  animation: shimmer 1.8s linear infinite;
}

.skeleton-poster {
  aspect-ratio: 16 / 10;
}

.skeleton-body {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 16px 18px 18px;
}

.skeleton-line {
  display: block;
  height: 10px;
  border-radius: 5px;
}

.skeleton-line--title {
  width: 62%;
  height: 16px;
}

.skeleton-line--meta {
  width: 34%;
}

.empty-state {
  display: flex;
  align-items: center;
  flex-direction: column;
  padding: 66px 24px 62px;
  border: 1px dashed var(--line-strong);
  border-radius: 20px;
  text-align: center;
  background: #ffffff;
}

.empty-icon {
  display: grid;
  width: 68px;
  height: 68px;
  margin-bottom: 18px;
  place-items: center;
  border-radius: 22px;
  color: var(--ember);
  background: var(--ember-soft);
}

.empty-icon svg {
  width: 36px;
  height: 36px;
}

.empty-state h3 {
  font-family: var(--font-display);
  font-size: 22px;
  font-weight: 700;
  letter-spacing: -0.02em;
}

.empty-lede {
  margin: 8px 0 20px;
  color: var(--muted);
  font-size: 12px;
  line-height: 1.8;
}

.empty-state--compact {
  padding: 50px 24px;
}

.empty-state--compact .empty-lede {
  margin-bottom: 16px;
}

.filter-footnote {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-top: 20px;
  padding-top: 14px;
  border-top: 1px solid var(--line);
  color: var(--faint);
  font-size: 11px;
}

.filter-footnote button {
  padding: 0;
  border: 0;
  color: var(--ember);
  font-size: 11px;
  cursor: pointer;
  background: none;
}

.filter-footnote button:hover {
  color: var(--ember-bright);
}

.page-footer {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-top: 56px;
  padding-top: 18px;
  border-top: 1px solid var(--line);
  color: var(--faint);
  font-size: 11px;
}

.page-footer p {
  color: var(--muted);
}

.page-footer span:last-child {
  margin-left: auto;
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

  .summary-strip {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .hero-title {
    font-size: clamp(36px, 9vw, 52px);
  }
}

@media (max-width: 760px) {
  .hero {
    align-items: flex-start;
    flex-direction: column;
    gap: 22px;
  }

  .hero-side {
    width: 100%;
    align-items: flex-start;
    flex-direction: row;
    flex-wrap: wrap;
    gap: 12px;
  }

  .section-toolbar {
    align-items: flex-start;
    flex-direction: column;
    gap: 16px;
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
    gap: 10px;
  }

  .filter-group {
    width: 100%;
    flex-wrap: wrap;
    gap: 4px;
  }

  .filter-chip {
    flex: 0 0 auto;
    height: 30px;
    padding: 0 9px;
    gap: 4px;
    font-size: 11px;
  }

  .result-count {
    align-self: flex-end;
  }

  .page-footer p {
    max-width: 220px;
  }
}

@media (max-width: 580px) {
  .hero-title {
    font-size: clamp(28px, 8.2vw, 34px);
  }

  .summary-card {
    min-height: 84px;
    padding: 13px 14px;
  }

  .summary-value {
    font-size: 21px;
  }

  .project-grid {
    gap: 14px;
    grid-template-columns: 1fr;
  }

  .empty-state {
    padding: 48px 20px;
  }

  .page-footer {
    flex-wrap: wrap;
    margin-top: 40px;
  }

  .page-footer span:last-child {
    width: 100%;
    margin-left: 0;
  }
}
</style>