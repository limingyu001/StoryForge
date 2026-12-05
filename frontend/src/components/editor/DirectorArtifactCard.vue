<script setup lang="ts">
import { computed, ref } from 'vue'

import type { DirectorArtifact } from '@/types/directorConversation'

const props = defineProps<{
  artifact: DirectorArtifact
}>()

const emit = defineEmits<{
  confirm: [id: string]
  cancel: [id: string]
}>()

const showDetails = ref(false)

const isDetail = computed(() => props.artifact.kind === 'detail_edit')
const payload = computed(() => props.artifact.payload)
const report = computed(() => props.artifact.report)
const canApply = computed(() =>
  ['draft', 'awaiting_confirm', 'awaiting_apply'].includes(
    props.artifact.status,
  ),
)
const statusLabel = computed(() => {
  const labels: Record<string, string> = {
    draft: '待处理',
    awaiting_confirm: '待确认',
    awaiting_apply: '待应用',
    applying: '应用中',
    applied: '已应用',
    partial: '部分应用',
    failed: '应用失败',
    cancelled: '已取消',
    unsupported: '暂未接入',
    conflict: '有冲突',
    rejected: '已拒绝',
  }
  return labels[props.artifact.status] ?? props.artifact.status
})
const targets = computed(() => payload.value.targets ?? [])
const affectedKeys = computed(() => payload.value.affected_shot_keys ?? [])
const shotCount = computed(() => payload.value.shots?.length ?? 0)
const structureLabel = computed(() => {
  const labels: Record<string, string> = {
    chaptered: '分章结构',
    chronological: '按时间顺序',
    three_act: '三幕结构',
    hook_first: '钩子前置',
    montage: '蒙太奇',
  }
  const structure = payload.value.story?.structure
  return structure ? labels[structure] ?? structure : ''
})

function targetLabel(target: {
  type: string
  description?: string
  shot_key?: string | null
  item_id?: string | null
  act_id?: string | null
  media_id?: string | null
}): string {
  if (target.description) return target.description
  if (target.shot_key) return `镜头 ${target.shot_key}`
  if (target.item_id) return `片段 ${target.item_id}`
  if (target.act_id) return `第 ${target.act_id} 幕`
  if (target.media_id) return `素材 ${target.media_id}`
  return target.type === 'global' ? '全片' : target.type
}
</script>

<template>
  <article class="artifact-card" :class="{ 'artifact-card--detail': isDetail }">
    <header class="artifact-head">
      <span class="artifact-kind">
        {{ isDetail ? '只改细节' : '改镜头列表' }}
      </span>
      <span class="artifact-status">{{ statusLabel }}</span>
    </header>

    <p class="artifact-summary">
      {{ artifact.human_summary || payload.intent?.summary || '导演修改' }}
    </p>

    <div v-if="isDetail" class="artifact-facts">
      <span class="fact-chip fact-chip--ok">镜头列表不变</span>
      <span v-for="target in targets" :key="`${target.type}-${target.shot_key || target.item_id || target.act_id}`" class="fact-chip">
        {{ targetLabel(target) }}
      </span>
      <span v-if="payload.constraints?.preserve_total_duration" class="fact-chip">
        总时长不变
      </span>
    </div>

    <div v-else class="artifact-facts">
      <span class="fact-chip">{{ affectedKeys.length }} 个镜头受影响</span>
      <span class="fact-chip">{{ shotCount }} 个镜头</span>
      <span v-if="structureLabel" class="fact-chip">{{ structureLabel }}</span>
    </div>

    <p v-if="payload.warnings?.length" class="artifact-warning">
      {{ payload.warnings.join('；') }}
    </p>

    <div v-if="report" class="artifact-report">
      <p v-if="report.interpreted_as" class="report-line">
        剪辑 Agent 理解为：{{ report.interpreted_as }}
      </p>
      <p class="report-line">
        镜头列表：{{ report.shot_list_changed ? '有变化' : '未变' }}
      </p>
      <p v-if="report.warnings?.length" class="report-line report-line--warn">
        {{ report.warnings.join('；') }}
      </p>
      <p v-if="report.deviations?.length" class="report-line report-line--warn">
        {{ report.deviations.length }} 处偏差
      </p>
    </div>

    <div v-if="showDetails" class="artifact-details">
      <pre>{{ JSON.stringify(payload, null, 2) }}</pre>
    </div>

    <footer class="artifact-actions">
      <button type="button" class="link-button" @click="showDetails = !showDetails">
        {{ showDetails ? '收起指令' : '查看指令' }}
      </button>
      <span class="artifact-action-spacer"></span>
      <button
        v-if="canApply"
        type="button"
        class="ghost-button"
        @click="emit('cancel', artifact.id)"
      >
        取消
      </button>
      <button
        v-if="canApply"
        type="button"
        class="primary-button"
        @click="emit('confirm', artifact.id)"
      >
        应用
      </button>
    </footer>
  </article>
</template>

<style scoped>
.artifact-card {
  margin: 6px 0 2px;
  padding: 9px 10px;
  border: 1px solid #d8e5dd;
  border-radius: 11px;
  background: #fbfdfb;
}

.artifact-card--detail {
  border-color: #dbe5ef;
  background: #fbfcff;
}

.artifact-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.artifact-kind {
  padding: 2px 7px;
  border-radius: 999px;
  color: #3f7a5c;
  font-size: 9px;
  background: #edf7f1;
}

.artifact-card--detail .artifact-kind {
  color: #4f6f8a;
  background: #eef4fa;
}

.artifact-status {
  color: var(--faint);
  font-size: 9px;
}

.artifact-summary {
  margin-top: 6px;
  color: var(--text-soft);
  font-size: 11px;
  line-height: 1.6;
}

.artifact-facts {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  margin-top: 7px;
}

.fact-chip {
  padding: 2px 6px;
  border-radius: 999px;
  color: var(--faint);
  font-size: 8px;
  background: var(--surface-soft);
}

.fact-chip--ok {
  color: #2f7d5f;
  background: #edf7f1;
}

.artifact-warning {
  margin-top: 7px;
  color: #8a7560;
  font-size: 9px;
  line-height: 1.5;
}

.artifact-report {
  margin-top: 7px;
  padding-top: 6px;
  border-top: 1px dashed var(--line);
}

.report-line {
  color: var(--muted);
  font-size: 9px;
  line-height: 1.6;
}

.report-line--warn {
  color: #8a7560;
}

.artifact-details {
  margin-top: 7px;
  padding: 7px;
  overflow: auto;
  max-height: 180px;
  border-radius: 8px;
  background: #f5f8f6;
}

.artifact-details pre {
  margin: 0;
  color: var(--muted);
  font-family: var(--font-mono);
  font-size: 8px;
  white-space: pre-wrap;
}

.artifact-actions {
  display: flex;
  align-items: center;
  gap: 5px;
  margin-top: 8px;
}

.artifact-action-spacer {
  flex: 1;
}

.link-button,
.ghost-button,
.primary-button {
  padding: 3px 8px;
  border: 0;
  border-radius: 7px;
  font-family: inherit;
  font-size: 9px;
  cursor: pointer;
}

.link-button {
  color: var(--faint);
  background: transparent;
}

.ghost-button {
  color: var(--muted);
  background: #ffffff;
  box-shadow: inset 0 0 0 1px var(--line);
}

.primary-button {
  color: #ffffff;
  background: var(--ember);
}
</style>