package com.storyforge.lite

import com.storyforge.lite.editing.AudioSupport
import com.storyforge.lite.render.AudioEnvelopeProcessor
import com.storyforge.lite.render.CrossDissolveMath
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.math.sqrt

class TransitionRenderMathTest {
    @Test
    fun dissolveOpacityRampsWithCurve() {
        assertEquals(0.0, CrossDissolveMath.opacityAt(-10.0, 500, "linear"), 1e-12)
        assertEquals(0.5, CrossDissolveMath.opacityAt(250.0, 500, "linear"), 1e-12)
        assertEquals(1.0, CrossDissolveMath.opacityAt(750.0, 500, "linear"), 1e-12)
        assertEquals(0.5, CrossDissolveMath.opacityAt(250.0, 500, "ease_in_out"), 1e-12)
        assertEquals(0.15625, CrossDissolveMath.opacityAt(125.0, 500, "ease_in_out"), 1e-12)
        assertEquals(0.84375, CrossDissolveMath.opacityAt(375.0, 500, "ease_in_out"), 1e-12)
        // Outgoing primary fade-out with a local start offset (e.g. clip started before window).
        assertEquals(1.0, CrossDissolveMath.opacityAt(250.0, 500, "linear", 300.0, true), 1e-12)
        assertEquals(0.75, CrossDissolveMath.opacityAt(425.0, 500, "linear", 300.0, true), 1e-12)
        assertEquals(0.5, CrossDissolveMath.opacityAt(550.0, 500, "linear", 300.0, true), 1e-12)
        assertEquals(0.0, CrossDissolveMath.opacityAt(800.0, 500, "linear", 300.0, true), 1e-12)
        assertEquals(0.84375, CrossDissolveMath.opacityAt(425.0, 500, "ease_in_out", 300.0, true), 1e-12)
        assertEquals(0.0, CrossDissolveMath.opacityAt(250.0, 500, "linear", 300.0, false), 1e-12)
    }

    @Test
    fun audioCrossfadeGainsComposeOverStaticGain() {
        val outgoing = AudioSupport.TransitionGain(4750.0, 5250.0, incoming = false, curve = "linear")
        val incoming = AudioSupport.TransitionGain(4750.0, 5250.0, incoming = true, curve = "linear")
        assertEquals(1.0, AudioSupport.transitionGainFactor(4749.9, listOf(outgoing)), 1e-12)
        assertEquals(0.5, AudioSupport.transitionGainFactor(5000.0, listOf(outgoing)), 1e-12)
        assertEquals(0.5, AudioSupport.transitionGainFactor(5000.0, listOf(incoming)), 1e-12)
        assertEquals(0.0002, AudioSupport.transitionGainFactor(5249.9, listOf(outgoing)), 1e-9)
        assertEquals(1.0, AudioSupport.transitionGainFactor(5250.0, listOf(outgoing)), 1e-12)
        assertEquals(1.0, AudioSupport.transitionGainFactor(5250.0, listOf(incoming)), 1e-12)
        val eqOut = AudioSupport.TransitionGain(1000.0, 2000.0, incoming = false, curve = "equal_power")
        val eqIn = AudioSupport.TransitionGain(1000.0, 2000.0, incoming = true, curve = "equal_power")
        assertEquals(sqrt(0.75), AudioSupport.transitionGainFactor(1250.0, listOf(eqOut)), 1e-12)
        assertEquals(sqrt(0.25), AudioSupport.transitionGainFactor(1250.0, listOf(eqIn)), 1e-12)

        // Incoming clip placed with left handle 250ms before cut at 5000ms, original start 5000ms.
        val processor = AudioEnvelopeProcessor(
            durationMs = 2000,
            fadeInMs = 0,
            fadeOutMs = 0,
            points = emptyList(),
            staticGain = 0.8f,
            placeMs = 4750.0,
            itemStartMs = 5000.0,
            transitionGains = listOf(incoming),
        )
        assertEquals(0f, processor.gainAt(0.0), 1e-6f)
        assertEquals(0.8f * 0.5f, processor.gainAt(250.0), 1e-5f)
        assertEquals(0.8f, processor.gainAt(500.0), 1e-5f)
        assertEquals(0.8f, processor.gainAt(1000.0), 1e-5f)
        assertTrue(processor.shouldProcess)
        // Outgoing clip: gain fades out over the window while its original timeline stays unchanged.
        val outProcessor = AudioEnvelopeProcessor(
            durationMs = 5000,
            fadeInMs = 0,
            fadeOutMs = 0,
            points = emptyList(),
            staticGain = 1f,
            placeMs = 0.0,
            itemStartMs = 0.0,
            transitionGains = listOf(outgoing),
        )
        assertEquals(1f, outProcessor.gainAt(4000.0), 1e-6f)
        assertEquals(0.5f, outProcessor.gainAt(5000.0), 1e-5f)
        assertEquals(0.02f, outProcessor.gainAt(5240.0), 1e-5f)
        assertFalse(AudioEnvelopeProcessor(100, 0, 0, emptyList(), 1f).shouldProcess)
    }
}
