<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRouter } from 'vue-router'

import { extractErrorMessage } from '@/api/client'
import CreateProjectDialog from '@/components/CreateProjectDialog.vue'
import ProjectCard from '@/components/ProjectCard.vue'
import { useProjectStore } from '@/stores/projects'
import type { Project, ProjectStatus } from '@/types/project'
import { formatBytes, getProjectMediaCount, getProjectMediaSize } from '@/utils/format'

type FilterKey = 'all' | 'draft' | 'ready' | 'active' | 'done'
type ThemeKey = 'cobalt' | 'coral' | 'mint' | 'lime'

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

const THEMES: Array<{ key: ThemeKey; label: string; swatch: string }> = [
  { key: 'cobalt', label: '钴蓝', swatch: '#6f8cff' },
  { key: 'coral', label: '珊瑚', swatch: '#ff9a7a' },
  { key: 'mint', label: '薄荷', swatch: '#86f0c8' },
  { key: 'lime', label: '柠檬', swatch: '#d9ff1f' },
]

const THEME_STORAGE_KEY = 'storyforge.bold-theme'
const ACTIVE_STATUSES: ProjectStatus[] = ['analyzing', 'editing', 'rendering']
const DONE_STATUSES: ProjectStatus[] = ['analyzed', 'completed']

const store = useProjectStore()
const router = useRouter()

const showCreateDialog = ref(false)
const searchQuery = ref('')
const activeFilter = ref<FilterKey>('all')

/** 危险操作走站内粗框弹窗，不用浏览器原生 confirm，也不用默认圆角弹窗。 */
const pendingDelete = ref<Project | null>(null)
const deleting = ref(false)
let deleteReturnFocus: HTMLElement | null = null

/** 站内一次性提示条，替代浮层消息。 */
const toast = ref<{ text: string; tone: 'ok' | 'bad' } | null>(null)
let toastTimer: ReturnType<typeof setTimeout> | undefined

function readStoredTheme(): ThemeKey {
  try {
    const stored = window.localStorage.getItem(THEME_STORAGE_KEY)
    const hit = THEMES.find((entry) => entry.key === stored)
    if (hit) return hit.key
  } catch {
    /* localStorage 不可用时安静回退 */
  }
  return 'cobalt'
}

const theme = ref<ThemeKey>(readStoredTheme())

function setTheme(next: ThemeKey) {
  theme.value = next
  try {
    window.localStorage.setItem(THEME_STORAGE_KEY, next)
  } catch {
    /* 忽略写入失败 */
  }
}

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

onMounted(() => {
  void store.loadProjects()
  window.addEventListener('keydown', onKeydown)
})

