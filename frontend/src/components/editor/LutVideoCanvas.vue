<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'

import { getFilterLut } from '@/api/editing'
import type { FilterColorOperation } from '@/utils/filterPipeline'

const props = defineProps<{
  video: HTMLVideoElement | null
  ops: FilterColorOperation[]
  projectId: string
  active: boolean
}>()

const canvas = ref<HTMLCanvasElement | null>(null)
const failed = ref(false)
const failureReason = ref('')

let gl: WebGL2RenderingContext | null = null
let quad: WebGLBuffer | null = null
let videoTexture: WebGLTexture | null = null
let curveTexture: WebGLTexture | null = null
let lutTextures = new Map<string, WebGLTexture>()
let framebuffers: WebGLFramebuffer[] = []
let framebufferTextures: WebGLTexture[] = []
let programs: Record<string, WebGLProgram> = {}
let uniforms: Record<string, Record<string, WebGLUniformLocation | null>> = {}
let raf = 0
let width = 640
let height = 360
let lastVideoTime = -1
let lastOpsKey = ''
let dirty = true
let drawing = false

const VERTEX_SHADER = `#version 300 es
in vec2 a_pos;
out vec2 v_uv;
void main() {
  v_uv = a_pos * 0.5 + 0.5;
  gl_Position = vec4(a_pos, 0.0, 1.0);
}`

const COPY_SHADER = `#version 300 es
precision highp float;
in vec2 v_uv;
uniform sampler2D u_source;
out vec4 outColor;
void main() {
  outColor = texture(u_source, v_uv);
}`

const MATRIX_SHADER = `#version 300 es
precision highp float;
in vec2 v_uv;
uniform sampler2D u_source;
uniform mat3 u_matrix;
uniform vec3 u_offset;
out vec4 outColor;
void main() {
  vec4 source = texture(u_source, v_uv);
  outColor = vec4(clamp(u_matrix * source.rgb + u_offset, 0.0, 1.0), source.a);
}`

const CURVES_SHADER = `#version 300 es
precision highp float;
in vec2 v_uv;
uniform sampler2D u_source;
uniform sampler2D u_curves;
out vec4 outColor;
void main() {
  vec4 source = texture(u_source, v_uv);
  vec3 rgb;
  rgb.r = texture(u_curves, vec2(source.r, 1.0 / 6.0)).r;
  rgb.g = texture(u_curves, vec2(source.g, 3.0 / 6.0)).g;
  rgb.b = texture(u_curves, vec2(source.b, 5.0 / 6.0)).b;
  outColor = vec4(rgb, source.a);
}`

const LUT_SHADER = `#version 300 es
precision highp float;
precision highp sampler3D;
in vec2 v_uv;
uniform sampler2D u_source;
uniform sampler3D u_lut;
uniform float u_mix;
out vec4 outColor;
void main() {
  vec4 source = texture(u_source, v_uv);
  vec3 filtered = texture(u_lut, clamp(source.rgb, 0.0, 1.0)).rgb;
  vec3 rgb = mix(source.rgb, filtered, clamp(u_mix, 0.0, 1.0));
  outColor = vec4(rgb, source.a);
}`

function clampMix(value: number | undefined): number {
  return Math.max(0, Math.min(1, value ?? 1))
}

function compileProgram(fragmentSource: string): WebGLProgram {
  if (!gl) throw new Error('WebGL unavailable')
  const vertex = gl.createShader(gl.VERTEX_SHADER)
  const fragment = gl.createShader(gl.FRAGMENT_SHADER)
  if (!vertex || !fragment) throw new Error('shader allocation failed')
  gl.shaderSource(vertex, VERTEX_SHADER)
  gl.compileShader(vertex)
  if (!gl.getShaderParameter(vertex, gl.COMPILE_STATUS)) {
    throw new Error(gl.getShaderInfoLog(vertex) ?? 'vertex shader failed')
  }
  gl.shaderSource(fragment, fragmentSource)
  gl.compileShader(fragment)
  if (!gl.getShaderParameter(fragment, gl.COMPILE_STATUS)) {
    throw new Error(gl.getShaderInfoLog(fragment) ?? 'fragment shader failed')
  }
  const program = gl.createProgram()
  if (!program) throw new Error('program allocation failed')
  gl.attachShader(program, vertex)
  gl.attachShader(program, fragment)
  gl.bindAttribLocation(program, 0, 'a_pos')
  gl.linkProgram(program)
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
    throw new Error(gl.getProgramInfoLog(program) ?? 'program link failed')
  }
  gl.deleteShader(vertex)
  gl.deleteShader(fragment)
  return program
}

