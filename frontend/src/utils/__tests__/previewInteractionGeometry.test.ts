import { describe, expect, it } from 'vitest'

import {
  artTextContentSize,
  axisAlignedHalfExtents,
  clientToProject,
  computeMoveSnap,
  containSize,
  normalizedAngleDelta,
  orientedBoxCorners,
  overlayContentSize,
  pointInOrientedBox,
  projectToClient,
  radialScaleFromPointers,
  rotationFromPointers,
  videoContentSize,
  type PreviewFrameMetrics,
} from '@/utils/previewInteractionGeometry'
import {
  applyPreviewTransformCommit,
  changedPropertiesForMode,
} from '@/utils/previewTransformCommit'
import { evaluateTransform, identityTransform } from '@/utils/keyframes'
import type { EditingAsset, ItemTransform } from '@/types/editing'

function metrics(width: number, height: number, scale: number, left = 100, top = 50): PreviewFrameMetrics {
  return { left, top, width, height, scale }
}

function asset(width: number | null, height: number | null): EditingAsset {
  return {
    id: 'asset',
    type: 'image',
    name: 'asset',
    media_id: null,
    size_bytes: null,
    duration_ms: null,
    width,
    height,
    fps: null,
    has_audio: null,
    availability: 'ready',
    source: { kind: 'uploaded' },
    analysis: null,
    created_at: '',
    updated_at: '',
  } as unknown as EditingAsset
}

describe('preview interaction coordinate mapping', () => {
  it('round-trips project coordinates through a landscape preview content box', () => {
    const frame = metrics(800, 600, 0.5, 100, 50)
    const client = projectToClient({ x: 300, y: -120 }, frame)
    expect(client).toEqual({ x: 650, y: 290 })
    expect(clientToProject(client, frame)).toEqual({ x: 300, y: -120 })
  })

  it('uses the actual content-box centre for portrait and square formats', () => {
    const portrait = metrics(270, 480, 0.25, 20, 10)
    const point = { x: -200, y: 400 }
    const client = projectToClient(point, portrait)
    expect(client).toEqual({ x: 105, y: 350 })
    expect(clientToProject(client, portrait)).toEqual(point)

    const square = metrics(360, 361, 1 / 3, 0, 0)
    const mapped = projectToClient({ x: 108, y: -54 }, square)
    expect(mapped.x).toBeCloseTo(216, 6)
    expect(mapped.y).toBeCloseTo(162.5, 6)
    expect(clientToProject(mapped, square).y).toBeCloseTo(-54, 6)
  })
})

describe('rotated hit boxes', () => {
  const box = { center: { x: 100, y: 100 }, width: 80, height: 40, rotation: 90 }

  it('returns the four rotated corners', () => {
    const corners = orientedBoxCorners(box)
    expect(corners[0].x).toBeCloseTo(120, 6)
    expect(corners[0].y).toBeCloseTo(60, 6)
    expect(corners[2].x).toBeCloseTo(80, 6)
    expect(corners[2].y).toBeCloseTo(140, 6)
  })

  it('tests points in the rotated local frame', () => {
    expect(pointInOrientedBox({ x: 100, y: 135 }, box)).toBe(true)
    expect(pointInOrientedBox({ x: 100, y: 145 }, box)).toBe(false)
    expect(pointInOrientedBox({ x: 135, y: 100 }, box)).toBe(false)
    expect(pointInOrientedBox({ x: 135, y: 100 }, { ...box, rotation: 0 })).toBe(true)
  })
})

