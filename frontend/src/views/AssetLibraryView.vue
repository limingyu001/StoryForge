<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { Filter, Refresh, Search } from '@element-plus/icons-vue'

import { extractErrorMessage } from '@/api/client'
import {
  browseLibraryAssets,
  importLibraryAsset,
  listAssetTypes,
  refreshAssetLibrary,
  searchLibraryHybrid,
} from '@/api/assetLibrary'
import LibraryAssetCard from '@/components/library/LibraryAssetCard.vue'
import { useProjectStore } from '@/stores/projects'
import type {
  LibraryAssetCard as LibraryAssetCardType,
  LibraryEmbeddingStatus,
  LibraryHybridSearchParams,
  LibraryTypeInfo,
} from '@/types/assetLibrary'
import {
  CANONICAL_LIBRARY_TYPES,
  buildLibraryFilterParams,
  emptyLibraryFilters,
  hasActiveLibraryFilters,
  isEffectLibraryItem,
  libraryTypeLabel,
  type LibraryFilterInput,
} from '@/utils/assetLibraryPage'
import { formatDateTime } from '@/utils/format'

const projectStore = useProjectStore()
const currentProject = computed(() => projectStore.currentProject)
const projectId = computed(() => currentProject.value?.id ?? '')
const projectName = computed(() => currentProject.value?.name ?? '')

const types = ref<LibraryTypeInfo[]>([])
const totalAssets = ref(0)
const cachedAt = ref('')
const stale = ref(false)
const embedding = ref<LibraryEmbeddingStatus | null>(null)
const statusLoading = ref(true)
const statusError = ref('')
const syncing = ref(false)

function mergeTypes(incoming: LibraryTypeInfo[]): LibraryTypeInfo[] {
  const byType = new Map(incoming.map((item) => [item.type, item]))
  const merged: LibraryTypeInfo[] = CANONICAL_LIBRARY_TYPES.map((canonical) => {
    const row = byType.get(canonical.type)
    if (row) return row
    return {
      type: canonical.type,
      display_name: canonical.display_name,
      supported_kinds: [],
      allowed_formats: [],
      asset_count: 0,
    }
  })
  for (const extra of incoming) {
    if (!CANONICAL_LIBRARY_TYPES.some((canonical) => canonical.type === extra.type)) {
      merged.push(extra)
    }
  }
  return merged
}

const activeType = ref('')
const activeTypeLabel = computed(() =>
  activeType.value ? libraryTypeLabel(activeType.value, types.value) : '全部素材',
)
const activeTypeCount = computed(() => {
  if (!activeType.value) return totalAssets.value
  return types.value.find((item) => item.type === activeType.value)?.asset_count ?? 0
})

const typeTabs = computed(() => [
  { type: '', display_name: '全部', asset_count: totalAssets.value },
  ...types.value.map((item) => ({
    type: item.type,
    display_name: item.display_name,
    asset_count: item.asset_count,
  })),
])

const intentInput = ref('')
const filters = reactive<LibraryFilterInput>(emptyLibraryFilters())
const filtersOpen = ref(true)
const appliedIntent = ref('')
const appliedFilters = ref<
  Pick<
    LibraryHybridSearchParams,
    'genre' | 'mood' | 'bpm' | 'bpm_min' | 'bpm_max' | 'duration_min_ms' | 'duration_max_ms'
  >
>({})
const isSearchMode = computed(() => appliedIntent.value.trim().length > 0)
const filterInputsActive = computed(() => hasActiveLibraryFilters(filters))

const items = ref<LibraryAssetCardType[]>([])
const loading = ref(false)
const loadingMore = ref(false)
const listError = ref('')
const nextCursor = ref<string | null>(null)
const hasMore = ref(false)
const candidateCount = ref(0)
const browseTotal = ref(0)
const degraded = ref(false)
const degradedReason = ref<string | null>(null)
const importingId = ref('')
let requestSequence = 0