onUnmounted(() => {
  window.removeEventListener('keydown', onKeydown)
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

const activeFilterLabel = computed(
  () => filters.find((entry) => entry.key === activeFilter.value)?.label ?? '全部',
)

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
  <div class="home-view" :data-theme="theme">
    <header class="sf-topbar">
      <p class="sf-breadcrumb">
        工作区
        <span aria-hidden="true">/</span>
        <b>{{ activeFilterLabel }}</b>
      </p>

      <div class="sf-topbar-right">
        <div class="sf-theme-switch" role="group" aria-label="主题主色">
          <button
            v-for="entry in THEMES"
            :key="entry.key"
            type="button"
            :style="{ background: entry.swatch }"
            :aria-label="`切换到${entry.label}主色`"
            :aria-pressed="theme === entry.key"
            :title="entry.label"
            @click="setTheme(entry.key)"
          ></button>
        </div>

        <button
          type="button"
          class="sf-icon-btn"
          :disabled="store.loadingProjects"
          aria-label="刷新项目列表"
          title="刷新项目列表"
          @click="store.loadProjects()"
        >
          <svg viewBox="0 0 20 20" fill="none" aria-hidden="true">
            <path
              d="M16 10a6 6 0 1 1-1.76-4.24M16 3v4h-4"
              stroke="currentColor"
              stroke-width="1.9"
              stroke-linecap="square"
            />
          </svg>
        </button>
      </div>
    </header>

    <main class="sf-content">
      <section class="sf-hero">
        <div class="sf-hero-copy">
          <p class="sf-kicker">VIDEO WORKBENCH</p>
          <h1 class="sf-hero-title">StoryForge</h1>
          <p class="sf-hero-lede">
            上传视频，StoryForge 会帮你读懂画面、声音和对白，把零散的片段整理成可以继续剪的故事。
          </p>
          <div class="sf-hero-actions">
            <button type="button" class="sf-btn sf-btn-ink" @click="showCreateDialog = true">
              <svg viewBox="0 0 16 16" fill="none" aria-hidden="true">
                <path d="M8 3v10M3 8h10" stroke="currentColor" stroke-width="2.2" />
              </svg>
              新建项目
            </button>
            <span class="sf-hero-hint">
              {{ store.hasProjects ? '挑一个项目继续，或者开始新的故事。' : '从一段视频开始就好。' }}
            </span>
          </div>
        </div>

        <div class="sf-hero-meta">
          <b>{{ summary[0].value }}</b>
          <span>{{ activeFilter === 'all' ? 'PROJECTS' : activeFilterLabel }}</span>
        </div>
      </section>

      <dl class="sf-metrics" aria-label="工作区概览">
        <div v-for="item in summary" :key="item.label">
          <dt>{{ item.label }}</dt>
          <dd>{{ item.value }}</dd>
          <span class="sf-metric-hint">{{ item.hint }}</span>
        </div>
      </dl>

      <section class="sf-projects">
        <nav class="sf-filterbar" aria-label="项目筛选">
          <span class="sf-filterbar-label" aria-hidden="true">筛选</span>
          <button
            v-for="filter in filters"
            :key="filter.key"
            type="button"
            class="sf-filter-item"
            :class="{ 'is-active': activeFilter === filter.key }"
            :aria-pressed="activeFilter === filter.key"
            :title="filter.hint"
            @click="activeFilter = filter.key"
          >
            <b>{{ filter.label }}</b>
            <span class="sf-filter-count">{{ filterCounts[filter.key] }}</span>
          </button>
        </nav>

        <div class="sf-projects-head">
          <div>
            <p class="sf-eyebrow">PROJECTS</p>
            <h2 class="sf-title">我的项目</h2>
            <p class="sf-sub">
              {{ store.projects.length ? `一共 ${store.projects.length} 个项目` : '还没有项目' }}
            </p>
          </div>

          <div class="sf-tools">
            <label class="sf-search">
              <svg viewBox="0 0 20 20" fill="none" aria-hidden="true">
                <circle cx="9" cy="9" r="5.2" stroke="currentColor" stroke-width="1.9" />
                <path d="m13 13 4 4" stroke="currentColor" stroke-width="1.9" />
              </svg>
              <input
                v-model="searchQuery"
                type="search"
                placeholder="搜索项目或视频"
                aria-label="搜索项目或视频"
              />
              <button
                v-if="searchQuery"
                type="button"
                class="sf-search-clear"
                aria-label="清空搜索"
                @click="searchQuery = ''"
              >
                ×
              </button>
            </label>
            <span class="sf-result-count">显示 {{ filteredProjects.length }} 个</span>
          </div>
        </div>

        <div v-if="store.listError" class="sf-error" role="alert">
          <span class="sf-error-mark" aria-hidden="true">!</span>
          <div class="sf-error-copy">
            <strong>项目列表没加载出来</strong>
            <p>{{ store.listError }}</p>
          </div>
          <button type="button" class="sf-btn sf-btn-sm" @click="store.loadProjects()">重试</button>
        </div>

        <div v-if="store.loadingProjects && store.projects.length === 0" class="sf-grid">
          <div v-for="index in 6" :key="index" class="sf-skeleton">
            <div class="sf-skeleton-poster"></div>
            <div class="sf-skeleton-body">
              <span class="sf-skeleton-line sf-skeleton-line--title"></span>
              <span class="sf-skeleton-line sf-skeleton-line--meta"></span>
            </div>
          </div>
        </div>

        <div v-else-if="store.projects.length === 0 && !store.listError" class="sf-empty">
          <span class="sf-empty-mark" aria-hidden="true">01 / EMPTY</span>
          <h3>还没有项目</h3>
          <p>
            新建一个项目，把第一段视频放进来。<br />
            它会自动拥有自己的素材、分析和小小的故事空间。
          </p>
          <button type="button" class="sf-btn sf-btn-ink" @click="showCreateDialog = true">
            <svg viewBox="0 0 16 16" fill="none" aria-hidden="true">
              <path d="M8 3v10M3 8h10" stroke="currentColor" stroke-width="2.2" />
            </svg>
            新建第一个项目
          </button>
        </div>

        <div
          v-else-if="!store.listError && filteredProjects.length === 0"
          class="sf-empty sf-empty--tight"
        >
          <h3>没有找到匹配的项目</h3>
          <p>换个关键词，或者看看全部项目。</p>
          <button type="button" class="sf-btn" @click="clearFilters">看看全部</button>
        </div>

        <div v-else class="sf-grid">
          <ProjectCard
            v-for="project in filteredProjects"
            :key="project.id"
            :project="project"
            @delete="askDelete"
          />
        </div>

        <div v-if="hasActiveFilters && filteredProjects.length > 0" class="sf-footnote">
          <span>当前筛选出 {{ filteredProjects.length }} 个项目</span>
          <button type="button" class="sf-link" @click="clearFilters">显示全部</button>
        </div>
      </section>

      <footer class="sf-page-footer">
        <span>StoryForge</span>
        <p>把零散镜头，整理成你喜欢的样子。</p>
        <span>本地优先</span>
      </footer>
    </main>

    <CreateProjectDialog v-model="showCreateDialog" @created="handleCreated" />

    <div
      v-if="pendingDelete"
      class="sf-modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-labelledby="sf-delete-title"
      @click.self="cancelDelete"
    >
      <div class="sf-modal">
        <div class="sf-modal-kicker">
          <span>删除项目</span>
          <span class="sf-modal-mark" aria-hidden="true">!</span>
        </div>
        <h2 id="sf-delete-title">{{ pendingDelete.name }}</h2>
        <p>项目里的素材、分析结果和剪辑工程都会一起删除，无法恢复。</p>
        <div class="sf-modal-actions">
          <button type="button" class="sf-btn" :disabled="deleting" @click="cancelDelete">
            取消
          </button>
          <button
            type="button"
            class="sf-btn sf-btn-danger"
            :disabled="deleting"
            @click="confirmDelete"
          >
            {{ deleting ? '正在删除…' : '删除项目' }}
          </button>
        </div>
        <p class="sf-modal-hint">ESC 关闭 · 点击遮罩关闭</p>
      </div>
    </div>

    <div v-if="toast" class="sf-toast" :class="`sf-toast--${toast.tone}`" role="status">
      {{ toast.text }}
    </div>
  </div>
</template>

<style scoped>
/*
 * Gether Bold UI —— 纸白 / 墨黑 / 单一酸性主色，0 圆角、2px 硬边框、偏移硬阴影。
 * 令牌与组件样式全部内联在本文件，不新增外部样式表、不改全局 CSS。
 */
.home-view {
  --bold-ink: #0a0a0a;
  --bold-paper: #f3f0e4;
  --bold-panel: #fffdf4;
  --bold-red: #ff3b30;
  --bold-muted: #5f5f57;
  --bold-ease: cubic-bezier(0.2, 0.8, 0.2, 1);
  --bold-display: "Unbounded", "Arial Black", "Noto Sans SC", "PingFang SC", "Microsoft YaHei",
    sans-serif;
  --bold-body: "Noto Sans SC", "PingFang SC", "Microsoft YaHei", system-ui, sans-serif;
  --bold-serif: "Noto Serif SC", "Songti SC", "SimSun", serif;
  --bold-mono: "Courier New", ui-monospace, SFMono-Regular, Menlo, monospace;
  --bold-content: 1180px;
  --bold-shadow-sm: 4px 4px 0 var(--bold-ink);
  --bold-shadow-md: 8px 8px 0 var(--bold-ink);

  min-height: 100%;
  color: var(--bold-ink);
  background: var(--bold-paper);
  font-family: var(--bold-body);
  font-size: 14px;
  line-height: 1.6;

  /* 旧语义变量映射：让 ProjectCard / StatusBadge 自动吃上新皮 */
  --bg: var(--bold-paper);
  --panel: var(--bold-panel);
  --panel-raised: var(--bold-panel);
  --panel-soft: var(--bold-paper);
  --surface-soft: var(--bold-paper);
  --surface-tint: var(--bold-paper);
  --line: var(--bold-ink);
  --line-strong: var(--bold-ink);
  --text: var(--bold-ink);
  --text-soft: #2a2a26;
  --muted: var(--bold-muted);
  --faint: #8a877b;
  --ember: var(--bold-ink);
  --ember-bright: var(--bold-ink);
  --font-display: var(--bold-display);
}

/* 四套主色：只换 acid 及派生色，ink / paper / panel 不随主题变 */
.home-view[data-theme="cobalt"] {
  --bold-acid: #6f8cff;
  --bold-acid-text: #b3c4ff;
  --bold-acid-ink: #080b20;
  --bold-acid-muted: #101838;
}

.home-view[data-theme="coral"] {
  --bold-acid: #ff9a7a;
  --bold-acid-text: #ffb59d;
  --bold-acid-ink: #2a0d06;
  --bold-acid-muted: #4a1a10;
}

.home-view[data-theme="mint"] {
  --bold-acid: #86f0c8;
  --bold-acid-text: #a9f7dc;
  --bold-acid-ink: #062018;
  --bold-acid-muted: #0d3a2a;
}

.home-view[data-theme="lime"] {
  --bold-acid: #d9ff1f;
  --bold-acid-text: #d9ff1f;
  --bold-acid-ink: #0a0a0a;
  --bold-acid-muted: #2f3208;
}

.home-view ::selection {
  color: var(--bold-acid-ink);
  background: var(--bold-acid);
}

.home-view :deep(a) {
  color: inherit;
}

.home-view :deep(button) {
  font: inherit;
  cursor: pointer;
}

/* ---------- 顶栏 ---------- */
.sf-topbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  min-height: 56px;
  padding: 0 2px;
  background: var(--bold-paper);
  border-bottom: 2px solid var(--bold-ink);
}

.sf-breadcrumb {
  display: flex;
  align-items: center;
  gap: 8px;
  margin: 0;
  color: var(--bold-muted);
  font-family: var(--bold-mono);
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.12em;
  text-transform: uppercase;
}

.sf-breadcrumb b {
  color: var(--bold-ink);
  font-weight: 800;
}

.sf-topbar-right {
  display: flex;
  align-items: center;
  gap: 14px;
}

.sf-theme-switch {
  display: flex;
  gap: 6px;
}

.sf-theme-switch button {
  width: 24px;
  height: 24px;
  padding: 0;
  border: 2px solid var(--bold-ink);
  transition: transform 0.14s var(--bold-ease);
}

.sf-theme-switch button:hover {
  transform: translate(-1px, -1px);
}

.sf-theme-switch button[aria-pressed="true"] {
  outline: 3px solid var(--bold-ink);
  outline-offset: 2px;
}

.sf-icon-btn {
  display: grid;
  width: 34px;
  height: 34px;
  padding: 0;
  place-items: center;
  color: var(--bold-ink);
  background: var(--bold-panel);
  border: 2px solid var(--bold-ink);
  transition:
    transform 0.14s var(--bold-ease),
    box-shadow 0.14s var(--bold-ease),
    background-color 0.14s var(--bold-ease),
    color 0.14s var(--bold-ease);
}

.sf-icon-btn svg {
  width: 17px;
  height: 17px;
}

.sf-icon-btn:hover:not(:disabled) {
  color: var(--bold-panel);
  background: var(--bold-ink);
  box-shadow: 3px 3px 0 var(--bold-acid);
  transform: translate(-2px, -2px);
}

.sf-icon-btn:disabled {
  color: #6f6d64;
  background: #d8d5c8;
  border-color: #6f6d64;
  cursor: not-allowed;
}

.sf-content {
  width: min(var(--bold-content), 100%);
  margin: 0 auto;
  padding: 30px 0 72px;
}

/* ---------- Hero ---------- */
.sf-hero {
  position: relative;
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 32px;
  margin-bottom: 22px;
  padding: 38px 38px 34px;
  background: var(--bold-acid);
  border: 2px solid var(--bold-ink);
  box-shadow: var(--bold-shadow-md);
}

.sf-hero::after {
  content: "";
  position: absolute;
  top: 22px;
  right: 22px;
  width: 12px;
  height: 12px;
  background: var(--bold-ink);
}

.sf-hero-copy {
  min-width: 0;
}

.sf-kicker {
  display: inline-block;
  margin: 0 0 14px;
  padding: 5px 9px;
  color: var(--bold-acid-text);
  background: var(--bold-ink);
  font-family: var(--bold-mono);
  font-size: 11px;
  font-weight: 800;
  letter-spacing: 0.16em;
  line-height: 1.2;
  text-transform: uppercase;
}

.sf-hero-title {
  margin: 0;
  color: var(--bold-acid-ink);
  font-family: var(--bold-display);
  font-size: clamp(38px, 4.4vw, 62px);
  font-weight: 900;
  line-height: 0.98;
  letter-spacing: -0.045em;
}

.sf-hero-lede {
  max-width: 620px;
  margin: 16px 0 0;
  color: var(--bold-acid-muted);
  font-size: 14px;
  font-weight: 500;
  line-height: 1.75;
}

.sf-hero-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 14px;
  margin-top: 22px;
}

