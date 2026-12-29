import { apiClient, extractErrorMessage } from '@/api/client'

export interface SaveRecordingPayload {
  recording_id: string
  name: string
}

export interface SavedRecordingResult {
  media_id: string
  file_name: string
  name: string
  duration_ms: number
  size_bytes: number
  sample_rate: number
  channels: number
  asset_id: string
}

export interface TtsPayload {
  text: string
  voice?: string
  style?: string
}

export interface TtsResult {
  media_id: string
  file_name: string
  name: string
  duration_ms: number
  size_bytes: number
  voice: string
  model: string
  asset_id: string
}

export interface NativeRecordingState {
  state: string
  recording_id: string | null
  elapsed_ms: number
  duration_ms: number
  level: number
  peaks: number[]
  size_bytes: number
  sample_rate: number
  channels: number
  max_duration_ms: number
  error: string | null
  warning: string | null
  permission: 'granted' | 'denied' | 'permanently_denied' | 'unknown'
  can_ask_again: boolean
}

export class AudioStudioApiError extends Error {
  status: number | null

  constructor(message: string, status: number | null = null) {
    super(message)
    this.name = 'AudioStudioApiError'
    this.status = status
  }
}

async function unwrap<T>(call: () => Promise<{ data: T }>): Promise<T> {
  try {
    const { data } = await call()
    return data
  } catch (error) {
    const status = Number((error as any)?.response?.status)
    throw new AudioStudioApiError(extractErrorMessage(error), Number.isFinite(status) ? status : null)
  }
}

export function saveRecording(projectId: string, payload: SaveRecordingPayload): Promise<SavedRecordingResult> {
  return unwrap(() =>
    apiClient.post<SavedRecordingResult>(
      `/projects/${encodeURIComponent(projectId)}/editing/recordings`,
      payload,
      { timeout: 60_000 },
    ),
  )
}

export function synthesizeTts(projectId: string, payload: TtsPayload): Promise<TtsResult> {
  return unwrap(() =>
    apiClient.post<TtsResult>(
      `/projects/${encodeURIComponent(projectId)}/editing/tts`,
      payload,
      { timeout: 120_000 },
    ),
  )
}

export function recordingPreviewUrl(recordingId: string): string {
  return `/api/mobile/recordings/${encodeURIComponent(recordingId)}/file`
}
