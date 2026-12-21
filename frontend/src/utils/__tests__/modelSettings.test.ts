import { describe, expect, it } from 'vitest'

import type { ModelCapability, PurposeModelSettings } from '@/types/modelSettings'
import {
  UNKNOWN_CAPABILITY_NOTICE,
  buildProbePayload,
  buildPurposeUpdatePayload,
  capabilityRangeItems,
  findProvider,
  formFromEntry,
  formatClampedItem,
  formatElapsedMs,
  formatTokenCount,
  keyPlaceholder,
  keyStatusBadge,
  maskApiKey,
  modelOptionsFor,
  resolvePresetBaseUrl,
  usesChatSampling,
  validateBaseUrl,
  validateEmbeddingDim,
  validatePurposeForm,
} from '@/utils/modelSettings'

const capability: ModelCapability = {
  provider: 'dashscope',
  model: 'qwen3.8-flash',
  known: true,
  context_window_tokens: 131072,
  max_output_tokens: 8192,
  temperature_supported: true,
  temperature_min: 0,
  temperature_max: 1.5,
  max_tokens_field: 'max_tokens',
  json_modes: ['json_object', 'json_schema'],
  tool_calling: true,
  vision_input: ['data_uri'],
  max_images_per_request: 8,
  image_max_edge_px: 1280,
  embedding_dim: null,
  input_char_budget: 262144,
}

function makeEntry(overrides: Partial<PurposeModelSettings> = {}): PurposeModelSettings {
  return {
    purpose: 'director',
    label: '导演',
    description: '负责分镜与镜头设计',
    provider: 'dashscope',
    protocol: 'openai',
    base_url: 'https://dashscope.aliyuncs.com/compatible-mode/v1',
    model: 'qwen3.8-flash',
    custom_model: false,
    api_key_set: true,
    api_key_masked: 'sk-...1234',
    params: { temperature: 0.7, max_output_tokens: 4096, timeout_seconds: 120, max_retries: 2 },
    capability,
    capability_known: true,
    warnings: [],
    capability_overrides: null,
    updated_at: '2026-01-01T00:00:00+08:00',
    ...overrides,
  }
}

describe('maskApiKey / 状态徽标', () => {
  it('collapses a raw key to a short masked hint', () => {
    expect(maskApiKey('sk-secret-key-1234')).toBe('sk-...1234')
    expect(maskApiKey('')).toBe('')
    expect(maskApiKey('short')).toBe('••••••')
  })

  it('keeps an already masked value untouched', () => {
    expect(maskApiKey('sk-...1234')).toBe('sk-...1234')
    expect(maskApiKey('sk-****1234')).toBe('sk-****1234')
  })

  it('shows 未配置 until a key exists', () => {
    expect(keyStatusBadge({ api_key_set: false })).toEqual({ tone: 'unset', text: '未配置' })
    expect(keyStatusBadge({ api_key_set: true, api_key_masked: 'sk-...1234' })).toEqual({
      tone: 'set',
      text: 'sk-...1234',
    })
    expect(keyStatusBadge({ api_key_set: true, api_key_masked: null })).toEqual({
      tone: 'set',
      text: '已配置（已脱敏）',
    })
  })

  it('never places a raw key into the placeholder', () => {
    expect(keyPlaceholder({ api_key_set: true, api_key_masked: 'sk-...1234' })).toBe(
      'sk-...1234（留空不改）',
    )
    expect(keyPlaceholder({ api_key_set: false, api_key_masked: null })).toBe('粘贴 API Key')
  })
})

describe('base_url 校验', () => {
  it('accepts http and https urls', () => {
    expect(validateBaseUrl('https://api.openai.com/v1')).toBe('')
    expect(validateBaseUrl('http://127.0.0.1:11434/v1')).toBe('')
  })

  it('rejects blank and non-http values', () => {
    expect(validateBaseUrl('')).toBe('请填写 Base URL')
    expect(validateBaseUrl('   ')).toBe('请填写 Base URL')
    expect(validateBaseUrl('api.openai.com/v1')).toBe('Base URL 需要以 http:// 或 https:// 开头')
    expect(validateBaseUrl('ftp://example.com')).toBe(
      'Base URL 需要以 http:// 或 https:// 开头',
    )
  })
})

