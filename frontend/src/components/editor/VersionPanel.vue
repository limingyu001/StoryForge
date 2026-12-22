<script setup lang="ts">
import { onMounted, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Delete, Refresh, VideoPlay } from '@element-plus/icons-vue'

import { useEditingStore } from '@/stores/editing'
import { useVersionStore } from '@/stores/versions'
import { formatDateTime } from '@/utils/format'

const editing = useEditingStore()
const versions = useVersionStore()

const name = ref('')
const description = ref('')
const showAdvanced = ref(false)
const showChanges = ref(false)

watch(
  () => editing.project?.project_id,
  () => {
    if (editing.project) {
      void versions.load()
      void versions.loadChanges()
    }
  },
  { immediate: true },
)

onMounted(() => {
  if (editing.project) void versions.load()
})

async function create(): Promise<void> {
  const value = name.value.trim()
  if (!value) {
    ElMessage.warning('给版本起个名字')
    return
  }
  const ok = await versions.addVersion(value, description.value.trim() || undefined)
  if (ok) {
    name.value = ''
    description.value = ''
    ElMessage.success('版本已保存')
  } else if (versions.error) {
    ElMessage.error(versions.error)
  }
}

async function restore(versionId: string): Promise<void> {
  try {
    await ElMessageBox.confirm(
      '恢复会用这个版本覆盖当前时间线，当前未保存的修改会丢失。',
      '恢复版本',
      { type: 'warning', confirmButtonText: '恢复', cancelButtonText: '取消' },
    )
  } catch {
    return
  }
  const ok = await versions.restore(versionId)
  if (ok) ElMessage.success('已恢复到该版本')
  else if (versions.error) ElMessage.error(versions.error)
}

async function remove(versionId: string): Promise<void> {
  try {
    await ElMessageBox.confirm('删除这个版本？快照文件会被移除。', '删除版本', {
      type: 'warning',
      confirmButtonText: '删除',
      cancelButtonText: '取消',
    })
  } catch {
    return
  }
  const ok = await versions.remove(versionId)
  if (ok) ElMessage.success('版本已删除')
  else if (versions.error) ElMessage.error(versions.error)
}

async function createCheckpoint(): Promise<void> {
  const ok = await versions.addCheckpoint()
  if (ok) ElMessage.success('检查点已创建')
  else if (versions.error) ElMessage.error(versions.error)
}

async function restoreCheckpoint(id: string): Promise<void> {
  const ok = await versions.restoreFromCheckpoint(id)
  if (ok) ElMessage.success('已恢复检查点')
  else if (versions.error) ElMessage.error(versions.error)
}

async function removeCheckpoint(id: string): Promise<void> {
  const ok = await versions.removeCheckpoint(id)
  if (ok) ElMessage.success('检查点已删除')
  else if (versions.error) ElMessage.error(versions.error)
}
</script>

<template>
  <section class="version-panel">
    <div class="version-create">
      <div class="version-create__row">
        <el-input v-model="name" size="small" placeholder="版本名，比如：粗剪 v1" />
        <el-button size="small" type="primary" :loading="versions.busy" @click="create">
          创建版本
        </el-button>
      </div>
      <div class="version-create__row">
        <el-input
          v-model="description"
          size="small"
          placeholder="描述（可选）"
          class="version-desc"
        />
        <el-button
          size="small"
          text
          title="刷新版本列表"
          aria-label="刷新版本列表"
          @click="versions.load"
        >
          <el-icon><Refresh /></el-icon>
        </el-button>
      </div>
    </div>

    <div class="version-list">
      <article
        v-for="version in versions.versions"
        :key="version.id"
        class="version-row"
      >
        <div class="version-copy">
          <strong>{{ version.name }}</strong>
          <span>
            版本 {{ version.revision }} · {{ formatDateTime(version.created_at) }}
          </span>
          <span v-if="version.description" class="version-desc-text">
            {{ version.description }}
          </span>
        </div>
        <div class="version-actions">
          <el-button size="small" text @click="restore(version.id)">
            <el-icon><VideoPlay /></el-icon>
            恢复
          </el-button>
          <el-button size="small" text type="danger" @click="remove(version.id)">
            <el-icon><Delete /></el-icon>
          </el-button>
        </div>
      </article>
      <p v-if="!versions.versions.length" class="version-empty">
        还没有命名版本。先保存一个粗剪版本。
      </p>
    </div>

    <button type="button" class="advanced-toggle" @click="showAdvanced = !showAdvanced">
      高级 / 检查点 {{ showAdvanced ? '▾' : '▸' }}
    </button>
    <div v-if="showAdvanced" class="checkpoint-block">
      <el-button size="small" @click="createCheckpoint">创建检查点</el-button>
      <div
        v-for="checkpoint in versions.checkpoints"
        :key="checkpoint.id"
        class="checkpoint-row"
      >
        <span>{{ checkpoint.name }} · {{ formatDateTime(checkpoint.created_at) }}</span>
        <el-button size="small" text @click="restoreCheckpoint(checkpoint.id)">
          恢复
        </el-button>
        <el-button size="small" text type="danger" @click="removeCheckpoint(checkpoint.id)">
          删除
        </el-button>
      </div>
      <p v-if="!versions.checkpoints.length" class="version-empty">
        还没有检查点。
      </p>
    </div>

    <button type="button" class="advanced-toggle" @click="showChanges = !showChanges">
      最近变更 {{ showChanges ? '▾' : '▸' }}
    </button>
    <div v-if="showChanges" class="change-block">
      <el-button size="small" text @click="versions.loadChanges()">刷新变更</el-button>
      <div
        v-for="change in versions.changes.slice(-12).reverse()"
        :key="change.revision"
        class="change-row"
      >
        <span class="change-rev">#{{ change.revision }}</span>
        <span class="change-summary">{{ change.summary }}</span>
        <span class="change-actor">{{ change.actor }}</span>
      </div>
      <p v-if="!versions.changes.length" class="version-empty">
        还没有变更记录。
      </p>
    </div>

    <div v-if="versions.error" class="version-error">{{ versions.error }}</div>
  </section>
