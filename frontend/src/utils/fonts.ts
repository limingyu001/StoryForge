import {
  getLibraryAssetContentUrl,
  getProjectFontUrl,
} from '@/api/assetLibrary'
import type { LibraryAssetCard } from '@/types/assetLibrary'
import type { EditingFont } from '@/types/editing'

const loadedFonts = new Set<string>()

function cssFormat(format: string | null | undefined): string {
  switch ((format ?? '').replace(/^\./, '').toLowerCase()) {
    case 'ttf':
      return 'truetype'
    case 'otf':
      return 'opentype'
    case 'woff':
      return 'woff'
    case 'woff2':
      return 'woff2'
    default:
      return 'truetype'
  }
}

function injectFontFace(
  key: string,
  family: string,
  url: string,
  format: string,
): void {
  if (loadedFonts.has(key) || typeof document === 'undefined') return
  const style = document.createElement('style')
  style.dataset.sfFont = key
  style.textContent = `
    @font-face {
      font-family: "${family}";
      src: url("${url}") format("${format}");
      font-display: swap;
    }
  `
  document.head.appendChild(style)
  loadedFonts.add(key)
  void document.fonts?.load(`16px "${family}"`)
}

export function ensureProjectFont(
  font: EditingFont,
  projectId: string,
): string {
  const family = `sf-font-${font.id}`
  const url = projectId
    ? getProjectFontUrl(projectId, font.id)
    : font.content_url
  injectFontFace(font.id, family, url, cssFormat(font.format))
  return family
}

export function cssFontFamily(
  font: EditingFont | null | undefined,
  fallback: string,
  projectId: string,
): string {
  if (!font) return fallback
  const family = ensureProjectFont(font, projectId)
  return `"${family}", ${fallback}, sans-serif`
}

export function libraryFontFamily(item: LibraryAssetCard): string {
  const family = `sf-lib-${item.id}`
  injectFontFace(
    `library-${item.id}`,
    family,
    getLibraryAssetContentUrl(item.id),
    cssFormat(item.format),
  )
  return `"${family}", sans-serif`
}