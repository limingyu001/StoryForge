import { afterEach, describe, expect, it, vi } from 'vitest'

import {
  LATENCY_MAX_MS,
  LATENCY_MIN_MS,
  LATENCY_STORAGE_PREFIX,
  checkRecordingSupport,
  clampLatencyMs,
  computePeakBuckets,
  computeRecordingPlacement,
  estimateLatencyMs,
  mapRecorderError,
  measureLoopLatencyMs,
  readStoredLatencyMs,
  rmsLevel,
  rmsToDbFs,
  storeLatencyMs,
} from '@/utils/recording'

function createMemoryStorage(): Storage {
  const data = new Map<string, string>()
  return {
    get length() {
      return data.size
    },
    clear() {
      data.clear()
    },
    getItem(key: string) {
      return data.has(key) ? (data.get(key) as string) : null
    },
    key(index: number) {
      return Array.from(data.keys())[index] ?? null
    },
    removeItem(key: string) {
      data.delete(key)
    },
    setItem(key: string, value: string) {
      data.set(key, String(value))
    },
  }
}

function injectBeeps(
  totalMs: number,
  beeps: Array<{ offsetMs: number; latencyMs: number }>,
  options: {
    sampleRate?: number
    amplitude?: number
    frequency?: number
    beepDurationMs?: number
  } = {},
): Float32Array {
  const sampleRate = options.sampleRate ?? 48000
  const amplitude = options.amplitude ?? 0.5
  const frequency = options.frequency ?? 1000
  const beepDurationMs = options.beepDurationMs ?? 80
  const samples = new Float32Array(
    Math.round((totalMs * sampleRate) / 1000),
  )
  for (const beep of beeps) {
    const startSample = Math.round(
      ((beep.offsetMs + beep.latencyMs) * sampleRate) / 1000,
    )
    const endSample = Math.min(
      samples.length,
      startSample + Math.round((beepDurationMs * sampleRate) / 1000),
    )
    for (let index = Math.max(0, startSample); index < endSample; index += 1) {
      const t = (index - startSample) / sampleRate
      samples[index] += amplitude * Math.sin(2 * Math.PI * frequency * t)
    }
  }
  return samples
}

describe('computeRecordingPlacement', () => {
  it('places the take after the anchor when latency fits inside the playhead', () => {
    expect(computeRecordingPlacement(5000, 120)).toEqual({
      timelineStartMs: 4880,
      trimHeadMs: 0,
    })
    expect(computeRecordingPlacement(1000, 0)).toEqual({
      timelineStartMs: 1000,
      trimHeadMs: 0,
    })
  })

  it('clamps to zero and trims the head when latency exceeds the anchor', () => {
    expect(computeRecordingPlacement(100, 120)).toEqual({
      timelineStartMs: 0,
      trimHeadMs: 20,
    })
    expect(computeRecordingPlacement(0, 85.4)).toEqual({
      timelineStartMs: 0,
      trimHeadMs: 85,
    })
  })

  it('rounds fractional milliseconds and handles exact boundaries', () => {
    expect(computeRecordingPlacement(100, 100)).toEqual({
      timelineStartMs: 0,
      trimHeadMs: 0,
    })
    expect(computeRecordingPlacement(1000.4, 100.6)).toEqual({
      timelineStartMs: 900,
      trimHeadMs: 0,
    })
    expect(computeRecordingPlacement(50, 123.6)).toEqual({
      timelineStartMs: 0,
      trimHeadMs: 74,
    })
    expect(computeRecordingPlacement(Number.NaN, 10)).toEqual({
      timelineStartMs: 0,
      trimHeadMs: 10,
    })
    expect(computeRecordingPlacement(300, Number.NaN)).toEqual({
      timelineStartMs: 300,
      trimHeadMs: 0,
    })
  })
})

