import type { EditingAsset } from '@/types/editing'

export interface PreviewPoint {
  x: number
  y: number
}

/** Content-box metrics of the preview frame in client (CSS) pixels. */
export interface PreviewFrameMetrics {
  left: number
  top: number
  width: number
  height: number
  /** frameWidth / projectWidth */
  scale: number
}

export interface PreviewFormat {
  width: number
  height: number
}

/** A rotated rectangle in project pixels, centred on the frame origin. */
export interface ProjectBox {
  centerX: number
  centerY: number
  width: number
  height: number
  rotation: number
}

export interface OrientedBox {
  center: PreviewPoint
  width: number
  height: number
  rotation: number
}

export interface SnapGuide {
  axis: 'x' | 'y'
  /** Project pixels relative to the frame centre. */
  position: number
}

export interface MoveSnapResult {
  dx: number
  dy: number
  guides: SnapGuide[]
}

const EPSILON = 1e-6

export function clampNumber(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value))
}

export function projectToClient(
  point: PreviewPoint,
  metrics: PreviewFrameMetrics,
): PreviewPoint {
  return {
    x: metrics.left + metrics.width / 2 + point.x * metrics.scale,
    y: metrics.top + metrics.height / 2 + point.y * metrics.scale,
  }
}

export function clientToProject(
  point: PreviewPoint,
  metrics: PreviewFrameMetrics,
): PreviewPoint {
  const scale = metrics.scale > 0 ? metrics.scale : 1
  return {
    x: (point.x - (metrics.left + metrics.width / 2)) / scale,
    y: (point.y - (metrics.top + metrics.height / 2)) / scale,
  }
}

export function rotateVector(
  vector: PreviewPoint,
  rotationDegrees: number,
): PreviewPoint {
  const radians = (rotationDegrees * Math.PI) / 180
  const cos = Math.cos(radians)
  const sin = Math.sin(radians)
  return {
    x: vector.x * cos - vector.y * sin,
    y: vector.x * sin + vector.y * cos,
  }
}

export function orientedBoxCorners(box: OrientedBox): PreviewPoint[] {
  const halfWidth = box.width / 2
  const halfHeight = box.height / 2
  return [
    { x: -halfWidth, y: -halfHeight },
    { x: halfWidth, y: -halfHeight },
    { x: halfWidth, y: halfHeight },
    { x: -halfWidth, y: halfHeight },
  ].map((corner) => {
    const rotated = rotateVector(corner, box.rotation)
    return { x: box.center.x + rotated.x, y: box.center.y + rotated.y }
  })
}

export function pointInOrientedBox(
  point: PreviewPoint,
  box: OrientedBox,
  paddingPx = 0,
): boolean {
  const radians = (-box.rotation * Math.PI) / 180
  const cos = Math.cos(radians)
  const sin = Math.sin(radians)
  const dx = point.x - box.center.x
  const dy = point.y - box.center.y
  const localX = dx * cos - dy * sin
  const localY = dx * sin + dy * cos
  return (
    Math.abs(localX) <= box.width / 2 + paddingPx &&
    Math.abs(localY) <= box.height / 2 + paddingPx
  )
}

export function containSize(
  sourceWidth: number,
  sourceHeight: number,
  boxWidth: number,
  boxHeight: number,
): { width: number; height: number } {
  if (
    !(sourceWidth > 0) ||
    !(sourceHeight > 0) ||
    !(boxWidth > 0) ||
    !(boxHeight > 0)
  ) {
    return { width: Math.max(0, boxWidth), height: Math.max(0, boxHeight) }
  }
  const scale = Math.min(boxWidth / sourceWidth, boxHeight / sourceHeight)
  return { width: sourceWidth * scale, height: sourceHeight * scale }
}

function validAssetSize(asset: EditingAsset | null | undefined): boolean {
  return Boolean(asset && (asset.width ?? 0) > 0 && (asset.height ?? 0) > 0)
}

/** Visual content size (before item scale/rotation) in project pixels. */
export function videoContentSize(
  asset: EditingAsset | null | undefined,
  format: PreviewFormat,
): { width: number; height: number } {
  const sourceWidth = validAssetSize(asset) ? asset!.width! : format.width
  const sourceHeight = validAssetSize(asset) ? asset!.height! : format.height
  return containSize(sourceWidth, sourceHeight, format.width, format.height)
}

export function overlayContentSize(
  asset: EditingAsset | null | undefined,
  fit: string,
  format: PreviewFormat,
): { width: number; height: number } {
  if (fit === 'cover') {
    return { width: format.width, height: format.height }
  }
  if (fit === 'original' && validAssetSize(asset)) {
    return { width: asset!.width!, height: asset!.height! }
  }
  const sourceWidth = validAssetSize(asset) ? asset!.width! : format.width
  const sourceHeight = validAssetSize(asset) ? asset!.height! : format.height
  return containSize(sourceWidth, sourceHeight, format.width, format.height)
}

