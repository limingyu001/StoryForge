import axios from 'axios'

import { apiClient, extractErrorMessage } from '@/api/client'
import type {
  AddEffectPayload,
  AssetReplaceResponse,
  AddItemPayload,
  AddMarkerPayload,
  AddShotPayload,
  AddTrackPayload,
  AddTransitionPayload,
  BatchDeletePayload,
  BatchMovePayload,
  BindStoryboardPayload,
  CreateCheckpointPayload,
  CreateStoryboardPayload,
  CreateVersionPayload,
  EditingChangeFeed,
  EditingCheckpointCreateResponse,
  EditingMutationResponse,
  EditingProject,
  EditingReconcileResponse,
  EditingRestoreResponse,
  EditingStoryboardMutationResponse,
  EditingSubtitleGenerateResponse,
  EditingTextStyleMutationResponse,
  EditingTransactionResponse,
  EditingValidateResponse,
  EditingVersionCreateResponse,
  EditingVersionEntry,
  EditingWorkspaceRead,
  EditingWorkspaceState,
  EffectCatalogResponse,
  GenerateSubtitlesPayload,
  LinkGroupPayload,
  MoveToTrackPayload,
  RecordingAssetRenamePayload,
  RecordingAssetRenameResult,
  RecordingUploadResult,
  RippleMode,
  RippleScope,
  SpeechIntervalsResponse,
  SplitItemPayload,
  TransactionPayload,
  UpdateEffectPayload,
  UpdateItemPayload,
  UpdateMarkerPayload,
  UpdateShotPayload,
  UpdateStoryboardPayload,
  UpdateTextStylePayload,
  UpdateTrackPayload,
  UpdateTransitionPayload,
  TransitionCatalogResponse,
  TTSSynthesisRequest,
  TTSSynthesisResult,
} from '@/types/editing'

export interface ParsedEditingError {
  code: string | null
  message: string
  currentRevision: number | null
  expectedRevision: number | null
  issues: string[]
  changed: Array<{
    path: string
    old: unknown
    new: unknown
    actor?: string
    at?: string
  }>
}

function base(projectId: string): string {
  return `/projects/${encodeURIComponent(projectId)}/editing`
}

function seqBase(projectId: string, sequenceId: string): string {
  return `${base(projectId)}/sequences/${encodeURIComponent(sequenceId)}`
}

export async function getEditingProject(projectId: string): Promise<EditingProject> {
  const { data } = await apiClient.get<EditingProject>(base(projectId))
  return data
}

export async function undoEditing(projectId: string): Promise<EditingProject> {
  const { data } = await apiClient.post<EditingProject>(`${base(projectId)}/undo`)
  return data
}

export async function synthesizeTextToSpeech(
  projectId: string,
  payload: TTSSynthesisRequest,
): Promise<TTSSynthesisResult> {
  const { data } = await apiClient.post<TTSSynthesisResult>(
    `${base(projectId)}/tts`,
    payload,
    { timeout: 180_000 },
  )
  return data
}

