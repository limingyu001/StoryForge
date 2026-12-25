
<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { Close, Plus, Refresh, Search } from '@element-plus/icons-vue'

import { extractErrorMessage } from '@/api/client'
import CreateProjectDialog from '@/components/CreateProjectDialog.vue'
import ProjectCard from '@/components/ProjectCard.vue'
import { useProjectStore } from '@/stores/projects'
import type { Project, ProjectStatus } from '@/types/project'
import { formatBytes, getProjectMediaCount, getProjectMediaSize } from '@/utils/format'

type FilterKey = 'all' | 'draft' | 'ready' | 'active' | 'done'

interface FilterEntry {
  key: FilterKey
  label: string
  hint: string
}

const filters: Array<FilterEntry> = [
  { key: 'all', label: '全部', hint: '工作区里的每一个项目' },
  { key: 'draft', label: '待上传', hint: '建好了，还没放视频' },
  { key: 'ready', label: '待分析', hint: '视频到位，等待解析' },
  { key: 'active', label: '处理中', hint: '分析或导出正在跑' },
  { key: 'done', label: '已完成', hint: '分析或剪辑结束' },
]

const ACTIVE_STATUSES: ProjectStatus[] = ['analyzing', 'editing', 'rendering']
const DONE_STATUSES: ProjectStatus[] = ['analyzed', 'completed']

const store = useProjectStore()
const router = useRouter()

const showCreateDialog = ref(false)
const searchQuery = ref('')
const activeFilter = ref<FilterKey>('all')
/** 竖屏、平板与两列布局下全部项目使用同一张网格，让首屏直接露出成对的作品。 */
const compactGallery = ref(false)
let compactGalleryQuery: MediaQueryList | null = null

/** 危险操作走站内粗框弹窗，不用浏览器原生 confirm，也不用默认圆角弹窗。 */
const pendingDelete = ref<Project | null>(null)
const deleting = ref(false)
let deleteReturnFocus: HTMLElement | null = null

/** 站内一次性提示条，替代浮层消息。 */
const toast = ref<{ text: string; tone: 'ok' | 'bad' } | null>(null)
let toastTimer: ReturnType<typeof setTimeout> | undefined

function showToast(text: string, tone: 'ok' | 'bad' = 'ok') {
  toast.value = { text, tone }
  if (toastTimer) clearTimeout(toastTimer)
  toastTimer = setTimeout(() => {
    toast.value = null
  }, 2800)
}

function onKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape' && pendingDelete.value) {
    event.preventDefault()
    cancelDelete()
  }
}

function syncGalleryLayout(event?: MediaQueryListEvent) {
  compactGallery.value = event?.matches ?? compactGalleryQuery?.matches ?? false
}

onMounted(() => {
  void store.loadProjects()
  window.addEventListener('keydown', onKeydown)
  compactGalleryQuery = window.matchMedia('(max-width: 1180px)')
  syncGalleryLayout()
  compactGalleryQuery.addEventListener('change', syncGalleryLayout)
})

