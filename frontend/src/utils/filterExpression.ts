// Safe evaluator for declarative filter manifests. It mirrors the Python
// evaluator in backend/app/effect_library/expressions.py; never use eval().

import type { FilterRendererDefinition } from '@/types/editing'

interface Token {
  type: 'number' | 'name' | 'op' | 'punct'
  value: string
  number?: number
}

const CONSTANTS: Record<string, number> = {
  PI: Math.PI,
  E: Math.E,
}

function tokenize(source: string): Token[] {
  const tokens: Token[] = []
  let index = 0
  while (index < source.length) {
    const char = source[index]
    if (/\s/.test(char)) {
      index += 1
      continue
    }
    if (/[0-9.]/.test(char)) {
      const start = index
      while (index < source.length && /[0-9.]/.test(source[index])) index += 1
      if (index < source.length && /[eE]/.test(source[index])) {
        index += 1
        if (source[index] === '+' || source[index] === '-') index += 1
        while (index < source.length && /[0-9]/.test(source[index])) index += 1
      }
      const value = Number(source.slice(start, index))
      if (!Number.isFinite(value)) throw new Error('数字格式错误')
      tokens.push({ type: 'number', value: source.slice(start, index), number: value })
      continue
    }
    if (/[A-Za-z_]/.test(char)) {
      const start = index
      while (index < source.length && /[A-Za-z0-9_]/.test(source[index])) index += 1
      tokens.push({ type: 'name', value: source.slice(start, index) })
      continue
    }
    const two = source.slice(index, index + 2)
    if (['<=', '>=', '==', '!=', '&&', '||'].includes(two)) {
      tokens.push({ type: 'op', value: two })
      index += 2
      continue
    }
    if ('+-*/%<>!?:'.includes(char)) {
      tokens.push({ type: 'op', value: char })
      index += 1
      continue
    }
    if ('(),'.includes(char)) {
      tokens.push({ type: 'punct', value: char })
      index += 1
      continue
    }
    throw new Error(`不支持的字符：${char}`)
  }
  return tokens
}

class Parser {
  private position = 0

  constructor(
    private tokens: Token[],
    private variables: Record<string, number>,
  ) {}

  parse(): number {
    const value = this.parseExpression()
    if (this.position !== this.tokens.length) {
      throw new Error('表达式末尾有多余内容')
    }
    return value
  }

  private peek(): Token | undefined {
    return this.tokens[this.position]
  }

  private take(): Token {
    const token = this.tokens[this.position]
    if (!token) throw new Error('表达式意外结束')
    this.position += 1
    return token
  }

  private matchOp(value: string): boolean {
    if (this.peek()?.type === 'op' && this.peek()?.value === value) {
      this.position += 1
      return true
    }
    return false
  }

  private parseExpression(): number {
    const condition = this.parseOr()
    if (this.matchOp('?')) {
      const whenTrue = this.parseExpression()
      if (!this.matchOp(':')) throw new Error('条件表达式缺少冒号')
      const whenFalse = this.parseExpression()
      return condition !== 0 ? whenTrue : whenFalse
    }
    return condition
  }

  private parseOr(): number {
    let left = this.parseAnd()
    while (this.matchOp('||')) {
      const right = this.parseAnd()
      left = left !== 0 || right !== 0 ? 1 : 0
    }
    return left
  }

  private parseAnd(): number {
    let left = this.parseCompare()
    while (this.matchOp('&&')) {
      const right = this.parseCompare()
      left = left !== 0 && right !== 0 ? 1 : 0
    }
    return left
  }

  private parseCompare(): number {
    let left = this.parseAdd()
    while (true) {
      const token = this.peek()
      if (token?.type !== 'op' || !['<', '<=', '>', '>=', '==', '!='].includes(token.value)) {
        break
      }
      this.take()
      const right = this.parseAdd()
      if (token.value === '<') left = left < right ? 1 : 0
      else if (token.value === '<=') left = left <= right ? 1 : 0
      else if (token.value === '>') left = left > right ? 1 : 0
      else if (token.value === '>=') left = left >= right ? 1 : 0
      else if (token.value === '==') left = left === right ? 1 : 0
      else left = left !== right ? 1 : 0
    }
    return left
  }

