import type { MediaFile, Project } from '@/types/project'

const BYTE_UNITS = ['B', 'KB', 'MB', 'GB', 'TB'] as const

export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return '0 B'
  const exponent = Math.min(Math.floor(Math.log(bytes) / Math.log(1024)), BYTE_UNITS.length - 1)
  const value = bytes / 1024 ** exponent
  const fractionDigits = exponent === 0 || value >= 100 ? 0 : value >= 10 ? 1 : 2
  return `${value.toFixed(fractionDigits)} ${BYTE_UNITS[exponent]}`
}

export function formatDateTime(value: string | Date | null | undefined): string {
  if (!value) return '—'
  const date = value instanceof Date ? value : new Date(value)
  if (Number.isNaN(date.getTime())) return '—'
  return new Intl.DateTimeFormat('zh-CN', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).format(date)
}

export function formatShortDate(value: string | Date | null | undefined): string {
  if (!value) return '—'
  const date = value instanceof Date ? value : new Date(value)
  if (Number.isNaN(date.getTime())) return '—'
  return new Intl.DateTimeFormat('zh-CN', {
    month: 'short',
    day: 'numeric',
  }).format(date)
}

export function formatFileExtension(fileName: string): string {
  const extension = fileName.split('.').pop()
  return extension && extension !== fileName ? extension.toUpperCase() : 'VIDEO'
}

export function getPrimaryVideo(project: Project | null | undefined): MediaFile | undefined {
  const files = project?.media_files ?? []
  const usable = files.filter((media) => media.file_size > 0)
  return (
    usable.find((media) => media.file_type === 'video') ??
    usable[0] ??
    files.find((media) => media.file_type === 'video') ??
    files[0]
  )
}

export function getProjectMediaSize(project: Project): number {
  return project.media_files.reduce((total, media) => total + media.file_size, 0)
}

export function getProjectMediaCount(project: Project): number {
  return project.media_files.length
}