.sf-hero-hint {
  color: var(--bold-acid-muted);
  font-family: var(--bold-mono);
  font-size: 10px;
  font-weight: 700;
  letter-spacing: 0.1em;
  text-transform: uppercase;
}

.sf-hero-meta {
  flex: 0 0 auto;
  padding-bottom: 4px;
  color: var(--bold-acid-muted);
  text-align: right;
}

.sf-hero-meta b {
  display: block;
  font-family: var(--bold-display);
  font-size: 56px;
  font-weight: 900;
  line-height: 0.9;
  letter-spacing: -0.04em;
}

.sf-hero-meta span {
  display: block;
  margin-top: 8px;
  font-family: var(--bold-mono);
  font-size: 10px;
  font-weight: 800;
  letter-spacing: 0.16em;
  text-transform: uppercase;
}

/* ---------- 按钮 ---------- */
.sf-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  min-height: 42px;
  padding: 0 18px;
  color: var(--bold-ink);
  background: var(--bold-panel);
  border: 2px solid var(--bold-ink);
  font-family: var(--bold-display);
  font-size: 13px;
  font-weight: 900;
  letter-spacing: 0.02em;
  transition:
    transform 0.16s var(--bold-ease),
    box-shadow 0.16s var(--bold-ease),
    background-color 0.16s var(--bold-ease),
    color 0.16s var(--bold-ease);
}

