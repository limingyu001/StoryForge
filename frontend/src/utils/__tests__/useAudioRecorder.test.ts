import { describe, expect, it, vi } from 'vitest'

import { useAudioRecorder } from '@/composables/useAudioRecorder'

describe('useAudioRecorder node-safety', () => {
  it('initializes without browser APIs and reports insecure support on start', async () => {
    const onError = vi.fn()
    const recorder = useAudioRecorder({ onError, maxDurationMs: 1000 })
    expect(recorder.state.value).toBe('idle')
    expect(recorder.elapsedMs.value).toBe(0)
    expect(recorder.level.value).toBe(0)
    expect(recorder.peaks.value).toEqual([])
    expect(recorder.error.value).toBeNull()
    expect(recorder.deviceId.value).toBeNull()
    expect(recorder.canRecord.value).toBe(false)

    const started = await recorder.start()
    expect(started).toBe(false)
    expect(recorder.state.value).toBe('idle')
    expect(recorder.error.value?.code).toBe('insecure')
    expect(recorder.error.value?.message).toContain('HTTPS')
    expect(onError).toHaveBeenCalledTimes(1)
    expect(recorder.canRecord.value).toBe(false)

    recorder.pause()
    recorder.resume()
    expect(recorder.state.value).toBe('idle')
    await expect(recorder.stop()).resolves.toBeNull()
    recorder.discard()
    expect(recorder.state.value).toBe('idle')
    expect(recorder.error.value).toBeNull()
    expect(recorder.elapsedMs.value).toBe(0)
    expect(recorder.peaks.value).toEqual([])
  })

  it('returns null from calibrate when recording support is unavailable', async () => {
    const onError = vi.fn()
    const recorder = useAudioRecorder({ onError })
    await expect(recorder.calibrate()).resolves.toBeNull()
    expect(recorder.error.value?.code).toBe('insecure')
    expect(onError).toHaveBeenCalledTimes(1)
  })
})
