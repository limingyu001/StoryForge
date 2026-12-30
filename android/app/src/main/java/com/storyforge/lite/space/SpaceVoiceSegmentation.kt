package com.storyforge.lite.space

import kotlin.math.roundToInt
import kotlin.math.sqrt

data class SpaceVoiceSegmentationConfig(
    val speechThreshold: Float = 0.5f,
    val negThreshold: Float = 0.35f,
    val minSpeechMs: Int = 160,
    val endSilenceMs: Int = 640,
    val preRollMs: Int = 320,
    val maxUtteranceMs: Int = 12000,
    val chunkMs: Int = 32,
)

sealed class SpaceVoiceSegmentOutcome {
    object None : SpaceVoiceSegmentOutcome()
    object SpeechStarted : SpaceVoiceSegmentOutcome()
    data class Utterance(val samples: FloatArray, val durationMs: Int) : SpaceVoiceSegmentOutcome()
}

class SpaceVoiceSegmenter(private val config: SpaceVoiceSegmentationConfig = NORMAL) {
    private val chunkMs: Int = config.chunkMs.coerceAtLeast(1)
    private val requiredSpeechChunks: Int = ceilDiv(config.minSpeechMs.coerceAtLeast(1), chunkMs)
    private val requiredSilenceChunks: Int = ceilDiv(config.endSilenceMs.coerceAtLeast(1), chunkMs)
    private val preRollCapacity: Int = config.preRollMs.coerceAtLeast(0) / chunkMs
    private val maxUtteranceMs: Int = config.maxUtteranceMs.coerceAtLeast(1)

    private val preRoll = ArrayDeque<FloatArray>()
    private val candidates = ArrayList<FloatArray>()
    private val utterance = ArrayList<FloatArray>()
    private var bufferedSamples: Long = 0L
    private var silenceChunks: Int = 0
    private var speaking: Boolean = false

    fun reset() {
        preRoll.clear()
        candidates.clear()
        utterance.clear()
        bufferedSamples = 0L
        silenceChunks = 0
        speaking = false
    }

    fun isInSpeech(): Boolean = speaking

    fun accept(samples: FloatArray, probability: Float): SpaceVoiceSegmentOutcome {
        val prob = if (probability.isFinite()) probability else 0f
        if (!speaking) {
            if (prob >= config.speechThreshold) {
                candidates += samples.copyOf()
                if (candidates.size >= requiredSpeechChunks) {
                    speaking = true
                    silenceChunks = 0
                    utterance.clear()
                    utterance.addAll(preRoll)
                    utterance.addAll(candidates)
                    preRoll.clear()
                    candidates.clear()
                    bufferedSamples = utterance.sumOf { it.size.toLong() }
                    return SpaceVoiceSegmentOutcome.SpeechStarted
                }
                return SpaceVoiceSegmentOutcome.None
            }
            candidates.clear()
            if (preRollCapacity > 0) {
                preRoll.addLast(samples.copyOf())
                while (preRoll.size > preRollCapacity) preRoll.removeFirst()
            }
            return SpaceVoiceSegmentOutcome.None
        }

        utterance += samples.copyOf()
        bufferedSamples += samples.size
        if (prob < config.negThreshold) {
            silenceChunks++
        } else {
            silenceChunks = 0
        }
        val durationMs = bufferedSamples * 1000L / SAMPLE_RATE
        val endBySilence = silenceChunks >= requiredSilenceChunks
        val endByLength = durationMs >= maxUtteranceMs
        if (endBySilence || endByLength) {
            val flat = flatten(utterance, bufferedSamples)
            val finalDurationMs = durationMs.toInt()
            reset()
            return SpaceVoiceSegmentOutcome.Utterance(samples = flat, durationMs = finalDurationMs)
        }
        return SpaceVoiceSegmentOutcome.None
    }

    private fun flatten(chunks: List<FloatArray>, totalSamples: Long): FloatArray {
        val out = FloatArray(totalSamples.toInt())
        var offset = 0
        for (chunk in chunks) {
            chunk.copyInto(out, destinationOffset = offset)
            offset += chunk.size
        }
        return out
    }

