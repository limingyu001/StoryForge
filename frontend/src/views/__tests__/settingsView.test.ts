import { createSSRApp, defineComponent, h } from 'vue'
import { renderToString } from '@vue/server-renderer'
import { createPinia, setActivePinia } from 'pinia'
import ElementPlus, { ID_INJECTION_KEY, ZINDEX_INJECTION_KEY } from 'element-plus'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type {
  ModelCatalogResponse,
  ModelSettingsResponse,
  PurposeModelSettings,
} from '@/types/modelSettings'

const RAW_SECRET = 'sk-live-RAW-SECRET-abcdef123456'

const getModelSettings = vi.fn<() => Promise<ModelSettingsResponse>>()
const getModelCatalog = vi.fn<() => Promise<ModelCatalogResponse>>()
const updateModelSettings = vi.fn<(...args: unknown[]) => unknown>()
const testModelConnection = vi.fn<(...args: unknown[]) => unknown>()

// vi.mock 会被提升到文件顶部，工厂里必须用箭头包一层，不能直接引用上面的变量。
vi.mock('@/api/modelSettings', () => ({
  getModelSettings: () => getModelSettings(),
  getModelCatalog: () => getModelCatalog(),
  updateModelSettings: (...args: unknown[]) => updateModelSettings(...args),
  testModelConnection: (...args: unknown[]) => testModelConnection(...args),
}))

// 组件在 onMounted 里拉数据；SSR 不跑 onMounted，这里直接往 store 里灌数据。
import { useModelSettingsStore } from '@/stores/modelSettings'
import SettingsView from '@/views/SettingsView.vue'

function makePurpose(overrides: Partial<PurposeModelSettings> = {}): PurposeModelSettings {
  return {
    purpose: 'director',
    label: '导演',
    description: '负责分镜与镜头设计',
    provider: 'dashscope',
    protocol: 'openai',
    base_url: 'https://dashscope.aliyuncs.com/compatible-mode/v1',
    model: 'qwen3.8-flash',
    custom_model: false,
    api_key_set: false,
    api_key_masked: null,
    params: { temperature: 0.7, max_output_tokens: 4096, timeout_seconds: 120, max_retries: 2 },
    capability: {
      provider: 'dashscope',
      model: 'qwen3.8-flash',
      known: true,
      context_window_tokens: 131072,
      max_output_tokens: 8192,
      temperature_supported: true,
      temperature_min: 0,
      temperature_max: 1.5,
      max_tokens_field: 'max_tokens',
      json_modes: ['json_object'],
      tool_calling: true,
      vision_input: ['data_uri'],
      max_images_per_request: 8,
      image_max_edge_px: 1280,
      embedding_dim: null,
      input_char_budget: 262144,
    },
    capability_known: true,
    warnings: [],
    capability_overrides: null,
    updated_at: '2026-01-01T00:00:00+08:00',
    ...overrides,
  }
}

const PURPOSES: PurposeModelSettings[] = [
  makePurpose({ purpose: 'director', label: '导演' }),
  makePurpose({ purpose: 'editor', label: '剪辑' }),
  makePurpose({
    purpose: 'vision',
    label: '视觉',
    api_key_set: true,
    api_key_masked: 'sk-...9f3c',
    capability_known: false,
    warnings: ['模型能力未知，已使用保守默认值'],
  }),
  makePurpose({
    purpose: 'embedding',
    label: '向量',
    protocol: 'dashscope_native',
    params: { embedding_dim: 1024, timeout_seconds: 60, max_retries: 3 },
  }),
  makePurpose({
    purpose: 'asr',
    label: 'ASR',
    api_key_set: true,
    api_key_masked: 'sk-...asr1',
    params: { timeout_seconds: 120, max_retries: 3 },
  }),
  makePurpose({
    purpose: 'tts',
    label: 'TTS',
    api_key_set: true,
    api_key_masked: 'sk-...tts2',
    params: { timeout_seconds: 120, max_retries: 3 },
  }),
]

