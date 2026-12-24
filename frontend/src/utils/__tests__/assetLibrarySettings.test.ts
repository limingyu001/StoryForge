import { describe, expect, it } from 'vitest'

import type { AssetLibrarySettings } from '@/types/assetLibrarySettings'
import { modelSourceLabel } from '@/utils/modelSettings'
import {
  ASSET_LIBRARY_AGENT_KEY_NOT_CONFIGURED,
  ASSET_LIBRARY_BASE_URL_NOT_CONFIGURED,
  ASSET_LIBRARY_ENV_NOTICE,
  ASSET_LIBRARY_HOT_APPLY_NOTICE,
  assetLibrarySourceLabel,
  assetLibraryStatusSummary,
  buildAssetLibraryUpdatePayload,
  describeAssetLibraryTestFailure,
  isAssetLibraryDirty,
  validateAssetLibraryBaseUrl,
  validateAssetLibraryHostHeader,
} from '@/utils/assetLibrarySettings'

function makeSettings(
  overrides: Partial<AssetLibrarySettings> = {},
): AssetLibrarySettings {
  return {
    base_url: { configured: true, value: 'https://host/storyforge/api/v1', source: 'settings' },
    agent_key: { configured: true, masked: 'sf...9f3c', source: 'settings' },
    legacy_migrated_at: null,
    updated_at: '2026-01-01T00:00:00+08:00',
    apply_mode: 'hot',
    restart_required: false,
    ...overrides,
  }
}

const BASE_FORM = {
  baseUrl: 'https://host/storyforge/api/v1',
  savedBaseUrl: 'https://host/storyforge/api/v1',
  agentKeyInput: '',
  clearAgentKey: false,
  savedAgentKeyConfigured: true,
}

describe('在线素材库设置文案与来源', () => {
  it('固定说明包含即时生效与连接选项可编辑说明', () => {
    expect(ASSET_LIBRARY_HOT_APPLY_NOTICE).toBe('保存后即时生效，无需重启后端')
    expect(ASSET_LIBRARY_ENV_NOTICE).toContain('TLS 证书校验')
    expect(ASSET_LIBRARY_ENV_NOTICE).toContain('超时')
    expect(ASSET_LIBRARY_ENV_NOTICE).toContain('Host 头覆盖')
    expect(ASSET_LIBRARY_ENV_NOTICE).toContain('连接选项')
    expect(ASSET_LIBRARY_ENV_NOTICE).toContain('部署级配置')
  })

  it('把来源枚举映射为统一文案', () => {
    expect(assetLibrarySourceLabel('none')).toBe('未配置')
    expect(assetLibrarySourceLabel('env_migration')).toBe('.env 迁移')
    expect(assetLibrarySourceLabel('settings')).toBe('设置页保存')
    expect(assetLibrarySourceLabel(undefined)).toBe('未标注')
  })

  it('模型来源文案保持兼容：旧数据缺失 source 时回退为未标注', () => {
    expect(modelSourceLabel('settings')).toBe('设置页保存')
    expect(modelSourceLabel('env_migration')).toBe('首次迁移')
    expect(modelSourceLabel('none')).toBe('未配置')
    expect(modelSourceLabel(undefined)).toBe('未标注')
    expect(modelSourceLabel(null)).toBe('未标注')
  })

  it('顶部整体状态覆盖已配置 / 未完整配置 / 未配置', () => {
    expect(assetLibraryStatusSummary(makeSettings())).toEqual({
      tone: 'set',
      label: '已配置',
      source: '来源：设置页保存',
    })

    const partial = makeSettings({
      base_url: { configured: true, value: 'https://host', source: 'env_migration' },
      agent_key: { configured: false, masked: null, source: 'none' },
    })
    expect(assetLibraryStatusSummary(partial)).toEqual({
      tone: 'partial',
      label: '未完整配置',
      source: '来源：地址 .env 迁移 · Key 未配置',
    })

    const empty = makeSettings({
      base_url: { configured: false, value: '', source: 'none' },
      agent_key: { configured: false, masked: null, source: 'none' },
    })
    expect(assetLibraryStatusSummary(empty)).toEqual({
      tone: 'unset',
      label: '未配置',
      source: '来源：未配置',
    })

    const migrated = makeSettings({
      base_url: { configured: true, value: 'https://host', source: 'env_migration' },
      agent_key: { configured: true, masked: 'x...1234', source: 'env_migration' },
    })
    expect(assetLibraryStatusSummary(migrated).source).toBe('来源：.env 迁移')
    expect(assetLibraryStatusSummary(null).label).toBe('未配置')
  })
})

