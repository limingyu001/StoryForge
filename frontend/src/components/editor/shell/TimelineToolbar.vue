<script setup lang="ts">
import {
  CircleCheck,
  Delete,
  EditPen,
  FullScreen,
  Link,
  Microphone,
  Plus,
  RefreshLeft,
  Scissor,
  ZoomIn,
  ZoomOut,
} from '@element-plus/icons-vue'

import type { RippleMode, RippleScope, TrackType } from '@/types/editing'
import { formatTimecode } from '@/utils/time'

const props = defineProps<{
  disabled: boolean
  canSplit: boolean
  canDelete: boolean
  hasGroup: boolean
  selectedCount: number
  zoomDisabled: boolean
  checking: boolean
  playheadMs: number
  pxPerSecond: number
  fps: number
  rippleMode: RippleMode
  rippleScope: RippleScope
  recording?: boolean
}>()

const emit = defineEmits<{
  (event: 'undo'): void
  (event: 'split'): void
  (event: 'delete'): void
  (event: 'unlink'): void
  (event: 'create-text'): void
  (event: 'add-marker'): void
  (event: 'record'): void
  (event: 'add-track', type: TrackType): void
  (event: 'check'): void
  (event: 'update:rippleMode', value: RippleMode): void
  (event: 'update:rippleScope', value: RippleScope): void
  (event: 'zoom-in'): void
  (event: 'zoom-out'): void
  (event: 'fit'): void
}>()

function handleAddTrack(command: TrackType): void {
  emit('add-track', command)
}

function handleRippleMode(event: Event): void {
  const value = (event.target as HTMLSelectElement).value
  emit('update:rippleMode', value === 'ripple' ? 'ripple' : 'lift')
}

function handleRippleScope(event: Event): void {
  const value = (event.target as HTMLSelectElement).value as RippleScope
  emit('update:rippleScope', value)
}
</script>

<template>
  <div class="timeline-toolbar">
    <div class="tool-cluster">
      <span class="tool-label">编辑</span>
      <button
        type="button"
        class="tl-btn"
        :disabled="props.disabled"
        title="撤销上一步操作（Ctrl+Z）"
        aria-label="撤销"
        @click="emit('undo')"
      >
        <el-icon><RefreshLeft /></el-icon>
      </button>
      <button
        type="button"
        class="tl-btn"
        :disabled="!canSplit"
        title="在播放头处分割（S）"
        aria-label="分割"
        @click="emit('split')"
      >
        <el-icon><Scissor /></el-icon>
      </button>
      <button
        type="button"
        class="tl-btn"
        :disabled="!canDelete"
        title="删除选中片段（Delete）"
        aria-label="删除"
        @click="emit('delete')"
      >
        <el-icon><Delete /></el-icon>
        <span v-if="selectedCount > 1" class="tool-badge">{{ selectedCount }}</span>
      </button>
      <button
        v-if="props.hasGroup"
        type="button"
        class="tl-btn"
        :disabled="props.disabled"
        title="解除音视频联动（L）"
        aria-label="解除联动"
        @click="emit('unlink')"
      >
        <el-icon><Link /></el-icon>
      </button>
    </div>

    <div class="tool-cluster">
      <span class="tool-label">添加</span>
      <button
        type="button"
        class="tl-btn"
        :disabled="props.disabled"
        title="在播放头处添加文字"
        aria-label="添加文字"
        @click="emit('create-text')"
      >
        <el-icon><EditPen /></el-icon>
      </button>
      <button
        type="button"
        class="tl-btn"
        :disabled="props.disabled"
        title="在播放头处添加标记（M）"
        aria-label="添加标记"
        @click="emit('add-marker')"
      >
        <el-icon><Plus /></el-icon>
      </button>
      <button
        type="button"
        class="tl-btn tl-btn--record"
        :disabled="props.disabled || Boolean(props.recording)"
        title="从当前播放头开始录音"
        aria-label="录音"
        @click="emit('record')"
      >
        <el-icon><Microphone /></el-icon>
      </button>
      <el-dropdown :disabled="props.disabled" @command="handleAddTrack">
        <button
          type="button"
          class="tl-btn tl-btn--text"
          :disabled="props.disabled"
          title="添加视频/音频/字幕/叠加轨道"
        >
          <el-icon><Plus /></el-icon>
          <span>轨道</span>
        </button>
        <template #dropdown>
          <el-dropdown-menu>
            <el-dropdown-item command="video">添加视频轨</el-dropdown-item>
            <el-dropdown-item command="audio">添加音频轨</el-dropdown-item>
            <el-dropdown-item command="subtitle">添加字幕轨</el-dropdown-item>
            <el-dropdown-item command="overlay">添加叠加轨</el-dropdown-item>
          </el-dropdown-menu>
        </template>
      </el-dropdown>
      <button
        type="button"
        class="tl-btn"
        :disabled="checking"
        title="校验当前序列的片段、轨道和引用"
        aria-label="检查工程"
        @click="emit('check')"
      >
        <el-icon><CircleCheck /></el-icon>
      </button>
    </div>

    <div class="tool-cluster tool-cluster--right">
      <span class="toolbar-time">{{ formatTimecode(playheadMs, fps) }}</span>
      <span v-if="selectedCount > 1" class="selection-count">已选 {{ selectedCount }}</span>
      <label class="tool-select-wrap" title="删除模式">
        <select class="tool-select" :value="rippleMode" :disabled="props.disabled" @change="handleRippleMode">
          <option value="lift">留空</option>
          <option value="ripple">波纹</option>
        </select>
      </label>
      <label class="tool-select-wrap" title="波纹范围">
        <select class="tool-select" :value="rippleScope" :disabled="props.disabled" @change="handleRippleScope">
          <option value="linked">联动组</option>
          <option value="track">整条轨</option>
          <option value="all_tracks">所有轨</option>
        </select>
      </label>
      <div class="zoom-cluster">
        <button
          type="button"
          class="tl-btn"
          :disabled="zoomDisabled"
          title="缩小时间线（Ctrl+滚轮）"
          aria-label="缩小时间线"
          @click="emit('zoom-out')"
        >
          <el-icon><ZoomOut /></el-icon>
        </button>
        <span class="zoom-value">{{ Math.round(pxPerSecond) }}</span>
        <button
          type="button"
          class="tl-btn"
          :disabled="zoomDisabled"
          title="放大时间线（Ctrl+滚轮）"
          aria-label="放大时间线"
          @click="emit('zoom-in')"
        >
          <el-icon><ZoomIn /></el-icon>
        </button>
        <button
          type="button"
          class="tl-btn"
          :disabled="zoomDisabled"
          title="让整条时间线适配窗口"
          aria-label="适配时间线"
          @click="emit('fit')"
        >
          <el-icon><FullScreen /></el-icon>
        </button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.timeline-toolbar {
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 8px;
  padding: 7px 10px;
  overflow-x: auto;
  background: var(--ed-surface-2);
  border-bottom: 1px solid var(--ed-line-strong);
  scrollbar-width: thin;
}