describe('content box sizes', () => {
  it('computes contain size without changing aspect ratio', () => {
    expect(containSize(400, 100, 1920, 1080)).toEqual({ width: 1920, height: 480 })
    const tall = containSize(100, 300, 400, 200)
    expect(tall.width).toBeCloseTo(200 / 3, 6)
    expect(tall.height).toBe(200)
    expect(containSize(0, 100, 640, 360)).toEqual({ width: 640, height: 360 })
  })

  it('handles overlay fit, video contain and art text aspect', () => {
    const format = { width: 1920, height: 1080 }
    const wide = asset(400, 100)
    expect(overlayContentSize(wide, 'contain', format)).toEqual({ width: 1920, height: 480 })
    expect(overlayContentSize(wide, 'cover', format)).toEqual({ width: 1920, height: 1080 })
    expect(overlayContentSize(wide, 'original', format)).toEqual({ width: 400, height: 100 })
    expect(videoContentSize(asset(100, 300), format)).toEqual({ width: 360, height: 1080 })
    expect(artTextContentSize(asset(1200, 400), format)).toEqual({ width: 1920, height: 640 })
    expect(artTextContentSize(null, format)).toEqual(format)
  })
})

describe('scale, rotation and snapping helpers', () => {
  it('derives radial scale and clamps to limits', () => {
    const center = { x: 100, y: 100 }
    expect(radialScaleFromPointers({ x: 150, y: 100 }, { x: 200, y: 100 }, center, 1.5)).toBe(3)
    expect(radialScaleFromPointers({ x: 150, y: 100 }, { x: 400, y: 100 }, center, 1, 0.01, 2)).toBe(2)
    expect(radialScaleFromPointers({ x: 100, y: 100 }, { x: 200, y: 100 }, center, 1.2)).toBe(1.2)
  })

  it('computes clockwise rotation deltas and wraps across the angle seam', () => {
    const center = { x: 100, y: 100 }
    expect(
      rotationFromPointers({ x: 150, y: 100 }, { x: 100, y: 150 }, center, 10),
    ).toBeCloseTo(100, 6)
    expect(
      rotationFromPointers({ x: 50, y: 100 }, { x: 50, y: 100 }, center, 0, 15),
    ).toBe(0)
    expect(
      rotationFromPointers({ x: 100, y: 150 }, { x: 150, y: 100 }, center, 0, 15),
    ).toBeCloseTo(-90, 6)

    const start = { x: Math.cos((170 * Math.PI) / 180), y: Math.sin((170 * Math.PI) / 180) }
    const current = { x: Math.cos((-170 * Math.PI) / 180), y: Math.sin((-170 * Math.PI) / 180) }
    expect((normalizedAngleDelta(start, current) * 180) / Math.PI).toBeCloseTo(20, 6)
  })

  it('uses rotated AABB half extents for snapping', () => {
    const quarter = axisAlignedHalfExtents({ centerX: 0, centerY: 0, width: 80, height: 40, rotation: 90 })
    expect(quarter.halfWidth).toBeCloseTo(20, 6)
    expect(quarter.halfHeight).toBeCloseTo(40, 6)
    const diagonal = axisAlignedHalfExtents({ centerX: 0, centerY: 0, width: 100, height: 100, rotation: 45 })
    expect(diagonal.halfWidth).toBeCloseTo(Math.sqrt(5000), 6)
  })

  it('snaps to frame centre, edges and other boxes with guides', () => {
    const format = { width: 1920, height: 1080 }
    const center = computeMoveSnap({
      box: { centerX: 10, centerY: 20, width: 200, height: 100, rotation: 0 },
      format,
      targets: [],
      threshold: 20,
    })
    expect(center.dx).toBe(-10)
    expect(center.dy).toBe(-20)
    expect(center.guides).toEqual([
      { axis: 'x', position: 0 },
      { axis: 'y', position: 0 },
    ])

    const edge = computeMoveSnap({
      box: { centerX: -850, centerY: 500, width: 200, height: 100, rotation: 0 },
      format,
      targets: [],
      threshold: 15,
    })
    expect(edge.dx).toBe(-10)
    expect(edge.dy).toBe(-10)
    expect(edge.guides).toEqual([
      { axis: 'x', position: -960 },
      { axis: 'y', position: 540 },
    ])

    const other = computeMoveSnap({
      box: { centerX: 295, centerY: 0, width: 100, height: 100, rotation: 0 },
      format,
      targets: [{ centerX: 300, centerY: 0, width: 100, height: 100, rotation: 0 }],
      threshold: 8,
    })
    expect(other.dx).toBe(5)
    expect(other.dy).toBe(0)
    expect(other.guides).toEqual([
      { axis: 'x', position: 250 },
      { axis: 'y', position: -50 },
    ])

    const bypass = computeMoveSnap({
      box: { centerX: 10, centerY: 20, width: 200, height: 100, rotation: 0 },
      format,
      targets: [],
      threshold: 20,
      lockX: true,
      lockY: true,
    })
    expect(bypass).toEqual({ dx: 0, dy: 0, guides: [] })
  })
})