describe('computePeakBuckets', () => {
  it('returns 20ms buckets at 48k with absolute peak values', () => {
    const samples = new Float32Array(960 * 2 + 480)
    samples[0] = 0.2
    samples[959] = -0.8
    samples[960 + 40] = 1.5
    samples[960 + 700] = -0.3
    const buckets = computePeakBuckets(samples, 48000)
    expect(buckets.length).toBe(3)
    expect(buckets[0]).toBeCloseTo(0.8, 5)
    expect(buckets[1]).toBe(1)
    expect(buckets[2]).toBe(0)
  })

  it('supports custom bucket sizes and empty input', () => {
    expect(computePeakBuckets(new Float32Array(0), 48000)).toEqual([])
    const samples = new Float32Array(48000 * 0.2)
    samples[100] = -0.5
    samples[2400 + 10] = 0.25
    const buckets = computePeakBuckets(samples, 48000, 10)
    expect(buckets.length).toBe(20)
    expect(buckets[0]).toBeCloseTo(0.5, 5)
    expect(buckets[5]).toBeCloseTo(0.25, 5)
    expect(buckets[1]).toBe(0)
  })

  it('handles partial trailing buckets', () => {
    const samples = new Float32Array(100)
    samples[99] = 0.4
    expect(computePeakBuckets(samples, 48000).length).toBe(1)
    expect(computePeakBuckets(samples, 48000)[0]).toBeCloseTo(0.4, 5)
  })
})

describe('rmsLevel and rmsToDbFs', () => {
  it('computes normalized RMS for silence, constants and sines', () => {
    expect(rmsLevel(new Float32Array(0))).toBe(0)
    expect(rmsLevel(new Float32Array(128))).toBe(0)
    const constant = new Float32Array(256).fill(0.5)
    expect(rmsLevel(constant)).toBeCloseTo(0.5, 6)
    const sine = new Float32Array(4800)
    for (let index = 0; index < sine.length; index += 1) {
      sine[index] = Math.sin((2 * Math.PI * 1000 * index) / 48000)
    }
    expect(rmsLevel(sine)).toBeCloseTo(Math.SQRT1_2, 2)
  })

  it('clamps over-range levels and ignores invalid samples', () => {
    const loud = new Float32Array(64).fill(2)
    expect(rmsLevel(loud)).toBe(1)
    const invalid = new Float32Array([Number.NaN, Number.NaN])
    expect(rmsLevel(invalid)).toBe(0)
  })

  it('converts levels to dBFS', () => {
    expect(rmsToDbFs(1)).toBe(0)
    expect(rmsToDbFs(0.5)).toBeCloseTo(-6.0206, 3)
    expect(rmsToDbFs(0)).toBe(-Infinity)
    expect(rmsToDbFs(-1)).toBe(-Infinity)
    expect(rmsToDbFs(Number.NaN)).toBe(-Infinity)
  })
})

describe('measureLoopLatencyMs', () => {
  const offsets = [300, 1000, 1700]

  it('measures a constant injected latency across three beeps', () => {
    const samples = injectBeeps(
      2300,
      offsets.map((offsetMs) => ({ offsetMs, latencyMs: 65 })),
    )
    const measured = measureLoopLatencyMs(samples, 48000, offsets)
    expect(measured).not.toBeNull()
    expect(measured as number).toBeGreaterThan(63.5)
    expect(measured as number).toBeLessThan(66.5)
  })

  it('returns the mean of per-beep latencies', () => {
    const samples = injectBeeps(2300, [
      { offsetMs: 300, latencyMs: 40 },
      { offsetMs: 1000, latencyMs: 50 },
      { offsetMs: 1700, latencyMs: 60 },
    ])
    const measured = measureLoopLatencyMs(samples, 48000, offsets)
    expect(measured).not.toBeNull()
    expect(measured as number).toBeGreaterThan(48.5)
    expect(measured as number).toBeLessThan(51.5)
  })

  it('resolves sub-hop onsets within a millisecond', () => {
    const samples = injectBeeps(2300, [
      { offsetMs: 300, latencyMs: 43.3 },
      { offsetMs: 1000, latencyMs: 43.3 },
      { offsetMs: 1700, latencyMs: 43.3 },
    ])
    const measured = measureLoopLatencyMs(samples, 48000, offsets)
    expect(measured).not.toBeNull()
    expect(measured as number).toBeGreaterThan(42)
    expect(measured as number).toBeLessThan(44.5)
  })

  it('works with a zero latency beep right at the scheduled offset', () => {
    const samples = injectBeeps(2300, [
      { offsetMs: 300, latencyMs: 0 },
      { offsetMs: 1000, latencyMs: 0 },
      { offsetMs: 1700, latencyMs: 0 },
    ])
    const measured = measureLoopLatencyMs(samples, 48000, offsets)
    expect(measured).not.toBeNull()
    expect(measured as number).toBeGreaterThan(-0.5)
    expect(measured as number).toBeLessThan(1.5)
  })

  it('returns null when no beep is present', () => {
    const silence = new Float32Array(48000 * 2)
    expect(measureLoopLatencyMs(silence, 48000, offsets)).toBeNull()
    expect(measureLoopLatencyMs(new Float32Array(0), 48000, offsets)).toBeNull()
    const samples = injectBeeps(2300, [{ offsetMs: 300, latencyMs: 65 }])
    expect(
      measureLoopLatencyMs(samples, 48000, []),
    ).toBeNull()
  })

  it('averages only the beeps that are actually detected', () => {
    const samples = injectBeeps(2300, [
      { offsetMs: 300, latencyMs: 52 },
      { offsetMs: 1700, latencyMs: 52 },
    ])
    const measured = measureLoopLatencyMs(samples, 48000, offsets)
    expect(measured).not.toBeNull()
    expect(measured as number).toBeGreaterThan(50.5)
    expect(measured as number).toBeLessThan(53.5)
  })
})

