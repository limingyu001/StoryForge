<script setup lang="ts">
import { ref } from 'vue'

import DirectorChatPanel from '@/components/editor/DirectorChatPanel.vue'
import DirectorPlanPanel from '@/components/editor/DirectorPlanPanel.vue'
import type { EditingAsset } from '@/types/editing'

defineProps<{
  projectId: string
  assetsById: Record<string, EditingAsset>
}>()

const tab = ref<'plan' | 'chat'>('plan')
</script>

<template>
  <section class="director-workspace">
    <div class="director-subtabs">
      <button
        type="button"
        :class="{ active: tab === 'plan' }"
        @click="tab = 'plan'"
      >
        方案
      </button>
      <button
        type="button"
        :class="{ active: tab === 'chat' }"
        @click="tab = 'chat'"
      >
        对话
      </button>
    </div>

    <DirectorPlanPanel
      v-if="tab === 'plan'"
      class="director-workspace-body"
      :project-id="projectId"
      :assets-by-id="assetsById"
      @open-chat="tab = 'chat'"
    />
    <DirectorChatPanel v-else class="director-workspace-body" />
  </section>
</template>

<style scoped>
.director-workspace {
  display: flex;
  height: min(720px, calc(100vh - 200px));
  min-height: 420px;
  flex: 1;
  flex-direction: column;
}

.director-subtabs {
  display: flex;
  flex: 0 0 auto;
  gap: 4px;
  padding: 6px 8px 0;
}

.director-subtabs button {
  padding: 4px 10px;
  border: 0;
  border-radius: 7px 7px 0 0;
  color: var(--faint);
  font-family: inherit;
  font-size: 10px;
  cursor: pointer;
  background: transparent;
}

.director-subtabs button.active {
  color: var(--text);
  background: #ffffff;
  box-shadow: 0 1px 3px rgba(38, 50, 45, 0.08);
}

.director-workspace-body {
  min-height: 0;
  flex: 1;
}
</style>