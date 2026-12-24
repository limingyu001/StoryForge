import type {
  AssetLibrarySettingSource,
  AssetLibrarySettings,
  AssetLibrarySettingsUpdatePayload,
  AssetLibraryTestResponse,
} from '@/types/assetLibrarySettings'

export const ASSET_LIBRARY_HOT_APPLY_NOTICE = '保存后即时生效，无需重启后端'

export const ASSET_LIBRARY_ENV_NOTICE =
  'Host 头覆盖与 TLS 证书校验可在本页「连接选项」中配置，保存后即时生效；超时与缓存仍是部署级配置。'

export const ASSET_LIBRARY_AGENT_KEY_NOT_CONFIGURED = 'ASSET_LIBRARY_AGENT_KEY_NOT_CONFIGURED'
export const ASSET_LIBRARY_BASE_URL_NOT_CONFIGURED = 'ASSET_LIBRARY_BASE_URL_NOT_CONFIGURED'

export interface AssetLibraryFormInput {
  baseUrl: string
  savedBaseUrl: string
  agentKeyInput: string
  clearAgentKey: boolean
  savedAgentKeyConfigured: boolean
  hostHeader?: string
  savedHostHeader?: string
  verifyTls?: boolean
  savedVerifyTls?: boolean
}

export type AssetLibraryStatusTone = 'set' | 'partial' | 'unset'

export interface AssetLibraryStatusSummary {
  tone: AssetLibraryStatusTone
  label: string
  source: string
}

/** 来源文案：none→未配置，env_migration→.env 迁移，settings→设置页保存。 */
export function assetLibrarySourceLabel(
  source: AssetLibrarySettingSource | string | null | undefined,
): string {
  if (source === 'settings') return '设置页保存'
  if (source === 'env_migration') return '.env 迁移'
  if (source === 'none') return '未配置'
  return '未标注'
}

/** 顶部整体状态：两项都配置为「已配置」，只配一项为「未完整配置」。 */
export function assetLibraryStatusSummary(
  settings: AssetLibrarySettings | null | undefined,
): AssetLibraryStatusSummary {
  if (!settings) {
    return { tone: 'unset', label: '未配置', source: '来源：未配置' }
  }

  const baseConfigured = Boolean(settings.base_url.configured)
  const keyConfigured = Boolean(settings.agent_key.configured)
  let tone: AssetLibraryStatusTone = 'unset'
  let label = '未配置'
  if (baseConfigured && keyConfigured) {
    tone = 'set'
    label = '已配置'
  } else if (baseConfigured || keyConfigured) {
    tone = 'partial'
    label = '未完整配置'
  }

  const baseSource = assetLibrarySourceLabel(settings.base_url.source)
  const keySource = assetLibrarySourceLabel(settings.agent_key.source)
  const source =
    baseSource === keySource
      ? `来源：${baseSource}`
      : `来源：地址 ${baseSource} · Key ${keySource}`

  return { tone, label, source }
}

/**
 * 计算本次保存的增量 payload：
 * - base_url 与原值不同才带（空串表示清空）；
 * - agent_key 输入非空才带新值；
 * - 未输入新 Key 且标记清除时带 clear_agent_key=true。
 */
export function buildAssetLibraryUpdatePayload(
  input: AssetLibraryFormInput,
): AssetLibrarySettingsUpdatePayload {
  const payload: AssetLibrarySettingsUpdatePayload = {}

  const nextBaseUrl = input.baseUrl.trim()
  const savedBaseUrl = input.savedBaseUrl.trim()
  if (nextBaseUrl !== savedBaseUrl) {
    payload.base_url = nextBaseUrl
  }

  const nextAgentKey = input.agentKeyInput.trim()
  if (nextAgentKey) {
    payload.agent_key = nextAgentKey
  } else if (input.clearAgentKey && input.savedAgentKeyConfigured) {
    payload.clear_agent_key = true
  }

  const nextHostHeader = (input.hostHeader ?? '').trim()
  const savedHostHeader = (input.savedHostHeader ?? '').trim()
  if (nextHostHeader !== savedHostHeader) {
    payload.host_header = nextHostHeader
  }

  const nextVerifyTls = input.verifyTls ?? true
  const savedVerifyTls = input.savedVerifyTls ?? true
  if (nextVerifyTls !== savedVerifyTls) {
    payload.verify_tls = nextVerifyTls
  }

  return payload
}

