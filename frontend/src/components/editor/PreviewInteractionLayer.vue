<script setup lang="ts">
import { computed } from 'vue'

export interface InteractionBox {
  centerX: number
  centerY: number
  width: number
  height: number
  rotation: number
}

export interface InteractionGuide {
  axis: 'x' | 'y'
  local: number
  key: string
}

const props = defineProps<{
  offsetX: number
  offsetY: number
  width: number
  height: number
  box: InteractionBox | null
  editable: boolean
  committing?: boolean
  hint?: string
  guides: InteractionGuide[]
}>()

const emit = defineEmits<{
  (
    event: 'handle-pointerdown',
    payload: { mode: 'scale' | 'rotate'; event: PointerEvent },
  ): void
}>()

const corners = [
  { key: 'nw', left: '0%', top: '0%', cursor: 'nwse-resize', label: '左上角缩放' },
  { key: 'ne', left: '100%', top: '0%', cursor: 'nesw-resize', label: '右上角缩放' },
  { key: 'se', left: '100%', top: '100%', cursor: 'nwse-resize', label: '右下角缩放' },
  { key: 'sw', left: '0%', top: '100%', cursor: 'nesw-resize', label: '左下角缩放' },
] as const

const layerStyle = computed(() => ({
  left: `${props.offsetX}px`,
  top: `${props.offsetY}px`,
  width: `${props.width}px`,
  height: `${props.height}px`,
}))

const boxStyle = computed(() => {
  if (!props.box) return {}
  return {
    left: `${props.box.centerX}px`,
    top: `${props.box.centerY}px`,
    width: `${Math.max(1, props.box.width)}px`,
    height: `${Math.max(1, props.box.height)}px`,
    transform: `translate(-50%, -50%) rotate(${props.box.rotation}deg)`,
  }
})

const showHandles = computed(
  () => Boolean(props.box) && props.editable && !props.committing,
)

function startHandle(mode: 'scale' | 'rotate', event: PointerEvent): void {
  if (!showHandles.value) return
  event.preventDefault()
  event.stopPropagation()
  emit('handle-pointerdown', { mode, event })
}
</script>

<template>
  <div
    class="preview-interaction-layer"
    :class="{ 'is-busy': committing }"
    :style="layerStyle"
    aria-live="polite"
  >
    <template v-for="guide in guides" :key="guide.key">
      <div
        v-if="guide.axis === 'x'"
        class="snap-guide snap-guide--x"
        :style="{ left: `${guide.local}px` }"
      />
      <div
        v-else
        class="snap-guide snap-guide--y"
        :style="{ top: `${guide.local}px` }"
      />
    </template>

    <div
      v-if="box"
      class="selection-frame"
      :class="{
        'selection-frame--readonly': !editable,
        'selection-frame--busy': committing,
      }"
      :style="boxStyle"
    >
      <template v-if="showHandles">
        <button
          v-for="corner in corners"
          :key="corner.key"
          type="button"
          class="scale-handle"
          :class="`scale-handle--${corner.key}`"
          :style="{ left: corner.left, top: corner.top, cursor: corner.cursor }"
          :aria-label="corner.label"
          :title="corner.label"
          @pointerdown="startHandle('scale', $event)"
        >
          <span class="handle-dot" aria-hidden="true" />
        </button>

        <span class="rotation-stem" aria-hidden="true" />
        <button
          type="button"
          class="rotate-handle"
          aria-label="旋转"
          title="旋转（按住 Shift 吸附 15°）"
          @pointerdown="startHandle('rotate', $event)"
        >
          <span class="rotate-glyph" aria-hidden="true">↻</span>
        </button>
      </template>
    </div>

    <div v-if="hint" class="interaction-hint" :title="hint">
      {{ hint }}
    </div>
  </div>
</template>

<style scoped>
.preview-interaction-layer {
  position: absolute;
  z-index: 2000;
  overflow: visible;
  pointer-events: none;
  user-select: none;
  -webkit-user-select: none;
}

