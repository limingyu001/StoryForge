import { describe, expect, it } from 'vitest'

import { evaluateTextAnimation } from '@/utils/textAnimation'
import { fadeFactor, envelopeFactor, audioTimeGain } from '@/utils/audioEnvelope'
import {
  evaluateTransform,
  identityTransform,
  upsertKeyframe,
} from '@/utils/keyframes'
import type { EditingClipItem } from '@/types/editing'

describe('keyframe interpolation compatibility', () => {
  it('holds first/last keyframes and honors easing between them', () => {
    let transform = identityTransform()
    transform = upsertKeyframe(transform, 'opacity', 0, 0, 'linear')
    transform = upsertKeyframe(transform, 'opacity', 1000, 1, 'linear')
    expect(evaluateTransform(transform, -100).opacity).toBe(0)
    expect(evaluateTransform(transform, 500).opacity).toBeCloseTo(0.5, 6)
    expect(evaluateTransform(transform, 1500).opacity).toBe(1)
    expect(transform.x).toBe(0)
  })
})

describe('text animation compatibility', () => {
  const animation = {
    preset: 'slide_up' as const,
    in_ms: 500,
    out_ms: 500,
    distance_px: 20,
    easing: 'linear' as const,
  }

  it('applies entrance and exit progress from local time', () => {
    expect(evaluateTextAnimation(animation, 0, 2000)).toEqual({
      opacity: 0,
      offsetY: 20,
      scale: 1,
    })
    const midpoint = evaluateTextAnimation(animation, 250, 2000)
    expect(midpoint.opacity).toBeCloseTo(0.5, 6)
    expect(midpoint.offsetY).toBeCloseTo(10, 6)
    expect(evaluateTextAnimation(animation, 1000, 2000).opacity).toBe(1)
    const exit = evaluateTextAnimation(animation, 1750, 2000)
    expect(exit.opacity).toBeCloseTo(0.5, 6)
    expect(exit.offsetY).toBeCloseTo(10, 6)
  })

  it('keeps none and empty animations neutral', () => {
    expect(
      evaluateTextAnimation(
        { ...animation, preset: 'none' },
        0,
        1000,
      ),
    ).toEqual({ opacity: 1, offsetY: 0, scale: 1 })
    expect(evaluateTextAnimation(null, 0, 1000)).toEqual({
      opacity: 1,
      offsetY: 0,
      scale: 1,
    })
  })
})

describe('audio envelope compatibility', () => {
  it('multiplies fades linearly and clamps', () => {
    expect(fadeFactor(100, 1000, 200, 200)).toBeCloseTo(0.5, 6)
    expect(fadeFactor(500, 1000, 200, 200)).toBe(1)
    expect(fadeFactor(900, 1000, 200, 200)).toBeCloseTo(0.5, 6)
    expect(fadeFactor(-10, 1000, 200, 200)).toBe(0)
  })

  it('holds envelope endpoints and interpolates in dB', () => {
    const points = [
      { at_ms: 100, gain_db: 0, easing: 'linear' as const },
      { at_ms: 300, gain_db: -6, easing: 'linear' as const },
    ]
    expect(envelopeFactor(0, points)).toBeCloseTo(1, 5)
    expect(envelopeFactor(200, points)).toBeCloseTo(10 ** (-3 / 20), 5)
    expect(envelopeFactor(500, points)).toBeCloseTo(10 ** (-6 / 20), 5)
  })

  it('combines fade and envelope in timeline gain', () => {
    const item = {
      timeline_start_ms: 1000,
      duration_ms: 1000,
      fade_in_ms: 200,
      fade_out_ms: 200,
      audio_envelope: [{ at_ms: 0, gain_db: -6, easing: 'linear' }],
    } as unknown as EditingClipItem
    expect(audioTimeGain(item, 1100)).toBeCloseTo(
      0.5 * 10 ** (-6 / 20),
      5,
    )
    expect(audioTimeGain(item, 1500)).toBeCloseTo(10 ** (-6 / 20), 5)
  })
})