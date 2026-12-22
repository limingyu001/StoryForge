/**
 * 视频轨缩略图条（filmstrip）的取帧排布。
 *
 * 之前每个片段只反复平铺同一张封面，长片段看起来是同一帧的重复，显得割裂；
 * 竖屏素材又被裁成 16:9 的横条，只剩中间一小截。这里按素材自身比例决定每格宽度：
 * 横屏一格约 89px、竖屏一格约 28px（整幅竖画面都能看到），再按片段像素宽度算出
 * 需要几格，沿素材入出点均匀取帧。
 */

/** 缩略图条可用高度：片段 52px 高，去掉上下各 1px 边框。 */
export const CLIP_FRAME_HEIGHT = 50
/** 单格宽度下限：竖屏 9:16 约 28px，再窄就看不到内容了。 */
export const CLIP_FRAME_MIN_WIDTH = 26
/** 单格宽度上限：超宽画幅或尺寸缺失时，别让一格占掉整段片段。 */
export const CLIP_FRAME_MAX_WIDTH = 92
/** 单个片段最多取帧数，长片段或高缩放时不会一次排上百格。 */
export const MAX_FRAMES_PER_CLIP = 14

const DEFAULT_ASPECT = 16 / 9
const MIN_ASPECT = 0.4
const MAX_ASPECT = 2.6

export interface ClipFrameAspectSource {
  width?: number | null
  height?: number | null
}

/** 素材宽高比；尺寸缺失时按 16:9 处理，极端画幅夹在 0.4–2.6 之间。 */
export function clipFrameAspect(asset: ClipFrameAspectSource | null | undefined): number {
  const width = asset?.width ?? 0
  const height = asset?.height ?? 0
  if (width <= 0 || height <= 0) return DEFAULT_ASPECT
  return Math.min(Math.max(width / height, MIN_ASPECT), MAX_ASPECT)
}

/** 单格缩略图在时间线上的目标宽度（像素）。 */
export function clipFrameCellWidth(aspect: number): number {
  return Math.min(
    Math.max(CLIP_FRAME_HEIGHT * aspect, CLIP_FRAME_MIN_WIDTH),
    CLIP_FRAME_MAX_WIDTH,
  )
}

/** 片段像素宽度需要几格缩略图（至少 1 格，最多 MAX_FRAMES_PER_CLIP 格）。 */
export function clipFrameCount(widthPx: number, aspect: number): number {
  const cellWidth = clipFrameCellWidth(aspect)
  const count = Math.ceil(Math.max(widthPx, 2) / cellWidth)
  return Math.min(Math.max(count, 1), MAX_FRAMES_PER_CLIP)
}

/** 第 index 格（共 count 格）在素材入出点区间里的取帧时间，单位秒，取每格中点。 */
export function clipFrameTimeAt(
  inMs: number,
  outMs: number,
  count: number,
  index: number,
): number {
  const safeCount = Math.max(1, count)
  const start = Math.max(0, inMs)
  const end = Math.max(outMs, start + 1)
  const fraction = (Math.min(Math.max(index, 0), safeCount - 1) + 0.5) / safeCount
  return Math.max(0, (start + (end - start) * fraction) / 1000)
}

/** 一次算出整条缩略图条的取帧时间。 */
export function clipFrameTimes(inMs: number, outMs: number, count: number): number[] {
  const safeCount = Math.max(1, Math.round(count))
  return Array.from({ length: safeCount }, (_, index) =>
    clipFrameTimeAt(inMs, outMs, safeCount, index),
  )
}
