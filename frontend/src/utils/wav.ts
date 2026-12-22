/**
 * 录音内核的 WAV 编码与 PCM 工具（纯函数，可在 Node 环境直接单测）。
 * 输出统一为 RIFF PCM signed 16-bit LE、48000Hz、单声道。
 */

export const RECORDING_SAMPLE_RATE = 48000

const WAV_HEADER_BYTES = 44

/** 按顺序拼接多段 PCM 数据。 */
export function concatFloat32(chunks: Float32Array[]): Float32Array {
  let total = 0
  for (const chunk of chunks) {
    total += chunk.length
  }
  const output = new Float32Array(total)
  let offset = 0
  for (const chunk of chunks) {
    output.set(chunk, offset)
    offset += chunk.length
  }
  return output
}

/**
 * 线性插值重采样（无浏览器环境或 OfflineAudioContext 不可用时的兜底）。
 * 输入为空或采样率非法时返回空/原样副本，采样率相同时返回副本。
 */
export function resampleLinear(
  input: Float32Array,
  inputRate: number,
  outputRate: number,
): Float32Array {
  if (input.length === 0) return new Float32Array(0)
  if (
    !Number.isFinite(inputRate) ||
    inputRate <= 0 ||
    !Number.isFinite(outputRate) ||
    outputRate <= 0
  ) {
    return new Float32Array(input)
  }
  if (inputRate === outputRate) return new Float32Array(input)

  const outputLength = Math.max(
    1,
    Math.round((input.length * outputRate) / inputRate),
  )
  const output = new Float32Array(outputLength)
  const step = inputRate / outputRate
  const lastIndex = input.length - 1
  for (let index = 0; index < outputLength; index += 1) {
    const position = index * step
    const lower = Math.min(lastIndex, Math.floor(position))
    const upper = Math.min(lastIndex, lower + 1)
    const fraction = position - lower
    const start = input[lower]
    output[index] = start + (input[upper] - start) * fraction
  }
  return output
}

/** 把 [-1, 1] 的 Float32 PCM 编码为 44 字节头的单声道 16-bit PCM WAV。 */
export function encodeWavPcm16(
  samples: Float32Array,
  sampleRate: number = RECORDING_SAMPLE_RATE,
): ArrayBuffer {
  const dataBytes = samples.length * 2
  const buffer = new ArrayBuffer(WAV_HEADER_BYTES + dataBytes)
  const view = new DataView(buffer)
  const rate =
    Number.isFinite(sampleRate) && sampleRate > 0
      ? Math.round(sampleRate)
      : RECORDING_SAMPLE_RATE

  writeAscii(view, 0, 'RIFF')
  view.setUint32(4, 36 + dataBytes, true)
  writeAscii(view, 8, 'WAVE')
  writeAscii(view, 12, 'fmt ')
  view.setUint32(16, 16, true)
  view.setUint16(20, 1, true)
  view.setUint16(22, 1, true)
  view.setUint32(24, rate, true)
  view.setUint32(28, rate * 2, true)
  view.setUint16(32, 2, true)
  view.setUint16(34, 16, true)
  writeAscii(view, 36, 'data')
  view.setUint32(40, dataBytes, true)

  let offset = WAV_HEADER_BYTES
  for (let index = 0; index < samples.length; index += 1) {
    let sample = samples[index]
    if (!Number.isFinite(sample)) sample = 0
    sample = sample < -1 ? -1 : sample > 1 ? 1 : sample
    const int16 =
      sample < 0 ? Math.round(sample * 0x8000) : Math.round(sample * 0x7fff)
    view.setInt16(
      offset,
      int16 < -32768 ? -32768 : int16 > 32767 ? 32767 : int16,
      true,
    )
    offset += 2
  }
  return buffer
}

function writeAscii(view: DataView, offset: number, text: string): void {
  for (let index = 0; index < text.length; index += 1) {
    view.setUint8(offset + index, text.charCodeAt(index))
  }
}
