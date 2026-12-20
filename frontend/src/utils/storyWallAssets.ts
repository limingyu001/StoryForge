import corkTexture from '../assets/textures/corkboard-texture.jpg'
import woodTexture from '../assets/textures/wood-desk-texture.jpg'

import type { StickerKind } from './storyWallLayouts'

/**
 * 故事墙贴图的统一取址。
 *
 * 布局表里只写「哪一张图」（例如 `decor/object-01`、`img/tape-04`），
 * 这里把键解析成打包后的 URL。文件不存在时返回 null，调用方直接不渲染，
 * 页面不会因为缺一张装饰图而崩掉、也不会留下空白占位。
 */

const modules = {
  ...(import.meta.glob('../assets/decor/*.png', {
    eager: true,
    query: '?url',
    import: 'default',
  }) as Record<string, string>),
  ...(import.meta.glob('../assets/img/*.png', {
    eager: true,
    query: '?url',
    import: 'default',
  }) as Record<string, string>),
}

const URLS: Record<string, string> = {}

for (const [path, url] of Object.entries(modules)) {
  const matched = /^\.\.\/assets\/(.+)\.png$/.exec(path)
  if (matched && typeof url === 'string') URLS[matched[1]] = url
}

/** 取一张贴图的 URL；`key` 形如 `decor/object-01`，文件缺失时返回 null。 */
export function assetUrl(key: string): string | null {
  return URLS[key] ?? null
}

/** 每类贴纸在 `assets/img` 下有几张、从哪张开始编号。 */
const STICKER_SETS: Record<StickerKind, { folder: string; count: number }> = {
  tape: { folder: 'img/tape', count: 8 },
  pin: { folder: 'img/red-pin', count: 12 },
  clip: { folder: 'img/stationery', count: 6 },
}

/** 贴纸种类 + 序号（从 0 起，超出张数后循环）→ 贴图键。序号不是整数时按 0 处理。 */
export function stickerAssetKey(kind: StickerKind, variant: number): string {
  const set = STICKER_SETS[kind]
  const safe = Number.isFinite(variant) ? Math.floor(variant) : 0
  const index = ((safe % set.count) + set.count) % set.count + 1
  return `${set.folder}-${String(index).padStart(2, '0')}`
}

export const CORK_TEXTURE_URL = corkTexture
export const WOOD_TEXTURE_URL = woodTexture