.sf-btn svg {
  width: 14px;
  height: 14px;
}

.sf-btn:hover:not(:disabled) {
  color: var(--bold-panel);
  background: var(--bold-ink);
  box-shadow: 4px 4px 0 var(--bold-acid);
  transform: translate(-2px, -2px);
}

.sf-btn:active:not(:disabled) {
  box-shadow: none;
  transform: translate(2px, 2px);
}

.sf-btn-ink {
  color: var(--bold-paper);
  background: var(--bold-ink);
  box-shadow: 4px 4px 0 var(--bold-panel);
}

.sf-btn-ink:hover:not(:disabled) {
  color: var(--bold-acid-ink);
  background: var(--bold-paper);
  box-shadow: 4px 4px 0 var(--bold-ink);
}

.sf-btn-danger {
  color: #fff;
  background: var(--bold-red);
}

.sf-btn-danger:hover:not(:disabled) {
  color: var(--bold-paper);
  background: var(--bold-ink);
  box-shadow: 4px 4px 0 var(--bold-red);
}

.sf-btn:disabled {
  color: #6f6d64;
  background: #d8d5c8;
  border-color: #6f6d64;
  box-shadow: none;
  cursor: not-allowed;
  transform: none;
}

.sf-btn-sm {
  min-height: 32px;
  padding: 0 10px;
  font-family: var(--bold-body);
  font-size: 11px;
  font-weight: 800;
}