const degradedNotice = computed(() => {
  if (degraded.value) {
    return {
      tone: 'warn' as const,
      text: `向量检索暂时不可用（${degradedReason.value || '请求失败'}）：已降级为关键词 + 结构化过滤排序，仍可继续搜索。`,
    }
  }
  if (embedding.value && embedding.value.available === false) {
    return {
      tone: 'warn' as const,
      text: '向量模型未配置或未启用：搜索已降级为关键词 + 结构化过滤，仍可正常检索。可在「设置 → 模型服务」配置向量模型。',
    }
  }
  return null
})

const appliedFilterBits = computed(() => {
  const p = appliedFilters.value
  const bits: string[] = []
  if (p.genre) bits.push(`风格 ${p.genre}`)
  if (p.mood) bits.push(`情绪 ${p.mood}`)
  if (p.bpm !== undefined) bits.push(`BPM ${p.bpm}`)
  if (p.bpm_min !== undefined || p.bpm_max !== undefined) {
    bits.push(`BPM ${p.bpm_min ?? '—'}–${p.bpm_max ?? '—'}`)
  }
  if (p.duration_min_ms !== undefined || p.duration_max_ms !== undefined) {
    const min = p.duration_min_ms !== undefined ? `${p.duration_min_ms / 1000}s` : '—'
    const max = p.duration_max_ms !== undefined ? `${p.duration_max_ms / 1000}s` : '—'
    bits.push(`时长 ${min}–${max}`)
  }
  return bits
})

const emptyState = computed(() => {
  if (isSearchMode.value) {
    return {
      title: '没有找到匹配的素材',
      body: '换一版更清晰的 intent，或放宽 genre / mood / BPM / 时长 条件后重新搜索。',
      showSync: false,
    }
  }
  if (activeType.value) {
    return {
      title: `「${activeTypeLabel.value}」暂无素材`,
      body: '该类型当前有 0 条素材；可以点击「立即同步」拉取最新索引，或查看其他类型。',
      showSync: true,
    }
  }
  return {
    title: '素材库还没有入库素材',
    body: '点击「立即同步」把在线素材索引保存到本地后再浏览。',
    showSync: true,
  }
})

async function loadStatus(): Promise<void> {
  statusLoading.value = true
  statusError.value = ''
  try {
    const result = await listAssetTypes()
    types.value = mergeTypes(result.items ?? [])
    totalAssets.value =
      result.total_assets ?? result.items.reduce((sum, item) => sum + item.asset_count, 0)
    cachedAt.value = result.cached_at || ''
    stale.value = Boolean(result.stale)
    embedding.value = result.embedding ?? null
  } catch (raw) {
    statusError.value = extractErrorMessage(raw)
    types.value = mergeTypes([])
    embedding.value = null
    totalAssets.value = 0
  } finally {
    statusLoading.value = false
  }
}

async function loadBrowse(reset: boolean): Promise<void> {
  const token = reset ? ++requestSequence : requestSequence
  if (reset) {
    loading.value = true
    items.value = []
    nextCursor.value = null
    hasMore.value = false
    browseTotal.value = 0
    candidateCount.value = 0
    degraded.value = false
    degradedReason.value = null
    listError.value = ''
  } else {
    loadingMore.value = true
  }
  try {
    const result = await browseLibraryAssets({
      type: activeType.value || undefined,
      cursor: reset ? undefined : nextCursor.value || undefined,
      limit: 12,
      project_id: projectId.value || undefined,
    })
    if (token !== requestSequence) return
    if (reset) {
      items.value = result.items
      browseTotal.value = result.total
    } else {
      items.value.push(...result.items)
    }
    hasMore.value = result.has_more
    nextCursor.value = result.next_cursor ?? null
    stale.value = result.stale
    if (result.cached_at) cachedAt.value = result.cached_at
  } catch (raw) {
    if (token !== requestSequence) return
    listError.value = extractErrorMessage(raw)
    if (reset) {
      items.value = []
      hasMore.value = false
      nextCursor.value = null
    }
  } finally {
    if (reset) loading.value = false
    loadingMore.value = false
  }
}

