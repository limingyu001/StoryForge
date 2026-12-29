import { API_BASE_URL, apiClient } from '@/api/client'

export interface LibraryAsset {
  id: string
  type: string
  kind?: string
  name: string
  description?: string | null
  tags?: string[]
  format?: string | null
  mime_type?: string | null
  size?: number | null
  filename?: string | null
  content_url?: string | null
  extra?: Record<string, any>
  [key: string]: any
}

export interface LibraryTypeInfo {
  type: string
  display_name: string
  supported_kinds?: string[]
  allowed_formats?: string[]
  preview_type?: string | null
  asset_count: number
  importable?: boolean
}

export interface LibraryIndexResponse {
  schema_version?: string
  generated_at?: string
  asset_count: number
  assets: LibraryAsset[]
  types: LibraryTypeInfo[]
  source: 'online' | 'offline'
  degraded: boolean
  message?: string | null
  cached_at?: string
  etag_cached?: boolean
  index_from_cache?: boolean
  online_configured?: boolean
  base_url?: string
}

export interface LibraryImportResult {
  kind: 'asset' | 'font'
  library_asset_id: string
  already_imported: boolean
  asset?: Record<string, any>
  font?: Record<string, any>
  warnings?: string[]
}

export interface AssetLibrarySettings {
  base_url: string
  base_url_configured: boolean
  base_url_source: string
  agent_key_set: boolean
  agent_key_masked: string
  agent_key_source: string
  host_header: string
  verify_tls: boolean
  defaults: {
    base_url: string
    host_header: string
    verify_tls: boolean
  }
  updated_at: string | null
}

export interface AssetLibrarySettingsUpdate {
  base_url?: string
  agent_key?: string
  clear_agent_key?: boolean
  host_header?: string
  verify_tls?: boolean
}

export interface AssetLibraryTestResult {
  ok: boolean
  code: string | null
  message: string
  elapsed_ms: number
}

export const IMPORTABLE_LIBRARY_TYPES = ['bgm', 'sfx', 'fonts', 'art_text', 'overlays'] as const
const IMAGE_OVERLAY_FORMATS = new Set(['png', 'jpg', 'jpeg', 'webp'])

export function isImportableLibraryAsset(asset: LibraryAsset): boolean {
  if (!(IMPORTABLE_LIBRARY_TYPES as readonly string[]).includes(asset.type)) return false
  if (asset.type === 'overlays') {
    return IMAGE_OVERLAY_FORMATS.has((asset.format || '').toLowerCase())
  }
  return true
}

export function libraryAssetFormat(asset: LibraryAsset): string {
  const declared = (asset.format || '').trim().toLowerCase().replace(/^\./, '')
  if (declared) return declared
  const name = asset.filename || asset.name || ''
  const idx = name.lastIndexOf('.')
  return idx >= 0 ? name.slice(idx + 1).toLowerCase() : ''
}

export function libraryContentUrl(assetId: string, source: 'online' | 'offline'): string {
  return `${API_BASE_URL}/asset-library/assets/${encodeURIComponent(assetId)}/content?source=${source}`
}

export async function getAssetLibraryIndex(refresh = false): Promise<LibraryIndexResponse> {
  const { data } = await apiClient.get<LibraryIndexResponse>('/asset-library/index', {
    params: refresh ? { refresh: 1 } : undefined,
    timeout: 45_000,
  })
  return data
}

export function importLibraryAsset(
  projectId: string,
  libraryAssetId: string,
  source: 'online' | 'offline',
): Promise<LibraryImportResult> {
  return apiClient
    .post<LibraryImportResult>(
      `/projects/${encodeURIComponent(projectId)}/asset-library/import`,
      { library_asset_id: libraryAssetId, source },
      { timeout: 180_000 },
    )
    .then((response) => response.data)
}

export async function uploadProjectFont(
  projectId: string,
  bytes: Blob,
  fileName: string,
  libraryAsset?: LibraryAsset,
): Promise<LibraryImportResult> {
  const form = new FormData()
  form.append('file', bytes, fileName)
  if (libraryAsset) form.append('library_asset', JSON.stringify(libraryAsset))
  const { data } = await apiClient.post<LibraryImportResult>(
    `/projects/${encodeURIComponent(projectId)}/fonts/upload`,
    form,
    { timeout: 120_000 },
  )
  return data
}