describe('预设切换时的 base_url 继承', () => {
  it('fills the preset default when the field is empty', () => {
    expect(
      resolvePresetBaseUrl({
        currentBaseUrl: '',
        previousPresetBaseUrl: 'https://a.example/v1',
        nextPresetBaseUrl: 'https://b.example/v1',
      }),
    ).toBe('https://b.example/v1')
  })

  it('follows the preset default when the field is still the old default', () => {
    expect(
      resolvePresetBaseUrl({
        currentBaseUrl: 'https://a.example/v1/',
        previousPresetBaseUrl: 'https://a.example/v1',
        nextPresetBaseUrl: 'https://b.example/v1',
      }),
    ).toBe('https://b.example/v1')
  })

  it('keeps a hand-typed base_url', () => {
    expect(
      resolvePresetBaseUrl({
        currentBaseUrl: 'https://my-proxy.example/v1',
        previousPresetBaseUrl: 'https://a.example/v1',
        nextPresetBaseUrl: 'https://b.example/v1',
      }),
    ).toBe('https://my-proxy.example/v1')
  })

  it('leaves the field alone when the preset has no default', () => {
    expect(
      resolvePresetBaseUrl({
        currentBaseUrl: 'https://a.example/v1',
        previousPresetBaseUrl: 'https://a.example/v1',
        nextPresetBaseUrl: '',
      }),
    ).toBe('https://a.example/v1')
  })
})

describe('embedding 维度锁', () => {
  it('accepts the locked dimension', () => {
    expect(validateEmbeddingDim(1024)).toBe('')
    expect(validateEmbeddingDim(undefined)).toBe('')
  })

  it('rejects any other dimension', () => {
    expect(validateEmbeddingDim(1536)).toBe('向量维度固定为 1024，修改需要迁移数据库')
    expect(validateEmbeddingDim(1024.5)).toBe('向量维度必须是整数')
  })
})

describe('capabilityRangeItems 钳制范围文案', () => {
  it('lists temperature, output, context and char budget for chat purposes', () => {
    const items = capabilityRangeItems(capability, 'director')
    const keys = items.map((item) => item.key)
    expect(keys).toContain('temperature')
    expect(keys).toContain('max_output_tokens')
    expect(keys).toContain('context_window_tokens')
    expect(keys).toContain('input_char_budget')
    const temperature = items.find((item) => item.key === 'temperature')
    expect(temperature?.value).toBe('0 – 1.5')
    const context = items.find((item) => item.key === 'context_window_tokens')
    expect(context?.value).toContain('131072')
    expect(context?.value).toContain('128K')
  })

  it('drops temperature and max_output for embedding', () => {
    const items = capabilityRangeItems(
      { ...capability, embedding_dim: 1024 },
      'embedding',
    )
    const keys = items.map((item) => item.key)
    expect(keys).not.toContain('temperature')
    expect(keys).not.toContain('max_output_tokens')
    expect(keys).toContain('embedding_dim')
  })

  it('hides temperature when the model does not support sampling', () => {
    const items = capabilityRangeItems({ ...capability, temperature_supported: false }, 'asr')
    expect(items.some((item) => item.key === 'temperature')).toBe(false)
  })

  it('formats token counts compactly', () => {
    expect(formatTokenCount(32768)).toBe('32K')
    expect(formatTokenCount(1536)).toBe('1.5K')
    expect(formatTokenCount(0)).toBe('—')
  })
})

describe('表单构造与 PUT payload', () => {
  it('maps a backend entry into a blank-key form', () => {
    const form = formFromEntry(makeEntry())
    expect(form.purpose).toBe('director')
    expect(form.api_key).toBe('')
    expect(form.clear_api_key).toBe(false)
    expect(form.capability_known).toBe(true)
    expect(form.params).toEqual({
      temperature: 0.7,
      max_output_tokens: 4096,
      timeout_seconds: 120,
      max_retries: 2,
      embedding_dim: undefined,
    })
  })

  it('never sends a blank api_key', () => {
    const form = formFromEntry(makeEntry())
    const payload = buildPurposeUpdatePayload(form)
    expect(payload.api_key).toBeUndefined()
    expect(payload.clear_api_key).toBeUndefined()
    expect('api_key' in payload).toBe(false)
  })

  it('sends a trimmed key when the user typed one', () => {
    const form = formFromEntry(makeEntry())
    form.api_key = '  sk-new-key  '
    const payload = buildPurposeUpdatePayload(form)
    expect(payload.api_key).toBe('sk-new-key')
    expect(payload.clear_api_key).toBeUndefined()
  })

  it('uses clear_api_key instead of api_key when clearing', () => {
    const form = formFromEntry(makeEntry())
    form.clear_api_key = true
    form.api_key = 'sk-ignored'
    const payload = buildPurposeUpdatePayload(form)
    expect(payload.clear_api_key).toBe(true)
    expect(payload.api_key).toBeUndefined()
  })

  it('trims the base_url trailing slash and keeps custom_model', () => {
    const form = formFromEntry(makeEntry({ custom_model: true, model: ' my-model ' }))
    form.base_url = 'https://dashscope.aliyuncs.com/compatible-mode/v1/'
    const payload = buildPurposeUpdatePayload(form)
    expect(payload.base_url).toBe('https://dashscope.aliyuncs.com/compatible-mode/v1')
    expect(payload.model).toBe('my-model')
    expect(payload.custom_model).toBe(true)
    expect(payload.params).toEqual({
      temperature: 0.7,
      max_output_tokens: 4096,
      timeout_seconds: 120,
      max_retries: 2,
    })
  })

  it('drops temperature for embedding and keeps embedding_dim', () => {
    const form = formFromEntry(
      makeEntry({
        purpose: 'embedding',
        params: { temperature: 0.3, embedding_dim: 1024, timeout_seconds: 60, max_retries: 3 },
      }),
    )
    const payload = buildPurposeUpdatePayload(form)
    expect(payload.params).toEqual({
      embedding_dim: 1024,
      timeout_seconds: 60,
      max_retries: 3,
    })
  })

  it('drops cleared numeric inputs instead of sending null', () => {
    const form = formFromEntry(makeEntry())
    // el-input-number 清空后给出 null / NaN
    form.params.temperature = null as unknown as number
    form.params.timeout_seconds = Number.NaN
    const payload = buildPurposeUpdatePayload(form)
    expect(payload.params).toEqual({ max_output_tokens: 4096, max_retries: 2 })
    expect(validatePurposeForm(form)).toEqual([])
  })

  it('builds a probe payload without save-only fields', () => {
    const form = formFromEntry(makeEntry())
    form.api_key = 'sk-probe'
    form.custom_model = true
    const payload = buildProbePayload(form)
    expect(payload).toEqual({
      purpose: 'director',
      provider: 'dashscope',
      protocol: 'openai',
      base_url: 'https://dashscope.aliyuncs.com/compatible-mode/v1',
      model: 'qwen3.8-flash',
      params: { temperature: 0.7, max_output_tokens: 4096, timeout_seconds: 120, max_retries: 2 },
      api_key: 'sk-probe',
    })
    expect('custom_model' in payload).toBe(false)
    expect('clear_api_key' in payload).toBe(false)
  })

  it('omits api_key from the probe when nothing was typed', () => {
    const payload = buildProbePayload(formFromEntry(makeEntry()))
    expect('api_key' in payload).toBe(false)
  })
})