async function loadSearch(reset: boolean): Promise<void> {
  if (!appliedIntent.value.trim()) return
  const token = reset ? ++requestSequence : requestSequence
  if (reset) {
    loading.value = true
    items.value = []
    nextCursor.value = null
    hasMore.value = false
    candidateCount.value = 0
    degraded.value = false
    degradedReason.value = null
    listError.value = ''
  } else {
    loadingMore.value = true
  }
  try {
    const result = await searchLibraryHybrid({
      intent: appliedIntent.value,
      type: activeType.value || undefined,
      ...appliedFilters.value,
      project_id: projectId.value || undefined,
      cursor: reset ? undefined : nextCursor.value || undefined,
    })
    if (token !== requestSequence) return
    if (reset) {
      items.value = result.items
      candidateCount.value = result.candidate_count
    } else {
      items.value.push(...result.items)
    }
    hasMore.value = result.has_more
    nextCursor.value = result.next_cursor ?? null
    degraded.value = result.degraded
    degradedReason.value = result.degraded_reason ?? null
    stale.value = result.stale
    if (result.cached_at) cachedAt.value = result.cached_at
  } catch (raw) {
    if (token !== requestSequence) return
    listError.value = extractErrorMessage(raw)
    if (reset) {
      items.value = []
      hasMore.value = false
      nextCursor.value = null
    }
  } finally {
    if (reset) loading.value = false
    loadingMore.value = false
  }
}

function reloadCurrent(): void {
  if (isSearchMode.value) {
    void loadSearch(true)
  } else {
    void loadBrowse(true)
  }
}

function selectType(type: string): void {
  if (activeType.value === type) return
  activeType.value = type
  reloadCurrent()
}

function submitSearch(): void {
  const intent = intentInput.value.trim()
  if (!intent) {
    if (filterInputsActive.value) {
      listError.value = '请先输入自然语言意图（例如用途、场景、风格、情绪或节奏），再结合结构化过滤搜索。'
      return
    }
    clearSearch()
    return
  }
  appliedIntent.value = intent
  appliedFilters.value = buildLibraryFilterParams(filters)
  reloadCurrent()
}

function clearSearch(): void {
  intentInput.value = ''
  appliedIntent.value = ''
  appliedFilters.value = {}
  Object.assign(filters, emptyLibraryFilters())
  listError.value = ''
  reloadCurrent()
}

function clearOnlyFilters(): void {
  Object.assign(filters, emptyLibraryFilters())
  if (isSearchMode.value) {
    appliedFilters.value = {}
    void loadSearch(true)
  }
}

function loadMore(): void {
  if (loading.value || loadingMore.value || !hasMore.value || !nextCursor.value) return
  if (isSearchMode.value) {
    void loadSearch(false)
  } else {
    void loadBrowse(false)
  }
}

async function syncNow(): Promise<void> {
  if (syncing.value) return
  syncing.value = true
  try {
    const result = await refreshAssetLibrary()
    cachedAt.value = result.cached_at
    stale.value = result.stale
    totalAssets.value = result.asset_count
    if (result.embedding) embedding.value = result.embedding
    await loadStatus()
    reloadCurrent()
    ElMessage.success(`素材库已同步，共 ${result.asset_count} 个素材`)
  } catch (raw) {
    ElMessage.error(extractErrorMessage(raw))
  } finally {
    syncing.value = false
  }
}

async function handleImport(item: LibraryAssetCardType): Promise<void> {
  if (!projectId.value || importingId.value) return
  importingId.value = item.id
  try {
    const result = await importLibraryAsset(projectId.value, item.id)
    item.imported = true
    if (result.kind === 'effect' || isEffectLibraryItem(item)) {
      item.installed = true
    }
    if (result.already_imported) {
      ElMessage.info(`「${item.name}」已经导入当前项目`)
    } else if (result.kind === 'font') {
      ElMessage.success('字体已导入当前项目，可在文字面板中选择')
    } else if (result.kind === 'effect') {
      ElMessage.success('效果已安装到本地素材库')
    } else {
      ElMessage.success(`「${item.name}」已导入当前项目`)
    }
  } catch (raw) {
    ElMessage.error(extractErrorMessage(raw))
  } finally {
    importingId.value = ''
  }
}

watch(projectId, (next, previous) => {
  if (next === previous || statusLoading.value) return
  reloadCurrent()
})

