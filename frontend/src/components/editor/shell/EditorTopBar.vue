<script setup lang="ts">
import type { UploadFile } from 'element-plus'
import { MoreFilled, RefreshLeft, Upload, VideoCamera } from '@element-plus/icons-vue'

import BackButton from '@/components/BackButton.vue'
import type { SaveState } from '@/types/editing'
import { MEDIA_ACCEPT } from '@/utils/upload'

withDefaults(
  defineProps<{
    projectName: string
    revision: number
    saveState: SaveState
    saveLabel: string
    saving: boolean
    uploading: boolean
    canExport: boolean
    isPhone?: boolean
    /** 竖屏剪辑工作台：顶栏收成手机 App 形状（返回 + 标题 + 撤销 + 更多 + 导出）。 */
    portrait?: boolean
  }>(),
  { isPhone: false, portrait: false },
)

const emit = defineEmits<{
  (event: 'back'): void
  (event: 'undo'): void
  (event: 'export'): void
  (event: 'upload', file: File): void
  (event: 'command', command: 'ai' | 'versions' | 'check' | 'refresh' | 'shortcuts'): void
}>()

function handleSlateCommand(
  command: 'ai' | 'versions' | 'check' | 'refresh' | 'shortcuts',
): void {
  emit('command', command)
}

function handleUploadChange(uploadFile: UploadFile): void {
  const raw = uploadFile.raw
  if (raw) emit('upload', raw)
}
</script>

<template>
  <header class="editor-head" :class="{ 'editor-head--portrait': portrait }">
    <div class="slate-left">
      <BackButton
        class="back-link"
        compact
        :touch="portrait"
        label="返回项目"
        aria-label="返回项目"
        title="返回项目"
        @back="emit('back')"
      />
      <div class="slate-title">
        <span class="slate-kicker">STORYFORGE · EDIT BAY</span>
        <div class="slate-title-row">
          <h1 :title="projectName">{{ projectName }}</h1>
          <span class="revision">r{{ revision }}</span>
          <span class="save-state" :class="`save-state--${saveState}`">
            {{ saveLabel }}
          </span>
        </div>
      </div>
    </div>

    <div class="slate-actions">
      <button
        type="button"
        class="slate-btn slate-btn--icon"
        :disabled="saving"
        title="撤销上一步操作（Ctrl+Z）"
        aria-label="撤销"
        @click="emit('undo')"
      >
        <el-icon><RefreshLeft /></el-icon>
      </button>

      <el-dropdown trigger="click" @command="handleSlateCommand">
        <button
          v-if="portrait"
          type="button"
          class="slate-btn slate-btn--icon slate-btn--ghost"
          aria-label="更多操作"
          title="更多操作"
        >
          <el-icon><MoreFilled /></el-icon>
        </button>
        <button
          v-else
          type="button"
          class="slate-btn slate-btn--ghost desktop-only"
          aria-label="更多操作"
          title="更多操作"
        >
          <span>更多</span>
          <span aria-hidden="true">▾</span>
        </button>
        <template #dropdown>
          <el-dropdown-menu>
            <el-dropdown-item command="versions">版本与快照</el-dropdown-item>
            <el-dropdown-item command="ai">AI 剪辑</el-dropdown-item>
            <el-dropdown-item command="check">检查工程</el-dropdown-item>
            <el-dropdown-item command="refresh">刷新工程</el-dropdown-item>
            <el-dropdown-item divided command="shortcuts">快捷键说明</el-dropdown-item>
          </el-dropdown-menu>
        </template>
      </el-dropdown>

      <button
        type="button"
        class="slate-btn slate-btn--export"
        :disabled="!canExport"
        aria-label="导出成片"
        title="把当前时间线导出为 MP4"
        @click="emit('export')"
      >
        <el-icon><VideoCamera /></el-icon>
        <span class="slate-btn__label">{{ portrait ? '导出' : '导出成片' }}</span>
      </button>

      <el-upload
        v-if="!portrait"
        class="head-upload desktop-only"
        :auto-upload="false"
        :show-file-list="false"
        :accept="MEDIA_ACCEPT"
        :disabled="uploading || saving"
        :on-change="handleUploadChange"
      >
        <button
          type="button"
          class="slate-btn slate-btn--icon"
          title="上传素材"
          aria-label="上传素材"
          :disabled="uploading || saving"
        >
          <el-icon><Upload /></el-icon>
        </button>
      </el-upload>
    </div>
  </header>
</template>

<style scoped>
.editor-head {
  position: relative;
  z-index: 10;
  display: flex;
  min-height: 58px;
  flex: 0 0 auto;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 8px 16px;
  background: var(--paper-100);
  border-bottom: 1px solid rgba(35, 28, 22, 0.55);
  box-shadow: 0 8px 20px -18px rgba(35, 28, 22, 0.7);
}

.editor-head::after {
  position: absolute;
  right: 0;
  bottom: -2px;
  left: 0;
  height: 4px;
  background-image: var(--grain);
  background-size: 140px 140px;
  content: "";
  mix-blend-mode: multiply;
  opacity: 0.06;
  pointer-events: none;
}

.slate-left {
  display: flex;
  min-width: 0;
  flex: 1 1 auto;
  align-items: center;
  gap: 12px;
}

.slate-title {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 1px;
}

.slate-kicker {
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 8px;
  letter-spacing: 0.16em;
  white-space: nowrap;
}

.slate-title-row {
  display: flex;
  min-width: 0;
  align-items: center;
  gap: 8px;
}