.selection-frame {
  position: absolute;
  box-sizing: border-box;
  border: 1.5px solid var(--bold-acid, #6f8cff);
  box-shadow:
    0 0 0 1px rgba(255, 255, 255, 0.85),
    0 0 0 2px rgba(10, 10, 10, 0.45);
  pointer-events: none;
  transform-origin: center center;
  will-change: transform, left, top, width, height;
}

.selection-frame--readonly {
  border-style: dashed;
  border-color: rgba(255, 207, 107, 0.95);
  box-shadow: 0 0 0 1px rgba(10, 10, 10, 0.45);
}

.selection-frame--busy {
  opacity: 0.85;
}

.scale-handle,
.rotate-handle {
  position: absolute;
  display: grid;
  width: 24px;
  height: 24px;
  padding: 0;
  place-items: center;
  border: 0;
  background: transparent;
  pointer-events: auto;
  touch-action: none;
}

.scale-handle {
  transform: translate(-50%, -50%);
}

.handle-dot {
  display: block;
  width: 10px;
  height: 10px;
  box-sizing: border-box;
  border: 2px solid var(--bold-ink, #0a0a0a);
  border-radius: 2px;
  background: var(--bold-acid, #6f8cff);
  box-shadow: 0 0 0 2px #fffdf4;
}

.scale-handle:hover .handle-dot,
.scale-handle:focus-visible .handle-dot {
  background: #fffdf4;
  transform: scale(1.15);
}

.scale-handle:focus-visible,
.rotate-handle:focus-visible {
  outline: 2px solid var(--bold-acid, #6f8cff);
  outline-offset: 2px;
}

.rotation-stem {
  position: absolute;
  top: -26px;
  left: 50%;
  width: 1.5px;
  height: 26px;
  background: var(--bold-acid, #6f8cff);
  box-shadow: 0 0 0 0.5px rgba(255, 255, 255, 0.8);
  transform: translateX(-50%);
  pointer-events: none;
}

.rotate-handle {
  top: -26px;
  left: 50%;
  width: 28px;
  height: 28px;
  border: 2px solid var(--bold-ink, #0a0a0a);
  border-radius: 50%;
  color: var(--bold-ink, #0a0a0a);
  background: #fffdf4;
  box-shadow: 0 0 0 2px rgba(255, 255, 255, 0.85);
  cursor: grab;
  transform: translate(-50%, -50%);
}

.rotate-handle:active {
  cursor: grabbing;
}

.rotate-glyph {
  font-size: 16px;
  font-weight: 800;
  line-height: 1;
}

.snap-guide {
  position: absolute;
  pointer-events: none;
  background: #ff5a5f;
  box-shadow: 0 0 0 0.5px rgba(255, 255, 255, 0.85);
}

.snap-guide--x {
  top: 0;
  bottom: 0;
  width: 1px;
  transform: translateX(-0.5px);
}

.snap-guide--y {
  right: 0;
  left: 0;
  height: 1px;
  transform: translateY(-0.5px);
}

.interaction-hint {
  position: absolute;
  top: 6px;
  left: 6px;
  max-width: calc(100% - 12px);
  padding: 3px 8px;
  overflow: hidden;
  color: #fffdf4;
  background: rgba(10, 10, 10, 0.82);
  border: 1px solid rgba(255, 253, 244, 0.3);
  border-radius: 3px;
  font-size: 10px;
  line-height: 1.4;
  text-overflow: ellipsis;
  white-space: nowrap;
}

@media (pointer: coarse) {
  .scale-handle,
  .rotate-handle {
    width: 44px;
    height: 44px;
  }

  .handle-dot {
    width: 14px;
    height: 14px;
  }

  .rotate-handle {
    width: 38px;
    height: 38px;
    top: -32px;
  }

  .rotation-stem {
    top: -32px;
    height: 32px;
  }
}
</style>
