import { computed, nextTick, onBeforeUnmount, ref, type ComputedRef } from 'vue'
import { ElMessage } from 'element-plus'

import {
  useAudioRecorder,
  type RecordingTake,
} from '@/composables/useAudioRecorder'
import { useEditingStore } from '@/stores/editing'
import type { RecordingLandingResult } from '@/types/editing'
import {
  checkRecordingSupport,
  clampLatencyMs,
  computeRecordingPlacement,
  readStoredLatencyMs,
  storeLatencyMs,
} from '@/utils/recording'
import { RECORDING_SAMPLE_RATE } from '@/utils/wav'

export type RecordingPhase =
  | 'idle'
  | 'requesting'
  | 'recording'
  | 'paused'
  | 'preview'
  | 'saving'

export interface RecordingTakeView {
  durationMs: number
  peaks: number[]
  previewUrl: string
}

export interface RecordingPlayerControls {
  getPositionMs(): number
  setMonitorMuted(muted: boolean): void
  playPlayback(): void
  pausePlayback(): void
}

export interface RecordingBarBinding {
  phase: RecordingPhase
  elapsedMs: number
  level: number
  peaks: number[]
  take: RecordingTakeView | null
  latencyMs: number
  latencyCalibrated: boolean
  calibrating: boolean
  monitorMuted: boolean
  name: string
  errorMessage: string | null
  onStart: () => Promise<void>
  onPause: () => void
  onResume: () => void
  onStop: () => Promise<void>
  onCancel: () => void
  onRetake: () => Promise<void>
  onSave: () => Promise<void>
  onCalibrate: () => Promise<void>
  onChangeLatency: (ms: number) => void
  onChangeName: (name: string) => void
  onChangeMonitor: (muted: boolean) => void
}

const RECORDING_NAME_MAX = 80

export function buildDefaultRecordingName(date: Date = new Date()): string {
  const pad = (value: number): string => String(value).padStart(2, '0')
  return `录音-${date.getFullYear()}${pad(date.getMonth() + 1)}${pad(
    date.getDate(),
  )}-${pad(date.getHours())}${pad(date.getMinutes())}${pad(
    date.getSeconds(),
  )}`
}

export function formatRecordingSavedMessage(
  trackName: string,
  durationMs: number,
): string {
  const seconds = Math.max(0, durationMs) / 1000
  const label = Number.isFinite(seconds) ? seconds.toFixed(1) : '0.0'
  return `录音已放到 ${trackName || '音频轨'}（${label} 秒）`
}

export function clampRecordingName(value: string): string {
  return value.trim().slice(0, RECORDING_NAME_MAX)
}

/**
 * 把峰值桶映射到固定数量的波形柱。
 * rolling=true 取最新的一批（录音实时滚动）；否则按区间取最大值（完整预览）。
 */
export function computeWaveformBars(
  peaks: number[],
  barCount: number,
  rolling = false,
): number[] {
  const count = Math.max(0, Math.floor(barCount))
  if (count === 0) return []
  if (!peaks.length) return new Array<number>(count).fill(0)
  const clamp01 = (value: number): number => {
    if (!Number.isFinite(value) || value <= 0) return 0
    return value > 1 ? 1 : value
  }
  const bars = new Array<number>(count).fill(0)
  if (rolling) {
    const slice = peaks.slice(Math.max(0, peaks.length - count))
    for (let index = 0; index < slice.length; index += 1) {
      bars[index] = clamp01(slice[index])
    }
    return bars
  }
  for (let index = 0; index < count; index += 1) {
    const start = Math.floor((index * peaks.length) / count)
    const end = Math.max(
      start + 1,
      Math.floor(((index + 1) * peaks.length) / count),
    )
    let peak = 0
    for (let cursor = start; cursor < end && cursor < peaks.length; cursor += 1) {
      const value = peaks[cursor]
      if (Number.isFinite(value) && value > peak) peak = value
    }
    bars[index] = clamp01(peak)
  }
  return bars
}

function createTakeId(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID()
  }
  return `take-${Date.now()}-${Math.random().toString(16).slice(2, 10)}`
}

function createPreviewUrl(blob: Blob): string {
  if (
    typeof URL !== 'undefined' &&
    typeof URL.createObjectURL === 'function'
  ) {
    try {
      return URL.createObjectURL(blob)
    } catch {
      return ''
    }
  }
  return ''
}

