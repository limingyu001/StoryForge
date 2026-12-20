<script setup lang="ts">
import { computed, ref } from 'vue'
import { ElMessage, type UploadFile, type UploadInstance } from 'element-plus'
import { Close, UploadFilled } from '@element-plus/icons-vue'

import { extractErrorMessage } from '@/api/client'
import { useProjectStore } from '@/stores/projects'
import type {
  Project,
  ProjectAgentMode,
  ProjectOrientation,
} from '@/types/project'
import { ORIENTATION_LABELS } from '@/types/project'
import { formatBytes, formatFileExtension } from '@/utils/format'
import { validateVideoFile, MEDIA_ACCEPT } from '@/utils/upload'

const visible = defineModel<boolean>({ required: true })

const emit = defineEmits<{
  created: [project: Project]
}>()

const store = useProjectStore()
const name = ref('')
const orientation = ref<ProjectOrientation | ''>('')
const lockAgentMode = ref(false)
const agentMode = ref<ProjectAgentMode | ''>('')
const selectedFiles = ref<File[]>([])
const formError = ref('')
const uploadRef = ref<UploadInstance>()

const orientationOptions: {
  value: ProjectOrientation
  ratio: string
  hint: string
}[] = [
  { value: 'landscape', ratio: '16 / 9', hint: '适合横屏播放、电脑和电视' },
  { value: 'portrait', ratio: '9 / 16', hint: '适合手机竖屏、短视频' },
  { value: 'square', ratio: '1 / 1', hint: '适合社交平台方形画幅' },
]

const agentModeOptions: {
  value: ProjectAgentMode
  label: string
  hint: string
}[] = [
  {
    value: 'storyboard',
    label: 'Storyboard',
    hint: '导演只定段落目的、时长和倾向素材，剪辑自由选镜头、定出入点。',
  },
  {
    value: 'shot_list',
    label: 'ShotsList',
    hint: '导演逐段指定素材和精确出入点，剪辑严格照单落地，适合按脚本复刻。',
  },
]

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
  orientation.value = ''
  lockAgentMode.value = false
  agentMode.value = ''
  selectedFiles.value = []
  formError.value = ''
  uploadRef.value?.clearFiles()
}

