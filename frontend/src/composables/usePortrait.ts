import { onBeforeUnmount, onMounted, readonly, ref, type Ref } from 'vue'

/**
 * 全项目统一的竖屏判定。
 * 竖屏 = 视口较窄（≤1023px）且方向为 portrait；横屏桌面/平板始终走桌面布局。
 * 断点与剪辑工作台历史使用的 `(max-width: 1023px)` 保持一致。
 */
export const PORTRAIT_MEDIA_QUERY = '(max-width: 1023px) and (orientation: portrait)'

function matchesPortrait(): boolean {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return false
  return window.matchMedia(PORTRAIT_MEDIA_QUERY).matches
}

export function usePortrait(): { isPortrait: Readonly<Ref<boolean>> } {
  const value = ref(matchesPortrait())
  let query: MediaQueryList | null = null

  function sync(): void {
    value.value = query?.matches ?? false
  }

  onMounted(() => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return
    query = window.matchMedia(PORTRAIT_MEDIA_QUERY)
    sync()
    if (typeof query.addEventListener === 'function') {
      query.addEventListener('change', sync)
    } else if (typeof (query as unknown as { addListener?: (cb: () => void) => void }).addListener === 'function') {
      ;(query as unknown as { addListener: (cb: () => void) => void }).addListener(sync)
    }
  })

  onBeforeUnmount(() => {
    if (query && typeof query.removeEventListener === 'function') {
      query.removeEventListener('change', sync)
    } else if (
      query &&
      typeof (query as unknown as { removeListener?: (cb: () => void) => void }).removeListener === 'function'
    ) {
      ;(query as unknown as { removeListener: (cb: () => void) => void }).removeListener(sync)
    }
    query = null
  })

  return { isPortrait: readonly(value) }
}
