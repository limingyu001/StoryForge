import { RECORDING_SAMPLE_RATE } from '@/utils/wav'

export type RecordingErrorCode =
  | 'insecure'
  | 'unsupported'
  | 'denied'
  | 'no-device'
  | 'busy'
  | 'unknown'

export interface RecordingError {
  code: RecordingErrorCode
  message: string
}

export interface RecordingPlacement {
  timelineStartMs: number
  trimHeadMs: number
}

export const LATENCY_MIN_MS = 0
export const LATENCY_MAX_MS = 500
export const LATENCY_STORAGE_PREFIX = 'storyforge.recording.latency.'
export const DEFAULT_PEAK_BUCKET_MS = 20
export const DEFAULT_BEEP_DURATION_MS = 80
export const DEFAULT_BEEP_SEARCH_WINDOW_MS = 400

const RECORDING_ERROR_MESSAGES: Record<RecordingErrorCode, string> = {
  insecure:
    '当前不是 HTTPS/localhost 安全环境，浏览器禁止使用麦克风，请改用 HTTPS 或 localhost 访问后重试。',
  unsupported:
    '当前浏览器不支持所需的音频录制能力，请使用最新版 Chrome、Edge 或 Firefox 后重试。',
  denied: '未获得麦克风权限，请在浏览器地址栏的站点设置中允许麦克风后重试。',
  'no-device': '未检测到麦克风设备，请连接麦克风后重试。',
  busy: '麦克风被其他程序占用或无法启动，请关闭占用麦克风的程序后重试。',
  unknown: '录音失败，请检查麦克风设备与浏览器设置后重试。',
}

const RECORDING_ERROR_CODES: ReadonlyArray<RecordingErrorCode> = [
  'insecure',
  'unsupported',
  'denied',
  'no-device',
  'busy',
  'unknown',
]

const BEEP_DETECT_HOP_MS = 2
const BEEP_MIN_RMS = 0.01
const BEEP_ONSET_RATIO = 0.25

export function createRecordingError(
  code: RecordingErrorCode,
  message?: string,
): RecordingError {
  return { code, message: message ?? RECORDING_ERROR_MESSAGES[code] }
}

function isRecordingError(value: unknown): value is RecordingError {
  if (typeof value !== 'object' || value === null) return false
  const candidate = value as { code?: unknown; message?: unknown }
  return (
    typeof candidate.message === 'string' &&
    typeof candidate.code === 'string' &&
    RECORDING_ERROR_CODES.includes(candidate.code as RecordingErrorCode)
  )
}

function readErrorName(error: unknown): string {
  if (typeof error !== 'object' || error === null) return ''
  const name = (error as { name?: unknown }).name
  return typeof name === 'string' ? name : ''
}

function readErrorMessage(error: unknown): string {
  if (typeof error === 'string') return error
  if (typeof error !== 'object' || error === null) return ''
  const message = (error as { message?: unknown }).message
  return typeof message === 'string' ? message : ''
}

function hasAudioContextConstructor(): boolean {
  const scope = globalThis as unknown as {
    AudioContext?: unknown
    webkitAudioContext?: unknown
  }
  return (
    typeof scope.AudioContext === 'function' ||
    typeof scope.webkitAudioContext === 'function'
  )
}

/**
 * 检查浏览器是否具备录音条件。
 * 非安全上下文/缺少 navigator.mediaDevices 优先返回 insecure；
 * 缺少 Web Audio 支持时返回 unsupported。
 */
export function checkRecordingSupport(): RecordingError | null {
  if (typeof window === 'undefined' || typeof navigator === 'undefined') {
    return createRecordingError('insecure')
  }
  if (window.isSecureContext === false) {
    return createRecordingError('insecure')
  }
  const mediaDevices = navigator.mediaDevices
  if (!mediaDevices || typeof mediaDevices.getUserMedia !== 'function') {
    return createRecordingError('insecure')
  }
  if (!hasAudioContextConstructor()) {
    return createRecordingError('unsupported')
  }
  return null
}

/** 把 getUserMedia / AudioContext / 采集管线抛出的错误映射为明确的中文提示。 */
export function mapRecorderError(error: unknown): RecordingError {
  if (isRecordingError(error)) return error
  const name = readErrorName(error)
  switch (name) {
    case 'NotAllowedError':
    case 'PermissionDeniedError':
      return createRecordingError('denied')
    case 'NotFoundError':
    case 'DevicesNotFoundError':
      return createRecordingError('no-device')
    case 'NotReadableError':
    case 'TrackStartError':
      return createRecordingError('busy')
    case 'OverconstrainedError':
    case 'ConstraintNotSatisfiedError':
      return createRecordingError(
        'no-device',
        '麦克风设备不支持请求的录音参数，请更换麦克风后重试。',
      )
    case 'SecurityError':
      return createRecordingError(
        'insecure',
        '浏览器安全策略阻止了麦克风访问，请确认站点为 HTTPS/localhost 且未被策略禁用麦克风后重试。',
      )
    case 'AbortError':
      return createRecordingError(
        'unknown',
        '麦克风启动被中断，请检查设备连接后重试。',
      )
    case 'NotSupportedError':
      return createRecordingError('unsupported')
    case 'TypeError':
      return createRecordingError(
        'unknown',
        '录音参数不被当前浏览器支持，请更新浏览器后重试。',
      )
    default: {
      const detail = readErrorMessage(error) || name
      return createRecordingError(
        'unknown',
        detail ? `录音失败：${detail}` : RECORDING_ERROR_MESSAGES.unknown,
      )
    }
  }
}