onMounted(async () => {
  await loadStatus()
  reloadCurrent()
})
</script>

<template>
  <div class="library-page">
    <main class="library-shell">
      <header class="library-head">
        <div class="head-intro">
          <p class="page-kicker">
            <span class="page-kicker__badge">STORYFORGE</span>
            <i aria-hidden="true"></i>
            ASSET LIBRARY
          </p>
          <h1>素材库<span aria-hidden="true">.</span></h1>
          <p class="head-sub">
            本地入库索引 · 混合检索 · 支持 {{ totalAssets }} 条素材
          </p>
        </div>
        <div class="head-actions">
          <el-button
            type="primary"
            :icon="Refresh"
            :loading="syncing"
            @click="syncNow"
          >
            立即同步
          </el-button>
        </div>
      </header>

      <section class="status-board" aria-label="素材库同步状态">
        <div class="status-item">
          <span class="status-label">上次同步</span>
          <strong>{{ cachedAt ? formatDateTime(cachedAt) : '尚未同步' }}</strong>
        </div>
        <div class="status-item">
          <span class="status-label">素材总数</span>
          <strong>{{ totalAssets }} 条</strong>
        </div>
        <div class="status-item status-item--inline">
          <span class="status-label">同步状态</span>
          <strong :class="['state-pill', stale ? 'is-warn' : 'is-ok']">
            {{ stale ? 'Stale · 使用本地旧索引' : '已是最新' }}
          </strong>
        </div>
        <div class="status-project">
          <template v-if="currentProject">
            <span class="status-label">导入目标</span>
            <strong>{{ projectName }}</strong>
          </template>
          <template v-else>
            <span class="status-label">导入目标</span>
            <strong class="is-missing">未打开项目</strong>
            <RouterLink to="/projects" class="status-link">先去打开项目</RouterLink>
          </template>
        </div>
      </section>

      <p v-if="statusError" class="notice notice--error">
        {{ statusError }}
      </p>
      <p v-if="degradedNotice" class="notice notice--warn">
        <strong>向量降级提示：</strong>{{ degradedNotice.text }}
      </p>
      <p v-if="!currentProject" class="notice notice--info">
        未打开项目：卡片上的导入按钮已置灰并禁用，请先到
        <RouterLink to="/projects">我的项目</RouterLink>
        打开一个项目后再回来导入。
      </p>

      <section class="type-shelf" aria-label="按素材类型浏览">
        <div class="shelf-title">
          <span>素材类型</span>
          <small>点击切换，0 条类型也可查看</small>
        </div>
        <div class="type-tabs" role="tablist">
          <button
            v-for="tab in typeTabs"
            :key="tab.type || 'all'"
            type="button"
            role="tab"
            class="type-tab"
            :class="{ 'is-active': activeType === tab.type }"
            :aria-selected="activeType === tab.type"
            @click="selectType(tab.type)"
          >
            <span class="type-tab__name">{{ tab.display_name }}</span>
            <span class="type-tab__count">{{ tab.asset_count }}</span>
          </button>
        </div>
      </section>

      <section class="search-panel" aria-label="搜索素材库">
        <div class="search-row">
          <div class="search-box">
            <el-icon class="search-icon"><Search /></el-icon>
            <input
              v-model="intentInput"
              type="search"
              class="intent-input"
              aria-label="输入自然语言检索意图"
              placeholder="用一句自然语言描述想要的素材，例如：温暖的婚礼开场背景音乐，节奏轻快"
              @keyup.enter="submitSearch"
            />
          </div>
          <el-button
            type="primary"
            :icon="Search"
            :loading="loading && isSearchMode"
            @click="submitSearch"
          >
            搜索
          </el-button>
          <el-button
            :icon="Filter"
            plain
            @click="filtersOpen = !filtersOpen"
          >
            筛选
            <span v-if="filterInputsActive" class="filter-dot"></span>
          </el-button>
          <el-button v-if="isSearchMode || filterInputsActive" plain @click="clearSearch">
            清除
          </el-button>
        </div>

        <div v-if="filtersOpen" class="filter-grid">
          <label class="filter-field">
            <span>风格 genre</span>
            <input v-model="filters.genre" type="text" placeholder="如 folk / cinematic" />
          </label>
          <label class="filter-field">
            <span>情绪 mood</span>
            <input v-model="filters.mood" type="text" placeholder="如 cheerful / calm" />
          </label>
          <label class="filter-field">
            <span>BPM 精确</span>
            <input v-model="filters.bpm" type="number" min="0" step="1" placeholder="如 90" />
          </label>
          <label class="filter-field">
            <span>BPM 范围</span>
            <span class="range-inputs">
              <input v-model="filters.bpmMin" type="number" min="0" step="1" placeholder="最小" />
              <i>–</i>
              <input v-model="filters.bpmMax" type="number" min="0" step="1" placeholder="最大" />
            </span>
          </label>
          <label class="filter-field">
            <span>时长范围（秒）</span>
            <span class="range-inputs">
              <input v-model="filters.durationMinSec" type="number" min="0" step="1" placeholder="最短" />
              <i>–</i>
              <input v-model="filters.durationMaxSec" type="number" min="0" step="1" placeholder="最长" />
            </span>
          </label>
          <div class="filter-actions">
            <el-button
              v-if="filterInputsActive || appliedFilterBits.length"
              size="small"
              plain
              @click="clearOnlyFilters"
            >
              清空筛选
            </el-button>
          </div>
        </div>
      </section>

      <section class="results-head">
        <div>
          <p class="results-kicker">
            {{ isSearchMode ? 'HYBRID SEARCH' : 'LOCAL INDEX' }}
          </p>
          <h2>
            {{ isSearchMode ? '混合检索结果' : activeTypeLabel }}
            <small v-if="isSearchMode">「{{ appliedIntent }}」</small>
          </h2>
        </div>
        <div class="results-meta">
          <span v-if="isSearchMode">候选 {{ candidateCount }} 条 · Top 6 / 页</span>
          <span v-else>共 {{ browseTotal }} 条</span>
          <span v-if="activeType && !isSearchMode">类型：{{ activeTypeLabel }}（{{ activeTypeCount }}）</span>
          <span v-if="stale" class="meta-warn">stale</span>
        </div>
      </section>

      <div v-if="appliedFilterBits.length" class="applied-filters">
        <span v-for="bit in appliedFilterBits" :key="bit">{{ bit }}</span>
      </div>

      <div v-if="loading" class="card-grid card-grid--loading" aria-label="加载中">
        <span v-for="index in 8" :key="index" class="card-skeleton"></span>
      </div>

      <div v-else-if="listError" class="state-card">
        <span class="state-mark">!</span>
        <h3>素材库请求失败</h3>
        <p>{{ listError }}</p>
        <el-button size="small" :icon="Refresh" @click="reloadCurrent">重试</el-button>
      </div>

      <div v-else-if="!items.length" class="state-card">
        <span class="state-mark">库</span>
        <h3>{{ emptyState.title }}</h3>
        <p>{{ emptyState.body }}</p>
        <div class="state-actions">
          <el-button
            v-if="emptyState.showSync"
            size="small"
            type="primary"
            :loading="syncing"
            :icon="Refresh"
            @click="syncNow"
          >
            立即同步
          </el-button>
          <el-button
            v-if="activeType && !isSearchMode"
            size="small"
            plain
            @click="selectType('')"
          >
            查看全部素材
          </el-button>
          <el-button
            v-if="isSearchMode"
            size="small"
            plain
            @click="clearSearch"
          >
            清除搜索条件
          </el-button>
        </div>
      </div>

      <template v-else>
        <div class="card-grid">
          <LibraryAssetCard
            v-for="item in items"
            :key="item.id"
            :item="item"
            :importing="importingId === item.id"
            :project-id="projectId || null"
            @import="handleImport"
          />
        </div>

        <div class="load-more">
          <el-button
            v-if="hasMore"
            :loading="loadingMore"
            plain
            @click="loadMore"
          >
            {{ loadingMore ? '加载中…' : '加载更多' }}
          </el-button>
          <span v-else class="list-end">已加载全部 {{ isSearchMode ? candidateCount : browseTotal }} 条</span>
        </div>
      </template>

      <footer class="library-foot">
        <span>数据来自本地 SQLite 入库索引（library_assets）</span>
        <span v-if="cachedAt">上次同步：{{ formatDateTime(cachedAt) }}</span>
      </footer>
    </main>
  </div>
