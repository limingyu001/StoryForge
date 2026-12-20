<script setup lang="ts">
import { ref, watch } from 'vue'
import { Aim, Refresh, View } from '@element-plus/icons-vue'

import { extractErrorMessage } from '@/api/client'
import { getApiErrorStatus } from '@/api/analysis'
import { getAssetCards } from '@/api/analysis'
import type { AssetCard } from '@/types/analysis'
import type { MediaFile } from '@/types/project'
import { formatDurationMs, formatSpan } from './format'
import AnalysisWindowDrawer from './AnalysisWindowDrawer.vue'

const props = defineProps<{
  projectId: string
  mediaFiles: MediaFile[]
}>()

const emit = defineEmits<{
  (event: 'seek', payload: { name: string; startMs: number }): void
}>()

const cards = ref<AssetCard[]>([])
const loading = ref(false)
const loaded = ref(false)
const error = ref('')
const missingEditing = ref(false)
const omitted = ref(0)
const truncated = ref(false)

const windowOpen = ref(false)
const activeWindowCard = ref<AssetCard | null>(null)

watch(
  () => props.projectId,
  () => {
    cards.value = []
    loading.value = false
    loaded.value = false
    error.value = ''
    missingEditing.value = false
    omitted.value = 0
    truncated.value = false
    windowOpen.value = false
    activeWindowCard.value = null
  },
)

async function loadCards() {
  if (loading.value) return
  loading.value = true
  error.value = ''
  missingEditing.value = false
  try {
    const response = await getAssetCards(props.projectId, { max_chars: 200 })
    cards.value = response.cards
    omitted.value = response.omitted
    truncated.value = response.truncated
    loaded.value = true
  } catch (raw) {
    cards.value = []
    loaded.value = false
    if (getApiErrorStatus(raw) === 404) {
      missingEditing.value = true
    } else {
      error.value = extractErrorMessage(raw)
    }
  } finally {
    loading.value = false
  }
}

function analysisStatusLabel(status: string): string {
  switch (status) {
    case 'ready':
      return '已分析'
    case 'failed':
      return '分析失败'
    case 'running':
    case 'analyzing':
    case 'queued':
      return '分析中'
    case 'missing':
      return '未分析'
    default:
      return status || '未分析'
  }
}

function analysisStatusTone(status: string): string {
  if (status === 'ready') return 'ready'
  if (status === 'failed') return 'error'
  if (status === 'running' || status === 'analyzing' || status === 'queued') return 'active'
  return 'idle'
}

function seekCard(card: AssetCard, startMs: number) {
  emit('seek', { name: card.name, startMs: Math.max(0, startMs) })
}

function openWindow(card: AssetCard) {
  activeWindowCard.value = card
  windowOpen.value = true
}

function handleWindowSeek(payload: { name: string; startMs: number }) {
  windowOpen.value = false
  emit('seek', payload)
}
</script>