export function isAssetLibraryDirty(input: AssetLibraryFormInput): boolean {
  return Object.keys(buildAssetLibraryUpdatePayload(input)).length > 0
}

/** 空串表示允许清空；非空必须是 http(s) 地址。 */
export function validateAssetLibraryBaseUrl(value: string): string {
  const trimmed = value.trim()
  if (!trimmed) return ''
  if (/\s/.test(trimmed) || !/^https?:\/\/[^/?#\s]+/i.test(trimmed)) {
    return '素材库地址需要以 http:// 或 https:// 开头'
  }
  return ''
}

/** Host 头只允许主机名（可带 :端口），不能包含协议、路径或空白。 */
export function validateAssetLibraryHostHeader(value: string): string {
  const trimmed = value.trim()
  if (!trimmed) return ''
  if (trimmed.length > 255) return 'Host 头不能超过 255 个字符'
  if (!/^[A-Za-z0-9.-]+(?::[0-9]{1,5})?$/.test(trimmed)) {
    return 'Host 头格式不正确，只填写主机名（可带 :端口），不要带协议或路径'
  }
  if (trimmed.includes(':')) {
    const port = Number(trimmed.slice(trimmed.lastIndexOf(':') + 1))
    if (!Number.isInteger(port) || port < 1 || port > 65535) {
      return 'Host 头中的端口必须在 1-65535 之间'
    }
  }
  return ''
}

export interface AssetLibraryTestFailure {
  title: string
  detail: string
}

/** 测试失败时统一指向 AI Agent Key 问题，并保留后端的 message / code。 */
export function describeAssetLibraryTestFailure(
  result: Pick<AssetLibraryTestResponse, 'code' | 'message'>,
): AssetLibraryTestFailure {
  const message = (result.message ?? '').trim()
  if (result.code === ASSET_LIBRARY_AGENT_KEY_NOT_CONFIGURED) {
    return {
      title: 'AI Agent Key 未配置',
      detail: message || '请先配置并保存 AI Agent Key，再测试连接。',
    }
  }
  if (result.code === ASSET_LIBRARY_BASE_URL_NOT_CONFIGURED) {
    return {
      title: '素材库地址未配置，无法验证 AI Agent Key',
      detail: message || '请先配置并保存素材库地址，再测试 AI Agent Key。',
    }
  }
  if (result.code === 'ASSET_LIBRARY_ENDPOINT_NOT_FOUND') {
    return {
      title: '素材库地址不正确，无法验证 AI Agent Key',
      detail: message || '请检查素材库地址是否为正确的 API 根地址。',
    }
  }
  if (result.code === 'ASSET_LIBRARY_TIMEOUT') {
    return {
      title: '测试 AI Agent Key 超时',
      detail: message || '连接在线素材库超时，请检查网络或稍后重试。',
    }
  }
  if (result.code === 'ASSET_LIBRARY_UNREACHABLE') {
    return {
      title: '无法连接素材库，AI Agent Key 未验证',
      detail: message || '请检查素材库地址和网络后重试。',
    }
  }
  if (
    result.code === 'ASSET_LIBRARY_UPSTREAM_ERROR' ||
    result.code === 'ASSET_LIBRARY_HTTP_ERROR' ||
    result.code === 'ASSET_LIBRARY_INVALID_RESPONSE'
  ) {
    return {
      title: '素材库响应异常，AI Agent Key 未验证',
      detail: message || '在线素材库返回异常响应，请稍后重试。',
    }
  }
  return {
    title: 'AI Agent Key 不可用',
    detail: message || 'AI Agent Key 校验失败，请检查已保存的 Key 后重试。',
  }
}
