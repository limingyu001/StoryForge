/**
 * 在线素材库设置页的数据结构，字段名对齐 GET /api/settings/asset-library。
 * 后端只返回 AI Agent Key 的脱敏提示，绝不返回明文；本页只配置地址与 Agent Key。
 */

export type AssetLibrarySettingSource = 'none' | 'env_migration' | 'settings'

export interface AssetLibraryBaseUrlSetting {
  configured: boolean
  value: string
  source: AssetLibrarySettingSource
}

export interface AssetLibraryAgentKeySetting {
  configured: boolean
  masked: string | null
  source: AssetLibrarySettingSource
}

export interface AssetLibrarySettings {
  base_url: AssetLibraryBaseUrlSetting
  agent_key: AssetLibraryAgentKeySetting
  /** 是否校验上游 TLS 证书；旧后端未返回该字段时按 true 处理。 */
  verify_tls?: boolean
  /** 可选 Host 头覆盖，用于 IP 直连未备案/需特定虚拟主机的服务端。 */
  host_header?: string
  legacy_migrated_at: string | null
  updated_at: string | null
  apply_mode: string
  restart_required: boolean
}

export interface AssetLibrarySettingsUpdatePayload {
  /** 省略/null 保持；非空替换；空串清空。 */
  base_url?: string | null
  /** 省略/null 保持；非空替换。 */
  agent_key?: string | null
  /** 清空已保存的 AI Agent Key。 */
  clear_agent_key?: boolean
  /** 省略/null 保持；true/false 设置是否校验 TLS 证书。 */
  verify_tls?: boolean | null
  /** 省略/null 保持；空串清空；非空为纯主机名（可带 :端口）。 */
  host_header?: string | null
}

export interface AssetLibraryTestResponse {
  ok: boolean
  code: string | null
  message: string
  elapsed_ms: number
}
