package com.storyforge.lite

import androidx.media3.common.C
import androidx.media3.common.audio.AudioProcessor
import com.storyforge.lite.editing.AudioSupport.EnvelopePoint
import com.storyforge.lite.render.AudioEnvelopeProcessor
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.nio.ByteBuffer
import java.nio.ByteOrder

class AudioEnvelopeProcessorTest {
    private val format = AudioProcessor.AudioFormat(1000, 1, C.ENCODING_PCM_16BIT)

    private fun configured(
        durationMs: Int = 100,
        fadeInMs: Int = 10,
        fadeOutMs: Int = 10,
        points: List<EnvelopePoint> = emptyList(),
        staticGain: Float = 0.5f,
    ): AudioEnvelopeProcessor {
        val p = AudioEnvelopeProcessor(durationMs, fadeInMs, fadeOutMs, points, staticGain)
        p.configure(format)
        p.flush()
        return p
    }

    private fun ByteBuffer.shorts(count: Int, value: Short): ByteBuffer {
        val buffer = ByteBuffer.allocateDirect(count * 2).order(ByteOrder.nativeOrder())
        repeat(count) { buffer.putShort(value) }
        buffer.flip()
        return buffer
    }

    private fun readOutput(processor: AudioEnvelopeProcessor, count: Int): ShortArray {
        val out = processor.output
        val arr = ShortArray(count)
        for (i in 0 until count) arr[i] = out.short
        return arr
    }

    @Test
    fun gainAtMatchesPcFadeEnvelopeAndStaticGain() {
        val p = AudioEnvelopeProcessor(
            durationMs = 100,
            fadeInMs = 20,
            fadeOutMs = 20,
            points = listOf(EnvelopePoint(0, 0.0, "linear"), EnvelopePoint(50, -6.0, "linear"), EnvelopePoint(100, 0.0, "linear")),
            staticGain = 0.5f,
        )
        val pConfigured = AudioEnvelopeProcessor(100, 20, 20, listOf(EnvelopePoint(0, 0.0, "linear"), EnvelopePoint(50, -6.0, "linear"), EnvelopePoint(100, 0.0, "linear")), 0.5f)
        pConfigured.configure(format)
        assertEquals(0f, pConfigured.gainAt(0.0), 1e-6f)
        // at 10ms: fade 0.5 × static 0.5 × envelope 10^(-1.2/20) = 0.2177409
        assertEquals(0.2177409f, pConfigured.gainAt(10.0), 1e-5f)
        assertEquals(0.5f * 0.5011872f, pConfigured.gainAt(50.0), 1e-5f)
        assertTrue(p.shouldProcess)
        val unity = AudioEnvelopeProcessor(100, 0, 0, emptyList(), 1f)
        assertFalse(unity.shouldProcess)
    }

    @Test
    fun queueInputAppliesPerFrameGainForSeekOffset() {
        // staticGain 1.0, fadeIn 10ms, unique 16-bit samples
        val p = AudioEnvelopeProcessor(100, 10, 0, emptyList(), 1f)
        p.configure(format)
        p.flush(AudioProcessor.StreamMetadata(5_000L)) // seek to local 5ms
        val input = ByteBuffer.allocateDirect(20).order(ByteOrder.nativeOrder())
        val samples = shortArrayOf(1000, 1000, 1000, 1000, 1000, 1000, 1000, 1000, 1000, 1000)
        for (s in samples) input.putShort(s)
        input.flip()
        p.queueInput(input)
        val out = readOutput(p, 10)
        // local ms = 5 + frame index because sampleRate=1000Hz; fade 0.5,0.6,...,1.0,...
        val expectedGains = floatArrayOf(0.5f, 0.6f, 0.7f, 0.8f, 0.9f, 1.0f, 1.0f, 1.0f, 1.0f, 1.0f)
        for (i in samples.indices) {
            assertEquals("frame $i", (samples[i] * expectedGains[i]).toInt().toShort().toInt(), out[i].toInt())
        }
        assertTrue(p.isEnded.not())
    }

    @Test
    fun resetLocalOnFlushIgnoresGapOffsetForTransitionedSequences() {
        // P12 transitioned audio items are placed with a leading gap; their processor timeline is
        // item-local (0 = item start) and transition windows use the explicit placeMs offset.
        val p = AudioEnvelopeProcessor(100, 10, 0, emptyList(), 1f, resetLocalOnFlush = true)
        p.configure(format)
        p.flush(AudioProcessor.StreamMetadata(5_000_000L)) // would be 5000ms if honored
        val input = ByteBuffer.allocateDirect(4).order(ByteOrder.nativeOrder())
        input.putShort(1000); input.putShort(1000); input.flip()
        p.queueInput(input)
        val out = readOutput(p, 2)
        // local ms 0 (fade 0) then 1 (fade 0.1), not fully faded in.
        assertEquals(0, out[0].toInt())
        assertEquals(100, out[1].toInt())
    }

    @Test
    fun floatEncodingAndEndOfStream() {
        val p = AudioEnvelopeProcessor(100, 0, 0, emptyList(), 0.25f)
        val floatFormat = AudioProcessor.AudioFormat(1000, 1, C.ENCODING_PCM_FLOAT)
        val returned = p.configure(floatFormat)
        assertEquals(C.ENCODING_PCM_FLOAT, returned.encoding)
        p.flush()
        val input = ByteBuffer.allocateDirect(8).order(ByteOrder.nativeOrder())
        input.putFloat(1.0f)
        input.putFloat(-0.5f)
        input.flip()
        p.queueInput(input)
        val out = p.output
        assertEquals(0.25f, out.float, 1e-6f)
        assertEquals(-0.125f, out.float, 1e-6f)
        p.queueEndOfStream()
        assertTrue(p.isEnded)
    }
}
