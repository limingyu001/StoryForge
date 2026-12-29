import type { LibraryAsset } from './library'
import { libraryContentUrl } from './library'

export interface ProjectFontLike {
  id: string
  name?: string
  family?: string
  format?: string
  relative_path?: string
}

const injectedKeys = new Set<string>()

function cssFormat(format: string | null | undefined): string {
  switch ((format || '').replace(/^\./, '').toLowerCase()) {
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

function injectFontFace(key: string, family: string, url: string, format: string): void {
  if (injectedKeys.has(key) || typeof document === 'undefined') return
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
  injectedKeys.add(key)
  void document.fonts?.load(`16px "${family}"`)
}

export function projectFontUrl(projectId: string, fontId: string): string {
  return `/api/projects/${encodeURIComponent(projectId)}/fonts/${encodeURIComponent(fontId)}/content`
}

export function ensureProjectFontFamily(font: ProjectFontLike, projectId: string): string {
  const family = `sf-project-font-${font.id}`
  if (projectId) {
    injectFontFace(`project-${font.id}`, family, projectFontUrl(projectId, font.id), cssFormat(font.format))
  }
  return family
}

export function projectFontCss(
  font: ProjectFontLike | null | undefined,
  projectId: string,
  fallback = 'Noto Sans SC',
): string {
  if (!font) return `"${fallback}", sans-serif`
  const family = ensureProjectFontFamily(font, projectId)
  return `"${family}", "${font.family || fallback}", "${fallback}", sans-serif`
}

export function libraryFontCss(asset: LibraryAsset, source: 'online' | 'offline'): string {
  const family = `sf-library-font-${asset.id}`
  injectFontFace(`library-${asset.id}`, family, libraryContentUrl(asset.id, source), cssFormat(asset.format))
  return `"${family}", sans-serif`
}
