import axios from 'axios'

export const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL || '/api').replace(/\/$/, '')

export const apiClient = axios.create({
  baseURL: API_BASE_URL,
  timeout: 30_000,
  headers: {
    Accept: 'application/json',
  },
})

export function extractErrorMessage(error: unknown): string {
  if (axios.isAxiosError(error)) {
    const detail = error.response?.data?.detail

    if (typeof detail === 'string') {
      return detail
    }

    if (Array.isArray(detail)) {
      const messages = detail
        .map((item) => (typeof item?.msg === 'string' ? item.msg : null))
        .filter((message): message is string => Boolean(message))
      if (messages.length) return messages.join('；')
    }

    if (detail && typeof detail === 'object') {
      const record = detail as Record<string, unknown>
      if (typeof record.message === 'string' && record.message) {
        return record.message
      }
      if (typeof record.code === 'string' && record.code) {
        return record.code
      }
    }

    if (error.code === 'ECONNABORTED') {
      return '请求超时，请稍后重试'
    }

    if (!error.response) {
      return '无法连接后端服务，请确认 FastAPI 已启动'
    }

    return `请求失败（HTTP ${error.response.status}）`
  }

  if (error instanceof Error) {
    return error.message
  }

  return '发生未知错误，请稍后重试'
}