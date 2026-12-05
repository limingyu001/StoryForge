import type {
  EditingClipItem,
  EffectCatalogEntry,
} from '@/types/editing'
import { resolveFilterPrimitive, type ResolvedFilterPrimitive } from '@/utils/filterExpression'

export interface FilterPrimitive extends ResolvedFilterPrimitive {
  id: string
}

export function filterPrimitivesForItem(
  item: EditingClipItem,
  catalog: EffectCatalogEntry[],
): FilterPrimitive[] {
  const byType = new Map(catalog.map((entry) => [entry.type, entry]))
  const primitives: FilterPrimitive[] = []
  for (const effect of item.effects) {
    if (!effect.enabled) continue
    const entry = byType.get(effect.type)
    if (!entry?.renderer) continue
    const params: Record<string, number> = {}
    for (const [name, param] of Object.entries(effect.params)) {
      params[name] = typeof param.value === 'number' ? param.value : 0
    }
    for (const definition of entry.params ?? []) {
      if (params[definition.name] === undefined && typeof definition.default === 'number') {
        params[definition.name] = definition.default
      }
    }
    const resolved = resolveFilterPrimitive(entry.renderer, params)
    if (resolved) primitives.push({ id: effect.id, ...resolved })
  }
  return primitives
}

export function filterCssValue(filterId: string | null): string | undefined {
  return filterId ? `url(#${filterId})` : undefined
}