</template>

<style scoped>
.library-page {
  position: relative;
  min-height: calc(100vh - var(--topbar-h));
  padding: clamp(22px, 3vw, 38px) clamp(16px, 3vw, 38px) 48px;
}

.library-page::before {
  position: absolute;
  inset: 0;
  background-image: var(--grain);
  background-size: 170px 170px;
  content: "";
  opacity: 0.05;
  mix-blend-mode: multiply;
  pointer-events: none;
}

.library-shell {
  position: relative;
  display: flex;
  width: min(1440px, 100%);
  margin: 0 auto;
  flex-direction: column;
  gap: 16px;
}

.library-head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 18px;
}

.page-kicker {
  margin: 0 0 6px;
  display: flex;
  align-items: center;
  gap: 8px;
  color: var(--ink-700);
  font-family: var(--font-mono);
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.12em;
}

.page-kicker__badge {
  padding: 3px 6px 2px;
  color: var(--paper-50);
  background: var(--ink-900);
  border-radius: 3px;
}

.page-kicker i {
  width: 22px;
  height: 1px;
  background: rgba(35, 28, 22, 0.45);
}

.head-intro h1 {
  margin: 0;
  color: var(--ink-900);
  font-family: var(--font-display);
  font-size: clamp(30px, 4vw, 46px);
  font-weight: 700;
  letter-spacing: -0.03em;
  line-height: 1.05;
}

