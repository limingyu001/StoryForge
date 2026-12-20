<script setup lang="ts">
import { computed } from 'vue'

import { assetUrl, stickerAssetKey } from '@/utils/storyWallAssets'
import type { StickerSpec } from '@/utils/storyWallLayouts'

const props = defineProps<{
  spec: StickerSpec
}>()

const url = computed(() => assetUrl(stickerAssetKey(props.spec.kind, props.spec.variant)))

const style = computed(() => ({
  left: `${props.spec.x * 100}%`,
  width: `${props.spec.size}px`,
  '--sticker-rot': `${props.spec.rotate}deg`,
}))
</script>

<template>
  <img
    v-if="url"
    class="note-sticker"
    :src="url"
    :style="style"
    alt=""
    aria-hidden="true"
    draggable="false"
  />
</template>

<style scoped>
.note-sticker {
  position: absolute;
  z-index: 3;
  top: 0;
  height: auto;
  pointer-events: none;
  user-select: none;
  transform: translate(-50%, -50%) rotate(var(--sticker-rot, 0deg));
  transform-origin: 50% 50%;
}
</style>
