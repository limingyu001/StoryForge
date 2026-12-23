<script setup lang="ts">
import { computed, onMounted } from 'vue'
import { storeToRefs } from 'pinia'

import { useModelSettingsStore } from '@/stores/modelSettings'
import { shouldShowModelKeyNotice } from '@/utils/modelErrors'

const store = useModelSettingsStore()
const { purposes, loading, loadError } = storeToRefs(store)

const visible = computed(
  () => !loading.value && !loadError.value && shouldShowModelKeyNotice(purposes.value),
)

onMounted(() => {
  if (!purposes.value.length && !loading.value) {
    void store.loadSettings()
  }
})
</script>

<template>
  <div v-if="visible" class="model-key-notice" role="status">
    <span class="model-key-notice__text">
      尚未配置模型 API Key，AI 功能不可用；本地剪辑与导出可正常使用。
    </span>
    <router-link class="model-key-notice__link" to="/settings">去设置</router-link>
  </div>
</template>

<style scoped>
.model-key-notice {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: center;
  gap: 8px 14px;
  margin: 0 0 10px;
  padding: 9px 14px;
  color: var(--ink-900, #231c16);
  background: #fff4d6;
  border: 1px solid rgba(154, 103, 32, 0.45);
  border-radius: 6px;
  font-size: 13px;
  line-height: 1.5;
}

.model-key-notice__link {
  color: #8a4b12;
  font-weight: 600;
  text-decoration: underline;
}
</style>