.sf-link {
  padding: 0;
  color: var(--bold-ink);
  background: none;
  border: 0;
  border-bottom: 2px solid var(--bold-acid);
  font-family: var(--bold-body);
  font-size: 11px;
  font-weight: 800;
}

.sf-link:hover {
  background: var(--bold-acid);
}

/* ---------- 指标 ---------- */
.sf-metrics {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  margin: 0 0 26px;
  background: var(--bold-panel);
  border: 2px solid var(--bold-ink);
}

.sf-metrics > div {
  padding: 14px 16px;
  border-right: 2px solid var(--bold-ink);
}

.sf-metrics > div:last-child {
  border-right: 0;
}

.sf-metrics dt {
  margin: 0;
  color: var(--bold-muted);
  font-family: var(--bold-mono);
  font-size: 9px;
  font-weight: 800;
  letter-spacing: 0.14em;
  text-transform: uppercase;
}

.sf-metrics dd {
  margin: 4px 0 0;
  font-family: var(--bold-display);
  font-size: 26px;
  font-weight: 900;
  letter-spacing: -0.03em;
  line-height: 1;
}

.sf-metric-hint {
  display: block;
  margin-top: 6px;
  color: var(--bold-muted);
  font-size: 10px;
}

/* ---------- 筛选条（墨黑横条） ---------- */
.sf-filterbar {
  display: flex;
  flex-wrap: wrap;
  align-items: stretch;
  margin-bottom: 26px;
  background: var(--bold-ink);
  border: 2px solid var(--bold-ink);
}

.sf-filterbar-label {
  display: flex;
  align-items: center;
  padding: 0 14px;
  color: #b3b0a4;
  border-right: 1px solid #2c2c28;
  font-family: var(--bold-mono);
  font-size: 10px;
  font-weight: 800;
  letter-spacing: 0.16em;
  text-transform: uppercase;
}

.sf-filter-item {
  display: flex;
  align-items: baseline;
  gap: 8px;
  padding: 12px 16px;
  color: #d8d5c8;
  background: transparent;
  border: 0;
  border-right: 1px solid #2c2c28;
  transition:
    background-color 0.16s var(--bold-ease),
    color 0.16s var(--bold-ease);
}

.sf-filter-item b {
  font-family: var(--bold-display);
  font-size: 13px;
  font-weight: 900;
  letter-spacing: -0.01em;
}

.sf-filter-count {
  font-family: var(--bold-mono);
  font-size: 11px;
  font-weight: 700;
  opacity: 0.8;
}

.sf-filter-item:hover {
  color: var(--bold-ink);
  background: var(--bold-paper);
}

.sf-filter-item.is-active {
  color: var(--bold-ink);
  background: var(--bold-acid);
}

.sf-filter-item.is-active .sf-filter-count {
  opacity: 1;
}

/* ---------- 项目区 ---------- */
.sf-projects-head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 24px;
  padding-bottom: 14px;
  border-bottom: 2px solid var(--bold-ink);
}

.sf-eyebrow {
  margin: 0 0 8px;
  color: var(--bold-muted);
  font-family: var(--bold-mono);
  font-size: 11px;
  font-weight: 800;
  letter-spacing: 0.16em;
  text-transform: uppercase;
}

.sf-title {
  margin: 0;
  font-family: var(--bold-display);
  font-size: clamp(24px, 2.6vw, 34px);
  font-weight: 900;
  letter-spacing: -0.04em;
  line-height: 1.1;
}

