import { describe, expect, it } from 'vitest'

import {
  DEFAULT_THUMBNAIL_WIDTH,
  isPrimaryThumbnail,
  MAX_THUMBNAIL_CONCURRENCY,
  normalizeThumbnailWidth,
  thumbnailCanvasSize,
  thumbnailSeekSeconds,
} from '@/utils/thumbnail'

describe('thumbnail seek seconds', () => {
  it('keeps the default poster at 10% of the clip', () => {
    expect(thumbnailSeekSeconds(60, 0.1)).toBeCloseTo(6, 6)
    expect(thumbnailSeekSeconds(60, 0.5)).toBeCloseTo(30, 6)
  })

  it('clamps ratio seeks inside the clip', () => {
    expect(thumbnailSeekSeconds(20, 1)).toBeCloseTo(19.6, 6)
    expect(thumbnailSeekSeconds(20, -1)).toBe(0)
  })

  it('treats seconds as absolute time so three frames sit 0.5s apart', () => {
    const times = [0, 0.5, 1].map((at) => thumbnailSeekSeconds(30, at, 'seconds'))
    expect(times).toEqual([0, 0.5, 1])
  })

  it('pulls later frames back when the clip is shorter than the requested second', () => {
    expect(thumbnailSeekSeconds(0.4, 0.5, 'seconds')).toBeCloseTo(0.35, 6)
    expect(thumbnailSeekSeconds(0.4, 1, 'seconds')).toBeCloseTo(0.35, 6)
  })

  it('falls back to the first frame when the duration is unknown', () => {
    expect(thumbnailSeekSeconds(Number.NaN, 0.5, 'seconds')).toBe(0)
    expect(thumbnailSeekSeconds(0, 0.5, 'seconds')).toBe(0)
  })
})

describe('thumbnail scheduling priority', () => {
  it('keeps the decoding window bounded', () => {
    expect(MAX_THUMBNAIL_CONCURRENCY).toBe(6)
  })

  it('treats the default ratio frame as a primary thumbnail', () => {
    expect(isPrimaryThumbnail(0.1, 'ratio')).toBe(true)
    expect(isPrimaryThumbnail(0.42, 'ratio')).toBe(false)
    expect(isPrimaryThumbnail(0.7, 'ratio')).toBe(false)
  })

  it('keeps the desk filmstrip in the normal queue until project covers are done', () => {
    expect(isPrimaryThumbnail(0, 'seconds')).toBe(false)
    expect(isPrimaryThumbnail(0.5, 'seconds')).toBe(false)
    expect(isPrimaryThumbnail(1, 'seconds')).toBe(false)
  })

  it('does not mistake invalid timestamps for the default poster', () => {
    expect(isPrimaryThumbnail(Number.NaN, 'ratio')).toBe(false)
    expect(isPrimaryThumbnail(Number.POSITIVE_INFINITY, 'ratio')).toBe(false)
  })
})

describe('thumbnail output width', () => {
  it('uses the shared 320px poster by default', () => {
    expect(normalizeThumbnailWidth()).toBe(DEFAULT_THUMBNAIL_WIDTH)
    expect(normalizeThumbnailWidth(Number.NaN)).toBe(DEFAULT_THUMBNAIL_WIDTH)
  })

  it('allows sharper project covers without growing past 960px', () => {
    expect(normalizeThumbnailWidth(480.4)).toBe(480)
    expect(normalizeThumbnailWidth(1920)).toBe(960)
    expect(normalizeThumbnailWidth(120)).toBe(DEFAULT_THUMBNAIL_WIDTH)
  })
})

describe('thumbnail canvas size', () => {
  it('keeps the shared 16:9 poster by default', () => {
    expect(thumbnailCanvasSize(320, 1920, 1080)).toEqual({ width: 320, height: 180 })
    expect(thumbnailCanvasSize(320, 1080, 1920)).toEqual({ width: 320, height: 180 })
  })

  it('follows the source aspect for native filmstrip frames', () => {
    expect(thumbnailCanvasSize(320, 1920, 1080, true)).toEqual({ width: 320, height: 180 })
    expect(thumbnailCanvasSize(320, 1440, 1080, true)).toEqual({ width: 320, height: 240 })
    expect(thumbnailCanvasSize(320, 1080, 1920, true)).toEqual({ width: 180, height: 320 })
  })

  it('falls back to the 16:9 poster when the source size is unknown', () => {
    expect(thumbnailCanvasSize(320, 0, 0, true)).toEqual({ width: 320, height: 180 })
  })
})