<template>
  <section class="paper-grain asset-panel" aria-labelledby="asset-cards-heading">
    <header class="panel-head">
      <div>
        <h2 id="asset-cards-heading">素材卡</h2>
        <p class="panel-sub">把每个素材压成一张索引卡，按需加载</p>
      </div>
      <div class="head-tools">
        <span class="panel-kicker">ASSET CARDS</span>
        <el-button
          v-if="loaded"
          size="small"
          :loading="loading"
          class="refresh-cards"
          @click="loadCards"
        >
          <el-icon v-if="!loading"><Refresh /></el-icon>
          刷新
        </el-button>
      </div>
    </header>

    <div v-if="!loaded && !loading && !error && !missingEditing" class="cards-intro">
      <p>
        素材卡汇总了剪辑工程素材池里的标题、摘要、结构和看点。内容不少，所以不会自动加载。
      </p>
      <el-button type="primary" plain @click="loadCards">
        加载素材卡
      </el-button>
    </div>

    <div v-else-if="loading" class="cards-loading" aria-live="polite">
      <span class="loading-line"></span>
      <span class="loading-line"></span>
      <span class="loading-line loading-line--short"></span>
    </div>

    <div v-else-if="missingEditing" class="state-box">
      <span class="state-code">404</span>
      <h3>素材卡还没生成</h3>
      <p>
        素材卡来自剪辑工程里的素材池。先进入一次剪辑工作台（会自动建立工程），再回来加载就能看到。
      </p>
      <el-button @click="loadCards">再试一次</el-button>
    </div>

    <div v-else-if="error" class="state-box state-box--error" role="alert">
      <span class="state-code">!</span>
      <h3>素材卡没有加载出来</h3>
      <p>{{ error }}</p>
      <el-button @click="loadCards">再试一次</el-button>
    </div>

    <template v-else-if="loaded">
      <p v-if="!cards.length" class="cards-empty">这个项目里还没有可展示的素材卡。</p>

      <template v-else>
        <div class="cards-meta">
          <span>共 {{ cards.length }} 张卡</span>
          <span v-if="truncated" class="cards-meta-warn">
            还有 {{ omitted }} 张没展示，最多显示 50 张
          </span>
        </div>

        <div class="cards-grid">
          <article
            v-for="(card, index) in cards"
            :key="card.asset_id"
            class="asset-card"
          >
            <div class="card-top">
              <span class="card-index">{{ String(index + 1).padStart(2, '0') }}</span>
              <span class="status-chip" :class="`status-chip--${analysisStatusTone(card.analysis_status)}`">
                {{ analysisStatusLabel(card.analysis_status) }}
              </span>
              <span class="card-duration">{{ formatDurationMs(card.duration_ms) }}</span>
            </div>

            <h3 class="card-title">{{ card.title || card.name }}</h3>
            <p v-if="card.title && card.title !== card.name" class="card-source" :title="card.name">
              {{ card.name }}
            </p>
            <p v-if="card.one_line" class="card-one-line">{{ card.one_line }}</p>
            <p v-else class="card-one-line card-one-line--empty">还没有摘要内容。</p>

            <div v-if="card.content_type || card.tone.length" class="card-tags">
              <span v-if="card.content_type" class="tag tag--accent">{{ card.content_type }}</span>
              <span v-for="tone in card.tone.slice(0, 4)" :key="tone" class="tag">{{ tone }}</span>
            </div>

            <div v-if="card.keywords.length" class="card-keywords">
              <span v-for="keyword in card.keywords.slice(0, 6)" :key="keyword"># {{ keyword }}</span>
            </div>

            <dl class="card-stats">
              <div>
                <dt>场景</dt>
                <dd>{{ card.stats.scene_count }}</dd>
              </div>
              <div>
                <dt>对白</dt>
                <dd>{{ card.stats.utterance_count }}</dd>
              </div>
              <div>
                <dt>瞬间</dt>
                <dd>{{ card.stats.key_moment_count }}</dd>
              </div>
              <div>
                <dt>声音</dt>
                <dd>{{ card.stats.audio_event_count }}</dd>
              </div>
            </dl>

            <details
              v-if="card.structure.length || card.highlights.length"
              class="card-fold"
            >
              <summary>
                结构与看点
                <span>{{ card.structure.length }} 段 · {{ card.highlights.length }} 个高光</span>
              </summary>
              <div class="fold-body">
                <button
                  v-for="(item, itemIndex) in card.structure"
                  :key="`structure-${itemIndex}`"
                  type="button"
                  class="fold-row"
                  @click="seekCard(card, item.span.start_ms)"
                >
                  <span class="fold-time">{{ formatSpan(item.span) }}</span>
                  <span class="fold-copy">
                    <strong>
                      {{ item.role || `段落 ${itemIndex + 1}` }}
                    </strong>
                    <span v-if="item.summary">{{ item.summary }}</span>
                  </span>
                </button>
                <button
                  v-for="(highlight, highlightIndex) in card.highlights"
                  :key="`highlight-${highlightIndex}`"
                  type="button"
                  class="fold-row fold-row--highlight"
                  @click="seekCard(card, highlight.span.start_ms)"
                >
                  <span class="fold-time">{{ formatSpan(highlight.span) }}</span>
                  <span class="fold-copy">
                    <strong>{{ highlight.title || '高光' }}</strong>
                    <span v-if="highlight.reason">{{ highlight.reason }}</span>
                  </span>
                </button>
              </div>
            </details>

            <div class="card-actions">
              <el-button size="small" class="card-action" @click="seekCard(card, 0)">
                <el-icon><Aim /></el-icon>
                定位素材
              </el-button>
              <el-button
                size="small"
                type="primary"
                plain
                class="card-action"
                @click="openWindow(card)"
              >
                <el-icon><View /></el-icon>
                分析窗口
              </el-button>
            </div>
          </article>
        </div>
      </template>
    </template>

    <AnalysisWindowDrawer
      v-model="windowOpen"
      :project-id="projectId"
      :asset-id="activeWindowCard?.asset_id ?? ''"
      :asset-name="activeWindowCard?.name ?? ''"
      @seek="handleWindowSeek"
    />
  </section>