.sf-sub {
  margin: 6px 0 0;
  color: var(--bold-muted);
  font-size: 12px;
}

.sf-tools {
  display: flex;
  align-items: center;
  gap: 12px;
  padding-bottom: 4px;
}

.sf-search {
  display: flex;
  align-items: center;
  gap: 8px;
  min-height: 42px;
  padding: 0 10px;
  background: var(--bold-paper);
  border: 2px solid var(--bold-ink);
  transition: box-shadow 0.16s var(--bold-ease);
}

.sf-search:focus-within {
  box-shadow: inset 0 -4px 0 var(--bold-acid);
}

.sf-search svg {
  width: 15px;
  height: 15px;
  flex: 0 0 15px;
  color: var(--bold-muted);
}

.sf-search input {
  width: 190px;
  padding: 0;
  color: var(--bold-ink);
  background: transparent;
  border: 0;
  outline: none;
  font-size: 13px;
  font-weight: 600;
}

.sf-search input::placeholder {
  color: #8a877b;
}

.sf-search input::-webkit-search-cancel-button {
  display: none;
}

.sf-search-clear {
  padding: 0 4px;
  color: var(--bold-muted);
  background: none;
  border: 0;
  font-size: 16px;
  line-height: 1;
}

.sf-search-clear:hover {
  color: var(--bold-ink);
}

.sf-result-count {
  color: var(--bold-muted);
  font-family: var(--bold-mono);
  font-size: 10px;
  font-weight: 700;
  letter-spacing: 0.1em;
  white-space: nowrap;
  text-transform: uppercase;
}

.sf-error {
  display: flex;
  align-items: center;
  gap: 14px;
  margin-top: 18px;
  padding: 14px 16px;
  color: var(--bold-ink);
  background: var(--bold-red);
  border: 2px solid var(--bold-ink);
}

.sf-error-mark {
  display: grid;
  width: 28px;
  height: 28px;
  flex: 0 0 28px;
  place-items: center;
  color: var(--bold-red);
  background: var(--bold-ink);
  font-family: var(--bold-display);
  font-size: 16px;
  font-weight: 900;
}

.sf-error-copy {
  flex: 1 1 auto;
  min-width: 0;
}

.sf-error-copy strong {
  display: block;
  font-family: var(--bold-display);
  font-size: 14px;
  font-weight: 900;
}

.sf-error-copy p {
  margin: 2px 0 0;
  font-size: 12px;
}

.sf-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 22px;
  margin-top: 22px;
}

/* ---------- 项目卡：子组件深改（直角 / 2px 黑边 / 硬阴影 / 墨黑封面） ---------- */
.sf-grid :deep(.project-card) {
  background: var(--bold-panel);
  border: 2px solid var(--bold-ink);
  border-radius: 0;
  box-shadow: 4px 4px 0 var(--bold-ink);
  transition:
    transform 0.18s var(--bold-ease),
    box-shadow 0.18s var(--bold-ease);
}

.sf-grid :deep(.project-card:hover) {
  border-color: var(--bold-ink);
  box-shadow: 7px 7px 0 var(--bold-ink);
  transform: translate(-3px, -3px);
}

.sf-grid :deep(.project-card:focus-visible) {
  outline: 3px solid var(--bold-acid);
  outline-offset: 3px;
}

.sf-grid :deep(.cover) {
  --cover-bg: var(--bold-ink) !important;
  --cover-ink: var(--bold-acid-text) !important;
  padding: 12px 14px;
  border-bottom: 2px solid var(--bold-ink);
}

.sf-grid :deep(.format-chip) {
  padding: 2px 6px;
  color: var(--bold-acid-text);
  background: transparent;
  border: 1px solid currentColor;
  border-radius: 0;
  font-family: var(--bold-mono);
  font-size: 9px;
  font-weight: 800;
  letter-spacing: 0.1em;
  text-transform: uppercase;
}

.sf-grid :deep(.card-delete) {
  width: 22px;
  height: 22px;
  color: var(--bold-acid-text);
  background: transparent;
  border: 1px solid currentColor;
  border-radius: 0;
  opacity: 0.7;
}

.sf-grid :deep(.card-delete:hover) {
  color: #fff;
  background: var(--bold-red);
  border-color: #fff;
  opacity: 1;
}

.sf-grid :deep(.play-circle) {
  width: 52px;
  height: 52px;
  color: var(--bold-acid-ink);
  background: var(--bold-acid);
  border: 2px solid var(--bold-paper);
  border-radius: 0;
}

.sf-grid :deep(.project-card:hover .play-circle) {
  transform: translate(-50%, -50%);
}

.sf-grid :deep(.play-circle svg) {
  width: 32px;
  height: 32px;
}

