export type SettingsTabId = 'models' | 'asset-library'

export interface SettingsTabOption {
  id: SettingsTabId
  label: string
}

export const SETTINGS_TABS: SettingsTabOption[] = [
  { id: 'models', label: '模型设置' },
  { id: 'asset-library', label: '在线素材库' },
]

/** 页签键盘导航：左右循环、Home/End 跳到首尾；其他按键返回 null。 */
export function resolveSettingsTabKey(
  current: SettingsTabId,
  key: string,
  tabs: SettingsTabOption[] = SETTINGS_TABS,
): SettingsTabId | null {
  if (!tabs.length) return null
  const index = Math.max(0, tabs.findIndex((tab) => tab.id === current))
  let nextIndex: number | null = null
  if (key === 'ArrowRight') nextIndex = (index + 1) % tabs.length
  else if (key === 'ArrowLeft') nextIndex = (index - 1 + tabs.length) % tabs.length
  else if (key === 'Home') nextIndex = 0
  else if (key === 'End') nextIndex = tabs.length - 1
  if (nextIndex === null) return null
  return tabs[nextIndex]?.id ?? null
}