</template>

<style scoped>
.version-panel {
  display: flex;
  min-height: 0;
  flex-direction: column;
  gap: 8px;
  overflow: hidden;
  border: 1px solid var(--line);
  border-radius: 16px;
  background: #ffffff;
}

.panel-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  padding: 14px 16px 12px;
  border-bottom: 1px solid var(--line);
}

.panel-head h2 {
  font-family: var(--font-display);
  font-size: 16px;
  font-weight: 700;
}

.panel-head p {
  margin-top: 2px;
  color: var(--faint);
  font-size: 10px;
}

.version-create {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
  padding: 10px 14px 0;
}

.version-create :deep(.el-input) {
  flex: 1;
  min-width: 110px;
}

.version-desc {
  min-width: 100%;
}

.version-list {
  display: flex;
  flex-direction: column;
  gap: 5px;
  overflow-y: auto;
  padding: 6px 14px;
}

.version-row {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  padding: 8px 9px;
  border: 1px solid var(--line);
  border-radius: 9px;
  background: #fbfcfa;
}

.version-copy {
  display: flex;
  min-width: 0;
  flex: 1;
  flex-direction: column;
  gap: 1px;
}

.version-copy strong {
  color: var(--text-soft);
  font-size: 11px;
}

.version-copy span {
  color: var(--faint);
  font-size: 8px;
}

