import type { EditingAsset, EditingFont } from '@/types/editing'

export interface LibraryAssetCard {
  id: string
  type: string
  kind: string
  name: string
  description?: string | null
  tags: string[]
  format?: string | null
  mime_type?: string | null
  size?: number | null
  duration_ms?: number | null
  family?: string | null
  manifest_id?: string | null
  license?: string | null
  attribution?: string | null
  structured?: Record<string, unknown>
  recall_reason?: string | null
  imported?: boolean
  installed?: boolean
  preview_url: string
  content_url: string
}

export interface LibraryEmbeddingStatus {
  available: boolean
  configured: boolean
  degraded: boolean
  reason?: string | null
  model?: string | null
}

export interface LibraryTypeInfo {
  type: string
  display_name: string
  supported_kinds: string[]
  allowed_formats: string[]
  preview_type?: string | null
  manifest_kind?: string | null
  manifest_schema_id?: string | null
  asset_count: number
}

export interface LibraryTypesResult {
  items: LibraryTypeInfo[]
  cached_at: string
  stale: boolean
  total_assets?: number
  embedding?: LibraryEmbeddingStatus | null
}

export interface LibrarySearchResult {
  items: LibraryAssetCard[]
  total: number
  page: number
  page_size: number
  cached_at: string
  stale: boolean
}

export interface LibraryRefreshResult {
  asset_count: number
  cached_at: string
  stale: boolean
  embedding?: LibraryEmbeddingStatus | null
}

export interface LibraryHybridSearchParams {
  intent: string
  type?: string
  genre?: string
  mood?: string
  bpm?: number
  bpm_min?: number
  bpm_max?: number
  duration_min_ms?: number
  duration_max_ms?: number
  category?: string
  family?: string
  style?: string
  tags?: string[]
  cursor?: string
  project_id?: string
}

export interface LibraryHybridSearchResult {
  items: LibraryAssetCard[]
  has_more: boolean
  next_cursor?: string | null
  candidate_count: number
  degraded: boolean
  degraded_reason?: string | null
  filters_applied: Record<string, unknown>
  cached_at: string
  stale: boolean
}

export interface LibraryBrowseParams {
  type?: string
  cursor?: string
  limit?: number
  project_id?: string
}

export interface LibraryBrowseResult {
  items: LibraryAssetCard[]
  total: number
  has_more: boolean
  next_cursor?: string | null
  cached_at: string
  stale: boolean
}

export interface ImportLibraryAssetResult {
  kind: 'asset' | 'font' | 'effect'
  library_asset_id: string
  already_imported: boolean
  replaced?: boolean
  asset?: EditingAsset | null
  font?: EditingFont | null
  effect?: Record<string, unknown> | null
  warnings?: string[]
  affected_item_ids?: string[]
}

export interface LibraryInstallRecord {
  library_asset_id: string
  version?: string | null
  sha256?: string | null
  installed_at?: string | null
  files?: string[]
}

export interface LibraryInstalls {
  filters: Record<string, LibraryInstallRecord>
  transitions: Record<string, LibraryInstallRecord>
}