const CATALOG: ModelCatalogResponse = {
  providers: [
    {
      id: 'dashscope',
      label: '阿里云 DashScope（通义千问）',
      base_url: 'https://dashscope.aliyuncs.com/compatible-mode/v1',
      auth_header: 'bearer',
      max_tokens_field: 'max_tokens',
      temperature_min: 0,
      temperature_max: 2,
      json_modes: ['json_object', 'json_schema'],
      tool_calling: true,
      thinking_switch: 'enable_thinking',
      vision_input: ['data_uri'],
      max_images_per_request: 8,
      embedding_style: 'dashscope_native',
      embedding_dimensions_param: false,
      embedding_text_type: true,
      embedding_max_batch: 10,
      models: ['qwen3.8-flash', 'qwen3.8-max'],
    },
    {
      id: 'openai',
      label: 'OpenAI',
      base_url: 'https://api.openai.com/v1',
      auth_header: 'bearer',
      max_tokens_field: 'max_tokens',
      temperature_min: 0,
      temperature_max: 2,
      json_modes: ['json_object'],
      tool_calling: true,
      thinking_switch: 'reasoning_effort',
      vision_input: ['data_uri', 'http_url'],
      max_images_per_request: 10,
      embedding_style: 'openai',
      embedding_dimensions_param: true,
      embedding_text_type: false,
      embedding_max_batch: 128,
      models: ['gpt-4o', 'gpt-4o-mini'],
    },
  ],
  unknown_capability: {
    provider: 'custom',
    model: '',
    known: false,
    context_window_tokens: 32768,
    max_output_tokens: 4096,
    temperature_supported: true,
    temperature_min: 0,
    temperature_max: 1,
    max_tokens_field: 'max_tokens',
    json_modes: ['json_object'],
    tool_calling: false,
    vision_input: ['data_uri'],
    max_images_per_request: 4,
    image_max_edge_px: 1280,
    embedding_dim: null,
    input_char_budget: 104856,
  },
  embedding_dim_locked: 1024,
}

async function renderSettings(): Promise<string> {
  const app = createSSRApp(
    defineComponent({
      setup: () => () => h(SettingsView),
    }),
  )
  const pinia = createPinia()
  app.use(pinia)
  app.use(ElementPlus)
  app.provide(ID_INJECTION_KEY, { prefix: 1, current: 0 })
  app.provide(ZINDEX_INJECTION_KEY, { current: 0 })
  setActivePinia(pinia)

  const store = useModelSettingsStore()
  store.purposes = PURPOSES
  store.catalog = CATALOG

  return renderToString(app)
}

describe('SettingsView (SSR)', () => {
  beforeEach(() => {
    getModelSettings.mockReset()
    getModelCatalog.mockReset()
    updateModelSettings.mockReset()
    testModelConnection.mockReset()
  })

  it('renders one card per purpose with its title and description', async () => {
    const html = await renderSettings()

    for (const label of ['导演', '剪辑', '视觉', '向量', 'ASR', 'TTS']) {
      expect(html).toContain(`>${label}<`)
    }
    expect(html.match(/class="[^"]*settings-purpose["]/g)?.length).toBe(6)
    expect(html).toContain('settings-purpose--director')
    expect(html).toContain('settings-purpose--tts')
    expect(html).toContain('负责分镜与镜头设计')
  })

  it('shows the masked key for configured purposes and 未配置 otherwise', async () => {
    const html = await renderSettings()
    expect(html).toContain('sk-...9f3c')
    expect(html).toContain('sk-...asr1')
    expect(html).toContain('sk-...tts2')
    expect(html).toContain('未配置')
    expect(html).toContain('Key 只保存在后端，前端只显示脱敏值')
  })

  it('shows the unknown-capability warning only for the unknown model', async () => {
    const html = await renderSettings()
    expect(html).toContain('模型能力未知，已使用保守默认值')
    expect(html).toContain('上下文 32K')
    expect(html).toContain('最大输出 4K')
    // el-alert 只在能力未知的那张卡片里出现一次
    expect(html.match(/settings-purpose__alert/g)?.length).toBe(1)
  })

  it('renders the embedding / ASR / vision specific hints', async () => {
    const html = await renderSettings()
    expect(html).toContain('固定，改维度需迁移数据库')
    expect(html).toContain('更换 embedding 模型后需重新索引')
    expect(html).toContain('请求地址由 base_url 推导（{base_url}/chat/completions）')
    expect(html).toContain('图片一律以 base64 data URI 发送')
    expect(html).toContain('model_frame_max_width')
    expect(html).toContain('会发出一次真实小请求，产生少量费用')
  })

  it('keeps save / test buttons disabled-less but present with the expected copy', async () => {
    const html = await renderSettings()
    expect(html).toContain('测试连接')
    expect(html).toContain('保存')
    expect(html).toContain('高级参数')
    expect(html).toContain('还原')
  })

  it('never renders a raw api key string', async () => {
    const html = await renderSettings()
    expect(html).not.toContain(RAW_SECRET)
    expect(html).not.toContain('RAW-SECRET')
    // Key 输入框是密码框，且初值为空
    expect(html).toContain('type="password"')
    expect(html).not.toContain(`value="${RAW_SECRET}"`)
  })

  it('renders an empty state before the settings arrive', async () => {
    const app = createSSRApp(
      defineComponent({
        setup: () => () => h(SettingsView),
      }),
    )
    const pinia = createPinia()
    app.use(pinia)
    app.use(ElementPlus)
    app.provide(ID_INJECTION_KEY, { prefix: 1, current: 0 })
    app.provide(ZINDEX_INJECTION_KEY, { current: 0 })
    setActivePinia(pinia)

    const html = await renderToString(app)
    expect(html).toContain('还没有可配置的模型用途')
    expect(html).not.toContain('settings-purpose--director')
  })
})
