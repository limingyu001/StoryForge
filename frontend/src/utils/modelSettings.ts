import type {
  CatalogProvider,
  ModelCapability,
  ModelProbeClamp,
  ModelPurpose,
  ModelSettingSource,
  PurposeModelSettings,
  PurposeSettingsTestPayload,
  PurposeSettingsUpdatePayload,
} from '@/types/modelSettings'

/** 模型能力未知时统一的黄条文案；后端 warnings 文案更长，这里用固定短句。 */
export const UNKNOWN_CAPABILITY_NOTICE =
  '模型能力未知，已使用保守默认值（上下文 32K / 最大输出 4K / 温度 0-1 / 仅 JSON object）'

/** 只用在前端表单里的可编辑参数；其余 params（batch_size 等）由后端的合并逻辑保留。 */
export interface ModelParamsForm {
  temperature?: number
  max_output_tokens?: number
  timeout_seconds?: number
  max_retries?: number
  embedding_dim?: number
}

/** 单张卡片的前端表单模型。api_key 只存用户这次输入的明文，永远不落盘、不回显。 */
export interface ModelPurposeForm {
  purpose: ModelPurpose
  label: string
  description: string
  provider: string
  protocol: string
  base_url: string
  model: string
  custom_model: boolean
  api_key: string
  clear_api_key: boolean
  params: ModelParamsForm
  capability_overrides: Record<string, unknown> | null
  capability: ModelCapability
  capability_known: boolean
  warnings: string[]
  api_key_set: boolean
  api_key_masked: string | null
}

export interface ClampRangeItem {
  key: string
  label: string
  value: string
}

export interface KeyStatusBadge {
  tone: 'set' | 'unset'
  text: string
}

const CHAT_SAMPLING_PURPOSES: ModelPurpose[] = ['director', 'editor', 'vision']

/** 哪些用途需要 temperature / max_output_tokens 这类采样参数。 */
export function usesChatSampling(purpose: ModelPurpose): boolean {
  return CHAT_SAMPLING_PURPOSES.includes(purpose)
}

function toNumber(value: unknown): number | undefined {
  if (typeof value === 'number' && Number.isFinite(value)) return value
  if (typeof value === 'string' && value.trim() !== '') {
    const parsed = Number(value)
    if (Number.isFinite(parsed)) return parsed
  }
  return undefined
}

function trimTrailingSlash(value: string): string {
  return value.trim().replace(/\/+$/, '')
}

/**
 * 把后端返回的一条用途配置转成表单。
 * 新 Key 输入框始终是空的：后端只给脱敏值，前端不能拿它回填。
 */
export function formFromEntry(entry: PurposeModelSettings): ModelPurposeForm {
  const params = entry.params ?? {}
  return {
    purpose: entry.purpose,
    label: entry.label,
    description: entry.description ?? '',
    provider: entry.provider ?? '',
    protocol: entry.protocol ?? 'openai',
    base_url: entry.base_url ?? '',
    model: entry.model ?? '',
    custom_model: Boolean(entry.custom_model),
    api_key: '',
    clear_api_key: false,
    params: {
      temperature: toNumber(params.temperature),
      max_output_tokens: toNumber(params.max_output_tokens),
      timeout_seconds: toNumber(params.timeout_seconds),
      max_retries: toNumber(params.max_retries),
      embedding_dim: toNumber(params.embedding_dim),
    },
    capability_overrides: entry.capability_overrides ?? null,
    capability: entry.capability,
    capability_known: Boolean(entry.capability_known),
    warnings: entry.warnings ?? [],
    api_key_set: Boolean(entry.api_key_set),
    api_key_masked: entry.api_key_masked ?? null,
  }
}

/** 把任意字符串折叠成可展示的脱敏提示，绝不把完整 Key 塞进模板。 */
export function maskApiKey(value: string | null | undefined): string {
  const raw = (value ?? '').trim()
  if (!raw) return ''
  // 已经是后端给的脱敏值（sk-...1234 / ****1234）就原样返回
  if (raw.includes('...') || raw.includes('*') || raw.includes('•')) return raw
  if (raw.length <= 6) return '••••••'
  return `${raw.slice(0, 3)}...${raw.slice(-4)}`
}

/** maskKey 是 maskApiKey 的短名，页面与测试都用它做显示脱敏。 */
export const maskKey = maskApiKey

/** 模型配置来源文案：settings→设置页保存，env_migration→首次迁移，none→未配置；缺失时回退为「未标注」。 */
export function modelSourceLabel(source?: ModelSettingSource | string | null): string {
  if (source === 'settings') return '设置页保存'
  if (source === 'env_migration') return '首次迁移'
  if (source === 'none') return '未配置'
  return '未标注'
}