onUnmounted(() => {
  window.removeEventListener('keydown', onKeydown)
  compactGalleryQuery?.removeEventListener('change', syncGalleryLayout)
  compactGalleryQuery = null
  if (toastTimer) clearTimeout(toastTimer)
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
    { label: '素材', value: String(mediaCount), hint: '视频、音频与图片' },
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

function askDelete(project: Project) {
  deleteReturnFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null
  pendingDelete.value = project
}

function cancelDelete() {
  if (deleting.value) return
  pendingDelete.value = null
  deleteReturnFocus?.focus()
  deleteReturnFocus = null
}

async function confirmDelete(): Promise<void> {
  const project = pendingDelete.value
  if (!project) return
  deleting.value = true
  try {
    await store.deleteProject(project.id)
    showToast('项目已删除')
    pendingDelete.value = null
    deleteReturnFocus = null
  } catch (error) {
    showToast(extractErrorMessage(error) || '删除失败', 'bad')
  } finally {
    deleting.value = false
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

/** 项目较多时把最近更新的一张做成主视觉；筛选时恢复为紧凑的结果网格。 */
const spotlightProject = computed<Project | null>(() => {
  if (compactGallery.value || hasActiveFilters.value || filteredProjects.value.length < 4) {
    return null
  }
  return filteredProjects.value[0] ?? null
})

const libraryProjects = computed(() =>
  spotlightProject.value ? filteredProjects.value.slice(1) : filteredProjects.value,
)

const collectionTitle = computed(() => {
  if (hasActiveFilters.value) return '筛选结果'
  return spotlightProject.value ? '更多项目' : '全部项目'
})

const collectionKicker = computed(() =>
  hasActiveFilters.value ? 'FILTERED RESULTS' : 'THE COLLECTION',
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
  <div class="projects-page">
    <main class="page-shell">
      <header class="page-head">
        <div class="page-intro">
          <p class="page-kicker">
            <span class="page-kicker__badge">STORYFORGE</span>
            <i aria-hidden="true"></i>
            PROJECT ARCHIVE
          </p>
          <h1>我的项目<span aria-hidden="true">.</span></h1>
          <p class="page-lede">每一段素材，都在等一个好故事。</p>
        </div>

        <div class="page-actions">
          <button
            type="button"
            class="btn btn--ghost"
            :class="{ 'is-loading': store.loadingProjects }"
            :disabled="store.loadingProjects"
            title="刷新项目列表"
            @click="store.loadProjects()"
          >
            <el-icon><Refresh /></el-icon>
            <span>{{ store.loadingProjects ? '刷新中' : '刷新' }}</span>
          </button>
          <button type="button" class="btn btn--primary" @click="showCreateDialog = true">
            <el-icon><Plus /></el-icon>
            <span>新建项目</span>
          </button>
        </div>

        <dl class="project-ledger" aria-label="工作区概览">
          <div v-for="item in summary" :key="item.label" class="ledger-item">
            <dt>{{ item.label }}</dt>
            <dd>{{ item.value }}</dd>
            <span class="ledger-item__hint">{{ item.hint }}</span>
          </div>
        </dl>
      </header>

      <section class="library-toolbar" aria-label="项目筛选与搜索">
        <nav class="filter-tabs" aria-label="项目筛选">
          <button
            v-for="filter in filters"
            :key="filter.key"
            type="button"
            class="filter-tab"
            :class="{ 'is-active': activeFilter === filter.key }"
            :aria-pressed="activeFilter === filter.key"
            :title="filter.hint"
            @click="activeFilter = filter.key"
          >
            {{ filter.label }}
            <span class="filter-tab__count">{{ filterCounts[filter.key] }}</span>
          </button>
        </nav>

        <div class="toolbar-tools">
          <label class="search-box">
            <el-icon class="search-box__icon"><Search /></el-icon>
            <input
              v-model="searchQuery"
              type="search"
              placeholder="搜索项目或素材文件"
              aria-label="搜索项目或素材文件"
            />
            <button
              v-if="searchQuery"
              type="button"
              class="search-clear"
              aria-label="清空搜索"
              @click="searchQuery = ''"
            >
              <el-icon><Close /></el-icon>
            </button>
          </label>
          <span class="result-count" aria-live="polite">
            显示 <b>{{ filteredProjects.length }}</b> 个
          </span>
        </div>
      </section>

      <div v-if="store.listError" class="error-banner" role="alert">
        <span class="error-banner__mark" aria-hidden="true">!</span>
        <div>
          <strong>项目列表没有加载出来</strong>
          <p>{{ store.listError }}</p>
        </div>
        <button
          type="button"
          class="btn btn--paper btn--sm"
          :disabled="store.loadingProjects"
          @click="store.loadProjects()"
        >
          重试
        </button>
      </div>

      <section class="library-content" aria-label="项目列表">
        <span class="visually-hidden" aria-live="polite">
          {{ store.loadingProjects ? '正在加载项目' : `共 ${filteredProjects.length} 个项目` }}
        </span>

        <div
          v-if="store.loadingProjects && store.projects.length === 0"
          class="project-grid"
          aria-hidden="true"
        >
          <div v-for="index in 6" :key="index" class="skeleton-card">
            <div class="skeleton-cover"></div>
            <div class="skeleton-body">
              <span class="skeleton-line skeleton-line--title"></span>
              <span class="skeleton-line skeleton-line--meta"></span>
            </div>
            <div class="skeleton-foot">
              <span class="skeleton-line skeleton-line--date"></span>
              <span class="skeleton-line skeleton-line--action"></span>
            </div>
          </div>
        </div>

        <div
          v-else-if="store.projects.length === 0 && !store.listError"
          class="library-empty"
        >
          <div class="empty-reel" aria-hidden="true">
            <svg viewBox="0 0 64 64">
              <circle cx="32" cy="32" r="25" />
              <circle cx="32" cy="32" r="5" />
              <circle cx="32" cy="17" r="4" />
              <circle cx="45" cy="27" r="4" />
              <circle cx="40" cy="43" r="4" />
              <circle cx="24" cy="43" r="4" />
              <circle cx="19" cy="27" r="4" />
            </svg>
          </div>
          <p class="empty-kicker">SCENE 01 · TAKE 01</p>
          <h2>第一幕，等你开场</h2>
          <p class="empty-copy">新建一个项目，把视频、图片或声音放进来。故事板会替你记住每一个值得留下的画面。</p>
          <button type="button" class="btn btn--primary" @click="showCreateDialog = true">
            <el-icon><Plus /></el-icon>
            <span>新建第一个项目</span>
          </button>
        </div>

        <div
          v-else-if="!store.listError && filteredProjects.length === 0"
          class="library-empty library-empty--small"
        >
          <div class="filter-empty__icon" aria-hidden="true">
            <el-icon><Search /></el-icon>
          </div>
          <p class="empty-kicker">NO MATCHES</p>
          <h2>没有找到匹配的项目</h2>
          <p class="empty-copy">换个关键词，或者回到全部项目里继续找。</p>
          <button type="button" class="btn btn--paper" @click="clearFilters">清空筛选</button>
        </div>

        <template v-else-if="filteredProjects.length > 0">
          <div v-if="spotlightProject" class="spotlight">
            <ProjectCard
              :project="spotlightProject"
              featured
              @delete="askDelete"
            />
          </div>

          <section v-if="libraryProjects.length > 0" class="collection">
            <div class="collection-head">
              <div>
                <p class="collection-kicker">{{ collectionKicker }}</p>
                <h2>
                  {{ collectionTitle }}
                  <span>{{ libraryProjects.length }}</span>
                </h2>
              </div>
              <button
                v-if="hasActiveFilters"
                type="button"
                class="collection-clear"
                @click="clearFilters"
              >
                清空筛选
                <el-icon><Close /></el-icon>
              </button>
              <p v-else class="collection-note">
                {{ spotlightProject ? '接着最近的故事往下写' : '按最近更新时间排列' }}
              </p>
            </div>

            <div class="project-grid">
              <ProjectCard
                v-for="project in libraryProjects"
                :key="project.id"
                :project="project"
                @delete="askDelete"
              />
            </div>
          </section>
        </template>
      </section>
    </main>

    <CreateProjectDialog v-model="showCreateDialog" @created="handleCreated" />

    <div
      v-if="pendingDelete"
      class="modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-labelledby="sf-delete-title"
      @click.self="cancelDelete"
    >
      <div class="delete-modal">
        <p class="delete-modal__kicker">DELETE PROJECT · 不可恢复</p>
        <h2 id="sf-delete-title">{{ pendingDelete.name }}</h2>
        <p>项目里的素材、分析结果和剪辑工程都会一起删除。</p>
        <div class="delete-modal__actions">
          <button
            type="button"
            class="btn btn--ghost btn--sm"
            :disabled="deleting"
            @click="cancelDelete"
          >
            取消
          </button>
          <button
            type="button"
            class="btn btn--danger btn--sm"
            :disabled="deleting"
            @click="confirmDelete"
          >
            {{ deleting ? '正在删除…' : '删除项目' }}
          </button>
        </div>
        <p class="delete-modal__hint">ESC 关闭 · 点击遮罩关闭</p>
      </div>
    </div>

    <div v-if="toast" class="wall-toast" :class="`wall-toast--${toast.tone}`" role="status">
      {{ toast.text }}
    </div>
  </div>
</template>

<style scoped>
.projects-page {
  position: relative;
  isolation: isolate;
  min-height: calc(100vh - var(--topbar-h));
  overflow-x: clip;
  color: var(--ink-900);
  background-color: #d2a878;
  background-image:
    radial-gradient(circle at 16% 0%, rgba(255, 238, 207, 0.34), transparent 39%),
    radial-gradient(circle at 91% 84%, rgba(85, 49, 24, 0.3), transparent 46%),
    linear-gradient(145deg, rgba(255, 243, 217, 0.08), transparent 37%),
    var(--grain);
  background-size: auto, auto, auto, 176px 176px;
}

.projects-page::before {
  position: absolute;
  inset: 0;
  z-index: -1;
  background:
    radial-gradient(
      circle at 92% -4%,
      transparent 0 124px,
      rgba(255, 244, 222, 0.11) 125px 127px,
      transparent 128px 166px,
      rgba(255, 244, 222, 0.08) 167px 169px,
      transparent 170px
    );
  content: "";
  pointer-events: none;
}

.page-shell {
  position: relative;
  width: min(1500px, 100%);
  margin: 0 auto;
  padding: 28px 32px 64px;
}

/* ---------- 页首 ---------- */

.page-head {
  display: grid;
  grid-template-columns: minmax(270px, 1fr) auto minmax(400px, 520px);
  align-items: end;
  gap: 22px 24px;
}

.page-intro {
  min-width: 0;
}

.page-kicker {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 9px;
  color: rgba(35, 28, 22, 0.68);
  font-family: var(--font-mono);
  font-size: 10px;
  font-weight: 700;
  letter-spacing: 0.13em;
  line-height: 1.4;
  text-transform: uppercase;
}

.page-kicker__badge {
  padding: 3px 6px 2px;
  color: var(--paper-50);
  background: var(--ink-900);
  border-radius: 3px;
  letter-spacing: 0.09em;
}

.page-kicker i {
  width: 22px;
  height: 1px;
  background: rgba(35, 28, 22, 0.38);
}

.page-intro h1 {
  color: var(--ink-900);
  font-family: var(--font-display);
  font-size: clamp(42px, 4.1vw, 56px);
  font-weight: 700;
  line-height: 1.04;
  letter-spacing: -0.04em;
  text-shadow: 0 1px 0 rgba(255, 243, 218, 0.3);
}

.page-intro h1 span {
  display: inline-block;
  margin-left: 2px;
  color: var(--thread-600);
  font-family: Georgia, "Times New Roman", serif;
  font-size: 0.92em;
  line-height: 0;
  transform: translateY(-1px);
}

.page-lede {
  margin-top: 10px;
  color: rgba(35, 28, 22, 0.74);
  font-size: 13.5px;
  letter-spacing: 0.025em;
  line-height: 1.6;
}

.page-actions {
  display: flex;
  align-items: center;
  gap: 10px;
  padding-bottom: 3px;
}

/* ---------- 按钮 ---------- */

.btn {
  display: inline-flex;
  min-height: 42px;
  align-items: center;
  justify-content: center;
  gap: 6px;
  padding: 0 16px;
  border: 1px solid transparent;
  border-radius: 5px;
  font-size: 13px;
  font-weight: 700;
  line-height: 1;
  white-space: nowrap;
  transition:
    transform var(--dur-fast) var(--ease-paper),
    box-shadow var(--dur-fast) var(--ease-paper),
    background-color var(--dur-fast) var(--ease-paper),
    border-color var(--dur-fast) var(--ease-paper);
}

.btn .el-icon {
  font-size: 15px;
}

.btn:hover:not(:disabled) {
  transform: translateY(-1px);
}

.btn:active:not(:disabled) {
  transform: translateY(1px);
}

.btn:disabled {
  cursor: not-allowed;
  opacity: 0.58;
}

.btn--sm {
  min-height: 34px;
  padding: 0 13px;
  font-size: 12px;
}

.btn--primary {
  color: var(--paper-50);
  background: var(--thread-600);
  border-color: var(--thread-700);
  box-shadow:
    0 1px 0 rgba(255, 255, 255, 0.2) inset,
    0 3px 0 rgba(70, 24, 17, 0.26),
    0 10px 20px -12px rgba(76, 31, 20, 0.72);
}

.btn--primary:hover:not(:disabled) {
  background: var(--thread-700);
  box-shadow:
    0 1px 0 rgba(255, 255, 255, 0.16) inset,
    0 5px 0 rgba(70, 24, 17, 0.2),
    0 14px 24px -12px rgba(76, 31, 20, 0.72);
}

.btn--primary .el-icon {
  color: #ffe5a6;
  font-size: 16px;
}

.btn--ghost {
  color: var(--ink-900);
  background: rgba(252, 248, 238, 0.62);
  border-color: rgba(35, 28, 22, 0.3);
  box-shadow: 0 1px 0 rgba(255, 255, 255, 0.32) inset;
  backdrop-filter: blur(8px);
}

.btn--ghost:hover:not(:disabled),
.btn--paper:hover:not(:disabled) {
  background: var(--paper-50);
  border-color: rgba(35, 28, 22, 0.56);
  box-shadow: 0 6px 14px -10px rgba(48, 28, 11, 0.65);
}

.btn--paper {
  color: var(--ink-900);
  background: var(--paper-50);
  border-color: rgba(35, 28, 22, 0.28);
  box-shadow: 0 2px 0 rgba(35, 28, 22, 0.14);
}

.btn--danger {
  color: var(--paper-50);
  background: var(--danger);
  border-color: #84231c;
  box-shadow: 0 2px 0 rgba(70, 24, 17, 0.25);
}

.btn--danger:hover:not(:disabled) {
  background: var(--thread-700);
}

.btn.is-loading .el-icon {
  animation: button-spin 0.9s linear infinite;
}

@keyframes button-spin {
  to {
    transform: rotate(360deg);
  }
}

/* ---------- 工作区数据 ---------- */

.project-ledger {
  display: grid;
  min-width: 0;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  margin: 0;
  overflow: hidden;
  background: rgba(252, 248, 238, 0.8);
  border: 1px solid rgba(49, 35, 22, 0.25);
  border-radius: 7px;
  box-shadow:
    0 1px 0 rgba(255, 255, 255, 0.72) inset,
    0 2px 3px rgba(35, 28, 22, 0.08),
    0 18px 32px -25px rgba(45, 25, 8, 0.78);
  backdrop-filter: blur(8px);
}

.ledger-item {
  --stat-accent: var(--thread-600);
  position: relative;
  display: grid;
  min-width: 0;
  align-content: center;
  padding: 11px 13px 10px;
  border-left: 1px solid rgba(35, 28, 22, 0.11);
}

.ledger-item:first-child {
  border-left: 0;
}

.ledger-item::before {
  position: absolute;
  top: 0;
  right: 0;
  left: 0;
  height: 3px;
  background: var(--stat-accent);
  content: "";
  opacity: 0.9;
}

.ledger-item:nth-child(2) {
  --stat-accent: #b8791a;
}

.ledger-item:nth-child(3) {
  --stat-accent: #416675;
}

.ledger-item:nth-child(4) {
  --stat-accent: #3e6a4e;
}

.ledger-item dt {
  color: var(--ink-500);
  font-size: 10.5px;
  font-weight: 600;
  letter-spacing: 0.045em;
  line-height: 1.4;
}

.ledger-item dd {
  margin: 1px 0 0;
  color: var(--ink-900);
  font-family: var(--font-display);
  font-size: clamp(21px, 1.75vw, 25px);
  font-variant-numeric: tabular-nums;
  font-weight: 700;
  letter-spacing: -0.025em;
  line-height: 1.2;
  white-space: nowrap;
}

.ledger-item__hint {
  margin-top: 1px;
  overflow: hidden;
  color: var(--ink-500);
  font-size: 9.5px;
  letter-spacing: 0.01em;
  line-height: 1.4;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* ---------- 深色工具栏 ---------- */

.library-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  margin-top: 22px;
  padding: 9px 11px;
  color: var(--paper-50);
  background:
    radial-gradient(70% 160% at 4% 0%, rgba(255, 218, 144, 0.08), transparent 60%),
    linear-gradient(180deg, #2d251f, #201a15);
  border: 1px solid rgba(255, 247, 229, 0.09);
  border-radius: 7px;
  box-shadow:
    0 1px 0 rgba(255, 255, 255, 0.08) inset,
    0 16px 28px -20px rgba(30, 18, 8, 0.9);
}

.filter-tabs {
  display: flex;
  min-width: 0;
  align-items: center;
  gap: 2px;
  overflow-x: auto;
  scrollbar-width: none;
}

.filter-tabs::-webkit-scrollbar {
  display: none;
}

.filter-tab {
  display: inline-flex;
  min-height: 35px;
  flex: 0 0 auto;
  align-items: center;
  gap: 6px;
  padding: 0 12px;
  color: rgba(252, 248, 238, 0.67);
  background: transparent;
  border: 1px solid transparent;
  border-radius: 4px;
  font-size: 12.5px;
  font-weight: 600;
  line-height: 1;
  white-space: nowrap;
  transition:
    color var(--dur-fast),
    background-color var(--dur-fast),
    border-color var(--dur-fast);
}

.filter-tab:hover {
  color: var(--paper-50);
  background: rgba(252, 248, 238, 0.08);
}

.filter-tab.is-active {
  color: var(--ink-900);
  background: linear-gradient(180deg, #f1d47e, #e8c35f);
  border-color: rgba(255, 245, 208, 0.5);
  box-shadow:
    0 1px 0 rgba(255, 255, 255, 0.42) inset,
    0 2px 0 rgba(0, 0, 0, 0.22);
  font-weight: 700;
}

.filter-tab__count {
  min-width: 18px;
  padding: 2px 5px;
  color: rgba(252, 248, 238, 0.68);
  background: rgba(252, 248, 238, 0.1);
  border-radius: 3px;
  font-family: var(--font-mono);
  font-size: 9px;
  font-weight: 700;
  line-height: 1.25;
  text-align: center;
}

.filter-tab.is-active .filter-tab__count {
  color: var(--ink-900);
  background: rgba(35, 28, 22, 0.12);
}

.toolbar-tools {
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 12px;
}

.search-box {
  display: flex;
  width: min(252px, 34vw);
  height: 36px;
  align-items: center;
  gap: 7px;
  padding: 0 10px;
  background: rgba(252, 248, 238, 0.075);
  border: 1px solid rgba(252, 248, 238, 0.14);
  border-radius: 4px;
  transition:
    background-color var(--dur-fast),
    border-color var(--dur-fast),
    box-shadow var(--dur-fast);
}

.search-box:focus-within {
  background: rgba(252, 248, 238, 0.11);
  border-color: rgba(241, 212, 126, 0.68);
  box-shadow: 0 0 0 2px rgba(241, 212, 126, 0.12);
}

.search-box__icon {
  flex: 0 0 auto;
  color: rgba(252, 248, 238, 0.5);
  font-size: 15px;
}

.search-box input {
  width: 100%;
  min-width: 0;
  height: 100%;
  padding: 0;
  color: var(--paper-50);
  background: transparent;
  border: 0;
  outline: 0;
  font: inherit;
  font-size: 12px;
}

.search-box input::-webkit-search-cancel-button {
  display: none;
}

.search-box input::placeholder {
  color: rgba(252, 248, 238, 0.43);
}

.search-clear {
  display: grid;
  width: 22px;
  height: 22px;
  flex: 0 0 auto;
  padding: 0;
  color: rgba(252, 248, 238, 0.55);
  background: rgba(252, 248, 238, 0.08);
  border: 0;
  border-radius: 50%;
  place-items: center;
}

.search-clear:hover {
  color: var(--ink-900);
  background: var(--note-yellow);
}

.search-clear .el-icon {
  font-size: 12px;
}

.result-count {
  min-width: 70px;
  color: rgba(252, 248, 238, 0.58);
  font-family: var(--font-mono);
  font-size: 10.5px;
  letter-spacing: 0.02em;
  text-align: right;
  white-space: nowrap;
}

.result-count b {
  color: var(--note-yellow);
  font-size: 12px;
  font-weight: 700;
}

/* ---------- 错误与加载 ---------- */

.error-banner {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-top: 16px;
  padding: 12px 14px;
  background: #f8e4dc;
  border: 1px solid rgba(166, 47, 37, 0.36);
  border-left: 4px solid var(--thread-600);
  border-radius: 6px;
  box-shadow: var(--shadow-paper-sm);
}

.error-banner__mark {
  display: grid;
  width: 26px;
  height: 26px;
  flex: 0 0 auto;
  color: var(--paper-50);
  background: var(--danger);
  border-radius: 50%;
  font-family: var(--font-mono);
  font-weight: 700;
  place-items: center;
}

.error-banner div {
  flex: 1 1 auto;
  min-width: 0;
}

.error-banner strong {
  font-size: 13px;
}

.error-banner p {
  color: var(--ink-700);
  font-size: 12px;
}

.library-content {
  position: relative;
}

.visually-hidden {
  position: absolute;
  width: 1px;
  height: 1px;
  padding: 0;
  overflow: hidden;
  clip: rect(0, 0, 0, 0);
  white-space: nowrap;
  border: 0;
}

.project-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  align-items: stretch;
  gap: 20px;
}

.library-content > .project-grid {
  margin-top: 22px;
}

.skeleton-card {
  overflow: hidden;
  background: rgba(252, 248, 238, 0.62);
  border: 1px solid rgba(49, 35, 22, 0.17);
  border-radius: 7px;
  box-shadow: 0 12px 24px -20px rgba(48, 29, 12, 0.56);
}

.skeleton-cover {
  aspect-ratio: 16 / 9;
  background: rgba(35, 28, 22, 0.13);
}

.skeleton-cover,
.skeleton-line {
  background-image: linear-gradient(
    100deg,
    rgba(252, 248, 238, 0.26) 20%,
    rgba(255, 251, 240, 0.68) 50%,
    rgba(252, 248, 238, 0.26) 80%
  );
  background-size: 200% 100%;
  animation: skeleton-sweep 1.45s ease-in-out infinite;
}

.skeleton-body {
  display: grid;
  gap: 11px;
  padding: 17px 16px 16px;
}

.skeleton-line {
  display: block;
  height: 10px;
  border-radius: 3px;
}

.skeleton-line--title {
  width: 58%;
  height: 19px;
  background-color: rgba(35, 28, 22, 0.14);
}

.skeleton-line--meta {
  width: 72%;
}

.skeleton-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 13px 16px 14px;
  border-top: 1px dashed rgba(35, 28, 22, 0.13);
}

.skeleton-line--date {
  width: 31%;
}

.skeleton-line--action {
  width: 23%;
  height: 22px;
  background-color: rgba(35, 28, 22, 0.12);
}

@keyframes skeleton-sweep {
  from {
    background-position: 180% 0;
  }
  to {
    background-position: -20% 0;
  }
}

/* ---------- 主卡与项目网格 ---------- */

.spotlight {
  margin-top: 22px;
}

.collection {
  margin-top: 26px;
}

.collection-head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 14px;
  color: var(--ink-900);
}

.collection-kicker {
  margin-bottom: 3px;
  color: rgba(35, 28, 22, 0.56);
  font-family: var(--font-mono);
  font-size: 9.5px;
  font-weight: 700;
  letter-spacing: 0.14em;
  line-height: 1.4;
}

.collection-head h2 {
  display: flex;
  align-items: center;
  gap: 8px;
  font-family: var(--font-display);
  font-size: 25px;
  font-weight: 700;
  letter-spacing: -0.02em;
  line-height: 1.15;
  text-shadow: 0 1px 0 rgba(255, 243, 218, 0.25);
}

.collection-head h2 span {
  display: inline-grid;
  min-width: 24px;
  height: 22px;
  padding: 0 6px;
  color: var(--paper-50);
  background: var(--ink-900);
  border-radius: 3px;
  font-family: var(--font-mono);
  font-size: 10px;
  font-weight: 700;
  letter-spacing: 0;
  line-height: 1;
  place-items: center;
  transform: translateY(1px);
}

.collection-note {
  padding-bottom: 2px;
  color: rgba(35, 28, 22, 0.64);
  font-size: 11.5px;
  letter-spacing: 0.02em;
}

.collection-clear {
  display: inline-flex;
  min-height: 30px;
  align-items: center;
  gap: 4px;
  padding: 0 9px;
  color: var(--ink-900);
  background: rgba(252, 248, 238, 0.62);
  border: 1px solid rgba(35, 28, 22, 0.26);
  border-radius: 4px;
  font-size: 11px;
  font-weight: 700;
  transition:
    background-color var(--dur-fast),
    border-color var(--dur-fast);
}

.collection-clear:hover {
  background: var(--paper-50);
  border-color: rgba(35, 28, 22, 0.52);
}

.collection-clear .el-icon {
  font-size: 11px;
}

/* ---------- 空状态 ---------- */

.library-empty {
  position: relative;
  display: flex;
  width: min(660px, 100%);
  flex-direction: column;
  align-items: center;
  margin: 42px auto 8px;
  padding: 45px 40px 39px;
  overflow: hidden;
  background:
    radial-gradient(85% 75% at 50% 0%, rgba(255, 255, 255, 0.74), transparent 60%),
    linear-gradient(180deg, #fffaf0, #f4e9d4);
  border: 1px solid rgba(49, 35, 22, 0.28);
  border-radius: 9px;
  box-shadow:
    0 1px 0 rgba(255, 255, 255, 0.9) inset,
    0 4px 8px rgba(35, 28, 22, 0.11),
    0 34px 52px -30px rgba(43, 25, 9, 0.78);
  text-align: center;
}

.library-empty::before {
  position: absolute;
  inset: 10px;
  border: 1px solid rgba(49, 35, 22, 0.1);
  border-radius: 4px;
  content: "";
  pointer-events: none;
}

.library-empty--small {
  max-width: 500px;
  padding: 36px 32px 34px;
}

.empty-reel {
  display: grid;
  width: 88px;
  height: 88px;
  margin-bottom: 18px;
  color: var(--ink-900);
  background: linear-gradient(145deg, #f2d27a, #e5ba50);
  border: 1px solid rgba(76, 52, 18, 0.35);
  border-radius: 50%;
  box-shadow:
    0 1px 0 rgba(255, 255, 255, 0.44) inset,
    5px 6px 0 rgba(143, 42, 33, 0.82),
    0 15px 20px -14px rgba(50, 29, 8, 0.74);
  place-items: center;
}

.empty-reel svg {
  width: 62px;
  height: 62px;
  fill: none;
  stroke: currentColor;
  stroke-width: 2.1;
}

.empty-reel svg circle:first-child {
  stroke-width: 2.8;
}

.empty-reel svg circle:not(:first-child) {
  fill: rgba(35, 28, 22, 0.08);
}

.empty-kicker {
  color: var(--thread-700);
  font-family: var(--font-mono);
  font-size: 10px;
  font-weight: 700;
  letter-spacing: 0.14em;
  line-height: 1.4;
}

.library-empty h2 {
  margin-top: 8px;
  color: var(--ink-900);
  font-family: var(--font-display);
  font-size: 30px;
  font-weight: 700;
  letter-spacing: -0.025em;
  line-height: 1.22;
}

.empty-copy {
  max-width: 410px;
  margin-top: 10px;
  color: var(--ink-500);
  font-size: 13.5px;
  line-height: 1.8;
}

.library-empty .btn {
  position: relative;
  z-index: 1;
  margin-top: 23px;
}

.filter-empty__icon {
  display: grid;
  width: 58px;
  height: 58px;
  margin-bottom: 16px;
  color: var(--ink-700);
  background: var(--paper-200);
  border: 1px solid rgba(49, 35, 22, 0.2);
  border-radius: 50%;
  box-shadow: 3px 3px 0 rgba(143, 42, 33, 0.64);
  place-items: center;
}

.filter-empty__icon .el-icon {
  font-size: 24px;
}

/* ---------- 删除确认与提示 ---------- */

.modal-backdrop {
  position: fixed;
  inset: 0;
  z-index: 200;
  display: grid;
  padding: 20px;
  background: rgba(24, 16, 10, 0.58);
  backdrop-filter: blur(4px);
  place-items: center;
}

.delete-modal {
  position: relative;
  width: min(450px, 100%);
  padding: 31px 29px 22px;
  overflow: hidden;
  background:
    radial-gradient(90% 80% at 100% 0%, rgba(235, 203, 112, 0.2), transparent 55%),
    linear-gradient(180deg, #fffaf0, #f6ecd9);
  border: 1px solid rgba(49, 35, 22, 0.34);
  border-radius: 8px;
  box-shadow:
    0 1px 0 rgba(255, 255, 255, 0.86) inset,
    0 34px 64px -22px rgba(19, 11, 5, 0.8);
}

.delete-modal::before {
  position: absolute;
  top: 0;
  right: 0;
  left: 0;
  height: 4px;
  background: var(--thread-600);
  content: "";
}

.delete-modal__kicker {
  color: var(--thread-700);
  font-family: var(--font-mono);
  font-size: 10px;
  font-weight: 700;
  letter-spacing: 0.11em;
}

.delete-modal h2 {
  margin: 9px 0 10px;
  color: var(--ink-900);
  font-family: var(--font-display);
  font-size: 27px;
  line-height: 1.25;
  overflow-wrap: anywhere;
}

.delete-modal > p:not(.delete-modal__kicker):not(.delete-modal__hint) {
  color: var(--ink-700);
  font-size: 13.5px;
  line-height: 1.75;
}

.delete-modal__actions {
  display: flex;
  justify-content: flex-end;
  gap: 9px;
  margin-top: 24px;
}

.delete-modal__hint {
  margin-top: 14px;
  color: var(--ink-300);
  font-family: var(--font-mono);
  font-size: 9.5px;
  text-align: right;
}

.wall-toast {
  position: fixed;
  right: 22px;
  bottom: 22px;
  z-index: 220;
  padding: 11px 16px;
  color: var(--paper-50);
  background: var(--ink-900);
  border-left: 3px solid #84b292;
  border-radius: 5px;
  box-shadow: var(--shadow-lift);
  font-size: 13px;
}

.wall-toast--bad {
  background: var(--danger);
  border-left-color: #f0b5aa;
}

/* ---------- 响应式 ---------- */

@media (max-width: 1240px) {
  .page-shell {
    padding-right: 28px;
    padding-left: 28px;
  }

  .filter-tab {
    padding-right: 10px;
    padding-left: 10px;
  }
}

@media (max-width: 1180px) {
  .page-head {
    grid-template-columns: minmax(0, 1fr) auto;
  }

  .project-ledger {
    grid-column: 1 / -1;
  }

  .ledger-item dd {
    font-size: 25px;
  }

  .project-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 1100px) {
  .library-toolbar {
    flex-wrap: wrap;
  }

  .filter-tabs {
    width: 100%;
  }

  .toolbar-tools {
    width: 100%;
    justify-content: space-between;
  }

  .search-box {
    width: min(360px, 62vw);
  }
}

@media (max-width: 900px) {
  .page-shell {
    padding: 23px 20px 52px;
  }
}

@media (max-width: 767px) {

  .page-shell {
    /* 竖屏设置入口已并入底部导航栏，这里只留常规底部呼吸空间。 */
    padding: 19px 13px 28px;
  }

  .page-head {
    grid-template-columns: minmax(0, 1fr);
    gap: 16px;
  }

  .page-intro h1 {
    font-size: 37px;
  }

  .page-lede {
    margin-top: 8px;
    font-size: 12.5px;
  }

  .page-actions {
    width: 100%;
    padding-bottom: 0;
  }

  .page-actions .btn {
    flex: 1 1 0;
  }

  .project-ledger {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .ledger-item:nth-child(3) {
    border-left: 0;
  }

  .ledger-item:nth-child(n + 3) {
    border-top: 1px solid rgba(35, 28, 22, 0.11);
  }

  .ledger-item dd {
    font-size: 23px;
  }

  .library-toolbar {
    align-items: stretch;
    flex-direction: column;
    gap: 8px;
    margin-top: 16px;
    padding: 8px;
  }

  .filter-tabs {
    gap: 1px;
    padding-bottom: 1px;
  }

  .filter-tab {
    gap: 4px;
    padding: 0 6px;
    font-size: 11.5px;
  }

  .filter-tab__count {
    min-width: 16px;
    padding: 2px 3px;
  }

  .toolbar-tools {
    gap: 8px;
  }

  .search-box {
    width: auto;
    flex: 1 1 auto;
  }

  .result-count {
    min-width: 64px;
    font-size: 9.5px;
  }

  .project-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 14px 12px;
  }

  .spotlight {
    margin-top: 16px;
  }

  .collection {
    margin-top: 22px;
  }

  .collection-head {
    align-items: flex-start;
    flex-direction: column;
    gap: 4px;
  }

  .collection-head h2 {
    font-size: 22px;
  }

  .library-empty {
    margin-top: 24px;
    padding: 36px 23px 31px;
  }

  .library-empty h2 {
    font-size: 26px;
  }

  .error-banner {
    align-items: flex-start;
    flex-wrap: wrap;
  }

  .error-banner .btn {
    margin-left: 38px;
  }
}

@media (max-width: 420px) {
  .library-toolbar {
    padding: 7px;
  }

  .filter-tab {
    padding: 0 5px;
    font-size: 11.5px;
  }

  .result-count {
    display: none;
  }

  .library-empty {
    padding-right: 18px;
    padding-left: 18px;
  }

  .delete-modal {
    padding: 28px 21px 19px;
  }
}

@media (max-width: 360px) {
  .project-grid {
    gap: 13px 10px;
  }
}

/* 手机：筛选页签、搜索框、主按钮按触控尺寸放大（≥44px） */
@media (max-width: 767px) {
  .filter-tabs {
    overflow-x: auto;
    scrollbar-width: none;
  }

  .filter-tabs::-webkit-scrollbar {
    display: none;
  }

  /* 只加高到 44px，内边距和字号保持原有紧凑值，五个页签仍在同一行放得下 */
  .filter-tab {
    min-height: 44px;
    padding: 0 7px;
    font-size: 11.5px;
  }

  .search-box {
    height: 44px;
  }

  .page-actions .btn {
    min-height: 44px;
  }
}
</style>
