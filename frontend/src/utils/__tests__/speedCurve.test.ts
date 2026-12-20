import { describe, expect, it } from 'vitest'

import type { EditingClipItem, SpeedCurve } from '@/types/editing'
import {
  applySpeedEasing,
  clipDurationForRange,
  curveArea,
  curveProgress,
  speedAt,
  timelineLocalMs,
} from '@/utils/speedCurve'

function clip(overrides: Partial<EditingClipItem> = {}): EditingClipItem {
  return {
    id: 'item_1',
    kind: 'clip',
    track_id: 'track_1',
    name: 'clip',
    enabled: true,
    timeline_start_ms: 0,
    timeline_end_ms: 5000,
    duration_ms: 5000,
    transform: {
      x: 0,
      y: 0,
      scale: 1,
      rotation: 0,
      opacity: 1,
      anchor: 'center',
      keyframes: {},
    },
    effects: [],
    shot_id: null,
    beat_id: null,
    source: { asset_id: 'asset_1', in_ms: 1000, out_ms: 6000 },
    speed: 1,
    speed_curve: null,
    blend_mode: 'normal',
    fade_in_ms: 0,
    fade_out_ms: 0,
    audio_envelope: null,
    ...overrides,
  } as EditingClipItem
}

describe('speedCurve compatibility', () => {
  it('keeps cubic easing endpoints stable', () => {
    expect(applySpeedEasing(0.5, 'linear')).toBe(0.5)
    expect(applySpeedEasing(0.5, 'ease_in')).toBeCloseTo(0.125, 6)
    expect(applySpeedEasing(0.5, 'ease_out')).toBeCloseTo(0.875, 6)
    expect(applySpeedEasing(0.5, 'ease_in_out')).toBeCloseTo(0.5, 6)
    for (const easing of ['linear', 'ease_in', 'ease_out', 'ease_in_out'] as const) {
      expect(applySpeedEasing(0, easing)).toBe(0)
      expect(applySpeedEasing(1, easing)).toBe(1)
    }
  })

  it('evaluates constant-speed curves and clips with rounding', () => {
    expect(speedAt(null, 0.4)).toBe(1)
    expect(curveArea(null)).toBe(1)
    const item = clip()
    expect(clipDurationForRange(item, 1000, 6000)).toBe(5000)
    expect(clipDurationForRange(clip({ speed: 2 }), 1000, 6000)).toBe(2500)
  })

  it('integrates a linear ramp as the average of endpoint speeds', () => {
    const curve: SpeedCurve = {
      points: [
        { at: 0, speed: 1, easing: 'linear' },
        { at: 1, speed: 3, easing: 'linear' },
      ],
    }
    expect(curveArea(curve)).toBeCloseTo(2, 4)
    expect(speedAt(curve, 0.25)).toBeCloseTo(1.5, 6)
    expect(curveProgress(curve, 0.5)).toBeCloseTo(0.375, 4)
  })

  it('maps source time back to timeline time through the curve', () => {
    const curve: SpeedCurve = {
      points: [
        { at: 0, speed: 2, easing: 'linear' },
        { at: 1, speed: 2, easing: 'linear' },
      ],
    }
    const item = clip({ speed_curve: curve, duration_ms: 2500 })
    // Constant curve speed 2 means 1s of source maps to 0.5s of timeline.
    expect(timelineLocalMs(item, 2000)).toBeCloseTo(500, 2)
  })
})