// --- local index search (client-side only; server never implements search) -----------------

export interface LocalLibrarySearchParams {
  type?: string
  query?: string
  page?: number
  pageSize?: number
}

export interface LocalLibrarySearchResult {
  items: LibraryAsset[]
  total: number
  page: number
  pageSize: number
  pageCount: number
}

function flattenValues(value: unknown, out: string[]): void {
  if (value == null) return
  if (typeof value === 'string' || typeof value === 'number' || typeof value === 'boolean') {
    out.push(String(value))
    return
  }
  if (Array.isArray(value)) {
    value.forEach((item) => flattenValues(item, out))
    return
  }
  if (typeof value === 'object') {
    Object.values(value as Record<string, unknown>).forEach((item) => flattenValues(item, out))
  }
}

export function libraryAssetSearchText(asset: LibraryAsset): string {
  const parts: string[] = [asset.id, asset.name, asset.description || '', asset.type]
  if (Array.isArray(asset.tags)) parts.push(...asset.tags)
  if (asset.format) parts.push(asset.format)
  flattenValues(asset.extra || {}, parts)
  return parts.join('\n').toLowerCase()
}

export function searchLibraryLocally(
  assets: LibraryAsset[],
  params: LocalLibrarySearchParams = {},
): LocalLibrarySearchResult {
  const pageSize = Math.max(1, Math.min(48, Math.round(Number(params.pageSize) || 12)))
  const type = (params.type || '').trim()
  const tokens = (params.query || '')
    .trim()
    .toLowerCase()
    .split(/\s+/)
    .filter((token) => token.length > 0)
  const filtered = (assets || [])
    .filter((asset) => isImportableLibraryAsset(asset))
    .filter((asset) => !type || asset.type === type)
    .filter((asset) => {
      if (!tokens.length) return true
      const haystack = libraryAssetSearchText(asset)
      return tokens.every((token) => haystack.includes(token))
    })
    .sort((a, b) => a.name.localeCompare(b.name, 'zh-CN'))
  const total = filtered.length
  const pageCount = Math.max(1, Math.ceil(total / pageSize))
  const page = Math.max(1, Math.min(pageCount, Math.round(Number(params.page) || 1)))
  const start = (page - 1) * pageSize
  return {
    items: filtered.slice(start, start + pageSize),
    total,
    page,
    pageSize,
    pageCount,
  }
}

export function isLibraryAssetImported(
  asset: LibraryAsset,
  importedAssets: Array<{ library?: Record<string, any> | null }>,
  projectFonts: Array<{ library?: Record<string, any> | null }>,
): boolean {
  if (asset.type === 'fonts') {
    return projectFonts.some((font) => font.library?.asset_id === asset.id)
  }
  return importedAssets.some((entry) => entry.library?.asset_id === asset.id)
}

export function libraryAssetSubtitle(asset: LibraryAsset): string {
  const extra = asset.extra || {}
  if (asset.type === 'fonts') return String(extra.family || asset.format || '字体')
  if (asset.type === 'bgm' || asset.type === 'sfx') {
    const duration = Number(extra.duration)
    if (Number.isFinite(duration) && duration > 0) {
      const totalSeconds = Math.round(duration)
      const minutes = Math.floor(totalSeconds / 60)
      const seconds = totalSeconds % 60
      return `${minutes}:${String(seconds).padStart(2, '0')} · ${(asset.format || '').toUpperCase()}`
    }
    return (asset.format || '').toUpperCase()
  }
  if (asset.type === 'art_text') return '艺术字模板 · SVG'
  if (asset.type === 'overlays') return `贴纸 · ${(asset.format || '').toUpperCase()}`
  return asset.format || asset.type
}

// --- WOFF2 -> TTF conversion in WebView (online font library ships WOFF2) ------------------

interface Woff2Module {
  compress(bindata: Uint8Array): Uint8Array
  decompress(bindata: Uint8Array): Uint8Array | false
  calledRun?: boolean
  onRuntimeInitialized?: () => void
}