.head-intro h1 span {
  color: var(--thread-600);
}

.head-sub {
  margin: 7px 0 0;
  color: var(--ink-700);
  font-size: 13px;
}

.head-actions {
  flex: 0 0 auto;
}

.status-board {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, auto));
  align-items: center;
  gap: 10px 22px;
  padding: 13px 16px;
  border: 1px solid rgba(35, 28, 22, 0.2);
  border-radius: 5px;
  background: var(--paper-50);
  box-shadow: var(--shadow-paper-sm);
}

.status-item,
.status-project {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 3px;
}

.status-label {
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 10px;
  letter-spacing: 0.08em;
  text-transform: uppercase;
}

.status-item strong,
.status-project strong {
  color: var(--ink-900);
  font-size: 13px;
}

.status-project {
  align-items: flex-start;
}

.status-project .is-missing {
  color: #8a5a35;
}

.status-link {
  color: var(--thread-600);
  font-size: 11px;
  font-weight: 600;
  text-decoration: underline;
}

.state-pill {
  display: inline-flex;
  align-items: center;
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 11px !important;
}

.state-pill.is-ok {
  color: #2f5d4b;
  background: rgba(76, 140, 116, 0.14);
}

.state-pill.is-warn {
  color: #7d4b1c;
  background: rgba(235, 203, 112, 0.32);
}

.notice {
  margin: 0;
  padding: 10px 13px;
  border-radius: 4px;
  font-size: 12px;
  line-height: 1.55;
  border: 1px dashed transparent;
}

.notice a {
  color: inherit;
  font-weight: 700;
  text-decoration: underline;
}

.notice--warn {
  color: #7d4b1c;
  background: rgba(235, 203, 112, 0.28);
  border-color: rgba(160, 105, 42, 0.35);
}

.notice--info {
  color: var(--ink-700);
  background: var(--paper-50);
  border-color: rgba(35, 28, 22, 0.22);
}

.notice--error {
  color: #8c2b21;
  background: rgba(196, 74, 55, 0.1);
  border-color: rgba(196, 74, 55, 0.35);
}

.type-shelf {
  padding: 13px 16px 14px;
  border: 1px solid rgba(35, 28, 22, 0.18);
  border-radius: 5px;
  background: var(--paper-100);
  box-shadow: var(--shadow-paper-sm);
}

.shelf-title {
  display: flex;
  align-items: baseline;
  gap: 10px;
  margin-bottom: 9px;
}

