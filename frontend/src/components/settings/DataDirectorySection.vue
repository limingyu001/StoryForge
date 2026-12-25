<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import { getDataDirState, updateDataDirState } from '@/api/system'
import type { DataDirState } from '@/api/system'

const state = ref<DataDirState | null>(null)
const draft = ref('')
const loading = ref(false)
const saving = ref(false)
const error = ref('')
const message = ref('')

const sourceLabel = computed(() => {
  if (!state.value) return ''
  if (state.value.source === 'env') return '启动环境变量指定'
  if (state.value.source === 'config') return '已记住的选择'
  return '默认目录'
})

async function load(): Promise<void> {
  loading.value = true
  error.value = ''
  try {
    const current = await getDataDirState()
    state.value = current
    draft.value = current.pending || current.current
  } catch (caught) {
    error.value = caught instanceof Error ? caught.message : String(caught)
  } finally {
    loading.value = false
  }
}

async function save(): Promise<void> {
  saving.value = true
  error.value = ''
  message.value = ''
  try {
    const updated = await updateDataDirState(draft.value)
    state.value = updated
    draft.value = updated.pending || updated.current
    message.value = updated.message
  } catch (caught) {
    error.value = caught instanceof Error ? caught.message : String(caught)
  } finally {
    saving.value = false
  }
}

onMounted(() => {
  void load()
})
</script>

<template>
  <section class="data-dir-section" aria-label="数据目录">
    <header class="data-dir-section__head">
      <h2>数据目录</h2>
      <p>项目、素材库、模型设置与数据库都保存在数据目录；程序目录只读。修改后需重启生效，不会自动迁移现有数据。</p>
    </header>

    <p v-if="loading" class="data-dir-section__hint" role="status">正在读取数据目录…</p>
    <p v-else-if="error" class="data-dir-section__error" role="alert">{{ error }}</p>

    <template v-if="state">
      <dl class="data-dir-section__facts">
        <div>
          <dt>当前数据目录</dt>
          <dd>{{ state.current }}</dd>
        </div>
        <div>
          <dt>来源</dt>
          <dd>{{ sourceLabel }}</dd>
        </div>
        <div>
          <dt>默认目录</dt>
          <dd>{{ state.default }}</dd>
        </div>
        <div>
          <dt>启动配置</dt>
          <dd>{{ state.app_config_file }}</dd>
        </div>
      </dl>
      <p v-if="state.env_override" class="data-dir-section__hint">
        当前由启动环境变量指定目录；保存的选择会在下次按配置启动时生效。
      </p>
      <form class="data-dir-section__form" @submit.prevent="save">
        <label for="data-dir-input">新的数据目录（绝对路径）</label>
        <div class="data-dir-section__row">
          <input
            id="data-dir-input"
            v-model="draft"
            type="text"
            name="data_dir"
            autocomplete="off"
            spellcheck="false"
            placeholder="例如 D:\StoryForgeData"
          />
          <button type="submit" :disabled="saving">
            {{ saving ? '保存中…' : '保存' }}
          </button>
        </div>
      </form>
      <p v-if="message" class="data-dir-section__message" role="status">{{ message }}</p>
      <p v-if="state.restart_required" class="data-dir-section__hint" role="status">
        已保存新目录，重启后生效（当前会话仍使用原目录）。
      </p>
    </template>
  </section>
</template>

<style scoped>
.data-dir-section {
  margin-top: 18px;
  padding: 18px 20px;
  background: var(--paper-50, #f7efe2);
  border: 1px solid rgba(35, 28, 22, 0.2);
  box-shadow: var(--shadow-paper, 0 2px 8px rgba(0, 0, 0, 0.08));
}

.data-dir-section__head h2 {
  margin: 0 0 6px;
  font-size: 17px;
}

.data-dir-section__head p,
.data-dir-section__hint {
  margin: 0 0 10px;
  color: var(--ink-700, #4a4037);
  font-size: 13px;
  line-height: 1.6;
}

.data-dir-section__facts {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
  gap: 10px 18px;
  margin: 0 0 12px;
}

.data-dir-section__facts dt {
  margin: 0 0 3px;
  color: var(--ink-500, #7a6c5d);
  font-size: 12px;
}

.data-dir-section__facts dd {
  margin: 0;
  font-family: var(--font-mono, monospace);
  font-size: 12px;
  word-break: break-all;
}

.data-dir-section__form label {
  display: block;
  margin-bottom: 6px;
  font-size: 13px;
  font-weight: 600;
}

.data-dir-section__row {
  display: flex;
  gap: 10px;
}

.data-dir-section__row input {
  flex: 1;
  min-width: 0;
  padding: 8px 10px;
  border: 1px solid rgba(35, 28, 22, 0.3);
  border-radius: 4px;
  font-family: var(--font-mono, monospace);
  font-size: 13px;
}

.data-dir-section__row button {
  padding: 8px 18px;
  border: 1px solid var(--ink-900, #231c16);
  border-radius: 4px;
  background: var(--ink-900, #231c16);
  color: var(--paper-50, #f7efe2);
  cursor: pointer;
}

.data-dir-section__row button:disabled {
  opacity: 0.6;
  cursor: default;
}

.data-dir-section__error {
  margin: 0 0 10px;
  color: #a12d1b;
  font-size: 13px;
}

.data-dir-section__message {
  margin: 10px 0 4px;
  color: #1f5b32;
  font-size: 13px;
}

/* 手机：按钮与输入框按触控尺寸放大 */
@media (max-width: 767px) {
  .settings-btn {
    min-height: 42px;
    padding: 0 16px;
    font-size: 13px;
  }
}
</style>
