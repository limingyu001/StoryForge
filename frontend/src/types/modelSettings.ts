/**
 * 模型设置页的数据结构，字段名对齐后端 app/schemas/model_settings.py。
 * 后端从不返回明文 API Key，只返回脱敏提示。
 */

export type ModelPurpose = 'director' | 'editor' | 'vision' | 'embedding' | 'asr' | 'tts'

export type ModelProtocol = 'dashscope_native' | 'openai'

/** 模型配置来源；旧版后端可能不返回，前端按缺失回退显示。 */
export type ModelSettingSource = 'none' | 'env_migration' | 'settings'

export interface PurposeModelParams {
  temperature?: number
  max_output_tokens?: number
  timeout_seconds?: number
  max_retries?: number
  embedding_dim?: number
  batch_size?: number
  [key: string]: unknown
}

export interface ModelCapability {
  provider: string
  model: string
  known: boolean
  context_window_tokens: number
  max_output_tokens: number
  temperature_supported: boolean
  temperature_min: number
  temperature_max: number
  max_tokens_field: string
  json_modes: string[]
  tool_calling: boolean
  vision_input: string[]
  max_images_per_request: number
  image_max_edge_px?: number
  embedding_dim?: number | null
  input_char_budget?: number
  notes?: string
  [key: string]: unknown
}

export interface PurposeModelSettings {
  purpose: ModelPurpose
  label: string
  description: string | null
  provider: string
  protocol: string | null
  base_url: string
  model: string
  custom_model: boolean
  api_key_set: boolean
  api_key_masked: string | null
  params: PurposeModelParams
  capability: ModelCapability
  capability_known: boolean
  warnings: string[]
  capability_overrides: Record<string, unknown> | null
  updated_at: string | null
  source?: ModelSettingSource
}

export interface ModelSettingsResponse {
  purposes: PurposeModelSettings[]
  storage_path: string
  migrated_at: string | null
}

export interface PurposeSettingsUpdatePayload {
  purpose: ModelPurpose
  provider?: string
  protocol?: string
  base_url?: string
  model?: string
  custom_model?: boolean
  /** 只在用户填了新 Key 时带上；空串会被后端 422 拒绝。 */
  api_key?: string
  clear_api_key?: boolean
  params?: Record<string, unknown>
  capability_overrides?: Record<string, unknown>
}

export interface ModelSettingsUpdatePayload {
  purposes: PurposeSettingsUpdatePayload[]
}

export interface PurposeSettingsTestPayload {
  purpose: ModelPurpose
  provider?: string
  protocol?: string
  base_url?: string
  model?: string
  api_key?: string
  params?: Record<string, unknown>
  capability_overrides?: Record<string, unknown>
}

export interface ModelProbeClamp {
  field: string
  requested: unknown
  applied: unknown
  reason: string
}

export interface ModelProbeError {
  code: string
  message: string
  details?: Record<string, unknown> | null
}

export interface ModelProbeResponse {
  ok: boolean
  kind: string
  elapsed_ms: number
  echo_model: string
  capability: ModelCapability
  capability_known: boolean
  clamped: ModelProbeClamp[]
  message: string
  error: ModelProbeError | null
}

export interface CatalogProvider {
  id: string
  label: string
  base_url: string
  auth_header: string
  max_tokens_field: string
  temperature_min: number
  temperature_max: number
  json_modes: string[]
  tool_calling: boolean
  thinking_switch: string | null
  vision_input: string[]
  max_images_per_request: number
  embedding_style: string
  embedding_dimensions_param: boolean
  embedding_text_type: boolean
  embedding_max_batch: number
  models: string[]
}

export interface ModelCatalogResponse {
  providers: CatalogProvider[]
  unknown_capability: ModelCapability
  embedding_dim_locked: number
}

/** embedding 协议下拉的选项：后端只认这两种。 */
export const MODEL_PROTOCOL_OPTIONS: Array<{ value: ModelProtocol; label: string }> = [
  { value: 'dashscope_native', label: 'dashscope_native（阿里云原生）' },
  { value: 'openai', label: 'openai（OpenAI 兼容）' },
]
