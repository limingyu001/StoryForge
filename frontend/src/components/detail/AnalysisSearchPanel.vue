<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { Search } from '@element-plus/icons-vue'

import { extractErrorMessage } from '@/api/client'
import { searchProjectAnalysis } from '@/api/analysis'
import type { AnalysisSearchRequest, RetrievalResult } from '@/types/analysis'
import type { MediaFile } from '@/types/project'
import { formatScore, formatSpan, kindLabel, SEARCH_KIND_OPTIONS } from './format'

const props = withDefaults(
  defineProps<{
    projectId: string
    mediaFiles: MediaFile[]
    imageAnalysisEnabled?: boolean
  }>(),
  { imageAnalysisEnabled: false },
)

const emit = defineEmits<{
  (event: 'select-result', payload: { mediaId: string; startMs: number; endMs: number | null }): void
}>()

const query = ref('')
const mediaFilter = ref('')
const kinds = ref<string[]>([])
const startSec = ref<number | undefined>(undefined)
const endSec = ref<number | undefined>(undefined)
const topK = ref(8)

const loading = ref(false)
const validationError = ref('')
const searchError = ref('')
const searched = ref(false)
const results = ref<RetrievalResult[]>([])
const activeIndex = ref<number | null>(null)
const lastQuery = ref('')

const searchableMedia = computed(() =>
  props.mediaFiles.filter(
    (media) =>
      media.file_type === 'video' ||
      (props.imageAnalysisEnabled && media.file_type === 'image'),
  ),
)

const allMediaLabel = computed(() => (props.imageAnalysisEnabled ? '全部素材' : '全部视频'))

const hasFilters = computed(
  () =>
    Boolean(mediaFilter.value) ||
    kinds.value.length > 0 ||
    typeof startSec.value === 'number' ||
    typeof endSec.value === 'number' ||
    topK.value !== 8,
)

watch(
  () => props.projectId,
  () => {
    query.value = ''
    mediaFilter.value = ''
    kinds.value = []
    startSec.value = undefined
    endSec.value = undefined
    topK.value = 8
    loading.value = false
    validationError.value = ''
    searchError.value = ''
    searched.value = false
    results.value = []
    activeIndex.value = null
    lastQuery.value = ''
  },
)

function resetConditions() {
  mediaFilter.value = ''
  kinds.value = []
  startSec.value = undefined
  endSec.value = undefined
  topK.value = 8
  validationError.value = ''
}

async function submit() {
  const trimmed = query.value.trim()
  validationError.value = ''
  searchError.value = ''

  if (!trimmed) {
    validationError.value = '先写一句想找的内容，比如“揭锅盖的瞬间”。'
    return
  }
  if (trimmed.length > 500) {
    validationError.value = '检索内容最多 500 个字。'
    return
  }
  if (
    typeof startSec.value === 'number' &&
    typeof endSec.value === 'number' &&
    startSec.value >= endSec.value
  ) {
    validationError.value = '起始时间要小于结束时间。'
    return
  }

  const payload: AnalysisSearchRequest = {
    query: trimmed,
    top_k: Math.min(50, Math.max(1, topK.value || 8)),
  }
  if (mediaFilter.value) payload.media_id = mediaFilter.value
  if (kinds.value.length) payload.kinds = [...kinds.value]
  if (typeof startSec.value === 'number') {
    payload.start_ms = Math.max(0, Math.round(startSec.value * 1000))
  }
  if (typeof endSec.value === 'number') {
    payload.end_ms = Math.max(0, Math.round(endSec.value * 1000))
  }

  loading.value = true
  activeIndex.value = null
  try {
    const response = await searchProjectAnalysis(props.projectId, payload)
    results.value = response.results
    lastQuery.value = response.query || trimmed
    searched.value = true
  } catch (error) {
    searchError.value = extractErrorMessage(error)
    results.value = []
    searched.value = false
  } finally {
    loading.value = false
  }
}

function isImageResult(result: RetrievalResult): boolean {
  if (result.metadata?.media_type === 'image') return true
  const media = props.mediaFiles.find((item) => item.id === result.media_id)
  return media?.file_type === 'image'
}