.sf-grid :deep(.file-name),
.sf-grid :deep(.media-count) {
  color: var(--bold-acid-text);
  font-family: var(--bold-mono);
  font-size: 10px;
  letter-spacing: 0.06em;
  opacity: 1;
}

.sf-grid :deep(.status-pill) {
  --pill-color: var(--bold-acid-text) !important;
  --pill-bg: transparent !important;
  padding: 2px 6px;
  color: var(--bold-acid-text);
  border: 1px solid currentColor;
  border-radius: 0;
  font-family: var(--bold-mono);
  font-size: 9px;
  font-weight: 800;
  letter-spacing: 0.1em;
}

.sf-grid :deep(.status-pill--error) {
  --pill-color: #ff8b82 !important;
}

.sf-grid :deep(.status-dot) {
  width: 5px;
  height: 5px;
  border-radius: 0;
}

.sf-grid :deep(.card-body) {
  padding: 14px 16px 12px;
}

.sf-grid :deep(.card-title) {
  color: var(--bold-ink);
  font-family: var(--bold-display);
  font-size: 17px;
  font-weight: 900;
  letter-spacing: -0.02em;
}

.sf-grid :deep(.card-meta) {
  margin-top: 6px;
  color: var(--bold-muted);
  font-family: var(--bold-mono);
  font-size: 10px;
  letter-spacing: 0.06em;
}

.sf-grid :deep(.card-footer) {
  margin-top: 12px;
  padding-top: 10px;
  border-top: 2px solid var(--bold-ink);
}

.sf-grid :deep(.card-date) {
  color: var(--bold-muted);
  font-family: var(--bold-mono);
  font-size: 10px;
  letter-spacing: 0.06em;
}

.sf-grid :deep(.card-open) {
  color: var(--bold-ink);
  font-family: var(--bold-body);
  font-size: 11px;
  font-weight: 800;
}

.sf-grid :deep(.project-card:hover .card-open) {
  gap: 5px;
  color: var(--bold-ink);
}

/* ---------- 骨架 / 空态 ---------- */
.sf-skeleton {
  background: var(--bold-panel);
  border: 2px solid var(--bold-ink);
}

.sf-skeleton-poster {
  aspect-ratio: 16 / 10;
  background: var(--bold-ink);
  border-bottom: 2px solid var(--bold-ink);
  opacity: 0.86;
}

.sf-skeleton-body {
  display: grid;
  gap: 8px;
  padding: 16px;
}

.sf-skeleton-line {
  display: block;
  height: 10px;
  background: #d8d5c8;
}

.sf-skeleton-line--title {
  width: 62%;
  height: 14px;
}

.sf-skeleton-line--meta {
  width: 38%;
}

.sf-empty {
  display: grid;
  justify-items: start;
  gap: 12px;
  margin-top: 22px;
  padding: 38px 32px;
  border: 2px dashed var(--bold-ink);
}

.sf-empty-mark {
  color: var(--bold-muted);
  font-family: var(--bold-mono);
  font-size: 11px;
  font-weight: 800;
  letter-spacing: 0.16em;
}

.sf-empty h3 {
  margin: 0;
  font-family: var(--bold-display);
  font-size: 26px;
  font-weight: 900;
  letter-spacing: -0.03em;
}

.sf-empty p {
  margin: 0;
  max-width: 520px;
  color: var(--bold-muted);
  font-size: 13px;
  line-height: 1.8;
}

.sf-empty--tight {
  padding: 28px 24px;
}

.sf-footnote {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-top: 20px;
  padding-top: 12px;
  border-top: 2px solid var(--bold-ink);
  color: var(--bold-muted);
  font-family: var(--bold-mono);
  font-size: 10px;
  font-weight: 700;
  letter-spacing: 0.1em;
  text-transform: uppercase;
}

.sf-page-footer {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-top: 56px;
  padding-top: 16px;
  border-top: 2px solid var(--bold-ink);
  color: var(--bold-muted);
  font-family: var(--bold-mono);
  font-size: 10px;
  font-weight: 700;
  letter-spacing: 0.12em;
  text-transform: uppercase;
}

.sf-page-footer p {
  margin: 0;
  color: var(--bold-ink);
  font-family: var(--bold-serif);
  font-size: 12px;
  letter-spacing: 0;
  text-transform: none;
}

.sf-page-footer span:last-child {
  margin-left: auto;
}

/* ---------- 删除弹窗 ---------- */
.sf-modal-backdrop {
  position: fixed;
  inset: 0;
  z-index: 1000;
  display: grid;
  place-items: center;
  padding: 24px;
  background: rgb(10 10 10 / 58%);
  backdrop-filter: blur(7px);
  animation: sf-fade 0.16s var(--bold-ease) both;
}