.shelf-title span {
  color: var(--ink-900);
  font-size: 13px;
  font-weight: 700;
}

.shelf-title small {
  color: var(--ink-500);
  font-size: 11px;
}

.type-tabs {
  display: flex;
  flex-wrap: wrap;
  gap: 7px;
}

.type-tab {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 6px 11px;
  border: 1px solid rgba(35, 28, 22, 0.18);
  border-radius: 3px;
  color: var(--ink-700);
  font-size: 12px;
  font-weight: 600;
  background: var(--paper-50);
  cursor: pointer;
  transition:
    background var(--dur-fast) var(--ease-paper),
    color var(--dur-fast) var(--ease-paper),
    border-color var(--dur-fast) var(--ease-paper);
}

.type-tab:hover {
  border-color: rgba(35, 28, 22, 0.4);
  color: var(--ink-900);
}

.type-tab.is-active {
  border-color: var(--ink-900);
  color: var(--paper-50);
  background: var(--ink-900);
  box-shadow: 2px 2px 0 var(--thread-600);
}

.type-tab__count {
  min-width: 20px;
  padding: 1px 5px;
  border-radius: 999px;
  color: inherit;
  font-family: var(--font-mono);
  font-size: 10px;
  background: rgba(35, 28, 22, 0.08);
}

.type-tab.is-active .type-tab__count {
  background: rgba(255, 255, 255, 0.18);
}

.search-panel {
  display: flex;
  flex-direction: column;
  gap: 11px;
  padding: 14px 16px;
  border: 1px solid rgba(35, 28, 22, 0.2);
  border-radius: 5px;
  background: var(--paper-50);
  box-shadow: var(--shadow-paper-sm);
}

.search-row {
  display: flex;
  align-items: center;
  gap: 8px;
}

.search-box {
  display: flex;
  min-width: 0;
  flex: 1;
  align-items: center;
  gap: 8px;
  height: 38px;
  padding: 0 12px;
  border: 1px solid rgba(35, 28, 22, 0.24);
  border-radius: 4px;
  background: #fffdf8;
}

.search-box:focus-within {
  border-color: var(--thread-600);
  box-shadow: 0 0 0 2px rgba(182, 58, 46, 0.12);
}

.search-icon {
  flex: 0 0 auto;
  color: var(--ink-500);
}

.intent-input {
  width: 100%;
  min-width: 0;
  border: 0;
  color: var(--ink-900);
  font-size: 13px;
  background: transparent;
  outline: none;
}

.filter-dot {
  display: inline-block;
  width: 6px;
  height: 6px;
  margin-left: 4px;
  border-radius: 50%;
  background: var(--thread-600);
  vertical-align: middle;
}

.filter-grid {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr)) auto;
  gap: 10px;
  align-items: end;
}

.filter-field {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 5px;
  color: var(--ink-700);
  font-size: 11px;
  font-weight: 600;
}

.filter-field input {
  width: 100%;
  height: 32px;
  padding: 0 8px;
  border: 1px solid rgba(35, 28, 22, 0.2);
  border-radius: 3px;
  color: var(--ink-900);
  font-size: 12px;
  background: #fffdf8;
  outline: none;
}

.filter-field input:focus {
  border-color: var(--thread-600);
}

.range-inputs {
  display: flex;
  align-items: center;
  gap: 4px;
}

.range-inputs i {
  flex: 0 0 auto;
  color: var(--ink-500);
  font-style: normal;
}

.filter-actions {
  display: flex;
  align-items: center;
  min-height: 32px;
}

.results-head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 14px;
  padding: 2px 2px 0;
}

.results-kicker {
  margin: 0 0 2px;
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 10px;
  font-weight: 700;
  letter-spacing: 0.12em;
}

.results-head h2 {
  margin: 0;
  color: var(--ink-900);
  font-family: var(--font-display);
  font-size: 20px;
  line-height: 1.2;
}

.results-head h2 small {
  margin-left: 6px;
  color: var(--ink-600, var(--ink-700));
  font-family: inherit;
  font-size: 12px;
  font-weight: 500;
}

.results-meta {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 4px 10px;
  color: var(--ink-700);
  font-size: 11px;
}

