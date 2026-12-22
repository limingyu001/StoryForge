<script setup lang="ts">
import type { ParsedEditingError } from '@/api/editing'
import type { RecoveredFrom, SaveState } from '@/types/editing'

defineProps<{
  saveState: SaveState
  conflict: ParsedEditingError | null
  error: string
  recoveredFrom: RecoveredFrom
  projectCheck: { valid: boolean; issues: string[]; warnings: string[] } | null
  projectCheckOpen: boolean
}>()

const emit = defineEmits<{
  (event: 'refresh'): void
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
}
</style>