function buildPrograms(): void {
  if (!gl) return
  programs = {
    copy: compileProgram(COPY_SHADER),
    matrix: compileProgram(MATRIX_SHADER),
    curves: compileProgram(CURVES_SHADER),
    lut: compileProgram(LUT_SHADER),
  }
  uniforms = {}
  for (const [name, program] of Object.entries(programs)) {
    uniforms[name] = {
      source: gl.getUniformLocation(program, 'u_source'),
      matrix: gl.getUniformLocation(program, 'u_matrix'),
      offset: gl.getUniformLocation(program, 'u_offset'),
      curves: gl.getUniformLocation(program, 'u_curves'),
      lut: gl.getUniformLocation(program, 'u_lut'),
      mix: gl.getUniformLocation(program, 'u_mix'),
    }
  }
  quad = gl.createBuffer()
  gl.bindBuffer(gl.ARRAY_BUFFER, quad)
  gl.bufferData(
    gl.ARRAY_BUFFER,
    new Float32Array([-1, -1, 1, -1, -1, 1, -1, 1, 1, -1, 1, 1]),
    gl.STATIC_DRAW,
  )
  gl.enableVertexAttribArray(0)
  gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0)
}

function createTexture(): WebGLTexture {
  if (!gl) throw new Error('WebGL unavailable')
  const texture = gl.createTexture()
  if (!texture) throw new Error('texture allocation failed')
  gl.bindTexture(gl.TEXTURE_2D, texture)
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR)
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR)
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE)
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE)
  gl.texImage2D(
    gl.TEXTURE_2D,
    0,
    gl.RGBA,
    width,
    height,
    0,
    gl.RGBA,
    gl.UNSIGNED_BYTE,
    null,
  )
  return texture
}

function recreateFramebuffers(): void {
  if (!gl) return
  framebuffers.forEach((buffer) => gl?.deleteFramebuffer(buffer))
  framebufferTextures.forEach((texture) => gl?.deleteTexture(texture))
  framebuffers = []
  framebufferTextures = []
  for (let index = 0; index < 2; index += 1) {
    const texture = createTexture()
    const framebuffer = gl.createFramebuffer()
    if (!framebuffer) throw new Error('framebuffer allocation failed')
    gl.bindFramebuffer(gl.FRAMEBUFFER, framebuffer)
    gl.framebufferTexture2D(
      gl.FRAMEBUFFER,
      gl.COLOR_ATTACHMENT0,
      gl.TEXTURE_2D,
      texture,
      0,
    )
    framebuffers.push(framebuffer)
    framebufferTextures.push(texture)
  }
  gl.bindFramebuffer(gl.FRAMEBUFFER, null)
}

function resizeCanvas(): void {
  const video = props.video
  if (!canvas.value || !video) return
  const sourceWidth = video.videoWidth || 640
  const sourceHeight = video.videoHeight || 360
  const scale = Math.min(1, 1280 / Math.max(sourceWidth, sourceHeight))
  const nextWidth = Math.max(2, Math.round(sourceWidth * scale))
  const nextHeight = Math.max(2, Math.round(sourceHeight * scale))
  if (nextWidth === width && nextHeight === height) return
  width = nextWidth
  height = nextHeight
  canvas.value.width = width
  canvas.value.height = height
  recreateFramebuffers()
  dirty = true
}

function ensureVideoTexture(): WebGLTexture {
  if (!gl) throw new Error('WebGL unavailable')
  if (!videoTexture) {
    videoTexture = gl.createTexture()
    if (!videoTexture) throw new Error('video texture allocation failed')
    gl.bindTexture(gl.TEXTURE_2D, videoTexture)
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR)
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR)
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE)
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE)
  }
  return videoTexture
}

function uploadVideo(): void {
  const video = props.video
  if (!gl || !video) return
  const texture = ensureVideoTexture()
  gl.activeTexture(gl.TEXTURE0)
  gl.bindTexture(gl.TEXTURE_2D, texture)
  gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, true)
  gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, video)
  gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, false)
}

