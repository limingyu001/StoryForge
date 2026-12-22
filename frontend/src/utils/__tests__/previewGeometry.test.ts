import { describe, expect, it } from 'vitest'

import {
  VIDEO_TRANSFORM_ORIGIN,
  overlayImageTransform,
} from '@/utils/previewGeometry'

describe('preview geometry parity', () => {
  it('maps overlay project pixels through the preview scale factor', () => {
    const transform = { x: 300, y: -120, scale: 1.5, rotation: 15 }
    expect(overlayImageTransform(transform, 0.5, 'contain')).toBe(
      'translate(150px, -60px) scale(1.5) rotate(15deg)',
    )
    expect(overlayImageTransform(transform, 0.5, 'cover')).toBe(
      'translate(150px, -60px) scale(1.5) rotate(15deg)',
    )
  })

  it('scales fit="original" bitmaps by the preview factor like export does', () => {
    const transform = { x: 300, y: -120, scale: 1.5, rotation: 15 }
    expect(overlayImageTransform(transform, 0.5, 'original')).toBe(
      'translate(150px, -60px) scale(1.5) rotate(15deg) scale(0.5)',
    )
  })

  it('keeps video transform origin at canvas centre like the backend', () => {
    expect(VIDEO_TRANSFORM_ORIGIN).toBe('50% 50%')
  })
})