function chooseResult(result: RetrievalResult, index: number) {
  activeIndex.value = index
  emit('select-result', {
    mediaId: result.media_id,
    startMs: result.span.start_ms ?? 0,
    endMs: result.span.end_ms,
  })
}
</script>

<template>
  <section class="paper-grain search-panel" aria-labelledby="search-heading">
    <header class="panel-head">
      <div>
        <h2 id="search-heading">语义检索</h2>
        <p class="panel-sub">
          {{
            imageAnalysisEnabled
              ? '用一句话找片段或图片，点结果直接查看对应素材'
              : '用一句话找片段，点结果直接跳到对应画面'
          }}
        </p>
      </div>
      <span class="panel-kicker">SEMANTIC SEARCH</span>
    </header>

    <form class="search-form" @submit.prevent="submit">
      <div class="query-row">
        <el-input
          v-model="query"
          class="query-input"
          placeholder="比如：揭锅盖露出馒头的瞬间"
          maxlength="500"
          clearable
          :disabled="loading"
          aria-label="检索内容"
        />
        <el-button type="primary" native-type="submit" :loading="loading" class="search-submit">
          <el-icon v-if="!loading"><Search /></el-icon>
          检索
        </el-button>
      </div>

      <div class="filters-row">
        <div class="filter-field filter-field--media">
          <span class="field-label">素材</span>
          <el-select
            v-model="mediaFilter"
            :placeholder="allMediaLabel"
            clearable
            :disabled="loading"
            aria-label="限定素材"
          >
            <el-option :label="allMediaLabel" value="" />
            <el-option
              v-for="media in searchableMedia"
              :key="media.id"
              :label="media.file_name"
              :value="media.id"
            />
          </el-select>
        </div>

        <div class="filter-field filter-field--kinds">
          <span class="field-label">内容类型</span>
          <el-select
            v-model="kinds"
            multiple
            collapse-tags
            collapse-tags-tooltip
            placeholder="全部类型"
            clearable
            :disabled="loading"
            aria-label="限定内容类型"
          >
            <el-option
              v-for="option in SEARCH_KIND_OPTIONS"
              :key="option.value"
              :label="option.label"
              :value="option.value"
            />
          </el-select>
        </div>

        <div class="filter-field filter-field--time">
          <span class="field-label">
            时间窗（秒）<template v-if="imageAnalysisEnabled"> · 仅视频</template>
          </span>
          <div class="time-range">
            <el-input-number
              v-model="startSec"
              :min="0"
              :step="1"
              :controls="false"
              placeholder="起"
              :disabled="loading"
              aria-label="起始时间（秒）"
            />
            <span class="time-dash" aria-hidden="true">—</span>
            <el-input-number
              v-model="endSec"
              :min="0"
              :step="1"
              :controls="false"
              placeholder="止"
              :disabled="loading"
              aria-label="结束时间（秒）"
            />
          </div>
        </div>

        <div class="filter-field filter-field--topk">
          <span class="field-label">返回条数</span>
          <el-input-number
            v-model="topK"
            :min="1"
            :max="50"
            :step="1"
            :controls="false"
            :disabled="loading"
            aria-label="返回条数"
          />
        </div>

        <el-button
          v-if="hasFilters"
          text
          size="small"
          class="reset-conditions"
          :disabled="loading"
          @click="resetConditions"
        >
          重置条件
        </el-button>
      </div>

      <p v-if="validationError" class="form-alert" role="alert">{{ validationError }}</p>
    </form>

    <div v-if="searchError" class="search-error" role="alert">
      <strong>检索没有成功</strong>
      <p>{{ searchError }}</p>
    </div>

    <div v-else-if="loading" class="search-loading" aria-live="polite">
      <span class="loading-line"></span>
      <span class="loading-line"></span>
      <span class="loading-line loading-line--short"></span>
    </div>

    <div v-else-if="searched" class="search-results">
      <div class="results-head">
        <span>找到 {{ results.length }} 条</span>
        <span class="results-query" :title="lastQuery">“{{ lastQuery }}”</span>
      </div>

      <p v-if="!results.length" class="search-empty">
        没有找到相关片段。换个说法，或者放宽素材、类型和时间窗再看看。
      </p>

      <div v-else class="result-list">
        <button
          v-for="(result, index) in results"
          :key="`${result.run_id}-${result.ref}-${index}`"
          type="button"
          class="result-item"
          :class="{ 'result-item--active': activeIndex === index }"
          :aria-pressed="activeIndex === index"
          @click="chooseResult(result, index)"
        >
          <span class="result-top">
            <span class="kind-chip">{{ kindLabel(result.kind) }}</span>
            <strong class="result-media" :title="result.media_file_name">
              {{ result.media_file_name }}
            </strong>
            <span class="result-time">
              {{ isImageResult(result) ? '整张图片' : formatSpan(result.span) }}
            </span>
            <span class="result-score" title="相似度分数">{{ formatScore(result.score) }}</span>
          </span>
          <span class="result-text">{{ result.text }}</span>
          <span class="result-foot">
            <span v-if="result.scene_id">场景 {{ result.scene_id }}</span>
            <span v-else-if="isImageResult(result)">整体摘要</span>
            <span v-else>片段 {{ result.ref }}</span>
            <span class="result-jump">{{ isImageResult(result) ? '查看图片' : '跳到这段' }}</span>
          </span>
        </button>
      </div>
    </div>

    <p v-else class="search-hint">
      {{
        imageAnalysisEnabled
          ? '检索只会查看已经分析并建好索引的视频和图片。'
          : '检索只会查看已经分析并建好索引的视频。'
      }}按回车或者点“检索”开始。
    </p>
  </section>
