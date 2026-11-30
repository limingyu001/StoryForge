<script setup lang="ts">
import { computed, ref } from 'vue'
import { ElMessage, type UploadFile, type UploadInstance } from 'element-plus'
import { Close, UploadFilled } from '@element-plus/icons-vue'

import { extractErrorMessage } from '@/api/client'
import { useProjectStore } from '@/stores/projects'
import type { Project } from '@/types/project'
import { formatBytes, formatFileExtension } from '@/utils/format'
import { validateVideoFile, VIDEO_ACCEPT } from '@/utils/upload'

const visible = defineModel<boolean>({ required: true })

const emit = defineEmits<{
  created: [project: Project]
}>()

const store = useProjectStore()
const name = ref('')
const selectedFile = ref<File | null>(null)
const formError = ref('')
const uploadRef = ref<UploadInstance>()

const progress = computed(() => store.uploadProgress)
const isBusy = computed(() => store.creating || store.uploading)
const fileExtension = computed(() =>
  selectedFile.value ? formatFileExtension(selectedFile.value.name) : '',
)

function handleFileChange(uploadFile: UploadFile) {
  const raw = uploadFile.raw
  if (!raw) return

  const error = validateVideoFile(raw)
  if (error) {
    ElMessage.error(error)
    uploadRef.value?.clearFiles()
    return
  }

  selectedFile.value = raw
  formError.value = ''
  uploadRef.value?.clearFiles()
}

function clearSelectedFile() {
  selectedFile.value = null
  uploadRef.value?.clearFiles()
}

function resetForm() {
  if (isBusy.value) return
  name.value = ''
  selectedFile.value = null
  formError.value = ''
  uploadRef.value?.clearFiles()
}

async function submit() {
  if (isBusy.value) return

  const projectName = name.value.trim()
  if (!projectName) {
    formError.value = '请先给项目起一个名字'
    return
  }
  if (projectName.length > 120) {
    formError.value = '项目名称不能超过 120 个字符'
    return
  }

  formError.value = ''
  try {
    const result = await store.createProject(projectName, selectedFile.value)
    if (result.uploadError) {
      ElMessage.warning(`项目已创建，但视频上传失败：${result.uploadError}`)
    } else {
      ElMessage.success(
        selectedFile.value ? '项目已创建，素材已入库' : '项目已创建，可以稍后上传素材',
      )
    }
    visible.value = false
    emit('created', result.project)
  } catch (error) {
    formError.value = extractErrorMessage(error)
  }
}
</script>