.slate-title h1 {
  overflow: hidden;
  margin: 0;
  color: var(--ink-900);
  font-family: var(--font-display);
  font-size: 20px;
  font-weight: 700;
  line-height: 1.18;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.revision,
.save-state {
  flex: 0 0 auto;
  padding: 1px 6px;
  color: var(--ink-500);
  background: rgba(252, 248, 238, 0.7);
  border: 1px solid var(--ed-line-strong);
  border-radius: 2px;
  font-family: var(--font-mono);
  font-size: 9px;
  line-height: 1.6;
  white-space: nowrap;
}

.save-state--saved {
  color: var(--success);
  border-color: rgba(62, 106, 78, 0.35);
}

.save-state--saving {
  color: var(--warning);
  border-color: rgba(165, 102, 20, 0.4);
}

.save-state--conflict,
.save-state--error {
  color: var(--thread-700);
  background: var(--thread-100);
  border-color: rgba(182, 58, 46, 0.45);
}

.slate-actions {
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 8px;
}

.slate-btn {
  display: inline-flex;
  height: 34px;
  align-items: center;
  justify-content: center;
  gap: 6px;
  padding: 0 12px;
  color: var(--ink-900);
  background: var(--paper-50);
  border: 1px solid var(--ink-900);
  border-radius: 3px;
  box-shadow: 2px 2px 0 rgba(35, 28, 22, 0.78);
  font-size: 12px;
  font-weight: 700;
  white-space: nowrap;
  transition:
    transform var(--dur-fast) var(--ease-paper),
    box-shadow var(--dur-fast) var(--ease-paper),
    background-color var(--dur-fast);
}

.slate-btn:hover:not(:disabled) {
  box-shadow: 3px 3px 0 rgba(35, 28, 22, 0.82);
  transform: translate(-1px, -1px);
}

.slate-btn:active:not(:disabled) {
  box-shadow: 1px 1px 0 rgba(35, 28, 22, 0.82);
  transform: translate(1px, 1px);
}

.slate-btn:disabled {
  cursor: not-allowed;
  opacity: 0.45;
}

.slate-btn--icon {
  width: 34px;
  padding: 0;
}

.slate-btn--paper {
  background: var(--paper-50);
}

.slate-btn--ghost {
  color: var(--ink-700);
  background: transparent;
  border-color: var(--ink-300);
  box-shadow: none;
}

.slate-btn--ghost:hover:not(:disabled) {
  background: var(--paper-50);
  border-color: var(--ink-900);
  box-shadow: none;
  transform: none;
}

.slate-btn--export {
  color: var(--paper-50);
  background: var(--thread-600);
  border-color: var(--thread-700);
  box-shadow: 2px 2px 0 var(--ink-900);
}

.slate-btn--export:hover:not(:disabled) {
  color: var(--paper-50);
  background: var(--thread-700);
  box-shadow: 3px 3px 0 var(--ink-900);
}

.head-upload :deep(.el-upload) {
  display: inline-flex;
}

/* ---------- 竖屏剪辑工作台：手机 App 形状顶栏 ---------- */
.editor-head--portrait {
  min-height: 52px;
  gap: 6px;
  padding: calc(4px + env(safe-area-inset-top)) 8px 4px;
}

.editor-head--portrait .slate-left {
  gap: 8px;
}

.editor-head--portrait .slate-kicker,
.editor-head--portrait .slate-title .revision {
  display: none;
}

.editor-head--portrait .slate-title h1 {
  max-width: 100%;
  font-size: 15px;
}

.editor-head--portrait .save-state {
  max-width: 62px;
  overflow: hidden;
  font-size: 9px;
  text-overflow: ellipsis;
}

.editor-head--portrait .slate-actions {
  gap: 6px;
}

.editor-head--portrait .slate-btn {
  width: 44px;
  height: 44px;
  padding: 0;
}

.editor-head--portrait .slate-btn--export {
  width: auto;
  padding: 0 12px;
}

.editor-head--portrait .slate-btn--export .slate-btn__label {
  display: inline;
  font-size: 12px;
}

.editor-head--portrait .slate-btn--ghost {
  color: var(--ink-900);
  border-color: var(--ink-900);
  box-shadow: 2px 2px 0 rgba(35, 28, 22, 0.78);
}

@media (max-width: 1023px) {
  .editor-head {
    min-height: 46px;
    gap: 6px;
    padding: 5px 8px;
  }

  .slate-left {
    gap: 7px;
  }

  .slate-kicker,
  .slate-title .revision {
    display: none;
  }

  .slate-title h1 {
    max-width: 32vw;
    font-size: 15px;
  }

  .save-state {
    max-width: 74px;
    overflow: hidden;
    text-overflow: ellipsis;
  }

  .slate-actions {
    gap: 4px;
  }

  .slate-actions .desktop-only,
  .slate-actions .head-upload,
  .slate-btn__label {
    display: none;
  }

  .slate-btn {
    width: 32px;
    height: 32px;
    padding: 0;
    box-shadow: 1px 1px 0 rgba(35, 28, 22, 0.7);
  }
}

@media (max-width: 1023px) {
  /* 竖屏顶栏在 ≤1023 媒体查询之后仍要保住 44px 命中区和导出文字。 */
  .editor-head--portrait {
    padding-top: calc(4px + env(safe-area-inset-top));
  }

  .editor-head--portrait .slate-title h1 {
    max-width: 100%;
  }

  .editor-head--portrait .slate-btn {
    width: 44px;
    height: 44px;
  }

  .editor-head--portrait .slate-btn--export {
    width: auto;
    padding: 0 12px;
  }

  .editor-head--portrait .slate-btn--export .slate-btn__label {
    display: inline;
  }
}
</style>