</template>

<style scoped>
.search-panel {
  position: relative;
  padding: 20px 22px 22px;
  color: var(--ink-900);
  background: linear-gradient(180deg, var(--paper-50), var(--paper-100));
  border: 1px solid rgba(35, 28, 22, 0.26);
  border-radius: 4px;
  box-shadow: var(--shadow-paper);
}

.search-panel::before {
  position: absolute;
  top: -8px;
  right: 30px;
  width: 78px;
  height: 16px;
  background: var(--tape);
  border: 1px solid rgba(35, 28, 22, 0.08);
  content: "";
  transform: rotate(2deg);
  pointer-events: none;
}

.panel-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  padding-bottom: 14px;
  margin-bottom: 16px;
  border-bottom: 1px solid var(--ink-100);
}

.panel-head h2 {
  color: var(--ink-900);
  font-family: var(--font-display);
  font-size: 21px;
  line-height: 1.2;
}

.panel-sub {
  margin-top: 4px;
  color: var(--ink-500);
  font-size: 12px;
}

.panel-kicker {
  flex: 0 0 auto;
  padding: 2px 7px;
  color: var(--ink-700);
  background: var(--paper-100);
  border: 1px solid var(--ink-100);
  border-radius: 2px;
  font-family: var(--font-mono);
  font-size: 10px;
  letter-spacing: 0.08em;
  white-space: nowrap;
}

.search-form {
  display: grid;
  gap: 12px;
}

.query-row {
  display: flex;
  gap: 8px;
}

.query-input {
  min-width: 0;
  flex: 1 1 auto;
}

.search-submit {
  flex: 0 0 auto;
  min-height: 36px;
}

.filters-row {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  gap: 10px 12px;
}

.filter-field {
  display: grid;
  gap: 4px;
  min-width: 0;
}

.filter-field--media {
  flex: 1 1 170px;
}

.filter-field--kinds {
  flex: 1 1 180px;
}

.filter-field--time {
  flex: 1 1 190px;
}

.filter-field--topk {
  flex: 0 0 86px;
}

.field-label {
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 10px;
  letter-spacing: 0.04em;
}

.filter-field :deep(.el-select),
.filter-field :deep(.el-input-number) {
  width: 100%;
}

.filter-field :deep(.el-input-number .el-input__inner) {
  text-align: left;
}

.time-range {
  display: flex;
  align-items: center;
  gap: 6px;
}

.time-range > :deep(.el-input-number) {
  min-width: 0;
  flex: 1 1 0;
}

.time-dash {
  flex: 0 0 auto;
  color: var(--ink-300);
  font-family: var(--font-mono);
  font-size: 11px;
}

.reset-conditions {
  min-height: 32px;
  align-self: flex-end;
}

