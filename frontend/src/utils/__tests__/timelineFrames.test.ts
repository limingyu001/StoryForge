import { describe, expect, it } from 'vitest'

import {
  CLIP_FRAME_MAX_WIDTH,
  CLIP_FRAME_MIN_WIDTH,
  MAX_FRAMES_PER_CLIP,
  clipFrameAspect,
  clipFrameCellWidth,
  clipFrameCount,
  clipFrameTimeAt,
  clipFrameTimes,
} from '@/utils/timelineFrames'

describe('clip frame aspect', () => {
  it('uses the asset dimensions when present', () => {
    expect(clipFrameAspect({ width: 1920, height: 1080 })).toBeCloseTo(16 / 9, 6)
    expect(clipFrameAspect({ width: 1080, height: 1920 })).toBeCloseTo(9 / 16, 6)
  })

  it('falls back to 16:9 when dimensions are missing', () => {
    expect(clipFrameAspect(null)).toBeCloseTo(16 / 9, 6)
    expect(clipFrameAspect({ width: 0, height: 1080 })).toBeCloseTo(16 / 9, 6)
    expect(clipFrameAspect({ width: null, height: null })).toBeCloseTo(16 / 9, 6)
  })

  it('clamps extreme aspect ratios so one tile cannot swallow the clip', () => {
    expect(clipFrameAspect({ width: 4000, height: 500 })).toBe(2.6)
    expect(clipFrameAspect({ width: 500, height: 4000 })).toBe(0.4)
  })
})

describe('clip frame count', () => {
  it('gives portrait clips narrow tiles so the whole vertical frame stays visible', () => {
    const portrait = clipFrameAspect({ width: 1080, height: 1920 })
    expect(clipFrameCellWidth(portrait)).toBeCloseTo(28.125, 3)
    expect(clipFrameCount(356, portrait)).toBe(13)
  })

  it('lowers to one tile for tiny clips and caps long clips', () => {
    const landscape = clipFrameAspect({ width: 1920, height: 1080 })
    expect(clipFrameCellWidth(landscape)).toBeCloseTo(88.89, 1)
    expect(clipFrameCount(12, landscape)).toBe(1)
    expect(clipFrameCount(400, landscape)).toBe(5)
    expect(clipFrameCount(4000, portraitOrLandscape())).toBe(MAX_FRAMES_PER_CLIP)
  })

  it('keeps tile width within the configured bounds', () => {
    expect(clipFrameCellWidth(0.01)).toBe(CLIP_FRAME_MIN_WIDTH)
    expect(clipFrameCellWidth(9)).toBe(CLIP_FRAME_MAX_WIDTH)
  })
})

function portraitOrLandscape(): number {
  return clipFrameAspect({ width: 1080, height: 1920 })
}

describe('clip frame times', () => {
  it('samples each tile at the middle of its slice of the source range', () => {
    expect(clipFrameTimes(0, 5000, 4)).toEqual([0.625, 1.875, 3.125, 4.375])
  })

  it('offsets into the trimmed source range instead of starting at zero', () => {
    expect(clipFrameTimes(1000, 2000, 2)).toEqual([1.25, 1.75])
  })

  it('uses the range midpoint for a single tile and stays inside the range', () => {
    expect(clipFrameTimes(0, 5000, 1)).toEqual([2.5])
    const times = clipFrameTimes(500, 1500, 3)
    for (const time of times) {
      expect(time).toBeGreaterThanOrEqual(0.5)
      expect(time).toBeLessThanOrEqual(1.5)
    }
    expect(clipFrameTimeAt(0, 1000, 3, 99)).toBeCloseTo(clipFrameTimeAt(0, 1000, 3, 2), 6)
  })
})