function toggleAgentModeLock(value: boolean | string | number) {
  lockAgentMode.value = Boolean(value)
  if (!lockAgentMode.value) {
    agentMode.value = ''
  }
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
  if (!orientation.value) {
    formError.value = '先选择视频方向，画幅确定后整条时间线都会按它输出'
    return
  }
  if (lockAgentMode.value && !agentMode.value) {
    formError.value = '打开了手动模式开关，请选择 Storyboard 或 ShotsList'
    return
  }

  formError.value = ''
  try {
    const result = await store.createProject(
      projectName,
      orientation.value,
      selectedFiles.value,
      lockAgentMode.value ? agentMode.value || null : null,
    )
    if (result.uploadError) {
      ElMessage.warning(`项目建好了，但部分素材没有传上去：${result.uploadError}`)
    } else if (selectedFiles.value.length) {
      ElMessage.success(
        `项目建好了，${selectedFiles.value.length} 个素材也放进去了`,
      )
    } else {
      ElMessage.success('项目建好了，素材可以稍后再传')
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
        <p>先写个名字、选好画幅，再放一段视频。画幅会在建项目时定下来。</p>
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
            <h3>视频方向 <span class="required">必选</span></h3>
            <p>画幅在建项目时定下来，之后的时间线、预览和导出都按它工作。</p>
          </div>
        </div>

        <div class="orientation-grid" role="radiogroup" aria-label="视频方向">
          <button
            v-for="option in orientationOptions"
            :key="option.value"
            type="button"
            class="orientation-card"
            :class="{ 'orientation-card--active': orientation === option.value }"
            role="radio"
            :aria-checked="orientation === option.value"
            :disabled="isBusy"
            @click="orientation = option.value"
          >
            <span class="orientation-frame" :style="{ aspectRatio: option.ratio }" />
            <span class="orientation-copy">
              <strong>{{ ORIENTATION_LABELS[option.value] }}</strong>
              <small>{{ option.hint }}</small>
            </span>
            <span class="orientation-check" aria-hidden="true">✓</span>
          </button>
        </div>
      </section>

      <section class="form-section">
        <div class="section-label">
          <span class="step-index">3</span>
          <div>
            <h3>AI 剪辑模式 <span class="optional">可选</span></h3>
            <p>
              默认由导演每轮判断用故事板还是精确清单。打开开关后，项目会锁定
              你选的模式，之后的新剪和重剪都按它执行。
            </p>
          </div>
        </div>

        <div class="mode-switch">
          <div class="mode-switch-copy">
            <strong>手动选择模式</strong>
            <small>适合希望每次都用同一种工作方式的项目。</small>
          </div>
          <el-switch
            :model-value="lockAgentMode"
            :disabled="isBusy"
            @update:model-value="toggleAgentModeLock"
          />
        </div>

        <div
          v-if="lockAgentMode"
          class="agent-mode-grid"
          role="radiogroup"
          aria-label="AI 剪辑模式"
        >
          <button
            v-for="option in agentModeOptions"
            :key="option.value"
            type="button"
            class="agent-mode-card"
            :class="{ 'agent-mode-card--active': agentMode === option.value }"
            role="radio"
            :aria-checked="agentMode === option.value"
            :disabled="isBusy"
            @click="agentMode = option.value"
          >
            <span class="agent-mode-copy">
              <strong>{{ option.label }}</strong>
              <small>{{ option.hint }}</small>
            </span>
            <span class="orientation-check" aria-hidden="true">✓</span>
          </button>
        </div>
      </section>

      <section class="form-section">
        <div class="section-label">
          <span class="step-index">4</span>
          <div>
            <h3>素材 <span class="optional">可以一次选多个</span></h3>
            <p>拖进来或一次选择多个素材，它们会一起放进这个项目。</p>
          </div>
        </div>

        <div v-if="selectedFiles.length" class="selected-files">
          <div class="selected-files-head">
            <span>已选 {{ selectedFiles.length }} 个素材</span>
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
            {{ selectedFiles.length ? '继续添加素材，或者拖到这里' : '把素材拖到这里，或者一次选多个文件' }}
          </p>
          <p class="drop-hint">视频、音频、PNG/JPG/WebP/GIF/SVG 图片，单个最大 2 GB</p>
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
        <p class="footer-note">
          素材可以稍后再补，视频方向必须现在选；AI 模式不选就由导演每轮判断。
        </p>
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

.required {
  margin-left: 5px;
  color: var(--ember);
  font-size: 10px;
  font-weight: 500;
}

.orientation-grid {
  display: grid;
  gap: 8px;
  grid-template-columns: repeat(3, minmax(0, 1fr));
}

.orientation-card {
  position: relative;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 8px;
  padding: 13px 8px 11px;
  border: 1px solid var(--line);
  border-radius: 12px;
  cursor: pointer;
  background: #fbfcfa;
  transition:
    border-color 160ms ease,
    background 160ms ease,
    box-shadow 160ms ease;
}

.orientation-card:hover:not(:disabled) {
  border-color: #cfe3d7;
  background: #ffffff;
}

.orientation-card--active {
  border-color: var(--ember);
  background: var(--ember-soft);
  box-shadow: 0 0 0 1px var(--ember);
}

.orientation-card:disabled {
  cursor: not-allowed;
  opacity: 0.6;
}

.orientation-frame {
  width: 46px;
  border: 2px solid var(--line-strong);
  border-radius: 4px;
  background: #ffffff;
  transition: border-color 160ms ease;
}

.orientation-card--active .orientation-frame {
  border-color: var(--ember);
  background: #ffffff;
}

.orientation-copy {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 2px;
  text-align: center;
}

.orientation-copy strong {
  color: var(--text-soft);
  font-size: 11px;
  font-weight: 600;
}

.orientation-copy small {
  color: var(--faint);
  font-size: 9px;
  line-height: 1.4;
}

.orientation-check {
  position: absolute;
  top: 6px;
  right: 7px;
  display: grid;
  width: 15px;
  height: 15px;
  place-items: center;
  border-radius: 50%;
  color: #ffffff;
  font-size: 9px;
  background: var(--ember);
  opacity: 0;
  transform: scale(0.7);
  transition:
    opacity 160ms ease,
    transform 160ms ease;
}

.orientation-card--active .orientation-check {
  opacity: 1;
  transform: scale(1);
}

.mode-switch {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 12px 14px;
  border: 1px solid var(--line);
  border-radius: 12px;
  cursor: pointer;
  background: #fbfcfa;
}

.mode-switch-copy {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.mode-switch-copy strong {
  color: var(--text-soft);
  font-size: 12px;
  font-weight: 600;
}

.mode-switch-copy small {
  color: var(--faint);
  font-size: 10px;
  line-height: 1.5;
}

.agent-mode-grid {
  display: grid;
  gap: 8px;
  grid-template-columns: repeat(2, minmax(0, 1fr));
}

.agent-mode-card {
  position: relative;
  display: flex;
  align-items: flex-start;
  padding: 13px 14px;
  border: 1px solid var(--line);
  border-radius: 12px;
  cursor: pointer;
  text-align: left;
  background: #fbfcfa;
  transition:
    border-color 160ms ease,
    background 160ms ease,
    box-shadow 160ms ease;
}

.agent-mode-card:hover:not(:disabled) {
  border-color: #cfe3d7;
  background: #ffffff;
}

.agent-mode-card--active {
  border-color: var(--ember);
  background: var(--ember-soft);
  box-shadow: 0 0 0 1px var(--ember);
}

.agent-mode-card:disabled {
  cursor: not-allowed;
  opacity: 0.6;
}

.agent-mode-copy {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding-right: 14px;
}

.agent-mode-copy strong {
  color: var(--text-soft);
  font-size: 12px;
  font-weight: 600;
}

.agent-mode-copy small {
  color: var(--faint);
  font-size: 10px;
  line-height: 1.55;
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

  .orientation-grid {
    grid-template-columns: 1fr;
  }

  .agent-mode-grid {
    grid-template-columns: 1fr;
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
/* ===== Gether Bold UI 皮肤层（追加，靠后覆盖） ===== */
.create-dialog {
  --line: var(--bold-ink, #0a0a0a);
  --panel: var(--bold-panel, #fffdf4);
  --surface-soft: var(--bold-paper, #f3f0e4);
  --text: var(--bold-ink, #0a0a0a);
  --muted: var(--bold-muted, #5f5f57);
  --faint: #8a877b;
  --ember: var(--bold-ink, #0a0a0a);
  --ember-soft: var(--bold-paper, #f3f0e4);
  --font-display: var(--bold-display, "Unbounded", sans-serif);
  --font-mono: var(--bold-mono, "Courier New", monospace);
}

.create-dialog :deep(.el-dialog) {
  border: 3px solid var(--bold-ink, #0a0a0a);
  border-radius: 0;
  background: var(--bold-panel, #fffdf4);
  box-shadow:
    10px 10px 0 var(--bold-acid, #6f8cff),
    15px 15px 0 rgb(10 10 10 / 18%);
}

.create-dialog :deep(.el-dialog__header) {
  margin: 0;
  padding: 18px 20px 12px;
  border-bottom: 2px solid var(--bold-ink, #0a0a0a);
}

.create-dialog :deep(.el-dialog__body) {
  padding: 18px 20px;
}

.create-dialog :deep(.el-dialog__footer) {
  padding: 12px 20px 18px;
  border-top: 2px solid var(--bold-ink, #0a0a0a);
}

.create-dialog :deep(.el-dialog__headerbtn) {
  top: 14px;
  right: 14px;
  width: 26px;
  height: 26px;
  border: 2px solid var(--bold-ink, #0a0a0a);
  border-radius: 0;
}

.create-dialog :deep(.el-dialog__close) {
  color: var(--bold-ink, #0a0a0a);
}

/* 头部 */
.create-header h2,
.create-header h3 {
  margin: 0;
  color: var(--bold-ink, #0a0a0a);
  font-family: var(--bold-display, sans-serif);
  font-size: 22px;
  font-weight: 900;
  letter-spacing: -0.03em;
  line-height: 1.1;
}

.create-header p {
  margin: 6px 0 0;
  color: var(--bold-muted, #5f5f57);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 700;
  letter-spacing: 0.12em;
  text-transform: uppercase;
}

/* 表单分段 */
.form-section {
  padding: 12px 0;
  border-bottom: 1px solid #d8d5c8;
}

.form-section:last-child {
  border-bottom: 0;
}

.section-label {
  display: flex;
  align-items: center;
  gap: 6px;
  color: var(--bold-muted, #5f5f57);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 800;
  letter-spacing: 0.14em;
  text-transform: uppercase;
}

.step-index {
  display: grid;
  width: 18px;
  height: 18px;
  place-items: center;
  color: var(--bold-acid-ink, #080b20);
  background: var(--bold-acid, #6f8cff);
  border: 2px solid var(--bold-ink, #0a0a0a);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 800;
}

.required,
.optional {
  color: var(--bold-muted, #5f5f57);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 700;
  letter-spacing: 0.1em;
}

.required {
  color: var(--bold-red, #ff3b30);
}

.name-input :deep(.el-input__wrapper) {
  min-height: 42px;
  background: var(--bold-paper, #f3f0e4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  box-shadow: none;
}

.name-input :deep(.el-input__inner) {
  font-family: var(--bold-body, sans-serif);
  font-size: 14px;
  font-weight: 600;
}

/* 画幅选择 */
.orientation-grid {
  gap: 8px;
}

.orientation-card {
  padding: 10px;
  background: var(--bold-panel, #fffdf4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  border-radius: 0;
  cursor: pointer;
  transition:
    transform 0.16s var(--bold-ease, ease),
    box-shadow 0.16s var(--bold-ease, ease),
    background-color 0.16s var(--bold-ease, ease);
}

.orientation-card:hover {
  box-shadow: 4px 4px 0 var(--bold-ink, #0a0a0a);
  transform: translate(-2px, -2px);
}

.orientation-card--active {
  color: var(--bold-acid-ink, #080b20);
  background: var(--bold-acid, #6f8cff);
  box-shadow: inset 0 0 0 2px var(--bold-ink, #0a0a0a);
}

.orientation-frame {
  border: 2px solid var(--bold-ink, #0a0a0a);
  border-radius: 0;
}

.orientation-card--active .orientation-frame {
  border-color: var(--bold-acid-ink, #080b20);
}

.orientation-copy strong {
  color: inherit;
  font-family: var(--bold-display, sans-serif);
  font-size: 12px;
  font-weight: 900;
}

.orientation-copy span {
  color: inherit;
  opacity: 0.8;
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  letter-spacing: 0.06em;
}

.orientation-check {
  color: var(--bold-acid-ink, #080b20);
  border: 2px solid var(--bold-ink, #0a0a0a);
  border-radius: 0;
}

/* 上传区 */
.video-uploader {
  background: var(--bold-paper, #f3f0e4);
  border: 2px dashed var(--bold-ink, #0a0a0a);
  border-radius: 0;
}

.drop-icon {
  color: var(--bold-acid-ink, #080b20);
  background: var(--bold-acid, #6f8cff);
  border: 2px solid var(--bold-ink, #0a0a0a);
  border-radius: 0;
}

.drop-title {
  color: var(--bold-ink, #0a0a0a);
  font-family: var(--bold-display, sans-serif);
  font-size: 13px;
  font-weight: 900;
}

.drop-hint {
  color: var(--bold-muted, #5f5f57);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 700;
  letter-spacing: 0.08em;
}

.upload-progress :deep(.el-progress-bar__outer) {
  background: var(--bold-paper, #f3f0e4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  border-radius: 0;
}

.upload-progress :deep(.el-progress-bar__inner) {
  background: var(--bold-acid, #6f8cff) !important;
}

.progress-copy {
  color: var(--bold-muted, #5f5f57);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 700;
  letter-spacing: 0.08em;
}

/* 已选文件 */
.selected-files-head {
  color: var(--bold-muted, #5f5f57);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 800;
  letter-spacing: 0.12em;
  text-transform: uppercase;
}

.selected-file {
  padding: 6px 8px;
  background: var(--bold-panel, #fffdf4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  border-bottom-width: 0;
}

.selected-file:last-child {
  border-bottom-width: 2px;
}

.file-copy strong {
  color: var(--bold-ink, #0a0a0a);
  font-size: 12px;
  font-weight: 800;
}

.file-type {
  padding: 1px 5px;
  color: var(--bold-acid-ink, #080b20);
  background: var(--bold-acid, #6f8cff);
  border: 2px solid var(--bold-ink, #0a0a0a);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 800;
}

.remove-file {
  color: var(--bold-red, #ff3b30);
  background: transparent;
  border: 2px solid currentColor;
  border-radius: 0;
  cursor: pointer;
}

.remove-file:hover {
  color: #fff;
  background: var(--bold-red, #ff3b30);
}

.form-error {
  color: #fff;
  background: var(--bold-red, #ff3b30);
  border: 2px solid var(--bold-ink, #0a0a0a);
  font-size: 11px;
  font-weight: 700;
}

/* 底部 */
.footer-actions {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
}

.footer-note {
  margin-right: auto;
  color: var(--bold-muted, #5f5f57);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 700;
  letter-spacing: 0.08em;
}

.create-form :deep(.el-button) {
  min-height: 38px;
  padding: 0 16px;
  color: var(--bold-ink, #0a0a0a);
  background: var(--bold-panel, #fffdf4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  border-radius: 0;
  font-family: var(--bold-display, sans-serif);
  font-size: 12px;
  font-weight: 900;
  box-shadow: none;
}

.create-form :deep(.el-button:hover:not(.is-disabled)) {
  color: var(--bold-panel, #fffdf4);
  background: var(--bold-ink, #0a0a0a);
}

.create-form :deep(.el-button--primary) {
  color: var(--bold-acid-ink, #080b20);
  background: var(--bold-acid, #6f8cff);
  border-color: var(--bold-ink, #0a0a0a);
  box-shadow: 4px 4px 0 var(--bold-ink, #0a0a0a);
}

.create-form :deep(.el-button--primary:hover:not(.is-disabled)) {
  color: var(--bold-acid-text, #b3c4ff);
  background: var(--bold-ink, #0a0a0a);
}
</style>

<style scoped>
/* 分镜墙视觉收敛：纸面对话框，表单保持清晰 */
.create-dialog :deep(.el-dialog) {
  background: var(--paper-50) !important;
  border: 1px solid rgba(35, 28, 22, 0.24) !important;
  border-radius: 6px !important;
  box-shadow: var(--shadow-lift) !important;
}

.create-header h2 {
  color: var(--ink-900) !important;
  font-family: var(--font-display) !important;
  font-size: 26px !important;
  font-weight: 700 !important;
  letter-spacing: -0.01em !important;
}

.create-header p:last-child {
  color: var(--ink-500) !important;
  font-family: var(--font-body) !important;
  font-size: 12px !important;
}

.create-form {
  gap: 18px !important;
}

.form-section {
  gap: 10px !important;
  padding-top: 14px !important;
  border-top: 1px dashed var(--ed-line) !important;
}

.step-index {
  width: 22px !important;
  height: 22px !important;
  color: var(--ink-900) !important;
  background: var(--note-yellow) !important;
  border: 1px solid var(--ink-900) !important;
  border-radius: 50% !important;
  font-family: var(--font-mono) !important;
  font-size: 10px !important;
  font-weight: 700 !important;
}

.section-label h3 {
  color: var(--ink-900) !important;
  font-family: var(--font-body) !important;
  font-size: 13px !important;
  font-weight: 700 !important;
}

.section-label p {
  color: var(--ink-500) !important;
  font-size: 11px !important;
}

.orientation-card,
.agent-mode-card {
  background: var(--paper-50) !important;
  border: 1px solid var(--ed-line) !important;
  border-radius: 4px !important;
  box-shadow: none !important;
}

.orientation-card:hover:not(:disabled),
.agent-mode-card:hover:not(:disabled) {
  background: #fffdf8 !important;
  border-color: var(--ed-line-strong) !important;
}

.orientation-card--active,
.agent-mode-card--active {
  background: #fbf1d4 !important;
  border-color: var(--ink-900) !important;
  box-shadow: 0 0 0 1px var(--ink-900) !important;
}

.orientation-frame {
  border-color: var(--ink-700) !important;
  border-radius: 1px !important;
  background: var(--paper-100) !important;
}

.orientation-card--active .orientation-frame {
  background: var(--note-yellow) !important;
  border-color: var(--ink-900) !important;
}

.orientation-check {
  color: var(--paper-50) !important;
  background: var(--ink-900) !important;
  border-color: var(--ink-900) !important;
}

.mode-switch {
  background: var(--ed-surface-2) !important;
  border: 1px solid var(--ed-line) !important;
  border-radius: 4px !important;
}

.video-uploader :deep(.el-upload-dragger) {
  background: var(--paper-100) !important;
  border: 1px dashed var(--ink-300) !important;
  border-radius: 4px !important;
}

.video-uploader :deep(.el-upload-dragger:hover) {
  background: var(--paper-50) !important;
  border-color: var(--thread-600) !important;
}

.selected-file,
.selected-files {
  background: var(--paper-50) !important;
  border-color: var(--ed-line) !important;
  border-radius: 4px !important;
}

.file-type {
  color: var(--ink-900) !important;
  background: var(--note-sage) !important;
  border: 1px solid rgba(35, 28, 22, 0.2) !important;
  border-radius: 2px !important;
}

.dialog-footer :deep(.el-button--primary) {
  color: var(--paper-50) !important;
  background: var(--ink-900) !important;
  border-color: var(--ink-900) !important;
  border-radius: 3px !important;
  box-shadow: none !important;
}

.dialog-footer :deep(.el-button--primary:hover) {
  background: var(--thread-600) !important;
  border-color: var(--thread-600) !important;
}

.form-error {
  color: var(--danger) !important;
  background: var(--thread-100) !important;
  border: 1px solid rgba(166, 47, 37, 0.35) !important;
  border-radius: 3px !important;
}

@media (max-width: 767px) {
  .orientation-grid {
    grid-template-columns: 1fr !important;
  }

  .orientation-card {
    flex-direction: row !important;
    align-items: center !important;
    text-align: left !important;
  }

  .orientation-frame {
    width: 42px !important;
    height: 34px !important;
  }
}
</style>