<template>
  <el-dialog
    v-model="visible"
    class="sf-dialog create-dialog"
    width="620px"
    align-center
    :show-close="!isBusy"
    :close-on-click-modal="!isBusy"
    :close-on-press-escape="!isBusy"
    @closed="resetForm"
  >
    <template #header>
      <div class="create-header">
        <span class="eyebrow">New project / 001</span>
        <h2>建立一个新的故事</h2>
        <p>先给作品一个名字，再放入原始素材。Agent 会在项目空间中接力。</p>
      </div>
    </template>

    <form class="create-form" @submit.prevent="submit">
      <section class="form-section">
        <div class="section-label">
          <span class="step-index">01</span>
          <div>
            <h3>项目名称</h3>
            <p>之后可以随时在项目详情中识别它。</p>
          </div>
        </div>
        <el-input
          v-model="name"
          class="name-input"
          size="large"
          maxlength="120"
          show-word-limit
          placeholder="例如：城市夜行的三分半"
          :disabled="isBusy"
          autofocus
          @keyup.enter="submit"
        />
      </section>

      <section class="form-section">
        <div class="section-label">
          <span class="step-index">02</span>
          <div>
            <h3>原始素材 <span class="optional">可选</span></h3>
            <p>上传后，视频会安全存入该项目的 source 目录。</p>
          </div>
        </div>

        <div v-if="selectedFile" class="selected-file">
          <span class="file-type">{{ fileExtension }}</span>
          <div class="file-copy">
            <strong :title="selectedFile.name">{{ selectedFile.name }}</strong>
            <span>{{ formatBytes(selectedFile.size) }} · 等待入库</span>
          </div>
          <button
            type="button"
            class="remove-file"
            :disabled="isBusy"
            aria-label="移除所选文件"
            @click="clearSelectedFile"
          >
            <el-icon><Close /></el-icon>
          </button>
        </div>

        <el-upload
          v-else
          ref="uploadRef"
          class="video-uploader"
          drag
          :auto-upload="false"
          :show-file-list="false"
          :accept="VIDEO_ACCEPT"
          :on-change="handleFileChange"
        >
          <div class="drop-icon">
            <el-icon :size="22"><UploadFilled /></el-icon>
          </div>
          <p class="drop-title">拖入视频，或 <span>浏览文件</span></p>
          <p class="drop-hint">MP4 · MOV · AVI · MKV · WEBM · M4V &nbsp;/&nbsp; 最大 2 GB</p>
        </el-upload>

        <div v-if="store.uploading" class="upload-progress">
          <div class="progress-copy">
            <span>正在写入 source /</span>
            <span>{{ progress }}%</span>
          </div>
          <el-progress
            :percentage="progress"
            :show-text="false"
            :stroke-width="3"
            color="#ed8b55"
          />
        </div>
      </section>

      <p v-if="formError" class="form-error" role="alert">{{ formError }}</p>
    </form>

    <template #footer>
      <div class="dialog-footer">
        <p class="footer-note">
          <span class="note-dot" aria-hidden="true"></span>
          工作台 v0.1 · Agent 尚未接入
        </p>
        <div class="footer-actions">
          <el-button text :disabled="isBusy" @click="visible = false">取消</el-button>
          <el-button type="primary" :loading="store.creating" :disabled="isBusy" @click="submit">
            {{ store.uploading ? '素材入库中…' : '创建项目' }}
          </el-button>
        </div>
      </div>
    </template>
  </el-dialog>
</template>

<style scoped>
.create-header {
  padding-right: 42px;
}

.create-header h2 {
  margin-top: 13px;
  font-family: var(--font-display);
  font-size: 30px;
  font-weight: 600;
  letter-spacing: -0.025em;
  line-height: 1.2;
}

.create-header p {
  margin-top: 9px;
  color: var(--muted);
  font-size: 13px;
  line-height: 1.65;
}

.create-form {
  display: flex;
  flex-direction: column;
  gap: 24px;
}

.form-section {
  display: flex;
  flex-direction: column;
  gap: 13px;
  padding-top: 19px;
  border-top: 1px solid var(--line);
}

.section-label {
  display: flex;
  align-items: flex-start;
  gap: 12px;
}

.step-index {
  padding-top: 2px;
  color: var(--ember);
  font-family: var(--font-mono);
  font-size: 9px;
  letter-spacing: 0.08em;
}

.section-label h3 {
  color: var(--text-soft);
  font-size: 13px;
  font-weight: 600;
  letter-spacing: 0.01em;
  line-height: 1.5;
}

.section-label p {
  margin-top: 2px;
  color: var(--faint);
  font-size: 11px;
  line-height: 1.6;
}

.optional {
  margin-left: 6px;
  color: var(--faint);
  font-family: var(--font-mono);
  font-size: 8px;
  font-weight: 400;
  letter-spacing: 0.08em;
}

.name-input :deep(.el-input__wrapper) {
  min-height: 48px;
  padding: 1px 16px;
  border-radius: 12px;
  background: rgba(255, 255, 255, 0.024);
}

.name-input :deep(.el-input__inner) {
  font-size: 15px;
  font-weight: 500;
}

.name-input :deep(.el-input__count) {
  color: var(--faint);
  font-family: var(--font-mono);
  font-size: 9px;
  background: transparent;
}

.video-uploader {
  width: 100%;
}

.video-uploader :deep(.el-upload) {
  display: block;
  width: 100%;
}

.video-uploader :deep(.el-upload-dragger) {
  display: flex;
  width: 100%;
  min-height: 146px;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  padding: 22px;
  border: 1px dashed rgba(255, 255, 255, 0.13);
  border-radius: 14px;
  background:
    radial-gradient(320px 160px at 50% 0%, rgba(237, 139, 85, 0.05), transparent 70%),
    rgba(255, 255, 255, 0.012);
  transition:
    border-color 200ms ease,
    background 200ms ease;
}