.form-alert,
.search-error {
  padding: 8px 10px;
  color: var(--danger);
  background: var(--paper-50);
  border: 1px solid rgba(166, 47, 37, 0.35);
  border-left: 3px solid var(--danger);
  border-radius: 2px;
  font-size: 12px;
}

.search-error strong {
  display: block;
  margin-bottom: 2px;
  font-family: var(--font-display);
  font-size: 13px;
}

.search-loading {
  display: grid;
  gap: 8px;
  margin-top: 16px;
  padding-top: 14px;
  border-top: 1px dashed var(--ink-100);
}

.loading-line {
  height: 12px;
  background: var(--paper-200);
  border-radius: 2px;
  animation: shimmer 1.4s ease-in-out infinite;
}

.loading-line--short {
  width: 62%;
}

.search-results {
  margin-top: 16px;
  padding-top: 14px;
  border-top: 1px dashed var(--ink-100);
}

.results-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 10px;
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 11px;
}

.results-query {
  overflow: hidden;
  color: var(--thread-700);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.search-empty,
.search-hint {
  margin-top: 14px;
  padding: 14px;
  color: var(--ink-500);
  background: rgba(252, 248, 238, 0.55);
  border: 1px dashed var(--ink-100);
  border-radius: 3px;
  font-size: 12px;
  line-height: 1.7;
}

.search-empty {
  margin-top: 0;
}

.result-list {
  display: grid;
  gap: 8px;
}

.result-item {
  display: grid;
  gap: 6px;
  width: 100%;
  padding: 11px 12px;
  color: var(--ink-900);
  background: var(--paper-50);
  border: 1px solid rgba(35, 28, 22, 0.18);
  border-left: 3px solid var(--paper-300);
  border-radius: 3px;
  text-align: left;
  transition:
    border-color var(--dur-fast) var(--ease-paper),
    box-shadow var(--dur-fast) var(--ease-paper),
    background var(--dur-fast) var(--ease-paper);
}

.result-item:hover,
.result-item:focus-visible {
  border-color: var(--ink-300);
  border-left-color: var(--thread-600);
  box-shadow: var(--shadow-paper-sm);
}

.result-item--active {
  background: var(--paper-100);
  border-color: var(--thread-600);
  border-left-color: var(--thread-600);
}

.result-top {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 8px;
  min-width: 0;
}

.kind-chip {
  padding: 1px 6px;
  color: var(--ink-700);
  background: var(--paper-200);
  border: 1px solid rgba(35, 28, 22, 0.14);
  border-radius: 2px;
  font-family: var(--font-mono);
  font-size: 10px;
  white-space: nowrap;
}

.result-media {
  min-width: 0;
  overflow: hidden;
  font-size: 12px;
  font-weight: 700;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.result-time {
  color: var(--thread-700);
  font-family: var(--font-mono);
  font-size: 11px;
  white-space: nowrap;
}

.result-score {
  margin-left: auto;
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 10px;
}

.result-text {
  display: -webkit-box;
  overflow: hidden;
  color: var(--ink-700);
  font-size: 13px;
  line-height: 1.6;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 3;
}

.result-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  color: var(--ink-300);
  font-family: var(--font-mono);
  font-size: 10px;
}

.result-jump {
  color: var(--thread-600);
  font-weight: 700;
  white-space: nowrap;
}

@keyframes shimmer {
  0%,
  100% {
    opacity: 0.55;
  }
  50% {
    opacity: 1;
  }
}

@media (max-width: 767px) {
  .search-panel {
    padding: 16px 14px 18px;
  }

  .panel-head {
    flex-direction: column;
    gap: 8px;
  }

  .query-row {
    flex-direction: column;
  }

  .search-submit {
    width: 100%;
    min-height: 44px;
  }

  .filters-row {
    display: grid;
    grid-template-columns: 1fr 1fr;
  }

  .filter-field--media,
  .filter-field--kinds,
  .filter-field--time {
    grid-column: 1 / -1;
  }

  .filter-field--topk {
    grid-column: 1 / 2;
  }

  .reset-conditions {
    align-self: end;
    justify-self: end;
    min-height: 44px;
  }

  .filter-field :deep(.el-select__wrapper),
  .filter-field :deep(.el-input__wrapper) {
    min-height: 44px;
  }

  .result-item {
    padding: 12px;
    min-height: 44px;
  }
}
</style>