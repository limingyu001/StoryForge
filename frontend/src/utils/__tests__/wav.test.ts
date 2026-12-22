import { describe, expect, it } from 'vitest'

import {
  RECORDING_SAMPLE_RATE,
  concatFloat32,
  encodeWavPcm16,
  resampleLinear,
} from '@/utils/wav'

function readAscii(view: DataView, offset: number, length: number): string {
  let text = ''
  for (let index = 0; index < length; index += 1) {
    text += String.fromCharCode(view.getUint8(offset + index))
  }
  return text
}

function makeSine(
  durationSeconds: number,
  frequency: number,
  sampleRate: number,
  amplitude = 1,
): Float32Array {
  const length = Math.round(durationSeconds * sampleRate)
  const samples = new Float32Array(length)
  for (let index = 0; index < length; index += 1) {
    samples[index] =
      amplitude * Math.sin((2 * Math.PI * frequency * index) / sampleRate)
  }
  return samples
}

function rmsOf(samples: Float32Array): number {
  let sum = 0
  for (const value of samples) sum += value * value
  return Math.sqrt(sum / samples.length)
}

describe('wav concatFloat32', () => {
  it('returns empty for no chunks and concatenates in order', () => {
    expect(concatFloat32([]).length).toBe(0)
    const joined = concatFloat32([
      new Float32Array([0.25, -0.5]),
      new Float32Array([]),
      new Float32Array([0.75]),
    ])
    expect(joined.length).toBe(3)
    expect(joined[0]).toBeCloseTo(0.25, 6)
    expect(joined[1]).toBeCloseTo(-0.5, 6)
    expect(joined[2]).toBeCloseTo(0.75, 6)
  })

  it('does not alias input chunks', () => {
    const first = new Float32Array([0.5])
    const joined = concatFloat32([first])
    joined[0] = -1
    expect(first[0]).toBeCloseTo(0.5, 6)
  })
})

describe('wav resampleLinear', () => {
  it('returns an empty buffer for empty input', () => {
    expect(resampleLinear(new Float32Array(0), 48000, 48000).length).toBe(0)
    expect(resampleLinear(new Float32Array(0), 44100, 48000).length).toBe(0)
  })

  it('copies input when rates match', () => {
    const input = new Float32Array([0.1, -0.2, 0.3])
    const output = resampleLinear(input, 48000, 48000)
    expect(Array.from(output)).toEqual(Array.from(input))
    expect(output).not.toBe(input)
  })

  it('interpolates linear ramps when downsampling and upsampling', () => {
    const ramp = new Float32Array(100)
    for (let index = 0; index < ramp.length; index += 1) {
      ramp[index] = index / 100
    }
    const down = resampleLinear(ramp, 48000, 24000)
    expect(down.length).toBe(50)
    expect(down[10]).toBeCloseTo(0.2, 5)
    expect(down[49]).toBeCloseTo(0.98, 5)

    const up = resampleLinear(ramp, 24000, 48000)
    expect(up.length).toBe(200)
    expect(up[0]).toBeCloseTo(0, 6)
    expect(up[40]).toBeCloseTo(0.2, 5)
    expect(up[198]).toBeCloseTo(0.99, 4)
  })

  it('keeps sine RMS within tolerance when resampling 48000 to 44100', () => {
    const sine = makeSine(1, 440, 48000, 0.8)
    const resampled = resampleLinear(sine, 48000, 44100)
    expect(resampled.length).toBe(44100)
    expect(rmsOf(resampled)).toBeCloseTo(rmsOf(sine), 1)
  })

  it('falls back to a copy for invalid rates', () => {
    const input = new Float32Array([0.1, 0.2])
    const output = resampleLinear(input, 0, 48000)
    expect(Array.from(output)).toEqual(Array.from(input))
  })
})

describe('wav encodeWavPcm16', () => {
  it('writes a 44-byte mono 16-bit 48000Hz RIFF header', () => {
    const samples = new Float32Array(4)
    const buffer = encodeWavPcm16(samples)
    expect(buffer.byteLength).toBe(44 + 4 * 2)
    const view = new DataView(buffer)
    expect(readAscii(view, 0, 4)).toBe('RIFF')
    expect(view.getUint32(4, true)).toBe(36 + 8)
    expect(readAscii(view, 8, 4)).toBe('WAVE')
    expect(readAscii(view, 12, 4)).toBe('fmt ')
    expect(view.getUint32(16, true)).toBe(16)
    expect(view.getUint16(20, true)).toBe(1)
    expect(view.getUint16(22, true)).toBe(1)
    expect(view.getUint32(24, true)).toBe(48000)
    expect(view.getUint32(28, true)).toBe(96000)
    expect(view.getUint16(32, true)).toBe(2)
    expect(view.getUint16(34, true)).toBe(16)
    expect(readAscii(view, 36, 4)).toBe('data')
    expect(view.getUint32(40, true)).toBe(8)
    expect(RECORDING_SAMPLE_RATE).toBe(48000)
  })

  it('honors custom sample rates and empty input', () => {
    const buffer = encodeWavPcm16(new Float32Array(0), 44100)
    expect(buffer.byteLength).toBe(44)
    const view = new DataView(buffer)
    expect(view.getUint32(24, true)).toBe(44100)
    expect(view.getUint32(28, true)).toBe(88200)
    expect(view.getUint32(40, true)).toBe(0)
  })

  it('clamps and quantizes float samples to signed 16-bit little endian', () => {
    const samples = new Float32Array([0, 0.5, -0.5, 1, -1, 2, -2, NaN])
    const buffer = encodeWavPcm16(samples, 48000)
    expect(buffer.byteLength).toBe(44 + samples.length * 2)
    const view = new DataView(buffer)
    const read = (index: number) => view.getInt16(44 + index * 2, true)
    expect(read(0)).toBe(0)
    expect(read(1)).toBe(16384)
    expect(read(2)).toBe(-16384)
    expect(read(3)).toBe(32767)
    expect(read(4)).toBe(-32768)
    expect(read(5)).toBe(32767)
    expect(read(6)).toBe(-32768)
    expect(read(7)).toBe(0)
  })
})
