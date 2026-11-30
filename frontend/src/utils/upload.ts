import { formatBytes } from '@/utils/format'

export const MAX_VIDEO_FILE_SIZE = 2 * 1024 * 1024 * 1024

export const VIDEO_ACCEPT = '.mp4,.mov,.avi,.mkv,.webm,.m4v,video/*'
export const VIDEO_EXTENSIONS = new Set(['mp4', 'mov', 'avi', 'mkv', 'webm', 'm4v'])

export function validateVideoFile(file: File): string | null {
  if (file.size === 0) {
    return '文件为空，请选择有效的视频文件'
  }

  const extension = file.name.split('.').pop()?.toLowerCase() ?? ''
  if (!VIDEO_EXTENSIONS.has(extension)) {
    return '仅支持 MP4、MOV、AVI、MKV、WebM 或 M4V 格式'
  }

  if (file.size > MAX_VIDEO_FILE_SIZE) {
    return `视频不能超过 ${formatBytes(MAX_VIDEO_FILE_SIZE)}`
  }

  return null
}