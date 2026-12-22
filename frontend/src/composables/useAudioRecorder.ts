import { computed, ref, type ComputedRef, type Ref } from 'vue'

import {
  checkRecordingSupport,
  clampLatencyMs,
  computePeakBuckets,
  createRecordingError,
  mapRecorderError,
  measureLoopLatencyMs,
  rmsLevel,
  storeLatencyMs,
  type RecordingError,
} from '@/utils/recording'
import {
  RECORDING_SAMPLE_RATE,
  concatFloat32,
  encodeWavPcm16,
  resampleLinear,
} from '@/utils/wav'

export type RecorderState =
  | 'idle'
  | 'requesting'
  | 'recording'
  | 'paused'
  | 'stopped'

export interface RecordingTake {
  blob: Blob
  durationMs: number
  sampleRate: 48000
  channels: 1
  sizeBytes: number
  peaks: number[]
}

export interface AudioRecorderOptions {
  maxDurationMs?: number
  onFirstFrame?: (arrivalPerfMs: number) => void
  onAutoStop?: (take: RecordingTake) => void
  onError?: (error: RecordingError) => void
}

export interface AudioRecorderController {
  state: Ref<RecorderState>
  elapsedMs: Ref<number>
  level: Ref<number>
  peaks: Ref<number[]>
  error: Ref<RecordingError | null>
  deviceId: Ref<string | null>
  canRecord: ComputedRef<boolean>
  start(): Promise<boolean>
  pause(): void
  resume(): void
  stop(opts?: { trimHeadMs?: number }): Promise<RecordingTake | null>
  discard(): void
  calibrate(): Promise<number | null>
}

const DEFAULT_MAX_DURATION_MS = 600000
const PEAK_BUCKET_MS = 20
const WORKLET_PROCESSOR_NAME = 'storyforge-pcm-capture'
const SCRIPT_PROCESSOR_BUFFER_SIZE = 4096

const CALIBRATION_LEAD_MS = 300
const CALIBRATION_BEEP_COUNT = 3
const CALIBRATION_BEEP_SPACING_MS = 700
const CALIBRATION_BEEP_DURATION_MS = 80
const CALIBRATION_BEEP_FREQUENCY_HZ = 1000
const CALIBRATION_BEEP_GAIN = 0.4
const CALIBRATION_SEARCH_WINDOW_MS = 400
const CALIBRATION_TAIL_MS = 300

/**
 * 内联 AudioWorklet 处理器源码：用 Blob URL 加载，避开 Vite 资源路径问题。
 * 128 采样一块，通过 transferable 把 Float32Array 零拷贝送回主线程；
 * 暂停时由 gate 消息在 worklet 侧直接丢弃帧。
 */
const WORKLET_SOURCE = `
class StoryforgePcmCaptureProcessor extends AudioWorkletProcessor {
  constructor() {
    super()
    this.gateOpen = true
    this.port.onmessage = (event) => {
      const data = event.data
      if (data && data.type === 'gate') {
        this.gateOpen = data.open !== false
      }
    }
  }

  process(inputs) {
    if (!this.gateOpen) return true
    const channels = inputs[0]
    if (!channels || channels.length === 0) return true
    const channel = channels[0]
    if (!channel || channel.length === 0) return true
    const copy = new Float32Array(channel.length)
    copy.set(channel)
    this.port.postMessage({ type: 'pcm', samples: copy }, [copy.buffer])
    return true
  }
}

registerProcessor('${WORKLET_PROCESSOR_NAME}', StoryforgePcmCaptureProcessor)
`

interface CaptureHandles {
  input: AudioNode
  workletNode: AudioWorkletNode | null
  scriptNode: ScriptProcessorNode | null
  workletUrl: string | null
}

interface CaptureSession {
  stream: MediaStream
  ctx: AudioContext
  source: MediaStreamAudioSourceNode
  sink: GainNode
  input: AudioNode
  workletNode: AudioWorkletNode | null
  scriptNode: ScriptProcessorNode | null
  workletUrl: string | null
  sampleRate: number
  chunks: Float32Array[]
  frames: number
  maxFrames: number
  bucketFrames: number
  bucketPeak: number
  bucketFill: number
  firstFrameReported: boolean
}