describe('latency helpers', () => {
  it('clamps latency compensation into 0..500ms', () => {
    expect(clampLatencyMs(-10)).toBe(LATENCY_MIN_MS)
    expect(clampLatencyMs(0)).toBe(0)
    expect(clampLatencyMs(123.4)).toBeCloseTo(123.4, 6)
    expect(clampLatencyMs(500)).toBe(LATENCY_MAX_MS)
    expect(clampLatencyMs(800)).toBe(500)
    expect(clampLatencyMs(Number.NaN)).toBe(0)
    expect(clampLatencyMs(Number.POSITIVE_INFINITY)).toBe(500)
  })

  it('estimates latency from AudioContext timing fields', () => {
    expect(estimateLatencyMs(null)).toBe(0)
    expect(estimateLatencyMs(undefined)).toBe(0)
    expect(estimateLatencyMs({})).toBe(0)
    expect(estimateLatencyMs({ baseLatency: 0.01, outputLatency: 0.02 })).toBeCloseTo(30, 5)
    expect(estimateLatencyMs({ baseLatency: 0.005 })).toBeCloseTo(5, 5)
    expect(estimateLatencyMs({ outputLatency: 0.02 })).toBeCloseTo(20, 5)
    expect(estimateLatencyMs({ baseLatency: Number.NaN })).toBe(0)
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('stores and reads latency per deviceId and sample rate', () => {
    const storage = createMemoryStorage()
    vi.stubGlobal('localStorage', storage)
    expect(readStoredLatencyMs('mic-1', 48000)).toBeNull()
    storeLatencyMs('mic-1', 48000, 120)
    expect(readStoredLatencyMs('mic-1', 48000)).toBe(120)
    expect(
      storage.getItem(`${LATENCY_STORAGE_PREFIX}mic-1.48000`),
    ).toBe('120')
    expect(readStoredLatencyMs('mic-1', 44100)).toBeNull()
    storeLatencyMs('mic-1', 44100, 80)
    expect(readStoredLatencyMs('mic-1', 44100)).toBe(80)
    expect(readStoredLatencyMs('mic-2', 48000)).toBeNull()
  })

  it('clamps stored values and falls back to the default device key', () => {
    const storage = createMemoryStorage()
    vi.stubGlobal('localStorage', storage)
    storeLatencyMs('mic-1', 48000, 9000)
    expect(readStoredLatencyMs('mic-1', 48000)).toBe(500)
    storeLatencyMs(null, 48000, -30)
    expect(readStoredLatencyMs(null, 48000)).toBe(0)
    expect(
      storage.getItem(`${LATENCY_STORAGE_PREFIX}default.48000`),
    ).toBe('0')
    storage.setItem(`${LATENCY_STORAGE_PREFIX}broken.48000`, 'abc')
    expect(readStoredLatencyMs('broken', 48000)).toBeNull()
    storeLatencyMs('mic-1', 48000, Number.NaN)
    expect(readStoredLatencyMs('mic-1', 48000)).toBe(500)
  })

  it('never throws when localStorage is unavailable or broken', () => {
    vi.stubGlobal('localStorage', undefined)
    expect(() => storeLatencyMs('mic-1', 48000, 100)).not.toThrow()
    expect(readStoredLatencyMs('mic-1', 48000)).toBeNull()

    vi.stubGlobal('localStorage', {
      getItem() {
        throw new Error('blocked')
      },
      setItem() {
        throw new Error('blocked')
      },
    })
    expect(() => storeLatencyMs('mic-1', 48000, 100)).not.toThrow()
    expect(readStoredLatencyMs('mic-1', 48000)).toBeNull()
  })
})

describe('recording support and error mapping', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('reports insecure when browser globals are missing (Node)', () => {
    const error = checkRecordingSupport()
    expect(error).not.toBeNull()
    expect(error?.code).toBe('insecure')
    expect(error?.message).toContain('HTTPS')
    expect(error?.message).toContain('localhost')
    expect(error?.message).toContain('麦克风')
  })

  it('reports insecure for non-secure contexts and missing mediaDevices', () => {
    vi.stubGlobal('window', { isSecureContext: false })
    vi.stubGlobal('navigator', {
      mediaDevices: { getUserMedia: async () => null },
    })
    expect(checkRecordingSupport()?.code).toBe('insecure')

    vi.stubGlobal('window', { isSecureContext: true })
    vi.stubGlobal('navigator', {})
    expect(checkRecordingSupport()?.code).toBe('insecure')

    vi.stubGlobal('navigator', { mediaDevices: {} })
    expect(checkRecordingSupport()?.code).toBe('insecure')
  })

  it('reports unsupported when Web Audio is missing and null when all present', () => {
    vi.stubGlobal('window', { isSecureContext: true })
    vi.stubGlobal('navigator', {
      mediaDevices: { getUserMedia: async () => null },
    })
    expect(checkRecordingSupport()?.code).toBe('unsupported')

    class FakeAudioContext {}
    vi.stubGlobal('AudioContext', FakeAudioContext)
    expect(checkRecordingSupport()).toBeNull()
  })

  it('maps permission, device, busy, security and abort errors to Chinese messages', () => {
    const denied = mapRecorderError({ name: 'NotAllowedError' })
    expect(denied.code).toBe('denied')
    expect(denied.message).toContain('麦克风权限')
    expect(mapRecorderError({ name: 'PermissionDeniedError' }).code).toBe('denied')

    const noDevice = mapRecorderError({ name: 'NotFoundError' })
    expect(noDevice.code).toBe('no-device')
    expect(noDevice.message).toContain('未检测到麦克风')
    expect(mapRecorderError({ name: 'DevicesNotFoundError' }).code).toBe('no-device')

    const busy = mapRecorderError({ name: 'NotReadableError' })
    expect(busy.code).toBe('busy')
    expect(busy.message).toContain('占用')
    expect(mapRecorderError({ name: 'TrackStartError' }).code).toBe('busy')

    const security = mapRecorderError({ name: 'SecurityError' })
    expect(security.code).toBe('insecure')
    expect(security.message).toContain('安全策略')

    const abort = mapRecorderError({ name: 'AbortError' })
    expect(abort.code).toBe('unknown')
    expect(abort.message).toContain('中断')

    const unsupported = mapRecorderError({ name: 'NotSupportedError' })
    expect(unsupported.code).toBe('unsupported')
    expect(unsupported.message).toContain('浏览器')
  })

  it('passes through existing RecordingError objects and preserves unknown details', () => {
    const existing = { code: 'denied' as const, message: '自定义权限提示' }
    expect(mapRecorderError(existing)).toBe(existing)
    const unknown = mapRecorderError(new Error('boom'))
    expect(unknown.code).toBe('unknown')
    expect(unknown.message).toContain('boom')
    const empty = mapRecorderError(null)
    expect(empty.code).toBe('unknown')
    expect(empty.message.length).toBeGreaterThan(0)
  })
})