function sanitizeRecordingFileName(name: string): string {
  const cleaned = name
    .trim()
    .replace(/[\\/:*?"<>|\u0000-\u001f]/g, '_')
  const fallback = cleaned.length > 0 ? cleaned : '录音'
  return fallback.slice(0, 80)
}

export interface RecordingUploadOptions {
  name?: string
  durationMs?: number
  fileName?: string
}

export async function uploadRecording(
  projectId: string,
  blob: Blob,
  options: RecordingUploadOptions = {},
): Promise<RecordingUploadResult> {
  const name = options.name?.trim() || undefined
  const fileName =
    options.fileName ?? `${sanitizeRecordingFileName(name ?? '录音')}.wav`
  const file = new File([blob], fileName, { type: 'audio/wav' })
  const form = new FormData()
  form.append('file', file, fileName)
  if (name) form.append('name', name)
  if (options.durationMs != null && Number.isFinite(options.durationMs)) {
    form.append('duration_ms', String(Math.max(0, Math.round(options.durationMs))))
  }
  const { data } = await apiClient.post<RecordingUploadResult>(
    `${base(projectId)}/recordings`,
    form,
    { timeout: 120_000 },
  )
  return data
}

export async function renameEditingAsset(
  projectId: string,
  assetId: string,
  name: string,
  expectedRevision?: number | null,
): Promise<RecordingAssetRenameResult> {
  const payload: RecordingAssetRenamePayload = { name }
  if (expectedRevision != null) payload.expected_revision = expectedRevision
  const { data } = await apiClient.patch<RecordingAssetRenameResult>(
    `${base(projectId)}/assets/${encodeURIComponent(assetId)}`,
    payload,
  )
  return data
}

// --- Timeline -------------------------------------------------------------

export async function addItem(
  projectId: string,
  sequenceId: string,
  payload: AddItemPayload,
): Promise<EditingMutationResponse> {
  const { data } = await apiClient.post<EditingMutationResponse>(
    `${seqBase(projectId, sequenceId)}/items`,
    payload,
  )
  return data
}

export const addClip = addItem

export async function replaceAssetContent(
  projectId: string,
  assetId: string,
  file: File,
  options: { clamp?: boolean; expectedRevision?: number | null } = {},
): Promise<AssetReplaceResponse> {
  const form = new FormData()
  form.append('file', file, file.name)
  const params: Record<string, string | number> = {}
  if (options.clamp) params.clamp = 'true'
  if (options.expectedRevision != null) {
    params.expected_revision = options.expectedRevision
  }
  const { data } = await apiClient.put<AssetReplaceResponse>(
    `/projects/${encodeURIComponent(projectId)}/assets/${encodeURIComponent(assetId)}/content`,
    form,
    { params, timeout: 300_000 },
  )
  return data
}

export async function executeTransaction(
  projectId: string,
  payload: TransactionPayload,
): Promise<EditingTransactionResponse> {
  const { data } = await apiClient.post<EditingTransactionResponse>(
    `${base(projectId)}/transactions`,
    payload,
  )
  return data
}

export async function updateItem(
  projectId: string,
  sequenceId: string,
  itemId: string,
  payload: UpdateItemPayload,
): Promise<EditingMutationResponse> {
  const { data } = await apiClient.patch<EditingMutationResponse>(
    `${seqBase(projectId, sequenceId)}/items/${encodeURIComponent(itemId)}`,
    payload,
  )
  return data
}

export const updateClip = updateItem

export async function splitItem(
  projectId: string,
  sequenceId: string,
  itemId: string,
  payload: SplitItemPayload,
): Promise<EditingMutationResponse> {
  const { data } = await apiClient.post<EditingMutationResponse>(
    `${seqBase(projectId, sequenceId)}/items/${encodeURIComponent(itemId)}/split`,
    payload,
  )
  return data
}

export const splitClip = splitItem

export async function deleteItem(
  projectId: string,
  sequenceId: string,
  itemId: string,
  expectedRevision: number,
  idempotencyKey?: string,
  mode: RippleMode = 'lift',
  rippleScope: RippleScope = 'linked',
): Promise<EditingMutationResponse> {
  const { data } = await apiClient.delete<EditingMutationResponse>(
    `${seqBase(projectId, sequenceId)}/items/${encodeURIComponent(itemId)}`,
    {
      params: {
        expected_revision: expectedRevision,
        idempotency_key: idempotencyKey ?? undefined,
        mode,
        ripple_scope: rippleScope,
      },
    },
  )
  return data
}

export const deleteClip = (
  projectId: string,
  sequenceId: string,
  itemId: string,
  expectedRevision: number,
  idempotencyKey?: string,
) => deleteItem(projectId, sequenceId, itemId, expectedRevision, idempotencyKey)

export async function batchMoveItems(
  projectId: string,
  sequenceId: string,
  payload: BatchMovePayload,
): Promise<EditingMutationResponse> {
  const { data } = await apiClient.post<EditingMutationResponse>(
    `${seqBase(projectId, sequenceId)}/items/batch-move`,
    payload,
  )
  return data
}

export async function batchDeleteItems(
  projectId: string,
  sequenceId: string,
  payload: BatchDeletePayload,
): Promise<EditingMutationResponse> {
  const { data } = await apiClient.post<EditingMutationResponse>(
    `${seqBase(projectId, sequenceId)}/items/batch-delete`,
    payload,
  )
  return data
}

export async function updateTrack(
  projectId: string,
  sequenceId: string,
  trackId: string,
  payload: UpdateTrackPayload,
): Promise<EditingMutationResponse> {
  const { data } = await apiClient.patch<EditingMutationResponse>(
    `${seqBase(projectId, sequenceId)}/tracks/${encodeURIComponent(trackId)}`,
    payload,
  )
  return data
}

export async function addTrack(
  projectId: string,
  sequenceId: string,
  payload: AddTrackPayload,
): Promise<EditingMutationResponse> {
  const { data } = await apiClient.post<EditingMutationResponse>(
    `${seqBase(projectId, sequenceId)}/tracks`,
    payload,
  )
  return data
}

export async function deleteTrack(
  projectId: string,
  sequenceId: string,
  trackId: string,
  expectedRevision: number,
  idempotencyKey?: string,
): Promise<EditingMutationResponse> {
  const { data } = await apiClient.delete<EditingMutationResponse>(
    `${seqBase(projectId, sequenceId)}/tracks/${encodeURIComponent(trackId)}`,
    {
      params: {
        expected_revision: expectedRevision,
        idempotency_key: idempotencyKey ?? undefined,
      },
    },
  )
  return data
}

export async function moveItemToTrack(
  projectId: string,
  sequenceId: string,
  itemId: string,
  payload: MoveToTrackPayload,
): Promise<EditingMutationResponse> {
  const { data } = await apiClient.post<EditingMutationResponse>(
    `${seqBase(projectId, sequenceId)}/items/${encodeURIComponent(itemId)}/move-to-track`,
    payload,
  )
  return data
}

export async function linkGroup(
  projectId: string,
  sequenceId: string,
  payload: LinkGroupPayload,
): Promise<EditingMutationResponse> {
  const { data } = await apiClient.post<EditingMutationResponse>(
    `${seqBase(projectId, sequenceId)}/linked-groups`,
    payload,
  )
  return data
}

export async function unlinkGroup(
  projectId: string,
  sequenceId: string,
  groupId: string,
  expectedRevision: number,
  idempotencyKey?: string,
): Promise<EditingMutationResponse> {
  const { data } = await apiClient.delete<EditingMutationResponse>(
    `${seqBase(projectId, sequenceId)}/linked-groups/${encodeURIComponent(groupId)}`,
    {
      params: {
        expected_revision: expectedRevision,
        idempotency_key: idempotencyKey ?? undefined,
      },
    },
  )
  return data
}

export async function validateSequence(
  projectId: string,
  sequenceId: string,
): Promise<EditingValidateResponse> {
  const { data } = await apiClient.get<EditingValidateResponse>(
    `${seqBase(projectId, sequenceId)}/validate`,
  )
  return data
}

export async function getSpeechIntervals(
  projectId: string,
  sequenceId: string,
): Promise<SpeechIntervalsResponse> {
  const { data } = await apiClient.get<SpeechIntervalsResponse>(
    `${seqBase(projectId, sequenceId)}/speech-intervals`,
  )
  return data
}

// --- Effects / transitions / markers --------------------------------------

export async function getEffectCatalog(projectId: string): Promise<EffectCatalogResponse> {
  const { data } = await apiClient.get<EffectCatalogResponse>(
    `${base(projectId)}/effects/catalog`,
  )
  return data
}

export async function getFilterLut(
  projectId: string,
  filterType: string,
): Promise<{ size: number; data: Uint8Array }> {
  const response = await apiClient.get<ArrayBuffer>(
    `${base(projectId)}/effects/luts/${encodeURIComponent(filterType)}`,
    { responseType: 'arraybuffer', timeout: 60_000 },
  )
  const size = Number(response.headers['x-lut-size'] ?? 0)
  return { size, data: new Uint8Array(response.data) }
}

export async function getTransitionCatalog(
  projectId: string,
): Promise<TransitionCatalogResponse> {
  const { data } = await apiClient.get<TransitionCatalogResponse>(
    `${base(projectId)}/transitions/catalog`,
  )
  return data
}

export async function addEffect(
  projectId: string,
  sequenceId: string,
  itemId: string,
  payload: AddEffectPayload,
): Promise<EditingMutationResponse> {
  const { data } = await apiClient.post<EditingMutationResponse>(
    `${seqBase(projectId, sequenceId)}/items/${encodeURIComponent(itemId)}/effects`,
    payload,
  )
  return data
}

export async function updateEffect(
  projectId: string,
  sequenceId: string,
  itemId: string,
  effectId: string,
  payload: UpdateEffectPayload,
): Promise<EditingMutationResponse> {
  const { data } = await apiClient.patch<EditingMutationResponse>(
    `${seqBase(projectId, sequenceId)}/items/${encodeURIComponent(itemId)}/effects/${encodeURIComponent(effectId)}`,
    payload,
  )
  return data
}

export async function removeEffect(
  projectId: string,
  sequenceId: string,
  itemId: string,
  effectId: string,
  expectedRevision: number,
  idempotencyKey?: string,
): Promise<EditingMutationResponse> {
  const { data } = await apiClient.delete<EditingMutationResponse>(
    `${seqBase(projectId, sequenceId)}/items/${encodeURIComponent(itemId)}/effects/${encodeURIComponent(effectId)}`,
    {
      params: {
        expected_revision: expectedRevision,
        idempotency_key: idempotencyKey ?? undefined,
      },
    },
  )
  return data
}

export async function addTransition(
  projectId: string,
  sequenceId: string,
  payload: AddTransitionPayload,
): Promise<EditingMutationResponse> {
  const { data } = await apiClient.post<EditingMutationResponse>(
    `${seqBase(projectId, sequenceId)}/transitions`,
    payload,
  )
  return data
}

export async function updateTransition(
  projectId: string,
  sequenceId: string,
  transitionId: string,
  payload: UpdateTransitionPayload,
): Promise<EditingMutationResponse> {
  const { data } = await apiClient.patch<EditingMutationResponse>(
    `${seqBase(projectId, sequenceId)}/transitions/${encodeURIComponent(transitionId)}`,
    payload,
  )
  return data
}

export async function removeTransition(
  projectId: string,
  sequenceId: string,
  transitionId: string,
  expectedRevision: number,
  idempotencyKey?: string,
): Promise<EditingMutationResponse> {
  const { data } = await apiClient.delete<EditingMutationResponse>(
    `${seqBase(projectId, sequenceId)}/transitions/${encodeURIComponent(transitionId)}`,
    {
      params: {
        expected_revision: expectedRevision,
        idempotency_key: idempotencyKey ?? undefined,
      },
    },
  )
  return data
}

export async function addMarker(
  projectId: string,
  sequenceId: string,
  payload: AddMarkerPayload,
): Promise<EditingMutationResponse> {
  const { data } = await apiClient.post<EditingMutationResponse>(
    `${seqBase(projectId, sequenceId)}/markers`,
    payload,
  )
  return data
}

export async function updateMarker(
  projectId: string,
  sequenceId: string,
  markerId: string,
  payload: UpdateMarkerPayload,
): Promise<EditingMutationResponse> {
  const { data } = await apiClient.patch<EditingMutationResponse>(
    `${seqBase(projectId, sequenceId)}/markers/${encodeURIComponent(markerId)}`,
    payload,
  )
  return data
}

export async function removeMarker(
  projectId: string,
  sequenceId: string,
  markerId: string,
  expectedRevision: number,
  idempotencyKey?: string,
): Promise<EditingMutationResponse> {
  const { data } = await apiClient.delete<EditingMutationResponse>(
    `${seqBase(projectId, sequenceId)}/markers/${encodeURIComponent(markerId)}`,
    {
      params: {
        expected_revision: expectedRevision,
        idempotency_key: idempotencyKey ?? undefined,
      },
    },
  )
  return data
}

// --- Storyboard -----------------------------------------------------------

export async function createStoryboard(
  projectId: string,
  payload: CreateStoryboardPayload,
): Promise<EditingStoryboardMutationResponse> {
  const { data } = await apiClient.post<EditingStoryboardMutationResponse>(
    `${base(projectId)}/storyboards`,
    payload,
  )
  return data
}

export async function updateStoryboard(
  projectId: string,
  storyboardId: string,
  payload: UpdateStoryboardPayload,
): Promise<EditingStoryboardMutationResponse> {
  const { data } = await apiClient.patch<EditingStoryboardMutationResponse>(
    `${base(projectId)}/storyboards/${encodeURIComponent(storyboardId)}`,
    payload,
  )
  return data
}

export async function addShot(
  projectId: string,
  storyboardId: string,
  payload: AddShotPayload,
): Promise<EditingStoryboardMutationResponse> {
  const { data } = await apiClient.post<EditingStoryboardMutationResponse>(
    `${base(projectId)}/storyboards/${encodeURIComponent(storyboardId)}/shots`,
    payload,
  )
  return data
}

export async function updateShot(
  projectId: string,
  storyboardId: string,
  shotId: string,
  payload: UpdateShotPayload,
): Promise<EditingStoryboardMutationResponse> {
  const { data } = await apiClient.patch<EditingStoryboardMutationResponse>(
    `${base(projectId)}/storyboards/${encodeURIComponent(storyboardId)}/shots/${encodeURIComponent(shotId)}`,
    payload,
  )
  return data
}

export async function deleteShot(
  projectId: string,
  storyboardId: string,
  shotId: string,
  expectedRevision: number,
  idempotencyKey?: string,
): Promise<EditingStoryboardMutationResponse> {
  const { data } = await apiClient.delete<EditingStoryboardMutationResponse>(
    `${base(projectId)}/storyboards/${encodeURIComponent(storyboardId)}/shots/${encodeURIComponent(shotId)}`,
    {
      params: {
        expected_revision: expectedRevision,
        idempotency_key: idempotencyKey ?? undefined,
      },
    },
  )
  return data
}

export async function validateStoryboard(
  projectId: string,
  storyboardId: string,
): Promise<{ valid: boolean; issues: string[]; warnings: string[] }> {
  const { data } = await apiClient.post<{
    valid: boolean
    issues: string[]
    warnings: string[]
  }>(`${base(projectId)}/storyboards/${encodeURIComponent(storyboardId)}/validate`)
  return data
}

export async function approveStoryboard(
  projectId: string,
  storyboardId: string,
  expectedRevision: number,
  idempotencyKey?: string,
): Promise<EditingStoryboardMutationResponse> {
  const { data } = await apiClient.post<EditingStoryboardMutationResponse>(
    `${base(projectId)}/storyboards/${encodeURIComponent(storyboardId)}/approve`,
    { expected_revision: expectedRevision, idempotency_key: idempotencyKey },
  )
  return data
}

export async function bindStoryboard(
  projectId: string,
  sequenceId: string,
  payload: BindStoryboardPayload,
): Promise<EditingMutationResponse> {
  const { data } = await apiClient.post<EditingMutationResponse>(
    `${seqBase(projectId, sequenceId)}/storyboard`,
    payload,
  )
  return data
}

export async function reconcileStoryboard(
  projectId: string,
  sequenceId: string,
): Promise<EditingReconcileResponse> {
  const { data } = await apiClient.get<EditingReconcileResponse>(
    `${seqBase(projectId, sequenceId)}/storyboard-reconcile`,
  )
  return data
}

// --- Subtitles ------------------------------------------------------------

export async function generateSubtitles(
  projectId: string,
  sequenceId: string,
  payload: GenerateSubtitlesPayload,
): Promise<EditingSubtitleGenerateResponse> {
  const { data } = await apiClient.post<EditingSubtitleGenerateResponse>(
    `${seqBase(projectId, sequenceId)}/subtitles/generate`,
    payload,
  )
  return data
}

export async function exportSrt(
  projectId: string,
  sequenceId: string,
  trackId?: string | null,
): Promise<string> {
  const { data } = await apiClient.get<string>(
    `${seqBase(projectId, sequenceId)}/subtitles/export`,
    {
      params: { format: 'srt', track_id: trackId ?? undefined },
      responseType: 'text',
    },
  )
  return data
}

export async function updateTextStyle(
  projectId: string,
  styleId: string,
  payload: UpdateTextStylePayload,
): Promise<EditingTextStyleMutationResponse> {
  const { data } = await apiClient.patch<EditingTextStyleMutationResponse>(
    `${base(projectId)}/text-styles/${encodeURIComponent(styleId)}`,
    payload,
  )
  return data
}

// --- Versions / checkpoints / changes -------------------------------------

export async function listVersions(projectId: string): Promise<EditingVersionEntry[]> {
  const { data } = await apiClient.get<EditingVersionEntry[]>(
    `${base(projectId)}/versions`,
  )
  return data
}

export async function createVersion(
  projectId: string,
  payload: CreateVersionPayload,
): Promise<EditingVersionCreateResponse> {
  const { data } = await apiClient.post<EditingVersionCreateResponse>(
    `${base(projectId)}/versions`,
    payload,
  )
  return data
}

export async function restoreVersion(
  projectId: string,
  versionId: string,
): Promise<EditingRestoreResponse> {
  const { data } = await apiClient.post<EditingRestoreResponse>(
    `${base(projectId)}/versions/${encodeURIComponent(versionId)}/restore`,
  )
  return data
}

export async function deleteVersion(projectId: string, versionId: string): Promise<void> {
  await apiClient.delete(`${base(projectId)}/versions/${encodeURIComponent(versionId)}`)
}

export async function listCheckpoints(
  projectId: string,
): Promise<EditingVersionEntry[]> {
  const { data } = await apiClient.get<EditingVersionEntry[]>(
    `${base(projectId)}/checkpoints`,
  )
  return data
}

export async function createCheckpoint(
  projectId: string,
  payload: CreateCheckpointPayload,
): Promise<EditingCheckpointCreateResponse> {
  const { data } = await apiClient.post<EditingCheckpointCreateResponse>(
    `${base(projectId)}/checkpoints`,
    payload,
  )
  return data
}

export async function restoreCheckpoint(
  projectId: string,
  checkpointId: string,
): Promise<EditingRestoreResponse> {
  const { data } = await apiClient.post<EditingRestoreResponse>(
    `${base(projectId)}/checkpoints/${encodeURIComponent(checkpointId)}/restore`,
  )
  return data
}

export async function deleteCheckpoint(
  projectId: string,
  checkpointId: string,
): Promise<void> {
  await apiClient.delete(
    `${base(projectId)}/checkpoints/${encodeURIComponent(checkpointId)}`,
  )
}

export async function getChanges(
  projectId: string,
  sinceRevision: number,
  limit = 100,
): Promise<EditingChangeFeed> {
  const { data } = await apiClient.get<EditingChangeFeed>(
    `${base(projectId)}/changes`,
    { params: { since_revision: sinceRevision, limit } },
  )
  return data
}

// --- Workspace ------------------------------------------------------------

export async function getWorkspace(
  projectId: string,
  clientId: string,
): Promise<EditingWorkspaceRead> {
  const { data } = await apiClient.get<EditingWorkspaceRead>(
    `${base(projectId)}/workspace`,
    { params: { client_id: clientId } },
  )
  return data
}

export async function saveWorkspace(
  projectId: string,
  clientId: string,
  state: EditingWorkspaceState,
): Promise<EditingWorkspaceRead> {
  const { data } = await apiClient.put<EditingWorkspaceRead>(
    `${base(projectId)}/workspace`,
    { client_id: clientId, state },
  )
  return data
}

// --- Error parsing --------------------------------------------------------

export function parseEditingError(error: unknown): ParsedEditingError {
  if (axios.isAxiosError(error)) {
    const detail = error.response?.data?.detail
    if (detail && typeof detail === 'object' && !Array.isArray(detail)) {
      const record = detail as Record<string, unknown>
      const issues = Array.isArray(record.issues)
        ? record.issues.filter((issue): issue is string => typeof issue === 'string')
        : []
      const changed = Array.isArray(record.changed)
        ? record.changed.filter(
            (item): item is Record<string, unknown> =>
              Boolean(item) && typeof item === 'object',
          )
        : []
      return {
        code: typeof record.code === 'string' ? record.code : null,
        message:
          typeof record.message === 'string' && record.message
            ? record.message
            : extractErrorMessage(error),
        currentRevision:
          typeof record.current_revision === 'number'
            ? record.current_revision
            : null,
        expectedRevision:
          typeof record.expected_revision === 'number'
            ? record.expected_revision
            : null,
        issues,
        changed: changed.map((item) => ({
          path: String(item.path ?? ''),
          old: item.old,
          new: item.new,
          actor: typeof item.actor === 'string' ? item.actor : undefined,
          at: typeof item.at === 'string' ? item.at : undefined,
        })),
      }
    }
  }

  return {
    code: null,
    message: extractErrorMessage(error),
    currentRevision: null,
    expectedRevision: null,
    issues: [],
    changed: [],
  }
}

export interface ArtTextRenderPayload {
  template_asset_id: string
  slots: Record<string, string>
  width?: number
}

export async function renderArtText(
  projectId: string,
  payload: ArtTextRenderPayload,
): Promise<Blob> {
  const { data } = await apiClient.post<Blob>(
    `/projects/${encodeURIComponent(projectId)}/art-text/render`,
    payload,
    { responseType: 'blob' },
  )
  return data
}