interface CalibrationHandle {
  cancelled: boolean
  wake: (() => void) | null
  release: (() => void) | null
  cancel: () => void
}

type AudioContextCtor = new (contextOptions?: AudioContextOptions) => AudioContext

function nowMs(): number {
  if (
    typeof performance !== 'undefined' &&
    typeof performance.now === 'function'
  ) {
    return performance.now()
  }
  return Date.now()
}

function isOverconstrainedError(error: unknown): boolean {
  if (typeof error !== 'object' || error === null) return false
  const name = (error as { name?: unknown }).name
  return (
    name === 'OverconstrainedError' || name === 'ConstraintNotSatisfiedError'
  )
}

function getAudioContextCtor(): AudioContextCtor | null {
  const scope = globalThis as unknown as {
    AudioContext?: AudioContextCtor
    webkitAudioContext?: AudioContextCtor
  }
  if (typeof scope.AudioContext === 'function') return scope.AudioContext
  if (typeof scope.webkitAudioContext === 'function') {
    return scope.webkitAudioContext
  }
  return null
}

function createRecordingAudioContext(): AudioContext {
  const Ctor = getAudioContextCtor()
  if (!Ctor) {
    throw createRecordingError(
      'unsupported',
      '当前浏览器不支持 Web Audio，无法开始录音。',
    )
  }
  try {
    return new Ctor({
      sampleRate: RECORDING_SAMPLE_RATE,
      latencyHint: 'interactive',
    })
  } catch {
    try {
      return new Ctor()
    } catch {
      throw createRecordingError(
        'unsupported',
        '当前浏览器无法创建 AudioContext，无法开始录音。',
      )
    }
  }
}

function readDeviceId(track: MediaStreamTrack | null): string | null {
  try {
    const id = track?.getSettings?.().deviceId
    return typeof id === 'string' && id.length > 0 ? id : null
  } catch {
    return null
  }
}

function stopStream(stream: MediaStream): void {
  for (const track of stream.getTracks()) {
    try {
      track.stop()
    } catch {
      // 音轨可能已停止。
    }
  }
}

async function closeAudioContext(ctx: AudioContext | null): Promise<void> {
  if (!ctx) return
  try {
    await ctx.close()
  } catch {
    // 已关闭或当前环境不支持关闭。
  }
}

function releaseHandles(handles: CaptureHandles | null): void {
  if (!handles) return
  if (handles.workletNode) {
    handles.workletNode.port.onmessage = null
    try {
      handles.workletNode.disconnect()
    } catch {
      // 已断开。
    }
  }
  if (handles.scriptNode) {
    handles.scriptNode.onaudioprocess = null
    try {
      handles.scriptNode.disconnect()
    } catch {
      // 已断开。
    }
  }
  if (handles.workletUrl) {
    try {
      URL.revokeObjectURL(handles.workletUrl)
    } catch {
      // URL 可能已失效。
    }
  }
}

async function createCaptureNode(
  ctx: AudioContext,
  onPcm: (samples: Float32Array) => void,
): Promise<CaptureHandles | null> {
  const workletCtor = (
    globalThis as unknown as { AudioWorkletNode?: typeof AudioWorkletNode }
  ).AudioWorkletNode
  const canUseWorklet =
    Boolean(ctx.audioWorklet) &&
    typeof ctx.audioWorklet.addModule === 'function' &&
    typeof workletCtor === 'function' &&
    typeof Blob === 'function' &&
    typeof URL !== 'undefined' &&
    typeof URL.createObjectURL === 'function'

  if (canUseWorklet) {
    let url: string | null = null
    try {
      url = URL.createObjectURL(
        new Blob([WORKLET_SOURCE], { type: 'application/javascript' }),
      )
      await ctx.audioWorklet.addModule(url)
      const node = new workletCtor(ctx, WORKLET_PROCESSOR_NAME, {
        numberOfInputs: 1,
        numberOfOutputs: 1,
        outputChannelCount: [1],
        channelCount: 1,
        channelCountMode: 'explicit',
        channelInterpretation: 'speakers',
      })
      node.port.onmessage = (event: MessageEvent) => {
        const data = event.data as {
          type?: string
          samples?: Float32Array
        } | null
        if (
          data &&
          data.type === 'pcm' &&
          data.samples instanceof Float32Array &&
          data.samples.length > 0
        ) {
          onPcm(data.samples)
        }
      }
      return {
        input: node,
        workletNode: node,
        scriptNode: null,
        workletUrl: url,
      }
    } catch {
      if (url) {
        try {
          URL.revokeObjectURL(url)
        } catch {
          // URL 可能已失效。
        }
      }
      // AudioWorklet 不可用时继续尝试 ScriptProcessorNode。
    }
  }

  if (typeof ctx.createScriptProcessor === 'function') {
    try {
      const node = ctx.createScriptProcessor(
        SCRIPT_PROCESSOR_BUFFER_SIZE,
        1,
        1,
      )
      node.onaudioprocess = (event: AudioProcessingEvent) => {
        const source = event.inputBuffer.getChannelData(0)
        if (source.length === 0) return
        const copy = new Float32Array(source.length)
        copy.set(source)
        onPcm(copy)
      }
      return {
        input: node,
        workletNode: null,
        scriptNode: node,
        workletUrl: null,
      }
    } catch {
      // ScriptProcessorNode 也不可用时由调用方报 unsupported。
    }
  }
  return null
}