function ensureCurveTexture(): WebGLTexture {
  if (!gl) throw new Error('WebGL unavailable')
  if (!curveTexture) {
    curveTexture = gl.createTexture()
    if (!curveTexture) throw new Error('curve texture allocation failed')
    gl.bindTexture(gl.TEXTURE_2D, curveTexture)
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR)
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR)
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE)
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE)
  }
  return curveTexture
}

function uploadCurves(): void {
  if (!gl) return
  const curves = props.ops.find((operation) => operation.kind === 'curves')
  if (!curves?.curves) return
  const texture = ensureCurveTexture()
  const data = new Uint8Array(256 * 3 * 4)
  for (let row = 0; row < 3; row += 1) {
    const values = curves.curves[row]
    for (let index = 0; index < 256; index += 1) {
      const offset = (row * 256 + index) * 4
      const value = Math.round(
        Math.min(1, Math.max(0, values[index] ?? 0)) * 255,
      )
      data[offset] = value
      data[offset + 1] = value
      data[offset + 2] = value
      data[offset + 3] = 255
    }
  }
  gl.activeTexture(gl.TEXTURE4)
  gl.bindTexture(gl.TEXTURE_2D, texture)
  gl.texImage2D(
    gl.TEXTURE_2D,
    0,
    gl.RGBA,
    256,
    3,
    0,
    gl.RGBA,
    gl.UNSIGNED_BYTE,
    data,
  )
}

async function ensureLutTextures(): Promise<void> {
  if (!gl) return
  for (const operation of props.ops) {
    if (operation.kind !== 'lut' || !operation.filterType) continue
    if (lutTextures.has(operation.filterType)) continue
    try {
      const { size, data } = await getFilterLut(
        props.projectId,
        operation.filterType,
      )
      if (!size) continue
      const texture = gl.createTexture()
      if (!texture) continue
      gl.activeTexture(gl.TEXTURE5)
      gl.bindTexture(gl.TEXTURE_3D, texture)
      gl.texParameteri(gl.TEXTURE_3D, gl.TEXTURE_MIN_FILTER, gl.LINEAR)
      gl.texParameteri(gl.TEXTURE_3D, gl.TEXTURE_MAG_FILTER, gl.LINEAR)
      gl.texParameteri(gl.TEXTURE_3D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE)
      gl.texParameteri(gl.TEXTURE_3D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE)
      gl.texParameteri(gl.TEXTURE_3D, gl.TEXTURE_WRAP_R, gl.CLAMP_TO_EDGE)
      gl.texImage3D(
        gl.TEXTURE_3D,
        0,
        gl.RGBA8,
        size,
        size,
        size,
        0,
        gl.RGBA,
        gl.UNSIGNED_BYTE,
        data,
      )
      lutTextures.set(operation.filterType, texture)
      dirty = true
    } catch {
      // Keep the unfiltered frame until the LUT is available.
    }
  }
}

function bindSource(texture: WebGLTexture): void {
  if (!gl) return
  gl.activeTexture(gl.TEXTURE0)
  gl.bindTexture(gl.TEXTURE_2D, texture)
}

function runPass(
  programName: string,
  sourceTexture: WebGLTexture,
  targetFramebuffer: WebGLFramebuffer | null,
  operation?: FilterColorOperation,
): void {
  if (!gl) return
  const program = programs[programName]
  if (!program) return
  const location = uniforms[programName]
  gl.useProgram(program)
  gl.bindFramebuffer(gl.FRAMEBUFFER, targetFramebuffer)
  gl.viewport(0, 0, width, height)
  bindSource(sourceTexture)
  gl.uniform1i(location.source, 0)
  if (programName === 'matrix' && operation?.matrix) {
    const matrix = operation.matrix
    const packed = new Float32Array([
      matrix[0], matrix[5], matrix[10],
      matrix[1], matrix[6], matrix[11],
      matrix[2], matrix[7], matrix[12],
    ])
    gl.uniformMatrix3fv(location.matrix, false, packed)
    gl.uniform3f(location.offset, matrix[4], matrix[9], matrix[14])
  } else if (programName === 'curves') {
    gl.activeTexture(gl.TEXTURE4)
    gl.bindTexture(gl.TEXTURE_2D, curveTexture)
    gl.uniform1i(location.curves, 4)
  } else if (programName === 'lut' && operation?.filterType) {
    const texture = lutTextures.get(operation.filterType)
    if (!texture) {
      runPass('copy', sourceTexture, targetFramebuffer)
      return
    }
    gl.activeTexture(gl.TEXTURE5)
    gl.bindTexture(gl.TEXTURE_3D, texture)
    gl.uniform1i(location.lut, 5)
    gl.uniform1f(location.mix, clampMix(operation.mix))
  }
  gl.drawArrays(gl.TRIANGLES, 0, 6)
}

