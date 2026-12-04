<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { Download, VideoCamera } from '@element-plus/icons-vue'

import { renderFileUrl } from '@/api/rendering'
import { useEditingStore } from '@/stores/editing'
import type { RenderJob } from '@/types/editing'
import { formatDuration } from '@/utils/time'

const visible = defineModel<boolean>({ default: false })
const store = useEditingStore()

const starting = ref(false)
let pollTimer: number | undefined

const sequence = computed(() => store.sequence)
const job = computed(() => store.currentRender)
const running = computed(
  () => job.value?.status === 'queued' || job.value?.status === 'running',
)
const canStart = computed(
  () =>
    Boolean(sequence.value) &&
    !starting.value &&
    !running.value &&
    !store.saving &&
    (sequence.value?.duration_ms ?? 0) > 0,
)

function stopPolling(): void {
  if (pollTimer !== undefined) {
    window.clearInterval(pollTimer)
    pollTimer = undefined
  }
}

function startPolling(jobId: string): void {
  stopPolling()
  pollTimer = window.setInterval(() => {
    void store.pollRenderJob(jobId).then((latest) => {
      if (
        latest &&
        (latest.status === 'completed' || latest.status === 'failed')
      ) {
        stopPolling()
        if (latest.status === 'completed') ElMessage.success('成片已经生成')
        else ElMessage.error(latest.error || '导出失败')
      }
    })
  }, 1000)
}

async function start(): Promise<void> {
  if (!canStart.value) return
  starting.value = true
  const created = await store.startRenderJob()
  starting.value = false
  if (!created) {
    if (store.error) ElMessage.error(store.error)
    return
  }
  startPolling(created.job_id)
}

function openJob(entry: RenderJob): void {
  store.currentRender = entry
  if (entry.status === 'queued' || entry.status === 'running') {
    startPolling(entry.job_id)
  } else {
    stopPolling()
  }
}

function downloadUrl(entry: RenderJob): string {
  return renderFileUrl(store.projectId, entry.job_id)
}

watch(visible, (value) => {
  if (!value) {
    stopPolling()
    return
  }
  void store.refreshRenders().then(() => {
    const active = store.renderJobs.find(
      (entry) => entry.status === 'queued' || entry.status === 'running',
    )
    if (active) {
      store.currentRender = active
      startPolling(active.job_id)
    }
  })
})

onBeforeUnmount(stopPolling)
</script>

<template>
  <el-dialog v-model="visible" title="导出成片" width="620px" append-to-body>
    <div class="render-summary">
      <div>
        <span>输出规格</span>
        <strong>
          MP4 · {{ sequence?.format.width ?? 1920 }}×{{ sequence?.format.height ?? 1080 }}
          · {{ sequence?.format.fps ?? 30 }} fps
        </strong>
      </div>
      <div>
        <span>时间线时长</span>
        <strong>{{ formatDuration(sequence?.duration_ms ?? 0) }}</strong>
      </div>
    </div>

    <div class="render-actions">
      <el-button
        type="primary"
        :disabled="!canStart"
        :loading="starting || running"
        @click="start"
      >
        <el-icon><VideoCamera /></el-icon>
        {{ running ? '正在导出…' : '开始导出' }}
      </el-button>
      <span class="render-note">
        后端逐帧合成多轨画面、文字、转场与关键帧；静音/隐藏轨道会反映到成片。
      </span>
    </div>

    <div v-if="job" class="render-current">
      <div class="render-current-head">
        <strong>{{ job.job_id }}</strong>
        <el-tag
          size="small"
          :type="
            job.status === 'completed'
              ? 'success'
              : job.status === 'failed'
                ? 'danger'
                : 'warning'
          "
        >
          {{ job.status }}
        </el-tag>
      </div>
      <el-progress
        :percentage="Math.round(job.progress * 100)"
        :status="job.status === 'failed' ? 'exception' : job.status === 'completed' ? 'success' : undefined"
      />
      <p class="render-message">{{ job.error || job.message }}</p>
      <el-button
        v-if="job.status === 'completed'"
        type="success"
        plain
        tag="a"
        :href="downloadUrl(job)"
        download
      >
        <el-icon><Download /></el-icon>
        下载 MP4
      </el-button>
    </div>

    <div class="render-history">
      <span class="history-label">最近的导出</span>
      <button
        v-for="entry in store.renderJobs.slice(0, 6)"
        :key="entry.job_id"
        type="button"
        class="history-row"
        :class="{ 'history-row--active': entry.job_id === job?.job_id }"
        @click="openJob(entry)"
      >
        <span>{{ entry.job_id }}</span>
        <span>{{ entry.status }}</span>
        <span>{{ Math.round(entry.progress * 100) }}%</span>
        <span>{{ entry.width }}×{{ entry.height }}</span>
      </button>
      <p v-if="!store.renderJobs.length" class="history-empty">还没有导出记录。</p>
    </div>

    <template #footer>
      <el-button @click="visible = false">关闭</el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.render-summary {
  display: grid;
  gap: 8px;
  grid-template-columns: 1fr 1fr;
}

.render-summary > div {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 9px 11px;
  border: 1px solid var(--line);
  border-radius: 9px;
  background: #fbfcfa;
}

.render-summary span {
  color: var(--faint);
  font-size: 9px;
}

.render-summary strong {
  color: var(--text-soft);
  font-family: var(--font-mono);
  font-size: 11px;
}

.render-actions {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-top: 12px;
}

.render-note {
  color: var(--faint);
  font-size: 9px;
  line-height: 1.5;
}

.render-current {
  margin-top: 14px;
  padding: 10px;
  border: 1px solid var(--line);
  border-radius: 10px;
  background: #ffffff;
}

.render-current-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 7px;
}

.render-current-head strong {
  color: var(--text-soft);
  font-family: var(--font-mono);
  font-size: 10px;
}

.render-message {
  margin-top: 6px;
  color: var(--muted);
  font-size: 10px;
  line-height: 1.5;
}

.render-history {
  display: flex;
  flex-direction: column;
  gap: 4px;
  margin-top: 14px;
}

.history-label {
  color: var(--faint);
  font-size: 9px;
}

.history-row {
  display: grid;
  gap: 6px;
  padding: 6px 8px;
  border: 1px solid var(--line);
  border-radius: 7px;
  color: var(--faint);
  font-family: var(--font-mono);
  font-size: 9px;
  text-align: left;
  cursor: pointer;
  background: #fbfcfa;
  grid-template-columns: 1.7fr 0.8fr 0.5fr 0.8fr;
}

.history-row--active {
  border-color: var(--ember);
  background: #f2f8f4;
}

.history-empty {
  color: var(--faint);
  font-size: 9px;
}
</style>