  private parseAdd(): number {
    let left = this.parseMul()
    while (true) {
      if (this.matchOp('+')) left += this.parseMul()
      else if (this.matchOp('-')) left -= this.parseMul()
      else break
    }
    return left
  }

  private parseMul(): number {
    let left = this.parseUnary()
    while (true) {
      if (this.matchOp('*')) left *= this.parseUnary()
      else if (this.matchOp('/')) {
        const right = this.parseUnary()
        left = Math.abs(right) > 1e-9 ? left / right : 0
      } else if (this.matchOp('%')) {
        const right = this.parseUnary()
        left = Math.abs(right) > 1e-9 ? left % right : 0
      } else break
    }
    return left
  }

  private parseUnary(): number {
    if (this.matchOp('+')) return this.parseUnary()
    if (this.matchOp('-')) return -this.parseUnary()
    if (this.matchOp('!')) return this.parseUnary() === 0 ? 1 : 0
    return this.parsePrimary()
  }

  private parsePrimary(): number {
    const token = this.take()
    if (token.type === 'number') return token.number ?? 0
    if (token.type === 'punct' && token.value === '(') {
      const value = this.parseExpression()
      const closing = this.take()
      if (closing.value !== ')') throw new Error('缺少右括号')
      return value
    }
    if (token.type === 'name') {
      if (this.peek()?.value === '(') {
        this.take()
        const args: number[] = []
        if (this.peek()?.value !== ')') {
          args.push(this.parseExpression())
          while (this.peek()?.value === ',') {
            this.take()
            args.push(this.parseExpression())
          }
        }
        const closing = this.take()
        if (closing.value !== ')') throw new Error('缺少右括号')
        return callFunction(token.value, args)
      }
      if (token.value in CONSTANTS) return CONSTANTS[token.value]
      return this.variables[token.value] ?? 0
    }
    throw new Error(`不支持的表达式片段：${token.value}`)
  }
}

function safeSqrt(value: number): number {
  return value > 0 ? Math.sqrt(value) : 0
}

function safePow(base: number, exponent: number): number {
  if (Math.abs(exponent) > 16 || Math.abs(base) > 1e6) return 0
  const result = base ** exponent
  return Number.isFinite(result) ? result : 0
}

function smoothstep(edge0: number, edge1: number, value: number): number {
  if (Math.abs(edge1 - edge0) < 1e-9) return value < edge0 ? 0 : 1
  const t = Math.min(1, Math.max(0, (value - edge0) / (edge1 - edge0)))
  return t * t * (3 - 2 * t)
}

function callFunction(name: string, args: number[]): number {
  switch (name) {
    case 'clamp':
      return Math.min(args[2] ?? 1, Math.max(args[1] ?? 0, args[0] ?? 0))
    case 'min':
      return Math.min(...args)
    case 'max':
      return Math.max(...args)
    case 'abs':
      return Math.abs(args[0] ?? 0)
    case 'floor':
      return Math.floor(args[0] ?? 0)
    case 'ceil':
      return Math.ceil(args[0] ?? 0)
    case 'round':
      return Math.round(args[0] ?? 0)
    case 'sqrt':
      return safeSqrt(args[0] ?? 0)
    case 'pow':
      return safePow(args[0] ?? 0, args[1] ?? 0)
    case 'exp': {
      const value = args[0] ?? 0
      return Math.exp(Math.min(20, value))
    }
    case 'log':
      return (args[0] ?? 0) > 0 ? Math.log(args[0]) : 0
    case 'sin':
      return Math.sin(args[0] ?? 0)
    case 'cos':
      return Math.cos(args[0] ?? 0)
    case 'tan':
      return Math.tan(args[0] ?? 0)
    case 'mix':
      return (args[0] ?? 0) + ((args[1] ?? 0) - (args[0] ?? 0)) * (args[2] ?? 0)
    case 'step':
      return (args[1] ?? 0) >= (args[0] ?? 0) ? 1 : 0
    case 'smoothstep':
      return smoothstep(args[0] ?? 0, args[1] ?? 1, args[2] ?? 0)
    default:
      throw new Error(`不支持的函数：${name}`)
  }
}

