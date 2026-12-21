<script setup lang="ts">
import type { ParsedEditingError } from '@/api/editing'
import type { RecoveredFrom, SaveState } from '@/types/editing'

defineProps<{
  saveState: SaveState
  conflict: ParsedEditingError | null
  error: string
  recoveredFrom: RecoveredFrom
  draftAvailable: boolean
  draftMode: boolean
  agentRunning: boolean
  agentStatus: string
  draftRevision: number
  agentOpen: boolean
  isPhone: boolean
  projectCheck: { valid: boolean; issues: string[]; warnings: string[] } | null
  projectCheckOpen: boolean
}>()

const emit = defineEmits<{
  (event: 'refresh'): void
  (event: 'toggle-draft'): void
  (event: 'open-agent'): void
  (event: 'cancel'): void
  (event: 'discard'): void
  (event: 'close-check'): void
}>()
</script>

<template>
  <div v-if="saveState === 'conflict'" class="editor-banner editor-banner--conflict" role="alert">
    <div>
      <span>这个项目在另一个窗口被改过。刷新后继续。</span>
      <ul v-if="conflict?.changed.length" class="changed-list">
        <li
          v-for="(change, index) in conflict.changed.slice(0, 10)"
          :key="`${change.path}-${index}`"
        >
          {{ change.path }} · {{ change.actor || 'unknown' }}
        </li>
      </ul>
    </div>
    <el-button size="small" type="primary" @click="emit('refresh')">刷新</el-button>
  </div>

  <div v-if="draftAvailable" class="editor-banner editor-banner--draft">
    <div>
      <span v-if="agentRunning">
        <template v-if="draftMode">
          AI 正在剪辑草稿 r{{ draftRevision ?? 0 }}，正式文档未变。
        </template>
        <template v-else>
          AI 草稿 r{{ draftRevision ?? 0 }} 在后台继续更新；你正在编辑正式文档。
        </template>
      </span>
      <span v-else>
        <template v-if="draftMode">
          {{ agentStatus === 'awaiting_user' ? 'AI 正在等你的回答' : 'AI 草稿已停止但未提交' }}（r{{ draftRevision ?? 0 }}）。
        </template>
        <template v-else>
          AI 草稿未提交（r{{ draftRevision ?? 0 }}）；你正在编辑正式文档。
        </template>
      </span>
      <small v-if="draftMode">当前预览和时间线是 AI 草稿，可以拖动播放头；要手动编辑请切回正式文档。</small>
      <small v-else>切回草稿可以预览 AI 的剪辑结果。</small>
    </div>
    <div class="draft-banner-actions">
      <el-button size="small" @click="emit('toggle-draft')">
        {{ draftMode ? '查看正式文档' : '查看 AI 草稿' }}
      </el-button>
      <el-button v-if="!agentOpen && !isPhone" size="small" @click="emit('open-agent')">查看 AI 进度</el-button>
      <el-button
        v-if="agentRunning"
        size="small"
        text
        type="warning"
        @click="emit('cancel')"
      >
        停止
      </el-button>
      <el-button
        v-else
        size="small"
        text
        type="danger"
        @click="emit('discard')"
      >
        丢弃草稿
      </el-button>
    </div>
  </div>

  <div v-if="recoveredFrom" class="editor-banner editor-banner--recover">
    工程文件损坏，已从{{ recoveredFrom === 'snapshot' ? '快照' : '备份' }}恢复。请检查最近一次编辑。
  </div>

  <div v-if="saveState === 'error' && error" class="editor-banner editor-banner--error">
    {{ error }}
  </div>

  <div
    v-if="projectCheckOpen && projectCheck"
    class="editor-banner"
    :class="projectCheck.valid && !projectCheck.warnings.length ? 'editor-banner--ok' : projectCheck.valid ? 'editor-banner--warn' : 'editor-banner--error'"
    role="status"
  >
    <div>
      <span v-if="projectCheck.valid">
        工程检查通过{{ projectCheck.warnings.length ? `，有 ${projectCheck.warnings.length} 条警告` : '' }}。
      </span>
      <span v-else>工程检查发现 {{ projectCheck.issues.length }} 个问题：</span>
      <ul v-if="projectCheck.issues.length || projectCheck.warnings.length" class="changed-list">
        <li v-for="(issue, index) in projectCheck.issues.slice(0, 8)" :key="`issue-${index}`">
          {{ issue }}
        </li>
        <li v-for="(warning, index) in projectCheck.valid ? projectCheck.warnings.slice(0, 8) : []" :key="`warn-${index}`">
          警告：{{ warning }}
        </li>
      </ul>
    </div>
    <el-button size="small" @click="emit('close-check')">关闭</el-button>
  </div>
</template>

<style scoped>
.editor-banner {
  display: flex;
  flex: 0 0 auto;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
  margin: 6px 12px 0;
  padding: 7px 10px;
  border: 1px solid var(--ed-line-strong);
  border-radius: 4px;
  background: var(--paper-50);
  font-size: 11px;
  line-height: 1.5;
}

.editor-banner--conflict {
  color: var(--thread-700);
  background: var(--thread-100);
  border-color: rgba(182, 58, 46, 0.5);
}

.editor-banner--draft {
  color: var(--ink-900);
  background: var(--note-yellow);
  border-color: rgba(165, 102, 20, 0.45);
}

.editor-banner--draft span {
  display: block;
  font-weight: 600;
}

.editor-banner--draft small {
  display: block;
  margin-top: 1px;
  color: var(--ink-700);
}

.editor-banner--recover {
  color: var(--ink-700);
  background: var(--paper-100);
}

.editor-banner--error {
  color: var(--danger);
  background: var(--thread-100);
  border-color: rgba(166, 47, 37, 0.4);
}

.editor-banner--ok {
  color: var(--success);
  background: #e6efe5;
  border-color: rgba(62, 106, 78, 0.4);
}

.editor-banner--warn {
  color: var(--warning);
  background: #f8edcf;
  border-color: rgba(165, 102, 20, 0.4);
}

.draft-banner-actions {
  display: flex;
  flex: 0 0 auto;
  flex-wrap: wrap;
  gap: 4px;
}

.changed-list {
  margin: 3px 0 0;
  padding-left: 16px;
  font-family: var(--font-mono);
  font-size: 10px;
  line-height: 1.5;
}

@media (max-width: 1023px) {
  .editor-banner {
    flex-direction: column;
    gap: 5px;
    margin: 4px 6px 0;
    padding: 6px 8px;
  }

  .draft-banner-actions {
    width: 100%;
  }
}
</style>
