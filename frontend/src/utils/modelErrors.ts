import type { PurposeModelSettings } from '@/types/modelSettings'

export const MODEL_KEY_GUIDE =
  '请前往「设置 → 模型服务」填写 API Key 后重试；本地剪辑与导出仍可正常使用。'

/** Readable guidance for missing model keys / embedding service errors. */
export function humanizeApiError(
  message: string,
  options: { code?: string; status?: number } = {},
): string {
  const raw = (message || '').trim()
  const lower = raw.toLowerCase()
  const code = (options.code || '').trim()
  const status = options.status
  if (raw.includes('设置 → 模型服务')) {
    return raw
  }
  if (
    code === 'MODEL_NOT_CONFIGURED' ||
    lower.includes('model_not_configured') ||
    lower.includes('模型配置尚未加载') ||
    (lower.includes('未配置') && (lower.includes('api key') || lower.includes('模型'))) ||
    (status === 503 && lower.includes('模型'))
  ) {
    return `模型服务尚未配置：${raw || '缺少 API Key'}。${MODEL_KEY_GUIDE}`
  }
  if (
    raw.includes('向量化服务不可用') ||
    lower.includes('embedding') ||
    (status === 502 && raw.includes('向量'))
  ) {
    return `向量化服务不可用：${raw || '未配置向量模型'}。请前往「设置 → 模型服务」配置向量（Embedding）用途的 API Key 后重试；本地剪辑与导出仍可正常使用。`
  }
  return raw
}

/** The banner only shows when all six purposes exist and none has an API key. */
export function shouldShowModelKeyNotice(purposes: PurposeModelSettings[]): boolean {
  return purposes.length > 0 && purposes.every((purpose) => !purpose.api_key_set)
}