export function evaluateFilterExpression(
  source: string,
  variables: Record<string, number>,
): number {
  const value = new Parser(tokenize(source), variables).parse()
  if (!Number.isFinite(value)) return 0
  return Math.min(1e6, Math.max(-1e6, value))
}

export interface ResolvedSpatialOperation {
  kind: 'gaussian_blur' | 'sharpen'
  value: number
}

export interface ResolvedFilterPrimitive {
  matrix: number[] | null
  curveR: number[] | null
  curveG: number[] | null
  curveB: number[] | null
  spatial: ResolvedSpatialOperation[]
  lutSize: number | null
  lutMix: number
}

const IDENTITY_MATRIX = [
  1, 0, 0, 0, 0,
  0, 1, 0, 0, 0,
  0, 0, 1, 0, 0,
  0, 0, 0, 1, 0,
]

function resolveMatrix(
  raw: Array<number | string>,
  variables: Record<string, number>,
  mix: number,
): number[] {
  const values = [...IDENTITY_MATRIX]
  raw.forEach((entry, index) => {
    if (typeof entry === 'string') {
      values[index] = evaluateFilterExpression(entry, variables)
    } else if (Number.isFinite(entry)) {
      values[index] = entry
    }
  })
  const mixed = values.map(
    (value, index) => IDENTITY_MATRIX[index] * (1 - mix) + value * mix,
  )
  mixed[3] = 0
  mixed[8] = 0
  mixed[13] = 0
  mixed[15] = 0
  mixed[16] = 0
  mixed[17] = 0
  mixed[18] = 1
  mixed[19] = 0
  return mixed
}

function resolveCurve(
  source: string,
  channel: 'r' | 'g' | 'b',
  variables: Record<string, number>,
  mix: number,
): number[] {
  const samples: number[] = []
  for (let index = 0; index < 256; index += 1) {
    const x = index / 255
    let value = evaluateFilterExpression(source, { ...variables, [channel]: x })
    value = Math.min(1, Math.max(0, value))
    samples.push(x * (1 - mix) + value * mix)
  }
  return samples
}

export function resolveFilterPrimitive(
  renderer: FilterRendererDefinition,
  effectParams: Record<string, number>,
): ResolvedFilterPrimitive | null {
  const variables: Record<string, number> = {}
  for (const [name, value] of Object.entries(effectParams)) {
    variables[`p_${name}`] = Number.isFinite(value) ? value : 0
  }
  const mixParam = renderer.mix_param
  const mix = Math.min(
    1,
    Math.max(
      0,
      mixParam ? variables[`p_${mixParam}`] ?? renderer.mix ?? 1 : renderer.mix ?? 1,
    ),
  )
  try {
    const matrix = renderer.matrix
      ? resolveMatrix(renderer.matrix, variables, mix)
      : null
    const curves = renderer.curves ?? {}
    const curveR = curves.r ? resolveCurve(curves.r, 'r', variables, mix) : null
    const curveG = curves.g ? resolveCurve(curves.g, 'g', variables, mix) : null
    const curveB = curves.b ? resolveCurve(curves.b, 'b', variables, mix) : null
    const spatial = (renderer.spatial ?? []).map((operation) => {
      const value =
        operation.param && variables[`p_${operation.param}`] !== undefined
          ? variables[`p_${operation.param}`]
          : operation.kind === 'gaussian_blur'
            ? operation.radius ?? 4
            : operation.amount ?? 0.5
      return {
        kind: operation.kind,
        value: Math.max(0, Math.min(operation.kind === 'gaussian_blur' ? 128 : 4, value)),
      }
    })
    const lutSize = renderer.lut_size && renderer.lut_size > 1 ? renderer.lut_size : null
    if (!matrix && !curveR && !curveG && !curveB && !spatial.length && !lutSize) {
      return null
    }
    return { matrix, curveR, curveG, curveB, spatial, lutSize, lutMix: mix }
  } catch {
    return null
  }
}