describe('校验与展示小工具', () => {
  it('collects local validation issues before a request', () => {
    const form = formFromEntry(makeEntry({ model: '' }))
    form.base_url = 'not-a-url'
    const issues = validatePurposeForm(form)
    expect(issues).toContain('Base URL 需要以 http:// 或 https:// 开头')
    expect(issues).toContain('请选择或填写模型')
  })

  it('flags a temperature outside the model range', () => {
    const form = formFromEntry(makeEntry())
    form.params.temperature = 1.9
    expect(validatePurposeForm(form)).toContain('temperature 需在 0 – 1.5 之间')
  })

  it('passes a valid form', () => {
    expect(validatePurposeForm(formFromEntry(makeEntry()))).toEqual([])
  })

  it('picks models from the preset and keeps an unknown saved model', () => {
    const provider = {
      id: 'dashscope',
      label: '阿里云 DashScope',
      base_url: 'https://dashscope.aliyuncs.com/compatible-mode/v1',
      auth_header: 'bearer',
      max_tokens_field: 'max_tokens',
      temperature_min: 0,
      temperature_max: 2,
      json_modes: ['json_object'],
      tool_calling: true,
      thinking_switch: null,
      vision_input: ['data_uri'],
      max_images_per_request: 8,
      embedding_style: 'dashscope_native',
      embedding_dimensions_param: false,
      embedding_text_type: true,
      embedding_max_batch: 10,
      models: ['qwen3.8-flash', 'qwen-plus'],
    }
    expect(modelOptionsFor(provider, { model: 'qwen-plus' })).toEqual([
      'qwen3.8-flash',
      'qwen-plus',
    ])
    expect(modelOptionsFor(provider, { model: 'my-own' })).toEqual([
      'qwen3.8-flash',
      'qwen-plus',
      'my-own',
    ])
    expect(modelOptionsFor(null, { model: 'x' })).toEqual(['x'])
    expect(findProvider([provider], 'dashscope')?.label).toBe('阿里云 DashScope')
    expect(findProvider([provider], 'nope')).toBeNull()
  })

  it('only chat purposes use sampling params', () => {
    expect(usesChatSampling('director')).toBe(true)
    expect(usesChatSampling('embedding')).toBe(false)
    expect(usesChatSampling('asr')).toBe(false)
  })

  it('formats probe results', () => {
    expect(formatElapsedMs(842)).toBe('842 ms')
    expect(formatElapsedMs(1200)).toBe('1.20 s')
    expect(
      formatClampedItem({
        field: 'temperature',
        requested: 1.9,
        applied: 1,
        reason: '超出上限',
      }),
    ).toBe('temperature: 1.9 → 1（超出上限）')
  })

  it('keeps the unknown capability notice wording stable', () => {
    expect(UNKNOWN_CAPABILITY_NOTICE).toContain('模型能力未知')
    expect(UNKNOWN_CAPABILITY_NOTICE).toContain('上下文 32K')
    expect(UNKNOWN_CAPABILITY_NOTICE).toContain('仅 JSON object')
  })
})
