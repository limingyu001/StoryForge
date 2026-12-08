import type {
  EditingClipItem,
  EditingOverlayItem,
  EffectCatalogEntry,
} from '@/types/editing'
import {
  resolveFilterPrimitive,
  type ResolvedFilterPrimitive,
} from '@/utils/filterExpression'

export interface FilterColorOperation {
  kind: 'matrix' | 'curves' | 'lut'
  matrix?: number[]
  curves?: [number[], number[], number[]]
  filterType?: string
  lutSize?: number
  mix?: number
}

export interface FilterSpatialOperation {
  kind: 'gaussian_blur' | 'sharpen'
  value: number
}

export interface SvgFilterPrimitive {
  id: string
  kind: 'matrix' | 'curves' | 'blur' | 'convolve'
  matrix?: string
  curveR?: string
  curveG?: string
  curveB?: string
  radius?: number
  kernel?: string
}

export interface ItemFilterPlan {
  itemId: string
  filterId: string
  colorOps: FilterColorOperation[]
  spatialOps: FilterSpatialOperation[]
  svgPrimitives: SvgFilterPrimitive[]
  hasLut: boolean
}

export interface FilterResolveResult {
  primitive: ResolvedFilterPrimitive
  effectType: string
  effectId: string
}

function tableValues(values: number[]): string {
  return values.map((value) => value.toFixed(5)).join(' ')
}

function numberList(values: number[]): string {
  return values.map((value) => value.toFixed(6)).join(' ')
}

let catalogRef: EffectCatalogEntry[] | null = null
let catalogByType = new Map<string, EffectCatalogEntry>()

function catalogMap(
  catalog: EffectCatalogEntry[],
): Map<string, EffectCatalogEntry> {
  if (catalog !== catalogRef) {
    catalogRef = catalog
    catalogByType = new Map(catalog.map((entry) => [entry.type, entry]))
  }
  return catalogByType
}

export function resolvedFiltersForItem(
  item: EditingClipItem | EditingOverlayItem,
  catalog: EffectCatalogEntry[],
): FilterResolveResult[] {
  const byType = catalogMap(catalog)
  const resolved: FilterResolveResult[] = []
  for (const effect of item.effects) {
    if (!effect.enabled) continue
    const entry = byType.get(effect.type)
    if (!entry?.renderer) continue
    const params: Record<string, number> = {}
    for (const [name, param] of Object.entries(effect.params)) {
      params[name] = typeof param.value === 'number' ? param.value : 0
    }
    for (const definition of entry.params ?? []) {
      if (
        params[definition.name] === undefined &&
        typeof definition.default === 'number'
      ) {
        params[definition.name] = definition.default
      }
    }
    const primitive = resolveFilterPrimitive(entry.renderer, params)
    if (primitive) {
      resolved.push({
        primitive,
        effectType: effect.type,
        effectId: effect.id,
      })
    }
  }
  return resolved
}

export function buildFilterPlan(
  item: EditingClipItem | EditingOverlayItem,
  catalog: EffectCatalogEntry[],
  frameScale: number,
): ItemFilterPlan | null {
  const filters = resolvedFiltersForItem(item, catalog)
  if (!filters.length) return null

  const colorOps: FilterColorOperation[] = []
  const spatialOps: FilterSpatialOperation[] = []
  const svgPrimitives: SvgFilterPrimitive[] = []
  let hasLut = false

  for (const { primitive, effectType } of filters) {
    if (primitive.matrix) {
      colorOps.push({ kind: 'matrix', matrix: primitive.matrix })
    }
    if (primitive.curveR || primitive.curveG || primitive.curveB) {
      const curves: [number[], number[], number[]] = [
        primitive.curveR ?? Array.from({ length: 256 }, (_, index) => index / 255),
        primitive.curveG ?? Array.from({ length: 256 }, (_, index) => index / 255),
        primitive.curveB ?? Array.from({ length: 256 }, (_, index) => index / 255),
      ]
      colorOps.push({ kind: 'curves', curves })
    }
    if (primitive.lutSize) {
      hasLut = true
      colorOps.push({
        kind: 'lut',
        filterType: effectType,
        lutSize: primitive.lutSize,
        mix: primitive.lutMix,
      })
    }
    for (const spatial of primitive.spatial) {
      spatialOps.push(spatial)
    }
  }

  if (hasLut) {
    // Color/LUT is handled by WebGL; SVG only adds spatial passes afterwards.
    for (const [index, spatial] of spatialOps.entries()) {
      svgPrimitives.push(
        spatialPrimitive(effectIdFromIndex(filters, index), spatial, frameScale),
      )
    }
  } else {
    let index = 0
    // Canonical order matches export: every color stage first, then spatial.
    for (const { primitive, effectId } of filters) {
      if (primitive.matrix) {
        svgPrimitives.push({
          id: `${effectId}-${index++}`,
          kind: 'matrix',
          matrix: numberList(primitive.matrix),
        })
      }
      if (primitive.curveR || primitive.curveG || primitive.curveB) {
        svgPrimitives.push({
          id: `${effectId}-${index++}`,
          kind: 'curves',
          curveR: tableValues(
            primitive.curveR ??
              Array.from({ length: 256 }, (_, i) => i / 255),
          ),
          curveG: tableValues(
            primitive.curveG ??
              Array.from({ length: 256 }, (_, i) => i / 255),
          ),
          curveB: tableValues(
            primitive.curveB ??
              Array.from({ length: 256 }, (_, i) => i / 255),
          ),
        })
      }
    }
    for (const { primitive, effectId } of filters) {
      for (const spatial of primitive.spatial) {
        svgPrimitives.push(spatialPrimitive(effectId, spatial, frameScale, index++))
      }
    }
  }

  return {
    itemId: item.id,
    filterId: `sf-filter-${item.id}`,
    colorOps,
    spatialOps,
    svgPrimitives,
    hasLut,
  }
}

function effectIdFromIndex(
  filters: FilterResolveResult[],
  index: number,
): string {
  return filters[Math.min(index, filters.length - 1)]?.effectId ?? 'spatial'
}

function spatialPrimitive(
  effectId: string,
  spatial: FilterSpatialOperation,
  frameScale: number,
  suffix = 0,
): SvgFilterPrimitive {
  if (spatial.kind === 'gaussian_blur') {
    return {
      id: `${effectId}-blur-${suffix}`,
      kind: 'blur',
      radius: Math.max(0, spatial.value * frameScale),
    }
  }
  const amount = Math.max(0, Math.min(4, spatial.value))
  const kernel = [
    0,
    -amount,
    0,
    -amount,
    1 + 4 * amount,
    -amount,
    0,
    -amount,
    0,
  ]
  return {
    id: `${effectId}-sharpen-${suffix}`,
    kind: 'convolve',
    kernel: numberList(kernel),
  }
}

export function filterCssValue(filterId: string | null): string | undefined {
  return filterId ? `url(#${filterId})` : undefined
}