function render(): void {
  if (!gl || !canvas.value || !props.video) return
  const video = props.video
  if (video.readyState < 2) return
  resizeCanvas()
  uploadVideo()
  uploadCurves()
  let source = ensureVideoTexture()
  const steps = props.ops.filter(
    (operation) =>
      operation.kind === 'matrix' ||
      operation.kind === 'curves' ||
      operation.kind === 'lut',
  )
  if (!steps.length) {
    runPass('copy', source, null)
    return
  }
  for (let index = 0; index < steps.length; index += 1) {
    const operation = steps[index]
    const targetIndex = index % 2
    const target =
      index === steps.length - 1 ? null : framebuffers[targetIndex]
    let program = 'copy'
    if (operation.kind === 'matrix') program = 'matrix'
    else if (operation.kind === 'curves') program = 'curves'
    else if (operation.kind === 'lut') program = 'lut'
    runPass(program, source, target, operation)
    if (target !== null) source = framebufferTextures[targetIndex]
  }
}

function loop(): void {
  raf = requestAnimationFrame(loop)
  if (!props.active || drawing) return
  const video = props.video
  if (!video) return
  resizeCanvas()
  const opsKey = JSON.stringify(props.ops)
  if (opsKey !== lastOpsKey) {
    lastOpsKey = opsKey
    dirty = true
  }
  if (!dirty && video.currentTime === lastVideoTime) return
  lastVideoTime = video.currentTime
  dirty = false
  drawing = true
  try {
    render()
  } catch (error) {
    console.error('LUT filter render failed', error)
    failureReason.value = String(error)
    failed.value = true
  } finally {
    drawing = false
  }
}

function setup(): void {
  const element = canvas.value
  if (!element) return
  gl = element.getContext('webgl2', {
    alpha: true,
    premultipliedAlpha: false,
    preserveDrawingBuffer: false,
  })
  if (!gl) {
    failed.value = true
    return
  }
  try {
    buildPrograms()
    resizeCanvas()
    recreateFramebuffers()
    void ensureLutTextures()
    loop()
  } catch (error) {
    console.error('LUT filter setup failed', error)
    failureReason.value = String(error)
    failed.value = true
  }
}

watch(
  () => props.video,
  () => {
    resizeCanvas()
    dirty = true
  },
)
watch(
  () => props.ops,
  () => {
    dirty = true
    void ensureLutTextures()
  },
  { deep: true },
)
watch(
  () => props.active,
  (active) => {
    if (active) dirty = true
  },
)

onMounted(setup)
onBeforeUnmount(() => {
  cancelAnimationFrame(raf)
  if (!gl) return
  framebuffers.forEach((buffer) => gl?.deleteFramebuffer(buffer))
  framebufferTextures.forEach((texture) => gl?.deleteTexture(texture))
  if (videoTexture) gl.deleteTexture(videoTexture)
  if (curveTexture) gl.deleteTexture(curveTexture)
  lutTextures.forEach((texture) => gl?.deleteTexture(texture))
  Object.values(programs).forEach((program) => gl?.deleteProgram(program))
  if (quad) gl.deleteBuffer(quad)
})
</script>

<template>
  <canvas
    v-show="!failed"
    ref="canvas"
    class="lut-video-canvas"
    :title="failureReason"
    aria-hidden="true"
  ></canvas>
</template>

<style scoped>
.lut-video-canvas {
  position: absolute;
  inset: 0;
  display: block;
  width: 100%;
  height: 100%;
  object-fit: contain;
  pointer-events: none;
}
/* ===== Gether Bold UI 皮肤层（追加，靠后覆盖） ===== */

.lut-video-canvas {
  background: var(--bold-ink, #0a0a0a);
  border: 2px solid var(--bold-ink, #0a0a0a);
}</style>