.sf-modal {
  width: min(480px, 100%);
  padding: 22px 22px 16px;
  color: var(--bold-ink);
  background: var(--bold-panel);
  border: 3px solid var(--bold-ink);
  box-shadow:
    10px 10px 0 var(--bold-acid),
    15px 15px 0 rgb(10 10 10 / 18%);
  animation: sf-rise 0.2s var(--bold-ease) both;
}

.sf-modal-kicker {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 16px;
  font-family: var(--bold-mono);
  font-size: 10px;
  font-weight: 800;
  letter-spacing: 0.18em;
  text-transform: uppercase;
}

.sf-modal-kicker > span:first-child {
  padding: 5px 8px;
  color: var(--bold-acid-ink);
  background: var(--bold-acid);
  border: 2px solid var(--bold-ink);
}

.sf-modal-mark {
  display: grid;
  width: 28px;
  height: 28px;
  place-items: center;
  color: #fff;
  background: var(--bold-red);
  border: 2px solid var(--bold-ink);
  font-size: 18px;
  line-height: 1;
}

.sf-modal h2 {
  margin: 0 0 10px;
  font-family: var(--bold-display);
  font-size: clamp(24px, 4vw, 30px);
  font-weight: 900;
  letter-spacing: -0.02em;
  line-height: 1.08;
  overflow-wrap: anywhere;
}

.sf-modal p {
  margin: 0;
  color: var(--bold-muted);
  font-size: 13px;
  line-height: 1.65;
}

.sf-modal-actions {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
  margin-top: 22px;
}

.sf-modal-hint {
  margin-top: 14px !important;
  font-family: var(--bold-mono);
  font-size: 9px !important;
  font-weight: 700;
  letter-spacing: 0.12em;
  text-align: right;
  text-transform: uppercase;
}

/* ---------- 提示条 ---------- */
.sf-toast {
  position: fixed;
  right: 22px;
  bottom: 22px;
  z-index: 1100;
  padding: 11px 16px;
  color: var(--bold-acid-ink);
  background: var(--bold-acid);
  border: 2px solid var(--bold-ink);
  box-shadow: 4px 4px 0 var(--bold-ink);
  font-family: var(--bold-body);
  font-size: 12px;
  font-weight: 800;
  animation: sf-rise 0.18s var(--bold-ease) both;
}

.sf-toast--bad {
  color: #fff;
  background: var(--bold-red);
}

@keyframes sf-fade {
  from {
    opacity: 0;
  }
  to {
    opacity: 1;
  }
}

@keyframes sf-rise {
  from {
    opacity: 0;
    transform: translateY(10px) scale(0.98);
  }
  to {
    opacity: 1;
    transform: translateY(0) scale(1);
  }
}

/* ---------- 响应式 ---------- */
@media (max-width: 1240px) {
  .sf-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 900px) {
  .sf-topbar {
    min-height: 48px;
  }

  .sf-content {
    padding-top: 22px;
  }

  .sf-hero {
    flex-direction: column;
    align-items: flex-start;
    padding: 26px 22px;
  }

  .sf-hero-meta {
    padding-bottom: 0;
    text-align: left;
  }

  .sf-hero-meta b {
    font-size: 42px;
  }

  .sf-projects-head {
    align-items: flex-start;
    flex-direction: column;
  }

  .sf-tools {
    width: 100%;
  }

  .sf-search {
    flex: 1 1 auto;
  }

  .sf-search input {
    width: 100%;
  }
}

@media (max-width: 700px) {
  .sf-filterbar {
    overflow-x: auto;
    flex-wrap: nowrap;
  }

  .sf-filterbar-label {
    display: none;
  }

  .sf-filter-item {
    flex: 0 0 auto;
    padding: 10px 13px;
  }
}

@media (max-width: 580px) {
  .sf-grid {
    grid-template-columns: 1fr;
  }

  .sf-hero {
    box-shadow: 4px 4px 0 var(--bold-ink);
  }

  .sf-hero-title {
    font-size: 34px;
  }

  .sf-hero-meta b {
    font-size: 36px;
  }

  .sf-metrics > div {
    border-right: 0;
    border-bottom: 2px solid var(--bold-ink);
  }

  .sf-metrics > div:last-child {
    border-bottom: 0;
  }

  .sf-page-footer {
    flex-wrap: wrap;
  }

  .sf-page-footer span:last-child {
    width: 100%;
    margin-left: 0;
  }
}

@media print {
  .sf-topbar,
  .sf-btn,
  .sf-icon-btn,
  .sf-filterbar,
  .sf-modal-backdrop,
  .sf-toast {
    display: none !important;
  }

  .sf-content {
    width: 100%;
    padding: 0;
  }

  .sf-hero,
  .sf-metrics,
  .sf-grid :deep(.project-card) {
    box-shadow: none;
  }
}

@media (prefers-reduced-motion: reduce) {
  .home-view,
  .home-view :deep(*) {
    animation: none !important;
    transition: none !important;
  }
}
</style>