.tool-cluster {
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 3px;
  padding-right: 8px;
  border-right: 1px solid var(--ed-line);
}

.tool-cluster--right {
  margin-left: auto;
  padding-right: 0;
  border-right: 0;
}

.tool-label {
  margin-right: 2px;
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 8px;
  letter-spacing: 0.08em;
  white-space: nowrap;
}

.tl-btn {
  position: relative;
  display: inline-flex;
  height: 28px;
  min-width: 28px;
  align-items: center;
  justify-content: center;
  gap: 4px;
  padding: 0 6px;
  color: var(--ink-800, var(--ink-900));
  background: var(--paper-50);
  border: 1px solid var(--ed-line);
  border-radius: 3px;
  font-size: 11px;
  font-weight: 600;
  white-space: nowrap;
}

.tl-btn:hover:not(:disabled) {
  color: var(--ink-900);
  background: #fffdf8;
  border-color: var(--ink-900);
}

.tl-btn:disabled {
  cursor: not-allowed;
  opacity: 0.4;
}

.tl-btn--text {
  padding: 0 8px;
}

.tool-badge {
  position: absolute;
  top: -4px;
  right: -4px;
  display: grid;
  min-width: 14px;
  height: 14px;
  padding: 0 3px;
  place-items: center;
  color: var(--paper-50);
  background: var(--thread-600);
  border-radius: 999px;
  font-family: var(--font-mono);
  font-size: 8px;
}

.toolbar-time {
  padding: 2px 7px;
  color: var(--paper-100);
  background: var(--ink-900);
  border-radius: 2px;
  font-family: var(--font-mono);
  font-size: 10px;
  white-space: nowrap;
}

.selection-count {
  color: var(--thread-700);
  font-family: var(--font-mono);
  font-size: 9px;
  white-space: nowrap;
}

.tool-select-wrap {
  display: inline-flex;
}

.tool-select {
  height: 28px;
  padding: 0 18px 0 7px;
  appearance: none;
  color: var(--ink-800, var(--ink-900));
  background:
    url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='8' height='6'%3E%3Cpath d='M1 1l3 3 3-3' fill='none' stroke='%236c5d4d' stroke-width='1.4'/%3E%3C/svg%3E")
      no-repeat right 5px center / 8px 6px,
    var(--paper-50);
  border: 1px solid var(--ed-line);
  border-radius: 3px;
  font: inherit;
  font-size: 10px;
}

.tool-select:disabled {
  opacity: 0.45;
}

.zoom-cluster {
  display: flex;
  align-items: center;
  gap: 2px;
}

.zoom-value {
  min-width: 28px;
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 9px;
  text-align: center;
}

@media (max-width: 1023px) {
  .timeline-toolbar {
    gap: 5px;
    padding: 4px 6px;
  }

  .tool-label {
    display: none;
  }

  .tool-cluster {
    gap: 2px;
    padding-right: 5px;
  }

  .tl-btn {
    height: 26px;
    min-width: 26px;
    padding: 0 4px;
  }

  .tl-btn--text span {
    display: none;
  }

  .tool-select {
    height: 26px;
    padding: 0 16px 0 5px;
    font-size: 9px;
  }

  .zoom-value {
    display: none;
  }
}

/* 手机：把 26px 的小按钮放大到手指能点准的尺寸，工具条本来就横向可滚 */
@media (max-width: 767px) {
  .timeline-toolbar {
    gap: 6px;
    padding: 6px 8px;
  }

  .tool-cluster {
    gap: 4px;
    padding-right: 8px;
  }

  .tl-btn {
    height: 40px;
    min-width: 40px;
    padding: 0 9px;
    font-size: 13px;
  }

  .tl-btn :deep(.el-icon) {
    font-size: 18px;
  }

  .tool-select {
    height: 40px;
    padding: 0 22px 0 9px;
    font-size: 12px;
  }
}

</style>
