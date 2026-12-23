import { describe, expect, it } from 'vitest'

import {
  MODEL_KEY_GUIDE,
  humanizeApiError,
  shouldShowModelKeyNotice,
} from '@/utils/modelErrors'
import type { PurposeModelSettings } from '@/types/modelSettings'

function purpose(apiKeySet: boolean): PurposeModelSettings {
  return { api_key_set: apiKeySet } as PurposeModelSettings
}

describe('modelErrors', () => {
  it('keeps messages that already point at settings', () => {
    const message = '未配置「视觉」模型的 API Key：请在「设置 → 模型服务」填写后重试'
    expect(humanizeApiError(message)).toBe(message)
  })

  it('maps MODEL_NOT_CONFIGURED to readable guidance', () => {
    const text = humanizeApiError('缺少模型配置', { code: 'MODEL_NOT_CONFIGURED', status: 503 })
    expect(text).toContain('模型服务尚未配置')
    expect(text).toContain(MODEL_KEY_GUIDE)
    expect(text).toContain('本地剪辑与导出仍可正常使用')
  })

  it('maps generic 503 model errors to guidance', () => {
    const text = humanizeApiError('模型暂时不可用', { status: 503 })
    expect(text).toContain('模型服务尚未配置')
  })

  it('maps embedding 502 errors to vector guidance', () => {
    const text = humanizeApiError('向量化服务不可用', { status: 502 })
    expect(text).toContain('向量化服务不可用')
    expect(text).toContain('向量（Embedding）')
    expect(text).toContain('本地剪辑与导出仍可正常使用')
  })

  it('leaves unrelated errors untouched', () => {
    expect(humanizeApiError('项目不存在', { status: 404 })).toBe('项目不存在')
  })

  it('shows the no-key banner only when all purposes lack keys', () => {
    expect(shouldShowModelKeyNotice([])).toBe(false)
    expect(shouldShowModelKeyNotice([purpose(false), purpose(false)])).toBe(true)
    expect(shouldShowModelKeyNotice([purpose(false), purpose(true)])).toBe(false)
  })
})
