export type ExportQuality = 'standard' | 'high'

export const AUDIO_BITRATE_KBPS = 192
export const EXPORT_QUALITY_OPTIONS: Array<{ value: ExportQuality; label: string }> = [
  { value: 'standard', label: '标准' },
  { value: 'high', label: '高质量' },
]
export const EXPORT_BITRATE_PRESETS = [2000, 3000, 4000, 6000]

/** PC rendering/service.py default_video_bitrate_kbps (clamped 2000..40000). */
export function defaultVideoBitrateKbps(width: number, height: number, fps: number): number {
  const w = Math.max(1, Math.round(width || 0))
  const h = Math.max(1, Math.round(height || 0))
  const f = Math.max(1, Math.round(fps || 0))
  const bitrate = Math.round((w * h * f * 0.1) / 1000 / 500) * 500
  return Math.max(2000, Math.min(40000, bitrate))
}

/** Standard uses the PC default, high ×1.25; an explicit kbps override wins. */
export function resolveVideoBitrateKbps(
  quality: ExportQuality,
  width: number,
  height: number,
  fps: number,
  overrideKbps: number | null,
): number {
  if (overrideKbps && Number.isFinite(overrideKbps) && overrideKbps > 0) {
    return Math.round(Math.min(100000, Math.max(100, overrideKbps)))
  }
  const base = defaultVideoBitrateKbps(width, height, fps)
  return quality === 'high' ? Math.trunc(base * 1.25) : base
}

export function estimateExportBytes(
  durationMs: number,
  videoBitrateKbps: number,
  audioBitrateKbps = AUDIO_BITRATE_KBPS,
): number {
  const seconds = Math.max(0, durationMs) / 1000
  const bits = (Math.max(0, videoBitrateKbps) + Math.max(0, audioBitrateKbps)) * 1000 * seconds
  return Math.round((bits / 8) * 1.03)
}

export function clampExportRange(
  startMs: number,
  endMs: number | null | undefined,
  timelineDurationMs: number,
): { startMs: number; endMs: number; valid: boolean } {
  const total = Math.max(0, Math.round(timelineDurationMs || 0))
  const start = Math.min(total, Math.max(0, Math.round(Number(startMs) || 0)))
  const rawEnd = endMs == null ? total : Math.round(Number(endMs) || 0)
  const end = Math.min(total, Math.max(0, rawEnd))
  return { startMs: start, endMs: end, valid: end > start }
}

export function formatMbps(kbps: number): string {
  return (Math.max(0, kbps) / 1000).toFixed(1) + ' Mbps'
}