describe('素材库保存 payload', () => {
  it('没有任何变化时返回空 payload，dirty 为 false', () => {
    expect(buildAssetLibraryUpdatePayload(BASE_FORM)).toEqual({})
    expect(isAssetLibraryDirty(BASE_FORM)).toBe(false)
    expect(
      buildAssetLibraryUpdatePayload({
        ...BASE_FORM,
        baseUrl: '  https://host/storyforge/api/v1  ',
      }),
    ).toEqual({})
  })

  it('只带变化的 base_url，空串表示清空', () => {
    const changed = { ...BASE_FORM, baseUrl: ' https://new-host/storyforge/api/v1 ' }
    expect(buildAssetLibraryUpdatePayload(changed)).toEqual({
      base_url: 'https://new-host/storyforge/api/v1',
    })
    expect(isAssetLibraryDirty(changed)).toBe(true)

    expect(buildAssetLibraryUpdatePayload({ ...BASE_FORM, baseUrl: '   ' })).toEqual({
      base_url: '',
    })
  })

  it('只带新增的 agent_key，纯空白视为不修改', () => {
    expect(buildAssetLibraryUpdatePayload({ ...BASE_FORM, agentKeyInput: '  sk-new-key  ' })).toEqual({
      agent_key: 'sk-new-key',
    })
    expect(buildAssetLibraryUpdatePayload({ ...BASE_FORM, agentKeyInput: '   ' })).toEqual({})
    expect(isAssetLibraryDirty({ ...BASE_FORM, agentKeyInput: 'sk-new-key' })).toBe(true)
  })

  it('清除 Key 只在未输入新 Key 且已配置时带 clear_agent_key=true', () => {
    expect(buildAssetLibraryUpdatePayload({ ...BASE_FORM, clearAgentKey: true })).toEqual({
      clear_agent_key: true,
    })
    expect(
      buildAssetLibraryUpdatePayload({
        ...BASE_FORM,
        clearAgentKey: true,
        agentKeyInput: 'sk-new-key',
      }),
    ).toEqual({ agent_key: 'sk-new-key' })
    expect(
      buildAssetLibraryUpdatePayload({
        ...BASE_FORM,
        clearAgentKey: true,
        savedAgentKeyConfigured: false,
      }),
    ).toEqual({})
  })

  it('同时改地址与 Key 时只包含这两项', () => {
    expect(
      buildAssetLibraryUpdatePayload({
        ...BASE_FORM,
        baseUrl: 'https://another/api/v1',
        agentKeyInput: 'sk-next',
      }),
    ).toEqual({ base_url: 'https://another/api/v1', agent_key: 'sk-next' })
  })
})

