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
}

export interface AssetLibraryTestResponse {
  ok: boolean
  code: string | null
  message: string
  elapsed_ms: number
}
