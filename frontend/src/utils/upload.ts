import { formatBytes } from '@/utils/format'

export const MAX_VIDEO_FILE_SIZE = 2 * 1024 * 1024 * 1024
export const MAX_MEDIA_FILE_SIZE = MAX_VIDEO_FILE_SIZE

export const VIDEO_ACCEPT = '.mp4,.mov,.avi,.mkv,.webm,.m4v,video/*'
export const AUDIO_ACCEPT = '.mp3,.wav,.m4a,.aac,.flac,.ogg,audio/*'
export const MEDIA_ACCEPT = `${VIDEO_ACCEPT},${AUDIO_ACCEPT}`

export const VIDEO_EXTENSIONS = new Set(['mp4', 'mov', 'avi', 'mkv', 'webm', 'm4v'])
export const AUDIO_EXTENSIONS = new Set(['mp3', 'wav', 'm4a', 'aac', 'flac', 'ogg'])
export const MEDIA_EXTENSIONS = new Set([...VIDEO_EXTENSIONS, ...AUDIO_EXTENSIONS])

export function validateMediaFile(file: File): string | null {
  if (file.size === 0) {
    return '文件为空，请选择有效的视频或音频文件'
  }

  const extension = file.name.split('.').pop()?.toLowerCase() ?? ''
  if (!MEDIA_EXTENSIONS.has(extension)) {
    return '仅支持 MP4、MOV、AVI、MKV、WebM、M4V 或 MP3、WAV、M4A、AAC、FLAC、OGG 格式'
  }

  if (file.size > MAX_MEDIA_FILE_SIZE) {
    return `文件不能超过 ${formatBytes(MAX_MEDIA_FILE_SIZE)}`
  }

  return null
}

export function validateVideoFile(file: File): string | null {
  return validateMediaFile(file)
}