export function artTextContentSize(
  asset: EditingAsset | null | undefined,
  format: PreviewFormat,
): { width: number; height: number } {
  if (validAssetSize(asset)) {
    return {
      width: format.width,
      height: format.width * (asset!.height! / asset!.width!),
    }
  }
  return { width: format.width, height: format.height }
}

export function radialScaleFromPointers(
  startPointer: PreviewPoint,
  currentPointer: PreviewPoint,
  center: PreviewPoint,
  startScale: number,
  minScale = 0.01,
  maxScale = 10,
): number {
  const startDistance = Math.hypot(
    startPointer.x - center.x,
    startPointer.y - center.y,
  )
  if (startDistance < EPSILON) return clampNumber(startScale, minScale, maxScale)
  const currentDistance = Math.hypot(
    currentPointer.x - center.x,
    currentPointer.y - center.y,
  )
  return clampNumber(
    startScale * (currentDistance / startDistance),
    minScale,
    maxScale,
  )
}

export function normalizedAngleDelta(
  startVector: PreviewPoint,
  currentVector: PreviewPoint,
): number {
  const startAngle = Math.atan2(startVector.y, startVector.x)
  const currentAngle = Math.atan2(currentVector.y, currentVector.x)
  let delta = currentAngle - startAngle
  while (delta > Math.PI) delta -= Math.PI * 2
  while (delta < -Math.PI) delta += Math.PI * 2
  return delta
}

export function rotationFromPointers(
  startPointer: PreviewPoint,
  currentPointer: PreviewPoint,
  center: PreviewPoint,
  startRotation: number,
  snapStepDegrees = 0,
): number {
  const delta =
    (normalizedAngleDelta(
      { x: startPointer.x - center.x, y: startPointer.y - center.y },
      { x: currentPointer.x - center.x, y: currentPointer.y - center.y },
    ) *
      180) /
    Math.PI
  const raw = startRotation + delta
  if (snapStepDegrees > 0) {
    return Math.round(raw / snapStepDegrees) * snapStepDegrees
  }
  return raw
}

export function axisAlignedHalfExtents(box: ProjectBox): {
  halfWidth: number
  halfHeight: number
} {
  const radians = (box.rotation * Math.PI) / 180
  const cos = Math.abs(Math.cos(radians))
  const sin = Math.abs(Math.sin(radians))
  return {
    halfWidth: (box.width * cos + box.height * sin) / 2,
    halfHeight: (box.width * sin + box.height * cos) / 2,
  }
}

function bestSnap(
  ownFeatures: number[],
  targetLines: number[],
  threshold: number,
): { delta: number; lines: number[] } | null {
  if (!(threshold > 0) || targetLines.length === 0) return null
  let bestDelta = 0
  let bestLine = 0
  let bestDistance = threshold + EPSILON
  for (const feature of ownFeatures) {
    for (const line of targetLines) {
      const delta = line - feature
      const distance = Math.abs(delta)
      if (distance <= threshold && distance < bestDistance) {
        bestDistance = distance
        bestDelta = delta
        bestLine = line
      }
    }
  }
  if (bestDistance > threshold) return null
  return { delta: bestDelta, lines: [bestLine] }
}

export function computeMoveSnap(options: {
  box: ProjectBox
  format: PreviewFormat
  targets: ProjectBox[]
  /** Project pixels, usually 6-8 screen px divided by frameScale. */
  threshold: number
  lockX?: boolean
  lockY?: boolean
}): MoveSnapResult {
  const { box, format, targets, threshold, lockX = false, lockY = false } = options
  const own = axisAlignedHalfExtents(box)
  const ownX = [box.centerX - own.halfWidth, box.centerX, box.centerX + own.halfWidth]
  const ownY = [box.centerY - own.halfHeight, box.centerY, box.centerY + own.halfHeight]
  const xLines: number[] = [0, -format.width / 2, format.width / 2]
  const yLines: number[] = [0, -format.height / 2, format.height / 2]
  for (const target of targets) {
    const extents = axisAlignedHalfExtents(target)
    xLines.push(
      target.centerX - extents.halfWidth,
      target.centerX,
      target.centerX + extents.halfWidth,
    )
    yLines.push(
      target.centerY - extents.halfHeight,
      target.centerY,
      target.centerY + extents.halfHeight,
    )
  }
  const snapX = lockX ? null : bestSnap(ownX, xLines, threshold)
  const snapY = lockY ? null : bestSnap(ownY, yLines, threshold)
  const guides: SnapGuide[] = []
  if (snapX) {
    for (const line of snapX.lines) guides.push({ axis: 'x', position: line })
  }
  if (snapY) {
    for (const line of snapY.lines) guides.push({ axis: 'y', position: line })
  }
  return {
    dx: snapX?.delta ?? 0,
    dy: snapY?.delta ?? 0,
    guides,
  }
}