.meta-warn {
  color: #8a5a35;
  font-weight: 700;
}

.applied-filters {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.applied-filters span {
  padding: 2px 8px;
  border: 1px solid rgba(182, 58, 46, 0.25);
  border-radius: 999px;
  color: var(--thread-600);
  font-size: 11px;
  background: rgba(182, 58, 46, 0.07);
}

.card-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(250px, 1fr));
  gap: 18px 16px;
  align-items: stretch;
  padding-top: 4px;
}

.card-skeleton {
  min-height: 300px;
  border-radius: 4px;
  background: linear-gradient(90deg, #f4ead8 25%, #fbf4e7 50%, #f4ead8 75%);
  background-size: 200% 100%;
  animation: lib-shimmer 1.2s infinite;
}

@keyframes lib-shimmer {
  from {
    background-position: 200% 0;
  }
  to {
    background-position: -200% 0;
  }
}

.state-card {
  display: flex;
  align-items: center;
  flex-direction: column;
  gap: 8px;
  padding: 46px 18px;
  border: 1px dashed rgba(35, 28, 22, 0.3);
  border-radius: 5px;
  color: var(--ink-700);
  text-align: center;
  background: var(--paper-50);
}

.state-mark {
  display: grid;
  width: 44px;
  height: 44px;
  place-items: center;
  border-radius: 50%;
  color: var(--thread-600);
  font-family: var(--font-display);
  font-size: 18px;
  background: rgba(182, 58, 46, 0.1);
}

.state-card h3 {
  margin: 0;
  color: var(--ink-900);
  font-size: 16px;
}

.state-card p {
  max-width: 460px;
  margin: 0;
  font-size: 12px;
  line-height: 1.6;
}

.state-actions {
  display: flex;
  flex-wrap: wrap;
  justify-content: center;
  gap: 8px;
  margin-top: 4px;
}

.load-more {
  display: flex;
  justify-content: center;
  padding: 8px 0 4px;
}

.list-end {
  color: var(--ink-500);
  font-size: 11px;
}

.library-foot {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 6px 14px;
  padding-top: 8px;
  color: var(--ink-500);
  font-size: 11px;
}

@media (max-width: 1180px) {
  .filter-grid {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}

@media (max-width: 900px) {
  .status-board {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .library-head {
    align-items: flex-start;
    flex-direction: column;
  }
}

@media (max-width: 767px) {
  .library-page {
    padding: 16px 12px 30px;
  }

  .status-board {
    gap: 10px 14px;
    padding: 12px;
  }

  .type-tabs {
    flex-wrap: nowrap;
    overflow-x: auto;
    padding-bottom: 3px;
    scrollbar-width: thin;
  }

  .type-tab {
    flex: 0 0 auto;
  }

  .search-row {
    flex-wrap: wrap;
  }

  .search-box {
    flex: 1 1 100%;
  }

  .filter-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .filter-actions {
    grid-column: 1 / -1;
  }

  .results-head {
    align-items: flex-start;
    flex-direction: column;
  }

  .results-meta {
    justify-content: flex-start;
  }

  .card-grid {
    grid-template-columns: repeat(auto-fill, minmax(210px, 1fr));
    gap: 16px 12px;
  }
}

@media (max-width: 520px) {
  .card-grid {
    grid-template-columns: minmax(0, 1fr);
  }

  .filter-grid {
    grid-template-columns: minmax(0, 1fr);
  }

  .head-actions :deep(.el-button) {
    width: 100%;
  }
}

/* 手机：类型页签、搜索框、同步按钮按触控尺寸放大 */
@media (max-width: 767px) {
  .type-tab {
    min-height: 44px;
    padding: 0 12px;
    font-size: 12.5px;
  }

  .search-box {
    height: 44px;
  }

  .status-link,
  .notice a {
    display: inline-flex;
    min-height: 44px;
    align-items: center;
    padding: 0 2px;
  }

  .filter-field input,
  .range-inputs input {
    min-height: 44px;
  }


  .library-page :deep(.el-button) {
    min-height: 44px;
    padding: 0 16px;
  }
}
</style>