describe('preview transform commit semantics', () => {
  const baseTransform = (): ItemTransform => ({
    ...identityTransform(),
    x: 12,
    y: -8,
    scale: 1.25,
    rotation: 5,
    opacity: 0.8,
  })

  it('maps gesture modes to affected properties', () => {
    expect(changedPropertiesForMode('move')).toEqual(['x', 'y'])
    expect(changedPropertiesForMode('scale')).toEqual(['scale'])
    expect(changedPropertiesForMode('rotate')).toEqual(['rotation'])
  })

  it('updates static values once and preserves untouched fields', () => {
    const transform = baseTransform()
    const next = applyPreviewTransformCommit(
      transform,
      250,
      { x: 140, y: 60, scale: 2, rotation: 30 },
      ['x', 'y'],
    )
    expect(next.x).toBe(140)
    expect(next.y).toBe(60)
    expect(next.scale).toBe(1.25)
    expect(next.rotation).toBe(5)
    expect(next.opacity).toBe(0.8)
    expect(next.anchor).toBe('center')
    expect(next.keyframes).toEqual({})
  })

  it('edits the current keyframe for animated properties and preserves easing', () => {
    const transform: ItemTransform = {
      ...baseTransform(),
      keyframes: {
        x: [
          { at_ms: 0, value: 0, easing: 'linear' },
          { at_ms: 500, value: 100, easing: 'ease_in' },
        ],
        y: [{ at_ms: 0, value: 10, easing: 'ease_out' }],
      },
    }
    const next = applyPreviewTransformCommit(
      transform,
      250,
      { x: 80, y: 30, scale: 2, rotation: 20 },
      ['x', 'y', 'scale'],
    )
    expect(next.scale).toBe(2)
    expect(next.x).toBe(12)
    expect(evaluateTransform(next, 250).x).toBe(80)
    expect(next.keyframes.x).toEqual([
      { at_ms: 0, value: 0, easing: 'linear' },
      { at_ms: 250, value: 80, easing: 'linear' },
      { at_ms: 500, value: 100, easing: 'ease_in' },
    ])
    expect(next.keyframes.y).toEqual([
      { at_ms: 0, value: 10, easing: 'ease_out' },
      { at_ms: 250, value: 30, easing: 'linear' },
    ])

    const existing = applyPreviewTransformCommit(
      transform,
      500,
      { x: 120, y: 10, scale: 1, rotation: 0 },
      ['x'],
    )
    expect(existing.keyframes.x?.find((frame) => frame.at_ms === 500)).toEqual({
      at_ms: 500,
      value: 120,
      easing: 'ease_in',
    })
  })

  it('clamps preview values and skips animated properties outside the item', () => {
    const transform: ItemTransform = {
      ...baseTransform(),
      keyframes: { rotation: [{ at_ms: 0, value: 0, easing: 'linear' }] },
    }
    const next = applyPreviewTransformCommit(
      transform,
      100,
      { x: 0, y: 0, scale: 999, rotation: 45 },
      ['scale', 'rotation'],
      { inside: false },
    )
    expect(next.scale).toBe(10)
    expect(next.rotation).toBe(5)
    expect(next.keyframes.rotation).toEqual([{ at_ms: 0, value: 0, easing: 'linear' }])
    expect(evaluateTransform(next, 100).rotation).toBe(0)
  })
})
