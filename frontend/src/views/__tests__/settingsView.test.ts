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
import type {
  AssetLibrarySettings,
  AssetLibraryTestResponse,
} from '@/types/assetLibrarySettings'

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
import { useAssetLibrarySettingsStore } from '@/stores/assetLibrarySettings'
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

function makeAssetSettings(
  overrides: Partial<AssetLibrarySettings> = {},
): AssetLibrarySettings {
  return {
    base_url: {
      configured: true,
      value: 'https://host/storyforge/api/v1',
      source: 'settings',
    },
    agent_key: { configured: true, masked: 'sf...9f3c', source: 'settings' },
    legacy_migrated_at: null,
    updated_at: '2026-01-01T00:00:00+08:00',
    apply_mode: 'hot',
    restart_required: false,
    ...overrides,
  }
}

interface RenderSettingsOptions {
  purposes?: PurposeModelSettings[]
  assetSettings?: AssetLibrarySettings | null
  assetTestResult?: AssetLibraryTestResponse | null
  assetTestError?: string
  assetLoadError?: string
}

async function renderSettings(options: RenderSettingsOptions = {}): Promise<string> {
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
  store.purposes = options.purposes ?? PURPOSES
  store.catalog = CATALOG

  const assetStore = useAssetLibrarySettingsStore()
  if (options.assetSettings !== undefined) assetStore.settings = options.assetSettings
  if (options.assetTestResult !== undefined) assetStore.testResult = options.assetTestResult
  if (options.assetTestError !== undefined) assetStore.testError = options.assetTestError
  if (options.assetLoadError !== undefined) assetStore.loadError = options.assetLoadError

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
    const html = await renderSettings({ purposes: [], assetSettings: null })
    expect(html).toContain('还没有可配置的模型用途')
    expect(html).not.toContain('settings-purpose--director')
  })

  it('renders local tabs as tablist/tab/tabpanel and defaults to 模型设置', async () => {
    const html = await renderSettings()
    expect(html).toContain('role="tablist"')
    expect(html.match(/role="tab"/g)?.length).toBe(2)
    expect(html).toContain('id="settings-tab-models"')
    expect(html).toContain('id="settings-tab-asset-library"')
    expect(html).toContain('>模型设置<')
    expect(html).toContain('>在线素材库<')
    expect(html.match(/role="tabpanel"/g)?.length).toBe(2)
    expect(html).toContain('id="settings-panel-models"')
    expect(html).toContain('id="settings-panel-asset-library"')
    expect(html).toMatch(/id="settings-tab-models"[^>]*aria-selected="true"/)
    expect(html).toMatch(/id="settings-tab-asset-library"[^>]*aria-selected="false"/)
    // 当前页签是模型设置，素材库面板用 v-show 隐藏但仍保留在 DOM 里。
    expect(html).toMatch(/id="settings-panel-models"[^>]*style=""/)
    expect(html).toMatch(/id="settings-panel-asset-library"[^>]*style="display:none;?"/)
  })

  it('shows model setting source labels and falls back when source is missing', async () => {
    const html = await renderSettings({
      purposes: [
        makePurpose({
          purpose: 'director',
          label: '导演',
          source: 'settings',
          api_key_set: true,
          api_key_masked: 'sk-...1111',
        }),
        makePurpose({ purpose: 'editor', label: '剪辑', source: 'env_migration' }),
        makePurpose({ purpose: 'vision', label: '视觉', source: 'none' }),
        makePurpose({ purpose: 'tts', label: 'TTS' }),
      ],
    })
    expect(html).toContain('来源：设置页保存')
    expect(html).toContain('来源：首次迁移')
    expect(html).toContain('来源：未配置')
    expect(html).toContain('来源：未标注')
    expect(html).toContain('data-source="settings"')
    expect(html).toContain('sk-...1111')
    expect(html).toContain('保存后下次模型调用生效，无需重启后端')
  })

  it('renders asset library overall status, sources, masked key and hot-apply notices', async () => {
    const html = await renderSettings({
      purposes: [],
      assetSettings: makeAssetSettings({
        base_url: {
          configured: true,
          value: 'https://saved-host.example/storyforge/api/v1',
          source: 'settings',
        },
        agent_key: { configured: true, masked: 'sf...9f3c', source: 'settings' },
      }),
    })
    expect(html).toContain('在线素材库')
    expect(html).toContain('已配置')
    expect(html).toContain('来源：设置页保存')
    expect(html).toContain('保存后即时生效，无需重启后端')
    expect(html).toContain('Host 头覆盖与 TLS 证书校验可在本页')
    expect(html).toContain('超时与缓存仍是部署级配置')
    expect(html).toContain('连接选项')
    expect(html).toContain('Host 头')
    expect(html).toContain('跳过 TLS 证书校验')
    expect(html).toContain('素材库地址')
    expect(html).toContain('上游 API 根地址，例如')
    expect(html).toContain('https://host/storyforge/api/v1')
    expect(html).toContain('AI Agent Key')
    expect(html).toContain('仅用于搜索、浏览和下载素材，供素材面板与导演/剪辑 Agent 使用')
    expect(html).toContain('当前已保存')
    expect(html).toContain('sf...9f3c')
    expect(html).toContain('留空不修改')
    expect(html).toContain('清除已保存的 Key')
    expect(html).not.toContain('管理员 Key')
    expect(html).not.toContain('素材库后台管理')
    expect(html).not.toContain('value="sf...9f3c"')
    expect(html).not.toContain(RAW_SECRET)
  })

  it('renders 未完整配置 and mixed source summary for partially configured asset library', async () => {
    const html = await renderSettings({
      purposes: [],
      assetSettings: makeAssetSettings({
        base_url: {
          configured: true,
          value: 'https://legacy-host.example/api/v1',
          source: 'env_migration',
        },
        agent_key: { configured: false, masked: null, source: 'none' },
      }),
    })
    expect(html).toContain('未完整配置')
    expect(html).toContain('来源：地址 .env 迁移 · Key 未配置')
    expect(html).toContain('来源：.env 迁移')
    expect(html).toContain('当前未保存 AI Agent Key')
    expect(html).not.toContain('清除已保存的 Key')
  })

  it('renders 未配置 when neither asset library field is configured', async () => {
    const html = await renderSettings({
      purposes: [],
      assetSettings: makeAssetSettings({
        base_url: { configured: false, value: '', source: 'none' },
        agent_key: { configured: false, masked: null, source: 'none' },
      }),
    })
    expect(html).toContain('未配置')
    expect(html).toContain('来源：未配置')
    expect(html).toContain('当前未保存 AI Agent Key')
  })

  it('renders asset test success with elapsed time and AI Agent Key 可用', async () => {
    const html = await renderSettings({
      purposes: [],
      assetSettings: makeAssetSettings(),
      assetTestResult: {
        ok: true,
        code: null,
        message: 'AI Agent Key 可用',
        elapsed_ms: 85,
      },
    })
    expect(html).toContain('连接成功')
    expect(html).toContain('AI Agent Key 可用')
    expect(html).toContain('耗时 85 ms')
  })

  it('renders asset test failures as AI Agent Key problems with message and code', async () => {
    const base = { purposes: [], assetSettings: makeAssetSettings() }

    const keyMissing = await renderSettings({
      ...base,
      assetTestResult: {
        ok: false,
        code: 'ASSET_LIBRARY_AGENT_KEY_NOT_CONFIGURED',
        message: 'AI Agent Key 未配置，请先保存',
        elapsed_ms: 4,
      },
    })
    expect(keyMissing).toContain('连接失败')
    expect(keyMissing).toContain('AI Agent Key 未配置')
    expect(keyMissing).toContain('AI Agent Key 未配置，请先保存')
    expect(keyMissing).toContain('错误码：ASSET_LIBRARY_AGENT_KEY_NOT_CONFIGURED')

    const urlMissing = await renderSettings({
      ...base,
      assetTestResult: {
        ok: false,
        code: 'ASSET_LIBRARY_BASE_URL_NOT_CONFIGURED',
        message: '素材库地址未配置',
        elapsed_ms: 2,
      },
    })
    expect(urlMissing).toContain('素材库地址未配置，无法验证 AI Agent Key')
    expect(urlMissing).toContain('素材库地址未配置')
    expect(urlMissing).toContain('错误码：ASSET_LIBRARY_BASE_URL_NOT_CONFIGURED')

    const generic = await renderSettings({
      ...base,
      assetTestResult: {
        ok: false,
        code: 'UPSTREAM_401',
        message: '上游素材库返回 401：AI Agent Key 无效',
        elapsed_ms: 31,
      },
    })
    expect(generic).toContain('AI Agent Key 不可用')
    expect(generic).toContain('上游素材库返回 401：AI Agent Key 无效')
  })

  it('renders asset test request errors and load errors with retry', async () => {
    const html = await renderSettings({
      purposes: [],
      assetSettings: makeAssetSettings(),
      assetTestError: '请求超时，请稍后重试',
    })
    expect(html).toContain('测试请求失败：请求超时，请稍后重试')

    const loadError = await renderSettings({
      purposes: [],
      assetSettings: null,
      assetLoadError: '无法连接后端服务，请确认 FastAPI 已启动',
    })
    expect(loadError).toContain('在线素材库设置没有加载出来')
    expect(loadError).toContain('无法连接后端服务，请确认 FastAPI 已启动')
    expect(loadError).toContain('重试')
  })
})
