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
  preview_url: string
  content_url: string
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