/** 卡片右上角的状态徽标：已配置显示脱敏值，未配置显示「未配置」。 */
export function keyStatusBadge(entry: {
  api_key_set: boolean
  api_key_masked?: string | null
}): KeyStatusBadge {
  if (!entry.api_key_set) return { tone: 'unset', text: '未配置' }
  const masked = (entry.api_key_masked ?? '').trim()
  return { tone: 'set', text: masked ? maskApiKey(masked) : '已配置（已脱敏）' }
}

/** 已配置时输入框 placeholder 用脱敏值提示，绝不出现明文。 */
export function keyPlaceholder(form: Pick<ModelPurposeForm, 'api_key_set' | 'api_key_masked'>): string {
  if (form.api_key_set) {
    const masked = (form.api_key_masked ?? '').trim()
    return masked ? `${masked}（留空不改）` : '已配置（留空不改）'
  }
  return '粘贴 API Key'
}

export function isHttpUrl(value: string): boolean {
  const trimmed = value.trim()
  if (!trimmed) return false
  if (/\s/.test(trimmed)) return false
  return /^https?:\/\/[^/?#\s]+/i.test(trimmed)
}

/** base_url 校验：空或不是 http(s) 时返回提示文案，通过返回空串。 */
export function validateBaseUrl(value: string): string {
  const trimmed = value.trim()
  if (!trimmed) return '请填写 Base URL'
  if (!isHttpUrl(trimmed)) return 'Base URL 需要以 http:// 或 https:// 开头'
  return ''
}

/**
 * 切换厂商预设时决定要不要改 base_url：
 * 只有当前值为空、或仍等于上一个预设的默认地址时才覆盖，用户手填的地址不动。
 */
export function resolvePresetBaseUrl(input: {
  currentBaseUrl: string
  previousPresetBaseUrl?: string | null
  nextPresetBaseUrl?: string | null
}): string {
  const current = trimTrailingSlash(input.currentBaseUrl)
  const previous = trimTrailingSlash(input.previousPresetBaseUrl ?? '')
  const next = trimTrailingSlash(input.nextPresetBaseUrl ?? '')
  if (!next) return input.currentBaseUrl
  if (!current) return next
  if (previous && current === previous) return next
  return input.currentBaseUrl
}

/** 向量维度锁：库里的 embedding 列宽固定，前端只能读不能改。 */
export function validateEmbeddingDim(
  value: number | null | undefined,
  locked = 1024,
): string {
  if (value === null || value === undefined) return ''
  if (!Number.isFinite(value)) return '向量维度必须是数字'
  if (!Number.isInteger(value)) return '向量维度必须是整数'
  if (value !== locked) return `向量维度固定为 ${locked}，修改需要迁移数据库`
  return ''
}

export function formatTokenCount(tokens: number): string {
  if (!Number.isFinite(tokens) || tokens <= 0) return '—'
  if (tokens >= 1024) {
    const k = tokens / 1024
    return `${Number.isInteger(k) ? k : k.toFixed(1)}K`
  }
  return String(tokens)
}

/** 高级参数旁边的钳制范围：告诉用户这个模型会把参数夹到哪里。 */
export function capabilityRangeItems(
  capability: ModelCapability,
  purpose: ModelPurpose,
): ClampRangeItem[] {
  const items: ClampRangeItem[] = []

  if (usesChatSampling(purpose) && capability.temperature_supported !== false) {
    items.push({
      key: 'temperature',
      label: 'temperature',
      value: `${capability.temperature_min} – ${capability.temperature_max}`,
    })
  }

  if (capability.max_output_tokens > 0 && purpose !== 'embedding') {
    items.push({
      key: 'max_output_tokens',
      label: '最大输出',
      value: `≤ ${capability.max_output_tokens} tokens（${formatTokenCount(capability.max_output_tokens)}）`,
    })
  }

  if (capability.context_window_tokens > 0) {
    items.push({
      key: 'context_window_tokens',
      label: '上下文窗口',
      value: `${capability.context_window_tokens} tokens（${formatTokenCount(capability.context_window_tokens)}）`,
    })
  }

  if (typeof capability.input_char_budget === 'number' && capability.input_char_budget > 0) {
    items.push({
      key: 'input_char_budget',
      label: '单次输入上限',
      value: `${capability.input_char_budget} 字符`,
    })
  }

  if (typeof capability.embedding_dim === 'number' && capability.embedding_dim > 0) {
    items.push({
      key: 'embedding_dim',
      label: '向量维度',
      value: String(capability.embedding_dim),
    })
  }

  return items
}

export function findProvider(
  providers: CatalogProvider[] | null | undefined,
  providerId: string,
): CatalogProvider | null {
  if (!providers || !providerId) return null
  return providers.find((provider) => provider.id === providerId) ?? null
}

/** 预设里给了模型列表就用它；当前已保存的模型不在列表里时补一项，免得下拉框显示空白。 */
export function modelOptionsFor(
  provider: CatalogProvider | null | undefined,
  form: Pick<ModelPurposeForm, 'model'>,
): string[] {
  const models = provider?.models ?? []
  const current = form.model.trim()
  if (current && !models.includes(current)) return [...models, current]
  return [...models]
}

/** el-input-number 清空后会给出 null / NaN，这类值不能进 payload（后端合并时 null 会删掉参数）。 */
function finiteOrUndefined(value: unknown): number | undefined {
  if (typeof value !== 'number') return undefined
  return Number.isFinite(value) ? value : undefined
}

function buildParamsPayload(form: ModelPurposeForm): Record<string, number> {
  const params: Record<string, number> = {}
  const put = (key: string, value: unknown) => {
    const num = finiteOrUndefined(value)
    if (num !== undefined) params[key] = num
  }

  if (form.purpose === 'embedding') {
    put('embedding_dim', form.params.embedding_dim)
  } else if (usesChatSampling(form.purpose)) {
    put('temperature', form.params.temperature)
    put('max_output_tokens', form.params.max_output_tokens)
  }
  put('timeout_seconds', form.params.timeout_seconds)
  put('max_retries', form.params.max_retries)

  return params
}

/**
 * 构造 PUT /settings/models 的单个用途 payload。
 * 空 api_key 不发（后端会 422）；清除走 clear_api_key=true，两者互斥。
 */
export function buildPurposeUpdatePayload(form: ModelPurposeForm): PurposeSettingsUpdatePayload {
  const payload: PurposeSettingsUpdatePayload = {
    purpose: form.purpose,
    provider: form.provider.trim(),
    protocol: form.protocol.trim(),
    base_url: trimTrailingSlash(form.base_url),
    model: form.model.trim(),
    custom_model: form.custom_model,
    params: buildParamsPayload(form),
  }

  if (form.clear_api_key) {
    payload.clear_api_key = true
  } else {
    const key = form.api_key.trim()
    if (key) payload.api_key = key
  }

  if (form.capability_overrides) payload.capability_overrides = form.capability_overrides

  return payload
}

/**
 * 构造 POST /settings/models/test 的 payload。
 * 后端 test schema 是 extra="forbid"：只能带它列出的字段，绝不能塞 custom_model / clear_api_key。
 */
export function buildProbePayload(form: ModelPurposeForm): PurposeSettingsTestPayload {
  const payload: PurposeSettingsTestPayload = {
    purpose: form.purpose,
    provider: form.provider.trim(),
    protocol: form.protocol.trim(),
    base_url: trimTrailingSlash(form.base_url),
    model: form.model.trim(),
    params: buildParamsPayload(form),
  }

  const key = form.api_key.trim()
  if (key) payload.api_key = key
  if (form.capability_overrides) payload.capability_overrides = form.capability_overrides

  return payload
}

/** 保存/测试前的本地校验；返回空数组表示可以发请求。 */
export function validatePurposeForm(
  form: ModelPurposeForm,
  options?: { lockedEmbeddingDim?: number },
): string[] {
  const issues: string[] = []

  const urlIssue = validateBaseUrl(form.base_url)
  if (urlIssue) issues.push(urlIssue)

  if (!form.model.trim()) issues.push('请选择或填写模型')

  if (form.purpose === 'embedding') {
    const dimIssue = validateEmbeddingDim(form.params.embedding_dim, options?.lockedEmbeddingDim ?? 1024)
    if (dimIssue) issues.push(dimIssue)
  }

  const temperature = finiteOrUndefined(form.params.temperature)
  if (temperature !== undefined) {
    const min = form.capability.temperature_min
    const max = form.capability.temperature_max
    if (typeof min === 'number' && typeof max === 'number') {
      if (temperature < min || temperature > max) {
        issues.push(`temperature 需在 ${min} – ${max} 之间`)
      }
    }
  }

  return issues
}

export function formatElapsedMs(ms: number): string {
  if (!Number.isFinite(ms) || ms < 0) return '—'
  if (ms < 1000) return `${Math.round(ms)} ms`
  return `${(ms / 1000).toFixed(2)} s`
}

function formatClampValue(value: unknown): string {
  if (typeof value === 'number') return String(value)
  if (typeof value === 'string') return value
  if (value === null || value === undefined) return '—'
  try {
    return JSON.stringify(value)
  } catch {
    return String(value)
  }
}

/** 测试连接返回的 clamped 列表，每条一句话：temperature: 0.9 → 1（超出上限）。 */
export function formatClampedItem(item: ModelProbeClamp): string {
  const head = `${item.field}: ${formatClampValue(item.requested)} → ${formatClampValue(item.applied)}`
  return item.reason ? `${head}（${item.reason}）` : head
}
