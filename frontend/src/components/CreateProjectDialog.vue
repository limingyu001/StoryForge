<script setup lang="ts">
import { computed, ref } from 'vue'
import { ElMessage, type UploadFile, type UploadInstance } from 'element-plus'
import { Close, UploadFilled } from '@element-plus/icons-vue'

import { extractErrorMessage } from '@/api/client'
import { useProjectStore } from '@/stores/projects'
import type { Project } from '@/types/project'
import { formatBytes, formatFileExtension } from '@/utils/format'
import { validateVideoFile, MEDIA_ACCEPT } from '@/utils/upload'

const visible = defineModel<boolean>({ required: true })

const emit = defineEmits<{
  created: [project: Project]
}>()

const store = useProjectStore()
const name = ref('')
const selectedFiles = ref<File[]>([])
const formError = ref('')
const uploadRef = ref<UploadInstance>()

const progress = computed(() => store.uploadProgress)
const isBusy = computed(() => store.creating || store.uploading)
const totalSelectedSize = computed(() =>
  selectedFiles.value.reduce((total, file) => total + file.size, 0),
)

function fileKey(file: File): string {
  return `${file.name}:${file.size}:${file.lastModified}`
}

function handleFileChange(uploadFile: UploadFile) {
  const raw = uploadFile.raw
  if (!raw) return

  const error = validateVideoFile(raw)
  if (error) {
    ElMessage.error(`${raw.name}：${error}`)
    return
  }

  const key = fileKey(raw)
  if (!selectedFiles.value.some((file) => fileKey(file) === key)) {
    selectedFiles.value = [...selectedFiles.value, raw]
  }
  formError.value = ''
}

function removeFile(index: number) {
  selectedFiles.value = selectedFiles.value.filter((_, itemIndex) => itemIndex !== index)
}

function resetForm() {
  if (isBusy.value) return
  name.value = ''
  selectedFiles.value = []
  formError.value = ''
  uploadRef.value?.clearFiles()
}