</template>

<style scoped>
.asset-panel {
  position: relative;
  padding: 20px 22px 22px;
  color: var(--ink-900);
  background: linear-gradient(180deg, var(--paper-50), var(--paper-100));
  border: 1px solid rgba(35, 28, 22, 0.26);
  border-radius: 4px;
  box-shadow: var(--shadow-paper);
}

.panel-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 14px;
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

.head-tools {
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 8px;
}

.panel-kicker {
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

.refresh-cards {
  min-height: 28px;
}

.cards-intro {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 14px 16px;
  background: rgba(252, 248, 238, 0.55);
  border: 1px dashed var(--ink-100);
  border-radius: 3px;
}

.cards-intro p {
  max-width: 560px;
  color: var(--ink-500);
  font-size: 12px;
  line-height: 1.7;
}

.cards-loading {
  display: grid;
  gap: 8px;
  padding: 6px 0;
}

.loading-line {
  height: 12px;
  background: var(--paper-200);
  border-radius: 2px;
  animation: shimmer 1.4s ease-in-out infinite;
}

.loading-line--short {
  width: 60%;
}

.cards-empty {
  padding: 16px;
  color: var(--ink-500);
  background: rgba(252, 248, 238, 0.55);
  border: 1px dashed var(--ink-100);
  border-radius: 3px;
  font-size: 12px;
}

.cards-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 12px;
  margin-bottom: 10px;
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 10px;
}

.cards-meta-warn {
  color: var(--warning);
}

.cards-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.asset-card {
  position: relative;
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 7px;
  padding: 14px 14px 12px;
  background: linear-gradient(180deg, var(--paper-50), var(--paper-100));
  border: 1px solid rgba(35, 28, 22, 0.22);
  border-radius: 3px;
  box-shadow: var(--shadow-paper-sm);
}

.asset-card::after {
  position: absolute;
  inset: 0;
  border-radius: inherit;
  background-image: var(--grain);
  background-size: 160px 160px;
  content: "";
  mix-blend-mode: multiply;
  opacity: 0.04;
  pointer-events: none;
}

.card-top {
  display: flex;
  align-items: center;
  gap: 6px;
}

.card-index {
  color: var(--ink-300);
  font-family: var(--font-mono);
  font-size: 10px;
}

.status-chip {
  padding: 1px 6px;
  color: var(--ink-700);
  background: var(--paper-200);
  border: 1px solid rgba(35, 28, 22, 0.14);
  border-radius: 2px;
  font-family: var(--font-mono);
  font-size: 9px;
  font-weight: 700;
  line-height: 1.7;
}

.status-chip--ready {
  color: var(--paper-50);
  background: var(--success);
  border-color: var(--success);
}

.status-chip--active {
  color: var(--ink-900);
  background: var(--note-yellow);
  border-color: rgba(35, 28, 22, 0.2);
}

.status-chip--error {
  color: var(--paper-50);
  background: var(--danger);
  border-color: var(--danger);
}

.card-duration {
  margin-left: auto;
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 10px;
}

.card-title {
  color: var(--ink-900);
  font-family: var(--font-display);
  font-size: 17px;
  line-height: 1.3;
  overflow-wrap: anywhere;
}