.video-uploader :deep(.el-upload-dragger:hover) {
  border-color: rgba(237, 139, 85, 0.45);
  background:
    radial-gradient(320px 160px at 50% 0%, rgba(237, 139, 85, 0.09), transparent 70%),
    rgba(255, 255, 255, 0.02);
}

.drop-icon {
  display: grid;
  width: 44px;
  height: 44px;
  margin-bottom: 12px;
  place-items: center;
  border: 1px solid var(--line);
  border-radius: 12px;
  color: var(--ember);
  background: var(--ember-soft);
}

.drop-title {
  color: var(--text-soft);
  font-size: 13px;
  font-weight: 500;
}

.drop-title span {
  color: var(--ember);
}

.drop-hint {
  margin-top: 6px;
  color: var(--faint);
  font-family: var(--font-mono);
  font-size: 8px;
  letter-spacing: 0.04em;
}

.selected-file {
  display: flex;
  align-items: center;
  gap: 13px;
  padding: 14px;
  border: 1px solid rgba(237, 139, 85, 0.18);
  border-radius: 13px;
  background:
    linear-gradient(90deg, rgba(237, 139, 85, 0.07), transparent 55%),
    rgba(255, 255, 255, 0.014);
}

.file-type {
  display: grid;
  width: 46px;
  height: 42px;
  flex: 0 0 auto;
  place-items: center;
  border: 1px solid rgba(237, 139, 85, 0.2);
  border-radius: 8px;
  color: var(--ember);
  font-family: var(--font-mono);
  font-size: 8px;
  letter-spacing: 0.04em;
  background: rgba(237, 139, 85, 0.07);
}

.file-copy {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 3px;
}

.file-copy strong {
  overflow: hidden;
  color: var(--text-soft);
  font-size: 12px;
  font-weight: 500;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.file-copy span {
  color: var(--faint);
  font-family: var(--font-mono);
  font-size: 9px;
}

.remove-file {
  display: grid;
  width: 28px;
  height: 28px;
  flex: 0 0 auto;
  margin-left: auto;
  padding: 0;
  place-items: center;
  border: 1px solid var(--line);
  border-radius: 50%;
  color: var(--muted);
  cursor: pointer;
  background: transparent;
  transition:
    color 160ms ease,
    border-color 160ms ease;
}

.remove-file:hover:not(:disabled) {
  border-color: var(--line-strong);
  color: var(--text);
}

.remove-file:disabled {
  cursor: not-allowed;
  opacity: 0.5;
}

.upload-progress {
  padding: 12px 14px;
  border: 1px solid var(--line);
  border-radius: 11px;
  background: rgba(255, 255, 255, 0.015);
}

.progress-copy {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 8px;
  color: var(--muted);
  font-family: var(--font-mono);
  font-size: 9px;
  letter-spacing: 0.04em;
}

.progress-copy span:last-child {
  color: var(--ember);
}

.upload-progress :deep(.el-progress-bar__outer) {
  background: rgba(255, 255, 255, 0.06);
}

.form-error {
  padding: 10px 13px;
  border: 1px solid rgba(222, 123, 112, 0.2);
  border-radius: 9px;
  color: #e6a199;
  font-size: 12px;
  line-height: 1.6;
  background: rgba(222, 123, 112, 0.07);
}

.dialog-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 20px;
  padding-top: 18px;
  border-top: 1px solid var(--line);
}

.footer-note {
  display: flex;
  align-items: center;
  gap: 7px;
  color: var(--faint);
  font-family: var(--font-mono);
  font-size: 8px;
  letter-spacing: 0.03em;
}

.note-dot {
  width: 4px;
  height: 4px;
  border-radius: 50%;
  background: var(--faint);
}

.footer-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

@media (max-width: 640px) {
  .create-header h2 {
    font-size: 25px;
  }

  .dialog-footer {
    align-items: stretch;
    flex-direction: column;
    gap: 14px;
  }

  .footer-note {
    order: 2;
    justify-content: center;
  }

  .footer-actions {
    justify-content: flex-end;
  }
}
</style>