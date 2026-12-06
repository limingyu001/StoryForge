import { formatBytes } from '@/utils/format'

export const MAX_VIDEO_FILE_SIZE = 2 * 1024 * 1024 * 1024
export const MAX_MEDIA_FILE_SIZE = MAX_VIDEO_FILE_SIZE

export const VIDEO_ACCEPT = '.mp4,.mov,.avi,.mkv,.webm,.m4v,video/*'
export const AUDIO_ACCEPT = '.mp3,.wav,.m4a,.aac,.flac,.ogg,audio/*'
export const IMAGE_ACCEPT = '.png,.jpg,.jpeg,.webp,.gif,.svg,image/*'
export const MEDIA_ACCEPT = `${VIDEO_ACCEPT},${AUDIO_ACCEPT},${IMAGE_ACCEPT}`

export const VIDEO_EXTENSIONS = new Set(['mp4', 'mov', 'avi', 'mkv', 'webm', 'm4v'])
export const AUDIO_EXTENSIONS = new Set(['mp3', 'wav', 'm4a', 'aac', 'flac', 'ogg'])
export const IMAGE_EXTENSIONS = new Set(['png', 'jpg', 'jpeg', 'webp', 'gif', 'svg'])
export const MEDIA_EXTENSIONS = new Set([
  ...VIDEO_EXTENSIONS,
  ...AUDIO_EXTENSIONS,
  ...IMAGE_EXTENSIONS,
])

export function validateMediaFile(file: File): string | null {
  if (file.size === 0) {
    return '文件为空，请选择有效的素材文件'
  }

  const extension = file.name.split('.').pop()?.toLowerCase() ?? ''
  if (!MEDIA_EXTENSIONS.has(extension)) {
    return '仅支持视频、音频，以及 PNG、JPG、JPEG、WebP、GIF、SVG 图片'
  }

  if (file.size > MAX_MEDIA_FILE_SIZE) {
    return `文件不能超过 ${formatBytes(MAX_MEDIA_FILE_SIZE)}`
  }

  return null
}

export function validateVideoFile(file: File): string | null {
  return validateMediaFile(file)
}