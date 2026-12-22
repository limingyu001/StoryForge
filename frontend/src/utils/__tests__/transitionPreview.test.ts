import { describe, expect, it } from 'vitest'

import type { EditingTransition } from '@/types/editing'
import {
  transitionParam,
  transitionVisual,
  transitionWindow,
  wipeSoftnessPercent,
} from '@/utils/transitionPreview'

function transition(overrides: Partial<EditingTransition> = {}): EditingTransition {
  return {
    id: 'tr_1',
    track_id: 'track_1',
    from_item_id: 'a',
    to_item_id: 'b',
    type: 'cross_dissolve',
    duration_ms: 500,
    alignment: 'center',
    params: {},
    ...overrides,
  } as EditingTransition
}

describe('transition preview compatibility', () => {
  it('computes center/start/end windows from the cut', () => {
    const center = transitionWindow(transition(), 5000, 5000, 4750)
    expect(center).toMatchObject({ startMs: 4750, endMs: 5250, cutMs: 5000 })
    expect(center?.progress).toBe(0)

    const start = transitionWindow(
      transition({ alignment: 'start' }),
      5000,
      5000,
      5250,
    )
    expect(start).toMatchObject({ startMs: 5000, endMs: 5500 })
    expect(start?.progress).toBe(0.5)

    const end = transitionWindow(
      transition({ alignment: 'end' }),
      5000,
      5000,
      4749,
    )
    expect(end).toMatchObject({ startMs: 4500, endMs: 5000 })
    expect(end?.progress).toBeCloseTo(0.498, 3)
  })

  it('returns null outside the transition window', () => {
    expect(transitionWindow(transition(), 5000, 5000, 4000)).toBeNull()
    expect(transitionWindow(transition(), 5000, 5000, 5250)).toBeNull()
  })

  it('renders dissolve and zoom visuals from progress', () => {
    const dissolve = transitionVisual('dissolve', 0.25, {})
    expect(dissolve.outgoing.opacity).toBe('0.75')
    expect(dissolve.incoming.opacity).toBe('0.25')

    const zoom = transitionVisual('zoom_dissolve', 0.5, { zoom_from: 1.2 })
    expect(zoom.incoming.opacity).toBe('0.5')
    expect(String(zoom.incoming.transform)).toBe('scale(1.1)')
  })

  it('reads params with fallback without mutating unknown values', () => {
    expect(transitionParam({ blur: 4 }, 'blur', 0)).toBe(4)
    expect(transitionParam({}, 'blur', 0)).toBe(0)
  })

  it('maps wipe softness from project pixels to frame percentage', () => {
    expect(wipeSoftnessPercent(16, 1920)).toBeCloseTo(0.83333, 4)
    expect(wipeSoftnessPercent(16, 960)).toBeCloseTo(1.66667, 4)
    expect(wipeSoftnessPercent(0, 1920)).toBe(0)
    const mask = transitionVisual(
      'wipe',
      0.5,
      { direction: 'right', softness_px: 16 },
      1920,
    ).incoming.maskImage
    expect(String(mask)).toContain('#000 50%')
    expect(String(mask)).toMatch(/transparent 50\.833/)
  })
})