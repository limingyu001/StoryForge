export interface PreviewGeometryTransform {
  x: number
  y: number
  scale: number
  rotation: number
}

/**
 * Export always scales and rotates video clips around the canvas centre.
 * Keep preview transforms on the same origin so the legacy anchor field
 * cannot make preview and export disagree.
 */
export const VIDEO_TRANSFORM_ORIGIN = '50% 50%'

/**
 * CSS transform for a bitmap overlay layer (not art_text/SVG).
 *
 * x/y are project pixels and must be multiplied by the preview frame scale.
 * object-fit: contain/cover already sizes the image relative to the project
 * frame, while object-fit: none draws it at intrinsic pixels. The backend
 * scales fit="original" images by outputWidth / projectWidth, so preview
 * applies the same factor as the innermost transform (right-most CSS
 * transform runs first).
 */
export function overlayImageTransform(
  transform: PreviewGeometryTransform,
  scaleFactor: number,
  fit: string,
): string {
  const base =
    `translate(${transform.x * scaleFactor}px, ${transform.y * scaleFactor}px) ` +
    `scale(${transform.scale}) rotate(${transform.rotation}deg)`
  return fit === 'original' ? `${base} scale(${scaleFactor})` : base
}