/**
 * 由锚点播放头（毫秒）与总延迟（毫秒）计算录音在时间线上的落点。
 * 录音头部早于 0 的部分需要裁掉。
 */
export function computeRecordingPlacement(
  anchorPlayheadMs: number,
  latencyMs: number,
): RecordingPlacement {
  const anchor = Number.isFinite(anchorPlayheadMs) ? anchorPlayheadMs : 0
  const latency = Number.isFinite(latencyMs) ? latencyMs : 0
  const raw = anchor - latency
  if (raw >= 0) {
    return { timelineStartMs: Math.round(raw), trimHeadMs: 0 }
  }
  return { timelineStartMs: 0, trimHeadMs: Math.round(-raw) }
}

/** 按时间桶取峰值（0..1），用于滚动波形与停止后的预览波形。 */
export function computePeakBuckets(
  samples: Float32Array,
  sampleRate: number,
  bucketMs: number = DEFAULT_PEAK_BUCKET_MS,
): number[] {
  if (samples.length === 0) return []
  const rate =
    Number.isFinite(sampleRate) && sampleRate > 0
      ? sampleRate
      : RECORDING_SAMPLE_RATE
  const durationMs =
    Number.isFinite(bucketMs) && bucketMs > 0 ? bucketMs : DEFAULT_PEAK_BUCKET_MS
  const bucketFrames = Math.max(1, Math.round((rate * durationMs) / 1000))
  const buckets: number[] = []
  for (let start = 0; start < samples.length; start += bucketFrames) {
    const end = Math.min(samples.length, start + bucketFrames)
    let peak = 0
    for (let index = start; index < end; index += 1) {
      const value = Math.abs(samples[index])
      if (value > peak) peak = value
    }
    buckets.push(peak > 1 ? 1 : peak)
  }
  return buckets
}

/** 计算一块 PCM 的归一化 RMS 电平（0..1）。 */
export function rmsLevel(samples: Float32Array): number {
  if (samples.length === 0) return 0
  let sum = 0
  for (let index = 0; index < samples.length; index += 1) {
    const value = samples[index]
    if (Number.isFinite(value)) sum += value * value
  }
  const rms = Math.sqrt(sum / samples.length)
  if (!Number.isFinite(rms) || rms <= 0) return 0
  return rms > 1 ? 1 : rms
}

/** RMS 线性电平转 dBFS（0 → -Infinity，1 → 0）。 */
export function rmsToDbFs(level: number): number {
  if (!Number.isFinite(level) || level <= 0) return -Infinity
  return 20 * Math.log10(level > 1 ? 1 : level)
}

/**
 * 在采到的 PCM 中按预定偏移找每声 beep 的实际起始点，
 * 返回 mean(arrivalMs - scheduledOffsetMs)。没有任何可检测 beep 时返回 null。
 */