    companion object {
        private const val SAMPLE_RATE = 16000

        val NORMAL = SpaceVoiceSegmentationConfig()
        val BARGE_IN = SpaceVoiceSegmentationConfig(
            speechThreshold = 0.75f,
            negThreshold = 0.55f,
            minSpeechMs = 320,
            endSilenceMs = 700,
            preRollMs = 256,
            maxUtteranceMs = 8000,
        )

        private fun ceilDiv(value: Int, divisor: Int): Int =
            ((value.toLong() + divisor - 1L) / divisor).toInt().coerceAtLeast(1)
    }
}

object SpaceVoiceWav {
    private const val DEFAULT_SAMPLE_RATE = 16000
    private const val HEADER_BYTES = 44
    private const val CHANNELS = 1
    private const val BITS_PER_SAMPLE = 16

    fun encodePcm16(samples: FloatArray, sampleRate: Int = DEFAULT_SAMPLE_RATE): ByteArray {
        val safeRate = if (sampleRate > 0) sampleRate else DEFAULT_SAMPLE_RATE
        val dataBytes = samples.size * 2
        val blockAlign = CHANNELS * BITS_PER_SAMPLE / 8
        val out = ByteArray(HEADER_BYTES + dataBytes)
        writeAscii(out, 0, "RIFF")
        writeIntLE(out, 4, 36 + dataBytes)
        writeAscii(out, 8, "WAVE")
        writeAscii(out, 12, "fmt ")
        writeIntLE(out, 16, 16)
        writeShortLE(out, 20, 1)
        writeShortLE(out, 22, CHANNELS)
        writeIntLE(out, 24, safeRate)
        writeIntLE(out, 28, safeRate * blockAlign)
        writeShortLE(out, 32, blockAlign)
        writeShortLE(out, 34, BITS_PER_SAMPLE)
        writeAscii(out, 36, "data")
        writeIntLE(out, 40, dataBytes)
        var offset = HEADER_BYTES
        for (sample in samples) {
            val pcm = toPcm16(sample)
            out[offset] = (pcm and 0xFF).toByte()
            out[offset + 1] = ((pcm shr 8) and 0xFF).toByte()
            offset += 2
        }
        return out
    }

    fun rms(samples: FloatArray, from: Int, to: Int): Float {
        val start = from.coerceIn(0, samples.size)
        val end = to.coerceIn(0, samples.size)
        if (end <= start) return 0f
        var sum = 0.0
        for (i in start until end) {
            val v = samples[i]
            if (v.isFinite()) sum += v.toDouble() * v.toDouble()
        }
        val mean = sum / (end - start)
        if (!mean.isFinite() || mean <= 0.0) return 0f
        return sqrt(mean).toFloat().coerceIn(0f, 1f)
    }

    private fun toPcm16(value: Float): Int {
        if (!value.isFinite()) return 0
        val clamped = value.coerceIn(-1f, 1f)
        val scaled = if (clamped < 0f) clamped * 32768f else clamped * 32767f
        return scaled.roundToInt().coerceIn(-32768, 32767)
    }

    private fun writeAscii(target: ByteArray, offset: Int, text: String) {
        for (i in text.indices) {
            target[offset + i] = text[i].code.toByte()
        }
    }

    private fun writeShortLE(target: ByteArray, offset: Int, value: Int) {
        target[offset] = (value and 0xFF).toByte()
        target[offset + 1] = ((value shr 8) and 0xFF).toByte()
    }

    private fun writeIntLE(target: ByteArray, offset: Int, value: Int) {
        target[offset] = (value and 0xFF).toByte()
        target[offset + 1] = ((value shr 8) and 0xFF).toByte()
        target[offset + 2] = ((value shr 16) and 0xFF).toByte()
        target[offset + 3] = ((value shr 24) and 0xFF).toByte()
    }
}