describe('素材库地址校验与测试失败说明', () => {
  it('允许空串清空，非空必须是 http(s) 地址', () => {
    expect(validateAssetLibraryBaseUrl('')).toBe('')
    expect(validateAssetLibraryBaseUrl('  ')).toBe('')
    expect(validateAssetLibraryBaseUrl('https://host/storyforge/api/v1')).toBe('')
    expect(validateAssetLibraryBaseUrl('http://127.0.0.1:8080/api')).toBe('')
    expect(validateAssetLibraryBaseUrl('ftp://host/api')).toContain('http:// 或 https://')
    expect(validateAssetLibraryBaseUrl('host/storyforge/api/v1')).toContain('http:// 或 https://')
    expect(validateAssetLibraryBaseUrl('https://host /api')).toContain('http:// 或 https://')
  })

  it('测试失败统一指向 AI Agent Key 并保留后端 message/code', () => {
    const keyMissing = describeAssetLibraryTestFailure({
      code: ASSET_LIBRARY_AGENT_KEY_NOT_CONFIGURED,
      message: 'AI Agent Key 未配置',
    })
    expect(keyMissing.title).toContain('AI Agent Key 未配置')
    expect(keyMissing.detail).toBe('AI Agent Key 未配置')

    const baseMissing = describeAssetLibraryTestFailure({
      code: ASSET_LIBRARY_BASE_URL_NOT_CONFIGURED,
      message: '素材库地址未配置',
    })
    expect(baseMissing.title).toContain('素材库地址未配置')
    expect(baseMissing.title).toContain('AI Agent Key')
    expect(baseMissing.detail).toBe('素材库地址未配置')

    const rejected = describeAssetLibraryTestFailure({
      code: 'UPSTREAM_401',
      message: '上游素材库返回 401：AI Agent Key 无效',
    })
    expect(rejected.title).toBe('AI Agent Key 不可用')
    expect(rejected.detail).toBe('上游素材库返回 401：AI Agent Key 无效')

    const notFound = describeAssetLibraryTestFailure({
      code: 'ASSET_LIBRARY_ENDPOINT_NOT_FOUND',
      message: '接口不存在（HTTP 404）',
    })
    expect(notFound.title).toContain('素材库地址不正确')
    expect(notFound.title).toContain('AI Agent Key')
    expect(notFound.detail).toBe('接口不存在（HTTP 404）')

    const timeout = describeAssetLibraryTestFailure({
      code: 'ASSET_LIBRARY_TIMEOUT',
      message: '连接在线素材库超时',
    })
    expect(timeout.title).toContain('AI Agent Key')
    expect(timeout.title).toContain('超时')

    const unreachable = describeAssetLibraryTestFailure({
      code: 'ASSET_LIBRARY_UNREACHABLE',
      message: '无法连接',
    })
    expect(unreachable.title).toContain('AI Agent Key')
    expect(unreachable.title).toContain('未验证')

    const upstream = describeAssetLibraryTestFailure({
      code: 'ASSET_LIBRARY_UPSTREAM_ERROR',
      message: '服务异常（HTTP 500）',
    })
    expect(upstream.title).toContain('AI Agent Key')
    expect(upstream.title).toContain('未验证')

    const empty = describeAssetLibraryTestFailure({ code: null, message: '' })
    expect(empty.title).toBe('AI Agent Key 不可用')
    expect(empty.detail.length).toBeGreaterThan(0)
  })
})

describe('连接选项（Host 头与 TLS 校验）', () => {
  it('只在 host_header / verify_tls 变化时提交', () => {
    const changed = {
      ...BASE_FORM,
      hostHeader: ' storyforge.starring.asia ',
      savedHostHeader: '',
      verifyTls: false,
      savedVerifyTls: true,
    }
    expect(buildAssetLibraryUpdatePayload(changed)).toEqual({
      host_header: 'storyforge.starring.asia',
      verify_tls: false,
    })
    expect(isAssetLibraryDirty(changed)).toBe(true)

    expect(
      buildAssetLibraryUpdatePayload({
        ...BASE_FORM,
        hostHeader: 'storyforge.starring.asia',
        savedHostHeader: 'storyforge.starring.asia',
        verifyTls: false,
        savedVerifyTls: false,
      }),
    ).toEqual({})
  })

  it('Host 头为空表示清空，非法格式被拒绝', () => {
    expect(
      buildAssetLibraryUpdatePayload({
        ...BASE_FORM,
        hostHeader: '',
        savedHostHeader: 'storyforge.starring.asia',
      }),
    ).toEqual({ host_header: '' })

    expect(validateAssetLibraryHostHeader('')).toBe('')
    expect(validateAssetLibraryHostHeader('storyforge.starring.asia')).toBe('')
    expect(validateAssetLibraryHostHeader('127.0.0.1:8443')).toBe('')
    expect(validateAssetLibraryHostHeader('https://storyforge.starring.asia')).not.toBe('')
    expect(validateAssetLibraryHostHeader('evil.example\r\nX-Test: 1')).not.toBe('')
    expect(validateAssetLibraryHostHeader('host/path')).not.toBe('')
    expect(validateAssetLibraryHostHeader('host:99999')).not.toBe('')
  })
})