let woff2RuntimePromise: Promise<Woff2Module> | null = null

function loadWoff2Runtime(): Promise<Woff2Module> {
  if (woff2RuntimePromise) return woff2RuntimePromise
  woff2RuntimePromise = new Promise<Woff2Module>((resolve, reject) => {
    const existing = (window as any).Module as Woff2Module | undefined
    if (existing && typeof existing.decompress === 'function' && existing.calledRun) {
      resolve(existing)
      return
    }
    const script = document.createElement('script')
    script.src = '/wawoff2/decompress_binding.js'
    script.async = true
    script.onload = () => {
      const runtime = (window as any).Module as Woff2Module | undefined
      if (!runtime) {
        reject(new Error('字体转换模块加载失败'))
        return
      }
      if (runtime.calledRun) resolve(runtime)
      else runtime.onRuntimeInitialized = () => resolve(runtime)
    }
    script.onerror = () => reject(new Error('字体转换模块加载失败'))
    document.head.appendChild(script)
  })
  woff2RuntimePromise.catch(() => {
    woff2RuntimePromise = null
  })
  return woff2RuntimePromise
}

export async function convertWoff2ToTtf(buffer: ArrayBuffer): Promise<Uint8Array> {
  const runtime = await loadWoff2Runtime()
  const output = runtime.decompress(new Uint8Array(buffer))
  if (!output) throw new Error('WOFF2 字体转换失败')
  return output
}

export async function fetchLibraryContentBytes(
  assetId: string,
  source: 'online' | 'offline',
): Promise<ArrayBuffer> {
  const response = await fetch(libraryContentUrl(assetId, source), { credentials: 'same-origin' })
  if (!response.ok) {
    let message = `下载素材失败（HTTP ${response.status}）`
    try {
      const payload = await response.json()
      const detail = payload?.detail
      if (detail && typeof detail.message === 'string') message = detail.message
      else if (typeof detail === 'string') message = detail
    } catch {
      // keep status message
    }
    throw new Error(message)
  }
  return response.arrayBuffer()
}

/**
 * Import one library asset into the project. Online WOFF2 fonts are converted in the WebView
 * (Google woff2 WebAssembly) and uploaded as TTF with the original library provenance; all other
 * types import through the local server's /asset-library/import endpoint.
 */
export async function importLibraryAssetFromIndex(
  projectId: string,
  asset: LibraryAsset,
  source: 'online' | 'offline',
): Promise<LibraryImportResult> {
  if (asset.type === 'fonts') {
    const format = libraryAssetFormat(asset)
    if (format === 'woff2' || format === 'woff') {
      if (format === 'woff') throw new Error('在线字体为 WOFF 格式，Android 暂不支持转换；请使用离线字体或 TTF/OTF')
      const raw = await fetchLibraryContentBytes(asset.id, source)
      let ttf: Uint8Array
      try {
        ttf = await convertWoff2ToTtf(raw)
      } catch (error) {
        throw new Error(error instanceof Error ? error.message : 'WOFF2 字体转换失败')
      }
      const baseName = (asset.filename || asset.name || 'font').replace(/\.woff2$/i, '').replace(/[\\/:*?"<>|]/g, '_')
      const blob = new Blob([ttf], { type: 'font/ttf' })
      return uploadProjectFont(projectId, blob, `${baseName}.ttf`, asset)
    }
  }
  return importLibraryAsset(projectId, asset.id, source)
}

// --- settings API --------------------------------------------------------------------------

export async function getAssetLibrarySettings(): Promise<AssetLibrarySettings> {
  const { data } = await apiClient.get<AssetLibrarySettings>('/mobile/settings/asset-library')
  return data
}

export async function updateAssetLibrarySettings(
  payload: AssetLibrarySettingsUpdate,
): Promise<AssetLibrarySettings> {
  const { data } = await apiClient.put<AssetLibrarySettings>('/mobile/settings/asset-library', payload)
  return data
}

export async function testAssetLibraryConnection(): Promise<AssetLibraryTestResult> {
  const { data } = await apiClient.post<AssetLibraryTestResult>(
    '/mobile/settings/asset-library/test',
    {},
    { timeout: 30_000 },
  )
  return data
}
