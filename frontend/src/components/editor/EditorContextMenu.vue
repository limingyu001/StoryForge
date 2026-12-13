<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'

export interface ContextMenuItem {
  id: string
  label?: string
  hint?: string
  disabled?: boolean
  danger?: boolean
  divider?: boolean
}

const props = defineProps<{
  visible: boolean
  x: number
  y: number
  items: ContextMenuItem[]
}>()

const emit = defineEmits<{
  (event: 'select', id: string): void
  (event: 'close'): void
}>()

const menuRef = ref<HTMLDivElement | null>(null)
const position = ref({ x: 0, y: 0 })

const menuStyle = computed(() => ({
  left: `${position.value.x}px`,
  top: `${position.value.y}px`,
}))

function teardown(): void {
  window.removeEventListener('pointerdown', handleOutside, true)
  window.removeEventListener('keydown', handleKeydown, true)
  window.removeEventListener('blur', close)
  window.removeEventListener('resize', close)
  window.removeEventListener('scroll', close, true)
}

function close(): void {
  if (props.visible) emit('close')
}

function handleOutside(event: PointerEvent): void {
  if (menuRef.value?.contains(event.target as Node)) return
  close()
}

function handleKeydown(event: KeyboardEvent): void {
  if (event.key !== 'Escape' && event.key !== 'Esc') return
  event.preventDefault()
  event.stopPropagation()
  close()
}

function handleSelect(item: ContextMenuItem): void {
  if (item.disabled || item.divider) return
  emit('select', item.id)
  close()
}

watch(
  () => props.visible,
  async (visible) => {
    teardown()
    if (!visible) return
    position.value = { x: props.x, y: props.y }
    await nextTick()
    if (!props.visible) return
    const element = menuRef.value
    if (element) {
      const rect = element.getBoundingClientRect()
      position.value = {
        x: Math.max(8, Math.min(props.x, window.innerWidth - rect.width - 8)),
        y: Math.max(8, Math.min(props.y, window.innerHeight - rect.height - 8)),
      }
    }
    window.addEventListener('pointerdown', handleOutside, true)
    window.addEventListener('keydown', handleKeydown, true)
    window.addEventListener('blur', close)
    window.addEventListener('resize', close)
    window.addEventListener('scroll', close, true)
  },
)

onBeforeUnmount(teardown)
</script>

<template>
  <Teleport to="body">
    <div
      v-if="visible"
      ref="menuRef"
      class="editor-context-menu"
      role="menu"
      :style="menuStyle"
      @contextmenu.prevent
    >
      <template v-for="(item, index) in items" :key="item.divider ? `divider-${index}` : item.id">
        <div v-if="item.divider" class="menu-divider" role="separator"></div>
        <button
          v-else
          type="button"
          class="menu-item"
          :class="{ 'menu-item--danger': item.danger, 'menu-item--disabled': item.disabled }"
          role="menuitem"
          :disabled="item.disabled"
          @click="handleSelect(item)"
        >
          <span class="menu-label">{{ item.label }}</span>
          <kbd v-if="item.hint">{{ item.hint }}</kbd>
        </button>
      </template>
    </div>
  </Teleport>
</template>

<style scoped>
.editor-context-menu {
  position: fixed;
  z-index: 3000;
  min-width: 190px;
  padding: 5px;
  border: 1px solid var(--line);
  border-radius: 11px;
  background: #ffffff;
  box-shadow: 0 14px 38px rgba(38, 50, 45, 0.18);
  user-select: none;
}

.menu-item {
  display: flex;
  width: 100%;
  min-height: 30px;
  align-items: center;
  justify-content: space-between;
  gap: 18px;
  padding: 6px 9px;
  border: 0;
  border-radius: 7px;
  color: var(--text-soft);
  font-size: 12px;
  text-align: left;
  cursor: pointer;
  background: transparent;
}

.menu-item:hover:not(:disabled) {
  color: var(--text);
  background: var(--surface-soft);
}

.menu-item--danger {
  color: #b55f54;
}

.menu-item--danger:hover:not(:disabled) {
  color: #a34f45;
  background: #fbeceb;
}

.menu-item--disabled,
.menu-item:disabled {
  color: var(--faint);
  cursor: not-allowed;
}

.menu-label {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

kbd {
  flex: 0 0 auto;
  padding: 1px 5px;
  border: 1px solid var(--line);
  border-radius: 5px;
  color: var(--faint);
  font-family: var(--font-mono);
  font-size: 9px;
  background: #fbfcfa;
}

.menu-divider {
  height: 1px;
  margin: 4px 6px;
  background: var(--line);
}
/* ===== Gether Bold UI 皮肤层（追加，靠后覆盖） ===== */

.editor-context-menu {
  background: var(--bold-panel, #fffdf4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  box-shadow: 6px 6px 0 var(--bold-ink, #0a0a0a);
}

.menu-item {
  color: var(--bold-ink, #0a0a0a);
  background: transparent;
  border: 0;
  font-family: var(--bold-body, sans-serif);
  font-size: 12px;
  font-weight: 600;
  text-align: left;
  cursor: pointer;
}

.menu-item:hover {
  color: var(--bold-ink, #0a0a0a);
  background: var(--bold-acid, #6f8cff);
}

.menu-item--danger {
  color: var(--bold-red, #ff3b30);
  font-weight: 800;
}

.menu-item--danger:hover {
  color: #fff;
  background: var(--bold-red, #ff3b30);
}

.menu-item--disabled {
  color: #8a877b;
  cursor: not-allowed;
}

.menu-item--disabled:hover {
  color: #8a877b;
  background: transparent;
}

.menu-divider {
  border-top: 2px solid var(--bold-ink, #0a0a0a);
}

.menu-label {
  padding: 4px 10px;
}</style>