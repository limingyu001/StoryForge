package com.storyforge.lite.render

import androidx.annotation.OptIn
import androidx.media3.common.C
import androidx.media3.common.audio.AudioProcessor
import androidx.media3.common.audio.BaseAudioProcessor
import androidx.media3.common.util.UnstableApi
import com.storyforge.lite.editing.AudioSupport
import java.nio.ByteBuffer

/**
 * P9 time-varying audio processor: applies per-clip static gain (volume × audio_gain),
 * linear fade in/out and a 2–64 point dB envelope. Sample timeline position follows
 * StreamMetadata.positionOffsetUs (clip-local, matching PC local_ms) and advances one frame per
 * processed output frame.
 */
@OptIn(UnstableApi::class)
class AudioEnvelopeProcessor(
    private val durationMs: Int,
    private val fadeInMs: Int,
    private val fadeOutMs: Int,
    private val points: List<AudioSupport.EnvelopePoint>,
    private val staticGain: Float,
    private val placeMs: Double = 0.0,
    private val itemStartMs: Double = 0.0,
    private val transitionGains: List<AudioSupport.TransitionGain> = emptyList(),
    private val resetLocalOnFlush: Boolean = false,
) : BaseAudioProcessor() {

    private var readFrames = 0L

    val shouldProcess: Boolean
        get() = staticGain < 0.9999f ||
            staticGain > 1.0001f ||
            fadeInMs > 0 ||
            fadeOutMs > 0 ||
            transitionGains.isNotEmpty() ||
            points.any { kotlin.math.abs(it.gainDb) > 0.0001 }

    override fun onConfigure(inputAudioFormat: AudioProcessor.AudioFormat): AudioProcessor.AudioFormat {
        val encoding = inputAudioFormat.encoding
        if (encoding != C.ENCODING_PCM_16BIT && encoding != C.ENCODING_PCM_FLOAT) {
            throw AudioProcessor.UnhandledAudioFormatException(
                "Invalid PCM encoding. Expected 16 bit PCM or float PCM.",
                inputAudioFormat,
            )
        }
        return inputAudioFormat
    }

    override fun isActive(): Boolean = super.isActive() && shouldProcess

    override fun onFlush(streamMetadata: AudioProcessor.StreamMetadata) {
        if (resetLocalOnFlush) {
            readFrames = 0L
            return
        }
        val positionUs = streamMetadata.positionOffsetUs
        val rate = inputAudioFormat.sampleRate.coerceAtLeast(1)
        readFrames = if (positionUs <= 0L) 0L else (positionUs / 1_000_000.0 * rate).toLong()
    }

    override fun onReset() {
        readFrames = 0L
    }

    fun gainAt(localMs: Double): Float {
        val absMs = placeMs + localMs
        val itemLocalMs = absMs - itemStartMs
        val fade = AudioSupport.fadeFactor(itemLocalMs, durationMs, fadeInMs, fadeOutMs)
        val env = if (points.isEmpty()) 1.0 else AudioSupport.envelopeFactor(itemLocalMs, points)
        val transition = AudioSupport.transitionGainFactor(absMs, transitionGains)
        val base = staticGain.toDouble().coerceIn(0.0, 1.0)
        return (base * fade * env * transition).coerceIn(0.0, 1.0).toFloat()
    }

    override fun queueInput(inputBuffer: ByteBuffer) {
        val format = inputAudioFormat
        if (format == AudioProcessor.AudioFormat.NOT_SET) {
            throw IllegalStateException("Audio processor must be configured and flushed before calling queueInput().")
        }
        if (!inputBuffer.hasRemaining()) return
        val bytesPerFrame = format.bytesPerFrame
        require(inputBuffer.remaining() % bytesPerFrame == 0) { "Queued an incomplete frame." }
        val output = replaceOutputBuffer(inputBuffer.remaining())
        val sampleRate = format.sampleRate.coerceAtLeast(1)
        val channels = format.channelCount
        val encoding = format.encoding
        val frameMs = 1000.0 / sampleRate
        while (inputBuffer.remaining() >= bytesPerFrame) {
            val localMs = readFrames * frameMs
            val gain = gainAt(localMs)
            when (encoding) {
                C.ENCODING_PCM_16BIT -> {
                    for (channel in 0 until channels) {
                        val sample = inputBuffer.getShort()
                        output.putShort((sample * gain).toInt().toShort())
                    }
                }
                C.ENCODING_PCM_FLOAT -> {
                    for (channel in 0 until channels) {
                        val sample = inputBuffer.getFloat()
                        output.putFloat(sample * gain)
                    }
                }
                else -> throw IllegalStateException("Unexpected PCM encoding: $encoding")
            }
            readFrames += 1
        }
        output.flip()
    }
}
