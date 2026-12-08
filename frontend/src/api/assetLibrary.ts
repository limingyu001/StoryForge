import { API_BASE_URL, apiClient } from '@/api/client'
import type {
  ImportLibraryAssetResult,
  LibraryAssetCard,
  LibraryInstalls,
  LibraryRefreshResult,
  LibrarySearchResult,
  LibraryTypesResult,
} from '@/types/assetLibrary'

export interface LibrarySearchParams {
  type?: string
  kind?: string
  q?: string
  tag?: string
  format?: string
  category?: string
  page?: number
  page_size?: number
  refresh?: boolean
}

export async function listAssetTypes(
  refresh = false,
): Promise<LibraryTypesResult> {
  const { data } = await apiClient.get<LibraryTypesResult>(
    '/asset-library/types',
    { params: refresh ? { refresh: true } : undefined },
  )
  return data
}

export async function searchLibraryAssets(
  params: LibrarySearchParams = {},
): Promise<LibrarySearchResult> {
  const { data } = await apiClient.get<LibrarySearchResult>(
    '/asset-library/assets',
    { params },
  )
  return data
}

export async function getLibraryAsset(
  assetId: string,
): Promise<LibraryAssetCard> {
  const { data } = await apiClient.get<LibraryAssetCard>(
    `/asset-library/assets/${encodeURIComponent(assetId)}`,
  )
  return data
}

export function getLibraryAssetContentUrl(assetId: string): string {
  return `${API_BASE_URL}/asset-library/assets/${encodeURIComponent(assetId)}/content`
}

export async function refreshAssetLibrary(): Promise<LibraryRefreshResult> {
  const { data } = await apiClient.post<LibraryRefreshResult>(
    '/asset-library/refresh',
  )
  return data
}

export async function importLibraryAsset(
  projectId: string,
  libraryAssetId: string,
  options: { replace?: boolean } = {},
): Promise<ImportLibraryAssetResult> {
  const { data } = await apiClient.post<ImportLibraryAssetResult>(
    `/projects/${encodeURIComponent(projectId)}/asset-library/import`,
    {
      library_asset_id: libraryAssetId,
      replace: options.replace ?? false,
    },
    { timeout: 180_000 },
  )
  return data
}

export function getProjectFontUrl(
  projectId: string,
  fontId: string,
): string {
  return `${API_BASE_URL}/projects/${encodeURIComponent(projectId)}/fonts/${encodeURIComponent(fontId)}/content`
}

export async function getAssetLibraryInstalls(): Promise<LibraryInstalls> {
  const { data } = await apiClient.get<LibraryInstalls>(
    '/asset-library/installs',
  )
  return data
}