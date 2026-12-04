export function formatTimecode(ms: number, fps = 30): string {
  const safeMs = Number.isFinite(ms) ? Math.max(0, Math.round(ms)) : 0
  const validFps = Number.isFinite(fps) && fps > 0 ? Math.round(fps) : 0

  if (validFps === 0) {
    const totalSeconds = Math.floor(safeMs / 1000)
    const minutes = Math.floor(totalSeconds / 60)
    const seconds = totalSeconds % 60
    return `${String(minutes).padStart(2, '0')}:${String(seconds).padStart(2, '0')}`
  }

  // Convert from absolute milliseconds so frames do not drift over time.
  const totalFrames = Math.round((safeMs * validFps) / 1000)
  const frame = totalFrames % validFps
  const totalSeconds = Math.floor(totalFrames / validFps)
  const minutes = Math.floor(totalSeconds / 60)
  const seconds = totalSeconds % 60
  return `${String(minutes).padStart(2, '0')}:${String(seconds).padStart(2, '0')}:${String(frame).padStart(2, '0')}`
}

export function formatDuration(ms: number): string {
  const safeMs = Number.isFinite(ms) ? Math.max(0, Math.round(ms)) : 0
  const totalSeconds = Math.round(safeMs / 1000)
  const minutes = Math.floor(totalSeconds / 60)
  const seconds = totalSeconds % 60
  return `${String(minutes).padStart(2, '0')}:${String(seconds).padStart(2, '0')}`
}

export function snapToFrame(ms: number, fps: number): number {
  if (!Number.isFinite(ms) || !Number.isFinite(fps) || fps <= 0) {
    return Math.max(0, Math.round(ms))
  }
  const frame = Math.round((ms * fps) / 1000)
  return Math.max(0, Math.round((frame * 1000) / fps))
}

export function formatSrtTime(ms: number): string {
  const safeMs = Number.isFinite(ms) ? Math.max(0, Math.round(ms)) : 0
  const hours = Math.floor(safeMs / 3_600_000)
  const minutes = Math.floor((safeMs % 3_600_000) / 60_000)
  const seconds = Math.floor((safeMs % 60_000) / 1000)
  const millis = safeMs % 1000
  return `${String(hours).padStart(2, '0')}:${String(minutes).padStart(2, '0')}:${String(seconds).padStart(2, '0')},${String(millis).padStart(3, '0')}`
}

export function parseTimecode(value: string): number | null {
  const cleaned = value.trim().replace(',', '.')
  if (!cleaned) return null
  const parts = cleaned.split(':').map((part) => Number(part))
  if (parts.some((part) => !Number.isFinite(part))) return null
  if (parts.length === 3) {
    const [hours, minutes, seconds] = parts
    return Math.round((hours * 3600 + minutes * 60 + seconds) * 1000)
  }
  if (parts.length === 2) {
    const [minutes, seconds] = parts
    return Math.round((minutes * 60 + seconds) * 1000)
  }
  if (parts.length === 1) {
    return Math.round(parts[0] * 1000)
  }
  return null
}

export function pxToMs(px: number, pxPerSecond: number): number {
  if (!Number.isFinite(px) || !Number.isFinite(pxPerSecond) || pxPerSecond <= 0) {
    return 0
  }
  return (px / pxPerSecond) * 1000
}

export function msToPx(ms: number, pxPerSecond: number): number {
  if (!Number.isFinite(ms) || !Number.isFinite(pxPerSecond) || pxPerSecond <= 0) {
    return 0
  }
  return (ms / 1000) * pxPerSecond
}