async function resampleToTarget(
  input: Float32Array,
  inputRate: number,
  outputRate: number,
): Promise<Float32Array> {
  if (input.length === 0 || inputRate === outputRate) return input
  const scope = globalThis as unknown as {
    OfflineAudioContext?: typeof OfflineAudioContext
    webkitOfflineAudioContext?: typeof OfflineAudioContext
  }
  const OfflineCtor = scope.OfflineAudioContext ?? scope.webkitOfflineAudioContext
  if (typeof OfflineCtor === 'function') {
    try {
      const length = Math.max(
        1,
        Math.round((input.length * outputRate) / inputRate),
      )
      const offline = new OfflineCtor(1, length, outputRate)
      const buffer = offline.createBuffer(1, input.length, inputRate)
      buffer.copyToChannel(input, 0)
      const source = offline.createBufferSource()
      source.buffer = buffer
      source.connect(offline.destination)
      source.start(0)
      const rendered = await offline.startRendering()
      const channel = rendered.getChannelData(0)
      const result = new Float32Array(channel.length)
      result.set(channel)
      return result
    } catch {
      // OfflineAudioContext 不可用时退回线性插值。
    }
  }
  return resampleLinear(input, inputRate, outputRate)
}

export function useAudioRecorder(
  options: AudioRecorderOptions = {},
): AudioRecorderController {
  const state = ref<RecorderState>('idle')
  const elapsedMs = ref(0)
  const level = ref(0)
  const peaks = ref<number[]>([])
  const error = ref<RecordingError | null>(null)
  const deviceId = ref<string | null>(null)

  const canRecord = computed<boolean>(() => {
    const current = state.value
    if (current !== 'idle' && current !== 'stopped') return false
    return checkRecordingSupport() === null
  })

  let session: CaptureSession | null = null
  let attemptGeneration = 0
  let stopPromise: Promise<RecordingTake | null> | null = null
  let autoStopTask: Promise<void> | null = null
  let calibration: CalibrationHandle | null = null

  function reportError(next: RecordingError): void {
    error.value = next
    if (options.onError) {
      try {
        options.onError(next)
      } catch {
        // 错误回调异常不影响录音状态。
      }
    }
  }

  async function requestStream(
    purpose: 'record' | 'calibrate' = 'record',
  ): Promise<MediaStream> {
    if (
      typeof navigator === 'undefined' ||
      !navigator.mediaDevices ||
      typeof navigator.mediaDevices.getUserMedia !== 'function'
    ) {
      throw createRecordingError('insecure')
    }
    const media = navigator.mediaDevices
    // 录音启用回声消除/降噪/自动增益；校准要让扬声器外放的 beep 被真实采到，
    // 否则 AEC 会把回放消掉导致测不到延迟，所以校准时关闭这些处理。
    const audio: MediaTrackConstraints =
      purpose === 'calibrate'
        ? {
            channelCount: 1,
            echoCancellation: false,
            noiseSuppression: false,
            autoGainControl: false,
            sampleRate: RECORDING_SAMPLE_RATE,
          }
        : {
            channelCount: 1,
            echoCancellation: true,
            noiseSuppression: true,
            autoGainControl: true,
            sampleRate: RECORDING_SAMPLE_RATE,
          }
    try {
      return await media.getUserMedia({ audio })
    } catch (streamError) {
      if (isOverconstrainedError(streamError)) {
        return await media.getUserMedia({ audio: true })
      }
      throw streamError
    }
  }

  function detachAndStopSession(current: CaptureSession): void {
    if (current.workletNode) {
      try {
        current.workletNode.port.postMessage({ type: 'gate', open: false })
      } catch {
        // 端口可能已关闭。
      }
      current.workletNode.port.onmessage = null
    }
    if (current.scriptNode) {
      current.scriptNode.onaudioprocess = null
    }
    releaseHandles({
      input: current.input,
      workletNode: current.workletNode,
      scriptNode: current.scriptNode,
      workletUrl: current.workletUrl,
    })
    try {
      current.source.disconnect()
    } catch {
      // 已断开。
    }
    try {
      current.sink.disconnect()
    } catch {
      // 已断开。
    }
    stopStream(current.stream)
    void closeAudioContext(current.ctx)
  }

  function handlePcm(current: CaptureSession, samples: Float32Array): void {
    if (session !== current) return
    if (state.value !== 'recording') return
    const remaining = current.maxFrames - current.frames
    if (remaining <= 0) return
    const accepted =
      samples.length > remaining ? samples.slice(0, remaining) : samples
    if (accepted.length === 0) return

    current.chunks.push(accepted)
    current.frames += accepted.length

    if (!current.firstFrameReported) {
      current.firstFrameReported = true
      const arrival = nowMs()
      try {
        options.onFirstFrame?.(arrival)
      } catch {
        // 首帧回调异常不影响采集。
      }
    }

    level.value = rmsLevel(accepted)

    const buckets = peaks.value
    for (let index = 0; index < accepted.length; index += 1) {
      const magnitude = Math.abs(accepted[index])
      if (magnitude > current.bucketPeak) current.bucketPeak = magnitude
      current.bucketFill += 1
      if (current.bucketFill >= current.bucketFrames) {
        buckets.push(current.bucketPeak > 1 ? 1 : current.bucketPeak)
        current.bucketPeak = 0
        current.bucketFill = 0
      }
    }

    elapsedMs.value = Math.round(
      (current.frames / current.sampleRate) * 1000,
    )

    if (current.frames >= current.maxFrames) {
      triggerAutoStop()
    }
  }

  function triggerAutoStop(): void {
    if (autoStopTask) return
    const task = (async () => {
      const take = await stop()
      if (!take) return
      try {
        await options.onAutoStop?.(take)
      } catch {
        // 自动停止回调异常不影响录音产物。
      }
    })()
    autoStopTask = task
    void task.finally(() => {
      if (autoStopTask === task) autoStopTask = null
    })
  }

  async function finalizeTake(
    current: CaptureSession,
    generation: number,
    trimHeadMs: number,
  ): Promise<RecordingTake | null> {
    try {
      const raw = concatFloat32(current.chunks)
      let samples = raw
      if (current.sampleRate !== RECORDING_SAMPLE_RATE) {
        samples = await resampleToTarget(
          raw,
          current.sampleRate,
          RECORDING_SAMPLE_RATE,
        )
        if (generation !== attemptGeneration) return null
      }
      const requestedTrim =
        Number.isFinite(trimHeadMs) && trimHeadMs > 0 ? trimHeadMs : 0
      const trimSamples = Math.min(
        samples.length,
        Math.round((requestedTrim * RECORDING_SAMPLE_RATE) / 1000),
      )
      const trimmed =
        trimSamples > 0 ? samples.slice(trimSamples) : samples
      const wavBuffer = encodeWavPcm16(trimmed, RECORDING_SAMPLE_RATE)
      const blob = new Blob([wavBuffer], { type: 'audio/wav' })
      const durationMs = Math.round(
        (trimmed.length / RECORDING_SAMPLE_RATE) * 1000,
      )
      const finalPeaks = computePeakBuckets(
        trimmed,
        RECORDING_SAMPLE_RATE,
        PEAK_BUCKET_MS,
      )
      elapsedMs.value = durationMs
      peaks.value = finalPeaks
      return {
        blob,
        durationMs,
        sampleRate: RECORDING_SAMPLE_RATE,
        channels: 1,
        sizeBytes: wavBuffer.byteLength,
        peaks: finalPeaks,
      }
    } catch (finalizeError) {
      if (generation === attemptGeneration) {
        reportError(mapRecorderError(finalizeError))
      }
      return null
    }
  }

  function stop(opts?: { trimHeadMs?: number }): Promise<RecordingTake | null> {
    if (stopPromise) return stopPromise
    const current = session
    if (
      !current ||
      (state.value !== 'recording' && state.value !== 'paused')
    ) {
      return Promise.resolve(null)
    }
    const generation = attemptGeneration
    const trimHeadMs = opts?.trimHeadMs ?? 0
    session = null
    state.value = 'stopped'
    level.value = 0
    detachAndStopSession(current)
    const pending = finalizeTake(current, generation, trimHeadMs)
    stopPromise = pending
    void pending.finally(() => {
      if (stopPromise === pending) stopPromise = null
    })
    return pending
  }

  function pause(): void {
    if (state.value !== 'recording') return
    state.value = 'paused'
    const current = session
    if (current?.workletNode) {
      try {
        current.workletNode.port.postMessage({ type: 'gate', open: false })
      } catch {
        // 端口可能已关闭。
      }
    }
    level.value = 0
  }

  function resume(): void {
    if (state.value !== 'paused') return
    const current = session
    if (!current) {
      state.value = 'stopped'
      return
    }
    state.value = 'recording'
    if (current.workletNode) {
      try {
        current.workletNode.port.postMessage({ type: 'gate', open: true })
      } catch {
        // 端口可能已关闭。
      }
    }
    if (
      current.ctx.state === 'suspended' &&
      typeof current.ctx.resume === 'function'
    ) {
      void current.ctx.resume().catch(() => {
        // 恢复失败时由用户手动停止。
      })
    }
  }

  function discard(): void {
    attemptGeneration += 1
    if (calibration) {
      calibration.cancel()
      calibration = null
    }
    const current = session
    session = null
    if (current) detachAndStopSession(current)
    stopPromise = null
    autoStopTask = null
    elapsedMs.value = 0
    level.value = 0
    peaks.value = []
    error.value = null
    state.value = 'idle'
  }

  async function start(): Promise<boolean> {
    if (
      state.value === 'requesting' ||
      state.value === 'recording' ||
      state.value === 'paused'
    ) {
      return false
    }
    error.value = null
    const support = checkRecordingSupport()
    if (support) {
      reportError(support)
      return false
    }
    if (calibration) {
      calibration.cancel()
      calibration = null
    }
    if (session) {
      const leftover = session
      session = null
      detachAndStopSession(leftover)
    }
    attemptGeneration += 1
    const attempt = attemptGeneration
    state.value = 'requesting'

    let stream: MediaStream | null = null
    let ctx: AudioContext | null = null
    let handles: CaptureHandles | null = null
    let created: CaptureSession | null = null
    try {
      stream = await requestStream('record')
      if (attempt !== attemptGeneration) {
        stopStream(stream)
        return false
      }
      const detectedDeviceId = readDeviceId(stream.getAudioTracks()[0] ?? null)
      ctx = createRecordingAudioContext()
      if (ctx.state === 'suspended') await ctx.resume()
      if (attempt !== attemptGeneration) {
        stopStream(stream)
        void closeAudioContext(ctx)
        return false
      }
      const sampleRate =
        ctx.sampleRate > 0 ? ctx.sampleRate : RECORDING_SAMPLE_RATE
      const source = ctx.createMediaStreamSource(stream)
      handles = await createCaptureNode(ctx, (samples) => {
        if (created && session === created) handlePcm(created, samples)
      })
      if (attempt !== attemptGeneration) {
        releaseHandles(handles)
        stopStream(stream)
        void closeAudioContext(ctx)
        return false
      }
      if (!handles) {
        throw createRecordingError(
          'unsupported',
          '当前浏览器不支持音频采集，无法开始录音。',
        )
      }
      const captureHandles = handles
      const sink = ctx.createGain()
      sink.gain.value = 0
      captureHandles.input.connect(sink)
      sink.connect(ctx.destination)

      const configuredMaxDuration =
        typeof options.maxDurationMs === 'number' &&
        Number.isFinite(options.maxDurationMs) &&
        options.maxDurationMs > 0
          ? options.maxDurationMs
          : DEFAULT_MAX_DURATION_MS
      const current: CaptureSession = {
        stream,
        ctx,
        source,
        sink,
        input: captureHandles.input,
        workletNode: captureHandles.workletNode,
        scriptNode: captureHandles.scriptNode,
        workletUrl: captureHandles.workletUrl,
        sampleRate,
        chunks: [],
        frames: 0,
        maxFrames: Math.max(
          1,
          Math.round((configuredMaxDuration * sampleRate) / 1000),
        ),
        bucketFrames: Math.max(
          1,
          Math.round((sampleRate * PEAK_BUCKET_MS) / 1000),
        ),
        bucketPeak: 0,
        bucketFill: 0,
        firstFrameReported: false,
      }
      created = current
      peaks.value = []
      elapsedMs.value = 0
      level.value = 0
      autoStopTask = null
      session = current
      state.value = 'recording'
      source.connect(captureHandles.input)
      deviceId.value = detectedDeviceId
      return true
    } catch (startError) {
      if (attempt === attemptGeneration) {
        if (session) {
          const failed = session
          session = null
          detachAndStopSession(failed)
        } else {
          releaseHandles(handles)
          if (stream) stopStream(stream)
          void closeAudioContext(ctx)
        }
        state.value = 'idle'
        elapsedMs.value = 0
        level.value = 0
        reportError(mapRecorderError(startError))
      } else {
        releaseHandles(handles)
        if (stream) stopStream(stream)
        void closeAudioContext(ctx)
      }
      return false
    }
  }

  async function calibrate(): Promise<number | null> {
    if (
      state.value === 'requesting' ||
      state.value === 'recording' ||
      state.value === 'paused'
    ) {
      return null
    }
    error.value = null
    const support = checkRecordingSupport()
    if (support) {
      reportError(support)
      return null
    }
    if (calibration) {
      calibration.cancel()
      calibration = null
    }

    const handle: CalibrationHandle = {
      cancelled: false,
      wake: null,
      release: null,
      cancel() {
        handle.cancelled = true
        handle.release?.()
        handle.wake?.()
      },
    }
    calibration = handle

    let stream: MediaStream | null = null
    let ctx: AudioContext | null = null
    let source: MediaStreamAudioSourceNode | null = null
    let sink: GainNode | null = null
    let capture: CaptureHandles | null = null

    const release = (): void => {
      if (capture) {
        releaseHandles(capture)
        capture = null
      }
      if (source) {
        try {
          source.disconnect()
        } catch {
          // 已断开。
        }
        source = null
      }
      if (sink) {
        try {
          sink.disconnect()
        } catch {
          // 已断开。
        }
        sink = null
      }
      if (stream) {
        stopStream(stream)
        stream = null
      }
      if (ctx) {
        const closing = ctx
        ctx = null
        void closeAudioContext(closing)
      }
    }
    handle.release = release

    try {
      stream = await requestStream('calibrate')
      if (handle.cancelled) {
        release()
        return null
      }
      const detectedDeviceId = readDeviceId(stream.getAudioTracks()[0] ?? null)
      const clock = createRecordingAudioContext()
      ctx = clock
      if (clock.state === 'suspended') await clock.resume()
      if (handle.cancelled) {
        release()
        return null
      }
      const captureRate =
        clock.sampleRate > 0 ? clock.sampleRate : RECORDING_SAMPLE_RATE
      const chunks: Float32Array[] = []
      source = clock.createMediaStreamSource(stream)
      const createdCapture = await createCaptureNode(clock, (samples) => {
        if (!handle.cancelled) chunks.push(samples)
      })
      if (handle.cancelled) {
        releaseHandles(createdCapture)
        release()
        return null
      }
      if (!createdCapture) {
        throw createRecordingError(
          'unsupported',
          '当前浏览器不支持音频采集，无法校准录音延迟。',
        )
      }
      capture = createdCapture
      const activeCapture = createdCapture
      const captureSink = clock.createGain()
      sink = captureSink
      captureSink.gain.value = 0
      activeCapture.input.connect(captureSink)
      captureSink.connect(clock.destination)
      if (clock.state === 'suspended') await clock.resume()
      if (handle.cancelled) {
        release()
        return null
      }

      const t0 = clock.currentTime
      source.connect(activeCapture.input)

      const scheduledOffsetsMs: number[] = []
      const beepDurationSeconds = CALIBRATION_BEEP_DURATION_MS / 1000
      for (let index = 0; index < CALIBRATION_BEEP_COUNT; index += 1) {
        const startTime =
          t0 + (CALIBRATION_LEAD_MS + index * CALIBRATION_BEEP_SPACING_MS) / 1000
        scheduledOffsetsMs.push((startTime - t0) * 1000)
        const oscillator = clock.createOscillator()
        const envelope = clock.createGain()
        oscillator.type = 'sine'
        oscillator.frequency.setValueAtTime(
          CALIBRATION_BEEP_FREQUENCY_HZ,
          startTime,
        )
        envelope.gain.setValueAtTime(0, startTime)
        envelope.gain.linearRampToValueAtTime(
          CALIBRATION_BEEP_GAIN,
          startTime + 0.004,
        )
        envelope.gain.setValueAtTime(
          CALIBRATION_BEEP_GAIN,
          startTime + beepDurationSeconds - 0.004,
        )
        envelope.gain.linearRampToValueAtTime(
          0,
          startTime + beepDurationSeconds,
        )
        oscillator.connect(envelope)
        envelope.connect(clock.destination)
        oscillator.onended = () => {
          try {
            oscillator.disconnect()
          } catch {
            // 已断开。
          }
          try {
            envelope.disconnect()
          } catch {
            // 已断开。
          }
        }
        oscillator.start(startTime)
        oscillator.stop(startTime + beepDurationSeconds + 0.02)
      }

      const totalWaitMs =
        CALIBRATION_LEAD_MS +
        (CALIBRATION_BEEP_COUNT - 1) * CALIBRATION_BEEP_SPACING_MS +
        CALIBRATION_BEEP_DURATION_MS +
        CALIBRATION_TAIL_MS
      await new Promise<void>((resolve) => {
        let settled = false
        let timer: ReturnType<typeof setTimeout> | null = null
        const finish = (): void => {
          if (settled) return
          settled = true
          if (timer !== null) {
            clearTimeout(timer)
            timer = null
          }
          resolve()
        }
        timer = setTimeout(finish, Math.ceil(totalWaitMs))
        handle.wake = finish
      })
      handle.wake = null

      if (handle.cancelled) {
        release()
        return null
      }
      release()
      if (calibration === handle) calibration = null

      const raw = concatFloat32(chunks)
      let samples = raw
      if (captureRate !== RECORDING_SAMPLE_RATE) {
        samples = await resampleToTarget(
          raw,
          captureRate,
          RECORDING_SAMPLE_RATE,
        )
      }
      if (handle.cancelled) return null
      const measured = measureLoopLatencyMs(
        samples,
        RECORDING_SAMPLE_RATE,
        scheduledOffsetsMs,
        CALIBRATION_BEEP_DURATION_MS,
        CALIBRATION_SEARCH_WINDOW_MS,
      )
      if (measured === null || !Number.isFinite(measured)) {
        reportError(
          createRecordingError(
            'unknown',
            '未能检测到校准提示音，请检查扬声器音量与麦克风后重试。',
          ),
        )
        return null
      }
      const latencyMs = clampLatencyMs(measured)
      storeLatencyMs(detectedDeviceId, RECORDING_SAMPLE_RATE, latencyMs)
      if (detectedDeviceId) deviceId.value = detectedDeviceId
      return latencyMs
    } catch (calibrationError) {
      if (calibration === handle) calibration = null
      release()
      if (!handle.cancelled) {
        reportError(mapRecorderError(calibrationError))
      }
      return null
    }
  }

  return {
    state,
    elapsedMs,
    level,
    peaks,
    error,
    deviceId,
    canRecord,
    start,
    pause,
    resume,
    stop,
    discard,
    calibrate,
  }
}
