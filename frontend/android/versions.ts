import { apiClient } from '@/api/client'

export type SnapshotSource = 'draft' | 'formal'

export interface VersionEntry {
  id: string
  name: string
  description: string | null
  revision: number
  sha256: string
  created_by: string
  created_at: string
  session_id: string | null
  expires_at: string | null
  source: SnapshotSource
  source_draft_id?: string | null
  reason?: string | null
  snapshot_path?: string
}

export interface VersionCreateResult {
  revision: number
  index_revision: number
  version: VersionEntry
}

export interface CheckpointCreateResult {
  revision: number
  index_revision: number
  checkpoint: VersionEntry
}

export interface RestoredFromRef {
  type: 'version' | 'checkpoint'
  id: string
  revision: number
}

export interface RestoreResult {
  revision: number
  restored_from: RestoredFromRef
  warnings: string[]
  target: SnapshotSource
  draft_id: string | null
  backup_checkpoint: VersionEntry
  index_revision: number
}

export interface ChangeRecord {
  revision: number
  at: string
  actor: string
  op: string
  summary: string
  scope: SnapshotSource
  doc_revision: number | null
  sequence_revision: number | null
  draft_id: string | null
  restored_from?: RestoredFromRef | null
  backup_checkpoint_id?: string | null
}

export interface ChangeFeed {
  since_revision: number
  current_revision: number
  changes: ChangeRecord[]
}

interface SnapshotDeleteResult {
  index_revision: number
  deleted: boolean
}

interface CreateVersionPayload {
  name: string
  description?: string | null
  source?: SnapshotSource
  expected_index_revision?: number
}

interface CreateCheckpointPayload {
  name?: string | null
  session_id?: string
  source?: SnapshotSource
  expected_index_revision?: number
}

function projectBase(projectId: string): string {
  return `/projects/${encodeURIComponent(projectId)}/editing`
}

export async function listVersions(projectId: string): Promise<VersionEntry[]> {
  const { data } = await apiClient.get<VersionEntry[]>(`${projectBase(projectId)}/versions`)
  return data
}

export async function createVersion(
  projectId: string,
  payload: CreateVersionPayload,
): Promise<VersionCreateResult> {
  const { data } = await apiClient.post<VersionCreateResult>(
    `${projectBase(projectId)}/versions`,
    payload,
  )
  return data
}

export async function restoreVersion(projectId: string, id: string): Promise<RestoreResult> {
  const { data } = await apiClient.post<RestoreResult>(
    `${projectBase(projectId)}/versions/${encodeURIComponent(id)}/restore`,
  )
  return data
}

export async function deleteVersion(projectId: string, id: string): Promise<SnapshotDeleteResult> {
  const { data } = await apiClient.delete<SnapshotDeleteResult>(
    `${projectBase(projectId)}/versions/${encodeURIComponent(id)}`,
  )
  return data
}

export async function listCheckpoints(projectId: string): Promise<VersionEntry[]> {
  const { data } = await apiClient.get<VersionEntry[]>(`${projectBase(projectId)}/checkpoints`)
  return data
}

export async function createCheckpoint(
  projectId: string,
  payload: CreateCheckpointPayload = {},
): Promise<CheckpointCreateResult> {
  const { data } = await apiClient.post<CheckpointCreateResult>(
    `${projectBase(projectId)}/checkpoints`,
    payload,
  )
  return data
}

export async function restoreCheckpoint(projectId: string, id: string): Promise<RestoreResult> {
  const { data } = await apiClient.post<RestoreResult>(
    `${projectBase(projectId)}/checkpoints/${encodeURIComponent(id)}/restore`,
  )
  return data
}

export async function deleteCheckpoint(projectId: string, id: string): Promise<SnapshotDeleteResult> {
  const { data } = await apiClient.delete<SnapshotDeleteResult>(
    `${projectBase(projectId)}/checkpoints/${encodeURIComponent(id)}`,
  )
  return data
}

export async function getChanges(
  projectId: string,
  sinceRevision = 0,
  limit = 100,
): Promise<ChangeFeed> {
  const { data } = await apiClient.get<ChangeFeed>(`${projectBase(projectId)}/changes`, {
    params: { since_revision: sinceRevision, limit },
  })
  return data
}