export function useRecordingSession(options: {
  getPlayer: () => RecordingPlayerControls | null
}): {
  phase: ComputedRef<RecordingPhase>
  barProps: ComputedRef<RecordingBarBinding>
  startRecording: () => Promise<void>
  stopRecording: () => Promise<void>
  cancelRecording: () => void
} {
  const store = useEditingStore()
  const phase = ref<RecordingPhase>('idle')
  const takeBlob = ref<Blob | null>(null)
  const takeDurationMs = ref(0)
  const takePeaks = ref<number[]>([])
  const previewUrl = ref('')
  const name = ref('')
  const latencyMs = ref(0)
  const latencyCalibrated = ref(false)
  const calibrating = ref(false)
  const monitorMuted = ref(true)
  const errorMessage = ref<string | null>(null)
  const takeId = ref<string | null>(null)

  let acceptingFrames = false
  let anchorPlayheadMs: number | null = null
  let fallbackAnchorMs: number | null = null
  let initialPlayheadMs = 0
  let fixedLatencyMs = 0
  let timelineStartMs = 0
  let trimHeadMs = 0
  let placementComputed = false
  let stopRequested = false
  let attemptGeneration = 0

  function player(): RecordingPlayerControls | null {
    return options.getPlayer()
  }

  function readPlayerPosition(): number {
    const position = player()?.getPositionMs()
    if (typeof position === 'number' && Number.isFinite(position)) {
      return Math.max(0, position)
    }
    return Math.max(0, store.playheadMs)
  }

  function revokePreviewUrl(): void {
    const current = previewUrl.value
    previewUrl.value = ''
    if (
      current &&
      typeof URL !== 'undefined' &&
      typeof URL.revokeObjectURL === 'function'
    ) {
      try {
        URL.revokeObjectURL(current)
      } catch {
        // URL 可能已失效。
      }
    }
  }

  function clearTake(): void {
    revokePreviewUrl()
    takeBlob.value = null
    takeDurationMs.value = 0
    takePeaks.value = []
    takeId.value = null
  }

  function handleFirstFrame(): void {
    if (!acceptingFrames || anchorPlayheadMs !== null) return
    anchorPlayheadMs = readPlayerPosition()
  }

  const recorder = useAudioRecorder({
    onFirstFrame: handleFirstFrame,
    onAutoStop: (take) => handleAutoStop(take),
    onError: (error) => {
      errorMessage.value = error.message
    },
  })

  function loadStoredLatency(): void {
    const stored = readStoredLatencyMs(
      recorder.deviceId.value,
      RECORDING_SAMPLE_RATE,
    )
    if (stored !== null) {
      latencyMs.value = stored
      latencyCalibrated.value = true
    } else {
      latencyMs.value = 0
      latencyCalibrated.value = false
    }
  }

  loadStoredLatency()

  function ensurePlacement(): void {
    if (placementComputed) return
    const anchor = anchorPlayheadMs ?? fallbackAnchorMs ?? readPlayerPosition()
    const placement = computeRecordingPlacement(anchor, fixedLatencyMs)
    timelineStartMs = placement.timelineStartMs
    trimHeadMs = placement.trimHeadMs
    placementComputed = true
  }

  function enterPreview(take: RecordingTake): void {
    revokePreviewUrl()
    takeBlob.value = take.blob
    takeDurationMs.value = take.durationMs
    takePeaks.value = take.peaks
    previewUrl.value = createPreviewUrl(take.blob)
    name.value = buildDefaultRecordingName()
    takeId.value = createTakeId()
    errorMessage.value = null
    phase.value = 'preview'
    store.recordingLocked = false
  }

  function handleAutoStop(take: RecordingTake): void {
    if (stopRequested) return
    if (phase.value !== 'recording' && phase.value !== 'paused') return
    acceptingFrames = false
    player()?.pausePlayback()
    player()?.setMonitorMuted(false)
    monitorMuted.value = true
    ensurePlacement()
    enterPreview(take)
  }

  async function startRecording(): Promise<void> {
    if (
      phase.value === 'requesting' ||
      phase.value === 'recording' ||
      phase.value === 'paused' ||
      phase.value === 'preview' ||
      phase.value === 'saving'
    ) {
      return
    }
    errorMessage.value = null
    const supportError = checkRecordingSupport()
    if (supportError) {
      errorMessage.value = supportError.message
      ElMessage.error(supportError.message)
      return
    }
    initialPlayheadMs = readPlayerPosition()
    fixedLatencyMs = clampLatencyMs(latencyMs.value)
    anchorPlayheadMs = null
    fallbackAnchorMs = null
    placementComputed = false
    trimHeadMs = 0
    timelineStartMs = 0
    clearTake()
    const generation = ++attemptGeneration
    acceptingFrames = true
    phase.value = 'requesting'
    store.recordingLocked = true
    const started = await recorder.start()
    if (generation !== attemptGeneration) {
      if (started) recorder.discard()
      return
    }
    if (!started) {
      acceptingFrames = false
      const message =
        recorder.error.value?.message ||
        '无法开始录音，请检查麦克风权限与设备后重试。'
      errorMessage.value = message
      phase.value = 'idle'
      store.recordingLocked = false
      ElMessage.error(message)
      return
    }
    if (recorder.deviceId.value) {
      const stored = readStoredLatencyMs(
        recorder.deviceId.value,
        RECORDING_SAMPLE_RATE,
      )
      if (stored !== null) {
        latencyMs.value = stored
        latencyCalibrated.value = true
        fixedLatencyMs = stored
      } else if (latencyCalibrated.value) {
        storeLatencyMs(
          recorder.deviceId.value,
          RECORDING_SAMPLE_RATE,
          fixedLatencyMs,
        )
      }
    }
    fallbackAnchorMs = readPlayerPosition()
    monitorMuted.value = true
    player()?.setMonitorMuted(true)
    player()?.playPlayback()
    phase.value = 'recording'
  }

  function pauseRecording(): void {
    if (phase.value !== 'recording') return
    recorder.pause()
    if (recorder.state.value === 'paused') {
      player()?.pausePlayback()
      phase.value = 'paused'
    }
  }

  function resumeRecording(): void {
    if (phase.value !== 'paused') return
    recorder.resume()
    if (recorder.state.value === 'recording') {
      player()?.playPlayback()
      phase.value = 'recording'
    }
  }

  async function stopRecording(): Promise<void> {
    if (stopRequested) return
    const current = recorder.state.value
    if (current !== 'recording' && current !== 'paused') return
    stopRequested = true
    acceptingFrames = false
    try {
      player()?.pausePlayback()
      player()?.setMonitorMuted(false)
      monitorMuted.value = true
      ensurePlacement()
      const take = await recorder.stop({ trimHeadMs })
      if (!take) {
        if (phase.value === 'recording' || phase.value === 'paused') {
          const message =
            recorder.error.value?.message || '录音停止失败，请重试。'
          errorMessage.value = message
          phase.value = 'idle'
          store.recordingLocked = false
          if (recorder.error.value) ElMessage.error(message)
        }
        return
      }
      if (phase.value === 'recording' || phase.value === 'paused') {
        enterPreview(take)
      }
    } finally {
      stopRequested = false
    }
  }

  function cancelRecording(): void {
    attemptGeneration += 1
    acceptingFrames = false
    stopRequested = false
    player()?.pausePlayback()
    player()?.setMonitorMuted(false)
    monitorMuted.value = true
    recorder.discard()
    clearTake()
    errorMessage.value = null
    anchorPlayheadMs = null
    fallbackAnchorMs = null
    placementComputed = false
    trimHeadMs = 0
    timelineStartMs = 0
    phase.value = 'idle'
    store.recordingLocked = false
  }

  async function retakeRecording(): Promise<void> {
    if (phase.value !== 'preview') return
    const restartAt = Math.max(0, Math.round(initialPlayheadMs))
    attemptGeneration += 1
    acceptingFrames = false
    player()?.pausePlayback()
    player()?.setMonitorMuted(false)
    monitorMuted.value = true
    recorder.discard()
    clearTake()
    errorMessage.value = null
    anchorPlayheadMs = null
    fallbackAnchorMs = null
    placementComputed = false
    trimHeadMs = 0
    store.recordingLocked = false
    phase.value = 'idle'
    store.setPlayhead(restartAt)
    await nextTick()
    await startRecording()
  }

  function setMonitorEnabled(muted: boolean): void {
    monitorMuted.value = Boolean(muted)
    if (phase.value === 'recording' || phase.value === 'paused') {
      player()?.setMonitorMuted(monitorMuted.value)
    }
  }

  function setName(value: string): void {
    name.value = value
  }

  function setLatency(ms: number): void {
    if (phase.value !== 'idle') return
    const next = clampLatencyMs(Number.isFinite(ms) ? ms : 0)
    latencyMs.value = next
    latencyCalibrated.value = true
    storeLatencyMs(recorder.deviceId.value, RECORDING_SAMPLE_RATE, next)
  }

  async function calibrateLatency(): Promise<void> {
    if (calibrating.value || phase.value !== 'idle') return
    calibrating.value = true
    errorMessage.value = null
    try {
      const result = await recorder.calibrate()
      if (result === null) {
        const message = recorder.error.value?.message || '校准失败'
        errorMessage.value = message
        ElMessage.error(message)
        return
      }
      storeLatencyMs(recorder.deviceId.value, RECORDING_SAMPLE_RATE, result)
      latencyMs.value = clampLatencyMs(result)
      latencyCalibrated.value = true
      ElMessage.success(`实测延迟 ${Math.round(result)} ms`)
    } finally {
      calibrating.value = false
    }
  }

  async function saveRecording(): Promise<void> {
    if (phase.value !== 'preview') return
    const trimmedName = clampRecordingName(name.value)
    if (!trimmedName) {
      errorMessage.value = '录音名称不能为空'
      return
    }
    const blob = takeBlob.value
    const id = takeId.value
    if (!blob || !id) {
      errorMessage.value = '录音数据已失效，请重新录制。'
      return
    }
    if (store.saving) return
    phase.value = 'saving'
    errorMessage.value = null
    const result: RecordingLandingResult | null = await store.landRecording({
      blob,
      name: trimmedName,
      durationMs: takeDurationMs.value,
      timelineStartMs,
      takeId: id,
    })
    if (!result) {
      phase.value = 'preview'
      const message = store.error || '录音保存失败，请重试'
      errorMessage.value = message
      ElMessage.error(message)
      return
    }
    recorder.discard()
    clearTake()
    store.recordingLocked = false
    phase.value = 'idle'
    ElMessage.success(
      formatRecordingSavedMessage(result.trackName, result.durationMs),
    )
  }

  onBeforeUnmount(() => {
    attemptGeneration += 1
    acceptingFrames = false
    stopRequested = false
    try {
      recorder.discard()
    } catch {
      // 组件卸载时忽略清理异常。
    }
    try {
      player()?.setMonitorMuted(false)
    } catch {
      // 播放器可能已卸载。
    }
    revokePreviewUrl()
    takeBlob.value = null
    takeDurationMs.value = 0
    takePeaks.value = []
    takeId.value = null
    store.recordingLocked = false
  })

  const barProps = computed<RecordingBarBinding>(() => ({
    phase: phase.value,
    elapsedMs: recorder.elapsedMs.value,
    level: recorder.level.value,
    peaks: recorder.peaks.value,
    take:
      takeBlob.value && takeId.value
        ? {
            durationMs: takeDurationMs.value,
            peaks: takePeaks.value,
            previewUrl: previewUrl.value,
          }
        : null,
    latencyMs: latencyMs.value,
    latencyCalibrated: latencyCalibrated.value,
    calibrating: calibrating.value,
    monitorMuted: monitorMuted.value,
    name: name.value,
    errorMessage: errorMessage.value,
    onStart: startRecording,
    onPause: pauseRecording,
    onResume: resumeRecording,
    onStop: stopRecording,
    onCancel: cancelRecording,
    onRetake: retakeRecording,
    onSave: saveRecording,
    onCalibrate: calibrateLatency,
    onChangeLatency: setLatency,
    onChangeName: setName,
    onChangeMonitor: setMonitorEnabled,
  }))

  const phaseView = computed<RecordingPhase>(() => phase.value)

  return {
    phase: phaseView,
    barProps,
    startRecording,
    stopRecording,
    cancelRecording,
  }
}