export function measureLoopLatencyMs(
  samples: Float32Array,
  sampleRate: number,
  beepOffsetsMs: number[],
  beepDurationMs: number = DEFAULT_BEEP_DURATION_MS,
  searchWindowMs: number = DEFAULT_BEEP_SEARCH_WINDOW_MS,
): number | null {
  if (
    samples.length === 0 ||
    !Number.isFinite(sampleRate) ||
    sampleRate <= 0 ||
    beepOffsetsMs.length === 0
  ) {
    return null
  }
  const hopSamples = Math.max(
    1,
    Math.round((sampleRate * BEEP_DETECT_HOP_MS) / 1000),
  )
  const windowDurationMs =
    Number.isFinite(searchWindowMs) && searchWindowMs > 0
      ? searchWindowMs
      : DEFAULT_BEEP_SEARCH_WINDOW_MS
  const windowSamples = Math.max(
    hopSamples,
    Math.round((sampleRate * windowDurationMs) / 1000),
  )
  const beepDuration =
    Number.isFinite(beepDurationMs) && beepDurationMs > 0
      ? beepDurationMs
      : DEFAULT_BEEP_DURATION_MS
  const sustainSamples = Math.max(
    hopSamples,
    Math.round((sampleRate * beepDuration) / 1000),
  )

  const latencies: number[] = []
  for (const offsetMs of beepOffsetsMs) {
    if (!Number.isFinite(offsetMs) || offsetMs < 0) continue
    const windowStart = Math.round((offsetMs * sampleRate) / 1000)
    if (windowStart >= samples.length) continue
    const windowEnd = Math.min(samples.length, windowStart + windowSamples)
    const frameCount = Math.floor((windowEnd - windowStart) / hopSamples)
    if (frameCount < 1) continue

    const frameRms = new Float32Array(frameCount)
    let peakRms = 0
    for (let frame = 0; frame < frameCount; frame += 1) {
      const start = windowStart + frame * hopSamples
      let sum = 0
      for (let index = start; index < start + hopSamples; index += 1) {
        const value = samples[index]
        if (Number.isFinite(value)) sum += value * value
      }
      const rms = Math.sqrt(sum / hopSamples)
      frameRms[frame] = rms
      if (rms > peakRms) peakRms = rms
    }
    if (peakRms < BEEP_MIN_RMS) continue

    const threshold = Math.max(BEEP_MIN_RMS, peakRms * BEEP_ONSET_RATIO)
    let onsetFrame = -1
    for (let frame = 0; frame < frameCount; frame += 1) {
      if (frameRms[frame] < threshold) continue
      const candidateStart = windowStart + frame * hopSamples
      const sustainEnd = Math.min(windowEnd, candidateStart + sustainSamples)
      let sustainSum = 0
      let sustainCount = 0
      for (let index = candidateStart; index < sustainEnd; index += 1) {
        const value = samples[index]
        if (Number.isFinite(value)) sustainSum += value * value
        sustainCount += 1
      }
      const sustainRms =
        sustainCount > 0 ? Math.sqrt(sustainSum / sustainCount) : 0
      if (sustainRms >= threshold * 0.5) {
        onsetFrame = frame
        break
      }
    }
    if (onsetFrame < 0) continue

    const frameStart = windowStart + onsetFrame * hopSamples
    const frameEnd = Math.min(windowEnd, frameStart + hopSamples)
    let onsetSample = frameStart
    const sampleThreshold = threshold * 0.5
    for (let index = frameStart; index < frameEnd; index += 1) {
      if (Math.abs(samples[index]) >= sampleThreshold) {
        onsetSample = index
        break
      }
    }
    const arrivalMs = (onsetSample / sampleRate) * 1000
    latencies.push(arrivalMs - offsetMs)
  }

  if (latencies.length === 0) return null
  const total = latencies.reduce((sum, value) => sum + value, 0)
  return total / latencies.length
}

/** 把延迟补偿值夹到 0..500ms；NaN 按 0 处理。 */
export function clampLatencyMs(ms: number): number {
  if (Number.isNaN(ms)) return LATENCY_MIN_MS
  return Math.min(LATENCY_MAX_MS, Math.max(LATENCY_MIN_MS, ms))
}

/** 默认延迟估计：(baseLatency + outputLatency) * 1000，缺值取 0。 */
export function estimateLatencyMs(
  ctx: { baseLatency?: number; outputLatency?: number } | null | undefined,
): number {
  if (!ctx) return 0
  const base =
    typeof ctx.baseLatency === 'number' && Number.isFinite(ctx.baseLatency)
      ? ctx.baseLatency
      : 0
  const output =
    typeof ctx.outputLatency === 'number' && Number.isFinite(ctx.outputLatency)
      ? ctx.outputLatency
      : 0
  const total = (base + output) * 1000
  return total > 0 ? total : 0
}

function latencyStorageKey(deviceId: string | null, sampleRate: number): string {
  const device =
    typeof deviceId === 'string' && deviceId.trim().length > 0
      ? deviceId.trim()
      : 'default'
  const rate =
    Number.isFinite(sampleRate) && sampleRate > 0
      ? Math.round(sampleRate)
      : RECORDING_SAMPLE_RATE
  return `${LATENCY_STORAGE_PREFIX}${device}.${rate}`
}

/** 读取按 deviceId + 采样率存储的延迟补偿值；无记录或不可用时返回 null。 */
export function readStoredLatencyMs(
  deviceId: string | null,
  sampleRate: number,
): number | null {
  try {
    const raw = globalThis.localStorage?.getItem(
      latencyStorageKey(deviceId, sampleRate),
    )
    if (raw === null || raw === undefined || raw === '') return null
    const parsed = Number(raw)
    if (!Number.isFinite(parsed)) return null
    return clampLatencyMs(parsed)
  } catch {
    return null
  }
}

/** 写入按 deviceId + 采样率存储的延迟补偿值（自动 clamp）；写入失败静默忽略。 */
export function storeLatencyMs(
  deviceId: string | null,
  sampleRate: number,
  ms: number,
): void {
  if (!Number.isFinite(ms)) return
  try {
    globalThis.localStorage?.setItem(
      latencyStorageKey(deviceId, sampleRate),
      String(clampLatencyMs(ms)),
    )
  } catch {
    // localStorage 不可用（隐私模式/配额已满）时忽略，校准值仅在本次会话生效。
  }
}