async function submit() {
  if (isBusy.value) return

  const projectName = name.value.trim()
  if (!projectName) {
    formError.value = '先给项目起个名字吧'
    return
  }
  if (projectName.length > 120) {
    formError.value = '项目名称不能超过 120 个字'
    return
  }

  formError.value = ''
  try {
    const result = await store.createProject(projectName, selectedFiles.value)
    if (result.uploadError) {
      ElMessage.warning(`项目建好了，但部分视频没有传上去：${result.uploadError}`)
    } else if (selectedFiles.value.length) {
      ElMessage.success(
        `项目建好了，${selectedFiles.value.length} 个视频也放进去了`,
      )
    } else {
      ElMessage.success('项目建好了，视频可以稍后再传')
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
    width="600px"
    align-center
    :show-close="!isBusy"
    :close-on-click-modal="!isBusy"
    :close-on-press-escape="!isBusy"
    @closed="resetForm"
  >
    <template #header>
      <div class="create-header">
        <p class="eyebrow">新项目</p>
        <h2>给这个故事一个名字</h2>
        <p>先写个名字，再放一段视频。之后想改也来得及。</p>
      </div>
    </template>

    <form class="create-form" @submit.prevent="submit">
      <section class="form-section">
        <div class="section-label">
          <span class="step-index">1</span>
          <div>
            <h3>项目名称</h3>
            <p>简单好记就行，比如“周末散步”或“城市夜行”。</p>
          </div>
        </div>
        <el-input
          v-model="name"
          class="name-input"
          size="large"
          maxlength="120"
          show-word-limit
          placeholder="给项目起个名字"
          :disabled="isBusy"
          autofocus
          @keyup.enter="submit"
        />
      </section>

      <section class="form-section">
        <div class="section-label">
          <span class="step-index">2</span>
          <div>
            <h3>视频素材 <span class="optional">可以一次选多个</span></h3>
            <p>拖进来或一次选择多个视频，它们会一起放进这个项目。</p>
          </div>
        </div>

        <div v-if="selectedFiles.length" class="selected-files">
          <div class="selected-files-head">
            <span>已选 {{ selectedFiles.length }} 个视频</span>
            <span>{{ formatBytes(totalSelectedSize) }}</span>
          </div>
          <div
            v-for="(file, index) in selectedFiles"
            :key="fileKey(file)"
            class="selected-file"
          >
            <span class="file-type">{{ formatFileExtension(file.name) }}</span>
            <div class="file-copy">
              <strong :title="file.name">{{ file.name }}</strong>
              <span>{{ formatBytes(file.size) }}，准备放进项目</span>
            </div>
            <button
              type="button"
              class="remove-file"
              :disabled="isBusy"
              aria-label="移除所选文件"
              @click="removeFile(index)"
            >
              <el-icon><Close /></el-icon>
            </button>
          </div>
        </div>

        <el-upload
          ref="uploadRef"
          class="video-uploader"
          drag
          multiple
          :auto-upload="false"
          :show-file-list="false"
          :accept="MEDIA_ACCEPT"
          :disabled="isBusy"
          :on-change="handleFileChange"
        >
          <div class="drop-icon">
            <el-icon :size="22"><UploadFilled /></el-icon>
          </div>
          <p class="drop-title">
            {{ selectedFiles.length ? '继续添加视频，或者拖到这里' : '把视频拖到这里，或者一次选多个文件' }}
          </p>
          <p class="drop-hint">MP4、MOV、AVI、MKV、WEBM、M4V，单个最大 2 GB</p>
        </el-upload>

        <div v-if="store.uploading" class="upload-progress">
          <div class="progress-copy">
            <span>
              正在上传 {{ Math.min(store.uploadQueueCompleted + 1, store.uploadQueueTotal) }}/{{ store.uploadQueueTotal }}
              <template v-if="store.uploadCurrentName"> · {{ store.uploadCurrentName }}</template>
            </span>
            <span>{{ progress }}%</span>
          </div>
          <el-progress
            :percentage="progress"
            :show-text="false"
            :stroke-width="4"
            color="#4c8c74"
          />
        </div>
      </section>

      <p v-if="formError" class="form-error" role="alert">{{ formError }}</p>
    </form>

    <template #footer>
      <div class="dialog-footer">
        <p class="footer-note">视频也可以稍后再补。</p>
        <div class="footer-actions">
          <el-button text :disabled="isBusy" @click="visible = false">取消</el-button>
          <el-button type="primary" :loading="store.creating" :disabled="isBusy" @click="submit">
            {{ store.uploading ? '正在放进去…' : '创建项目' }}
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
  margin-top: 10px;
  font-family: var(--font-display);
  font-size: 28px;
  font-weight: 700;
  letter-spacing: -0.025em;
  line-height: 1.25;
}

.create-header p:last-child {
  margin-top: 7px;
  color: var(--muted);
  font-size: 13px;
  line-height: 1.65;
}

.create-form {
  display: flex;
  flex-direction: column;
  gap: 22px;
}

.form-section {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding-top: 18px;
  border-top: 1px solid var(--line);
}

.section-label {
  display: flex;
  align-items: flex-start;
  gap: 11px;
}

.step-index {
  display: grid;
  width: 22px;
  height: 22px;
  flex: 0 0 auto;
  margin-top: 1px;
  place-items: center;
  border-radius: 50%;
  color: var(--ember-bright);
  font-size: 11px;
  font-weight: 600;
  background: var(--ember-soft);
}

.section-label h3 {
  color: var(--text);
  font-size: 13px;
  font-weight: 600;
  line-height: 1.5;
}

.section-label p {
  margin-top: 1px;
  color: var(--muted);
  font-size: 11px;
  line-height: 1.6;
}

.optional {
  margin-left: 5px;
  color: var(--faint);
  font-size: 10px;
  font-weight: 400;
}

.name-input :deep(.el-input__wrapper) {
  min-height: 48px;
  padding: 1px 15px;
  border-radius: 12px;
  background: #ffffff;
}

.name-input :deep(.el-input__inner) {
  font-size: 15px;
  font-weight: 500;
}

.name-input :deep(.el-input__count) {
  color: var(--faint);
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
  min-height: 140px;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  padding: 20px;
  border: 1px dashed var(--line-strong);
  border-radius: 14px;
  background: #fbfcfa;
  transition:
    border-color 180ms ease,
    background 180ms ease;
}

.video-uploader :deep(.el-upload-dragger:hover) {
  border-color: var(--ember);
  background: var(--ember-soft);
}

.drop-icon {
  display: grid;
  width: 42px;
  height: 42px;
  margin-bottom: 10px;
  place-items: center;
  border-radius: 13px;
  color: var(--ember);
  background: #ffffff;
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
  margin-top: 4px;
  color: var(--faint);
  font-size: 10px;
}

.selected-files {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.selected-files-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  color: var(--muted);
  font-size: 10px;
}

.selected-file {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 13px;
  border: 1px solid #d8e9e0;
  border-radius: 13px;
  background: var(--ember-soft);
}

.file-type {
  display: grid;
  width: 44px;
  height: 40px;
  flex: 0 0 auto;
  place-items: center;
  border-radius: 10px;
  color: var(--ember-bright);
  font-size: 10px;
  font-weight: 600;
  background: #ffffff;
}

.file-copy {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 2px;
}

.file-copy strong {
  overflow: hidden;
  color: var(--text);
  font-size: 12px;
  font-weight: 500;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.file-copy span {
  color: var(--muted);
  font-size: 10px;
}

.remove-file {
  display: grid;
  width: 27px;
  height: 27px;
  flex: 0 0 auto;
  margin-left: auto;
  padding: 0;
  place-items: center;
  border: 1px solid #d8e9e0;
  border-radius: 50%;
  color: var(--muted);
  cursor: pointer;
  background: #ffffff;
  transition:
    color 160ms ease,
    border-color 160ms ease;
}

.remove-file:hover:not(:disabled) {
  border-color: var(--ember);
  color: var(--ember);
}

.remove-file:disabled {
  cursor: not-allowed;
  opacity: 0.5;
}

.upload-progress {
  padding: 11px 13px;
  border: 1px solid var(--line);
  border-radius: 11px;
  background: #fbfcfa;
}

.progress-copy {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 7px;
  color: var(--muted);
  font-size: 10px;
}

.progress-copy span:last-child {
  color: var(--ember);
  font-weight: 600;
}

.upload-progress :deep(.el-progress-bar__outer) {
  background: var(--surface-soft);
}

.form-error {
  padding: 10px 13px;
  border: 1px solid #f0d3cf;
  border-radius: 10px;
  color: #b55f54;
  font-size: 12px;
  line-height: 1.6;
  background: #fdf4f2;
}

.dialog-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 20px;
  padding-top: 16px;
  border-top: 1px solid var(--line);
}

.footer-note {
  color: var(--faint);
  font-size: 10px;
}

.footer-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

@media (max-width: 640px) {
  .create-header h2 {
    font-size: 24px;
  }

  .dialog-footer {
    align-items: stretch;
    flex-direction: column;
    gap: 12px;
  }

  .footer-note {
    order: 2;
    text-align: center;
  }

  .footer-actions {
    justify-content: flex-end;
  }
}
</style>