.version-desc-text {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.version-actions {
  display: flex;
  flex: 0 0 auto;
  gap: 2px;
}

.version-empty {
  color: var(--faint);
  font-size: 9px;
  text-align: center;
}

.advanced-toggle {
  padding: 4px 16px;
  border: 0;
  border-top: 1px dashed var(--line);
  color: var(--faint);
  font-size: 9px;
  text-align: left;
  cursor: pointer;
  background: transparent;
}

.checkpoint-block,
.change-block {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 4px 14px;
}

.checkpoint-row,
.change-row {
  display: flex;
  align-items: center;
  gap: 6px;
  color: var(--faint);
  font-size: 8px;
}

.checkpoint-row span {
  flex: 1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.change-rev {
  flex: 0 0 auto;
  color: var(--ember-bright);
  font-family: var(--font-mono);
}

.change-summary {
  flex: 1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.change-actor {
  flex: 0 0 auto;
}

.version-error {
  margin: 0 14px 10px;
  padding: 6px 8px;
  border-radius: 7px;
  color: #a8584d;
  font-size: 9px;
  background: #fdf4f2;
}
/* ===== Gether Bold UI 皮肤层（追加，靠后覆盖） ===== */

.panel-head,
.transform-head {
  padding-bottom: 8px;
  border-bottom: 2px solid var(--bold-ink, #0a0a0a);
}

.panel-head h2,
.panel-head h3,
.transform-head h2,
.transform-head h3 {
  margin: 0;
  color: var(--bold-ink, #0a0a0a);
  font-family: var(--bold-display, sans-serif);
  font-size: 14px;
  font-weight: 900;
  letter-spacing: -0.02em;
}

.section-title,
.menu-label,
.transform-label,
.subtitle-meta,
.overlay-hint,
.overlay-note,
.transform-hint,
.version-desc,
.change-actor,
.shortcut-note,
.agent-events {
  color: var(--bold-muted, #5f5f57);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 800;
  letter-spacing: 0.12em;
  text-transform: uppercase;
}

.version-row,
.checkpoint-row,
.change-row {
  padding: 7px 8px;
  background: var(--bold-panel, #fffdf4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  border-bottom-width: 0;
  font-size: 11px;
}

.version-row:last-child,
.checkpoint-row:last-child,
.change-row:last-child {
  border-bottom-width: 2px;
}

.change-rev {
  padding: 1px 5px;
  color: var(--bold-acid-ink, #080b20);
  background: var(--bold-acid, #6f8cff);
  border: 2px solid var(--bold-ink, #0a0a0a);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 800;
}

.change-summary,
.version-desc-text {
  color: var(--bold-ink, #0a0a0a);
  font-size: 11px;
  line-height: 1.7;
}

.version-create {
  color: var(--bold-acid-ink, #080b20);
  background: var(--bold-acid, #6f8cff);
  border: 2px solid var(--bold-ink, #0a0a0a);
  font-family: var(--bold-body, sans-serif);
  font-size: 11px;
  font-weight: 800;
  cursor: pointer;
}

.version-copy,
.advanced-toggle {
  color: var(--bold-ink, #0a0a0a);
  background: none;
  border: 0;
  border-bottom: 2px solid var(--bold-acid, #6f8cff);
  font-family: var(--bold-body, sans-serif);
  font-size: 11px;
  font-weight: 800;
  cursor: pointer;
}

.change-block,
.checkpoint-block {
  padding: 8px;
  background: var(--bold-paper, #f3f0e4);
  border: 2px solid var(--bold-ink, #0a0a0a);
}

.version-empty {
  color: var(--bold-muted, #5f5f57);
  background: var(--bold-paper, #f3f0e4);
  border: 2px dashed var(--bold-ink, #0a0a0a);
  font-size: 12px;
  text-align: center;
}

.version-error {
  color: #fff;
  background: var(--bold-red, #ff3b30);
  border: 2px solid var(--bold-ink, #0a0a0a);
  font-size: 11px;
  font-weight: 700;
}

.version-panel :deep(.el-button) {
  min-height: 26px;
  padding: 0 9px;
  color: var(--bold-ink, #0a0a0a);
  background: var(--bold-panel, #fffdf4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  font-family: var(--bold-body, sans-serif);
  font-size: 11px;
  font-weight: 800;
  box-shadow: none;
}

.version-panel :deep(.el-button:hover:not(.is-disabled)) {
  color: var(--bold-panel, #fffdf4);
  background: var(--bold-ink, #0a0a0a);
}

.version-panel :deep(.el-button--primary) {
  color: var(--bold-acid-ink, #080b20);
  background: var(--bold-acid, #6f8cff);
  border-color: var(--bold-ink, #0a0a0a);
}

.version-panel :deep(.el-input__wrapper),
.version-panel :deep(.el-select__wrapper),
.version-panel :deep(.el-textarea__inner),
.version-panel :deep(.el-input-number) {
  background: var(--bold-paper, #f3f0e4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  box-shadow: none;
}
/* —— 紧凑重排：去掉只剩刷新按钮的标题行；创建区收成两行 —— */
.version-panel {
  gap: 4px;
}

.version-create {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 0;
  color: var(--ink-900);
  background: transparent;
  border: 0;
  font-size: 10px;
  font-weight: 500;
  cursor: default;
}

.version-create__row {
  display: flex;
  min-width: 0;
  align-items: center;
  gap: 4px;
}

.version-create__row :deep(.el-input) {
  flex: 1 1 0;
  width: auto;
  min-width: 0;
}

.version-create__row :deep(.el-button) {
  flex: 0 0 auto;
}

.version-create__row :deep(.el-button.is-text) {
  width: 24px;
  padding: 0;
}

.version-list {
  gap: 3px;
  padding: 0;
}

.version-row {
  gap: 4px;
  border-width: 1px;
  border-radius: 4px;
}

.version-row:last-child {
  border-bottom-width: 1px;
}

.version-copy strong {
  font-size: 10px;
}

.version-copy span {
  font-size: 8px;
}

.version-actions :deep(.el-button) {
  min-height: 20px !important;
  padding: 0 4px !important;
}

.advanced-toggle {
  padding: 2px 0;
  border-bottom-width: 1px;
  font-size: 9px;
}

.checkpoint-block,
.change-block {
  gap: 2px;
  padding: 4px 6px;
  border-width: 1px;
  border-radius: 4px;
}

.checkpoint-row,
.change-row {
  padding: 2px 4px;
  border-width: 0 0 1px 0;
  font-size: 9px;
}

.checkpoint-row:last-child,
.change-row:last-child {
  border-bottom-width: 0;
}

.version-empty {
  padding: 8px;
  font-size: 10px;
}

.version-error {
  margin: 0;
  padding: 4px 6px;
  font-size: 9px;
}
</style>