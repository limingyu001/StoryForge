import { describe, expect, it } from 'vitest'

import {
  evaluateFilterExpression,
  resolveFilterPrimitive,
} from '@/utils/filterExpression'
import {
  formatSrtTime,
  formatTimecode,
  parseTimecode,
  snapToFrame,
} from '@/utils/time'

describe('filter expression compatibility', () => {
  it('evaluates whitelisted arithmetic with channel variables', () => {
    expect(
      evaluateFilterExpression('clamp(r * p_gain)', {
        r: 0.8,
        g: 0.2,
        b: 0.4,
        p_gain: 1.5,
      }),
    ).toBe(1)
    expect(
      evaluateFilterExpression('r * 0.5 + g * 0.5', {
        r: 0.8,
        g: 0.2,
        b: 0.4,
      }),
    ).toBeCloseTo(0.5, 6)
  })

  it('resolves primitives deterministically for the same input', () => {
    const renderer = {
      kind: 'color_pipeline' as const,
      curves: { r: 'clamp(r * p_gain)' },
    }
    const first = resolveFilterPrimitive(renderer, { gain: 0.5 })
    const second = resolveFilterPrimitive(renderer, { gain: 0.5 })
    expect(first).toEqual(second)
    expect(first).not.toBeNull()
  })
})

describe('time helpers compatibility', () => {
  it('formats and parses timecodes at fps boundaries', () => {
    expect(formatTimecode(0, 30)).toBe('00:00:00')
    expect(formatTimecode(1000, 30)).toBe('00:01:00')
    expect(formatTimecode(33, 30)).toBe('00:00:01')
    expect(formatSrtTime(3723456)).toBe('01:02:03,456')
    expect(parseTimecode('01:02:03.456')).toBe(3723456)
  })

  it('snaps to frame grid without negative values', () => {
    expect(snapToFrame(34, 30)).toBe(33)
    expect(snapToFrame(-10, 30)).toBe(0)
  })
})