.card-source {
  overflow: hidden;
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 10px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.card-one-line {
  color: var(--ink-700);
  font-size: 12px;
  line-height: 1.65;
  overflow-wrap: anywhere;
}

.card-one-line--empty {
  color: var(--ink-300);
}

.card-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.tag {
  padding: 1px 5px;
  color: var(--ink-700);
  background: var(--paper-200);
  border: 1px solid rgba(35, 28, 22, 0.12);
  border-radius: 2px;
  font-family: var(--font-mono);
  font-size: 9px;
  line-height: 1.7;
}

.tag--accent {
  color: var(--thread-700);
  background: var(--thread-100);
  border-color: rgba(182, 58, 46, 0.3);
}

.card-keywords {
  display: flex;
  flex-wrap: wrap;
  gap: 3px 8px;
  color: var(--ink-500);
  font-size: 10px;
}

.card-stats {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 4px;
  margin: 2px 0 0;
  padding-top: 8px;
  border-top: 1px dashed var(--ink-100);
}

.card-stats div {
  display: grid;
  gap: 1px;
}

.card-stats dt {
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 9px;
}

.card-stats dd {
  margin: 0;
  color: var(--ink-900);
  font-family: var(--font-display);
  font-size: 15px;
  font-weight: 700;
  line-height: 1.2;
}

.card-fold {
  background: rgba(246, 238, 221, 0.6);
  border: 1px solid var(--ink-100);
  border-radius: 2px;
}

.card-fold > summary {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 6px 8px;
  color: var(--ink-700);
  cursor: pointer;
  font-family: var(--font-mono);
  font-size: 10px;
  list-style: none;
}

.card-fold > summary::-webkit-details-marker {
  display: none;
}

.card-fold > summary::before {
  margin-right: 5px;
  color: var(--thread-600);
  content: "▸";
  font-size: 10px;
}

.card-fold[open] > summary::before {
  content: "▾";
}

.card-fold > summary span {
  margin-left: auto;
  color: var(--ink-300);
  font-size: 9px;
  white-space: nowrap;
}

.fold-body {
  display: grid;
  gap: 4px;
  padding: 0 7px 7px;
}

.fold-row {
  display: grid;
  grid-template-columns: 76px minmax(0, 1fr);
  gap: 7px;
  padding: 5px 6px;
  color: var(--ink-700);
  background: var(--paper-50);
  border: 1px solid transparent;
  border-radius: 2px;
  text-align: left;
}

.fold-row:hover,
.fold-row:focus-visible {
  border-color: var(--thread-600);
}

.fold-row--highlight {
  border-left: 2px solid var(--thread-600);
}

.fold-time {
  color: var(--thread-700);
  font-family: var(--font-mono);
  font-size: 9px;
  line-height: 1.8;
  white-space: nowrap;
}

.fold-copy {
  display: grid;
  gap: 1px;
  min-width: 0;
  font-size: 11px;
  line-height: 1.55;
  overflow-wrap: anywhere;
}

.fold-copy strong {
  color: var(--ink-900);
  font-size: 11px;
}

.card-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: auto;
  padding-top: 8px;
  border-top: 1px dashed var(--ink-100);
}

.card-action {
  min-height: 30px;
}

.state-box {
  display: grid;
  justify-items: center;
  gap: 8px;
  padding: 26px 18px;
  text-align: center;
  background: var(--paper-50);
  border: 1px dashed var(--ink-300);
  border-radius: 4px;
}

.state-box--error {
  border-color: var(--danger);
}

.state-code {
  display: grid;
  width: 34px;
  height: 34px;
  place-items: center;
  color: var(--paper-50);
  background: var(--ink-900);
  border-radius: 3px;
  font-family: var(--font-mono);
  font-size: 12px;
  font-weight: 700;
}

.state-box--error .state-code {
  background: var(--danger);
}

.state-box h3 {
  color: var(--ink-900);
  font-family: var(--font-display);
  font-size: 18px;
}

.state-box p {
  max-width: 420px;
  color: var(--ink-500);
  font-size: 12px;
  line-height: 1.75;
}

@keyframes shimmer {
  0%,
  100% {
    opacity: 0.5;
  }
  50% {
    opacity: 1;
  }
}

@media (max-width: 767px) {
  .cards-grid {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 767px) {
  .asset-panel {
    padding: 16px 14px 18px;
  }

  .panel-head {
    flex-direction: column;
    gap: 8px;
  }

  .head-tools {
    width: 100%;
    justify-content: space-between;
  }

  .cards-intro {
    flex-direction: column;
    align-items: stretch;
  }

  .cards-intro :deep(.el-button) {
    min-height: 44px;
  }

  .asset-card {
    padding: 13px 12px 11px;
  }

  .card-fold > summary,
  .fold-row {
    min-height: 44px;
    align-items: center;
  }

  .card-action {
    min-height: 44px;
    flex: 1 1 120px;
  }

  .refresh-cards {
    min-height: 44px;
  }
}
</style>